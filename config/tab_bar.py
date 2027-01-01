# tab_bar.py — draws each sidebar tab (number, live status icon, name, folder) and plays the tab
# sounds. Used by {custom} in tab_title_template in kitty.conf. Part of NineLives
# (config/ in the NineLives repository); install with scripts/install.sh.
#
# Each tab:   " 12 ◐ name"         number right-aligned, a 2-cell status slot, the name (cut with …)
#             "    ✳ folder   12m"  the agent mark, the last two folders, muted, not bold; at the
#                                  right, how long the tab has been working / waiting / finished
# Status icons are coloured on inactive tabs (palette colours, so both themes work): working blue,
# finished green, sparkle gold, waiting-for-you amber, error red. They are the tab's one strong
# signal: the number, the agent mark and the "new output" dot are quieter shades of the tab's own
# colour (just above 4.5:1 / 3:1), and the branch is in the folder's colour. On the active tab
# everything stays the tab's own colour.
#
# Each tab shows ONE marker in front of its name:
#   ◐◓◑◒  spinning   working (Claude's status to kitty, or omp/opencode's title spinner, or a
#                    progress report; a percentage is shown too, e.g. "◐ 42%"), and in plain
#                    terminal tabs while a command runs (not at the prompt; full-screen apps like
#                    vim/htop/less and idle AI tools are ignored)
#   ✦✧✶ → ✓          just finished: a short sparkle, then ✓ until you look at the tab
#   ⚠ (pulses ~6 s)  waiting for you (permission prompt / question); on inactive tabs it is a
#                    filled amber chip, the strongest mark in the sidebar, and it stays filled.
#                    (No desktop "attention" request: on COSMIC that pulls kitty to the front.)
#   ✗                error            ‖ paused            • new output in a background tab
# Sounds: NineLives' own (<kitty config folder>/sounds, built by scripts/make-sounds.py), each with its own
# pitch shape: finished = two notes up, needs you = a rising "mrrp?" (the loudest), error = two low
# notes down, badge = a glockenspiel run, new rank = a run up to a chord, a dragged tab landing = a
# tiny tick. A plain command that ran 15 s+ also chimes when it ends. Sounds that arrive together
# play once (the most important one). They are quiet on purpose, and a tab you are looking at
# doesn't chime when it finishes or fails (you can see it). Volume: kitty-sounds volume 10-100. Mute/unmute: Ctrl+Alt+M (creates/removes
# <kitty config folder>/sounds-off). The desktop's standard sounds instead: kitty-sounds classic.
# The config folder is the one this kitty uses: KITTY_CONFIG_DIRECTORY, or ~/.config/kitty.
#
# kitty only redraws the tab bar when something changes and templates have no clock, so a timer
# (8 times a second) watches the tabs' states and redraws only when a frame actually changes.
# Animations count timer ticks, not the clock, so every frame is shown once, in order.
import fcntl
import os
import random
import re
import subprocess
import sys
import time

from kitty.boss import get_boss
from kitty.fast_data_types import add_timer, remove_timer, wcswidth

TICK = 0.125                # seconds per animation frame
FRAMES = "◐◓◑◒"             # working: one quarter turn every 2 ticks (4 a second)
# Just finished: a small burst that twinkles and lands on ✓ (15 frames, about 2 s)
SPARKLE = ("· ", "✧ ", "✦ ", "✶ ", "✦ ", "✧ ", "✦ ", "✶ ", "✦ ", "✧ ", "✦ ", "✶ ", "✦ ", "✧ ", "· ")
TWINKLE = ("✦", "✦", "✧", "✧", "✶", "✶", "✧", "✧")   # the badge line's sparkle, looping
PULSE_SECONDS = 6.0         # needs you: the block blinks (2 a second) this long, then stays filled
WORKING_ICON = ""  # what kitty's own program_status shows for state=working
# kitty's own icons are Nerd Font glyphs this font can't draw (they showed as a thin bar) -> plain
ICONS = {"": "✓ ", "": "⚠ ", "": "✗ ", "": "‖ "}
SPINNER_RE = re.compile("[⠁-⣿◐-◓]")  # braille spinners (omp, opencode, …) and ◐◓◑◒
ICON_KIND = {"✓ ": "done", "⚠ ": "blocked", "✗ ": "error", "‖ ": "paused"}
# Palette colours (theme-aware): blue, green, gold, amber, red. Contrast on the inactive tab is at
# least 5.6:1 on the dark theme and 3.9:1 on the light one (icons need 3:1).
STATUS_COLOUR = {"working": 4, "done": 2, "sparkle": 3, "blocked": 3, "error": 1}
NAME_COLOUR = 15            # bright text on the dark theme, near-black on the light one
INDENT = 6                  # " 12 " + 2-cell status slot: where names and folders start
HOME = os.path.expanduser("~")
USER_AT = os.environ.get("USER", "") + "@"
TOOL_SPINNER_RE = re.compile(r"^\s*π?\s*[⠁-⣿◐◓◑◒]\s*")
# Claude Code starts its title with ✳ (idle) or a spinner; the status slot already says that.
IDLE_MARK_RE = re.compile(r"^\s*[✳✻✽✢✶]\s+")
def _config_dir() -> str:
    """The folder this kitty reads its config from (KITTY_CONFIG_DIRECTORY or ~/.config/kitty).
    Sounds and the on/off switch files live there, so a second kitty with its own config folder
    (scripts/dev-kitty.sh) never touches the main one's."""
    try:
        from kitty.constants import config_dir
        if config_dir:
            return config_dir
    except Exception:
        pass
    return os.environ.get("KITTY_CONFIG_DIRECTORY") or os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "kitty")


CONFIG_DIR = _config_dir()
SOUND_DIR = os.path.join(CONFIG_DIR, "sounds")
CLASSIC_DIR = "/usr/share/sounds/freedesktop/stereo"
# macOS (new, not yet tried on a real Mac): no /proc, paplay, gdbus or freedesktop sounds. Read at
# call time, so the tests can try both. The Linux code paths are the same as before macOS support.
IS_MACOS = sys.platform == "darwin"
MAC_SOUNDS = "/System/Library/Sounds"
# "kitty-sounds classic" on a Mac: macOS's own alert sounds stand in for the freedesktop ones
MAC_CLASSIC = {"complete.oga": "Glass.aiff", "window-question.oga": "Ping.aiff", "dialog-error.oga": "Basso.aiff"}
# event: (NineLives file, desktop file for "kitty-sounds classic" or if ours is missing, volume
# out of 65536). The loudness is in the files themselves; needs-you is the loudest of them.
SOUNDS = {
    "done": ("done.oga", "complete.oga", 40000),
    "done-2": ("done-2.oga", "complete.oga", 40000),   # the done streak: each one a step higher
    "done-3": ("done-3.oga", "complete.oga", 40000),
    "blocked": ("needs-you.oga", "window-question.oga", 40000),
    "remind": ("needs-you.oga", "window-question.oga", 28000),   # still waiting: softer
    "error": ("error.oga", "dialog-error.oga", 40000),
    "badge": ("badge.oga", "complete.oga", 40000),
    "rank": ("rank.oga", "complete.oga", 40000),
    "drop": ("drop.oga", "", 40000),
    # the cat's voice (kitty-cat sounds off silences just these; the desktop's set has no cat)
    "meow": ("meow.oga", "", 40000),
    "mrrp": ("mrrp.oga", "", 40000),
    "purr": ("purr.oga", "", 40000),
}
# Sounds within COALESCE seconds of each other play once: the most important one wins.
PRIORITY = {"meow": 0, "mrrp": 0, "purr": 0, "drop": 0, "done": 1, "done-2": 1, "done-3": 1, "remind": 2, "error": 3, "blocked": 4, "badge": 5, "rank": 6}
COALESCE = 1.2
MUTE_FILE = os.path.join(CONFIG_DIR, "sounds-off")
CLASSIC_FILE = os.path.join(CONFIG_DIR, "sounds-classic")
VOLUME_FILE = os.path.join(CONFIG_DIR, "sounds-volume")   # a percentage, written by kitty-sounds

_last_working = 0.0
_prev_state: dict = {}      # window id -> last seen state
_frame = 0                  # timer ticks so far: every animation counts these
_sparkle_start: dict = {}   # tab id -> frame its "just finished" burst started
_working_tabs: set = set()  # tabs the timer last saw working (to catch "done" on the very next draw)
_wave_start = -99           # frame a badge's gold wave started down the tab numbers
WAVE_FRAMES = 40
REMIND_AFTER = 180.0        # a tab still waiting this long, and not looked at: one soft reminder
_reminded: set = set()      # tab ids reminded (or looked at) since they started waiting
# The cat at the end of "+ New tab" sums up the whole window (kitty-cat off hides it).
CAT_OFF = os.path.join(CONFIG_DIR, "cat-off")
SLEEP_AFTER = 180.0         # nothing working or waiting this long: the cat dozes off
_cat = {"blocked": 0, "fresh_block": False, "working": False, "done_at": -99.0, "error_at": -99.0, "waits": 0,
        "quiet_since": time.monotonic(), "drawn": None,
        "moves": {}, "roll": 0, "seen": None}   # its moves: name -> start frame (see CAT_MOVES)
_cat_rng = random.Random()  # the cat's dice (tests seed or replace it)
_blocked_since: dict = {}   # tab id -> time
_running: dict = {}         # tab id -> start time of the command running in a plain terminal tab
_since: dict = {}           # tab id -> [state, time first drawn in that state, minutes last drawn]
TIMED = {"working": "working", "blocked": "blocked", "done": "done", "sparkle": "done", "error": "error"}
AGENTS = {"claude", "omp", "opencode", "codex", "aider", "gemini", "node", "bun"}  # idle != busy
LONG_JOB = 15.0


def _plain_command_running(w) -> bool:
    """True while a plain terminal tab runs a command (the shell isn't in the foreground)."""
    try:
        pg = os.tcgetpgrp(w.child.child_fd)
    except Exception:
        return False
    if not pg or pg == w.child.pid or not w.screen.is_main_linebuf():
        return False
    if IS_MACOS:                    # this runs 8 times a second: one process's argv, never a scan
        try:
            name = os.path.basename((_mac_argv(pg) or [""])[0])
        except Exception:
            return False
        return name not in AGENTS and name not in ("bash", "sh", "zsh", "fish")
    try:
        with open(f"/proc/{pg}/cmdline", "rb") as f:
            name = os.path.basename(f.read().split(b"\0", 1)[0].decode(errors="ignore"))
    except OSError:
        return False
    return name not in AGENTS and name not in ("bash", "sh", "zsh", "fish")


# Which agent runs in a tab, as a small mark under its status icon (like Warp's per-tab app icons).
AGENT_MARK = {"claude": "✳", "omp": "π", "opencode": "oc", "codex": "cx", "gemini": "gm", "aider": "ai",
              "devin": "dv", "cursor-agent": "cu", "goose": "go", "amp": "am"}
AGENT_TTL = 3.0
# A window's agent can still be starting when the sidebar first draws it (a restart reopens every
# tab at once: kitten, then bash -lc, then the agent). An empty answer then would stand until the
# next redraw, which on an idle sidebar came seconds later, so for a new window the timer looks
# again (_recheck_mark) and redraws only if a mark turned up.
AGENT_RECHECK = 0.5         # seconds between looks while a new window has no mark
AGENT_YOUNG = 10.0          # how long a window counts as new
_agents: dict = {}           # tab id -> (checked at, mark)
_born: dict = {}             # window id -> when the timer first saw it


def _mac_argv(pid) -> list:
    """macOS: a process's argv from kitty's own helper (libproc), as `kitty @ ls` gets it there."""
    from kitty.child import cmdline_of_pid
    return cmdline_of_pid(pid)


GROUPS_TTL = 1.0
_groups = {"at": -99.0, "map": {}}


def _mac_groups() -> dict:
    """macOS: process group -> its pids, from kitty's own process_group_map. That looks at every
    process, so one map serves every tab for GROUPS_TTL seconds (agent marks are kept 3 s anyway)."""
    now = time.monotonic()
    if now - _groups["at"] >= GROUPS_TTL:
        try:
            from kitty.child import process_group_map
            _groups["map"] = dict(process_group_map())
        except Exception:
            _groups["map"] = {}
        _groups["at"] = now
    return _groups["map"]


def _proc_argv(pid) -> list:
    if IS_MACOS:
        return _mac_argv(pid)
    with open(f"/proc/{pid}/cmdline", "rb") as f:
        return [a.decode(errors="ignore") for a in f.read().split(b"\0") if a]


_HAS_CHILDREN = None         # does this kernel have /proc/<pid>/task/<tid>/children (CONFIG_PROC_CHILDREN)?
_kids = {"at": -99.0, "map": {}}


def _proc_kids_map() -> dict:
    """{ppid: [pid, …]} from one scan of /proc, kept for a second: for kernels built without
    CONFIG_PROC_CHILDREN (CachyOS, for one), where the children files don't exist."""
    now = time.monotonic()
    if now - _kids["at"] < 1.0:
        return _kids["map"]
    m = {}
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open(f"/proc/{d}/stat", "rb") as f:    # "pid (comm) state ppid …"
                ppid = int(f.read().rsplit(b")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        m.setdefault(ppid, []).append(int(d))
    _kids.update(at=now, map=m)
    return m


def _proc_children(pid) -> list:
    """pid's child processes. Each thread keeps its own list (kitten is a Go program: it starts
    the command from whichever thread runs), so all of them are read. A kernel without those
    lists gets them from a scan of /proc instead (_proc_kids_map)."""
    global _HAS_CHILDREN
    if _HAS_CHILDREN is None:
        _HAS_CHILDREN = os.path.exists(f"/proc/self/task/{os.getpid()}/children")
    if not _HAS_CHILDREN:
        os.stat(f"/proc/{pid}")                       # (gone: OSError, as the lists would give)
        return sorted(_proc_kids_map().get(pid, []))
    out = []
    for t in os.listdir(f"/proc/{pid}/task"):
        try:
            with open(f"/proc/{pid}/task/{t}/children") as f:
                out += [int(c) for c in f.read().split()]
        except (OSError, ValueError):
            pass
    return out


def _proc_pgrp(pid) -> int:
    with open(f"/proc/{pid}/stat", "rb") as f:          # "pid (comm) state ppid pgrp …"; comm may hold ")"
        return int(f.read().rsplit(b")", 1)[1].split()[2])


def _program(argv) -> str:
    """The program an argv runs (node/bun: the script it runs, e.g. claude)."""
    if not argv:
        return ""
    name = os.path.basename(argv[0])
    if name in ("node", "bun"):
        # the script is the first argument that names an agent (an option's value, e.g. --require
        # hook.js, can come before it); else the first non-option argument
        for a in argv[1:]:
            base = os.path.basename(a)
            if "claude-code" in a or base in AGENT_MARK:
                return "claude" if "claude-code" in a else base
        script = next((a for a in argv[1:] if not a.startswith("-")), "")
        name = os.path.basename(script)
    return name


# A foreground group led by one of these can have the agent below it, in the same group: a tab
# kitty-relaunch reopened (launch --hold: kitten run-shell, then bash -lc 'claude --resume …'), any
# `bash -c 'claude …'`, or a command kitty's own session restore runs as the shell starts. (A shell
# at its prompt gives each command a group of its own, led by the command.)
LOOK_BELOW = {"bash", "sh", "zsh", "fish", "dash", "kitten"}
LOOK_LIMIT = 24             # processes looked at below the leader, at most


def _agent_in_group(pg) -> str:
    """macOS (no /proc): the first agent among the other processes in the leader's group, oldest
    (lowest pid) first. On Linux _agent_below walks the leader's children instead."""
    for pid in sorted(p for p in _mac_groups().get(pg, ()) if p != pg)[:LOOK_LIMIT]:
        try:
            name = _program(_mac_argv(pid))
        except Exception:
            continue                            # exited meanwhile
        if name in AGENT_MARK:
            return name
    return ""


def _agent_below(pg) -> str:
    """The first agent among the leader's descendants in its process group, or "". A few small
    reads of /proc/<pid>/task/*/children, not a scan of all of /proc (this runs from draw code)."""
    if IS_MACOS:
        return _agent_in_group(pg)
    todo, seen = [pg], 0
    while todo and seen < LOOK_LIMIT:
        try:
            kids = _proc_children(todo.pop(0))
        except OSError:
            continue
        for k in kids:
            seen += 1
            if seen > LOOK_LIMIT:
                break
            try:
                if _proc_pgrp(k) != pg:         # a background job: not what the tab shows
                    continue
                name = _program(_proc_argv(k))
            except (OSError, ValueError, IndexError):
                continue
            if name in AGENT_MARK:
                return name
            todo.append(k)
    return ""


def _foreground_name(w) -> str:
    """The program in the window's foreground (node/bun: the script it runs, e.g. claude). When a
    shell or kitten leads the foreground group, an agent it runs (same group) counts instead."""
    try:
        pg = os.tcgetpgrp(w.child.child_fd)
        name = _program(_proc_argv(pg))
    except Exception:
        return ""
    if name.lstrip("-") in LOOK_BELOW:
        try:
            return _agent_below(pg) or name
        except Exception:
            return name
    return name


def _tab_obj(tab_id):
    """kitty's Tab for an id (draw code gets only a TabAccessor), or None."""
    try:
        for tm in get_boss().all_tab_managers:
            for tab in tm:
                if tab.id == tab_id:
                    return tab
    except Exception:
        pass
    return None


def _window_cwd(w) -> str:
    """The folder a window works in: that of the oldest program in its foreground (the agent, or the
    shell), not the newest. An agent's helpers run in that group too (Claude Code starts a pyright
    language server there, in pyright's own package folder), and kitty's plain get_cwd_of_child takes
    the newest one, so a Claude tab read as ".../pyright/dist/dist" and a tab opened from it started
    there. kitty 0.51's get_cwd_of_child(oldest=True) is what its own launch --cwd=oldest uses."""
    get = getattr(w, "get_cwd_of_child", None)
    if get is None:
        return ""
    try:
        return get(oldest=True) or ""
    except TypeError:                               # (a kitty without the oldest argument)
        return get() or ""


def _base_window(tab):
    """The window a tab's row describes: its active window, or, while an overlay covers it (the
    search box, the F1 sheet), the window underneath. kitty 0.51 keeps an overlay in the same window
    group, on top of the window it covers; the group's main window (Tab.active_window_for_cwd, which
    kitty's own launch --cwd=current and --title current start from) is the one under the overlays."""
    try:
        w = tab.active_window_for_cwd
    except Exception:
        w = None
    if w is None:
        try:
            w = tab.active_window
        except Exception:
            w = None
    return w


def _covered(tab_id):
    """(tab, the window under the overlay) while an overlay covers the tab's window, else None."""
    tab = _tab_obj(tab_id)
    if tab is None:
        return None
    try:
        top = tab.active_window
    except Exception:
        return None
    base = _base_window(tab)
    return (tab, base) if base is not None and top is not None and base is not top else None


def _agent_mark(tab_id, ttl: float = AGENT_TTL) -> str:
    """ "✳" for Claude, "π" for omp, two letters for other agents, "" for anything else."""
    now = time.monotonic()
    hit = _agents.get(tab_id)
    if hit and now - hit[0] < ttl:
        return hit[1]
    mark = ""
    try:
        w = _base_window(_tab_obj(tab_id))
        if w is not None:
            mark = AGENT_MARK.get(_foreground_name(w), "")
    except Exception:
        pass
    if len(_agents) > 500:
        _agents.clear()
    _agents[tab_id] = (now, mark)
    return mark


_last_sound = {"at": -99.0, "priority": -1}
STREAK_SECONDS = 90.0            # a "done" within this long of the last one is a step higher
_streak = {"step": 0, "at": -999.0}


def _note_done(now: float) -> int:
    """A tab really finished (Claude/omp done, or a plain command of LONG_JOB+): count the streak.
    Tabs finishing within STREAK_SECONDS of each other climb: the chime goes a step higher and
    the cat sings more notes."""
    step = _streak["step"] + 1 if now - _streak["at"] < STREAK_SECONDS else 1
    _streak.update(step=step, at=now)
    return step


def _sound_file(kind: str) -> str:
    ours, classic, _vol = SOUNDS[kind]
    if IS_MACOS:
        # the .wav install.sh adds of each sound (older macOS can't play .oga; 15 can); classic:
        # macOS's own sounds
        path = os.path.join(SOUND_DIR, os.path.splitext(ours)[0] + ".wav")
        if os.path.exists(CLASSIC_FILE) or not os.path.isfile(path):
            path = os.path.join(MAC_SOUNDS, MAC_CLASSIC[classic]) if classic in MAC_CLASSIC else ""
        return path if path and os.path.isfile(path) else ""
    path = os.path.join(SOUND_DIR, ours)
    if os.path.exists(CLASSIC_FILE) or not os.path.isfile(path):
        path = os.path.join(CLASSIC_DIR, classic) if classic else ""
    return path if path and os.path.isfile(path) else ""


def _volume_percent() -> int:
    try:
        with open(VOLUME_FILE, encoding="utf-8") as f:
            return max(5, min(100, int(f.read().strip())))
    except (OSError, ValueError):
        return 100


def _watching(tab_id) -> bool:
    """True if this tab is the one on screen in the kitty window you're using."""
    try:
        from kitty.fast_data_types import current_focused_os_window_id
        focused = current_focused_os_window_id()
        for tm in get_boss().all_tab_managers:
            if tm.os_window_id == focused and tm.active_tab is not None:
                return tm.active_tab.id == tab_id
    except Exception:
        pass
    return False


def _play(kind: str, tab_id=None) -> None:
    if kind not in SOUNDS or os.path.exists(MUTE_FILE):
        return
    if kind in ("done", "error") and tab_id is not None and _watching(tab_id):
        return                                     # you can see it happen: no need to chime
    now = time.monotonic()
    if now - _last_sound["at"] < COALESCE and PRIORITY[kind] <= _last_sound["priority"]:
        return                                     # something as important just played
    if kind == "done":
        # tabs finishing one after another climb a step each: done, done-2, done-3, done-3 …
        step = _streak["step"] if now - _streak["at"] < 2 else 1     # (_note_done just counted it)
        if step > 1 and _sound_file(f"done-{min(step, 3)}"):
            kind = f"done-{min(step, 3)}"
    path = _sound_file(kind)
    if not path:
        return
    _last_sound.update(at=now, priority=PRIORITY[kind])
    try:
        vol = SOUNDS[kind][2] * _volume_percent() // 100
        subprocess.Popen(_player(vol, path), stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


def _player(vol: int, path: str) -> list:
    """The command that plays a sound at vol (paplay's scale: 65536 = full)."""
    if IS_MACOS:
        # afplay -v taken as a plain gain (1 = as recorded); PulseAudio cubes paplay's volume, so
        # this is meant to be the same level (not compared by ear on a Mac yet)
        # (8 decimals: at 5 % the gain is about 0.00003, which 4 would round to silence)
        return ["afplay", "-v", f"{(vol / 65536) ** 3:.8f}", path]
    return ["paplay", f"--volume={vol}", path]


def _status(data) -> tuple:
    """(icon, kind, extra) for the tab's status slot; kind picks the icon's colour (STATUS_COLOUR),
    extra is a progress percentage ("42% ") shown in front of the name."""
    global _last_working
    tab = data.get("tab")
    tab_id = data.get("tab_id")
    now = time.monotonic()
    try:
        status = tab.program_status if tab is not None else ""
    except Exception:
        status = ""
    working = status.startswith(WORKING_ICON)
    extra = ""
    if not working:
        # Tools that don't report status to kitty (omp, opencode, …) still show they're busy:
        # a spinner character in their title, or a progress report (OSC 9;4).
        title = data.get("title", "") or ""
        if SPINNER_RE.search(title[:8]):
            working = True
        else:
            try:
                prog = tab.last_focused_progress_percent if tab is not None else ""
            except Exception:
                prog = ""
            if prog.startswith(WORKING_ICON):
                working = True
            elif prog.strip().endswith("%"):
                working, extra = True, prog.strip() + " "
    if not working and not status and tab_id in _running:
        working = True
    if working:
        _last_working = now
        return FRAMES[(_frame // 2) % len(FRAMES)] + " ", "working", extra
    if tab_id in _working_tabs and status and ICONS.get(status[:1]) == "✓ ":
        _start_sparkle(tab_id)       # kitty redrew before the timer saw "done": start the burst now
    spark = _sparkle(tab_id)
    if status:
        icon = ICONS.get(status[:1], "• ")
        if icon == "✓ " and spark:
            return spark, "sparkle", ""
        if icon == "⚠ " and now - _blocked_since.get(tab_id, now - PULSE_SECONDS) < PULSE_SECONDS:
            return icon, ("blocked" if (_frame // 4) % 2 == 0 else "blocked-dim"), ""
        return icon, ICON_KIND.get(icon, ""), ""
    if spark:
        return spark, "sparkle", ""
    # No status: kitty's "new output" dot (set when a background tab printed something).
    return data.get("activity_symbol", "") or "", "", ""


def _start_sparkle(tab_id) -> None:
    start = _sparkle_start.get(tab_id)
    if start is None or not 0 <= _frame - start <= 2:     # already started a moment ago: keep it
        _sparkle_start[tab_id] = _frame


def _sparkle(tab_id) -> str:
    """The tab's "just finished" frame, or "" once it has landed."""
    start = _sparkle_start.get(tab_id)
    if start is None or not 0 <= _frame - start < len(SPARKLE):
        return ""
    return SPARKLE[_frame - start]


def _elapsed(tab_id, kind: str) -> str:
    """ "3m" / "1h05": how long the tab has been in its state. Nothing in the first minute."""
    state = TIMED.get(kind.partition("-")[0])
    if state is None:
        _since.pop(tab_id, None)
        return ""
    now = time.monotonic()
    entry = _since.get(tab_id)
    if entry is None or entry[0] != state:
        # a plain command's real start is known; otherwise count from the first time we drew it
        entry = _since[tab_id] = [state, _running.get(tab_id, now) if state == "working" else now, 0]
    mins = entry[2] = int((now - entry[1]) // 60)
    if mins < 1:
        return ""
    return f"{mins}m" if mins < 60 else f"{mins // 60}h{mins % 60:02d}"


def _cells(s: str) -> int:
    w = wcswidth(s)
    return w if w >= 0 else len(s)


def _fit(s: str, width: int) -> str:
    """Cut the end off to fit `width` cells, marked with …"""
    if _cells(s) <= width:
        return s
    while s and _cells(s) > width - 1:
        s = s[:-1]
    return s.rstrip() + "…"


def _fit_start(s: str, width: int) -> str:
    """Cut the start off to fit `width` cells, marked with … (for folder paths)"""
    if _cells(s) <= width:
        return s
    while s and _cells(s) > width - 1:
        s = s[1:]
    return "…" + s


SHELL_NAMES = {"bash", "sh", "zsh", "fish", "dash", "ksh", "tcsh"}


def _renamed(tab_id) -> bool:
    """True if you gave the tab its own name (Ctrl+Shift+R; kitty keeps it in Tab.name)."""
    try:
        for tm in get_boss().all_tab_managers:
            for tab in tm:
                if tab.id == tab_id:
                    return bool(getattr(tab, "name", ""))
    except Exception:
        pass
    return False


def _tab_name(title: str, wd: str, tab_id=None) -> str:
    # A plain shell's title is its folder ("~/…", "/…", "user@host: …"): show the folder's name.
    # So is a bare shell name: with nothing setting a title kitty names the window after its program,
    # "bash" (a shell without kitty's shell integration, which sets no title). A tab you renamed
    # "bash" yourself keeps that name.
    if title[:1] in ("", "~", "/") or (USER_AT != "@" and title.startswith(USER_AT)) or (
            title.strip().lstrip("-") in SHELL_NAMES and not _renamed(tab_id)):
        return wd.rstrip("/").rsplit("/", 1)[-1] or "/"
    # omp/opencode put their own spinner in front of the title; ours is in the status slot.
    title = TOOL_SPINNER_RE.sub(lambda m: "π " if "π" in m.group() else "", title, count=1)
    return IDLE_MARK_RE.sub("", title, count=1) or title


# A running command's title is its whole command line (kitty's shell integration), which can hold a
# password or a token: the sidebar shows only its program and subcommand ("git push"), unless
# kitty-commands full (the full-commands file) asks for whole command lines. The rule and how a
# command line is told from a title a program set itself: command_title.py, next to this file.
FULL_COMMANDS = os.path.join(CONFIG_DIR, "full-commands")
_full = {"on": os.path.exists(FULL_COMMANDS)}


def _load_command_title():
    """command_title.py from this file's folder (loaded afresh on every config reload), or None."""
    try:
        import importlib.util
        here = os.path.dirname(os.path.abspath(globals().get("__file__") or os.path.join(CONFIG_DIR, "tab_bar.py")))
        spec = importlib.util.spec_from_file_location("ninelives_command_title", os.path.join(here, "command_title.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


_ct = _load_command_title()


def _shown_title(title: str, w) -> str:
    """The title of window w as the sidebar names the tab: a command line its shell set, cut to its
    program and subcommand; any other title as it is (callers leave out tabs you renamed)."""
    if not title or w is None or _full["on"] or getattr(w, "override_title", None):
        return title or ""                     # set_window_title / launch --title: someone chose it
    cmdline = getattr(w, "last_cmd_cmdline", "") or ""
    try:
        at_prompt = bool(getattr(w, "at_prompt", False))
    except Exception:
        at_prompt = False
    if _ct is None:                            # command_title.py missing: the program alone
        if cmdline and " ".join(title.split()) == " ".join(cmdline.split()):
            return os.path.basename((title.split() or [""])[0])
        return title
    return _ct.shown_title(title, cmdline, at_prompt, foreground=lambda: [_foreground_name(w)])


def _row_title(data) -> str:
    """The tab's title for its row: kitty's, with a command line cut short (_shown_title), unless
    you renamed the tab (Ctrl+Shift+R)."""
    title = data.get("title") or ""
    tab = _tab_obj(data.get("tab_id"))
    if tab is None or getattr(tab, "name", ""):
        return title
    under = _covered(data.get("tab_id"))
    w = under[1] if under is not None else getattr(tab, "active_window", None)
    return _shown_title(title, w)


def _tab_folder(wd: str) -> str:
    """The last two folders, with ~ for home: code/NineLives"""
    if wd == HOME or wd.startswith(HOME + "/"):
        wd = "~" + wd[len(HOME):]
    return "/".join(wd.rstrip("/").split("/")[-2:])


def _folder_line(folder: str, name: str) -> str:
    """What the folder line shows: the folder, or only the folder it sits in ("code/") when the
    tab's name already says the last part (a plain shell is named after its folder, and agents
    often are too: "webapp" over "code/webapp" said webapp twice). The name reads first and the
    line under it finishes the path; two "webapp" tabs in different places still differ."""
    head, sep, last = folder.rpartition("/")
    bare = name.strip()
    if bare.startswith("π "):                  # omp's own mark, kept in front of its title
        bare = bare[2:].strip()
    if not sep or not last or last.casefold() != bare.casefold():
        return folder
    return head + "/"


# ---- A tab's own colour, picked from its right-click tooltip ---------------------------------------
# It shows as a stripe at the tab's left edge and, on every tab but the current one, its number. The
# name lives on kitty's Tab object (which outlives a config reload) and is copied to each of its
# windows as a kitty user variable: `kitty @ ls` lists those, so kitty-tabs.py brings the colour back
# after a restart, and a pane moved to a tab of its own keeps it. A program in a tab can set such a
# variable too, so only the names below count.
TINT_VAR = "ninelives_colour"          # (kitty-tabs.py has the same name)
TINTS = {"red": (0xe5, 0x48, 0x4d), "yellow": (0xe2, 0xb2, 0x03), "green": (0x46, 0xa7, 0x58),
         "teal": (0x12, 0xa5, 0x94), "blue": (0x4a, 0x90, 0xe2), "purple": (0x9b, 0x6d, 0xdb),
         "pink": (0xe2, 0x62, 0xa7)}    # no orange: that is the current tab in the dark theme
STRIPE = "▌"


def _tint_of(tab) -> str:
    """The colour name you gave this tab, or "". A tab seen for the first time takes its windows'
    (a restart, a pane moved out); after that the tab decides, and its windows follow."""
    try:
        windows = list(tab)
        if not windows:
            return ""
        name = getattr(tab, "_vye_tint", None)
        if name is None:
            name = next((v for v in ((getattr(w, "user_vars", None) or {}).get(TINT_VAR) for w in windows)
                         if v in TINTS), "")
            tab._vye_tint = name
        for w in windows:
            if ((getattr(w, "user_vars", None) or {}).get(TINT_VAR) or "") != name:
                w.set_user_var(TINT_VAR, name or None)
        return name if name in TINTS else ""
    except Exception:
        return ""


def _tint_set(tab_id, name: str) -> None:
    tab = _tab_obj(tab_id)
    if tab is not None and (not name or name in TINTS):
        tab._vye_tint = name
        _tint_of(tab)                               # its windows get it now, not at the next redraw


def _tint_rgb(name: str) -> tuple:
    """The colour in a shade that reads as text (4.5:1) on the theme's tabs."""
    card = _theme()["inactive_tab_background"]
    rgb = TINTS[name]
    if _contrast(rgb, card) >= QUIET_TEXT:
        return rgb
    return _away_from(rgb, card, QUIET_TEXT)


def _away_from(rgb, bg, target: float) -> tuple:
    """rgb made lighter (on a dark bg) or darker (on a light one) until it stands `target` from bg."""
    end = max(((0, 0, 0), (255, 255, 255)), key=lambda c: _contrast(c, bg))
    return next((c for c in (_mix(rgb, end, i / 40) for i in range(41)) if _contrast(c, bg) >= target), end)


def _is_active(tab_id) -> bool:
    try:
        for tm in get_boss().all_tab_managers:
            at = tm.active_tab
            if at is not None and at.id == tab_id:
                return True
    except Exception:
        pass
    return False


def _tab_number(data):
    """The tab's number. kitty numbers the tabs it draws, so when some are hidden (a short window,
    _fit_vertical) the real number comes from there."""
    try:
        import kitty.tab_bar as kt
        n = getattr(kt, "_vye_tab_numbers", {}).get(data.get("tab_id"))
        if n:
            return n
    except Exception:
        pass
    return data.get("index", "")


def draw_title(data) -> str:
    """The whole tab, as two lines:   " 12 ◐ name"   and   "      folder   12m".
    The number is right-aligned in 2 cells and the status icon has a fixed 2-cell slot, so every
    name and folder starts in the same column. Names are cut to the sidebar's width with …
    If anything here fails, the tab still shows its number and title (kitty would otherwise
    drop the whole template). The current tab of a folded sidebar gets a third, blank line, its
    gap (_lay_out sets kitty.tab_bar._vye_gap_after to its id while kitty lays the sidebar out)."""
    try:
        text = _draw_title(data)
    except Exception:
        try:
            title = _row_title(data)
        except Exception:                      # never the raw title: it may be a command line
            title = "" if not _full["on"] else data.get("title") or ""
        text = f" {_tab_number(data):>2}    {title}"
    try:
        import kitty.tab_bar as kt
        at = getattr(kt, "_vye_gap_after", None)
        if at is not None and at == data.get("tab_id"):
            text += "\n" * max(1, 2 - text.count("\n")) + " "   # (two lines, then the gap's)
    except Exception:
        pass
    return text


def _draw_title(data) -> str:
    fmt = data["fmt"]
    tab = data.get("tab")
    real = None
    width = data.get("max_title_length") or 30
    try:
        # (data["tab"] is kitty's TabAccessor, whose active_wd is the newest program's folder: ask
        # the tab itself)
        real = _tab_obj(data.get("tab_id"))
        wd = (_window_cwd(_base_window(real)) if real is not None else "") or \
            (tab.active_wd if tab is not None else "")
    except Exception:
        wd = ""
    under = _covered(data.get("tab_id"))
    if under is not None:
        # an overlay (the search box, the F1 sheet) is open in this tab: kitty describes the tab by
        # the overlay (its folder is kitty's start folder, its program no agent), so the row
        # describes the window under it: its folder, branch and agent mark, and its title unless
        # you renamed the tab
        t, w = under
        try:
            wd = _window_cwd(w) or wd
        except Exception:
            pass
        try:
            if not getattr(t, "name", "") and w.title:
                data = dict(data, title=w.title)
        except Exception:
            pass
    # the status reads the title kitty set (spinners), the name the shortened one
    shown = _row_title(data)
    icon, kind, extra = _status(data)
    data = dict(data, title=shown)
    slot = icon if _cells(icon) >= 2 else (icon + "  ")[:2]
    bare = _tab_name(data.get("title") or "", wd, data.get("tab_id"))
    name = (data.get("bell_symbol") or "") + extra + bare
    tab_fg = fmt.fg.tab
    active = _is_active(data.get("tab_id"))
    base = kind.partition("-")[0]
    if active:
        icon_fg = name_fg = ""                     # the active tab stays one colour on the accent
    else:
        icon_fg = getattr(fmt.fg, f"color{STATUS_COLOUR[base]}") if base in STATUS_COLOUR else ""
        name_fg = getattr(fmt.fg, f"color{NAME_COLOUR}")
    quiet_text = quiet_icon = ""
    if not active:
        # one strong signal per tab (its status icon, and the name); the number, the agent mark and
        # the "new output" dot are the theme's tab colour turned down to just above the limits
        t = _theme()
        fg, bg = t["inactive_tab_foreground"], t["inactive_tab_background"]
        quiet_text, quiet_icon = _sgr_fg(_quiet(fg, bg, QUIET_TEXT)), _sgr_fg(_quiet(fg, bg, QUIET_ICON))
    tint = _tint_of(real) if real is not None else ""
    edge, number_fg = " ", quiet_text
    if tint:
        # your own colour: a stripe in the first column of both lines, and the number. On the current
        # tab the stripe keeps the other tabs' background behind it, so it looks the same on the accent
        ink = _sgr_fg(_tint_rgb(tint))
        card = _sgr_bg(_theme()["inactive_tab_background"]) if active else ""
        edge = f"{card}{ink}{STRIPE}{fmt.bg.tab if active else ''}{tab_fg}"
        number_fg = quiet_text if active else ink
    if not kind and icon.strip() in ACTIVITY_DOTS:
        # new output in a background tab: a small dot that doesn't compete with ⚠ or ✓
        slot = f"{quiet_icon}• "
    elif kind == "blocked" and not active:
        # Waiting for you is the one state that must not be missed: a filled chip (the glyph cut
        # out of an amber cell) instead of a thin outline. While it pulses it swaps with the outline.
        slot = f"{icon_fg}\x1b[7m{slot[:1]}\x1b[27m{slot[1:]}"
    else:
        slot = f"{icon_fg}{slot}"
    index = _tab_number(data)
    head = f"{edge}{number_fg}{index:>2} {tab_fg}" if tint else f"{quiet_text} {index:>2} {tab_fg}"
    try:
        pos = int(index or 0) - 1
    except ValueError:
        pos = 0
    if not active and 0 <= (_frame - _wave_start) - pos // 2 < 3:
        # a badge was just earned: a gold wave runs down the tab numbers (two tabs a frame)
        head = f"{edge}{fmt.fg.color3}{fmt.bold}{index:>2} {fmt.nobold}{tab_fg}"
    room = max(1, width - INDENT)
    if active and _buttons_on() and room > 8:
        # the current tab gets a × at its right end: click it to close the tab (_sidebar_click)
        # (width is kitty's max_title_length: the sidebar's real width, narrower in a small window);
        # one column short of the edge, under the search row's + and in line with the times
        shown = _fit(name, room - 3)
        _buttons.setdefault("close_cols", {})[data.get("tab_id")] = INDENT + room - 2
        line1 = f"{head}{slot}{tab_fg}{name_fg}{shown}{' ' * (room - 2 - _cells(shown))}× {tab_fg}"
    else:
        if active:
            _buttons.setdefault("close_cols", {}).pop(data.get("tab_id"), None)   # no ×: nothing to click
        shown = _fit(name, room)
        line1 = f"{head}{slot}{tab_fg}{name_fg}{shown}{tab_fg}"
    full, took = _tab_folder(wd), _elapsed(data.get("tab_id"), kind)
    # (only under a name shown whole: a cut one keeps the folder's last part, which may be all
    # that tells two long names apart)
    folder = _folder_line(full, bare) if shown == name else full
    branch = _git_branch(wd)
    avail = room - (_cells(took) + 2 if took and room - _cells(took) - 2 >= 6 else 0)
    if took and avail == room:
        took = ""                                  # too narrow for the time
    tail = ""
    fw = min(_cells(folder), max(8, avail - 3 - _cells(branch))) if branch else 0
    if branch and avail - 3 - fw >= min(_cells(branch), 6):     # whole, or 5 letters and …
        # a branch that isn't main/master, after the folder: "code/webapp ⌥ fix-login" (⌥: DejaVu has it)
        folder = _fit_start(folder, fw)
        b = _fit(branch, avail - 3 - _cells(folder))
        tail = f" ⌥ {b}"                           # in the folder's colour: a detail, not a signal
        used = _cells(folder) + 3 + _cells(b)
    else:
        folder = _fit_start(folder, avail)
        used = _cells(folder)
    if took:                                       # the time at the right edge
        tail += " " * (room - used - _cells(took) - 1) + took
    mark = _agent_mark(data.get("tab_id"))         # under the status icon: which agent runs here
    if mark:
        lead = f"{edge}{' ' * (INDENT - 3)}{quiet_icon}{mark}{' ' * (2 - _cells(mark))}{tab_fg}"
    else:
        lead = edge + " " * (INDENT - 1)
    _shown_marks[data.get("tab_id")] = {
        "number": index, "icon": icon.strip(), "kind": kind, "extra": extra.strip(), "agent": mark,
        "bell": bool(data.get("bell_symbol")), "folder": _fit_start(full, room),   # the tooltip: the whole folder
        "branch": branch if tail.startswith(" ⌥") else "", "took": took, "tint": tint}
    # the folder line is detail: in the quiet text colour (just above 4.5:1), so the names lead
    line2 = f"{lead}{quiet_text}{folder}{tail}{tab_fg if quiet_text else ''}"
    return f"{line1}\n{fmt.nobold}{line2}"


_shown_marks: dict = {}      # tab id -> what its row shows (for its tooltip: _tip_lines)
ACTIVITY_DOTS = ("●", "•")   # kitty's "new output" symbol (tab_activity_symbol), old and new
BRANCH_TTL = 5.0             # seconds a folder's branch is cached (drawing happens many times a second)
_branches: dict = {}         # folder -> (checked at, branch or "")


def _git_branch(wd: str) -> str:
    """The git branch of the folder, if it isn't main or master (those go without saying), else "".
    Reads .git/HEAD directly (worktrees too): no git process per redraw."""
    if not wd:
        return ""
    now = time.monotonic()
    hit = _branches.get(wd)
    if hit and now - hit[0] < BRANCH_TTL:
        return hit[1]
    branch = ""
    try:
        d = wd
        # don't walk off this disk: on a stalled network mount every stat would block kitty's
        # drawing, so stop where the device changes (and after a sane depth)
        dev = os.stat(wd).st_dev
        for _depth in range(40):
            git = os.path.join(d, ".git")
            if os.path.isdir(git):
                head = os.path.join(git, "HEAD")
                break
            if os.path.isfile(git):                # a worktree: "gitdir: /path/to/.git/worktrees/x"
                with open(git, encoding="utf-8") as f:
                    gd = f.read().strip().partition("gitdir:")[2].strip()
                head = os.path.join(gd if os.path.isabs(gd) else os.path.join(d, gd), "HEAD")
                break
            parent = os.path.dirname(d)
            if parent == d or os.stat(parent).st_dev != dev:
                head = ""
                break
            d = parent
        else:
            head = ""
        if head:
            with open(head, encoding="utf-8") as f:
                ref = f.read().strip()
            branch = ref[16:] if ref.startswith("ref: refs/heads/") else ref[:7]   # detached: short sha
    except OSError:
        branch = ""
    if branch in ("main", "master"):
        branch = ""
    if len(_branches) > 200:
        _branches.clear()
    _branches[wd] = (now, branch)
    return branch


_first_tick = True


def _recheck_mark(tab_id, wid, now: float) -> bool:
    """A window the timer first saw under AGENT_YOUNG seconds ago, drawn without an agent mark:
    look again every AGENT_RECHECK seconds (its agent may still have been starting). True when a
    mark turned up, so the sidebar is redrawn; nothing is redrawn while the answer stays the same."""
    if now - _born.setdefault(wid, now) >= AGENT_YOUNG:
        return False
    hit = _agents.get(tab_id)
    if hit is None or hit[1] or now - hit[0] < AGENT_RECHECK:
        return False                    # not drawn yet (drawing looks), has its mark, or just looked
    return bool(_agent_mark(tab_id, AGENT_RECHECK))


# ---- The tab history (off unless you turn it on): what kitty-away reports ---------------------------
# One line per event in history.tsv in the state folder: time, what, which kitty (its pid), which
# window, the tab's name. A command is noted by its program and subcommand only ("npm run build"),
# whatever its title says and even with kitty-commands full. tools/away reads the file; nothing
# leaves this computer. "back" is written at the first key or click after AWAY_MIN without one, with
# the time of the last one before it; history.seen's date is that time, so a restart meanwhile, or a
# second kitty you used, doesn't blur when you were away.
HISTORY_ON = os.path.join(CONFIG_DIR, "history-on")
AWAY_MIN = 600.0             # seconds without a key or click in kitty that count as being away
SEEN_EVERY = 30.0            # seconds: how often history.seen is brought up to date
FULL_SCREEN_AFTER = 3.0      # seconds: a program that takes the whole screen sooner than this isn't a job
ALIVE_EVERY = 60.0           # seconds: how often history.alive is (a kitty with the history on is running)
HISTORY_MAX = 256 * 1024     # bytes: then the older half goes
RUN_SETTLE = 1.0             # seconds a command's end may take to report how it went
_hist: dict = {"on": False, "seen": None, "back": None, "saved": 0.0, "runs": {}, "unsaved": []}


def _history_file(end: str = "tsv") -> str:
    return os.path.join(QUEST_DIR, "history." + end)


def _history_clean(name: str) -> str:
    return _fit(" ".join("".join(c if c.isprintable() else " " for c in name).split()), 80)


def _history_name(tab, w=None) -> str:
    """The tab's name for the history: yours, else the title its agent set (a command cut short)."""
    try:
        w = w or _base_window(tab)
        name = getattr(tab, "name", "") or ""
        if not name:
            if getattr(w, "override_title", None):
                name = w.title or ""
            elif _ct is not None:
                name = _ct.shown_title(getattr(w, "title", "") or "", getattr(w, "last_cmd_cmdline", "") or "",
                                       bool(getattr(w, "at_prompt", False)), foreground=lambda: [_foreground_name(w)])
            name = _tab_name(name, _window_cwd(w) or "", tab.id)       # (nothing: the folder's name)
        return _history_clean(name) or "a tab"
    except Exception:
        return "a tab"


def _history_command(tab, w) -> str:
    """The name for a plain command: the tab's if you gave it one, else its program and subcommand.
    Never from the title: a shell on another machine can put a whole command line there."""
    try:
        name = getattr(tab, "name", "") or ""
        if not name and _ct is not None:
            name = _ct.short_command(getattr(w, "last_cmd_cmdline", "") or "")
        if not name:
            # a program can write anything into its own name, its arguments too: its first word only
            name = os.path.basename((_foreground_name(w) or "").split(" ", 1)[0])
            name = name if re.match(r"^\w[\w.+@-]*$", name) else ""
        return _history_clean(name) or "a command"
    except Exception:
        return "a command"


def _history_add(kind: str, which: int = 0, name: str = "", kitty: int = 0, at: float = 0.0) -> None:
    if not _hist["on"]:
        return
    _hist["unsaved"].append(f"{int(at or time.time())}\t{kind}\t{kitty or os.getpid()}\t{which}\t{name}\n")
    del _hist["unsaved"][:-500]                     # (a folder that can't be written to mustn't fill the memory)
    _history_save()


def _history_save() -> None:
    """Write the new lines. One kitty at a time (a lock on the state folder): another may be dropping
    the older half just now. Never waits for it: the timer tries again."""
    if not _hist["unsaved"]:
        return
    lock = -1
    try:
        lock = os.open(QUEST_DIR, os.O_RDONLY)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = _history_file()
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)      # yours alone
        try:
            os.write(fd, "".join(_hist["unsaved"]).encode("utf-8", "replace"))
            _hist["unsaved"].clear()
            size = os.fstat(fd).st_size
        finally:
            os.close(fd)
        if size > HISTORY_MAX:
            with open(path, "rb") as f:
                f.seek(size - HISTORY_MAX // 2)
                f.readline()                        # (the rest of a line cut in two)
                keep = f.read()
            fd = os.open(_history_file("tmp"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(keep)
            os.replace(_history_file("tmp"), path)
    except Exception:
        pass
    finally:
        if lock >= 0:
            os.close(lock)


def _kitty_runs(pid: int) -> bool:
    """Is that process a kitty that's still running? (Its number may be another program's by now.)"""
    try:
        if IS_MACOS:
            out = subprocess.run(["ps", "-p", str(pid), "-o", "comm="], capture_output=True, text=True, timeout=2).stdout
            return os.path.basename(out.strip()) == "kitty"
        with open(f"/proc/{pid}/comm", encoding="utf-8", errors="replace") as f:
            if f.read().strip() == "kitty":
                return True
        # started under another name (x-terminal-emulator -> kitty): the same program as this one
        return os.path.samefile(f"/proc/{pid}/exe", "/proc/self/exe")
    except (OSError, subprocess.SubprocessError):
        return False


def _history_gone(starting: bool = False) -> None:
    """A new kitty, or you're back: whatever waited in a kitty that has ended is over, from when that
    kitty last ran, as near as we know: history.alive's date (every kitty with the history on brings it
    up to date, so with one kitty that is when it ended; a night with the computer off isn't waiting),
    or when you were last seen, or that kitty's own last line, whichever is latest. One line per
    ended kitty. `starting`: this kitty has just started, so lines under its own number are an older
    kitty's; later they are its own, and it runs."""
    now = time.time()
    try:
        with open(_history_file(), encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return
    try:
        alive = min(os.stat(_history_file("alive")).st_mtime, now)
    except OSError:
        alive = now                                 # (a history from before there was one)
    try:
        alive = max(alive, min(os.stat(_history_file("seen")).st_mtime, now))
    except OSError:
        pass
    last = {}                                       # kitty -> (its last line's time, was that "gone")
    for p in (line.split("\t") for line in lines + _hist["unsaved"]):
        if len(p) == 5 and p[2].isdigit() and p[0].isdigit():
            last[p[2]] = (int(p[0]), p[1] == "gone")
    for pid in sorted(last, key=int):
        at, gone = last[pid]
        if not gone and (starting if int(pid) == os.getpid() else not _kitty_runs(int(pid))):
            _history_add("gone", kitty=int(pid), at=min(now, max(alive, at)))


def _history_active() -> None:
    """A key or a click in kitty: you're here. (The timer writes the line, not this key press.)"""
    seen = _hist["seen"]
    if seen is None:
        return                                      # off, or the timer hasn't looked yet
    now = time.time()
    if now - seen >= AWAY_MIN and _hist["back"] is None:
        _hist["back"] = seen
    _hist["seen"] = now


def _history_tick() -> None:
    import kitty.tab_bar as kt
    on = os.path.exists(HISTORY_ON)
    try:
        saved = os.stat(_history_file("seen")).st_mtime if on and (_hist["seen"] is None or _hist["back"] is not None) else 0.0
    except OSError:
        saved = 0.0
    if saved > time.time() + 1:
        saved = 0.0                                 # noted before the clock was set back: it says nothing now
        _hist["saved"] = 0.0                        # (and is written again, below)
    if on and not _hist["on"]:
        _hist["on"] = True
        if not getattr(kt, "_vye_history_started", False):          # once per kitty, not per config reload
            kt._vye_history_started = True
            _history_gone(starting=True)
        before = getattr(kt, "_vye_history", None)                   # the config was reloaded: go on from there
        if before:
            _hist.update({k: before[k] for k in ("seen", "back", "saved", "runs", "unsaved") if k in before})
        kt._vye_history = _hist
        if _hist["seen"] is None:
            _hist["seen"] = min(saved, time.time()) or time.time()
    elif not on and (_hist["on"] or getattr(kt, "_vye_history", None)):
        # turned off, here or in the settings (maybe just before a config reload): it's deleted
        for end in ("tsv", "tmp", "seen", "alive"):
            try:
                os.unlink(_history_file(end))
            except OSError:
                pass
        _hist.update(seen=None, back=None, saved=0.0, runs={}, unsaved=[])
        _hist.pop("alive", None)                    # (on again within the minute: written at once)
        kt._vye_history = None
    _hist["on"] = on
    if not on:
        return
    _history_save()
    if _hist["back"] is not None:
        left, _hist["back"] = max(_hist["back"], saved), None        # (saved: you used another kitty meanwhile)
        if time.time() - left >= AWAY_MIN:
            _history_gone()                         # (another kitty may have ended meanwhile)
            _history_add("back", int(left))
    if time.monotonic() - _hist.get("alive", float("-inf")) >= ALIVE_EVERY:
        _hist["alive"] = time.monotonic()
        try:
            path = _history_file("alive")
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
            os.utime(path, None)
        except OSError:
            pass
    if abs(_hist["seen"] - _hist["saved"]) >= SEEN_EVERY:     # (abs: the clock may have been set back)
        _hist["saved"] = _hist["seen"]
        try:
            path = _history_file("seen")
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
            os.utime(path, (_hist["seen"], _hist["seen"]))
        except OSError:
            pass


def _history_ended(w, run: dict, now: float) -> None:
    """One plain command is over: a line for it if it ran LONG_JOB or more."""
    if run.get("screen"):
        return                                      # an editor or a pager, not a job
    code = getattr(w, "last_cmd_exit_status", 0) or 0
    if (run["end"] or now) - run["at"] >= LONG_JOB and code != 130:          # (130: you stopped it, Ctrl+C)
        _history_add("failed" if code else "done", w.id, run["name"])


def _history_run(tab, w, status: bool, now: float) -> None:
    """Plain commands, per window (a split tab has several)."""
    runs = _hist["runs"]
    run = runs.get(w.id)
    running = _plain_command_running(w)
    if not running and run is not None and not status:
        # a full-screen program inside it (an editor over ssh, a pager) isn't its end: the same
        # process group still has the terminal
        try:
            running = not w.screen.is_main_linebuf() and os.tcgetpgrp(w.child.child_fd) == run["group"] != 0
        except Exception:
            running = False
        if running:
            if now - run["at"] < FULL_SCREEN_AFTER:
                run["screen"] = True                # it took the screen at once: an editor, not a job...
            run["main_at"] = None
    elif running and run is not None and run.get("screen"):
        # ...unless it gives the screen back and goes on (an editor only does so to end)
        run["main_at"] = run.get("main_at") or now
        if now - run["main_at"] >= FULL_SCREEN_AFTER:
            run["screen"] = False
    if not status and running:
        # A new command line in a new process group is a new command: one you typed ahead can start too
        # soon after the last for the timer to see the prompt between them. "a; b" keeps its line; an
        # ssh session keeps its group while the shell over there reports a line for each command.
        line = (getattr(w, "last_cmd_cmdline", "") or "", getattr(w, "last_cmd_output_start_time", 0) or 0)
        try:
            group = os.tcgetpgrp(w.child.child_fd)
        except Exception:
            group = 0
        if run is not None and group != run["group"]:
            run.update(group=group, group_at=now)
        ours = run is None or (line != run["line"] and now - run["group_at"] <= RUN_SETTLE)
        if run is not None and ours and now - run["at"] > RUN_SETTLE:
            _history_ended(w, run, now)             # (its result is in: the shell reported it before this one)
            run = None
        if run is None:
            run = runs[w.id] = {"at": now, "group": group, "group_at": now}
        run["end"] = None
        if ours:                                    # (or the first one's line, reported a moment after its start)
            run.update(line=line, name=_history_command(tab, w))
    elif run is not None:
        if run["end"] is None:
            run["end"] = now
        # the shell is back; how the command went follows a moment later, with its prompt
        if now - run["end"] >= RUN_SETTLE:
            del runs[w.id]
            _history_ended(w, run, now)


def _tick(timer_id=None) -> None:
    global _first_tick, _frame
    _frame += 1
    now = time.monotonic()
    # slow: frames that change every other tick (spinner, pulse); fast: every tick (sparkles)
    slow, animate = now - _last_working < 1.0, False
    if _first_tick:
        # kitty asks for the tabs before it loads this file, so the first frame has its bare "+"
        # button; with nothing else changing it stayed that way. Draw once more with our label.
        _first_tick, animate = False, True
    if any(int((now - t0) // 60) != shown for _state, t0, shown in _since.values()):
        animate = True                             # a tab's elapsed time just changed
    try:
        try:
            _history_tick()
        except Exception:
            pass                                    # (never the sidebar's problem)
        boss = get_boss()
        seen = set()
        for tm in boss.all_tab_managers:
            for tab in tm:
                for w in tab:
                    ps = getattr(w, "program_status", None)
                    try:
                        records = ps.as_list() if ps is not None else []
                    except Exception:
                        records = []
                    state = records[0].get("state") if records else None
                    seen.add(w.id)
                    prev = _prev_state.get(w.id, "unknown")
                    if _hist["on"]:
                        _history_run(tab, w, bool(records), now)
                    if state != prev:
                        if _hist["on"] and prev != "unknown":
                            what = ("waits" if state == "blocked" else "failed" if state == "error"
                                    else "done" if state == "done" and prev == "working" else "")
                            if prev == "blocked":
                                _history_add("answered", w.id)
                            if what:
                                _history_add(what, w.id, _history_name(tab, w))
                        if prev != "unknown":  # don't make noise for states that existed at load
                            if state == "done" and prev == "working":
                                _start_sparkle(tab.id)
                                _note_done(now)
                                _play("done", tab.id)
                            elif state == "blocked":
                                _blocked_since[tab.id] = now
                                _cat["waiting_tab"] = tab.id
                                _cat["waits"] += 1   # a new wait (one tab can start as another stops)
                                _reminded.discard(tab.id)
                                _play("blocked")
                            elif state == "error":
                                _cat["error_at"] = now
                                _cat["error_tab"] = tab.id
                                _play("error", tab.id)
                            if state == "done" and prev == "working":
                                _cat["done_at"] = now
                                _cat["done_tab"] = tab.id
                        _prev_state[w.id] = state
                    if state == "blocked" and now - _blocked_since.get(tab.id, 0) < PULSE_SECONDS + 0.5:
                        slow = True
                if any(_prev_state.get(w.id) == "working" for w in tab):
                    _working_tabs.add(tab.id)
                else:
                    _working_tabs.discard(tab.id)
                # plain terminal tabs: spin while a command runs, sparkle (+ chime if long) when it ends
                # (in the window under an overlay: the search box over a build isn't its end)
                w = _base_window(tab)
                has_status = False
                try:
                    has_status = bool(w.program_status.as_list())
                except Exception:
                    pass
                busy = w is not None and not has_status and _plain_command_running(w)
                if busy:
                    _running.setdefault(tab.id, now)
                    slow = True
                elif tab.id in _running:
                    started = _running.pop(tab.id)
                    _start_sparkle(tab.id)
                    _cat["done_at"] = now
                    _cat["done_tab"] = tab.id
                    if now - started >= LONG_JOB:
                        _note_done(now)
                        _play("done", tab.id)
                if 0 <= _frame - _sparkle_start.get(tab.id, -99) <= len(SPARKLE):
                    animate = True                 # (one more frame after the last, to land on ✓)
                if w is not None and _recheck_mark(tab.id, w.id, now):
                    animate = True
        # who is looking at what: the active tab of the focused kitty window counts as seen
        try:
            from kitty.fast_data_types import current_focused_os_window_id
            focused = current_focused_os_window_id()
        except Exception:
            focused = 0
        blocked = 0
        for tm in boss.all_tab_managers:
            at = tm.active_tab
            for tab in tm:
                if not any(_prev_state.get(w.id) == "blocked" for w in tab):
                    continue
                blocked += 1
                if at is not None and at.id == tab.id and tm.os_window_id == focused:
                    _reminded.add(tab.id)          # you've seen it: no reminder needed
                elif tab.id not in _reminded and now - _blocked_since.get(tab.id, now) >= REMIND_AFTER:
                    _reminded.add(tab.id)
                    _blocked_since[tab.id] = now - 0.01   # pulse again
                    _play("remind")
        quests_off = os.path.exists(QUESTS_OFF)    # kitty-quests off/on: show it right away
        if quests_off != _badge_shown.get("off", quests_off):
            animate = True
        _badge_shown["off"] = quests_off
        buttons_on = _buttons_on()                 # kitty-buttons / the settings panel: the same
        if buttons_on != _buttons.get("on", buttons_on):
            animate = True
        _buttons["on"] = buttons_on
        voice = _voice_now()                       # kitty-voice on/off, and voice.py listening / writing
        if voice != _voice["shown"]:
            _voice["shown"], animate = voice, True
        full = os.path.exists(FULL_COMMANDS)       # kitty-commands full/short: rename the tabs now
        if full != _full["on"]:
            animate = True
        _full["on"] = full
        _field_tick(now)
        _tip_tick(now)
        _menu_tick(now)
        for wid in [w for w, t0 in _press_at.items() if now - t0 > PRESS_LIMIT]:
            _press_at.pop(wid, None)               # a release that never came: unlight the chip
            _pressed.pop(wid, None)
            animate = True
        for wid in list(_prev_state):
            if wid not in seen:
                if _prev_state[wid] == "blocked":
                    _history_add("closed", wid)
                del _prev_state[wid]
        for wid in [w for w in _hist["runs"] if w not in seen]:
            del _hist["runs"][wid]
        for wid in [w for w in _born if w not in seen]:
            del _born[wid]
        tab_ids = {tab.id for tm in boss.all_tab_managers for tab in tm}
        for d in (_since, _sparkle_start, _blocked_since, _running, _shown_marks, _buttons.setdefault("close_cols", {})):   # closed tabs
            for tid in [t for t in d if t not in tab_ids]:
                del d[tid]
        _reminded.intersection_update(tab_ids)
        _working_tabs.intersection_update(tab_ids)
        working = bool(_working_tabs or _running or now - _last_working < 1.0)
        fresh = any(now - _blocked_since.get(t, -99) < PULSE_SECONDS for t in _blocked_since)
        if working or blocked:
            _cat["quiet_since"] = now
        _cat.update(blocked=blocked, working=working, fresh_block=fresh)
        _cat_react()
        if _quest_day["day"] != _day():             # a new day: a new quest under "+ New tab"
            if _quest_day["day"] is not None:
                _write_quest_files()
                animate = True
            _quest_day["day"] = _day()
        coach_on = _coach["until"] > now           # the Alt+N hint appears / goes away
        if coach_on != _coach.get("shown"):
            _coach["shown"], animate = coach_on, True
        if _badge_shown["until"] > now - 0.5 or 0 <= _frame - _wave_start <= WAVE_FRAMES:
            animate = True
        if slow and _frame % 2 == 0:
            animate = True
        if _text_cat_shown() and _cat_face() != _cat["drawn"]:
            animate = True                         # (the drawn cat changes its pictures, not the text)
        _cat_tick(now)
        if animate:
            import kitty.tab_bar as tb
            cache = getattr(tb, "title_cache", None)
            if isinstance(cache, dict):
                cache.clear()
            for tm in boss.all_tab_managers:
                tm.mark_tab_bar_dirty()
            # Marking the bar dirty doesn't always make kitty paint: in a test kitty (X11, 0.50) the
            # spinner and pulse froze once the cursor stopped blinking, 15 s after the last key
            # press. Waking the main loop makes it draw. kitty 0.51 fixed stale displays after
            # timers (#10878); this stays for 0.50 and costs nothing.
            from kitty.fast_data_types import wakeup_main_loop
            wakeup_main_loop()
    except Exception:
        pass


def _start_timer() -> None:
    """kitty runs this file again on every config reload (Ctrl+Shift+F5). Stop the previous run's
    timer first, or every reload adds one more and the sounds play twice."""
    import kitty.tab_bar as kt
    old = getattr(kt, "_vye_tick_timer", None)
    if old is not None:
        try:
            remove_timer(old)
        except Exception:
            pass
    kt._vye_tick_timer = add_timer(_tick, TICK, True)


_start_timer()


# ---- Nicer tab dragging (kitty 0.50; patched at load, safely skipped if kitty changes) ----
# While a tab is dragged kitty shows a "ghost" under the mouse and a marker where the tab will land.
#   ghost:  the tab itself, lifted: a solid rounded card with a lighter edge, a drawn grip, the tab
#           number in the accent colour, the name, and the folder underneath (like in the sidebar)
#   marker: one thin accent line between tabs
# kitty draws the ghost from one line of text; we draw our own image instead, using kitty's own
# text renderer (draw_single_line_of_text, transparent background) for the words.
# Colours: see GHOST_DARK_THEME / GHOST_LIGHT_THEME below (cosmic-dark.conf / cosmic-light.conf).
_ICON_RE = re.compile("[⠁-⣿◐-◓✓⚠✗‖●•✦✧✶\U0001f514-]")
# The card is the opposite of the theme so it always stands out: a bright card on the dark theme,
# a dark card on the light theme. Picked when a drag starts, so it follows kitty's auto theme switch.
GHOST_DARK_THEME = dict(        # cosmic-dark: bar #110e18, terminal #17141f, accent #e67e00
    card=0xF3F0F7, edge=0xFF9A1F, text=0x17141F, muted=0x5E556E, accent=0xA64F00,
    grip=0x9A90AB, outside=0x141119, shine=0xFFFFFF,
    marker=0xFF9A1F)            # bright enough to pass text_fg_override_threshold on the dark bar
GHOST_LIGHT_THEME = dict(       # cosmic-light: bar #d4d3da, terminal #f7f6f9, accent #00525a
    card=0x24212B, edge=0x12A5B0, text=0xF7F6F9, muted=0xB8B3C2, accent=0x6FD6DE,
    grip=0x6E6879, outside=0xE5E4EA, shine=0x3A3641,
    marker=0x00737E)            # dark enough to pass text_fg_override_threshold on the light bar


def _ghost_palette() -> dict:
    try:
        from kitty.fast_data_types import get_options
        from kitty.utils import color_as_int
        c = color_as_int(get_options().background)
        r, g, b = (c >> 16) & 255, (c >> 8) & 255, c & 255
        if 0.2126 * r + 0.7152 * g + 0.0722 * b > 128:
            return GHOST_LIGHT_THEME
    except Exception:
        pass
    return GHOST_DARK_THEME


_drag_lines: list = []       # [index, name, folder] of the tab being dragged


def _rgb(c: int):
    return (c >> 16) & 255, (c >> 8) & 255, c & 255


def _render_ghost(os_window_id, width: int, orig_text):
    """Return premultiplied RGBA bytes (width x H) for the drag ghost, or None to fall back."""
    if not _drag_lines or width < 120:
        return None
    index, name, folder = (_drag_lines + ["", "", ""])[:3]
    # The X11 drag image has no transparency (transparent pixels show as black), so the image is
    # fully opaque: no outer shadow; the corners blend into a dark between the bar and terminal.
    M_X, M_TOP, M_BOT, R = 0, 0, 0, 5
    line_h, line_gap, pad_y = 22, 18, 2                   # kitty's strip is 22px with ink at 6..17
    rows = 2 if folder else 1
    card_h = pad_y * 2 + line_h + (line_gap if rows == 2 else 0) + 4   # +4: room for descenders
    H = M_TOP + card_h + M_BOT
    W = width
    cx0, cy0, cx1, cy1 = M_X, M_TOP, W - M_X, M_TOP + card_h   # card box (exclusive end)
    P = _ghost_palette()
    br, bgc, bb = _rgb(P['outside'])
    out = [[br / 255, bgc / 255, bb / 255, 1.0] for _ in range(W * H)]   # premultiplied float RGBA

    def coverage(x, y, x0, y0, x1, y1, r):
        # 4x4 supersampled coverage of pixel (x,y) by a rounded rect (fast path away from edges)
        if x0 <= x and x + 1 <= x1 and y0 <= y and y + 1 <= y1 and (
                x0 + r <= x <= x1 - r - 1 or y0 + r <= y <= y1 - r - 1):
            return 1.0
        if x + 1 <= x0 or x >= x1 or y + 1 <= y0 or y >= y1:
            return 0.0
        hit = 0
        for sy in range(4):
            for sx in range(4):
                px, py = x + (sx + 0.5) / 4, y + (sy + 0.5) / 4
                if px < x0 or px > x1 or py < y0 or py > y1:
                    continue
                qx = min(max(px, x0 + r), x1 - r)
                qy = min(max(py, y0 + r), y1 - r)
                if (px - qx) ** 2 + (py - qy) ** 2 <= r * r:
                    hit += 1
        return hit / 16.0

    def blend(i, rgb, a):
        if a <= 0:
            return
        r, g, b = rgb
        o = out[i]
        k = 1 - a
        o[0] = r / 255 * a + o[0] * k
        o[1] = g / 255 * a + o[1] * k
        o[2] = b / 255 * a + o[2] * k
        o[3] = a + o[3] * k

    # 2) card: 2px edge, then the fill inset by 2px
    for y in range(cy0, cy1):
        for x in range(cx0, cx1):
            edge_cov = coverage(x, y, cx0, cy0, cx1, cy1, R)
            if edge_cov:
                blend(y * W + x, _rgb(P['edge']), edge_cov)
                fill_cov = coverage(x, y, cx0 + 2, cy0 + 2, cx1 - 2, cy1 - 2, R - 2)
                blend(y * W + x, _rgb(P['card']), fill_cov)
    for x in range(cx0 + R, cx1 - R):
        blend((cy0 + 2) * W + x, _rgb(P['shine']), 0.8)

    # 3) grip: 2 x 3 dots, vertically centred on the first text line
    gx, gy = cx0 + 11, cy0 + pad_y + 7
    for row in range(3):
        for col in range(2):
            for dy in range(2):
                for dx in range(2):
                    blend((gy + row * 4 + dy) * W + gx + col * 4 + dx, _rgb(P['grip']), 1.0)

    # 4) text via kitty's renderer on a transparent background, clipped with a soft fade at the right
    text_x0 = gx + 15
    clip_x = cx1 - 10

    def place(text, colour, x, y):
        if not text:
            return x
        px, w = orig_text(os_window_id, text, 0xFF000000 | colour, 0x00000000, W)
        h = len(px) // (4 * w) if w else 0
        right = 0
        for yy in range(h):
            ty = y + yy
            if not (0 <= ty < H):
                continue
            for xx in range(w):
                j = (yy * w + xx) * 4
                a = px[j + 3] / 255
                if not a:
                    continue
                tx = x + xx - 1
                if tx >= clip_x or tx < 0:
                    continue
                right = max(right, xx)
                fade = min(1.0, (clip_x - tx) / 14)
                o = out[ty * W + tx]
                k = 1 - a * fade
                o[0] = px[j] / 255 * fade + o[0] * k
                o[1] = px[j + 1] / 255 * fade + o[1] * k
                o[2] = px[j + 2] / 255 * fade + o[2] * k
                o[3] = a * fade + o[3] * k
        return x + right + 1

    ty = cy0 + pad_y
    after = place(index, P['accent'], text_x0, ty)
    place(name, P['text'], (after + 7) if index else text_x0, ty)
    if folder:
        place(folder, P['muted'], (after + 7) if index else text_x0, ty + line_gap)

    buf = bytearray(W * H * 4)
    for i, (r, g, b, a) in enumerate(out):
        buf[i * 4:i * 4 + 4] = bytes((min(255, int(r * 255 + .5)), min(255, int(g * 255 + .5)),
                                      min(255, int(b * 255 + .5)), min(255, int(a * 255 + .5))))
    return bytes(buf)


def _patch_drag_visuals() -> None:
    try:
        import kitty.tabs as _tabs
        from kitty.tab_bar import TabBar
    except Exception:
        return
    orig_apply = getattr(_tabs, "apply_title_template", None)
    if orig_apply is not None and not getattr(orig_apply, "_vye_patched", False):
        def drag_label(*args, **kwargs):
            text = orig_apply(*args, **kwargs)
            try:
                clean = _ICON_RE.sub("", re.sub("\x1b\\[.+?[a-zA-Z]", "", text))
                # (the folder line may end in the elapsed time, "   12m": not part of the card)
                parts = [" ".join(re.sub(r"\s{2,}\d+(m|h\d\d)\s*$", "", p).split())
                         for p in (p.lstrip().removeprefix(STRIPE) for p in clean.split("\n")) if p.strip()]
                first = parts[0] if parts else ""
                index, _, name = first.partition(" ")
                if not index.isdigit():
                    index, name = "", first
                _drag_lines[:] = [index, name.strip(), parts[1] if len(parts) > 1 else ""]
                return (index + "  " + name).strip()
            except Exception:
                return text
        drag_label._vye_patched = True
        _tabs.apply_title_template = drag_label   # in kitty.tabs this is only used for drag images
    orig_text = getattr(_tabs, "draw_single_line_of_text", None)
    if orig_text is not None and not getattr(orig_text, "_vye_patched", False):
        def draw_ghost(os_window_id, text, fg, bg, width, *rest):
            try:
                pixels = _render_ghost(os_window_id, width, orig_text)
                if pixels:
                    return pixels, width
            except Exception:
                pass
            return orig_text(os_window_id, text, fg, bg, width, *rest)
        draw_ghost._vye_patched = True
        _tabs.draw_single_line_of_text = draw_ghost  # in kitty.tabs this is only used for drag images
    orig_marker = getattr(TabBar, "draw_drop_insert_marker", None)
    if orig_marker is not None and not getattr(orig_marker, "_vye_patched", False):
        def draw_drop_insert_marker(self):
            try:
                from kitty.fast_data_types import get_options
                from kitty.utils import color_as_int
                opts = get_options()
                bar = opts.tab_bar_background or opts.background
                fg, bg = self.active_fg, self.active_bg
                self.active_fg, self.active_bg = (_ghost_palette()['marker'] << 8) | 2, (color_as_int(bar) << 8) | 2
            except Exception:
                return orig_marker(self)
            try:
                return orig_marker(self)
            finally:
                self.active_fg, self.active_bg = fg, bg
        draw_drop_insert_marker._vye_patched = True
        TabBar.draw_drop_insert_marker = draw_drop_insert_marker


def _patch_tab_hit_areas() -> None:
    """Vertical sidebar: kitty counts only a tab's text rows as the tab, so the blank row between
    tabs belongs to no tab and clicking/dragging there does nothing. Give each gap row to the tab
    above it (and the rows above the first tab to the first tab). kitty 0.51 does this itself for
    clicks (#10810); the patch gives the same areas there, and still matters on 0.50."""
    try:
        from kitty.tab_bar import TabBar, CellRange
    except Exception:
        return
    orig = getattr(TabBar, "update_vertical", None)
    if orig is None or getattr(orig, "_vye_patched", False):
        return

    def update_vertical(self, data, *a, **k):
        import kitty.tab_bar as kt
        fit = getattr(kt, "_vye_fit_vertical", None)        # the latest load's, so a reload updates it
        more = 0
        if fit is not None:
            try:
                r, more = fit(self, orig, data, *a, **k)
            except Exception:
                fit = None
        if fit is None:
            r = orig(self, data, *a, **k)
        try:
            ext = sorted(self.tab_extents, key=lambda e: e.y.start)
            if ext:
                out = []
                for i, e in enumerate(ext):
                    start = 0 if i == 0 else e.y.start
                    # the last one also takes the row below it, unless that row says "N more tabs"
                    end = ext[i + 1].y.start - 1 if i + 1 < len(ext) else e.y.end + (0 if more else 1)
                    out.append(e._replace(y=CellRange(start, max(end, e.y.end))))
                self.tab_extents = out
        except Exception:
            pass
        return r
    update_vertical._vye_patched = True
    TabBar.update_vertical = update_vertical


def _patch_sidebar_top() -> None:
    """After kitty lays the sidebar out, the latest load's _sidebar_top (kitty.tab_bar.
    _vye_sidebar_top) moves its rows up to the top."""
    try:
        from kitty.tab_bar import TabBar
    except Exception:
        return
    orig = getattr(TabBar, "layout", None)
    if orig is None or getattr(orig, "_vye_patched", False):
        return

    def layout(self, *a, **k):
        r = orig(self, *a, **k)
        try:
            import kitty.tab_bar as kt
            fn = getattr(kt, "_vye_sidebar_top", None)
            if fn is not None:
                fn(self)
        except Exception:
            pass
        return r
    layout._vye_patched = True
    TabBar.layout = layout


def _sidebar_top(bar) -> None:
    """The sidebar's rows start at its very top. kitty 0.51 centres them in the sidebar's height
    (TabBar.layout: the pixels left under the last whole row, less than a row, are split half over
    the first row and half under the last), and paints the part over them tab_bar_margin_color,
    the sidebar's colour: a strip over the search row that cut its light band off at the top.
    All of them go under the last row instead, the sidebar's empty floor, in that same colour.
    kitty's own top margin (tab_bar_margin_width) stays."""
    import kitty.tab_bar as kt
    view = getattr(bar, "_last_viewport", None)
    g = getattr(bar, "window_geometry", None)
    if not getattr(bar, "is_vertical", False) or view is None or g is None:
        return
    area = view[1]                                  # (central, tab_bar, vw, vh): the sidebar's pixels
    shift = g.top - area.top - max(0, int(getattr(bar, "margin_width", 0) or 0))
    if shift <= 0:
        return
    put = getattr(kt, "set_tab_bar_render_data", None)
    if put is None or not hasattr(bar, "update_blank_rects"):
        return
    bar.window_geometry = g = g._replace(top=g.top - shift, bottom=g.bottom - shift)
    bar.update_blank_rects(*view)                   # the strip under the rows, none over them
    put(bar.os_window_id, bar.screen, *g[:4])
    # kitty hands a tab's borders (the strip is one) to the renderer only when it lays the tab out:
    # after a layout of the sidebar alone (_cat_adopt's, the first one: _sidebar_top_now) the old
    # strip stayed, with a gap between it and the rows
    try:
        tm = get_boss().os_window_map.get(bar.os_window_id)
        for tab in (tm or ()):
            tab.relayout_borders()
    except Exception:
        pass


def _sidebar_top_now() -> None:
    """tab_bar.py loads when kitty first draws a tab's title ({custom}), after it first laid the
    sidebar out: move the rows of the sidebars laid out before that too."""
    try:
        for tm in get_boss().all_tab_managers:
            bar = getattr(tm, "tab_bar", None)
            if bar is not None and getattr(bar, "laid_out_once", False):
                _sidebar_top(bar)
    except Exception:
        pass


def _pick_tabs(data, n: int, urgent=frozenset(), notable=frozenset()) -> list:
    """Which `n` of the sidebar's entries to show when they don't all fit. kitty draws tabs from the
    top and drops the rest, so a tab needing you near the bottom, the active tab and "+ New tab"
    with the cat could all vanish in a short window. Keep, in this order: "+ New tab" (the cat sums
    up every tab), the active tab, tabs waiting for you, tabs with an error, then the tabs nearest
    the active one. They stay in their sidebar order."""
    items = list(data)
    if n >= len(items):
        return items
    if n <= 0:
        return []
    active = next((i for i, t in enumerate(items) if getattr(t, "is_active", False)), 0)
    def rank(i):
        t = items[i]
        if t.tab_id < 0:
            return (0, 0)
        if i == active:
            return (1, 0)
        if t.tab_id in urgent:
            return (2, i)
        if t.tab_id in notable:
            return (3, i)
        return (4, abs(i - active), i)
    keep = sorted(sorted(range(len(items)), key=rank)[:n])
    return [items[i] for i in keep]


def _tab_states() -> tuple:
    """(tabs waiting for you, tabs with an error), by tab id."""
    urgent, notable = set(), set()
    try:
        for tm in get_boss().all_tab_managers:
            for tab in tm:
                states = {_prev_state.get(w.id) for w in tab}
                if "blocked" in states:
                    urgent.add(tab.id)
                elif "error" in states:
                    notable.add(tab.id)
    except Exception:
        pass
    return urgent, notable


def _fit_vertical(bar, orig, data, *a, **k) -> tuple:
    """Lay out the sidebar (_lay_out), then find the cat its place (_cat_choose: the floor, small
    at the end of "+ New tab", or the cat face) and lay it out again if that changes what the rows
    say or which rows stay free; then the cat's pictures and its bubble go on top (_cat_settle).
    Returns (kitty's result, how many tabs are hidden)."""
    try:
        st = _cat_state(bar)
    except Exception:
        st = {"mode": None, "pad": 0}
    r, hidden, fit = _lay_out(bar, orig, data, st.get("mode"), st.get("pad", 0), a, k)
    try:
        if not fit:                                 # (rows kept for the floor didn't fit after all)
            st["mode"], st["pad"] = "text", 0
            r, hidden, fit = _lay_out(bar, orig, data, "text", 0, a, k)
        mode, pad = _cat_choose(bar, st, hidden)
        if (mode, pad) != (st.get("mode"), st.get("pad", 0)):
            again = _label_kind(mode) != _label_kind(st.get("mode")) or pad != st.get("pad", 0)
            st["mode"], st["pad"] = mode, pad
            if again:
                r, hidden, fit = _lay_out(bar, orig, data, mode, pad, a, k)
                if not fit:
                    st["mode"], st["pad"] = "text", 0
                    r, hidden, fit = _lay_out(bar, orig, data, "text", 0, a, k)
        _cat_settle(bar, st)
    except Exception:
        pass
    _tip_draw(bar)
    _menu_draw(bar)
    return r, hidden


def _lay_out(bar, orig, data, mode, pad, a, k) -> tuple:
    """Lay out the sidebar (_lay_out_once). When the tabs are folded (_space_tabs: no room for
    kitty's blank rows, so each tab gives its folder line to a gap) the current tab keeps its folder
    line, and would run into the tab under it: it gets a third, blank line for its gap
    (kt._vye_gap_after, read by draw_title), when the sidebar has a spare row for it (never by
    hiding a tab, nor from the rows kept for the cat). bar._vye_gap: "on" (it has its gap), "off"
    (folded, no room for it) or None (not folded), for _cat_choose. Which one is kept per layout
    (bar._vye_gap_memo), so a redraw lays the sidebar out once, not twice."""
    import kitty.tab_bar as kt
    at = next((t.tab_id for t in data if t.tab_id > 0 and getattr(t, "is_active", False)), None)
    s = bar.screen
    key = (s.lines, s.columns, tuple(t.tab_id for t in data), at, mode, pad)

    def once(gap):
        kt._vye_gap_after = at if gap else None
        _forget_titles(kt, at, gap)
        try:
            return _lay_out_once(bar, orig, data, mode, pad, a, k)
        finally:
            kt._vye_gap_after = None

    def state(res, gap):
        """"on", "off" (folded, it could have one: no spare row) or None (not folded, or it can't:
        tabs hidden, the current one not shown, titles of fewer than 3 lines) for this layout, and
        whether it is right: a gap only on a folded sidebar that shows every tab; none only when
        there's no spare row for one. Then the spare rows under the tabs ("off" only, else None)."""
        folded = getattr(bar, "_vye_folded", None) is not None
        whole = res[1] == 0 and res[2] and getattr(bar, "_vye_hidden", None) is None
        if gap:                                     # (and kitty gave it the third line)
            tall = any(e.tab_id == at and e.y.end - e.y.start >= 2 for e in bar.tab_extents)
            return "on", folded and whole and tall, None
        ext = [e for e in bar.tab_extents if e.tab_id > PAD_ID]
        if not (folded and whole and at is not None and any(e.tab_id == at for e in ext)
                and int(getattr(bar, "max_tab_title_lines", 0) or 0) >= 3):
            return None, True, None
        spare = s.lines - (max(e.y.end for e in ext) + 1) - pad
        return "off", spare < 1, spare

    memo, res = getattr(bar, "_vye_gap_memo", None), None
    if memo is not None and len(memo) == 3 and memo[0] == key:   # (an older one, kept over a reload: a miss)
        res = once(memo[1])
        bar._vye_gap, ok, spare = state(res, memo[1])
        # (no gap and a spare row: it was tried with just as many spare rows and didn't fit. A row
        # freed since, e.g. kitty-quests off took the quest line away under "+ New tab": try again)
        if ok or (not memo[1] and spare == memo[2]):
            return res
        if memo[1]:
            res = None                              # (a gap that's wrong now: start from none)
    if res is None:
        res = once(False)
        bar._vye_gap, ok, spare = state(res, False)
    if not ok:
        res = once(True)
        bar._vye_gap, ok, _ = state(res, True)
        if ok:
            bar._vye_gap_memo = (key, True, None)
            return res
        res = once(False)
        bar._vye_gap, _, spare = state(res, False)
    bar._vye_gap_memo = (key, False, spare)
    return res


def _forget_titles(kt, at, gap) -> None:
    """kitty keeps each tab's drawn title (kitty.tab_bar.title_cache, by tab data) and doesn't ask
    draw_title again while that is the same: when the current tab's gap line comes or goes, or
    another tab becomes current, drop those tabs' kept titles so they are drawn with (or without) it."""
    was = getattr(kt, "_vye_gap_titles", None)
    if was == (at, gap):
        return
    kt._vye_gap_titles = (at, gap)
    cache = getattr(kt, "title_cache", None)
    if not isinstance(cache, dict):
        return
    ids = {at, was[0] if was else None} - {None}
    try:
        for key in [key for key in cache if isinstance(key, tuple) and len(key) > 1
                    and getattr(key[1], "tab_id", None) in ids]:
            cache.pop(key, None)
    except Exception:
        cache.clear()


def _lay_out_once(bar, orig, data, mode, pad, a, k) -> tuple:
    """Lay out the sidebar; when kitty can't fit every tab, show the ones that matter
    (_pick_tabs) and name the hidden ones on the line under them (a click there goes to the first
    hidden tab: _hidden_line_click). `pad` rows are kept free at the bottom for the cat (made-up
    entries kitty lays out, then taken out). Returns (kitty's result, how many tabs are hidden,
    False if the kept rows didn't fit)."""
    import kitty.tab_bar as kt
    data = _fit_own_rows(bar, data, mode)
    # tabs keep their real numbers (Alt+N means the Nth tab): kitty numbers every entry it draws,
    # the search row on top and hidden tabs included
    nums = {t.tab_id: n for n, t in enumerate((t for t in data if t.tab_id > 0), 1)}
    kt._vye_tab_numbers = nums
    bar._vye_hidden = None
    if pad and data:
        padded = tuple(data) + _pad_entries(bar, data, pad)
        r = orig(bar, padded, *a, **k)
        if len(bar.tab_extents) < len(padded):
            return r, 0, False
        _unpad(bar)
        _space_tabs(bar, data)
        _note_close_row(bar, data)
        _note_layout(bar, data, {e.tab_id for e in bar.tab_extents}, [])
        return r, 0, True
    r = orig(bar, data, *a, **k)
    shown = len(bar.tab_extents)                    # kitty kept a line for its red … under these
    if shown >= len(data) or shown < 1:
        _space_tabs(bar, data)
        _note_close_row(bar, data)
        _note_layout(bar, data, {e.tab_id for e in bar.tab_extents}, [])
        return r, 0, True
    states = _tab_states()
    s = bar.screen
    while True:
        kept = _pick_tabs(data, shown, *states)
        r = orig(bar, kept, *a, **k)
        shown_ids = {e.tab_id for e in bar.tab_extents}     # what kitty really drew, not what we asked
        row = max((e.y.end for e in bar.tab_extents), default=-1) + 1
        if row < s.lines or shown <= 1:
            break
        shown -= 1          # the kept tabs filled every row (some are taller): make room for the line
    hidden = [nums[t.tab_id] for t in data if t.tab_id > 0 and t.tab_id not in shown_ids]
    if hidden and row < s.lines:
        try:
            s.cursor.x, s.cursor.y = 0, row
            try:
                s.cursor.reset_display_attrs()     # no underline or reverse from the tab above
            except Exception:
                pass
            s.cursor.bg = kt.as_rgb(kt.color_as_int(bar.draw_data.default_bg))
            s.cursor.fg = kt.as_rgb(kt.color_as_int(bar.draw_data.inactive_fg))
            s.cursor.bold = s.cursor.italic = False
            s.draw(_fit(f"  ⋯   hidden: {_number_ranges(hidden)}", s.columns - 1))
            bar._vye_hidden = (row, next(t for t, n in nums.items() if n == hidden[0]))
        except Exception:
            pass
    _space_tabs(bar, data)
    _note_close_row(bar, data)
    _note_layout(bar, data, shown_ids, hidden)
    return r, (len(hidden) if bar._vye_hidden else 0), True


def _space_tabs(bar, data=()) -> None:
    """Space between tabs when kitty has no room left for its blank rows between them (it keeps
    them while every entry fits with them, else drops them all). Without them the tabs ran
    together into one block, so each tab other than the current one gives up its folder line to
    a blank row in the sidebar's own colour, across the sidebar's whole width: every tab is then
    its name row and a gap again, in the same rows (its click area, the cat's spot by it and the
    hidden-tabs line stay where they were). The current tab keeps its folder line: its accent
    colour already sets it apart, and it says where you are; its gap is a third, blank line
    (_lay_out), when the sidebar has a spare row for it. A tab's folder, agent and branch are
    on its tooltip (right-click). Not while kitty's blank rows are there: they space the tabs."""
    try:
        import kitty.tab_bar as kt
        s = bar.screen
        ext = sorted((e for e in bar.tab_extents if e.tab_id > PAD_ID), key=lambda e: e.y.start)
        bar._vye_folded = None
        if len(ext) < 2 or any(n.y.start > e.y.end + 1 for e, n in zip(ext, ext[1:])):
            return                                  # kitty's blank rows are there (or one entry)
        folded = bar._vye_folded = []
        active = {t.tab_id for t in data if getattr(t, "is_active", False)}
        gap = getattr(kt, "_vye_gap_after", None)  # the current tab's third, blank line (_lay_out)
        bg = kt.color_as_int(bar.draw_data.default_bg)
        for e in ext:
            if e.tab_id in active and not (e.tab_id == gap and e.y.end - e.y.start >= 2):
                continue                            # the current tab without its gap line
            if e.tab_id <= 0 or e.y.end <= e.y.start or not 0 <= e.y.end < s.lines:
                continue                            # our own rows, one-line tabs
            line = s.line(e.y.end)
            c = line.cursor_from(0)
            c.reset_display_attrs()
            c.bg = kt.as_rgb(bg)
            line.apply_cursor(c, 0, s.columns, True)   # every column, the last one too; no text left
            folded.append(e.y.end)
        if folded and (getattr(bar, "tab_drop_insert_before", None) is not None
                       or getattr(bar, "window_drop_insert_before", None) is not None):
            bar.draw_drop_insert_marker()           # kitty drew a drag's drop marker before this: again
    except Exception:
        return
    try:
        _space_search_row(bar, ext, bg)
    except Exception:
        pass


def _space_search_row(bar, ext, bg: int) -> None:
    """The search row on the sidebar's own colour instead of a tab's (its buttons and field keep
    theirs), so with kitty's blank rows gone the first tab doesn't run into it: the half row under
    the buttons is the gap. Only when every half block's fill stands 2:1 from the sidebar's colour:
    kitty would recolour one that stood out less (text_fg_override_threshold)."""
    import kitty.tab_bar as kt
    top = next((e for e in ext if e.tab_id == SEARCH_ROW_ID), None)
    s = bar.screen
    if top is None or top.y.end <= top.y.start or not 0 <= top.y.start <= top.y.end < s.lines:
        return                                      # (no half rows: a one-line search row)
    side = ((bg >> 16) & 255, (bg >> 8) & 255, bg & 255)
    card = kt.as_rgb(kt.color_as_int(bar.draw_data.inactive_bg))
    # (s.line(y) hands back one shared Line object, pointed at row y: use it before the next call)
    for y in range(top.y.start, top.y.end + 1):
        line = s.line(y)
        text = str(line)
        for x in range(min(len(text), s.columns)):
            if text[x] in "▄▀":
                fg = int(line.cursor_from(x).fg)
                if fg & 255 != 2 or _contrast(((fg >> 24) & 255, (fg >> 16) & 255, (fg >> 8) & 255), side) < 2.05:
                    return
    for y in range(top.y.start, top.y.end + 1):
        line = s.line(y)
        for x in range(s.columns):
            c = line.cursor_from(x)
            if int(c.bg) == card:                   # the row's own colour, not a button's fill
                c.bg = kt.as_rgb(bg)
                line.apply_cursor(c, x, 1)


def _fit_own_rows(bar, data, cat_mode=None):
    """Our own rows (the search row, "+ New tab") are drawn as they are, so make them for the
    sidebar's real width (_line_width): a small window or a big font makes kitty's sidebar narrower,
    and kitty would cut the buttons off the end with … (and clicks would miss them). cat_mode: where
    the cat is (no cat face on "+ New tab" while the drawn one shows)."""
    try:
        width = _line_width(bar)
        wid = getattr(bar, "os_window_id", None)
        out = []
        for t in data:
            if t.tab_id == SEARCH_ROW_ID:
                tall = getattr(bar, "max_tab_title_lines", 0) >= 3 and int(getattr(bar.screen, "lines", 0)) >= 12
                t = t._replace(title=_search_row(width, wid, tall) or t.title)
            elif t.tab_id < 0 and t.title != "+":    # kitty's bare + is left alone: no label patch
                t = t._replace(title=_new_tab_label(width, wid, cat_mode))
            out.append(t)
        return tuple(out)
    except Exception:
        return data


def _note_close_row(bar, data) -> None:
    """Which row the current tab's first line (with its ×) is on, for _sidebar_click."""
    try:
        at = next((t.tab_id for t in data if t.tab_id > 0 and t.is_active), None)
        e = next((e for e in bar.tab_extents if e.tab_id == at), None)
        _buttons.setdefault("close_row", {})[getattr(bar, "os_window_id", 0)] = e.y.start if e else -1
    except Exception:
        pass


# ---- The search row and buttons (like Warp's sidebar) ----------------------------------------------
# A row on top of the sidebar: a search field, then a few buttons, each a filled chip:
#     [ Search tabs      ] [⚠2] [⚙] [+]
# Click the field to search your tabs (the Ctrl+Shift+Space box), ⚠ for the tab waiting for you
# (Ctrl+Alt+U; only there while a tab waits), ● to talk instead of type (Ctrl+Alt+V, voice.py; only
# there with voice input on), ⚙ for the NineLives settings (Ctrl+Shift+F2), + for a new tab. A narrow sidebar (small window, big font) gets shorter words, then smaller chips; the
# buttons always stay whole. The tab you're on has a × at its right end that closes it.
# kitty can't tell where the mouse hovers over the sidebar (kitty 0.51 hands the tab bar no mouse
# moves except during a tab drag or a text selection, and has no call for the pointer's position;
# it does show a hand pointer there), so there is no hover look: the buttons look like buttons all
# the time, a chip lights up in the accent colour while you hold it down, and only the current tab
# gets a ×. kitty-buttons off hides the row and the ×.
SEARCH_ROW_ID = -2           # a made-up entry like kitty's own "+" (-1); our click hook handles it
BUTTONS_OFF = os.path.join(CONFIG_DIR, "buttons-off")
VOICE_ON = os.path.join(CONFIG_DIR, "voice-on")      # kitty-voice on: the ● button and Ctrl+Alt+V work
VOICE_STALE = 5.0            # voice.py touches voice.txt twice a second; older than this, it died
_CONF_DIR_SH = '"${KITTY_CONFIG_DIRECTORY:-${XDG_CONFIG_HOME:-$HOME/.config}/kitty}'
_FINDER = _CONF_DIR_SH + '/tab-finder.py"'
_SETTINGS = _CONF_DIR_SH + '/settings.py"'
_CAT_HELPER = _CONF_DIR_SH + '/cat-helper.py"'
_VOICE = _CONF_DIR_SH + '/voice.py"'
ACTIONS = {   # the same actions as the keys in kitty.conf
    "search": f"launch --type=overlay --allow-remote-control --title current sh -c 'exec python3 {_FINDER} search'",
    "waiting": f"launch --type=background --allow-remote-control sh -c 'exec python3 {_FINDER} waiting'",
    "settings": f"launch --type=overlay --allow-remote-control --title current sh -c 'exec python3 {_SETTINGS}'",
    # the cat at the end of "+ New tab": the helper cat (cat-helper.py, Ctrl+Alt+C); again closes it
    "cat": f"launch --type=overlay --allow-remote-control --title current sh -c 'exec python3 {_CAT_HELPER}'",
    # (the window you're in when you start gets the words, wherever you are when they're ready)
    "voice": f"launch --type=background --allow-remote-control sh -c 'exec python3 {_VOICE} toggle \"$1\"' voice @active-kitty-window-id",
    "new": "launch --type=tab --cwd=oldest",      # (oldest: see _window_cwd)
    "close": "close_tab",
    # the cat's bubble: "All shortcuts" (the F1 sheet, as in kitty.conf)
    "help": "launch --type=overlay --title current sh -c 'exec \"${KITTY_CONFIG_DIRECTORY:-${XDG_CONFIG_HOME:-$HOME/.config}/kitty}/shortcuts.sh\"'",
}
ROW_WIDTH = 30               # = tab_title_max_length: the row's width when nothing narrows the sidebar
_press_tab: dict = {}        # per kitty window: the current tab when its × was pressed
_buttons: dict = {}          # what the search row's columns do (per kitty window), the × columns (per tab)
# the field's words, longest first: a narrow sidebar gets a shorter one (never cut), then none
SEARCH_LABELS = ("Search tabs", "Search", "Find", "")
GLYPHS = {"waiting": "⚠", "voice": "●", "settings": "⚙", "new": "+"}   # all in DejaVu Sans Mono (🎤 isn't)
# while voice.py listens (click ■ to stop) and while the words are being written: the button's glyph
# and the field's words, so it never shows by colour alone
VOICE_GLYPHS = {"listening": "■", "writing": "…"}
VOICE_LABELS = {"listening": ("Listening…", "Mic on", "Mic", ""), "writing": ("Writing…", "Wait", "")}
_voice = {"shown": None}     # None: voice input is off; "": on; "listening", "writing": what voice.py does


def _buttons_on() -> bool:
    return not os.path.exists(BUTTONS_OFF)


def _voice_now():
    """What the ● button shows (see _voice), from the switch and voice.py's voice.txt."""
    try:
        path = os.path.join(QUEST_DIR, "voice.txt")
        if time.time() - os.stat(path).st_mtime < VOICE_STALE:
            with open(path, encoding="utf-8") as f:
                word = f.read(20).strip()
            if word in VOICE_GLYPHS:
                return word                         # (even if it was just switched off: the mic is still open)
    except OSError:
        pass
    return "" if os.path.exists(VOICE_ON) else None


def _line_width(bar=None) -> int:
    """How many cells a sidebar line can use. kitty makes the sidebar tab_title_max_length + 1
    columns wide, but never more than a third of the window (state.c, vertical_tab_bar_cols), and
    gives each tab min(columns - 1, tab_title_max_length) cells (its max_title_length). Our own
    rows (search, "+ New tab") are drawn as they are, so they're cut to the same width here."""
    try:
        if bar is None:
            bar = get_boss().active_tab_manager.tab_bar
        width = int(bar.screen.columns) - 1
    except Exception:
        return ROW_WIDTH
    try:
        from kitty.fast_data_types import get_options
        cap = int(get_options().tab_title_max_length)
    except Exception:
        cap = ROW_WIDTH
    if cap > 0:
        width = min(width, cap)
    return max(1, width)


# ---- theme colours (live, so they follow kitty's light/dark switch) ----
# (cosmic-dark's, for when kitty's options can't be read)
THEME_FALLBACK = {
    "background": (0x17, 0x14, 0x1f), "foreground": (0xeb, 0xe7, 0xf2),
    "inactive_tab_background": (0x26, 0x21, 0x2f), "inactive_tab_foreground": (0xa5, 0x9f, 0xb3),
    "active_tab_background": (0xe6, 0x7e, 0x00), "active_tab_foreground": (0x17, 0x14, 0x1f),
    "selection_background": (0x4a, 0x3f, 0x5f), "selection_foreground": (0xf2, 0xef, 0xf7),
    "color3": (0xcf, 0xae, 0x7c), "color7": (0xc8, 0xc3, 0xd2),
    "tab_bar_background": (0x11, 0x0e, 0x18),
}


def _theme() -> dict:
    """The theme's colours as (r, g, b), from kitty's live options."""
    try:
        from kitty.fast_data_types import get_options
        from kitty.utils import color_as_int
        o = get_options()
        out = {}
        for name, fallback in THEME_FALLBACK.items():
            c = getattr(o, name, None)
            if c is None and name == "selection_foreground":
                c = o.foreground
            v = color_as_int(c) if c is not None else None
            out[name] = ((v >> 16) & 255, (v >> 8) & 255, v & 255) if v is not None else fallback
        return out
    except Exception:
        return dict(THEME_FALLBACK)


def _lum(rgb) -> float:
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def _contrast(a, b) -> float:
    la, lb = _lum(a), _lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def _mix(a, b, t: float) -> tuple:
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


_quiet_cache: dict = {}


def _quiet(fg, bg, target: float) -> tuple:
    """fg moved toward bg as far as it can go while keeping `target` contrast on bg (fg itself if
    that is already lower): a quieter shade of the theme's own colour, never below the limit
    (AGENTS.md: text 4.5:1, icons 3:1)."""
    key = (fg, bg, target)
    if key not in _quiet_cache:
        lo, hi = 0.0, 1.0
        if _contrast(fg, bg) > target:
            for _ in range(24):
                mid = (lo + hi) / 2
                if _contrast(_mix(fg, bg, mid), bg) >= target:
                    lo = mid
                else:
                    hi = mid
        if len(_quiet_cache) > 64:
            _quiet_cache.clear()
        _quiet_cache[key] = _mix(fg, bg, lo)
    return _quiet_cache[key]


FIELD_CONTRAST = 1.45
# The buttons' fills against the row: at least EDGE_MIN, so their edges show (kitty's own
# text_fg_override_threshold, 2:1 in kitty.conf, would recolour the half blocks above and below a
# button that stood out less: the shader pushes any glyph under 2:1 from its cell's colour), and up
# to EDGE_GOAL while the button's words keep 4.5:1 on it.
EDGE_MIN, EDGE_GOAL = 2.2, 3.0


def _edge_fill(base, row_bg, toward, inks) -> tuple:
    """(fill, ink): `base` moved toward `toward` until it stands EDGE_GOAL apart from the row, or as
    far as one of `inks` still reads at 4.5:1 on it (at least EDGE_MIN), with the ink that reads best.
    `base` itself when it already stands apart enough, or when nothing better reads."""
    best = None
    for i in range(0, 41):
        c = _mix(base, toward, i / 40)
        ink = max(inks, key=lambda k: _contrast(k, c))
        if _contrast(ink, c) < 4.5:
            break
        best = (c, ink)
        if _contrast(c, row_bg) >= EDGE_GOAL:
            break
    if best is None or _contrast(best[0], row_bg) < EDGE_MIN:
        return base, max(inks, key=lambda k: _contrast(k, base))
    return best


def _away(bg, toward, target: float) -> tuple:
    """bg moved toward `toward` until it stands `target` apart from bg (or as far as it can go)."""
    for i in range(1, 41):
        c = _mix(bg, toward, i / 40)
        if _contrast(c, bg) >= target:
            return c
    return toward


def _sgr_fg(rgb) -> str:
    return "\x1b[38;2;%d;%d;%dm" % rgb


def _sgr_bg(rgb) -> str:
    return "\x1b[48;2;%d;%d;%dm" % rgb


QUIET_TEXT, QUIET_ICON = 4.6, 3.2     # just above AGENTS.md's 4.5:1 (text) and 3:1 (icons)


def _row_colours() -> dict:
    """SGR for the search row. The row sits on the inactive tab colour; the field is the terminal's
    own background (an input, set into the row); the buttons are filled with the selection colour
    (its text colour is the theme's pair for it); a held button is the accent (the active tab's
    pair); ⚠ is the amber block it is on a waiting tab. Every pair is at least 4.5:1."""
    t = _theme()
    row_bg, row_fg = t["inactive_tab_background"], t["inactive_tab_foreground"]
    # the field stands out from the row: lighter on a dark theme, white on a light one; the
    # buttons' fills are pushed toward the text colour until their edges show (_edge_fill)
    toward = (255, 255, 255) if _lum(row_bg) > 0.4 else t["foreground"]
    field = _away(row_bg, toward, FIELD_CONTRAST)
    field, _ink = _edge_fill(field, row_bg, t["foreground"], (t["color7"], t["foreground"]))
    hint = t["color7"] if _contrast(t["color7"], field) >= 4.5 else t["foreground"]
    chip_bg, chip_fg = t["selection_background"], t["selection_foreground"]
    if _contrast(chip_fg, chip_bg) < 4.5:
        chip_fg = max((t["foreground"], t["background"]), key=lambda c: _contrast(c, chip_bg))
    if _contrast(chip_bg, row_bg) < EDGE_MIN:
        chip_bg, chip_fg = _edge_fill(chip_bg, row_bg, t["foreground"],
                                      (t["selection_foreground"], t["foreground"], t["background"]))
    warn_fg = max((t["background"], t["foreground"]), key=lambda c: _contrast(c, t["color3"]))
    # typing in the field: the same tall field, a shade nearer the row (so it reads as a field
    # you're in, not a button), the words in the theme's text colour with a block caret after them,
    # and a thin accent underline across the field. Its half rows above and below are in its own
    # fill, never a slab of accent (kitty recolours a half block under 2:1, so the fill keeps EDGE_MIN)
    paper, ink = _typing_fill(field, (row_bg, t.get("tab_bar_background", row_bg)), t["foreground"])
    accent = _line_colour(t["active_tab_background"], paper, ink)
    return {
        "row": _sgr_bg(row_bg) + _sgr_fg(row_fg),
        "field": _sgr_bg(field) + _sgr_fg(hint),
        "chip": _sgr_bg(chip_bg) + _sgr_fg(chip_fg),
        "warn": _sgr_bg(t["color3"]) + _sgr_fg(warn_fg),
        "pressed": _sgr_bg(t["active_tab_background"]) + _sgr_fg(t["active_tab_foreground"]),
        "input": _sgr_bg(paper) + _sgr_fg(ink),
        "input_hint": _sgr_bg(paper) + _sgr_fg(_quiet(ink, paper, QUIET_TEXT)),
        "caret": _sgr_bg(ink) + _sgr_fg(paper),
        "focus": "\x1b[4m\x1b[58;2;%d;%d;%dm" % accent, "focus_off": "\x1b[24m\x1b[59m",
        # the fills as (r, g, b), for the half-block rows above and below the buttons (_row_pads)
        "rgb": {"row": row_bg, "field": field, "chip": chip_bg, "warn": t["color3"],
                "pressed": t["active_tab_background"], "input": paper, "focus": accent},
    }


def _typing_fill(field, under, text) -> tuple:
    """(fill, ink) of the field while you type in it: `field` moved toward the row (under[0]) as far
    as it can go while it still stands EDGE_MIN apart from each colour in `under` (the row, and the
    sidebar its lower half row may sit on: _space_search_row), so kitty draws its half rows as they
    are, and the ink (the theme's text colour, else black or white) reads at 4.5:1 on it."""
    best = None
    for i in range(0, 41):
        c = _mix(field, under[0], i / 40)
        if min(_contrast(c, u) for u in under) < EDGE_MIN + 0.1:
            break
        ink = text if _contrast(text, c) >= 4.5 else max(((0, 0, 0), (255, 255, 255)), key=lambda k: _contrast(k, c))
        if _contrast(ink, c) >= 4.5:
            best = (c, ink)
    if best is None:
        best = (field, max((text, (0, 0, 0), (255, 255, 255)), key=lambda k: _contrast(k, field)))
    return best


def _line_colour(accent, fill, ink) -> tuple:
    """The accent as a thin line on `fill`: moved toward `ink` until it stands 2.2:1 apart (kitty's
    text_fg_override_threshold, 2:1, would recolour a fainter one), so it stays the accent's hue."""
    for i in range(0, 41):
        c = _mix(accent, ink, i / 40)
        if _contrast(c, fill) >= 2.2:
            return c
    return ink


def _row_layout(width: int, waiting: int, pressed=None, colours=None, typing=None, tall=False, voice=None) -> tuple:
    """(the search row's text, [(first col, last col, action)]) for a row `width` cells wide.
    Column 0 is left blank (the tabs' numbers start at 1), the field runs from column 1, and the
    buttons are chips at the right with a cell of row between them, + last with its glyph in
    column width - 2 (where the current tab's × and the times end). A narrower row gets shorter
    words, then 1-cell chips, then no words; ⚙, then ⚠, are left out only when even that doesn't
    fit. A button's click area starts one column before its glyph and runs up to the next button
    (the last one to the sidebar's edge); the field's is everything to the left of the first.
    `pressed`: the action held down right now, drawn in the accent colour. `typing`: the words
    typed into the field so far (None: not typing), drawn as an input with a caret. `tall`: a row
    of half blocks above and below (_row_pads), so the buttons stand about two rows high. `voice`: the
    ● button (_voice): none, there, or listening / writing; then it is the last one to be left out
    before +, as it is what closes the microphone."""
    c = colours or _row_colours()
    warn = f"⚠{waiting}" if waiting else ""
    every = (["waiting"] if warn else []) + (["voice"] if voice is not None else []) + ["settings", "new"]
    glyphs = dict(GLYPHS, voice=VOICE_GLYPHS.get(voice, GLYPHS["voice"]))
    labels = VOICE_LABELS.get(voice, SEARCH_LABELS)

    def chips(names, pad):
        return [(n, f" {g} " if pad else g) for n in names
                for g in [warn if n == "waiting" else glyphs[n]]]

    def left_of(cs):                               # the chips' first column: the last glyph at width - 2
        pad = _cells(cs[-1][1]) > 1
        return width - (0 if pad else 1) - (sum(_cells(t) for _, t in cs) + len(cs) - 1)

    tries = [(every, pad, label) for pad in (True, False) for label in labels[:-1]]
    tries += [(every, pad, "") for pad in (True, False)]
    if voice == "":                                # not in use: the first to go (Ctrl+Alt+V still works)
        every = [n for n in every if n != "voice"]
        tries += [(every, False, label) for label in labels]
    tries += [([n for n in every if n != "settings"], False, label) for label in labels]
    if voice:
        tries += [(["voice", "new"], False, label) for label in labels]
    tries += [(["new"], False, label) for label in labels]
    pick = None
    for names, pad, label in tries:
        cs = chips(names, pad)
        need = _cells(label) + 4 if label else 0   # margin, " label ", a gap
        if left_of(cs) >= need:
            pick = (cs, pad, label)
            break
    if pick is None:
        pick = (chips(["new"], False), False, "")
    cs, pad, label = pick
    left = max(0, left_of(cs))
    out = c["row"] + (" " if left else "")
    field_w = left - 2                             # between column 0 and the gap before the chips
    fills = []                                     # (first col, cells, fill) for _row_pads
    if field_w > 0:
        if typing is not None and field_w >= 4:
            out += _field_text(typing, label, field_w, c)
            fills.append((1, field_w, "input"))
        else:
            words = f" {label}" if label else ""
            out += (c["pressed"] if pressed == "search" else c["field"]) + words + " " * (field_w - _cells(words))
            fills.append((1, field_w, "pressed" if pressed == "search" else "field"))
        out += c["row"] + " "
    elif left > 1:
        out += " " * (left - 1)
    cols, col = [], left
    for i, (n, t) in enumerate(cs):
        if i:
            out += c["row"] + " "
            col += 1
        glyph = col + (1 if pad else 0)
        cols.append([glyph - 1, glyph, n])
        kind = "pressed" if pressed == n or (n == "voice" and voice == "listening") else "warn" if n == "waiting" else "chip"
        out += c[kind] + t
        fills.append((col, _cells(t), kind))
        col += _cells(t)
    out += c["row"] + " " * max(0, width - col)
    for i in range(len(cols) - 1):
        cols[i][1] = cols[i + 1][0] - 1
    cols[-1][1] = width
    if tall and "rgb" in c:
        out = _row_pads(width, fills, c["rgb"], "▄") + "\n" + out + "\n" + _row_pads(width, fills, c["rgb"], "▀")
    return out, [(0, cols[0][0] - 1, "search")] + [tuple(x) for x in cols]


def _field_text(typing: str, label: str, field_w: int, c: dict) -> str:
    """The field while you type in it, `field_w` cells: the end of what you typed (the start is
    cut with …) and a caret after it; with nothing typed yet, the caret and the field's words in a
    quieter shade."""
    room = field_w - 2                             # a cell of margin, then the text, then the caret
    on, off = c.get("focus", ""), c.get("focus_off", "")   # the accent line across the field
    if not typing:
        hint = label if _cells(label) <= room else ""
        # (the words in italics too, so they don't read as typed: on the light theme the quieter
        # shade can't be much quieter and stay 4.5:1)
        return (on + c["input"] + " " + c["caret"] + " " + c["input_hint"] + "\x1b[3m" + hint + "\x1b[23m"
                + " " * (room - _cells(hint)) + off)
    shown = typing if _cells(typing) <= room else "…" + typing[-(room - 1):]
    while _cells(shown) > room:                    # wide letters: drop more from the start
        shown = "…" + shown[2:]
    return on + c["input"] + " " + shown + c["caret"] + " " + c["input"] + " " * (room - _cells(shown)) + off


def _row_pads(width: int, fills, rgb: dict, half: str) -> str:
    """One row of half blocks (▄ above the buttons, ▀ under them) in each button's fill, on the
    row's colour, so each button looks about two rows high and its text sits in the middle."""
    out, last = "", None
    for col in range(width):
        f = next((k for c0, n, k in fills if c0 <= col < c0 + n), None)
        if f != last:
            out += _sgr_bg(rgb["row"]) + (_sgr_fg(rgb[f]) if f else _sgr_fg(rgb["row"]))
            last = f
        out += half if f else " "
    return out


def _search_row(width=None, wid=None, tall=False) -> str:
    """The row's text (kitty draws it as is), and where its buttons are. Called without arguments
    by the "+ New tab" patch (which may be an older load's), then again by _fit_vertical with the
    sidebar's real width. `tall`: kitty lets a tab's title have 3 lines (tab_title_max_lines), so
    the buttons get a half row above and below (_row_pads)."""
    if not _buttons_on():
        return ""
    held = _pressed.get(wid) if wid is not None else None
    pressed = held[1][1] if held and held[1][0] == "button" else None
    typing = _field.get("text") if _field and (wid is None or _field.get("os") == wid) else None
    text, cols = _row_layout(width or ROW_WIDTH, _cat.get("blocked", 0), pressed, typing=typing, tall=tall,
                             voice=_voice["shown"])
    _buttons["cols"] = cols
    if wid is not None:
        _buttons.setdefault("cols_by", {})[wid] = cols
        _buttons.setdefault("tall_by", {})[wid] = bool(tall)
    return text

def _cols_for(wid) -> list:
    """The search row's buttons as last drawn in this kitty window."""
    return _buttons.get("cols_by", {}).get(wid) or _buttons.get("cols", ())


def _cat_cols_for(wid):
    """(first col, last col) of the cat at the end of "+ New tab" as last drawn in this kitty
    window, or None (hidden with kitty-cat off, or no room for it)."""
    by = _buttons.get("cat_by", {})
    return by[wid] if wid in by else _buttons.get("cat")


_clicking = {"on": False}


def _run(name: str) -> None:
    """Run a button's action. Quests teach the keys, so a click doesn't earn their badge."""
    _clicking["on"] = True
    try:
        get_boss().combine(ACTIONS[name])
    except Exception:
        pass
    finally:
        _clicking["on"] = False


# ---- What a tab's marks mean: a tooltip on right-click ---------------------------------------------
# kitty 0.51 tells Python nothing while the pointer only moves over the sidebar (mouse.c,
# handle_tab_bar_mouse: "dont report motion events ... except while dragging a tab or selecting
# text"), has no call for the pointer's position over it, and the one way to get every move
# (redirect_mouse_handling) takes all clicks away from kitty too. So there is no hover: a
# right-click on a tab (kitty does nothing with that) shows what that tab's marks mean, in plain
# words, over the rows below it (above it when those run into the cat: Nine's picture is drawn over
# the sidebar's cells, so the tooltip keeps off her rows, _tip_spot); any click or key, another tab
# or TIP_SECONDS put it away.
TIP_SECONDS = 12.0
AGENT_NAMES = {"✳": "Claude", "π": "omp", "oc": "opencode", "cx": "Codex", "gm": "Gemini", "ai": "aider",
               "dv": "Devin", "cu": "Cursor's agent", "go": "goose", "am": "Amp"}
_tip: dict = {}              # while shown: os (kitty window id), tab (id), at (when)


def _tip_lines(info: dict) -> list:
    """[(mark, words)] for what a tab's row shows (_shown_marks), only the marks it has."""
    who = AGENT_NAMES.get(info.get("agent") or "", "")
    base = (info.get("kind") or "").partition("-")[0]
    icon = info.get("icon") or ""
    out = []
    n = str(info.get("number") or "")
    if n:
        out.append((n, f"tab number: Alt+{n} jumps here" if n.isdigit() and 1 <= int(n) <= 9 else "tab number"))
    if base == "working":
        out.append((icon or "◐", f"working: {who} is busy" if who else "working: a command is running"))
    elif base == "blocked":
        out.append(("⚠", f"needs you: {who} is waiting for your answer" if who else "needs you: it is waiting for you"))
    elif base == "error":
        out.append(("✗", "failed: it stopped with an error"))
    elif base in ("done", "sparkle"):
        out.append(("✓", "finished: done since you last looked"))
    elif base == "paused":
        out.append(("‖", "paused"))
    elif icon in ACTIVITY_DOTS:
        out.append(("•", "new output since you last looked"))
    if info.get("extra"):
        out.append((info["extra"], "how far it has got"))
    if info.get("bell"):
        out.append(("🔔", "it rang the bell"))
    if info.get("agent"):
        out.append((info["agent"], f"{who or 'an AI agent'} runs here"))
    if info.get("folder"):
        out.append(("", f"{info['folder']}: its folder"))
    if info.get("branch"):
        out.append(("⌥", f"git branch {info['branch']} (not main)"))
    if info.get("took"):
        state = {"working": "working", "blocked": "waiting", "error": "failed", "done": "finished",
                 "sparkle": "finished"}.get(base, "like this")
        out.append((info["took"], f"how long it has been {state}" if state not in ("failed", "finished")
                    else f"since it {state}"))
    if info.get("tint"):
        out.append((STRIPE, f"{info['tint']}: the colour you gave it"))
    return out


def _tint_rows(width: int, now: str) -> list:
    """The tooltip's colour picker: lines of [(SGR, text, colour name or None)], each filling `width`
    cells. A dot per colour (✓ on the one the tab has) and ○ for no colour, three cells each to click,
    on the tabs' own background, so each dot looks as it will on the tab. (The first line is their
    label; the tooltip draws that one in its own colours: _tip_draw.)"""
    t = _theme()
    card, fg = t["inactive_tab_background"], t["inactive_tab_foreground"]
    base = _sgr_bg(card)
    plain = base + _sgr_fg(_away_from(fg, card, 4.5) if _contrast(fg, card) < 4.5 else fg)
    dots = [(base + _sgr_fg(_tint_rgb(n)), " ✓ " if n == now else " ● ", n) for n in TINTS] + [(plain, " ○ ", "")]
    label = next((w for w in ("Colour: click one (○ none)", "Colour (○ none)", "Colour") if _cells(w) < width), "")
    rows = [[(plain, " " + label, None)]]
    each = max(1, width // 3)
    rows += [dots[i:i + each] for i in range(0, len(dots), each)]
    return [r + [(plain, " " * max(0, width - sum(_cells(x[1]) for x in r)), None)] for r in rows]


def _tip_rows(info: dict, width: int) -> list:
    """The tooltip's lines, each `width` cells: "mark  words", words wrapped under themselves."""
    rows = []
    for mark, words in _tip_lines(info):
        lead = mark + " " * max(0, 4 - _cells(mark))
        if _cells(lead) > 6:
            lead = mark + " "
        room = max(6, width - 1 - _cells(lead))
        line, first = "", True
        for w in words.split():
            if line and _cells(line) + 1 + _cells(w) > room:
                rows.append((" " + (lead if first else " " * _cells(lead)) + line))
                line, first = "", False
            w = _fit(w, room)
            line = f"{line} {w}" if line else w
        rows.append((" " + (lead if first else " " * _cells(lead)) + line))
    return [_fit(r, width) for r in rows]


def _tip_colours() -> tuple:
    """(SGR for the words, SGR for the quiet last line): the theme's text colour as the fill and
    its background as the words, like a tooltip (4.5:1 at least)."""
    t = _theme()
    paper, ink = t["foreground"], t["background"]
    if _contrast(ink, paper) < 4.5:
        ink = max(((0, 0, 0), (255, 255, 255)), key=lambda c: _contrast(c, paper))
    return _sgr_bg(paper) + _sgr_fg(ink), _sgr_bg(paper) + _sgr_fg(_quiet(ink, paper, QUIET_TEXT))


def _box_draw(kt, s, top: int, lines: list, width: int) -> None:
    """Draw a popup over the sidebar's cells (the tab tooltip, the cat's menu): each line is
    [(SGR, text)], padded in its last colour to `width` cells and on to the sidebar's last column
    (so the row under it doesn't show at the edge), from row `top` down."""
    width = max(width, int(getattr(s, "columns", width) or width))
    for i, parts in enumerate(lines):
        row = top + i
        if not 0 <= row < s.lines:
            continue
        s.cursor.x, s.cursor.y = 0, row
        try:
            s.cursor.reset_display_attrs()
        except Exception:
            pass
        used = sum(_cells(text) for _, text in parts)
        kt.draw_attributed_string("".join(sgr + text for sgr, text in parts) + " " * max(0, width - used), s)


def _tip_show(tm, tab_id) -> None:
    _menu_hide()                                    # one popup at a time
    _tip.clear()
    _tip.update(os=tm.os_window_id, tab=tab_id, at=time.monotonic())
    _redraw(tm)


_tip_note = {"text": None, "written": None}   # tip.txt waiting to be written (by the timer)


def _tip_hide() -> None:
    if _tip:
        _tip.clear()
        _redraw()
        _tip_note["text"] = "tab: none\n"


def _tip_tick(now: float) -> None:
    """From the sidebar's timer: away after TIP_SECONDS, or once its tab is gone."""
    if _tip and (now - _tip.get("at", 0.0) > TIP_SECONDS or _tip["tab"] not in _shown_marks):
        _tip_hide()
    note = _tip_note["text"]
    if note is not None and note != _tip_note["written"]:     # never from a redraw: no file I/O there
        try:
            _write_atomic(os.path.join(QUEST_DIR, "tip.txt"), note)
            _tip_note["written"] = note
            if _tip_note["text"] == note:
                _tip_note["text"] = None
        except Exception:
            pass                                    # (kept: written at the next tick)


def _tip_cat_rows(bar):
    """The (first, last) sidebar rows the cat's pictures are drawn over, which the tooltip keeps off
    (kitty draws pictures over the cells, so she would hide its words); [] with no cat. On the floor:
    the whole floor (she walks along it, and comes back to it from a tab, without the sidebar being
    drawn again) and, when she's up at a tab, her rows there too; small: her rows at the end of
    "+ New tab"."""
    st = getattr(bar, "_vye_cat", None)
    g = st.get("geom") if isinstance(st, dict) else None
    if g is None or st.get("mode") not in DRAWN:
        return []
    ch = max(1, int(g["ch"]))
    if st["mode"] == "floor":
        floor = (int(g["floor_y"] // ch), int(g["lines"]) - 1)
        y = st.get("y")
        y = float(g["floor_y"] if y is None else y)                  # (0 is the sidebar's top, not "unknown")
        her = (int(y // ch), int((y + _cat_px(st) - 1) // ch))
        return [floor] if her[0] >= floor[0] else [her, floor]
    top = int((st.get("y") or 0) // ch)
    return [(top, top + int(g["rows"]) - 1)]


def _tip_spot(n: int, start: int, end: int, lines: int, keep=()) -> int:
    """The first row of a tooltip n rows tall for the tab on rows start..end of a sidebar `lines`
    rows tall: below the tab, else above it, never over the rows in `keep` ((first, last) ranges:
    the cat's, _tip_cat_rows) when it can help it; with no room either side, the clear spot next to
    one of those ranges nearest the tab; with none, above its tab (over it, as with no room at all)."""
    keep = [keep] if keep and isinstance(keep[0], int) else list(keep or ())
    def clear(top):
        return (0 <= top and top + n <= lines
                and all(top + n - 1 < first or top > last for first, last in keep))
    for top in (end + 1, start - n):
        if clear(top):
            return top
    near = [top for first, last in keep for top in (first - n, last + 1) if clear(top)]
    if near:
        return min(near, key=lambda top: abs(top - start))
    return max(0, start - n)


def _tip_draw(bar) -> None:
    """Draw the tooltip over the sidebar's rows below its tab (above it when there's no room, or the
    cat's rows are there: _tip_spot), after kitty laid the sidebar out. What it says goes to tip.txt
    in the state folder (for check.sh), written by the timer (_tip_tick), never here: this runs while
    kitty draws."""
    if not _tip or _tip.get("os") != getattr(bar, "os_window_id", None):
        return
    try:
        import kitty.tab_bar as kt
        ext = next((e for e in bar.tab_extents if e.tab_id == _tip["tab"]), None)
        info = _shown_marks.get(_tip["tab"])
        if ext is None or info is None:
            return
        s = bar.screen
        width = int(s.columns) - 1
        rows = _tip_rows(info, width) + [" " + _fit("click anywhere to close", width - 1)]
        rows = [""] + rows                          # a blank line on top: room around the words
        picks = _tint_rows(width, info.get("tint") or "")
        if len(rows) + len(picks) > s.lines:
            picks = []                              # a very short window: the words come first
        tall = len(rows) + len(picks)
        keep = _tip_cat_rows(bar)
        top = _tip_spot(tall, ext.y.start, ext.y.end, s.lines, keep)
        # never half a tab left showing at its edges: a tab it covers one line of, it covers whole
        # (blank lines in its own colour), unless that would run off the sidebar or over the cat
        free = lambda first, last: 0 <= first and last < s.lines and all(last < a or first > b for a, b in keep)
        under = next((e.y.end - (top + tall - 1) for e in bar.tab_extents if e.y.start <= top + tall - 1 < e.y.end), 0)
        over = next((top - e.y.start for e in bar.tab_extents if e.y.start < top <= e.y.end), 0)
        under = under if free(top + tall, top + tall - 1 + under) else 0
        over = over if free(top - over, top - 1) else 0
        top, tall = top - over, tall + over + under
        words, quiet = _tip_colours()
        # the words, then the colours (their label in the tooltip's colours, the dots on the tabs' own,
        # so each looks as it will on the tab), and the way out last
        lines = [[(words, "")]] * over + [[(words, text)] for text in rows[:-1]]
        lines += [[(words if i == 0 else sgr, text) for sgr, text, _ in r] for i, r in enumerate(picks)]
        lines += [[(quiet, rows[-1])]] + [[(words, "")]] * under
        _box_draw(kt, s, top, lines, width)
        _tip["rows"] = (top, top + tall - 1)
        spots = _tip["spots"] = []                  # (row, first column, last column, colour name)
        for i, r in enumerate(picks):
            col = 0
            for _, text, name in r:
                if name is not None:
                    spots.append((top + over + len(rows) - 1 + i, col, col + _cells(text) - 1, name))
                col += _cells(text)
        note = f"tab: {info.get('number')}\nrows: {top} {top + tall - 1}\n"
        note += "".join(f"pick {name or 'none'}: {c0 + 1} {row}\n" for row, c0, _, name in spots)   # column, row
        note += "\n".join(r.strip() for r in rows[1:]) + "\n"
        atm = get_boss().active_tab_manager
        if atm is None or atm.os_window_id == bar.os_window_id:
            _tip_note["text"] = note                # the timer writes it (_tip_tick): no I/O while drawing
    except Exception:
        pass


# ---- The cat's menu: a right-click on Nine --------------------------------------------------------
# A right-click on the cat (drawn, or its face at the end of "+ New tab") opens a small menu next to
# it, drawn like the tab tooltip (_box_draw, _tip_colours): above the cat on the floor, else below it
# (above when there's more room there), never over its rows. Its options are the cat's own settings,
# written with settings.py's functions (the same files kitty-cat and the settings list use), each
# showing its value now (✓): Say something (the left-click's bubble), Talks, Meows, Eyes follow mouse,
# Size, Nine is she / he, Hide Nine, All cat settings… (the ⚙ list). A left-click on an option does it
# and closes the menu. Esc, a click anywhere else, another kitty window or MENU_SECONDS without a key
# close it without doing anything. While it's open the key hook (_patch_field_keys) hands it the keys:
# ↑/↓ choose a line, ←/→ a value on it, Enter or Space do it; a kitty shortcut still runs (and closes
# the menu); any other key closes it and is dropped, never typed into the terminal. While it's open
# the cat stays where it is and keeps its news (a tab that needs you…) until the menu closes. A
# short sidebar leaves out the blank line, the hint, the note, then the options you need least;
# a narrow one puts the values on a line of their own.
MENU_SECONDS = 20.0
MENU_DROP = ("say", "eyes", "gender", "sounds", "talk", "hide", "size")   # left out first when rows are short
_menu: dict = {}             # while open: os (kitty window id), at, entries, sel, keys, mode, drawn
_menu_note = {"text": None, "written": None}  # menu.txt waiting to be written (by the timer)


def _settings_mod():
    """settings.py (next to this file): its readers and writers of the switch files."""
    return _load("ninelives_settings", "settings.py")


def _menu_entries() -> list:
    """The menu's options, with each setting's value now (read once, when the menu opens)."""
    out = [{"id": "say", "label": "Say something"}]
    sp = _settings_mod()
    if sp is None:
        return out
    c = CONFIG_DIR
    on_off = ((True, "on"), (False, "off"))
    he = sp.cat_gender(c) == "he"
    out += [
        {"id": "talk", "label": "Talks", "now": sp.talk(c),
         "choices": (("on", "on"), ("events only", "events"), ("off", "off"))},
        {"id": "sounds", "label": "Meows", "now": sp.is_on("catsounds", c), "choices": on_off},
        {"id": "eyes", "label": "Eyes follow mouse", "short": "Eyes", "now": sp.is_on("cateyes", c),
         "choices": on_off},
        {"id": "size", "label": "Size", "now": sp.cat_size(c),
         "choices": (("small", "small"), ("medium", "medium"), ("large", "large"))},
        {"id": "gender", "label": "Nine is", "now": "he" if he else "she", "choices": (("she", "she"), ("he", "he"))},
        {"id": "hide", "label": "Hide Nine", "note": f"⚙ or kitty-cat on brings {'him' if he else 'her'} back"},
        {"id": "settings", "label": "All cat settings…", "short": "Settings…"},
    ]
    return out


def _wrap_words(text: str, room: int) -> list:
    out, line = [], ""
    for w in text.split():
        w = _fit(w, room)
        if line and _cells(line) + 1 + _cells(w) > room:
            out.append(line)
            line = w
        else:
            line = f"{line} {w}" if line else w
    return out + [line] if line else out


def _menu_lines(entries, keep, width: int, short: bool, blank: bool, hint: str, note: bool) -> list:
    """The menu's lines, each [(style, text, key)] filling `width` cells; key: what a click there
    does, (entry id, value), (entry id, None) for the line itself, None for nothing."""
    lines = []

    def pad(text):
        return text + " " * max(0, width - _cells(text))
    if blank:
        lines.append([("words", " " * width, None)])
    for i in keep:
        e = entries[i]
        label = e.get("short", e["label"]) if short or _cells(e["label"]) > width - 2 else e["label"]
        head = " " + _fit(label, max(1, width - 2))
        if "choices" not in e:
            lines.append([("words", pad(head), (e["id"], None))])
            if note and e.get("note") and width >= 12:     # (too narrow: no room for its words)
                lines += [[("quiet", pad("   " + part), None)] for part in _wrap_words(e["note"], max(4, width - 4))]
            continue
        chips = [(("✓" if v == e["now"] else " ") + _fit(w, max(1, width - 3)), v) for v, w in e["choices"]]
        room = width - 1                          # a cell kept clear on the right, as on the left
        size = sum(_cells(c) for c, _ in chips) + len(chips) - 1
        groups, cur = [], []
        if _cells(head) + 1 + size <= room:
            groups.append(chips)
        else:
            lines.append([("words", pad(head), (e["id"], None))])
            for chip in chips:                    # the values on lines of their own, right-aligned
                if cur and sum(_cells(c) for c, _ in cur) + len(cur) + _cells(chip[0]) > room - 1:
                    groups.append(cur)
                    cur = []
                cur.append(chip)
            groups.append(cur)
            head = ""
        for g in groups:
            if not g:
                continue
            used = sum(_cells(c) for c, _ in g) + len(g) - 1
            segs = [("words", head + " " * max(1 if head else 0, room - _cells(head) - used), (e["id"], None) if head else None)]
            for n, (chip, v) in enumerate(g):
                if n:
                    segs.append(("words", " ", None))
                segs.append(("now" if v == e["now"] else "words", chip, (e["id"], v)))
            used_all = sum(_cells(t) for _, t, _ in segs)
            segs.append(("words", " " * max(0, width - used_all), None))
            lines.append(segs)
            head = ""
    if hint:
        hint = next((h for h in hint.split("|") if _cells(h) <= width - 2), hint.split("|")[-1])
        lines.append([("quiet", pad(" " + _fit(hint, max(1, width - 2))), None)])
    return lines


def _menu_layout(entries, width: int, room: int, keys: bool = True) -> tuple:
    """(lines, shown): the menu fitted to `room` rows of `width` cells, and which entries it shows.
    A short sidebar leaves out the blank line, the hint, short labels come next, then the note,
    then options (MENU_DROP); All cat settings… stays (it has them all)."""
    hint = "Esc or click away to close|Esc closes" if keys else "click away to close|click to close"
    every = list(range(len(entries)))
    lines = []
    for short, blank, hint_, note in ((False, True, hint, True), (False, False, hint, True), (False, False, "", True),
                                      (True, False, "", True), (True, False, "", False)):
        lines = _menu_lines(entries, every, width, short, blank, hint_, note)
        if len(lines) <= room:
            return lines, every
    keep = every
    for eid in MENU_DROP:
        keep = [i for i in keep if entries[i]["id"] != eid]
        lines = _menu_lines(entries, keep, width, True, False, "", False)
        if len(lines) <= room:
            return lines, keep
    return lines[:max(0, room)], keep


def _menu_colours() -> dict:
    """SGR for the menu: the tooltip's (the theme's text colour as the fill, its background as the
    words), and the accent pair for the line or value the keys are on (4.5:1 at least)."""
    words, quiet = _tip_colours()
    t = _theme()
    fill, ink = t["active_tab_background"], t["active_tab_foreground"]
    if _contrast(ink, fill) < 4.5:
        ink = max(((0, 0, 0), (255, 255, 255)), key=lambda c: _contrast(c, fill))
    plain, bold = "\x1b[22m", "\x1b[1m"           # the value it has now: ✓ and bold
    focus = _sgr_bg(fill) + _sgr_fg(ink)
    return {"words": plain + words, "quiet": plain + quiet, "now": bold + words, "focus": plain + focus,
            "focus now": bold + focus}


def _tm_for(os_id):
    try:
        return next((m for m in get_boss().all_tab_managers if m.os_window_id == os_id), None)
    except Exception:
        return None


def _menu_show(tm) -> bool:
    """A right-click on the cat: open its menu (its bubble and the tooltip go). False if it can't."""
    try:
        st = _cat_state(tm.tab_bar)
        if _cat_hidden() or st.get("mode") in (None, "off"):
            return False
        entries = _menu_entries()
        _tip_hide()
        _field_cancel()
        if st.get("bubble") is not None:
            _bubble_close(tm, st)
        _menu.clear()
        _menu.update(os=tm.os_window_id, at=time.monotonic(), entries=entries, sel=None, keys=_field_patched(),
                     mode=st.get("mode"), drawn=None)
        _redraw(tm)
        return True
    except Exception:
        _menu.clear()
        return False


def _menu_hide() -> None:
    if _menu:
        _menu.clear()
        _redraw()
        _menu_note["text"] = "menu: closed\n"


def _menu_ours(boss) -> bool:
    """The menu's kitty window still has the focus (else it closes: keys are never held for long)."""
    try:
        from kitty.fast_data_types import current_focused_os_window_id
        if current_focused_os_window_id() != _menu.get("os"):
            return False
    except ImportError:
        pass
    return _tm_for(_menu.get("os")) is not None


def _menu_tick(now: float) -> None:
    """From the sidebar's timer: close after MENU_SECONDS without a key, when another kitty window
    has the focus, or the cat went (hidden, a new place: the text face, the floor, its bubble
    opened); put it where the cat is now if that moved. Writes menu.txt (never from a redraw)."""
    if _menu:
        tm = _tm_for(_menu.get("os"))
        st = getattr(getattr(tm, "tab_bar", None), "_vye_cat", None) if tm is not None else None
        if (now - _menu.get("at", 0.0) > MENU_SECONDS or tm is None or not _menu_ours(get_boss())
                or _cat_hidden() or not isinstance(st, dict) or st.get("mode") != _menu.get("mode")
                or st.get("bubble") is not None):
            _menu_hide()
        else:
            d = _menu.get("drawn")
            try:
                anchor = _cat_anchor(tm.tab_bar, st, here=True)
            except Exception:
                anchor = None
            if d is None or d.get("anchor") != anchor:
                _redraw(tm)
    note = _menu_note["text"]
    if note is not None and note != _menu_note["written"]:
        try:
            _write_atomic(os.path.join(QUEST_DIR, "menu.txt"), note)
            _menu_note["written"] = note
            if _menu_note["text"] == note:
                _menu_note["text"] = None
        except Exception:
            pass                                    # (kept: written at the next tick)


def _menu_draw(bar) -> None:
    """Draw the menu next to the cat, after kitty laid the sidebar out (and the cat settled): above
    the cat on the floor; else below it, or above when only that side fits it (or has more room).
    Never over the cat's rows. What it shows goes to menu.txt (for check.sh), written by the timer."""
    if not _menu or _menu.get("os") != getattr(bar, "os_window_id", None):
        return
    _menu["drawn"] = None
    try:
        import kitty.tab_bar as kt
        st = getattr(bar, "_vye_cat", None)
        if not isinstance(st, dict) or st.get("mode") in (None, "off"):
            return
        anchor = _cat_anchor(bar, st, here=True)
        s = bar.screen
        width = int(s.columns)                      # (all of it: a cell kept clear on each side)
        if anchor is None or width < 4:
            return
        top_row, bottom_row, _ = anchor
        above, below = max(0, top_row), max(0, s.lines - 1 - bottom_row)
        entries, keys = _menu["entries"], _menu.get("keys", True)
        full = len(_menu_layout(entries, width, 10 ** 6, keys)[0])
        if st.get("mode") == "floor" and st.get("spot") == "floor":
            up = True
        elif below >= full or above >= full:
            up = below < full
        else:
            up = above > below
        room = above if up else below
        if room < 1:
            return
        lines, shown = _menu_layout(entries, width, room, keys)
        top = top_row - len(lines) if up else bottom_row + 1
        c = _menu_colours()
        sel = _menu.get("sel")
        out, regions = [], []
        for i, segs in enumerate(lines):
            col, parts = 0, []
            for style, text, key in segs:
                if key is not None and key == sel:
                    style = "focus now" if style == "now" else "focus"
                parts.append((c[style], text))
                if key is not None:
                    regions.append((top + i, col, col + _cells(text) - 1, key))
                col += _cells(text)
            out.append(parts)
        _box_draw(kt, s, top, out, width)
        drawn = {k for *_, k in regions}
        if sel is not None and sel not in drawn:
            _menu["sel"] = sel = None                   # its line isn't shown now: Enter can't do it
        shown = [i for i in shown if any(k[0] == entries[i]["id"] for k in drawn)]
        _menu["drawn"] = {"top": top, "bottom": top + len(lines) - 1, "regions": regions, "shown": shown,
                          "anchor": anchor}
        g, cw, ch = bar.window_geometry, bar.cell_width, bar.cell_height
        words = {(e["id"], v): w for e in entries for v, w in e.get("choices", ())}
        note = f"menu: open {'above' if up else 'below'}\nrows: {top} {top + len(lines) - 1}\ncat rows: {top_row} {bottom_row}\n"
        note += "sel: " + (sel[0] + (" " + words[sel] if sel in words else "") if sel else "-") + "\n"
        note +="".join("| " + "".join(t for _, t, _ in segs).rstrip() + "\n" for segs in lines)
        seen = set()
        for row, c0, c1, key in regions:
            name = key[0] + (" " + words[key] if key[1] is not None else "")
            if name not in seen:
                seen.add(name)
                note += f"click {name}: {g.left + ((c0 + c1 + 1) * cw) // 2} {g.top + row * ch + ch // 2}\n"
        atm = get_boss().active_tab_manager
        if atm is None or atm.os_window_id == bar.os_window_id:
            _menu_note["text"] = note               # the timer writes it (_menu_tick): no I/O while drawing
    except Exception:
        pass


def _menu_hit(tm, x, y):
    """None when (x, y) isn't on the menu; else ("menu", what a click there does, or None)."""
    d = _menu.get("drawn")
    if not d or _menu.get("os") != tm.os_window_id:
        return None
    try:
        bar = tm.tab_bar
        g = bar.window_geometry
        if not (g.left <= x < g.right and g.top <= y < g.bottom):
            return None
        row, col = int((y - g.top) // bar.cell_height), int((x - g.left) // bar.cell_width)
        if not d["top"] <= row <= d["bottom"]:
            return None
        return ("menu", next((k for r, c0, c1, k in d["regions"] if r == row and c0 <= col <= c1), None))
    except Exception:
        return None


def _menu_do(tm, key) -> None:
    """An option chosen: the menu closes and it's done. (id, value) sets that value; (id, None) on a
    setting's line takes its next value."""
    eid, val = key
    entry = next((e for e in _menu.get("entries", ()) if e["id"] == eid), None)
    _menu_hide()
    if entry is None:
        return
    if eid == "say":
        _cat_clicked(tm)
        return
    if eid == "settings":
        _run("settings")
        return
    if val is None and entry.get("choices"):
        vals = [v for v, _ in entry["choices"]]
        val = vals[(vals.index(entry["now"]) + 1) % len(vals)] if entry["now"] in vals else vals[0]
    sp = _settings_mod()
    if sp is None:
        return
    try:
        c = CONFIG_DIR
        if eid == "talk":
            sp.set_talk(c, val)
        elif eid == "sounds":
            sp.set_on("catsounds", c, bool(val))
        elif eid == "eyes":
            sp.set_on("cateyes", c, bool(val))
        elif eid == "size":
            sp.set_cat_size(c, val)
        elif eid == "gender":
            sp.set_cat_gender(c, val)
        elif eid == "hide":
            sp.set_on("cat", c, False)
    except Exception:
        return
    _cat_prefs["at"] = -1e7                         # look at the files now, not in a second
    try:
        if _cat_prefs_check(time.monotonic()):
            for m in get_boss().all_tab_managers:
                m.mark_tab_bar_dirty()
    except Exception:
        pass
    _redraw()


def _menu_keys_order() -> list:
    """The entries the keys move through: the ones drawn (all of them before the first draw)."""
    d = _menu.get("drawn")
    entries = _menu.get("entries", [])
    return [entries[i] for i in (d["shown"] if d else range(len(entries)))]


def _menu_move(step: int) -> None:
    order = _menu_keys_order()
    if not order:
        return
    sel = _menu.get("sel")
    i = next((n for n, e in enumerate(order) if sel and e["id"] == sel[0]), None)
    i = (0 if step > 0 else len(order) - 1) if i is None else (i + step) % len(order)
    e = order[i]
    _menu["sel"] = (e["id"], e["now"] if e.get("choices") else None)


def _menu_side(step: int) -> None:
    sel = _menu.get("sel")
    e = next((e for e in _menu.get("entries", ()) if sel and e["id"] == sel[0]), None)
    if e is None or not e.get("choices"):
        return
    vals = [v for v, _ in e["choices"]]
    i = vals.index(sel[1]) if sel[1] in vals else 0
    _menu["sel"] = (e["id"], vals[max(0, min(len(vals) - 1, i + step))])


def _menu_key(boss, ev, orig):
    """A key while the menu is open (from _field_key): True when the menu took it (the window never
    sees it), None to let kitty have it (the menu closed: another kitty window has the focus)."""
    try:
        if not _menu_ours(boss):
            _menu_hide()
            return None
        from kitty import fast_data_types as fdt
        key = ev.key
        if fdt.is_modifier_key(key):
            return True                              # Shift, Ctrl … alone: wait for the key
        mods = ev.mods & (fdt.GLFW_MOD_CONTROL | fdt.GLFW_MOD_ALT | fdt.GLFW_MOD_SUPER
                          | getattr(fdt, "GLFW_MOD_HYPER", 0) | getattr(fdt, "GLFW_MOD_META", 0))
        plain = not mods and not ev.mods & fdt.GLFW_MOD_SHIFT
        _menu["at"] = time.monotonic()
        moves = {getattr(fdt, "GLFW_FKEY_UP", None): ("v", -1), getattr(fdt, "GLFW_FKEY_DOWN", None): ("v", 1),
                 getattr(fdt, "GLFW_FKEY_LEFT", None): ("h", -1), getattr(fdt, "GLFW_FKEY_RIGHT", None): ("h", 1)}
        moves.pop(None, None)
        if plain and key == fdt.GLFW_FKEY_ESCAPE:
            _menu_hide()
            _swallow["key"] = key
        elif plain and key in moves:
            how, step = moves[key]
            (_menu_move if how == "v" else _menu_side)(step)
            _redraw()
        elif plain and key in (fdt.GLFW_FKEY_ENTER, fdt.GLFW_FKEY_KP_ENTER, ord(" ")):
            sel = _menu.get("sel")
            tm = _tm_for(_menu.get("os"))
            d = _menu.get("drawn")
            _swallow["key"] = key                   # (its repeats, held down, never reach the terminal)
            if sel is None or tm is None or (d is not None and sel not in {k for *_, k in d["regions"]}):
                _menu_hide()
            else:
                _menu_do(tm, sel)
        else:
            # any other key closes the menu: a kitty shortcut (Ctrl+Tab, F1 …) still runs; one that
            # would write to the terminal (send_text, a paste…) or a key that isn't a shortcut (typing)
            # is dropped, its repeats too
            action = _shortcut_action(boss, ev)
            words = set(re.findall(r"[a-z_]+", action or ""))
            _menu_hide()
            if action and not words & (FIELD_DROP | FIELD_PASTE):
                orig(ev)
            else:
                _swallow["key"] = key
        return True
    except Exception:
        _menu_hide()
        return None


# ---- Typing in the search field ----------------------------------------------------------------
# A click on the field turns it into an input: what you type shows in the field (with a caret), and
# Enter opens the search box (tab-finder.py search) with it already typed in, so its matches are
# filtered at once (Enter on an empty field opens it as before). Esc, Ctrl+C, a click anywhere else,
# another tab, another window or FIELD_IDLE seconds without a key put the button back.
# kitty's tab bar has no keyboard focus: keys go to the active window. kitty hands every key press to
# Boss.dispatch_possible_special_key before the window (keys.c, on_key_input: a True answer means the
# key was used and the window never gets it, nor its release), so while the field is on, that patch
# (_patch_field_keys) gives the keys to _field_key, which takes them all: typed letters go into the
# field; a kitty shortcut (Ctrl/Alt/Super + a key) still runs, and puts the button back; anything
# else is dropped, never passed on to the terminal underneath (a Claude prompt). A click in a
# terminal window reaches Window.on_mouse_event (mouse.c, dispatch_mouse_event), where
# _patch_field_mouse puts the button back. Without those patches (a kitty that renamed them) or
# without tab-finder.py, a click opens the search box as before.
FIELD_IDLE = 30.0            # seconds without a key: the field gives up
FIELD_MAX = 80               # characters kept
FIELD_ENV = "NINELIVES_FINDER_QUERY"      # tab-finder.py search starts with this query (%-encoded)
_field: dict = {}            # while typing: os (kitty window id), tab, win (ids), text, at (last key)


def _field_patched() -> bool:
    """The key patch is in (this kitty process), so typed keys can't reach the terminal."""
    try:
        import kitty.boss as kb
        return bool(getattr(getattr(kb.Boss, "dispatch_possible_special_key", None), "_vye_patched", False))
    except Exception:
        return False


def _field_start(tm) -> bool:
    """A click on the field: start typing in it. False when it can't (the old click then opens the
    search box): no key patch, no tab-finder.py, no window to come back to, or no room to type."""
    try:
        if not _field_patched() or not os.path.exists(os.path.join(CONFIG_DIR, "tab-finder.py")):
            return False
        tab = tm.active_tab
        win = tab.active_window if tab is not None else None
        if win is None:
            return False
        cols = _cols_for(tm.os_window_id)
        search = next((c for c in cols if c[2] == "search"), None)
        if search is None or search[1] - search[0] < 5:
            return False                            # a narrow sidebar: no room for a caret and words
        _field.clear()
        _field.update(os=tm.os_window_id, tab=tab.id, win=win.id, text="", at=time.monotonic())
        _redraw(tm)
        return True
    except Exception:
        _field.clear()
        return False


def _field_cancel() -> None:
    """Put the button back (no-op when not typing)."""
    if _field:
        _field.clear()
        _redraw()


def _field_ours(boss, now: float) -> bool:
    """Still typing where it started: the same kitty window has the focus, on the same tab and
    window, and a key came in the last FIELD_IDLE seconds."""
    if not _field or now - _field.get("at", 0.0) > FIELD_IDLE:
        return False
    try:
        from kitty.fast_data_types import current_focused_os_window_id
        if current_focused_os_window_id() != _field["os"]:
            return False
    except ImportError:
        pass
    tm = boss.os_window_map.get(_field["os"]) if hasattr(boss, "os_window_map") else None
    tab = tm.active_tab if tm is not None else None
    win = tab.active_window if tab is not None else None
    return tab is not None and tab.id == _field["tab"] and win is not None and win.id == _field["win"]


def _field_submit() -> None:
    """Enter: put the button back and open the search box with the typed words (%-encoded: kitty's
    launch --env strips values and expands $VARS)."""
    from urllib.parse import quote
    text = _field.get("text", "")
    _field_cancel()
    _clicking["on"] = True
    try:
        get_boss().combine(ACTIONS["search"].replace("launch ", f"launch --env={FIELD_ENV}={quote(text, safe='')} ", 1))
    except Exception:
        pass
    finally:
        _clicking["on"] = False


_swallow = {"key": None}     # the key that closed the menu or the field: its auto-repeats are dropped


def _held_repeat(ev) -> bool:
    """An auto-repeat of the key that just closed the menu or the field (held down): dropped, so a
    held Enter can't go on into the terminal (kitty sends repeats to the key hook like presses;
    their release it drops itself, the press having been taken). Any fresh press ends that."""
    try:
        from kitty import fast_data_types as fdt
        repeat = getattr(fdt, "GLFW_REPEAT", 2)
        if getattr(ev, "action", None) == repeat:
            return _swallow["key"] is not None and ev.key == _swallow["key"]
        _swallow["key"] = None
    except Exception:
        _swallow["key"] = None
    return False


def _field_key(boss, ev, orig):
    """kitty's key hook (_patch_field_keys) while the field may be on: True when the key was used
    (the window never sees it), None to let kitty handle it as usual. `orig(ev)`: kitty's own
    handling (shortcuts), True if a shortcut ran."""
    _history_active()
    if ev is not None and _held_repeat(ev):
        return True                                 # a held key that closed the menu or the field
    if _tip:
        _tip_hide()                                 # a key puts the tooltip away (the key still works)
    if _menu:
        r = _menu_key(boss, ev, orig)               # the cat's menu takes the keys while it's open
        if r is not None:
            return r
    if not _field:
        return None
    try:
        if not _field_ours(boss, time.monotonic()):
            _field_cancel()
            return None
        from kitty import fast_data_types as fdt
        _field["at"] = time.monotonic()
        key = ev.key
        mods = ev.mods & (fdt.GLFW_MOD_CONTROL | fdt.GLFW_MOD_ALT | fdt.GLFW_MOD_SUPER
                          | getattr(fdt, "GLFW_MOD_HYPER", 0) | getattr(fdt, "GLFW_MOD_META", 0))
        # the field's own Ctrl keys match exactly: Ctrl+Shift+W is kitty's close tab, not Ctrl+W
        exact = mods | (ev.mods & fdt.GLFW_MOD_SHIFT)
        ctrl = exact == fdt.GLFW_MOD_CONTROL
        text = _field["text"]
        if fdt.is_modifier_key(key):
            return True                              # Shift, Ctrl … alone: wait for the key
        if (key == fdt.GLFW_FKEY_ESCAPE and not mods) or (ctrl and key in (ord("c"), ord("g"))):
            _field_cancel()
            _swallow["key"] = key                   # (held down: its repeats never reach the terminal)
        elif key in (fdt.GLFW_FKEY_ENTER, fdt.GLFW_FKEY_KP_ENTER) and not mods:
            _swallow["key"] = key
            _field_submit()
        elif key == fdt.GLFW_FKEY_BACKSPACE and not mods:
            _field["text"] = text[:-1]
        elif (ctrl and key == ord("w")) or (key == fdt.GLFW_FKEY_BACKSPACE and exact in (fdt.GLFW_MOD_CONTROL, fdt.GLFW_MOD_ALT)):
            _field["text"] = text.rstrip()[:len(text.rstrip()) - len(text.rstrip().split(" ")[-1])]
        elif ctrl and key == ord("u"):
            _field["text"] = ""
        elif mods:
            # Ctrl/Alt/Super + a key: a kitty shortcut runs (Ctrl+Tab, Ctrl+Shift+T …) and puts the
            # button back, unless it would write to the terminal (a paste goes into the field
            # instead); a key that isn't a shortcut is dropped, never sent to the terminal
            action = _shortcut_action(boss, ev)
            words = set(re.findall(r"[a-z_]+", action or ""))
            if words & FIELD_PASTE:
                _field_paste(boss, "selection" in action)
            elif action and not words & FIELD_DROP:
                if orig(ev):
                    _field_cancel()
                return True
        else:
            t = ev.text or ""
            if t and t.isprintable():
                if len(text) < FIELD_MAX:
                    _field["text"] = (text + t)[:FIELD_MAX]
            elif not t:
                # a key with no text (F1 …): a kitty shortcut runs and puts the button back, unless it
                # would write to the terminal; anything else is dropped
                action = _shortcut_action(boss, ev)
                words = set(re.findall(r"[a-z_]+", action or ""))
                if action and not words & (FIELD_DROP | FIELD_PASTE):
                    if orig(ev):
                        _field_cancel()
                    return True
        if _field:
            _redraw()
        return True
    except Exception:
        _field_cancel()
        return None


# kitty actions that write to the terminal: dropped while typing in the field (pastes go into it)
FIELD_PASTE = {"paste_from_clipboard", "paste_from_selection", "paste_from_buffer", "paste"}
FIELD_DROP = {"send_text", "send_key", "copy_or_interrupt", "copy_and_clear_or_interrupt", "signal_child",
              "clear_terminal", "kitten", "unicode_input", "input_unicode_character", "remote_control",
              "remote_control_script"}


def _shortcut_action(boss, ev):
    """What kitty would run for this key (its map's action, as written in kitty.conf), "" for no
    shortcut, None when kitty's keymap can't be read (then the key is dropped)."""
    try:
        from kitty.keys import get_shortcut
        m = boss.mappings
        mode = m.keyboard_mode_stack[-1] if m.keyboard_mode_stack else m.keyboard_modes[""]
        defs = get_shortcut(mode.keymap, ev)
        return " ; ".join(d.definition for d in defs) if defs else ""
    except Exception:
        return None


def _field_paste(boss, primary: bool = False) -> None:
    """A paste while typing in the field: the clipboard's text (the selection's for a selection
    paste) goes into the field, on one line, printable characters only."""
    try:
        from kitty.clipboard import get_clipboard_string, get_primary_selection
        text = (get_primary_selection() if primary else "") or get_clipboard_string()
    except Exception:
        text = ""
    text = "".join(c for c in " ".join((text or "").split()) if c.isprintable())
    _field["text"] = (_field.get("text", "") + text)[:FIELD_MAX]


def _field_mouse(window, event) -> None:
    """A press in a terminal window (kitty's Window.on_mouse_event): put the button back."""
    if event.get("repeat_count") == 1 and 0 <= event.get("button", -1) <= 7:
        _history_active()
        if _field:
            _field_cancel()
        if _tip:
            _tip_hide()
        if _menu:
            _menu_hide()


def _field_tick(now: float) -> None:
    """From the sidebar's timer: give up when typing stopped, or the tab, window or focus moved."""
    if _field:
        try:
            ours = _field_ours(get_boss(), now)
        except Exception:
            ours = False
        if not ours:
            _field_cancel()


def _patch_field_keys() -> None:
    """Hand key presses to the latest load's _field_key (kitty.tab_bar._vye_field_key) first."""
    try:
        import kitty.boss as kb
    except Exception:
        return
    Boss = getattr(kb, "Boss", None)
    orig = getattr(Boss, "dispatch_possible_special_key", None)
    if Boss is None or orig is None or getattr(orig, "_vye_patched", False):
        return

    def dispatch_possible_special_key(self, ev, *a, **k):
        try:
            import kitty.tab_bar as kt
            fn = getattr(kt, "_vye_field_key", None)
            r = fn(self, ev, lambda e: orig(self, e, *a, **k)) if fn is not None else None
            if r is not None:
                return r
        except Exception:
            pass
        return orig(self, ev, *a, **k)
    dispatch_possible_special_key._vye_patched = True
    Boss.dispatch_possible_special_key = dispatch_possible_special_key


def _patch_field_mouse() -> None:
    """Tell the latest load's _field_mouse (kitty.tab_bar._vye_field_mouse) about clicks in terminal
    windows; kitty then handles them as usual."""
    try:
        from kitty.window import Window
    except Exception:
        return
    orig = getattr(Window, "on_mouse_event", None)
    if orig is None or getattr(orig, "_vye_patched", False):
        return

    def on_mouse_event(self, event, *a, **k):
        try:
            import kitty.tab_bar as kt
            fn = getattr(kt, "_vye_field_mouse", None)
            if fn is not None:
                fn(self, event)
        except Exception:
            pass
        return orig(self, event, *a, **k)
    on_mouse_event._vye_patched = True
    Window.on_mouse_event = on_mouse_event


_pressed: dict = {}          # os window id -> the region a press of ours landed on
_press_at: dict = {}         # os window id -> when (a lost release mustn't leave a chip lit)
PRESS_LIMIT = 3.0


def _redraw(tm=None) -> None:
    try:
        for m in ([tm] if tm is not None else get_boss().all_tab_managers):
            m.mark_tab_bar_dirty()
        from kitty.fast_data_types import wakeup_main_loop
        wakeup_main_loop()
    except Exception:
        pass


def _region(tm, x, y):
    """Which of our click targets (x, y) is on: ("bubble", command) in the cat's bubble (command
    None between its buttons), ("close",), ("cat",) on the cat (drawn, or its face), ("hidden",),
    ("button", name) or None."""
    bar = tm.tab_bar
    g = bar.window_geometry
    if not (g.left <= x < g.right and g.top <= y < g.bottom):
        return None
    row, col = int((y - g.top) // bar.cell_height), int((x - g.left) // bar.cell_width)
    st = getattr(bar, "_vye_cat", None)
    if isinstance(st, dict):
        cmd = _bubble_hit(bar, st, x - g.left, y - g.top)
        if cmd is not None:
            return ("bubble", None if cmd == "inside" else cmd)
    ext = next((e for e in bar.tab_extents if e.y.start <= row <= e.y.end), None)
    at = tm.active_tab
    close_col = _buttons.get("close_cols", {}).get(at.id) if at is not None else None
    if (ext is not None and at is not None and ext.tab_id == at.id and close_col is not None and _buttons_on()
            and row == _buttons.get("close_row", {}).get(tm.os_window_id, -1) and col >= close_col - 1):
        return ("close",)
    if isinstance(st, dict) and _cat_hit(bar, st, x - g.left, y - g.top):
        return ("cat",)
    info = getattr(bar, "_vye_hidden", None)
    if info and row == info[0]:
        return ("hidden",)
    if ext is None:
        return None
    if ext.tab_id == SEARCH_ROW_ID:
        return ("button", next((a for c0, c1, a in _cols_for(tm.os_window_id) if c0 <= col <= c1), "search"))
    if ext.tab_id < 0 and row == ext.y.start:
        cat = _cat_cols_for(tm.os_window_id)          # the cat face at the end of "+ New tab"
        if cat and cat[0] <= col <= cat[1]:
            return ("cat",)
        return None
    return None


def _on_tip(tm, y) -> bool:
    """The tooltip is drawn in this kitty window and y is on its rows."""
    try:
        rows = _tip.get("rows")
        bar = tm.tab_bar
        if not rows or _tip.get("os") != tm.os_window_id:
            return False
        row = int((y - bar.window_geometry.top) // bar.cell_height)
        return rows[0] <= row <= rows[1]
    except Exception:
        return False


def _tip_pick(tm, x, y):
    """The colour name of the tooltip's dot under (x, y) ("" for no colour), or None."""
    try:
        if not _on_tip(tm, y):
            return None
        bar = tm.tab_bar
        g = bar.window_geometry
        row, col = int((y - g.top) // bar.cell_height), int((x - g.left) // bar.cell_width)
        return next((name for r, c0, c1, name in _tip.get("spots", ()) if r == row and c0 <= col <= c1), None)
    except Exception:
        return None


def _tab_at(tm, x, y):
    """The id of the real tab whose rows (x, y) is on, or None."""
    try:
        bar = tm.tab_bar
        g = bar.window_geometry
        if not (g.left <= x < g.right and g.top <= y < g.bottom):
            return None
        row = int((y - g.top) // bar.cell_height)
        ext = next((e for e in bar.tab_extents if e.y.start <= row <= e.y.end), None)
        return ext.tab_id if ext is not None and ext.tab_id > 0 else None
    except Exception:
        return None


def _sidebar_click(tm, x, y, button, action) -> bool:
    """Clicks kitty mustn't see: the cat (a click opens its bubble; a drag carries it), the bubble's
    buttons, the "hidden: …" line (goes to the first hidden tab), the search row's words and
    buttons, and the × on the current tab. A press there is swallowed (kitty never starts a drag or
    counts a click), and the action runs on the release only if it lands on the same target as the
    press; releases of presses kitty saw go to kitty. A press anywhere else closes the cat's bubble.
    True when the event was ours."""
    try:
        from kitty.fast_data_types import GLFW_MOUSE_BUTTON_LEFT, GLFW_PRESS, GLFW_RELEASE
        import kitty.fast_data_types as fdt_mouse
        wid = tm.os_window_id
        if button == -1:
            _gaze_seen(tm, x, y)
            if wid in _cat_drag:                    # carrying the cat: it follows the pointer
                _cat_drag_motion(tm, x, y)
                return True
            return False
        if action not in (GLFW_PRESS, GLFW_RELEASE):
            return False
        _history_active()
        if action == GLFW_PRESS and wid in _cat_drag:   # a release we never got: drop it first
            _cat_drop(tm)
        if action == GLFW_RELEASE and wid in _cat_drag:
            _pressed.pop(wid, None)
            _press_at.pop(wid, None)
            if _cat_drop(tm):
                return True                         # it was carried: no click
            _cat_clicked(tm)
            return True
        if action == GLFW_PRESS and _field and _region(tm, x, y) != ("button", "search"):
            _field_cancel()                         # a click anywhere else puts the button back
        if action == GLFW_PRESS and _menu:
            hit = _menu_hit(tm, x, y)
            if hit is not None or _region(tm, x, y) == ("cat",):
                key = hit[1] if hit is not None else None
                if key is None or button != GLFW_MOUSE_BUTTON_LEFT:
                    _menu_hide()                    # on the menu but not an option, or on the cat: it goes
                    key = None
                _pressed[wid] = (button, ("menu", key))    # (an option is done on the release)
                _press_at[wid] = time.monotonic()
                return True
            _menu_hide()                            # a click elsewhere: the menu goes (the click still works)
        if action == GLFW_RELEASE and _pressed.get(wid, (None, ("",)))[1][0] == "menu":
            pressed = _pressed.pop(wid)
            _press_at.pop(wid, None)
            hit = _menu_hit(tm, x, y) if _menu else None
            if pressed[1][1] is not None and pressed[0] == GLFW_MOUSE_BUTTON_LEFT and hit == pressed[1]:
                _menu_do(tm, pressed[1][1])         # (it closes the menu, then does it)
            else:
                _menu_hide()
            return True
        if action == GLFW_RELEASE and _pressed.get(wid, (None, ("",)))[1][0] == "tint":
            _, (_, name, tid) = _pressed.pop(wid)
            _press_at.pop(wid, None)
            if _tip.get("tab") == tid and _tip_pick(tm, x, y) == name:
                _tint_set(tid, name)                # let go on the dot that was pressed: done
            _tip_hide()
            return True
        if action == GLFW_PRESS and _tip:
            on_tip = _on_tip(tm, y)
            name = _tip_pick(tm, x, y) if button == GLFW_MOUSE_BUTTON_LEFT else None
            if name is not None:                    # a colour: done on the release, the tooltip stays till then
                _pressed[wid] = (button, ("tint", name, _tip["tab"]))
                _press_at[wid] = time.monotonic()
                return True
            _tip_hide()                             # any click puts the tooltip away
            if on_tip:                              # a click on it does nothing else (not the tab under it)
                _pressed[wid] = (button, ("tip",))
                _press_at[wid] = time.monotonic()
                return True
        if action == GLFW_PRESS and button == getattr(fdt_mouse, "GLFW_MOUSE_BUTTON_RIGHT", 1):
            if _region(tm, x, y) == ("cat",) and _menu_show(tm):   # a right-click on the cat: its menu
                _pressed[wid] = (button, ("opened",))
                _press_at[wid] = time.monotonic()
                return True
            tid = _tab_at(tm, x, y)
            if tid is not None:                     # a right-click on a tab: what its marks mean
                _tip_show(tm, tid)
                _pressed[wid] = (button, ("tip",))
                _press_at[wid] = time.monotonic()
                return True
        here = _region(tm, x, y)
        if action == GLFW_PRESS:
            st = getattr(tm.tab_bar, "_vye_cat", None)
            if isinstance(st, dict) and st.get("bubble") is not None and (here is None or here[0] not in ("bubble", "cat")):
                _bubble_close(tm, st)               # a click elsewhere: the bubble goes (the click still works)
            if here is None:
                _pressed.pop(wid, None)
                return False
            _pressed[wid] = (button, here)
            _press_at[wid] = time.monotonic()
            if here == ("close",):                  # the tab whose × was pressed (see the release)
                _press_tab[wid] = getattr(tm.active_tab, "id", None)
            if here == ("cat",) and button == GLFW_MOUSE_BUTTON_LEFT and isinstance(st, dict) and st.get("mode") == "floor":
                _cat_drag_start(tm, x, y)           # a click, or the start of carrying it
            if here[0] == "button" and button == GLFW_MOUSE_BUTTON_LEFT:
                _redraw(tm)                         # the chip lights up while it's held
            return True
        pressed = _pressed.pop(wid, None)
        _press_at.pop(wid, None)
        press_tab = _press_tab.pop(wid, None)          # (cleared on every release)
        if pressed is None:
            return False                            # kitty saw the press: it gets the release
        if pressed[1][0] == "button":
            _redraw(tm)                             # and goes back to normal
        if pressed == (GLFW_MOUSE_BUTTON_LEFT, here):
            if here == ("hidden",):
                tab = tm.tab_for_id(tm.tab_bar._vye_hidden[1])
                if tab is not None:
                    tm.set_active_tab(tab)
            elif here == ("close",):
                # only the tab whose × was pressed: another one current by now keeps its life
                if press_tab == getattr(tm.active_tab, "id", None):
                    _close_current(tm)
            elif here == ("cat",):
                _cat_clicked(tm)
            elif here[0] == "bubble":
                _bubble_do(tm, here[1])
            elif here == ("button", "search"):
                if _field.get("os") != wid and not _field_start(tm):
                    _run("search")                  # can't type here: the search box, as before
            else:
                _run(here[1])
        return True
    except Exception:
        _pressed.pop(getattr(tm, "os_window_id", 0), None)
        if getattr(tm, "os_window_id", None) in _cat_drag:
            _cat_drag.pop(tm.os_window_id, None)
            _cat_drag_end()
        return False


def _close_current(tm) -> None:
    """Close the clicked window's current tab (asks first if something runs), not the boss's."""
    tab = tm.active_tab
    boss = get_boss()
    _clicking["on"] = True
    try:
        if tab is not None and hasattr(boss, "close_tab"):
            boss.close_tab(tab)
        else:
            boss.combine(ACTIONS["close"])
    except Exception:
        pass
    finally:
        _clicking["on"] = False


_hidden_line_click = _sidebar_click      # the name earlier loads' mouse patch looks up


_layout_noted: dict = {}      # os window id -> what it shows


def _note_layout(bar, data, shown_ids, hidden) -> None:
    """sidebar.txt in the state folder: which tabs the active kitty window's sidebar shows, which
    agent marks they have, and where the "hidden" line is, written when it changes (check.sh reads
    it to test a short window and restored agents; it's also handy when a tab seems to be missing)."""
    try:
        wid = getattr(bar, "os_window_id", 0)
        nums = {t.tab_id: n for n, t in enumerate((t for t in data if t.tab_id > 0), 1)}
        marks = [("❯" if t.tab_id == SEARCH_ROW_ID else "+" if t.tab_id < 0 else str(nums[t.tab_id]))
                 for t in data if t.tab_id in shown_ids]
        text = f"shown: {' '.join(marks)}\nhidden: {_number_ranges(hidden) or 'none'}\n"
        # the agent marks drawn under the status icons (from their cache: no /proc reads here)
        agents = [f"{nums[t.tab_id]}:{_agents[t.tab_id][1]}" for t in data
                  if t.tab_id in shown_ids and t.tab_id > 0 and _agents.get(t.tab_id, (0, ""))[1]]
        text += f"agents: {' '.join(agents) or 'none'}\n"
        tints = [f"{nums[t.tab_id]}:{_shown_marks[t.tab_id]['tint']}" for t in data
                 if t.tab_id in shown_ids and t.tab_id > 0 and _shown_marks.get(t.tab_id, {}).get("tint")]
        text += f"colours: {' '.join(tints) or 'none'}\n"          # the ones you picked
        # which kitty wrote it: after a restart, tells the new kitty's first write from the old one's
        text += f"kitty: {os.getpid()}\n"
        info = getattr(bar, "_vye_hidden", None)
        g = bar.window_geometry

        def px(col, row):
            return f"{g.left + col * bar.cell_width + bar.cell_width // 2} {g.top + row * bar.cell_height + bar.cell_height // 2}"
        if info:
            text += f"click: {px(4, info[0])}\n"
        top = next((e for e in bar.tab_extents if e.tab_id == SEARCH_ROW_ID), None)
        mid = top.y.start + (1 if _buttons.get("tall_by", {}).get(wid) else 0) if top is not None else -1
        if top is not None:                         # where the search row's buttons are (check.sh)
            for c0, c1, name in _cols_for(wid):
                text += f"button {name}: {px((c0 + c1) // 2 if name == 'search' else c0 + 1, mid)}\n"
            text += f"button rows: {top.y.start} {top.y.end}\n"
        new = next((e for e in bar.tab_extents if e.tab_id < 0 and e.tab_id != SEARCH_ROW_ID), None)
        cat = _cat_cols_for(wid)
        if new is not None and cat:                 # the cat at the end of "+ New tab" (the helper)
            text += f"button cat: {px(cat[0] + 3, new.y.start)}\n"
        at = next((t.tab_id for t in data if t.tab_id > 0 and t.is_active), None)
        close_col = _buttons.get("close_cols", {}).get(at)
        crow = _buttons.get("close_row", {}).get(wid, -1)
        if crow >= 0 and close_col is not None and _buttons_on():
            text += f"button close: {px(close_col, crow)}\n"
        # what kitty really drew there, read back from the sidebar's cells, so check.sh can compare
        # it with the columns above: the column of each glyph, and the sidebar's cell grid
        text += f"cells: {g.left} {g.top} {bar.cell_width} {bar.cell_height} {bar.screen.columns}\n"
        # the first row of each tab shown (number:row), e.g. to click one, or to point at one
        rows = {e.tab_id: e.y.start for e in bar.tab_extents}
        text += "tabs: " + " ".join(f"{nums[t.tab_id]}:{rows[t.tab_id]}" for t in data if t.tab_id in rows and t.tab_id > 0) + "\n"
        if crow >= 0 and at in nums:
            # the current tab's folder line (agent mark, folder, branch), read back from the cells
            text += f"active: {nums[at]}\ndrawn folder: {_screen_text(bar, crow + 1).strip(' ' + STRIPE)}\n"
            if not _full["on"]:
                # and its name line (check.sh: a command shows no arguments); never with
                # kitty-commands full, so a whole command line is never written down
                text += f"drawn name: {_screen_text(bar, crow).strip(' ' + STRIPE)}\n"
        if top is not None and mid > top.y.start:  # the half rows above and below the buttons
            text += f"drawn pads: {_screen_text(bar, top.y.start).count('▄')} {_screen_text(bar, mid + 1).count('▀')}\n"
        # how the tabs are spaced: kitty's blank rows between them, or (no room for those) the rows
        # each tab gave up to a gap (_space_tabs), and the sidebar's colour they are drawn in
        import kitty.tab_bar as kt
        folded = getattr(bar, "_vye_folded", None)
        text += "spacing: " + ("gaps" if folded is None else " ".join(["folded"] + [str(r) for r in folded])) + "\n"
        sb = kt.color_as_int(bar.draw_data.default_bg)
        text += "sidebar: %d %d %d\n" % ((sb >> 16) & 255, (sb >> 8) & 255, sb & 255)
        for row, glyphs in ((mid, "⚠●■⚙+"), (crow, "×")):
            line = _screen_text(bar, row)
            for ch in glyphs:
                if ch in line:
                    text += f"drawn {ch}: {_cells(line[:line.index(ch)])}\n"
        if _layout_noted.get(wid) == text:
            return
        _layout_noted[wid] = text
        atm = get_boss().active_tab_manager
        if atm is not None and atm.os_window_id != wid:
            return                                  # another kitty window: only the active one is written
        _write_atomic(os.path.join(QUEST_DIR, "sidebar.txt"), text)
    except Exception:
        pass


def _screen_text(bar, row: int) -> str:
    """The text kitty drew on one row of the sidebar ("" if unknown)."""
    try:
        return str(bar.screen.line(row)) if 0 <= row < bar.screen.lines else ""
    except Exception:
        return ""


def _number_ranges(nums) -> str:
    """[1, 2, 3, 7] -> "1–3, 7" """
    out, run = [], []
    for n in sorted(nums):
        if run and n == run[-1] + 1:
            run.append(n)
            continue
        if run:
            out.append(f"{run[0]}–{run[-1]}" if len(run) > 1 else str(run[0]))
        run = [n]
    if run:
        out.append(f"{run[0]}–{run[-1]}" if len(run) > 1 else str(run[0]))
    return ", ".join(out)


_dragging: dict = {}         # os window id -> id of the tab being dragged inside the sidebar


def _patch_tab_drag_in_window() -> None:
    """Wayland (COSMIC): kitty 0.50 hands a dragged tab to the compositor's drag-and-drop, gives up
    before COSMIC confirms it ("start_drag was silently ignored by the compositor") and cancels, so
    tabs can't be dragged at all. Reorder inside the sidebar ourselves instead: past drag_threshold we
    never tell kitty a drag started, so kitty keeps sending us every move and the release, and we use
    kitty's own drop marker and re-ordering. Release outside the sidebar to cancel. Dragging a tab to
    another kitty window isn't possible this way. X11 keeps kitty's normal drag."""
    try:
        import kitty.tabs as _tabs
        from kitty.constants import is_wayland
        from kitty.fast_data_types import (GLFW_MOUSE_BUTTON_LEFT, GLFW_RELEASE, get_options,
                                           get_tab_being_dragged, set_tab_being_dragged)
    except Exception:
        return
    TabManager = getattr(_tabs, "TabManager", None)
    TabBeingDropped = getattr(_tabs, "TabBeingDropped", None)
    orig = getattr(TabManager, "handle_tab_bar_mouse", None)
    if orig is None or TabBeingDropped is None or getattr(orig, "_vye_patched", False):
        return

    def show_marker(tm, tab_id, x, y):
        bar = tm.tab_bar
        g = bar.window_geometry
        before = None                 # None: no marker (pointer is outside the sidebar)
        tm.tab_being_dropped = None
        if g.left <= x < g.right and g.top <= y < g.bottom:
            ids = [t.id for t in tm.tabs_to_be_shown_in_tab_bar]
            before = bar.tab_insertion_target_at(x, y)    # 0: after the last tab
            i = ids.index(before) if before in ids else len(ids)
            order = [t for t in ids[:i] if t != tab_id] + [tab_id] + [t for t in ids[i:] if t != tab_id]
            tm.tab_being_dropped = TabBeingDropped(tab_id=tab_id, tab_ids=order)
        if bar.tab_drop_insert_before != before:
            bar.tab_drop_insert_before = before
            tm.mark_tab_bar_dirty()

    def handle_tab_bar_mouse(self, x, y, button, modifiers, action):
        try:
            ours = _dragging.get(self.os_window_id)
            import kitty.tab_bar as kt
            click = getattr(kt, "_vye_hidden_line_click", None)
            if not ours and click is not None and click(self, x, y, button, action):
                return
            coach = getattr(kt, "_vye_tab_clicked", None)
            if not ours and coach is not None:
                coach(self, x, y, button, action)
            if not ours and not is_wayland():
                return orig(self, x, y, button, modifiers, action)
            if button == -1:          # motion
                tab_id, started, sx, sy = get_tab_being_dragged()
                if tab_id and not started and self.tab_for_id(tab_id) is not None:
                    threshold = get_options().drag_threshold
                    if ours != tab_id and threshold and (x - sx) ** 2 + (y - sy) ** 2 > threshold ** 2:
                        _dragging[self.os_window_id] = ours = tab_id
                        self.recent_tab_bar_mouse_events.clear()  # the press must not count as a click
                    if ours == tab_id:
                        show_marker(self, tab_id, x, y)
                        return
            elif ours:
                del _dragging[self.os_window_id]
                if button == GLFW_MOUSE_BUTTON_LEFT and action == GLFW_RELEASE:
                    show_marker(self, ours, x, y)
                    if self.tab_being_dropped is not None:
                        _quest_hit("drag")
                        _hook("drop")
                        self.on_tab_drop(x, y, bypass_move=True)   # re-orders, clears the drag
                        return
                self.tab_being_dropped = None                    # cancelled
                self.tab_bar.tab_drop_insert_before = None
                set_tab_being_dragged()
                self.mark_tab_bar_dirty()
                return
        except Exception:
            _dragging.pop(self.os_window_id, None)
        return orig(self, x, y, button, modifiers, action)
    handle_tab_bar_mouse._vye_patched = True
    TabManager.handle_tab_bar_mouse = handle_tab_bar_mouse


NEW_TAB_LABEL = "  +   New tab"   # "+" in the number column, the words in the name column


AMBER, GREEN = "\x1b[33m", "\x1b[32m"
# The cat's colour follows its mood (palette colours, so both themes work; each is at least 3.9:1 on
# the sidebar in either theme): amber when a tab needs you (the colour of ⚠), gold for a badge, green
# when a tab just finished, red for an error, blue while tabs work (the spinner's colour), lavender
# asleep. Idle, it is a ginger cat: colour 130 of the 256 (#af5f00, the same in both themes; the
# palette has no orange), 3.3:1 on the dark sidebar and 3.6:1 on the light one.
CAT_COLOUR = {"alert": "\x1b[33m", "badge": "\x1b[33m", "happy": "\x1b[32m", "startled": "\x1b[31m",
              "working": "\x1b[34m", "asleep": "\x1b[35m", "idle": "\x1b[38;5;130m"}
CAT_WIDTH = 9                # the widest face and its extras ("=-.-= zZz", "=^ω^= ♪♪♪")
CAT_NIGHT = (23, 6)          # from 23:00 to 06:00 (local time) the idle cat sleeps

# The cat moves like a small animated pet. Its face is five cells, each a channel:
# left whisker, left eye, mouth, right eye, right whisker ("=^.^="), and its tail is the cell after
# the gap (" ~"). A move changes some channels for a few frames (one frame = TICK, 0.125 s), on top
# of the mood's own face, so moves overlap: a blink during a tail flick changes both. Each channel
# is one glyph per frame; a space leaves the mood's own. A move shows only in the moods it lists
# (a hop queued for "happy" stays hidden when a tab starts waiting), and the later entries here win
# a channel they share (a blink closes the eyes even mid-glance). Only plain ASCII and the ω the
# happy face already has, so every frame is single-width and crisp in DejaVu Sans Mono, and the
# face never moves: it is always 5 cells, the extras at most CAT_WIDTH.
_CAT_CHANNELS = {"lw": 0, "le": 1, "m": 2, "re": 3, "rw": 4}
CAT_MOVES = {
    #  name          moods it shows in               channel: a glyph per frame
    "tail":        ({"idle"},                        {"tail": "~~--~~--"}),             # 1.0 s flick
    "ear-left":    ({"idle", "working"},             {"lw": "~~  ~~  "}),               # twitch twice
    "ear-right":   ({"idle", "working"},             {"rw": "~~  ~~  "}),
    "look-left":   ({"idle", "working"},             {"le": "<" * 8, "re": "<" * 8}),   # =<.<=, 1 s
    "look-right":  ({"idle", "working"},             {"le": ">" * 8, "re": ">" * 8}),   # =>.>=
    "wink":        ({"idle", "working"},             {"re": "-" * 5, "m": "ω" * 5}),    # =^ω-=, 0.6 s
    "surprise":    ({"alert"},                       {"lw": "~~  ", "m": "oooo", "rw": "~~  "}),  # ~OoO~
    "flinch":      ({"startled"},                    {"lw": "~~  ~~", "rw": "~~  ~~"}),  # ~>.<~
    "hop":         ({"happy"},                       {"le": ">>>>", "re": "<<<<"}),     # =>ω<=, 0.5 s
    "wave":        ({"happy"},                       {"rw": "//  //  /"}),              # =^ω^/, 1.1 s
    "cheer":       ({"badge"},                       {"lw": "\\\\  \\\\  \\", "rw": "//  //  /"}),  # \^▽^/
    "blink":       ({"idle", "working", "happy", "badge"}, {"le": "-", "re": "-"}),  # =-.-=, 1 frame
}
CAT_FIDGETS = ("wink", "ear-left", "ear-right", "look-left", "look-right", "tail")
CAT_ROLL = 8                 # frames between rolls of the dice (once a second)
CAT_BLINK = 0.22             # chance of a blink at each roll
CAT_FIDGET = 0.03            # chance of a fidget at each roll (when no other move plays)


def _move_len(name: str) -> int:
    return max(len(g) for g in CAT_MOVES[name][1].values())


def _cat_start(name: str, delay: int = 0) -> None:
    _cat["moves"][name] = _frame + delay


def _cat_react() -> None:
    """Called by the timer: start the cat's moves. A reaction to what just happened (a tab starts
    waiting: surprise; one finished: a hop, then a wave; a badge: a cheer; an error: a flinch), or,
    once a second, a roll of the dice: often a blink, now and then a fidget. Never while a tab
    waits (that stare holds still, however long the wait), asleep or hidden. The face itself (_cat_mood) only reads what this left, so drawing it twice gives the
    same frame, and nothing is redrawn between moves."""
    try:
        seen = _cat_seen()
        before = _cat["seen"]
        _cat["seen"] = seen
        moves = _cat["moves"]
        for name in [n for n, start in moves.items() if _frame - start >= _move_len(n)]:
            del moves[name]                       # finished
        if before is not None:                    # (the first look after loading reacts to nothing)
            if seen[0] > before[0]:              # (a count of new waits: only goes up)
                _cat_start("surprise")
            if seen[1] != before[1]:
                _cat_start("hop")
                _cat_start("wave", _move_len("hop"))
            if seen[2] != before[2]:
                _cat_start("flinch")
            if seen[3] > before[3]:
                _cat_start("cheer")
        if _frame < _cat["roll"]:
            return
        _cat["roll"] = _frame + CAT_ROLL
        mood = _cat_base(time.monotonic())[0]
        if mood not in CAT_MOVES["blink"][0] or _cat_hidden() or not _text_cat_shown():
            return                                # (alert, startled, asleep, the drawn cat out: no dice)
        r = _cat_rng.random()
        if r < CAT_BLINK:
            _cat_start("blink")
        elif r < CAT_BLINK + CAT_FIDGET and not moves:
            pool = [n for n in CAT_FIDGETS if mood in CAT_MOVES[n][0]]
            if pool:
                _cat_start(_cat_rng.choice(pool))
    except Exception:
        pass


def _text_cat_shown() -> bool:
    """Some kitty window shows the cat face at the end of "+ New tab" (not the drawn cat)."""
    try:
        modes = [_cat_modes.get(tm.os_window_id, "text") for tm in get_boss().all_tab_managers]
        return not modes or "text" in modes
    except Exception:
        return True


def _night() -> bool:
    h = time.localtime().tm_hour
    return h >= CAT_NIGHT[0] or h < CAT_NIGHT[1]


def _cat_base(now: float) -> tuple:
    """(mood, face, extras) before any move: the face is 5 cells, the extras (its tail, notes, the
    "!") follow it. Most important mood first: alert (a tab needs you; "2!" = two tabs) · badge
    (cheering; ♛ = new rank) · happy (just finished) · startled (error) · working (watching; the
    tail swishes) · asleep (zZ; at night as soon as nothing works or waits) · idle."""
    if _cat["blocked"]:                # status first: a waiting tab beats any celebration
        n = _cat["blocked"]
        bang = (str(n) if n > 1 else "") + "!"
        if _cat["fresh_block"] and (_frame // 4) % 2:
            bang = " " * len(bang)
        return "alert", "=O.O=", f" {bang}"
    if _badge_shown["until"] > now:
        crown = "♛" if _badge_shown.get("rank") else ""
        return "badge", "=^▽^=", f"{crown}{TWINKLE[_frame % len(TWINKLE)]}"
    if now - _cat["done_at"] < 4:
        # one note per tab in the current run of finishes (the streak), up to three
        notes = min(3, _streak["step"]) if now - _streak["at"] < 4 else 1
        return "happy", "=^ω^=", f" {'♪' * max(1, notes)}"
    if now - _cat["error_at"] < 4:
        return "startled", "=>.<=", " "
    if _cat["working"]:
        return "working", "=^.^=", " " + "~-"[(_frame // 4) % 2]
    quiet = now - _cat["quiet_since"]
    if _night():
        quiet += SLEEP_AFTER           # at night it dozes off as soon as nothing works or waits
    if quiet >= SLEEP_AFTER:
        if quiet >= SLEEP_AFTER + 60:
            return "asleep", "=-.-=", " zZ"         # fully asleep: no more redraws
        return "asleep", "=-.-=", " " + ("z", "zz", "zZ", "zZz")[(_frame // 12) % 4]
    return "idle", "=^.^=", ""


def _cat_mood() -> tuple:
    """(mood, face) for the cat at the end of "+ New tab": the mood's face (_cat_base) with the
    moves playing now (CAT_MOVES) on top. Reads only, so the timer and the draw agree."""
    mood, face, extras = _cat_base(time.monotonic())
    cells = list(face)
    moves = _cat["moves"]
    for name, (moods, channels) in CAT_MOVES.items():
        start = moves.get(name)
        if start is None or mood not in moods:
            continue
        i = _frame - start
        for ch, glyphs in channels.items():
            if 0 <= i < len(glyphs) and glyphs[i] != " ":
                if ch == "tail":
                    extras = " " + glyphs[i]
                else:
                    cells[_CAT_CHANNELS[ch]] = glyphs[i]
    return mood, "".join(cells) + extras


def _cat_face() -> str:
    """The cat's current frame in its mood's colour, e.g. "\x1b[34m=^.^= ~\x1b[39m" ("" when
    kitty-cat off hides it, or the floating cat is out)."""
    if _cat_hidden():
        return ""
    mood, face = _cat_mood()
    col = CAT_COLOUR.get(mood, "")
    return f"{col}{face}{FG}" if col else face


def _visible(s: str) -> str:
    return re.sub("\x1b\\[[0-9;:]*m", "", s)


NEW_TAB_LABELS = (NEW_TAB_LABEL, "  +   New", "  +")   # shorter ones for a narrow sidebar


def _new_tab_label(width=None, wid=None, cat_mode=None) -> str:
    """ "+ New tab" with the cat at its right end, and under it the next quest (or the badge
    just earned), both fitted to `width` cells (the sidebar's; ROW_WIDTH if not known). Where the
    cat went is kept for clicks (a click on it opens its bubble), per kitty window `wid`. While the
    drawn cat shows (cat_mode "floor" or "small"), no cat face; "small": the drawn cat sits at the
    right end of both lines, so the quest takes a shorter wording."""
    width = width or ROW_WIDTH
    if _label_kind(cat_mode) != "text":
        line1 = next((l for l in NEW_TAB_LABELS if _cells(l) <= width), "")
        if wid is None:
            _buttons["cat"] = None
        else:
            _buttons.setdefault("cat_by", {})[wid] = None
        line2 = ""
        try:
            line2 = _quest_line(width - (6 if cat_mode == "small" else 0))
        except Exception:
            pass
        return line1 + ("\n" + line2 if line2 else "")
    line1, line2 = next((l for l in NEW_TAB_LABELS if _cells(l) <= width), ""), ""
    where = None
    try:
        cat = _cat_face()
        _cat["drawn"] = cat
        if cat:
            # the cat starts at a fixed column, so its face stays put while its extras (z, zZz, ♪♪)
            # come and go, and the words don't flip between "New tab" and "New"; it ends by the
            # column of the search row's + and the ×. A narrow sidebar shortens the words first
            # (the + says it), then leaves the cat out.
            seen = _cells(_visible(cat))
            at = max(0, width - 1 - max(CAT_WIDTH, seen))
            label = next((l for l in NEW_TAB_LABELS if _cells(l) + 2 <= at), None)
            if label is not None:
                line1 = label + " " * (at - _cells(label)) + cat
                where = (at - 1, width)               # a cell before the face, to the row's end
    except Exception:
        pass
    if wid is None:
        _buttons["cat"] = where
    else:
        _buttons.setdefault("cat_by", {})[wid] = where
    try:
        line2 = _quest_line(width)
    except Exception:
        pass
    return line1 + ("\n" + line2 if line2 else "")


def _patch_new_tab_button() -> None:
    """kitty draws its new-tab button as a bare "+" against the left edge. Label it and line it up
    with the tabs above it."""
    try:
        import kitty.tabs as _tabs
    except Exception:
        return
    prop = getattr(getattr(_tabs, "TabManager", None), "tab_bar_data", None)
    fget = getattr(prop, "fget", None)
    if fget is None or getattr(fget, "_vye_patched", False):
        return

    def tab_bar_data(self):
        tabs = fget(self)
        try:
            last = tabs[-1] if tabs else None
            if last is not None and last.tab_id < 0 and last.title == "+":
                import kitty.tab_bar as kt
                label = getattr(kt, "_vye_new_tab_label", None)
                tabs = tabs[:-1] + (last._replace(title=label() if label else "  +   New tab"),)
                top = getattr(kt, "_vye_search_row", None)        # the search row and buttons on top
                text = top() if top else ""
                if text:
                    tabs = (last._replace(title=text, tab_id=SEARCH_ROW_ID, is_active=False),) + tabs
        except Exception:
            pass
        return tabs
    tab_bar_data._vye_patched = True
    _tabs.TabManager.tab_bar_data = property(tab_bar_data)


# ---- Quests and badges: learn kitty by doing ----
# Each quest is one shortcut worth knowing. kitty sees every shortcut you press (Boss.dispatch_action),
# so when you use one for the first time you earn its badge: a bell run (muted with the sounds; a new rank gets a fanfare), a
# desktop notification, and a short sparkle in the sidebar. The next quest is shown under
# "+ New tab" and sometimes as the tip under a new shell prompt.
#   kitty-quests        list every quest and badge      kitty-quests off / on   hide / show them
# Progress: ~/.local/state/ninelives/badges (one "id<TAB>date" line per badge; never overwritten by
# install.sh). kitty also writes quests.txt (what kitty-quests prints) and next-quest there.
QUEST_DIR = os.environ.get("NINELIVES_STATE") or os.path.expanduser("~/.local/state/ninelives")
BADGES_FILE = os.path.join(QUEST_DIR, "badges")
QUEST_LIST_FILE = os.path.join(QUEST_DIR, "quests.txt")
NEXT_QUEST_FILE = os.path.join(QUEST_DIR, "next-quest")
QUESTS_OFF = os.path.join(CONFIG_DIR, "quests-off")
BADGE_SECONDS = 8.0
# id, badge, short hint (sidebar, ≤ 24 cells), full hint (prompt tip and kitty-quests)
QUESTS = (
    ("split", "Splitter", "Ctrl+Alt+→  split", "Ctrl+Alt+→ splits this tab side by side (Ctrl+Alt+↓: top/bottom)"),
    ("panes", "Pathfinder", "Ctrl+Alt+←  go to pane", "Ctrl+Alt+arrows move between split panes"),
    ("zoom", "Zoom Lens", "Ctrl+Alt+Z  zoom pane", "Ctrl+Alt+Z zooms one pane to full size (again to go back)"),
    ("jump", "Jumper", "Alt+1…9  jump to tab", "Alt+1 … Alt+9 jumps straight to that tab"),
    ("drag", "Shuffler", "drag a tab  reorder", "Drag a tab in the sidebar to reorder it (or Ctrl+Shift+←/→)"),
    ("rename", "Name Tag", "Ctrl+Shift+R  rename", "Ctrl+Shift+R gives the current tab your own name"),
    ("prompts", "Time Traveller", "Ctrl+Shift+Z  prev cmd", "Ctrl+Shift+Z / X jumps to the previous / next command you ran"),
    ("output", "Replay", "Ctrl+Shift+G  output", "Ctrl+Shift+G shows the last command's output on its own"),
    ("scrollback", "Deep Diver", "Ctrl+Shift+H  history", "Ctrl+Shift+H opens the scrollback in a pager (/ searches, q quits)"),
    ("hints", "Link Hunter", "Ctrl+Shift+E  open link", "Ctrl+Shift+E opens any link on screen by typing its hint letter"),
    ("unicode", "Glyph Finder", "Ctrl+Shift+U  emoji", "Ctrl+Shift+U types any emoji or symbol by name"),
    ("fontsize", "Big Print", "Ctrl+Shift+=  text size", "Ctrl+Shift+= / - changes the text size (Ctrl+Shift+Backspace resets)"),
    ("help", "Map Reader", "F1  all shortcuts", "F1 shows every shortcut on one page"),
    ("mute", "Hush", "Ctrl+Alt+M  mute", "Ctrl+Alt+M mutes / unmutes the tab sounds"),
    ("search", "Seeker", "Ctrl+Shift+Space  find", "Ctrl+Shift+Space searches your tabs by name, folder or number"),
    ("waiting", "First Responder", "Ctrl+Alt+U  waiting tab", "Ctrl+Alt+U jumps to the tab waiting for you (⚠)"),
)
QUEST_BY_ID = {q[0]: q for q in QUESTS}
# Ranks by number of badges, cat-themed.
RANKS = ((0, "Kitten"), (4, "House Cat"), (9, "Alley Cat"), (len(QUESTS), "Nine Lives"))
# kitty action name -> quest (args are checked for the ones that share an action)
ACTION_QUEST = {
    "neighboring_window": "panes", "toggle_layout": "zoom", "goto_tab": "jump",
    "move_tab_forward": "drag", "move_tab_backward": "drag", "set_tab_title": "rename",
    "scroll_to_prompt": "prompts", "show_last_command_output": "output",
    "show_scrollback": "scrollback", "open_url_with_hints": "hints", "unicode_input": "unicode",
    "change_font_size": "fontsize",
}


def _load_badges() -> dict:
    earned = {}
    try:
        with open(BADGES_FILE, encoding="utf-8") as f:
            for line in f:
                qid, _, day = line.rstrip("\n").partition("\t")
                if qid in QUEST_BY_ID:
                    earned[qid] = day
    except OSError:
        pass
    return earned


_earned = _load_badges()
_badge_shown = {"id": None, "until": 0.0}

# Mastery: a badge is earned with the first use; using the shortcut MASTER_AT times masters it (✪).
# Counts live in the state folder's `uses` (one "id<TAB>count" line per quest).
USES_FILE = os.path.join(QUEST_DIR, "uses")
MASTER_AT = 10


def _load_uses() -> dict:
    uses = {}
    try:
        with open(USES_FILE, encoding="utf-8") as f:
            for line in f:
                qid, _, n = line.rstrip("\n").partition("\t")
                if qid in QUEST_BY_ID and n.isdigit():
                    uses[qid] = int(n)
    except OSError:
        pass
    return uses


_uses = _load_uses()


def _mastered() -> list:
    return [q[0] for q in QUESTS if _uses.get(q[0], 0) >= MASTER_AT]


def _rank(n: int) -> tuple:
    """(current rank, next rank or None, badges needed for it)."""
    cur, nxt = RANKS[0][1], None
    for need, name in RANKS:
        if n >= need:
            cur = name
        elif nxt is None:
            nxt = (name, need)
    return cur, nxt


QUEST_CHOICES = 3     # the next quest rotates daily among the first few not done yet (easy ones first)


def _day() -> int:
    t = time.localtime()
    return t.tm_year * 366 + t.tm_yday


def _next_quest():
    """Today's quest: one of the first QUEST_CHOICES not done yet, a different one each day, so a
    quest you don't care for doesn't sit under "+ New tab" forever."""
    left = [q for q in QUESTS if q[0] not in _earned][:QUEST_CHOICES]
    return left[_day() % len(left)] if left else None


def _write_atomic(path: str, text: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def _write_quest_files(badges: bool = True) -> None:
    """badges (the progress), quests.txt (kitty-quests prints it) and next-quest (prompt tip).
    badges=False leaves the badges file alone (a use of a shortcut already earned changes nothing there)."""
    try:
        os.makedirs(QUEST_DIR, exist_ok=True)
        if badges:
            _write_atomic(BADGES_FILE, "".join(f"{q[0]}\t{_earned[q[0]]}\n" for q in QUESTS if q[0] in _earned))
        n = len(_earned)
        rank, nxt = _rank(n)
        # Colours are palette colours (follow the theme); gold is only used on glyphs (★ →), where
        # 3:1 is enough, so the words stay readable on the light theme too.
        B, NB, D, ND, G, Y, F = "\x1b[1m", "\x1b[22m", "\x1b[37m", "\x1b[39m", "\x1b[32m", "\x1b[33m", "\x1b[39m"
        bar = f"{Y}{'★' * n}{F}{D}{'·' * (len(QUESTS) - n)}{ND}"
        # Rows are "prefix US style US description" (US = \x1f): kitty-quests wraps the description
        # to the window, indented under itself, so narrow windows and split panes stay tidy.
        US = "\x1f"
        head = f"{B}NineLives quests{NB}   {bar}  {n}/{len(QUESTS)}   rank: {B}{rank}{NB}"
        rows = [head] + ([f"{D}next rank: {nxt[0]} at {nxt[1]} badges{ND}"] if nxt else []) + [""]
        width = max(len(q[1]) for q in QUESTS)
        upcoming = _next_quest()
        for qid, badge, _short, full in QUESTS:
            used = _uses.get(qid, 0)
            if used >= MASTER_AT:                 # mastered: a gold ✪, the count in full colour
                rows.append(f"  {Y}✪{F} {badge:<{width}}  {_earned.get(qid, ''):<10}  {f'{used}×':>4}  {US}{D}{US}{full}")
            elif qid in _earned:
                tally = f"{used}/{MASTER_AT}" if used else ""
                rows.append(f"  {G}✓{F} {D}{badge:<{width}}  {_earned[qid]:<10}  {tally:>5} {ND}{US}{D}{US}{full}")
            elif upcoming and qid == upcoming[0]:
                rows.append(f"  {Y}→{F} {B}{badge:<{width}}  {'next up':<10}  {'':>5} {NB}{US}{B}{US}{full}")
            else:
                rows.append(f"  {D}·{ND} {badge:<{width}}  {'':<10}  {'':>5} {US}{US}{full}")
        m = len(_mastered())
        rows += ["", f"{D}Use a shortcut once to earn its badge, {MASTER_AT} times to master it (✪)"
                     f"{f': {m} mastered' if m else ''}.{ND}",
                 f"{D}kitty-quests off hides quests (badges are kept).{ND}"]
        _write_atomic(QUEST_LIST_FILE, "\n".join(rows) + "\n")
        q = _next_quest()
        _write_atomic(NEXT_QUEST_FILE, (q[3] + "\n") if q else "")
    except OSError:
        pass


def _notify(title: str, body: str) -> None:
    if os.environ.get("NINELIVES_QUIET"):            # a dev/test kitty: no desktop notifications
        return
    try:
        subprocess.Popen(_notify_cmd(title, body),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


def _notify_cmd(title: str, body: str) -> list:
    if IS_MACOS:
        # The text goes to the script as arguments, never into its source. (osascript would read
        # a first argument starting with "-" as an option.)
        return ["osascript", "-e", "on run argv",
                "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
                "-e", "end run", " " + title if title.startswith("-") else title, body]
    return ["gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications",
            "--object-path", "/org/freedesktop/Notifications",
            "--method", "org.freedesktop.Notifications.Notify",
            "NineLives", "0", "starred-symbolic", title, body, "[]", "{}", "6000"]


def _count_use(qid: str, write: bool = True) -> None:
    """One more use of a learned shortcut; the MASTER_AT-th masters it: the line under "+ New tab"
    sparkles "mastered: …", the gold wave runs, and the badge sound plays (no notification: it's a
    quiet milestone, not news). write: rewrite quests.txt, whose n/10 tally kitty-quests shows
    (the caller does it when it writes the files itself anyway)."""
    _uses[qid] = _uses.get(qid, 0) + 1
    try:
        _write_atomic(USES_FILE, "".join(f"{q[0]}\t{_uses[q[0]]}\n" for q in QUESTS if q[0] in _uses))
    except OSError:
        pass
    if write:
        _write_quest_files(badges=False)
    if _uses[qid] == MASTER_AT:
        global _wave_start
        _badge_shown.update(id=qid, until=time.monotonic() + BADGE_SECONDS, rank=False, mastered=True)
        _wave_start = _frame
        _play("badge")
        try:
            for tm in get_boss().all_tab_managers:
                tm.mark_tab_bar_dirty()
        except Exception:
            pass


def _quest_done(qid: str) -> None:
    if qid not in QUEST_BY_ID or os.path.exists(QUESTS_OFF):
        return
    if qid in _earned:
        _count_use(qid)
        return
    _uses[qid] = 0                       # the first use earns the badge; _count_use makes it 1
    _count_use(qid, write=False)
    before = _rank(len(_earned))[0]
    _earned[qid] = time.strftime("%Y-%m-%d")
    _write_quest_files()
    n = len(_earned)
    rank = _rank(n)[0]
    global _wave_start
    _badge_shown.update(id=qid, until=time.monotonic() + BADGE_SECONDS, rank=rank != before, mastered=False)
    _wave_start = _frame
    _play("rank" if rank != before else "badge")
    body = f"{QUEST_BY_ID[qid][3]}\n★ {n}/{len(QUESTS)}"
    if rank != before:
        body += f" · new rank: {rank}!"
    nxt = _next_quest()
    if nxt:
        body += f"\nNext quest: {nxt[3]}"
    _notify(f"Badge earned: {QUEST_BY_ID[qid][1]}", body)
    try:
        for tm in get_boss().all_tab_managers:
            tm.mark_tab_bar_dirty()
    except Exception:
        pass


def _quest_action(func: str, args) -> None:
    """Called for every shortcut kitty runs."""
    if _clicking["on"]:
        return                          # a sidebar button, not the key: no badge
    qid = ACTION_QUEST.get(func)
    text = " ".join(str(a) for a in (args or ()))
    if func == "launch":
        finder = re.search(r"tab-finder\.py\"?\s+(search|waiting)\b", text)
        qid = ("split" if "split" in text else "help" if "shortcuts.sh" in text
               else "mute" if "sounds-off" in text else finder.group(1) if finder else None)
    elif func == "kitten":
        qid = "hints" if "hints" in text else "unicode" if "unicode_input" in text else None
    if qid:
        _quest_done(qid)


GOLD, FG = "\x1b[33m", "\x1b[39m"   # palette gold (theme-aware) for the ★ and the sparkle only


_quest_day = {"day": None}
COACH_SECONDS, COACH_EVERY = 6.0, 90.0
_coach = {"text": "", "until": 0.0, "last": -999.0}


def _tab_clicked(tm, x, y, button, action) -> None:
    """You clicked a tab with the mouse: until you've earned the Jumper badge, the line under
    "+ New tab" says which key does the same (at most every COACH_EVERY seconds, so it never nags)."""
    try:
        from kitty.fast_data_types import GLFW_MOUSE_BUTTON_LEFT, GLFW_PRESS
        if button != GLFW_MOUSE_BUTTON_LEFT or action != GLFW_PRESS or "jump" in _earned:
            return
        if os.path.exists(QUESTS_OFF):
            return
        now = time.monotonic()
        if now - _coach["last"] < COACH_EVERY:
            return
        tab_id = tm.tab_bar.tab_id_at(x, y)
        ids = [t.id for t in tm.tabs_to_be_shown_in_tab_bar]
        if tab_id <= 0 or tab_id not in ids or ids.index(tab_id) >= 9:
            return
        n = ids.index(tab_id) + 1
        if tm.active_tab is not None and tm.active_tab.id == tab_id:
            return                                  # already there: nothing to teach
        _coach.update(text=f"Alt+{n} also gets here", until=now + COACH_SECONDS, last=now)
    except Exception:
        pass


def _shortest_fit(texts, room: int) -> str:
    """The first of `texts` (longest first) that fits `room` cells, or "": a shorter wording instead
    of a word cut in half."""
    return next((t for t in texts if t and _cells(t) <= room), "")


def _hint_forms(hint: str) -> tuple:
    """A quest's sidebar hint, "Ctrl+Alt+←  go to pane", and its shorter forms: the key with a
    one-space gap, then the key alone (the key is what the quest teaches)."""
    key, _, verb = hint.partition("  ")
    return (hint, f"{key} {verb}" if verb else "", key)


def _quest_line(width=None) -> str:
    """The line under "+ New tab": the badge just earned (sparkling), else the next quest. It fits
    `width` cells (the mark and its gap are 6) by taking a shorter wording, never by cutting one;
    with no room for any, the mark alone."""
    if os.path.exists(QUESTS_OFF):
        return ""
    room = (width or ROW_WIDTH) - 6
    now = time.monotonic()
    n = len(_earned)
    mark, words = f"{'★' + str(n):>3}", ()
    if _badge_shown["until"] > now and _badge_shown["id"] in QUEST_BY_ID:
        mark = f"{TWINKLE[_frame % len(TWINKLE)]:>3}"
        badge = QUEST_BY_ID[_badge_shown["id"]][1]
        if _badge_shown.get("rank"):
            words = (f"new rank: {_rank(n)[0]}!", f"{_rank(n)[0]}!")
        elif _badge_shown.get("mastered"):
            words = (f"mastered: {badge}!", f"mastered {badge}", f"{badge}!", "mastered!")
        else:
            words = (f"badge: {badge}!", f"{badge}!", "badge!")
    elif _coach["until"] > now:
        mark = f"{'→':>3}"
        words = (_coach["text"], _coach["text"].replace(" also", ""), _coach["text"].split(" ")[0])
    else:
        q = _next_quest()
        words = _hint_forms(q[2]) if q else (f"all done: {RANKS[-1][1]}!", "all done!")
    text = _shortest_fit(words, room)
    glyph = mark.rstrip("0123456789")                 # gold on the ★ only: the count is text (4.5:1),
    return f"{GOLD}{glyph}{FG}{mark[len(glyph):]}" + (f"   {text}" if text else "")   # gold isn't on light


def _quest_hit(qid: str) -> None:
    """For patches installed by an earlier load: always reach the current load's quest code."""
    try:
        import kitty.tab_bar as kt
        fn = getattr(kt, "_vye_quest_done", None)
        if fn:
            fn(qid)
    except Exception:
        pass


def _hook(name: str) -> None:
    """Patches stay installed across a config reload, so they reach the current load's code here."""
    try:
        import kitty.tab_bar as kt
        fn = getattr(kt, "_vye_hooks", {}).get(name)
        if fn:
            fn()
    except Exception:
        pass


def _patch_quest_actions() -> None:
    try:
        import kitty.boss as kb
    except Exception:
        return
    Boss = getattr(kb, "Boss", None)                  # renamed by a kitty update: no quests, no crash
    orig = getattr(Boss, "dispatch_action", None)
    if Boss is None or orig is None or getattr(orig, "_vye_patched", False):
        return

    def dispatch_action(self, key_action, *a, **k):
        try:
            import kitty.tab_bar as kt
            fn = getattr(kt, "_vye_quest_action", None)
            if fn and key_action is not None:
                fn(key_action.func, key_action.args)
        except Exception:
            pass
        return orig(self, key_action, *a, **k)
    dispatch_action._vye_patched = True
    Boss.dispatch_action = dispatch_action


# ---- Nine, the drawn cat that lives in the sidebar ----------------------------------------------------
# A silver tabby (config/cat/, drawn by scripts/make-cat.py) sits on the sidebar's floor under the
# tabs: it blinks and fidgets, now and then walks a few steps, goes up to the tab that needs you and
# points at it, hops when one finishes, sleeps at night (and after 3 quiet minutes) and can be
# dragged about. A click on it opens its speech bubble (what needs you, today's quest, a tip, a joke,
# a word: cat-helper.py's suggestions) with Go there ↵ / Next tip › and a × to close it. It speaks up
# by itself too, briefly and rarely: a tab needs you, a tab finished, a badge, now and then a tip
# (kitty-cat talk on | events | off), with a soft meow (kitty-cat sounds off), never while you
# type, never the same thing twice in a row (nine.py's Memory). The bubble floats with the cat,
# its tail pointing at it; the words come out at a steady pace while its mouth moves.
#
# How: kitty draws the sidebar from a Screen of its own (TabBar.screen) with the same code as a
# terminal window, pictures included. Its pictures go in as kitty graphics-protocol commands, fed to
# that Screen's parser (Screen.restore_scrollback) from inside kitty:
#   - kitty makes the sidebar's Screen with no window id, and a picture is sent to the GPU only for a
#     Screen that has one (graphics.c), so the cat's sidebar gets a new Screen tied to one of its
#     kitty window's windows (_cat_adopt), and gets it again before sending pictures if that window
#     closed. With a window id a graphics reply would be typed into that window's program: every
#     command is quiet (q=2), and _cat_feed lets nothing but our own graphics commands through (a BEL
#     there would make kitty ask the desktop for attention, which NineLives never does).
#   - every sidebar redraw erases the screen, which takes pictures off and frees the ones nothing
#     shows: each picture also has a placement that is never drawn (U=1), and the cat and its bubble
#     are put back at the end of every redraw (_cat_settle, from _fit_vertical).
#   - it moves a pixel at a time (a cell plus a pixel offset); a 30-a-second timer runs only while it
#     walks (CLIMB_FPS on the way to a tab and back), another only while it talks; neither redraws the
#     sidebar's text. A picture is sent only while the window its Screen is tied to is open (sent
#     through a closed one, kitty never uploads it and draws it solid black: _cat_window_ok).
#   - pictures can't leave the sidebar (kitty clips them at its edge): the cat and its bubble stay in it
#     (by a tab it points at, only the empty strip right of its frames goes past the edge: nine.py's
#     RIGHT_EDGE). A picture placed by rows with a part-row offset is drawn that much shorter
#     (graphics.c puts its bottom on a row's edge): the frames go in with see-through rows below them
#     and each placement takes the source rows that fill what kitty draws, so the cat is the same size
#     at every pixel of a hop (_cat_fit); where it rests its frame's top is on a whole row.
# The bubble is a picture (nine.py's Bubble, its words drawn with kitty's own text renderer); the
# words are a picture of their own, shown a little more at a time by cropping it. Where kitty can't
# draw text that way, the bubble is drawn in the sidebar's cells instead (_bubble_draw_cells).
# Where: on the floor (the bottom rows) while the tabs leave room for it; when they fill the sidebar,
# small at the end of "+ New tab"; with no room even for that, or on a kitty without what it needs,
# the cat face at the end of "+ New tab" (_cat_face) as before.
CAT_TALK = os.path.join(CONFIG_DIR, "cat-talk")               # "events" or "off"; missing: on
CAT_SOUNDS_OFF = os.path.join(CONFIG_DIR, "cat-sounds-off")
CAT_EYES_OFF = os.path.join(CONFIG_DIR, "cat-eyes-off")      # the eyes look ahead, not at the mouse
SPRITE_BASE = 4200           # image ids in the sidebar's own graphics manager (nothing else draws there)
BUB_BODY, BUB_TEXT, BUB_TAIL_DOWN, BUB_TAIL_UP = SPRITE_BASE + 100, SPRITE_BASE + 101, SPRITE_BASE + 102, SPRITE_BASE + 103
BUB_MARGIN = 8                                 # px (at 20 px rows) the bubble keeps clear of the sidebar's edges
KEEP_P, BODY_P, MOUTH_P, EYES_P = 1, 7, 8, 9
BUB_P, LINES_P, PART_P, TAIL_P = 20, 21, 22, 23
FLOOR_ROWS, SMALL_ROWS = 4, 2   # (FLOOR_ROWS: the fewest rows a cat on the floor takes)
CAT_SIZE = os.path.join(CONFIG_DIR, "cat-size")               # small, medium; missing: large
CAT_FLOAT_LOCK = "cat-float.lock"           # in the state folder: the floating cat's launcher's pid while it runs
_cat_prefs = {"at": -1e9, "size": "large", "away": False, "eyes": True, "gender": "she"}   # looked at once a second (_cat_prefs_check)
PAD_ID = -20                 # made-up sidebar entries that keep the floor free (_lay_out)
DRAWN = ("floor", "small")
WALK_FPS, TALK_FPS = 30.0, 30.0
CLIMB_FPS = 120.0            # the walking timer on the way to a tab and back (the hops, the size change): more
                             # often than the screen draws, so no frame shows it standing still mid-hop
PAD_SHARE = 3                # a frame goes in with a third of its height of see-through rows below it (_cat_fit)
GROW_SECONDS = 0.2           # a size smaller at the foot of a climb, its own size again back on the floor
WALK_SPEED, CLIMB_SPEED = 45.0, 180.0       # px a second
CHARS_PER_SECOND = 50.0      # the words' pace (nine.py's Reveal: word by word, a short line a little quicker)
WANDER_EVERY = (40.0, 110.0)                # seconds between little walks
VISIT_SECONDS = 20.0
PERCH_SECONDS = 30.0         # dropped somewhere up the sidebar: it sits there this long
SAY_HOLD = 7.0               # a line it said by itself stays this long after its last word
ASK_HOLD = 90.0              # a bubble you opened: until × or this long
UNPROMPTED_GAP = 180.0       # at most one line by itself every 3 minutes
TIP_EVERY = (1500.0, 2700.0)                # and a tip every 25 to 45 minutes (kitty-cat talk on)
TYPING_QUIET = 4.0           # not while the window you're in changed this recently
CAT_DRAG_ID = 2 ** 31 - 11   # what kitty is told is being dragged while you carry the cat (no tab has it)
NEXT_WORDS = {"waiting": "tab", "error": "tab", "done": "tab", "hello": "hello", "badge": "badge",
              "quest": "quest", "tip": "tip", "joke": "joke", "word": "word"}
_cat_modes: dict = {}        # os window id -> where its cat is (floor, small, text, off)
_cat_drag: dict = {}         # os window id -> a press on the cat that may become a drag
_cat_talk = {"last": -1e9, "tip_at": None, "typing": {}, "memory": None}
_mods = {}


def _load(name: str, file: str):
    """A file next to this one (cat-helper.py, nine.py), loaded once, or None."""
    if name not in _mods:
        try:
            import importlib.util
            here = os.path.dirname(os.path.abspath(globals().get("__file__") or os.path.join(CONFIG_DIR, "tab_bar.py")))
            spec = importlib.util.spec_from_file_location(name, os.path.join(here, file))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _mods[name] = mod
        except Exception:
            _mods[name] = None
    return _mods[name]


def _ch():
    """cat-helper.py: the suggestions, the cell bubble, the frame lists."""
    return _load("ninelives_cat_helper", "cat-helper.py")


def _nine():
    """nine.py: the cat's moves, walking, talking, its bubble picture and its memory."""
    return _load("ninelives_nine", "nine.py")


def _memory():
    if _cat_talk["memory"] is None:
        _cat_talk["memory"] = _nine().Memory(os.path.join(QUEST_DIR, "cat-said"))
    return _cat_talk["memory"]


def _cat_dir() -> str:
    here = os.path.dirname(os.path.abspath(globals().get("__file__") or os.path.join(CONFIG_DIR, "tab_bar.py")))
    return os.path.join(here, "cat")


def _talk_setting() -> str:
    """on, events (only news about your tabs) or off: kitty-cat talk, the settings list."""
    try:
        with open(CAT_TALK, encoding="utf-8") as f:
            v = f.read().strip()
        return v if v in ("events", "off") else "on"
    except OSError:
        return "on"


def _moves(name: str) -> list:
    return [list(x) for x in _nine().MOVES[name]]


# -- the graphics commands --------------------------------------------------------------------------
_APC_RE = re.compile(b"\x1b_G([A-Za-z0-9=,-]*)(?:;([A-Za-z0-9+/=]*))?\x1b\\\\")


def _gfx(control: str, data: bytes = b"") -> bytes:
    """One graphics command, quiet (q=2: kitty answers nothing); data goes base64 in chunks of 4096,
    the first with the keys, the rest with m= only."""
    control += ",q=2"
    if not data:
        return b"\x1b_G" + control.encode("ascii") + b"\x1b\\"
    import base64
    b64 = base64.standard_b64encode(data)
    parts = [b64[i:i + 4096] for i in range(0, len(b64), 4096)]
    out = []
    for i, p in enumerate(parts):
        head = (control + "," if i == 0 else "") + f"m={1 if i < len(parts) - 1 else 0}"
        out.append(b"\x1b_G" + head.encode("ascii") + b";" + p + b"\x1b\\")
    return b"".join(out)


def _gfx_only(data: bytes) -> bool:
    """True when data is nothing but whole graphics commands, each quiet (q=2), a chunked one's
    later chunks carrying m= alone: nothing else may reach the sidebar's parser."""
    pos, more = 0, False
    while pos < len(data):
        m = _APC_RE.match(data, pos)
        if m is None:
            return False
        items = m.group(1).split(b",") if m.group(1) else []
        if any(b"=" not in kv for kv in items):
            return False
        keys = dict(kv.split(b"=", 1) for kv in items)
        if more:
            if set(keys) != {b"m"}:
                return False
        elif keys.get(b"q") != b"2":
            return False
        more = keys.get(b"m") == b"1"
        pos = m.end()
    return pos > 0 and not more


def _cat_feed(screen, data: bytes) -> None:
    if not _gfx_only(data):
        raise ValueError("only quiet graphics commands go to the sidebar")
    screen.restore_scrollback(data)


def _at(screen, x: float, y: float, cw: int, ch: int, cmd: bytes) -> None:
    """Feed a placement command with the sidebar's cursor at pixel (x, y): its cell, and the rest
    of the way as the command's X= Y= (put in here)."""
    col, xo = divmod(max(0, int(round(x))), cw)
    row, yo = divmod(max(0, int(round(y))), ch)
    col, row = min(col, max(0, screen.columns - 1)), min(row, max(0, screen.lines - 1))
    cx, cy = screen.cursor.x, screen.cursor.y
    try:
        screen.cursor.x, screen.cursor.y = col, row
        _cat_feed(screen, cmd.replace(b"X=?,Y=?", f"X={xo},Y={yo}".encode()))
    finally:
        screen.cursor.x, screen.cursor.y = cx, cy


def _png_pad(data: bytes, extra: int):
    """The PNG with `extra` see-through rows added below its picture, or None when it isn't one this
    can do that to (8-bit, not interlaced, RGBA or a palette with a see-through colour: the cat's
    frames are). Only zlib's own speed: no pixel is touched in Python."""
    import struct
    import zlib
    if extra <= 0 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos, head, idat, keep = 8, None, [], []
    try:
        while pos + 8 <= len(data):
            n, kind = struct.unpack(">I4s", data[pos:pos + 8])
            body = data[pos + 8:pos + 8 + n]
            pos += 12 + n
            if kind == b"IHDR":
                head = list(struct.unpack(">IIBBBBB", body))
            elif kind == b"IDAT":
                idat.append(body)
            elif kind == b"IEND":
                break
            elif kind in (b"PLTE", b"tRNS"):
                keep.append((kind, body))
        w, h, depth, colour, _, _, laced = head
        if depth != 8 or laced or not idat:
            return None
        if colour == 6:
            row = bytes(4 * w)
        elif colour == 3:
            clear = dict(keep).get(b"tRNS", b"").find(b"\x00")
            if clear < 0:
                return None
            row = bytes([clear]) * w
        else:
            return None
        raw = zlib.decompress(b"".join(idat))
        if len(raw) != h * (1 + len(row)):
            return None
    except Exception:
        return None
    raw += (b"\x00" + row) * extra                    # (filter byte 0: the row as it is)
    head[1] = h + extra

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    return (data[:8] + chunk(b"IHDR", struct.pack(">IIBBBBB", *head)) + b"".join(chunk(k, b) for k, b in keep)
            + chunk(b"IDAT", zlib.compress(raw, 1)) + chunk(b"IEND", b""))   # (fed locally: speed, not size)


def _cat_fit(y: float, px: float, size: int, tall: int, ch: int) -> tuple:
    """(r=, h=) for a frame `size` px square, its picture `tall` px high (see-through rows below the
    frame: _png_pad), drawn px tall with its top at y. kitty draws a placement of r rows that starts
    Y px down its first row Y px shorter (graphics.c: its bottom stays on a row's edge) and as wide as
    that height makes it, so taking r rows and the source rows that fill exactly r × ch − Y draws the
    frame px tall wherever it is, the cut going into the empty rows below it. Without that room:
    its own rows and the frame alone (a part-row offset then draws it that much smaller)."""
    import math
    yo = max(0, int(round(y))) % max(1, ch)
    rows = max(1, math.ceil((yo + px) / max(1, ch) - 1e-6))
    h = int(round((rows * ch - yo) * size / max(1.0, px)))
    if h > tall:
        return max(1, int(round(px / max(1, ch)))), size
    return rows, max(size, h)


_png_cache: dict = {}
_padded_cache: dict = {}


def _cat_png_padded(size: int, name: str, data: bytes):
    """A frame with its see-through rows below it (_png_pad), made once per frame, size and she/he."""
    key = (size, name, _cat_prefs.get("gender", "she"), size // PAD_SHARE)
    if key not in _padded_cache:
        _padded_cache[key] = _png_pad(data, size // PAD_SHARE)
    return _padded_cache[key]


def _cat_png(size: int, name: str):
    gender = _cat_prefs.get("gender", "she")
    key = (size, name, gender)
    if key not in _png_cache:
        nine = _nine()
        path = (nine.frame_path(_cat_dir(), size, name, gender) if hasattr(nine, "frame_path")
                else os.path.join(_cat_dir(), str(size), name + ".png"))
        try:
            with open(path, "rb") as f:
                _png_cache[key] = f.read()
        except OSError:
            _png_cache[key] = None
    return _png_cache[key]


def _cat_loaded(s, g) -> tuple:
    """What the frames in a Screen were sent for: that Screen, the size, she or he."""
    return (id(s), g["size"], _cat_prefs.get("gender", "she"))


def _cat_iid(name: str) -> int:
    ch = _ch()
    if name.startswith("mouth-"):
        return SPRITE_BASE + 80 + ch.MOUTHS.index(name[6:])
    if name.startswith("eyes-"):
        return SPRITE_BASE + 60 + _nine().EYES.index(name[5:])
    return SPRITE_BASE + ch.FRAMES.index(name)


def _eye_names() -> tuple:
    """The eye patches (nine.py's EYES), none if this nine.py has no eyes."""
    return tuple(f"eyes-{w}" for w in getattr(_nine(), "EYES", ()))


# -- sizes and places ------------------------------------------------------------------------------
def _cat_rows(cell_h: int, want: int = FLOOR_ROWS) -> int:
    """How many rows tall: `want`, fewer when that is taller than the biggest frames (never scaled up)."""
    return max(1, min(want, 384 // max(1, cell_h)))


def _cat_rows_wanted(ch: int) -> list:
    """The rows a cat on the floor may take, biggest first: the cat-size setting's (as near its px as
    whole rows get), then the smaller sizes' (so a busy sidebar shrinks it before it gives up the
    floor), never fewer than FLOOR_ROWS."""
    if _cat_prefs["at"] < -1e8:                       # (the first layout: once, not a second late)
        _cat_prefs_check(time.monotonic())
    nine = _nine()
    sizes = getattr(nine, "CAT_SIZES", None) or {"large": FLOOR_ROWS * ch}
    want = sizes.get(_cat_prefs["size"], max(sizes.values()))
    out = []
    for px in sorted((v for v in sizes.values() if v <= want), reverse=True):
        rows = max(min(FLOOR_ROWS, _cat_rows(ch)), _cat_rows(ch, int(px / max(1, ch) + 0.5)))
        if rows not in out:
            out.append(rows)
    return out or [_cat_rows(ch)]


def _float_running(state: str = "") -> bool:
    """The floating cat (cat-float.py) runs: its launcher wrote its pid in its lock file, and a
    process with that pid runs cat-float.py. Only reads (taking the lock, even for a moment, could
    make a launcher starting just then think one runs already)."""
    try:
        with open(os.path.join(state or QUEST_DIR, CAT_FLOAT_LOCK), encoding="utf-8") as f:
            pid = int(f.read(32).strip() or 0)
    except (OSError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return b"cat-float" in f.read()
    except OSError:
        return True                                   # (no /proc: the pid will do)


def _cat_prefs_check(now: float) -> bool:
    """Once a second (from the cat's timer, never in a redraw): the cat-size and cat-gender
    settings, and whether the floating cat runs (then the sidebar's steps aside: only one Nine at a
    time). True if any changed (lay the sidebars out again; new frames for a new gender)."""
    if now - _cat_prefs["at"] < 1.0:
        return False
    _cat_prefs["at"] = now
    nine = _nine()
    size = nine.cat_size(CONFIG_DIR) if nine is not None and hasattr(nine, "cat_size") else "large"
    gender = nine.cat_gender(CONFIG_DIR) if nine is not None and hasattr(nine, "cat_gender") else "she"
    away = _float_running()
    _cat_prefs["eyes"] = not os.path.exists(CAT_EYES_OFF)      # (kitty-cat eyes: no new layout needed)
    changed = (size, away, gender) != (_cat_prefs["size"], _cat_prefs["away"], _cat_prefs["gender"])
    _cat_prefs["size"], _cat_prefs["away"], _cat_prefs["gender"] = size, away, gender
    return changed


def _cat_hidden() -> bool:
    """No cat in the sidebar, not even the text one: kitty-cat off, or the floating cat is out."""
    return _cat_prefs["away"] or os.path.exists(CAT_OFF)


def _cat_size(px: int) -> int:
    """The frames to show for a cat px tall: the smallest at least that big (kitty scales it down)."""
    return next((s for s in (96, 192, 384) if s >= px), 384)


def _visit_rows(ch: int, rows: int) -> int:
    """How many rows tall it is by a tab it points at: the next smaller cat size's (nine.py's
    CAT_SIZES), so it covers less of the tab's words; the smallest stays as it is."""
    sizes = getattr(_nine(), "CAT_SIZES", None) or {}
    least = min(FLOOR_ROWS, _cat_rows(ch))
    smaller = [r for r in {max(least, _cat_rows(ch, int(px / max(1, ch) + 0.5))) for px in sizes.values()} if r < rows]
    return max(smaller) if smaller else rows


def _cat_px(st) -> int:
    """How tall the cat is drawn now (px): its visit size while it is small (_cat_resize)."""
    g = st["geom"]
    return g.get("vpx", g["px"]) if st.get("small") else g["px"]


def _cat_rows_now(st) -> int:
    g = st["geom"]
    return g.get("vrows", g["rows"]) if st.get("small") else g["rows"]


def _cat_floor(st) -> float:
    """Its y with its feet on the sidebar's bottom, at the size it is drawn now."""
    return st["geom"]["height"] - _cat_px(st)


def _right_edge() -> float:
    """The part of a frame's width the cat is drawn in (nine.py's RIGHT_EDGE; the rest is empty)."""
    return getattr(_nine(), "RIGHT_EDGE", 1.0)


def _cat_resize(st, small: bool) -> None:
    """Smaller (at the foot of the climb up to a tab) or its own size again (back on the floor): the
    right edge of what is drawn of it and its feet stay where they were, all of it inside the sidebar.
    It is drawn changing size smoothly over GROW_SECONDS, crouched, before it moves on (_cat_drawn)."""
    g = st.get("geom")
    if g is None or bool(st.get("small")) == small:
        return
    old = _cat_px(st)
    st["small"] = small
    new = _cat_px(st)
    re = _right_edge()
    right = g["width"] - (new * re if small else new)
    st["x"] = min(max(0.0, st["x"] + re * (old - new)), max(0.0, right))
    st["y"] = min(max(0.0, st["y"] + old - new), _cat_floor(st))
    st["grow"] = {"from": float(old), "start": time.monotonic()}
    try:
        _timer_on("walk", CLIMB_FPS)                  # (the walking timer draws it changing size)
    except Exception:
        pass


def _cat_growing(st, now: float) -> bool:
    gr = st.get("grow")
    if gr is not None and now - gr["start"] >= GROW_SECONDS:
        st["grow"] = gr = None
    return gr is not None


def _cat_drawn(st, now: float, frame: str = "") -> tuple:
    """(x, y, px): where its frame is drawn and how tall. Its place and size, but while it changes
    size (_cat_resize) the size in between, eased, its feet and the right edge of what is drawn of it
    where they are (so the frame is never drawn out of the sidebar's bottom), crouched (hop-low, put
    that frame's lift lower as a hop does: nine.py's LIFT)."""
    c = st.get("climb")
    climbing = c is not None and bool(st["path"])
    y = st["y"] + (c.get("dy", 0.0) if climbing else 0.0)   # (mid-hop: the hop's lift in it)
    px = float(_cat_px(st))
    growing = _cat_growing(st, now)
    lift = 0.0
    if not climbing and (growing or (st["path"] and abs(st["path"][0][1] - st["y"]) > abs(st["path"][0][0] - st["x"]))):
        lift = getattr(_nine(), "LIFT", {}).get(frame, 0.0)   # (crouched, or a hop about to start)
    if not growing:
        return st["x"], y + lift * px, px
    t = max(0.0, min(1.0, (now - st["grow"]["start"]) / GROW_SECONDS))
    e = t * t * (3 - 2 * t)
    p = st["grow"]["from"] + (px - st["grow"]["from"]) * e
    return st["x"] + _right_edge() * (px - p), y + px - p + lift * p, p


def _cell(bar) -> tuple:
    s = bar.screen
    cw = int(getattr(bar, "cell_width", 0) or 10)
    ch = getattr(bar, "cell_height", None)
    if not ch:
        g = bar.window_geometry
        ch = max(1, (g.bottom - g.top) // max(1, s.lines))
    return cw, int(ch)


def _cat_state(bar) -> dict:
    """The cat of one sidebar, kept on its TabBar: per kitty window, kept over a config reload."""
    st = getattr(bar, "_vye_cat", None)
    if not isinstance(st, dict):
        st = {}
        try:
            bar._vye_cat = st
        except Exception:
            pass
    now = time.monotonic()
    for k, v in (("mode", None), ("pad", 0), ("x", None), ("y", None), ("path", []), ("facing", 1),
                 ("phase", 0.0), ("queue", []), ("shown", None), ("loaded", None), ("spot", "floor"),
                 ("visit", None), ("until", 0.0), ("next_wander", now + 20.0), ("seen", None),
                 ("bubble", None), ("geom", None), ("roll", 0), ("failed", False), ("errors", 0),
                 ("noted", None), ("frozen", False), ("home_x", None), ("carried", False),
                 ("climb", None), ("rows", None), ("eyes", ""), ("gaze", None), ("small", False),
                 ("grow", None)):
        st.setdefault(k, v)
    return st


_internals = {"ok": None}


def _cat_possible() -> bool:
    """kitty has what the drawn cat needs (a Screen to make, a parser to feed), and its pictures,
    cat-helper.py and nine.py are there. Else the text cat."""
    if _internals["ok"] is None:
        ok = False
        try:
            from kitty.fast_data_types import Screen
            ch, nine = _ch(), _nine()
            ok = (ch is not None and nine is not None and hasattr(Screen, "restore_scrollback") and all(
                hasattr(ch, n) for n in ("FRAMES", "MOUTHS", "MOUTH", "bubble", "suggestions", "Helper"))
                and _cat_png(96, "idle") is not None)
        except Exception:
            ok = False
        _internals["ok"] = ok
    return _internals["ok"]


def _cat_choose(bar, st, hidden: int) -> tuple:
    """(where the cat goes, how many rows to keep free for it) from the sidebar just laid out:
    "floor" when the tabs leave it FLOOR_ROWS rows at the bottom with kitty's blank lines between
    them, or without those when kitty would drop them anyway (then the second number says how many
    rows to keep), "small" at the end of "+ New tab", "text" (the cat face) or "off"."""
    if _cat_hidden():
        return "off", 0
    if st.get("failed") or not _cat_possible():
        return "text", 0
    s = bar.screen
    lines, cols = s.lines, s.columns
    cw, ch = _cell(bar)
    real = sorted((e for e in bar.tab_extents if e.tab_id > PAD_ID), key=lambda e: e.y.start)
    if (not hidden and real and getattr(bar, "tab_bar_align", "start") == "start"
            and real[0].y.start == 0):
        # (the rows without the current tab's gap line, if it has one: kitty's blank rows space
        # the tabs instead; `extra`: that line, which a folded sidebar needs too, _lay_out)
        gap = getattr(bar, "_vye_gap", None)
        h = sum(e.y.end - e.y.start + 1 for e in real) - (gap == "on")
        extra = 1 if gap in ("on", "off") else 0
        gaps = len(real) - 1                          # kitty's blank rows between the entries
        sizes = [r for r in _cat_rows_wanted(ch) if r >= 2 and r * ch * 1.5 <= cols * cw]
        for rows in sizes:                            # its size, smaller if that's what fits
            if h + gaps + rows <= lines:
                st["rows"] = rows
                return "floor", 0
        # the floor never costs the blank rows between tabs while they fit (without them the tabs
        # run together: The Sidebar, "Space between tabs"); only when kitty drops them anyway.
        # Nor the current tab's gap row then (_lay_out): a smaller cat, else small by "+ New tab"
        for rows in (sizes if h + gaps > lines else ()):
            if h + extra + rows <= lines:
                st["rows"] = rows
                return "floor", rows
    new = next((e for e in real if e.tab_id == -1), None)
    small = _cat_rows(ch, SMALL_ROWS)
    if new is not None and new.y.end - new.y.start + 1 >= small and small >= 2 and cols >= 18:
        return "small", 0
    return "text", 0


def _pad_entries(bar, data, rows: int) -> tuple:
    """Blank made-up entries `rows` lines tall in all, put after "+ New tab": kitty can't fit them
    with its blank lines between tabs, so it drops those and the floor stays free."""
    most = max(1, int(getattr(bar, "max_tab_title_lines", 1) or 1))
    out, left, i = [], rows, 0
    last = data[-1]
    while left > 0:
        h = min(most, left)
        out.append(last._replace(title=" " + "\n " * (h - 1), tab_id=PAD_ID - 1 - i, is_active=False))
        left -= h
        i += 1
    return tuple(out)


def _unpad(bar) -> None:
    """Take the made-up entries out again: no tab there, and the sidebar's own colour."""
    import kitty.tab_bar as kt
    pads = [e for e in bar.tab_extents if e.tab_id <= PAD_ID]
    if not pads:
        return
    bar.tab_extents = tuple(e for e in bar.tab_extents if e.tab_id > PAD_ID)
    s = bar.screen
    for e in pads:
        for row in range(e.y.start, e.y.end + 1):
            s.cursor.x, s.cursor.y = 0, row
            try:
                s.cursor.reset_display_attrs()
            except Exception:
                pass
            s.cursor.bg = kt.as_rgb(kt.color_as_int(bar.draw_data.default_bg))
            s.erase_in_line(2, False)


def _label_kind(mode) -> str:
    return {"floor": "none", "off": "none", "small": "small"}.get(mode, "text")


# -- after each sidebar redraw ------------------------------------------------------------------------
def _cat_settle(bar, st) -> None:
    """The sidebar was just drawn: where the cat is now (the floor may have moved), its pictures put
    back (the redraw took them off), its bubble too. (Runs inside kitty's redraw: nothing slow, no
    files; a bubble that no longer fits how the cat is drawn is made again by _bubble_refit.)"""
    mode = st["mode"]
    wid = getattr(bar, "os_window_id", 0)
    _cat_modes[wid] = mode
    st["shown"] = None                               # (the redraw erased them)
    b = st.get("bubble")
    if b is not None:
        b["placed"] = None
    s = bar.screen
    cw, ch = _cell(bar)
    lines, cols = s.lines, s.columns
    width = cols * cw
    if mode == "floor":
        rows = st.get("rows") or _cat_rows(ch)        # (_cat_choose's)
        size = rows * ch
        floor_y = (lines - rows) * ch
        vrows = _visit_rows(ch, rows)
        st["geom"] = {"rows": rows, "px": size, "size": _cat_size(size), "floor_y": floor_y, "width": width,
                      "height": lines * ch, "cw": cw, "ch": ch, "lines": lines, "cols": cols,
                      "vrows": vrows, "vpx": vrows * ch}
        if st["x"] is None or st["spot"] == "small":
            st["x"], st["y"], st["spot"], st["small"] = width * 0.06, floor_y, "floor", False
        if st["home_x"] is None:
            st["home_x"] = st["x"]
        if st.get("small") and st["spot"] == "floor" and not st["path"] and not st.get("carried"):
            _cat_resize(st, False)
        now_px = _cat_px(st)
        st["x"] = min(max(0.0, st["x"]), max(0.0, width - (now_px * _right_edge() if st.get("small") else now_px)))
        st["y"] = min(max(0.0, st["y"]), _cat_floor(st))
        if st["spot"] == "floor" and not st["path"]:
            st["y"] = _cat_floor(st)
        if st["spot"] == "visit":
            spot = _visit_spot(bar, st, st.get("visit"))
            if spot is None:
                _cat_go_home(st)
            elif not st["path"]:
                st["x"], st["y"] = spot
            else:
                st["path"][-1] = spot
    elif mode == "small":
        rows = _cat_rows(ch, SMALL_ROWS)
        size = rows * ch
        new = next((e for e in bar.tab_extents if e.tab_id == -1), None)
        ncols = -(-size // cw)
        st["geom"] = {"rows": rows, "px": size, "size": _cat_size(size), "floor_y": 0, "width": width,
                      "height": lines * ch, "cw": cw, "ch": ch, "lines": lines, "cols": cols}
        st["path"], st["spot"], st["small"] = [], "small", False
        st["x"] = float(max(0, cols - 1 - ncols) * cw)
        st["y"] = float((new.y.start if new is not None else 0) * ch)
    else:
        st["geom"] = None
        if mode == "off":
            st["bubble"] = None
    b = st.get("bubble")
    if b is not None and not b.get("image"):
        try:
            _bubble_draw_cells(bar, st)
        except Exception:
            st["bubble"] = None
    if mode in DRAWN:
        _cat_place(bar, st, force=True)
    # (cat.txt is written from the cat's timer, _cat_tick_one: no file I/O in kitty's redraw)


def _visit_spot(bar, st, tab_id):
    """Where the cat sits to point at a tab, at its visit size (_visit_rows): flush against the
    sidebar's right edge, its paw at the tab's middle (nine.py's point_spot). None if that tab
    isn't shown."""
    g = st.get("geom")
    e = next((e for e in bar.tab_extents if e.tab_id == tab_id), None) if tab_id else None
    if g is None or e is None:
        return None
    px, ch = g.get("vpx", g["px"]), g["ch"]
    nine = _nine()
    if hasattr(nine, "point_spot"):
        return nine.point_spot(e.y.start * ch, (e.y.end + 1) * ch, px, ch, g["width"], g["height"] - px)
    return (max(0.0, g["width"] - px), min(max(0.0, e.y.start * ch + ch * 0.5 - px * 0.58), g["height"] - px))


def _cat_go_home(st) -> None:
    g = st.get("geom")
    st["visit"] = None
    st["spot"] = "floor"
    if g is None:
        return
    hx = st.get("home_x")
    if hx is None:
        hx = g["width"] * 0.06
    _cat_walk(st, (hx, g["floor_y"]))


def _cat_walk(st, target) -> None:
    """Off to target: down to the floor, along it, up (nine.py's route). Small (after a visit) and
    going back to the floor: down to where it grows back as it lands (_cat_resize keeps its right
    edge, so it drifts there over the hops instead of jumping), then along the floor. Going up to a
    tab at its own size: along the floor as far right as all of it fits; it shrinks on its first hop."""
    g = st["geom"]
    re = _right_edge()
    small, big = g.get("vpx", g["px"]), g["px"]
    if st.get("small") and st["spot"] != "visit" and target[1] >= g["floor_y"] - 0.5:
        land = min(max(0.0, st["x"] + re * (small - big)), max(0.0, g["width"] - big))
        pts = [(land - re * (small - big), _cat_floor(st))]
        if abs(target[0] - land) > 1:
            pts.append((target[0], g["floor_y"]))
    else:
        pts = _nine().route((st["x"], st["y"]), target, _cat_floor(st))
        if st["spot"] == "visit" and not st.get("small") and small < big:
            start = min(target[0] - re * (big - small), max(0.0, g["width"] - big))
            pts = [(start, y) if (x, y) != tuple(target) and abs(x - target[0]) < 0.5 else (x, y) for x, y in pts]
    st["path"] = pts
    _timer_on("walk")


# -- what it shows ---------------------------------------------------------------------------------
def _cat_frame(st, now: float) -> str:
    b = st.get("bubble")
    pointing = b is not None and _bubble_item(b).get("action") == ("focus", st.get("visit"))
    asleep = b is None and _cat_base(now)[0] == "asleep"
    c = st.get("climb")
    if c is not None and st["path"] and c["to"] == tuple(st["path"][0]):
        return c["frame"]                              # hopping up (or down) to a tab
    if _cat_growing(st, now) and not st.get("carried"):
        return "hop-low"                               # crouched while it changes size (_cat_resize)
    return _nine().pick_frame(st["path"][0] if st["path"] else None, (st["x"], st["y"]), st["phase"],
                              st["facing"], st["queue"], st["spot"], pointing, asleep, st.get("carried"))


def _cat_lips(st, frame: str, now: float) -> str:
    """The mouth over a sitting pose: the pose's own, or while it talks, the letter it says."""
    ch = _ch()
    if frame not in ch.MOUTH:
        return ""
    b = st.get("bubble")
    r = b.get("reveal") if b is not None else None
    if r is not None and not r.done(now):
        return "mouth-" + r.mouth(now)
    return "mouth-" + ch.MOUTH[frame]


def _cat_eyes(st, frame: str, size: int) -> str:
    """The eyes over a sitting pose: looking where the pointer is (_gaze_sample's way), on the poses
    whose eyes are open and look ahead (nine.py's EYES_ON); "" (the pose's own eyes) otherwise."""
    way = st.get("eyes") or ""
    if not way or frame not in getattr(_nine(), "EYES_ON", ()) or _cat_png(size, "eyes-" + way) is None:
        return ""
    return "eyes-" + way


def _cat_place(bar, st, force: bool = False) -> bool:
    """Put the cat's frame (and its mouth) where it is, and its bubble with it; the old ones off, in
    the same write. False when nothing was sent (not ready, or nothing changed)."""
    g = st.get("geom")
    s = bar.screen
    # the frames in this Screen, even if they were sent for another size or she/he: scaled to the rows
    # it takes now until _cat_ready sends the right ones (so a new Cat size never leaves it out a moment)
    if g is None or not st["loaded"] or st["loaded"][0] != id(s):
        return False
    now = time.monotonic()
    frame = _cat_frame(st, now)
    if _cat_png(g["size"], frame) is None:
        frame = "idle"
    lips = _cat_lips(st, frame, now)
    eyes = _cat_eyes(st, frame, g["size"])
    cw, ch = g["cw"], g["ch"]
    x, y, px = _cat_drawn(st, now, frame)
    x, y, px = int(round(x)), int(round(y)), int(round(px))
    rows = _cat_rows_now(st)
    # on its way with its bubble open (the bubble waits where it will sit: _bubble_place), it is
    # drawn in front of the bubble, so a climb past the bubble never hides it
    front = 6 if st.get("bubble") is not None and st.get("path") else 0
    want = (id(s), frame, lips, x, y, rows, eyes, px, front)
    sent = False
    if want != st["shown"] or force:
        old = st["shown"]
        size, tall = st["loaded"][1], st.get("tall") or {}

        def put_cmd(name, p, z):                      # the frames in this Screen are `size` px square
            r, h = _cat_fit(y, px, size, tall.get(name, size), ch)
            return _gfx(f"a=p,i={_cat_iid(name)},p={p},r={r},x=0,y=0,w={size},h={h},X=?,Y=?,z={z + front},C=1")
        put = [put_cmd(frame, BODY_P, 1)]
        if lips:
            put.append(put_cmd(lips, MOUTH_P, 2))
        if eyes:
            put.append(put_cmd(eyes, EYES_P, 3))
        off = []
        if old is not None and old[0] == id(s):
            if old[1] != frame:
                off.append(_gfx(f"a=d,d=i,i={_cat_iid(old[1])},p={BODY_P}"))
            if old[2] and old[2] != lips:
                off.append(_gfx(f"a=d,d=i,i={_cat_iid(old[2])},p={MOUTH_P}"))
            old_eyes = old[6] if len(old) > 6 else ""        # (shown before a reload brought the eyes: none)
            if old_eyes and old_eyes != eyes:
                off.append(_gfx(f"a=d,d=i,i={_cat_iid(old_eyes)},p={EYES_P}"))
        _at(s, x, y, cw, ch, b"".join(put))
        if off:
            _cat_feed(s, b"".join(off))
        st["shown"] = want
        sent = True
    if _bubble_place(bar, st, force):
        sent = True
    return sent


def _cat_unplace(bar, st) -> None:
    old = st.get("shown")
    st["shown"] = None
    if old is None or old[0] != id(bar.screen):
        return
    cmds = [_gfx(f"a=d,d=i,i={_cat_iid(old[1])},p={BODY_P}")]
    if old[2]:
        cmds.append(_gfx(f"a=d,d=i,i={_cat_iid(old[2])},p={MOUTH_P}"))
    if len(old) > 6 and old[6]:
        cmds.append(_gfx(f"a=d,d=i,i={_cat_iid(old[6])},p={EYES_P}"))
    _cat_feed(bar.screen, b"".join(cmds))
    _bubble_unplace(bar, st)


def _wake() -> None:
    try:
        from kitty.fast_data_types import wakeup_main_loop
        wakeup_main_loop()
    except Exception:
        pass


# -- getting the pictures in -----------------------------------------------------------------------
def _cat_window_ok(bar) -> bool:
    """The sidebar's Screen is the one tied to a window (_cat_adopt) and that window is still open in
    this kitty window. kitty sends a picture to the GPU through that window: once it has closed, a
    picture sent is never uploaded and is drawn solid black (graphics.c: no context, no texture)."""
    try:
        wid = getattr(bar, "_vye_cat_wid", 0)
        w = get_boss().window_id_map.get(wid) if wid else None
    except Exception:
        return False
    return (w is not None and getattr(bar, "_vye_cat_screen", None) is bar.screen
            and getattr(w, "os_window_id", None) == getattr(bar, "os_window_id", None))


def _cat_adopt(tm, bar) -> bool:
    """Give the sidebar a Screen tied to a live window of its kitty window (see above), unless the
    one it has is still tied to one. kitty then lays it out and redraws it."""
    if _cat_window_ok(bar):
        return True
    w = getattr(tm, "active_window", None) or next((x for t in tm for x in t), None)
    if w is None:
        return False
    from kitty.fast_data_types import Screen
    old = bar.screen
    cw, ch = _cell(bar)
    new = Screen(None, old.lines, old.columns, 0, cw, ch, w.id)
    new.color_profile.default_fg = old.color_profile.default_fg
    new.color_profile.default_bg = old.color_profile.default_bg
    bar.screen = new
    bar._vye_cat_wid, bar._vye_cat_screen = w.id, new
    bar.layout()                                      # sizes it and hands it to kitty's renderer
    tm.mark_tab_bar_dirty()
    return True


def _cat_ready(tm, bar, st) -> bool:
    """The frames are in this sidebar's Screen at the size it needs (sent now if not)."""
    g = st.get("geom")
    if g is None:
        return False
    s = bar.screen
    eyes = _eye_names()
    if (st["loaded"] == _cat_loaded(s, g) and s.grman.image_for_client_id(SPRITE_BASE) is not None
            and _cat_window_ok(bar)                   # (its window closed: a new Screen, the pictures again)
            and (not eyes or _cat_png(g["size"], eyes[0]) is None
                 or s.grman.image_for_client_id(_cat_iid(eyes[0])) is not None)):
        return True                                   # (after a config reload that brought the eyes: sent again)
    if not _cat_adopt(tm, bar):
        return False
    s = bar.screen
    ch = _ch()
    out = []
    tall = {}
    for name in ch.FRAMES + tuple(f"mouth-{m}" for m in ch.MOUTHS) + eyes:
        data = _cat_png(g["size"], name)
        if data is None:
            continue
        iid = _cat_iid(name)
        padded = _cat_png_padded(g["size"], name, data)   # (room below it: _cat_fit)
        if padded is not None:
            data, tall[name] = padded, g["size"] + g["size"] // PAD_SHARE
        out.append(_gfx(f"a=t,f=100,i={iid}", data))
        out.append(_gfx(f"a=p,U=1,i={iid},p={KEEP_P},c=1,r=1"))   # keeps it while nothing shows it
    _cat_feed(s, b"".join(out))
    if s.grman.image_for_client_id(SPRITE_BASE) is None:
        st["failed"] = True                           # kitty took none of it: the text cat
        tm.mark_tab_bar_dirty()
        return False
    st["loaded"], st["shown"], st["tall"] = _cat_loaded(s, g), None, tall
    b = st.get("bubble")
    if b is not None and b.get("image"):
        b["sent"] = None                              # (its pictures again, for this Screen: _bubble_refit)
    # sending a picture under an id takes the old one's placements off with it (graphics.c): put the
    # cat back now, before kitty draws the sidebar again, so it isn't missing for a frame
    _cat_place(bar, st, force=True)
    tm.mark_tab_bar_dirty()                           # drawn again, with the cat on it
    return True


# -- the clocks ------------------------------------------------------------------------------------
def _timer_on(which: str, fps: float = 0.0) -> None:
    """The walking timer or the talking one (30 a second each; walking, CLIMB_FPS while it hops up
    or down or changes size): only while a cat walks or talks. Without fps a running timer keeps
    its pace (the walking timer sets its own: _cat_walk_tick)."""
    import kitty.tab_bar as kt
    attr = f"_vye_cat_{which}_timer"
    fn, usual = (_cat_walk_tick, WALK_FPS) if which == "walk" else (_cat_talk_tick, TALK_FPS)
    old = getattr(kt, attr, None)
    if old is not None and (not fps or getattr(kt, attr + "_fps", usual) == fps):
        return
    fps = fps or usual
    if old is not None:
        try:
            remove_timer(old)
        except Exception:
            pass
    setattr(kt, attr, add_timer(fn, 1.0 / fps, True))
    setattr(kt, attr + "_fps", fps)
    if old is None:
        fn.last = time.monotonic()


def _timer_off(which: str) -> None:
    import kitty.tab_bar as kt
    attr = f"_vye_cat_{which}_timer"
    t = getattr(kt, attr, None)
    setattr(kt, attr, None)
    if t is not None:
        try:
            remove_timer(t)
        except Exception:
            pass


def _cat_bars():
    try:
        for tm in get_boss().all_tab_managers:
            bar = getattr(tm, "tab_bar", None)
            if bar is not None and getattr(bar, "laid_out_once", False) and isinstance(getattr(bar, "_vye_cat", None), dict):
                yield tm, bar, bar._vye_cat
    except Exception:
        return


def _cat_landed(st) -> None:
    """(A waypoint reached.) Back down on the floor after a visit: its own size again (the rest of
    the way along the floor, at the floor's height for that size); at the foot of the climb up to a
    tab (or there without one): the visit size."""
    g = st["geom"]
    nxt = st["path"][0] if st["path"] else None
    if st.get("small") and st["spot"] != "visit" and st["y"] >= _cat_floor(st) - 0.5:
        _cat_resize(st, False)
        st["path"] = [(min(x, max(0.0, g["width"] - g["px"])), g["floor_y"]) for x, _ in st["path"]]
        if st["path"] and abs(st["path"][0][0] - st["x"]) > 1:
            st["facing"] = 1 if st["path"][0][0] > st["x"] else -1
    elif (not st.get("small") and st["spot"] == "visit"
          and (nxt is None or abs(nxt[1] - st["y"]) > abs(nxt[0] - st["x"]))):
        _cat_resize(st, True)                         # (at the foot of the climb, or there without one)


def _cat_walk_tick(timer_id=None) -> None:
    """30 times a second, only while a cat walks: a step, the walk cycle's next frame; up or down the
    sidebar (CLIMB_FPS then), the next bit of a hop (nine.py's hop_at: from the time the climb began,
    so it can't wobble). While it changes size (_cat_resize) it stays where it is."""
    now = time.monotonic()
    dt = min(0.2, now - getattr(_cat_walk_tick, "last", now))
    _cat_walk_tick.last = now
    moving = fast = False
    for tm, bar, st in list(_cat_bars()):
        if _menu and _menu.get("os") == getattr(tm, "os_window_id", None):
            if st.get("paused") is None:
                st["paused"] = now                      # its menu is open: the walk waits, the menu by it
            continue
        if st.get("paused") is not None:                # on again, as if the menu's time never passed
            gone = now - st.pop("paused")
            for k in ("climb", "grow"):
                if isinstance(st.get(k), dict) and "start" in st[k]:
                    st[k]["start"] += gone
        was = st.get("grow") is not None
        growing = _cat_growing(st, now)
        grown = was and not growing                     # the size change just ended: draw that once
        if not (st["path"] or growing or grown) or st.get("mode") != "floor":
            continue
        moving = moving or growing or bool(st["path"])  # (a finished change needs no more ticks)
        try:
            if growing or not st["path"]:
                fast = fast or growing
                if _cat_place(bar, st):
                    _wake()
                continue
            tx, ty = st["path"][0]
            vertical = abs(ty - st["y"]) > abs(tx - st["x"])
            c = st.get("climb")
            if vertical or (c is not None and c["to"] == (tx, ty)):
                fast = True
                if c is None or c["to"] != (tx, ty):        # a new climb (or the tab moved: from here)
                    if c is not None and c.get("dy"):           # (cut short mid-hop: on from where it's drawn)
                        lift = getattr(_nine(), "LIFT", {}).get(c.get("frame"), 0.0) * _cat_px(st)
                        st["y"] = min(max(0.0, st["y"] + c["dy"] - lift), _cat_floor(st))
                        st["climb"] = c = None
                    if st["spot"] == "visit" and not st.get("small"):
                        _cat_resize(st, True)               # up to a tab: a size smaller first, crouched
                        if _cat_place(bar, st):
                            _wake()
                        continue
                    c = st["climb"] = {"to": (tx, ty), "y0": st["y"], "x0": st["x"], "start": now,
                                       "frame": "hop-low"}
                g = st["geom"]
                el = now - c["start"]
                px = _cat_px(st)
                nine = _nine()
                y, c["frame"], arrived = nine.hop_at(c["y0"], ty, px, el)
                n = nine.hops(c["y0"], ty, px)
                k = min(1.0, el / (n * nine.HOP_SECONDS))
                # where it is (what its bubble follows: steadily, no hops) and how far off that its
                # picture is drawn for the hop (_cat_place): the cat in it never out of the sidebar
                # (a hop frame is drawn LIFT lower: only the empty rows under the cat go past the bottom)
                st["x"] = c["x0"] + (tx - c["x0"]) * k
                st["y"] = c["y0"] + (ty - c["y0"]) * k
                low = _cat_floor(st) + getattr(nine, "LIFT", {}).get(c["frame"], 0.0) * px
                c["dy"] = 0.0 if arrived else min(max(0.0, y), low) - st["y"]
                if arrived:
                    st["x"], st["y"] = tx, ty
                    st["climb"] = None
                    st["path"].pop(0)
                    _cat_landed(st)
                    if not st["path"]:
                        _cat_note(bar, st)
                if _cat_place(bar, st):
                    _wake()
                continue
            st["climb"] = None
            fast = fast or st["spot"] == "visit" or bool(st.get("small"))   # (on the way to a tab and back)
            if abs(tx - st["x"]) > 1:
                st["facing"] = 1 if tx > st["x"] else -1
            speed = CLIMB_SPEED if vertical else WALK_SPEED * (2.5 if st["spot"] == "visit" else 1.0)
            st["x"], st["y"], arrived = _nine().step((st["x"], st["y"]), (tx, ty), dt, speed)
            st["phase"] += dt * (6.0 if vertical else 8.0 * (1.6 if st["spot"] == "visit" else 1.0))
            if arrived:
                st["path"].pop(0)
                _cat_landed(st)
                if not st["path"]:
                    _cat_note(bar, st)
                    if st["spot"] == "floor":
                        st["home_x"] = st["x"]
            if _cat_place(bar, st):
                _wake()
        except Exception:
            st["path"], st["climb"], st["grow"] = [], None, None
    if not moving:
        _timer_off("walk")
    else:
        _timer_on("walk", CLIMB_FPS if fast else WALK_FPS)


def _cat_talk_tick(timer_id=None) -> None:
    """30 times a second, only while a cat talks: the next word of its line, its mouth in step."""
    now = time.monotonic()
    log = _cat_talk_tick.__dict__.setdefault("log", [])
    log.append(now)                                   # (cat_ctl timing: how steady this clock is)
    del log[:-400]
    talking = False
    for tm, bar, st in list(_cat_bars()):
        b = st.get("bubble")
        if b is None or b.get("reveal") is None:
            continue
        try:
            if not b["reveal"].done(now):
                talking = True
            elif not b.get("said_all"):
                b["said_all"] = True
                b["close_at"] = max(b["close_at"], now + (ASK_HOLD if b["prompted"] else SAY_HOLD))
                _cat_note(bar, st)
            if _cat_place(bar, st):
                _wake()
        except Exception:
            b["reveal"] = None
    if not talking:
        _timer_off("talk")


def _cat_tick(now: float) -> None:
    """From the sidebar's timer (8 times a second): each kitty window's cat."""
    _typing_sample(now)
    if _frame % 2 == 0:
        _gaze_sample(now)                             # (4 times a second: where its eyes look)
    if _cat_prefs_check(now):                         # a new size, the floating cat in or out
        for tm, bar, st in list(_cat_bars()):
            tm.mark_tab_bar_dirty()
    for tm, bar, st in list(_cat_bars()):
        try:
            _cat_tick_one(tm, bar, st, now)
            st["errors"] = 0
        except Exception:
            st["errors"] += 1
            if st["errors"] > 40:                     # something keeps failing: the text cat instead
                st["failed"] = True
                tm.mark_tab_bar_dirty()


def _gaze_sample(now: float) -> None:
    """Where each drawn cat looks (from the sidebar's timer, 4 times a second; never in a redraw).
    kitty keeps, for each terminal window, the cell the pointer was last in
    (Window.current_mouse_position()); the window of the current tab whose cell changed since the
    last look holds the pointer (nine.py's gaze_cells), and a drag over the sidebar tells it too
    (_gaze_seen). It follows only now and then, a short spell at a time (nine.py's gaze_mind, with
    the cat's dice); never while asleep, walking or talking, or with kitty-cat eyes off; ahead once
    the pointer rests. Only sets st["eyes"]; the cat's tick puts the patch on, and only when the
    way changed."""
    nine = _nine()
    if nine is None or not hasattr(nine, "look_way") or not hasattr(nine, "gaze_mind"):
        return
    night = None
    for tm, bar, st in list(_cat_bars()):
        try:
            g = st.get("geom")
            if night is None:
                night = _cat_base(now)[0] == "asleep"
            asleep = night and st.get("bubble") is None      # as _cat_frame: an open bubble keeps it awake
            gz = st.get("gaze")
            if not isinstance(gz, dict):
                gz = st["gaze"] = {}
            if st.get("mode") not in DRAWN or g is None or asleep or not _cat_prefs.get("eyes", True):
                st["eyes"] = ""
                gz.pop("cells", None)                     # (on waking, where the pointer went is old news)
                nine.gaze_mind(gz, now, _cat_rng, able=False)
                continue
            b = st.get("bubble")
            r = b.get("reveal") if b is not None else None
            busy = bool(st.get("path")) or (r is not None and not r.done(now))   # walking, or talking
            cells = {}
            tab = tm.active_tab
            for w in (tab if tab is not None else ()):
                m = w.current_mouse_position()
                if not m:
                    continue
                cell, wg = (m["cell_x"], m["cell_y"]), w.geometry
                cells[w.id] = (cell, (wg.left + (cell[0] + 0.5) * g["cw"], wg.top + (cell[1] + 0.5) * g["ch"]))
            nine.gaze_cells(gz, cells, now)
            bg = bar.window_geometry
            px = _cat_px(st)
            eye = (bg.left + st["x"] + px * nine.EYE_AT[0], bg.top + st["y"] + px * nine.EYE_AT[1])
            st["eyes"] = nine.look_way(eye, nine.gaze_mind(gz, now, _cat_rng, able=not busy), px * nine.EYES_NEAR)
        except Exception:
            st["eyes"] = ""


def _gaze_seen(tm, x, y) -> None:
    """The pointer moved over the sidebar (kitty says so only while something is dragged: a tab,
    the cat itself): its eyes follow that too."""
    st = getattr(tm.tab_bar, "_vye_cat", None)
    nine = _nine()
    if isinstance(st, dict) and nine is not None and hasattr(nine, "gaze_point"):
        gz = st.get("gaze")
        if not isinstance(gz, dict):
            gz = st["gaze"] = {}
        nine.gaze_point(gz, (x, y), time.monotonic())


def _cat_seen() -> tuple:
    """What the cats react to: how many waits began (a count of new waits, not of the tabs waiting
    now: one tab can start waiting in the same tick another stops), the last finish, error, badge."""
    return (_cat["waits"], _cat["done_at"], _cat["error_at"], _badge_shown.get("until", 0.0))


def _cat_tick_one(tm, bar, st, now: float) -> None:
    mode = st.get("mode")
    off = _cat_hidden()
    if off or mode == "off":
        if st.get("shown"):
            _cat_unplace(bar, st)
            _wake()
        if off != (mode == "off"):                   # kitty-cat off / on, the floating cat in or out: lay out again
            tm.mark_tab_bar_dirty()
        _cat_note(bar, st)
        return
    if _menu and _menu.get("os") == getattr(tm, "os_window_id", None):
        # its menu is open: it stays where it is, mid-walk too (_cat_walk_tick waits; the menu is
        # drawn by it), and what happened meanwhile (a tab that needs you…) waits for the menu to
        # close (st["seen"] isn't moved on); its walk goes on after that
        if mode in DRAWN and _cat_ready(tm, bar, st) and not st.get("path") and _cat_place(bar, st):
            _wake()
        return
    seen, before = _cat_seen(), st["seen"]
    st["seen"] = seen
    if mode in DRAWN and not _cat_ready(tm, bar, st):
        return
    if st.get("path"):                               # a walk paused while the cat was hidden: go on
        _timer_on("walk")
    _bubble_refit(tm, bar, st, now)
    asleep = _cat_base(now)[0] == "asleep"
    events = []
    if before is not None:
        if seen[0] > before[0]:                       # (a count of new waits: only goes up)
            events.append("waiting")
        if seen[1] != before[1]:
            events.append("done")
        if seen[2] != before[2]:
            events.append("error")
        if seen[3] > before[3]:
            events.append("badge")
    for ev in events:                                 # its moves first
        st["queue"] = _moves({"waiting": "surprise", "done": "hop", "error": "flinch", "badge": "cheer"}[ev])
    if events:
        _cat_speak_up(tm, bar, st, events, now)
    else:
        _cat_tip_time(tm, bar, st, now)
    _bubble_tick(tm, bar, st, now)
    if st["queue"]:
        st["queue"][0][1] -= 1
        if st["queue"][0][1] <= 0:
            st["queue"].pop(0)
    if mode == "floor" and not st["path"] and not st.get("carried"):
        _cat_wander(tm, bar, st, now, asleep)
    if mode in DRAWN and _cat_place(bar, st):
        _wake()
    if not st["path"]:
        _cat_note(bar, st)


def _cat_wander(tm, bar, st, now: float, asleep: bool) -> None:
    """The dice (once a second) and the cat's own little trips: a few steps along the floor, back
    home from a visit or a perch."""
    nine = _nine()
    b = st.get("bubble")
    if st["spot"] == "visit":
        if (now > st["until"] and b is None) or (b is None and not _visit_wanted(st.get("visit"))):
            _cat_go_home(st)
        return
    if st["spot"] == "perch" and now > st["until"] and b is None:
        _cat_go_home(st)
        return
    if _frame < st["roll"] or st["queue"] or asleep or st.get("frozen"):
        return
    st["roll"] = _frame + CAT_ROLL
    rng = _cat_rng
    r = rng.random()
    if r < nine.BLINK:
        st["queue"] = _moves("blink")
    elif r < nine.BLINK + nine.FIDGET:
        name = rng.choice(nine.FIDGETS)
        if name == "walk":
            if b is None and st["spot"] == "floor":
                _cat_little_walk(st, rng)
        else:
            st["queue"] = _moves(name)
    elif now > st["next_wander"] and b is None and st["spot"] == "floor":
        st["next_wander"] = now + rng.uniform(*WANDER_EVERY)
        _cat_little_walk(st, rng)


def _cat_little_walk(st, rng) -> None:
    """A few steps left or right along the floor (it stays inside the sidebar)."""
    g = st["geom"]
    lo, hi = 0.0, max(0.0, g["width"] - g["px"])
    step = rng.uniform(20.0, 90.0) * (1 if rng.random() < 0.5 else -1)
    x = st["x"] + step
    if not lo <= x <= hi:
        x = st["x"] - step
    x = min(max(lo, x), hi)
    st["home_x"] = x
    _cat_walk(st, (x, g["floor_y"]))


def _visit_wanted(tab_id) -> bool:
    """Still worth sitting by: the tab waits for you, failed or finished, and isn't the one you're on."""
    if not tab_id:
        return False
    tab = _tab_obj(tab_id)
    if tab is None or _is_active(tab_id):
        return False
    return any(_prev_state.get(w.id) in ("blocked", "error", "done") for w in tab)


def _cat_visit(tm, bar, st, tab_id) -> bool:
    """Walk up to a tab and sit by it (it points while it talks about it)."""
    if st.get("mode") != "floor" or st.get("carried"):
        return False
    spot = _visit_spot(bar, st, tab_id)
    if spot is None:
        return False
    st["visit"], st["spot"], st["until"] = tab_id, "visit", time.monotonic() + VISIT_SECONDS
    _cat_walk(st, spot)
    return True


# -- talking ---------------------------------------------------------------------------------------
def _tab_rows(focused_wid=None) -> list:
    """The tabs as cat-helper.py's suggestions want them (as tab-finder.py makes them from
    kitty @ ls), from kitty itself: number, id, the name the sidebar shows, state, active."""
    out = []
    boss = get_boss()
    for tm in boss.all_tab_managers:
        tabs = list(getattr(tm, "tabs_to_be_shown_in_tab_bar", None) or tm)
        for i, tab in enumerate(tabs):
            states = {_prev_state.get(w.id) for w in tab}
            state = next((x for x in ("blocked", "error", "working", "done") if x in states), "")
            if not state and tab.id in _running:
                state = "working"
            try:
                w = _base_window(tab)
                wd = _window_cwd(w)
            except Exception:
                wd = ""
            try:
                title = _row_title({"title": getattr(tab, "name", "") or getattr(tab, "title", "") or "", "tab_id": tab.id})
                name = _tab_name(title, wd, tab.id)
            except Exception:
                name = ""
            name = "".join(c for c in name if c.isprintable())[:60] or f"tab {i + 1}"
            out.append({"n": i + 1, "id": tab.id, "name": name, "state": state,
                        "active": tm.active_tab is tab and (focused_wid is None or tm.os_window_id == focused_wid)})
    return out


def _bubble_item(b) -> dict:
    return b["items"][b["sel"]] if b and b.get("items") else {}


def _suggest(focused_wid) -> list:
    ch = _ch()
    import datetime
    return ch.suggestions(_tab_rows(focused_wid), datetime.datetime.now(), QUEST_DIR, CONFIG_DIR,
                          ch.load_hidden(QUEST_DIR), first=_cat.get("waiting_tab"), vary=True,
                          recent={"done": _cat.get("done_tab"), "error": _cat.get("error_tab")})


def _bubble_open(tm, bar, st, items, sel: int = 0, prompted: bool = True, sound: str = "") -> None:
    now = time.monotonic()
    _bubble_unplace(bar, st)
    st["bubble"] = {"items": items, "sel": sel, "prompted": prompted, "opened": now, "shown": set(),
                    "close_at": now + (ASK_HOLD if prompted else 60.0), "sig": _tab_sig()}
    _bubble_show(tm, bar, st, now)
    if sound:
        _cat_voice(sound)


def _bubble_show(tm, bar, st, now: float) -> None:
    """Show the bubble's current line: drawn (a picture, or cells), said from the start, noted in
    the cat's memory; the cat goes to point at the tab it's about (or back down)."""
    b = st["bubble"]
    item = _bubble_item(b)
    b["shown"].add(item.get("key"))
    _memory().note(item)
    b["said_all"] = False
    b["close_at"] = max(b["close_at"], now + 4.0)
    b["image"] = False
    _cat_pointing(tm, bar, st)                        # (first: its bubble goes by where it will sit)
    if st.get("mode") in DRAWN:
        try:
            b["image"] = _bubble_render(bar, st)
        except Exception:
            b["image"] = False
    if b["image"]:
        b["reveal"] = _nine().Reveal(b["spec"]["chars"], now, CHARS_PER_SECOND)
        b["placed"] = None
        _timer_on("talk")
        _cat_place(bar, st)
        _wake()
    else:
        b["reveal"] = None                            # (cells: all at once; a redraw per letter would flicker)
        b["said_all"] = True
        b["close_at"] = max(b["close_at"], now + (ASK_HOLD if b["prompted"] else SAY_HOLD))
        tm.mark_tab_bar_dirty()
    _cat_note(bar, st)


def _bubble_close(tm, st) -> None:
    b = st.get("bubble")
    if b is None:
        return
    bar = tm.tab_bar
    _bubble_unplace(bar, st)
    st["bubble"] = None
    if st["spot"] == "visit":
        st["until"] = min(st["until"], time.monotonic() + 4.0)
    if not b.get("image"):
        tm.mark_tab_bar_dirty()                       # (cells: drawn again without it)
    _wake()
    _cat_note(bar, st)


def _tab_sig() -> tuple:
    return tuple(sorted((tid, s) for tid, s in ((t.id, next((x for x in ("blocked", "error", "done")
                 if any(_prev_state.get(w.id) == x for w in t)), "")) for tm in get_boss().all_tab_managers
                 for t in tm) if s))


def _bubble_tick(tm, bar, st, now: float) -> None:
    b = st.get("bubble")
    if b is None:
        return
    if now > b["close_at"]:
        _bubble_close(tm, st)
        return
    # a line about a tab ("Tab 4 needs you", Go there ↵) goes once you go to that tab yourself
    # (Ctrl+Alt+U, a click, Alt+4); not when it opened while you were already there
    action = _bubble_item(b).get("action")
    if isinstance(action, tuple) and len(action) == 2 and action[0] == "focus":
        at = getattr(tm, "active_tab", None)
        here = (at is not None and getattr(at, "id", None) == action[1]) or _watching(action[1])
        if b.setdefault("was_here", {}).setdefault(action[1], here) is False and here:
            _bubble_close(tm, st)


def _typing_sample(now: float) -> None:
    """(Each tick) where the cursor is in the window you're looking at: when it last moved."""
    try:
        from kitty.fast_data_types import current_focused_os_window_id
        focused = current_focused_os_window_id()
        tm = next((m for m in get_boss().all_tab_managers if m.os_window_id == focused), None)
        w = tm.active_window if tm is not None else None
        if w is None:
            return
        c = w.screen.cursor
        pos = (w.id, c.x, c.y)
        last = _cat_talk["typing"]
        if "pos" not in last:
            last.update(pos=pos, at=-1e9)
        elif last["pos"] != pos:
            last.update(pos=pos, at=now)
    except Exception:
        pass


def _typing_recently(now: float) -> bool:
    """You're busy in the window you're looking at: its cursor moved in the last TYPING_QUIET
    seconds (typing, or a program printing). The cheap sign kitty gives; the cat keeps quiet then."""
    return now - _cat_talk["typing"].get("at", -1e9) < TYPING_QUIET


def _focused() -> int:
    try:
        from kitty.fast_data_types import current_focused_os_window_id
        return current_focused_os_window_id()
    except Exception:
        return 0


def _cat_speak_up(tm, bar, st, events, now: float, force: bool = False) -> None:
    """Something happened: say so once (briefly, rarely, never the same thing again soon), pointing
    at the tab; else just the moves. force (check.sh, through _cat_ctl): whatever the setting, the
    clock and the typing."""
    talk = "on" if force else _talk_setting()
    if talk == "off" or st.get("bubble") is not None or tm.os_window_id != _focused():
        return
    if not force and (now - _cat_talk["last"] < UNPROMPTED_GAP or _typing_recently(now)):
        if "waiting" in events and st.get("mode") == "floor" and _cat_rng.random() < 0.5:
            _cat_visit(tm, bar, st, _cat.get("waiting_tab"))   # no words: it just goes and looks
        return
    if _ch() is None:
        return
    try:
        items = _suggest(_focused())
    except Exception:
        return
    episode = {"waiting": round(_blocked_since.get(_cat.get("waiting_tab"), 0.0), 1),
               "done": round(_cat["done_at"], 1), "error": round(_cat["error_at"], 1),
               "badge": round(_badge_shown.get("until", 0.0), 1)}
    news_tab = {"waiting": _cat.get("waiting_tab"), "done": _cat.get("done_tab"), "error": _cat.get("error_tab")}
    for ev in events:
        item = next((s for s in items if s["kind"] == ev), None)
        if item is None:
            continue
        if ev in news_tab and item.get("action") != ("focus", news_tab[ev]):
            continue                                  # (about another tab, not the one this news is about)
        item = dict(item, key=f"{item['key']}@{episode[ev]}")   # this event: said once, then never again
        if not _memory().fresh(item):
            continue
        _cat_talk["last"] = now
        _bubble_open(tm, bar, st, [item], prompted=False, sound="meow")
        return


def _cat_tip_time(tm, bar, st, now: float) -> None:
    """Now and then (kitty-cat talk on), a tip of the day, a joke or a word, said by itself, one it
    hasn't said today."""
    if _cat_talk["tip_at"] is None:
        _cat_talk["tip_at"] = now + _cat_rng.uniform(*TIP_EVERY)
        return
    if now < _cat_talk["tip_at"]:
        return
    _cat_talk["tip_at"] = now + _cat_rng.uniform(*TIP_EVERY)
    if (_talk_setting() != "on" or st.get("bubble") is not None or now - _cat_talk["last"] < UNPROMPTED_GAP
            or _typing_recently(now) or _cat_base(now)[0] in ("asleep", "alert") or tm.os_window_id != _focused()):
        return
    try:
        items = [s for s in _suggest(tm.os_window_id) if s["kind"] in ("tip", "quest", "joke", "word")]
    except Exception:
        return
    items = [s for s in items if _memory().fresh(s)]
    if items:                                         # (nothing new: it stays quiet)
        _cat_talk["last"] = now
        _bubble_open(tm, bar, st, [_cat_rng.choice(items)], prompted=False, sound="mrrp")


def _cat_voice(kind: str) -> None:
    """One soft cat sound for a line (kitty-cat sounds off, and every sound setting, apply)."""
    if os.path.exists(CAT_SOUNDS_OFF):
        return
    _play(kind)


# -- the bubble as a picture that floats with the cat ---------------------------------------------------
def _palette(n: int):
    try:
        from kitty.fast_data_types import get_options
        from kitty.utils import color_as_int
        v = color_as_int(getattr(get_options(), f"color{n}"))
        return ((v >> 16) & 255, (v >> 8) & 255, v & 255)
    except Exception:
        return THEME_FALLBACK.get(f"color{n}", (0xcf, 0xae, 0x7c))


def _bubble_colours() -> dict:
    """The bubble in the theme's colours: the terminal's own background and text, a quiet border,
    the buttons as the sidebar's chips (the action in the accent pair, Next in the selection pair),
    each text colour at least 4.5:1 on what it's on (nine.py's bubble_colours)."""
    t = _theme()
    nine = _nine()
    if nine is not None and hasattr(nine, "bubble_colours"):
        return nine.bubble_colours(t)
    bg, fg = t["background"], t["foreground"]

    def ink(fill, want):
        return want if _contrast(want, fill) >= 4.5 else max((fg, bg), key=lambda c: _contrast(c, fill))
    muted = t["color7"] if _contrast(t["color7"], bg) >= 4.5 else _quiet(fg, bg, QUIET_TEXT)
    return {"bg": bg, "fg": fg, "muted": muted, "close": fg, "border": _quiet(fg, bg, 3.0),
            "do": (t["active_tab_background"], ink(t["active_tab_background"], t["active_tab_foreground"])),
            "next": (t["selection_background"], ink(t["selection_background"], t["selection_foreground"]))}


def _text_drawer(os_window_id: int):
    """kitty's own text renderer (as the tab drag's picture uses), as nine.Bubble wants it."""
    from kitty.fast_data_types import draw_single_line_of_text as draw

    def text(s, rgb):
        if not s:
            return b"", 0, 0
        col = 0xFF000000 | (rgb[0] << 16) | (rgb[1] << 8) | rgb[2]
        try:
            px, w = draw(os_window_id, s, col, 0, 2000, 2, True)
        except TypeError:                             # (no max_width: as wide as asked)
            px, w = draw(os_window_id, s, col, 0, 2000)
        return px, w, (len(px) // (4 * w) if w else 0)
    return text


def _bubble_buttons(b, item) -> list:
    """The bubble's buttons: the action the line offers (Go there ↵), and Next › named after what it
    brings, while there's a line not shown yet."""
    out = []
    if item.get("action"):
        out.append((f"{item.get('button', 'Go')} ↵", "do", "do"))
    if b.get("prompted"):
        nxt = _nine().next_line(b["items"], b["sel"], b["shown"])
        if nxt >= 0:
            out.append((f"Next {NEXT_WORDS.get(b['items'][nxt]['kind'], 'line')} ›", "next", "next"))
    return out


def _bubble_render(bar, st) -> bool:
    """Draw the bubble's picture (nine.Bubble) for the line it shows and send it to the sidebar's
    Screen. False where kitty can't draw text that way (then: cells)."""
    b = st["bubble"]
    g = st["geom"]
    if not _cat_window_ok(bar):                       # (sent now, it would be drawn black: a live window first)
        tm = next((t for t in get_boss().all_tab_managers if getattr(t, "tab_bar", None) is bar), None)
        if tm is None or not _cat_ready(tm, bar, st) or not _cat_window_ok(bar):
            return False
        g = st["geom"]
    ch_mod, nine = _ch(), _nine()
    item = _bubble_item(b)
    s = bar.screen
    scale = g["ch"] / 20.0
    key = (getattr(bar, "os_window_id", 0), scale)
    if st.get("bubble_tool", (None,))[0] != key:
        st["bubble_tool"] = (key, nine.Bubble(_text_drawer(getattr(bar, "os_window_id", 0)), scale))
    tool = st["bubble_tool"][1]
    colours = _bubble_colours()
    kind_rgb = _palette(ch_mod.KIND_COLOUR.get(item.get("kind"), 4))
    if hasattr(nine, "title_colour"):
        kind_rgb = nine.title_colour(kind_rgb, colours)   # its hue, deepened to read well
    elif _contrast(kind_rgb, colours["bg"]) < 4.5:
        kind_rgb = colours["fg"]
    m = _bubble_margin(g)
    width = int(min(g["width"] - 2 * m, 360 * scale))
    count = f"{b['sel'] + 1}/{len(b['items'])}" if b.get("prompted") and len(b["items"]) > 1 else ""
    text = "".join(c for c in item.get("text", "") if c.isprintable())
    tails = (tool.tail(colours, True), tool.tail(colours, False))

    def made(width):
        # all its words (never a sentence cut short), unless that's taller than the sidebar can hold:
        # then as many lines as fit, the last ending in …
        spec = tool.render(width, item.get("title", ""), kind_rgb, count, text, _bubble_buttons(b, item), colours, 40)
        room = g["height"] - 2 * 8                  # the sidebar less the bubble's 8 px margins
        if spec["h"] > room:
            most = max(2, len(spec["lines"]) - -(-int(spec["h"] - room) // max(1, spec["lh"])))
            spec = tool.render(width, item.get("title", ""), kind_rgb, count, text, _bubble_buttons(b, item), colours, most)
        return spec
    spec = made(width)
    area_w = g["width"]
    right = _bubble_x_clear(bar, st, spec, tails[0][1])
    if right is not None and right - m >= 0.6 * width:   # (over the active tab's ×: narrower, left of it)
        spec, area_w = made(int(right - m)), int(right + m)
    import zlib
    out = []
    for iid, (w, h, px) in ((BUB_BODY, (spec["w"], spec["h"], spec["px"])), (BUB_TEXT, spec["text"]),
                            (BUB_TAIL_DOWN, tails[0]), (BUB_TAIL_UP, tails[1])):
        out.append(_gfx(f"a=t,f=32,s={w},v={h},o=z,i={iid}", zlib.compress(px, 6)))
        out.append(_gfx(f"a=p,U=1,i={iid},p={KEEP_P},c=1,r=1"))
    _cat_feed(s, b"".join(out))
    if s.grman.image_for_client_id(BUB_BODY) is None:
        return False
    b["spec"], b["tails"] = spec, (tails[0][:2], tails[1][:2])
    b["colours"], b["tail_len"], b["area_w"] = colours, {}, area_w
    b["sent"], b["placed"] = id(s), None
    b["fit"] = _bubble_fit(bar, st)
    return True


def _bubble_x_clear(bar, st, spec, tail_h):
    """Where a bubble like spec would go covers the first row of the tab you're in, with its × at the
    right end (pointing at a tab, nine.py's bubble_spot keeps off it when it can; by a tab near the
    top it can't, nor over a cramped sidebar's floor): the x (px) its right edge must keep left of,
    so the × stays seen and clickable. None when it doesn't."""
    g = st["geom"]
    nine = _nine()
    try:
        tm = next((t for t in get_boss().all_tab_managers if getattr(t, "tab_bar", None) is bar), None)
        at = getattr(getattr(tm, "active_tab", None), "id", None)
    except Exception:
        return None
    col = _buttons.get("close_cols", {}).get(at)
    e = next((e for e in getattr(bar, "tab_extents", ()) if e.tab_id == at), None)
    if col is None or e is None:
        return None                                   # (no × on it, or it isn't shown)
    a0, a1 = e.y.start * g["ch"], (e.y.start + 1) * g["ch"]
    cx, cy, cpx, _ = _bubble_rest(st)
    m = _bubble_margin(g)
    bands = _bubble_bands(bar, st)
    if bands and hasattr(nine, "bubble_spot"):
        y = nine.place_bubble(cx, cy, cpx, spec["w"], spec["h"], g["width"], g["height"], tail_h,
                              margin=m, bands=bands, rest=(cy, cpx))[1]
    else:
        y = nine.place_bubble(cx, cy, cpx, spec["w"], spec["h"], g["width"], g["height"], tail_h, margin=m)[1]
    if min(y + spec["h"], a1) - max(y, a0) <= 1:
        return None
    return (col - 1) * g["cw"] - 2                    # (its click reaches a column left of it: _sidebar_click)


def _bubble_fit(bar, st):
    """What a bubble picture was made for: the sidebar's Screen, the cat's size, the sidebar's width
    and height. None while the cat isn't drawn (its frames not in this Screen at its size)."""
    g = st.get("geom")
    if st.get("mode") not in DRAWN or g is None or st.get("loaded") != _cat_loaded(bar.screen, g):
        return None
    return (id(bar.screen), g["size"], g["width"], g["height"], _active_close(bar))


def _active_close(bar):
    """The tab you're in, its × column and its first row: a bubble is made narrower to keep off that
    × (_bubble_x_clear), so another tab or another row means the picture is made again."""
    try:
        tm = next((t for t in get_boss().all_tab_managers if getattr(t, "tab_bar", None) is bar), None)
        at = getattr(getattr(tm, "active_tab", None), "id", None)
        e = next((e for e in getattr(bar, "tab_extents", ()) if e.tab_id == at), None)
        return (at, _buttons.get("close_cols", {}).get(at), e.y.start if e is not None else None)
    except Exception:
        return None


def _bubble_refit(tm, bar, st, now: float) -> None:
    """(From the cat's timer.) The open bubble still fits how the cat is drawn now: a picture made
    again for a new Screen, frame size or sidebar width (the words said so far stay said); in cells
    if the cat is text now, or the picture can't be made; closed if that fails too."""
    b = st.get("bubble")
    if b is None or not b.get("image"):
        return
    fit = _bubble_fit(bar, st)
    if fit is not None and b.get("fit") == fit and b.get("sent") == id(bar.screen):
        return
    _bubble_unplace(bar, st)
    old = b.get("reveal")
    ok = False
    if fit is not None:
        try:
            ok = _bubble_render(bar, st)
        except Exception:
            ok = False
    if ok:
        if old is not None:                           # the same moment in the line, its words re-wrapped
            b["reveal"] = _nine().Reveal(b["spec"]["chars"], old.start, CHARS_PER_SECOND)
            if not b["reveal"].done(now):
                _timer_on("talk")
        b["placed"] = None
        if _cat_place(bar, st, force=True):
            _wake()
    else:
        b["image"], b["reveal"], b["said_all"] = False, None, True     # cells: all of it at once
        b["close_at"] = max(b["close_at"], now + (ASK_HOLD if b["prompted"] else SAY_HOLD))
        b.pop("fit", None)
        tm.mark_tab_bar_dirty()                       # (_cat_settle draws it in cells, or closes it)
    _cat_note(bar, st)


def _bubble_margin(g) -> int:
    """How far the bubble keeps from the sidebar's edges (px): BUB_MARGIN at 20 px rows, as the text."""
    return max(4, round(BUB_MARGIN * g["ch"] / 20.0))


def _bubble_bands(bar, st) -> tuple:
    """The sidebar's rows as nine.py's bubble_cover wants them, while the cat points at a tab (goes
    to it, or sits by it, for the line it says): that tab "target", the tab you're in "active" (its
    × on its first row), the other tabs and the search row "tab", New tab and the hint under it
    "low"; each with where its name row ends (the folder line under it is cheaper to cover). ()
    when it doesn't point at one."""
    b, g = st.get("bubble"), st.get("geom")
    act = _bubble_item(b).get("action") if b else None
    if (g is None or st.get("spot") != "visit" or not isinstance(act, tuple) or len(act) != 2
            or act[0] != "focus" or act[1] != st.get("visit")):
        return ()
    ch = g["ch"]
    names = hasattr(_nine(), "bubble_cost")           # (an older nine.py takes (top, bottom, kind) only)
    active = None
    if names:
        try:
            tm = next((t for t in get_boss().all_tab_managers if getattr(t, "tab_bar", None) is bar), None)
            active = getattr(getattr(tm, "active_tab", None), "id", None)
        except Exception:
            active = None
    out = []
    for e in getattr(bar, "tab_extents", ()):
        if e.tab_id <= PAD_ID:
            continue                                  # (the floor's made-up rows: empty)
        kind = ("target" if e.tab_id == act[1] else "low" if e.tab_id == -1
                else "active" if names and e.tab_id == active else "tab")
        band = (e.y.start * ch, (e.y.end + 1) * ch, kind)
        out.append(band + ((e.y.start + 1) * ch,) if names else band)
    return tuple(out)


def _bubble_rest(st) -> tuple:
    """(x, y, px, on its way) of the cat the bubble is placed by: where it will sit when it is on its
    way somewhere that isn't along the floor (up to a tab, or back down), so the bubble waits there,
    still, instead of following it hop by hop; where it is otherwise (a walk along the floor)."""
    g = st["geom"]
    path = st.get("path") or ()
    if path and any(abs(y - st["y"]) > 1 for _, y in path):
        x, y = path[-1]
        return x, y, (g.get("vpx", g["px"]) if st.get("spot") == "visit" else g["px"]), True
    return st["x"], st["y"], _cat_px(st), False


def _bubble_where(st, bar=None) -> tuple:
    """(x, y, tail x, tail y, tail down) in the sidebar's pixels, for the cat where it sits (on its
    way up or down: where it will sit, _bubble_rest): clear of the sidebar's edges by
    _bubble_margin; pointing at a tab, touching the cat, never over that tab nor the active tab's
    name row (its ×) and over as few other tabs as it can (nine.py's bubble_spot)."""
    b, g = st["bubble"], st["geom"]
    spec = b["spec"]
    th = b["tails"][0][1]
    nine = _nine()
    cx, cy, cpx, _ = _bubble_rest(st)
    bands = _bubble_bands(bar, st) if bar is not None else ()
    area_w = min(g["width"], b.get("area_w") or g["width"])   # (made narrower: left of the active tab's ×)
    if bands and hasattr(nine, "bubble_spot"):
        return nine.place_bubble(cx, cy, cpx, spec["w"], spec["h"], area_w, g["height"], th,
                                 margin=_bubble_margin(g), bands=bands, rest=(cy, cpx), slide=3 * g["ch"])
    return nine.place_bubble(cx, cy, cpx, spec["w"], spec["h"], area_w, g["height"], th,
                             margin=_bubble_margin(g))


def _bubble_place(bar, st, force: bool = False) -> bool:
    """Put the bubble's pictures by the cat: the card, its tail at the cat, and as much of the words
    as it has said (the words' picture cropped: whole lines, then part of the next). While the cat
    is on its way up to a tab (or back down) the card already waits where it will sit (_bubble_rest)
    and stays there, without its tail, which comes once the cat is there: nothing bobs with the hops."""
    b = st.get("bubble")
    if b is None or not b.get("image") or b.get("sent") != id(bar.screen):
        return False
    g = st["geom"]
    spec = b["spec"]
    now = time.monotonic()
    x, y, tx, ty, down = _bubble_where(st, bar)
    gap = _bubble_gap(st, spec, y, down)
    if not down:
        ty -= gap                                     # (a longer tail up to its feet)
    tail_on = not _bubble_rest(st)[3]
    n = b["reveal"].count(now) if b.get("reveal") is not None else len(spec["chars"])
    full, part, used = 0, 0, 0
    stops = spec.get("stops") or ()
    for i, (chars, w) in enumerate(spec["lines"]):    # whole lines said, then how far into the next
        if n >= used + chars:
            full += 1
            used += chars + 1
            continue
        k = max(0, n - used)                          # (at a word's end: cropped where it was measured)
        part = stops[i].get(k) if i < len(stops) else None
        part = int(w * k / max(1, chars)) if part is None else part
        break
    want = (int(x), int(y), int(tx), int(ty), down, full, part, tail_on)
    if want == b.get("placed") and not force:
        return False
    s, cw, ch = bar.screen, g["cw"], g["ch"]
    lh, tw = spec["lh"], spec["text"][0]
    old = b.get("placed")
    # (while it talks only the words change: the card and its tail stay where they are, and whole
    # lines already said too; only what moved is placed again)
    moved = force or old is None or old[:5] != want[:5]
    old_tail = old is not None and (old[7] if len(old) > 7 else True)     # (its tail shown before)
    tail_len = b.get("tail_len", {}).get(down)
    if tail_on:
        _bubble_tail_sent(bar, st, down, gap)
    if moved:
        _at(s, x, y, cw, ch, _gfx(f"a=p,i={BUB_BODY},p={BUB_P},X=?,Y=?,z=5,C=1"))
    if tail_on and (moved or not old_tail or b.get("tail_len", {}).get(down) != tail_len):
        tail = BUB_TAIL_DOWN if down else BUB_TAIL_UP     # (a tail sent again lost its placement)
        if old_tail and old[4] != down:
            _cat_feed(s, _gfx(f"a=d,d=i,i={BUB_TAIL_UP if down else BUB_TAIL_DOWN},p={TAIL_P}"))
        _at(s, tx, ty, cw, ch, _gfx(f"a=p,i={tail},p={TAIL_P},X=?,Y=?,z=6,C=1"))
    elif not tail_on and old_tail:                    # (on its way: the tail comes when it is there)
        _cat_feed(s, _gfx(f"a=d,d=i,i={BUB_TAIL_DOWN if old[4] else BUB_TAIL_UP},p={TAIL_P}"))
    if full and (moved or old[5] != full):
        _at(s, x + spec["tx"], y + spec["ty"], cw, ch,
            _gfx(f"a=p,i={BUB_TEXT},p={LINES_P},x=0,y=0,w={tw},h={full * lh},X=?,Y=?,z=6,C=1"))
    elif not full and old is not None and old[5]:
        _cat_feed(s, _gfx(f"a=d,d=i,i={BUB_TEXT},p={LINES_P}"))
    if not moved and (old[5], old[6]) == (full, part):
        pass                                          # (the part line as it was)
    elif part and full < len(spec["lines"]):
        _at(s, x + spec["tx"], y + spec["ty"] + full * lh, cw, ch,
            _gfx(f"a=p,i={BUB_TEXT},p={PART_P},x=0,y={full * lh},w={part},h={lh},X=?,Y=?,z=6,C=1"))
    elif old is None or old[6]:
        _cat_feed(s, _gfx(f"a=d,d=i,i={BUB_TEXT},p={PART_P}"))
    b["placed"] = want
    b["at"] = (x, y)
    return True


def _bubble_gap(st, spec, y, down) -> int:
    """How far (px) the bubble at y sits off the head (down) or feet (up) of the cat it is placed
    by (_bubble_rest: where it will sit, so this doesn't change while it hops there); its tail
    reaches across that. (0 now that nine.py's bubble_spot keeps it touching the cat.)"""
    b = st["bubble"]
    nine = _nine()
    if not hasattr(nine, "_bubble_sides"):
        return 0
    _, cy, cpx, _ = _bubble_rest(st)
    above, below = nine._bubble_sides(cy, cpx, spec["h"], b["tails"][0][1])
    return max(0, int(round(above - y if down else y - below)))


def _bubble_tail_sent(bar, st, down: bool, gap: int) -> None:
    """The tail picture for that side as long as the gap needs (sent again only when that changes;
    sending it takes its placement off, and _bubble_place puts it back right after)."""
    b = st["bubble"]
    lens = b.setdefault("tail_len", {})
    if lens.get(down, 0) == gap or "colours" not in b or not _cat_window_ok(bar):
        return                                        # (no window to send it through: the cat's timer finds one)
    tool = st.get("bubble_tool", (None, None))[1]
    if tool is None:
        return
    import zlib
    th = b["tails"][0][1]
    w, h, px = tool.tail(b["colours"], down, th + gap if gap else 0)
    iid = BUB_TAIL_DOWN if down else BUB_TAIL_UP
    _cat_feed(bar.screen, _gfx(f"a=t,f=32,s={w},v={h},o=z,i={iid}", zlib.compress(px, 6))
              + _gfx(f"a=p,U=1,i={iid},p={KEEP_P},c=1,r=1"))
    lens[down] = gap


def _bubble_unplace(bar, st) -> None:
    b = st.get("bubble")
    if b is None or not b.get("image") or b.get("sent") != id(bar.screen):
        return
    _cat_feed(bar.screen, b"".join(_gfx(f"a=d,d=i,i={i},p={p}") for i, p in (
        (BUB_BODY, BUB_P), (BUB_TEXT, LINES_P), (BUB_TEXT, PART_P), (BUB_TAIL_DOWN, TAIL_P), (BUB_TAIL_UP, TAIL_P))))
    b["placed"] = None


# -- the bubble in cells (where kitty can't draw it as a picture) ----------------------------------------
def _cat_anchor(bar, st, here: bool = False):
    """(top row, bottom row, middle column) of the cat the bubble points at, or None. Where it walks
    to; here: where it is now (its walk paused for the menu: _cat_walk_tick), its hop and a size
    change on the way included."""
    g = st.get("geom")
    if st.get("mode") in DRAWN and g is not None and here:
        dx, dy, dpx = _cat_drawn(st, time.monotonic())
        y0, y1 = min(dy, st["y"]), max(dy + dpx, st["y"] + _cat_px(st))
        x, px = min(dx, st["x"]), max(dpx, _cat_px(st))
        top = int(y0 // g["ch"])
        bottom = min(g["lines"] - 1, int((y1 - 1) // g["ch"]))
        left = max(0.0, x)
        right = min(g["width"], x + px * _right_edge())
        return top, bottom, int((left + right) / 2 // g["cw"])
    if st.get("mode") in DRAWN and g is not None:
        x, y = st["path"][-1] if st.get("path") else (st["x"], st["y"])
        px = g.get("vpx", g["px"]) if st.get("spot") == "visit" else _cat_px(st)
        top = int(y // g["ch"])
        bottom = min(g["lines"] - 1, int((y + px - 1) // g["ch"]))
        left = max(0.0, x)
        right = min(g["width"], x + px * _right_edge())
        return top, bottom, int((left + right) / 2 // g["cw"])
    cat = _cat_cols_for(getattr(bar, "os_window_id", 0))
    new = next((e for e in bar.tab_extents if e.tab_id == -1), None)
    if new is None:
        return None
    mid = (cat[0] + cat[1]) // 2 if cat else bar.screen.columns - 5
    return new.y.start, new.y.start, mid


def _bubble_draw_cells(bar, st) -> None:
    """The bubble over the sidebar's cells (cat-helper.py's bubble, the same buttons), above the cat
    (below it if there's more room there), its tail pointing at the cat."""
    b = st["bubble"]
    ch = _ch()
    anchor = _cat_anchor(bar, st)
    if anchor is None or ch is None:
        return
    s = bar.screen
    lines, cols = s.lines, s.columns
    width = min(cols, 54)
    item = _bubble_item(b)
    count, sel = (len(b["items"]), b["sel"]) if b.get("prompted") else (1, 0)
    nxt = _nine().next_line(b["items"], b["sel"], b["shown"]) if b.get("prompted") else -1
    if b.get("prompted") and nxt < 0:
        count = 1                                     # (no Next: every line was shown)
    c = _bubble_colours()
    chips = {k: _sgr_bg(c[k][0]) + _sgr_fg(c[k][1]) for k in ("do", "next")}
    kind = b["items"][nxt]["kind"] if nxt >= 0 else None
    top_row, bottom_row, mid = anchor
    above, below = top_row - 1, lines - 1 - bottom_row
    cc = min(max(1, mid), width - 2)
    if above >= 5 or above >= below:
        out, regions, _ = ch.bubble(item, sel, count, width, "", max(4, above), chips=chips, next_kind=kind)
        out[-1] = f"{ch.MUTED}╰{'─' * (cc - 1)}┬{'─' * (width - 2 - cc)}╯{ch.R}"
        top = top_row - len(out)
    else:
        out, regions, _ = ch.bubble(item, sel, count, width, "", max(4, below), tail=("top", cc), chips=chips,
                                    next_kind=kind)
        top = bottom_row + 1
    t = _theme()
    for i, text in enumerate(out):
        row = top + i
        if 0 <= row < lines:
            _draw_sgr(s, row, text, t["background"], t["foreground"])
    b["box"] = (max(0, top), min(lines - 1, top + len(out) - 1), 0, width - 1)
    b["regions"] = [(top + li, c0, c1, cmd) for li, c0, c1, cmd in regions if 0 <= top + li < lines]


_SGR_SPLIT = re.compile("(\x1b\\[[0-9;:]*m)")


def _draw_sgr(s, row: int, text: str, bg, fg) -> None:
    """One line of the cell bubble, with its colours, on the bubble's own background (the terminal's)."""
    def rgb(c):
        return (c[0] << 16 | c[1] << 8 | c[2]) << 8 | 2
    s.cursor.x, s.cursor.y = 0, row
    try:
        s.cursor.reset_display_attrs()
    except Exception:
        pass
    s.cursor.bg, s.cursor.fg = rgb(bg), rgb(fg)
    for part in _SGR_SPLIT.split(text):
        if not part:
            continue
        if part.startswith("\x1b["):
            params = part[2:-1]
            s.apply_sgr(params)
            if params in ("", "0"):
                s.cursor.bg, s.cursor.fg = rgb(bg), rgb(fg)
            elif params == "39":
                s.cursor.fg = rgb(fg)
        else:
            s.draw("".join(ch for ch in part if ch.isprintable()))


def _bubble_hit(bar, st, px: float, py: float):
    """A click in the bubble (px, py in the sidebar's pixels): its button's command, "inside"
    elsewhere on it, None outside it."""
    b = st.get("bubble")
    if not b:
        return None
    if b.get("image"):
        if b.get("placed") is None:
            return None
        x, y = b["at"]
        spec = b["spec"]
        for x0, y0, x1, y1, cmd in spec["regions"]:
            if x + x0 <= px < x + x1 and y + y0 <= py < y + y1:
                return cmd
        return "inside" if x <= px < x + spec["w"] and y <= py < y + spec["h"] else None
    if "box" not in b:
        return None
    cw, ch = _cell(bar)
    col, row = int(px // cw), int(py // ch)
    for r, c0, c1, cmd in b["regions"]:
        if r == row and c0 <= col <= c1:
            return cmd
    t, bt, l, rt = b["box"]
    return "inside" if t <= row <= bt and l <= col <= rt else None


def _cat_hit(bar, st, px: float, py: float) -> bool:
    """A point (px in the sidebar) on the drawn cat (its picture's box, a little inset)."""
    g = st.get("geom")
    if st.get("mode") not in DRAWN or g is None or st.get("shown") is None:
        return False
    x0, y0, size = st["x"], st["y"], _cat_px(st)
    inset = size * 0.12
    return x0 + inset <= px < min(g["width"], x0 + size - inset) and y0 + inset * 0.5 <= py < y0 + size


def _cat_clicked(tm) -> None:
    """A click on the cat: its bubble, what needs you first, then the day's lines it hasn't said
    today (a second click: the next line, as Next)."""
    bar = tm.tab_bar
    st = _cat_state(bar)
    if _ch() is None:
        return
    if st.get("bubble") is not None and st["bubble"].get("prompted"):
        st["queue"] = _moves("wink")
        _bubble_do(tm, "next")
        return
    _bubble_close(tm, st)
    try:
        items = _suggest(tm.os_window_id)
    except Exception:
        return
    nine = _nine()
    mem = _memory()
    items = [s for s in items if s["kind"] in nine.STATUS or mem.fresh(s)] or [nine.ALL_SAID]
    st["queue"] = _moves("nod")
    _bubble_open(tm, bar, st, items, 0, prompted=True, sound="mrrp")


def _cat_pointing(tm, bar, st) -> None:
    """The line is about a tab: go and point at it; else come back down."""
    item = _bubble_item(st["bubble"]) if st.get("bubble") else {}
    act = item.get("action")
    if act and act[0] == "focus":
        if st.get("visit") != act[1]:
            _cat_visit(tm, bar, st, act[1])
    elif st.get("spot") == "visit":
        _cat_go_home(st)


def _bubble_do(tm, cmd) -> None:
    """A click on a button in the bubble: Go there (or All shortcuts), Next ›, ×."""
    bar = tm.tab_bar
    st = _cat_state(bar)
    b = st.get("bubble")
    if b is None or cmd in (None, "inside"):
        return
    now = time.monotonic()
    item = _bubble_item(b)
    if cmd == "quit":
        _bubble_close(tm, st)
        return
    if cmd == "next":
        nxt = _nine().next_line(b["items"], b["sel"], b["shown"]) if b.get("prompted") else -1
        if nxt < 0:
            b["items"], b["sel"] = b["items"] + [_nine().ALL_SAID], len(b["items"])
        else:
            b["sel"] = nxt
        if not st["queue"]:
            st["queue"] = _moves("nod")
        _bubble_unplace(bar, st)
        _bubble_show(tm, bar, st, now)
        return
    if cmd == "do":
        act = item.get("action")
        if not act:
            _bubble_do(tm, "next")
            return
        _bubble_close(tm, st)
        _clicking["on"] = True
        try:
            if act[0] == "focus":
                tab = _tab_obj(act[1])
                for m in get_boss().all_tab_managers:
                    if tab is not None and tab in list(m):
                        w = getattr(tab, "active_window", None)
                        if m is tm or w is None:
                            m.set_active_tab(tab)
                        else:                         # another kitty window: as kitty @ focus-tab does it
                            get_boss().set_active_window(w, switch_os_window_if_needed=True)
                        break
            elif act[0] == "help":
                get_boss().combine(ACTIONS["help"])
        except Exception:
            pass
        finally:
            _clicking["on"] = False


# -- carrying it (a drag) ---------------------------------------------------------------------------------
# kitty hands the sidebar the mouse's moves only while a tab is dragged (or text selected), so a press
# on the cat tells kitty a drag started with an id no tab has: the moves come (kitty's own handling
# finds no such tab and does nothing), the cat follows the pointer (its bubble with it), and the
# release (anywhere) puts it down: on the floor, or sitting where you left it for a while. A press
# with no move is a click.
def _cat_drag_start(tm, x, y) -> None:
    st = _cat_state(tm.tab_bar)
    g = tm.tab_bar.window_geometry
    _cat_drag[tm.os_window_id] = {"x0": x, "y0": y, "dx": x - g.left - st["x"], "dy": y - g.top - st["y"], "moved": False}
    try:
        from kitty.fast_data_types import set_tab_being_dragged
        set_tab_being_dragged(CAT_DRAG_ID, False, x, y)
    except Exception:
        pass


def _cat_drag_end() -> None:
    try:
        from kitty.fast_data_types import get_tab_being_dragged, set_tab_being_dragged
        if get_tab_being_dragged()[0] == CAT_DRAG_ID:
            set_tab_being_dragged()
    except Exception:
        pass


def _cat_drag_motion(tm, x, y) -> None:
    d = _cat_drag.get(tm.os_window_id)
    bar = tm.tab_bar
    st = _cat_state(bar)
    g = st.get("geom")
    if d is None or g is None or st.get("mode") != "floor":
        return
    if not d["moved"]:
        try:
            from kitty.fast_data_types import get_options
            threshold = get_options().drag_threshold
        except Exception:
            threshold = 3
        if (x - d["x0"]) ** 2 + (y - d["y0"]) ** 2 <= max(1, threshold) ** 2:
            return
        d["moved"] = True
        st["carried"], st["path"], st["queue"] = True, [], []
        st["visit"], st["spot"] = None, "perch"
    wg = bar.window_geometry
    st["x"] = min(max(0.0, x - wg.left - d["dx"]), max(0.0, g["width"] - _cat_px(st)))
    st["y"] = min(max(0.0, y - wg.top - d["dy"]), _cat_floor(st))
    if _cat_place(bar, st):
        _wake()


def _cat_drop(tm) -> bool:
    """The release of a press on the cat: True if it was carried (put it down), False for a click."""
    d = _cat_drag.pop(tm.os_window_id, None)
    _cat_drag_end()
    if d is None or not d["moved"]:
        return False
    st = _cat_state(tm.tab_bar)
    g = st.get("geom")
    st["carried"] = False
    st["visit"] = None
    if g is not None and st["y"] >= _cat_floor(st) - g["ch"]:
        st["y"], st["spot"] = _cat_floor(st), "floor"
        _cat_resize(st, False)                        # (dropped on the floor while small: its own size)
        st["home_x"] = st["x"]
    else:
        st["spot"], st["until"] = "perch", time.monotonic() + PERCH_SECONDS
    st["queue"] = _moves("land")
    if _cat_place(tm.tab_bar, st):
        _wake()
    _cat_note(tm.tab_bar, st)
    return True


# -- cat.txt: where it is, for check.sh ---------------------------------------------------------------
def _cat_note(bar, st) -> None:
    """cat.txt in the state folder (the active kitty window's cat): where it is drawn, its frame, its
    bubble and the bubble's buttons, in screen pixels, written when that changes (not while it walks)."""
    try:
        if st.get("path"):
            return
        atm = get_boss().active_tab_manager
        if atm is None or atm.os_window_id != getattr(bar, "os_window_id", None):
            return
        wg = bar.window_geometry
        g = st.get("geom")
        frame = st["shown"][1] if st.get("shown") else "-"
        text = f"mode: {st.get('mode')}\nspot: {st.get('spot')}\nframe: {frame}\ntalk: {_talk_setting()}\n"
        eyes = st["shown"][6] if st.get("shown") and len(st["shown"]) > 6 else ""
        text += f"eyes: {eyes[5:] if eyes else 'ahead'}\n"
        if g is not None and st.get("mode") in DRAWN:
            x0, y0 = wg.left + st["x"], wg.top + st["y"]
            px = _cat_px(st)
            text += f"cat: {int(x0)} {int(y0)} {px} {px} {g['size']}\n"
            text += f"click: {int(x0 + px / 2)} {int(y0 + px * 0.6)}\n"
        b = st.get("bubble")
        if b is not None:
            item = _bubble_item(b)
            said = "all" if b.get("said_all") else "talking"
            text += (f"bubble: open {item.get('kind')} {'asked' if b.get('prompted') else 'said'} "
                     f"{b['sel'] + 1}/{len(b['items'])} {item.get('key') if item.get('kind') in ('waiting', 'done', 'error', 'hello') else ''}\n")
            text += f"bubble said: {said}\nbubble drawn: {'picture' if b.get('image') else 'cells'}\n"
            if b.get("image") and b.get("placed") is not None:
                x, y = b["at"]
                spec = b["spec"]
                text += f"bubble box: {int(wg.left + x)} {int(wg.top + y)} {int(wg.left + x + spec['w'])} {int(wg.top + y + spec['h'])}\n"
                for x0, y0, x1, y1, cmd in spec["regions"]:
                    text += f"bubble {cmd}: {int(wg.left + x + (x0 + x1) / 2)} {int(wg.top + y + (y0 + y1) / 2)}\n"
            elif "box" in b:
                cw, ch = _cell(bar)
                t, bt, l, r = b["box"]
                text += f"bubble box: {wg.left + l * cw} {wg.top + t * ch} {wg.left + (r + 1) * cw} {wg.top + (bt + 1) * ch}\n"
                for row, c0, c1, cmd in b["regions"]:
                    text += f"bubble {cmd}: {wg.left + ((c0 + c1) // 2) * cw + cw // 2} {wg.top + row * ch + ch // 2}\n"
        else:
            text += "bubble: closed\n"
        if text == st.get("noted"):
            return
        st["noted"] = text
        _write_atomic(os.path.join(QUEST_DIR, "cat.txt"), text)
    except Exception:
        pass


# -- check.sh and record.sh drive it here (tests/cat_ctl.py, a kitten run in the test kitty) -----------
def _cat_ctl(boss, args) -> str:
    """walk X (px from the sidebar's left), visit (the tab waiting for you), home (bubble closed),
    freeze / thaw (no dice, no wandering), day (no night nap), say (speak up about the waiting tab
    now), curious [S] (its eyes follow the pointer for S seconds, 30 by default), pace N (to and
    fro, for measuring), timing (how steady the talking clock was), state."""
    global _night
    tm = boss.active_tab_manager
    bar = tm.tab_bar
    st = _cat_state(bar)
    cmd = args[0] if args else "state"
    if cmd == "walk" and st.get("geom") and st.get("mode") == "floor":
        x = min(max(0.0, float(args[1])), st["geom"]["width"] - st["geom"]["px"])
        st["home_x"] = x
        _cat_walk(st, (x, st["geom"]["floor_y"]))
    elif cmd == "visit":
        tid = next((t.id for t in tm for w in t if _prev_state.get(w.id) == "blocked"), None)
        return "visiting" if _cat_visit(tm, bar, st, tid) else "no visit"
    elif cmd == "home":
        _bubble_close(tm, st)
        _cat_go_home(st)
    elif cmd == "curious" and hasattr(_nine(), "gaze_curious"):   # its eyes follow the pointer now, S s
        gz = st.get("gaze")
        if not isinstance(gz, dict):
            gz = st["gaze"] = {}
        _nine().gaze_curious(gz, time.monotonic(), float(args[1]) if len(args) > 1 else 30.0)
    elif cmd in ("freeze", "thaw"):
        st["frozen"] = cmd == "freeze"
    elif cmd == "day":
        _night = lambda: False   # noqa: E731
    elif cmd == "say":
        _bubble_close(tm, st)
        _memory().said.clear()
        _memory().recent.clear()
        _cat_speak_up(tm, bar, st, ["waiting"], time.monotonic(), force=True)
    elif cmd == "pace":                                  # walk to and fro (the CPU measurement)
        g = st["geom"]
        st["frozen"] = True
        st["path"] = [(g["width"] - g["px"], g["floor_y"]), (0.0, g["floor_y"])] * int(args[1] if len(args) > 1 else 4)
        _timer_on("walk")
    elif cmd == "timing":
        ts = getattr(_cat_talk_tick, "log", [])
        gaps = [b - a for a, b in zip(ts, ts[1:])]
        if not gaps:
            return "no talking measured"
        gaps.sort()
        return (f"talk ticks: {len(ts)}, interval mean {sum(gaps) / len(gaps) * 1000:.1f} ms, median "
                f"{gaps[len(gaps) // 2] * 1000:.1f} ms, worst {gaps[-1] * 1000:.1f} ms")
    g = st.get("geom") or {}
    b = st.get("bubble")
    return (f"mode={st.get('mode')} spot={st.get('spot')} x={st.get('x')} y={st.get('y')} path={len(st.get('path') or [])} "
            f"frame={(st.get('shown') or [0, '-'])[1]} size={g.get('size')} rows={g.get('rows')} failed={st.get('failed')} "
            f"wid={getattr(bar, '_vye_cat_wid', 0)} images={bar.screen.grman.image_count} "
            f"bubble={'none' if b is None else ('picture' if b.get('image') else 'cells')} "
            f"said={'-' if b is None else ('all' if b.get('said_all') else 'talking')} eyes={st.get('eyes') or 'ahead'}")


def _cat_reload() -> None:
    """A config reload: the timers are the old load's; the cats keep where they are."""
    _timer_off("walk")
    _timer_off("talk")
    for tm, bar, st in list(_cat_bars()):
        try:
            _cat_unplace(bar, st)
        except Exception:
            pass
        st["path"], st["queue"], st["bubble"], st["loaded"], st["grow"] = [], [], None, None, None
        st["carried"], st["seen"] = False, None          # (this load's mood state starts afresh)
        st.pop("bubble_tool", None)
        if st.get("spot") in ("visit", "peek", "perch") and st.get("geom"):
            st["x"], st["y"], st["spot"] = st.get("home_x") or 0.0, st["geom"]["floor_y"], "floor"


RUNNING_FILE = os.path.join(QUEST_DIR, "tab_bar.running")


def _record_running_version(kt) -> None:
    """Write a fingerprint of the tab_bar.py this kitty is really running. The patches (dragging,
    "+ New tab", quests) keep the version of the first load until kitty restarts, so that's the one
    that counts. `ninelives` compares it with the installed file and says when a restart is due."""
    try:
        import hashlib
        if getattr(kt, "_vye_running_hash", None) is None:
            if getattr(kt, "_vye_quest_action", None) is not None:
                # an older tab_bar.py (from before this fingerprint) loaded first: its patches run
                kt._vye_running_hash = "older"
            else:                                               # first load in this kitty process
                with open(os.path.join(CONFIG_DIR, "tab_bar.py"), "rb") as f:
                    kt._vye_running_hash = hashlib.sha256(f.read()).hexdigest()
        os.makedirs(QUEST_DIR, exist_ok=True)
        _write_atomic(RUNNING_FILE, kt._vye_running_hash + "\n")
    except Exception:
        pass


def _install_quests() -> None:
    import kitty.tab_bar as kt
    _record_running_version(kt)
    kt._vye_quest_action = _quest_action
    kt._vye_quest_done = _quest_done
    kt._vye_new_tab_label = _new_tab_label
    kt._vye_fit_vertical = _fit_vertical
    kt._vye_sidebar_top = _sidebar_top
    kt._vye_hidden_line_click = _sidebar_click
    kt._vye_search_row = _search_row
    kt._vye_field_key = _field_key
    kt._vye_field_mouse = _field_mouse
    kt._vye_tab_clicked = _tab_clicked
    kt._vye_cat_ctl = _cat_ctl
    kt._vye_hooks = {"drop": lambda: _play("drop")}
    _write_quest_files()
    _patch_quest_actions()


_install_quests()
_cat_reload()
_patch_drag_visuals()
_patch_tab_hit_areas()
_patch_sidebar_top()
_sidebar_top_now()
_patch_tab_drag_in_window()
_patch_new_tab_button()
_patch_field_keys()
_patch_field_mouse()
