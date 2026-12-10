#!/usr/bin/env python3
"""Unit tests for config/tab-finder.py (search tabs, jump to the tab waiting for you). Fake
`kitty @ ls` data, no kitty needed:  python3 tests/test_tab_finder.py"""
import importlib.util
import json
import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("tab_finder", os.path.join(HERE, "..", "config", "tab-finder.py"))
assert spec is not None and spec.loader is not None
tf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tf)


def win(title="t", cwd="/w/proj", state=None, procs=(("bash",),), active=True, me=False):
    return {"title": title, "cwd": cwd, "is_active": active, "is_self": me,
            "program_status": [{"state": state}] if state else [],
            "foreground_processes": [{"cmdline": list(p)} for p in procs]}


def tab(*windows, active=False, tid=[0]):
    tid[0] += 1
    return {"id": tid[0], "title": windows[0]["title"], "is_active": active, "windows": list(windows)}


def ls(*tabs):
    return [{"is_focused": True, "tabs": list(tabs)}]


class Rows(unittest.TestCase):
    def test_states_like_the_sidebar(self):
        r = tf.rows(ls(tab(win("✳ Ask", state="blocked")), tab(win("✳ Oops", state="error")),
                       tab(win("⠋ omp: x")), tab(win("make", procs=[("bash",), ("make",)])),
                       tab(win("✳ Done", state="done")), tab(win("~/w/proj"))))
        self.assertEqual([x["state"] for x in r], ["blocked", "error", "working", "working", "done", ""])
        self.assertEqual([x["name"] for x in r], ["Ask", "Oops", "omp: x", "make", "Done", "proj"])

    def test_a_bare_shell_title_is_the_folder_unless_you_named_it_that(self):
        # a plain tab kitty-relaunch reopened: no title set, kitty calls the window "bash"
        renamed = tab(win("bash", cwd="/w/mine"))
        renamed["title_overridden"] = True
        r = tf.rows(ls(tab(win("bash", cwd="/w/proj")), tab(win("-zsh", cwd="/w/api")), renamed,
                       tab(win("bash-tools", cwd="/w/x"))))
        self.assertEqual([x["name"] for x in r], ["proj", "api", "bash", "bash-tools"])

    def test_finds_an_already_open_search_box(self):
        box = win("x", me=False)
        box["id"], box["cmdline"] = 77, ["sh", "-c", 'exec python3 "/c/kitty/tab-finder.py" search']
        me = win("x", me=True)
        me["id"], me["cmdline"] = 78, box["cmdline"]
        shell = win("bash")
        shell["id"] = 5
        self.assertEqual(tf.other_search_boxes(ls(tab(shell, box, me, active=True))), [77])
        self.assertEqual(tf.other_search_boxes(ls(tab(shell, me, active=True))), [])
        running = win("x", procs=[("python3", "/c/kitty/tab-finder.py", "search")])   # its process
        running["id"] = 79
        self.assertEqual(tf.other_search_boxes(ls(tab(running, me, active=True))), [79])

    def test_windows_that_only_mention_the_search_box_are_left_alone(self):
        me = win("x", me=True)
        me["id"] = 1
        others = []
        for i, argv in enumerate([("claude", "fix the search in tab-finder.py"),
                                  ("nvim", "/home/me/research/tab-finder.py"),
                                  ("grep", "-n", "search", "config/tab-finder.py"),
                                  ("python3", "tab-finder.py", "waiting"),
                                  ("bash", "-c", "grep search tab-finder.py | less")], 2):
            w = win("x", procs=[("bash",), argv])
            w["id"] = i
            others.append(w)
        self.assertEqual(tf.other_search_boxes(ls(tab(*others, me, active=True))), [])

    def test_a_box_left_open_in_another_tab_is_not_here(self):
        box = win("x", procs=[("python3", "/c/kitty/tab-finder.py", "search")])
        box["id"] = 7
        me = win("x", me=True)
        me["id"] = 8
        data = ls(tab(box), tab(me, active=True))
        self.assertEqual(tf.other_search_boxes(data), [7])               # closed (it's stale)
        self.assertEqual(tf.other_search_boxes(data, here_only=True), [])  # but this box still opens

    def test_the_search_box_itself_is_left_out(self):
        r = tf.rows(ls(tab(win("✳ Real work", active=False), win("search tabs", me=True), active=True)))
        self.assertEqual(r[0]["name"], "Real work")
        self.assertTrue(r[0]["active"])


class ClosedBoxes(unittest.TestCase):
    def test_a_tab_is_described_by_the_window_under_its_closed_old_box(self):
        # `kitty @ ls` was read before the old box was closed: kitty's tab title, the active window
        # and the folder were the old box's (an overlay starts in kitty's own folder)
        term = win("✳ Fix the login bug", cwd="/w/webapp", state="blocked", active=False,
                   procs=[("bash",), ("claude",)])
        term["id"] = 5
        old = win("✳ Fix the login bug", cwd="/", procs=[("python3", "/c/kitty/tab-finder.py", "search")])
        old["id"] = 77
        mine = win("search", cwd="/", me=True, active=False)
        mine["id"] = 78
        t1 = tab(term, old, active=True)
        t1["title"] = "python3"
        term2 = win("~/w/api", cwd="/w/api", active=False)
        term2["id"] = 6
        old2 = win("✳ x", cwd="/", procs=[("python3", "/c/kitty/tab-finder.py", "search")])
        old2["id"] = 79
        t2 = tab(term2, old2)
        t2["title"] = "search tabs"
        data = ls(t1, t2)
        data[0]["tabs"][0]["windows"].append(mine)
        closed = tf.other_search_boxes(data)
        self.assertEqual(sorted(closed), [77, 79])
        tf.drop_windows(data, closed)
        r = tf.rows(data)
        self.assertEqual((r[0]["name"], r[0]["folder"], r[0]["state"], r[0]["agent"]),
                         ("Fix the login bug", "w/webapp", "blocked", "✳"))
        self.assertEqual((r[1]["name"], r[1]["folder"]), ("api", "w/api"))
        self.assertEqual(tf.other_search_boxes(data), [])


class StartQuery(unittest.TestCase):
    """The sidebar's search field opens the box with what you typed (NINELIVES_FINDER_QUERY)."""
    def test_decodes_what_the_field_typed(self):
        self.assertEqual(tf.start_query({"NINELIVES_FINDER_QUERY": "a%20b%24HOME"}), "a b$HOME")
        self.assertEqual(tf.start_query({"NINELIVES_FINDER_QUERY": ""}), "")      # Enter on an empty field
        self.assertIsNone(tf.start_query({}))                                     # the key, not the field

    def test_only_printable_and_short(self):
        self.assertEqual(tf.start_query({"NINELIVES_FINDER_QUERY": "ok%1B%5B2J%0A"}), "ok[2J")
        self.assertEqual(len(tf.start_query({"NINELIVES_FINDER_QUERY": "x" * 500})), 80)

    def test_the_command_line_still_reads_as_a_search_box(self):
        # the query rides in the environment, so the box's command line is the one it always was
        tb = open(os.path.join(HERE, "..", "config", "tab_bar.py"), encoding="utf-8").read()
        action = re.search(r'"search": f"(launch [^"]+)"', tb).group(1)
        cmd = re.search(r"sh -c '(.*)'", action).group(1).replace("{_FINDER}", '"/c/kitty/tab-finder.py"')
        self.assertTrue(tf._is_search_box(["sh", "-c", cmd]))
        self.assertIn("NINELIVES_FINDER_QUERY", tb)
        self.assertEqual(tf.QUERY_ENV, "NINELIVES_FINDER_QUERY")


class Waiting(unittest.TestCase):
    def tabs(self, states, active):
        return [{"n": i + 1, "id": i + 1, "name": "", "folder": "", "state": s, "active": i == active}
                for i, s in enumerate(states)]

    def test_next_waiting_after_the_active_tab_wrapping(self):
        t = self.tabs(["blocked", "", "", "blocked", ""], active=1)
        self.assertEqual(tf.next_waiting(t)["n"], 4)
        t = self.tabs(["blocked", "", "", "blocked", ""], active=3)
        self.assertEqual(tf.next_waiting(t)["n"], 1)

    def test_errors_when_nothing_is_waiting_and_none_otherwise(self):
        self.assertEqual(tf.next_waiting(self.tabs(["", "error", "done"], active=0))["n"], 2)
        self.assertIsNone(tf.next_waiting(self.tabs(["", "done", "working"], active=0)))


class Search(unittest.TestCase):
    T = [{"n": 1, "name": "Fix the login bug", "folder": "code/webapp"},
         {"n": 2, "name": "notes", "folder": "code/login-service"},
         {"n": 12, "name": "Deploy", "folder": "code/api"}]

    def test_every_word_must_match_and_names_come_first(self):
        self.assertEqual([t["n"] for t in tf.matches(self.T, "login")], [1, 2])
        self.assertEqual([t["n"] for t in tf.matches(self.T, "LOGIN webapp")], [1])
        self.assertEqual([t["n"] for t in tf.matches(self.T, "12")], [12])
        self.assertEqual(len(tf.matches(self.T, "")), 3)

    def test_modes_show_only_their_states(self):
        T = [dict(t, state=s) for t, s in zip(self.T, ("blocked", "working", "done"))]
        self.assertEqual([t["n"] for t in tf.matches(T, "", 1)], [1])          # Waiting
        self.assertEqual([t["n"] for t in tf.matches(T, "", 2)], [2])          # Working
        self.assertEqual([t["n"] for t in tf.matches(T, "login", 3)], [])      # Done + no match
        bar = re.sub("\x1b\\[[0-9;]*m", "", tf.mode_bar(T, 1, 80))
        self.assertIn("All 3", bar)
        self.assertIn("Waiting 1", bar)
        self.assertNotIn("\x1b[7m", tf.mode_bar(T, 1, 80))                  # no heavy reversed bar

    def test_letters_in_order_when_no_word_matches(self):
        self.assertEqual([t["n"] for t in tf.matches(self.T, "ftlb")], [1])        # Fix the login bug
        self.assertEqual([t["n"] for t in tf.matches(self.T, "login")], [1, 2])    # words still win

    def test_branch_is_searchable(self):
        T = [dict(t, branch=b) for t, b in zip(self.T, ("", "fix-parser", ""))]
        self.assertEqual([t["n"] for t in tf.matches(T, "parser")], [2])

    def test_agent_marks(self):
        self.assertEqual(tf.agent_mark(win(procs=[("claude", "--resume", "x")])), "✳")
        self.assertEqual(tf.agent_mark(win(procs=[("node", "--require", "h.js",
                                                   "/usr/lib/node_modules/@anthropic-ai/claude-code/cli.js")])), "✳")
        self.assertEqual(tf.agent_mark(win(procs=[("omp",)])), "π")
        self.assertEqual(tf.agent_mark(win(procs=[("bash",)])), "")
        # a tab kitty-relaunch reopened: kitty lists every process in the foreground group (kitten
        # run-shell, bash -lc, the agent), so the agent is found without looking below the leader
        self.assertEqual(tf.agent_mark(win(procs=[("/opt/kitty/bin/kitten", "run-shell", "--shell=/bin/bash", "bash",
                                                   "-lc", "claude --resume x"),
                                                  ("bash", "-lc", "claude --resume x; echo"),
                                                  ("claude", "--resume", "x")])), "✳")

    def test_narrow_pane_never_wraps(self):
        T = [dict(t, state="", active=False, agent="✳", branch="a-very-long-feature-branch-name")
             for t in self.T]
        for query in ("a long query that keeps going on", ""):
            for cols in range(23, 101):
                lines = tf.draw(T, query, 0, cols, 15).split("\r\n")
                if not query:
                    self.assertTrue(any("⌥" in l for l in lines) or cols < 40, cols)   # rows were drawn
                for line in lines:
                    self.assertLessEqual(tf.cells(re.sub("\x1b\\[[0-9;]*m", "", line)), cols, (cols, line))

    def test_keys_split_a_burst(self):
        self.assertEqual(list(tf.keys("\x1b[B\x1b[Bab\x1b[Z\x1b")), ["\x1b[B", "\x1b[B", "a", "b", "\x1b[Z", "\x1b"])

    def test_joiners_and_variation_selectors_take_no_cell(self):
        self.assertEqual(tf.cells("a\u200db"), 2)                  # a zero-width joiner
        self.assertEqual(tf.cells("e\u0301"), 1)                    # a combining accent
        self.assertEqual(tf.cells("\U0001F600\ufe0f"), 2)           # 😀 is wide already

    def test_vs16_makes_a_narrow_character_an_emoji_two_cells_wide(self):
        # as kitty 0.51 draws them (its wcswidth: "▶️" 2, "❤️" 2, "1️⃣" 2, "▶️"*6 12)
        self.assertEqual(tf.cells("\u2764\ufe0f"), 2)               # ❤ plus VS16
        self.assertEqual(tf.cells("\u25b6\ufe0f" * 6), 12)
        self.assertEqual(tf.cells("1\ufe0f\u20e3"), 2)              # a keycap
        self.assertEqual(tf._cut("\u25b6\ufe0f" * 6, 6), "\u25b6\ufe0f" * 2 + "…")
        self.assertEqual(tf._cut("\u25b6\ufe0f" * 6, 6, from_start=True), "…" + "\u25b6\ufe0f" * 2)
        self.assertEqual(tf._cut("e\u0301" * 9, 4), "e\u0301" * 3 + "…")   # (a mark stays with its letter)
        tabs = [{"n": 1, "name": "\u25b6\ufe0f" * 40, "folder": "\u2764\ufe0f" * 30, "state": "", "active": True}]
        import re
        for cols in (30, 45, 60):
            for line in tf.draw(tabs, "", 0, cols, 20).split("\r\n"):
                self.assertLessEqual(tf.cells(re.sub("\x1b\\[[0-9;]*m", "", line)), cols, (cols, line))

    def test_a_long_text_is_cut_quickly_and_to_width(self):
        import time
        start = time.monotonic()
        out = tf._cut("x" * 50000, 30)
        self.assertLess(time.monotonic() - start, 1)
        self.assertEqual(out, "x" * 29 + "…")
        self.assertEqual(tf._cut("abcdef", 4, from_start=True), "…def")
        self.assertEqual(tf._cut("日本語テキスト", 6), "日本…")       # wide characters: 2 cells each

    def test_a_blank_title_without_command_title_does_not_crash(self):
        saved = tf._ct
        tf._ct = None
        try:
            w = {"title": "   ", "last_reported_cmdline": ""}
            self.assertEqual(tf.shown_title("   ", [w], w), "   ")
        finally:
            tf._ct = saved

    def test_rows_fit_the_width(self):
        tabs = [{"n": 1, "name": "日本語 " * 20, "folder": "a-very-long-client-name/inner", "state": "done",
                 "active": True}]
        lines = tf.draw(tabs, "", 0, 60, 20).split("\r\n")[5:]
        import re
        self.assertTrue(all(tf.cells(re.sub("\x1b\\[[0-9;]*m", "", l)) <= 60 for l in lines), lines)


class Resize(unittest.TestCase):
    """The search box redraws when its pane is resized, with no key pressed, and gives the old
    SIGWINCH handler back when it closes."""
    def test_a_resize_redraws_without_a_key_and_exit_restores_the_handler(self):
        import io
        import pty
        import signal
        from unittest import mock
        size = [os.terminal_size((60, 20))]
        drawn, seen = [], []
        real_draw = tf.draw

        def draw(tabs, query, sel, cols, lines, mode=0):
            drawn.append((cols, lines))
            return real_draw(tabs, query, sel, cols, lines, mode)

        def read(fd, n):                                # waiting for a key, the pane grows; then Esc
            size[0] = os.terminal_size((100, 30))
            signal.raise_signal(signal.SIGWINCH)
            seen.extend(drawn)
            return b"\x1b"

        def before(*_):
            pass
        master, slave = pty.openpty()
        old = signal.signal(signal.SIGWINCH, before)
        try:
            stdin = mock.Mock(fileno=lambda: slave)
            with mock.patch.object(tf, "kitty", lambda *a: json.dumps(ls(tab(win(), active=True)))), \
                    mock.patch.object(tf, "draw", draw), mock.patch.object(tf.sys, "stdin", stdin), \
                    mock.patch.object(tf.sys, "stdout", io.StringIO()), \
                    mock.patch.object(tf.os, "read", read), \
                    mock.patch.object(tf.os, "get_terminal_size", lambda *a: size[0]), \
                    mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop(tf.QUERY_ENV, None)
                self.assertEqual(tf.search(), 1)
            self.assertEqual(seen, [(60, 20), (100, 30)])           # redrawn before any key came
            self.assertIs(signal.getsignal(signal.SIGWINCH), before)
        finally:
            signal.signal(signal.SIGWINCH, old)
            os.close(master)
            os.close(slave)


if __name__ == "__main__":
    unittest.main()
