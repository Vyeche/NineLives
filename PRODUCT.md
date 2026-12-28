# Product

<!-- impeccable:product-schema 1 -->

## Platform

terminal (kitty 0.50+ on Linux; built on and tuned for Pop!_OS COSMIC, Wayland. macOS has its own code paths since 2026-11-23, checked by a CI runner but not yet used on a real Mac). Not web, iOS or Android: the "UI" is kitty's tab bar drawn by `config/tab_bar.py`, terminal cells, the palette colours of the theme, and small shell scripts.

## Users
People who run many Claude Code / omp / opencode sessions at once, each as a tab in one kitty window (often opened by a launcher), and glance at the sidebar while doing other things. It was built for one person, its maintainer, who was still learning kitty and the terminal and wanted the setup to teach them as they go; it is now public.

## Product Purpose
Make a window full of agent sessions easy to watch and fun to use: see at a glance which tab is working, finished, or waiting, move between and reorganise tabs with the mouse or keys, and pick up new kitty/terminal skills along the way. Success: you never miss a tab that needs you, and keeps learning shortcuts because it is enjoyable.

## Positioning
A kitty setup built around watching many AI coding sessions at once: live per-tab status with sound, a tab drag that works on COSMIC Wayland where kitty's own does not, one-command restart that brings every session back, and learning built in (tips, quests, badges).

## Operating Context
- One kitty OS window with a left sidebar of tabs, often 5–15 tabs; started from the desktop or by a launcher (which may give kitty its own `--listen-on` socket).
- Light and dark themes follow the desktop's light/dark setting where the desktop reports one through the desktop portal (COSMIC does); dark where none is reported.
- Changes are installed with `scripts/install.sh`; `tab_bar.py` changes need a kitty restart (`scripts/kitty-relaunch.sh --when-idle`).
- The sidebar is glanced at, not studied: status must read without reading words.

## Capabilities and Constraints
- Sidebar: two lines per tab (number, status icon, name; then the agent mark, the folder, a git branch other than main, and how long the tab has been in its state; the folder line is a quieter shade than the name, and says only the folder it sits in, `code/`, when the name is already the folder's name), drag to reorder, middle-click close, "+ New tab". A search row on top (❯ Search tabs…, ⚠ jump to the waiting tab, + new tab) and a × on the current tab; `kitty-buttons off` hides them. A running command's tab shows only its program and subcommand (`git push`), never its arguments (they can hold secrets), with one exception: a script run by an interpreter shows its file name (`python3 check.py`), which is what tells such tabs apart; `kitty-commands full` shows whole lines. In a short window the tabs that matter stay in view and the rest are named on a "hidden:" line.
- Finding tabs: Ctrl+Shift+Space search box (filters All / Waiting / Working / Done), Ctrl+Alt+U jumps to the tab waiting for you (`config/tab-finder.py`).
- Voice input (2026-12-26, off by default): Ctrl+Alt+V or ● in the search row starts listening, again stops; the words go into the window it began in, on one line, never with Enter (`config/voice.py`). The speech program is the user's own (whisper.cpp or any command); NineLives ships and downloads none. The sidebar shows ■ and "Listening…" while the microphone is open (not with `kitty-buttons off`).
- Tab history (2026-12-28, off by default): one line per finish, failure and wait in `history.tsv` in the state folder, names only; `kitty-away` reports your last break of 10 minutes or more. The report (`tools/away`) is written in Blood and optional; it reads, never writes, and can add HOL Guard's counts.
- Tab colours (2026-12-28): a dot in the right-click tooltip gives a tab a stripe and a number in that colour; kept across a restart.
- Status icons with colour: working, done, needs you (a filled amber block, the strongest mark in the sidebar), error, new output.
- Sounds: NineLives' own (`config/sounds/`, built by `scripts/make-sounds.py`), one per event with its own pitch shape; finishes in a row climb a step (done, done-2, done-3); needs you is the loudest; bursts play once; one soft reminder for a tab left waiting 3 min unseen. Mute: Ctrl+Alt+M; `kitty-sounds classic` for the desktop's sounds.
- Nine, the drawn cat (2026-11-27): lives on the sidebar's floor (a picture in kitty's own sidebar screen), walks, points at the tab that needs you, can be dragged; a click opens its floating speech bubble (cat-helper.py's suggestions: tab news, quest, tip, joke, word); it speaks up by itself briefly and rarely, with a soft meow, never repeating itself (`kitty-cat talk`, `kitty-cat sounds`, `kitty-cat off`). Size (2026-11-28): large by default (the floating cat's 128 px, in whole rows), `kitty-cat size medium|small`; a busy sidebar shrinks it first; it climbs to a tab in even hops; while the floating cat runs, the sidebar's steps aside. A full sidebar: small by "+ New tab", else the old cat face (`=^.^=`), which still sums up the window. Ctrl+Alt+C shows it big over the current tab.
- Learning: F1 cheat sheet, a random tip under each new shell prompt (`kitty-tips`).
- Quests and badges (built 2026-11-17): 16 shortcut quests (the next one rotates daily among the first three), ★/✓ marks in F1, an Alt+N hint when you click a tab, badges with their own sound, a notification, a sparkle and a gold wave down the sidebar, ranks with a fanfare; `kitty-quests` lists them.
- kitty has no hover tooltips on tabs; anything "tooltip"-like must be drawn in cells, shown in the prompt, or sent as a notification.
- Everything must survive a config reload and degrade safely if a kitty update renames internals.

## Brand Commitments
- Name: NineLives ("Nine lives, one cat").
- COSMIC look: colours from COSMIC Dark/Light, DejaVu Sans Mono, COSMIC orange accent (teal in light).
- Two lines per tab: name on top, folder underneath.
- Keep the status sounds and the spinner/sparkle/pulse animations.
- Voice: plain, friendly, short.

## Documentation
README.md is the overview and quick start; the details live in the wiki (`docs/wiki/`, published to the
repository's wiki with `scripts/publish-wiki.sh`). Keep README, the wiki, the F1 sheet (`shortcuts.sh`) and the
tips (`tips.sh`) in step when behaviour changes.

## Evidence on Hand
- Screenshots used in testing live only in session scratchpads; nothing committed. `scripts/test-kitty.sh` makes new ones.
- No usage numbers, testimonials or metrics; none should be invented.

## Product Principles
1. Status first: what each tab is doing must be readable in a glance, by icon and colour, before any text.
2. Readability is non-negotiable: text ≥ 4.5:1 and icons ≥ 3:1 in both themes.
3. Fun that teaches: delight (animation, sound, badges) should point at something worth learning, never just noise.
4. Never get in the way: no prompts while an agent session is working, never steal the focus, everything can be muted or turned off. The cat may speak up briefly (a few seconds, at most one line every few minutes, never while you type), and `kitty-cat talk off` quiets it.
5. Survive kitty updates: patches check what they rely on and switch themselves off instead of breaking.

## Accessibility & Inclusion
Strong contrast in both themes (light theme especially). Status is never colour-only: each state has its own glyph. Sounds are optional.
