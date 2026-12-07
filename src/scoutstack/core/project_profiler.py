"""Deterministic local project profiler (manifests, runtimes, license, hardware)."""

from __future__ import annotations

import contextlib
import ctypes
import json
import os
import platform
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

from scoutstack.core.models import HardwareInfo, ProjectProfile

_DEFAULT_PROBED_TOOLS: tuple[str, ...] = (
    "git",
    "python",
    "uv",
    "node",
    "docker",
    "cargo",
    "go",
    "dotnet",
    "cmake",
)

_TOOL_VERSION_ARGS: dict[str, list[str]] = {
    "go": ["version"],
    "ffmpeg": ["-version"],
}

# Only execute `--version` on well-known non-interactive developer CLIs.
# Arbitrary user/LLM-supplied names are checked for safe PATH presence only.
_VERSION_PROBE_ALLOWLIST: frozenset[str] = frozenset(
    {
        *_DEFAULT_PROBED_TOOLS,
        "python3",
        "pip",
        "npm",
        "pnpm",
        "yarn",
        "bun",
        "rustc",
        "gcc",
        "clang",
        "java",
        "ffmpeg",
        "blender",
        "kubectl",
        "terraform",
        "gh",
        "ruff",
        "pytest",
        "make",
        "ninja",
    }
)

_MAX_EXTRA_PROBED_TOOLS = 20

_LOCKFILE_PM: dict[str, str] = {
    "uv.lock": "uv",
    "poetry.lock": "poetry",
    "Pipfile.lock": "pipenv",
    "pnpm-lock.yaml": "pnpm",
    "package-lock.json": "npm",
    "yarn.lock": "yarn",
    "bun.lock": "bun",
    "bun.lockb": "bun",
    "Cargo.lock": "cargo",
    "go.sum": "go",
}

_DEP_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def _detect_system_ram_gb() -> float | None:
    """Detect total physical system RAM in GB using stdlib APIs only."""
    system = platform.system().lower()
    try:
        if system == "windows":

            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MemoryStatusEx()
            stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
            windll = getattr(ctypes, "windll", None)
            if windll is not None and windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return round(float(stat.ullTotalPhys) / (1024**3), 1)
        elif system == "darwin":
            proc = subprocess.run(
                ["sysctl", "-n", "hw.memsize"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip().isdigit():
                return round(int(proc.stdout.strip()) / (1024**3), 1)
        elif hasattr(os, "sysconf"):
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            if isinstance(pages, int) and isinstance(page_size, int) and pages > 0:
                return round((pages * page_size) / (1024**3), 1)
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
        return None
    return None


def _safe_which(tool: str, *, excluded_dirs: set[Path] | None = None) -> str | None:
    """Resolve an executable strictly from sanitized PATH entries (mitigates Windows CWD hijack)."""
    raw_path = os.environ.get("PATH", "")
    if not raw_path:
        return None

    blocked: set[Path] = set()
    with contextlib.suppress(OSError):
        blocked.add(Path.cwd().resolve())
    for d in excluded_dirs or ():
        with contextlib.suppress(OSError):
            blocked.add(d.resolve())

    safe_entries: list[str] = []
    for entry in raw_path.split(os.pathsep):
        cleaned = entry.strip().strip('"')
        if not cleaned or cleaned in {".", "./", ".\\"}:
            continue
        try:
            resolved = Path(cleaned).expanduser().resolve()
        except OSError:
            continue
        if resolved in blocked:
            continue
        safe_entries.append(str(resolved))

    if not safe_entries:
        return None

    found = shutil.which(tool, path=os.pathsep.join(safe_entries))
    if not found:
        return None

    # Double-check on Windows where shutil.which always prepends os.curdir even with explicit path=.
    try:
        found_parent = Path(found).resolve().parent
        if found_parent in blocked:
            return None
    except OSError:
        return None

    return found


def probe_installed_tools(
    extra_tools: list[str] | None = None,
    *,
    include_defaults: bool = True,
    workspace_root: Path | None = None,
) -> tuple[dict[str, str], list[str]]:
    """Probe PATH for local developer/creative CLIs and return (found_with_version, missing)."""
    is_windows = platform.system().lower() == "windows"
    ordered_tools: list[str] = list(_DEFAULT_PROBED_TOOLS) if include_defaults else []
    seen_keys: set[str] = {t.lower() for t in ordered_tools}

    extra_added = 0
    for raw in extra_tools or []:
        if extra_added >= _MAX_EXTRA_PROBED_TOOLS:
            break
        stripped = raw.strip()
        cleaned = stripped.lower() if is_windows else stripped
        if (
            cleaned
            and cleaned.lower() not in seen_keys
            and re.match(r"^[A-Za-z0-9._-]+$", cleaned)
            and cleaned not in {".", ".."}
        ):
            ordered_tools.append(cleaned)
            seen_keys.add(cleaned.lower())
            extra_added += 1

    excluded_dirs = {workspace_root} if workspace_root is not None else None
    found: dict[str, str] = {}
    missing: list[str] = []

    for tool in ordered_tools:
        exe = _safe_which(tool, excluded_dirs=excluded_dirs)
        if not exe:
            missing.append(tool)
            continue

        version_str = "installed"
        tool_lower = tool.lower()
        if tool_lower in _VERSION_PROBE_ALLOWLIST:
            args = _TOOL_VERSION_ARGS.get(tool_lower, ["--version"])
            try:
                proc = subprocess.run(
                    [exe, *args],
                    capture_output=True,
                    text=True,
                    timeout=2.0,
                    check=False,
                )
                if proc.returncode == 0:
                    raw_out = (proc.stdout or proc.stderr or "").strip()
                    if raw_out:
                        first_line = raw_out.splitlines()[0].strip()
                        ver_match = re.search(r"(\d+\.\d+(?:\.\d+)?)", first_line)
                        version_str = ver_match.group(1) if ver_match else first_line[:40]
            except (OSError, subprocess.TimeoutExpired):
                version_str = "installed"

        found[tool] = version_str

    return found, missing


def detect_hardware(probe_gpu: bool = True) -> HardwareInfo:
    """Detect OS, CPU architecture, RAM, and optional GPU/VRAM/CUDA capabilities."""
    os_name = platform.system().lower()
    arch = platform.machine().lower()
    ram_gb = _detect_system_ram_gb()
    is_apple_silicon = os_name == "darwin" and arch in {"arm64", "aarch64"}

    gpu_name: str | None = None
    vram_gb: float | None = None
    cuda_version: str | None = None

    if probe_gpu and not is_apple_silicon:
        try:
            proc = subprocess.run(
                ["nvidia-smi", "-q"],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                out = proc.stdout
                if name_match := re.search(r"Product Name\s*:\s*(.+)", out):
                    gpu_name = name_match.group(1).strip()
                if mem_block := re.search(
                    r"FB Memory Usage\s*\r?\n\s*Total\s*:\s*([0-9]+)\s*MiB",
                    out,
                ):
                    vram_gb = round(float(mem_block.group(1)) / 1024.0, 1)
                if cuda_match := re.search(
                    r"CUDA(?:\s+\w+)?\s+Version\s*:\s*([0-9]+\.[0-9]+)",
                    out,
                ):
                    cuda_version = cuda_match.group(1)
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            pass

    if is_apple_silicon:
        gpu_name = "Apple Silicon (Metal / Unified Memory)"

    return HardwareInfo(
        os_name=os_name,
        arch=arch,
        ram_gb=ram_gb,
        gpu_name=gpu_name,
        vram_gb=vram_gb,
        cuda_version=cuda_version,
        is_apple_silicon=is_apple_silicon,
    )


def _normalize_dep_name(spec: str) -> str | None:
    match = _DEP_NAME_RE.match(spec)
    if not match:
        return None
    return match.group(1).lower()


def _detect_license_from_file(root: Path) -> str | None:
    for candidate in (
        "LICENSE",
        "LICENSE.md",
        "LICENSE.txt",
        "LICENCE",
        "LICENCE.md",
        "LICENCE.txt",
        "COPYING",
    ):
        path = root / candidate
        if not path.is_file():
            continue
        try:
            header = path.read_text(encoding="utf-8", errors="ignore")[:1500].lower()
        except OSError:
            continue
        if "mit license" in header or "permission is hereby granted, free of charge" in header:
            return "MIT"
        if "apache license" in header and "version 2.0" in header:
            return "Apache-2.0"
        if "gnu affero general public license" in header:
            return "AGPL-3.0"
        if "gnu general public license" in header:
            if "version 2" in header:
                return "GPL-2.0"
            return "GPL-3.0"
        if "bsd 3-clause" in header or (
            "redistribution and use in source and binary forms" in header
            and "neither the name of" in header
        ):
            return "BSD-3-Clause"
        if (
            "bsd 2-clause" in header
            or "redistribution and use in source and binary forms" in header
        ):
            return "BSD-2-Clause"
        if "mozilla public license" in header:
            return "MPL-2.0"
        if "isc license" in header:
            return "ISC"
    return None


def inspect_project(
    project_path: str | Path,
    *,
    probe_gpu: bool = True,
    probe_tools: list[str] | None = None,
    include_default_tools: bool = True,
) -> ProjectProfile:
    """Inspect a local project directory and extract its stack, runtimes, and constraints."""
    root = Path(project_path).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"Project directory does not exist: {root}")

    languages: list[str] = []
    runtime_versions: dict[str, str] = {}
    package_managers: list[str] = []
    deps: list[str] = []
    manifests: list[str] = []
    notes: list[str] = []
    project_license: str | None = None

    def _add_unique(target: list[str], item: str) -> None:
        if item and item not in target:
            target.append(item)

    # 1. Lockfiles -> package managers
    for lockfile, pm in _LOCKFILE_PM.items():
        if (root / lockfile).is_file():
            _add_unique(package_managers, pm)

    # 2. Python: pyproject.toml
    pyproject_path = root / "pyproject.toml"
    if pyproject_path.is_file():
        manifests.append("pyproject.toml")
        _add_unique(languages, "python")
        try:
            data = tomllib.loads(pyproject_path.read_text(encoding="utf-8-sig"))
            project_tbl = data.get("project", {})
            if isinstance(project_tbl, dict):
                if req_py := project_tbl.get("requires-python"):
                    runtime_versions["python"] = str(req_py)
                lic = project_tbl.get("license")
                if isinstance(lic, str):
                    project_license = lic
                elif isinstance(lic, dict) and lic.get("text"):
                    project_license = str(lic["text"])
                for raw_dep in project_tbl.get("dependencies", []) or []:
                    if name := _normalize_dep_name(str(raw_dep)):
                        _add_unique(deps, name)
            poetry_tbl = data.get("tool", {}).get("poetry", {})
            if isinstance(poetry_tbl, dict) and poetry_tbl:
                _add_unique(package_managers, "poetry")
                poetry_deps = poetry_tbl.get("dependencies", {})
                if isinstance(poetry_deps, dict):
                    for dep_name, dep_ver in poetry_deps.items():
                        if dep_name.lower() == "python":
                            runtime_versions.setdefault("python", str(dep_ver))
                        else:
                            _add_unique(deps, dep_name.lower())
        except (tomllib.TOMLDecodeError, UnicodeDecodeError, OSError) as exc:
            notes.append(f"Failed to parse pyproject.toml: {exc}")

    # 3. Python: requirements.txt
    req_txt = root / "requirements.txt"
    if req_txt.is_file():
        manifests.append("requirements.txt")
        _add_unique(languages, "python")
        _add_unique(package_managers, "pip")
        try:
            for line in req_txt.read_text(encoding="utf-8", errors="ignore").splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith(("#", "-")):
                    continue
                if name := _normalize_dep_name(stripped):
                    _add_unique(deps, name)
        except OSError:
            pass

    # 4. Node / TypeScript: package.json
    pkg_json = root / "package.json"
    if pkg_json.is_file():
        manifests.append("package.json")
        _add_unique(languages, "javascript")
        try:
            data = json.loads(pkg_json.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                if not project_license and isinstance(data.get("license"), str):
                    project_license = data["license"]
                engines = data.get("engines", {})
                if isinstance(engines, dict) and engines.get("node"):
                    runtime_versions["node"] = str(engines["node"])
                all_js_deps = {}
                for section in ("dependencies", "devDependencies"):
                    sec = data.get(section)
                    if isinstance(sec, dict):
                        all_js_deps.update(sec)
                if "typescript" in all_js_deps or (root / "tsconfig.json").is_file():
                    _add_unique(languages, "typescript")
                for dep_name in all_js_deps:
                    _add_unique(deps, dep_name.lower())
        except (json.JSONDecodeError, UnicodeDecodeError, OSError) as exc:
            notes.append(f"Failed to parse package.json: {exc}")

    # 5. Rust: Cargo.toml
    cargo_path = root / "Cargo.toml"
    if cargo_path.is_file():
        manifests.append("Cargo.toml")
        _add_unique(languages, "rust")
        _add_unique(package_managers, "cargo")
        try:
            data = tomllib.loads(cargo_path.read_text(encoding="utf-8-sig"))
            pkg = data.get("package", {})
            if isinstance(pkg, dict):
                if rv := pkg.get("rust-version"):
                    runtime_versions["rust"] = f">={rv}"
                if not project_license and isinstance(pkg.get("license"), str):
                    project_license = pkg["license"]
            cargo_deps = data.get("dependencies", {})
            if isinstance(cargo_deps, dict):
                for dep_name in cargo_deps:
                    _add_unique(deps, dep_name.lower())
        except (tomllib.TOMLDecodeError, UnicodeDecodeError, OSError) as exc:
            notes.append(f"Failed to parse Cargo.toml: {exc}")

    # 6. Go: go.mod
    gomod_path = root / "go.mod"
    if gomod_path.is_file():
        manifests.append("go.mod")
        _add_unique(languages, "go")
        _add_unique(package_managers, "go")
        try:
            content = gomod_path.read_text(encoding="utf-8", errors="ignore")
            if match := re.search(r"^go\s+([0-9]+\.[0-9]+(?:\.[0-9]+)?)", content, re.MULTILINE):
                runtime_versions["go"] = f">={match.group(1)}"
        except OSError:
            pass

    # 6b. C/C++: CMakeLists.txt
    cmake_path = root / "CMakeLists.txt"
    if cmake_path.is_file():
        manifests.append("CMakeLists.txt")
        _add_unique(languages, "cpp")
        _add_unique(package_managers, "cmake")
        try:
            cmake_txt = cmake_path.read_text(encoding="utf-8", errors="ignore")
            if std_match := re.search(r"CMAKE_CXX_STANDARD\s+(\d+)", cmake_txt):
                runtime_versions["cpp"] = f"C++{std_match.group(1)}"
        except OSError:
            pass

    # 6c. C# / .NET: *.csproj
    csproj_files = sorted(root.glob("*.csproj"))
    if csproj_files:
        first_csproj = csproj_files[0]
        manifests.append(first_csproj.name)
        _add_unique(languages, "csharp")
        _add_unique(package_managers, "dotnet")
        try:
            cs_txt = first_csproj.read_text(encoding="utf-8", errors="ignore")
            if tfm := re.search(r"<TargetFramework>([^<]+)</TargetFramework>", cs_txt):
                runtime_versions["dotnet"] = tfm.group(1).strip()
            for pkg_ref in re.findall(r'<PackageReference\s+Include="([^"]+)"', cs_txt):
                _add_unique(deps, pkg_ref.strip().lower())
        except OSError:
            pass

    # 7. Docker / Container presence
    docker_manifests = [
        name
        for name in (
            "Dockerfile",
            "compose.yaml",
            "compose.yml",
            "docker-compose.yaml",
            "docker-compose.yml",
        )
        if (root / name).is_file()
    ]
    if docker_manifests:
        manifests.append(docker_manifests[0])
        notes.append("Containerized workflow detected (Docker).")

    # 8. License fallback from LICENSE file
    if not project_license:
        project_license = _detect_license_from_file(root)

    # 9. Empty project note
    if not manifests:
        notes.append("No standard project manifests found (greenfield or non-standard workspace).")

    # Record active python runtime if python project has no explicit constraint
    if "python" in languages and "python" not in runtime_versions:
        runtime_versions["python"] = f"detected:{platform.python_version()}"

    installed_tools, missing_tools = probe_installed_tools(
        extra_tools=probe_tools,
        include_defaults=include_default_tools,
        workspace_root=root,
    )

    return ProjectProfile(
        root_path=str(root),
        languages=languages,
        runtime_versions=runtime_versions,
        package_managers=package_managers,
        frameworks_and_deps=deps[:60],
        project_license=project_license,
        hardware=detect_hardware(probe_gpu=probe_gpu),
        installed_tools=installed_tools,
        missing_probed_tools=missing_tools,
        detected_manifests=manifests,
        notes=notes,
    )
