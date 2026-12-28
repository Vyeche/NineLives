#!/usr/bin/env python3
"""ninelives-cat: a tiny MCP server (stdio, no dependencies) that lets a coding agent drive and check
every interaction with Nine, the drawn cat in the sidebar, in the HIDDEN TEST KITTY only, and see
the results. The owner asked for it on 2026-11-30 ("add MCP layer to test all the cat interactions").

  claude mcp add --scope local ninelives-cat -- python3 tools/cat-mcp/server.py

Unlike ninelives-desktop (tools/desktop-mcp/server.py, which only looks at the real desktop), this
one clicks, types and moves a pointer, so everything it does goes to the hidden test kitty
(scripts/test-kitty.sh: Xvfb display :97, socket unix:@ninelives-test-kitty, stubbed sounds, its own
config and state), and the rules are enforced in code, not left to the caller:
- every kitty command is `kitty @ --to unix:@ninelives-test-kitty`, built here (never from an
  argument), and only after checking that the kitty holding that socket is this server's test kitty:
  its own process environment says DISPLAY=:97, no Wayland, and this server's state and config
  folders (check.sh and record.sh use the same socket with folders of their own: that's "busy");
- clicks, keys and pointer moves go only through scripts/xclick.py and scripts/xkey.py with display
  :97 written here, after checking that an Xvfb of this user serves :97 and that :97 isn't the
  desktop's own $DISPLAY; points outside the hidden screen are refused (never a fallback 0,0);
- one user of the test kitty at a time: while check.sh, record.sh or tools/short/capture.sh runs
  (other than the run driving this server: its parent processes and what runs under them), every
  tool that touches the test kitty is refused; and one server session at a time: the first takes a
  lease (a flock in $XDG_RUNTIME_DIR), held until it stops the kitty or exits;
- start replaces only a verified leftover test instance (and only when told), never anything else
  on the socket or :97, and a start that fails part way stops only what it recorded starting;
- settings are written only in the test kitty's own config folder, never ~/.config/kitty;
- text typed into a test shell (tab titles, folders, typed text) is limited to a safe set of
  characters, and folders stay under the test kitty's made-up code folder.
No sound reaches the speakers (test-kitty.sh's stubs log them), nothing takes the desktop's focus.

Files (the test kitty's folder, screenshots, clips) go to $NL_CAT_MCP_DIR (default: a folder under
$XDG_RUNTIME_DIR, else a fresh private one from mkdtemp); one inside the checkout, or one that isn't
this user's alone (owner, mode 0700), is refused. The test kitty this session started is stopped when
it exits (stdin closed, SIGTERM or SIGHUP). Needs kitty, Xvfb and ffmpeg (as test-kitty.sh does).
"""
import base64
import fcntl
import importlib.util
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SOCK = "unix:@ninelives-test-kitty"       # test-kitty.sh's socket: never the kitty you run in
SOCK_NAME = "@" + SOCK.split("@", 1)[1]    # as /proc/net/unix lists it
DISP = ":97"                               # test-kitty.sh's hidden display
X_SOCKETS = ("/tmp/.X11-unix/X97", "@/tmp/.X11-unix/X97")
OUT_DIR = os.environ.get("NL_CAT_MCP_DIR") or (
    os.path.join(os.environ["XDG_RUNTIME_DIR"], "ninelives-cat-mcp") if os.environ.get("XDG_RUNTIME_DIR") else "")
KITTY = shutil.which("kitty") or os.path.expanduser("~/.local/kitty.app/bin/kitty")
PROC = "/proc"
SHELLS = ("bash", "sh", "dash", "zsh")
CAT_CTL = os.path.join(REPO, "tests", "cat_ctl.py")
_started = {"by_us": False}
_lease = {"fd": None}           # this session's lease on the test socket and display (take_lease)
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")   # MCP versions this server speaks


class Refused(Exception):
    """A safety rule says no: reported to the caller as an error, nothing was done."""


class BadArg(Exception):
    """An argument out of its range or form: reported to the caller, nothing was done."""


def _text(s: str) -> dict:
    return {"type": "text", "text": s}


def _json(obj) -> dict:
    return _text(json.dumps(obj, indent=1, ensure_ascii=False))


# ---- folders ------------------------------------------------------------------------------------
def out_dir() -> str:
    """The output folder, private to this user and outside the checkout: made with mode 0700, and an
    existing one is used only if it's a real folder (not a link) owned by this user that nobody else
    can read or write."""
    global OUT_DIR
    if not OUT_DIR:
        OUT_DIR = tempfile.mkdtemp(prefix="ninelives-cat-mcp-")
        return OUT_DIR
    repo = os.path.realpath(REPO)
    real = os.path.realpath(OUT_DIR)
    if real == repo or real.startswith(repo + os.sep):
        raise Refused(f"{OUT_DIR} is inside the checkout; choose a folder outside it (NL_CAT_MCP_DIR)")
    os.makedirs(OUT_DIR, mode=0o700, exist_ok=True)
    st = os.lstat(OUT_DIR)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise Refused(f"{OUT_DIR} is not a private folder of this user (mode {stat.S_IMODE(st.st_mode):o}, "
                      f"owner {st.st_uid})")
    return OUT_DIR


def test_dir() -> str:
    """The test kitty's folder (test-kitty.sh's NL_TEST_DIR): config copy, state, logs."""
    return os.path.join(out_dir(), "kitty")


def state_dir() -> str:
    return os.path.join(test_dir(), "state")


def conf_dir() -> str:
    """The test kitty's own kitty config folder; refused if it could be the real one."""
    conf = os.path.join(test_dir(), "home", ".config", "kitty")
    real = os.path.realpath(conf)
    mine = {os.path.realpath(os.path.expanduser("~/.config/kitty"))}
    if os.environ.get("KITTY_CONFIG_DIRECTORY"):
        mine.add(os.path.realpath(os.environ["KITTY_CONFIG_DIRECTORY"]))
    if real in mine or not real.startswith(os.path.realpath(test_dir()) + os.sep):
        raise Refused(f"{conf} is not the test kitty's own config folder")
    return conf


# ---- /proc (the seams the unit tests replace) ----------------------------------------------------
def proc_pids() -> list:
    out = []
    for name in os.listdir(PROC):
        if name.isdigit():
            try:
                if os.stat(os.path.join(PROC, name)).st_uid == os.getuid():
                    out.append(int(name))
            except OSError:
                pass
    return out


def proc_cmdline(pid: int) -> list:
    try:
        with open(f"{PROC}/{pid}/cmdline", "rb") as f:
            return [a.decode(errors="replace") for a in f.read().split(b"\0") if a]
    except OSError:
        return []


def proc_environ(pid: int) -> dict:
    try:
        with open(f"{PROC}/{pid}/environ", "rb") as f:
            raw = f.read()
    except OSError:
        return {}
    env = {}
    for item in raw.split(b"\0"):
        k, sep, v = item.decode(errors="replace").partition("=")
        if sep:
            env[k] = v
    return env


def proc_ppid(pid: int) -> int:
    try:
        with open(f"{PROC}/{pid}/stat", errors="replace") as f:
            return int(f.read().rsplit(")", 1)[1].split()[1])
    except (OSError, IndexError, ValueError):
        return 0


def unix_inodes(path: str) -> set:
    """Inodes of the listening unix sockets bound to `path` ("@name" for an abstract one)."""
    out = set()
    try:
        with open(f"{PROC}/net/unix", errors="replace") as f:
            next(f, None)
            for line in f:
                parts = line.split()
                if len(parts) >= 8 and parts[7] == path:
                    out.add(parts[6])
    except OSError:
        pass
    return out


def proc_holds(pid: int, inodes: set) -> bool:
    try:
        for fd in os.listdir(f"{PROC}/{pid}/fd"):
            try:
                link = os.readlink(f"{PROC}/{pid}/fd/{fd}")
            except OSError:
                continue
            if link.startswith("socket:[") and link[8:-1] in inodes:
                return True
    except OSError:
        pass
    return False


def ancestors(pid: int) -> list:
    out, seen = [], set()
    while pid > 1 and pid not in seen:
        seen.add(pid)
        pid = proc_ppid(pid)
        if pid:
            out.append(pid)
    return out


# ---- the safety checks -----------------------------------------------------------------------------
def _same_display(d) -> bool:
    """d names display :97 (":97", ":97.0", "localhost:97", "unix:97.0")."""
    return bool(d) and re.fullmatch(r"(?:[\w.-]*|unix)?:97(?:\.\d+)?", d.strip()) is not None


def env_problem():
    """Something in this server's own environment that would aim it at the real desktop or kitty."""
    if os.environ.get("NL_TEST_DISPLAY", DISP) != DISP:
        return f"NL_TEST_DISPLAY is {os.environ['NL_TEST_DISPLAY']!r}; this server only uses {DISP}"
    if _same_display(os.environ.get("DISPLAY")):
        return f"the desktop's own DISPLAY is {DISP}: XTest there could reach a real screen"
    if os.environ.get("KITTY_LISTEN_ON") == SOCK:
        return "this server runs inside the test kitty itself"
    return None


def _script_of(cmd: list):
    """check.sh / record.sh / capture.sh when this command line runs one (a shell running it, or the
    script itself), else None. An editor or grep naming the file doesn't count, nor this server."""
    if not cmd:
        return None
    prog = os.path.basename(cmd[0])
    if prog in SHELLS:
        opts = []
        for a in cmd[1:]:
            if not a.startswith("-"):
                break
            opts.append(a)
        if any(not o.startswith("--") and "c" in o for o in opts):
            return None                          # bash -c '…': a command line, not a script
        rest = [a for a in cmd[1:] if not a.startswith("-")][:1]
    else:
        rest = cmd[:1]
    for a in rest:
        if os.path.basename(a) in ("check.sh", "record.sh"):
            return os.path.basename(a)
        if a.replace("\\", "/").endswith("short/capture.sh"):
            return "capture.sh"
    return None


def busy_users() -> list:
    """Other users of the test kitty running now: [(pid, script)]. A script among this server's own
    ancestors is the one driving it: it and the processes under it (its subshells) don't count; the
    same script run separately does."""
    me = os.getpid()
    anc = ancestors(me)
    mine = set(anc) | {me}
    drivers = {p for p in anc if _script_of(proc_cmdline(p))}
    out = []
    for pid in proc_pids():
        if pid in mine:
            continue
        s = _script_of(proc_cmdline(pid))
        if s and not (drivers and drivers & set(ancestors(pid))):
            out.append((pid, s))
    return out


def _listens_on_sock(cmd: list) -> bool:
    return any((a == "--listen-on" and i + 1 < len(cmd) and cmd[i + 1] == SOCK) or a == f"--listen-on={SOCK}"
               for i, a in enumerate(cmd))


def kitty_status() -> dict:
    """Which kitty holds the test socket: {"kind": "none" | "ours" | "foreign", "pid", "why"}.
    Ours: a kitty of this user started with --listen-on SOCK that holds the socket, whose own
    environment has DISPLAY=:97, no Wayland, and this server's state and config folders."""
    inodes = unix_inodes(SOCK_NAME)
    cands = [p for p in proc_pids() if _listens_on_sock(proc_cmdline(p))]
    holders = [p for p in cands if proc_holds(p, inodes)] if inodes else []
    if not holders:
        if inodes:
            return {"kind": "foreign", "pid": None, "why": f"something not started as a test kitty holds {SOCK}"}
        return {"kind": "none", "pid": None, "why": "no test kitty is running"}
    roots = [p for p in holders if proc_ppid(p) not in holders] or holders   # (not a forked helper)
    pid = roots[0]
    env = proc_environ(pid)
    want_state = os.path.realpath(state_dir())
    if env.get("DISPLAY") != DISP or env.get("WAYLAND_DISPLAY"):
        return {"kind": "foreign", "pid": pid, "why": f"the kitty on {SOCK} isn't on the hidden display {DISP}"}
    if os.path.realpath(env.get("NINELIVES_STATE", "")) != want_state:
        return {"kind": "foreign", "pid": pid,
                "why": f"the test kitty on {SOCK} is someone else's (state folder {env.get('NINELIVES_STATE', '?')}); "
                       "check.sh, record.sh or a manual test-kitty.sh may be using it"}
    if os.path.realpath(env.get("KITTY_CONFIG_DIRECTORY", "")) != os.path.realpath(conf_dir()):
        return {"kind": "foreign", "pid": pid, "why": "the test kitty's config folder isn't this server's"}
    return {"kind": "ours", "pid": pid, "why": "this server's test kitty"}


def xvfb_status() -> dict:
    """The X server on :97: an Xvfb of this user that holds :97's socket."""
    if _same_display(os.environ.get("DISPLAY")):
        return {"ok": False, "pid": None, "why": f"{DISP} is the desktop's own display"}
    inodes = set()
    for p in X_SOCKETS:
        inodes |= unix_inodes(p)
    for pid in proc_pids():
        cmd = proc_cmdline(pid)
        if cmd and os.path.basename(cmd[0]) == "Xvfb" and cmd[1:2] == [DISP]:
            if inodes and proc_holds(pid, inodes):
                return {"ok": True, "pid": pid, "why": f"Xvfb {DISP}"}
            return {"ok": False, "pid": pid, "why": f"Xvfb {DISP} doesn't hold the display's socket"}
    return {"ok": False, "pid": None, "why": f"no Xvfb of this user serves {DISP}"}


def lease_path() -> str:
    """One lease file per user for the test socket and display (they are fixed, so one session at a time)."""
    base = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    return os.path.join(base, f"ninelives-test-kitty-{os.getuid()}.lease")


def take_lease() -> None:
    """Take this session's lease on the test kitty (an exclusive flock, held until stop or exit), or
    refuse when another ninelives-cat session holds it. Only the holder may drive, restart or stop it."""
    if _lease["fd"] is not None:
        return
    fd = os.open(lease_path(), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        if os.fstat(fd).st_uid != os.getuid():
            raise Refused(f"{lease_path()} isn't this user's")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            holder = os.pread(fd, 32, 0).decode(errors="replace").strip() or "?"
            raise Refused(f"another ninelives-cat session (pid {holder}) holds the test kitty; "
                          "only one session at a time") from None
    except BaseException:
        os.close(fd)
        raise
    os.ftruncate(fd, 0)
    os.pwrite(fd, f"{os.getpid()}\n".encode(), 0)
    _lease["fd"] = fd


def drop_lease() -> None:
    fd, _lease["fd"] = _lease["fd"], None
    if fd is not None:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def guard(display: bool = False) -> dict:
    """Refuse unless the test kitty is this server's, nobody else is using it, and (display) the
    hidden display is an Xvfb. Run before every kitty command, click, key and screen grab."""
    p = env_problem()
    if p:
        raise Refused(p)
    busy = busy_users()
    if busy:
        raise Refused("the test kitty is busy: " + ", ".join(f"{s} (pid {pid})" for pid, s in busy)
                      + " is running; only one user of the test kitty at a time")
    take_lease()
    k = kitty_status()
    if k["kind"] != "ours":
        raise Refused(k["why"] + ("; start one with the start tool" if k["kind"] == "none" else ""))
    if display:
        x = xvfb_status()
        if not x["ok"]:
            raise Refused(x["why"])
    return k


def child_env(extra: dict = None) -> dict:
    """The environment for everything this server runs: no kitty or Wayland variables from the
    desktop (the real kitty's socket among them), the hidden display, this server's test folder."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("KITTY_") and k not in ("WAYLAND_DISPLAY", "NL_KITTY_SOCKET", "NL_TEST_SCENE",
                                                        "NL_TEST_CAT_DICE", "NINELIVES_STATE")}
    env.update(DISPLAY=DISP, NL_TEST_DISPLAY=DISP, NL_TEST_DIR=test_dir())
    env.update(extra or {})
    return env


# ---- the only ways out: kitty @, test-kitty.sh, xclick.py, xkey.py, ffmpeg ---------------------
def kitty_at(*args, timeout: float = 20) -> str:
    """`kitty @ --to <test socket> ARGS`, after the guard. The socket is never an argument."""
    guard()
    r = subprocess.run([KITTY, "@", "--to", SOCK, *[str(a) for a in args]], capture_output=True, text=True,
                       timeout=timeout, env=child_env(), stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise RuntimeError(f"kitty @ {args[0]}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout


def test_kitty_sh(*args, extra: dict = None, timeout: float = 150) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", os.path.join(REPO, "scripts", "test-kitty.sh"), *args], capture_output=True,
                          text=True, timeout=timeout, env=child_env(extra), stdin=subprocess.DEVNULL)


def screen_size() -> tuple:
    try:
        with open(os.path.join(test_dir(), "screen")) as f:
            m = re.fullmatch(r"(\d+)x(\d+)", f.read().strip())
    except OSError:
        m = None
    if not m:
        raise Refused("the test kitty's screen size is unknown (start it first)")
    return int(m.group(1)), int(m.group(2))


def _point(x, y) -> tuple:
    w, h = screen_size()
    try:
        x, y = int(x), int(y)
    except (TypeError, ValueError):
        raise Refused(f"no point to click: {x!r}, {y!r}") from None
    if not (0 <= x < w and 0 <= y < h):
        raise Refused(f"{x},{y} is outside the hidden screen ({w}x{h})")
    return x, y


def xclick(x, y, *more) -> None:
    """scripts/xclick.py on :97 only: more is a button ("1", "3"), "move", or "drag", X2, Y2."""
    guard(display=True)
    x, y = _point(x, y)
    more = [str(m) for m in more]
    if more[:1] == ["drag"]:
        more = ["drag", *map(str, _point(more[1], more[2]))]
    elif more not in ([], ["move"], ["1"], ["2"], ["3"]):
        raise Refused(f"xclick: {more}")
    r = subprocess.run([sys.executable, os.path.join(REPO, "scripts", "xclick.py"), DISP, str(x), str(y), *more],
                       capture_output=True, text=True, timeout=20, env=child_env(), stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise RuntimeError(f"xclick: {r.stderr.strip()[:200]}")


KEY_RE = re.compile(r"[A-Za-z0-9_]+(\+[A-Za-z0-9_]+)*")
TYPE_RE = re.compile(r"[A-Za-z0-9 ]{1,200}")


def xkey(*keys, text: str = None) -> None:
    """scripts/xkey.py on :97 only: key combos (X keysym names joined by +), or text to type."""
    guard(display=True)
    if text is not None:
        if not TYPE_RE.fullmatch(text):
            raise Refused("text to type: letters, digits and spaces only (1-200)")
        args = ["--type", text]
    else:
        if not keys or len(keys) > 20 or not all(isinstance(k, str) and KEY_RE.fullmatch(k) and len(k) <= 40 for k in keys):
            raise Refused("keys: 1-20 X keysym names like Escape, Return, Up, shift, ctrl+alt+u")
        args = list(keys)
    r = subprocess.run([sys.executable, os.path.join(REPO, "scripts", "xkey.py"), DISP, *args],
                       capture_output=True, text=True, timeout=30, env=child_env(), stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise RuntimeError(f"xkey: {(r.stderr or r.stdout).strip()[:200]}")


def grab(path: str, vf: str) -> None:
    """One frame of :97 (the whole hidden screen, then the filter) as a PNG."""
    guard(display=True)
    w, h = screen_size()
    r = subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "x11grab", "-video_size", f"{w}x{h}", "-i", DISP,
                        "-frames:v", "1", "-vf", vf, path], capture_output=True, text=True, timeout=30,
                       env=child_env(), stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise RuntimeError(f"screen grab: {r.stderr.strip()[:300]}")


# ---- state files ----------------------------------------------------------------------------------
def read_state(name: str) -> str:
    try:
        with open(os.path.join(state_dir(), name), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def _age(name: str):
    try:
        return round(time.time() - os.path.getmtime(os.path.join(state_dir(), name)), 1)
    except OSError:
        return None


def parse_kv(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        k, sep, v = line.partition(": ")
        if sep and k and not k.startswith("| "):
            out.setdefault(k, v.strip())
    return out


def _ints(s: str) -> list:
    try:
        return [int(v) for v in (s or "").split()]
    except ValueError:
        return []


def parse_cat(text: str) -> dict:
    """cat.txt: where Nine is drawn (screen px), its frame and eyes, its bubble and the buttons."""
    kv = parse_kv(text)
    out = {k: kv.get(k) for k in ("mode", "spot", "frame", "talk", "eyes")}
    c = (kv.get("cat") or "").split()
    if len(c) == 5:
        out["cat"] = {"x": int(c[0]), "y": int(c[1]), "w": int(c[2]), "h": int(c[3]), "size": c[4]}
    if _ints(kv.get("click")):
        out["click"] = _ints(kv["click"])[:2]
    b = (kv.get("bubble") or "closed").split()
    bub = {"open": b[:1] == ["open"]}
    if bub["open"]:
        bub.update(kind=b[1] if len(b) > 1 else "", how=b[2] if len(b) > 2 else "",
                   item=b[3] if len(b) > 3 else "", about=" ".join(b[4:]))
        bub["said"] = kv.get("bubble said")
        bub["drawn"] = kv.get("bubble drawn")
        if _ints(kv.get("bubble box")):
            bub["box"] = _ints(kv["bubble box"])[:4]
        bub["buttons"] = {k[7:]: _ints(v)[:2] for k, v in kv.items()
                          if k.startswith("bubble ") and k[7:] not in ("said", "drawn", "box")}
    out["bubble"] = bub
    return out


def parse_ctl_state(text: str) -> dict:
    """cat_ctl.py state: "mode=floor spot=floor x=12.0 …" into fields."""
    out = {}
    for part in text.split():
        k, sep, v = part.partition("=")
        if sep:
            try:
                out[k] = int(v) if re.fullmatch(r"-?\d+", v) else float(v) if re.fullmatch(r"-?\d+\.\d*", v) else v
            except ValueError:
                out[k] = v
    return out


def parse_menu(text: str) -> dict:
    kv = parse_kv(text)
    out = {"open": (kv.get("menu") or "closed").startswith("open"), "where": (kv.get("menu") or "closed").split()[1:2]}
    out["where"] = out["where"][0] if out["where"] else None
    if out["open"]:
        out["rows"] = _ints(kv.get("rows"))
        out["cat_rows"] = _ints(kv.get("cat rows"))
        out["selected"] = kv.get("sel")
        out["lines"] = [line[2:] for line in text.splitlines() if line.startswith("| ")]
        out["options"] = {k[6:]: _ints(v)[:2] for k, v in kv.items() if k.startswith("click ")}
    return out


def parse_tip(text: str) -> dict:
    lines = text.splitlines()
    kv = parse_kv(text)
    tab = kv.get("tab")
    out = {"open": bool(tab) and tab != "none", "tab": int(tab) if tab and tab.isdigit() else None}
    if out["open"]:
        out["rows"] = _ints(kv.get("rows"))
        # where each colour's dot is, as (column, row) in the sidebar's cells
        dots = [(ln, re.fullmatch(r"pick ([a-z]+): (\d+) (\d+)", ln)) for ln in lines]
        out["picks"] = {m[1]: [int(m[2]), int(m[3])] for _, m in dots if m}
        out["text"] = [ln for ln, m in dots if not m and not ln.startswith(("tab: ", "rows: "))]
    return out


def parse_sidebar(text: str) -> dict:
    kv = parse_kv(text)
    out = {k: kv.get(k) for k in ("shown", "hidden", "agents", "colours", "spacing", "drawn folder")}
    c = _ints(kv.get("cells"))
    if len(c) == 5:
        out["cells"] = dict(zip(("left", "top", "cw", "ch", "cols"), c))
    out["tabs"] = {int(n): int(r) for n, r in re.findall(r"\b(\d+):(\d+)", kv.get("tabs", ""))}
    out["buttons"] = {k[7:]: _ints(v)[:2] for k, v in kv.items() if k.startswith("button ") and k != "button rows"}
    out["active"] = int(kv["active"]) if (kv.get("active") or "").isdigit() else None
    if _ints(kv.get("click")):
        out["hidden_click"] = _ints(kv["click"])[:2]
    return out


def cat_info() -> dict:
    return parse_cat(read_state("cat.txt"))


def wait_for(fn, timeout: float = 10.0, step: float = 0.2):
    """fn() until it returns something true, up to timeout s; the last value either way."""
    end = time.monotonic() + timeout
    v = fn()
    while not v and time.monotonic() < end:
        time.sleep(step)
        v = fn()
    return v


# ---- the cat (tests/cat_ctl.py, a kitten run in the test kitty) -----------------------------------
CAT_COMMANDS = ("walk", "visit", "home", "freeze", "thaw", "day", "say", "pace", "curious", "state", "timing")


def cat_ctl(*args) -> str:
    return kitty_at("kitten", CAT_CTL, *[str(a) for a in args]).strip()


def cat_ctl_state() -> dict:
    return parse_ctl_state(cat_ctl("state"))


def wait_still(timeout: float = 10.0) -> dict:
    """Until Nine stands still (cat.txt isn't written while it walks), then a moment for cat.txt."""
    st = wait_for(lambda: (lambda s: s if s.get("path") == 0 else None)(cat_ctl_state()), timeout, 0.25)
    time.sleep(0.4)
    return st or cat_ctl_state()


def _cat_click_point() -> list:
    c = cat_info()
    if not c.get("click"):
        raise Refused(f"no cat to click (mode {c.get('mode')}, spot {c.get('spot')}): Nine is drawn on the floor "
                      "only while the tabs leave room")
    return c["click"]


def _active_tab():
    try:
        tabs = json.loads(kitty_at("ls"))[0]["tabs"]
        return next((i + 1 for i, t in enumerate(tabs) if t.get("is_active")), None)
    except (ValueError, IndexError, KeyError, RuntimeError):
        return None


def _menu_now_after(t0: float, want_open: bool, timeout: float = 4.0) -> dict:
    def ok():
        try:
            fresh = os.path.getmtime(os.path.join(state_dir(), "menu.txt")) >= t0 - 0.05
        except OSError:
            fresh = False
        m = parse_menu(read_state("menu.txt"))
        return m if fresh and m["open"] == want_open else None
    return wait_for(ok, timeout) or parse_menu(read_state("menu.txt"))


# ---- tools -----------------------------------------------------------------------------------------
def _arg(args, name, kind, default=None, choices=None, lo=None, hi=None, pattern=None, required=False):
    if name in args:
        v = args[name]
        if v is None:
            raise BadArg(f"{name}: a value, not null (leave it out for the default)")
    else:
        v = default
    if v is None:
        if required:
            raise BadArg(f"{name} is required")
        return None
    if kind is bool:
        if not isinstance(v, bool):
            raise BadArg(f"{name}: true or false")
    elif kind is int:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or int(v) != v:
            raise BadArg(f"{name}: a whole number")
        v = int(v)
    elif kind is float:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise BadArg(f"{name}: a number")
        v = float(v)
    elif kind is str:
        if not isinstance(v, str):
            raise BadArg(f"{name}: a string")
    if choices is not None and v not in choices:
        raise BadArg(f"{name}: one of {', '.join(map(str, choices))}")
    if lo is not None and v < lo or hi is not None and v > hi:
        raise BadArg(f"{name}: {lo} to {hi}")
    if pattern is not None and not re.fullmatch(pattern, v):
        raise BadArg(f"{name}: doesn't match {pattern}")
    return v


def t_status(args) -> list:
    k = kitty_status()
    x = xvfb_status()
    busy = busy_users()
    out = {"test_kitty": k["kind"], "why": k["why"], "kitty_pid": k["pid"], "display": DISP, "xvfb": x["why"],
           "socket": SOCK, "busy": [f"{s} (pid {p})" for p, s in busy], "env_problem": env_problem(),
           "folder": test_dir(), "started_by_this_server": _started["by_us"]}
    try:
        out["screen"] = "%dx%d" % screen_size()
    except Refused:
        out["screen"] = None
    stub = os.path.join(test_dir(), "bin", "paplay")
    try:
        with open(stub) as f:
            out["sound_stubs"] = "stub.log" in f.read()
    except OSError:
        out["sound_stubs"] = None
    try:
        with open(os.path.join(conf_dir(), "kitty.conf")) as f:
            m = re.search(r"^include cosmic-(dark|light)\.conf", f.read(), re.M)
        out["theme"] = m.group(1) if m else None
    except (OSError, Refused):
        out["theme"] = None
    if k["kind"] == "ours":
        out["cat"] = cat_info()
        out["sidebar"] = parse_sidebar(read_state("sidebar.txt"))
    return [_json(out)]


def t_start(args) -> list:
    theme = _arg(args, "theme", str, "dark", ("dark", "light"))
    size = _arg(args, "size", str, "1100x760", pattern=r"\d{3,4}x\d{3,4}")
    w, h = (int(v) for v in size.split("x"))
    if not (640 <= w <= 2400 and 400 <= h <= 1600):
        raise BadArg("size: 640-2400 x 400-1600")
    font = _arg(args, "font_size", float, None, lo=6, hi=40)
    scene = _arg(args, "scene", str, "status", ("status", "empty"))
    calm = _arg(args, "calm", bool, True)
    seed = _arg(args, "dice_seed", int, None, lo=0, hi=10 ** 9)
    replace = _arg(args, "replace", bool, False)
    p = env_problem()
    if p:
        raise Refused(p)
    busy = busy_users()
    if busy:
        raise Refused("the test kitty is busy: " + ", ".join(f"{s} (pid {pid})" for pid, s in busy))
    take_lease()
    out_dir()
    preflight(replace)
    extra = {}
    if scene == "empty":
        extra["NL_TEST_SCENE"] = "none"
    if seed is not None:
        extra["NL_TEST_CAT_DICE"] = str(seed)
    cmd = ["start", theme, size] + ([("%g" % font)] if font else [])
    for name in ("kitty.pid", "xvfb.pid"):      # (what this start records is what a rollback stops)
        try:
            os.remove(os.path.join(test_dir(), name))
        except OSError:
            pass
    _started["by_us"] = True
    try:
        r = test_kitty_sh(*cmd, extra=extra)
        if r.returncode != 0:
            raise RuntimeError(f"start failed ({r.returncode}): {(r.stderr or r.stdout).strip()[-800:]}")
        guard(display=True)
        wait_for(lambda: read_state("sidebar.txt"), 15)
        notes = []
        if calm:          # as check.sh: no words of its own, no wandering, no night nap
            settings_mod().set_talk(conf_dir(), "off")
            for c in ("day", "freeze", "home"):
                cat_ctl(c)
            notes.append("calm: cat-talk off, day, freeze, home")
        wait_for(lambda: cat_info().get("mode"), 10)
    except BaseException:
        rollback()
        raise
    log_mark()
    return [_text(r.stdout.strip() + ("\n" + "; ".join(notes) if notes else "")), *t_status({})]


def _pid_file(folder: str, name: str):
    try:
        with open(os.path.join(folder, name)) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def _test_folder_of(pid: int):
    """The test-kitty.sh folder a kitty on the test socket runs from, when its environment says it is
    one (state and config both inside that folder, on the hidden display, with its screen file), else None."""
    env = proc_environ(pid)
    state, conf = env.get("NINELIVES_STATE", ""), env.get("KITTY_CONFIG_DIRECTORY", "")
    t = os.path.dirname(os.path.realpath(state)) if state else ""
    if (not t or env.get("DISPLAY") != DISP or os.path.basename(state.rstrip("/")) != "state"
            or os.path.realpath(conf) != os.path.join(t, "home", ".config", "kitty")
            or not os.path.exists(os.path.join(t, "screen"))):
        return None
    return t


def preflight(replace: bool) -> None:
    """Before start: test-kitty.sh's start stops any kitty on the test socket and any Xvfb on :97, so
    whatever is there must be this server's own leftover, or (replace) another test instance's
    verified leftover: a test-kitty.sh kitty and the Xvfb its folder recorded. Anything else on :97
    (an X server that isn't such an Xvfb) is refused, replace or not."""
    k = kitty_status()
    mine = test_dir()
    allowed_xvfb = {_pid_file(mine, "xvfb.pid")} - {None}
    if k["kind"] == "foreign":
        t = _test_folder_of(k["pid"]) if k["pid"] else None
        if not replace:
            raise Refused(k["why"] + "; if it's a leftover nobody uses, pass replace: true (it will be stopped)")
        if t is None:
            raise Refused(k["why"] + "; it isn't a test-kitty.sh instance, so not replacing it")
        allowed_xvfb |= {_pid_file(t, "xvfb.pid")} - {None}
    inodes = set()
    for path in X_SOCKETS:
        inodes |= unix_inodes(path)
    holders = [p for p in proc_pids() if inodes and proc_holds(p, inodes)]
    xvfbs = [p for p in proc_pids() if (lambda c: c and os.path.basename(c[0]) == "Xvfb" and c[1:2] == [DISP])(proc_cmdline(p))]
    if inodes and not holders:
        raise Refused(f"something that isn't this user's serves {DISP}; not starting there")
    for pid in set(holders) | set(xvfbs):
        cmd = proc_cmdline(pid)
        if not (cmd and os.path.basename(cmd[0]) == "Xvfb" and pid in allowed_xvfb):
            raise Refused(f"{DISP} is served by pid {pid} ({' '.join(cmd[:2]) or '?'}), not a test instance's "
                          "Xvfb this server may stop" + ("" if replace else "; if it's a leftover test Xvfb whose "
                                                          "kitty is gone, stop it yourself"))


def rollback() -> None:
    """A start that failed part way: stop only what this start recorded (its kitty.pid and xvfb.pid),
    and only if they still are a kitty on the test socket and an Xvfb on :97."""
    for name, ok in (("kitty.pid", _listens_on_sock),
                     ("xvfb.pid", lambda c: bool(c) and os.path.basename(c[0]) == "Xvfb" and c[1:2] == [DISP])):
        pid = _pid_file(test_dir(), name)
        if pid and ok(proc_cmdline(pid)):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
    _started["by_us"] = False


def t_stop(args) -> list:
    p = env_problem()
    if p:
        raise Refused(p)
    busy = busy_users()
    if busy:
        raise Refused("the test kitty is busy: " + ", ".join(f"{s} (pid {pid})" for pid, s in busy))
    take_lease()
    k = kitty_status()
    if k["kind"] == "foreign":
        raise Refused(k["why"] + "; not stopping someone else's test kitty")
    if k["kind"] == "none" and not _started["by_us"]:
        x = xvfb_status()                   # (test-kitty.sh stop would kill any Xvfb on :97)
        if x["pid"]:
            raise Refused(f"no test kitty, and the Xvfb on {DISP} (pid {x['pid']}) isn't this server's; not stopping it")
        drop_lease()
        return [_text("nothing was running")]
    r = test_kitty_sh("stop", timeout=30)
    _started["by_us"] = False
    drop_lease()
    return [_text(f"stopped ({'was running' if k['kind'] == 'ours' else 'nothing was running'})"
                  + (f": {r.stderr.strip()[:200]}" if r.returncode else ""))]


def _ls_tabs() -> list:
    return json.loads(kitty_at("ls"))[0]["tabs"]


def _tab_arg(args) -> int:
    return _arg(args, "tab", int, required=True, lo=1, hi=999)


def _tab_number(n: int, tabs) -> int:
    if n > len(tabs):
        raise BadArg(f"tab: 1 to {len(tabs)}")
    return n


def t_tabs(args) -> list:
    tabs = _ls_tabs()
    sb = parse_sidebar(read_state("sidebar.txt"))
    agents = dict(re.findall(r"(\d+):(\S+)", sb.get("agents") or ""))
    code = os.path.join(test_dir(), "code")
    rows = []
    for i, t in enumerate(tabs, 1):
        w = t["windows"][0] if t["windows"] else {}
        cwd = w.get("cwd", "")
        rows.append({"tab": i, "title": t.get("title"), "active": t.get("is_active"),
                     "window_ids": [x["id"] for x in t["windows"]],
                     "folder": os.path.relpath(cwd, code) if cwd.startswith(code) else os.path.basename(cwd),
                     "agent_mark": agents.get(str(i)), "sidebar_row": sb["tabs"].get(i)})
    return [_json({"tabs": rows, "shown": sb.get("shown"), "hidden": sb.get("hidden"), "active": sb.get("active")})]


STATES = {"working": "working", "waiting": "blocked", "blocked": "blocked", "done": "done", "error": "error"}
FOLDER_RE = r"[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+){0,3}"
TITLE_RE = r"[A-Za-z0-9 .,:!?#()_-]{0,60}"


def _window_pid(wid: int):
    for t in _ls_tabs():
        for w in t["windows"]:
            if w["id"] == wid:
                return int(w["pid"])
    return None


def open_window_tty(wid: int, kitty_pid: int) -> tuple:
    """(fd, pid): the terminal of one of the test kitty's windows, opened once through its process's
    own fd 0 (not a /dev/pts path that could name another terminal later): a pty of this user, whose
    process descends from the test kitty."""
    pid = _window_pid(wid)
    if pid is None:
        raise BadArg(f"no window {wid} in the test kitty")
    if kitty_pid not in ancestors(pid)[:8]:
        raise Refused(f"window {wid}'s process doesn't descend from the test kitty")
    link = os.readlink(f"{PROC}/{pid}/fd/0")
    if not re.fullmatch(r"/dev/pts/\d+", link):
        raise Refused(f"window {wid}'s terminal {link} isn't a pty")
    fd = os.open(f"{PROC}/{pid}/fd/0", os.O_WRONLY | os.O_NOCTTY | os.O_CLOEXEC)
    try:
        st = os.fstat(fd)
        if not stat.S_ISCHR(st.st_mode) or st.st_uid != os.getuid() or not os.isatty(fd):
            raise Refused(f"window {wid}'s terminal isn't a pty of this user")
    except BaseException:
        os.close(fd)
        raise
    return fd, pid


def write_state(wid: int, state: str) -> None:
    """What Claude Code reports to kitty (OSC 7501), written to the window's terminal (record.sh),
    through one descriptor for both writes of done; a window gone in between fails."""
    k = guard()
    fd, pid = open_window_tty(wid, k["pid"])
    try:
        if state == "output":
            os.write(fd, b"new output\r\n")
            return
        if state == "done":                              # (as st done: working first, then done)
            os.write(fd, b"\x1b]7501;id=a:state=working\x07")
            time.sleep(1.5)
            if _window_pid(wid) != pid:
                raise RuntimeError(f"window {wid} is gone (or runs something else now); done not written")
        os.write(fd, f"\x1b]7501;id=a:state={STATES[state]}\x07".encode())
    finally:
        os.close(fd)


def t_tab_new(args) -> list:
    folder = _arg(args, "folder", str, "webapp", pattern=FOLDER_RE)
    if ".." in folder.split("/"):
        raise BadArg("folder: no ..")
    title = _arg(args, "title", str, "", pattern=TITLE_RE)
    agent = _arg(args, "agent", str, "claude", ("claude", "omp", "none"))
    state = _arg(args, "state", str, "idle", ("idle", "working", "waiting", "done", "error", "output"))
    focus = _arg(args, "focus", bool, False)
    guard()
    path = os.path.join(test_dir(), "code", folder)
    os.makedirs(path, exist_ok=True)
    wid = int(kitty_at("launch", "--type=tab", *([] if focus else ["--keep-focus"]), "--cwd", path,
                       "bash", "--norc").strip())
    time.sleep(0.4)
    if agent != "none":
        shown = (f"✳ {title}" if agent == "claude" else title) or "✳ Claude"
        kitty_at("send-text", "--match", f"id:{wid}", f"NOWAIT=1 st title '{shown}'; AGENT={agent} st idle\n")
    elif title:
        kitty_at("send-text", "--match", f"id:{wid}", f"st title '{title}'\n")
    if state != "idle":
        time.sleep(0.8)
        write_state(wid, state)
    if focus:
        kitty_at("focus-window", "--match", f"id:{wid}")
    time.sleep(0.6)
    tabs = _ls_tabs()
    n = next((i + 1 for i, t in enumerate(tabs) if any(w["id"] == wid for w in t["windows"])), None)
    return [_text(f"tab {n} (window {wid}) in code/{folder}, agent {agent}, state {state}")]


def t_tab_state(args) -> list:
    n = _tab_arg(args)
    state = _arg(args, "state", str, required=True, choices=("working", "waiting", "done", "error", "output"))
    tabs = _ls_tabs()
    n = _tab_number(n, tabs)
    wid = tabs[n - 1]["windows"][0]["id"]
    write_state(wid, state)
    time.sleep(0.8)
    return [_text(f"tab {n} (window {wid}): {state}"), *t_tabs({})]


def t_tab_focus(args) -> list:
    n = _tab_arg(args)
    tabs = _ls_tabs()
    n = _tab_number(n, tabs)
    kitty_at("focus-tab", "--match", f"id:{int(tabs[n - 1]['id'])}")       # (the listed tab, not an index)
    time.sleep(0.5)
    return [_text(f"active tab: {_active_tab()}")]


def t_tab_close(args) -> list:
    n = _tab_arg(args)
    tabs = _ls_tabs()
    n = _tab_number(n, tabs)
    if len(tabs) < 2:
        raise Refused("not closing the last tab (the test kitty would quit)")
    kitty_at("close-tab", "--match", f"id:{int(tabs[n - 1]['id'])}")
    time.sleep(0.6)
    return [_text(f"closed tab {n}; {len(_ls_tabs())} tabs left")]


def t_cat(args) -> list:
    cmd = _arg(args, "command", str, required=True, choices=CAT_COMMANDS)
    v = _arg(args, "value", float, None, lo=0, hi=5000)
    extra = []
    if cmd == "walk":
        if v is None:
            raise BadArg("walk: value (px from the sidebar's left edge) is required")
        extra = ["%g" % v]
    elif cmd == "pace":
        extra = [str(int(min(10, max(1, v or 2))))]
    elif cmd == "curious":
        extra = ["%g" % min(120, max(1, v or 30))]
    said = cat_ctl(cmd, *extra)
    if cmd in ("state", "timing"):
        return [_text(said), _json(parse_ctl_state(said))] if cmd == "state" else [_text(said)]
    return [_text(said), _json(parse_ctl_state(said))]


def t_cat_state(args) -> list:
    guard()
    ctl = cat_ctl_state()
    return [_json({"cat_ctl": ctl, "cat_txt": cat_info(), "cat_txt_age_s": _age("cat.txt"),
                   "note": "cat.txt isn't written while Nine walks (path > 0): cat_ctl's x/y are live"})]


def t_cat_click(args) -> list:
    button = _arg(args, "button", str, "left", ("left", "right"))
    wait_words = _arg(args, "wait_words", bool, True)
    guard(display=True)
    wait_still()
    x, y = _cat_click_point()
    t0 = time.time()
    if button == "right":
        xclick(x, y, "3")
        m = _menu_now_after(t0, True)
        return [_text(f"right-clicked Nine at {x},{y}: menu {'open ' + str(m.get('where')) if m['open'] else 'closed'}"),
                _json(m)]
    xclick(x, y)
    wait_for(lambda: cat_info()["bubble"]["open"], 5)
    if wait_words:
        wait_for(lambda: cat_info()["bubble"].get("said") == "all", 12)
    c = cat_info()
    return [_text(f"clicked Nine at {x},{y}: bubble {'open' if c['bubble']['open'] else 'closed'}"), _json(c)]


def t_cat_menu_pick(args) -> list:
    option = _arg(args, "option", str, required=True, pattern=r"[a-z …]{1,40}")
    guard(display=True)
    m = parse_menu(read_state("menu.txt"))
    if not m["open"]:
        t0 = time.time()
        wait_still()
        x, y = _cat_click_point()
        xclick(x, y, "3")
        m = _menu_now_after(t0, True)
    if not m["open"]:
        raise Refused("the menu didn't open")
    opts = m.get("options") or {}
    alias = {"talk events only": "talk events", "settings…": "settings", "all cat settings": "settings",
             "say something": "say", "hide nine": "hide"}
    name = alias.get(option, option)
    if name not in opts:
        raise Refused(f"no option {option!r} in the menu; it shows: {', '.join(opts)}")
    t0 = time.time()
    xclick(*opts[name])
    after = _menu_now_after(t0, False)
    time.sleep(0.6)
    return [_text(f"picked {name!r}: menu {'open' if after['open'] else 'closed'}"),
            _json({"settings": settings_now(), "cat": cat_info()})]


BUBBLE_BUTTONS = {"go": "do", "next": "next", "close": "quit"}


def t_bubble_button(args) -> list:
    which = _arg(args, "button", str, required=True, choices=tuple(BUBBLE_BUTTONS))
    guard(display=True)
    c = cat_info()
    if not c["bubble"]["open"]:
        raise Refused("Nine's bubble isn't open (cat_click opens it)")
    if _arg(args, "wait_words", bool, True):
        c = wait_for(lambda: (lambda i: i if i["bubble"].get("said") == "all" else None)(cat_info()), 12) or cat_info()
    btns = c["bubble"].get("buttons") or {}
    key = BUBBLE_BUTTONS[which]
    if key not in btns or len(btns[key]) != 2:
        raise Refused(f"the bubble has no {which} button now (it has: {', '.join(btns) or 'none'})")
    xclick(*btns[key])
    time.sleep(1.0)
    return [_text(f"clicked {which}; active tab {_active_tab()}"), _json(cat_info())]


def t_cat_drag(args) -> list:
    tx = _arg(args, "x", int, required=True)
    ty = _arg(args, "y", int, required=True)
    guard(display=True)
    _point(tx, ty)
    wait_still()
    c = cat_info()
    if c.get("mode") != "floor":
        raise Refused(f"Nine can be carried only while drawn on the floor (mode {c.get('mode')})")
    x, y = _cat_click_point()
    xclick(x, y, "drag", tx, ty)
    time.sleep(1.0)
    return [_text(f"dragged Nine from {x},{y} to {tx},{ty}"), _json({"cat_ctl": cat_ctl_state(), "cat_txt": cat_info()})]


def t_hover(args) -> list:
    x = _arg(args, "x", int, required=True)
    y = _arg(args, "y", int, required=True)
    curious = _arg(args, "curious", bool, True)
    guard(display=True)
    _point(x, y)
    wait_still()                              # (walking, it doesn't look: a curious spell would end)
    before = cat_info().get("eyes")
    if curious:
        cat_ctl("curious", "30")
    xclick(max(0, x - 15), y, "move")         # (two moves: the cat notices a pointer that moves)
    time.sleep(0.3)
    xclick(x, y, "move")
    seen = []

    def settled():           # a new value that holds for three reads (the eyes turn by steps)
        seen.append(cat_info().get("eyes"))
        return seen[-1] if len(seen) >= 3 and seen[-1] != before and seen[-1] == seen[-2] == seen[-3] else None
    eyes = wait_for(settled, 5) or cat_info().get("eyes")
    return [_text(f"pointer at {x},{y}: eyes {before} → {eyes}")]


def t_tab_right_click(args) -> list:
    guard(display=True)
    sb = parse_sidebar(read_state("sidebar.txt"))
    n = _arg(args, "tab", int, required=True, lo=1, hi=999)
    if n not in sb["tabs"] or "cells" not in sb:
        raise Refused(f"tab {n} isn't shown in the sidebar (shown: {sb.get('shown')})")
    c = sb["cells"]
    x = c["left"] + min(c["cols"] - 3, 15) * c["cw"]
    y = c["top"] + sb["tabs"][n] * c["ch"] + c["ch"] // 2
    t0 = time.time()
    xclick(x, y, "3")

    def tip():
        try:
            fresh = os.path.getmtime(os.path.join(state_dir(), "tip.txt")) >= t0 - 0.05
        except OSError:
            fresh = False
        t = parse_tip(read_state("tip.txt"))
        return t if fresh and t["open"] else None
    t = wait_for(tip, 4) or parse_tip(read_state("tip.txt"))
    return [_text(f"right-clicked tab {n} at {x},{y}: tooltip {'about tab ' + str(t['tab']) if t['open'] else 'closed'}"),
            _json(t)]


def t_click(args) -> list:
    x = _arg(args, "x", int, required=True)
    y = _arg(args, "y", int, required=True)
    button = _arg(args, "button", str, "left", ("left", "middle", "right"))
    xclick(x, y, {"left": "1", "middle": "2", "right": "3"}[button])
    time.sleep(0.6)
    return [_text(f"{button}-clicked {x},{y}; active tab {_active_tab()}")]


def t_keys(args) -> list:
    keys = args.get("keys")
    if not isinstance(keys, list):
        raise BadArg("keys: a list, e.g. [\"Escape\"]")
    xkey(*keys)
    time.sleep(0.5)
    return [_text(f"pressed {' '.join(keys)}"), _json({"menu": parse_menu(read_state("menu.txt")),
                                                       "tip": parse_tip(read_state("tip.txt")),
                                                       "bubble": cat_info()["bubble"]})]


def t_type_text(args) -> list:
    text = _arg(args, "text", str, required=True)
    into = _arg(args, "into", str, "terminal", ("terminal", "search"))
    then = _arg(args, "then", str, "none", ("none", "enter", "escape"))
    if not TYPE_RE.fullmatch(text):
        raise BadArg("text: letters, digits and spaces only (1-200)")
    guard(display=True)
    if into == "search":
        b = parse_sidebar(read_state("sidebar.txt"))["buttons"].get("search")
        if not b or len(b) != 2:
            raise Refused("no search field in sidebar.txt (sidebar buttons hidden?)")
        xclick(*b)
        time.sleep(0.5)
    xkey(text=text)
    if then != "none":
        time.sleep(0.3)
        xkey({"enter": "Return", "escape": "Escape"}[then])
    time.sleep(1.0)
    return [_text(f"typed {text!r} into the {into}{', then ' + then if then != 'none' else ''}; active tab {_active_tab()}")]


def settings_mod():
    spec = importlib.util.spec_from_file_location("nl_cat_mcp_settings", os.path.join(REPO, "config", "settings.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def settings_now() -> dict:
    sp, c = settings_mod(), conf_dir()
    return {"size": sp.cat_size(c), "gender": sp.cat_gender(c), "talk": sp.talk(c),
            "sounds": "on" if sp.is_on("catsounds", c) else "off", "eyes": "on" if sp.is_on("cateyes", c) else "off",
            "cat": "on" if sp.is_on("cat", c) else "off"}


def t_settings(args) -> list:
    """Write the settings given (same files as kitty-cat and the settings list), in the test
    kitty's config folder; then report them all."""
    want = {"size": ("large", "medium", "small"), "gender": ("she", "he"), "talk": ("on", "events", "off"),
            "sounds": ("on", "off"), "eyes": ("on", "off"), "cat": ("on", "off")}
    vals = {k: _arg(args, k, str, None, choices) for k, choices in want.items()}
    if any(v is not None for v in vals.values()):
        guard()
    sp, c = settings_mod(), conf_dir()
    if vals["size"]:
        sp.set_cat_size(c, vals["size"])
    if vals["gender"]:
        sp.set_cat_gender(c, vals["gender"])
    if vals["talk"]:
        sp.set_talk(c, {"events": "events only"}.get(vals["talk"], vals["talk"]))
    for key, row in (("sounds", "catsounds"), ("eyes", "cateyes"), ("cat", "cat")):
        if vals[key]:
            sp.set_on(row, c, vals[key] == "on")
    if any(v is not None for v in vals.values()):
        time.sleep(1.5)                       # (the sidebar looks at them once a second)
    return [_json({"settings": settings_now(), "cat": cat_info() if kitty_status()["kind"] == "ours" else None})]


def t_screenshot(args) -> list:
    area = _arg(args, "area", str, "sidebar", ("sidebar", "window", "cat", "rect"))
    scale = _arg(args, "scale", float, None, lo=0.1, hi=4)
    guard(display=True)
    w, h = screen_size()
    if area == "sidebar":
        c = parse_sidebar(read_state("sidebar.txt")).get("cells")
        sw = (c["left"] + c["cw"] * c["cols"]) if c else 330
        crop = (0, 0, min(w, sw), h)
        scale = scale or 2
    elif area == "cat":
        ci = cat_info()
        if "cat" not in ci:
            raise Refused(f"Nine isn't drawn (mode {ci.get('mode')})")
        boxes = [[ci["cat"]["x"], ci["cat"]["y"], ci["cat"]["x"] + ci["cat"]["w"], ci["cat"]["y"] + ci["cat"]["h"]]]
        if ci["bubble"].get("box"):
            boxes.append(ci["bubble"]["box"])
        x0, y0 = max(0, min(b[0] for b in boxes) - 20), max(0, min(b[1] for b in boxes) - 20)
        x1, y1 = min(w, max(b[2] for b in boxes) + 20), min(h, max(b[3] for b in boxes) + 20)
        crop = (x0, y0, x1 - x0, y1 - y0)
        scale = scale or 2
    elif area == "rect":
        x0, y0 = _point(_arg(args, "x", int, 0), _arg(args, "y", int, 0))
        rw = _arg(args, "width", int, required=True, lo=1, hi=w)
        rh = _arg(args, "height", int, required=True, lo=1, hi=h)
        crop = (x0, y0, min(rw, w - x0), min(rh, h - y0))
        scale = scale or 1
    else:
        crop = (0, 0, w, h)
        scale = scale or 1
    vf = f"crop={crop[2]}:{crop[3]}:{crop[0]}:{crop[1]}"
    if scale != 1:
        vf += f",scale=iw*{scale:g}:ih*{scale:g}:flags=neighbor"
    name = _arg(args, "name", str, area, pattern=r"[A-Za-z0-9_-]{1,40}")
    shots = os.path.join(out_dir(), "shots")
    os.makedirs(shots, exist_ok=True)
    path = os.path.join(shots, f"{name}-{int(time.time() * 1000)}.png")
    grab(path, vf)
    with open(path, "rb") as f:
        data = base64.b64encode(f.read()).decode()
    return [{"type": "image", "data": data, "mimeType": "image/png"},
            _text(f"{path} (area {area}: {crop[2]}x{crop[3]} at {crop[0]},{crop[1]}, scale {scale:g})")]


def t_observe(args) -> list:
    guard()
    return [_json({"cat": cat_info(), "cat_txt_age_s": _age("cat.txt"),
                   "menu": parse_menu(read_state("menu.txt")), "tip": parse_tip(read_state("tip.txt")),
                   "sidebar": parse_sidebar(read_state("sidebar.txt")), "settings": settings_now()})]


_log = {"mark": 0}
LOG_BAD = re.compile(r"traceback|error|exception|invalid tab title", re.I)


def log_mark() -> int:
    try:
        _log["mark"] = os.path.getsize(os.path.join(test_dir(), "kitty.log"))
    except OSError:
        _log["mark"] = 0
    return _log["mark"]


def log_since_mark() -> list:
    return log_read()[0]


def log_read() -> tuple:
    """(lines since the mark, the byte offset this read reached)."""
    try:
        with open(os.path.join(test_dir(), "kitty.log"), "rb") as f:
            f.seek(_log["mark"])
            data = f.read()
    except OSError:
        return [], _log["mark"]
    return data.decode(errors="replace").splitlines(), _log["mark"] + len(data)


def t_log(args) -> list:
    mark = _arg(args, "mark", bool, False)
    lines, end = log_read()
    bad = [ln for ln in lines if LOG_BAD.search(ln)]
    if mark:
        _log["mark"] = end          # (what's written after this read shows next time)
    return [_text(f"{len(bad)} error line(s) in kitty.log since the mark ({len(lines)} lines):\n" +
                  "\n".join((bad or lines[-20:])[-40:]))]


def t_sounds(args) -> list:
    path = os.path.join(test_dir(), "stub.log")
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        lines = []
    if _arg(args, "clear", bool, False):
        open(path, "w").close()
    lines = [re.sub(r"\S*/sounds/", "", ln) for ln in lines]
    return [_text(f"{len(lines)} sound(s)/notification(s) the stubs logged (none reached the speakers):\n" + "\n".join(lines[-40:]))]


# ---- clip: a few seconds of the hidden screen, a contact sheet and positions per frame ----------
def _band(center: int, tol: int) -> bytes:
    return bytes(1 if abs(v - center) <= tol else 0 for v in range(256))


FUR = (_band(168, 12), _band(176, 12), _band(191, 12))      # Nine's silver fur, #a8b0bf


def colour_bits(frame: bytes, tables) -> int:
    """One byte per pixel, as a big int: 1 where the pixel is near the colour (rgb24 frame)."""
    n = len(frame) // 3
    m = -1
    for i in range(3):
        m &= int.from_bytes(frame[i::3][:n].translate(tables[i]), "big")
    return m


def colour_mask(frame: bytes, tables) -> bytes:
    n = len(frame) // 3
    m = colour_bits(frame, tables)
    return m.to_bytes(n, "big") if m else bytes(n)


def _densest(counts, least: int, gap: int):
    """(start, end, total) of the densest run of counts >= least, joined across gaps up to `gap`."""
    bands, cur, last = [], None, -10 ** 9
    for i, n in enumerate(counts):
        if n < least:
            continue
        if cur is None or i - last > gap:
            cur = [i, i, 0]
            bands.append(cur)
        cur[1], cur[2], last = i, cur[2] + n, i
    return max(bands, key=lambda b: b[2]) if bands else None


def mask_box(mask: bytes, w: int, h: int, least: int = 3, gap: int = 8):
    """(x0, y0, x1, y1, count) of the densest patch of 1s: the densest band of rows, then the densest
    band of columns in it, then its rows again (the cat, not a grey icon or text beside it), or None."""
    rows = _densest([mask[y * w:(y + 1) * w].count(1) for y in range(h)], least, gap)
    if rows is None:
        return None
    cols = [0] * w
    for y in range(rows[0], rows[1] + 1):
        r = mask[y * w:(y + 1) * w]
        i = r.find(1)
        while i >= 0:
            cols[i] += 1
            i = r.find(1, i + 1)
    c = _densest(cols, 1, gap)
    if c is None:
        return None
    x0, x1 = c[0], c[1]
    ys = [y for y in range(rows[0], rows[1] + 1) if mask[y * w + x0:y * w + x1 + 1].count(1)]
    count = sum(mask[y * w + x0:y * w + x1 + 1].count(1) for y in ys)
    return x0, ys[0], x1, ys[-1], count


def box_mask(boxes, w: int, h: int) -> int:
    """A mask (as an int, like colour_mask's) with 1s inside the boxes [x0, y0, x1, y1]."""
    b = bytearray(w * h)
    for x0, y0, x1, y1 in boxes:
        x0, x1 = max(0, x0), min(w, x1)
        for y in range(max(0, y0), min(h, y1)):
            b[y * w + x0:y * w + x1] = b"\x01" * max(0, x1 - x0)
    return int.from_bytes(bytes(b), "big")


def chip_top(mask: bytes, w: int, h: int, x0: int, x1: int):
    """The first row where the bubble's button colour fills much of the bubble's left part (not a
    tab's fill: that starts at the sidebar's edge). check.sh's climb test does the same."""
    for y in range(h):
        row = mask[y * w:(y + 1) * w]
        if row[:6].count(1):
            continue
        if row[x0 + 4:min(w, x0 + 140, x1)].count(1) >= 40:
            return y
    return None


def static_mask(samples, w: int, h: int, cat_boxes=()) -> int:
    """The fur's grey that is the sidebar's, not the cat's: in most of the sample frames (up to 15,
    spread over the clip), outside the cat's own boxes (where cat.txt saw it)."""
    samples = list(samples)
    if not samples:
        return 0
    n = w * h
    votes = sum(colour_bits(f, FUR) for f in samples).to_bytes(n, "big")    # (each byte counts, < 256)
    most = bytes(1 if v * 2 > len(samples) else 0 for v in range(256))
    return int.from_bytes(votes.translate(most), "big") & ~box_mask(cat_boxes, w, h)


def _pick(count: int) -> list:
    return sorted({round(i * (count - 1) / 14) for i in range(15)}) if count > 0 else []


def analyse_frames(frames, w: int, h: int, cat_end: dict, chip_rgb=None, cat_boxes=(), static=None) -> list:
    """Per frame: Nine's fur box (from pixels, the sidebar's own grey left out: static_mask) and the
    bubble's button top row (when a bubble with a button was open at the end). frames may be a
    stream when static is given; else it is read into a list to find it."""
    bub = cat_end.get("bubble") or {}
    box = bub.get("box")
    tables = tuple(_band(c, 24) for c in chip_rgb) if chip_rgb and box else None
    n = w * h
    if static is None:
        frames = list(frames)
        static = static_mask([frames[i] for i in _pick(len(frames))], w, h, cat_boxes)
    out = []
    for i, f in enumerate(frames):
        m = colour_bits(f, FUR) & ~static
        fur = mask_box(m.to_bytes(n, "big") if m else bytes(n), w, h)
        row = {"frame": i, "cat_box": list(fur[:4]) if fur else None, "fur_px": fur[4] if fur else 0}
        if tables:
            row["button_top"] = chip_top(colour_mask(f, tables), w, h, box[0], box[2])
        out.append(row)
    return out


def decode_frames(video: str, size: int):
    """The clip's frames one at a time (rgb24), from an ffmpeg that can't read the MCP's stdin."""
    p = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-i", video, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    try:
        while True:
            buf = p.stdout.read(size)
            if len(buf) < size:
                break
            yield buf
    finally:
        p.stdout.close()
        if p.poll() is None:
            p.kill()
        p.wait()


def chip_colour(frame: bytes, w: int, h: int, cat_end: dict):
    """The bubble button's colour: the one most often met along its row, left of its words."""
    bub = cat_end.get("bubble") or {}
    box, btn = bub.get("box"), (bub.get("buttons") or {}).get("do") or (bub.get("buttons") or {}).get("next")
    if not box or not btn or not (0 <= btn[1] < h):
        return None
    seen = {}
    for x in range(box[0] + 4, max(box[0] + 5, btn[0] - 30)):
        if 0 <= x < w:
            o = (btn[1] * w + x) * 3
            c = frame[o:o + 3]
            seen[c] = seen.get(c, 0) + 1
    return tuple(max(seen, key=seen.get)) if seen else None


def button_summary(per: list, cat_end: dict):
    """How far the bubble's button moved over the clip (its top row per frame), or why it wasn't
    tracked. Tracked only if, in the last frame, the row found is just above the button cat.txt names
    (else the colour was found somewhere else, and a spread of 0 would mean nothing)."""
    btns = (cat_end.get("bubble") or {}).get("buttons") or {}
    btn = btns.get("do") or btns.get("next")
    tops = [r.get("button_top") for r in per if r.get("button_top") is not None]
    if not btn or not tops:
        return "not tracked (no bubble with a button open at the end)"
    last = next((r.get("button_top") for r in reversed(per) if "button_top" in r), None)
    if last is None or not (last <= btn[1] <= last + 40):
        return f"not tracked (the button's colour was found at row {last}, not by the button at y {btn[1]})"
    return {"frames_seen": len(tops), "top_min": min(tops), "top_max": max(tops), "spread_px": max(tops) - min(tops),
            "moves": sum(1 for a, b in zip(tops, tops[1:]) if a != b)}


CLIP_BUDGET = 300 * 10 ** 6     # pixel-frames a clip may film (the window at 1100x760, 30 fps, 10 s fits)
CLIP_DURING = ("none", "say", "visit", "home", "walk", "pace", "click_cat", "bubble_go", "bubble_next", "bubble_close")


def t_clip(args) -> list:
    seconds = _arg(args, "seconds", float, 4.0, lo=0.5, hi=10)
    fps = _arg(args, "fps", int, 15, lo=2, hi=30)
    area = _arg(args, "area", str, "sidebar", ("sidebar", "window"))
    during = _arg(args, "during", str, "none", CLIP_DURING)
    value = _arg(args, "value", float, None, lo=0, hi=5000)
    delay = _arg(args, "delay", float, 0.5, lo=0, hi=5)
    sheet_frames = _arg(args, "sheet_frames", int, 24, lo=1, hi=60)
    poll_cat = _arg(args, "poll_cat", bool, False)
    if during != "none" and delay >= seconds:
        raise BadArg(f"delay: less than seconds ({seconds:g}), so the action is filmed")
    guard(display=True)
    w, h = screen_size()
    sb = parse_sidebar(read_state("sidebar.txt"))
    c = sb.get("cells")
    cw = min(w, (c["left"] + c["cw"] * c["cols"]) if c else 330) if area == "sidebar" else w
    cw -= cw % 2
    if cw * h * fps * seconds > CLIP_BUDGET:
        raise BadArg(f"too much to film: {cw}x{h} at {fps} fps for {seconds:g} s is over {CLIP_BUDGET // 10 ** 6}M "
                     "pixel-frames; film the sidebar, or fewer seconds or frames")
    # where a click in the action goes: resolved before filming (cat.txt may change meanwhile)
    act = None
    if during == "click_cat":
        wait_still()
        pt = _cat_click_point()
        act = lambda: xclick(*pt)                                  # noqa: E731
    elif during.startswith("bubble_"):
        btn = (cat_info()["bubble"].get("buttons") or {}).get(BUBBLE_BUTTONS[during[7:]])
        if not btn:
            raise Refused(f"no {during[7:]} button in an open bubble now")
        act = lambda: xclick(*btn)                                 # noqa: E731
    elif during in ("say", "visit", "home"):
        act = lambda: cat_ctl(during)                              # noqa: E731
    elif during == "walk":
        if value is None:
            raise BadArg("walk: value (px) is required")
        act = lambda: cat_ctl("walk", "%g" % value)                # noqa: E731
    elif during == "pace":
        act = lambda: cat_ctl("pace", str(int(min(10, max(1, value or 1)))))   # noqa: E731
    clips = os.path.join(out_dir(), "clips")
    os.makedirs(clips, exist_ok=True)
    stem = os.path.join(clips, f"clip-{int(time.time() * 1000)}")
    video = stem + ".mkv"
    rec = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-y", "-f", "x11grab", "-framerate", str(fps),
                            "-video_size", f"{cw}x{h}", "-i", f"{DISP}+0,0", "-t", "%g" % seconds,
                            "-c:v", "ffv1", video], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                           stdin=subprocess.DEVNULL, env=child_env())
    t0 = time.monotonic()
    samples, ctl_samples, stop = [], [], threading.Event()

    def sample():
        last = None
        n = 0
        while not stop.is_set():
            txt = read_state("cat.txt")
            if txt != last:
                last = txt
                p = parse_cat(txt)
                samples.append({"t": round(time.monotonic() - t0, 2), "spot": p.get("spot"), "frame": p.get("frame"),
                                "cat": [p["cat"]["x"], p["cat"]["y"], p["cat"]["w"]] if "cat" in p else None,
                                "bubble": "open" if p["bubble"]["open"] else "closed",
                                "box": p["bubble"].get("box"), "said": p["bubble"].get("said")})
            if poll_cat and n % 5 == 0:
                try:
                    s = cat_ctl_state()
                    ctl_samples.append({"t": round(time.monotonic() - t0, 2), "x": s.get("x"), "y": s.get("y"),
                                        "spot": s.get("spot"), "path": s.get("path")})
                except Exception:
                    pass
            n += 1
            stop.wait(0.04)
    th = threading.Thread(target=sample, daemon=True)
    th.start()
    acted = None
    try:
        if act:
            time.sleep(delay)
            if rec.poll() is not None:
                raise RuntimeError(f"the recording ended before the action (ffmpeg exit {rec.returncode})")
            acted = round(time.monotonic() - t0, 2)
            act()
        rec.wait(timeout=seconds + 20)
    finally:
        if rec.poll() is None:
            rec.kill()
        time.sleep(0.2)
        stop.set()
        th.join(2)
    if rec.returncode != 0:
        return [_text(f"recording failed: {rec.stderr.read().decode(errors='replace')[:300]}")]
    cat_end = cat_info()
    # the frames, streamed twice (never all in memory): first the samples that tell the sidebar's own
    # grey from the cat's and the last frame (the button's colour), then each frame in turn
    size = cw * h * 3
    want = set(_pick(int(round(seconds * fps))))
    picks, last, nf = [], None, 0          # (samples: cat.txt's, from the sampler above)
    for i, f in enumerate(decode_frames(video, size)):
        if i in want:
            picks.append(f)
        last, nf = f, i + 1
    if last is not None and nf - 1 not in want:
        picks.append(last)
    chip = chip_colour(last, cw, h, cat_end) if last is not None else None
    seen_at = [[c[0], c[1], c[0] + c[2], c[1] + c[2]] for c in (x.get("cat") for x in samples) if c]
    if "cat" in cat_end:
        e = cat_end["cat"]
        seen_at.append([e["x"], e["y"], e["x"] + e["w"], e["y"] + e["h"]])
    per = analyse_frames(decode_frames(video, size), cw, h, cat_end, chip, seen_at,
                         static=static_mask(picks, cw, h, seen_at))
    del picks, last
    for row in per:
        row["t"] = round(row["frame"] / fps, 3)
    # contact sheet: up to sheet_frames frames evenly spread, tiled
    step = max(1, -(-nf // sheet_frames))
    picked = list(range(0, nf, step))
    cols = min(len(picked), 8 if area == "sidebar" else 4) or 1
    rows = -(-len(picked) // cols) or 1
    tile_scale = 0.5 if area == "sidebar" else 0.25
    sheet = stem + "-sheet.png"
    r = subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", video, "-vf",
                        f"select='not(mod(n\\,{step}))',scale=iw*{tile_scale}:-2,tile={cols}x{rows}:padding=4:color=white",
                        "-frames:v", "1", "-fps_mode", "passthrough", sheet], capture_output=True, text=True, timeout=60,
                       stdin=subprocess.DEVNULL)
    if r.returncode != 0:      # (an older ffmpeg without -fps_mode)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", video, "-vf",
                        f"select='not(mod(n\\,{step}))',scale=iw*{tile_scale}:-2,tile={cols}x{rows}:padding=4:color=white",
                        "-frames:v", "1", "-vsync", "0", sheet], capture_output=True, text=True, timeout=60,
                       stdin=subprocess.DEVNULL)
    # summary: how the cat moved, and whether the bubble's button kept still
    boxes = [(r_["frame"], r_["cat_box"]) for r_ in per if r_["cat_box"]]
    steps = [abs(b[1] - a[1]) + abs(b[0] - a[0]) for (_, a), (_, b) in zip(boxes, boxes[1:])]
    summary = {"frames": nf, "fps": fps, "seconds": seconds, "area": f"{cw}x{h} at 0,0", "action": during,
               "action_at_s": acted, "cat_seen_in_frames": len(boxes),
               "cat_first_box": boxes[0][1] if boxes else None, "cat_last_box": boxes[-1][1] if boxes else None,
               "cat_biggest_step_px": max(steps) if steps else None,
               "cat_still_frames": sum(1 for s in steps if s == 0),
               "bubble_button": button_summary(per, cat_end),
               "sheet_frames": picked, "video": video, "sheet": sheet,
               "sources": "cat_box/button_top: pixels of each frame (fur #a8b0bf; the button's colour at the end); "
                          "cat_txt: cat.txt as it changed (not written while Nine walks); cat_ctl: live x/y (poll_cat)"}
    lines = [f"{r_['frame']:3d} t={r_['t']:.2f} cat={r_['cat_box']} fur={r_['fur_px']}"
             + (f" button_top={r_.get('button_top')}" if "button_top" in r_ else "") for r_ in per]
    content = []
    if os.path.exists(sheet):
        with open(sheet, "rb") as f:
            content.append({"type": "image", "data": base64.b64encode(f.read()).decode(), "mimeType": "image/png"})
    content += [_json(summary), _text("per frame:\n" + "\n".join(lines)),
                _json({"cat_txt": samples, "cat_ctl": ctl_samples})]
    return content


# ---- the smoke test ---------------------------------------------------------------------------------
def t_smoke_test(args) -> list:
    """start, the cat on its floor, walk, visit, a click's bubble and its ×, the right-click menu
    and Size: small, a tab's tooltip and a key putting it away, no log errors, stop."""
    keep = _arg(args, "keep_running", bool, False)
    theme = _arg(args, "theme", str, "dark", ("dark", "light"))
    report, shots = [], []

    def check(name, ok, detail=""):
        report.append(f"{'ok  ' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))
        return ok

    def shot(name):
        try:
            c = t_screenshot({"area": "sidebar", "name": f"smoke-{name}", "scale": 1})
            shots.append(c[1]["text"].split(" ")[0])
            return c[0]
        except Exception as e:
            report.append(f"      (screenshot {name} failed: {e})")
            return None
    image = None
    try:
        t_start({"theme": theme, "scene": "status", "calm": True})
        check("the test kitty started (ours, on :97)", kitty_status()["kind"] == "ours" and xvfb_status()["ok"])
        c = wait_for(lambda: (lambda i: i if i.get("spot") == "floor" and i.get("click") else None)(cat_info()), 10) or cat_info()
        check("Nine sits on the sidebar's floor", c.get("mode") == "floor" and c.get("spot") == "floor",
              f"mode {c.get('mode')}, spot {c.get('spot')}")
        x0 = (c.get("cat") or {}).get("x")
        cat_ctl("walk", "200")
        c = wait_for(lambda: (lambda i: i if (i.get("cat") or {}).get("x") not in (None, x0) else None)(cat_info()), 10) or cat_info()
        check("it walks", (c.get("cat") or {}).get("x") not in (None, x0), f"x {x0} → {(c.get('cat') or {}).get('x')}")
        said = cat_ctl("visit")
        c = wait_for(lambda: (lambda i: i if i.get("spot") == "visit" else None)(cat_info()), 10) or cat_info()
        check("visit: it goes to the waiting tab", said == "visiting" and c.get("spot") == "visit", f"{said}, spot {c.get('spot')}")
        cat_ctl("home")
        wait_for(lambda: cat_info().get("spot") == "floor", 10)
        t_cat_click({"button": "left"})
        c = cat_info()
        b = c["bubble"]
        check("a click on Nine opens its bubble about the waiting tab", b["open"] and b.get("kind") == "waiting"
              and b.get("drawn") == "picture" and b.get("said") == "all", f"{b}")
        image = shot("bubble") or image
        t_bubble_button({"button": "close"})
        check("× closes the bubble", not cat_info()["bubble"]["open"])
        cat_ctl("home")
        wait_still()
        t_cat_click({"button": "right"})
        m = parse_menu(read_state("menu.txt"))
        check("a right-click on Nine opens its menu above it", m["open"] and m.get("where") == "above"
              and "size small" in (m.get("options") or {}), f"{m.get('where')}, options {list((m.get('options') or {}))}")
        shot("menu")
        px0 = (cat_info().get("cat") or {}).get("w")
        t_cat_menu_pick({"option": "size small"})
        px1 = wait_for(lambda: (lambda w: w if w and px0 and w < px0 else None)((cat_info().get("cat") or {}).get("w")), 6) \
            or (cat_info().get("cat") or {}).get("w")
        check("Size: small writes cat-size and makes Nine smaller", settings_now()["size"] == "small"
              and not parse_menu(read_state("menu.txt"))["open"] and px1 and px0 and px1 < px0, f"{px0} → {px1} px")
        t_tab_right_click({"tab": 7})
        t = parse_tip(read_state("tip.txt"))
        check("a right-click on tab 7 explains its marks", t["open"] and t["tab"] == 7
              and any("needs you" in ln for ln in t.get("text", [])), f"{t.get('text', [])[:2]}")
        shot("tooltip")
        xkey("shift")
        gone = wait_for(lambda: (lambda p: p if not p["open"] else None)(parse_tip(read_state("tip.txt"))), 4)
        check("a key puts the tooltip away", bool(gone))
        t_settings({"size": "large"})
        bad = [ln for ln in log_since_mark() if LOG_BAD.search(ln)]
        check("no errors in the test kitty's log", not bad, "; ".join(bad[:3]))
    except Exception as e:
        check("smoke test ran to the end", False, f"{type(e).__name__}: {e}")
    finally:
        if not keep:
            try:
                said = t_stop({})[0]["text"]
                check("the test kitty was stopped afterwards", True, said)
            except Exception as e:
                check("the test kitty was stopped afterwards", False, f"{type(e).__name__}: {e}")
    fails = sum(1 for ln in report if ln.startswith("FAIL"))
    head = f"smoke test: {'PASS' if not fails else f'{fails} FAILED'}"
    content = [_text(head + "\n" + "\n".join(report) + ("\nscreenshots:\n" + "\n".join(shots) if shots else ""))]
    if image:
        content.append(image)
    return content


# ---- the protocol ----------------------------------------------------------------------------------
def _schema(props: dict, required=()) -> dict:
    s = {"type": "object", "properties": props, "additionalProperties": False}
    if required:
        s["required"] = list(required)
    return s


_I = {"type": "integer"}
_B = {"type": "boolean"}
TOOLS = [
    {"name": "status", "description": "Is the hidden test kitty running, and is it this server's? Display, busy users "
     "(check.sh/record.sh), screen size, theme, sound stubs, and the cat and sidebar state.", "inputSchema": _schema({})},
    {"name": "start", "description": "Start the hidden test kitty (Xvfb :97, its own config, stubbed sounds). scene "
     "status: one tab per status (tab 7 waits for you); empty: one tab. calm (default): the cat doesn't talk, wander or nap "
     "unless asked, as in check.sh.", "inputSchema": _schema({
         "theme": {"type": "string", "enum": ["dark", "light"]}, "size": {"type": "string", "description": "WxH, default 1100x760"},
         "font_size": {"type": "number"}, "scene": {"type": "string", "enum": ["status", "empty"]}, "calm": _B,
         "dice_seed": {**_I, "description": "seeded idle moves (NL_TEST_CAT_DICE)"},
         "replace": {**_B, "description": "stop a leftover test kitty nobody is using"}})},
    {"name": "stop", "description": "Stop the test kitty (only this server's; never while check.sh/record.sh run).",
     "inputSchema": _schema({})},
    {"name": "tabs", "description": "The test kitty's tabs: number, title, active, folder, agent mark and sidebar row "
     "(from kitty @ ls and sidebar.txt).", "inputSchema": _schema({})},
    {"name": "tab_new", "description": "Open a tab with a fake agent (a stub that looks like Claude or omp to the sidebar) "
     "in a made-up folder, optionally in a state: working, waiting, done, error, or output (a line of new output).",
     "inputSchema": _schema({"folder": {"type": "string", "description": "under the test kitty's code/ folder, e.g. webapp, api"},
                             "title": {"type": "string"}, "agent": {"type": "string", "enum": ["claude", "omp", "none"]},
                             "state": {"type": "string", "enum": ["idle", "working", "waiting", "done", "error", "output"]},
                             "focus": _B})},
    {"name": "tab_state", "description": "Set a tab's agent state the way Claude Code reports it (OSC 7501 written to its "
     "terminal): working, waiting, done, error, or output.", "inputSchema": _schema({
         "tab": _I, "state": {"type": "string", "enum": ["working", "waiting", "done", "error", "output"]}}, ("tab", "state"))},
    {"name": "tab_focus", "description": "Go to tab N (1-based).", "inputSchema": _schema({"tab": _I}, ("tab",))},
    {"name": "tab_close", "description": "Close tab N (never the last one).", "inputSchema": _schema({"tab": _I}, ("tab",))},
    {"name": "cat", "description": "Drive Nine through tests/cat_ctl.py: walk VALUE (px from the sidebar's left), visit "
     "(the waiting tab), home, freeze/thaw (no idle moves), day (no nap), say (speak up now), pace VALUE (to and fro), "
     "curious VALUE (eyes follow the pointer for VALUE s), state, timing. Returns its state, parsed.",
     "inputSchema": _schema({"command": {"type": "string", "enum": list(CAT_COMMANDS)}, "value": {"type": "number"}}, ("command",))},
    {"name": "cat_state", "description": "Nine's state: cat_ctl's live fields (mode, spot, x, y, path, frame, size, bubble, "
     "eyes) and cat.txt (where it is on screen, its click point, the bubble's text kind, box and buttons).",
     "inputSchema": _schema({})},
    {"name": "cat_click", "description": "Click Nine where it really is (after it stops walking). left: its bubble "
     "(waits for the words); right: its menu (returns the options and where to click them).",
     "inputSchema": _schema({"button": {"type": "string", "enum": ["left", "right"]}, "wait_words": _B})},
    {"name": "cat_menu_pick", "description": "Pick an option in Nine's right-click menu by name (opens it first if needed): "
     "say, talk on, talk events, talk off, sounds on/off, eyes on/off, size small/medium/large, gender she/he, hide, "
     "settings; a setting's name alone (size) takes its next value.",
     "inputSchema": _schema({"option": {"type": "string"}}, ("option",))},
    {"name": "bubble_button", "description": "Click a button in Nine's open bubble: go (Go there), next (Next …), close (×).",
     "inputSchema": _schema({"button": {"type": "string", "enum": ["go", "next", "close"]}, "wait_words": _B}, ("button",))},
    {"name": "cat_drag", "description": "Carry Nine: press on it, move to X,Y in small steps, release (it perches there, "
     "or lands on the floor).", "inputSchema": _schema({"x": _I, "y": _I}, ("x", "y"))},
    {"name": "hover", "description": "Move the hidden pointer to X,Y over the terminals (curious: make Nine look now) and "
     "report where its eyes look.", "inputSchema": _schema({"x": _I, "y": _I, "curious": _B}, ("x", "y"))},
    {"name": "tab_right_click", "description": "Right-click tab N in the sidebar: the tooltip explaining its marks, and where its colour dots are (tip.txt).",
     "inputSchema": _schema({"tab": _I}, ("tab",))},
    {"name": "click", "description": "Click at X,Y on the hidden screen (left, middle or right).",
     "inputSchema": _schema({"x": _I, "y": _I, "button": {"type": "string", "enum": ["left", "middle", "right"]}}, ("x", "y"))},
    {"name": "keys", "description": "Press keys on the hidden display (X keysym names, combos with +): e.g. [\"Escape\"], "
     "[\"Up\", \"Return\"], [\"ctrl+alt+u\"]. Returns the menu, tooltip and bubble state after.",
     "inputSchema": _schema({"keys": {"type": "array", "items": {"type": "string"}}}, ("keys",))},
    {"name": "type_text", "description": "Type letters, digits and spaces into the terminal or the sidebar's search field "
     "(clicked first), then optionally Enter or Escape.", "inputSchema": _schema({
         "text": {"type": "string"}, "into": {"type": "string", "enum": ["terminal", "search"]},
         "then": {"type": "string", "enum": ["none", "enter", "escape"]}}, ("text",))},
    {"name": "settings", "description": "Read, and optionally set, the settings Nine reads (in the test kitty's own config "
     "folder): size large/medium/small, gender she/he, talk on/events/off, sounds on/off, eyes on/off, cat on/off.",
     "inputSchema": _schema({k: {"type": "string"} for k in ("size", "gender", "talk", "sounds", "eyes", "cat")})},
    {"name": "screenshot", "description": "A PNG of the hidden test kitty: the sidebar (2x), the whole window, the cat and "
     "its bubble, or a rectangle; optionally scaled.", "inputSchema": _schema({
         "area": {"type": "string", "enum": ["sidebar", "window", "cat", "rect"]}, "scale": {"type": "number"},
         "x": _I, "y": _I, "width": _I, "height": _I, "name": {"type": "string"}})},
    {"name": "observe", "description": "Every state file at once, parsed: cat.txt (cat and bubble), menu.txt, tip.txt, "
     "sidebar.txt, and the cat's settings.", "inputSchema": _schema({})},
    {"name": "log", "description": "Errors in the test kitty's log since the mark (set at start, or with mark: true).",
     "inputSchema": _schema({"mark": _B})},
    {"name": "sounds", "description": "The sounds the stubs logged instead of playing (meows, needs-you…).",
     "inputSchema": _schema({"clear": _B})},
    {"name": "clip", "description": "Film the hidden screen for a few seconds (ffmpeg x11grab), optionally doing something "
     "after `delay` s (say, visit, home, walk VALUE, pace VALUE, click_cat, bubble_go/next/close). Returns a contact sheet, "
     "Nine's box in every frame (from pixels), the bubble button's top row per frame when a bubble is open at the end "
     "(spread 0-1 px: it doesn't bob), and cat.txt as it changed.", "inputSchema": _schema({
         "seconds": {"type": "number"}, "fps": _I, "area": {"type": "string", "enum": ["sidebar", "window"]},
         "during": {"type": "string", "enum": list(CLIP_DURING)}, "value": {"type": "number"}, "delay": {"type": "number"},
         "sheet_frames": _I, "poll_cat": {**_B, "description": "also sample cat_ctl's live x/y (5 a second)"}})},
    {"name": "smoke_test", "description": "One call: start, floor, walk, visit, bubble and ×, menu and Size: small, a tab's "
     "tooltip and a key, the log, stop. Returns a pass/fail report and a screenshot.",
     "inputSchema": _schema({"theme": {"type": "string", "enum": ["dark", "light"]}, "keep_running": _B})},
]
HANDLERS = {"status": t_status, "start": t_start, "stop": t_stop, "tabs": t_tabs, "tab_new": t_tab_new,
            "tab_state": t_tab_state, "tab_focus": t_tab_focus, "tab_close": t_tab_close, "cat": t_cat,
            "cat_state": t_cat_state, "cat_click": t_cat_click, "cat_menu_pick": t_cat_menu_pick,
            "bubble_button": t_bubble_button, "cat_drag": t_cat_drag, "hover": t_hover,
            "tab_right_click": t_tab_right_click, "click": t_click, "keys": t_keys, "type_text": t_type_text,
            "settings": t_settings, "screenshot": t_screenshot, "observe": t_observe, "log": t_log,
            "sounds": t_sounds, "clip": t_clip, "smoke_test": t_smoke_test}


def call(name: str, args: dict) -> dict:
    """A tools/call: its result ({"content": …, "isError"?})."""
    if name not in HANDLERS:
        return {"content": [_text(f"unknown tool: {name}")], "isError": True}
    if not isinstance(args, dict):
        return {"content": [_text("arguments: an object")], "isError": True}
    known = set(next(t for t in TOOLS if t["name"] == name)["inputSchema"]["properties"])
    extra = sorted(set(args) - known)
    if extra:
        return {"content": [_text(f"unknown argument(s): {', '.join(extra)}")], "isError": True}
    try:
        return {"content": HANDLERS[name](args)}
    except Refused as e:
        return {"content": [_text(f"refused: {e}")], "isError": True}
    except BadArg as e:
        return {"content": [_text(f"bad argument: {e}")], "isError": True}
    except Exception as e:      # report, don't die
        return {"content": [_text(f"error: {type(e).__name__}: {e}")], "isError": True}


def handle(msg: dict):
    """One JSON-RPC message: the response to write, or None (a notification)."""
    mid, method = msg.get("id"), msg.get("method")
    if mid is None:
        return None
    params = msg.get("params", {})
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "invalid params: an object"}}
    if method == "initialize":
        want = params.get("protocolVersion")
        result = {"protocolVersion": want if want in PROTOCOLS else PROTOCOLS[0],
                  "capabilities": {"tools": {}}, "serverInfo": {"name": "ninelives-cat", "version": "0.1"}}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        args = params.get("arguments", {})
        if args is None:
            args = {}
        if not isinstance(params.get("name", ""), str) or not isinstance(args, dict):
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "invalid params: name and arguments"}}
        result = call(params.get("name", ""), args)
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main() -> None:
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if not isinstance(msg, dict):
            continue
        try:
            out = handle(msg)
        except Exception as e:      # report, don't die
            out = None if msg.get("id") is None else {
                "jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32603, "message": f"internal error: {e}"}}
        if out is not None:
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()


def _stop_ours() -> None:
    """At exit: stop the test kitty this session started, while it holds the lease (if it's still
    ours and nobody else uses it)."""
    if _started["by_us"] and _lease["fd"] is not None:
        try:
            if kitty_status()["kind"] == "ours" and not busy_users():
                test_kitty_sh("stop", timeout=30)
        except Exception:
            pass


if __name__ == "__main__":
    for sig in (signal.SIGTERM, signal.SIGHUP):          # (exit through the finally: the kitty is stopped)
        signal.signal(sig, lambda *_: sys.exit(0))
    try:
        main()
    finally:
        _stop_ours()
