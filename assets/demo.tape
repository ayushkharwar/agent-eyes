# VHS tape (https://github.com/charmbracelet/vhs) that reproduces the terminal demo.
# The committed assets/demo.gif was rendered offline by tools/render_demo.py from
# deterministic fixtures because VHS is not installed on the build machine.
# This tape runs the real CLI live; timings and outputs will differ from the fixture GIF.
Output assets/demo-vhs.gif

Set FontFamily "JetBrainsMono Nerd Font"
Set FontSize 15
Set Width 1040
Set Height 640
Set Padding 14
Set TypingSpeed 55ms
Set Theme "Catppuccin Mocha"
Set LoopOffset 20%

Hide
Type "clear"
Enter
Show

Type "python3 extract.py https://x.com/trending_repos/status/2137156988572197079 --card --trace"
Enter
Sleep 5s

Hide
Type "clear"
Enter
Show
Type "python3 extract.py https://x.com/trending_repos/status/2137156988572197079 --pretty | head -n 11"
Enter
Sleep 3s

Hide
Type "clear"
Enter
Show
Type "python3 extract.py https://www.youtube.com/watch?v=dQw4w9WgXcQ --card"
Enter
Sleep 4s
