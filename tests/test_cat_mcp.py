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
import sys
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
        self.runtime = os.path.join(self.tmp.name, "run")          # (the lease lives here, not in the real one)
        os.mkdir(self.runtime, 0o700)
        clean = {k: "" for k in ("NL_TEST_DISPLAY", "KITTY_LISTEN_ON", "KITTY_CONFIG_DIRECTORY")}
        self.env = mock.patch.dict(os.environ, {"NL_CAT_MCP_DIR": self.out, "DISPLAY": ":1",
                                                "XDG_RUNTIME_DIR": self.runtime, **clean})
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
        self.srv.drop_lease()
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

    def test_protocol_version_from_the_supported_set(self):
        def init(params):
            return self.srv.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": params})
        self.assertEqual(init({"protocolVersion": "2024-11-05"})["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual(init({"protocolVersion": "1999-01-01"})["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(init({})["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(init(None)["result"]["protocolVersion"], "2025-06-18")

    def test_params_must_be_an_object(self):
        for method in ("initialize", "tools/list", "tools/call"):
            r = self.srv.handle({"jsonrpc": "2.0", "id": 5, "method": method, "params": [1]})
            self.assertEqual(r["error"]["code"], -32602, method)
        r = self.srv.handle({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "status", "arguments": [1]}})
        self.assertEqual(r["error"]["code"], -32602)
        r = self.srv.handle({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": 3}})
        self.assertEqual(r["error"]["code"], -32602)

    def test_an_internal_error_is_answered_and_the_loop_goes_on(self):
        import io
        lines = [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}),
                 json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"})]
        out = io.StringIO()
        real = self.srv.handle
        with mock.patch.object(self.srv, "handle", side_effect=[RuntimeError("boom"), real(json.loads(lines[1]))]), \
                mock.patch.object(self.srv.sys, "stdin", io.StringIO("\n".join(lines) + "\n")), \
                mock.patch.object(self.srv.sys, "stdout", out):
            self.srv.main()
        replies = [json.loads(ln) for ln in out.getvalue().splitlines()]
        self.assertEqual(replies[0]["error"]["code"], -32603)
        self.assertEqual(replies[1]["result"], {})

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

    def test_an_explicit_null_is_refused_and_omitting_keeps_the_default(self):
        self.bad("start", "not null", size=None)
        self.bad("start", "not null", theme=None)
        self.bad("tab_focus", "not null", tab=None)
        self.bad("clip", "not null", fps=None)
        self.assertEqual(self.srv._arg({}, "size", str, "1100x760"), "1100x760")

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
                self.srv.open_window_tty(3, 500)
            self.fp.proc(801, ["bash"], ppid=500)
            os.symlink("/etc/passwd", os.path.join(self.fp.root, "801", "fd", "0"))
            ls = json.dumps([{"tabs": [{"windows": [{"id": 4, "pid": 801}]}]}])
        with mock.patch.object(self.srv, "kitty_at", return_value=ls):
            with self.assertRaises(self.srv.Refused):                         # not a pty
                self.srv.open_window_tty(4, 500)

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

    def test_a_separate_check_sh_counts_while_another_drives_the_server(self):
        me = os.getpid()
        self.fp.proc(920, ["bash", "scripts/check.sh"])
        self.fp.proc(me, ["python3", "tools/cat-mcp/server.py"], ppid=920)
        self.fp.proc(921, ["bash", "scripts/check.sh"], ppid=920)               # the driver's subshell: no
        self.fp.proc(940, ["bash", "scripts/check.sh"])                         # another check.sh: busy
        self.fp.proc(941, ["bash", "scripts/check.sh"], ppid=940)
        self.assertEqual(sorted(self.srv.busy_users()), [(940, "check.sh"), (941, "check.sh")])


class Folders(Base):
    def test_made_private(self):
        self.assertEqual(self.srv.out_dir(), self.out)
        self.assertEqual(stat.S_IMODE(os.stat(self.out).st_mode), 0o700)

    def test_a_folder_others_can_open_is_refused(self):
        os.mkdir(self.out)
        os.chmod(self.out, 0o777)
        with self.assertRaises(self.srv.Refused):
            self.srv.out_dir()

    def test_inside_the_checkout_is_refused(self):
        repo = os.path.realpath(os.path.join(HERE, ".."))
        for inside in (os.path.join(repo, "cat-mcp-out"), repo):
            srv = load({"NL_CAT_MCP_DIR": inside})
            with self.assertRaises(srv.Refused):
                srv.out_dir()
            self.assertFalse(os.path.exists(os.path.join(repo, "cat-mcp-out")))

    def test_a_link_is_refused(self):
        real = os.path.join(self.tmp.name, "real")
        os.mkdir(real, 0o700)
        os.symlink(real, self.out)
        with self.assertRaises(self.srv.Refused):
            self.srv.out_dir()


class Lease(Base):
    """Two server sessions share the default folders: only the one holding the lease drives the
    test kitty, restarts it or stops it, and only its exit cleanup may stop it."""

    def test_one_session_at_a_time(self):
        self.our_kitty()
        other = load({})
        other.PROC = self.fp.root
        try:
            other.take_lease()
            self.assertRefused(self.call("cat", command="state"), "another ninelives-cat session")
            self.assertRefused(self.call("start"), "another ninelives-cat session")
            self.assertRefused(self.call("stop"), "another ninelives-cat session")
            self.srv._started["by_us"] = True
            self.srv._stop_ours()                       # holds no lease: stops nothing
            self.run.assert_not_called()
        finally:
            other.drop_lease()
        self.srv.take_lease()                           # free again
        self.assertIsNotNone(self.srv._lease["fd"])
        self.assertEqual(stat.S_IMODE(os.stat(self.srv.lease_path()).st_mode), 0o600)
        self.assertTrue(self.srv.lease_path().startswith(self.runtime))

    def test_stop_gives_it_back(self):
        self.srv.take_lease()
        self.assertEqual(self.call("stop")["content"][0]["text"], "nothing was running")
        self.assertIsNone(self.srv._lease["fd"])


class Startup(Base):
    """start: what's on the socket and :97 beforehand, and a start that fails part way."""

    def leftover(self, folder, kitty_pid=600, xvfb_pid=601, xvfb_recorded=True):
        """A test-kitty.sh instance in `folder` (its kitty on the socket, its Xvfb on :97)."""
        os.makedirs(os.path.join(folder, "state"), exist_ok=True)
        open(os.path.join(folder, "screen"), "w").close()
        if xvfb_recorded:
            with open(os.path.join(folder, "xvfb.pid"), "w") as f:
                f.write(f"{xvfb_pid}\n")
        self.fp.socket(1111, "@ninelives-test-kitty")
        self.fp.proc(kitty_pid, ["kitty", "--listen-on", SOCK], {
            "DISPLAY": ":97", "NINELIVES_STATE": os.path.join(folder, "state"),
            "KITTY_CONFIG_DIRECTORY": os.path.join(folder, "home", ".config", "kitty")}, fds=[1111])
        self.fp.socket(2222, "/tmp/.X11-unix/X97")
        self.fp.proc(xvfb_pid, ["Xvfb", ":97", "-screen", "0", "1100x760x24"], fds=[2222])

    def test_replace_never_stops_an_unrelated_xvfb(self):
        self.fp.socket(2222, "/tmp/.X11-unix/X97")
        self.fp.proc(400, ["Xvfb", ":97"], fds=[2222])                          # nobody's test instance
        for replace in (False, True):
            self.assertRefused(self.call("start", replace=replace), "pid 400")
        self.run.assert_not_called()

    def test_replace_only_a_verified_test_kitty(self):
        self.fp.socket(1111, "@ninelives-test-kitty")
        self.fp.proc(700, ["kitty", "--listen-on", SOCK], {"DISPLAY": ":97", "NINELIVES_STATE": "/w/x"}, fds=[1111])
        self.assertRefused(self.call("start", replace=True), "isn't a test-kitty.sh instance")
        self.run.assert_not_called()

    def test_a_leftover_test_instance_may_be_replaced(self):
        self.leftover(os.path.join(self.tmp.name, "old-test"))
        self.assertRefused(self.call("start"), "replace")                       # not without being told
        self.srv.preflight(True)                                                 # its kitty and its Xvfb: fine
        os.remove(os.path.join(self.tmp.name, "old-test", "xvfb.pid"))           # an Xvfb it didn't record: no
        with self.assertRaises(self.srv.Refused):
            self.srv.preflight(True)

    def test_this_servers_own_leftover_needs_no_replace(self):
        self.leftover(self.srv.test_dir(), xvfb_pid=602)
        self.assertEqual(self.srv.kitty_status()["kind"], "ours")
        self.srv.preflight(False)

    def test_a_display_served_by_something_else(self):
        self.fp.socket(2222, "/tmp/.X11-unix/X97")
        self.fp.proc(410, ["Xorg", ":97"], fds=[2222])                          # an X server, not Xvfb
        self.assertRefused(self.call("start", replace=True), "Xorg")
        self.fp.proc(410, ["Xorg", ":97"], fds=[])
        os.remove(os.path.join(self.fp.root, "410", "fd", "10"))
        self.assertRefused(self.call("start", replace=True), "isn't this user's")   # (another user's)
        self.run.assert_not_called()

    def started(self, rc, kitty_cmd=("kitty", "--listen-on", SOCK)):
        """A test-kitty.sh start that records a kitty and an Xvfb, then returns rc."""
        t = self.srv.test_dir()

        def fake(*args, **kw):
            os.makedirs(t, exist_ok=True)
            for name, pid in (("kitty.pid", 650), ("xvfb.pid", 651)):
                with open(os.path.join(t, name), "w") as f:
                    f.write(f"{pid}\n")
            self.fp.proc(650, list(kitty_cmd), {"DISPLAY": ":97"})
            self.fp.proc(651, ["Xvfb", ":97"])
            return mock.Mock(returncode=rc, stdout="", stderr="kitty did not start")
        mock.patch.object(self.srv, "test_kitty_sh", side_effect=fake).start()
        return mock.patch.object(self.srv.os, "kill").start()

    def test_a_failed_start_stops_what_it_started(self):
        kill = self.started(1)
        r = self.call("start")
        self.assertTrue(r["isError"])
        self.assertIn("start failed", r["content"][0]["text"])
        self.assertEqual(sorted(c.args for c in kill.call_args_list), [(650, 15), (651, 15)])
        self.assertFalse(self.srv._started["by_us"])

    def test_a_start_failing_after_the_helper_stops_it_too(self):
        kill = self.started(0)                       # the helper says fine, but no kitty holds the socket
        r = self.call("start")
        self.assertTrue(r["isError"])
        self.assertEqual(sorted(c.args for c in kill.call_args_list), [(650, 15), (651, 15)])

    def test_rollback_leaves_a_pid_that_is_something_else_now(self):
        kill = self.started(1, kitty_cmd=("vim", "notes.txt"))
        self.call("start")
        self.assertEqual([c.args for c in kill.call_args_list], [(651, 15)])

    def test_failed_smoke_cleanup_fails_the_smoke_test(self):
        mock.patch.object(self.srv, "t_start", side_effect=RuntimeError("no display")).start()
        mock.patch.object(self.srv, "t_stop", side_effect=self.srv.Refused("someone else's")).start()
        text = self.call("smoke_test")["content"][0]["text"]
        self.assertIn("FAIL  the test kitty was stopped afterwards", text)
        self.assertIn("FAILED", text.splitlines()[0])
        self.srv.t_stop.reset_mock()
        text = self.call("smoke_test", keep_running=True)["content"][0]["text"]
        self.assertNotIn("stopped afterwards", text)
        self.srv.t_stop.assert_not_called()


class Actions(Base):
    def test_tab_focus_and_close_by_the_listed_tabs_id(self):
        self.our_kitty()
        ls = json.dumps([{"tabs": [{"id": 7, "windows": [{"id": 1}]}, {"id": 9, "windows": [{"id": 2}]}]}])
        sent = []
        mock.patch.object(self.srv, "kitty_at", side_effect=lambda *a, **k: sent.append(a) or ls).start()
        self.call("tab_focus", tab=2)
        self.call("tab_close", tab=1)
        acts = [a for a in sent if a[0] in ("focus-tab", "close-tab")]
        self.assertEqual(acts, [("focus-tab", "--match", "id:9"), ("close-tab", "--match", "id:7")])

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux ptys (/dev/pts): the server drives an Xvfb test kitty")
    def test_done_is_written_through_one_descriptor_and_fails_if_the_window_goes(self):
        self.our_kitty()
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        self.fp.proc(801, ["cat"], ppid=500)
        os.symlink(os.ttyname(slave), os.path.join(self.fp.root, "801", "fd", "0"))
        def read(want):            # (a pty may hand over the two writes in two reads)
            import select
            got = b""
            while len(got) < len(want) and select.select([master], [], [], 2)[0]:
                got += os.read(master, 200)
            return got
        pid = mock.patch.object(self.srv, "_window_pid", side_effect=[801, 801]).start()
        self.srv.write_state(4, "done")
        both = b"\x1b]7501;id=a:state=working\x07\x1b]7501;id=a:state=done\x07"
        self.assertEqual(read(both), both)
        pid.side_effect = [801, None]                    # the window closes during the pause
        with self.assertRaises(RuntimeError):
            self.srv.write_state(4, "done")
        self.assertEqual(read(b"\x1b]7501;id=a:state=working\x07" + b"x"), b"\x1b]7501;id=a:state=working\x07")
        pid.side_effect = [None]
        with self.assertRaises(self.srv.BadArg):
            self.srv.write_state(4, "error")

    def test_log_mark_goes_to_what_was_read(self):
        self.our_kitty()
        log = os.path.join(self.srv.test_dir(), "kitty.log")
        with open(log, "w") as f:
            f.write("ok\nTraceback: one\n")
        self.srv._log["mark"] = 0
        with mock.patch.object(self.srv.os.path, "getsize", return_value=10 ** 6):   # (a later size must not count)
            text = self.call("log", mark=True)["content"][0]["text"]
        self.assertIn("1 error line", text)
        self.assertEqual(self.srv._log["mark"], len("ok\nTraceback: one\n"))
        with open(log, "a") as f:
            f.write("Error: two\n")
        self.assertIn("Error: two", self.call("log")["content"][0]["text"])

    def test_clip_delay_inside_the_clip_and_its_budget(self):
        self.our_kitty()
        r = self.call("clip", seconds=1, delay=2, during="say")
        self.assertIn("bad argument: delay", r["content"][0]["text"])
        with open(os.path.join(self.srv.test_dir(), "screen"), "w") as f:
            f.write("2400x1600\n")
        r = self.call("clip", seconds=10, fps=30, area="window")
        self.assertIn("too much to film", r["content"][0]["text"])
        self.run.assert_not_called()
        self.popen.assert_not_called()

    def test_clip_action_not_run_once_recording_ended(self):
        self.our_kitty()
        self.popen.side_effect = None
        self.popen.return_value = mock.Mock(returncode=0, poll=mock.Mock(return_value=0))
        ctl = mock.patch.object(self.srv, "cat_ctl").start()
        r = self.call("clip", seconds=2, delay=1, during="say")
        self.assertTrue(r["isError"])
        self.assertIn("recording ended before the action", r["content"][0]["text"])
        ctl.assert_not_called()

    def test_clip_end_to_end_on_made_up_frames(self):
        """The whole clip path (recorder, cat.txt sampler, the two streamed passes, the summary)."""
        self.our_kitty()
        with open(os.path.join(self.srv.state_dir(), "sidebar.txt"), "w") as f:
            f.write("cells: 0 0 10 20 8\n")                                 # an 80 px wide sidebar
        with open(os.path.join(self.srv.state_dir(), "cat.txt"), "w") as f:
            f.write("mode: floor\nspot: floor\ncat: 50 30 20 20 96\nbubble: closed\n")
        with open(os.path.join(self.srv.test_dir(), "screen"), "w") as f:
            f.write("80x100\n")
        fur = (168, 176, 191)

        def frame(y):
            b = bytearray(b"\x10\x10\x10" * 8000)
            for row in range(y, y + 15):
                b[(row * 80 + 50) * 3:(row * 80 + 70) * 3] = bytes(fur) * 20
            return bytes(b)
        frames = [frame(80 - i * 5) for i in range(10)]
        self.popen.side_effect = None
        self.popen.return_value = mock.Mock(returncode=0, poll=mock.Mock(return_value=None), wait=mock.Mock(return_value=0))
        self.run.side_effect = None
        self.run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
        mock.patch.object(self.srv, "decode_frames", side_effect=lambda v, size: iter(frames)).start()
        r = self.call("clip", seconds=1, fps=10)
        self.assertFalse(r.get("isError"), r)
        summary = json.loads(r["content"][0]["text"])
        self.assertEqual(summary["frames"], 10)
        self.assertEqual(summary["cat_first_box"][1], 80)
        self.assertEqual(summary["cat_last_box"][1], 35)
        self.assertIn("not tracked", summary["bubble_button"])
        self.assertEqual(json.loads(r["content"][2]["text"])["cat_txt"][0]["spot"], "floor")
        for c in self.run.call_args_list:                                     # (the contact sheet)
            self.assertIs(c.kwargs["stdin"], self.srv.subprocess.DEVNULL)

    def test_frames_are_streamed_from_an_ffmpeg_without_stdin(self):
        import io
        self.popen.side_effect = None
        self.popen.return_value = mock.Mock(stdout=io.BytesIO(b"x" * 25), poll=mock.Mock(return_value=0))
        frames = list(self.srv.decode_frames("/w/clip.mkv", 10))
        self.assertEqual(frames, [b"x" * 10, b"x" * 10])
        self.assertIs(self.popen.call_args.kwargs["stdin"], self.srv.subprocess.DEVNULL)

    def test_every_subprocess_call_keeps_off_the_mcp_stdin(self):
        import ast
        with open(os.path.join(HERE, "..", "tools", "cat-mcp", "server.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                 and n.func.attr in ("run", "Popen") and getattr(n.func.value, "id", "") == "subprocess"]
        self.assertGreaterEqual(len(calls), 9)
        for c in calls:
            kw = {k.arg: k.value for k in c.keywords}
            self.assertIn("stdin", kw, f"line {c.lineno}")
            self.assertEqual(getattr(kw["stdin"], "attr", ""), "DEVNULL", f"line {c.lineno}")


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
        t = self.srv.parse_tip("tab: 7\nrows: 2 9\npick work/api: its folder\npick red: 3 8\npick none: 1 8\n")
        self.assertEqual((t["picks"], t["text"]), ({"red": [3, 8], "none": [1, 8]}, ["pick work/api: its folder"]))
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
