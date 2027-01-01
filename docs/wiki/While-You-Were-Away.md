# While you were away

Come back from lunch, type `kitty-away`, and see what your tabs did:

```
While you were away (12:50 to 14:59, 2 h 8 min)

✓ 1 finished
    13:40  npm run build

⚠ 1 tab waited for you
    12:34  Fix the login bug: 2 h 25 min, still waiting at 14:59
```

## Turn it on
1. Build the report once, from the NineLives folder: `bash scripts/build-away.sh`. It needs
   [Blood](https://github.com/anomalyco/blood) 0.0.30 and Clang 16 or newer, and downloads
   nothing. On ARM it needs Clang 18 or newer; on Apple silicon Macs, Apple Clang 17 or newer.
2. `kitty-away on` (or **Tab history** in the settings, ⚙).

It can only tell you about the time since you turned it on. NineLives works the same without any of this.

## Use it
| Type | You get |
| --- | --- |
| `kitty-away` | your last break: 10 minutes or more without a key or click in kitty |
| `kitty-away --since 2h` | the last two hours (`s`, `m`, `h` or `d`) |
| `kitty-away --no-guard` | the report without HOL Guard's line |
| `kitty-away off` | stops, and deletes what was noted |

- **Finished** and **failed** are your agents, and plain commands that ran 15 seconds or more.
  A command you stopped with Ctrl+C isn't listed. (Telling failed from finished needs kitty's shell
  integration, which is on by default; without it every command counts as finished.)
  Not listed yet: a script you start by its own name (`./deploy.sh`), and a pipeline whose first
  program ends before the rest (`cat list | xargs …`). A command typed inside a shell you started
  yourself (`nix-shell`, `sudo -s`) is listed under that shell's name.
- **Waited for you** counts from when the tab asked until you answered or closed it. A question you
  answered as you left isn't listed: it didn't wait for you.
- **HOL Guard**, if you have it, adds a line: how many actions it allowed, held for your OK or blocked.
  Guard lists only its newest 50, so after a busy time the line says "at least". The line comes last,
  so the report never waits for it; if Guard doesn't answer in 15 seconds, the report says so.

## What it keeps
One small file on this computer, `~/.local/state/ninelives/history.tsv`, that only you can read: the
time, what happened and a name. A command is noted by its program and subcommand (`npm run build`),
even with `kitty-commands full`, because the rest can hold a password; a name you or an agent gave the
tab is noted as it is. `history.seen` and `history.alive` next to it are empty: their dates say when you last used kitty and
when it last ran. Old lines go when it reaches
256 KB. The report only reads: it changes nothing and approves nothing.
