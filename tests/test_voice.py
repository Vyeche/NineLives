#!/usr/bin/env python3
"""Unit tests for config/voice.py (voice input). No microphone, no kitty: stub programs on a PATH of
their own stand in for the recorder, the speech program, kitty and the notifications.
    python3 tests/test_voice.py"""
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import wave
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
VOICE = os.path.join(HERE, "..", "config", "voice.py")
RECORDER = """#!{py}
import signal, sys, time, wave
open({log!r}, "a").write("rec " + sys.argv[-1] + "\\n")
def done(*_):
    with wave.open(sys.argv[-1], "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes({frames!r} * 8000)
    sys.exit(0)
signal.signal(signal.SIGINT, done)
open({ready!r}, "w").close()
while True:
    time.sleep(0.05)
"""


def load():
    spec = importlib.util.spec_from_file_location("nl_voice", VOICE)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class VoiceCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.t = self.tmp.name
        self.conf, self.state, self.bin, self.run, self.data = (os.path.join(t, d) for d in ("conf", "state", "bin", "run", "data"))
        for d in (self.conf, self.state, self.bin, self.run, self.data):
            os.makedirs(d)
        self.log, self.ready = os.path.join(t, "log"), os.path.join(t, "ready")
        self.vars = {"PATH": self.bin + ":/usr/bin:/bin", "HOME": t, "KITTY_CONFIG_DIRECTORY": self.conf,
                     "NINELIVES_STATE": self.state, "XDG_RUNTIME_DIR": self.run, "XDG_DATA_HOME": self.data}
        env = mock.patch.dict(os.environ, self.vars, clear=True)
        env.start()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(env.stop)
        self.v = load()

    def stub(self, name, text):
        path = os.path.join(self.bin, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(path, 0o755)

    def setup_stubs(self, says="hello there", frames=b"\x00\x20\x00\xe0", kitty_ls=0, speech_exit=0, ls_says=None):
        for name in ("pw-record", "parecord", "arecord", "rec"):
            self.stub(name, RECORDER.format(py=sys.executable, log=self.log, frames=frames, ready=self.ready))
        self.stub("speech", f"#!/bin/sh\n[ -s \"$1\" ] || exit 9\necho \"speech $1\" >> '{self.log}'\n"
                            f"cat '{self.t}/says'\nexit {speech_exit}\n")
        with open(os.path.join(self.t, "says"), "w", encoding="utf-8") as f:
            f.write(says)
        self.stub("kitty", f"#!/bin/sh\necho \"kitty $*\" >> '{self.log}'\n"
                           f"case \"$2\" in ls) cat '{self.t}/ls'; exit {kitty_ls};; send-text) cat > '{self.t}/typed';; esac\n")
        with open(os.path.join(self.t, "ls"), "w", encoding="utf-8") as f:
            f.write(json.dumps(ls_says) if ls_says is not None else "")
        for name in ("gdbus", "osascript"):
            self.stub(name, f"#!/bin/sh\necho \"notify $*\" >> '{self.log}'\n")
        with open(os.path.join(self.conf, "voice-command"), "w") as f:
            f.write("speech {file}\n")

    def on(self):
        open(os.path.join(self.conf, "voice-on"), "w").close()

    def start(self, **env):
        p = subprocess.Popen([sys.executable, VOICE, "toggle", "42"], env={**self.vars, **env})
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.wait()))
        return p

    def wait(self, what, seconds=10):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if what():
                return True
            time.sleep(0.02)
        return False

    def read(self, path):
        try:
            with open(path, encoding="utf-8") as f:
                return f.read()
        except OSError:
            return ""

    def phase(self):
        return self.read(os.path.join(self.state, "voice.txt")).strip()

    def typed(self):
        return self.read(os.path.join(self.t, "typed"))

    def talk(self):
        """Press, talk, press again; the exit status of the one that listened."""
        p = self.start()
        self.assertTrue(self.wait(lambda: os.path.exists(self.ready)))
        self.assertTrue(self.wait(lambda: self.phase() == "listening"))
        self.assertEqual(self.start().wait(10), 0)
        return p.wait(15)

    def assert_clean(self):
        self.assertEqual(os.listdir(self.run), [])           # no recording left
        self.assertEqual(sorted(os.listdir(self.state)), ["voice.lock"])


class Words(VoiceCase):
    def test_one_line_that_can_press_no_key(self):
        said = self.v.clean(" rm -rf x\nyes\r\n\x1b[A\x03\x04\t ok\u2028then\x9b31m\u202e end\n")
        self.assertEqual(said, "rm -rf x yes [A ok then 31m end")
        self.assertTrue(said.isprintable())

    def test_noises_are_not_words(self):
        for noise in ("[BLANK_AUDIO]", " [ Silence ]\n", "(upbeat music)", "*coughs*", "♪ ♪", " .\n", "..."):
            self.assertEqual(self.v.clean(noise), "", noise)
        self.assertEqual(self.v.clean("Fix the test (the slow one) [MUSIC] please."), "Fix the test (the slow one) please.")

    def test_other_languages_stay(self):
        for said in ("Größe ändern", "修复测试", "می\u200cخواهم"):
            self.assertEqual(self.v.clean(said), said)

    def wav(self, frames, rate=16000):
        path = os.path.join(self.t, "x.wav")
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(frames)
        return path

    def test_silence_is_not_sent_to_the_speech_program(self):
        self.assertTrue(self.v.heard(self.wav(b"\x00\x20\x00\xe0" * 8000)))
        self.assertFalse(self.v.heard(self.wav(b"\x10\x00\xf0\xff" * 8000)))     # a quiet hiss
        self.assertFalse(self.v.heard(self.wav(b"\x00\x20" * 1600)))             # a tenth of a second
        self.assertFalse(self.v.heard(self.wav(b"")))
        self.assertFalse(self.v.heard(os.path.join(self.t, "missing.wav")))


class Programs(VoiceCase):
    def test_your_own_command(self):
        path = os.path.join(self.conf, "voice-command")
        for text, want in (("hear --in {file} -q\n", ["hear", "--in", "/r.wav", "-q"]), ("hear 'a b'", ["hear", "a b", "/r.wav"]),
                           ("~/bin/hear", [self.t + "/bin/hear", "/r.wav"]), ("hear 'open", []), ("", [])):
            with open(path, "w") as f:
                f.write(text)
            self.assertEqual(self.v.writer(self.conf, "/r.wav"), want, text)

    def test_whisper_needs_the_program_and_a_model(self):
        here = os.path.join(self.data, "ninelives", "voice")
        os.makedirs(here)
        with mock.patch.object(shutil, "which", lambda n: None):
            open(os.path.join(here, "ggml-base.bin"), "w").close()
            self.assertEqual(self.v.writer(self.conf, "/r.wav"), [])
            self.assertIn("none yet", self.v.status())
            cli = os.path.join(here, "whisper-cli")
            open(cli, "w").close()
            os.chmod(cli, 0o755)
            cmd = self.v.writer(self.conf, "/r.wav")
        self.assertEqual(cmd[:5], [cli, "-m", os.path.join(here, "ggml-base.bin"), "-f", "/r.wav"])

        self.assertEqual(cmd[5:7], ["-l", "auto"])                             # (no LANG here)

    def test_a_short_recording_gets_a_short_look(self):
        here = os.path.join(self.data, "ninelives", "voice")
        os.makedirs(here)
        open(os.path.join(here, "ggml-base.bin"), "w").close()
        self.stub("whisper-cli", "#!/bin/sh\n")
        path = os.path.join(self.t, "x.wav")
        for length, short in ((5, True), (14, True), (15, False), (60, False)):
            with wave.open(path, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(b"\0\0" * 16000 * length)
            self.assertEqual("-ac" in self.v.writer(self.conf, path), short, length)

    def test_the_language_is_the_desktops_or_yours(self):
        for env, want in (({"LANG": "en_US.UTF-8"}, "en"), ({"LANG": "de_DE.UTF-8", "LC_ALL": "fr"}, "fr"),
                          ({"LANG": "C.UTF-8"}, "auto"), ({"LANG": "POSIX"}, "auto"), ({}, "auto")):
            with mock.patch.dict(os.environ, env):
                self.assertEqual(self.v.language(self.conf), want, env)
        for text, want in (("nl\n", "nl"), ("AUTO", "auto"), ("--x", "auto"), ("de_DE\n", "de"), ("pt-BR", "pt"),
                           ("de_DE.UTF-8", "de")):
            with open(os.path.join(self.conf, "voice-language"), "w") as f:
                f.write(text)
            with mock.patch.dict(os.environ, {"LANG": "en_US.UTF-8"}):
                self.assertEqual(self.v.language(self.conf), want, text)

    def test_a_recorder_is_found(self):
        with mock.patch.object(shutil, "which", lambda n: n if n == "arecord" else None):
            self.assertEqual(self.v.recorder("/r.wav")[0], "arecord")
        with mock.patch.object(shutil, "which", lambda n: None):
            self.assertEqual(self.v.recorder("/r.wav"), [])


class Talking(VoiceCase):
    def test_twice_and_the_words_are_in_the_tab(self):
        self.setup_stubs(says="fix the\nlogin bug\x1b[A\n")
        self.on()
        self.assertEqual(self.talk(), 0)
        self.assertEqual(self.typed(), "fix the login bug [A ")                 # one line, no Enter
        log = self.read(self.log)
        self.assertIn("send-text --match id:42 --bracketed-paste=auto --stdin", log)
        self.assertNotIn("login", log)                                         # never on a command line
        self.assertNotIn("notify", log)
        self.assert_clean()

    def test_off_never_opens_the_microphone(self):
        self.setup_stubs()
        self.assertEqual(self.start().wait(10), 1)
        self.assertNotIn("rec ", self.read(self.log))
        self.assertIn("kitty-voice on", self.read(self.log))
        self.assert_clean()

    def test_nor_does_a_dev_kitty(self):
        self.setup_stubs()
        self.on()
        self.assertEqual(self.start(NINELIVES_QUIET="1").wait(10), 0)
        self.assertEqual(self.read(self.log), "")

    def test_no_speech_program_says_so_before_listening(self):
        self.setup_stubs()
        self.on()
        os.remove(os.path.join(self.conf, "voice-command"))
        self.assertEqual(self.start().wait(10), 1)
        self.assertNotIn("rec ", self.read(self.log))
        self.assertIn("No speech program yet", self.read(self.log))

    def test_troubles_are_told_and_nothing_is_typed(self):
        for args, told in (({"frames": b"\x00\x00\x00\x00"}, "didn't hear anything"), ({"says": "[BLANK_AUDIO]"}, "didn't catch"),
                           ({"speech_exit": 3}, "speech program didn't work"), ({"kitty_ls": 1}, "is closed")):
            self.setup_stubs(**args)
            self.on()
            for f in (self.ready, self.log):
                self.v.remove(f)
            self.assertEqual(self.talk(), 1, told)
            self.assertIn(told, self.read(self.log))
            self.assertNotIn("hello there", self.read(self.log))               # a notification never quotes you
            self.assertEqual(self.typed(), "")
            self.assert_clean()

    def test_stopped_from_outside_it_closes_the_microphone(self):
        self.setup_stubs()
        self.on()
        p = self.start()
        self.assertTrue(self.wait(lambda: self.phase() == "listening" and os.path.exists(self.ready)))
        p.send_signal(signal.SIGTERM)
        self.assertEqual(p.wait(10), 1)
        self.assertEqual(self.typed(), "")
        self.assert_clean()

    @unittest.skipUnless(sys.platform.startswith("linux"), "PR_SET_PDEATHSIG is Linux's")
    def test_even_killed_it_takes_the_recorder_with_it(self):
        self.setup_stubs()
        self.on()
        p = self.start()
        self.assertTrue(self.wait(lambda: self.phase() == "listening" and os.path.exists(self.ready)))
        kids = subprocess.run(["pgrep", "-P", str(p.pid)], capture_output=True, text=True).stdout.split()
        self.assertEqual(len(kids), 1)
        p.kill()
        p.wait()
        self.assertTrue(self.wait(lambda: not os.path.exists(f"/proc/{kids[0]}")
                                  or ") Z " in self.read(f"/proc/{kids[0]}/stat")))

    def left(self):
        return [d for d in os.listdir(self.run) if d.startswith("ninelives-voice-")]

    def test_a_killed_ones_recording_goes_at_the_next_press(self):
        self.setup_stubs()
        self.on()
        p = self.start()
        self.assertTrue(self.wait(lambda: self.phase() == "listening" and os.path.exists(self.ready)))
        p.kill()
        p.wait()
        self.assertEqual(len(self.left()), 1)
        os.makedirs(os.path.join(self.run, "ninelives-voice-otherone-x"))      # another kitty's: not ours to touch
        os.remove(os.path.join(self.conf, "voice-on"))
        self.start().wait()                                                    # even with voice input off by now
        self.assertEqual(self.left(), ["ninelives-voice-otherone-x"])

    def test_only_a_press_after_the_first_stops_it(self):
        f = os.path.join(self.state, "voice.stop")
        self.assertFalse(self.v.pressed_again(f, 5))
        for text, yes in (("4", False), ("5", True), ("", False), ("junk", False)):
            with open(f, "w") as out:
                out.write(text)
            self.assertEqual(self.v.pressed_again(f, 5), yes, text)

    def test_a_clock_set_back_between_the_presses_still_stops_it(self):
        # the second press notes a time the computer's clock can't change (one that only goes forward)
        import fcntl
        with open(os.path.join(self.state, "voice.lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)                                   # (one is listening)
            with mock.patch.object(self.v.time, "time_ns", side_effect=AssertionError("the wall clock")), \
                    mock.patch.object(self.v.time, "time", side_effect=AssertionError("the wall clock")), \
                    mock.patch.object(self.v.time, "monotonic_ns", side_effect=AssertionError("each program's own on macOS before Python 3.10")):
                self.assertEqual(self.v.toggle("42"), 0)
        noted = int(self.read(os.path.join(self.state, "voice.stop")))
        self.assertLess(abs(noted - time.clock_gettime_ns(time.CLOCK_MONOTONIC)), 5_000_000_000)

    def test_a_stop_left_by_a_crash_before_a_restart_stops_nothing(self):
        self.setup_stubs()
        self.on()
        with open(os.path.join(self.state, "voice.stop"), "w") as f:
            f.write(str(time.clock_gettime_ns(time.CLOCK_MONOTONIC) + 10 ** 15))                       # (that clock starts over at boot)
        p = self.start()
        self.assertTrue(self.wait(lambda: os.path.exists(self.ready) and self.phase() == "listening"))
        time.sleep(0.4)
        self.assertIsNone(p.poll())                                            # still listening
        self.assertEqual(self.start().wait(10), 0)
        self.assertEqual(p.wait(15), 0)
        self.assertEqual(self.typed(), "hello there ")

    def test_a_leftover_stop_is_ignored_and_never_deletes_a_new_one(self):
        f = os.path.join(self.state, "voice.stop")
        self.assertEqual(self.v.left_over(f), 0)                               # none there
        later = self.v.clock_ns() + 10 ** 15
        with open(f, "w") as out:
            out.write(str(later))
        self.assertEqual(self.v.left_over(f), later)
        self.assertTrue(os.path.exists(f))                                     # (deleting could take a new press along)
        self.assertFalse(self.v.pressed_again(f, 5, later))
        now = self.v.clock_ns()
        with open(f, "w") as out:
            out.write(str(now))                                                # the second press, already there
        self.assertEqual(self.v.left_over(f), 0)
        self.assertTrue(self.v.pressed_again(f, now - 1, later))

    def test_a_ninelives_panel_is_not_typed_into(self):
        # the settings list, the search box, the F1 sheet and the cat's helper read single keys:
        # your words would press them
        for cmdline in (["python3", os.path.join(self.conf, "settings.py")], ["python3", os.path.join(self.conf, "tab-finder.py"), "search"],
                        ["python3", os.path.join(self.conf, "cat-helper.py")], ["bash", os.path.join(self.conf, "shortcuts.sh")]):
            self.setup_stubs(ls_says=[{"tabs": [{"windows": [{"id": 42, "foreground_processes": [{"cmdline": cmdline}]}]}]}])
            self.on()
            self.v.remove(self.log)
            self.assertEqual(self.start().wait(10), 1, cmdline)
            self.assertNotIn("rec ", self.read(self.log))
            self.assertIn("Close this panel first", self.read(self.log))
            self.assert_clean()
        for cmdline, panel in ((["python3", "-I", os.path.join(self.conf, "settings.py")], True),
                               (["python3", "-I", "report.py", os.path.join(self.conf, "settings.py")], False)):
            self.setup_stubs(ls_says=[{"tabs": [{"windows": [{"id": 42, "foreground_processes": [{"cmdline": cmdline}]}]}]}])
            with mock.patch.dict(os.environ, {"PATH": self.bin + os.pathsep + os.environ["PATH"]}):
                self.assertEqual(self.v.in_a_panel("42", self.conf), panel, cmdline)
        # the panel's file open in an editor, or named to an agent, is no panel
        for cmdline in (["vim", "settings.py"], ["vim", os.path.join(self.conf, "settings.py")],
                        ["claude", "--file", os.path.join(self.conf, "tab-finder.py")]):
            self.setup_stubs(ls_says=[{"tabs": [{"windows": [{"id": 42, "foreground_processes": [{"cmdline": cmdline}]}]}]}])
            for f in (self.ready, self.log, os.path.join(self.t, "typed")):
                self.v.remove(f)
            self.assertEqual(self.talk(), 0, cmdline)
            self.assertEqual(self.typed(), "hello there ")

    def test_a_recorder_that_wont_start_hands_over_to_the_next(self):
        self.setup_stubs()
        self.stub("pw-record", "#!/bin/sh\nexit 1\n")                          # installed, but this desktop runs PulseAudio
        self.on()
        self.assertEqual(self.talk(), 0)
        self.assertEqual(self.typed(), "hello there ")
        self.assertNotIn("notify", self.read(self.log))
        self.assert_clean()

    def test_no_recorder_works_is_told(self):
        self.setup_stubs()
        for name in ("pw-record", "parecord", "arecord", "rec"):
            self.stub(name, "#!/bin/sh\nexit 1\n")
        self.on()
        self.assertEqual(self.start().wait(10), 1)
        self.assertIn("microphone didn't open", self.read(self.log))
        self.assert_clean()

    def test_a_speech_program_that_isnt_installed_is_told_before_you_talk(self):
        self.setup_stubs()
        self.on()
        with open(os.path.join(self.conf, "voice-command"), "w") as f:
            f.write("no-such-speech-program {file}\n")
        self.assertEqual(self.start().wait(10), 1)
        self.assertNotIn("rec ", self.read(self.log))
        self.assertIn("no-such-speech-program", self.read(self.log))
        self.assertIn("not found", self.v.status())

    def test_kitty_closing_while_you_talk_tells_nothing(self):
        self.setup_stubs()
        self.on()
        sh = subprocess.Popen(["sh", "-c", f'"{sys.executable}" "{VOICE}" toggle 42 & while [ ! -e "{self.ready}" ]; do sleep 0.05; done; sleep 0.3'],
                              env=self.vars)
        self.assertEqual(sh.wait(15), 0)                                       # the one that started it is gone
        self.assertTrue(self.wait(lambda: sorted(os.listdir(self.state)) == ["voice.lock"]))
        time.sleep(0.3)
        self.assertNotIn("notify", self.read(self.log))
        self.assertEqual(self.typed(), "")

    def test_two_presses_at_once_never_leave_it_listening(self):
        self.setup_stubs()
        self.on()
        for _ in range(6):
            pair = [self.start(), self.start()]
            for p in pair:
                p.wait(10)                                                     # (MAX_SECONDS is far longer)
            self.assertIsNone(self.phase() or None)

    def test_a_speech_program_that_vanished_is_a_trouble_not_a_crash(self):
        path = os.path.join(self.run, "said.wav")
        self.assertIsNone(self.v.write_down(self.conf, path, self.v.Phase(self.state)))
        with mock.patch.object(self.v, "recorders", lambda p: []):
            self.assertFalse(self.v.record(path, os.path.join(self.state, "voice.stop"), self.v.Phase(self.state)))

    def test_a_hung_wrapper_goes_with_everything_it_started(self):
        self.stub("wrap", f"#!/bin/sh\nsleep 300 &\necho $! > '{self.t}/kid'\nwait\n")
        with open(os.path.join(self.conf, "voice-command"), "w") as f:
            f.write("wrap")
        self.v.WRITE_SECONDS = 0.5
        self.assertIsNone(self.v.write_down(self.conf, os.path.join(self.run, "said.wav"), self.v.Phase(self.state)))
        kid = self.read(os.path.join(self.t, "kid")).strip()
        self.assertTrue(self.wait(lambda: subprocess.run(["ps", "-o", "stat=", "-p", kid], capture_output=True,
                                                         text=True).stdout.strip()[:1] in ("", "Z")))

    def test_languages_whisper_doesnt_know(self):
        for lang, want in (("nb_NO.UTF-8", "no"), ("fil_PH", "tl"), ("ast_ES", "auto"), ("en_US.UTF-8", "en"), ("C", "auto")):
            with mock.patch.dict(os.environ, {"LC_ALL": lang}):
                self.assertEqual(self.v.language(self.conf), want)

    def test_the_microphone_closes_by_itself(self):
        self.setup_stubs()
        self.v.MAX_SECONDS = 0.6
        path = os.path.join(self.run, "said.wav")
        phase = self.v.Phase(self.state)
        t0 = time.monotonic()
        self.assertTrue(self.v.record(path, os.path.join(self.state, "voice.stop"), phase))
        self.assertLess(time.monotonic() - t0, 5)


if __name__ == "__main__":
    unittest.main()
