# NineLives

[![release](https://img.shields.io/github/v/release/Vyeche/NineLives?include_prereleases&sort=semver)](https://github.com/Vyeche/NineLives/releases)
[![License](https://img.shields.io/github/license/Vyeche/NineLives)](LICENSE)
[![checks](https://github.com/Vyeche/NineLives/actions/workflows/gauntlet.yml/badge.svg?branch=main)](https://github.com/Vyeche/NineLives/actions/workflows/gauntlet.yml)
[![CodeQL](https://github.com/Vyeche/NineLives/actions/workflows/github-code-scanning/codeql/badge.svg)](https://github.com/Vyeche/NineLives/actions/workflows/github-code-scanning/codeql)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/Vyeche/NineLives/badge)](https://scorecard.dev/viewer/?uri=github.com/Vyeche/NineLives)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen)](CONTRIBUTING.md)
[![Sponsor](https://img.shields.io/github/sponsors/Vyeche?label=Sponsor&logo=GitHub)](https://github.com/sponsors/Vyeche)
[![dependencies: Renovate](https://img.shields.io/badge/dependencies-Renovate-1f6feb)](renovate.json)
[![CodeRabbit Pull Request Reviews](https://img.shields.io/coderabbit/prs/github/Vyeche/NineLives?utm_source=oss&utm_medium=github&utm_campaign=Vyeche%2FNineLives&labelColor=171717&color=FF570A&link=https%3A%2F%2Fcoderabbit.ai&label=CodeRabbit+Reviews)](https://coderabbit.ai)
[![security scan: gitleaks · semgrep · trivy](docs/badges/security-scan.svg)](SECURITY.md#how-the-code-is-checked)

A [kitty](https://sw.kovidgoyal.net/kitty/) terminal setup for watching many AI coding sessions at
once. Every session is a tab in a left sidebar with a live status icon; a quiet sound and a small cat
tell you when a tab finishes or needs you; tabs drag to reorder; and one script restarts kitty and
brings every tab back. Nine lives, one cat.

![Four tabs in the NineLives sidebar with Nine, a drawn silver tabby, sitting on the floor under them: three start working with spinning blue icons; one finishes with a gold sparkle while Nine hops and waves; another turns into a blinking amber block with ⚠1 in the search row, and Nine hops up the sidebar's right edge to it, points at it with its paw and says in its speech bubble that tab 4 has a question; then Ctrl+Alt+U jumps to the waiting tab, the bubble closes and Nine hops back down to the floor, and a First Responder badge sparkles](docs/images/gifs/getting-started.gif)

**[Meet Nine: the 53-second tour with sound on YouTube](https://youtube.com/shorts/vJqq5vf74ik)**: the
sounds and the music are NineLives' own. New here? The [Getting started](docs/wiki/Getting-Started.md)
walkthrough goes from install to your first "needs you" in pictures.

**On the blog:**
[Kitty terminal setup for AI agents: how I built NineLives](https://vyechi.com/2026/11/22/kitty-terminal-setup-for-ai-agents-how-i-built-ninelives/).

![The sidebar in the dark and light themes: working tabs spin, a finished one has ✓, the one waiting for you has an amber block, an error has ✗, and Nine, a drawn silver tabby, sits on the floor under the tabs](docs/images/sidebar.png)

Spinning ◐ = working · ✓ = finished · amber block ⚠ = **needs you** · ✗ = error · • = new output ·
`1m` = how long · Nine, the cat under the tabs, goes to the tab that needs you and points at it ·
`★0` = your next quest.

## Requirements
- **Linux** with **kitty 0.50 or newer**, the [official build](https://sw.kovidgoyal.net/kitty/binary/)
  (tested on 0.51; distribution packages are often older, e.g. Ubuntu's 0.32 has no sidebar).
- **Python 3** (for the restart script and the tab search).
- Optional: `paplay` (PipeWire or PulseAudio) for the sounds. Without it everything else works, silently.
- Built on Pop!_OS COSMIC (Wayland) and works best there; it also runs on other desktops, X11 or Wayland.
- Light and dark follow your desktop's light/dark setting where the desktop reports one through the
  desktop portal (COSMIC does); elsewhere you get the dark theme ([how to change it](docs/wiki/Installing.md#light-and-dark)).
- **macOS: new, and not yet tried on a real Mac.** Everything that used Linux tools now has a macOS
  way (sounds with `afplay`, notifications with `osascript`, agent marks and the restart without
  `/proc`, kitty's socket in your temp folder). A macOS lane in the Gauntlet runs what can be checked on a
  CI machine, but it can't start kitty there (no OpenGL), so the sidebar, socket and restart are
  untested on a Mac. Mac users: please run `bash scripts/check-macos.sh` and tell us. [What is checked, what isn't, and what to tell us](docs/wiki/Installing.md#macos).
- Only for development: `Xvfb` and `ffmpeg` (the hidden test kitty and the sound checks).

## Install
```bash
git clone https://github.com/Vyeche/NineLives.git && cd NineLives
bash scripts/install.sh --dry-run   # see what would change; touches nothing
bash scripts/install.sh             # copy config/ into ~/.config/kitty (backs up what it replaces)
```
Then **close kitty and open it again once**: the sidebar's patches and the remote-control socket the
restart script uses only load when kitty starts. Press **F1** in kitty for every shortcut, and run
`kitty-sounds` to hear what each sound means.

The tip under each prompt and the `kitty-*` commands need one line in `~/.bashrc` (zsh, as on a
Mac: the same line in `~/.zshrc`):
```bash
if [[ $- == *i* && "$TERM" == xterm-kitty && -r ~/.config/kitty/tips.sh ]]; then . ~/.config/kitty/tips.sh; fi
```

## Restart kitty without losing tabs
```bash
bash scripts/kitty-relaunch.sh --when-idle   # wait until no tab is busy, then restart and reopen every tab
```
Run it from a tab of the kitty you want to restart. Each tab comes back in its folder, splits and
names included; Claude Code resumes its session, and shells come back with kitty's shell integration.

![Two split tabs, frontend + tests and api with Claude, before a restart, Nine sitting on the sidebar's floor; the kitty window closes, and a moment later the same tabs come back with the same names, panes and split sizes, and Nine with them](docs/images/gifs/restart.gif)
 Use it after updating (`git pull`, then
`bash scripts/install.sh`). More in [Installing](docs/wiki/Installing.md#restart-kitty-and-keep-every-tab).

## Uninstall
```bash
bash scripts/uninstall.sh --dry-run   # see what would change
bash scripts/uninstall.sh             # remove NineLives' files, put your old kitty.conf back
```
It only removes files that are NineLives versions (a file you changed is kept), and puts back the
backup `install.sh` made of your own config. Then restart kitty and, if you like, delete the
`tips.sh` line from `~/.bashrc`.

## At a glance
| | |
| --- | --- |
| **Status** | ◐ working (blue) · `· ✧ ✦ ✶` → ✓ finished (green) · **amber block ⚠ needs you** · ✗ error (red) · • new output (small and quiet). The folder line, quieter than the name, shows how long (`3m`). [More](docs/wiki/The-Sidebar.md) |
| **Sounds** | quiet and short: two notes up = done, a rising "mrrp?" = needs you, two low notes down = error, plus badge and rank sounds. Silent for the tab you're watching. **Ctrl+Alt+M** mutes, `kitty-sounds volume 40` turns down. [More](docs/wiki/Sounds.md) |
| **The cat** | Nine, a drawn silver tabby, lives on the sidebar's floor: it blinks, walks a few steps, hops when a tab finishes, walks up to the tab that needs you and points at it, naps at night, now and then follows your mouse with its eyes, and can be dragged. Click it and its speech bubble floats above it: which tab needs you (**Go there ↵**), what finished, today's quest, a tip, a joke. Now and then it speaks up by itself, briefly, with a soft meow (`kitty-cat talk events\|off`, `kitty-cat sounds off`). `kitty-cat size medium\|small` makes it smaller. She wears a little bow on her collar; `kitty-cat gender he` makes Nine a he, with a plain collar. With a full sidebar it sits small by **+ New tab**, or shows its face (`=O.O= !` needs you). **Ctrl+Alt+C** shows it big over the current tab. [More](docs/wiki/The-Cat.md) |
| **Quests** | 16 shortcuts worth knowing; use one once to earn its badge, from Kitten to Nine Lives. `kitty-quests` lists them. [More](docs/wiki/Quests-and-Badges.md) |
| **Tabs** | click, **Alt+1…9**, drag to reorder, middle-click closes, **Ctrl+Shift+T** new tab here, **Ctrl+Shift+Space** search tabs, **Ctrl+Alt+U** the tab waiting for you; a git branch other than main shows after the folder |
| **Voice** | talk instead of typing, to Claude, omp or any tab: **Ctrl+Alt+V** (or **●** in the sidebar), talk, the same again, and your words are in the tab's prompt; you press Enter. Off until you turn it on, and it needs a speech program on your computer. [More](docs/wiki/Voice-Input.md) |
| **While you were away** | after a break, `kitty-away` says which tabs finished, failed or waited for you, and for how long. Off until you turn it on, and optional: the report is a small [Blood](https://github.com/anomalyco/blood) program you build yourself ([While you were away](https://github.com/Vyeche/NineLives/wiki/While-You-Were-Away)) [![HOL Blood scan](https://img.shields.io/endpoint?url=https%3A%2F%2Fhol.org%2Fapi%2Fregistry%2Fbadges%2Fblood%2Fawesome-ninelives-away)](https://hol.org/registry/blood-lang/awesome-ninelives-away/trust) |
| **Splits** | **Ctrl+Alt+→/↓** split, **Ctrl+Alt+arrows** move, **Ctrl+Alt+Z** zoom |
| **Look** | COSMIC colours, light and dark; soft "dusty" terminal colours; DejaVu Sans Mono 12 |

**Find a tab** with **Ctrl+Shift+Space**: type part of a name, folder or number, **Tab** to show only
Waiting, Working or Done tabs, **Enter** to go there.

![The search box opens over the current tab, Nine sitting on the sidebar's floor beside it; typing api narrows the list to two tabs, Tab steps through the All, Waiting, Working and Done filters with their counts, typing migr leaves one tab and Enter jumps to it](docs/images/gifs/search.gif)

**Buttons** at the top of the sidebar, next to the search field: click the field and type, and
**Enter** opens the search box already filtered by what you typed; **+** opens a tab, **⚙** opens the
settings, **⚠1** (while a tab waits for you) goes to it, **×** closes the tab you're on, and a click on
a tab goes there. **Right-click** a tab to see what its marks mean or give it a colour, and right-click Nine for its own
menu (say something, how much it talks, its meows, its size…). A gap in the sidebar's colour keeps
the tabs apart, even in a long list (when kitty has no room left for its blank rows, each tab but
yours gives its folder line to the gap).

![Clicking + opens a fifth tab, clicking its × closes it, then clicking tab 3 and tab 2 switches to them while the hint line under New tab says Alt+3 also gets here; Nine sits on the floor below](docs/images/gifs/buttons.gif)

**Ctrl+Shift+F2** (or **⚙** at the top of the sidebar, or `ninelives settings`) opens the settings
as a list: ↑/↓ choose, Enter or ←/→ change, and the change applies at once; its last row opens
`kitty.conf` in your editor. `ninelives` prints every setting at a glance. Everything can be turned
off there or with `kitty-sounds off`, `kitty-cat off`, `kitty-quests off`, `kitty-tips off`,
`kitty-buttons off`
([all switches](docs/wiki/Commands-and-Switches.md)).

**Privacy:** while a command runs, its tab shows only the program and subcommand (`git push`,
`npm run build`), never its arguments, which can hold a password or token; searching doesn't find
them either. The one exception is a script run by an interpreter: its file name shows
(`python3 check.py`), so such tabs can be told apart. Names agents set (`✳ Fix the login bug`) and
names you give a tab stay. `kitty-commands full` shows whole command lines. kitty's own window title
(taskbar, Alt+Tab) and its "command finished" notification still show the whole line: NineLives
doesn't change kitty's titles. A remote shell that sets the title to the command without reporting
it to kitty (no kitty shell integration there) shows it whole.
([More](docs/wiki/The-Sidebar.md#commands-in-tab-names))

## Documentation
The [wiki](https://github.com/Vyeche/NineLives/wiki) (source in [`docs/wiki/`](docs/wiki/Home.md)):

| Page | What |
| --- | --- |
| [Getting started](docs/wiki/Getting-Started.md) | install, first restart, and a walkthrough in pictures |
| [What's new](docs/wiki/Whats-New.md) | recent changes |
| [Installing](docs/wiki/Installing.md) | install, update, restart without losing tabs, light and dark |
| [The sidebar](docs/wiki/The-Sidebar.md) | every icon, colour and number |
| [Sounds](docs/wiki/Sounds.md), [The cat](docs/wiki/The-Cat.md), [Quests and badges](docs/wiki/Quests-and-Badges.md) | the fun parts, and how to turn them off |
| [Shortcuts](docs/wiki/Shortcuts.md), [Commands and switches](docs/wiki/Commands-and-Switches.md) | every key, command and setting |
| [Troubleshooting](docs/wiki/Troubleshooting.md) | when something doesn't work |
| [How it works](docs/wiki/How-It-Works.md), [Testing](docs/wiki/Testing.md) | for changing it |

## Contributing
Issues and pull requests are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md) and the
[Code of Conduct](CODE_OF_CONDUCT.md). Security problems: [SECURITY.md](SECURITY.md).
New here? Try a [good first issue](https://github.com/Vyeche/NineLives/labels/good%20first%20issue):
several need no code, like trying it on your desktop or teaching Nine new lines.

## Authoring
NineLives was written with AI coding assistance, directed and reviewed by a human who decided its
design and scope. NineLives itself contains no AI and makes no network calls at runtime: sounds play
through `paplay` (`afplay` on macOS), notifications go over the local D-Bus session bus (`osascript`
on macOS), and everything else stays in kitty and your config folder. Voice input (off until you turn it
on) hands your recording to a speech program that you install yourself, such as whisper.cpp, which runs
an AI model on your computer.

NineLives was built with [HOL Guard](https://hol.org/guard) in the loop. Every AI coding session that
worked on it ran through a local harness where HOL Guard gated actions before the assistant took
them: destructive shell commands, secret access, software installs and data movement were allowed,
asked about or blocked, and a record kept of what happened. It guards the development machine, not
the source: nothing it protects lives in this repository, and NineLives ships with none of it. HOL
Guard also scans this repository in the [Gauntlet](CONTRIBUTING.md#the-gauntlet) on every push to
`main`.

## Support
NineLives is free and MIT licensed. If it helps you,
**[:heart: Sponsor on GitHub](https://github.com/sponsors/Vyeche)**. That's genuinely optional: a
star, a real bug report or telling a colleague helps just as much.

## Follow along
[Blog](https://vyechi.com) · [YouTube](https://www.youtube.com/@vyechi) · [X](https://x.com/ArtistVye) ·
[Mastodon](https://mastodon.social/@vyechi) · [Instagram](https://www.instagram.com/vyevibes) ·
[TikTok](https://www.tiktok.com/@vyechie)

## Contributors
Thank you to everyone who has helped NineLives, with code, docs, testing or ideas:

<!-- ALL-CONTRIBUTORS-LIST:START - Do not remove or modify this section -->
<!-- prettier-ignore-start -->
<!-- markdownlint-disable -->
<table>
  <tbody>
    <tr>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/mir-ashiq"><img src="https://avatars.githubusercontent.com/u/128612922?v=4?s=64" width="64px;" alt="mir-ashiq"/><br /><sub><b>mir-ashiq</b></sub></a><br /><a href="https://github.com/Vyeche/NineLives/commits?author=mir-ashiq" title="Code">💻</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/RajGahoi"><img src="https://avatars.githubusercontent.com/u/191273099?v=4?s=64" width="64px;" alt="RajGahoi"/><br /><sub><b>RajGahoi</b></sub></a><br /><a href="https://github.com/Vyeche/NineLives/commits?author=RajGahoi" title="Code">💻</a></td>
    </tr>
  </tbody>
</table>

<!-- markdownlint-restore -->
<!-- prettier-ignore-end -->

<!-- ALL-CONTRIBUTORS-LIST:END -->

## License
[MIT](LICENSE)
