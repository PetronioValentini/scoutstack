# Charmbracelet VHS tape to generate a crisp terminal demo GIF for README.md.
# Run from the repository root with VHS (`vhs assets/demo.tape`) when `uv` is on PATH.

Output assets/demo.gif

Set Shell "bash"
Set FontSize 15
Set Width 1100
Set Height 650
Set Padding 22
Set Margin 10
Set MarginFill "#181825"
Set BorderRadius 10
Set WindowBar Colorful
Set Theme "Catppuccin Mocha"
Set TypingSpeed 35ms
Set Framerate 24

# Warm up uvx scoutstack and prepare a clean sample workspace off-camera
Hide
Type `rm -rf /tmp/my-project && mkdir -p /tmp/my-project && cp pyproject.toml /tmp/my-project/pyproject.toml && cd /tmp/my-project`
Enter
Type `uvx scoutstack --version >/dev/null 2>&1 && printf 'SCOUT''STACK_OK\n'`
Enter
Wait+Screen@90s /SCOUTSTACK_OK/
Type `export PS1='\[\e[1;36m\]~/my-project\[\e[0m\] \[\e[1;32m\]$\[\e[0m\] ' && clear`
Enter
Sleep 1s
Show

Sleep 600ms
Type "# 1. Inspect local stack, hardware, bundled skills & optional upgrades"
Enter
Sleep 400ms
Type "uvx scoutstack doctor"
Enter
Wait+Screen@30s /HF_TOKEN/
Sleep 3s

Type "# 2. Install bundled Agent Skills (scoutstack-radar + scoutstack-architect)"
Enter
Sleep 400ms
Type "uvx scoutstack install-skills --target all"
Enter
Wait+Screen@30s /\.agents\/skills\/scoutstack-radar/
Sleep 3.5s

Type "# 3. Plug 'uvx scoutstack' into Claude Code, Cursor, Antigravity, or Codex!"
Enter
Sleep 3s
