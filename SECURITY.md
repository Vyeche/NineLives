# Security policy

## What NineLives is, and what could go wrong

NineLives is a kitty configuration. Everything runs locally, as you, on your own machine:

- **Inside kitty:** `config/kitty.conf` and `config/tab_bar.py`, which kitty loads as Python into its
  own process to draw the sidebar. It reads tab titles, folders and program status from kitty (and,
  to tell a running command's title from other titles, the command line your shell reported to
  kitty; a command's tab shows only its program and subcommand, unless you turn on
  `kitty-commands full`; NineLives' own files never hold a plain command's arguments), writes
  quest progress to `~/.local/state/ninelives/`, plays sounds with `paplay` and sends notifications
  over the local D-Bus session bus (`gdbus`); on macOS with `afplay` and `osascript` (the
  notification's text is passed to `osascript` as arguments, never as part of its script).
- **Shell scripts and helpers** you run yourself: `scripts/install.sh`, `scripts/uninstall.sh`,
  `scripts/kitty-relaunch.sh` (with `scripts/kitty-tabs.py`), `config/tips.sh` (sourced by your
  `~/.bashrc` or `~/.zshrc`), `config/shortcuts.sh`, `config/tab-finder.py` and `config/settings.py`
  (the settings list; it writes only the switch files in kitty's config folder, and with the
  one-off remote-control connection kitty hands it, asks kitty to open `kitty.conf` in your editor).
- **Voice input** (`config/voice.py`, off until you turn it on): opens the microphone only between two
  presses of Ctrl+Alt+V or ●, two minutes at most; keeps the recording in a folder only your user can
  open and deletes it straight after (after a crash: at the next press); runs the speech program you set up; and pastes the words, with
  line breaks and control characters taken out, into the kitty window it began in,
  over the one-off remote-control connection kitty hands it.
- **Tab history** (off until you turn it on): `history.tsv` in the state folder, which only your user can
  read: when a tab finished, failed or waited, and when you were away. A command is noted by its
  program and subcommand only; a name you or an agent gave the tab is noted as it is. Turning it off deletes it. `tools/away` (optional) reads it and, when HOL Guard is
  installed, runs `hol-guard receipts --json`, which only lists; it writes nothing and uses no network.
- **Remote control:** `kitty.conf` turns on kitty's remote control over a socket only
  (`allow_remote_control socket-only`), at `$XDG_RUNTIME_DIR/ninelives-kitty-<pid>`, a folder only
  your user can open (on macOS, which has no `XDG_RUNTIME_DIR`, in your temp folder `$TMPDIR`,
  which is private to you too). The restart script uses it to read and reopen your tabs.

NineLives makes **no network connections at runtime** and has no server, account or telemetry. The
only network use is in maintainer tools: `scripts/publish-wiki.sh` (a `git push` of the wiki) and
the GitHub Actions workflow that tests it.

Realistic problems we want to hear about:
- A crafted **tab title, folder name or command line** (for example from a repository you cloned, or
  a program that sets its own title) that makes `kitty-relaunch.sh` write a session file that runs
  something you didn't run before, or makes the sidebar or the tab search misbehave, or a command
  line whose arguments (a password, a token) still show up in the sidebar, the tab search,
  `kitty-relaunch.sh --status` or a NineLives file with `kitty-commands full` off. (kitty's own
  window title, its "command finished" notification and the session file it saves hold whole
  command lines; `kitty-relaunch.sh` deletes kitty's save as soon as it has read its layouts.)
- A file in the **state or cache folders** (`~/.local/state/ninelives/`, `~/.cache/ninelives/`)
  that makes NineLives run code or overwrite something outside them.
- `install.sh` or `uninstall.sh` **deleting or overwriting a file** that isn't NineLives' own or
  one of its own backups.
- The remote-control socket being **reachable by another user** on the same machine.

## How the code is checked

- **Security scan:** every push to `main` and every pull request in the development repository is
  scanned on a self-hosted runner for secrets (gitleaks; the whole history every Monday), security
  bugs (semgrep's security rules) and dependencies with known holes (trivy). It reports; findings are
  read and fixed by hand.
- **On GitHub:** for every pull request the Gauntlet runs `scripts/check.sh` on Linux (unit tests, a
  hidden test kitty, the restart) and `scripts/check-macos.sh` on macOS, and the Tripwire holds a
  pull request from outside the project that changes the files guarding the checks until a maintainer
  has looked. Also on: CodeQL code scanning, [OpenSSF Scorecard](https://scorecard.dev/viewer/?uri=github.com/Vyeche/NineLives),
  [Blood Scanner](https://github.com/hashgraph-online/blood-scanner) (secrets, unsafe workflows and the Blood code in `tools/away`),
  Dependabot security updates (and pinned-action updates), and secret scanning with push protection.

## Supported versions

| Version | Supported |
| --- | --- |
| latest `main` / latest release | yes |
| anything older | no: update first (`git pull`, then `bash scripts/install.sh`) |

## Reporting a vulnerability

**Report it privately** through GitHub's private vulnerability reporting:
[Security → Report a vulnerability](https://github.com/Vyeche/NineLives/security/advisories/new).
Only the maintainer sees it. Please don't open a public issue, discussion or pull request about a
vulnerability before it's fixed.

Please include:
- your kitty version (`kitty --version`) and the output of `ninelives` (run it in kitty);
- the steps to reproduce: the tab title, folder name or file that triggers it, and the commands you ran;
- for restart problems, the relevant lines of `~/.cache/ninelives/kitty-relaunch.log`.

## How disclosure works

1. **Within 7 days:** we acknowledge your report.
2. **Within 14 days:** we confirm the problem (or explain why we don't think it is one) and agree a
   plan and a timeline with you.
3. **Within 90 days:** we aim to release a fix, with a regression test.
4. **Then:** we publish a GitHub Security Advisory (with a CVE when one applies) that credits you,
   unless you'd rather not be named, and mention it in the release notes.

Until the advisory is out, this is coordinated disclosure: please keep the details private, and
we'll keep you posted at each step.

## Out of scope

- **kitty itself**: report bugs in kitty to [kitty's issue tracker](https://github.com/kovidgoyal/kitty/issues).
- Attacks that need code already running as your user (it can change your kitty config, your
  `~/.bashrc` or anything else you own anyway).
- Turning remote control on in general: that is how the restart works; see kitty's docs on
  `allow_remote_control` if you'd rather turn it off (the restart then can't find kitty).
