# ninelives-away

Says what your NineLives tabs did while you were away: which finished, which failed, and which waited
for you and for how long. With [HOL Guard](https://github.com/hashgraph-online/hol-guard) installed it
adds one line on what Guard allowed, held for your OK or blocked.

```
While you were away (12:50 to 14:59, 2 h 8 min)

✓ 1 finished
    13:40  npm run build

⚠ 1 tab waited for you
    12:34  Fix the login bug: 2 h 25 min, still waiting at 14:59

HOL Guard: 40 allowed, 1 held for your OK, 2 blocked
```

It is optional: NineLives works the same without it. It is written in
[Blood](https://github.com/anomalyco/blood), a new language that is still changing, so the version is
pinned (0.0.30). Building needs Blood and Clang 16 or newer; on ARM, Clang 18 or newer, and on Apple
silicon Macs, Apple Clang 17 or newer.

- **Build and install:** `bash scripts/build-away.sh` from the NineLives folder, then `kitty-away on`.
- **Test:** `blood test` in this folder.

**What it touches.** It reads one file, `history.tsv` in NineLives' state folder, and runs
`hol-guard receipts --json`, which only lists. It writes nothing, approves nothing and never uses the
network. From Guard's answer it keeps each receipt's time and decision, nothing else.

**The history file** has one line per event, with tabs between `time`, `event`, `kitty` (its process
number), `window` and `name`. Events: `waits`, `answered`, `done`, `failed`, `closed`, `gone` (that
kitty ended) and `back` (where `window` is the time you left). Lines it doesn't know are skipped.
