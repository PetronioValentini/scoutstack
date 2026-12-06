# Charmbracelet VHS tape to generate a crisp terminal demo GIF for README.md.
# Install VHS (https://github.com/charmbracelet/vhs) and run:
#   vhs assets/demo.tape

Output assets/demo.gif

Set Shell "bash"
Set FontSize 15
Set Width 1100
Set Height 640
Set Padding 20
Set Theme "Catppuccin Mocha"
Set TypingSpeed 40ms

Type "# 1. Check detected hardware, workspace profile & optional upgrades"
Enter
Sleep 600ms

Type "uv run scoutstack doctor"
Enter
Sleep 3s

Type "# 2. Install bundled Agent Skills (scoutstack-radar + scoutstack-architect)"
Enter
Sleep 600ms

Type "uv run scoutstack install-skills --target agents"
Enter
Sleep 2.5s

Type "# 3. Ready to plug into Claude Code, Cursor, Antigravity, or Codex via uvx!"
Enter
Sleep 2s
