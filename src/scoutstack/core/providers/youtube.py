"""Zero-API-key YouTube radar discovery and batch transcript retrieval."""

from __future__ import annotations

import asyncio
import html
import re
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import parse_qs, urlparse

import httpx
import yt_dlp
from youtube_transcript_api import YouTubeTranscriptApi

from scoutstack.core.cache import LocalCache
from scoutstack.core.config import USER_AGENT, Settings
from scoutstack.core.gemini import GeminiAnalyzer
from scoutstack.core.models import (
    BatchTranscriptResult,
    TranscriptSnippet,
    VideoCandidate,
    VideoTranscriptResult,
    YouTubeRadarResult,
)
from scoutstack.core.scoring import (
    aggregate_links,
    build_timestamp_url,
    extract_links_from_text,
    score_video_signal,
)

_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YOUTUBE_SHORT_HOSTS = frozenset({"youtu.be", "www.youtu.be"})
_YOUTUBE_HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"})


def parse_video_id(url_or_id: str) -> str:
    """Extract an 11-character YouTube video ID from a URL or bare ID."""
    candidate = url_or_id.strip()
    if _VIDEO_ID_RE.match(candidate):
        return candidate

    parsed = urlparse(candidate)
    host = (parsed.hostname or "").lower()
    if host in _YOUTUBE_SHORT_HOSTS:
        seg = parsed.path.strip("/").split("/")[0]
        if _VIDEO_ID_RE.match(seg):
            return seg
    if host in _YOUTUBE_HOSTS:
        qs = parse_qs(parsed.query)
        if "v" in qs and _VIDEO_ID_RE.match(qs["v"][0]):
            return qs["v"][0]
        parts = [p for p in parsed.path.split("/") if p]
        if (
            len(parts) >= 2
            and parts[0] in {"shorts", "embed", "live", "v"}
            and _VIDEO_ID_RE.match(parts[1])
        ):
            return parts[1]

    raise ValueError(f"Could not extract a valid YouTube video ID from: {url_or_id!r}")


def _format_upload_date(raw: str | None) -> tuple[str | None, datetime | None]:
    if not raw or len(raw) != 8 or not raw.isdigit():
        return None, None
    try:
        dt = datetime(int(raw[0:4]), int(raw[4:6]), int(raw[6:8]), tzinfo=UTC)
        return dt.strftime("%Y-%m-%d"), dt
    except ValueError:
        return None, None


def _run_ytdlp_flat_search(
    query: str,
    fetch_count: int,
    *,
    timeout_seconds: float = 15.0,
) -> list[dict[str, Any]]:
    """Fast flat search to get video IDs and durations without fetching every page sequentially."""
    ydl_opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "ignoreerrors": True,
        "extract_flat": "in_playlist",
        "socket_timeout": max(2, int(timeout_seconds)),
        "noplaylist": True,
    }
    search_expr = f"ytsearch{fetch_count}:{query}"
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(search_expr, download=False)
    if not isinstance(info, dict):
        return []
    entries = info.get("entries") or []
    return [entry for entry in entries if isinstance(entry, dict) and entry.get("id")]


def _fetch_single_video_info(
    video_id: str,
    *,
    timeout_seconds: float = 15.0,
) -> dict[str, Any] | None:
    """Fetch full metadata (description, upload_date, likes, views) for a single video."""
    ydl_opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "ignoreerrors": True,
        "socket_timeout": max(2, int(timeout_seconds)),
    }
    url = f"https://www.youtube.com/watch?v={video_id}"
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)
    return info if isinstance(info, dict) and info.get("id") else None


async def _run_ytdlp_search(
    query: str,
    fetch_count: int,
    *,
    min_duration_seconds: int,
    max_duration_seconds: int,
    max_concurrency: int,
    timeout_seconds: float = 15.0,
) -> tuple[list[dict[str, Any]], int, int, list[str]]:
    """Two-phase search: flat search + duration pre-filter + parallel metadata enrichment."""
    warnings: list[str] = []
    try:
        flat_entries = await asyncio.to_thread(
            _run_ytdlp_flat_search,
            query,
            fetch_count,
            timeout_seconds=timeout_seconds,
        )
    except Exception as exc:
        warnings.append(f"YouTube search extraction failed: {exc}")
        return [], 0, 0, warnings

    total_scanned = len(flat_entries)
    pre_filtered = 0
    candidate_ids: list[str] = []

    for entry in flat_entries:
        vid = str(entry.get("id") or "")
        if not vid:
            continue
        dur = entry.get("duration")
        if isinstance(dur, (int, float)) and (
            dur < min_duration_seconds or dur > max_duration_seconds
        ):
            pre_filtered += 1
            continue
        candidate_ids.append(vid)

    sem = asyncio.Semaphore(max(1, max_concurrency))
    failed_count = 0

    async def _enrich(vid: str) -> dict[str, Any] | None:
        nonlocal failed_count
        async with sem:
            try:
                return await asyncio.to_thread(
                    _fetch_single_video_info,
                    vid,
                    timeout_seconds=timeout_seconds,
                )
            except Exception:
                failed_count += 1
                return None

    enriched_raw = await asyncio.gather(*(_enrich(vid) for vid in candidate_ids))
    enriched = [item for item in enriched_raw if item is not None]
    if failed_count > 0:
        warnings.append(
            f"Metadata enrichment failed for {failed_count}/{len(candidate_ids)} YouTube candidate(s)."
        )
    return enriched, total_scanned, pre_filtered, warnings


async def search_youtube_radar(
    query: str,
    *,
    settings: Settings,
    cache: LocalCache,
    max_results: int = 12,
    window_days: int = 180,
    min_duration_seconds: int = 90,
    max_duration_seconds: int = 5400,
    sort_by: str = "signal_score",
) -> YouTubeRadarResult:
    """Search YouTube for recent technical videos, filter clickbait, and extract technical links."""
    clamped_max = max(1, min(30, max_results))
    cache_key = (
        f"{query.strip().lower()}|n={clamped_max}|d={window_days}|"
        f"min={min_duration_seconds}|max={max_duration_seconds}|sort={sort_by}"
    )

    cached = cache.get_json("yt_search", cache_key)
    if cached is not None:
        result = YouTubeRadarResult.model_validate(cached)
        result.cached = True
        return result

    # Over-fetch slightly so filtering Shorts/old videos still leaves enough strong candidates
    fetch_count = min(35, max(clamped_max + 6, int(clamped_max * 1.5)))
    raw_entries, total_scanned, filtered_out, search_warnings = await _run_ytdlp_search(
        query,
        fetch_count,
        min_duration_seconds=min_duration_seconds,
        max_duration_seconds=max_duration_seconds,
        max_concurrency=settings.max_concurrency,
        timeout_seconds=settings.http_timeout_seconds,
    )

    cutoff = datetime.now(UTC) - timedelta(days=max(1, window_days))
    candidates: list[VideoCandidate] = []

    for entry in raw_entries:
        vid = str(entry.get("id", ""))
        if not vid:
            continue
        duration = entry.get("duration")
        if isinstance(duration, (int, float)):
            duration_int = int(duration)
            if duration_int < min_duration_seconds or duration_int > max_duration_seconds:
                filtered_out += 1
                continue
        else:
            duration_int = None

        upload_iso, upload_dt = _format_upload_date(entry.get("upload_date"))
        if upload_dt is not None and upload_dt < cutoff:
            filtered_out += 1
            continue

        title = str(entry.get("title") or "")
        description = str(entry.get("description") or "")
        channel = str(entry.get("channel") or entry.get("uploader") or "Unknown")
        view_count = (
            int(entry["view_count"]) if isinstance(entry.get("view_count"), (int, float)) else None
        )
        like_count = (
            int(entry["like_count"]) if isinstance(entry.get("like_count"), (int, float)) else None
        )

        links = extract_links_from_text(description, video_id=vid)
        signal_score, reasons = score_video_signal(
            title=title,
            description=description,
            extracted_links=links,
            duration_seconds=duration_int,
            view_count=view_count,
            like_count=like_count,
            query=query,
        )

        candidates.append(
            VideoCandidate(
                video_id=vid,
                title=title,
                url=f"https://www.youtube.com/watch?v={vid}",
                channel=channel,
                upload_date=upload_iso,
                duration_seconds=duration_int,
                view_count=view_count,
                like_count=like_count,
                description_excerpt=description[:420].strip(),
                extracted_links=links,
                signal_score=signal_score,
                score_reasons=reasons,
            )
        )

    if sort_by == "views":
        candidates.sort(key=lambda v: (-(v.view_count or 0), -v.signal_score))
    elif sort_by == "recent":
        candidates.sort(key=lambda v: (v.upload_date or "", v.signal_score), reverse=True)
    else:
        candidates.sort(key=lambda v: (-v.signal_score, -(v.view_count or 0)))

    selected = candidates[:clamped_max]
    top_links = aggregate_links([v.extracted_links for v in selected])

    result = YouTubeRadarResult(
        query=query,
        window_days=window_days,
        total_scanned=total_scanned,
        filtered_out=filtered_out,
        videos=selected,
        top_links=top_links,
        cached=False,
        warnings=search_warnings,
    )
    if raw_entries and not search_warnings:
        cache.set_json(
            "yt_search",
            cache_key,
            result.model_dump(mode="json"),
            ttl_seconds=settings.search_cache_ttl_seconds,
        )
    return result


def _normalize_snippet_item(video_id: str, item: Any) -> TranscriptSnippet:
    if isinstance(item, dict):
        start = float(item.get("start", 0.0))
        duration = float(item.get("duration", 0.0))
        text = str(item.get("text", "")).replace("\n", " ").strip()
    else:
        start = float(getattr(item, "start", 0.0))
        duration = float(getattr(item, "duration", 0.0))
        text = str(getattr(item, "text", "")).replace("\n", " ").strip()
    return TranscriptSnippet(
        start=round(start, 2),
        duration=round(duration, 2),
        text=text,
        timestamp_url=build_timestamp_url(video_id, start),
    )


_VTT_CUE_RE = re.compile(
    r"(?:(\d+):)?(\d{2}):(\d{2})\.(\d{3})\s*-->\s*(?:(\d+):)?(\d{2}):(\d{2})\.(\d{3})"
)
_VTT_TAG_RE = re.compile(r"<[^>]+>")


def _parse_json3_subtitles(video_id: str, payload: dict[str, Any]) -> list[TranscriptSnippet]:
    snippets: list[TranscriptSnippet] = []
    for event in payload.get("events") or []:
        if not isinstance(event, dict):
            continue
        segs = event.get("segs")
        if not isinstance(segs, list):
            continue
        text = "".join(str(seg.get("utf8", "")) for seg in segs if isinstance(seg, dict))
        text = html.unescape(text).replace("\n", " ").strip()
        if not text:
            continue
        start = float(event.get("tStartMs", 0)) / 1000.0
        duration = float(event.get("dDurationMs", 0)) / 1000.0
        snippets.append(
            TranscriptSnippet(
                start=round(start, 2),
                duration=round(duration, 2),
                text=text,
                timestamp_url=build_timestamp_url(video_id, start),
            )
        )
    return snippets


def _parse_vtt_subtitles(video_id: str, vtt_text: str) -> list[TranscriptSnippet]:
    snippets: list[TranscriptSnippet] = []
    blocks = re.split(r"\r?\n\r?\n", vtt_text)
    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        match = None
        text_start_idx = 0
        for idx, line in enumerate(lines):
            m = _VTT_CUE_RE.search(line)
            if m:
                match = m
                text_start_idx = idx + 1
                break
        if match is None or text_start_idx >= len(lines):
            continue

        h1 = int(match.group(1) or 0)
        m1, s1, ms1 = int(match.group(2)), int(match.group(3)), int(match.group(4))
        h2 = int(match.group(5) or 0)
        m2, s2, ms2 = int(match.group(6)), int(match.group(7)), int(match.group(8))
        start = h1 * 3600 + m1 * 60 + s1 + ms1 / 1000.0
        end = h2 * 3600 + m2 * 60 + s2 + ms2 / 1000.0

        raw_text = " ".join(lines[text_start_idx:])
        clean_text = html.unescape(_VTT_TAG_RE.sub("", raw_text)).strip()
        if not clean_text:
            continue
        if snippets and snippets[-1].text == clean_text:
            continue
        snippets.append(
            TranscriptSnippet(
                start=round(start, 2),
                duration=round(max(0.0, end - start), 2),
                text=clean_text,
                timestamp_url=build_timestamp_url(video_id, start),
            )
        )
    return snippets


def _pick_supported_track(tracks: list[Any]) -> dict[str, Any] | None:
    valid = [t for t in tracks if isinstance(t, dict) and t.get("url")]
    track = next((t for t in valid if t.get("ext") == "json3"), None)
    if track is None:
        track = next((t for t in valid if t.get("ext") == "vtt"), None)
    return track


def _fetch_transcript_via_ytdlp_sync(
    video_id: str,
    preferred_languages: list[str],
    *,
    timeout_seconds: float = 15.0,
) -> tuple[str | None, list[TranscriptSnippet]]:
    """Fallback transcript fetcher using yt-dlp subtitle metadata (json3/vtt in memory)."""
    ydl_opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "socket_timeout": max(2, int(timeout_seconds)),
    }
    url = f"https://www.youtube.com/watch?v={video_id}"
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not isinstance(info, dict):
        raise RuntimeError("yt-dlp returned empty video metadata.")

    chosen_lang: str | None = None
    track: dict[str, Any] | None = None
    for bucket_name in ("subtitles", "automatic_captions"):
        bucket = info.get(bucket_name)
        if not isinstance(bucket, dict) or not bucket:
            continue
        for lang in preferred_languages:
            raw_tracks = bucket.get(lang)
            if isinstance(raw_tracks, list):
                candidate_track = _pick_supported_track(raw_tracks)
                if candidate_track is not None:
                    chosen_lang = lang
                    track = candidate_track
                    break
        if track is not None:
            break
        for fallback_lang, raw_tracks in bucket.items():
            if isinstance(raw_tracks, list):
                candidate_track = _pick_supported_track(raw_tracks)
                if candidate_track is not None:
                    chosen_lang = str(fallback_lang)
                    track = candidate_track
                    break
        if track is not None:
            break

    if track is None:
        raise RuntimeError("No supported json3/vtt subtitle track found via yt-dlp.")

    resp = httpx.get(
        str(track["url"]),
        headers={"User-Agent": USER_AGENT},
        timeout=max(2.0, float(timeout_seconds)),
        follow_redirects=True,
    )
    resp.raise_for_status()

    if track.get("ext") == "json3":
        snippets = _parse_json3_subtitles(video_id, resp.json())
    else:
        snippets = _parse_vtt_subtitles(video_id, resp.text)

    if not snippets:
        raise RuntimeError("Subtitle track downloaded via yt-dlp contained no text.")
    return chosen_lang, snippets


def _fetch_transcript_sync(
    video_id: str,
    preferred_languages: list[str],
) -> tuple[str | None, list[TranscriptSnippet]]:
    api = YouTubeTranscriptApi()
    transcript_list = api.list(video_id)

    chosen = None
    try:
        chosen = transcript_list.find_transcript(preferred_languages)
    except Exception:
        # Fallback to first available transcript (manual preferred over generated)
        available = list(transcript_list)
        if available:
            manual = [t for t in available if not getattr(t, "is_generated", True)]
            chosen = manual[0] if manual else available[0]

    if chosen is None:
        raise RuntimeError("No transcripts available for this video.")

    raw_fetched = chosen.fetch()
    lang_code = getattr(chosen, "language_code", None)
    snippets = [_normalize_snippet_item(video_id, item) for item in raw_fetched]
    snippets = [s for s in snippets if s.text]
    return lang_code, snippets


def _filter_snippets(
    snippets: list[TranscriptSnippet],
    keyword_filter: str | None,
    max_snippets: int,
) -> list[TranscriptSnippet]:
    if not keyword_filter:
        return snippets[:max_snippets]

    terms = [t.lower() for t in keyword_filter.split() if t.strip()]
    if not terms:
        return snippets[:max_snippets]

    matched_indices: set[int] = set()
    for idx, snip in enumerate(snippets):
        lower_text = snip.text.lower()
        if any(term in lower_text for term in terms):
            for neighbor in range(max(0, idx - 1), min(len(snippets), idx + 2)):
                matched_indices.add(neighbor)

    if not matched_indices:
        return snippets[: min(25, max_snippets)]

    ordered = [snippets[i] for i in sorted(matched_indices)]
    return ordered[:max_snippets]


async def fetch_transcripts_batch(
    video_ids_or_urls: list[str],
    *,
    settings: Settings,
    cache: LocalCache,
    gemini: GeminiAnalyzer | None = None,
    preferred_languages: list[str] | None = None,
    keyword_filter: str | None = None,
    max_snippets_per_video: int = 120,
    use_gemini_digest: bool = True,
    topic_context: str | None = None,
) -> BatchTranscriptResult:
    """Fetch transcripts for multiple videos in parallel with SQLite caching and optional Gemini digest."""
    langs = preferred_languages or ["en", "pt", "pt-BR", "es"]
    semaphore = asyncio.Semaphore(max(1, settings.max_concurrency))
    should_digest = bool(use_gemini_digest and gemini is not None and gemini.available)

    async def _process_one(raw_ref: str) -> VideoTranscriptResult:
        try:
            video_id = parse_video_id(raw_ref)
        except ValueError as exc:
            return VideoTranscriptResult(
                video_id=raw_ref,
                url=raw_ref,
                source="error",
                error=str(exc),
            )

        url = f"https://www.youtube.com/watch?v={video_id}"
        async with semaphore:
            cached_rec = cache.get_transcript(video_id)
            source: Literal["cache", "youtube-transcript-api", "yt-dlp", "error"]
            if cached_rec is not None:
                all_snippets = [TranscriptSnippet.model_validate(s) for s in cached_rec["snippets"]]
                lang = cached_rec.get("language")
                source = "cache"
            else:
                try:
                    lang, all_snippets = await asyncio.to_thread(
                        _fetch_transcript_sync, video_id, langs
                    )
                    source = "youtube-transcript-api"
                except Exception as primary_exc:
                    try:
                        lang, all_snippets = await asyncio.to_thread(
                            _fetch_transcript_via_ytdlp_sync,
                            video_id,
                            langs,
                            timeout_seconds=settings.http_timeout_seconds,
                        )
                        source = "yt-dlp"
                    except Exception as fallback_exc:
                        return VideoTranscriptResult(
                            video_id=video_id,
                            url=url,
                            source="error",
                            error=f"Transcript unavailable (primary: {primary_exc}; yt-dlp fallback: {fallback_exc})",
                        )
                cache.set_transcript(
                    video_id=video_id,
                    language=lang,
                    source=source,
                    snippets=[s.model_dump(mode="json") for s in all_snippets],
                    ttl_seconds=settings.transcript_cache_ttl_seconds,
                )

            digest = None
            digest_warning: str | None = None
            if should_digest and gemini is not None:
                try:
                    digest = await gemini.digest_transcript(
                        video_id=video_id,
                        snippets=all_snippets,
                        topic_context=topic_context,
                    )
                except Exception as exc:
                    digest = None
                    digest_warning = f"Gemini pre-digestion failed (returning raw snippets): {exc}"

            # When Gemini digest succeeded, return fewer raw snippets to preserve agent context window
            effective_cap = (
                min(20, max_snippets_per_video) if digest is not None else max_snippets_per_video
            )
            trimmed = _filter_snippets(all_snippets, keyword_filter, effective_cap)

            return VideoTranscriptResult(
                video_id=video_id,
                url=url,
                language=lang,
                source=source,
                digest_warning=digest_warning,
                snippet_count=len(all_snippets),
                snippets=trimmed,
                digest=digest,
            )

    results = await asyncio.gather(*(_process_one(ref) for ref in video_ids_or_urls))
    succeeded = sum(1 for r in results if r.source != "error")
    failed = len(results) - succeeded

    return BatchTranscriptResult(
        requested=len(video_ids_or_urls),
        succeeded=succeeded,
        failed=failed,
        used_gemini_digest=should_digest and any(r.digest is not None for r in results),
        results=results,
    )
