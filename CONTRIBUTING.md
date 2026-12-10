# Contributing to NineLives

Thanks for helping! Issues and pull requests are welcome. Everyone taking part follows the
[Code of Conduct](CODE_OF_CONDUCT.md). Security problems go through [SECURITY.md](SECURITY.md),
not a public issue.

> **Start here.** `git clone https://github.com/Vyeche/NineLives.git && cd NineLives && bash scripts/check.sh --quick`
> runs the syntax checks and every unit test, with no display and without touching your own kitty.
> The sidebar is `config/tab_bar.py`, Nine is `config/nine.py` (her lines are in `config/cat-helper.py`),
> the looks are `config/*.conf`, and the docs are `docs/wiki/`. New here? Try an issue labelled
> [good first issue](https://github.com/Vyeche/NineLives/labels/good%20first%20issue) or
> [help wanted](https://github.com/Vyeche/NineLives/labels/help%20wanted): several need no code.

## Before you start
- What NineLives is for, and the promises every change keeps: [PRODUCT.md](PRODUCT.md).
- How it works inside: [docs/wiki/How-It-Works.md](docs/wiki/How-It-Works.md).
- The working rules (also for AI coding agents): [AGENTS.md](AGENTS.md).

```bash
git clone https://github.com/Vyeche/NineLives.git && cd NineLives
```

## Test your change
Everything runs from one command, without touching your own kitty:
```bash
bash scripts/check.sh           # syntax, unit tests, install, sounds, links, and a hidden test kitty
bash scripts/check.sh --quick   # the same without the test kitty (no Xvfb needed)
```
The hidden test kitty needs `Xvfb`, `ffmpeg` and kitty 0.50+ (the official build). For sidebar
changes, take screenshots in both themes: `bash scripts/test-kitty.sh start dark` (or `light`), then
`bash scripts/test-kitty.sh shot NAME`. More in [docs/wiki/Testing.md](docs/wiki/Testing.md).

Don't run `scripts/kitty-relaunch.sh` against your own kitty to test a change: it restarts the kitty
you run it in. `bash scripts/test-kitty.sh relaunch` runs it on the test kitty only.

A script (any file starting with `#!`) must stay executable in git, and only scripts may be: `check.sh`
fails if one turns 644 (fix: `git update-index --chmod=+x FILE`), or if another file is 755.

**Every fix ships with a regression test**: a unit test in `tests/` or a check in `scripts/check.sh`
that fails without the fix.

## Writing an issue or a pull request
Start in plain words, so anyone can follow it, and put the technical part at the end. The templates
lead the way: **In plain words**, **Type** (bug fix, new feature, improvement, docs, maintenance or
security), **Who notices**, **Why**, then what changed (or what you'd like, or the steps to see a bug),
how it was checked, and last the **Technical details** (files, logs, links). Give it a title that says
the outcome, e.g. "Fix: the sidebar no longer flickers when a tab closes". If you open it from the
command line or through an AI agent, the templates are skipped, so please keep that order yourself.

## The Gauntlet
Every pull request runs the **Gauntlet** (`.github/workflows/gauntlet.yml`) on a clean Ubuntu runner:
actionlint over the workflows, `check.sh --quick`, then the full `check.sh` with a real kitty on a
hidden display (screenshots and logs are kept as an artifact), and `scripts/check-macos.sh` on a macOS
runner with the official kitty for macOS. Its `required` check sums up all four lanes. A PR's code
runs with a read-only token and no secrets. HOL Guard's repository scan runs on `main`
(and weekly), not on pull requests. A PR is merged once the Gauntlet is green and the change has
been reviewed.

`check.sh` also looks for **odd things** a pull request shouldn't slip in: invisible or right-to-left
control characters, symlinks, binary files outside the sounds, the cat's frames and the docs'
pictures, files over 2 MB, run permissions that don't match a `#!`, Python imports beyond the
standard library, kitty and NineLives' own files (nothing that goes online), dynamic imports, `sudo`,
downloads piped into a shell or writes into system folders in scripts, and workflow actions not
pinned to a commit SHA. It reads what git has staged, so `git add` your change before you run it.
The import checks need Python 3.10 or newer (older ones skip them; the Gauntlet always runs them).
The **Tripwire** (`.github/workflows/tripwire.yml`) guards the files that hold these checks
(`.github/`, `scripts/check.sh`, `scripts/odd-things.py`, `scripts/check-macos.sh`, `.coderabbit.yaml`, `AGENTS.md`,
`.gitattributes`): a pull request from outside the project that changes one fails it until a
maintainer has looked and added the `gauntlet-ok` label (after a new push or another label change, they add it again). That's not a verdict on the change, just a
second pair of eyes.

## Code review
[CodeRabbit](https://coderabbit.ai) reviews every pull request to `main` and leaves comments; its
settings are in `.coderabbit.yaml`, which points it at the rules in AGENTS.md and PRODUCT.md. Reply
to a comment with `@coderabbitai` to ask it something. Its review is advice: the maintainer decides.

## Credit
The README's Contributors list is kept by the [All Contributors](https://allcontributors.org) bot. A
maintainer adds you by commenting `@all-contributors please add @name for code, doc` (or test, ideas,
design…) on an issue or pull request, and the bot opens a pull request for it.

## Style
- Plain, friendly, short words in everything people read (docs, tips, messages).
- Keep README, the wiki (`docs/wiki/`, with a line in `Whats-New.md`), the F1 sheet
  (`config/shortcuts.sh`) and the tips (`config/tips.sh`) in step with behaviour.
