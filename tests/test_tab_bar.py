#!/usr/bin/env python3
"""Unit tests for config/tab_bar.py that need no kitty, no display and no sound.

tab_bar.py is loaded against small fake kitty modules (below), with HOME and NINELIVES_STATE in a
temp folder, so nothing touches your real config, badges or speakers. Run:
    python3 -m unittest discover -s tests -v          (or: python3 tests/test_tab_bar.py)
The fake kitty leaves out the internals tab_bar.py patches (TabManager, TabBar, …), which also checks
the promise that it degrades safely when a kitty update renames them.
"""
import collections
import importlib.util
import os
import re
import random
import subprocess
import sys
import tempfile
import time
import types
import unicodedata
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
TAB_BAR = os.path.join(HERE, "..", "config", "tab_bar.py")


# ---- a fake kitty ---------------------------------------------------------------------------
def _wcswidth(s: str) -> int:
    w = 0
    for ch in s:
        if unicodedata.combining(ch):
            continue
        w += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return w


class FakeStatus:
    def __init__(self, state=None):
        self.state = state

    def as_list(self):
        return [{"state": self.state}] if self.state else []


class FakeWindow:
    _ids = iter(range(1000, 10**6))

    def __init__(self, state=None):
        self.id = next(self._ids)
        self.program_status = FakeStatus(state)
        self.child = types.SimpleNamespace(child_fd=-1, pid=-1)   # tcgetpgrp fails: no plain command


class FakeTab:
    _ids = iter(range(1, 10**6))

    def __init__(self, *windows):
        self.id = next(self._ids)
        self.windows = list(windows) or [FakeWindow()]
        self.active_window = self.windows[0]

    def __iter__(self):
        return iter(self.windows)


class FakeTabManager:
    def __init__(self, tabs, os_window_id=1):
        self.tabs = tabs
        self.os_window_id = os_window_id
        self.active_tab = tabs[0] if tabs else None
        self.dirty = 0

    def __iter__(self):
        return iter(self.tabs)

    def mark_tab_bar_dirty(self):
        self.dirty += 1


class FakeBoss:
    def __init__(self):
        self.all_tab_managers = []


def fake_kitty(boss, focused=lambda: 1):
    k = types.ModuleType("kitty")
    k.__path__ = []
    mods = {"kitty": k}
    for name in ("boss", "fast_data_types", "tab_bar", "tabs", "constants", "utils"):
        m = types.ModuleType("kitty." + name)
        setattr(k, name, m)
        mods["kitty." + name] = m
    for mod, attrs in {
        "kitty.boss": {"get_boss": lambda: boss},
        "kitty.fast_data_types": {"add_timer": lambda fn, interval, repeat: 1,
                                  "remove_timer": lambda tid: None, "wcswidth": _wcswidth,
                                  "current_focused_os_window_id": focused,
                                  "wakeup_main_loop": lambda: None},
        "kitty.constants": {"is_wayland": lambda: True},
    }.items():
        for name, value in attrs.items():
            setattr(mods[mod], name, value)
    return mods


class Fmt:
    """Stand-in for kitty's tab-bar formatter: colours print as markers, e.g. <fg3>."""
    class _Colours:
        def __init__(self, kind):
            self.kind = kind

        def __getattr__(self, name):
            return f"<{self.kind}{name.replace('color', '')}>"
    fg = _Colours("fg")
    bg = _Colours("bg")
    bold, nobold = "<b>", "</b>"


LIGHT_THEME = {          # cosmic-light.conf's
    "background": (0xf7, 0xf6, 0xf9), "foreground": (0x1c, 0x1a, 0x21),
    "inactive_tab_background": (0xee, 0xed, 0xf1), "inactive_tab_foreground": (0x55, 0x51, 0x5c),
    "active_tab_background": (0x00, 0x52, 0x5a), "active_tab_foreground": (0xff, 0xff, 0xff),
    "selection_background": (0xa9, 0xd0, 0xd4), "selection_foreground": (0x1a, 0x18, 0x1e),
    "color3": (0x80, 0x62, 0x2a), "color7": (0x5b, 0x57, 0x63), "tab_bar_background": (0xd4, 0xd3, 0xda),
}


def rgb_pairs(sgr: str) -> tuple:
    """(background, foreground) of a "\x1b[48;2;r;g;bm\x1b[38;2;r;g;bm" pair."""
    import re
    bg = tuple(int(x) for x in re.search(r"48;2;(\d+);(\d+);(\d+)", sgr).groups())
    fg = tuple(int(x) for x in re.search(r"38;2;(\d+);(\d+);(\d+)", sgr).groups())
    return bg, fg


class Dice:
    """The cat's dice, scripted: random() hands out `rolls` in turn (then 0.99: no move), choice()
    takes the `pick`-th of what it is offered."""
    def __init__(self, *rolls, pick=0):
        self.rolls, self.pick = list(rolls), pick

    def random(self):
        return self.rolls.pop(0) if self.rolls else 0.99

    def choice(self, seq):
        return seq[self.pick % len(seq)]


# ---- loading tab_bar.py fresh for every test --------------------------------------------------
class TabBarCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        home = self.tmp.name
        os.makedirs(os.path.join(home, ".config", "kitty", "sounds"))
        for s in ("done", "done-2", "done-3", "needs-you", "error", "badge", "rank", "drop"):
            open(os.path.join(home, ".config", "kitty", "sounds", s + ".oga"), "w").close()
        self.env = mock.patch.dict(os.environ, {"HOME": home, "NINELIVES_STATE": os.path.join(home, "state"),
                                                "KITTY_CONFIG_DIRECTORY": os.path.join(home, ".config", "kitty")})
        self.env.start()
        self.boss = FakeBoss()
        self.focused = 1
        self.modules = mock.patch.dict(sys.modules, fake_kitty(self.boss, lambda: self.focused))
        self.modules.start()
        self.popen = mock.patch("subprocess.Popen")
        self.played = self.popen.start()
        spec = importlib.util.spec_from_file_location("nl_tab_bar", TAB_BAR)
        assert spec is not None and spec.loader is not None
        self.tb = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.tb)
        self.tb.IS_MACOS = False        # the Linux paths, on any system (class MacOS tries the other)
        self.played.reset_mock()
        self.tb._last_sound.update(at=-99.0, priority=-1)
        # the cat's clock and dice: daytime, and dice that never start a move (CatMoves sets its own),
        # so no test depends on the hour it runs at or on luck
        self.real_night = self.tb._night
        self.tb._night = lambda: False
        self.tb._cat_rng = Dice()

    def tearDown(self):
        self.popen.stop()
        self.modules.stop()
        self.env.stop()
        self.tmp.cleanup()

    def kitty_path(self, name):
        return os.path.join(self.tmp.name, ".config", "kitty", name)

    def sounds(self):
        """[(file, volume)] of every paplay started so far."""
        out = []
        for call in self.played.call_args_list:
            args = call.args[0]
            if args and args[0] == "paplay":
                out.append((os.path.basename(args[2]), int(args[1].split("=")[1])))
        return out

    def window(self, *tabs, active=0):
        tm = FakeTabManager(list(tabs))
        tm.active_tab = tabs[active]
        self.boss.all_tab_managers = [tm]
        return tm


@unittest.skipUnless(os.path.isdir("/proc/self/task"), "Linux /proc only")
class ChildrenWithoutTheKernelsLists(TabBarCase):
    """Kernels built without CONFIG_PROC_CHILDREN (CachyOS, for one) have no
    /proc/<pid>/task/<tid>/children: the children come from a scan of /proc instead, so a restored
    tab's agent below bash still gets its mark."""
    def test_both_ways_find_a_child(self):
        tb = self.tb
        pid = os.spawnlp(os.P_NOWAIT, "sleep", "sleep", "30")     # (subprocess is mocked here)
        try:
            for has in (False, True):
                if has and not os.path.exists(f"/proc/self/task/{os.getpid()}/children"):
                    continue
                tb._HAS_CHILDREN = has
                tb._kids.update(at=-99.0, map={})
                self.assertIn(pid, tb._proc_children(os.getpid()), has)
            tb._HAS_CHILDREN = False
            with self.assertRaises(OSError):
                tb._proc_children(2 ** 22 + 7)                # (no such process)
        finally:
            os.kill(pid, 9)
            os.waitpid(pid, 0)
            tb._HAS_CHILDREN = None


class Loading(TabBarCase):
    def test_loads_without_kitty_internals(self):
        # TabManager, TabBar, Boss.dispatch_action … are missing from the fake kitty: every patch
        # must skip itself instead of raising (PRODUCT.md: survive kitty updates).
        self.assertTrue(hasattr(self.tb, "draw_title"))
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "state", "quests.txt")))

    def test_draw_title_falls_back_instead_of_raising(self):
        self.assertEqual(self.tb.draw_title({"index": 3, "title": "x"}), "  3    x")



class ShortWindow(TabBarCase):
    """Not every tab fits: keep "+ New tab", the active tab and tabs waiting for you."""
    def entries(self, n, active):
        T = lambda tid, act=False: types.SimpleNamespace(tab_id=tid, is_active=act)
        return [T(i + 1, i == active) for i in range(n)] + [T(-1)]        # -1: "+ New tab"

    def ids(self, kept):
        return [t.tab_id for t in kept]

    def test_everything_fits(self):
        d = self.entries(3, 0)
        self.assertEqual(self.tb._pick_tabs(d, 4), d)

    def test_new_tab_active_and_waiting_tabs_stay_in_order(self):
        kept = self.tb._pick_tabs(self.entries(12, 0), 5, urgent={11}, notable={9})
        self.assertEqual(self.ids(kept), [1, 2, 9, 11, -1])

    def test_fills_with_the_tabs_nearest_the_active_one(self):
        kept = self.tb._pick_tabs(self.entries(12, 7), 4)
        self.assertEqual(self.ids(kept), [7, 8, 9, -1])

    def test_hidden_numbers_read_as_ranges(self):
        self.assertEqual(self.tb._number_ranges([10, 1, 2, 3, 7]), "1\u20133, 7, 10")

    def test_real_number_is_drawn_for_a_hidden_list(self):
        sys.modules["kitty.tab_bar"]._vye_tab_numbers = {5: 11}
        self.assertEqual(self.tb._tab_number({"tab_id": 5, "index": 2}), 11)
        self.assertEqual(self.tb._tab_number({"tab_id": 6, "index": 3}), 3)


class Coach(TabBarCase):
    """Clicking a tab with the mouse teaches Alt+N (until the Jumper badge), without nagging."""
    def click(self, tab_index, active=0):
        tabs = [FakeTab() for _ in range(3)]
        tm = self.window(*tabs, active=active)
        tm.tabs_to_be_shown_in_tab_bar = tabs
        tm.tab_bar = types.SimpleNamespace(tab_id_at=lambda x, y: tabs[tab_index].id)
        fdt = sys.modules["kitty.fast_data_types"]
        fdt.GLFW_MOUSE_BUTTON_LEFT, fdt.GLFW_PRESS = 0, 1
        self.tb._tab_clicked(tm, 0, 0, 0, 1)
        return self.tb._quest_line()

    def test_click_shows_the_key(self):
        self.assertIn("Alt+3 also gets here", self.click(2))

    def test_not_again_right_away(self):
        self.click(2)
        self.tb._coach["until"] = 0
        self.assertNotIn("gets here", self.click(1))

    def test_quiet_once_jumper_is_earned_or_on_the_active_tab(self):
        self.assertNotIn("gets here", self.click(0, active=0))
        self.tb._earned["jump"] = "2026-11-22"
        self.assertNotIn("gets here", self.click(2))


class QuestOfTheDay(TabBarCase):
    def test_rotates_daily_among_the_first_three_not_done(self):
        seen = []
        for day in range(6):
            with mock.patch.object(self.tb, "_day", lambda d=day: d):
                seen.append(self.tb._next_quest()[0])
        self.assertEqual(set(seen), {"split", "panes", "zoom"})
        self.assertNotEqual(seen[0], seen[1])

    def test_skips_earned_and_ends(self):
        self.tb._earned.update({q[0]: "x" for q in self.tb.QUESTS[:-1]})
        self.assertEqual(self.tb._next_quest()[0], self.tb.QUESTS[-1][0])
        self.tb._earned[self.tb.QUESTS[-1][0]] = "x"
        self.assertIsNone(self.tb._next_quest())


class Buttons(TabBarCase):
    """The search row on top (a field, then ⚠ ⚙ + as chips) and the × on the current tab."""
    def test_search_row_and_its_buttons(self):
        for blocked in (0, 2):
            self.tb._cat["blocked"] = blocked
            row = self.tb._visible(self.tb._search_row())
            self.assertTrue(row.startswith("  Search tabs "), row)    # the words alone: no ❯, no …
            self.assertNotIn("…", row)
            self.assertEqual(self.tb._cells(row), 30)
            self.assertEqual(row.index("+"), 28)                # in the current tab's × column
            cols = self.tb._buttons["cols"]
            for c0, c1, name in cols:
                part = row[c0:c1 + 1]
                self.assertIn({"search": "Search", "waiting": "⚠", "settings": "⚙", "new": "+"}[name], part, (name, part))
                if name != "search":
                    self.assertEqual(row[c0 + 1], self.tb.GLYPHS[name])   # sidebar.txt points at c0 + 1

    def test_field_and_chips_are_filled_and_readable_in_both_themes(self):
        for theme in (self.tb.THEME_FALLBACK, LIGHT_THEME):
            with mock.patch.object(self.tb, "_theme", lambda t=theme: dict(t)):
                c = self.tb._row_colours()
                text, _ = self.tb._row_layout(30, 2)
            for part in ("field", "chip", "warn", "pressed"):
                self.assertIn(c[part], text if part != "pressed" else c["pressed"])
                bg, fg = rgb_pairs(c[part])
                self.assertGreaterEqual(self.tb._contrast(fg, bg), 4.5, (part, theme is LIGHT_THEME))
            row_bg, _ = rgb_pairs(c["row"])
            for part in ("field", "chip"):          # a field and buttons you can tell from the row
                self.assertGreater(self.tb._contrast(rgb_pairs(c[part])[0], row_bg), 1.2, part)
            self.assertNotEqual(rgb_pairs(c["field"])[0], rgb_pairs(c["chip"])[0])

    def test_a_held_button_lights_up_until_it_is_released(self):
        fdt = sys.modules["kitty.fast_data_types"]
        fdt.GLFW_MOUSE_BUTTON_LEFT, fdt.GLFW_PRESS, fdt.GLFW_RELEASE = 0, 1, 2
        self.boss.combine = lambda a: None
        self.tb._search_row(30, 1)
        R = types.SimpleNamespace
        bar = R(window_geometry=R(left=0, right=310, top=0, bottom=400), cell_width=10, cell_height=20,
                tab_extents=[R(tab_id=-2, y=R(start=0, end=0))])
        tm = FakeTabManager([FakeTab()])
        tm.tab_bar, tm.active_tab = bar, None
        pressed = self.tb._row_colours()["pressed"]
        x = (self.tb._buttons["cols"][1][0] + 1) * 10 + 5                    # the ⚙
        self.assertTrue(self.tb._sidebar_click(tm, x, 5, 0, 1))
        self.assertGreater(tm.dirty, 0)                                       # redrawn at once
        self.assertIn(pressed + " ⚙ ", self.tb._search_row(30, 1))
        self.assertTrue(self.tb._sidebar_click(tm, x, 5, 0, 2))
        self.assertNotIn(pressed, self.tb._search_row(30, 1))
        # a release that never comes (the pointer left the window): the tick puts it out
        self.window(FakeTab())
        self.tb._sidebar_click(tm, x, 5, 0, 1)
        self.tb._press_at[1] -= self.tb.PRESS_LIMIT + 1
        self.tb._tick()
        self.assertNotIn(pressed, self.tb._search_row(30, 1))

    def test_turning_the_buttons_off_redraws_at_once(self):
        tm = self.window(FakeTab())
        self.tb._tick()
        before = tm.dirty
        open(self.kitty_path("buttons-off"), "w").close()
        self.tb._tick()
        self.assertGreater(tm.dirty, before)

    def test_waiting_count_shows_and_no_hazard_sign_without_it(self):
        self.tb._cat["blocked"] = 2
        self.assertIn("⚠2", self.tb._visible(self.tb._search_row()))
        self.tb._cat["blocked"] = 0
        self.assertNotIn("⚠", self.tb._search_row())
        self.assertNotIn("waiting", [n for *_, n in self.tb._buttons["cols"]])

    def test_off_switch(self):
        open(self.kitty_path("buttons-off"), "w").close()
        self.assertEqual(self.tb._search_row(), "")

    def test_current_tab_has_a_close_button_at_the_end(self):
        a, b = FakeTab(), FakeTab()
        self.window(a, b, active=0)
        line1 = Draw.strip(self.tb.draw_title(Draw.data(self, a, 1, "my work", "/w/x")).split("\n")[0])
        self.assertTrue(line1.endswith("× "), line1)         # under the search row's +
        self.assertEqual(self.tb._cells(line1), 30)
        self.assertEqual(line1.index("×"), 28)
        other = Draw.strip(self.tb.draw_title(Draw.data(self, b, 2, "other", "/w/x")).split("\n")[0])
        self.assertNotIn("×", other)

    def test_the_close_click_closes_only_the_tab_it_was_pressed_on(self):
        fdt = sys.modules["kitty.fast_data_types"]
        fdt.GLFW_MOUSE_BUTTON_LEFT, fdt.GLFW_PRESS, fdt.GLFW_RELEASE = 0, 1, 2
        closed = []
        R = types.SimpleNamespace
        a, b = R(id=1), R(id=2)
        tm = R(tab_bar=R(), active_tab=a, os_window_id=1)
        saved = self.tb._region, self.tb._close_current
        self.tb._region = lambda *_: ("close",)
        self.tb._close_current = lambda t: closed.append(t.active_tab.id)
        try:
            self.tb._sidebar_click(tm, 5, 5, 0, 1)            # press on tab 1's ×
            tm.active_tab = b                                  # another tab became current meanwhile
            self.tb._sidebar_click(tm, 5, 5, 0, 2)
            self.assertEqual(closed, [])
            self.tb._sidebar_click(tm, 5, 5, 0, 1)            # a press and release on the same tab
            self.tb._sidebar_click(tm, 5, 5, 0, 2)
            self.assertEqual(closed, [2])
        finally:
            self.tb._region, self.tb._close_current = saved

    def test_clicks_run_actions_without_earning_badges(self):
        ran = []
        boss = self.boss
        boss.combine = lambda a: (ran.append(a), self.tb._quest_action("launch", a.split()))
        fdt = sys.modules["kitty.fast_data_types"]
        fdt.GLFW_MOUSE_BUTTON_LEFT, fdt.GLFW_PRESS, fdt.GLFW_RELEASE = 0, 1, 0
        fdt.GLFW_RELEASE = 2
        self.tb._cat["blocked"] = 1                  # a tab waits, so the ⚠ button is there
        self.tb._search_row()
        R = types.SimpleNamespace
        ext = [R(tab_id=-2, y=R(start=0, end=1))]
        bar = R(window_geometry=R(left=0, right=310, top=0, bottom=400), cell_width=10, cell_height=20,
                tab_extents=ext)
        tm = R(tab_bar=bar, active_tab=None, os_window_id=1)
        c0 = self.tb._buttons["cols"][1][0] + 1                       # the ⚠ button
        self.assertTrue(self.tb._sidebar_click(tm, c0 * 10 + 5, 5, 0, 1))        # press: swallowed
        self.assertEqual(ran, [])
        self.assertTrue(self.tb._sidebar_click(tm, c0 * 10 + 5, 5, 0, 2))        # release: runs
        self.assertIn("tab-finder.py", ran[0])
        self.assertNotIn("waiting", self.tb._earned)                 # a click isn't the key
        c0 = self.tb._buttons["cols"][2][0] + 1                       # the ⚙: the settings list
        self.tb._sidebar_click(tm, c0 * 10 + 5, 5, 0, 1)
        self.tb._sidebar_click(tm, c0 * 10 + 5, 5, 0, 2)
        self.assertIn("settings.py", ran[1])
        self.assertIn("--type=overlay", ran[1])
        del ran[1]
        # a press elsewhere (on a tab) released on a button does nothing and goes to kitty
        self.assertFalse(self.tb._sidebar_click(tm, 50, 300, 0, 1))
        self.assertFalse(self.tb._sidebar_click(tm, c0 * 10 + 5, 5, 0, 2))
        self.assertEqual(len(ran), 1)

class SearchField(TabBarCase):
    """A click on the search field turns it into an input: keys go into it (never to the terminal),
    Enter opens the search box with the words typed in, Esc / a click elsewhere / another tab put the
    button back."""
    ESC, ENTER, BACKSPACE, KP_ENTER, F1 = 57344, 57345, 57347, 57414, 57364
    SHIFT, ALT, CTRL, SUPER = 1, 2, 4, 8

    def setUp(self):
        super().setUp()
        fdt = sys.modules["kitty.fast_data_types"]
        for name, value in {"GLFW_MOUSE_BUTTON_LEFT": 0, "GLFW_MOUSE_BUTTON_RIGHT": 1, "GLFW_PRESS": 1,
                            "GLFW_RELEASE": 0, "GLFW_MOD_SHIFT": 1, "GLFW_MOD_ALT": 2, "GLFW_MOD_CONTROL": 4,
                            "GLFW_MOD_SUPER": 8, "GLFW_MOD_HYPER": 16, "GLFW_MOD_META": 32,
                            "GLFW_FKEY_ESCAPE": self.ESC, "GLFW_FKEY_ENTER": self.ENTER,
                            "GLFW_FKEY_BACKSPACE": self.BACKSPACE, "GLFW_FKEY_KP_ENTER": self.KP_ENTER,
                            "GLFW_REPEAT": 2, "is_modifier_key": lambda k: 57441 <= k <= 57452}.items():
            setattr(fdt, name, value)
        fdt.GLFW_RELEASE = 0
        self.orig_keys = []           # keys kitty itself handled (shortcuts, or on to the terminal)
        self.shortcut = False         # what kitty's own handling answers

        test = self

        class Boss:
            os_window_map = property(lambda self: test.boss.os_window_map)

            def dispatch_possible_special_key(self, ev):
                test.orig_keys.append(ev)
                return test.shortcut
        R = types.SimpleNamespace
        C, S = self.CTRL, self.SHIFT
        self.keymap = {(C, 9): [R(definition="next_tab")],                       # what kitty.conf maps
                       (C | S, ord("v")): [R(definition="paste_from_clipboard")],
                       (C | S, ord("u")): [R(definition="kitten unicode_input")],
                       (C | S, ord("x")): [R(definition="send_text all hello")]}
        Boss.mappings = R(keyboard_mode_stack=[], keyboard_modes={"": R(keymap=self.keymap)})
        keys = types.ModuleType("kitty.keys")
        keys.get_shortcut = lambda km, ev: km.get((ev.mods, ev.key))
        clip = types.ModuleType("kitty.clipboard")
        self.clipboard = ""
        clip.get_clipboard_string = lambda: self.clipboard
        clip.get_primary_selection = lambda: ""
        sys.modules.update({"kitty.keys": keys, "kitty.clipboard": clip})
        sys.modules["kitty.boss"].Boss = Boss
        self.tb._patch_field_keys()
        self.kboss = Boss()
        self.ran = []
        self.boss.combine = lambda a: self.ran.append(a)
        open(self.kitty_path("tab-finder.py"), "w").close()
        self.tabs = [FakeTab(), FakeTab()]
        self.tm = self.window(*self.tabs)
        self.boss.os_window_map = {1: self.tm}
        R = types.SimpleNamespace
        self.tm.tab_bar = R(window_geometry=R(left=0, right=310, top=0, bottom=400), cell_width=10,
                            cell_height=20, tab_extents=[R(tab_id=-2, y=R(start=0, end=2)),
                                                         R(tab_id=self.tabs[0].id, y=R(start=3, end=4)),
                                                         R(tab_id=self.tabs[1].id, y=R(start=5, end=6))])
        self.tb._search_row(30, 1, tall=True)

    def click(self, x=50, y=25, button=0):
        self.tb._sidebar_click(self.tm, x, y, button, 1)
        return self.tb._sidebar_click(self.tm, x, y, button, 0)

    def key(self, key, text="", mods=0, action=1):
        ev = types.SimpleNamespace(key=key, text=text, mods=mods, action=action)
        return self.kboss.dispatch_possible_special_key(ev)

    def type(self, words):
        return [self.key(ord(c.lower()), c, self.SHIFT if c.isupper() else 0) for c in words]

    def test_type_then_enter_opens_the_search_box_with_the_words(self):
        self.assertTrue(self.click())
        self.assertEqual(self.ran, [])                       # no search box yet: typing
        self.assertEqual(self.type("Api x"), [True] * 5)
        self.assertEqual(self.orig_keys, [])                 # not one key reached kitty or the terminal
        self.assertTrue(self.key(self.BACKSPACE))
        self.assertTrue(self.key(self.BACKSPACE))
        row = self.tb._search_row(30, 1)
        self.assertIn(" Api" + self.tb._row_colours()["caret"], row)
        self.assertNotIn("Search tabs", self.tb._visible(row))
        self.assertTrue(self.key(self.ENTER))
        self.assertEqual(len(self.ran), 1)
        self.assertIn("launch --env=NINELIVES_FINDER_QUERY=Api ", self.ran[0])
        self.assertTrue(self.ran[0].endswith(self.tb.ACTIONS["search"][len("launch "):]))
        self.assertEqual(self.tb._field, {})
        self.assertFalse(self.key(ord("q"), "q"))            # the button is back: keys go on as usual
        self.assertEqual(len(self.orig_keys), 1)

    def test_words_reach_the_search_box_whole(self):
        self.click()
        self.type("a b")
        self.key(ord("4"), "$", self.SHIFT)
        self.type("HOME")
        self.key(self.KP_ENTER)
        q = self.ran[0].split("--env=NINELIVES_FINDER_QUERY=")[1].split(" ")[0]
        self.assertEqual(q, "a%20b%24HOME")                  # kitty's --env strips and expands $VARS
        from urllib.parse import unquote
        self.assertEqual(unquote(q), "a b$HOME")

    def test_enter_on_an_empty_field_opens_the_search_box(self):
        self.click()
        self.key(self.ENTER)
        self.assertIn("--env=NINELIVES_FINDER_QUERY= ", self.ran[0])

    def test_escape_and_ctrl_c_put_the_button_back_without_a_search(self):
        for k, mods in ((self.ESC, 0), (ord("c"), self.CTRL), (ord("g"), self.CTRL)):
            self.click()
            self.type("zz")
            self.assertTrue(self.key(k, "", mods))
            self.assertEqual(self.tb._field, {})
            self.assertIn("Search tabs", self.tb._visible(self.tb._search_row(30, 1)))
        self.assertEqual(self.ran, [])
        self.assertEqual(self.orig_keys, [])

    def test_shortcuts_still_run_and_other_keys_never_leak(self):
        self.click()
        self.assertTrue(self.key(ord("x"), "", self.CTRL))  # not a kitty shortcut: dropped
        self.assertTrue(self.key(self.F1))                   # a key with no text: dropped
        self.assertTrue(self.key(57441))                     # Shift alone
        # shortcuts that would write to the terminal: dropped (send_text, a kitten that types)
        self.assertTrue(self.key(ord("x"), "", self.CTRL | self.SHIFT))
        self.assertTrue(self.key(ord("u"), "", self.CTRL | self.SHIFT))
        self.assertTrue(self.tb._field)
        self.assertEqual(self.orig_keys, [])                  # none of those reached kitty
        self.shortcut = True                                  # Ctrl+Tab: kitty runs it
        self.assertTrue(self.key(9, "", self.CTRL))
        self.assertEqual(self.tb._field, {})
        self.assertEqual(len(self.orig_keys), 1)

    def test_ctrl_shift_w_is_kittys_close_tab_not_delete_a_word(self):
        self.keymap[(self.CTRL | self.SHIFT, ord("w"))] = [types.SimpleNamespace(definition="close_tab")]
        self.click()
        self.type("fix the parser")
        self.assertTrue(self.key(ord("w"), "", self.CTRL))                # Ctrl+W: a word goes
        self.assertEqual(self.tb._field["text"], "fix the ")
        self.assertEqual(self.orig_keys, [])
        self.shortcut = True
        self.assertTrue(self.key(ord("w"), "", self.CTRL | self.SHIFT))   # Ctrl+Shift+W: kitty's close_tab
        self.assertEqual(len(self.orig_keys), 1)
        self.assertEqual(self.tb._field, {})
        self.click()
        self.type("ab")
        self.key(ord("u"), "", self.CTRL | self.SHIFT)                     # (kitten unicode_input: dropped)
        self.assertEqual(self.tb._field["text"], "ab")
        self.key(self.BACKSPACE, "", self.SHIFT)                           # Shift+Backspace still deletes
        self.assertEqual(self.tb._field["text"], "a")

    def test_a_right_click_on_a_tab_or_on_the_tooltip_puts_the_button_back(self):
        self.click()
        self.assertTrue(self.tb._sidebar_click(self.tm, 50, 85, 1, 1))    # right press on a tab: its tooltip
        self.assertTrue(self.tb._tip)
        self.assertEqual(self.tb._field, {})
        self.tb._sidebar_click(self.tm, 50, 85, 1, 0)
        self.tb._tip["rows"] = (5, 9)
        self.click()
        self.assertTrue(self.tb._field)
        self.tb._tip.update(os=1, tab=self.tabs[1].id, rows=(5, 9))       # still open: a click on it
        self.assertTrue(self.tb._sidebar_click(self.tm, 50, 125, 0, 1))
        self.assertEqual(self.tb._field, {})
        self.assertEqual(self.tb._tip, {})

    def test_a_held_enter_or_esc_never_repeats_into_the_terminal(self):
        self.click()
        self.type("ab")
        self.assertTrue(self.key(self.ENTER))                 # opens the search box
        self.assertEqual(len(self.ran), 1)
        self.assertTrue(self.key(self.ENTER, action=2))       # held: its repeats are dropped
        self.assertTrue(self.key(self.ENTER, action=2))
        self.assertEqual((self.orig_keys, len(self.ran)), ([], 1))
        self.click()
        self.assertTrue(self.key(self.ESC))
        self.assertTrue(self.key(self.ESC, action=2))
        self.assertEqual(self.orig_keys, [])
        self.assertFalse(self.key(self.ENTER))                # a fresh press goes on as usual
        self.assertFalse(self.key(self.ENTER, action=2))
        self.assertEqual(len(self.orig_keys), 2)

    def test_a_mapped_key_without_modifiers_runs_and_puts_the_button_back(self):
        self.keymap[(0, self.F1)] = [types.SimpleNamespace(definition="launch --type=overlay sh -c shortcuts.sh")]
        self.click()
        self.type("x")
        self.shortcut = True
        self.assertTrue(self.key(self.F1))                    # F1: the shortcut sheet
        self.assertEqual((self.tb._field, len(self.orig_keys)), ({}, 1))

    def test_a_paste_goes_into_the_field_not_the_terminal(self):
        self.click()
        self.type("x ")
        self.clipboard = "two\nwords\x1b[2J"
        self.assertTrue(self.key(ord("v"), "", self.CTRL | self.SHIFT))
        self.assertEqual(self.tb._field["text"], "x two words[2J")
        self.assertEqual(self.orig_keys, [])

    def test_an_unreadable_keymap_drops_the_key(self):
        self.click()
        sys.modules["kitty.boss"].Boss.mappings = None
        self.shortcut = True
        self.assertTrue(self.key(9, "", self.CTRL))
        self.assertTrue(self.tb._field)
        self.assertEqual(self.orig_keys, [])

    def test_ctrl_u_and_ctrl_w_edit_the_words(self):
        self.click()
        self.type("fix the parser")
        self.key(ord("w"), "", self.CTRL)
        self.assertEqual(self.tb._field["text"], "fix the ")
        self.key(ord("u"), "", self.CTRL)
        self.assertEqual(self.tb._field["text"], "")

    def test_another_tab_a_click_elsewhere_or_a_pause_puts_it_back(self):
        self.click()
        self.tm.active_tab = self.tabs[1]                    # another tab (Ctrl+Tab, a click)
        self.assertFalse(self.key(ord("a"), "a"))            # the key goes on as usual
        self.assertEqual(self.tb._field, {})
        self.tm.active_tab = self.tabs[0]
        self.click()
        self.tb._sidebar_click(self.tm, 50, 90, 0, 1)        # a press on a tab
        self.assertEqual(self.tb._field, {})
        self.click()
        self.tb._field_mouse(None, {"button": 0, "repeat_count": 1})   # a click in the terminal
        self.assertEqual(self.tb._field, {})
        self.click()
        self.tb._field_mouse(None, {"button": -1, "repeat_count": 0})   # a move: still typing
        self.assertTrue(self.tb._field)
        self.tb._field["at"] -= self.tb.FIELD_IDLE + 1
        self.tb._tick()
        self.assertEqual(self.tb._field, {})
        self.click()
        self.focused = 2                                     # another kitty window has the focus
        self.tb._tick()
        self.assertEqual(self.tb._field, {})

    def test_without_the_key_patch_or_tab_finder_the_click_opens_the_box(self):
        sys.modules["kitty.boss"].Boss.dispatch_possible_special_key = lambda self, ev: False
        self.click()
        self.assertEqual(self.tb._field, {})
        self.assertEqual(self.ran, [self.tb.ACTIONS["search"]])
        self.tb._patch_field_keys()
        os.remove(self.kitty_path("tab-finder.py"))
        self.click()
        self.assertEqual(self.tb._field, {})
        self.assertEqual(self.ran[-1], self.tb.ACTIONS["search"])

    def test_a_failing_hook_lets_kitty_have_the_key(self):
        self.click()
        with mock.patch.object(self.tb, "_field_ours", side_effect=RuntimeError):
            self.assertFalse(self.key(ord("a"), "a"))
        self.assertEqual(self.tb._field, {})
        self.assertEqual(len(self.orig_keys), 1)

    def test_long_words_show_their_end(self):
        self.click()
        self.type("a" * 30 + "END")
        row = self.tb._visible(self.tb._search_row(30, 1))
        self.assertIn("…", row)
        self.assertIn("END", row)
        self.assertEqual(self.tb._cells(row), 30)

    def test_the_typing_field_reads_in_both_themes(self):
        for theme in (self.tb.THEME_FALLBACK, LIGHT_THEME):
            with mock.patch.object(self.tb, "_theme", lambda t=theme: dict(t)):
                c = self.tb._row_colours()
            for part in ("input", "input_hint"):
                bg, fg = rgb_pairs(c[part])
                self.assertGreaterEqual(self.tb._contrast(fg, bg), 4.5, part)
            caret, field = rgb_pairs(c["caret"])[0], rgb_pairs(c["input"])[0]
            self.assertGreaterEqual(self.tb._contrast(caret, field), 3)

    def test_typing_keeps_the_tall_field_without_accent_slabs(self):
        """While you type, the half rows above and below the field are in the field's own fill
        (never the accent: the owner saw heavy orange bars), the fill stands EDGE_MIN from the row
        and from the sidebar (so kitty draws the half blocks as they are), and a thin accent
        underline across the field shows where the keys go."""
        for theme in (self.tb.THEME_FALLBACK, LIGHT_THEME):
            with mock.patch.object(self.tb, "_theme", lambda t=theme: dict(t)):
                c = self.tb._row_colours()
                text, _ = self.tb._row_layout(30, 0, typing="api", tall=True)
            top, mid, bottom = text.split("\n")
            fill = rgb_pairs(c["input"])[0]
            accent = theme["active_tab_background"]
            self.assertEqual(c["rgb"]["input"], fill)
            self.assertIn(self.tb._sgr_fg(fill) + "▄", top)
            self.assertIn(self.tb._sgr_fg(fill) + "▀", bottom)
            self.assertNotIn(self.tb._sgr_fg(accent), top + bottom)
            for under in (theme["inactive_tab_background"], theme["tab_bar_background"]):
                self.assertGreaterEqual(self.tb._contrast(fill, under), self.tb.EDGE_MIN)
            if theme is self.tb.THEME_FALLBACK:                # (dark: a shade nearer the row than idle)
                self.assertNotEqual(fill, rgb_pairs(c["field"])[0])
            # the focus line: an underline in the accent's hue, 2:1 at least on the field (kitty would
            # recolour a fainter one), from the field's first cell to its last, then off again
            self.assertTrue(mid.count(c["focus"]) == 1 and c["focus_off"] in mid)
            line = c["rgb"]["focus"]
            self.assertGreaterEqual(self.tb._contrast(line, fill), 2.2)
            inside = mid[mid.index(c["focus"]):mid.index(c["focus_off"])]
            field_w = len(self.tb._visible(top)[1:].split(" ")[0])          # the half blocks over the field
            self.assertEqual(self.tb._cells(self.tb._visible(inside)), field_w)   # the whole field
            self.assertIn("api", self.tb._visible(inside))


class TallButtons(TabBarCase):
    """The search row's buttons stand on a half row above and below (▄ / ▀ in their fill)."""
    def test_three_lines_with_half_blocks_in_each_buttons_fill(self):
        for theme in (self.tb.THEME_FALLBACK, LIGHT_THEME):
            with mock.patch.object(self.tb, "_theme", lambda t=theme: dict(t)):
                c = self.tb._row_colours()
                text, cols = self.tb._row_layout(30, 2, tall=True)
                flat, _ = self.tb._row_layout(30, 2)
            top, mid, bottom = text.split("\n")
            self.assertEqual(mid, flat)                        # the middle line is the old row
            self.assertEqual(self.tb._visible(top), " " + "▄" * 16 + " ▄▄▄▄ ▄▄▄ ▄▄▄")   # under field and chips
            self.assertEqual(self.tb._cells(self.tb._visible(top)), 30)
            self.assertEqual(self.tb._visible(bottom).replace("▀", "▄"), self.tb._visible(top))
            for part in ("field", "chip", "warn"):
                fill = rgb_pairs(c[part])[0]
                self.assertIn(self.tb._sgr_fg(fill), top)
                # kitty recolours glyphs under 2:1 against their cell (text_fg_override_threshold):
                # each button must stand that far from the row, or its half blocks change colour
                self.assertGreaterEqual(self.tb._contrast(fill, c["rgb"]["row"]), self.tb.EDGE_MIN, part)
                bg, fg = rgb_pairs(c[part])
                self.assertGreaterEqual(self.tb._contrast(fg, bg), 4.5, part)

    def test_sidebar_txt_points_at_the_middle_row(self):
        self.tb._search_row(30, 7, tall=True)
        self.assertTrue(self.tb._buttons["tall_by"][7])
        self.tb._search_row(30, 7)
        self.assertFalse(self.tb._buttons["tall_by"][7])


class SpaceBetweenTabs(TabBarCase):
    """kitty keeps a blank row between the sidebar's tabs while they all fit and drops them all when
    they don't. With the blank rows there nothing is drawn between tabs; without them each tab but
    the current one gives its folder line to a gap in the sidebar's colour, edge to edge."""
    SIDEBAR, CARD = 0x110e18, 0x26212f

    class Line:
        """One row of a fake kitty screen: cells of [char, bg, fg]; kitty's Line calls."""
        def __init__(self, row):
            self.row = row

        def __str__(self):
            return "".join(c[0] for c in self.row)

        def cursor_from(self, x):
            ch, bg, fg = self.row[x]
            return types.SimpleNamespace(bg=bg, fg=fg, reset_display_attrs=lambda: None)

        def apply_cursor(self, c, at=0, num=1, clear=False):
            for x in range(at, min(len(self.row), at + num)):
                self.row[x] = [" " if clear else self.row[x][0], c.bg, c.fg]

    def setUp(self):
        super().setUp()
        kt = sys.modules["kitty.tab_bar"]
        kt.color_as_int = lambda c: c
        kt.as_rgb = lambda v: (v << 8) | 2

    def bar(self, extents, active=2, lines=30, columns=31, search=None):
        rgb = lambda v: (v << 8) | 2
        grid = [[["x", rgb(self.CARD), rgb(0xa59fb3)] for _ in range(columns)] for _ in range(lines)]
        for y, text, fill in search or ():               # the search row's half rows: ▄/▀ in a fill
            grid[y] = [[ch, rgb(self.CARD), rgb(fill if ch != " " else self.CARD)] for ch in text.ljust(columns)]
        R = types.SimpleNamespace
        screen = R(lines=lines, columns=columns, line=lambda y: self.Line(grid[y]))
        tabs = [R(tab_id=i, is_active=i == active) for i, _, _ in extents]
        return R(screen=screen, tab_extents=[R(tab_id=i, y=R(start=a, end=b)) for i, a, b in extents],
                 last_laid_out_tabs=tabs, draw_data=R(default_bg=self.SIDEBAR, inactive_bg=self.CARD)), grid

    def gap_rows(self, grid):
        side = (self.SIDEBAR << 8) | 2
        return [y for y, row in enumerate(grid) if all(c[1] == side and c[0] == " " for c in row)]

    def test_nothing_drawn_while_kittys_blank_rows_are_there(self):
        b, grid = self.bar([(-2, 0, 0), (1, 2, 3), (2, 5, 6), (3, 8, 9), (-1, 11, 12)])
        before = [list(map(list, row)) for row in grid]
        self.tb._space_tabs(b, b.last_laid_out_tabs)
        self.assertEqual(grid, before)
        self.assertIsNone(b._vye_folded)

    def test_without_them_each_tab_but_the_current_one_gives_its_folder_line_to_a_gap(self):
        b, grid = self.bar([(-2, 0, 0), (1, 1, 2), (2, 3, 4), (3, 5, 6), (4, 7, 8), (-1, 9, 10),
                            (self.tb.PAD_ID - 1, 11, 14)])
        self.tb._space_tabs(b, b.last_laid_out_tabs)
        self.assertEqual(b._vye_folded, [2, 6, 8])          # tabs 1, 3 and 4; not 2 (current)
        self.assertEqual(self.gap_rows(grid), [2, 6, 8])    # every column, the last one too
        self.assertEqual(str(self.Line(grid[4])), "x" * 31)  # the current tab keeps its folder line
        for y in (0, 9, 10, 11):                             # the search row, "+ New tab", the floor
            self.assertEqual(str(self.Line(grid[y])), "x" * 31)

    def test_a_drags_drop_marker_is_drawn_again_after_folding(self):
        """kitty draws a tab drag's drop marker as it lays the sidebar out; with no blank row free it
        goes on the last tab's last row, which folding then clears: it's drawn again after."""
        b, grid = self.bar([(-2, 0, 0), (1, 1, 2), (2, 3, 4), (3, 5, 6), (-1, 7, 8)])
        calls = []
        b.tab_drop_insert_before = 99                       # (dropped after the last tab)
        b.window_drop_insert_before = None
        b.draw_drop_insert_marker = lambda: calls.append(list(map(list, grid[6])))
        self.tb._space_tabs(b, b.last_laid_out_tabs)
        self.assertEqual(len(calls), 1)
        self.assertTrue(all(c[0] == " " for c in calls[0]))  # drawn after the row was folded
        calls.clear()
        b.tab_drop_insert_before = None                     # no drag: not drawn
        b2, grid2 = self.bar([(-2, 0, 0), (1, 1, 2), (2, 3, 4), (3, 5, 6), (-1, 7, 8)])
        b2.tab_drop_insert_before = b2.window_drop_insert_before = None
        b2.draw_drop_insert_marker = lambda: calls.append(1)
        self.tb._space_tabs(b2, b2.last_laid_out_tabs)
        self.assertEqual(calls, [])

    def test_one_line_tabs_and_a_lone_entry_are_left_alone(self):
        b, grid = self.bar([(1, 0, 0), (2, 1, 1), (3, 2, 2)])
        self.tb._space_tabs(b, b.last_laid_out_tabs)
        self.assertEqual(self.gap_rows(grid), [])
        b, grid = self.bar([(1, 0, 1)], active=0)
        self.tb._space_tabs(b, b.last_laid_out_tabs)
        self.assertEqual(self.gap_rows(grid), [])
        self.assertIsNone(b._vye_folded)

    def test_the_search_row_goes_onto_the_sidebar_colour_with_its_buttons(self):
        side, card = (self.SIDEBAR << 8) | 2, (self.CARD << 8) | 2
        pads = [(0, " " + "▄" * 16 + " ▄▄▄", 0x6a6571), (2, " " + "▀" * 16 + " ▀▀▀", 0x6a6571)]
        b, grid = self.bar([(-2, 0, 2), (1, 3, 4), (2, 5, 6), (-1, 7, 8)], search=pads)
        self.tb._space_tabs(b, b.last_laid_out_tabs)
        for y in (0, 1, 2):
            self.assertTrue(all(c[1] == side for c in grid[y]), y)   # the row's colour, every column
        self.assertEqual(grid[0][1][0], "▄")                         # the half blocks stay
        self.assertEqual(grid[3][0][1], card)                        # tab 1's name row: still a card
        # a fill kitty would recolour on the sidebar (under 2:1) leaves the row as it was
        pads = [(0, " ▄▄▄", 0x1a1622), (2, " ▀▀▀", 0x1a1622)]
        b, grid = self.bar([(-2, 0, 2), (1, 3, 4), (2, 5, 6), (-1, 7, 8)], search=pads)
        self.tb._space_tabs(b, b.last_laid_out_tabs)
        self.assertEqual(grid[0][0][1], card)

    def lay_out(self, lines, active=2, rows=None):
        """_lay_out on a fake kitty: the search row (1 line), tabs 1-4 (2 lines; a third for the tab
        named in kitty.tab_bar._vye_gap_after, as draw_title gives it), "+ New tab" (1 line).
        kitty's rule: a blank row between entries while they all fit with them, else none.
        rows (changed between redraws): "plus", "+ New tab"'s lines (2 with the quest line under
        it); "gap": False when the gap line doesn't come (it can't be had)."""
        rows = {"plus": 1, "gap": True} if rows is None else rows
        kt = sys.modules["kitty.tab_bar"]
        Entry = collections.namedtuple("Entry", "tab_id is_active title")
        data = (Entry(-2, False, "search"),) + tuple(Entry(i, i == active, f"t{i}") for i in range(1, 5)) \
            + (Entry(-1, False, "+"),)
        b, grid = self.bar([(-2, 0, 0)], active=active, lines=lines)
        b.max_tab_title_lines, b.os_window_id = 3, 1
        kt.title_cache, kt._vye_gap_titles = {}, None
        fresh, calls = [list(map(list, row)) for row in grid], []

        def orig(bar, entries, *a, **k):
            gap = getattr(kt, "_vye_gap_after", None)
            calls.append(gap)
            for y, line in enumerate(grid):                  # kitty draws the whole sidebar afresh
                line[:] = [list(c) for c in fresh[y]]
            # (kitty keeps each tab's title by its data, kitty.tab_bar.title_cache, and asks
            # draw_title again only for a tab whose data it hasn't seen)
            cache = kt.title_cache
            h = [cache.setdefault(("dd", t, 0, -1), 3 if t.tab_id == gap and rows["gap"] else 2)
                 if t.tab_id > 0 else rows["plus"] if t.tab_id == -1 else 1 for t in entries]
            spacing = 1 if sum(h) + len(h) - 1 <= lines else 0
            R, row, out = types.SimpleNamespace, 0, []
            for t, n in zip(entries, h):
                if row + n > lines:
                    break
                out.append(R(tab_id=t.tab_id, y=R(start=row, end=row + n - 1)))
                row += n + spacing
            bar.tab_extents = out
            return "drawn"
        return b, grid, data, orig, calls

    def test_the_current_tab_gets_a_gap_too_when_folded(self):
        """Folded, the current tab keeps its folder line; with a row to spare it gets a third,
        blank line, so it doesn't run into the tab under it (the other tabs' folder lines are gaps)."""
        b, grid, data, orig, calls = self.lay_out(12)
        r, hidden, fit = self.tb._lay_out(b, orig, data, None, 0, (), {})
        self.assertEqual((r, hidden, fit), ("drawn", 0, True))
        self.assertEqual(b._vye_gap, "on")
        self.assertEqual(b._vye_folded, [2, 5, 7, 9])        # tabs 1-4, the current one (2) too
        self.assertEqual(self.gap_rows(grid), [2, 5, 7, 9])
        self.assertEqual(str(self.Line(grid[4])), "x" * 31)  # its folder line stays
        self.assertIsNone(getattr(sys.modules["kitty.tab_bar"], "_vye_gap_after", None))
        # its kept two-line title was dropped for the second layout, and the three-line one kept
        cache = sys.modules["kitty.tab_bar"].title_cache
        self.assertEqual(sorted((k[1].tab_id, v) for k, v in cache.items()), [(1, 2), (2, 3), (3, 2), (4, 2)])
        calls.clear()                                        # the next redraw: one layout, with the gap
        self.tb._lay_out(b, orig, data, None, 0, (), {})
        self.assertEqual(calls, [2])
        self.assertEqual(b._vye_folded, [2, 5, 7, 9])

    def test_a_row_freed_later_gives_the_current_tab_its_gap(self):
        # every row taken (the quest line under "+ New tab"): no gap. kitty-quests off takes that
        # line away and nothing in the layout's key changes: the next redraw still finds the row
        rows = {"plus": 2, "gap": True}
        b, grid, data, orig, calls = self.lay_out(11, rows=rows)
        self.tb._lay_out(b, orig, data, None, 0, (), {})
        self.assertEqual((b._vye_gap, calls), ("off", [None]))
        rows["plus"] = 1
        calls.clear()
        self.tb._lay_out(b, orig, data, None, 0, (), {})
        self.assertEqual((b._vye_gap, calls), ("on", [None, 2]))
        calls.clear()                                        # then one layout a redraw again
        self.tb._lay_out(b, orig, data, None, 0, (), {})
        self.assertEqual((b._vye_gap, calls), ("on", [2]))

    def test_a_memo_from_before_a_reload_is_a_miss(self):
        # (the bar keeps its memo across a config reload; an older one had no spare-row count)
        b, grid, data, orig, calls = self.lay_out(12)
        self.tb._lay_out(b, orig, data, None, 0, (), {})
        b._vye_gap_memo = (b._vye_gap_memo[0], False)
        calls.clear()
        self.tb._lay_out(b, orig, data, None, 0, (), {})
        self.assertEqual((b._vye_gap, calls), ("on", [None, 2]))

    def test_a_gap_tried_and_not_had_is_not_tried_every_redraw(self):
        rows = {"plus": 1, "gap": False}                     # a spare row, but the gap line never comes
        b, grid, data, orig, calls = self.lay_out(12, rows=rows)
        self.tb._lay_out(b, orig, data, None, 0, (), {})
        self.assertEqual((b._vye_gap, calls), ("off", [None, 2, None]))
        calls.clear()
        self.tb._lay_out(b, orig, data, None, 0, (), {})
        self.assertEqual((b._vye_gap, calls), ("off", [None]))     # one layout: already tried
        rows.update(plus=2, gap=True)                        # the row count changed: decide again
        calls.clear()
        self.tb._lay_out(b, orig, data, None, 0, (), {})
        self.assertEqual(calls, [None, 2])

    def test_no_spare_row_no_gap_and_no_tab_hidden_for_one(self):
        b, grid, data, orig, calls = self.lay_out(10)        # every row taken: as before
        r, hidden, fit = self.tb._lay_out(b, orig, data, None, 0, (), {})
        self.assertEqual((hidden, fit, b._vye_gap), (0, True, "off"))
        self.assertEqual(len(b.tab_extents), 6)
        self.assertEqual(b._vye_folded, [2, 6, 8])
        self.assertEqual(calls, [None])
        b, grid, data, orig, calls = self.lay_out(12)        # titles of 2 lines at most: no gap possible
        b.max_tab_title_lines = 2
        self.tb._lay_out(b, orig, data, None, 0, (), {})
        self.assertIsNone(b._vye_gap)
        self.assertEqual(calls, [None])

    def test_with_kittys_blank_rows_nothing_changes(self):
        b, grid, data, orig, calls = self.lay_out(20)
        before = [list(map(list, row)) for row in grid]
        self.tb._lay_out(b, orig, data, None, 0, (), {})
        self.assertEqual(calls, [None])
        self.assertIsNone(b._vye_gap)
        self.assertIsNone(b._vye_folded)
        self.assertEqual(grid, before)
        self.assertEqual([(e.y.start, e.y.end) for e in b.tab_extents if e.tab_id == 2], [(5, 6)])

    def test_draw_title_adds_the_gap_line_for_that_tab_only(self):
        kt = sys.modules["kitty.tab_bar"]
        kt._vye_gap_after = 7
        try:
            self.assertEqual(self.tb.draw_title({"index": 3, "title": "x", "tab_id": 7}), "  3    x\n\n ")
            self.assertEqual(self.tb.draw_title({"index": 3, "title": "x", "tab_id": 8}), "  3    x")
        finally:
            kt._vye_gap_after = None

    def test_the_cat_shrinks_before_the_current_tab_loses_its_gap(self):
        """Folded, the cat on the floor leaves a row for the current tab's gap: a smaller cat, else
        none on the floor (like kitty's blank rows between tabs); and a gap already
        drawn isn't counted as a row the tabs need when kitty's blank rows would fit again."""
        R = types.SimpleNamespace

        def bar(lines, gap, on=False):
            # the search row (3 lines), tabs 1-4 (2 lines; tab 2 has its gap line when on), "+ New tab" (2)
            spans, row = [], 0
            for tab_id, n in ((-2, 3), (1, 2), (2, 3 if on else 2), (3, 2), (4, 2), (-1, 2)):
                spans.append(R(tab_id=tab_id, y=R(start=row, end=row + n - 1)))
                row += n
            return R(screen=R(lines=lines, columns=31), tab_extents=spans, tab_bar_align="start", _vye_gap=gap)
        with mock.patch.object(self.tb, "_cat_hidden", lambda: False), \
                mock.patch.object(self.tb, "_cat_possible", lambda: True), \
                mock.patch.object(self.tb, "_cell", lambda b: (10, 20)), \
                mock.patch.object(self.tb, "_cat_rows_wanted", lambda ch: [4, 3]):
            # 13 rows of entries, 5 blank rows between them for kitty: folded at 17 rows
            self.assertEqual(self.tb._cat_choose(bar(17, "off"), {}, 0), ("floor", 3))   # 13 + gap + 3
            self.assertEqual(self.tb._cat_choose(bar(17, None), {}, 0), ("floor", 4))    # no gap wanted
            # no room for both: the gap wins, as kitty's blank rows do (Nine sits small by "+ New tab")
            self.assertNotEqual(self.tb._cat_choose(bar(16, "off"), {}, 0)[0], "floor")
            self.assertEqual(self.tb._cat_choose(bar(16, None), {}, 0), ("floor", 3))    # (no gap possible)
            self.assertEqual(self.tb._cat_choose(bar(17, "on", True), {}, 0), ("floor", 3))
            # the window grew: kitty's blank rows and the cat fit (13 + 5 + 3), the gap line aside
            self.assertEqual(self.tb._cat_choose(bar(21, "on", True), {}, 0), ("floor", 0))


    def test_cards_stand_out_from_the_gaps_in_both_themes(self):
        """The tabs' colour against the sidebar's (the gaps): enough to read as cards (the light
        theme's was 1.14:1, too faint), with the tabs' text still 4.5:1 on them."""
        for name in ("cosmic-dark.conf", "cosmic-light.conf", "dark-theme.auto.conf", "light-theme.auto.conf"):
            conf = {}
            with open(os.path.join(HERE, "..", "config", name), encoding="utf-8") as f:
                for line in f:
                    k, _, v = line.partition(" ")
                    if v.strip().startswith("#"):
                        conf[k] = tuple(int(v.strip()[i:i + 2], 16) for i in (1, 3, 5))
            card, side = conf["inactive_tab_background"], conf["tab_bar_background"]
            self.assertGreaterEqual(self.tb._contrast(card, side), 1.2, name)
            self.assertGreaterEqual(self.tb._contrast(conf["inactive_tab_foreground"], card), 4.5, name)


class TabTooltip(TabBarCase):
    """kitty 0.51 reports no pointer moves over the sidebar, so a right-click on a tab explains its
    marks instead of a hover tooltip."""
    def info(self, **k):
        d = {"number": 7, "icon": "⚠", "kind": "blocked", "extra": "", "agent": "✳", "bell": False,
             "folder": "code/api", "branch": "fix-parser", "took": "3m"}
        d.update(k)
        return d

    def test_says_what_each_mark_means_in_plain_words(self):
        words = dict(self.tb._tip_lines(self.info()))
        self.assertEqual(words["7"], "tab number: Alt+7 jumps here")
        self.assertEqual(words["⚠"], "needs you: Claude is waiting for your answer")
        self.assertEqual(words["✳"], "Claude runs here")
        self.assertEqual(words["⌥"], "git branch fix-parser (not main)")
        self.assertEqual(words["3m"], "how long it has been waiting")
        self.assertEqual(words[""], "code/api: its folder")

    def test_only_the_marks_the_tab_has(self):
        marks = [m for m, _ in self.tb._tip_lines(self.info(icon="◐", kind="working", agent="", branch="",
                                                              took="", number=12))]
        self.assertEqual(marks, ["12", "◐", ""])
        words = dict(self.tb._tip_lines(self.info(icon="◐", kind="working", agent="π", branch="")))
        self.assertEqual(words["◐"], "working: omp is busy")
        self.assertEqual(dict(self.tb._tip_lines(self.info(icon="•", kind="", agent=""))).get("•"),
                         "new output since you last looked")

    def test_lines_fit_the_sidebar(self):
        for width in (12, 20, 30):
            for row in self.tb._tip_rows(self.info(folder="a-very-long-client-name/inner-project"), width):
                self.assertLessEqual(self.tb._cells(row), width, (width, row))

    def test_readable_in_both_themes(self):
        for theme in (self.tb.THEME_FALLBACK, LIGHT_THEME):
            with mock.patch.object(self.tb, "_theme", lambda t=theme: dict(t)):
                for sgr in self.tb._tip_colours():
                    bg, fg = rgb_pairs(sgr)
                    self.assertGreaterEqual(self.tb._contrast(fg, bg), 4.5)

    def test_right_click_shows_it_and_any_click_or_key_hides_it(self):
        fdt = sys.modules["kitty.fast_data_types"]
        fdt.GLFW_MOUSE_BUTTON_LEFT, fdt.GLFW_MOUSE_BUTTON_RIGHT, fdt.GLFW_PRESS, fdt.GLFW_RELEASE = 0, 1, 1, 0
        a, b = FakeTab(), FakeTab()
        tm = self.window(a, b)
        R = types.SimpleNamespace
        tm.tab_bar = R(window_geometry=R(left=0, right=310, top=0, bottom=400), cell_width=10, cell_height=20,
                       tab_extents=[R(tab_id=a.id, y=R(start=0, end=1)), R(tab_id=b.id, y=R(start=2, end=3))])
        self.assertTrue(self.tb._sidebar_click(tm, 50, 45, 1, 1))       # right press on tab b: ours
        self.assertEqual(self.tb._tip.get("tab"), b.id)
        self.assertTrue(self.tb._sidebar_click(tm, 50, 45, 1, 0))       # and its release
        self.assertFalse(self.tb._sidebar_click(tm, 50, 5, 0, 1))       # a left press on a tab: kitty's
        self.assertEqual(self.tb._tip, {})
        self.tb._sidebar_click(tm, 50, 45, 1, 1)
        self.tb._field_key(None, None, None)                             # any key
        self.assertEqual(self.tb._tip, {})
        # a click on the tooltip itself only closes it: the tab drawn under it isn't clicked
        self.tb._sidebar_click(tm, 50, 5, 1, 1)
        self.tb._sidebar_click(tm, 50, 5, 1, 0)
        self.tb._tip["rows"] = (2, 9)
        self.assertTrue(self.tb._sidebar_click(tm, 50, 65, 0, 1))
        self.assertEqual(self.tb._tip, {})
        self.assertTrue(self.tb._sidebar_click(tm, 50, 65, 0, 0))

    def test_tip_txt_is_written_by_the_timer_not_while_drawing(self):
        a = FakeTab()
        tm = self.window(a)
        R = types.SimpleNamespace
        drawn = []
        screen = R(columns=31, lines=40, cursor=R(x=0, y=0, reset_display_attrs=lambda: None))
        bar = R(os_window_id=1, screen=screen, tab_extents=[R(tab_id=a.id, y=R(start=0, end=1))])
        sys.modules["kitty.tab_bar"].draw_attributed_string = lambda text, s: drawn.append(text)
        self.boss.active_tab_manager = tm
        self.tb._shown_marks[a.id] = {"number": 1, "icon": "", "kind": "", "folder": "w/x"}
        self.tb._tip.update(os=1, tab=a.id, at=time.monotonic())
        path = os.path.join(self.tmp.name, "state", "tip.txt")
        with mock.patch.object(self.tb, "_write_atomic") as write:
            self.tb._tip_draw(bar)
            self.assertTrue(drawn)
            write.assert_not_called()                                      # no file I/O in a redraw
        self.tb._tip_tick(time.monotonic())
        with open(path) as f:
            self.assertTrue(f.read().startswith("tab: 1\n"))
        self.tb._tip_hide()
        self.tb._tip_tick(time.monotonic())
        with open(path) as f:
            self.assertEqual(f.read(), "tab: none\n")


class TabColour(TabBarCase):
    """A colour you give a tab from its right-click tooltip: a stripe, its number, and a kitty window
    variable that a restart brings back."""
    def coloured(self, tab, name=None):
        for w in tab.windows:
            w.user_vars = {} if name is None else {self.tb.TINT_VAR: name}
            w.set_user_var = lambda k, v, w=w: w.user_vars.pop(k, None) if v is None else w.user_vars.__setitem__(k, v)
        return tab

    def strip(self, s):
        import re
        return re.sub(r"<[^>]*>|\x1b\[[0-9;]*m", "", s)

    def draw(self, tab, index=2):
        acc = types.SimpleNamespace(program_status="", last_focused_progress_percent="", active_wd="/w/proj")
        return self.tb._draw_title({"fmt": Fmt(), "tab": acc, "tab_id": tab.id, "index": index, "title": "notes",
                                    "max_title_length": 30, "activity_symbol": "", "bell_symbol": ""})

    def test_every_colour_reads_in_both_themes(self):
        for theme in (self.tb.THEME_FALLBACK, LIGHT_THEME):
            with mock.patch.object(self.tb, "_theme", lambda t=theme: dict(t)):
                shades = [self.tb._tint_rgb(n) for n in self.tb.TINTS]
                for rgb in shades:
                    self.assertGreaterEqual(self.tb._contrast(rgb, theme["inactive_tab_background"]), 4.5)
                self.assertEqual(len(set(shades)), len(shades))

    def test_stripe_on_both_lines_same_width_and_current_tab_keeps_its_accent(self):
        a, b = self.coloured(FakeTab()), self.coloured(FakeTab())
        self.window(a, b, active=0)
        for tab in (a, b):
            plain = [self.strip(x) for x in self.draw(tab).split("\n")]
            self.tb._tint_set(tab.id, "blue")
            out = self.draw(tab)
            lines = [self.strip(x) for x in out.split("\n")]
            self.assertEqual([x[:1] for x in lines], ["▌", "▌"])
            self.assertEqual([x[1:] for x in lines], [x[1:] for x in plain])     # nothing moves
            self.assertEqual("<bgtab>" in out, tab is a)                          # the accent is put back
            self.tb._tint_set(tab.id, "")
            self.assertEqual([self.strip(x) for x in self.draw(tab).split("\n")], plain)
            self.assertNotIn(self.tb.TINT_VAR, tab.windows[0].user_vars)

    def test_a_restored_tab_takes_its_windows_colour_and_new_panes_follow(self):
        a = self.coloured(FakeTab(FakeWindow(), FakeWindow()), "green")
        self.assertEqual(self.tb._tint_of(a), "green")
        moved_in = self.coloured(FakeTab(), "red").windows[0]
        a.windows.append(moved_in)                                # the tab decides, not the pane
        self.assertEqual(self.tb._tint_of(a), "green")
        self.assertEqual(moved_in.user_vars[self.tb.TINT_VAR], "green")

    def test_only_known_names_count(self):
        a = self.coloured(FakeTab(), "red --hold evil")
        self.window(a)
        self.assertEqual(self.tb._tint_of(a), "")
        self.assertEqual(a.windows[0].user_vars, {})
        self.tb._tint_set(a.id, "beige")
        self.assertEqual(self.tb._tint_of(a), "")

    def test_picker_fits_every_width(self):
        for width in (12, 20, 30):
            rows = self.tb._tint_rows(width, "teal")
            for r in rows:
                self.assertEqual(sum(self.tb._cells(x[1]) for x in r), width)
            names = [x[2] for r in rows for x in r if x[2] is not None]
            self.assertEqual(names, list(self.tb.TINTS) + [""])
            self.assertEqual([x[2] for r in rows for x in r if "✓" in x[1]], ["teal"])

    def test_the_tooltip_ends_with_the_way_out_and_never_leaves_half_a_tab(self):
        a, b = FakeTab(), FakeTab()
        tm = self.window(a, b)
        R = types.SimpleNamespace
        drawn = []
        screen = R(columns=31, lines=40, cursor=R(x=0, y=0, reset_display_attrs=lambda: None))
        bar = R(os_window_id=1, screen=screen, tab_extents=[R(tab_id=a.id, y=R(start=4, end=5))])
        sys.modules["kitty.tab_bar"].draw_attributed_string = lambda text, s: drawn.append(text)
        self.boss.active_tab_manager = tm
        self.tb._shown_marks[a.id] = {"number": 1, "folder": "w/x"}
        self.tb._tip_show(tm, a.id)
        self.tb._tip_draw(bar)
        top, last = self.tb._tip["rows"]
        self.assertEqual(top, 6)                                   # right under its tab
        said = [re.sub(r"\x1b\[[0-9;:]*m", "", d).strip() for d in drawn]
        self.assertEqual(said[-1], "click anywhere to close")       # after the colours, not between
        self.assertIn("●", said[-2])
        self.assertTrue(said[-3].startswith("Colour"))
        paper = self.tb._tip_colours()[0]
        self.assertTrue(drawn[-3].startswith(paper))               # the label is the tooltip's, the dots the tabs'
        self.assertFalse(drawn[-2].startswith(paper))
        # a tab it would cover the first line of is covered whole, below and above
        for cut, rows in ((R(start=last, end=last + 1), (top, last + 1)), (R(start=last - 1, end=last), (top, last)),
                          (R(start=last + 1, end=last + 2), (top, last))):
            bar.tab_extents = [R(tab_id=a.id, y=R(start=4, end=5)), R(tab_id=b.id, y=cut)]
            drawn.clear()
            self.tb._tip_draw(bar)
            self.assertEqual(self.tb._tip["rows"], rows, cut)
            self.assertEqual(len(drawn), rows[1] - rows[0] + 1)
            row = next(s for s in self.tb._tip["spots"] if s[3] == "green")[0]
            self.assertIn("●", re.sub(r"\x1b\[[0-9;:]*m", "", drawn[row - rows[0]]))     # the dots are where it says
        tall = last - top + 1
        bar.tab_extents = [R(tab_id=a.id, y=R(start=30, end=31)), R(tab_id=b.id, y=R(start=29 - tall, end=30 - tall))]
        bar.screen.lines = 33                                      # no room below: above, and over all of b
        drawn.clear()
        self.tb._tip_draw(bar)
        self.assertEqual(self.tb._tip["rows"], (29 - tall, 29))
        row = next(s for s in self.tb._tip["spots"] if s[3] == "green")[0]
        self.assertIn("●", re.sub(r"\x1b\[[0-9;:]*m", "", drawn[row - (29 - tall)]))

    def test_click_a_dot(self):
        fdt = sys.modules["kitty.fast_data_types"]
        fdt.GLFW_MOUSE_BUTTON_LEFT, fdt.GLFW_MOUSE_BUTTON_RIGHT, fdt.GLFW_PRESS, fdt.GLFW_RELEASE = 0, 1, 1, 0
        a = self.coloured(FakeTab())
        tm = self.window(a)
        R = types.SimpleNamespace
        tm.tab_bar = R(window_geometry=R(left=0, right=310, top=0, bottom=800), cell_width=10, cell_height=20,
                       os_window_id=1, tab_extents=[R(tab_id=a.id, y=R(start=0, end=1))],
                       screen=R(columns=31, lines=40, cursor=R(x=0, y=0, reset_display_attrs=lambda: None)))
        sys.modules["kitty.tab_bar"].draw_attributed_string = lambda text, s: None
        self.boss.active_tab_manager = tm
        click = lambda x, y, act: self.tb._sidebar_click(tm, x, y, 0, act)

        def spot(name):
            self.tb._shown_marks[a.id] = {"number": 1, "folder": "w/x"}
            self.tb._tip_show(tm, a.id)
            self.tb._tip_draw(tm.tab_bar)
            row, c0, _, _ = next(s for s in self.tb._tip["spots"] if s[3] == name)
            return c0 * 10 + 15, row * 20 + 10
        x, y = spot("green")
        self.assertTrue(click(x, y, 1))
        self.assertTrue(self.tb._tip)                              # still open until the release
        self.assertTrue(click(x, y, 0))
        self.assertEqual((self.tb._tint_of(a), self.tb._tip), ("green", {}))
        x, y = spot("red")
        click(x, y, 1)
        self.assertTrue(click(x + 30, y, 0))                       # let go on another dot: nothing changes
        self.assertEqual((self.tb._tint_of(a), self.tb._tip), ("green", {}))
        x, y = spot("")
        click(x, y, 1), click(x, y, 0)
        self.assertEqual(self.tb._tint_of(a), "")


class DragCard(TabBarCase):
    def test_a_coloured_tabs_card_has_its_number_and_no_stripe(self):
        tabs = sys.modules["kitty.tabs"]
        tabs.apply_title_template = lambda: "\x1b[31m▌\x1b[39m 2 notes\n\x1b[31m▌\x1b[39m  code/webapp   12m"
        sys.modules["kitty.tab_bar"].TabBar = getattr(sys.modules["kitty.tab_bar"], "TabBar", type("TabBar", (), {}))
        for name in [n for n in dir(self.tb) if n.startswith("_patch") and "drag" in n]:
            getattr(self.tb, name)()
        self.assertEqual(tabs.apply_title_template(), "2  notes")
        self.assertEqual(self.tb._drag_lines, ["2", "notes", "code/webapp"])


class History(TabBarCase):
    """kitty-away's history: off unless history-on exists, tab names only, and when you were away."""
    def setUp(self):
        super().setUp()
        self.path = os.path.join(self.tmp.name, "state", "history.tsv")
        self.switch = os.path.join(self.tmp.name, "history-on")
        for name, value in (("HISTORY_ON", self.switch),):
            p = mock.patch.object(self.tb, name, value)
            p.start()
            self.addCleanup(p.stop)

    def lines(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                rows = [x.rstrip("\n").split("\t") for x in f]
            self.assertTrue(all(len(r) == 5 for r in rows), rows)
            return [[r[1]] + r[3:] for r in rows]
        except FileNotFoundError:
            return None

    def test_off_writes_nothing(self):
        a = FakeTab(FakeWindow("working"))
        self.window(a)
        self.tb._tick()
        a.windows[0].program_status.state = "blocked"
        self.tb._tick()
        self.tb._hist["seen"] = 1.0
        self.tb._history_active()
        self.tb._tick()
        self.assertIsNone(self.lines())

    def test_what_happened_to_each_tab(self):
        open(self.switch, "w").close()
        a, b = FakeTab(FakeWindow("working")), FakeTab(FakeWindow("working"))
        a.name, b.name = "Fix\tthe \x1b[31mlogin", "Deploy"
        tm = self.window(a, b)
        self.tb._tick()
        for state in ("blocked", "working", "done"):
            a.windows[0].program_status.state = state
            self.tb._tick()
        b.windows[0].program_status.state = "error"
        self.tb._tick()
        b.windows[0].program_status.state = "blocked"
        self.tb._tick()
        tm.tabs.remove(b)
        self.tb._tick()
        x, y = str(a.windows[0].id), str(b.windows[0].id)
        self.assertEqual(self.lines(), [
            ["waits", x, "Fix the [31mlogin"], ["answered", x, ""], ["done", x, "Fix the [31mlogin"],
            ["failed", y, "Deploy"], ["waits", y, "Deploy"], ["closed", y, ""]])
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_a_command_line_is_cut_short_even_with_full_commands(self):
        a = FakeTab()
        w = a.windows[0]
        w.title = w.last_cmd_cmdline = "npm run deploy --token=hunter2"
        self.window(a)
        with mock.patch.dict(self.tb._full, on=True):
            name = self.tb._history_name(a)
        self.assertTrue(name.startswith("npm run deploy"), name)
        self.assertNotIn("hunter2", name)

    def test_a_plain_command_is_named_by_its_program_never_its_title(self):
        a = FakeTab()
        w = a.windows[0]
        w.title, w.last_cmd_cmdline = "box: mysql -phunter2 customers", "ssh box"      # a remote shell set it
        self.assertEqual(self.tb._history_command(a, w), "ssh")
        self.assertNotIn("hunter2", self.tb._history_command(a, w))
        w.last_cmd_cmdline = "TOKEN=hunter2 npm run build --key=hunter2"
        self.assertEqual(self.tb._history_command(a, w), "npm run build")
        with mock.patch.object(self.tb, "_ct", None):
            for f in (self.tb._history_command, self.tb._history_name):
                self.assertNotIn("hunter2", f(a, w))

    def test_each_pane_has_its_own_command_and_result(self):
        open(self.switch, "w").close()
        a = FakeTab(FakeWindow(), FakeWindow())
        build, idle = a.windows
        build.last_cmd_cmdline, build.last_cmd_exit_status, idle.last_cmd_exit_status = "npm run build", 0, 1
        self.window(a)
        busy, clock = {build.id}, [1000.0]

        def tick(at):
            clock[0] = at
            self.tb._tick()
        with mock.patch.object(self.tb, "_plain_command_running", lambda w: w.id in busy), \
                mock.patch.object(self.tb.time, "monotonic", lambda: clock[0]):
            tick(1000)
            a.active_window = idle                                 # you click the other pane
            tick(1020)
            tick(1022)
            self.assertIsNone(self.lines())
            busy.clear()
            tick(1030)
            build.last_cmd_exit_status = 2                         # reported a moment after the end
            tick(1030.5)
            self.assertIsNone(self.lines())
            tick(1031.1)
            busy.add(build.id)                                     # "a; b": a short stop isn't an end
            tick(1040)
            busy.clear()
            tick(1050)
            busy.add(build.id)
            tick(1050.2)
            busy.clear()
            tick(1060)
            build.last_cmd_exit_status = 130                       # Ctrl+C: not worth a line
            tick(1062)
        self.assertEqual(self.lines(), [["failed", str(build.id), "npm run build"]])

    def test_commands_inside_one_ssh_session_are_one_command(self):
        self.tb._hist["on"] = True
        w = FakeWindow()
        tab, busy, group = FakeTab(w), [True], [50]
        with mock.patch.object(self.tb, "_plain_command_running", lambda w: busy[0]), \
                mock.patch.object(self.tb.os, "tcgetpgrp", lambda fd: group[0]):
            for at, line in ((0, "ssh box"), (60, "ls"), (120, "mysql -phunter2"), (180, "cat x")):
                w.last_cmd_cmdline = line                          # the shell over there reports its own
                self.tb._history_run(tab, w, False, at + 1000)
            self.assertIsNone(self.lines())
            busy[0] = False
            self.tb._history_run(tab, w, False, 1200)
            self.tb._history_run(tab, w, False, 1202)
            w.last_cmd_cmdline, busy[0] = "sleep 5; make", True    # "a; b": two groups, one command
            for at in (1300, 1330, 1360):
                group[0] += 1
                self.tb._history_run(tab, w, False, at)
            busy[0] = False
            self.tb._history_run(tab, w, False, 1370)
            self.tb._history_run(tab, w, False, 1372)
        self.assertEqual([x[0::2] for x in self.lines()], [["done", "ssh"], ["done", self.tb._ct.short_command("sleep 5; make")]])

    def test_a_full_screen_program_inside_a_command_doesnt_end_it(self):
        # ssh box, then vim over there: the editor's screen isn't the end of ssh (and ssh didn't fail)
        self.tb._hist["on"] = True
        w = FakeWindow()
        w.last_cmd_exit_status = 1                                 # (the command before ssh)
        main = [True]
        w.screen = types.SimpleNamespace(is_main_linebuf=lambda: main[0])
        tab = FakeTab(w)
        with mock.patch.object(self.tb, "_plain_command_running", lambda w: main[0]), \
                mock.patch.object(self.tb.os, "tcgetpgrp", lambda fd: 50):
            run = lambda at: self.tb._history_run(tab, w, False, at)
            w.last_cmd_cmdline = "ssh box"
            run(1000)
            run(1100)
            main[0] = False                                        # vim
            for at in (1101, 1103, 1200):
                run(at)
            self.assertIsNone(self.lines())
            main[0] = True
            run(1201)
            self.assertIsNone(self.lines())
        w.last_cmd_exit_status = 0
        with mock.patch.object(self.tb, "_plain_command_running", lambda w: False), \
                mock.patch.object(self.tb.os, "tcgetpgrp", lambda fd: 7):      # the shell is back
            self.tb._history_run(tab, w, False, 1300)
            self.tb._history_run(tab, w, False, 1302)
        self.assertEqual([x[0::2] for x in self.lines()], [["done", "ssh"]])
        # an editor seen for a moment before it took the whole screen is no job either
        main[0] = True
        with mock.patch.object(self.tb.os, "tcgetpgrp", lambda fd: 70):
            w.last_cmd_cmdline = "vim notes"
            with mock.patch.object(self.tb, "_plain_command_running", lambda w: main[0]):
                self.tb._history_run(tab, w, False, 1500)
                main[0] = False
                for at in (1500.2, 1600, 2700):
                    self.tb._history_run(tab, w, False, at)
                main[0] = True
            with mock.patch.object(self.tb, "_plain_command_running", lambda w: False):
                self.tb._history_run(tab, w, False, 2701)
                self.tb._history_run(tab, w, False, 2703)
        self.assertEqual([x[0::2] for x in self.lines()], [["done", "ssh"]])
        self.assertEqual(self.tb._hist["runs"], {})
        # but a command that only shows a full screen for a moment as it starts keeps its start time
        with mock.patch.object(self.tb.os, "tcgetpgrp", lambda fd: 80):
            w.last_cmd_cmdline = "make world"
            with mock.patch.object(self.tb, "_plain_command_running", lambda w: main[0]):
                for at, on_main in ((1800, True), (1802, False), (1802.2, True), (1806, True), (1815, True)):
                    main[0] = on_main
                    self.tb._history_run(tab, w, False, at)
            with mock.patch.object(self.tb, "_plain_command_running", lambda w: False):
                self.tb._history_run(tab, w, False, 1816)
                self.tb._history_run(tab, w, False, 1818)
        self.assertEqual([x[0::2] for x in self.lines()], [["done", "ssh"], ["done", "make world"]])
        # a full-screen program started at the prompt (an editor) is no job, as before
        main[0] = False
        with mock.patch.object(self.tb, "_plain_command_running", lambda w: False), \
                mock.patch.object(self.tb.os, "tcgetpgrp", lambda fd: 60):
            self.tb._history_run(tab, w, False, 2000)
            self.tb._history_run(tab, w, False, 2100)
        self.assertEqual(self.tb._hist["runs"], {})

    def test_a_program_that_renamed_itself_is_noted_by_its_first_word_only(self):
        # no command line from the shell, and the program wrote its arguments into its own name
        w = FakeWindow()
        tab = FakeTab(w)
        for name, want in (("tool deploy --api-key SECRET", "tool"), ("/opt/x/tool --key=1", "tool"), ("htop", "htop"),
                           ("--key=SECRET", "a command"), ("", "a command")):
            with mock.patch.object(self.tb, "_foreground_name", lambda w: name):
                self.assertEqual(self.tb._history_command(tab, w), want, name)

    def test_a_kitty_under_another_name_still_runs(self):
        self.assertFalse(self.tb._kitty_runs(1))                   # running, but no kitty
        if sys.platform.startswith("linux"):
            # x-terminal-emulator -> kitty: the name differs, the program is ours
            with mock.patch.object(self.tb.os.path, "samefile", lambda a, b: True):
                self.assertTrue(self.tb._kitty_runs(1))
        self.assertFalse(self.tb._kitty_runs(999999999))

    def test_a_clock_set_back_doesnt_hide_a_break(self):
        open(self.switch, "w").close()
        self.tb._history_tick()
        now = time.time()
        os.utime(self.tb._history_file("seen"), (now + 3000, now + 3000))      # noted before the clock went back
        self.tb._hist["seen"] = now - 1000
        self.tb._history_active()
        self.tb._history_tick()
        self.assertEqual([r[0] for r in self.lines() or []], ["back"])
        self.assertLess(os.stat(self.tb._history_file("seen")).st_mtime, now + 5)   # and it's put right

    def test_a_config_reload_keeps_the_running_command(self):
        open(self.switch, "w").close()
        self.tb._history_tick()
        w = FakeWindow()
        w.last_cmd_cmdline, w.last_cmd_exit_status = "make", 0
        tab = FakeTab(w)
        with mock.patch.object(self.tb, "_plain_command_running", lambda w: True):
            self.tb._history_run(tab, w, False, 100)
        self.tb._hist = {"on": False, "seen": None, "back": None, "saved": 0.0, "runs": {}, "unsaved": []}      # (a new module's)
        self.tb._history_tick()
        with mock.patch.object(self.tb, "_plain_command_running", lambda w: False):
            self.tb._history_run(tab, w, False, 130)
            self.tb._history_run(tab, w, False, 132)
        self.assertEqual([x[0::2] for x in self.lines()], [["done", "make"]])
        os.unlink(self.switch)
        self.tb._history_tick()
        self.assertEqual(self.tb._hist["runs"], {})

    def test_switched_off_just_before_a_config_reload_forgets_it_all(self):
        new = {"on": False, "seen": None, "back": None, "saved": 0.0, "runs": {}, "unsaved": []}
        open(self.switch, "w").close()
        self.tb._history_tick()
        self.tb._history_add("done", 1, "x")
        self.tb._hist["runs"][5] = {"name": "old"}
        self.tb._hist["unsaved"].append("old\n")
        os.unlink(self.switch)
        self.tb._hist = dict(new, runs={}, unsaved=[])             # the reload, before the timer saw the switch
        self.tb._history_tick()
        self.assertIsNone(self.lines())
        open(self.switch, "w").close()
        self.tb._history_tick()
        self.assertEqual((self.tb._hist["runs"], self.tb._hist["unsaved"]), ({}, []))

    def test_two_kittys_never_write_at_once(self):
        import fcntl
        open(self.switch, "w").close()
        self.tb._history_tick()
        other = os.open(self.tb.QUEST_DIR, os.O_RDONLY)
        try:
            fcntl.flock(other, fcntl.LOCK_EX)
            self.tb._history_add("done", 1, "a")                   # (returns at once)
            self.tb._history_add("done", 2, "b")
            self.assertIsNone(self.lines())
        finally:
            os.close(other)
        self.tb._history_tick()
        self.assertEqual(self.lines(), [["done", "1", "a"], ["done", "2", "b"]])

    def test_only_an_ended_kittys_waits_are_over(self):
        with open(self.path, "w") as f:
            f.write(f"1\twaits\t{os.getppid()}\t1\tx\n1\twaits\t999999999\t1\tx\n1\twaits\t77\t1\tx\njunk\n")
        open(self.switch, "w").close()
        real = self.tb._kitty_runs
        with mock.patch.object(self.tb.os.path, "samefile", lambda a, b: False):
            self.assertFalse(real(os.getppid()))                   # running, but no kitty: a number used again
        with mock.patch.object(self.tb, "_kitty_runs", lambda pid: pid == 77 or real(pid)), \
                mock.patch.object(self.tb.os.path, "samefile", lambda a, b: False):     # (the tests' parent may be a python too)
            self.tb._history_tick()
        with open(self.path) as f:
            self.assertEqual([x.split("\t")[1:3] for x in f][4:], [["gone", str(os.getppid())], ["gone", "999999999"]])

    def test_an_ended_kitty_is_gone_from_when_it_last_ran_not_from_now(self):
        # a tab waits, the computer is switched off for the night: it waited until then, not until morning
        now = time.time()
        with open(self.path, "w") as f:
            f.write(f"{int(now) - 50000}\twaits\t999999999\t1\tx\n")
        alive = self.tb._history_file("alive")
        open(alive, "w").close()
        os.utime(alive, (now - 40000, now - 40000))
        open(self.switch, "w").close()
        self.tb._history_tick()
        with open(self.path) as f:
            rows = [x.split("\t") for x in f]
        self.assertEqual(rows[-1][1:3], ["gone", "999999999"])
        self.assertAlmostEqual(int(rows[-1][0]), now - 40000, delta=2)
        self.assertGreater(os.stat(alive).st_mtime, now - 5)           # and this kitty says it runs
        # once is enough: the next kitty, or the next time you come back, adds no second line
        self.tb._history_gone()
        self.tb._history_tick()
        self.assertEqual(sum(r == ["gone", "0", ""] for r in self.lines()), 1)

    def test_a_kitty_that_wrote_after_that_is_gone_from_its_last_line(self):
        now = time.time()
        with open(self.path, "w") as f:
            f.write(f"{int(now) - 300}\twaits\t999999999\t1\tx\n")
        alive = self.tb._history_file("alive")
        open(alive, "w").close()
        os.utime(alive, (now - 40000, now - 40000))                    # (another kitty's, long before)
        open(self.switch, "w").close()
        self.tb._history_tick()
        with open(self.path) as f:
            self.assertEqual(int(f.readlines()[-1].split("\t")[0]), int(now) - 300)

    def test_another_kitty_that_ended_while_you_were_away_is_gone_when_you_are_back(self):
        open(self.switch, "w").close()
        self.tb._history_tick()
        with open(self.path, "a") as f:
            f.write(f"{int(time.time()) - 900}\twaits\t999999999\t1\tx\n")
        left = time.time() - 1000
        os.utime(self.tb._history_file("seen"), (left, left))
        self.tb._hist["seen"] = left
        self.tb._history_active()
        self.tb._history_tick()
        self.assertEqual([r[0] for r in self.lines()], ["waits", "gone", "back"])
        with open(self.path) as f:
            self.assertEqual(f.readlines()[1].split("\t")[2], "999999999")

    def test_coming_back_never_ends_this_kittys_own_waits(self):
        # a tab here still waits as you come back: "still waiting", not over
        open(self.switch, "w").close()
        self.tb._history_tick()
        self.tb._history_add("waits", 3, "Fix login")
        left = time.time() - 1000
        os.utime(self.tb._history_file("seen"), (left, left))
        self.tb._hist["seen"] = left
        self.tb._history_active()
        self.tb._history_tick()
        self.assertEqual([r[0] for r in self.lines()], ["waits", "back"])
        self.tb._hist["seen"] = time.time() - 1000                 # a second break, still not answered
        os.utime(self.tb._history_file("seen"), (left, left))
        self.tb._history_active()
        self.tb._history_tick()
        self.tb._history_tick()
        self.assertEqual([r[0] for r in self.lines()], ["waits", "back", "back"])
        self.tb._history_gone(starting=True)                       # a new kitty with this one's number: then it is
        self.tb._history_tick()
        self.assertEqual([r[0] for r in self.lines()], ["waits", "back", "back", "gone"])

    def test_the_alive_mark_is_written_right_after_the_computer_starts(self):
        with mock.patch.object(self.tb.time, "monotonic", lambda: 30.0):     # (that clock counts from the start)
            open(self.switch, "w").close()
            self.tb._history_tick()
        self.assertTrue(os.path.exists(self.tb._history_file("alive")))

    def test_an_ended_kitty_is_gone_no_earlier_than_you_were_last_seen(self):
        now = time.time()
        with open(self.path, "w") as f:
            f.write(f"{int(now) - 5000}\twaits\t999999999\t1\tx\n")
        for end, age in (("alive", 1050), ("seen", 1000)):             # (each is brought up to date on its own beat)
            open(self.tb._history_file(end), "w").close()
            os.utime(self.tb._history_file(end), (now - age, now - age))
        open(self.switch, "w").close()
        self.tb._history_tick()
        with open(self.path) as f:
            self.assertAlmostEqual(int(f.readlines()[-1].split("\t")[0]), now - 1000, delta=2)

    def test_off_deletes_the_alive_mark_too(self):
        open(self.switch, "w").close()
        self.tb._history_tick()
        self.assertTrue(os.path.exists(self.tb._history_file("alive")))
        os.unlink(self.switch)
        self.tb._history_tick()
        self.assertFalse(os.path.exists(self.tb._history_file("alive")))
        open(self.switch, "w").close()                             # on again within the minute
        self.tb._history_tick()
        self.assertTrue(os.path.exists(self.tb._history_file("alive")))

    def test_a_command_typed_ahead_keeps_the_first_ones_result(self):
        for gap in (0.3, 0):                                       # the prompt between them seen, or too quick
            with self.subTest(gap=gap):
                self.tb._hist["on"] = True
                w = FakeWindow()
                tab, busy, group = FakeTab(w), [True], [50]
                w.last_cmd_cmdline, w.last_cmd_exit_status = "ls", 0                # (the one before it)
                with mock.patch.object(self.tb, "_plain_command_running", lambda w: busy[0]), \
                        mock.patch.object(self.tb.os, "tcgetpgrp", lambda fd: group[0]):
                    run = lambda at: self.tb._history_run(tab, w, False, at)
                    run(100)
                    w.last_cmd_cmdline = "make test"               # reported a moment after the start
                    run(100.2)
                    run(120)
                    w.last_cmd_exit_status = 2
                    if gap:
                        busy[0] = False
                        run(120.1)
                        busy[0] = True
                    group[0] = 51
                    run(120.1 + gap)                               # (its line comes a moment later)
                    w.last_cmd_cmdline = "git push"
                    run(120.3 + gap)
                    run(140)
                    w.last_cmd_exit_status, busy[0] = 0, False
                    run(141)
                    run(143)
                self.assertEqual([x[0::2] for x in self.lines()[-2:]], [["failed", "make test"], ["done", "git push"]])

    def test_a_restart_or_another_kitty_keeps_when_you_left(self):
        open(self.switch, "w").close()
        seen, now = self.tb._history_file("seen"), time.time()
        open(seen, "w").close()
        os.utime(seen, (now - 5000, now - 5000))
        self.tb._history_tick()                                    # a new kitty, while you're away
        self.tb._history_active()
        self.tb._history_tick()
        self.assertEqual(self.lines(), [["back", str(int(now - 5000)), ""]])
        self.tb._hist["seen"] = now - 5000
        os.utime(seen, (now - 60, now - 60))                       # you typed in the other kitty a minute ago
        self.tb._history_active()
        self.tb._history_tick()
        self.assertEqual(len(self.lines()), 1)

    def test_back_after_a_break(self):
        open(self.switch, "w").close()
        self.window(FakeTab())
        self.tb._tick()
        self.tb._history_active()                                  # just typing: no break
        self.tb._tick()
        self.assertIsNone(self.lines())
        os.unlink(self.tb._history_file("seen"))
        left = time.time() - self.tb.AWAY_MIN - 5
        self.tb._hist["seen"] = left
        self.tb._history_active()
        self.tb._history_active()
        self.tb._tick()
        self.assertEqual(self.lines(), [["back", str(int(left)), ""]])

    def test_turning_it_off_deletes_it(self):
        open(self.switch, "w").close()
        self.tb._history_tick()
        self.tb._history_add("done", 1, "x")
        self.assertTrue(self.lines())
        os.unlink(self.switch)
        self.tb._history_tick()
        self.assertEqual([f for f in os.listdir(os.path.dirname(self.path)) if f.startswith("history")], [])

    def test_stays_small(self):
        open(self.switch, "w").close()
        self.tb._history_tick()
        with mock.patch.object(self.tb, "HISTORY_MAX", 2000):
            for i in range(300):
                self.tb._history_add("done", i, "name")
        self.assertLess(os.path.getsize(self.path), 2100)
        self.assertEqual(self.lines()[-1], ["done", "299", "name"])


class NarrowSidebar(TabBarCase):
    """A small window or a big font makes kitty's sidebar narrower (at most a third of the window):
    the search row, its buttons, "+ New tab" and the × follow the real width."""
    def test_search_row_fits_every_width_and_keeps_its_buttons(self):
        for waiting in (0, 1, 12):
            for width in range(5, 41):          # kitty's sidebar is 6+ columns: 5+ cells a line
                text, cols = self.tb._row_layout(width, waiting)
                row = self.tb._visible(text)
                where = (width, waiting, row)
                self.assertEqual(self.tb._cells(row), width, where)
                self.assertEqual(row[width - 2], "+", where)          # + in the × column
                self.assertNotIn("…", row, where)                     # words are left out, never cut
                self.assertRegex(row, r"^ *((Search tabs|Search|Find) +)?(⚠\d+ +)?(⚙ +)?\+ ?$", where)
                if width >= 16 and waiting:
                    self.assertIn(f"⚠{waiting}", row, where)
                if width >= 10:
                    self.assertIn("⚙", row, where)
                last = -2                                             # (a chip in column 0 starts at -1)
                for c0, c1, name in cols:
                    if c1 < c0:
                        continue                                      # no room for the field
                    self.assertGreater(c0, last, where)               # in order, never overlapping
                    last = c1
                    if name != "search":
                        self.assertEqual(row[c0 + 1], self.tb.GLYPHS[name], (name,) + where)
                self.assertEqual(cols[-1][2], "new", where)
                self.assertEqual(cols[-1][1], width, where)           # + reaches the sidebar's edge

    def test_the_voice_button_fits_every_width_and_stays_while_it_listens(self):
        for voice, glyph in (("", "●"), ("listening", "■"), ("writing", "…")):
            for waiting in (0, 12):
                for width in range(5, 41):
                    text, cols = self.tb._row_layout(width, waiting, voice=voice)
                    row = self.tb._visible(text)
                    where = (voice, width, waiting, row)
                    self.assertEqual(self.tb._cells(row), width, where)
                    self.assertEqual(row[width - 2], "+", where)
                    at = {n: c0 + 1 for c0, _c1, n in cols}
                    if "voice" in at:
                        self.assertEqual(row[at["voice"]], glyph, where)
                    if width >= (16 if voice == "" else 8):
                        self.assertIn("voice", at, where)            # it closes the microphone: it stays
                    if width >= 10 and not voice:
                        self.assertIn("settings", at, where)
        self.assertIn("Listening…", self.tb._visible(self.tb._row_layout(30, 0, voice="listening")[0]))
        self.assertNotIn("voice", [n for *_, n in self.tb._row_layout(30, 2)[1]])      # off: as before

    def test_the_voice_button_follows_the_switch_and_voice_py(self):
        tm = self.window(FakeTab())
        self.tb._tick()
        self.assertIsNone(self.tb._voice["shown"])
        open(self.kitty_path("voice-on"), "w").close()
        before = tm.dirty
        self.tb._tick()
        self.assertEqual(self.tb._voice["shown"], "")
        self.assertGreater(tm.dirty, before)
        self.assertIn("●", self.tb._visible(self.tb._search_row(30, 1)))
        note = os.path.join(self.tb.QUEST_DIR, "voice.txt")
        os.makedirs(self.tb.QUEST_DIR, exist_ok=True)
        with open(note, "w") as f:
            f.write("listening\n")
        self.tb._tick()
        self.assertIn("■", self.tb._visible(self.tb._search_row(30, 1)))
        os.remove(self.kitty_path("voice-on"))                       # switched off while it listens: still shown
        self.tb._tick()
        self.assertEqual(self.tb._voice["shown"], "listening")
        self.tb._voice["shown"] = None                               # and the config was reloaded meanwhile
        self.assertEqual(self.tb._voice_now(), "listening")
        old = os.stat(note).st_mtime - 60                            # voice.py died: no longer listening
        os.utime(note, (old, old))
        self.tb._tick()
        self.assertIsNone(self.tb._voice["shown"])

    def test_the_voice_key_and_button_do_the_same(self):
        with open(os.path.join(os.path.dirname(self.tb.__file__), "kitty.conf"), encoding="utf-8") as f:
            line = next(x for x in f if x.startswith("map ctrl+alt+v "))
        self.assertEqual(line.split(None, 2)[2].strip(), self.tb.ACTIONS["voice"])

    def test_shorter_words_then_smaller_chips(self):
        rows = {w: self.tb._visible(self.tb._row_layout(w, 1)[0]) for w in (30, 25, 21, 16, 12)}
        self.assertEqual(rows[30], "  Search tabs      ⚠1   ⚙   + ")
        self.assertEqual(rows[25], "  Search      ⚠1   ⚙   + ")
        self.assertEqual(rows[21], "  Find    ⚠1   ⚙   + ")
        self.assertEqual(rows[16], "  Find   ⚠1 ⚙ + ")             # 1-cell chips before no words
        self.assertEqual(rows[12], " ⚠1   ⚙   + ")                # no room for words: buttons only
        self.assertEqual(self.tb._visible(self.tb._row_layout(5, 1)[0]), "⚠1 + ")   # ⚙ goes before ⚠

    def test_full_width_layout(self):
        text, cols = self.tb._row_layout(30, 0)
        self.assertEqual(self.tb._visible(text), "  Search tabs           ⚙   + ")
        self.assertEqual(cols, [(0, 22, "search"), (23, 26, "settings"), (27, 30, "new")])
        text, cols = self.tb._row_layout(30, 2)
        self.assertEqual(cols, [(0, 17, "search"), (18, 22, "waiting"), (23, 26, "settings"), (27, 30, "new")])

    def bar(self, columns, wid=1):
        R = types.SimpleNamespace
        return R(screen=R(columns=columns, lines=40), os_window_id=wid)

    def test_line_width_is_what_kitty_gives_a_tab(self):
        # kitty: max_title_length = min(sidebar columns - 1, tab_title_max_length)
        self.assertEqual(self.tb._line_width(self.bar(31)), 30)
        self.assertEqual(self.tb._line_width(self.bar(22)), 21)
        sys.modules["kitty.fast_data_types"].get_options = lambda: types.SimpleNamespace(tab_title_max_length=40)
        self.assertEqual(self.tb._line_width(self.bar(31)), 30)
        self.assertEqual(self.tb._line_width(self.bar(50)), 40)
        sys.modules["kitty.fast_data_types"].get_options = lambda: types.SimpleNamespace(tab_title_max_length=0)
        self.assertEqual(self.tb._line_width(self.bar(50)), 49)       # no limit set: the sidebar's
        self.assertEqual(self.tb._line_width(None), self.tb.ROW_WIDTH)  # unknown: as before

    def test_own_rows_are_made_for_each_windows_sidebar(self):
        import collections
        Row = collections.namedtuple("Row", "title tab_id is_active")
        self.tb._cat["blocked"] = 1
        data = (Row("wide", -2, False), Row("tab", 5, True), Row("  +   New tab", -1, False))
        narrow = self.tb._fit_own_rows(self.bar(17, wid=1), data)
        wide = self.tb._fit_own_rows(self.bar(31, wid=2), data)
        self.assertEqual(narrow[1], data[1])
        for rows, width in ((narrow, 16), (wide, 30)):
            for r in (rows[0], rows[2]):
                for line in self.tb._visible(r.title).split("\n"):
                    self.assertLessEqual(self.tb._cells(line), width, line)
            self.assertRegex(self.tb._visible(rows[0].title), r"⚠1 +⚙ +\+ $")
        self.assertEqual(self.tb._cols_for(1)[-1], (13, 16, "new"))
        self.assertEqual(self.tb._cols_for(2)[-1], (27, 30, "new"))
        # a click on the narrow window's + is the new-tab button there, not search
        R = types.SimpleNamespace
        ext = [R(tab_id=-2, y=R(start=0, end=0))]
        bar = R(window_geometry=R(left=0, right=170, top=0, bottom=400), cell_width=10, cell_height=20,
                tab_extents=ext)
        tm = R(tab_bar=bar, active_tab=None, os_window_id=1)
        self.assertEqual(self.tb._region(tm, 145, 5), ("button", "new"))
        self.assertEqual(self.tb._region(tm, 125, 5), ("button", "settings"))
        self.assertEqual(self.tb._region(tm, 95, 5), ("button", "waiting"))
        self.assertEqual(self.tb._region(tm, 35, 5), ("button", "search"))

    def test_new_tab_label_fits(self):
        for width in range(5, 31):
            for line in self.tb._visible(self.tb._new_tab_label(width)).split("\n"):
                self.assertLessEqual(self.tb._cells(line), width, (width, line))
        self.assertTrue(self.tb._new_tab_label(16).startswith("  +"))

    def test_close_button_follows_the_title_width(self):
        a, b = FakeTab(), FakeTab()
        tm = self.window(a, b, active=0)
        d = Draw.data(self, a, 1, "my work", "/w/x")
        d["max_title_length"] = 20
        line1 = Draw.strip(self.tb.draw_title(d).split("\n")[0])
        self.assertEqual(self.tb._cells(line1), 20)
        self.assertEqual(line1.index("×"), 18)
        self.assertEqual(self.tb._buttons["close_cols"][a.id], 18)
        # the close button is found per tab: another window's current tab has its own column
        R = types.SimpleNamespace
        self.tb._buttons["close_row"] = {1: 2}
        bar = R(window_geometry=R(left=0, right=210, top=0, bottom=400), cell_width=10, cell_height=20,
                tab_extents=[R(tab_id=a.id, y=R(start=2, end=3))])
        tm.tab_bar = bar
        self.assertEqual(self.tb._region(tm, 185, 45), ("close",))
        self.assertIsNone(self.tb._region(tm, 100, 45))


class HelperCat(TabBarCase):
    """A click on the cat at the end of "+ New tab" opens the helper cat (cat-helper.py), like ⚙
    opens the settings: per kitty window, only on its first line, and not when the cat is hidden."""
    def bar(self, row=10):
        R = types.SimpleNamespace
        ext = [R(tab_id=-1, y=R(start=row, end=row + 1))]
        return R(window_geometry=R(left=0, right=310, top=0, bottom=800), cell_width=10, cell_height=20,
                 tab_extents=ext)

    def test_a_click_on_the_cat_is_the_helper(self):
        tb = self.tb
        line = tb._visible(tb._new_tab_label(30, wid=1)).split("\n")[0]
        at = line.index("=")
        self.assertEqual(tb._cat_cols_for(1), (at - 1, 30))
        tm = types.SimpleNamespace(tab_bar=self.bar(), active_tab=None, os_window_id=1)
        y = 10 * 20 + 5
        self.assertEqual(tb._region(tm, (at + 2) * 10 + 5, y), ("cat",))
        self.assertEqual(tb._region(tm, (at - 1) * 10 + 5, y), ("cat",))               # a cell before it
        self.assertIsNone(tb._region(tm, 45, y))                                       # "+ New tab": kitty's
        self.assertIsNone(tb._region(tm, (at + 2) * 10 + 5, y + 20))                   # the quest line
        # another kitty window with a narrow sidebar has the cat elsewhere (or nowhere)
        tb._new_tab_label(12, wid=2)
        self.assertIsNone(tb._cat_cols_for(2))
        self.assertIsNone(tb._region(types.SimpleNamespace(tab_bar=self.bar(), active_tab=None, os_window_id=2),
                                     (at + 2) * 10 + 5, y))
        self.assertEqual(tb._cat_cols_for(1), (at - 1, 30))

    def test_kitty_cat_off_leaves_no_click_target(self):
        open(self.kitty_path("cat-off"), "w").close()
        tb = self.tb
        tb._new_tab_label(30, wid=1)
        self.assertIsNone(tb._cat_cols_for(1))
        tm = types.SimpleNamespace(tab_bar=self.bar(), active_tab=None, os_window_id=1)
        self.assertIsNone(tb._region(tm, 255, 205))

    def test_the_click_runs_the_helper_and_earns_no_badge(self):
        tb = self.tb
        self.assertIn("cat-helper.py", tb.ACTIONS["cat"])
        self.assertIn("--type=overlay", tb.ACTIONS["cat"])
        tb._quest_action("launch", tb.ACTIONS["cat"].split()[1:])       # as if from a key: no quest
        self.assertEqual(tb._earned, {})

    def test_the_key_in_kitty_conf_runs_the_same(self):
        with open(os.path.join(HERE, "..", "config", "kitty.conf"), encoding="utf-8") as f:
            line = next(l for l in f.read().splitlines() if l.startswith("map ctrl+alt+c "))
        self.assertEqual(line.split(None, 2)[2].strip(), self.tb.ACTIONS["cat"])


class NoCuts(TabBarCase):
    """Our own lines take a shorter wording instead of a word cut in half (or cut off silently)."""
    def states(self):
        tb, now = self.tb, self.tb.time.monotonic()
        yield "quest", lambda: None
        for qid, *_ in tb.QUESTS:                                  # every quest as today's
            yield f"quest {qid}", lambda q=qid: tb._earned.update(
                {x[0]: "d" for x in tb.QUESTS if x[0] != q})
        yield "all done", lambda: tb._earned.update({x[0]: "d" for x in tb.QUESTS})
        for kind in ("badge", "rank", "mastered"):
            yield kind, lambda k=kind: tb._badge_shown.update(
                id="waiting", until=now + 5, rank=k == "rank", mastered=k == "mastered")
        yield "coach", lambda: tb._coach.update(text="Alt+3 also gets here", until=now + 5)

    def test_new_tab_and_quest_lines_never_cut_a_word(self):
        tb = self.tb
        for name, setup in self.states():
            for width in range(5, 41):
                tb._earned.clear()
                tb._badge_shown.update(id=None, until=0.0)
                tb._coach["until"] = 0.0
                setup()
                for line in tb._visible(tb._new_tab_label(width)).split("\n"):
                    self.assertLessEqual(tb._cells(line), width, (name, width, line))
                    self.assertNotIn("…", line.replace("Alt+1…9", ""), (name, width, line))

    def test_the_quest_keeps_its_key_when_the_words_dont_fit(self):
        tb = self.tb
        with mock.patch.object(tb, "_next_quest", lambda: tb.QUEST_BY_ID["scrollback"]):
            self.assertEqual(tb._visible(tb._quest_line(30)), " ★0   Ctrl+Shift+H  history")
            self.assertEqual(tb._visible(tb._quest_line(26)), " ★0   Ctrl+Shift+H history")
            self.assertEqual(tb._visible(tb._quest_line(20)), " ★0   Ctrl+Shift+H")
            self.assertEqual(tb._visible(tb._quest_line(12)), " ★0")

    def test_every_quest_hint_fits_the_usual_sidebar(self):
        for q in self.tb.QUESTS:
            self.assertLessEqual(self.tb._cells(q[2]), self.tb.ROW_WIDTH - 6, q[2])

    def test_the_cat_stays_put_and_the_words_dont_flip(self):
        tb = self.tb
        tb._cat["quiet_since"] = tb.time.monotonic() - tb.SLEEP_AFTER - 1     # dozing: z, zz, zZ, zZz
        for width in range(5, 41):
            firsts = set()
            for f in range(0, 48, 12):
                tb._frame = f
                firsts.add(tb._visible(tb._new_tab_label(width)).split("\n")[0].split("=")[0])
            self.assertEqual(len(firsts), 1, (width, firsts))


class Calm(TabBarCase):
    """One strong signal per tab: the status icon and the name; numbers, agent marks, the new-output
    dot and the branch are quiet, and still readable (text 4.5:1, icons 3:1) in both themes."""
    def test_quiet_colours_stay_above_the_limits_in_both_themes(self):
        tb = self.tb
        for t in (tb.THEME_FALLBACK, LIGHT_THEME):
            fg, bg = t["inactive_tab_foreground"], t["inactive_tab_background"]
            text, icon = tb._quiet(fg, bg, tb.QUIET_TEXT), tb._quiet(fg, bg, tb.QUIET_ICON)
            self.assertGreaterEqual(tb._contrast(text, bg), 4.5)
            self.assertGreaterEqual(tb._contrast(icon, bg), 3.0)
            self.assertLess(tb._contrast(text, bg), tb._contrast(fg, bg))     # quieter than before
            self.assertLess(tb._contrast(icon, bg), tb._contrast(text, bg))

    def test_new_output_is_a_small_quiet_dot(self):
        a, b = FakeTab(), FakeTab()
        self.window(a, b, active=0)
        d = Draw.data(self, b, 2, "notes", "/w/notes")
        d["activity_symbol"] = "● "                   # an older kitty.conf's big dot, too
        out = self.tb.draw_title(d).split("\n")[0]
        quiet = self.tb._sgr_fg(self.tb._quiet(self.tb.THEME_FALLBACK["inactive_tab_foreground"],
                                               self.tb.THEME_FALLBACK["inactive_tab_background"], self.tb.QUIET_ICON))
        self.assertIn(quiet + "• ", out)
        self.assertNotIn("●", out)

    def test_number_and_agent_mark_are_quiet_and_the_branch_is_not_coloured(self):
        a, b = FakeTab(), FakeTab()
        self.window(a, b, active=0)
        wd = Draw.repo(self, "fix-parser")
        with mock.patch.object(self.tb, "_foreground_name", lambda w: "claude"):
            line1, line2 = self.tb.draw_title(Draw.data(self, b, 2, "✳ Fix", wd)).split("\n")
        t = self.tb.THEME_FALLBACK
        fg, bg = t["inactive_tab_foreground"], t["inactive_tab_background"]
        self.assertTrue(line1.startswith(self.tb._sgr_fg(self.tb._quiet(fg, bg, self.tb.QUIET_TEXT)) + "  2 "), line1)
        self.assertIn(self.tb._sgr_fg(self.tb._quiet(fg, bg, self.tb.QUIET_ICON)) + "✳", line2)
        self.assertNotIn("<fg5>", line2)              # no magenta branch: a detail, not a signal
        self.assertIn("⌥ fix-parser", Draw.strip(line2))

    def test_the_folder_line_is_quieter_than_the_name(self):
        # the name leads; the folder, branch and time under it are in the quiet text colour (just
        # above 4.5:1), not the tab's own text colour, which in the light theme was nearly the name's
        a, b = FakeTab(), FakeTab()
        self.window(a, b, active=0)
        for theme in (self.tb.THEME_FALLBACK, LIGHT_THEME):
            fg, bg = theme["inactive_tab_foreground"], theme["inactive_tab_background"]
            quiet = self.tb._sgr_fg(self.tb._quiet(fg, bg, self.tb.QUIET_TEXT))
            with mock.patch.object(self.tb, "_theme", lambda: dict(theme)):
                line2 = self.tb.draw_title(Draw.data(self, b, 2, "✳ Fix", "/w/code/api")).split("\n")[1]
            self.assertIn(quiet + "code/api", line2)
            self.assertGreaterEqual(self.tb._contrast(self.tb._quiet(fg, bg, self.tb.QUIET_TEXT), bg), 4.5)

    def test_the_active_tab_stays_one_colour(self):
        a = FakeTab()
        self.window(a)
        out = self.tb.draw_title(Draw.data(self, a, 1, "here", "/w/x"))
        self.assertNotIn("38;2", out)


class CatColour(TabBarCase):
    def test_each_mood_has_its_colour(self):
        tb, now = self.tb, self.tb.time.monotonic()
        tb._cat.update(blocked=1, fresh_block=False)
        self.assertTrue(tb._cat_face().startswith("\x1b[33m=O.O="))           # amber, like ⚠
        tb._cat.update(blocked=0, working=True)
        self.assertTrue(tb._cat_face().startswith("\x1b[34m=^.^="))           # blue, like the spinner
        tb._cat.update(working=False, done_at=now)
        self.assertTrue(tb._cat_face().startswith("\x1b[32m=^ω^="))           # green: finished
        tb._cat.update(done_at=-99.0, error_at=now)
        self.assertTrue(tb._cat_face().startswith("\x1b[31m=>.<="))           # red: error
        tb._cat.update(error_at=-99.0, quiet_since=now - tb.SLEEP_AFTER - 61)
        self.assertTrue(tb._cat_face().startswith("\x1b[35m=-.-= zZ"))        # lavender: asleep
        tb._cat["quiet_since"] = now
        self.assertTrue(tb._cat_face().startswith("\x1b[38;5;130m=^.^="))     # idle: ginger
        self.assertEqual(tb._visible(tb._cat_face()), "=^.^=")

    def test_mood_colours_read_on_the_sidebar_in_both_themes(self):
        # cosmic-dark/light's palette, and the sidebar under the cat as measured from test-kitty shots
        dark = {1: "#c98a8a", 2: "#8fae8c", 3: "#cfae7c", 4: "#8a9cc6", 5: "#b391c1"}
        light = {1: "#a5514f", 2: "#4d7650", 3: "#80622a", 4: "#4c6699", 5: "#82609a"}
        h = lambda x: tuple(int(x[i:i + 2], 16) for i in (1, 3, 5))
        steps = (0, 95, 135, 175, 215, 255)                 # xterm's 256-colour cube (16-231)
        cube = lambda n: (steps[(n - 16) // 36], steps[(n - 16) // 6 % 6], steps[(n - 16) % 6])
        for pal, bg in ((dark, (0x26, 0x21, 0x2f)), (light, (0xee, 0xed, 0xf1))):
            for sgr in set(self.tb.CAT_COLOUR.values()) - {""}:
                if sgr.startswith("\x1b[38;5;"):
                    n = int(sgr[7:-1])
                    rgb = cube(n)
                else:
                    n = int(sgr[3])
                    rgb = h(pal[n])
                self.assertGreaterEqual(self.tb._contrast(rgb, bg), 3.0, (n, rgb))


class ConfigFolder(TabBarCase):
    def test_follows_kittys_config_folder(self):
        # a second kitty with its own config folder (dev-kitty.sh) keeps its own switches and sounds
        other = os.path.join(self.tmp.name, "dev")
        sys.modules["kitty.constants"].config_dir = other
        spec = importlib.util.spec_from_file_location("nl_tab_bar2", TAB_BAR)
        assert spec is not None and spec.loader is not None
        tb2 = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tb2)
        self.assertEqual(tb2.MUTE_FILE, os.path.join(other, "sounds-off"))
        self.assertEqual(tb2.SOUND_DIR, os.path.join(other, "sounds"))
        self.assertEqual(tb2.CAT_OFF, os.path.join(other, "cat-off"))


class RunningVersion(TabBarCase):
    def test_keeps_the_first_loaded_version_until_a_restart(self):
        import hashlib
        tb, conf = self.tb, os.path.join(self.tmp.name, ".config", "kitty")
        with open(os.path.join(conf, "tab_bar.py"), "w") as f:
            f.write("v1")
        kt = types.SimpleNamespace()                  # stands in for kitty.tab_bar in one process
        tb._record_running_version(kt)
        with open(os.path.join(conf, "tab_bar.py"), "w") as f:
            f.write("v2")                             # installed again; kitty only reloads
        tb._record_running_version(kt)
        with open(tb.RUNNING_FILE) as f:
            self.assertEqual(f.read().strip(), hashlib.sha256(b"v1").hexdigest())


class FirstUpgrade(TabBarCase):
    def test_an_older_tab_bar_already_running_counts_as_stale(self):
        tb = self.tb
        kt = types.SimpleNamespace(_vye_quest_action=lambda *a: None)   # patched by an older load
        tb._record_running_version(kt)
        with open(tb.RUNNING_FILE) as f:
            self.assertEqual(f.read().strip(), "older")


class Text(TabBarCase):
    def test_fit_cuts_with_ellipsis_and_counts_wide_chars(self):
        self.assertEqual(self.tb._fit("short", 10), "short")
        self.assertEqual(self.tb._fit("abcdefghij", 6), "abcde…")
        cut = self.tb._fit("日本語のタイトル", 7)
        self.assertLessEqual(self.tb._cells(cut), 7)
        self.assertTrue(cut.endswith("…"))

    def test_fit_start_keeps_the_end_of_a_path(self):
        self.assertEqual(self.tb._fit_start("a-very-long/inner-project", 14), "…inner-project")

    def test_tab_name(self):
        n = self.tb._tab_name
        self.assertEqual(n("~/work/beta", "/home/x/work/beta"), "beta")
        self.assertEqual(n("⠋ omp: refactor", "/w"), "omp: refactor")
        self.assertEqual(n("✳ Fix the login bug", "/w"), "Fix the login bug")
        self.assertEqual(n("π ⠋ task", "/w"), "π task")

    def test_a_bare_shell_title_shows_the_folder(self):
        # a shell without kitty's shell integration sets no title of its own: kitty names the window
        # "bash" (as kitty-relaunch's restored shells once were), and the sidebar shows the folder
        n = self.tb._tab_name
        for title in ("bash", "zsh", "-bash", "fish"):
            self.assertEqual(n(title, "/w/proj"), "proj", title)
        self.assertEqual(n("bash-scripts", "/w/proj"), "bash-scripts")
        self.assertEqual(n("✳ bash", "/w/proj"), "bash")              # Claude's title stays a title
        renamed, plain = FakeTab(), FakeTab()
        renamed.name, plain.name = "bash", ""
        self.window(renamed, plain)
        self.assertEqual(n("bash", "/w/proj", renamed.id), "bash")    # you named it that: kept
        self.assertEqual(n("bash", "/w/proj", plain.id), "proj")

    def test_tab_folder_uses_tilde_and_two_levels(self):
        home = self.tb.HOME
        self.assertEqual(self.tb._tab_folder(home + "/src/code/NineLives"), "code/NineLives")
        self.assertEqual(self.tb._tab_folder(home + "/x"), "~/x")


class Elapsed(TabBarCase):
    def at(self, t):
        return mock.patch.object(self.tb.time, "monotonic", return_value=t)

    def test_nothing_in_the_first_minute_then_minutes_then_hours(self):
        with self.at(1000.0):
            self.assertEqual(self.tb._elapsed(1, "working"), "")
        with self.at(1000.0 + 59):
            self.assertEqual(self.tb._elapsed(1, "working"), "")
        with self.at(1000.0 + 3 * 60):
            self.assertEqual(self.tb._elapsed(1, "working"), "3m")
        with self.at(1000.0 + 65 * 60):
            self.assertEqual(self.tb._elapsed(1, "working"), "1h05")

    def test_a_new_state_starts_the_clock_again(self):
        with self.at(1000.0):
            self.tb._elapsed(1, "working")
        with self.at(1000.0 + 300):
            self.assertEqual(self.tb._elapsed(1, "working"), "5m")
            self.assertEqual(self.tb._elapsed(1, "blocked"), "")

    def test_no_state_no_time(self):
        self.assertEqual(self.tb._elapsed(1, ""), "")


class Sparkle(TabBarCase):
    def test_burst_plays_every_frame_once_then_lands(self):
        tb = self.tb
        tb._frame = 100
        tb._start_sparkle(7)
        frames = []
        for f in range(100, 100 + len(tb.SPARKLE) + 2):
            tb._frame = f
            frames.append(tb._sparkle(7))
        self.assertEqual(frames[:len(tb.SPARKLE)], list(tb.SPARKLE))
        self.assertEqual(frames[-1], "")

    def test_starting_twice_in_a_row_does_not_restart(self):
        tb = self.tb
        tb._frame = 50
        tb._start_sparkle(7)
        tb._frame = 52
        tb._start_sparkle(7)
        self.assertEqual(tb._sparkle_start[7], 50)


class Cat(TabBarCase):
    def test_needs_you_beats_a_celebration(self):
        tb = self.tb
        tb._cat.update(blocked=2, fresh_block=False)
        tb._badge_shown.update(id="zoom", until=tb.time.monotonic() + 5)
        self.assertIn("=O.O=", tb._cat_face())
        self.assertIn("2!", tb._cat_face())

    def test_celebrates_a_badge(self):
        tb = self.tb
        tb._badge_shown.update(id="zoom", until=tb.time.monotonic() + 5, rank=True)
        face = tb._cat_face()
        self.assertIn("=^▽^=", face)
        self.assertIn("♛", face)

    def test_naps_then_holds_still(self):
        tb = self.tb
        now = tb.time.monotonic()
        tb._cat["quiet_since"] = now - tb.SLEEP_AFTER - 1
        self.assertIn("=-.-=", tb._cat_face())
        tb._cat["quiet_since"] = now - tb.SLEEP_AFTER - 61
        a = tb._cat_face()
        tb._frame += 37
        self.assertEqual(tb._cat_face(), a)        # fully asleep: no more changes (no redraws)

    def test_kitty_cat_off_hides_it(self):
        open(self.kitty_path("cat-off"), "w").close()
        self.assertEqual(self.tb._cat_face(), "")


class CatMoves(TabBarCase):
    """The cat moves: short moves (frames of 0.125 s) on top of the mood's face,
    reactions to what happens, and a roll of the dice once a second. A pinned clock and dice."""

    def setUp(self):
        super().setUp()
        self.clock = [1000.0]
        self.time = mock.patch.object(self.tb.time, "monotonic", lambda: self.clock[0])
        self.time.start()
        self.tb._cat.update(quiet_since=1000.0, done_at=-99.0, error_at=-99.0, blocked=0, working=False,
                            fresh_block=False)
        self.tb._frame = 100

    def tearDown(self):
        self.time.stop()
        super().tearDown()

    def play(self, name):
        """The faces, frame by frame, of `name` started now, and one frame after it ends."""
        tb = self.tb
        tb._cat["moves"] = {name: tb._frame}
        out = []
        for _ in range(tb._move_len(name) + 1):
            out.append(tb._visible(tb._cat_face()))
            tb._frame += 1
        return out

    def test_each_moves_frames(self):
        tb, now = self.tb, self.clock[0]
        I = "=^.^="
        for name, want in {
            "blink": ["=-.-=", I],                                  # 0.125 s
            "wink": ["=^ω-="] * 5 + [I],                            # 0.625 s, with a smile
            "look-left": ["=<.<="] * 8 + [I],                       # 1 s
            "look-right": ["=>.>="] * 8 + [I],
            "ear-left": ["~^.^="] * 2 + [I] * 2 + ["~^.^="] * 2 + [I] * 3,   # twitches twice
            "ear-right": ["=^.^~"] * 2 + [I] * 2 + ["=^.^~"] * 2 + [I] * 3,
            "tail": ["=^.^= ~"] * 2 + ["=^.^= -"] * 2 + ["=^.^= ~"] * 2 + ["=^.^= -"] * 2 + [I],
        }.items():
            self.assertEqual(self.play(name), want, name)
        tb._cat["blocked"] = 1                                      # a tab needs you
        self.assertEqual(self.play("surprise"), ["~OoO~ !"] * 2 + ["=OoO= !"] * 2 + ["=O.O= !"])
        tb._cat.update(blocked=0, error_at=now)
        self.assertEqual(self.play("flinch"), ["~>.<~ "] * 2 + ["=>.<= "] * 2 + ["~>.<~ "] * 2 + ["=>.<= "])
        tb._cat.update(error_at=-99.0, done_at=now)
        self.assertEqual(self.play("hop"), ["=>ω<= ♪"] * 4 + ["=^ω^= ♪"])
        up, down = "=^ω^/ ♪", "=^ω^= ♪"
        self.assertEqual(self.play("wave"), [up] * 2 + [down] * 2 + [up] * 2 + [down] * 2 + [up, down])
        tb._cat["done_at"] = -99.0
        tb._badge_shown.update(id="zoom", until=now + 5, rank=False)
        faces = [f[:5] for f in self.play("cheer")]                 # (the twinkle after it twinkles)
        up, down = "\\^▽^/", "=^▽^="
        self.assertEqual(faces, [up] * 2 + [down] * 2 + [up] * 2 + [down] * 2 + [up, down])

    def test_moves_overlap(self):
        tb = self.tb
        tb._cat["moves"] = {"tail": tb._frame, "blink": tb._frame + 2}    # a blink mid tail flick
        faces = []
        for _ in range(4):
            faces.append(tb._visible(tb._cat_face()))
            tb._frame += 1
        self.assertEqual(faces, ["=^.^= ~", "=^.^= ~", "=-.-= -", "=^.^= -"])
        tb._cat["moves"] = {"look-left": tb._frame - 3, "blink": tb._frame}
        self.assertEqual(tb._visible(tb._cat_face()), "=-.-=")        # a blink closes a glance too

    def test_a_move_shows_only_in_its_moods(self):
        tb, now = self.tb, self.clock[0]
        tb._cat.update(blocked=1, done_at=now)                       # finished, but another one waits
        tb._cat["moves"] = {"hop": tb._frame, "tail": tb._frame}
        self.assertEqual(tb._visible(tb._cat_face()), "=O.O= !")      # needs you wins, and stays still
        tb._cat.update(blocked=0, working=True)
        self.assertEqual(tb._visible(tb._cat_face()), "=>ω<= ♪")      # happy beats working
        tb._cat.update(done_at=-99.0)
        self.assertEqual(tb._visible(tb._cat_face()), "=^.^= -")      # working: its own tail swishes
        tb._cat.update(working=False, quiet_since=now - tb.SLEEP_AFTER - 61)
        tb._cat["moves"] = {"blink": tb._frame, "look-left": tb._frame}
        self.assertEqual(tb._visible(tb._cat_face()), "=-.-= zZ")     # asleep: nothing moves

    def test_the_face_stays_five_cells_in_one_place(self):
        tb, now = self.tb, self.clock[0]
        moods = {
            "idle": {}, "working": dict(working=True), "alert": dict(blocked=2),
            "happy": dict(done_at=now), "startled": dict(error_at=now),
            "asleep": dict(quiet_since=now - tb.SLEEP_AFTER - 1),
        }
        tb._streak.update(step=3, at=now)                            # ♪♪♪: the widest notes
        faces = set()
        for mood, state in list(moods.items()) + [("badge", None)]:
            tb._cat.update(blocked=0, working=False, done_at=-99.0, error_at=-99.0, quiet_since=now)
            tb._badge_shown.update(until=0.0)
            if state is None:
                tb._badge_shown.update(id="zoom", until=now + 5, rank=True)
            else:
                tb._cat.update(state)
            for name in tb.CAT_MOVES:
                tb._cat["moves"] = {name: tb._frame}
                for _ in range(tb._move_len(name) + 1):
                    faces.add(tb._cat_face())
                    tb._frame += 1
        self.assertGreater(len(faces), 35)
        for face in faces:
            seen = tb._visible(face)
            self.assertEqual(tb._cells(seen[:5]), 5, seen)
            self.assertLessEqual(tb._cells(seen), tb.CAT_WIDTH, seen)
            for ch in seen[:5]:                                        # single-width, never ambiguous
                self.assertTrue(ch.isascii() or ch in "ω▽", seen)       # (but the faces' own ω ▽)
        for width in range(14, 41):
            starts = set()
            for face in faces:
                with mock.patch.object(tb, "_cat_face", lambda: face):
                    line = tb._visible(tb._new_tab_label(width)).split("\n")[0]
                if line.endswith(tb._visible(face)):
                    starts.add(tb._cells(line[:len(line) - len(tb._visible(face))]))
            if width >= 20:                                            # the cat fits: one place
                self.assertEqual(len(starts), 1, (width, starts))
            self.assertLessEqual(len(starts), 1, (width, starts))

    def test_night_puts_the_idle_cat_to_sleep(self):
        tb, now = self.tb, self.clock[0]
        tb._night = self.real_night

        def at(hour):
            return mock.patch.object(tb.time, "localtime",
                                     lambda *a: time.struct_time((2026, 11, 25, hour, 30, 0, 2, 329, 0)))
        for hour in (23, 0, 3, 5):
            with at(hour):
                self.assertEqual(tb._cat_mood()[0], "asleep", hour)        # dozes off at once
                self.clock[0] = now + 61
                self.assertEqual(tb._cat_mood(), ("asleep", "=-.-= zZ"))   # then holds still
                self.clock[0] = now
        for hour in (6, 12, 22):
            with at(hour):
                self.assertEqual(tb._cat_mood(), ("idle", "=^.^="), hour)
        with at(2):                                                    # more important things wake it
            for state, mood in ((dict(working=True), "working"), (dict(blocked=1), "alert"),
                                (dict(done_at=now), "happy"), (dict(error_at=now), "startled")):
                tb._cat.update(state)
                self.assertEqual(tb._cat_mood()[0], mood)
                tb._cat.update(working=False, blocked=0, done_at=-99.0, error_at=-99.0)
            tb._badge_shown.update(id="zoom", until=now + 5)
            self.assertEqual(tb._cat_mood()[0], "badge")

    def test_the_dice(self):
        tb = self.tb
        tb._cat_rng = Dice(0.1)                                      # under CAT_BLINK: a blink
        tb._cat_react()
        self.assertEqual(list(tb._cat["moves"]), ["blink"])
        for pick, want in enumerate(tb.CAT_FIDGETS):                 # just over: a fidget
            tb._cat.update(moves={}, roll=0)
            tb._cat_rng = Dice(tb.CAT_BLINK + 0.01, pick=pick)
            tb._cat_react()
            self.assertEqual(list(tb._cat["moves"]), [want])
        tb._cat.update(moves={}, roll=0)
        tb._cat_rng = Dice(0.5)                                      # most seconds: nothing
        tb._cat_react()
        self.assertEqual(tb._cat["moves"], {})
        tb._cat.update(moves={"look-left": tb._frame}, roll=0)        # no fidget over another move
        tb._cat_rng = Dice(tb.CAT_BLINK + 0.01, pick=0)
        tb._cat_react()
        self.assertEqual(list(tb._cat["moves"]), ["look-left"])
        tb._cat.update(moves={}, roll=0, working=True)               # working: no idle tail flick
        tb._cat_rng = Dice(tb.CAT_BLINK + 0.01, pick=5)
        tb._cat_react()
        self.assertNotIn("tail", tb._cat["moves"])

    def test_rolls_once_a_second_and_never_waiting_asleep_or_hidden(self):
        tb = self.tb
        rolls = []

        class Counting(Dice):
            def random(self):
                rolls.append(tb._frame)
                return 0.99
        tb._cat_rng = Counting()
        for _ in range(80):
            tb._cat_react()
            tb._frame += 1
        self.assertEqual(len(rolls), 10)
        self.assertEqual({b - a for a, b in zip(rolls, rolls[1:])}, {tb.CAT_ROLL})
        rolls.clear()
        tb._cat["blocked"] = 1                                          # a tab waits: the cat stares
        for _ in range(80):
            tb._cat_react()
            tb._frame += 1
        tb._cat["blocked"] = 0
        tb._cat["quiet_since"] = self.clock[0] - tb.SLEEP_AFTER - 1       # asleep
        for _ in range(80):
            tb._cat_react()
            tb._frame += 1
        tb._cat["quiet_since"] = self.clock[0]
        open(self.kitty_path("cat-off"), "w").close()                    # hidden
        for _ in range(80):
            tb._cat_react()
            tb._frame += 1
        self.assertEqual(rolls, [])

    def test_a_seeded_cat_does_the_same_again(self):
        tb = self.tb

        def run(seed):
            tb._frame = 100
            tb._cat.update(moves={}, roll=0)
            tb._cat_rng = random.Random(seed)
            started = []
            for _ in range(8 * 600):                                  # ten minutes
                before = dict(tb._cat["moves"])
                tb._cat_react()
                started += [(tb._frame, n) for n, f in tb._cat["moves"].items() if before.get(n) != f]
                tb._frame += 1
            return started
        a = run(42)
        self.assertEqual(a, run(42))
        blinks = sum(1 for _, n in a if n == "blink")
        self.assertTrue(90 < blinks < 175, blinks)                    # about 22% of 600 rolls
        self.assertTrue(any(n != "blink" for _, n in a))

    def test_reacts_to_what_happens(self):
        tb, now = self.tb, self.clock[0]
        tb._cat.update(blocked=1, waits=1)
        tb._cat_react()                                               # the first look: nothing new
        self.assertEqual(tb._cat["moves"], {})
        tb._cat.update(blocked=1, waits=2)                            # one stopped waiting as another began
        tb._cat_react()
        self.assertEqual(tb._cat["moves"], {"surprise": tb._frame})
        tb._cat.update(blocked=0, moves={}, done_at=now)              # one finished: hop, then wave
        tb._cat_react()
        self.assertEqual(tb._cat["moves"], {"hop": tb._frame, "wave": tb._frame + tb._move_len("hop")})
        tb._cat.update(moves={}, error_at=now)
        tb._cat_react()
        self.assertEqual(tb._cat["moves"], {"flinch": tb._frame})
        tb._cat["moves"] = {}
        tb._badge_shown.update(id="zoom", until=now + 5)
        tb._cat_react()
        self.assertEqual(tb._cat["moves"], {"cheer": tb._frame})
        tb._frame += 20
        tb._cat_react()
        self.assertEqual(tb._cat["moves"], {})                       # done ones are dropped

    def test_redraws_only_while_a_move_plays(self):
        tb = self.tb

        class Drawing(FakeTabManager):
            def mark_tab_bar_dirty(self):
                super().mark_tab_bar_dirty()
                tb._new_tab_label(30)                                 # what kitty's redraw does
        tm = Drawing([FakeTab()])
        self.boss.all_tab_managers = [tm]
        tb._tick()                                                    # the first tick draws once
        tb._tick()
        start = tm.dirty
        for _ in range(8 * 60):                                       # a quiet minute, no moves
            tb._tick()
        self.assertEqual(tm.dirty, start)
        tb._cat["roll"] = 0
        tb._cat_rng = Dice(0.1)                                       # one blink: on, then off
        for _ in range(16):
            tb._tick()
        self.assertEqual(tm.dirty, start + 2)
        tb._cat.update(roll=0, moves={})
        tb._cat_rng = Dice(tb.CAT_BLINK + 0.01, pick=5)               # a tail flick: ~ - ~ - gone
        for _ in range(16):
            tb._tick()
        self.assertEqual(tm.dirty, start + 2 + 5)
        tb._cat["quiet_since"] = self.clock[0] - tb.SLEEP_AFTER - 61   # fully asleep
        tb._tick()
        asleep = tm.dirty
        tb._cat_rng = Dice(*[0.1] * 100)                              # dice that would always blink
        for _ in range(8 * 60):
            tb._tick()
        self.assertEqual(tm.dirty, asleep)
        tb._cat.update(quiet_since=self.clock[0], blocked=0)

    def test_a_waiting_tab_holds_the_cat_still(self):
        tb = self.tb

        class Drawing(FakeTabManager):
            def mark_tab_bar_dirty(self):
                super().mark_tab_bar_dirty()
                tb._new_tab_label(30)
        waiting = FakeTab(FakeWindow("blocked"))
        tm = Drawing([waiting])
        self.boss.all_tab_managers = [tm]
        tb._tick()                                                    # (loaded with it waiting)
        tb._tick()
        self.assertEqual(tb._visible(tb._cat_face()), "=O.O= !")
        start = tm.dirty
        tb._cat_rng = Dice(*[0.1] * 100)                              # dice that would always blink
        for _ in range(8 * 60):
            tb._tick()
        self.assertEqual(tm.dirty, start)


class Sounds(TabBarCase):
    def test_plays_its_own_file_at_full_volume(self):
        self.tb._play("blocked")
        self.assertEqual(self.sounds(), [("needs-you.oga", 40000)])

    def test_muted(self):
        open(self.kitty_path("sounds-off"), "w").close()
        self.tb._play("done")
        self.assertEqual(self.sounds(), [])

    def test_volume_setting_scales(self):
        with open(self.kitty_path("sounds-volume"), "w") as f:
            f.write("30\n")
        self.tb._play("done")
        self.assertEqual(self.sounds(), [("done.oga", 12000)])

    def test_bad_volume_setting_is_ignored(self):
        with open(self.kitty_path("sounds-volume"), "w") as f:
            f.write("loud")
        self.tb._play("done")
        self.assertEqual(self.sounds(), [("done.oga", 40000)])

    def test_tabs_finishing_one_after_another_climb_a_step(self):
        clock = [1000.0]
        with mock.patch.object(self.tb.time, "monotonic", lambda: clock[0]):
            for gap in (0, 20, 20, 20, 200):          # four in a row, then a long quiet spell
                clock[0] += gap
                self.tb._note_done(clock[0])
                self.tb._play("done")
        self.assertEqual([s for s, _ in self.sounds()],
                         ["done.oga", "done-2.oga", "done-3.oga", "done-3.oga", "done.oga"])

    def test_classic_streak_stays_the_desktop_chime(self):
        open(self.kitty_path("sounds-classic"), "w").close()
        with mock.patch.object(self.tb, "CLASSIC_DIR", self.tmp.name):
            open(os.path.join(self.tmp.name, "complete.oga"), "w").close()
            clock = [1000.0]
            with mock.patch.object(self.tb.time, "monotonic", lambda: clock[0]):
                for gap in (0, 20):
                    clock[0] += gap
                    self.tb._note_done(clock[0])
                    self.tb._play("done")
        self.assertEqual([s for s, _ in self.sounds()], ["complete.oga", "complete.oga"])

    def test_the_cat_sings_one_note_per_finish_in_a_row(self):
        clock = [1000.0]
        with mock.patch.object(self.tb.time, "monotonic", lambda: clock[0]):
            faces = []
            for gap in (0, 20, 20, 20):
                clock[0] += gap
                self.tb._note_done(clock[0])
                self.tb._cat["done_at"] = clock[0]
                faces.append(self.tb._visible(self.tb._cat_face()))
        self.assertEqual(faces, ["=^ω^= ♪", "=^ω^= ♪♪", "=^ω^= ♪♪♪", "=^ω^= ♪♪♪"])

    def test_a_burst_plays_only_the_most_important(self):
        tb = self.tb
        tb._play("done")
        tb._play("done")
        tb._play("error")
        tb._play("blocked")
        tb._play("done")
        self.assertEqual([s for s, _ in self.sounds()], ["done.oga", "error.oga", "needs-you.oga"])

    def test_classic_uses_the_desktop_sounds(self):
        open(self.kitty_path("sounds-classic"), "w").close()
        with mock.patch.object(self.tb.os.path, "isfile", return_value=True):
            self.tb._play("done")
        self.assertEqual(self.sounds(), [("complete.oga", 40000)])

    def test_no_chime_for_the_tab_you_are_watching(self):
        a, b = FakeTab(), FakeTab()
        self.window(a, b, active=0)
        self.tb._play("done", a.id)
        self.assertEqual(self.sounds(), [])
        self.tb._play("done", b.id)
        self.assertEqual(self.sounds(), [("done.oga", 40000)])

    def test_watching_needs_kitty_focused(self):
        a = FakeTab()
        self.window(a)
        self.focused = 0                              # you're in another app
        self.tb._play("done", a.id)
        self.assertEqual(self.sounds(), [("done.oga", 40000)])


class Tick(TabBarCase):
    """State changes going through the real timer function."""

    def test_working_to_done_in_a_background_tab_chimes_and_bursts(self):
        tb = self.tb
        a, b = FakeTab(), FakeTab(FakeWindow("working"))
        self.window(a, b, active=0)
        tb._tick()                                    # first sight: no noise for existing states
        tb._tick()
        b.windows[0].program_status.state = "done"
        tb._tick()
        self.assertEqual(self.sounds(), [("done.oga", 40000)])
        self.assertIn(b.id, tb._sparkle_start)

    def test_existing_states_at_load_make_no_noise(self):
        self.window(FakeTab(), FakeTab(FakeWindow("blocked")), FakeTab(FakeWindow("error")))
        self.tb._tick()
        self.tb._tick()
        self.assertEqual(self.sounds(), [])

    def test_needs_you_then_one_soft_reminder(self):
        tb = self.tb
        a, b = FakeTab(), FakeTab(FakeWindow())
        self.window(a, b, active=0)
        tb._tick()
        b.windows[0].program_status.state = "blocked"
        tb._tick()
        self.assertEqual(self.sounds(), [("needs-you.oga", 40000)])
        tb._blocked_since[b.id] -= tb.REMIND_AFTER + 1
        tb._last_sound.update(at=-99.0)
        tb._tick()
        tb._tick()
        self.assertEqual(self.sounds()[1:], [("needs-you.oga", 28000)])   # once, softer

    def test_needs_you_never_asks_the_desktop_for_attention(self):
        # COSMIC answers kitty's attention request by raising and focusing kitty (seen 2026-11-22):
        # it would steal focus while you type elsewhere. The sound and the cat do the telling.
        with open(TAB_BAR) as f:
            code = f.read()
        self.assertNotIn("request_attention", code)
        self.assertNotIn("request_window_attention", code)
        a, b = FakeTab(), FakeTab(FakeWindow())
        self.window(a, b, active=0)
        self.tb._tick()
        self.focused = 0                              # you're in another app
        b.windows[0].program_status.state = "blocked"
        self.tb._tick()
        self.assertEqual([f for f, _ in self.sounds()], ["needs-you.oga"])

    def test_no_reminder_once_you_have_looked(self):
        tb = self.tb
        a, b = FakeTab(), FakeTab(FakeWindow())
        tm = self.window(a, b, active=0)
        tb._tick()
        b.windows[0].program_status.state = "blocked"
        tb._tick()
        tm.active_tab = b                             # you looked at it
        tb._tick()
        tm.active_tab = a
        tb._blocked_since[b.id] -= tb.REMIND_AFTER + 1
        tb._last_sound.update(at=-99.0)
        tb._tick()
        self.assertEqual(len(self.sounds()), 1)

    def test_closed_tabs_are_forgotten(self):
        tb = self.tb
        a, b = FakeTab(), FakeTab(FakeWindow("working"))
        tm = self.window(a, b)
        tb._tick()
        self.assertIn(b.id, tb._working_tabs)
        tm.tabs.remove(b)
        tb._tick()
        self.assertNotIn(b.id, tb._working_tabs)
        self.assertFalse(tb._cat["working"])


    def test_a_command_under_the_search_box_keeps_running(self):
        # the search box (an overlay) over a tab running a build: the build hasn't ended, so no
        # sparkle, and no "done" chime when the box is left open there and you're in another tab
        # (the overlay's foreground is its own program, which isn't running a command)
        tb = self.tb
        a, b = FakeTab(), FakeTab()
        self.window(a, b, active=0)
        under = b.windows[0]
        with mock.patch.object(tb, "_plain_command_running", lambda w: w is under):
            tb._tick()
            self.assertIn(b.id, tb._running)
            top = FakeWindow()
            b.windows.append(top)
            b.active_window, b.active_window_for_cwd = top, under
            tb._running[b.id] -= tb.LONG_JOB + 1
            tb._tick()
            tb._tick()
        self.assertIn(b.id, tb._running)
        self.assertNotIn(b.id, tb._sparkle_start)
        self.assertEqual(self.sounds(), [])


class AgentMarkRecheck(TabBarCase):
    """A restart reopens every tab at once, and an agent can still be starting when the sidebar
    first draws its tab. That empty answer must not stand until some later redraw (it once took 6 s)."""

    def setUp(self):
        super().setUp()
        self.clock = [100.0]
        self.time = mock.patch.object(self.tb.time, "monotonic", lambda: self.clock[0])
        self.time.start()
        self.names = {}
        self.looks = []

        def fg(w):
            self.looks.append(w.id)
            return self.names.get(w.id, "kitten")
        self.fg = mock.patch.object(self.tb, "_foreground_name", fg)
        self.fg.start()
        self.cat = mock.patch.object(self.tb, "_cat_face", lambda: "=^.^=")   # a still cat: only
        self.cat.start()                                                      # marks ask to redraw
        self.tb._cat["drawn"] = "=^.^="

    def tearDown(self):
        self.cat.stop()
        self.fg.stop()
        self.time.stop()
        super().tearDown()

    def tick_at(self, t):
        self.clock[0] = 100.0 + t
        self.tb._tick()

    def test_a_mark_that_was_still_starting_appears_within_a_second(self):
        tb = self.tb
        a, b = FakeTab(), FakeTab()
        tm = self.window(a, b)
        self.tick_at(0)                                 # the new kitty's first tick: windows seen
        self.assertEqual(tb._agent_mark(b.id), "")      # drawn while kitten still starts the agent
        self.names[b.windows[0].id] = "claude"          # the agent is up now; nothing redraws by itself
        dirty = tm.dirty
        self.tick_at(0.25)
        self.assertEqual(tm.dirty, dirty)               # too soon to look again
        self.tick_at(0.5)
        self.assertEqual(tb._agents[b.id][1], "✳")
        self.assertEqual(tm.dirty, dirty + 1)           # redrawn once, with the mark
        self.tick_at(0.75)
        self.assertEqual(tm.dirty, dirty + 1)           # and not again: it's known now

    def test_no_agent_costs_a_few_looks_and_no_redraws(self):
        tb = self.tb
        a = FakeTab()
        tm = self.window(a)
        self.tick_at(0)
        tb._agent_mark(a.id)
        dirty, looks = tm.dirty, len(self.looks)
        for i in range(1, 160):                         # 20 s of ticks
            self.tick_at(i * tb.TICK)
        self.assertEqual(tm.dirty, dirty)               # an idle sidebar stays idle
        self.assertLessEqual(len(self.looks) - looks, tb.AGENT_YOUNG / tb.AGENT_RECHECK + 1)
        self.names[a.windows[0].id] = "claude"          # an old window: the usual 3 s cache
        looks = len(self.looks)
        self.tick_at(30)
        self.assertEqual(len(self.looks), looks)

    def test_closed_windows_are_forgotten(self):
        a, b = FakeTab(), FakeTab()
        tm = self.window(a, b)
        self.tick_at(0)
        self.assertIn(b.windows[0].id, self.tb._born)
        tm.tabs.remove(b)
        self.tick_at(1)
        self.assertNotIn(b.windows[0].id, self.tb._born)


class Draw(TabBarCase):
    def data(self, tab, index, title, wd):
        acc = types.SimpleNamespace(program_status="", last_focused_progress_percent="", active_wd=wd)
        return {"fmt": Fmt(), "tab": acc, "tab_id": tab.id, "index": index, "title": title,
                "max_title_length": 30, "activity_symbol": "", "bell_symbol": ""}

    def test_two_lines_aligned(self):
        a, b = FakeTab(), FakeTab()
        self.window(a, b, active=0)
        out = self.tb.draw_title(self.data(b, 12, "✳ Write release notes", self.tb.HOME + "/work/beta"))
        line1, line2 = out.split("\n")
        plain1 = self.strip(line1)
        self.assertTrue(plain1.startswith(" 12   Write release notes"), plain1)
        self.assertEqual(self.strip(line2).rstrip(), "      work/beta")
        # no line under the tab any more (the gaps between tabs, or _space_tabs, set them apart)
        self.assertNotIn("\x1b[4m", out)
        self.assertNotIn("\x1b[58", out)

    def test_long_names_fit_the_sidebar(self):
        a = FakeTab()
        self.window(FakeTab(), a, active=0)
        out = self.tb.draw_title(self.data(a, 2, "A renamed tab with quite a long title here", "/w/x"))
        self.assertLessEqual(self.tb._cells(self.strip(out.split("\n")[0])), 30)

    def repo(self, branch, worktree=False):
        root = os.path.join(self.tmp.name, "repo-" + branch.replace("/", "-"))
        os.makedirs(os.path.join(root, ".git"), exist_ok=True)
        with open(os.path.join(root, ".git", "HEAD"), "w") as f:
            f.write(f"ref: refs/heads/{branch}\n")
        if worktree:                    # a worktree's .git is a file pointing at the real HEAD's folder
            wt = root + "-wt"
            os.makedirs(os.path.join(wt, "src"), exist_ok=True)
            with open(os.path.join(wt, ".git"), "w") as f:
                f.write(f"gitdir: {os.path.join(root, '.git')}\n")
            return os.path.join(wt, "src")
        os.makedirs(os.path.join(root, "src"), exist_ok=True)
        return os.path.join(root, "src")

    def test_agent_mark_under_the_status_icon(self):
        a, b = FakeTab(), FakeTab()
        self.window(a, b, active=0)
        names = {b.windows[0].id: "claude"}
        with mock.patch.object(self.tb, "_foreground_name", lambda w: names.get(w.id, "bash")):
            line2 = self.strip(self.tb.draw_title(self.data(b, 2, "✳ Fix", "/w/x")).split("\n")[1])
            self.assertEqual(line2.rstrip(), "    ✳ w/x")
            self.assertEqual(self.tb._agent_mark(a.id), "")

    def test_agent_found_after_an_option_value(self):
        argv = b"node\0--require\0/x/hook.js\0/usr/lib/node_modules/@anthropic-ai/claude-code/cli.js\0"
        w = types.SimpleNamespace(child=types.SimpleNamespace(child_fd=5))
        with mock.patch("os.tcgetpgrp", lambda fd: 42), \
                mock.patch("builtins.open", mock.mock_open(read_data=argv)):
            self.assertEqual(self.tb._foreground_name(w), "claude")

    def test_foreground_name_sees_through_node(self):
        argv = b"node\0--no-warnings\0/usr/lib/node_modules/@anthropic-ai/claude-code/cli.js\0"
        w = types.SimpleNamespace(child=types.SimpleNamespace(child_fd=5))
        with mock.patch("os.tcgetpgrp", lambda fd: 42), \
                mock.patch("builtins.open", mock.mock_open(read_data=argv)):
            self.assertEqual(self.tb._foreground_name(w), "claude")

    def procs(self, table):
        """Patch tab_bar's /proc readers with a fake table: pid -> (argv, pgrp, children)."""
        def get(pid, i):
            if pid not in table:
                raise OSError("gone")
            return table[pid][i]
        return mock.patch.multiple(self.tb, _proc_argv=lambda pid: get(pid, 0),
                                   _proc_pgrp=lambda pid: get(pid, 1), _proc_children=lambda pid: get(pid, 2))

    def test_an_agent_under_a_shell_in_the_same_group_is_found(self):
        # a tab kitty-relaunch reopened: launch --hold leads with kitten run-shell, then bash -lc
        # runs claude, all in kitten's process group (issue #1: the ✳ mark was lost)
        w = types.SimpleNamespace(child=types.SimpleNamespace(child_fd=5))
        table = {42: (["/opt/kitty/bin/kitten", "run-shell", "--shell=/bin/bash", "bash", "-lc", "claude --resume x"], 42, [43]),
                 43: (["/usr/bin/bash", "-lc", "claude --resume x; echo"], 42, [44]),
                 44: (["node", "/usr/lib/node_modules/@anthropic-ai/claude-code/cli.js", "--resume", "x"], 42, [])}
        with mock.patch("os.tcgetpgrp", lambda fd: 42), self.procs(table):
            self.assertEqual(self.tb._foreground_name(w), "claude")
        table[42] = (["bash", "-lc", "omp --continue"], 42, [44])
        table[44] = (["omp", "--continue"], 42, [])
        with mock.patch("os.tcgetpgrp", lambda fd: 42), self.procs(table):
            self.assertEqual(self.tb._foreground_name(w), "omp")

    def test_a_shell_at_its_prompt_stays_the_shell(self):
        # an interactive shell's background job (its own group) is not the tab's program
        w = types.SimpleNamespace(child=types.SimpleNamespace(child_fd=5))
        table = {42: (["-bash"], 42, [50]), 50: (["claude"], 50, [])}
        with mock.patch("os.tcgetpgrp", lambda fd: 42), self.procs(table):
            self.assertEqual(self.tb._foreground_name(w), "-bash")
        table = {42: (["bash", "-c", "make"], 42, [43]), 43: (["make"], 42, [])}   # not an agent
        with mock.patch("os.tcgetpgrp", lambda fd: 42), self.procs(table):
            self.assertEqual(self.tb._foreground_name(w), "bash")

    def test_only_a_shell_or_kitten_is_looked_below(self):
        w = types.SimpleNamespace(child=types.SimpleNamespace(child_fd=5))
        table = {42: (["vim", "x"], 42, [43]), 43: (["claude"], 42, [])}
        with mock.patch("os.tcgetpgrp", lambda fd: 42), self.procs(table):
            self.assertEqual(self.tb._foreground_name(w), "vim")

    def test_looking_below_is_bounded_and_survives_vanishing_processes(self):
        w = types.SimpleNamespace(child=types.SimpleNamespace(child_fd=5))
        table = {42: (["bash", "-c", "x"], 42, list(range(100, 160)) + [7])}
        table.update({i: (["sleep", "1"], 42, []) for i in range(100, 160)})
        table[7] = (["claude"], 42, [])             # past the limit: not looked at
        with mock.patch("os.tcgetpgrp", lambda fd: 42), self.procs(table):
            self.assertEqual(self.tb._foreground_name(w), "bash")
        table = {42: (["bash", "-c", "x"], 42, [43, 44]), 44: (["claude"], 42, [])}   # 43 exited meanwhile
        with mock.patch("os.tcgetpgrp", lambda fd: 42), self.procs(table):
            self.assertEqual(self.tb._foreground_name(w), "claude")

    @unittest.skipUnless(os.path.isdir("/proc/self"), "no /proc here (macOS: MacOS covers that path)")
    def test_reads_the_real_proc(self):
        # this test's own process: its group, argv and the children of every thread
        import signal
        child = os.posix_spawnp("sleep", ["sleep", "5"], dict(os.environ))   # (subprocess is mocked here)
        try:
            me = os.getpid()
            self.assertEqual(self.tb._proc_pgrp(me), os.getpgrp())
            self.assertTrue(self.tb._proc_argv(me))
            if os.path.exists(f"/proc/{me}/task/{me}/children"):
                self.assertIn(child, self.tb._proc_children(me))
        finally:
            os.kill(child, signal.SIGKILL)
            os.waitpid(child, 0)

    def test_branch_shows_unless_main(self):
        self.assertEqual(self.tb._git_branch(self.repo("fix-login")), "fix-login")
        self.assertEqual(self.tb._git_branch(self.repo("main")), "")
        self.assertEqual(self.tb._git_branch(self.repo("feat/x", worktree=True)), "feat/x")
        self.assertEqual(self.tb._git_branch(self.tmp.name), "")

    def test_branch_on_the_folder_line_fits(self):
        a = FakeTab()
        self.window(FakeTab(), a, active=0)
        wd = self.repo("a-really-long-feature-branch-name")
        line2 = self.strip(self.tb.draw_title(self.data(a, 2, "x", wd)).split("\n")[1])
        self.assertIn("⌥ a-real", line2)
        self.assertLessEqual(self.tb._cells(line2), 30)

    def test_a_tab_shows_the_agents_folder_not_a_helpers(self):
        """Claude Code runs a pyright server in its foreground group, in pyright's own folder:
        kitty's newest-program folder (all TabAccessor.active_wd knows) is that one; the row shows
        the oldest program's (the agent's)."""
        a, b = FakeTab(), FakeTab()
        self.window(a, b, active=0)
        helper = "/usr/local/lib/python3.12/dist-packages/pyright/dist/dist"
        b.windows[0].get_cwd_of_child = lambda oldest=False: self.tb.HOME + "/work/beta" if oldest else helper
        line2 = self.strip(self.tb.draw_title(self.data(b, 2, "✳ Fix it", helper)).split("\n")[1])
        self.assertEqual(line2.strip(), "work/beta")

    def test_the_folder_helper_asks_for_the_oldest_program(self):
        w = FakeWindow()
        w.get_cwd_of_child = lambda oldest=False: "/w/proj" if oldest else "/w/pyright/dist"
        self.assertEqual(self.tb._window_cwd(w), "/w/proj")
        w.get_cwd_of_child = lambda: "/w/old-kitty"            # a kitty without oldest=
        self.assertEqual(self.tb._window_cwd(w), "/w/old-kitty")
        self.assertEqual(self.tb._window_cwd(FakeWindow()), "")  # no such method: no folder
        self.assertEqual(self.tb._window_cwd(None), "")

    def test_new_tabs_and_splits_start_in_the_agents_folder(self):
        self.assertEqual(self.tb.ACTIONS["new"], "launch --type=tab --cwd=oldest")
        conf = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                 "config", "kitty.conf"), encoding="utf-8").read()
        maps = [l.split(None, 2) for l in conf.splitlines() if l.startswith("map ")]
        acts = {k: a for _, k, a in maps}
        self.assertEqual(acts["ctrl+shift+t"], "launch --type=tab --cwd=oldest")
        self.assertEqual(acts["ctrl+shift+enter"], "launch --cwd=oldest")
        self.assertNotIn("--cwd=current", conf.split("# (No --cwd=current")[0] + conf.split("remote host.")[-1])
        for a in acts.values():
            self.assertNotIn("_with_cwd", a)

    def overlay(self, tab, cwd, title):
        """Open an overlay (the search box) over the tab's window, as kitty 0.51 does: the overlay
        joins the window's group on top and becomes the active window; the group's main window,
        Tab.active_window_for_cwd, stays the one underneath. Returns the overlay."""
        under = tab.windows[0]
        under.title, under.get_cwd_of_child = title, lambda: cwd
        top = FakeWindow()
        top.title = title                     # --title current: a copy of the window's title
        top.get_cwd_of_child = lambda: "/w/start"     # kitty's start folder (no --cwd)
        tab.windows.append(top)
        tab.active_window, tab.active_window_for_cwd = top, under
        return top

    def test_the_search_box_keeps_the_folder_mark_and_branch_of_the_window_under_it(self):
        a, b = FakeTab(), FakeTab()
        self.window(a, b, active=1)
        wd = self.repo("fix-parser")
        top = self.overlay(b, wd, "✳ Write release notes")
        names = {b.windows[0].id: "claude", top.id: "python3"}
        # what kitty hands the template while the box is open: the overlay's folder (and title)
        data = self.data(b, 2, "tab-finder", "/w/start")
        with mock.patch.object(self.tb, "_foreground_name", lambda w: names.get(w.id, "bash")):
            line1, line2 = (self.strip(x) for x in self.tb.draw_title(data).split("\n"))
        self.assertIn("Write release notes", line1)
        self.assertEqual(line2.split()[::2], ["✳", "⌥"])
        self.assertTrue(line2.split()[1].endswith("parser/src") and line2.endswith("fix-parser"), line2)
        b.name = "Mine"                       # a renamed tab keeps its name (kitty's title is it)
        with mock.patch.object(self.tb, "_foreground_name", lambda w: names.get(w.id, "bash")):
            line1 = self.strip(self.tb.draw_title(self.data(b, 2, "Mine", "/w/start")).split("\n")[0])
        self.assertIn("Mine", line1)
        # closed again: back to the tab's active window (now in another folder)
        b.windows.remove(top)
        b.active_window = b.active_window_for_cwd = b.windows[0]
        b.windows[0].get_cwd_of_child = lambda: "/w/other"
        self.tb._agents.clear()
        line2 = self.strip(self.tb.draw_title(self.data(b, 2, "x", "/w/other")).split("\n")[1])
        self.assertEqual(line2.split(), ["w/other"])

    def lines(self, tab, title, wd, index=2):
        return [self.strip(x).rstrip() for x in self.tb.draw_title(self.data(tab, index, title, wd)).split("\n")]

    def test_the_folder_line_doesnt_repeat_the_name(self):
        # a plain shell is named after its folder: "webapp" over "code/webapp" said it twice, so the
        # line under it shows only where that folder is; the tooltip keeps the whole folder
        a, b, c = FakeTab(), FakeTab(), FakeTab()
        self.window(a, b, c, active=0)
        home = self.tb.HOME
        self.assertEqual(self.lines(b, "~/code/webapp", home + "/code/webapp"), ["  2   webapp", "      code/"])
        self.assertEqual(self.tb._shown_marks[b.id]["folder"], "code/webapp")
        # another webapp somewhere else still differs
        self.assertEqual(self.lines(c, "~/old/webapp", home + "/old/webapp", 3)[1], "      old/")
        # the current tab too
        self.assertEqual(self.lines(a, "~/code/webapp", home + "/code/webapp", 1)[1], "      code/")
        # an agent named after its folder (omp keeps its π in front), any case
        self.assertEqual(self.lines(b, "π ⠋ mixer-gui", "/w/audio/mixer-gui")[1], "      audio/")
        self.assertEqual(self.lines(b, "✳ WebApp", "/w/code/webapp")[1], "      code/")
        # a name that says something else keeps the whole folder
        self.assertEqual(self.lines(b, "✳ Fix the login bug", "/w/code/webapp")[1], "      code/webapp")
        self.assertEqual(self.lines(b, "✳ webapp tests", "/w/code/webapp")[1], "      code/webapp")
        # right under home, and at the top of the disk
        self.assertEqual(self.lines(b, "~/notes", home + "/notes")[1], "      ~/")
        self.assertEqual(self.lines(b, "/srv", "/srv")[1], "      /")

    def test_a_cut_name_keeps_the_whole_folder(self):
        # at 30 columns these two names are cut to the same start: the folder lines' last parts
        # are what tell them apart, so they stay (the current tab, with its ×, too)
        a, b, c = FakeTab(), FakeTab(), FakeTab()
        self.window(a, b, c, active=0)
        for tab, i in ((b, 2), (c, 3), (a, 1)):
            for end in ("frontend", "backend"):
                name = "customer-portal-component-" + end
                lines = self.lines(tab, name, "/w/code/" + name, i)
                self.assertTrue(lines[0].endswith(("compone…", "comp… ×")), lines)
                self.assertTrue(lines[1].endswith("-component-" + end), lines)
        self.assertEqual(self.lines(b, "~/code/webapp", self.tb.HOME + "/code/webapp")[1], "      code/")

    def test_folder_line_edges(self):
        f = self.tb._folder_line
        self.assertEqual(f("~", "~"), "~")             # home itself: nothing to drop
        self.assertEqual(f("/", "/"), "/")
        self.assertEqual(f("srv", "srv"), "srv")       # no folder above it to show
        self.assertEqual(f("code/webapp", ""), "code/webapp")
        self.assertEqual(f("code/webapp", "π webapp"), "code/")

    def test_the_folder_line_keeps_the_branch_and_time(self):
        a = FakeTab()
        self.window(FakeTab(), a, active=0)
        wd = self.repo("feat")                         # …/repo-feat/src
        line2 = self.lines(a, "src", wd)[1]
        self.assertEqual(line2, "      repo-feat/ ⌥ feat")

    def test_no_overlay_no_change(self):
        a = FakeTab()
        self.window(a)
        self.assertIsNone(self.tb._covered(a.id))
        self.assertIs(self.tb._base_window(a), a.windows[0])     # a kitty without active_window_for_cwd
        a.active_window_for_cwd = a.windows[0]
        self.assertIsNone(self.tb._covered(a.id))

    @staticmethod
    def strip(s):
        import re
        return re.sub(r"<[^>]*>|\x1b\[[0-9;]*m", "", s)


class CommandTitles(TabBarCase):
    """A running command's title is its command line (kitty's shell integration): the row shows its
    program and subcommand (config/command_title.py; the rule's own tests: test_command_title.py)."""
    MARK = "zq7PRIVzq"          # stands in for a password or token

    def tab_running(self, title, cmdline=None, **attrs):
        w = FakeWindow()
        w.title, w.last_cmd_cmdline, w.at_prompt, w.override_title = title, (
            title if cmdline is None else cmdline), False, None
        for k, v in attrs.items():
            setattr(w, k, v)
        t = FakeTab(w)
        t.name = ""
        return t

    data, strip = Draw.data, staticmethod(Draw.strip)

    def name(self, tab, title=None):
        out = self.tb.draw_title(self.data(tab, 1, title if title is not None else tab.windows[0].title, "/w/proj"))
        return self.strip(out.split("\n")[0])[6:].strip().removesuffix("×").strip()   # the active tab's ×

    def test_a_command_shows_its_program_and_subcommand(self):
        a = self.tab_running("git push https://me:" + self.MARK + "@git.test/x main")
        b = self.tab_running("API_KEY=" + self.MARK + " npm run build")
        c = self.tab_running("API_KEY=" + self.MARK)                          # nothing to name: the folder
        self.window(a, b, c)
        self.assertEqual(self.name(a), "git push")
        self.assertEqual(self.name(b), "npm run build")
        self.assertEqual(self.name(c), "proj")

    def test_titles_set_by_agents_and_people_stay(self):
        a = self.tab_running("✳ Fix the login bug", "claude")
        b = self.tab_running("make deploy " + self.MARK)
        b.name = "make deploy " + self.MARK                                    # you named it (Ctrl+Shift+R)
        c = self.tab_running("notes " + self.MARK, "make", override_title="notes " + self.MARK)
        self.window(a, b, c)
        self.assertEqual(self.name(a), "Fix the login bug")
        self.assertIn(self.MARK, self.name(b, b.name))
        self.assertIn(self.MARK, self.name(c))

    def test_the_moment_before_bash_reports_the_command(self):
        a = self.tab_running("API_KEY=" + self.MARK + " read -t 30 v", "ls", at_prompt=True)
        self.window(a)
        self.assertEqual(self.name(a), "read")

    def test_under_an_overlay_the_covered_window_decides(self):
        base = self.tab_running("mysql -p" + self.MARK).windows[0]
        sheet = FakeWindow()
        sheet.title, sheet.override_title, sheet.last_cmd_cmdline = base.title, base.title, ""
        t = FakeTab(base, sheet)
        t.name, t.active_window, t.active_window_for_cwd = "", sheet, base
        self.window(t)
        self.assertEqual(self.name(t, sheet.title), "mysql")

    def test_the_switch_and_the_timer(self):
        a = self.tab_running("make deploy KEY=" + self.MARK)
        tm = self.window(a)
        self.tb._tick()
        before = tm.dirty
        open(self.kitty_path("full-commands"), "w").close()                  # kitty-commands full
        self.tb._tick()
        self.assertGreater(tm.dirty, before)                                  # redrawn at once
        self.assertTrue(self.name(a).startswith("make deploy KEY=zq"), self.name(a))   # (cut to fit)
        os.remove(self.kitty_path("full-commands"))
        self.tb._tick()
        self.assertEqual(self.name(a), "make deploy")

    def test_the_fallback_row_never_shows_the_command_line(self):
        a = self.tab_running("make deploy KEY=" + self.MARK)
        self.window(a)
        with mock.patch.object(self.tb, "_draw_title", side_effect=RuntimeError):
            out = self.tb.draw_title(self.data(a, 1, a.windows[0].title, "/w/proj"))
        self.assertNotIn(self.MARK, out)
        self.assertIn("make deploy", out)

    def test_a_reported_command_needs_no_process_lookup(self):
        a = self.tab_running("make test")
        self.window(a)
        with mock.patch.object(self.tb, "_foreground_name", side_effect=AssertionError("looked up")):
            self.assertEqual(self.name(a), "make test")


class MacOS(TabBarCase):
    """The macOS paths (sys.platform darwin), tried on any system: afplay and the .wav sounds,
    osascript notifications, and the agent marks from kitty's own process helpers instead of /proc.
    (scripts/check-macos.sh runs the agent lookup against real processes on a Mac.)"""

    def setUp(self):
        super().setUp()
        self.tb.IS_MACOS = True
        for s in ("done", "done-2", "done-3", "needs-you", "error", "badge", "rank", "drop"):
            open(self.kitty_path(os.path.join("sounds", s + ".wav")), "w").close()
        self.system_sounds = os.path.join(self.tmp.name, "System-Sounds")
        os.makedirs(self.system_sounds)
        self.tb.MAC_SOUNDS = self.system_sounds
        # kitty's own helpers (kitty.child), faked: pid -> argv, and process group -> pids
        self.argv, self.group_of = {}, {}
        self.map_calls = 0
        child = types.ModuleType("kitty.child")

        def cmdline_of_pid(pid):
            if pid not in self.argv:
                raise ProcessLookupError(pid)
            return list(self.argv[pid])

        def process_group_map():
            self.map_calls += 1
            groups = {}
            for pid, pg in self.group_of.items():
                groups.setdefault(pg, []).append(pid)
            return groups
        child.cmdline_of_pid, child.process_group_map = cmdline_of_pid, process_group_map
        sys.modules["kitty.child"] = child          # (undone with the rest of the fake kitty)
        self.no_proc = mock.patch("builtins.open", side_effect=self.refuse_proc)
        self._open = open

    def refuse_proc(self, path, *a, **k):
        if str(path).startswith("/proc"):
            raise AssertionError(f"read {path} on macOS")
        return self._open(path, *a, **k)

    def procs(self, table):
        """pid -> (argv, process group)"""
        self.argv = {p: v[0] for p, v in table.items()}
        self.group_of = {p: v[1] for p, v in table.items()}
        self.tb._groups.update(at=-99.0, map={})

    def afplays(self):
        return [c.args[0] for c in self.played.call_args_list if c.args[0][0] == "afplay"]

    def test_sounds_play_the_wav_with_afplay_at_the_linux_level(self):
        self.tb._play("blocked")
        self.assertEqual(self.afplays(), [["afplay", "-v", "0.22737368", self.kitty_path("sounds/needs-you.wav")]])
        self.assertFalse([c for c in self.played.call_args_list if c.args[0][0] == "paplay"])
        with open(self.tb.VOLUME_FILE, "w") as f:
            f.write("50")
        self.tb._last_sound.update(at=-99.0, priority=-1)
        self.tb._play("remind")                      # 28000 * 50% = 14000 on paplay's scale
        self.assertEqual(self.afplays()[-1][2], "0.00974865")

    def test_the_lowest_volume_is_quiet_not_silent(self):
        # kitty-sounds volume 5: the reminder (28000 * 5% = 1400) once rounded to -v 0.0000
        with open(self.tb.VOLUME_FILE, "w") as f:
            f.write("5")
        for kind in ("done", "remind"):
            self.tb._last_sound.update(at=-99.0, priority=-1)
            self.tb._play(kind)
            gain = float(self.afplays()[-1][2])
            self.assertGreater(gain, 0, self.afplays()[-1])
        self.assertEqual([a[2] for a in self.afplays()], ["0.00002842", "0.00000975"])

    def test_without_the_wav_it_uses_macos_own_sound(self):
        os.remove(self.kitty_path("sounds/error.wav"))
        self.assertEqual(self.tb._sound_file("error"), "")          # no Basso.aiff here either
        open(os.path.join(self.system_sounds, "Basso.aiff"), "w").close()
        self.assertEqual(self.tb._sound_file("error"), os.path.join(self.system_sounds, "Basso.aiff"))
        self.assertEqual(self.tb._sound_file("drop"), self.kitty_path("sounds/drop.wav"))

    def test_classic_means_macos_own_sounds(self):
        open(self.tb.CLASSIC_FILE, "w").close()
        for name in ("Glass.aiff", "Ping.aiff"):
            open(os.path.join(self.system_sounds, name), "w").close()
        self.assertEqual(self.tb._sound_file("done"), os.path.join(self.system_sounds, "Glass.aiff"))
        self.assertEqual(self.tb._sound_file("blocked"), os.path.join(self.system_sounds, "Ping.aiff"))
        self.assertEqual(self.tb._sound_file("drop"), "")

    def test_notifications_pass_the_text_as_arguments(self):
        title, body = 'Badge "x" \\ & end tell', "line one\n-two"
        self.tb._notify(title, body)
        cmd = [c.args[0] for c in self.played.call_args_list if c.args[0][0] == "osascript"][0]
        self.assertEqual(cmd[-2:], [title, body])
        script = [a for i, a in enumerate(cmd) if i and cmd[i - 1] == "-e"]
        self.assertTrue(all(title not in a and body not in a for a in script), script)
        self.assertEqual(self.tb._notify_cmd("-x", "y")[-2], " -x")     # never read as an option
        self.played.reset_mock()
        with mock.patch.dict(os.environ, {"NINELIVES_QUIET": "1"}):
            self.tb._notify("t", "b")
        self.assertFalse(self.played.called)

    def test_an_agent_below_a_shell_is_found_without_proc(self):
        w = types.SimpleNamespace(child=types.SimpleNamespace(child_fd=5))
        self.procs({42: (["/Applications/kitty.app/Contents/MacOS/kitten", "run-shell", "bash", "-lc", "claude"], 42),
                    43: (["/bin/bash", "-lc", "claude --resume x; echo"], 42),
                    44: (["node", "/opt/homebrew/lib/node_modules/@anthropic-ai/claude-code/cli.js"], 42),
                    50: (["claude"], 50)})                      # another group: not this tab's
        with mock.patch("os.tcgetpgrp", lambda fd: 42), self.no_proc:
            self.assertEqual(self.tb._foreground_name(w), "claude")
        self.procs({42: (["-zsh"], 42), 50: (["claude"], 50)})  # a background job at the prompt
        with mock.patch("os.tcgetpgrp", lambda fd: 42), self.no_proc:
            self.assertEqual(self.tb._foreground_name(w), "-zsh")
        self.procs({42: (["omp", "--continue"], 42)})
        with mock.patch("os.tcgetpgrp", lambda fd: 42), self.no_proc:
            self.assertEqual(self.tb._foreground_name(w), "omp")

    def test_one_process_scan_serves_every_tab(self):
        tabs = [FakeTab() for _ in range(6)]
        for t in tabs:
            t.windows[0].child = types.SimpleNamespace(child_fd=5)
        self.window(*tabs)
        self.procs({42: (["bash"], 42), 43: (["claude"], 42)})
        with mock.patch("os.tcgetpgrp", lambda fd: 42), self.no_proc:
            self.assertEqual([self.tb._agent_mark(t.id) for t in tabs], ["✳"] * 6)
        self.assertEqual(self.map_calls, 1)

    def test_looking_below_is_bounded_and_survives_vanishing_processes(self):
        w = types.SimpleNamespace(child=types.SimpleNamespace(child_fd=5))
        table = {42: (["bash"], 42), 999: (["claude"], 42)}        # past the limit: not looked at
        table.update({i: (["sleep", "1"], 42) for i in range(100, 160)})
        self.procs(table)
        with mock.patch("os.tcgetpgrp", lambda fd: 42), self.no_proc:
            self.assertEqual(self.tb._foreground_name(w), "bash")
        self.procs({42: (["bash"], 42), 43: (["claude"], 42)})
        del self.argv[43]                                          # exited meanwhile
        with mock.patch("os.tcgetpgrp", lambda fd: 42), self.no_proc:
            self.assertEqual(self.tb._foreground_name(w), "bash")

    def test_without_kitty_child_nothing_breaks(self):
        del sys.modules["kitty.child"]
        sys.modules["kitty.child"] = None                          # a kitty that renamed it
        w = types.SimpleNamespace(child=types.SimpleNamespace(child_fd=5))
        with mock.patch("os.tcgetpgrp", lambda fd: 42):
            self.assertEqual(self.tb._foreground_name(w), "")

    def test_plain_command_check_reads_one_argv_and_never_scans(self):
        w = types.SimpleNamespace(child=types.SimpleNamespace(child_fd=5, pid=40),
                                  screen=types.SimpleNamespace(is_main_linebuf=lambda: True))
        self.procs({42: (["make", "-j8"], 42)})
        with mock.patch("os.tcgetpgrp", lambda fd: 42), self.no_proc:
            self.assertTrue(self.tb._plain_command_running(w))
        self.procs({42: (["/bin/zsh"], 42)})
        with mock.patch("os.tcgetpgrp", lambda fd: 42), self.no_proc:
            self.assertFalse(self.tb._plain_command_running(w))
        self.assertEqual(self.map_calls, 0)


class Quests(TabBarCase):
    def test_a_shortcut_earns_its_badge_once(self):
        tb = self.tb
        tb._quest_action("toggle_layout", ["stack"])
        tb._quest_action("toggle_layout", ["stack"])
        with open(os.path.join(self.tmp.name, "state", "badges")) as f:
            self.assertEqual([l.split("\t")[0] for l in f], ["zoom"])
        self.assertEqual([s for s, _ in self.sounds()], ["badge.oga"])

    def test_ten_uses_master_a_shortcut(self):
        tb = self.tb
        for i in range(tb.MASTER_AT):
            tb._last_sound.update(at=-99.0, priority=-1)          # no coalescing between uses
            tb._quest_action("toggle_layout", ["stack"])
            if i == tb.MASTER_AT - 2:
                self.assertNotIn("mastered", tb._visible(tb._quest_line()))
        self.assertEqual(tb._uses["zoom"], tb.MASTER_AT)
        self.assertEqual([s for s, _ in self.sounds()], ["badge.oga", "badge.oga"])   # earned, mastered
        self.assertIn("mastered: Zoom Lens!", tb._visible(tb._quest_line()))
        with open(os.path.join(self.tmp.name, "state", "uses")) as f:
            self.assertEqual(f.read(), f"zoom\t{tb.MASTER_AT}\n")
        with open(os.path.join(self.tmp.name, "state", "quests.txt")) as f:
            text = tb._visible(f.read())
        self.assertIn("✪ Zoom Lens", text)
        self.assertIn("1 mastered", text)

    def test_uses_counted_but_clicks_are_not(self):
        tb = self.tb
        tb._quest_action("toggle_layout", ["stack"])
        tb._clicking["on"] = True
        tb._quest_action("toggle_layout", ["stack"])
        tb._clicking["on"] = False
        self.assertEqual(tb._uses["zoom"], 1)

    def test_kitty_quests_shows_the_current_tally(self):
        tb = self.tb
        for _ in range(3):
            tb._quest_action("toggle_layout", ["stack"])
        with open(os.path.join(self.tmp.name, "state", "quests.txt")) as f:
            row = next(l for l in tb._visible(f.read()).splitlines() if "Zoom Lens" in l)
        self.assertIn(f"3/{tb.MASTER_AT}", row)

    def test_launch_actions_map_to_their_quests(self):
        tb = self.tb
        tb._quest_action("launch", ["--location=vsplit", "--cwd=current"])
        tb._quest_action("launch", ["--type=overlay", "~/.config/kitty/shortcuts.sh"])
        self.assertEqual(set(tb._earned), {"split", "help"})
        tb._quest_action("launch", ["--type=background", "--allow-remote-control", "sh", "-c",
                                    'exec python3 "${KITTY_CONFIG_DIRECTORY}/tab-finder.py" waiting'])
        self.assertIn("waiting", tb._earned)

    def test_fourth_badge_is_a_new_rank(self):
        tb = self.tb
        for q in ("split", "panes", "zoom"):
            tb._earned[q] = "2026-11-01"
        tb._quest_action("goto_tab", [1])
        self.assertEqual([s for s, _ in self.sounds()], ["rank.oga"])
        self.assertTrue(tb._badge_shown["rank"])
        self.assertIn("new rank: House Cat", tb._quest_line())

    def test_quests_off_earns_nothing(self):
        open(self.kitty_path("quests-off"), "w").close()
        self.tb._quest_action("toggle_layout", ["stack"])
        self.assertEqual(self.tb._earned, {})
        self.assertEqual(self.tb._quest_line(), "")


class SidebarTop(TabBarCase):
    """kitty 0.51 centres the sidebar's rows in its height (TabBar.layout), so the pixels left
    under the last whole row went half over the search row, a strip in the sidebar's colour that
    cut the search row's band off at its top. The rows now start at the sidebar's very top."""
    def setUp(self):
        super().setUp()
        import collections
        Region = collections.namedtuple("Region", "left top right bottom width height")
        Geom = collections.namedtuple("WindowGeometry", "left top right bottom xnum ynum")
        self.rendered = []
        kt = sys.modules["kitty.tab_bar"]
        kt.set_tab_bar_render_data = lambda os_id, screen, *g: self.rendered.append(tuple(g))

        class TabBar:                       # kitty 0.51's layout and update_blank_rects, cut down
            def __init__(bar, height, cell=20, margin=0, vertical=True):
                bar.is_vertical, bar.cell_height, bar.margin_width = vertical, cell, margin
                bar.os_window_id, bar.screen = 1, object()
                bar.area = Region(0, 0, 300, height, 300, height)

            def layout(bar):
                a, m, ch = bar.area, bar.margin_width, bar.cell_height
                if not bar.is_vertical:
                    bar.window_geometry = Geom(0, 0, a.right, a.bottom, 30, 1)
                    return
                n = max(1, (a.height - 2 * m) // ch)
                extra = max(0, a.height - 2 * m - n * ch)
                top = min(m + extra // 2, max(0, a.height - m - n * ch))
                bar.window_geometry = Geom(a.left, a.top + top, a.right, a.top + top + n * ch, 30, n)
                bar._last_viewport = (None, a, 1100, a.height)
                bar.update_blank_rects(*bar._last_viewport)
                kt.set_tab_bar_render_data(bar.os_window_id, bar.screen, *bar.window_geometry[:4])

            def update_blank_rects(bar, central, tab_bar, vw, vh):
                g, rects = bar.window_geometry, []
                if g.top > tab_bar.top:
                    rects.append(("over", tab_bar.top, g.top))
                if g.bottom < tab_bar.bottom:
                    rects.append(("under", g.bottom, tab_bar.bottom))
                bar.blank_rects = rects
        kt.TabBar = self.TabBar = TabBar
        self.tb._patch_sidebar_top()

    def test_the_rows_start_at_the_top(self):
        bar = self.TabBar(767)                      # 38 rows of 20 px and 7 px left over
        bar.layout()
        g = bar.window_geometry
        self.assertEqual((g.top, g.bottom), (0, 760))
        self.assertEqual(bar.blank_rects, [("under", 760, 767)])    # no strip over the search row
        self.assertEqual(self.rendered[-1], (0, 0, 300, 760))       # kitty draws it there too

    def test_a_whole_number_of_rows_is_left_alone(self):
        bar = self.TabBar(760)
        bar.layout()
        self.assertEqual((bar.window_geometry.top, bar.blank_rects, len(self.rendered)), (0, [], 1))

    def test_kittys_own_margin_stays(self):
        bar = self.TabBar(767, margin=4)            # tab_bar_margin_width
        bar.layout()
        self.assertEqual((bar.window_geometry.top, bar.window_geometry.bottom), (4, 744))
        self.assertEqual(bar.blank_rects, [("over", 0, 4), ("under", 744, 767)])

    def test_a_horizontal_bar_is_left_alone(self):
        bar = self.TabBar(767, vertical=False)
        bar.layout()
        self.assertEqual(bar.window_geometry.top, 0)
        self.assertEqual(self.rendered, [])

    def test_patched_once_and_the_latest_load_runs(self):
        layout = self.TabBar.layout
        self.tb._patch_sidebar_top()                # a reload: the patch stays the one installed
        self.assertIs(self.TabBar.layout, layout)
        seen = []
        sys.modules["kitty.tab_bar"]._vye_sidebar_top = seen.append
        bar = self.TabBar(767)
        bar.layout()
        self.assertEqual(seen, [bar])

    def test_the_tabs_get_the_new_strip(self):
        # kitty sends a tab's borders (the strip with them) only when it lays the tab out, so a
        # layout of the sidebar alone (_cat_adopt's) left the old strip and a gap over it
        R = types.SimpleNamespace
        relaid = []
        tabs = [R(relayout_borders=lambda i=i: relaid.append(i)) for i in range(2)]
        self.boss.os_window_map = {1: tabs}
        bar = self.TabBar(767)
        bar.layout()
        self.assertEqual(relaid, [0, 1])
        bar.layout()                                # every layout: kitty centres the rows again
        self.assertEqual(relaid, [0, 1, 0, 1])

    def test_a_sidebar_laid_out_before_the_file_loaded_moves_too(self):
        # tab_bar.py loads at the first title kitty draws ({custom}), after its first layout
        kt = sys.modules["kitty.tab_bar"]
        bar = self.TabBar(767)
        hook, kt._vye_sidebar_top = kt._vye_sidebar_top, None
        bar.layout()
        bar.laid_out_once = True
        self.assertEqual(bar.window_geometry.top, 3)
        kt._vye_sidebar_top = hook
        self.boss.all_tab_managers = [types.SimpleNamespace(tab_bar=bar)]
        self.tb._sidebar_top_now()
        self.assertEqual((bar.window_geometry.top, bar.blank_rects), (0, [("under", 760, 767)]))

    def test_a_failing_hook_keeps_kittys_layout(self):
        sys.modules["kitty.tab_bar"]._vye_sidebar_top = lambda bar: 1 / 0
        bar = self.TabBar(767)
        bar.layout()
        self.assertEqual(bar.window_geometry.top, 3)


if __name__ == "__main__":
    unittest.main()
