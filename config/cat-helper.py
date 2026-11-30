#!/usr/bin/env python3
"""cat-helper.py — the cat, drawn, with a speech bubble: what needs you, then a tip, joke or word of
the day. Part of NineLives. It opens only when you ask (Ctrl+Alt+C, a click on the cat at the end of
"+ New tab", `ninelives cat`) and the same key or click closes it again.

    cat-helper.py [panel]   the cat over the current tab: Enter does what the bubble offers,
                            →/n/Space the next thing to say, ←/p the one before, d "don't suggest
                            this again", Esc or q closes; click a button in the bubble, or the cat
    cat-helper.py say       print what it would say, one line each (no kitty needed)

The cat is drawn (config/cat/, built by scripts/make-cat.py) and shown with kitty's graphics
protocol; it makes no sound. While it is open it looks at your tabs once a second (kitty @ ls, the
way the tab search does): a tab that starts waiting makes it jump and say so, a finished one makes it
hop. "Don't suggest this again" is kept in the state folder (cat-helper-hidden).
"""
import base64
import datetime
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import time
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
CAT_DIR = os.path.join(HERE, "cat")
B, R = "\x1b[1m", "\x1b[0m"
MUTED = "\x1b[37m"           # palette colour 7: secondary text that reads in both themes (not SGR dim)
KIND_COLOUR = {"waiting": 3, "error": 1, "done": 2, "badge": 3, "quest": 3,   # as in the sidebar:
               "hello": 4, "tip": 4, "joke": 5, "word": 5}                    # all ≥ 4.5:1 on both themes
TICK = 0.125                 # one frame of a move, as the sidebar cat's
POLL = 1.0                   # seconds between looks at the tabs (only while it is open)
BLINK, FIDGET = 0.22, 0.03   # the dice, rolled once a second: as the sidebar cat's
NIGHT = (23, 6)


def conf_dir() -> str:
    return os.environ.get("KITTY_CONFIG_DIRECTORY") or os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "kitty")


def state_dir() -> str:
    return os.environ.get("NINELIVES_STATE") or os.path.expanduser("~/.local/state/ninelives")


def cells(s: str) -> int:
    return sum(0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in "WF" else 1
               for c in s)


def cut(s: str, width: int) -> str:
    if cells(s) <= width:
        return s
    while s and cells(s) > max(0, width - 1):
        s = s[:-1]
    return s.rstrip() + "…" if width > 0 else ""


def wrap(s: str, width: int, most: int) -> list:
    """s in lines of `width` cells (words kept whole), at most `most`; the last one cut with …"""
    out, line = [], ""
    for word in s.split():
        if line and cells(line) + 1 + cells(word) > width:
            out.append(line)
            line = word
        else:
            line = f"{line} {word}" if line else word
    if line:
        out.append(line)
    if len(out) > most:
        out = out[:most - 1] + [cut(" ".join(out[most - 1:]), width)]
    return [cut(x, width) for x in out]


# ---- what it says ---------------------------------------------------------------------------------
# Short and warm: one line of at most 60 characters where it can be (the sidebar's bubble holds roughly
# 26 to 28 a line at the usual font size), two short sentences at most; nothing an outsider wouldn't get.
JOKES = (
    "Nine lives, eleven tabs. The maths works out.",
    "I tried --resume on my nap. No session id.",
    "Why sit under your tabs? It's warm, and buttons!",
    "My favourite layout is stack: me, on top of things.",
    "I asked an agent to fetch. It wrote fetch().",
    "Some cats knock things off tables. I reorder tabs.",
    "Not asleep. Waiting on a long build, eyes closed.",
    "Scrollback is just a very long tail. I approve.",
    "If it fits, I sit. A split pane fits.",
    "I only run one git command: git purr.",
    "I don't chase the cursor. It comes to me.",
    "My tail is a progress bar. 100% fluff.",
    "I tried Vim once. Still finding the way out.",
    "A watched build never finishes. So I nap by it.",
    "Fluent in three languages: bash, Python and purr.",
    "Ctrl+C is rude. Ask nicely first, then Ctrl+C.",
    "Tabs or spaces? I prefer a sunny windowsill.",
    "Every bug is a moth if you squint. I'm on it.",
    "Favourite exit code: 0. Runner-up: a treat.",
    "I git stash my toys under the sofa.",
    "I'm curious, so I read the man pages. All of them.",
    "Every tab comes back after a restart. Like me.",
    "An amber tab needs you. An amber cat needs dinner.",
    "404: nap not found. Retrying in five minutes.",
    "My code review: looks good, needs more tuna.",
    "sudo nap. Nobody argues.",
)
WORDS = (  # (word, a plain meaning): "word: meaning" in 64 characters at most
    ("overlay", "a window laid over another, like me right now."),
    ("scrollback", "lines that scrolled off the top, kept for you."),
    ("pane", "one part of a split tab, with its own shell."),
    ("socket", "a meeting point two programs talk through."),
    ("escape code", "hidden text that tells a terminal what to do."),
    ("PTY", "a pretend terminal. Your shell talks to it, kitty listens."),
    ("foreground process", "the program your keys go to right now."),
    ("exit code", "the number a program ends with. 0 means it went well."),
    ("prompt", "the text before your cursor: the shell is ready."),
    ("shell integration", "hooks that show kitty where prompts start."),
    ("SIGINT", "the \"please stop\" signal Ctrl+C sends."),
    ("stderr", "where a program writes its errors, apart from stdout."),
    ("PATH", "the folders your shell looks in for commands."),
    ("session id", "an agent chat's name, so --resume can find it."),
    ("dotfile", "a settings file whose name starts with a dot."),
    ("glob", "a pattern like *.py that matches file names."),
    ("pipe", "the | that hands one command's output to the next."),
    ("environment variable", "a named setting, like HOME or PATH."),
    ("working directory", "the folder a command runs in; cd changes it."),
    ("stdin", "where a program reads from: keys, a file or a pipe."),
    ("alias", "your own short name for a longer command."),
    ("background job", "a command running while you type; & starts one."),
    ("signal", "a tiny message to a program: stop, pause, reload."),
    ("history", "the commands you ran before; Ctrl+R searches them."),
    ("symlink", "a file that points to another, like a shortcut."),
    ("tab completion", "press Tab and the shell finishes the name."),
    ("permission", "who may read, change or run a file (ls -l: rwx)."),
)


def tips(path: str = "") -> list:
    """The prompt tips' pool, read from tips.sh's _kitty_tips=( … ) (not run: sourcing it would
    print a tip)."""
    try:
        with open(path or os.path.join(HERE, "tips.sh"), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return []
    m = re.search(r"^_kitty_tips=\(\n(.*?)^\)", text, re.S | re.M)
    if not m:
        return []
    return [s.replace('\\"', '"') for s in re.findall(r'^\s*"((?:[^"\\]|\\.)*)"\s*$', m.group(1), re.M)]


def key_of(kind: str, text: str) -> str:
    """A daily line's name in cat-helper-hidden: its kind and a short hash of its words."""
    return f"{kind}:{hashlib.sha256(text.encode()).hexdigest()[:10]}"


def _legacy_key(kind: str, text: str) -> str:
    """The name lines had in cat-helper-hidden before v1.4.6 (a SHA-1 hash: just a name, nothing
    secret), so a line hidden then stays hidden."""
    h = hashlib.new("sha1", text.encode(), usedforsecurity=False)  # nosemgrep: a file key, not security
    return f"{kind}:{h.hexdigest()[:10]}"


def is_hidden(kind: str, text: str, hidden) -> bool:
    return key_of(kind, text) in hidden or (bool(hidden) and _legacy_key(kind, text) in hidden)


def daily(kind: str, pool, day: int, offset: int, hidden) -> int:
    """Today's pick of a pool: the same all day (keyed on the date), the next one tomorrow (one step
    a day, so every one still left comes round), never one you said not to suggest. `offset` keeps
    the kinds apart. -1 when there is none left."""
    left = [i for i, x in enumerate(pool) if not is_hidden(kind, x if isinstance(x, str) else x[0], hidden)]
    return left[(day + offset) % len(left)] if left else -1


def load_hidden(state: str) -> set:
    try:
        with open(os.path.join(state, "cat-helper-hidden"), encoding="utf-8") as f:
            return {line.strip() for line in f if line.strip()}
    except OSError:
        return set()


def hide(state: str, key: str) -> None:
    """Add a key to cat-helper-hidden. Two helpers open at once can't lose each other's: the file is
    read and replaced under a lock (flock, which macOS has too). Raises OSError when it can't save."""
    os.makedirs(state, exist_ok=True)
    path = os.path.join(state, "cat-helper-hidden")
    with open(path + ".lock", "a", encoding="utf-8") as lock:
        try:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        except ImportError:                           # (no fcntl: not a Unix; nothing to lock with)
            pass
        hidden = load_hidden(state) | {key}
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            f.write("".join(k + "\n" for k in sorted(hidden)))
        os.replace(path + ".tmp", path)


ESC_RE = re.compile("\x1b\\[[0-9;]*m")


def quests(state: str) -> dict:
    """What tab_bar.py wrote to quests.txt (kitty-quests prints it): {"rank", "earned": n, "total": n,
    "rows": [(mark ✓ ✪ → ·, badge, the date earned or "", how)], "next": (badge, how) or None}"""
    out = {"rank": "", "earned": 0, "total": 0, "rows": [], "next": None}
    try:
        with open(os.path.join(state, "quests.txt"), encoding="utf-8") as f:
            lines = [ESC_RE.sub("", line.rstrip("\n")) for line in f]
    except OSError:
        return out
    m = re.search(r"(\d+)/(\d+)\s+rank:\s*(.+?)\s*$", lines[0]) if lines else None
    if m:
        out.update(earned=int(m.group(1)), total=int(m.group(2)), rank=m.group(3))
    for line in lines:
        if "\x1f" not in line:
            continue
        pre, how = line.split("\x1f")[0], line.split("\x1f")[-1]
        r = re.match(r"^\s*([✓✪→·])\s(.+?)(?:\s{2,}(\S+).*)?$", pre)
        if not r:
            continue
        mark, badge, when = r.group(1), r.group(2).strip(), r.group(3) or ""
        out["rows"].append((mark, badge, when, how))
        if mark == "→":
            out["next"] = (badge, how)
    return out


NAME_MOST = 30               # a tab's name in a line: at most this many characters (… after a whole word)


def _short(name: str, most: int = NAME_MOST) -> str:
    """A tab's name short enough for a quick read: whole if it fits, else cut after a word (…)."""
    if len(name) <= most:
        return name
    cut_at = name.rfind(" ", 0, most)
    return (name[:cut_at] if cut_at >= most // 2 else name[:most - 1]).rstrip(" ,.:;-") + "…"


def _tab_words(t) -> str:
    return f"tab {t['n']} “{_short(t['name'])}”"


def _names(ts, most: int = 2) -> str:
    """tab 5 “Write notes”, 8 and 9 (the first by name, then numbers; past `most`: "and 3 more")"""
    rest = [str(t["n"]) for t in ts[1:]]
    if len(rest) > most:
        rest = rest[:most] + [f"{len(rest) - most} more"]
    if not rest:
        return _tab_words(ts[0])
    return _tab_words(ts[0]) + "".join(", " + r for r in rest[:-1]) + " and " + rest[-1]


NUMBER = ("No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine")


def _count(n: int, word: str) -> str:
    return f"{NUMBER[n] if n < len(NUMBER) else n} {word}{'s' if n != 1 else ''}"


def greeting(now: datetime.datetime) -> str:
    h = now.hour
    return ("Hi, night owl!" if h < 5 or h >= 22 else "Good morning!" if h < 12 else "Good afternoon!" if h < 17
            else "Good evening!")


# several ways to say each kind of news, the first the plainest (the helper, Ctrl+Alt+C, always says
# that one). The sidebar's cat, which speaks up by itself, takes turns (vary): never one of the last
# few it used for that kind, so it doesn't say the same words twice in a row. Short: the tab's name
# is most of the line. Each still says which tab and what happened, and the bubble's button goes there.
SAY = {
    "waiting": ("{who} “{name}” needs you.", "Psst, {who_l} “{name}” has a question.",
                "Meow! {who} “{name}” is waiting on you.", "{who} “{name}” wants a word with you."),
    "error": ("{who} “{name}” hit an error.", "Uh-oh, {who_l} “{name}” failed.",
              "Hiss! {who} “{name}” stopped with an error.", "{who} “{name}” ran into trouble."),
    "done": ("Tab {n} “{name}” is done.", "Ta-da! Tab {n} “{name}” finished.", "All done in tab {n} “{name}”.",
             "Tab {n} “{name}” wrapped up. Purr."),
    "hello": ("Nothing needs you right now.", "All quiet on your tabs.", "Your tabs are behaving.",
              "Nothing to report. I'm on watch."),
}
_turns: dict = {}            # kind -> the forms used last (the sidebar's cat's turns; this process only)


def _say(kind: str, vary: bool, seed: str, **kw) -> str:
    forms = SAY[kind]
    if not vary:
        return forms[0].format(**kw)
    used = _turns.setdefault(kind, [])
    start = int(hashlib.sha256(seed.encode()).hexdigest()[:6], 16)
    i = next((j % len(forms) for j in range(start, start + len(forms)) if j % len(forms) not in used),
             start % len(forms))
    _turns[kind] = (used + [i])[-(len(forms) - 1):]
    return forms[i].format(**kw)


def suggestions(tabs, now: datetime.datetime, state: str, conf: str, hidden=frozenset(), tip_pool=None,
                first=None, vary: bool = False, recent=None) -> list:
    """Everything the cat has to say, most important first: tabs waiting for you, tabs that failed,
    tabs that finished (or, with none of those, a hello that says nothing needs you), a badge earned
    today, today's quest; then the day's own lines (a tip, a joke, a word), each the same all day. Each is a dict: kind, key,
    title, text, action (("focus", tab id), ("help",) or None) and its button's words. `first`: the
    id of the tab that started waiting last, offered before the others that wait; `recent`: {kind:
    tab id} the same for "error" and "done" (the tab that failed or finished last). vary: news in
    turns of words (SAY), for the cat that speaks up by itself."""
    out = []
    lead = dict(recent or {})
    lead.setdefault("waiting", first)
    others = [t for t in tabs if not t.get("active")]
    here = next((t for t in tabs if t.get("active")), None)
    for state_name, kind, title in (("blocked", "waiting", "Needs you"), ("error", "error", "Error")):
        ts = [t for t in tabs if t.get("state") == state_name]
        # another tab first (this one is under the cat); of those, the one that just started waiting
        ts.sort(key=lambda t: (t is here, t["id"] != lead.get(kind)))
        if not ts:
            continue
        t = ts[0]
        who = "This tab" if t is here else f"Tab {t['n']}"
        name = _short(t["name"])
        seed = f"{kind}:{t['id']}:{now.date()}"
        if len(ts) == 1:
            text = _say(kind, vary, seed, who=who, who_l=who.lower(), name=name)
        elif kind == "waiting":
            text = f"{_count(len(ts), 'tab')} need you. First up: {who.lower()} “{name}”."
        else:
            text = f"{_count(len(ts), 'tab')} hit errors. First up: {who.lower()} “{name}”."
        text += " Go there?" if t is not here else " Have a look?"
        out.append({"kind": kind, "key": f"{kind}:{t['id']}", "title": title, "text": text,
                    "action": ("focus", t["id"]), "button": "Go there", "ids": [x["id"] for x in ts]})
    done = sorted((t for t in others if t.get("state") == "done"), key=lambda t: t["id"] != lead.get("done"))
    if done:
        t = done[0]
        text = (_say("done", vary, f"done:{t['id']}:{now.date()}", n=t["n"], name=_short(t["name"])) + " Go there?"
                if len(done) == 1 else f"{_count(len(done), 'tab')} are done: {_names(done)}. Go to tab {t['n']}?")
        out.append({"kind": "done", "key": f"done:{t['id']}", "title": "Done", "text": text,
                    "action": ("focus", t["id"]), "button": "Go there", "ids": [x["id"] for x in done]})
    day = now.date().toordinal()
    if not any(s["kind"] in ("waiting", "error", "done") for s in out):
        working = sum(1 for t in tabs if t.get("state") == "working")
        text = greeting(now) + " " + _say("hello", vary, f"hello:{now.date()}:{now.hour}")
        if working:
            text += f" {_count(working, 'tab')} {'is' if working == 1 else 'are'} working."
        out.append({"kind": "hello", "key": "hello", "title": "Hello", "text": text, "action": None})
    if not os.path.exists(os.path.join(conf, "quests-off")):
        q = quests(state)
        today = now.date().isoformat()
        for mark, badge, when, how in q["rows"]:
            k = f"badge:{badge}:{when}"
            if mark in "✓✪" and when == today and k not in hidden:
                out.append({"kind": "badge", "key": k, "title": "New badge", "action": ("help",), "button": "All shortcuts",
                            "text": f"You earned the {badge} badge! ★ {q['earned']} of {q['total']}"
                                    + (f", rank {q['rank']}." if q["rank"] else ".")})
        if q["next"] and f"quest:{q['next'][0]}" not in hidden:
            badge, how = q["next"]
            out.append({"kind": "quest", "key": f"quest:{badge}", "title": "Today's quest", "action": ("help",),
                        "button": "All shortcuts", "text": f"{how.rstrip('.')}. Try it once for the {badge} badge."})
    pool = tips() if tip_pool is None else tip_pool
    for kind, items, offset, title in (("tip", pool, 5, "Today's tip"), ("joke", JOKES, 7, "Today's joke"),
                                       ("word", WORDS, 3, "Today's word")):
        i = daily(kind, items, day, offset, hidden) if items else -1
        if i < 0:
            continue
        x = items[i]
        text = x if isinstance(x, str) else f"{x[0]}: {x[1]}"
        out.append({"kind": kind, "key": key_of(kind, x if isinstance(x, str) else x[0]), "title": title,
                    "text": text, "action": None, "hideable": True})
    for s in out:
        s.setdefault("hideable", s["kind"] in ("badge", "quest"))
    return out


# ---- the tabs (through tab-finder.py, which the search box uses) ------------------------------------
def _load_finder():
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("ninelives_tab_finder", os.path.join(HERE, "tab-finder.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


_finder = _load_finder()


def kitty(*args) -> str:
    listen = os.environ.get("KITTY_LISTEN_ON", "")
    fds = (int(listen[3:]),) if listen.startswith("fd:") and listen[3:].isdigit() else ()
    return subprocess.run(["kitty", "@", *args], capture_output=True, text=True, check=True,
                          pass_fds=fds, timeout=10).stdout


def read_tabs():
    """(the tabs as tab-finder.py's rows, kitty @ ls's data), or ([], None) without remote control."""
    if not os.environ.get("KITTY_LISTEN_ON") or _finder is None:
        return [], None
    try:
        data = json.loads(kitty("ls"))
        return own_tab_state(_finder.rows(data), data), data
    except Exception:
        return [], None


def own_tab_state(rows, data):
    """The tab the helper runs in is described without it: run from a shell (`ninelives cat`), the
    helper is that shell's foreground program, which would make the tab count as working."""
    for osw in data or []:
        for t in osw.get("tabs", []):
            wins = t.get("windows", [])
            if not any(w.get("is_self") for w in wins):
                continue
            others = [w for w in wins if not w.get("is_self")]
            w = next((x for x in others if x.get("is_active")), others[-1] if others else {})
            state = _finder.tab_state(dict(t, windows=others), w)
            for r in rows:
                if r["id"] == t["id"]:
                    r["state"] = state
    return rows


SHELLS = {"bash", "sh", "zsh", "fish", "dash"}


def _is_helper(argv) -> bool:
    """argv is a helper's own command: `python3 …/cat-helper.py [panel]` (with kitty.conf next to
    it) or `sh -c 'exec python3 "${KITTY_CONFIG_DIRECTORY…}/cat-helper.py"'`. Not `say`."""
    if len(argv) >= 2 and os.path.basename(argv[0]).startswith("python"):
        # the script is the first argument that isn't an option (python3 -u x.py): one named
        # cat-helper.py further on is just an argument (python3 report.py …/cat-helper.py)
        i = next((i for i, a in enumerate(argv[1:], 1) if not a.startswith("-")), None)
        if i is None or os.path.basename(argv[i]) != "cat-helper.py":
            return False
        return argv[i + 1:] in ([], ["panel"]) and os.path.isfile(
            os.path.join(os.path.dirname(argv[i]), "kitty.conf"))
    if len(argv) >= 3 and os.path.basename(argv[0]) in SHELLS and argv[1] == "-c":
        return "KITTY_CONFIG_DIRECTORY" in argv[2] and re.search(
            r'/cat-helper\.py"?(\s+panel)?\s*$', argv[2]) is not None
    return False


def other_helpers(data, here_only: bool = False) -> list:
    """Window ids of helpers already open (not this one); here_only: in this one's tab. Only a
    window's own command counts: a shell running `ninelives cat` must not be closed with it."""
    ids = []
    for osw in data or []:
        for t in osw.get("tabs", []):
            wins = t.get("windows", [])
            if here_only and not any(w.get("is_self") for w in wins):
                continue
            ids += [w["id"] for w in wins if not w.get("is_self") and _is_helper(w.get("cmdline") or [])]
    return ids


CLOSE_FAILED = "I couldn't close the other cat (kitty said no), so here I am. Esc closes me."


def toggle_off_others(data) -> tuple:
    """The key (or a click on the sidebar's cat) toggles: a helper open in this tab is closed and
    this one goes away; one left open in another tab is closed. (True, ""): one here was closed,
    don't open. A close that fails (other than the window being gone already) keeps this one open,
    with a notice: (False, CLOSE_FAILED)."""
    if data is None:
        return False, ""
    here = set(other_helpers(data, here_only=True))
    failed = set()
    for wid in other_helpers(data):
        try:
            kitty("close-window", "--match", f"id:{wid}")
        except subprocess.CalledProcessError as e:
            if "no matching" not in f"{e.stderr or ''} {e.stdout or ''}".lower():   # (gone already: closed)
                failed.add(wid)
        except (OSError, subprocess.SubprocessError):
            failed.add(wid)
    if here and not here & failed:
        return True, ""
    return False, CLOSE_FAILED if failed else ""


# ---- the picture: kitty's graphics protocol -------------------------------------------------------------
# (append only: a frame's image id is its place here) the sidebar's cat (tab_bar.py) shows them too
FRAMES = ("idle", "blink", "wink", "ear", "tail-left", "tail-right", "look-left", "look-right", "nod",
          "hop-low", "hop", "wave", "surprised", "happy", "sleepy", "point-left") \
    + tuple(f"walk-{way}-{i}" for way in ("right", "left") for i in range(1, 5))
# The sitting poses are drawn without a mouth: one of these goes over the body (mouth-<name>.png, a
# picture as big as the frame, empty but for the mouth), so the cat can talk in any of them.
MOUTHS = ("w", "smile", "small", "open", "o")
MOUTH = {"idle": "w", "blink": "w", "wink": "smile", "ear": "w", "tail-left": "w", "tail-right": "w",
         "look-left": "w", "look-right": "w", "wave": "smile", "surprised": "o", "happy": "smile",
         "point-left": "small"}
SIZES = (96, 192, 384)       # the shipped frames (px): the smallest at least as big as the box is
                             # shown, so kitty only ever scales a frame down
PLACEMENT = 7                # the body's placement: a new frame replaces the old one in place
MOUTH_PLACEMENT = 8          # the mouth's, over it
CHUNK = 4096                 # base64 bytes per escape code (the protocol's limit)
# moves: (frame, ticks) in a row, then back to the resting frame
MOVES = {
    "blink": (("blink", 1),),
    "wink": (("wink", 5),),
    "ear": (("ear", 2), ("idle", 2), ("ear", 2)),
    "tail": (("tail-left", 2), ("tail-right", 2), ("tail-left", 2), ("tail-right", 2)),
    "look-left": (("look-left", 8),),
    "look-right": (("look-right", 8),),
    "nod": (("nod", 2),),
    "hop": (("hop-low", 1), ("hop", 2), ("hop-low", 1), ("wave", 3), ("happy", 1), ("wave", 3)),
    "surprise": (("surprised", 6),),
    "cheer": (("hop-low", 1), ("hop", 3), ("hop-low", 1), ("happy", 4)),
}
FIDGETS = ("wink", "ear", "tail", "look-left", "look-right")


def image_id(frame: str, size: int) -> int:
    if frame.startswith("mouth-"):
        return 51 + SIZES.index(size) * 100 + MOUTHS.index(frame[6:])
    return 1 + SIZES.index(size) * 100 + FRAMES.index(frame)


def graphics(control: str, data: bytes = b"") -> str:
    """One graphics command; data (a PNG) goes base64 in chunks of at most CHUNK bytes, m=1 on every
    chunk but the last. q=2: kitty answers nothing (an answer would arrive as keys)."""
    control = f"{control},q=2"
    if not data:
        return f"\x1b_G{control}\x1b\\"
    b64 = base64.standard_b64encode(data).decode("ascii")
    parts = [b64[i:i + CHUNK] for i in range(0, len(b64), CHUNK)]
    out = []
    for i, part in enumerate(parts):
        more = 1 if i < len(parts) - 1 else 0
        out.append(f"\x1b_G{control + ',' if i == 0 else ''}m={more};{part}\x1b\\")
    return "".join(out)


def gender(conf: str) -> str:
    """she or he: the cat-gender file (as nine.py's cat_gender; she unless it says he or male)."""
    try:
        with open(os.path.join(conf, "cat-gender"), encoding="utf-8") as f:
            return "he" if f.read(32).strip().lower() in ("he", "male") else "she"
    except OSError:
        return "she"


def transmit(frame: str, size: int, cat_dir: str = CAT_DIR, who: str = "she") -> str:
    path = os.path.join(cat_dir, str(size), frame + ".png")
    if who != "she" and not frame.startswith(("mouth-", "eyes-")):   # his plain collar (make-cat.py's frame_dir)
        his = os.path.join(cat_dir, who, str(size), frame + ".png")
        path = his if os.path.isfile(his) else path
    with open(path, "rb") as f:
        return graphics(f"a=t,f=100,i={image_id(frame, size)}", f.read())


def place(frame: str, size: int, rows: int) -> str:
    """At the cursor, `rows` tall (kitty works out the width), the cursor left where it is. A mouth
    goes in its own placement, over the body."""
    p, z = (MOUTH_PLACEMENT, 2) if frame.startswith("mouth-") else (PLACEMENT, 1)
    return graphics(f"a=p,i={image_id(frame, size)},p={p},r={rows},z={z},C=1")


def unplace(frame: str, size: int) -> str:
    """Take a frame off the screen, keeping its data (lower-case d) for the next time it shows."""
    p = MOUTH_PLACEMENT if frame.startswith("mouth-") else PLACEMENT
    return graphics(f"a=d,d=i,i={image_id(frame, size)},p={p}")


# ---- layout --------------------------------------------------------------------------------------------
BUBBLE_MAX = 54              # the bubble's width at most (cells, border included)
BUBBLE_MIN = 26
TEXT_LINES = 4


def frame_size(px: int) -> int:
    """The shipped frames to show in a box `px` tall: the smallest at least that big (kitty scales
    it down a little, which stays sharp), the biggest if none is."""
    return next((s for s in SIZES if s >= px), SIZES[-1])


def layout(cols: int, lines: int, cell_w: int, cell_h: int) -> dict:
    """Where things go: the cat (top-left cell, rows, cols, which size of frames), the bubble (left
    column, width) and the footer line. Side by side when the window is wide enough, the cat above
    the bubble when it is tall enough, else the bubble alone. Lines and columns count from 1."""
    cell_w, cell_h = max(1, cell_w), max(1, cell_h)
    # 10 lines tall at the usual cell size (200 px); with big cells (a big font, a 2x screen) at
    # least 6, but never taller than the biggest frames, so kitty never scales one up (soft)
    most = max(1, SIZES[-1] // cell_h)
    rows = min(most, max(4, min(10, (lines - 2) // 2, max(6, 200 // cell_h))))
    cat_cols = -(-rows * cell_h // cell_w)
    out = {"cat": None, "size": frame_size(rows * cell_h), "footer": lines}
    # the bubble starts in the picture's empty right edge (no pose reaches past 94 % of it: the
    # tail swung right is the farthest), so its tail reaches close to the cat's cheek
    tuck = int(cat_cols * 0.05)
    side = cols >= cat_cols - tuck + BUBBLE_MIN + 2 and lines >= rows + 2
    if side:
        width = min(BUBBLE_MAX, cols - (cat_cols - tuck) - 2)
        left = max(1, (cols - (cat_cols - tuck + width)) // 2 + 1)
        out.update(cat=(left, rows, cat_cols), bubble_col=left + cat_cols - tuck, width=width, mode="side")
    else:
        width = max(10, min(BUBBLE_MAX, cols - 2))
        out.update(bubble_col=max(1, (cols - width) // 2 + 1), width=width, mode="alone")
        rows = min(rows, (cols - 2) * cell_w // cell_h)          # as wide as the window at most
        cat_cols = -(-rows * cell_h // cell_w)
        if rows >= min(4, most) and lines >= rows + 10:
            out.update(cat=(max(1, (cols - cat_cols) // 2 + 1), rows, cat_cols), mode="stacked",
                       size=frame_size(rows * cell_h))
    return out


RETURN = "↵"                 # on the button Enter presses (DejaVu Sans Mono's ⏎ is small and faint)
SHORT = {"Go there": "Go", "All shortcuts": "Shortcuts"}
# what Next › brings: named after the next line's kind ("Next tip ›"), so the two buttons can't be confused
NEXT_WORDS = {"waiting": "tab", "error": "tab", "done": "tab", "hello": "hello", "badge": "badge",
              "quest": "quest", "tip": "tip", "joke": "joke", "word": "word"}
# The buttons are filled chips, like the sidebar's search row: the action in the accent colour (the
# active tab's pair), Next in the selection colour (lighter, quieter); × closes, in the top right
# corner. The real colours come from kitty (theme_chips: kitty @ get-colors, or tab_bar.py's own),
# each pair at least 4.5:1; without them, reverse video and the palette's grey.
CHIPS = {"do": "\x1b[7m", "next": "\x1b[100m\x1b[97m"}
_chips = {"live": None}       # the overlay's: theme_chips() from kitty @ get-colors when it opens


def theme_chips(colors: dict) -> dict:
    """The chips' SGR from kitty's colours ({name: "#rrggbb"}): the action like the active tab, Next
    like a selection; a text colour that doesn't reach 4.5:1 on its fill is swapped for the better of
    the theme's foreground and background."""
    def rgb(v):
        v = (v or "").lstrip("#")
        return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4)) if len(v) == 6 else None

    def lum(c):
        def ch(x):
            x /= 255
            return x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4
        return 0.2126 * ch(c[0]) + 0.7152 * ch(c[1]) + 0.0722 * ch(c[2])

    def contrast(a, b):
        la, lb = lum(a), lum(b)
        return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)
    out = dict(CHIPS)
    fg, bg = rgb(colors.get("foreground")), rgb(colors.get("background"))
    for name, (fill, text) in {"do": ("active_tab_background", "active_tab_foreground"),
                               "next": ("selection_background", "selection_foreground")}.items():
        f, t = rgb(colors.get(fill)), rgb(colors.get(text))
        if f is None or fg is None or bg is None:
            continue
        if t is None or contrast(t, f) < 4.5:
            t = max((fg, bg), key=lambda c: contrast(c, f))
        out[name] = "\x1b[48;2;%d;%d;%dm\x1b[38;2;%d;%d;%dm" % (f + t)
    return out


def button_row(item, n: int, inner: int, next_kind=None) -> tuple:
    """The buttons, [(words, command)], and the gap between them: the longest words that fit `inner`
    cells, so a narrow bubble keeps every button (the words get shorter, the way the sidebar's search
    row shortens its own). The action (Go there ↵) when the line offers one; Next › (named after
    what it brings: Next tip ›) when there are more lines. Close is the × in the top border."""
    act = item.get("button", "Go") if item.get("action") else None
    short = SHORT.get(act, act)
    named = f"Next {NEXT_WORDS[next_kind]} ›" if next_kind in NEXT_WORDS else "Next ›"
    tiers = ((f" {act} {RETURN} ", f" {named} ", 2), (f" {act} {RETURN} ", " Next › ", 2),
             (f" {short} {RETURN} ", " Next › ", 2), (f" {short} {RETURN} ", " › ", 2),
             (f" {RETURN} ", " › ", 1), (RETURN, "›", 1))
    rows = [(([(do, "do")] if act else []) + ([(nxt, "next")] if n > 1 else []), gap) for do, nxt, gap in tiers]
    for row, gap in rows:
        if sum(cells(w) for w, _ in row) + gap * (len(row) - 1) <= inner:
            return row, gap
    return rows[-1]


def top_border(item, i: int, n: int, width: int) -> tuple:
    """The top border's title and count (`2/6`, none when too narrow), and the cols (from the
    bubble's left edge) where it is `─`, so a tail can join it there. Its right end is the close
    button: ` × ` before the corner."""
    count = f" {i + 1}/{n}" if n > 1 else ""
    if cells(item["title"]) + cells(count) > width - 8:
        count = ""                                    # (the title first; the count goes when they don't both fit)
    title = cut(item["title"], max(1, width - 8 - cells(count)))
    run = max(0, width - 8 - cells(title) - cells(count))
    first = 4 + cells(title)
    return title, count, [1, *range(first, first + run)]


def bubble(item, i: int, n: int, width: int, notice: str = "", room=None, tail=None, chips=None,
           next_kind=None) -> tuple:
    """The bubble's lines (with colour), its buttons [(line index, first col, last col, command)]
    (cols counted from the bubble's left edge, 0-based; the × in the top border is "quit") and where
    its tail joins the top border (that col, or None). `room`: the lines it may take; the buttons
    keep theirs, the text gets shorter. `tail`: ("left", line index) joins a tail to the left border
    there (`┤`, the rest is drawn left of the bubble), ("top", col) to the top border at the `─`
    nearest that col (`┴`). `chips`: the buttons' colours (theme_chips); `next_kind`: the kind of
    the line Next › brings."""
    chips = chips or CHIPS
    inner = width - 4
    kind = item["kind"]
    col = f"\x1b[3{KIND_COLOUR.get(kind, 4)}m"
    title, count, spots = top_border(item, i, n, width)
    first, run = 4 + cells(title), len(spots) - 1                  # the top border's ─ after the title
    top_col = None
    if tail and tail[0] == "top":
        top_col = min(spots, key=lambda c: (abs(c - tail[1]), c))

    def dash(c):
        return "┴" if c == top_col else "─"
    top = (f"{MUTED}╭{dash(1)} {B}{col}{title}{R}{MUTED} " + "".join(dash(c) for c in range(first, first + run))
           + f"{count} {R}{B}×{R}{MUTED} ╮{R}")
    regions = [(0, width - 4, width - 1, "quit")]
    text = wrap(item["text"], inner, TEXT_LINES)
    extra = wrap(notice, inner, 2) if notice else []
    body = text + [f"{MUTED}{x}{R}" for x in extra]
    row, gap = button_row(item, n, inner, next_kind)
    lines_for_buttons = 1 if row else 0
    if room is not None and len(body) + 2 + lines_for_buttons > room:   # too tall: the text gets shorter
        keep = max(1, room - 2 - lines_for_buttons)
        extra = extra[:max(0, keep - 1)]
        body = (wrap(item["text"], inner, max(1, keep - len(extra))) + [f"{MUTED}{x}{R}" for x in extra])[:keep]
    line, plain, at = "", "", 2
    buttons_at = 1 + len(body)
    for words, cmd in row:
        g = gap if plain else 0
        if cells(plain) + g + cells(words) > inner:
            continue
        line += " " * g + f"{chips[cmd]}{words}{R}"
        regions.append((buttons_at, at + cells(plain) + g, at + cells(plain) + g + cells(words) - 1, cmd))
        plain += " " * g + words
    middle = body + ([line] if row else [])
    out = [top]
    for x in middle:
        edge = "┤" if tail == ("left", len(out)) else "│"
        x_cells = cells(ESC_RE.sub("", x))
        out.append(f"{MUTED}{edge}{R} {x}{' ' * (inner - x_cells)} {MUTED}│{R}")
    out.append(f"{MUTED}╰{'─' * (width - 2)}╯{R}")
    return out, regions, top_col


FOOTERS = ("Enter do it · ←→ more · d don't suggest this one · Esc close",
           "Enter · ←→ more · d hide · Esc close", "←→ · Esc close")
TAIL_SIDE = "╶─"             # left of the bubble's ┤, reaching toward the cat beside it
TAIL_UP = "╷"                # above the bubble's ┴, toward the cat sitting on top of it


def screen(items, sel: int, cols: int, lines: int, lay: dict, notice: str = "") -> tuple:
    """The text of every line (1-based dict), where the cat goes (col, row, rows), and the click
    regions: [(row, first col, last col, command)] on the screen (1-based), only for buttons drawn.
    The bubble's tail points at the cat: from its left border at the cat's cheek when the cat sits
    beside it, from its top border when the cat sits above it; none when the bubble is alone."""
    item = items[sel]
    width = lay["width"]
    bcol = lay["bubble_col"]

    nxt = items[(sel + 1) % len(items)]["kind"] if len(items) > 1 else None

    def make(room, tail=None):
        return bubble(item, sel, len(items), width, notice, room, tail, chips=_chips["live"], next_kind=nxt)
    canvas = {}
    cat = None
    if lay["mode"] == "side":
        left, rows, cat_cols = lay["cat"]
        bl, _, _ = make(lines - 1)
        h = max(rows, len(bl))
        top = max(1, (lines - 1 - h) // 2 + 1)
        cat_top = min(top + max(0, (len(bl) - rows) // 2), lines - rows)
        b_top = max(1, min(top + max(0, (rows - len(bl)) // 3), lines - len(bl)))
        cat = (left, cat_top, rows, cat_cols)
        tail_row = min(b_top + len(bl) - 2, max(b_top + 1, cat_top + rows * 2 // 5))   # its cheek
        tail = ("left", tail_row - b_top) if bcol > len(TAIL_SIDE) and len(bl) >= 3 else None
        bl, regions, _ = make(lines - 1, tail)
        if tail:
            canvas[tail_row] = " " * (bcol - 1 - len(TAIL_SIDE)) + f"{MUTED}{TAIL_SIDE}{R}"
    elif lay["mode"] == "stacked":
        _, rows, cat_cols = lay["cat"]
        bl, _, _ = make(None)
        top = max(1, (lines - 1 - rows - 1 - len(bl)) // 2 + 1)
        b_top = top + rows + 1
        # the tail joins the top border at a ─ (the title can fill the middle of a narrow bubble),
        # and the cat sits with its mouth (the middle of the picture) right above it: the ─ nearest
        # the middle that the cat can get over without leaving the window
        def spot(c):
            x = min(max(1, bcol + c - cat_cols // 2), max(1, cols - cat_cols + 1))
            return abs(x + cat_cols // 2 - bcol - c), abs(c - width // 2), x
        _, _, left = min(spot(c) for c in top_border(item, sel, len(items), width)[2])
        cat = (left, top, rows, cat_cols)
        bl, regions, tcol = make(lines - b_top, ("top", left + cat_cols // 2 - bcol))
        canvas[b_top - 1] = " " * (bcol - 1 + tcol) + f"{MUTED}{TAIL_UP}{R}"
    else:
        bl, regions, _ = make(lines - 1)
        b_top = max(1, (lines - 1 - len(bl)) // 2 + 1)
    for i, text in enumerate(bl):
        row = b_top + i
        if row >= lines:
            break
        canvas[row] = canvas.get(row, " " * (bcol - 1)) + text
    regions_out = [(b_top + line_i, bcol + c0, bcol + c1, cmd) for line_i, c0, c1, cmd in regions
                   if b_top + line_i < lines]                  # drawn (not under the footer)
    if cat:
        regions_out.append(("cat", cat))
    words = next((f for f in FOOTERS if cells(f) <= cols - 2), FOOTERS[-1])
    if item.get("hideable") is False:
        words = words.replace(" · d don't suggest this one", "").replace(" · d hide", "")
    if not item.get("action"):
        words = words.replace("Enter do it · ", "").replace("Enter · ", "")
    canvas[lines] = f" {MUTED}{cut(words, max(1, cols - 2))}{R}"
    return canvas, cat, regions_out


def hit(regions, x: int, y: int):
    """The command a click at column x, line y is on (or None)."""
    for r in regions:
        if r[0] == "cat":
            left, top, rows, cat_cols = r[1]
            if left <= x < left + cat_cols and top <= y < top + rows:
                return "pet"
        elif r[0] == y and r[1] <= x <= r[2]:
            return r[3]
    return None


# ---- keys -------------------------------------------------------------------------------------------------
UP, DOWN, RIGHT, LEFT = ("\x1b[A", "\x1bOA"), ("\x1b[B", "\x1bOB"), ("\x1b[C", "\x1bOC"), ("\x1b[D", "\x1bOD")
ARROWS = UP + DOWN + RIGHT + LEFT
MOUSE_RE = re.compile(r"\x1b\[<(\d+);(\d+);(\d+)([Mm])")
APC_RE = re.compile(r"\x1b_.*?(?:\x1b\\|\Z)", re.S)      # a graphics answer: never a key
PARTIAL_RE = re.compile(r"\x1b(?:\[[0-9;<?]*|O|_[^\x1b]*)?\Z")


def keys(chunk: str):
    """Split one read into keys; mouse reports come out as ("mouse", button, x, y, pressed)."""
    chunk = APC_RE.sub("", chunk)
    i = 0
    while i < len(chunk):
        m = MOUSE_RE.match(chunk, i)
        if m:
            yield ("mouse", int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4) == "M")
            i = m.end()
            continue
        k = next((k for k in ARROWS if chunk.startswith(k, i)), None)
        if k is None and chunk[i] == "\x1b" and i + 1 < len(chunk) and chunk[i + 1] in "[O":
            j = i + 2
            while j < len(chunk) and not chunk[j].isalpha() and chunk[j] != "~":
                j += 1
            yield ""
            i = j + 1
            continue
        k = k or chunk[i]
        yield k
        i += len(k)


def command(key, regions=()):
    """A key or click → "do", "next", "prev", "hide", "quit", "pet" or None."""
    if isinstance(key, tuple):
        _, button, x, y, pressed = key
        if button == 64:
            return "prev"
        if button == 65:
            return "next"
        if button == 0 and pressed:
            return hit(regions, x, y)
        return None
    if key in ("\r", "\n"):
        return "do"
    if key in RIGHT or key in DOWN or key in ("n", " ", "l", "j", "\t"):
        return "next"
    if key in LEFT or key in UP or key in ("p", "h", "k", "\x7f"):
        return "prev"
    if key == "d":
        return "hide"
    if key in ("\x1b", "q", "\x03", "\x07"):
        return "quit"
    return None


# ---- the helper ---------------------------------------------------------------------------------------------
class Helper:
    """The open helper: what it says, which frame shows, the moves playing. `out` is written to,
    `now` and `rng` can be pinned (tests)."""

    def __init__(self, out, conf: str, state: str, now=None, rng=None, cat_dir: str = CAT_DIR):
        self.out, self.conf, self.state, self.cat_dir = out, conf, state, cat_dir
        self.now = now or datetime.datetime.now
        self.rng = rng or random.Random()
        self.tabs, self.items, self.sel = [], [], 0
        self.seen = None             # (waiting ids, done ids, error ids) at the last look
        self.queue = []              # frames still to show: [(frame, ticks left)]
        self.shown = None            # (frame, size) on screen
        self.sent = set()            # image ids kitty has
        self.who = None              # the cat-gender the sent frames were drawn for
        self.cat = None              # (col, row, rows, cols)
        self.regions = []
        self.notice = ""
        self.size = (80, 24, 10, 20)
        self.prefer = None           # the tab that started waiting last: offered first while it waits

    # what to say
    def refresh(self, tabs) -> bool:
        """New tab rows: rebuild what to say, keep showing the same thing (or jump to a tab that
        just started waiting), and react (surprise for a new waiting tab, a hop for a finish).
        True when the bubble changed."""
        self.tabs = tabs
        old = self.items[self.sel]["key"] if self.items else None
        before = self.looks()
        waiting = {t["id"] for t in tabs if t.get("state") == "blocked"}
        done = {t["id"] for t in tabs if t.get("state") == "done"}
        error = {t["id"] for t in tabs if t.get("state") == "error"}
        new = waiting - self.seen[0] if self.seen is not None else set()
        if new:                                        # (of several at once: the first in the sidebar)
            self.prefer = next(t["id"] for t in tabs if t["id"] in new)
        elif self.prefer not in waiting:
            self.prefer = None
        self.items = self.suggest()
        keys_now = [s["key"] for s in self.items]
        # stay on what it was saying (the list may have grown in front of it); only a tab that just
        # started waiting moves the bubble
        self.sel = keys_now.index(old) if old in keys_now else min(self.sel, len(self.items) - 1)
        if new:
            self.play("surprise")
            self.sel = next((i for i, s in enumerate(self.items) if s["kind"] == "waiting"), self.sel)
        elif self.seen is not None and done - self.seen[1]:
            self.play("hop")
        elif self.seen is not None and error - self.seen[2]:
            self.play("ear")
        if self.seen is None:                          # just opened: greet with the news
            kinds = [s["kind"] for s in self.items]
            self.play(next((m for k, m in (("waiting", "surprise"), ("error", "ear"), ("done", "hop"),
                                           ("badge", "cheer")) if k in kinds), "nod"))
        self.seen = (waiting, done, error)
        return before != self.looks()

    def suggest(self) -> list:
        return suggestions(self.tabs, self.now(), self.state, self.conf, load_hidden(self.state),
                           first=self.prefer)

    def looks(self):
        """What the bubble shows and what Enter does: when this changes, it's drawn again."""
        if not self.items:
            return None
        item = self.items[self.sel]
        return [(s["key"], s["text"], s.get("action")) for s in self.items], self.sel, item["key"], item.get("action")

    def rest(self) -> str:
        """The frame between moves: asleep at night when nothing needs you, else sitting."""
        h = self.now().hour
        night = h >= NIGHT[0] or h < NIGHT[1]
        quiet = not any(t.get("state") in ("blocked", "error") for t in self.tabs)
        return "sleepy" if night and quiet else "idle"

    def play(self, move: str) -> None:
        self.queue = [list(step) for step in MOVES[move]]

    def roll(self) -> None:
        """Once a second: often a blink, now and then a fidget (never asleep, never over a move)."""
        if self.queue or self.rest() == "sleepy":
            return
        r = self.rng.random()
        if r < BLINK:
            self.play("blink")
        elif r < BLINK + FIDGET:
            self.play(self.rng.choice(FIDGETS))

    # the clocks: a frame of the move playing every TICK, the dice once a second, a look at the
    # tabs every POLL; each on its own deadline, checked after every wait and every batch of keys
    def start_clocks(self, now: float) -> None:
        self.next_tick, self.next_roll, self.next_poll = now + TICK, now + 1.0, now + POLL
        self.ticking = self.queue

    def _new_move(self, now: float) -> None:
        if self.queue is not self.ticking:             # a move just started: its first frame gets a whole tick
            self.ticking, self.next_tick = self.queue, now + TICK

    def wait(self, now: float) -> float:
        """Seconds until the next thing is due."""
        return max(0.0, min([self.next_poll, self.next_roll] + ([self.next_tick] if self.queue else [])) - now)

    def due(self, now: float, look) -> bool:
        """Do what is due by `now`; look() gives the tabs' rows (None: the last ones are kept).
        True when the bubble must be drawn again."""
        self._new_move(now)
        if self.queue and now >= self.next_tick:
            self.step()
            self.next_tick = now + TICK
        if now >= self.next_roll:
            self.next_roll = now + 1.0
            self.roll()
        changed = False
        if now >= self.next_poll:
            self.next_poll = now + POLL
            rows = look()
            changed = self.refresh(self.tabs if rows is None else rows)
        self._new_move(now)
        return changed

    def frame(self) -> str:
        return self.queue[0][0] if self.queue else self.rest()

    def step(self) -> None:
        """One tick of the move playing."""
        if self.queue:
            self.queue[0][1] -= 1
            if self.queue[0][1] <= 0:
                self.queue.pop(0)

    # drawing
    def draw_cat(self, force: bool = False) -> None:
        """Show the current frame, and the mouth its pose wears: the new ones placed, then the old
        ones taken off, in one write so kitty never draws the gap. Nothing is written when the
        frame is the one on screen."""
        if self.cat is None:
            if self.shown:
                self.out.write("".join(unplace(f, self.shown[1]) for f in self.shown[2:] if f) + unplace(*self.shown[:2]))
                self.shown = None
            return
        col, row, rows, _cols = self.cat
        size = self.lay["size"]
        who = gender(self.conf)
        if who != self.who:                           # she/he changed: her frames aren't his
            self.who, self.sent, self.shown = who, set(), None
        frame = self.frame()
        lips = f"mouth-{MOUTH[frame]}" if frame in MOUTH else ""
        want = (frame, size, lips)
        if want == self.shown and not force:
            return
        s = ""
        for f in (frame, lips):
            if f and image_id(f, size) not in self.sent:
                try:
                    s += transmit(f, size, cat_dir=self.cat_dir, who=gender(self.conf))
                except OSError:
                    if f == frame:
                        return                        # a frame missing: the one on screen stays
                    lips = ""                         # (a mouth missing: none)
                    continue
                self.sent.add(image_id(f, size))
        want = (frame, size, lips)
        s += f"\x1b7\x1b[{row};{col}H" + place(frame, size, rows) + (place(lips, size, rows) if lips else "") + "\x1b8"
        if self.shown:
            old_frame, old_size, old_lips = self.shown
            if (old_frame, old_size) != (frame, size):
                s += unplace(old_frame, old_size)
            if old_lips and (old_lips, old_size) != (lips, size):
                s += unplace(old_lips, old_size)
        self.shown = want
        self.out.write(s)

    def draw(self) -> None:
        """Everything: every line rewritten in place (never \x1b[2J: it would also free the cat's
        frames kitty keeps), then the cat."""
        cols, lines, cw, ch = self.size
        self.lay = layout(cols, lines, cw, ch)
        if self.lay["cat"] and not os.path.isfile(os.path.join(self.cat_dir, str(self.lay["size"]), "idle.png")):
            self.lay.update(cat=None, mode="alone")   # no frames (a partial install): the bubble alone
        if not self.items:
            self.items = [{"kind": "hello", "key": "hello", "title": "Hello", "action": None,
                           "text": greeting(self.now()), "hideable": False}]
        canvas, cat, self.regions = screen(self.items, self.sel, cols, lines, self.lay, self.notice)
        if cat != self.cat and self.shown:
            self.out.write("".join(unplace(f, self.shown[1]) for f in self.shown[2:] if f) + unplace(*self.shown[:2]))
            self.shown = None
        self.cat = cat
        self.out.write("".join(f"\x1b[{y};1H{canvas.get(y, '')}\x1b[K" for y in range(1, lines + 1)))
        self.draw_cat(force=True)
        self.note()

    def note(self) -> None:
        """cat-helper.txt in the state folder: where the cat is drawn and what the bubble is about
        (its kind and key, never the words), for check.sh."""
        try:
            cols, lines, cw, ch = self.size
            text = f"size: {cols} {lines} {cw} {ch}\nmode: {self.lay['mode']}\n"
            if self.cat:
                col, row, rows, cat_cols = self.cat
                text += f"cat: {col} {row} {cat_cols} {rows} {self.lay['size']}\n"
            item = self.items[self.sel]
            text += f"showing: {self.sel + 1}/{len(self.items)} {item['kind']} {item['key'] if item['kind'] in ('waiting', 'error', 'done', 'hello') else ''}\n"
            os.makedirs(self.state, exist_ok=True)
            path = os.path.join(self.state, "cat-helper.txt")
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(path + ".tmp", path)
        except Exception:
            pass

    # what a key does
    def act(self, cmd) -> str:
        """Run a command; returns "quit", "focus:<id>", "help" or "" (keep going)."""
        self.notice = ""
        if cmd == "quit":
            return "quit"
        n = len(self.items)
        if cmd in ("next", "pet"):
            self.sel = (self.sel + 1) % n
            self.play("wink" if cmd == "pet" else "nod")
        elif cmd == "prev":
            self.sel = (self.sel - 1) % n
            self.play("nod")
        elif cmd == "hide":
            item = self.items[self.sel]
            if not item.get("hideable"):
                self.notice = "This one is about your tabs, so it stays."
                return ""
            try:
                hide(self.state, item["key"])
            except OSError:                            # (a read-only state folder): it stays
                self.notice = "Not saved: I couldn't write to the state folder, so it may come back."
                return ""
            self.items = self.suggest()
            self.sel = min(self.sel, len(self.items) - 1)
            self.notice = "Got it. I won't bring that one up again."
            self.play("nod")
        elif cmd == "do":
            action = self.items[self.sel].get("action")
            if not action:
                return self.act("next")
            if action[0] == "focus":
                return f"focus:{action[1]}"
            return "help"
        return ""


def _winsize(fd: int) -> tuple:
    """(columns, lines, cell width, cell height) in px from TIOCGWINSZ (kitty fills in the pixels)."""
    import fcntl
    import struct
    import termios
    try:
        rows, cols, xp, yp = struct.unpack("HHHH", fcntl.ioctl(fd, termios.TIOCGWINSZ, b"\0" * 8))
    except OSError:
        size = os.get_terminal_size()
        return size.columns, size.lines, 10, 20
    return cols, rows, (xp // cols if xp and cols else 10), (yp // rows if yp and rows else 20)


def look_at_tabs():
    """The tabs' rows now, or None when kitty can't be asked (the helper then goes on with the
    rows it has, so the greeting and the day's lines still change, at midnight say)."""
    rows, data = read_tabs()
    return rows if data is not None else None


def panel(conf: str, state: str) -> int:
    import select
    import signal
    import termios
    import tty
    tabs, data = read_tabs()
    toggled, notice = toggle_off_others(data)
    if toggled:
        return 0
    try:                                              # the buttons in the theme's colours
        _chips["live"] = theme_chips(dict(line.split(None, 1) for line in kitty("get-colors").splitlines()
                                          if len(line.split()) == 2))
    except Exception:
        pass
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    tty.setraw(fd)
    out = sys.stdout
    # the alternate screen (from a shell, the screen comes back as it was), no cursor, clicks
    out.write("\x1b[?1049h\x1b[?25l\x1b[?1000h\x1b[?1006h")
    h = Helper(out, conf, state)
    h.notice = notice
    resized = [True]
    wake_r, wake_w = os.pipe()                       # a resize wakes the wait at once
    os.set_blocking(wake_w, False)

    def on_resize(*_):
        resized[0] = True
        try:
            os.write(wake_w, b"x")
        except OSError:
            pass
    signal.signal(signal.SIGWINCH, on_resize)
    done = []

    def restore():
        if done:
            return
        done.append(1)
        out.write(graphics("a=d,d=A") + "\x1b[?1006l\x1b[?1000l\x1b[?25h\x1b[?1049l")
        out.flush()
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)

    result = ""
    try:
        h.refresh(tabs)
        h.start_clocks(time.monotonic())
        while True:
            if resized[0]:
                resized[0] = False
                h.size = _winsize(fd)
                h.draw()
            else:
                h.draw_cat()
            out.flush()
            ready = select.select([fd, wake_r], [], [], h.wait(time.monotonic()))[0]
            if wake_r in ready:
                os.read(wake_r, 64)
            if fd in ready:                            # one batch of keys, then the clocks (below)
                chunk = os.read(fd, 4096).decode("utf-8", "ignore")
                while PARTIAL_RE.search(chunk) and select.select([fd], [], [], 0.05)[0]:
                    more = os.read(fd, 4096).decode("utf-8", "ignore")
                    if not more:
                        break
                    chunk += more
                for k in keys(chunk):
                    result = h.act(command(k, h.regions))
                    if result:
                        break
                    if k:
                        h.draw()
                if result:
                    break
            # (also while keys keep coming, a held arrow: the tabs are still looked at, moves still play)
            if h.due(time.monotonic(), look_at_tabs):
                h.draw()
    finally:
        restore()
    if result.startswith("focus:"):
        try:
            kitty("focus-tab", "--match", f"id:{result[6:]}")
        except (OSError, subprocess.SubprocessError):
            pass
    elif result == "help":
        sheet = os.path.join(HERE, "shortcuts.sh")
        if os.path.isfile(sheet):
            os.execvp("bash", ["bash", sheet])
    return 0


def say(conf: str, state: str) -> str:
    tabs, _ = read_tabs()
    return "".join(f"{s['title']}: {s['text']}\n" for s in suggestions(tabs, datetime.datetime.now(), state, conf,
                                                                    load_hidden(state)))


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "panel"
    conf, state = conf_dir(), state_dir()
    if mode == "say" or (mode == "panel" and not (sys.stdin.isatty() and sys.stdout.isatty())):
        sys.stdout.write(say(conf, state))
        return 0
    if mode == "panel":
        return panel(conf, state)
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
