# AGENTS.md — working on NineLives

Instructions for AI coding agents (Claude Code and others) changing this repo. What the product is
and why: [PRODUCT.md](PRODUCT.md). How it works: [docs/wiki/How-It-Works.md](docs/wiki/How-It-Works.md).
How to test: [docs/wiki/Testing.md](docs/wiki/Testing.md).
On the maintainer's own mirror, `.gitea/AGENTS.md` (when it exists) adds what applies only there.

## The owner is using this machine: don't disturb them
- **Never touch the real kitty**: the one you are running in (`$KITTY_LISTEN_ON`), the owner's
  launcher socket if any, and any `$XDG_RUNTIME_DIR/ninelives-kitty-*` socket. Don't send it commands
  (not even `kitty @ ls`), don't relaunch it, don't install into `~/.config/kitty`. Installing and
  restarting it is the owner's call (`bash scripts/install.sh`, then
  `bash scripts/kitty-relaunch.sh --when-idle`).
- **Never run `scripts/kitty-relaunch.sh` without `NL_KITTY_SOCKET`** (not even `--status` or
  `--dry-run`): on its own it picks the kitty it runs in, which is the owner's. Use
  `bash scripts/test-kitty.sh relaunch`, or `NL_KITTY_SOCKET=unix:@ninelives-test-kitty`.
- **Never `kitty @` without `--to`**, or with an empty one: it falls back to `$KITTY_LISTEN_ON`.
- **No sound on the real speakers.** Tests use stubs; the dev kitty runs muted (`NINELIVES_QUIET=1`).
- **No focus stealing.** Don't focus tabs or windows on the real desktop. Update the dev kitty with
  `bash scripts/dev-kitty.sh reload` (no new window); `restart`/`start` open a window that COSMIC
  focuses, so only do that when there's no dev kitty yet.
- **No desktop-wide screenshots**, except through the `ninelives-desktop` MCP server
  (`tools/desktop-mcp/server.py`, owner-approved 2026-11-27, for checking things only the real desktop
  can show, like the cat's `kitten panel` on COSMIC). Everything else takes pixels from the hidden test
  kitty (`test-kitty.sh shot`). That server never clicks or types; its panels can't take focus and stop
  on their own within 60 s. Keep its screenshots out of the repo and out of anything published.
- **No desktop attention requests.** kitty's `request_attention` makes COSMIC raise and focus kitty
  (seen 2026-11-22); NineLives must not use it.
- `pkill -f` / `pgrep -f` can match your own shell: use patterns like `"[-]-listen-on …"`.

## Where to test
| Kitty | What | How |
| --- | --- | --- |
| hidden test kitty | Xvfb display `:97`, socket `unix:@ninelives-test-kitty`, stubbed sounds, its own config and state | `bash scripts/test-kitty.sh start [dark\|light] [WxH]`, `k …`, `shot NAME`, `sounds`, `stop` |
| dev kitty | a visible window with its own config (`~/.cache/ninelives-dev`), muted | `bash scripts/dev-kitty.sh start\|reload\|stop` |
| cat MCP server | the hidden test kitty, driven by an agent: Nine's clicks, menu, bubble, drag, hover, keys, settings, screenshots, clips, a smoke test | `claude mcp add --scope local ninelives-cat -- python3 tools/cat-mcp/server.py` (the owner registers it), then its tools (`start`, `cat_click`, `clip`, `smoke_test`, …) |
| unit tests | fake kitty modules, no display | `python3 -m unittest discover -s tests` |
| everything | syntax, unit tests, install, sounds and loudness, links, test-kitty E2E | `bash scripts/check.sh` (`--quick` skips the test kitty) |

- Only one agent at a time may use the hidden test kitty (one display, one socket).
- Click on the test display with `python3 scripts/xclick.py :97 X Y` (XTest; never the real pointer).
  `$NINELIVES_STATE/sidebar.txt` says which tabs are shown, their agent marks and where the buttons are.
- Run the relaunch only against the test kitty: `NL_KITTY_SOCKET=unix:@ninelives-test-kitty`.
- `bash scripts/check.sh` must pass before every commit (gate on its exit status).

## kitty internals
- `config/tab_bar.py` monkeypatches kitty internals (TabBar, TabManager, Boss). Every patch checks what
  it relies on and switches itself off if kitty renamed it, and carries a `_vye_patched` guard.
- Patches stay installed across a config reload, so they reach the current code through hooks on
  `kitty.tab_bar` (`_vye_*` attributes). New behaviour behind an existing patch needs a hook, or it only
  appears after a kitty restart.
- Read kitty's source for the installed version (0.51) before relying on an internal; don't guess.

## Hard problems go to a high-effort sub-agent
For difficult or complex work (kitty internals, tricky features, deep reviews), spawn a sub-agent with
high effort instead of working it out at medium effort. Brief it fully: the goal, the files, the rules
above, and "don't commit; report back". Routine work (docs, tests, small tweaks) stays in the main
thread. Review its changes before committing.

## After a change
- Keep README, the wiki (`docs/wiki/`), the F1 sheet (`config/shortcuts.sh`) and the tips
  (`config/tips.sh`) in step with behaviour; add a line to `docs/wiki/Whats-New.md`.
- Text ≥ 4.5:1 and icons ≥ 3:1 in both themes (check light and dark screenshots). Use palette colours,
  not SGR dim, for secondary text.
- Sounds stay subtle: rebuild with `python3 scripts/make-sounds.py`; `check.sh` checks loudness.
- Publish the wiki after doc changes: `bash scripts/publish-wiki.sh`.

## Public repo hygiene
- Before posting a commit, PR, issue or comment, scan its text and diff for local paths, host names,
  user names, e-mail addresses and tokens; leave them out.
- Test fixtures and examples use made-up names (`/w/proj`, `code/webapp`, `abc-123`), never real ones.
- The Gauntlet (`.github/workflows/gauntlet.yml`) runs `check.sh` on every PR; keep it green, keep
  every action and download pinned (commit SHA or SHA-256), and never give a job that runs PR code
  write permissions or secrets.

## Issues and pull requests you write
Templates only fill in the web form, and `gh pr create --body` or the API skips them, so every issue
and pull request body you write follows this order itself (the same as the templates in `.github/`):
1. **In plain words**: one or two sentences anyone could follow, with no code names, file names or
   acronyms: what changes for someone using NineLives, or what goes wrong today.
2. **Type**: one of Bug fix · New feature · Improvement · Docs · Maintenance (dependencies, checks,
   tooling) · Security.
3. **Who notices**: users, contributors, or nobody (internal only).
4. **Why**: the problem or need, in everyday terms.
5. **What changed** (pull request), **What you'd like** (idea) or **Steps to see it** (bug): a short list.
6. **How it was checked**: tests, checks by hand, screenshots (the pull request template's checklist).
7. **Technical details**: files, functions, logs, links, issue numbers. Jargon goes here, and only here.

The title says the outcome in plain words ("Fix: the sidebar no longer flickers when a tab closes"),
not the code ("fix tab_bar debounce").

## Commits and pushing
- Commit as the repo's configured git user on `main`; push to `origin`. Commit or push only when the
  owner asked for it in the session.
- End commit messages with the attribution lines the session gives you.
- Never commit secrets.
