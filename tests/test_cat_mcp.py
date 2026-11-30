#!/usr/bin/env python3
"""Unit tests for tools/cat-mcp/server.py (the agents' MCP server for Nine in the hidden test kitty),
without a kitty, a display or real processes: /proc is a fake tree in a temp folder and subprocess
is replaced. They cover the protocol (initialize, tools/list, calls, errors), argument checks, the
safety refusals (a kitty on the test socket that isn't this server's, the wrong display, check.sh
or record.sh busy with the test kitty, a point off the hidden screen, a config folder that could be
the real one), the state-file parsers and the clip's pixel tracking.
    python3 -m unittest discover -s tests"""
import importlib.util
import json
import os
import stat
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SOCK = "unix:@ninelives-test-kitty"


def load(env):
    with mock.patch.dict(os.environ, env):
        spec = importlib.util.spec_from_file_location("nl_cat_mcp", os.path.join(HERE, "..", "tools", "cat-mcp", "server.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    return mod


class FakeProc:
    """A /proc tree: processes (cmdline, environ, ppid, socket fds) and net/unix."""

    def __init__(self, root):
        self.root = root
        self.sockets = []                       # (inode, path)
        os.makedirs(os.path.join(root, "net"))
        self._write_unix()

    def _write_unix(self):
        with open(os.path.join(self.root, "net", "unix"), "wb") as f:
            f.write(b"Num       RefCount Protocol Flags    Type St Inode Path\n")
            for inode, path in self.sockets:
                f.write(f"0000000000000000: 00000002 00000000 00010000 0001 01 {inode} {path}\n".encode())
            f.write(b"0000000000000000: 00000002 00000000 00010000 0001 01 99999 @\xfe\xffbinary\n")   # (not UTF-8)

    def socket(self, inode, path):
        self.sockets.append((str(inode), path))
        self._write_unix()

    def proc(self, pid, cmd, env=None, ppid=1, fds=()):
        d = os.path.join(self.root, str(pid))
        os.makedirs(os.path.join(d, "fd"), exist_ok=True)
        with open(os.path.join(d, "cmdline"), "wb") as f:
            f.write(b"\0".join(a.encode() for a in cmd) + b"\0")
        with open(os.path.join(d, "environ"), "wb") as f:
            f.write(b"\0".join(f"{k}={v}".encode() for k, v in (env or {}).items()) + b"\0")
        with open(os.path.join(d, "stat"), "w") as f:
            f.write(f"{pid} ({os.path.basename(cmd[0]) if cmd else 'x'}) S {ppid} 0 0 0\n")
        for i, inode in enumerate(fds):
            os.symlink(f"socket:[{inode}]", os.path.join(d, "fd", str(10 + i)))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = os.path.join(self.tmp.name, "out")
        clean = {k: "" for k in ("NL_TEST_DISPLAY", "KITTY_LISTEN_ON", "KITTY_CONFIG_DIRECTORY")}
        self.env = mock.patch.dict(os.environ, {"NL_CAT_MCP_DIR": self.out, "DISPLAY": ":1", **clean})
        self.env.start()
        for k in clean:
            os.environ.pop(k, None)
        self.srv = load({})
        self.fp = FakeProc(os.path.join(self.tmp.name, "proc"))
        self.srv.PROC = self.fp.root
        self.run = mock.patch.object(self.srv.subprocess, "run", side_effect=AssertionError("must not run anything")).start()
        self.popen = mock.patch.object(self.srv.subprocess, "Popen", side_effect=AssertionError("must not start anything")).start()
        mock.patch.object(self.srv.time, "sleep").start()

    def tearDown(self):
        mock.patch.stopall()
        self.env.stop()
        self.tmp.cleanup()

    def our_kitty(self, pid=500, **env_over):
        """A test kitty of this server's on the socket, and Xvfb on :97."""
        t = self.srv.test_dir()
        env = {"DISPLAY": ":97", "NINELIVES_STATE": os.path.join(t, "state"),
               "KITTY_CONFIG_DIRECTORY": os.path.join(t, "home", ".config", "kitty"), **env_over}
        env = {k: v for k, v in env.items() if v is not None}
        self.fp.socket(1111, "@ninelives-test-kitty")
        self.fp.proc(pid, ["kitty", "-o", "x=1", "--listen-on", SOCK, "--directory", "/w", "bash"], env, fds=[1111])
        self.fp.socket(2222, "/tmp/.X11-unix/X97")
        self.fp.proc(400, ["Xvfb", ":97", "-screen", "0", "1100x760x24"], fds=[2222])
        os.makedirs(os.path.join(t, "state"), exist_ok=True)
        with open(os.path.join(t, "screen"), "w") as f:
            f.write("1100x760\n")

    def call(self, name, **args):
        return self.srv.handle({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                                "params": {"name": name, "arguments": args}})["result"]

    def assertRefused(self, result, words=""):
        self.assertTrue(result.get("isError"), result)
        text = result["content"][0]["text"]
        self.assertTrue(text.startswith("refused:"), text)
        self.assertIn(words, text)


class Protocol(Base):
    def test_initialize_and_list(self):
        r = self.srv.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
        self.assertEqual(r["result"]["serverInfo"]["name"], "ninelives-cat")
        self.assertEqual(r["result"]["protocolVersion"], "2025-06-18")
        tools = self.srv.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
        names = [t["name"] for t in tools]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(set(names), set(self.srv.HANDLERS))
        for t in tools:
            self.assertTrue(t["description"])
            self.assertEqual(t["inputSchema"]["type"], "object")
            self.assertFalse(t["inputSchema"]["additionalProperties"])
            for req in t["inputSchema"].get("required", []):
                self.assertIn(req, t["inputSchema"]["properties"])
        for want in ("start", "stop", "status", "tab_new", "tab_state", "tab_focus", "cat", "cat_click", "cat_menu_pick",
                     "bubble_button", "cat_drag", "hover", "tab_right_click", "keys", "type_text", "settings",
                     "screenshot", "observe", "log", "clip", "smoke_test"):
            self.assertIn(want, names)

    def test_notifications_unknown_methods_and_tools(self):
        self.assertIsNone(self.srv.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertEqual(self.srv.handle({"jsonrpc": "2.0", "id": 3, "method": "nope"})["error"]["code"], -32601)
        self.assertEqual(self.srv.handle({"jsonrpc": "2.0", "id": 4, "method": "ping"})["result"], {})
        r = self.call("no_such_tool")
        self.assertTrue(r["isError"])
        r = self.call("start", bogus=1)
        self.assertTrue(r["isError"])
        self.assertIn("unknown argument", r["content"][0]["text"])

    def test_main_loop_over_stdio(self):
        import io
        lines = [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}), "not json", "[1]",
                 json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})]
        out = io.StringIO()
        with mock.patch.object(self.srv.sys, "stdin", io.StringIO("\n".join(lines) + "\n")), \
                mock.patch.object(self.srv.sys, "stdout", out):
            self.srv.main()
        replies = [json.loads(ln) for ln in out.getvalue().splitlines()]
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0]["id"], 1)


class Arguments(Base):
    def bad(self, name, words, **args):
        r = self.call(name, **args)
        self.assertTrue(r.get("isError"), r)
        self.assertIn("bad argument", r["content"][0]["text"])
        self.assertIn(words, r["content"][0]["text"])

    def test_ranges_and_forms(self):
        self.bad("start", "theme", theme="pink")
        self.bad("start", "size", size="huge")
        self.bad("start", "size", size="99999x10")
        self.bad("start", "calm", calm="yes")
        self.bad("cat", "command", command="dance")
        self.bad("clip", "seconds", seconds=60)
        self.bad("clip", "fps", fps=120)
        self.bad("screenshot", "area", area="desktop")
        self.bad("settings", "size", size="huge")
        self.bad("settings", "talk", talk="loud")
        self.bad("bubble_button", "button", button="maybe")

    def test_text_that_reaches_a_shell_is_limited(self):
        self.our_kitty()
        self.bad("tab_new", "title", title="x'; rm -rf ~; '")
        self.bad("tab_new", "title", title="$(reboot)")
        self.bad("tab_new", "folder", folder="../../etc")
        self.bad("tab_new", "folder", folder="/etc")
        self.bad("tab_new", "folder", folder="a/../../b")
        self.bad("type_text", "text", text="echo $HOME; reboot")
        r = self.call("keys", keys=["Escape; reboot"])
        self.assertRefused(r, "keys")
        self.run.assert_not_called()

    def test_walk_needs_a_value(self):
        self.our_kitty()
        self.bad("cat", "walk", command="walk")


class Safety(Base):
    def test_no_kitty_refuses_and_runs_nothing(self):
        self.assertRefused(self.call("cat", command="state"), "no test kitty")
        self.assertRefused(self.call("cat_click"), "no test kitty")
        self.run.assert_not_called()

    def test_someone_elses_test_kitty_on_the_socket(self):
        self.our_kitty(NINELIVES_STATE="/w/other-test/state")          # check.sh's, say
        self.assertEqual(self.srv.kitty_status()["kind"], "foreign")
        self.assertRefused(self.call("cat", command="state"), "someone else's")
        self.assertRefused(self.call("click", x=10, y=10), "someone else's")
        self.assertRefused(self.call("start"), "replace")
        self.assertRefused(self.call("stop"), "not stopping")
        self.run.assert_not_called()

    def test_a_kitty_on_the_socket_but_not_on_the_hidden_display(self):
        self.our_kitty(DISPLAY=":1")
        self.assertRefused(self.call("cat", command="state"), "hidden display")
        self.run.assert_not_called()

    def test_a_kitty_with_wayland_is_refused(self):
        self.our_kitty(WAYLAND_DISPLAY="wayland-1")
        self.assertRefused(self.call("cat", command="state"), "hidden display")

    def test_the_socket_held_by_something_else(self):
        self.fp.socket(1111, "@ninelives-test-kitty")
        self.fp.proc(600, ["python3", "squatter.py"], {"DISPLAY": ":97"}, fds=[1111])
        self.assertEqual(self.srv.kitty_status()["kind"], "foreign")
        self.assertRefused(self.call("cat", command="state"))

    def test_a_kitty_naming_the_socket_that_doesnt_hold_it(self):
        self.fp.socket(1111, "@ninelives-test-kitty")
        self.fp.proc(700, ["kitty", "--listen-on", SOCK], {"DISPLAY": ":97"}, fds=[])
        self.assertNotEqual(self.srv.kitty_status()["kind"], "ours")

    def test_ours_goes_through_with_the_socket_and_display_fixed(self):
        self.our_kitty()
        self.assertEqual(self.srv.kitty_status()["kind"], "ours")
        self.run.side_effect = None
        self.run.return_value = mock.Mock(returncode=0, stdout="mode=floor spot=floor x=12.5 path=0\n", stderr="")
        with mock.patch.dict(os.environ, {"KITTY_LISTEN_ON": "unix:@ninelives-kitty-real", "WAYLAND_DISPLAY": "wayland-1"}):
            r = self.call("cat", command="state")
        self.assertFalse(r.get("isError"), r)
        argv = self.run.call_args.args[0]
        env = self.run.call_args.kwargs["env"]
        self.assertEqual(argv[1:4], ["@", "--to", SOCK])
        self.assertIn("kitten", argv)
        self.assertNotIn("KITTY_LISTEN_ON", env)
        self.assertNotIn("WAYLAND_DISPLAY", env)
        self.assertEqual(env["DISPLAY"], ":97")
        self.assertEqual(env["NL_TEST_DISPLAY"], ":97")
        self.assertEqual(env["NL_TEST_DIR"], self.srv.test_dir())

    def test_clicks_go_to_97_only(self):
        self.our_kitty()
        self.run.side_effect = None
        self.run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
        self.srv.xclick(100, 200, "3")
        argv = self.run.call_args.args[0]
        self.assertTrue(argv[1].endswith(os.path.join("scripts", "xclick.py")))
        self.assertEqual(argv[2:], [":97", "100", "200", "3"])
        self.assertEqual(self.run.call_args.kwargs["env"]["DISPLAY"], ":97")
        self.srv.xkey("Escape")
        self.assertEqual(self.run.call_args.args[0][2:], [":97", "Escape"])

    def test_no_xvfb_on_97_refuses_pointer_and_keys(self):
        self.our_kitty()
        os.remove(os.path.join(self.fp.root, "400", "cmdline"))           # Xvfb gone
        self.fp.proc(401, ["Xvfb", ":98"], fds=[2222])                      # another one isn't :97
        self.assertRefused(self.call("click", x=10, y=10), "no Xvfb")
        self.assertRefused(self.call("keys", keys=["Escape"]), "no Xvfb")
        self.run.assert_not_called()

    def test_an_xvfb_on_97_that_doesnt_hold_its_socket(self):
        self.our_kitty()
        self.fp.sockets = [s for s in self.fp.sockets if s[0] != "2222"]
        self.fp._write_unix()
        self.assertRefused(self.call("click", x=10, y=10), "socket")

    def test_the_real_display_is_97(self):
        self.our_kitty()
        with mock.patch.dict(os.environ, {"DISPLAY": ":97.0"}):
            self.assertRefused(self.call("click", x=10, y=10), "desktop's own")
            self.assertRefused(self.call("start"), "desktop's own")
        for d in (":97", ":97.0", "localhost:97", "unix:97.0"):
            self.assertTrue(self.srv._same_display(d), d)
        for d in (":9", ":970", ":1", "", None):
            self.assertFalse(self.srv._same_display(d), d)

    def test_nl_test_display_elsewhere_is_refused(self):
        self.our_kitty()
        with mock.patch.dict(os.environ, {"NL_TEST_DISPLAY": ":0"}):
            self.assertRefused(self.call("cat", command="state"), "NL_TEST_DISPLAY")
            self.assertRefused(self.call("start"), "NL_TEST_DISPLAY")

    def test_running_inside_the_test_kitty_is_refused(self):
        with mock.patch.dict(os.environ, {"KITTY_LISTEN_ON": SOCK}):
            self.assertRefused(self.call("start"), "inside the test kitty")

    def test_points_off_the_hidden_screen(self):
        self.our_kitty()
        self.assertRefused(self.call("click", x=1100, y=10), "outside")
        self.assertRefused(self.call("click", x=-1, y=10), "outside")
        self.assertRefused(self.call("cat_drag", x=10, y=5000), "")
        self.run.assert_not_called()

    def test_no_cat_to_click_is_refused_not_clicked_at_0_0(self):
        self.our_kitty()
        with open(os.path.join(self.srv.state_dir(), "cat.txt"), "w") as f:
            f.write("mode: face\nspot: floor\nframe: -\ntalk: on\neyes: ahead\nbubble: closed\n")
        with mock.patch.object(self.srv, "cat_ctl_state", return_value={"path": 0}):
            self.assertRefused(self.call("cat_click"), "no cat to click")
        self.run.assert_not_called()

    def test_settings_never_in_the_real_config(self):
        conf = os.path.join(self.srv.test_dir(), "home", ".config", "kitty")
        self.assertEqual(self.srv.conf_dir(), conf)
        with mock.patch.dict(os.environ, {"KITTY_CONFIG_DIRECTORY": conf}):    # as if it were the real one
            with self.assertRaises(self.srv.Refused):
                self.srv.conf_dir()
        with mock.patch.object(self.srv.os.path, "expanduser", return_value=conf):
            with self.assertRaises(self.srv.Refused):
                self.srv.conf_dir()

    def test_settings_written_in_the_test_config(self):
        self.our_kitty()
        conf = self.srv.conf_dir()
        os.makedirs(conf)
        mock.patch.object(self.srv, "cat_info", return_value={}).start()
        r = self.call("settings", size="small", gender="he", talk="events", sounds="off", eyes="off", cat="off")
        self.assertFalse(r.get("isError"), r)
        got = json.loads(r["content"][0]["text"])["settings"]
        self.assertEqual(got, {"size": "small", "gender": "he", "talk": "events only", "sounds": "off", "eyes": "off",
                               "cat": "off"})
        self.assertEqual(sorted(os.listdir(conf)), ["cat-eyes-off", "cat-gender", "cat-off", "cat-size",
                                                    "cat-sounds-off", "cat-talk"])
        self.call("settings", size="large", gender="she", talk="on", sounds="on", eyes="on", cat="on")
        self.assertEqual(os.listdir(conf), [])

    def test_window_terminal_must_descend_from_the_test_kitty(self):
        self.our_kitty()
        self.fp.proc(800, ["bash"], ppid=1)                                  # not the kitty's child
        ls = json.dumps([{"tabs": [{"windows": [{"id": 3, "pid": 800}]}]}])
        with mock.patch.object(self.srv, "kitty_at", return_value=ls):
            with self.assertRaises(self.srv.Refused):
                self.srv._window_tty(3, 500)
            self.fp.proc(801, ["bash"], ppid=500)
            os.symlink("/etc/passwd", os.path.join(self.fp.root, "801", "fd", "0"))
            ls = json.dumps([{"tabs": [{"windows": [{"id": 4, "pid": 801}]}]}])
        with mock.patch.object(self.srv, "kitty_at", return_value=ls):
            with self.assertRaises(self.srv.Refused):                         # not a pty
                self.srv._window_tty(4, 500)

    def test_stop_leaves_an_xvfb_it_didnt_start(self):
        self.fp.socket(2222, "/tmp/.X11-unix/X97")
        self.fp.proc(400, ["Xvfb", ":97"], fds=[2222])                  # e.g. check.sh's, between kitties
        self.assertRefused(self.call("stop"), "isn't this server's")
        os.remove(os.path.join(self.fp.root, "400", "cmdline"))
        r = self.call("stop")
        self.assertEqual(r["content"][0]["text"], "nothing was running")
        self.run.assert_not_called()

    def test_last_tab_is_not_closed(self):
        self.our_kitty()
        with mock.patch.object(self.srv, "kitty_at", return_value=json.dumps([{"tabs": [{"windows": [{"id": 1}]}]}])):
            self.assertRefused(self.call("tab_close", tab=1), "last tab")


class Busy(Base):
    def test_check_sh_running_makes_it_busy(self):
        self.our_kitty()
        self.fp.proc(900, ["bash", "scripts/check.sh", "--quick"])
        self.assertEqual(self.srv.busy_users(), [(900, "check.sh")])
        self.assertRefused(self.call("cat", command="state"), "busy")
        self.assertRefused(self.call("start"), "busy")
        self.assertRefused(self.call("stop"), "busy")
        self.run.assert_not_called()

    def test_record_and_capture(self):
        self.fp.proc(901, ["/bin/bash", "./scripts/record.sh", "all"])
        self.fp.proc(902, ["bash", "-e", "/w/NineLives/tools/short/capture.sh"])
        self.assertEqual(sorted(s for _, s in self.srv.busy_users()), ["capture.sh", "record.sh"])

    def test_things_naming_the_scripts_dont_count(self):
        self.fp.proc(910, ["vim", "scripts/check.sh"])
        self.fp.proc(911, ["grep", "-n", "x", "scripts/record.sh"])
        self.fp.proc(912, ["python3", "tools/cat-mcp/server.py"])
        self.fp.proc(913, ["bash", "scripts/check-macos.sh"])
        self.fp.proc(914, ["bash", "-c", "echo scripts/check.sh"])
        self.fp.proc(915, ["pgrep", "-f", "[c]heck.sh"])
        self.assertEqual(self.srv.busy_users(), [])

    def test_the_script_driving_this_server_doesnt_count(self):
        me = os.getpid()
        self.fp.proc(920, ["bash", "scripts/check.sh"])                         # check.sh …
        self.fp.proc(921, ["bash", "scripts/check.sh"], ppid=920)               # … its subshell, our parent
        self.fp.proc(me, ["python3", "tools/cat-mcp/server.py"], ppid=921)
        self.fp.proc(922, ["bash", "scripts/check.sh"], ppid=920)               # another of its subshells
        self.assertEqual(self.srv.busy_users(), [])
        self.fp.proc(930, ["bash", "scripts/record.sh"])                        # but record.sh still counts
        self.assertEqual(self.srv.busy_users(), [(930, "record.sh")])


class Folders(Base):
    def test_made_private(self):
        self.assertEqual(self.srv.out_dir(), self.out)
        self.assertEqual(stat.S_IMODE(os.stat(self.out).st_mode), 0o700)

    def test_a_folder_others_can_open_is_refused(self):
        os.mkdir(self.out)
        os.chmod(self.out, 0o777)
        with self.assertRaises(self.srv.Refused):
            self.srv.out_dir()

    def test_a_link_is_refused(self):
        real = os.path.join(self.tmp.name, "real")
        os.mkdir(real, 0o700)
        os.symlink(real, self.out)
        with self.assertRaises(self.srv.Refused):
            self.srv.out_dir()


CAT_TXT = """mode: floor
spot: visit
frame: point-left
talk: off
eyes: ahead
cat: 225 100 100 100 192
click: 275 160
bubble: open waiting said 1/1 waiting:2@59843.5
bubble said: all
bubble drawn: picture
bubble box: 8 208 268 321
bubble quit: 255 222
bubble do: 65 299
"""
MENU_TXT = """menu: open above
rows: 21 31
cat rows: 32 37
sel: -
|  Say something
|  Talks            ✓on  events  off
click say: 150 430
click talk: 60 450
click talk on: 185 450
click talk events: 230 450
click size small: 120 510
"""
TIP_TXT = """tab: 7
rows: 23 29
7   tab number: Alt+7 jumps here
⚠   needs you: Claude is waiting for your answer
on branch fix-parser
click anywhere to close
"""
SIDEBAR_TXT = """shown: ❯ 1 2 3 +
hidden: none
agents: 2:✳ 3:✳
kitty: 1234
button search: 115 30
button settings: 245 30
button new: 285 30
button rows: 0 2
button close: 285 90
cells: 0 0 10 20 31
tabs: 1:4 2:7 3:10
active: 1
drawn folder: code/webapp
spacing: gaps
"""


class Parsing(Base):
    def test_cat_txt(self):
        c = self.srv.parse_cat(CAT_TXT)
        self.assertEqual(c["spot"], "visit")
        self.assertEqual(c["cat"], {"x": 225, "y": 100, "w": 100, "h": 100, "size": "192"})
        self.assertEqual(c["click"], [275, 160])
        b = c["bubble"]
        self.assertTrue(b["open"])
        self.assertEqual((b["kind"], b["how"], b["item"], b["said"], b["drawn"]), ("waiting", "said", "1/1", "all", "picture"))
        self.assertEqual(b["box"], [8, 208, 268, 321])
        self.assertEqual(b["buttons"], {"quit": [255, 222], "do": [65, 299]})
        closed = self.srv.parse_cat("mode: off\nspot: floor\nbubble: closed\n")
        self.assertEqual(closed["bubble"], {"open": False})
        self.assertNotIn("click", closed)
        self.assertEqual(self.srv.parse_cat("")["bubble"], {"open": False})

    def test_menu_tip_sidebar(self):
        m = self.srv.parse_menu(MENU_TXT)
        self.assertTrue(m["open"])
        self.assertEqual(m["where"], "above")
        self.assertEqual(m["options"]["talk events"], [230, 450])
        self.assertEqual(m["options"]["size small"], [120, 510])
        self.assertEqual(m["lines"][0], " Say something")
        self.assertFalse(self.srv.parse_menu("menu: closed\n")["open"])
        t = self.srv.parse_tip(TIP_TXT)
        self.assertEqual((t["open"], t["tab"], t["rows"]), (True, 7, [23, 29]))
        self.assertIn("on branch fix-parser", t["text"])
        self.assertFalse(self.srv.parse_tip("tab: none\n")["open"])
        s = self.srv.parse_sidebar(SIDEBAR_TXT)
        self.assertEqual(s["cells"], {"left": 0, "top": 0, "cw": 10, "ch": 20, "cols": 31})
        self.assertEqual(s["tabs"], {1: 4, 2: 7, 3: 10})
        self.assertEqual(s["buttons"]["search"], [115, 30])
        self.assertNotIn("rows", s["buttons"])
        self.assertEqual(s["active"], 1)

    def test_cat_ctl_state(self):
        s = self.srv.parse_ctl_state("mode=floor spot=floor x=12.5 y=640.0 path=0 frame=idle size=192 failed=False "
                                     "wid=1 bubble=none said=- eyes=ahead")
        self.assertEqual((s["x"], s["path"], s["size"], s["failed"], s["said"]), (12.5, 0, 192, "False", "-"))

    def test_menu_pick_by_name(self):
        self.our_kitty()
        with open(os.path.join(self.srv.state_dir(), "menu.txt"), "w") as f:
            f.write(MENU_TXT)
        clicked = []
        mock.patch.object(self.srv, "xclick", side_effect=lambda *a: clicked.append(a)).start()
        mock.patch.object(self.srv, "_menu_now_after", return_value={"open": False}).start()
        mock.patch.object(self.srv, "settings_now", return_value={}).start()
        mock.patch.object(self.srv, "cat_info", return_value={}).start()
        r = self.call("cat_menu_pick", option="talk events only")       # the menu's word is "events"
        self.assertFalse(r.get("isError"), r)
        self.assertEqual(clicked, [(230, 450)])
        r = self.call("cat_menu_pick", option="gender he")              # not in this (short) menu
        self.assertRefused(r, "size small")


class Frames(unittest.TestCase):
    """The clip's pixel tracking on made-up frames: Nine's fur box, the grey of the sidebar that
    stays put left out, and the bubble button's top row."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.srv = load({"NL_CAT_MCP_DIR": os.path.join(self.tmp.name, "out")})

    def tearDown(self):
        self.tmp.cleanup()

    def frame(self, w, h, rects):
        f = bytearray(b"\x10\x10\x10" * (w * h))
        for (x0, y0, x1, y1), rgb in rects:
            for y in range(y0, y1):
                f[(y * w + x0) * 3:(y * w + x1) * 3] = bytes(rgb) * (x1 - x0)
        return bytes(f)

    def test_fur_box_follows_the_cat_not_the_grey_ui(self):
        w, h, fur, chip = 80, 100, (168, 176, 191), (0, 90, 100)
        frames = []
        for i in range(10):
            y = 80 - i * 5
            frames.append(self.frame(w, h, [((2, 5, 40, 25), fur),           # grey that stays put (more than the cat)
                                            ((50, y, 70, y + 15), fur),      # the cat, climbing
                                            ((6, 40, 58, 46), chip)]))       # the bubble's button
        end = {"bubble": {"open": True, "box": [5, 30, 60, 50], "buttons": {"do": [50, 43]}}}
        rgb = self.srv.chip_colour(frames[-1], w, h, end)
        self.assertEqual(rgb, chip)
        per = self.srv.analyse_frames(frames, w, h, end, rgb, [[50, 80, 70, 95], [50, 35, 70, 50]])
        self.assertEqual([p["cat_box"][1] for p in per], [80 - i * 5 for i in range(10)])
        self.assertTrue(all(p["cat_box"][0] == 50 and p["cat_box"][2] == 69 for p in per))
        self.assertEqual({p["button_top"] for p in per}, {40})

    def test_a_bobbing_button_is_seen(self):
        w, h, chip = 80, 100, (0, 90, 100)
        frames = [self.frame(w, h, [((6, 40 + d, 58, 46 + d), chip)]) for d in (0, 0, 3, 0, 5, 5)]
        end = {"bubble": {"open": True, "box": [5, 30, 60, 60], "buttons": {"do": [50, 48]}}}
        per = self.srv.analyse_frames(frames, w, h, end, chip, [])
        self.assertEqual([p["button_top"] for p in per], [40, 40, 43, 40, 45, 45])
        b = self.srv.button_summary(per, end)
        self.assertEqual((b["spread_px"], b["moves"]), (5, 3))
        still = self.srv.button_summary(per[:2], {"bubble": {"buttons": {"do": [50, 43]}}})
        self.assertEqual(still["spread_px"], 0)

    def test_a_button_found_elsewhere_is_not_tracked(self):
        per = [{"button_top": 5}, {"button_top": 5}]
        b = self.srv.button_summary(per, {"bubble": {"buttons": {"do": [50, 300]}}})   # far from the button
        self.assertIsInstance(b, str)
        self.assertIn("not tracked", b)
        self.assertIn("not tracked", self.srv.button_summary(per, {"bubble": {"open": False}}))

    def test_no_cat(self):
        w, h = 20, 20
        per = self.srv.analyse_frames([self.frame(w, h, [])] * 3, w, h, {}, None, [])
        self.assertEqual([p["cat_box"] for p in per], [None] * 3)


if __name__ == "__main__":
    unittest.main()
