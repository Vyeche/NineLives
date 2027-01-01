#!/usr/bin/env python3
"""voice.py — talk instead of typing. Part of NineLives; kitty.conf runs it with remote control.

    voice.py toggle WINDOW   start listening (Ctrl+Alt+V, or ● at the top of the sidebar); the same
                             again stops, and the words go into kitty window WINDOW (the one you
                             were in when you started) as if you had typed them. Enter is yours.
    voice.py status          is voice input on, and what would record and write the words

Off until you turn it on (kitty-voice on, or ⚙): the switch is the file voice-on in kitty's config
folder. The microphone is open only between the two presses, two minutes at most. The recording is
made in your private runtime folder (memory, not the disk, on Linux) and deleted as soon as the words
are written; the words are never logged.

NineLives doesn't turn speech into text itself; a program on your computer does:
  - the command in the file voice-command (kitty's config folder), if there is one: {file} in it
    becomes the recording (a 16 kHz mono WAV; without {file} it goes at the end), and what the command
    prints is what you said;
  - else whisper.cpp's whisper-cli, with a model (ggml-*.bin) in ~/.local/share/ninelives/voice. It
    listens for your desktop's language; the file voice-language (kitty's config folder) names another
    one (de, fr…), or auto: any language, but slower.

The words are cleaned first: one line, no control characters, so talking can never press Enter or
send a key to the program in the tab.
"""
import array
import fcntl
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unicodedata
import wave

IS_MACOS = sys.platform == "darwin"
MAX_SECONDS = 120.0          # the microphone closes by itself after this
SHORT_SECONDS = 14.0         # up to this long, whisper looks at 15 s instead of 30
MIN_SECONDS = 0.3            # shorter: a slip of the finger
WRITE_SECONDS = 180.0        # how long the speech program may take
BEAT = 0.5                   # how often the state file is touched (tab_bar.py: VOICE_STALE)
POLL = 0.05
WONT_START = 1.0             # a recorder that ends sooner than this never had the microphone: try the next
QUIET_PEAK = 200             # of 32768: nothing louder than this is silence (whisper makes up words for it)
RATE = "16000"               # what whisper wants
# what whisper writes for sounds that aren't words: [BLANK_AUDIO], (music), *coughs*
NOISE_RE = re.compile(r"\[[^\[\]]{1,40}\]|\((?:[a-z ]{0,20}(?:music|silence|noise|sound|applause|laughter|"
                      r"laughs|coughs?|coughing|sighs?|typing|clicking|breathing|inaudible)[a-z ]{0,20})\)|"
                      r"\*[a-z ]{1,30}\*|[♪♫]+", re.I)
KEEP_JOINERS = "\u200c\u200d"   # part of the spelling in some scripts


def conf_dir() -> str:
    return os.environ.get("KITTY_CONFIG_DIRECTORY") or os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "kitty")


def state_dir() -> str:
    return os.environ.get("NINELIVES_STATE") or os.path.expanduser("~/.local/state/ninelives")


def voice_dir() -> str:
    return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "ninelives", "voice")


def is_on(conf: str) -> bool:
    return os.path.exists(os.path.join(conf, "voice-on"))


# ---- the programs that do the work ---------------------------------------------------------------
def recorders(path: str) -> list:
    """The installed commands that record the default microphone into `path` until they get SIGINT,
    the likeliest first. (Installed isn't running: pw-record is often there on a PulseAudio desktop.)"""
    return [[name] + args for name, args in (
        ("pw-record", ["--rate", RATE, "--channels", "1", "--format", "s16", path]),
        ("parecord", ["--rate=" + RATE, "--channels=1", "--format=s16le", "--file-format=wav", path]),
        ("arecord", ["-q", "-r", RATE, "-c", "1", "-f", "S16_LE", "-t", "wav", path]),
        ("rec", ["-q", "-r", RATE, "-c", "1", "-b", "16", path])) if shutil.which(name)]      # rec: SoX (macOS)


def recorder(path: str) -> list:
    """The first of them ([]: none)."""
    return (recorders(path) or [[]])[0]


# what whisper calls its languages; a desktop language it doesn't know would make it give up
LANGUAGES = set("""en zh de es ru ko fr ja pt tr pl ca nl ar sv it id hi fi vi he uk el ms cs ro da hu ta no th ur hr
bg lt la mi ml cy sk te fa lv bn sr az sl kn et mk br eu is hy ne mn bs kk sq sw gl mr pa si km sn yo so af oc ka be
tg sd gu am yi lo uz fo ht ps tk nn mt sa lb my bo tl mg as tt haw ln ha ba jw su yue""".split())
SAME_LANGUAGE = {"nb": "no", "fil": "tl", "iw": "he", "jv": "jw", "in": "id"}


def language(conf: str) -> str:
    """The language to listen for, as whisper's two letters: voice-language, else the desktop's, else
    auto (whisper then goes through the recording twice: once to tell the language)."""
    try:
        with open(os.path.join(conf, "voice-language"), encoding="utf-8") as f:
            word = f.read(20).strip()
    except (OSError, ValueError):
        word = ""
    if not word:
        env = os.environ
        word = env.get("LC_ALL") or env.get("LC_MESSAGES") or env.get("LANG") or ""
    word = re.split(r"[-_.@]", word)[0].lower()     # de_DE.UTF-8, pt-BR: the language is the first part
    word = SAME_LANGUAGE.get(word, word)
    return word if word in LANGUAGES else "auto"


def seconds(path: str) -> float:
    try:
        with wave.open(path, "rb") as w:
            return w.getnframes() / w.getframerate()
    except (OSError, EOFError, wave.Error, ZeroDivisionError):
        return 0.0


def writer(conf: str, path: str) -> list:
    """The command that prints the words in the recording `path` ([]: none set up)."""
    try:
        with open(os.path.join(conf, "voice-command"), encoding="utf-8") as f:
            words = shlex.split(f.read(4096), comments=True)
    except (OSError, ValueError):
        words = []
    if words:
        out = [w.replace("{file}", path) for w in words]
        return [os.path.expanduser(out[0])] + out[1:] + ([] if out != words else [path])
    here = voice_dir()
    cli = os.path.join(here, "whisper-cli")
    if not os.access(cli, os.X_OK):
        cli = shutil.which("whisper-cli") or ""
    models = [m for m in glob.glob(os.path.join(glob.escape(here), "ggml-*.bin"))
              if os.path.isfile(m) and not re.search(r"vad|silero", os.path.basename(m))]   # (those only tell speech from noise)
    if not cli or not models:
        return []
    model = max(models, key=os.path.getmtime)       # several: the one added last
    cmd = [cli, "-m", model, "-f", path, "-l", language(conf), "-nt", "-np",
           "-t", str(max(1, min(16, (os.cpu_count() or 4) // 2)))]
    # whisper always works through 30 seconds, silence or not; half of that (768 steps of 20 ms, 15 s)
    # is enough for a short recording and takes about half the time
    return cmd + (["-ac", "768"] if 0 < seconds(path) <= SHORT_SECONDS else [])


# ---- the words -----------------------------------------------------------------------------------
def clean(text: str) -> str:
    """What was said as one line that is safe to type: no line breaks (a line break is Enter), no
    control or invisible characters (an escape sequence is a key press), no notes like [BLANK_AUDIO]."""
    text = "".join(c if c in KEEP_JOINERS or not unicodedata.category(c).startswith(("C", "Zl", "Zp")) else " "
                   for c in text)
    text = " ".join(NOISE_RE.sub(" ", text).split())
    return text if any(c.isalnum() for c in text) else ""    # (a lone "." is whisper's word for a hum)


def heard(path: str) -> bool:
    """Is there anything in the recording but silence?"""
    try:
        with wave.open(path, "rb") as w:
            if w.getsampwidth() != 2:
                return True                         # not ours to judge
            data = array.array("h", w.readframes(w.getnframes()))
            if sys.byteorder == "big":
                data.byteswap()
            long_enough = len(data) >= MIN_SECONDS * w.getframerate() * w.getnchannels()
    except (OSError, EOFError, wave.Error, ValueError):
        return False
    return long_enough and max(max(data), -min(data)) > QUIET_PEAK


# ---- kitty and the desktop -----------------------------------------------------------------------
def kitty(*args, text=None) -> bool:
    # (the connection launch --allow-remote-control hands us: see tab-finder.py)
    listen = os.environ.get("KITTY_LISTEN_ON", "")
    fds = (int(listen[3:]),) if listen.startswith("fd:") and listen[3:].isdigit() else ()
    try:
        return subprocess.run(["kitty", "@", *args], input=(text or "").encode("utf-8"), stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, pass_fds=fds, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


PANELS = ("settings.py", "tab-finder.py", "cat-helper.py", "shortcuts.sh")


def in_a_panel(window: str, conf: str) -> bool:
    """Is that window one of NineLives' own panels (the settings, the search box, the F1 sheet, the
    cat's helper)? They read single keys, so your words would press them: "hello" changes settings."""
    listen = os.environ.get("KITTY_LISTEN_ON", "")
    fds = (int(listen[3:]),) if listen.startswith("fd:") and listen[3:].isdigit() else ()
    try:
        out = subprocess.run(["kitty", "@", "ls", "--match", f"id:{window}"], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, pass_fds=fds, timeout=10).stdout
        ours = {os.path.join(os.path.realpath(conf), name) for name in PANELS}
        # the script a python or a shell runs (or the script itself), not a file named to an editor
        runs = lambda argv: argv[:1] + ([a for a in argv[1:] if not a.startswith("-")][:1]       # (python3 -I …)
                                        if re.match(r"^(python[\d.]*|sh|bash)$", os.path.basename(argv[0])) else [])
        return any(os.path.realpath(arg) in ours
                   for os_window in json.loads(out) for tab in os_window["tabs"] for w in tab["windows"]
                   if str(w.get("id")) == window
                   for proc in w.get("foreground_processes") or () if proc.get("cmdline")
                   for arg in runs(list(proc["cmdline"])))
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
        return False                                # can't tell: as before


def type_into(window: str, text: str) -> bool:
    """Put the words in a kitty window, as a paste where the program knows pastes. False if it's gone
    (send-text itself never says so)."""
    return (kitty("ls", "--match", f"id:{window}")
            and kitty("send-text", "--match", f"id:{window}", "--bracketed-paste=auto", "--stdin", text=text))


def notify(body: str) -> None:
    """A desktop notification. (Never what was said: notifications are kept in a list.)"""
    if os.environ.get("NINELIVES_QUIET"):
        return
    if IS_MACOS:
        cmd = ["osascript", "-e", "on run argv", "-e", 'display notification (item 1 of argv) with title "Voice input"',
               "-e", "end run", body]
    else:
        cmd = ["gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications",
               "--object-path", "/org/freedesktop/Notifications", "--method", "org.freedesktop.Notifications.Notify",
               "NineLives", "0", "audio-input-microphone-symbolic", "Voice input", body, "[]", "{}", "6000"]
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


# ---- one recording at a time ---------------------------------------------------------------------
class Phase:
    """voice.txt in the state folder: listening or writing, touched every BEAT seconds so the sidebar
    can tell a live one from one left by a crash."""

    def __init__(self, state: str):
        self.path, self.word, self.at = os.path.join(state, "voice.txt"), "", 0.0

    def set(self, word: str) -> None:
        self.word, self.at = word, time.monotonic()
        with open(self.path + ".tmp", "w", encoding="utf-8") as f:
            f.write(word + "\n")
        os.replace(self.path + ".tmp", self.path)

    def beat(self) -> None:
        if time.monotonic() - self.at >= BEAT:
            self.set(self.word)

    def clear(self) -> None:
        remove(self.path)


def remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _die_with_us() -> None:
    """In the child, before it runs: if voice.py is killed the recorder goes too, so the microphone
    can't stay open (Linux: PR_SET_PDEATHSIG)."""
    if sys.platform.startswith("linux"):
        try:
            import ctypes
            ctypes.CDLL(None).prctl(1, signal.SIGTERM)
        except Exception:
            pass


def stop(proc) -> None:
    """End the program so that a recorder finishes its file (SIGINT, as Ctrl+C), harder if it won't,
    and whatever it started itself (each runs in a process group of its own)."""
    if proc.poll() is not None:
        return                                      # it ended by itself: what it left running is its business
    for sig, wait in ((signal.SIGINT, 2.0), (signal.SIGTERM, 1.0), (signal.SIGKILL, 1.0)):
        try:
            os.killpg(proc.pid, sig)
            proc.wait(wait)
            break
        except (OSError, subprocess.TimeoutExpired):
            pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)         # a helper that ignored the rest
    except OSError:
        pass


def clock_ns() -> int:
    """A clock that only goes forward (setting the date can't move it) and is the same in every
    program. Not time.monotonic_ns(): on macOS before Python 3.10 that one starts over in each."""
    return time.clock_gettime_ns(time.CLOCK_MONOTONIC)


def _stop_time(stop_file: str) -> int:
    try:
        with open(stop_file, encoding="ascii") as f:
            return int(f.read(30) or 0)
    except (OSError, ValueError):
        return 0


def pressed_again(stop_file: str, since: int, stale: int = 0) -> bool:
    """The second press came: voice.stop holds a clock_ns() after `since`. (An older one was left by a
    crash; nothing deletes the file as listening starts, so a very quick second press isn't lost.)"""
    at = _stop_time(stop_file)
    return at >= since and at != stale and at > 0


def left_over(stop_file: str) -> int:
    """That clock starts over when the computer does: a stop that a crash left before then can hold a
    time still to come, and would end a recording when the clock reaches it. That time, or 0."""
    at = _stop_time(stop_file)
    return at if at > clock_ns() else 0


def record(path: str, stop_file: str, phase: Phase, since: int = 0, stale: int = 0) -> bool:
    """Listen until the second press (stop_file) or MAX_SECONDS. False if it didn't work, or kitty
    went away meanwhile. A recorder that gives up within WONT_START hands over to the next one."""
    parent = os.getppid()
    end = time.monotonic() + MAX_SECONDS
    for cmd in recorders(path):
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, preexec_fn=_die_with_us, start_new_session=True)
        except (OSError, ValueError):               # (uninstalled since we looked)
            continue
        began = time.monotonic()
        try:
            phase.set("listening")
            while time.monotonic() < end and not pressed_again(stop_file, since, stale):
                if os.getppid() != parent:
                    return False                    # kitty is gone
                if proc.poll() is not None:
                    break                           # no microphone for this one
                phase.beat()
                time.sleep(POLL)
            else:
                return True
        finally:
            stop(proc)
        if time.monotonic() - began >= WONT_START:
            return False                            # it was recording, and stopped by itself
        remove(path)                                # (what it may have begun)
    return False


def write_down(conf: str, path: str, phase: Phase):
    """What was said (cleaned), or None if the speech program failed."""
    phase.set("writing")
    with tempfile.TemporaryFile(dir=os.path.dirname(path)) as out:     # (next to the recording: private)
        try:
            proc = subprocess.Popen(writer(conf, path), stdin=subprocess.DEVNULL, stdout=out,
                                    stderr=subprocess.DEVNULL, preexec_fn=_die_with_us, start_new_session=True)
        except (OSError, ValueError, IndexError):   # (IndexError: voice-command went away meanwhile)
            return None
        end = time.monotonic() + WRITE_SECONDS
        try:
            while proc.poll() is None:
                if time.monotonic() > end:
                    return None
                phase.beat()
                time.sleep(POLL)
        finally:
            stop(proc)
        if proc.returncode != 0:
            return None
        out.seek(0)
        return clean(out.read(200_000).decode("utf-8", "replace"))


def _private_place(state: str) -> tuple:
    """(the folder our private folders go in, how their names start). The name holds a mark of the state
    folder: another kitty with its own (a test one) never takes this one's recording for a leftover."""
    run = os.environ.get("XDG_RUNTIME_DIR") or ""
    mark = hashlib.sha256(os.path.realpath(state).encode("utf-8", "surrogateescape")).hexdigest()[:8]
    return run if os.path.isdir(run) else tempfile.gettempdir(), f"ninelives-voice-{mark}-"


def private_dir(state: str):
    """A new folder only you can open, in memory where the system has such a place."""
    base, prefix = _private_place(state)
    return tempfile.TemporaryDirectory(prefix=prefix, dir=base)


def sweep(state: str) -> None:
    """Delete what a killed voice.py left behind. Only with the lock held: then none is in use."""
    base, prefix = _private_place(state)
    for d in glob.glob(os.path.join(glob.escape(base), prefix + "*")):
        try:
            if not os.path.islink(d) and os.lstat(d).st_uid == os.getuid():
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def toggle(window: str) -> int:
    conf, state = conf_dir(), state_dir()
    os.makedirs(state, exist_ok=True)
    stop_file = os.path.join(state, "voice.stop")
    since = clock_ns()
    with open(os.path.join(state, "voice.lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:                             # one is listening: this is the second press
            with open(stop_file + ".tmp", "w", encoding="ascii") as f:
                f.write(str(clock_ns()))
            os.replace(stop_file + ".tmp", stop_file)
            return 0
        sweep(state)
        code, trouble = _listen_and_write(window, conf, state, stop_file, since, left_over(stop_file))
    if trouble:
        notify(trouble)                             # (the lock is free: a new press starts at once)
    return code


def _listen_and_write(window: str, conf: str, state: str, stop_file: str, since: int, stale: int = 0) -> tuple:
    """(exit code, what to tell you or "")."""
    if os.environ.get("NINELIVES_QUIET"):           # the dev kitty never opens the microphone
        return 0, ""
    if not is_on(conf):
        return 1, "It's off. Turn it on with ⚙ (Ctrl+Shift+F2) or: kitty-voice on"
    if not window.isdigit():
        return 2, ""
    if not recorder(""):
        return 1, ("Nothing here can record: install PipeWire's pw-record" if not IS_MACOS else
                   "Nothing here can record: install SoX (brew install sox)")
    speech = writer(conf, "")
    if not speech:
        return 1, "No speech program yet. How to add one: kitty-voice"
    if not shutil.which(speech[0]):
        return 1, f"The speech program isn't installed: {os.path.basename(speech[0])[:60]}. Check it with: kitty-voice"
    if in_a_panel(window, conf):
        return 1, "Close this panel first: your words go into a tab, and here they would press keys"
    parent = os.getppid()
    phase = Phase(state)
    # (killed, or kitty closing: clean up on the way out)
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: sys.exit(1))
    try:
        with private_dir(state) as tmp:
            path = os.path.join(tmp, "said.wav")
            if not record(path, stop_file, phase, since, stale):
                if os.getppid() != parent:
                    return 1, ""                    # kitty closed: nothing to tell, nobody to tell it to
                return 1, "The microphone didn't open, or stopped by itself"
            if not heard(path):
                return 1, "I didn't hear anything. Is the right microphone your default one?"
            said = write_down(conf, path, phase)
            if said is None:
                return 1, "The speech program didn't work. Check it with: kitty-voice"
            if not said:
                return 1, "I didn't catch any words"
            if not type_into(window, said + " "):
                return 1, "The tab you were talking to is closed"
            return 0, ""
    finally:
        phase.clear()
        remove(stop_file)


def status() -> str:
    conf = conf_dir()
    rec, wri = recorder(""), writer(conf, "RECORDING")
    if not wri:
        said = f"none yet: put whisper-cli and a ggml-*.bin model in {voice_dir()}"
    elif not shutil.which(wri[0]):
        said = f"{os.path.basename(wri[0])} (from voice-command): not found, so nothing would be written"
    elif os.path.basename(wri[0]) == "whisper-cli" and "-m" in wri:
        said = f"whisper-cli, {os.path.basename(wri[wri.index('-m') + 1])}"
    else:
        said = f"{os.path.basename(wri[0])} (from voice-command)"
    return (f"voice input: {'on' if is_on(conf) else 'off'}\nrecords with: {rec[0] if rec else 'nothing found'}\n"
            f"speech to text: {said}\n")


def main() -> int:
    args = sys.argv[1:]
    if args[:1] == ["toggle"] and len(args) == 2:
        return toggle(args[1])
    if args == ["status"]:
        sys.stdout.write(status())
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
