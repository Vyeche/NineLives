#!/usr/bin/env python3
"""kitty-tabs.py — read `kitty @ ls` (JSON on stdin) for kitty-relaunch.sh.

    kitty @ ls | python3 scripts/kitty-tabs.py session [SAVED]  a kitty session file that reopens it all
    kitty @ ls | python3 scripts/kitty-tabs.py show [SAVED]     what that file reopens, for people (--dry-run, log)
    kitty @ ls | python3 scripts/kitty-tabs.py refocus    window ids to focus after starting from it
    kitty @ ls | python3 scripts/kitty-tabs.py snapshot   one line per tab: folder US command US name US active
    kitty @ ls | python3 scripts/kitty-tabs.py busy       one line per busy tab: number, why, title
    kitty @ ls | python3 scripts/kitty-tabs.py kitty-pid  the pid of the kitty these windows run in
    python3 scripts/kitty-tabs.py sockets                 which kitty to restart: candidate sockets
(US is \x1f: tabs would collapse an empty name field when the shell splits the line.)
SAVED: a session file kitty wrote itself (`kitty @ action save_as_session --save-only FILE`); its
layout states are used where they match a tab's windows, so a zoomed tab (Ctrl+Alt+Z) keeps its splits.

How each window comes back (every pane of a split tab, each in its own folder):
  - Claude with a session id (claude --resume <id>) resumes that session.
  - Claude without one: `claude --continue` (the newest session in that folder), but only when no
    other Claude pane shares the folder (--continue could pick that one's session); otherwise a shell
    with a hint to `claude --resume`.
  - omp continues its last session; anything else becomes a shell in the same folder.
  - A shell is kitty's own (launch with no command), so kitty's shell integration works in it
    (prompt jumps, the last command's output, the folder it reports). An agent runs under
    `launch --hold`: when it exits, kitty starts that same shell in its place.
plan() decides all of it, folder fallbacks included; session, show and snapshot only write it out,
  so --dry-run and the log say exactly what the session file opens.
session: splits come back in the same layout and sizes (kitty's layout_state, as save_as_session
  writes it), with the pane you were in focused; a tab without a layout state comes back as one
  window (its active one). Tab names you set (Ctrl+Shift+R; kitty's title_overridden) come back, and
  so does the tab you were on. A folder that no longer exists becomes your home folder (a Claude
  pane without a session id then gets a hint, not `claude --continue`, which would pick home's).
snapshot: the same for each tab's active pane (command empty for a shell); name is the tab's own
  name if you renamed it, else empty; active is 1 for the tab you were on.
busy: tabs a restart would interrupt (see kitty-relaunch.sh --status), each with its title; a command
  line a shell set as the title is cut to its program and subcommand, as in the sidebar
  (config/command_title.py), so the log never holds its arguments.
kitty-pid: a window's pid can be a process kitty started under a wrapper (launch --hold runs the
  command under kitten), so its parents are followed up to kitty itself (from /proc; on macOS,
  which has none, from one `ps` listing).
sockets (no stdin): "here ADDRESS" for the kitty this runs in ($KITTY_LISTEN_ON), then "found ADDRESS"
  for every other kitty of yours with a remote-control socket (one started with --listen-on, or one
  with NineLives' listen_on from kitty.conf; on macOS, ninelives-macos.conf's in the temp folder;
  kittys are found in /proc, or with `ps` on macOS). The test and dev kittys' sockets are never offered:
  their own scripts restart them. kitty-relaunch.sh uses the first one that answers.
Tabs from every kitty OS window on the socket are included, in order (they reopen in one window).
"""
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile

SHELLS = {"bash", "sh", "zsh", "fish", "dash"}
AGENTS = {"claude", "omp", "opencode", "codex", "aider", "gemini"}   # idle at their prompt != busy
RUNTIMES = {"node", "bun"}          # an agent when running one (node …/claude), else a command
# programs that just sit open: a restart loses nothing that matters
IDLE_OK = {"vim", "nvim", "vi", "nano", "micro", "hx", "emacs", "less", "more", "man", "most",
           "htop", "top", "btop", "watch", "tmux", "screen", "ssh", "kitten", "cat", "tail"}
SPINNER_RE = re.compile(r"[◐◑◒◓⠁-⣿]")
CLAUDE_EXITED = '; echo; echo "[Claude exited. This is a normal shell now.]"'
US = "\x1f"
FOCUS_VAR = "ninelives_focus"       # marks the pane to focus in a split tab (see refocus)
COLOUR_VAR = "ninelives_colour"     # the colour you gave a tab, on each of its panes (tab_bar.py: TINTS)
COLOURS = {"red", "yellow", "green", "teal", "blue", "purple", "pink"}   # any other value is dropped
# kitty reads a session file with str.splitlines(), which also breaks lines at these: one inside a
# name, folder or command would split its line, and kitty then opens only an error window
LINE_BREAKS = "\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"


def _has_break(s: str) -> bool:
    return any(c in LINE_BREAKS for c in s)


def _name(arg: str) -> str:
    return os.path.basename(arg or "")


# flags whose value is the next argument (`node --require ./x.js …/claude`): not the script. Each
# runtime its own (tried on node 25 and bun 1.4): bun has no --experimental-loader or --input-type
# (it runs the word after them), and its -c/--config takes a value only as --config=FILE
RUNTIME_VALUE_FLAGS = {
    "node": {"-r", "--require", "--import", "--loader", "--experimental-loader", "-C", "--conditions",
             "--env-file", "--title", "--input-type"},
    "bun": {"-r", "--preload", "--require", "--import", "--conditions", "--env-file", "--title", "--cwd",
            "-l", "--loader", "-d", "--define", "--tsconfig-override"},
}
# flags that run no script file: a package.json script (`node --run NAME`: a name, not a program,
# and it starts its own worker) or code given inline
NO_SCRIPT_FLAGS = {"--run", "-e", "--eval", "-p", "--print"}


def _script_index(cmdline):
    """For `node [--flags] script …` the script's index, else None."""
    if not cmdline or _name(cmdline[0]) not in RUNTIMES:
        return None
    takes_value = RUNTIME_VALUE_FLAGS[_name(cmdline[0])]
    i = 1
    while i < len(cmdline):
        a = cmdline[i]
        if not a.startswith("-"):
            return i
        if a.split("=", 1)[0] in NO_SCRIPT_FLAGS:
            return None
        i += 2 if a in takes_value else 1
    return None


def _claude_args(cmdline):
    """The arguments after `claude` (also as `node [--flags] …/claude`), or None."""
    if cmdline and _name(cmdline[0]) == "claude":
        return cmdline[1:]
    i = _script_index(cmdline)
    if i is not None and _name(cmdline[i]) == "claude":
        return cmdline[i + 1:]
    return None


def _session_id(args):
    """The session id from --resume ID, -r ID, --session-id ID (or the --flag=ID forms)."""
    for i, arg in enumerate(args):
        for flag in ("--resume", "-r", "--session-id"):
            if arg.startswith(flag + "=") and len(arg) > len(flag) + 1:
                return arg[len(flag) + 1:]
            if arg == flag and i + 1 < len(args) and not args[i + 1].startswith("-"):
                return args[i + 1]
    return None


def _active_window(tab):
    return next((w for w in tab["windows"] if w.get("is_active")), tab["windows"][0])


def _run_shell_cwd(w):
    """The folder of a `kitten run-shell --cwd=FOLDER …` in the window's foreground, or None.
    kitty reports the folder of a window's first process: for a pane session() reopened in a
    folder with a $ in it, that is kitten's (home) until the agent exits; FOLDER is the pane's."""
    for p in w.get("foreground_processes") or []:
        c = p.get("cmdline") or []
        if len(c) > 2 and _name(c[0]) == "kitten" and c[1] == "run-shell":
            for i, a in enumerate(c[2:], 2):
                if not a.startswith("-"):
                    break                               # the command: its options aren't kitten's
                if a.startswith("--cwd="):
                    return a[len("--cwd="):] or None
                if a == "--cwd" and i + 1 < len(c):
                    return c[i + 1]
    return None


def _reopen(w):
    """How to bring one window back: (command for bash -lc, kind, folder); "" for a plain shell."""
    cwd = _run_shell_cwd(w) or w["cwd"]
    for p in w.get("foreground_processes") or []:
        c = p.get("cmdline") or []
        args = _claude_args(c)
        if args is not None:
            sid = _session_id(args)
            if sid:
                return f"claude --resume {shlex.quote(sid)}{CLAUDE_EXITED}", "claude-id", cwd
            return "", "claude-new", cwd              # decided once every pane is known (plan)
        if c and _name(c[0]) == "omp":
            rest = [a for a in c[1:] if a not in ("-c", "--continue")]
            return "omp " + " ".join(shlex.quote(a) for a in rest + ["--continue"]), "omp", cwd
    return "", "shell", cwd


def _hint(text):
    """A pane that comes back as a shell, with a line saying why."""
    return f'echo "[{text}]"', "hint"


def _leaves(pairs):
    """Group ids in a splits pairs tree ({"one": id | pair, "two": …, "horizontal", "bias"})."""
    if isinstance(pairs, dict):
        return [g for k in ("one", "two") if k in pairs for g in _leaves(pairs[k])]
    return [pairs] if isinstance(pairs, int) else []


def _panes(tab, state=None):
    """The windows to reopen in a tab, and the layout state that arranges them.

    With kitty's layout_state (kitty 0.43+ `kitty @ ls`, or the tab's state from save_as_session,
    which also keeps a zoomed tab's splits): one window per window group, in kitty's order. A group
    is a window plus any overlay on top of it (a search box, the F1 sheet); the window underneath
    comes back. Without a usable state: the active window only, as before splits were restored.
    Returns (state with only those windows, [(window, is_active_pane)]) or (None, [(window, True)])."""
    wins = {w.get("id"): w for w in tab["windows"]}
    active = _active_window(tab)
    state = state or tab.get("layout_state")
    try:
        groups = state["all_windows"]["window_groups"]
        bases = [next(i for i in g["window_ids"] if i in wins) for g in groups]
        gids = [g["id"] for g in groups]
        trees = [state.get("pairs")] + [o.get("pairs") for o in (state.get("other_layouts") or {}).values()]
        if not bases or len(set(bases)) != len(bases) or any(
                t is not None and sorted(_leaves(t)) != sorted(gids) for t in trees):
            raise ValueError("layout state does not match the tab's windows")
    except (KeyError, TypeError, AttributeError, StopIteration, ValueError):
        return None, [(active, True)]
    focus = next((b for g, b in zip(groups, bases) if active.get("id") in g["window_ids"]), bases[0])

    def only_bases(st):
        st = dict(st)
        aw = dict(st["all_windows"])
        aw["window_groups"] = [dict(g, window_ids=[b]) for g, b in zip(aw["window_groups"], bases)] \
            if [g["id"] for g in aw["window_groups"]] == gids else aw["window_groups"]
        st["all_windows"] = aw
        if st.get("other_layouts"):
            st["other_layouts"] = {k: only_bases(v) if isinstance(v, dict) and "all_windows" in v else v
                                   for k, v in st["other_layouts"].items()}
        return st
    return only_bases(state), [(wins[b], b == focus) for b in bases]


def _tab_name(tab, w):
    if "title_overridden" in tab:                       # kitty 0.50+: set by Ctrl+Shift+R
        return tab.get("title", "") if tab["title_overridden"] else ""
    # a kitty without the flag: compare titles
    return tab.get("title", "") if tab.get("title", "") != w.get("title", "") else ""


def _window_ids(state):
    try:
        return frozenset(i for g in state["all_windows"]["window_groups"] for i in g["window_ids"])
    except (KeyError, TypeError):
        return None


def _colour(tab):
    """The colour you gave the tab, or "". Programs can set window variables: only known names count."""
    found = ((w.get("user_vars") or {}).get(COLOUR_VAR) for w in tab["windows"])
    return next((c for c in found if isinstance(c, str) and c in COLOURS), "")


def plan(tabs, saved_states=None, isdir=os.path.isdir, home=None, realpath=os.path.realpath):
    """What to reopen: one dict per tab with its name, its colour, whether it was the active tab, its layout
    and layout state, and its panes. saved_states: layout states from kitty's own save_as_session
    file, keyed by their window ids (see saved_layout_states).
    Each pane: cwd (the folder it opens in), was (the folder it had), cmd (run by bash -lc under
    launch --hold; "" for a plain shell), what (cmd for people), kind, id, focus. Every decision is
    made here, so session, show and snapshot can't disagree."""
    home = home or os.path.expanduser("~")
    out = []
    for tab in tabs:
        saved = (saved_states or {}).get(_window_ids(tab.get("layout_state")) or
                                         frozenset(w.get("id") for w in tab["windows"]))
        state, panes = _panes(tab, saved)
        if state is None and saved is not None:
            state, panes = _panes(tab)
        rows = []
        for w, focus in panes:
            cmd, kind, cwd = _reopen(w)
            rows.append({"cwd": cwd, "was": cwd, "cmd": cmd, "kind": kind, "id": w.get("id"), "focus": focus})
        out.append({"name": _tab_name(tab, _active_window(tab)).replace(US, " ").replace("\n", " "),
                    "active": bool(tab.get("is_active")), "layout": tab.get("layout"),
                    "enabled_layouts": tab.get("enabled_layouts"), "state": state, "panes": rows,
                    "colour": _colour(tab)})
    panes = [r for t in out for r in t["panes"]]
    # Claude without a session id: --continue picks the newest session in the folder, which could
    # be another Claude pane's (with or without an id, in any tab), so only when it's the folder's
    # only Claude pane. Folders are compared by their real path (a symlink and its target are one
    # folder to claude); each pane still opens in the path it had.
    claude_per_cwd = {}
    fresh = [r for r in panes if r["kind"] == "claude-new"]
    for r in panes:
        if r["kind"].startswith("claude"):
            key = realpath(r["cwd"])
            claude_per_cwd[key] = claude_per_cwd.get(key, 0) + 1
    for r in fresh:
        if claude_per_cwd[realpath(r["cwd"])] == 1:
            r["cmd"] = "claude --continue" + CLAUDE_EXITED
        else:
            r["cmd"], r["kind"] = _hint("Several Claude tabs were open in this folder: "
                                        "claude --resume to pick yours.")
    for r in panes:
        if not (r["cwd"] and isdir(r["cwd"]) and not _has_break(r["cwd"])):
            r["cwd"] = home         # gone, or a name a session file can't hold (a line break)
            if any(r is f for f in fresh):     # --continue in home would pick an unrelated session
                r["cmd"], r["kind"] = _hint("Claude was open in a folder that no longer exists: "
                                            "claude --resume to find its session.")
        if _has_break(r["cmd"]):    # e.g. an omp argument with a newline in it
            r["cmd"], r["kind"] = _hint("This pane's command could not be brought back.")
        if r["kind"] == "shell":
            r["what"] = "shell"
        elif r["kind"] == "hint":
            r["what"] = "shell, with a note: " + r["cmd"][len('echo "['):-len(']"')]
        else:
            r["what"] = r["cmd"].split(";")[0]
    return out


def snapshot(tabs, isdir=os.path.isdir, home=None):
    """One row per tab, for its active pane: folder US command US name US active."""
    out = []
    for t in plan(tabs, isdir=isdir, home=home):
        r = next(p for p in t["panes"] if p["focus"])
        out.append(US.join((r["cwd"], r["cmd"], t["name"], "1" if t["active"] else "0")))
    return out


def saved_layout_states(text):
    """Layout states from a session file kitty wrote (save_as_session), keyed by their window ids.
    Unlike `kitty @ ls`, these keep a zoomed tab's splits (Ctrl+Alt+Z: the stack layout remembers
    them under other_layouts)."""
    states = {}
    for line in text.splitlines():
        if line.startswith("set_layout_state "):
            try:
                st = json.loads(line.split(" ", 1)[1])
            except ValueError:
                continue
            ids = _window_ids(st)
            if ids:
                states[ids] = st
    return states


def _kitten():
    """The kitten next to the kitty that opens the session (kitty-relaunch.sh says which in
    $NL_KITTEN), so a folder with a $ in it reopens even where kitten isn't on PATH."""
    k = os.environ.get("NL_KITTEN", "")
    return k if k and os.path.isabs(k) else "kitten"


def _launch_args(r, home, kitten="kitten"):
    """The launch options and command that open pane r (see plan) where plan says.
    A shell: kitty's own (no command), which gets kitty's shell integration; bash -c would not
    (kitty skips it for a shell given a command). A command: --hold, so kitty starts that shell
    when it exits (kitty runs it under `kitten run-shell`).
    kitty expands $VARS in launch options, and once more in --cwd with no way to escape them, so a
    folder with a $ in it can't be a --cwd: `kitten run-shell --cwd` starts the shell there (with
    shell integration) and the command cd's there first."""
    cwd, cmd = r["cwd"], r["cmd"]
    if "$" not in cwd:
        return ["--cwd=" + shlex.quote(cwd)], (["--hold", "bash", "-lc", shlex.quote(cmd)] if cmd else [])
    opts = ["--cwd=" + shlex.quote(home)] if "$" not in home else []
    run = [shlex.quote(kitten), "run-shell", shlex.quote("--cwd=" + cwd)]
    if cmd:
        run += ["bash", "-lc", shlex.quote(f"cd -- {shlex.quote(cwd)} 2>/dev/null; {cmd}")]
    return opts, run


def session(tabs, saved_states=None, isdir=os.path.isdir, home=None, kitten=None):
    """A kitty session file that reopens every tab, with its splits, names, active pane and active
    tab. It follows what kitty's own save_as_session writes: `set_layout_state` arranges the windows
    whose `kitty-unserialize-data` ids it names, so the pairs tree and split sizes come back as they
    were. A tab without a usable layout state comes back as one window (its active one)."""
    home, kitten = home or os.path.expanduser("~"), kitten or _kitten()
    lines, active = [], None
    for i, t in enumerate(plan(tabs, saved_states, isdir, home)):
        # kitty expands $VARS in a tab name ($$ is a literal $)
        name = "".join(" " if c in LINE_BREAKS else c for c in t["name"]).replace("$", "$$")
        lines.append(("new_tab " + name).rstrip())
        if t["layout"]:
            lines.append(f"layout {t['layout']}")
        if t["enabled_layouts"]:
            lines.append("enabled_layouts " + ",".join(t["enabled_layouts"]))
        if t["state"] is not None:
            lines.append("set_layout_state " + json.dumps(t["state"]))
        for r in t["panes"]:
            parts = ["launch"]
            if t["state"] is not None:
                parts.append(shlex.quote("kitty-unserialize-data=" + json.dumps({"id": r["id"]})))
            opts, run = _launch_args(r, home, kitten)
            parts += opts
            if r["focus"] and len(t["panes"]) > 1:
                parts.append(f"--var={FOCUS_VAR}=1")       # for refocus, after kitty has started
            if t["colour"]:
                parts.append(f"--var={COLOUR_VAR}={t['colour']}")
            lines.append(" ".join(parts + run))
            if r["focus"]:
                lines.append("focus")
        lines.append("")
        if t["active"]:
            active = i
    if active is not None:
        lines.append(f"focus_tab {active}")
    return lines


def refocus(tabs):
    """Run on the new kitty right after it started from the session file: the window ids to focus,
    in order, so every split tab has the pane you were in. With focus_follows_mouse the pane under
    the mouse can take the focus as the new window opens (seen on the hidden test kitty). Each id
    is a pane the session marked (launch --var) that isn't its tab's active pane; the active tab's
    pane comes last, since focusing a window also switches to its tab. Nothing when all is right."""
    def marked(tab):
        return next((w for w in tab["windows"] if (w.get("user_vars") or {}).get(FOCUS_VAR) == "1"), None)
    active_tab = next((t for t in tabs if t.get("is_active")), None)
    out, last = [], None
    for tab in tabs:
        w = marked(tab)
        if w is not None and not w.get("is_active"):
            if tab is active_tab:
                last = w.get("id")
            else:
                out.append(w.get("id"))
    if out and last is None and active_tab is not None:
        last = _active_window(active_tab).get("id")         # back to the tab you were on
    if last is not None:
        out.append(last)
    return [str(i) for i in out]


def show(tabs, saved_states=None, isdir=os.path.isdir, home=None):
    """What the session file opens, for people: per pane its folder and what runs there."""
    lines = []
    for i, t in enumerate(plan(tabs, saved_states, isdir, home), 1):
        many = len(t["panes"]) > 1
        for n, r in enumerate(t["panes"]):
            extra = ""
            if n == 0:
                extra += (f'  name "{t["name"]}"' if t["name"] else "") + ("  (active)" if t["active"] else "")
                if many:
                    extra += f"  [{t['layout'] or 'split'}: {len(t['panes'])} panes]"
            if many and r["focus"]:
                extra += "  (active pane)"
            where = r["cwd"]
            if r["cwd"] != r["was"]:
                was = " ".join("".join(" " if c in LINE_BREAKS else c for c in (r["was"] or "")).split())
                where += f"  (instead of {was or 'no folder'}: not there)"
            lines.append((f"{i:>3}  " if n == 0 else "     + ") + where)
            lines.append(f"       {r['what']}{extra}")
    return lines


def _is_agent(c):
    """An agent's command line: claude, or node [--flags] …/claude."""
    name = _name(c[0])
    if name in RUNTIMES:
        i = _script_index(c)
        return i is not None and _name(c[i]) in AGENTS
    return name in AGENTS


def _agent_helper(p, agents, stat):
    """Whether process p was started by one of the agents (pids): an agent's MCP servers share its
    foreground process group, but a restart resumes the agent and it starts them again."""
    pid = p.get("pid")
    if not agents or not isinstance(pid, int):
        return False
    for _ in range(20):
        try:
            pid = stat(pid)[1]
        except (OSError, ValueError, IndexError):
            return False
        if pid in agents:
            return True
        if pid <= 1:
            return False
    return False


def _command(w, stat=None):
    """A running command a restart would kill, e.g. "make" or "node migrate.js", or "".
    stat: how a process's parent is read (default: /proc, or ps on macOS)."""
    procs = w.get("foreground_processes") or []
    agents = {p.get("pid") for p in procs
              if isinstance(p.get("pid"), int) and _is_agent(p.get("cmdline") or [""])}
    for p in procs:
        c = p.get("cmdline") or [""]
        name = _name(c[0])
        if _is_agent(c):
            continue                        # claude, node [--flags] …/claude idling at its prompt
        if name in SHELLS | IDLE_OK or not name:
            continue
        if agents:
            stat = stat or _stat_reader()
            if _agent_helper(p, agents, stat):
                continue                    # an agent's MCP server (gitea-mcp, node server.ts, …)
        if name in RUNTIMES:
            i = _script_index(c)
            return f"{name} {_name(c[i]) if i is not None else ''}".strip()
        return name
    return ""


def _proc_stat(pid):
    """(comm, ppid) of a process, from /proc/<pid>/stat."""
    with open(f"/proc/{pid}/stat", "rb") as f:
        raw = f.read().decode("utf-8", "replace")
    comm = raw[raw.index("(") + 1:raw.rindex(")")]
    return comm, int(raw[raw.rindex(")") + 1:].split()[1])


def _ps(args, run=subprocess.run) -> str:
    """The output of `ps ARGS` ("" if ps fails)."""
    try:
        return run(["ps", *args], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def ps_stats(text):
    """{pid: (name, ppid)} from `ps -A -ww -o pid=,ppid=,comm=`. macOS's comm is the program's path
    (/Applications/kitty.app/Contents/MacOS/kitty), which may have spaces: the rest of the line."""
    out = {}
    for line in text.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            out[int(parts[0])] = (os.path.basename(parts[2].strip()), int(parts[1]))
    return out


def _stat_reader(has_proc=None, ps=_ps):
    """How kitty_pid reads a process: /proc/<pid>/stat where there is a /proc (Linux), else a
    lookup in one `ps` listing of every process (macOS)."""
    if has_proc is None:
        has_proc = os.path.isdir("/proc/self")
    if has_proc:
        return _proc_stat
    table = ps_stats(ps(["-A", "-ww", "-o", "pid=,ppid=,comm="]))

    def stat(pid):
        if pid not in table:
            raise OSError(f"no process {pid}")
        return table[pid]
    return stat


def kitty_pid(tabs, stat=_proc_stat):
    """The pid of the kitty these windows run in: from a window's pid up through its parents to the
    first process named kitty (a window's pid can be its command under a wrapper kitty put in
    between, such as kitten run-shell for launch --hold). None if there is none. The walk starts at
    the window's parent: a window can itself run a process called kitty (kitty +runpy, kitty @ …)."""
    for tab in tabs:
        for w in tab["windows"]:
            try:
                pid = stat(w["pid"])[1] if isinstance(w.get("pid"), int) else None
            except (OSError, ValueError, IndexError):
                continue
            for _ in range(8):
                if not isinstance(pid, int) or pid <= 1:
                    break
                try:
                    comm, ppid = stat(pid)
                except (OSError, ValueError, IndexError):
                    break
                if comm == "kitty":
                    return pid
                pid = ppid
    return None


def _load_command_title():
    """config/command_title.py (the sidebar's rule for command-line titles), or None."""
    try:
        import importlib.util
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config", "command_title.py")
        spec = importlib.util.spec_from_file_location("ninelives_command_title", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


def _busy_title(w):
    """A window's title for --status and the log: a command line its shell set is cut to its
    program and subcommand, as in the sidebar (always: the log is a file)."""
    title = w.get("title", "") or ""
    if w.get("title_overridden"):
        return title
    ct = _load_command_title()
    if ct is None:
        return os.path.basename(title.split()[0]) if title.split() and title == w.get("last_reported_cmdline") else title
    names = [_name((p.get("cmdline") or [""])[0]) for p in w.get("foreground_processes") or []]
    return ct.shown_title(title, w.get("last_reported_cmdline") or "", bool(w.get("at_prompt")), names)


def busy(tabs):
    out = []
    for i, tab in enumerate(tabs, 1):
        for w in tab["windows"]:
            states = {r.get("state") for r in w.get("program_status") or []}
            why = ("working" if "working" in states else "needs you" if "blocked" in states
                   else "spinner" if SPINNER_RE.search(w.get("title", "")[:6])
                   else "command" if _command(w) else "")
            if why:
                out.append(f"{i:>3}  {why:<9}  {_busy_title(w)[:50]}")
                break
    return out


# Sockets kitty-relaunch.sh never picks by itself: the hidden test kitty and the dev kitty
# (scripts/test-kitty.sh, scripts/dev-kitty.sh). A restart started from inside them would bring them
# back with your desktop's environment (real config, display and sounds), so only NL_KITTY_SOCKET
# can point the restart at them.
OWN_SOCKETS = {"unix:@ninelives-test-kitty", "unix:@ninelives-dev-kitty"}
# listen_on in config/kitty.conf: $XDG_RUNTIME_DIR/ninelives-kitty-<pid>; on macOS (ninelives-macos.conf)
# the same name in the temp folder ($TMPDIR)
CONFIG_SOCKET = "ninelives-kitty-"


def _listen_on(argv):
    """The --listen-on address in a kitty command line, or None."""
    for i, a in enumerate(argv):
        if a == "--listen-on" and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith("--listen-on="):
            return a.split("=", 1)[1]
    return None


def socket_candidates(env, kitty_cmdlines=(), runtime_files=()):
    """[(where, address)]: where is "here" for the kitty this runs in, "found" for others.
    env: the environment; kitty_cmdlines: argv lists of your running kitty processes;
    runtime_files: socket files in $XDG_RUNTIME_DIR (macOS: the temp folder) named like NineLives' listen_on."""
    out, seen = [], set(OWN_SOCKETS)
    here = env.get("KITTY_LISTEN_ON", "")
    # fd:N is a connection kitty hands one launched program (launch --allow-remote-control), not a socket
    if here.startswith(("unix:", "tcp:")) and here not in seen:
        out.append(("here", here))
        seen.add(here)
    found = [_listen_on(argv) for argv in kitty_cmdlines]
    found += ["unix:" + f for f in sorted(runtime_files)]
    for addr in found:
        if addr and addr.startswith(("unix:", "tcp:")) and addr not in seen:
            out.append(("found", addr))
            seen.add(addr)
    return out


def _is_kitty(argv):
    return bool(argv) and os.path.basename(argv[0]) == "kitty" and len(argv) > 1 and not argv[1].startswith("+")


def ps_kitties(text, uid):
    """argv of each kitty process of yours from `ps -A -ww -o uid=,args=` (where there is no /proc:
    macOS). ps joins a command's arguments with spaces, so one with a space in it comes back split;
    what matters here, a --listen-on address, has none."""
    out = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) > 1 and parts[0] == str(uid) and _is_kitty(parts[1:]):
            out.append(parts[1:])
    return out


def _running_kitties(ps=_ps):
    """argv of each kitty process you own (from /proc; with ps where there is no /proc)."""
    out = []
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return ps_kitties(ps(["-A", "-ww", "-o", "uid=,args="]), os.getuid())
    for pid in pids:
        try:
            if os.stat(f"/proc/{pid}").st_uid != os.getuid():
                continue
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                argv = [a.decode("utf-8", "replace") for a in f.read().split(b"\0") if a]
        except OSError:
            continue
        if _is_kitty(argv):
            out.append(argv)
    return out


def _runtime_sockets(env, macos=sys.platform == "darwin"):
    """Socket files named like NineLives' listen_on: in $XDG_RUNTIME_DIR, and on macOS in the temp
    folder, where ninelives-macos.conf's relative listen_on puts them (kitty: tempfile.gettempdir())."""
    dirs = [env.get("XDG_RUNTIME_DIR", "")]
    if macos:
        dirs.append(env.get("TMPDIR") or tempfile.gettempdir())
    out = []
    for d in dirs:
        try:
            out += [os.path.join(d, n) for n in os.listdir(d) if n.startswith(CONFIG_SOCKET)] if d else []
        except OSError:
            pass
    return list(dict.fromkeys(out))         # (the same folder twice, as $TMPDIR and $TMPDIR/)


def all_tabs(data):
    """Tabs from every kitty OS window, in order. Each OS window has its own active tab; only the one
    in the window you were using (focused, else last focused, else the first) stays "active"."""
    chosen = next((o for o in data if o.get("is_focused")), None) or \
        next((o for o in data if o.get("last_focused")), None) or (data[0] if data else None)
    tabs = []
    for o in data:
        for t in o.get("tabs", []):
            tabs.append(dict(t, is_active=bool(t.get("is_active")) and o is chosen))
    return tabs


def main():
    modes = {"snapshot": snapshot, "show": show, "busy": busy, "session": session, "refocus": refocus,
             "kitty-pid": lambda tabs: [str(p) for p in [kitty_pid(tabs, _stat_reader())] if p]}
    args = sys.argv[1:]
    if args == ["sockets"]:
        env = dict(os.environ)
        for where, addr in socket_candidates(env, _running_kitties(), _runtime_sockets(env)):
            print(where, addr)
        return
    if not args or args[0] not in modes or len(args) > (2 if args[0] in ("show", "session") else 1):
        sys.exit(__doc__)
    data = json.load(sys.stdin)
    tabs = all_tabs(data)
    if len(args) == 2:      # kitty's own save_as_session file: layout states, zoomed splits included
        try:
            with open(args[1], encoding="utf-8") as f:
                saved = saved_layout_states(f.read())
        except OSError:
            saved = {}
        out = modes[args[0]](tabs, saved)
    else:
        out = modes[args[0]](tabs)
    for line in out:
        print(line)


if __name__ == "__main__":
    main()
