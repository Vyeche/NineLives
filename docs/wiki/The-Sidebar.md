# The sidebar

Every tab is two lines, with names and folders lined up in one column:
```
 12 ◐ Fix the login bug          number, status, name (long names end in …)
    ✳ alpha/proj-one      3m     agent, last two folders, how long it has been in this state
 13   webapp                     a name that is its folder's name…
      code/                      …gets only the folder it sits in underneath, not code/webapp again
```
Each tab has one strong signal: its status icon (and its name). Everything else is quiet: the
number, the folder line (folder, branch and time) and the agent mark are in a quieter shade of the
tab's own colour (kept just above 4.5:1 for text and 3:1 for marks in both themes), so the names read
first and a ⚠ or a ✓ stands out at a glance.
- **Name:** the tab's title (Claude's task, omp's title), or the folder name for a plain shell (also one whose title is just `bash`, as for a shell without kitty's shell integration, unless you named the tab that). Claude's `✳` prefix is dropped: the status slot already says that. Rename with **Ctrl+Shift+R**. A running command's tab shows only its program and subcommand (`git push`, not `git push origin main`): see [below](#commands-in-tab-names).
- **Number:** what **Alt+1…9** goes to (and what the search box finds by number), in a quiet grey.
- **Agent:** under the status icon, a small quiet mark says which agent runs in the tab: `✳` Claude, `π` omp, two letters for others (`oc` opencode, `cx` codex, `gm` gemini, `ai` aider). A plain shell has none.
- **Folder:** the last two folders, with `~` for home; cut at the start with `…` if long. When the tab's name is already the folder's name (a plain shell, or an agent named after its project), the line shows only the folder it sits in, ending in `/`: `webapp` over `code/`, not over `code/webapp` again. A name cut short with `…` keeps the whole folder under it, so two long names that start alike still differ. The tooltip (right-click) and the search box still have the whole folder. In a git repo on a branch other than `main`/`master`, the branch follows in the folder's colour: `code/api ⌥ fix-parser` (a branch only fits whole or with at least a few letters; otherwise it is left out).
- **Time** (`3m`, `1h05`): how long the tab has been working, waiting or finished. It appears after one minute, and counts from when the sidebar first saw that state, so it starts again after a kitty restart.

## Commands in tab names
While a command runs, kitty's shell integration names the tab after the whole command line, and a
command line can hold a password or a token (`mysql -p…`, `curl -H "Authorization: …"`,
`export TOKEN=…`). So the sidebar, the search box (Ctrl+Shift+Space) and `kitty-relaunch.sh --status`
show only the program and its subcommand:

| Command line | Tab name |
| --- | --- |
| `git push origin main` | `git push` |
| `cd app && npm run build -- --token=…` | `npm run build` (a chain: its last command) |
| `cat log \| grep error` | `cat` (a pipe: its first command) |
| `API_KEY=… docker compose up -d` | `docker compose up` (`VAR=value` is never shown) |
| `sudo -u db psql -c "…"` | `psql` (sudo, env, time, timeout, … are skipped) |
| `python3 -m pytest -k …` / `python3 scripts/check.py …` | `python3 -m pytest` / `python3 check.py` |
| `node -e "…"`, `bash -c "…"` | `node`, `bash` (code is never shown) |
| `mysql -u root -p…`, `ssh me@host`, `echo …` | `mysql`, `ssh`, `echo` |

The word after the program is shown only for programs whose next word is a subcommand, or a target,
task or script name a project defines (git, npm, docker, make, cargo, kubectl, …; not pytest, code or
cmake, whose next word is a path), and only if it looks like one (lowercase letters, digits, `-`, `_`);
after `run` (npm, uv, poetry, …) and `compose` (docker, podman) one more (`docker run` stops there: an
image name follows). The one argument shown is a script's file name after an interpreter
(`python3 check.py`): it is what tells those tabs apart. Quoted text is never read as a `;`, `&&` or `|`,
and a word that isn't a program's name (a quoted string with spaces, a `$VAR`) never shows as one:
`watch 'kubectl get pods'` is named `kubectl get`, `timeout 5 '…'` just `timeout`. Searching finds tabs
by that short name, never by an argument.

Names programs set themselves stay as they are (Claude's `✳ Fix the login bug`, omp's spinner and task),
so do names you give a tab (Ctrl+Shift+R) or a window, and an idle shell's folder. NineLives tells them
apart by comparing the title with the command line the shell reported to kitty when the command
started (`config/command_title.py` has the details). The search box and the sidebar use the same rule.

To see whole command lines again: `kitty-commands full`, or **Full commands in tab names** in the
settings list (Ctrl+Shift+F2); `kitty-commands short` goes back. It applies at once.

The limits: NineLives doesn't change kitty's own titles or messages. kitty's OS-window title (the
taskbar, Alt+Tab, the window's title bar) still shows the whole command line of the active tab while
it runs, and so does kitty's desktop notification when a command of 15 s or more finishes in a tab
you aren't looking at (`notify_on_cmd_finish` in `kitty.conf`). A secret typed as the command itself
(pasted at the prompt by mistake) is the program's name and shows. A remote shell that sets the title
to the command without reporting it to kitty (no kitty shell integration there) shows it whole.

## Search field and buttons
The top of the sidebar has a search field and a few buttons, like Warp's:
```
 [ Search tabs      ] [⚠1] [⚙] [+]
```
The field and the buttons are filled chips that stand on a half row above and below (half blocks in
their own colour), so each looks about two rows tall and its words sit in the middle. Their fills
stand at least 2.2:1 apart from the sidebar (more where the words still read at 4.5:1 on them):
kitty's `text_fg_override_threshold` (2:1 in NineLives' `kitty.conf`) would recolour half blocks that
stood out less. The three rows need `tab_title_max_lines 3` in `kitty.conf`; a kitty that hasn't
read that yet draws the one-row buttons.
- **Search tabs**: click the field and type: the words show in the field with a block caret after
  them (the field keeps its size, turns a shade nearer the sidebar and gets a thin accent line
  under the words), and **Enter** opens the search box (the same
  box as **Ctrl+Shift+Space**) with them already typed in, so it lists only the tabs that match (there, ↑/↓ choose and **Enter**
  goes to the tab).
  **Enter** on an empty field opens it as before. **Backspace** deletes, **Ctrl+W** a word, **Ctrl+U**
  everything; **Esc** (or **Ctrl+C**), a click anywhere else, another tab, another window, or 30
  seconds without a key put the button back. While you type there, no key reaches the terminal under
  it: a kitty shortcut (Ctrl+Tab, Ctrl+Shift+T …) still runs and puts the button back, a paste
  (**Ctrl+Shift+V**) goes into the field, and shortcuts that would type into the terminal, and any
  other key, are dropped.
- **⚠1**: appears only while tabs are waiting for you (an amber chip, with how many); click it to go to the
  next one (same as **Ctrl+Alt+U**). With nothing waiting the row is the field, **⚙** and **+**.
- **●**: [talk instead of typing](Voice-Input) (same as **Ctrl+Alt+V**); only there with voice input on.
  While it listens it is a **■** in the accent colour and the field says *Listening…*: click it to stop.
- **⚙**: the [NineLives settings](Commands-and-Switches#the-settings-list) (same as **Ctrl+Shift+F2**).
- **+**: a new tab in the current folder.
- **×** at the right end of the tab you're on closes it (it asks first if something is running).

A button lights up in the accent colour while you hold it down. There is no hover look: kitty 0.51
sends the tab bar no mouse moves (only while a tab is dragged or text in it is selected) and has no
way to ask where the pointer is, so nothing can change as the mouse passes over (kitty does show a
hand pointer there). For the same reason only the current tab has a ×.

## Space between tabs
Each tab is a card a shade lighter than the sidebar, and a blank row in the sidebar's colour keeps
the cards apart. kitty leaves that row between tabs while they all fit with it, and drops all of
them when they don't. Then each tab other than the one you're on gives up its folder line to the
gap, so every tab is still a card with space under it, in the same two rows (as many tabs fit as
before, and clicks and **Alt+N** go where they did). The search row moves onto the sidebar's colour
too, so the first tab doesn't run into it. The tab you're on keeps its folder line: its accent fill
sets it apart, and it shows where you are. It gets a third, blank row as its gap, so it doesn't run
into the tab under it, whenever the sidebar has a row to spare (no tab is ever hidden for it; a row freed later, say by
turning quests off, gives it one at the next redraw). Like
the space between tabs, it comes before the cat's floor: Nine sits a size smaller for it, or small
by **+ New tab** when even her smallest size doesn't leave the row. The other tabs' folder, agent and
branch are on their tooltip (right-click a tab).

There is no line under the tabs. A line in the sidebar's colour would look like a thin gap, but
kitty's `text_fg_override_threshold` (2:1 in NineLives' `kitty.conf`) recolours an underline that
stands out less than 2:1 from its cell, so on a card it would come out as a light grey line.

The cat on the sidebar's floor never costs those blank rows: when they and the cat don't both fit,
the cat sits small at the end of **+ New tab** instead. It takes the floor without them only when
kitty would drop them anyway.

## What the marks mean (right-click a tab)
**Right-click** a tab to see what its marks mean, in plain words, over the rows below it (above it
when those rows run into Nine on the floor, so she doesn't hide its words): its number
(and the **Alt+N** that goes there), its status (`⚠ needs you: Claude is waiting for your answer`,
`◐ working`, `✓ finished`, `✗ failed`, `•` new output), the agent mark (`✳` Claude, `π` omp, …), its
folder, a git branch other than main (`⌥`) and the time at the right (how long it has been working or
waiting). Only the marks that tab shows are listed. Any click or key, or 12 seconds, puts it away.
It's a right-click and not a hover because kitty 0.51 tells NineLives nothing while the pointer only
moves over the sidebar (see above); kitty itself does nothing with a right-click on a tab.

## Give a tab a colour
**Right-click** a tab and click one of the dots at the bottom of its tooltip: red, yellow, green, teal,
blue, purple or pink. The tab gets a stripe of that colour at its left edge and its number turns the
same colour, so you can group a project's tabs or find "that one" at a glance. `✓` marks the colour a
tab has now; `○` takes it off. The tab you're on keeps its own background and shows just the stripe.

![Tabs with coloured stripes and numbers in the dark and the light theme, and the row of dots under a tab's tooltip that sets them](https://raw.githubusercontent.com/Vyeche/NineLives/main/docs/images/tab-colours.png)

The colour stays with the tab when you drag it and when NineLives restarts kitty
(`kitty-relaunch.sh`); closing the tab forgets it. Each colour is made a little lighter or darker to
suit the theme, so it stays easy to read in light and dark. There is no orange: that is the current
tab's colour in the dark theme.

**Right-click Nine** (the cat, or its face at the end of **+ New tab**) for its menu, drawn the same
way next to it: Say something, Talks, Meows, Eyes follow mouse, Size, Nine is she / he, Hide Nine and
All cat settings…, each showing its value now with a ✓. A click on a value does it and closes the
menu; ↑/↓, ←/→ and Enter work too; Esc or a click elsewhere closes it. See [The cat](The-Cat).

![Clicking + opens a fifth tab, clicking its × closes it, then clicking tab 3 and tab 2 switches to them while the hint line under New tab says Alt+3 also gets here; Nine sits on the floor below](https://raw.githubusercontent.com/Vyeche/NineLives/main/docs/images/gifs/buttons.gif)

In a narrow window or with a big font kitty makes the sidebar narrower (it never takes more than a
third of the window), and the row makes room for its buttons: the field's words get shorter
(`Search`, `Find`, then none), then the chips get narrower, while `⚠1`, `⚙` and `+` stay whole and
clickable, `+` always above the `×` and in line with the times. Words are never cut in half: **+ New
tab** shortens to `+ New` and `+`, and the quest line under it drops its words before its key
(`Ctrl+Shift+H  history`, then `Ctrl+Shift+H`, then just `★8`). Long tab names and folders end in `…`.

Clicking a button doesn't earn that shortcut's quest badge: the quests teach the keys.
`kitty-buttons off` hides the row and the ×, `kitty-buttons on` brings them back.

## Status
![Every state at once in the dark theme: spinning blue icons for a running build, omp and Claude, 1m elapsed on the working tabs, a red ✗ for a failed deploy; then one tab finishes with a sparkle that lands on a green check, a notes tab gets a dot for new output, and another tab turns into a blinking amber block and ⚠1 appears in the search row while Nine, sitting on the floor under the tabs, looks up startled](https://raw.githubusercontent.com/Vyeche/NineLives/main/docs/images/gifs/status.gif)

The same in the light theme:

![The same states in the light theme: spinners, a sparkle landing on a check, a dot for new output and a blinking amber block for the tab that needs you, with Nine on the floor under the tabs](https://raw.githubusercontent.com/Vyeche/NineLives/main/docs/images/gifs/status-light.gif)

| Icon | Colour | Means |
| --- | --- | --- |
| ◐◓◑◒ spinning | blue | working: Claude or another agent is busy, a progress report is running, or a command runs in a plain shell tab |
| `42%` before the name | | a progress report with a percentage |
| `· ✧ ✦ ✶` then ✓ | gold, then green | just finished: a short burst that lands on ✓. ✓ stays until you look at the tab |
| ⚠ on a **filled amber block** | amber | **needs you**: a permission prompt or a question. It blinks for 6 s, then stays filled. The strongest mark in the sidebar |
| ✗ | red | something failed |
| ‖ | | paused |
| • | quiet grey | new output in a tab you're not looking at (small on purpose: it's news, not a call) |

NineLives doesn't ask the desktop for attention when a tab needs you: on COSMIC that brings kitty to
the front and takes the keyboard, even mid-sentence in another app. The sound and the cat tell you instead.

Status is never colour alone: every state has its own glyph. The tab you're on stays one colour on the
accent background.

Where status comes from: Claude Code reports it to kitty directly. omp and opencode show a spinner in
their title, which counts as working. For a plain shell tab, "working" means a command is in the
foreground (not full-screen programs like vim, htop or less, and not an idle agent).

## More tabs than fit
In a short window kitty first drops the blank lines between tabs (each tab but yours then gives its
folder line to the gap: [Space between tabs](#space-between-tabs)). If the tabs still don't fit, the
sidebar keeps the ones that matter: **+ New tab** with the cat, the tab you're on, every tab waiting
for you, tabs with an error, then the tabs nearest yours. The last line names the rest, e.g.
`⋯ hidden: 1–2, 10`; click that line to go to the first hidden tab. Tabs keep their real numbers, so
**Alt+N** still goes to tab N.
Which tabs are shown is written to `~/.local/state/ninelives/sidebar.txt` whenever it changes, with
their agent marks (`agents: 3:π 12:✳`), which kitty wrote it (`kitty:` and its process id), the current tab's folder line as kitty drew it (`drawn folder:
✳ code/api ⌥ fix-parser`) and its name line (`drawn name:`, left out while `kitty-commands full` is on, so a
whole command line is never written down), where the buttons are and the columns kitty really drew `⚠`, `⚙`, `+` and `×`
in (`check.sh` compares them).

## Celebrations
When you earn a badge, a gold wave runs down the tab numbers, and the line under **+ New tab** sparkles
with the badge name for 8 seconds. See [Quests and badges](Quests-and-Badges).

## Mouse and keys
| Do | How |
| --- | --- |
| switch | click a tab, **Alt+1…9**, **Ctrl+PgUp/PgDn** |
| find a tab | **Ctrl+Shift+Space**: type part of its name, folder or number, Enter goes there |
| the tab waiting for you | **Ctrl+Alt+U** (again: the next one; a failed tab when none is waiting) |
| new tab here | **Ctrl+Shift+T** or click **+ New tab** |
| reorder | drag a tab (an orange line shows where it lands; let go outside the sidebar to cancel), or **Ctrl+Shift+←/→** |
| close | middle-click, or **Ctrl+Shift+W** (asks if something is running) |
| rename | **Ctrl+Shift+R** |

Click anywhere on a tab's two lines or the gap below them; the whole block belongs to the tab.

![The search box (Ctrl+Shift+Space) opens over the current tab, Nine sitting on the sidebar's floor beside it; typing api narrows the list to two tabs, Tab steps through the All, Waiting, Working and Done filters with their counts, typing migr leaves one tab and Enter goes there](https://raw.githubusercontent.com/Vyeche/NineLives/main/docs/images/gifs/search.gif)

### Dragging on COSMIC
kitty 0.50 hands a dragged tab to the compositor, which COSMIC ignores, so kitty's own drag does nothing
there. NineLives keeps the drag inside the sidebar instead, using kitty's own drop line and re-ordering.
Limits: no card under the mouse, and a tab can't be dragged into another kitty window. A tiny tick sound
plays when a tab lands. With `linux_display_server x11`, kitty's own drag works and shows the NineLives
drag card (a high-contrast card that follows the theme).
