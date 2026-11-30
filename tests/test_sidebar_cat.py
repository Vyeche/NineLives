#!/usr/bin/env python3
"""Unit tests for the drawn cat in tab_bar.py (Nine, in the sidebar), against the fake kitty of
test_tab_bar.py and a fake sidebar Screen that records what is fed to its parser: only quiet
graphics commands ever, every frame kept alive, the cat put back after a redraw, where it goes when
the tabs leave room (or don't), clicks, the night nap, the fall-backs, and saying each thing once.
    python3 -m unittest discover -s tests"""
import os
import sys
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_tab_bar import LIGHT_THEME, FakeTab, FakeTabManager, FakeWindow, TabBarCase   # noqa: E402
from unittest import mock   # noqa: E402

R = types.SimpleNamespace


class FakeGrman:
    def __init__(self):
        self.ids = set()
        self.shown = set()                        # (image id, placement id) drawn now (not the U=1 keep-alives)

    def image_for_client_id(self, iid):
        return {"id": iid} if iid in self.ids else None

    @property
    def image_count(self):
        return len(self.ids)


class FakeScreen:
    def __init__(self, lines=38, columns=31):
        self.lines, self.columns = lines, columns
        self.cursor = R(x=0, y=0, bg=0, fg=0, reset_display_attrs=lambda: None)
        self.grman = FakeGrman()
        self.fed = []

    def restore_scrollback(self, data):
        import re
        self.fed.append(data)
        g = self.grman
        for m in re.finditer(rb"\x1b_G([^;\x1b]*)", data):     # each command in order, as kitty does:
            keys = dict(kv.split(b"=", 1) for kv in m.group(1).split(b",") if b"=" in kv)
            a, iid, pid = keys.get(b"a"), int(keys.get(b"i", 0)), int(keys.get(b"p", 0))
            if a == b"t":                             # a picture sent under an id takes its placements off
                g.ids.add(iid)
                g.shown = {s for s in g.shown if s[0] != iid}
            elif a == b"p" and keys.get(b"U") != b"1":
                g.shown.add((iid, pid))
            elif a == b"d" and keys.get(b"d") == b"i":
                g.shown.discard((iid, pid))

    def redraw(self):
        """kitty's sidebar redraw: the screen erased, every picture taken off."""
        self.grman.shown.clear()

    def erase_in_line(self, *a):
        pass

    def apply_sgr(self, params):                  # (the cell bubble's colours and words)
        pass

    def draw(self, text):
        pass


def ext(tab_id, start, end):
    return R(tab_id=tab_id, y=R(start=start, end=end))


def bar(extents, lines=38, columns=31, wid=1):
    return R(screen=FakeScreen(lines, columns), tab_extents=extents, cell_width=10, cell_height=20,
             window_geometry=R(left=0, top=0, right=columns * 10, bottom=lines * 20), os_window_id=wid,
             laid_out_once=True, tab_bar_align="start", max_tab_title_lines=2,
             draw_data=R(default_bg=0x110e18))


def sidebar(n_tabs=5, lines=38):
    """A search row, n tabs of 2 lines with a blank line between, "+ New tab" (2 lines)."""
    e, row = [ext(-2, 0, 0)], 2
    for i in range(n_tabs):
        e.append(ext(i + 1, row, row + 1))
        row += 3
    e.append(ext(-1, row, row + 1))
    return bar(e, lines)


class CatCase(TabBarCase):
    def setUp(self):
        super().setUp()
        tb = self.tb
        tb._internals["ok"] = True                    # (the fake kitty has no Screen: say it can)
        self.fdt = sys.modules["kitty.fast_data_types"]


class OnlyQuietGraphics(CatCase):
    """Nothing but our own quiet graphics commands may reach the sidebar's parser (a reply would be
    typed into the borrowed window's program; a BEL would ask the desktop for attention)."""
    def test_what_passes_and_what_doesnt(self):
        tb = self.tb
        ok = tb._gfx("a=p,i=4200,p=7,r=4,X=3,Y=5,z=1,C=1")
        self.assertTrue(tb._gfx_only(ok))
        big = tb._gfx("a=t,f=100,i=4200", os.urandom(9000))
        self.assertGreater(big.count(b"\x1b_G"), 2)                 # chunked
        self.assertTrue(tb._gfx_only(big))
        for bad in (b"\x07", b"\x1b[2J", b"\x1b]0;title\x07", ok + b"\x07", b"\x1b_Ga=p,i=1\x1b\\",
                    b"\x1b_Ga=p,i=1,q=1\x1b\\", big[:-40], ok.replace(b",q=2", b"") + ok, b"",
                    b"\x1b_Ga=t,i=1,q=2,m=1;AAAA\x1b\\\x1b_Ga=p,m=0;AAAA\x1b\\", b"\x1b_Gx\x1b\\"):
            self.assertFalse(tb._gfx_only(bad), bad[:40])
        s = FakeScreen()
        with self.assertRaises(ValueError):
            tb._cat_feed(s, ok + b"\x07")
        self.assertEqual(s.fed, [])


class WhereItGoes(CatCase):
    def test_floor_when_the_tabs_leave_room(self):
        tb = self.tb
        b = sidebar(5)                                              # rows 0..19 used of 38
        self.assertEqual(tb._cat_choose(b, tb._cat_state(b), 0), ("floor", 0))

    def test_the_floor_never_costs_the_blank_lines(self):
        tb = self.tb
        b = sidebar(11)                                             # 25 rows and 12 blank lines: 37 of 38
        mode, pad = tb._cat_choose(b, tb._cat_state(b), 0)
        self.assertEqual((mode, pad), ("small", 0))                 # the blank lines stay; the cat goes small
        b = sidebar(12)                                             # 27 rows and 13 blank lines: kitty drops them
        mode, pad = tb._cat_choose(b, tb._cat_state(b), 0)
        self.assertEqual((mode, pad), ("floor", 6))                 # so the floor takes their room: 6 rows
        pads = tb._pad_entries(b, (R(tab_id=-1, title="x", _replace=lambda **k: R(**k)),), 4)
        self.assertEqual(sum(p.title.count("\n") + 1 for p in pads), 4)
        self.assertTrue(all(p.tab_id <= tb.PAD_ID for p in pads))

    def test_small_or_the_face_when_full(self):
        tb = self.tb
        b = sidebar(16)                                             # no room for 4 rows even without gaps
        self.assertEqual(tb._cat_choose(b, tb._cat_state(b), 0), ("small", 0))
        self.assertEqual(tb._cat_choose(b, tb._cat_state(b), 3), ("small", 0))     # tabs hidden
        b.tab_extents[-1] = ext(-1, 50, 50)                         # "+ New tab" one line (quests off)
        self.assertEqual(tb._cat_choose(b, tb._cat_state(b), 3), ("text", 0))

    def test_off_and_the_fall_backs(self):
        tb = self.tb
        b = sidebar(5)
        open(self.kitty_path("cat-off"), "w").close()
        self.assertEqual(tb._cat_choose(b, tb._cat_state(b), 0), ("off", 0))
        os.remove(self.kitty_path("cat-off"))
        tb._internals["ok"] = None                                  # the fake kitty has no Screen
        self.assertFalse(tb._cat_possible())
        self.assertEqual(tb._cat_choose(b, tb._cat_state(b), 0), ("text", 0))
        tb._internals["ok"] = True
        tb._cat_state(b)["failed"] = True                           # kitty took no pictures
        self.assertEqual(tb._cat_choose(b, tb._cat_state(b), 0), ("text", 0))

    def test_the_frame_size_is_never_scaled_up(self):
        tb = self.tb
        for ch in range(10, 120):
            rows = tb._cat_rows(ch)
            self.assertLessEqual(rows * ch, 384)
            self.assertGreaterEqual(tb._cat_size(rows * ch), rows * ch)
        self.assertEqual(tb._cat_size(80), 96)
        self.assertEqual(tb._cat_size(160), 192)


class PicturesStay(CatCase):
    """Every frame is sent once with a placement that's never drawn (so a redraw's erase can't free
    it); after each redraw the cat (and its mouth) is put back; it stays inside the sidebar."""
    def ready(self, b=None):
        tb = self.tb
        b = b or sidebar(5)
        tm = FakeTabManager([FakeTab()])
        tm.tab_bar = b
        self.boss.all_tab_managers = [tm]
        self.boss.active_tab_manager = tm
        st = tb._cat_state(b)
        st["mode"], st["pad"] = tb._cat_choose(b, st, 0)
        self.assertEqual(st["mode"], "floor")
        tb._cat_settle(b, st)
        b._vye_cat_wid, b._vye_cat_screen = tm.tabs[0].windows[0].id, b.screen      # (adopted)
        self.boss.window_id_map = {b._vye_cat_wid: R(os_window_id=1)}
        self.assertTrue(tb._cat_ready(tm, b, st))
        return tm, b, st

    def test_upload_keep_alive_and_put_back(self):
        tb = self.tb
        tm, b, st = self.ready()
        sent = b"".join(b.screen.fed)
        ch = tb._ch()
        for name in ch.FRAMES + tuple(f"mouth-{m}" for m in ch.MOUTHS):
            iid = tb._cat_iid(name)
            self.assertIn(f"a=t,f=100,i={iid},q=2".encode(), sent)
            self.assertIn(f"a=p,U=1,i={iid},p={tb.KEEP_P},c=1,r=1,q=2".encode(), sent)   # kept alive
        b.screen.fed.clear()
        tb._cat_settle(b, st)                                       # a redraw: put back at once
        placed = b"".join(b.screen.fed)
        self.assertIn(f"a=p,i={tb._cat_iid('idle')},p={tb.BODY_P},r=6".encode(), placed)          # large: 6 rows
        self.assertIn(f"a=p,i={tb._cat_iid('mouth-w')},p={tb.MOUTH_P},r=6".encode(), placed)   # its mouth over it
        b.screen.fed.clear()
        self.assertFalse(tb._cat_place(b, st))                      # nothing changed: nothing sent
        self.assertEqual(b.screen.fed, [])
        st["queue"] = [["blink", 1]]
        self.assertTrue(tb._cat_place(b, st))
        swap = b"".join(b.screen.fed)
        self.assertLess(swap.index(f"a=p,i={tb._cat_iid('blink')}".encode()),
                        swap.index(f"a=d,d=i,i={tb._cat_iid('idle')}".encode()))       # new, then old off

    def test_it_stays_inside_the_sidebar(self):
        tb = self.tb
        tm, b, st = self.ready()
        g = st["geom"]
        self.assertEqual(st["y"], g["floor_y"])
        self.assertEqual(g["floor_y"] + g["px"], b.screen.lines * 20)    # its feet on the sidebar's bottom
        spot = tb._visit_spot(b, st, 3)
        self.assertIsNotNone(spot)
        drawn = g["vpx"] * tb._nine().RIGHT_EDGE                   # (the frame is empty right of that)
        self.assertAlmostEqual(spot[0] + drawn, g["width"])          # all of what's drawn inside, flush
        st["x"] = 10 ** 6
        tb._cat_settle(b, st)
        self.assertLessEqual(st["x"] + g["px"], g["width"])          # on the floor: all of the frame

    def test_asleep_at_night_awake_to_talk(self):
        tb = self.tb
        tm, b, st = self.ready()
        tb._night = lambda: True
        tb._cat["quiet_since"] = time.monotonic()
        self.assertEqual(tb._cat_frame(st, time.monotonic()), "sleepy")
        st["bubble"] = {"items": [{"key": "x", "action": None}], "sel": 0}
        self.assertEqual(tb._cat_frame(st, time.monotonic()), "idle")   # talking: awake
        tb._night = lambda: False
        st["bubble"] = None
        self.assertEqual(tb._cat_frame(st, time.monotonic()), "idle")


class CatSize(CatCase):
    """Large (the floating cat's 128 px, as near as whole rows get) unless the setting says medium or
    small; a busy sidebar makes it smaller before it gives up the floor."""
    def choose(self, n_tabs, size=None):
        tb = self.tb
        if size:
            with open(self.kitty_path("cat-size"), "w") as f:
                f.write(size + "\n")
        tb._cat_prefs["at"] = -1e9                                  # (as at startup: read now)
        b = sidebar(n_tabs)
        st = tb._cat_state(b)
        return tb._cat_choose(b, st, 0), st.get("rows")

    def test_sizes_and_shrinking_to_fit(self):
        self.assertEqual(self.choose(5), (("floor", 0), 6))          # 20 px rows: 128 px is 6 rows (120 px)
        self.assertEqual(self.choose(14), (("floor", 6), 6))         # 31 rows of tabs: 7 left
        self.assertEqual(self.choose(15), (("floor", 5), 5))         # 5 left: medium (104 px: 5 rows)
        self.assertEqual(self.choose(16)[0], ("small", 0))           # 3 left: at the end of "+ New tab"
        self.assertEqual(self.choose(5, "medium"), (("floor", 0), 5))
        self.assertEqual(self.choose(5, "small"), (("floor", 0), 4))
        self.assertEqual(self.choose(15, "small"), (("floor", 4), 4))

    def test_a_new_setting_lays_it_out_again(self):
        tb = self.tb
        now = 1000.0
        tb._cat_prefs_check(now)
        self.assertFalse(tb._cat_prefs_check(now + 2))
        with open(self.kitty_path("cat-size"), "w") as f:
            f.write("small\n")
        self.assertFalse(tb._cat_prefs_check(now + 2.5))            # (once a second)
        self.assertTrue(tb._cat_prefs_check(now + 3.1))
        self.assertEqual(tb._cat_prefs["size"], "small")

    def test_drawn_at_the_size_chosen(self):
        tb = self.tb
        b = sidebar(5)
        st = tb._cat_state(b)
        st["mode"], st["pad"] = tb._cat_choose(b, st, 0)
        tb._cat_settle(b, st)
        g = st["geom"]
        self.assertEqual((g["rows"], g["px"], g["size"]), (6, 120, 192))   # the 192 px frames, scaled down
        self.assertEqual(g["floor_y"] + g["px"], b.screen.lines * 20)
        self.assertEqual((g["vrows"], g["vpx"]), (5, 100))         # by a tab: a size smaller (medium)
        spot = tb._visit_spot(b, st, 3)
        self.assertLessEqual(spot[0] + g["vpx"] * tb._nine().RIGHT_EDGE, g["width"])


class OneNineAtATime(CatCase):
    """While the floating cat (cat-float.py) runs, the sidebar's steps aside: no drawn cat, no text
    cat either; it comes back when the floating one stops."""
    def float_lock(self, pid):
        os.makedirs(self.tb.QUEST_DIR, exist_ok=True)
        with open(os.path.join(self.tb.QUEST_DIR, "cat-float.lock"), "w") as f:
            f.write(f"{pid}\n" if pid else "")

    def test_it_steps_aside(self):
        tb = self.tb
        self.assertFalse(tb._float_running())                       # no lock file
        self.float_lock(0)
        self.assertFalse(tb._float_running())                       # a launcher that ended
        if os.path.isdir("/proc"):                                  # (macOS has none: the pid alone counts)
            self.float_lock(os.getpid())
            self.assertFalse(tb._float_running())                   # a pid that isn't cat-float.py
        pid = os.posix_spawn(sys.executable, [sys.executable, "-c", "import time; time.sleep(30)",
                                              "cat-float.py"], dict(os.environ))
        try:
            self.float_lock(pid)
            self.assertTrue(tb._float_running())
            tb._cat_prefs["at"] = -1e9
            b = sidebar(5)
            st = tb._cat_state(b)
            self.assertTrue(tb._cat_prefs_check(time.monotonic()))
            self.assertEqual(tb._cat_choose(b, st, 0), ("off", 0))
            self.assertEqual(tb._cat_face(), "")                    # nor the text cat
        finally:
            os.kill(pid, 9)
            os.waitpid(pid, 0)
        self.assertFalse(tb._float_running())                       # it stopped (its pid left behind)
        tb._cat_prefs["at"] = -1e9
        self.assertTrue(tb._cat_prefs_check(time.monotonic()))
        self.assertEqual(tb._cat_choose(b, st, 0), ("floor", 0))   # back
        self.assertNotEqual(tb._cat_face(), "")


class Clicks(CatCase):
    """The bubble is on top of everything, then the current tab's ×, then the cat, then the rest."""
    def test_what_a_click_lands_on(self):
        tb = self.tb
        b = sidebar(5)
        a = FakeTab()
        tm = FakeTabManager([a])
        tm.tab_bar, tm.active_tab = b, a
        b.tab_extents[1] = ext(a.id, 2, 3)
        st = tb._cat_state(b)
        st.update(mode="floor", geom={"px": 80, "width": 310, "cw": 10, "ch": 20, "floor_y": 680, "rows": 4,
                                      "height": 760, "size": 96, "lines": 38, "cols": 31},
                  x=200.0, y=20.0, shown=("s", "idle", "", 0, 0, 4))
        tb._buttons.setdefault("close_cols", {})[a.id] = 28
        tb._buttons.setdefault("close_row", {})[1] = 2
        self.assertEqual(tb._region(tm, 285, 45), ("close",))       # × beats the cat over it
        self.assertEqual(tb._region(tm, 240, 75), ("cat",))
        st["bubble"] = {"image": True, "placed": (0,), "at": (0.0, 30.0), "items": [{}], "sel": 0,
                        "spec": {"w": 300, "h": 100, "regions": [(270, 0, 300, 25, "quit"), (9, 60, 100, 85, "do")]}}
        self.assertEqual(tb._region(tm, 285, 40), ("bubble", "quit"))   # the bubble's × beats everything
        self.assertEqual(tb._region(tm, 50, 100), ("bubble", "do"))
        self.assertEqual(tb._region(tm, 150, 50), ("bubble", None))     # on it, between buttons: nothing
        self.assertIsNone(tb._region(tm, 50, 300))


class Readable(CatCase):
    """The bubble's words and buttons read in both themes (text 4.5:1), here and in the overlay."""
    def test_both_themes(self):
        tb = self.tb
        for theme in (tb.THEME_FALLBACK, LIGHT_THEME):
            with mock.patch.object(tb, "_theme", lambda t=theme: dict(t)):
                c = tb._bubble_colours()
            for fg in ("fg", "muted", "close"):
                self.assertGreaterEqual(tb._contrast(c[fg], c["bg"]), 4.5, (fg, theme is LIGHT_THEME))
            for chip in ("do", "next"):
                fill, ink = c[chip]
                self.assertGreaterEqual(tb._contrast(ink, fill), 4.5, (chip, theme is LIGHT_THEME))
            self.assertNotEqual(c["do"][0], c["next"][0])          # two kinds of button, two fills
        ch = tb._ch()
        for colors in ({"foreground": "#ebe7f2", "background": "#17141f", "active_tab_background": "#e67e00",
                        "active_tab_foreground": "#17141f", "selection_background": "#4a3f5f",
                        "selection_foreground": "#f2eff7"},
                       {"foreground": "#1c1a21", "background": "#f7f6f9", "active_tab_background": "#00525a",
                        "active_tab_foreground": "#ffffff", "selection_background": "#a9d0d4",
                        "selection_foreground": "#888888"}):          # (a pair too faint: swapped)
            chips = ch.theme_chips(colors)
            import re
            for name in ("do", "next"):
                nums = [int(x) for x in re.findall(r"\d+", chips[name])]
                fill, ink = tuple(nums[2:5]), tuple(nums[7:10])
                self.assertGreaterEqual(tb._contrast(ink, fill), 4.5, (name, colors["background"]))


THEME_FILES = ("cosmic-dark.conf", "cosmic-light.conf", "dark-theme.auto.conf", "light-theme.auto.conf",
               "no-preference-theme.auto.conf")


def theme_file(name: str) -> dict:
    """A theme's colours as (r, g, b), read from config/<name> (every `name #rrggbb` line)."""
    import re
    out = {}
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config", name), encoding="utf-8") as f:
        for line in f:
            m = re.match(r"^(\w+)\s+#([0-9a-fA-F]{6})\b", line)
            if m:
                out[m.group(1)] = tuple(int(m.group(2)[i:i + 2], 16) for i in (0, 2, 4))
    return out


class ReadableInEveryTheme(CatCase):
    """The bubble's colours worked out from each theme file kitty can load: the words 4.5:1 on the
    card, the count and × quieter but still 4.5:1, every title in its line's colour (its hue kept)
    at nine.py's TITLE_CONTRAST, both chips' words 4.5:1 on their fills and each chip's edge showing
    on the card. A palette change that breaks one fails here."""
    def colours_for(self, name):
        tb = self.tb
        t = theme_file(name)
        theme = {k: t.get(k, v) for k, v in tb.THEME_FALLBACK.items()}
        with mock.patch.object(tb, "_theme", lambda: dict(theme)):
            return t, tb._bubble_colours()

    def test_each_theme_file(self):
        tb = self.tb
        nine = tb._nine()
        kinds = tb._ch().KIND_COLOUR
        for name in THEME_FILES:
            t, c = self.colours_for(name)
            bg = c["bg"]
            self.assertEqual(bg, t["background"], name)                        # the terminal's own card
            self.assertGreaterEqual(tb._contrast(c["fg"], bg), 4.5, name)
            for k in ("muted", "close"):
                self.assertGreaterEqual(tb._contrast(c[k], bg), 4.5, (name, k))
                self.assertLess(tb._contrast(c[k], bg), tb._contrast(c["fg"], bg), (name, k))   # quieter
            self.assertGreaterEqual(tb._contrast(c["border"], bg), 3.0, name)
            for chip in ("do", "next"):
                fill, ink = c[chip]
                self.assertGreaterEqual(tb._contrast(ink, fill), 4.5, (name, chip))
                self.assertGreaterEqual(tb._contrast(fill, bg), nine.CHIP_EDGE, (name, chip))
            for kind, n in kinds.items():
                title = nine.title_colour(t[f"color{n}"], c)
                self.assertGreaterEqual(tb._contrast(title, bg), nine.TITLE_CONTRAST, (name, kind))
                self.assertNotEqual(title, c["fg"], (name, kind))              # still its colour
                hue = [x - min(t[f"color{n}"]) for x in t[f"color{n}"]]
                self.assertEqual(max(range(3), key=lambda i: [x - min(title) for x in title][i]),
                                 max(range(3), key=lambda i: hue[i]), (name, kind))   # (the same leading channel)

    def test_the_bubble_draws_with_them(self):
        """What the bubble picture is drawn with: the title in its deepened colour, the words in
        the theme's text colour, the count muted (the light theme, a joke: palette colour 5, the
        lowest of them, 4.77:1 on the card as it is)."""
        tb = self.tb
        t, c = self.colours_for("cosmic-light.conf")
        theme = {k: t.get(k, v) for k, v in tb.THEME_FALLBACK.items()}
        drawn = []

        def text(wid, s, col, *a):
            drawn.append((s, ((col >> 16) & 255, (col >> 8) & 255, col & 255)))
            return bytes(4 * 7 * len(s) * 18), 7 * len(s)
        self.fdt.draw_single_line_of_text = text
        tm, b, st = PicturesStay.ready(self)
        with mock.patch.object(tb, "_theme", lambda: dict(theme)), \
                mock.patch.object(tb, "_palette", lambda n: t[f"color{n}"]):
            tb._bubble_open(tm, b, st, [{"kind": "joke", "key": "joke:x", "title": "Today's joke",
                                         "text": "git purr", "action": None},
                                        {"kind": "tip", "key": "tip:x", "title": "Today's tip", "text": "x",
                                         "action": None}], prompted=True)
        self.assertTrue(st["bubble"]["image"])
        colour = {s: rgb for s, rgb in drawn}
        title = colour["Today's joke"]
        self.assertEqual(title, tb._nine().title_colour(t["color5"], c))
        self.assertGreaterEqual(tb._contrast(title, t["background"]), 5.5)
        self.assertEqual(colour["git purr"], c["fg"])
        self.assertEqual(colour["1/2"], c["muted"])

    def test_the_quest_lines_count_is_text(self):
        """Under "+ New tab": gold (palette 3) on the ★ only, a mark (3:1); the count after it is
        text in the tab's own colour (gold is 4.37:1 on the light theme's tabs, under 4.5)."""
        tb = self.tb
        line = tb._quest_line(30)
        self.assertTrue(line.startswith(f"{tb.GOLD} ★{tb.FG}0"), repr(line))
        t = theme_file("cosmic-light.conf")
        self.assertGreaterEqual(tb._contrast(t["color3"], t["inactive_tab_background"]), 3.0)   # the ★
        self.assertGreaterEqual(tb._contrast(t["inactive_tab_foreground"], t["inactive_tab_background"]), 4.5)


class SaysItOnce(CatCase):
    """A tab that starts waiting is announced once: not again on the next polls, nor after the
    bubble closes; a new wait is news again."""
    def test_once_per_event(self):
        tb = self.tb
        b = sidebar(3)
        w = FakeWindow("blocked")
        t = FakeTab(w)
        tm = FakeTabManager([FakeTab(), t])
        tm.tab_bar = b
        self.boss.all_tab_managers = [tm]
        tb._prev_state[w.id] = "blocked"
        st = tb._cat_state(b)
        st["mode"] = "text"
        tb._cat["waiting_tab"] = t.id
        tb._blocked_since[t.id] = 100.0
        opened = 0
        for i in range(50):
            tb._cat_talk["last"] = -1e9                             # (no 3-minute gap in the way)
            tb._cat_speak_up(tm, b, st, ["waiting"], 1000.0 + i)
            if st["bubble"] is not None:
                opened += 1
                self.assertIn("waiting", st["bubble"]["items"][0]["key"])
                st["bubble"] = None
        self.assertEqual(opened, 1)
        tb._blocked_since[t.id] = 5000.0                            # it waits again later: news
        tb._cat_talk["last"] = -1e9
        tb._cat_speak_up(tm, b, st, ["waiting"], 6000.0)
        self.assertIsNotNone(st["bubble"])

    def test_quiet_when_told_or_typing(self):
        tb = self.tb
        b = sidebar(3)
        tm = FakeTabManager([FakeTab(FakeWindow("blocked"))])
        tm.tab_bar = b
        self.boss.all_tab_managers = [tm]
        st = tb._cat_state(b)
        st["mode"] = "text"
        with open(self.kitty_path("cat-talk"), "w") as f:
            f.write("off\n")
        tb._cat_speak_up(tm, b, st, ["waiting"], 1000.0)
        self.assertIsNone(st["bubble"])
        os.remove(self.kitty_path("cat-talk"))
        tb._cat_talk["typing"]["at"] = time.monotonic()             # you're typing
        tb._cat_speak_up(tm, b, st, ["waiting"], time.monotonic())
        self.assertIsNone(st["bubble"])

    def test_next_walks_forward_then_says_thats_all(self):
        tb = self.tb
        b = sidebar(3)
        tm = FakeTabManager([FakeTab()])
        tm.tab_bar = b
        self.boss.all_tab_managers = [tm]
        st = tb._cat_state(b)
        st["mode"] = "text"
        tb._cat_clicked(tm)
        self.assertIsNotNone(st["bubble"])
        keys = [tb._bubble_item(st["bubble"])["key"]]
        for _ in range(30):
            tb._bubble_do(tm, "next")
            keys.append(tb._bubble_item(st["bubble"])["key"])
            if keys[-1] == "all-said":
                break
        self.assertEqual(keys[-1], "all-said")
        self.assertEqual(len(keys[:-1]), len(set(keys[:-1])))         # nothing twice
        tb._bubble_close(tm, st)
        tb._cat_clicked(tm)                                         # again: today's lines were said
        again = [s["kind"] for s in st["bubble"]["items"]]
        self.assertTrue(all(k in ("hello", "waiting", "done", "error", "badge") for k in again), again)


class NewsAboutTheRightTab(CatCase):
    """A wait is news per tab, not by how many wait; the news names the tab it's about."""
    def setUp(self):
        super().setUp()
        self.tb._cat_talk["tip_at"] = float("inf")              # (no tip of the day in the way)
    def test_a_new_wait_while_another_ends(self):
        tb = self.tb
        wa, wb = FakeWindow("blocked"), FakeWindow("working")
        ta, tbb = FakeTab(wa), FakeTab(wb)
        tm = self.window(FakeTab(), ta, tbb)
        tm.tab_bar = sidebar(3)
        st = tb._cat_state(tm.tab_bar)
        st["mode"] = "text"
        heard = []
        with mock.patch.object(tb, "_cat_speak_up", lambda tm, bar, st, events, now, force=False: heard.append(events)):
            tb._tick()                                              # the first look: nothing new
            tb._tick()
            wa.program_status.state, wb.program_status.state = "working", "blocked"   # A stops as B starts
            tb._tick()
            self.assertEqual(tb._cat["blocked"], 1)                 # (the total didn't change)
            self.assertIn(["waiting"], heard)
            heard.clear()
            for _ in range(5):                                      # B still waits: not news again
                tb._tick()
            self.assertNotIn(["waiting"], heard)
        self.assertEqual(tb._cat["waiting_tab"], tbb.id)

    def speak(self, *tabs, active=0):
        tm = self.window(*tabs, active=active)
        tm.tab_bar = sidebar(len(tabs))
        st = self.tb._cat_state(tm.tab_bar)
        st["mode"] = "text"
        return tm, st

    def test_the_tab_that_just_finished(self):
        tb = self.tb
        wa, wb = FakeWindow("done"), FakeWindow("done")
        ta, tbb = FakeTab(wa), FakeTab(wb)
        tm, st = self.speak(FakeTab(), ta, tbb)
        tb._prev_state.update({wa.id: "done", wb.id: "done"})       # A finished a while ago, B just now
        tb._cat.update(done_at=500.0, done_tab=tbb.id)
        tb._cat_talk["last"] = -1e9
        tb._cat_speak_up(tm, tm.tab_bar, st, ["done"], 1000.0)
        item = tb._bubble_item(st["bubble"])
        self.assertEqual(item["action"], ("focus", tbb.id))
        self.assertEqual(item["key"], f"done:{tbb.id}@500.0")

    def test_a_plain_command_is_not_announced_as_another_tab(self):
        tb = self.tb
        wa = FakeWindow("done")
        ta, plain = FakeTab(wa), FakeTab()
        tm, st = self.speak(FakeTab(), ta, plain)
        tb._prev_state[wa.id] = "done"                              # A (an agent) finished earlier
        tb._cat.update(done_at=500.0, done_tab=plain.id)            # then a command in a plain tab
        tb._cat_talk["last"] = -1e9
        tb._cat_speak_up(tm, tm.tab_bar, st, ["done"], 1000.0)
        self.assertIsNone(st["bubble"])                             # not "A finished" again


class GoThere(CatCase):
    """Go there in the bubble goes to the tab, also when it's in another kitty window."""
    def test_another_kitty_window(self):
        tb = self.tb
        calls = []

        class Manager(FakeTabManager):
            def set_active_tab(self, tab):
                calls.append(("tab", self.os_window_id, tab.id))
        here, there = FakeTab(), FakeTab()
        tm1, tm2 = Manager([here], 1), Manager([there], 2)
        tm1.tab_bar, tm2.tab_bar = sidebar(1), sidebar(1)
        self.boss.all_tab_managers = [tm1, tm2]
        self.boss.set_active_window = lambda w, switch_os_window_if_needed=False: calls.append(
            ("window", w.id, switch_os_window_if_needed))
        for tm, tab, want in ((tm1, there, ("window", there.active_window.id, True)), (tm1, here, ("tab", 1, here.id))):
            st = tb._cat_state(tm.tab_bar)
            st["mode"] = "text"
            st["bubble"] = {"items": [{"kind": "waiting", "key": "k", "action": ("focus", tab.id)}], "sel": 0,
                            "image": False, "prompted": True}
            calls.clear()
            tb._bubble_do(tm, "do")
            self.assertEqual(calls, [want])
            self.assertIsNone(st["bubble"])


    def test_the_bubble_goes_once_you_go_to_its_tab(self):
        tb = self.tb
        here, there = FakeTab(), FakeTab()
        tm = FakeTabManager([here, there], 1)
        tm.tab_bar = sidebar(1)
        self.boss.all_tab_managers = [tm]
        st = tb._cat_state(tm.tab_bar)
        st["mode"] = "text"

        def bubble(tab):
            st["bubble"] = {"items": [{"kind": "waiting", "key": "k", "action": ("focus", tab.id)}], "sel": 0,
                            "image": False, "prompted": False, "close_at": float("inf")}
        tm.active_tab = here
        bubble(there)
        tb._bubble_tick(tm, tm.tab_bar, st, 1.0)
        self.assertIsNotNone(st["bubble"])                 # still away from tab "there"
        tm.active_tab = there                               # Ctrl+Alt+U, a click, Alt+N
        tb._bubble_tick(tm, tm.tab_bar, st, 2.0)
        self.assertIsNone(st["bubble"])
        bubble(there)                                       # opened while already there: it stays
        tb._bubble_tick(tm, tm.tab_bar, st, 3.0)
        self.assertIsNotNone(st["bubble"])


class OverlaysFollowTheFrame(PicturesStay):
    """The mouth is drawn for the sitting head: it goes over those frames only, at the body's
    place and size, and comes off for any other (walking, hopping, nodding, asleep)."""
    def test_mouth_only_with_its_frames(self):
        tb = self.tb
        tm, b, st = self.ready()
        ch = tb._ch()
        tb._cat_place(b, st, force=True)
        for frame in ch.FRAMES:
            b.screen.fed.clear()
            st["queue"] = [[frame, 1]]
            tb._cat_place(b, st, force=True)
            sent = b"".join(b.screen.fed)
            mouth_puts = [m for m in ch.MOUTHS if f"a=p,i={tb._cat_iid('mouth-' + m)},p={tb.MOUTH_P}".encode() in sent]
            if frame in ch.MOUTH:
                self.assertEqual(mouth_puts, [ch.MOUTH[frame]], frame)
                body = sent[sent.index(f"a=p,i={tb._cat_iid(frame)},".encode()):]
                mouth = sent[sent.index(f"a=p,i={tb._cat_iid('mouth-' + ch.MOUTH[frame])},".encode()):]
                keys = lambda c: [kv for kv in c.split(b"\x1b")[0].split(b",") if kv[:2] in (b"r=", b"X=", b"Y=")]  # noqa: E731
                self.assertEqual(keys(body), keys(mouth), frame)    # the same place and size
            else:
                self.assertEqual(mouth_puts, [], frame)
            st["queue"] = []
            b.screen.fed.clear()
            tb._cat_place(b, st)                                    # back to sitting
            sent = b"".join(b.screen.fed)
            if frame not in ch.MOUTH:
                self.assertIn(f"a=p,i={tb._cat_iid('mouth-w')},p={tb.MOUTH_P}".encode(), sent, frame)
        b.screen.fed.clear()
        st["queue"] = [["walk-right-2", 1]]
        tb._cat_place(b, st)
        sent = b"".join(b.screen.fed)
        self.assertIn(f"a=d,d=i,i={tb._cat_iid('mouth-w')},p={tb.MOUTH_P}".encode(), sent)   # its mouth off


class EyesFollowTheMouse(PicturesStay):
    """The eyes: a patch over the sitting poses whose eyes are open and look ahead, at the body's
    place and size, the way the pointer is; sent only when that way changes; the old patch off.
    Where the pointer is: the terminal window whose last pointer cell changed, or a drag over the
    sidebar. Only now and then (a spell of interest, the cat's dice); ahead once it rests, while
    the cat sleeps, walks or talks, or with kitty-cat eyes off."""
    def test_every_patch_is_kept_alive(self):
        tb = self.tb
        tm, b, st = self.ready()
        sent = b"".join(b.screen.fed)
        self.assertEqual(len(tb._eye_names()), 8)
        for name in tb._eye_names():
            iid = tb._cat_iid(name)
            self.assertIn(f"a=t,f=100,i={iid},q=2".encode(), sent)
            self.assertIn(f"a=p,U=1,i={iid},p={tb.KEEP_P},c=1,r=1,q=2".encode(), sent)
        ids = [tb._cat_iid(n) for n in tb._ch().FRAMES + tuple(f"mouth-{m}" for m in tb._ch().MOUTHS) + tb._eye_names()]
        self.assertEqual(len(set(ids)), len(ids))                   # no image id twice
        self.assertLess(max(ids), tb.BUB_BODY)

    def test_he_or_she_switches_the_frames(self):
        tb = self.tb
        tm, b, st = self.ready()
        size = st["geom"]["size"]
        cat = tb._cat_dir()

        def read(*p):
            with open(os.path.join(cat, *p), "rb") as f:
                return f.read()
        self.assertEqual(tb._cat_png(size, "idle"), read(str(size), "idle.png"))     # she: the bow
        with open(self.kitty_path("cat-gender"), "w") as f:
            f.write("he\n")
        tb._cat_prefs["at"] = -1e9
        self.assertTrue(tb._cat_prefs_check(1000.0))                 # changed: laid out again
        self.assertEqual(tb._cat_png(size, "idle"), read("he", str(size), "idle.png"))
        self.assertNotEqual(tb._cat_png(size, "idle"), read(str(size), "idle.png"))
        self.assertEqual(tb._cat_png(size, "mouth-w"), read(str(size), "mouth-w.png"))   # (shared)
        b.screen.fed.clear()
        self.assertTrue(tb._cat_ready(tm, b, st))                    # his frames sent
        self.assertIn(f"a=t,f=100,i={tb._cat_iid('idle')}".encode(), b"".join(b.screen.fed))
        b.screen.fed.clear()
        self.assertTrue(tb._cat_ready(tm, b, st))
        self.assertEqual(b.screen.fed, [])                          # then not again
        os.remove(self.kitty_path("cat-gender"))
        tb._cat_prefs["at"] = -1e9
        self.assertTrue(tb._cat_prefs_check(1001.0))
        self.assertTrue(tb._cat_ready(tm, b, st))                    # hers again
        self.assertIn(f"a=t,f=100,i={tb._cat_iid('idle')}".encode(), b"".join(b.screen.fed))
        self.assertEqual(tb._cat_png(size, "idle"), read(str(size), "idle.png"))

    def test_a_reload_that_brings_the_eyes_sends_them(self):
        tb = self.tb
        tm, b, st = self.ready()
        b.screen.grman.ids -= {tb._cat_iid(n) for n in tb._eye_names()}   # (loaded before there were eyes)
        b.screen.fed.clear()
        self.assertTrue(tb._cat_ready(tm, b, st))
        self.assertIn(f"a=t,f=100,i={tb._cat_iid('eyes-right')},q=2".encode(), b"".join(b.screen.fed))
        b.screen.fed.clear()
        self.assertTrue(tb._cat_ready(tm, b, st))
        self.assertEqual(b.screen.fed, [])                          # then not again

    def test_eyes_only_on_their_frames(self):
        tb = self.tb
        tm, b, st = self.ready()
        ch, nine = tb._ch(), tb._nine()
        st["eyes"] = "right"
        put = f"a=p,i={tb._cat_iid('eyes-right')},p={tb.EYES_P}".encode()
        for frame in ch.FRAMES:
            b.screen.fed.clear()
            st["queue"] = [[frame, 1]]
            tb._cat_place(b, st, force=True)
            sent = b"".join(b.screen.fed)
            if frame in nine.EYES_ON:
                self.assertIn(put, sent, frame)
                body = sent[sent.index(f"a=p,i={tb._cat_iid(frame)},".encode()):]
                eyes = sent[sent.index(put):]
                keys = lambda c: [kv for kv in c.split(b"\x1b")[0].split(b",") if kv[:2] in (b"r=", b"X=", b"Y=")]  # noqa: E731
                self.assertEqual(keys(body), keys(eyes), frame)     # the same place and size
            else:
                self.assertNotIn(put, sent, frame)
        for frame in ("blink", "wink", "surprised", "happy", "sleepy", "look-left", "point-left", "hop", "nod"):
            self.assertNotIn(frame, nine.EYES_ON)                   # shut, wide, or looking (or moving) already

    def test_sent_only_when_the_way_changes(self):
        tb = self.tb
        tm, b, st = self.ready()
        st["eyes"] = "right"
        tb._cat_place(b, st, force=True)
        b.screen.fed.clear()
        self.assertFalse(tb._cat_place(b, st))                      # nothing changed: nothing sent
        self.assertEqual(b.screen.fed, [])
        st["eyes"] = "up-right"
        self.assertTrue(tb._cat_place(b, st))
        sent = b"".join(b.screen.fed)
        self.assertIn(f"a=p,i={tb._cat_iid('eyes-up-right')},p={tb.EYES_P}".encode(), sent)
        self.assertIn(f"a=d,d=i,i={tb._cat_iid('eyes-right')},p={tb.EYES_P}".encode(), sent)   # the old one off
        self.assertNotIn(f"a=d,d=i,i={tb._cat_iid('idle')}".encode(), sent)                    # the body stays
        b.screen.fed.clear()
        st["eyes"] = ""                                             # ahead: the pose's own eyes
        self.assertTrue(tb._cat_place(b, st))
        sent = b"".join(b.screen.fed)
        self.assertIn(f"a=d,d=i,i={tb._cat_iid('eyes-up-right')},p={tb.EYES_P}".encode(), sent)
        self.assertNotIn(f"p={tb.EYES_P},r=".encode(), sent)
        st["eyes"] = "left"
        tb._cat_place(b, st)
        b.screen.fed.clear()
        tb._cat_unplace(b, st)
        self.assertIn(f"a=d,d=i,i={tb._cat_iid('eyes-left')},p={tb.EYES_P}".encode(), b"".join(b.screen.fed))

    def pointer(self, tm, left=310):
        """The tab's window: right of the sidebar, its pointer cell settable."""
        w = tm.tabs[0].windows[0]
        w.geometry = R(left=left, top=0, right=left + 790, bottom=760)
        w.cell = (0, 0)
        w.current_mouse_position = lambda: {"cell_x": w.cell[0], "cell_y": w.cell[1], "in_left_half_of_cell": True}
        return w

    def dice(self, roll=0.0, high=True):
        """The cat's dice pinned: random() gives roll; uniform() its high (or low) end."""
        d = mock.Mock()
        d.random = lambda: roll
        d.uniform = lambda a, b: b if high else a
        p = mock.patch.object(self.tb, "_cat_rng", d)
        p.start()
        self.addCleanup(p.stop)

    def test_the_window_whose_cell_moved_has_the_pointer(self):
        tb = self.tb
        tm, b, st = self.ready()
        w = self.pointer(tm)
        nine = tb._nine()
        t = 1000.0
        self.dice(0.0)                                               # always curious (a long spell)
        spell = mock.patch.object(nine, "EYES_SPELL", (60.0, 60.0))
        spell.start()
        self.addCleanup(spell.stop)
        tb._cat["quiet_since"] = t                                   # (awake)
        tb._gaze_sample(t)
        self.assertEqual(st["eyes"], "")                             # first look: old news, ahead
        w.cell = (60, st["y"] // 20)                                 # far right, the cat's height
        tb._gaze_sample(t + 0.25)
        self.assertEqual(st["eyes"], "right")
        w.cell = (60, 0)                                             # up there
        tb._gaze_sample(t + 0.5)
        self.assertEqual(st["eyes"], "up-right")
        tb._gaze_sample(t + 0.5 + nine.EYES_STILL - 0.1)
        self.assertEqual(st["eyes"], "up-right")                     # resting, not for long yet
        tb._gaze_sample(t + 0.5 + nine.EYES_STILL + 0.1)
        self.assertEqual(st["eyes"], "")                             # rested: back to looking at you
        w.cell = (61, 0)
        tb._cat_rng.uniform = lambda a, b: a                         # (the shortest cooldowns from here)
        with mock.patch.object(tb, "_cat_base", return_value=("asleep", "", "")):
            tb._gaze_sample(t + 20)
        self.assertEqual(st["eyes"], "")                             # asleep: nothing changes
        w.cell = (62, 0)
        tb._gaze_sample(t + 21)
        self.assertEqual(st["eyes"], "")                             # woken: where it went is old news
        w.cell = (62, 1)
        tb._gaze_sample(t + 21.25 + nine.EYES_COOL[0])
        self.assertEqual(st["eyes"], "up-right")                     # curious again
        t += nine.EYES_COOL[0]
        open(self.kitty_path("cat-eyes-off"), "w").close()           # kitty-cat eyes off
        tb._cat_prefs["at"] = -1e9
        tb._cat_prefs_check(t + 22)
        w.cell = (63, 0)
        tb._gaze_sample(t + 22)
        self.assertEqual(st["eyes"], "")
        os.remove(self.kitty_path("cat-eyes-off"))
        tb._cat_prefs["at"] = -1e9
        tb._cat_prefs_check(t + 23)
        w.cell = (64, 0)
        tb._gaze_sample(t + 23)
        self.assertEqual(st["eyes"], "")                             # (that spell ended: a cooldown)
        w.cell = (64, 1)
        tb._gaze_sample(t + 24 + nine.EYES_COOL[0])
        self.assertEqual(st["eyes"], "up-right")

    def test_now_and_then(self):
        tb = self.tb
        tm, b, st = self.ready()
        w = self.pointer(tm)
        nine = tb._nine()
        t = 1000.0
        tb._cat["quiet_since"] = t
        self.dice(0.9)                                               # not curious this time
        tb._gaze_sample(t)
        w.cell = (60, 0)
        tb._gaze_sample(t + 0.25)
        self.assertEqual(st["eyes"], "")
        self.dice(0.0)                                               # it keeps moving: no second roll
        w.cell = (61, 0)
        tb._gaze_sample(t + 0.5)
        self.assertEqual(st["eyes"], "")
        w.cell = (62, 0)                                             # it rested, now it moves again
        t += 0.5 + nine.EYES_REST
        tb._gaze_sample(t)
        self.assertEqual(st["eyes"], "up-right")                     # noticed
        w.cell = (63, 0)
        tb._gaze_sample(t + nine.EYES_SPELL[1])
        self.assertEqual(st["eyes"], "")                             # bored again, though it moves

    def test_not_while_walking_or_talking(self):
        tb = self.tb
        tm, b, st = self.ready()
        w = self.pointer(tm)
        nine = tb._nine()
        t = 1000.0
        tb._cat["quiet_since"] = t
        self.dice(0.0)
        tb._gaze_sample(t)
        st["path"] = [(0.0, st["y"])]                                # walking
        w.cell = (60, 0)
        tb._gaze_sample(t + 0.25)
        self.assertEqual(st["eyes"], "")
        st["path"] = []
        talking = mock.Mock()
        talking.done = lambda now: False
        st["bubble"] = {"reveal": talking}                           # talking
        w.cell = (61, 0)
        t += 0.25 + nine.EYES_REST
        tb._gaze_sample(t)
        self.assertEqual(st["eyes"], "")
        talking.done = lambda now: True                              # said it all: free to look
        w.cell = (62, 0)
        t += nine.EYES_REST
        tb._gaze_sample(t)
        self.assertEqual(st["eyes"], "up-right")

    def test_a_drag_over_the_sidebar_counts(self):
        tb = self.tb
        tm, b, st = self.ready()
        self.pointer(tm)
        t = 1000.0
        clock = mock.patch.object(tb.time, "monotonic", lambda: t + 0.05)   # one clock: _gaze_seen reads it
        clock.start()
        self.addCleanup(clock.stop)
        self.dice(0.0)                                               # curious
        tb._cat["quiet_since"] = t
        tb._gaze_sample(t)
        tb._gaze_seen(tm, 5, 10)                                     # a tab dragged at the top left
        tb._gaze_sample(t + 0.1)
        self.assertIn(st["eyes"], ("up", "up-left"))
        g = st["geom"]
        tb._gaze_seen(tm, st["x"] + g["px"] / 2, st["y"] + g["px"] * 0.6)   # on the cat itself (carried)
        tb._gaze_sample(t + 0.2)
        self.assertEqual(st["eyes"], "")                             # right in front of it: at you
        self.fdt.GLFW_MOUSE_BUTTON_LEFT, self.fdt.GLFW_PRESS, self.fdt.GLFW_RELEASE = 0, 1, 2
        self.assertFalse(tb._sidebar_click(tm, 7, 11, -1, 0))        # kitty's motion over the sidebar (not ours)
        self.assertEqual(st["gaze"]["at"], (7, 11))

    def test_a_broken_window_never_breaks_the_cat(self):
        tb = self.tb
        tm, b, st = self.ready()
        w = self.pointer(tm)
        st["eyes"] = "right"
        w.current_mouse_position = lambda: 1 / 0
        tb._gaze_sample(1000.0)
        self.assertEqual(st["eyes"], "")
        self.assertEqual(st["errors"], 0)


class Climbing(PicturesStay):
    """Up to a tab and back down in even hops: steady, inside the sidebar, the frames hop and
    hop-low, the place set by the time since the climb began (an uneven timer can't make it wobble)."""
    def test_hops_up_and_down(self):
        tb = self.tb
        tm, b, st = self.ready()
        g = st["geom"]
        top = (g["width"] - g["px"], 40.0)
        st["x"] = top[0]
        tb._cat_walk(st, top)
        self.assertEqual(st["path"], [top])                          # straight up from where it is
        nine = tb._nine()
        clock = [5000.0]
        seen = []
        steps = [0.02, 0.05, 0.033, 0.04, 0.01]                      # an uneven timer
        tb._cat["quiet_since"] = clock[0]                            # awake on the test's own timeline
        with mock.patch.object(tb.time, "monotonic", lambda: clock[0]), mock.patch.object(tb, "_timer_off"):
            start = clock[0]
            tb._cat_walk_tick()
            i = 0
            while st["path"] and i < 2000:
                clock[0] += steps[i % len(steps)]
                tb._cat_walk_tick()
                frame = st["shown"][1]
                seen.append((clock[0] - start, frame, st["shown"][4], st["y"]))
                i += 1
        self.assertEqual(st["path"], [])
        self.assertEqual(st["y"], 40.0)
        frames = {f for _, f, _, _ in seen[:-1]}
        self.assertEqual(frames, {"hop", "hop-low"})
        self.assertGreater(len(seen), 30)
        last = g["floor_y"]
        for el, frame, drawn, y in seen[:-1]:
            want, wf, done = nine.hop_at(g["floor_y"], 40.0, g["px"], el)
            low = g["floor_y"] + nine.LIFT[wf] * g["px"]          # (a hop frame drawn its lift lower:
            if not done:                                             # only empty rows past the bottom)
                self.assertEqual(drawn, int(round(min(max(0.0, want), low))), el)
            self.assertLessEqual(drawn, round(low))
            self.assertGreaterEqual(drawn, 0)
            self.assertLessEqual(y, last)                            # where it is (its bubble follows that):
            last = y                                                 # steadily up, no hops
        self.assertEqual(tb._cat_frame(st, clock[0]), "look-left" if st["spot"] == "visit" else "idle")
        tb._cat_go_home(st)                                          # and the same way down
        self.assertEqual(st["path"][0], (top[0], g["floor_y"]))


class NoBlinkOnANewSize(PicturesStay):
    """A new Cat size (or she/he) never leaves the sidebar without its cat, not even for a frame:
    kitty's redraw puts back the frames this Screen has, scaled to the new rows, and the new frames
    are placed again in the same turn they are sent (sending a picture under an id takes the old
    one's placements off)."""
    def redraw(self, b, st):
        tb = self.tb
        b.screen.redraw()
        st["mode"], st["pad"] = tb._cat_choose(b, st, 0)
        tb._cat_settle(b, st)

    def body(self, b):
        return {i for i, p in b.screen.grman.shown if p == self.tb.BODY_P}

    def test_every_step_shows_it(self):
        tb = self.tb
        tm, b, st = self.ready()
        self.redraw(b, st)
        self.assertTrue(self.body(b))
        clock = 1000.0
        for size, rows, frames in (("small", 4, 96), ("large", 6, 192), ("medium", 5, 192), ("small", 4, 96)):
            with open(self.kitty_path("cat-size"), "w") as f:
                f.write(size + "\n")
            clock += 2
            tb._cat_prefs["at"] = -1e9
            self.assertTrue(tb._cat_prefs_check(clock))
            self.redraw(b, st)                                       # the new layout: drawn at once
            self.assertTrue(self.body(b), size)
            self.assertIn(f"r={rows},".encode(), b.screen.fed[-1])
            b.screen.fed.clear()
            self.assertTrue(tb._cat_ready(tm, b, st))                # the timer: new frames, placed again
            self.assertTrue(self.body(b), size)
            self.assertEqual(st["loaded"], tb._cat_loaded(b.screen, st["geom"]))
            self.assertEqual(st["geom"]["size"], frames)
            self.redraw(b, st)
            self.assertTrue(self.body(b), size)
        with open(self.kitty_path("cat-gender"), "w") as f:     # and she → he the same
            f.write("he\n")
        tb._cat_prefs["at"] = -1e9
        self.assertTrue(tb._cat_prefs_check(clock + 2))
        self.redraw(b, st)
        self.assertTrue(self.body(b))
        tb._cat_ready(tm, b, st)
        self.assertTrue(self.body(b))

    def test_not_a_new_screens_old_frames(self):
        tb = self.tb
        tm, b, st = self.ready()
        b.screen = FakeScreen()                                     # (a new Screen: nothing in it yet)
        b.screen.redraw()
        st["mode"], st["pad"] = tb._cat_choose(b, st, 0)
        tb._cat_settle(b, st)
        self.assertEqual(b.screen.fed, [])                          # nothing placed that isn't there


class PointsWithoutHidingTheTab(PicturesStay):
    """Up to a tab it points at: a size smaller at the foot of the climb, crouched, before its first
    hop (its drawn right edge and its feet where they were, the size in between drawn smoothly), the
    hops even at that size, flush against the sidebar's right edge on a whole row; back down, its own
    size again once it has landed, and home."""
    def walk(self, st, clock, limit=3000):
        tb = self.tb
        seen = []
        for _ in range(limit):
            clock[0] += 1 / 30
            tb._cat_walk_tick()
            px = st["shown"][7]                                      # (drawn this tall)
            seen.append((st["shown"][1], st["shown"][3], st["shown"][4], st["shown"][5], px, st["x"], st["y"]))
            if not st["path"] and not tb._cat_growing(st, clock[0]):
                break
        return seen

    def test_there_and_back(self):
        tb = self.tb
        nine = tb._nine()
        tm, b, st = self.ready()
        g = st["geom"]
        st["x"] = st["home_x"] = 60.0
        clock = [5000.0]
        tb._cat["quiet_since"] = clock[0]
        with mock.patch.object(tb.time, "monotonic", lambda: clock[0]), mock.patch.object(tb, "_timer_off"):
            self.assertTrue(tb._cat_visit(tm, b, st, 3))
            up = self.walk(st, clock)
            spot = tb._visit_spot(b, st, 3)
            self.assertEqual((st["x"], st["y"]), spot)
            self.assertEqual(st["shown"][5], g["vrows"])             # a size smaller there
            self.assertEqual(spot[1] % g["ch"], 0)                   # on a whole row
            self.assertAlmostEqual(spot[0] + g["vpx"] * nine.RIGHT_EDGE, g["width"])   # flush
            e = next(e for e in b.tab_extents if e.tab_id == 3)
            paw = spot[1] + g["vpx"] * nine.PAW_AT
            self.assertTrue(e.y.start * g["ch"] <= paw <= (e.y.end + 1) * g["ch"])     # its paw at the tab
            self.assertEqual(tb._cat_frame(st, clock[0]), "look-left")
            tb._cat_go_home(st)
            down = self.walk(st, clock)
        self.assertEqual((st["x"], st["y"], st["shown"][5], bool(st.get("small"))), (60.0, g["floor_y"], g["rows"], False))
        for trip in (up, down):
            sizes = [r for _, _, _, r, _, _, _ in trip]
            self.assertEqual(sum(1 for a, c in zip(sizes, sizes[1:]) if a != c), 1)   # one change of size
            i = next(k for k in range(1, len(trip)) if trip[k][3] != trip[k - 1][3])
            (_, x0, y0, _, px0, _, _), (frame, x1, y1, _, px1, _, _) = trip[i - 1], trip[i]
            self.assertTrue(frame.startswith(("hop", "walk")), frame)
            # where it is drawn: its right edge and its feet where they were (a hop frame is drawn
            # its lift lower: nine.py's LIFT), at the foot of the climb or back on the floor
            self.assertAlmostEqual(x0 + px0 * nine.RIGHT_EDGE, x1 + px1 * nine.RIGHT_EDGE, delta=3.0)
            feet = y1 + px1 - nine.LIFT.get(frame, 0.0) * px1
            self.assertAlmostEqual(feet, y0 + px0 if trip is up else g["height"], delta=2.0)
            for frame, x, y, rows, px, _, _ in trip:                  # all of what's drawn inside
                self.assertLessEqual(x + px * nine.RIGHT_EDGE, g["width"] + 1)
                self.assertLessEqual(y + px, g["height"] + 1 + nine.LIFT.get(frame, 0.0) * px)   # (its lift: empty rows)
                if frame.startswith("walk"):
                    self.assertLessEqual(x + px, g["width"] + 1)    # (the walk frames are wider)
        for trip in (up, down):                                       # the size eases from one to the other
            pxs = [px for _, _, _, _, px, _, _ in trip]
            self.assertTrue(all(abs(b2 - a2) <= 0.4 * (g["px"] - g["vpx"]) for a2, b2 in zip(pxs, pxs[1:])))
        climb = [px for frame, _, _, _, px, _, _ in up if frame == "hop"]          # in the air: the visit size
        self.assertTrue(climb and all(px == g["vpx"] for px in climb))
        ys = [y for frame, _, _, _, _, _, y in up if frame.startswith("hop")]
        self.assertTrue(all(b2 <= a2 + 1e-9 for a2, b2 in zip(ys, ys[1:])))  # where it is: steadily up

    def screenshot(self, close_col=None):
        """The owner's screenshot: a search row, six two-line tabs one under the other, New tab, empty
        rows; Nine says tab 5 is done (and goes to point at it); tab 6 is the tab you're in."""
        tb = self.tb
        self.fdt.draw_single_line_of_text = lambda wid, s, col, *a: (bytes(4 * 7 * len(s) * 18), 7 * len(s))
        tb._cat_talk["tip_at"] = float("inf")
        rows = {-2: (0, 2), 1: (3, 4), 2: (5, 6), 3: (7, 8), 4: (9, 10), 5: (11, 12), 6: (13, 14), -1: (15, 16)}
        tm, b, st = self.ready(bar([ext(k, a, c) for k, (a, c) in rows.items()], lines=38))
        tm.active_tab = R(id=6)
        tb._buttons.setdefault("close_cols", {}).pop(6, None)
        if close_col is not None:
            tb._buttons["close_cols"][6] = close_col
        clock = [5000.0]
        tb._cat["quiet_since"] = clock[0]
        item = {"kind": "done", "key": "done:5", "title": "Finished",
                "text": "Tab 5 \u201cTidy the docs\u201d is done. Go there?", "action": ("focus", 5)}
        trip = []
        with mock.patch.object(tb.time, "monotonic", lambda: clock[0]), mock.patch.object(tb, "_timer_off"):
            tb._bubble_open(tm, b, st, [item], prompted=False)
            self.assertEqual(st["visit"], 5)
            for _ in range(3000):
                clock[0] += 1 / 120
                tb._cat_walk_tick()
                trip.append((st["bubble"]["placed"], st["shown"], dict(st["bubble"].get("tail_len") or {})))
                if not st["path"] and not tb._cat_growing(st, clock[0]):
                    break
            tb._cat_place(b, st, force=True)
        return tm, b, st, rows, trip

    def test_the_owners_screenshot(self):
        """It touches the cat: never over tab 5, nor over tab 6 (its ×, the row you're in), and its
        tail is the short one, reaching across no tab (v1.4.5 slid it under tab 6, the tail across it)."""
        tb = self.tb
        tm, b, st, rows, trip = self.screenshot()
        g = st["geom"]
        bub = st["bubble"]
        x, y = bub["at"]
        h = bub["spec"]["h"]
        ch = g["ch"]
        (t0, t1), (a0, a1) = rows[5], rows[6]
        self.assertLessEqual(min(y + h, (t1 + 1) * ch) - max(y, t0 * ch), 1)    # not over tab 5
        self.assertLessEqual(min(y + h, (a1 + 1) * ch) - max(y, a0 * ch), 1)    # nor tab 6 (its ×, its row)
        placed = bub["placed"]
        down, tail_on = placed[4], placed[7]
        self.assertTrue(tail_on)
        self.assertIn((tb.BUB_TAIL_DOWN if down else tb.BUB_TAIL_UP, tb.TAIL_P), b.screen.grman.shown)
        self.assertEqual(bub["tail_len"].get(down, 0), 0)                       # its own short tail
        th = bub["tails"][0][1]
        top, bottom = placed[3], placed[3] + th
        for k, (r0, r1) in rows.items():                                        # across no tab's row
            if k in (5, -1):
                continue
            for r in range(r0, r1 + 1):
                self.assertFalse(top <= r * ch and (r + 1) * ch <= bottom, (k, r, top, bottom))
        self.assertTrue(0 <= y and y + h <= g["height"])

    def test_never_over_the_active_tabs_x(self):
        """By a tab near the top it can't keep off the tab you're in: then it's made narrower, its
        right edge left of that tab's × (and the column left of it, where a click still closes)."""
        tb = self.tb
        self.fdt.draw_single_line_of_text = lambda wid, s, col, *a: (bytes(4 * 7 * len(s) * 18), 7 * len(s))
        tb._cat_talk["tip_at"] = float("inf")
        rows = {-2: (0, 2), 1: (3, 4), 2: (5, 6), 3: (7, 8), 4: (9, 10), 5: (11, 12), -1: (13, 14)}
        tm, b, st = self.ready(bar([ext(k, a, c) for k, (a, c) in rows.items()], lines=38))
        tm.active_tab = R(id=3)
        tb._buttons.setdefault("close_cols", {})[3] = 28
        clock = [5000.0]
        tb._cat["quiet_since"] = clock[0]
        item = {"kind": "done", "key": "done:1", "title": "Finished",
                "text": "Tab 1 \u201cFix the login bug\u201d is done. Go there?", "action": ("focus", 1)}
        with mock.patch.object(tb.time, "monotonic", lambda: clock[0]), mock.patch.object(tb, "_timer_off"):
            tb._bubble_open(tm, b, st, [item], prompted=False)
            for _ in range(3000):
                clock[0] += 1 / 120
                tb._cat_walk_tick()
                if not st["path"] and not tb._cat_growing(st, clock[0]):
                    break
            tb._cat_place(b, st, force=True)
        g = st["geom"]
        bub = st["bubble"]
        x, y = bub["at"]
        w, h = bub["spec"]["w"], bub["spec"]["h"]
        a0 = rows[3][0] * g["ch"]
        self.assertGreater(min(y + h, a0 + g["ch"]) - max(y, a0), 1)            # over tab 3's name row,
        self.assertLessEqual(x + w, (28 - 1) * g["cw"])                         # but left of its ×
        self.assertLess(w, g["width"] - 2 * tb._bubble_margin(g))
        for col in (27, 28):                                                    # a click there closes the tab
            self.assertIsNone(tb._bubble_hit(b, st, col * g["cw"] + 5, a0 + g["ch"] / 2))

    def test_switching_to_a_tab_under_it_makes_it_narrower(self):
        """The bubble was made while another tab was the one you're in; switching to the tab it sits
        over makes the picture again, narrower and left of that tab's ×."""
        tb = self.tb
        self.fdt.draw_single_line_of_text = lambda wid, s, col, *a: (bytes(4 * 7 * len(s) * 18), 7 * len(s))
        tb._cat_talk["tip_at"] = float("inf")
        rows = {-2: (0, 2), 1: (3, 4), 2: (5, 6), 3: (7, 8), 4: (9, 10), 5: (11, 12), -1: (13, 14)}
        tm, b, st = self.ready(bar([ext(k, a, c) for k, (a, c) in rows.items()], lines=38))
        tm.active_tab = R(id=2)
        tb._buttons.setdefault("close_cols", {}).update({3: 28, 2: 28})
        clock = [5000.0]
        tb._cat["quiet_since"] = clock[0]
        item = {"kind": "done", "key": "done:1", "title": "Finished",
                "text": "Tab 1 \u201cFix the login bug\u201d is done. Go there?", "action": ("focus", 1)}
        with mock.patch.object(tb.time, "monotonic", lambda: clock[0]), mock.patch.object(tb, "_timer_off"):
            tb._bubble_open(tm, b, st, [item], prompted=False)
            for _ in range(3000):
                clock[0] += 1 / 120
                tb._cat_walk_tick()
                if not st["path"] and not tb._cat_growing(st, clock[0]):
                    break
            tb._cat_place(b, st, force=True)
            g = st["geom"]
            wide = st["bubble"]["spec"]["w"]
            self.assertGreater(wide, (28 - 1) * g["cw"] - 8)                    # (tab 2 far off: full width)
            tm.active_tab = R(id=3)                                             # now in the tab under it
            tb._bubble_refit(tm, b, st, clock[0])
            tb._cat_place(b, st, force=True)
        x, y = st["bubble"]["at"]
        w, h = st["bubble"]["spec"]["w"], st["bubble"]["spec"]["h"]
        a0 = rows[3][0] * g["ch"]
        self.assertGreater(min(y + h, a0 + g["ch"]) - max(y, a0), 1)            # over tab 3's name row,
        self.assertLess(w, wide)                                                # made again, narrower,
        self.assertLessEqual(x + w, (28 - 1) * g["cw"])                         # left of its ×


class BubbleStaysPut(PicturesStay):
    """While Nine walks and hops up to the tab it talks about, the bubble waits where it will sit and
    doesn't move at all (it followed the cat, jumped when the cat changed size and flipped sides
    half way up: "bobbing up and down like crazy"); its tail comes when the cat is there; the cat is
    drawn in front of it on the way; nothing is sent again for the bubble while it climbs."""
    screenshot = PointsWithoutHidingTheTab.screenshot

    def test_still_all_the_way_up(self):
        tm, b, st, rows, trip = self.screenshot()
        cards = {p[:5] for p, _, _ in trip if p is not None}
        self.assertEqual(len(cards), 1, sorted(cards)[:5])                     # one place, the whole way
        ys = [shown[4] for _, shown, _ in trip]
        self.assertGreater(max(ys) - min(ys), 200)                              # (and the cat did climb)
        on_way = [p[7] for p, _, _ in trip[:-1]]
        self.assertFalse(any(on_way))                                           # no tail on the way
        self.assertTrue(trip[-1][0][7])                                         # there: its tail
        self.assertTrue(all(tl == {} for _, _, tl in trip))                     # never a tail made longer
        zs = [shown[8] for _, shown, _ in trip[:-1]]
        self.assertTrue(all(z == 6 for z in zs))                                # in front of it, on the way
        self.assertEqual(st["shown"][8], 0)                                     # behind it again, there

    def test_still_on_the_way_back_down(self):
        """Next to a line about no tab: it hops back down and walks home, the bubble already over
        its home on the floor and still all the way down (its tail follows it along the floor)."""
        tb = self.tb
        self.fdt.draw_single_line_of_text = lambda wid, s, col, *a: (bytes(4 * 7 * len(s) * 18), 7 * len(s))
        tb._cat_talk["tip_at"] = float("inf")
        tm, b, st = self.ready(sidebar(6))
        st["x"] = st["home_x"] = 60.0
        clock = [5000.0]
        tb._cat["quiet_since"] = clock[0]
        items = [{"kind": "waiting", "key": "waiting:4", "title": "Needs you", "text": "Tab 4 needs you.", "action": ("focus", 4)},
                 {"kind": "tip", "key": "tip:x", "title": "Tip", "text": "A tip.", "action": None}]
        with mock.patch.object(tb.time, "monotonic", lambda: clock[0]), mock.patch.object(tb, "_timer_off"):
            tb._bubble_open(tm, b, st, items, prompted=True)
            for _ in range(3000):
                clock[0] += 1 / 120
                tb._cat_walk_tick()
                if not st["path"] and not tb._cat_growing(st, clock[0]):
                    break
            top = st["y"]
            tb._bubble_do(tm, "next")
            cards, ys = set(), []
            for _ in range(3000):
                clock[0] += 1 / 120
                tb._cat_walk_tick()
                cards.add(st["bubble"]["placed"][:2])
                ys.append(st["y"])
                if not st["path"] and not tb._cat_growing(st, clock[0]):
                    break
        self.assertGreater(max(ys) - top, 200)                                  # (it did come down)
        self.assertEqual(len(cards), 1, cards)
        self.assertEqual(st["spot"], "floor")

    def test_inside_every_sidebar(self):
        """The bubble and its tail inside the sidebar on the way and once there, in a narrow sidebar,
        a short one and with big rows (as at font 20)."""
        tb = self.tb
        self.fdt.draw_single_line_of_text = lambda wid, s, col, *a: (bytes(4 * 7 * len(s) * 18), 7 * len(s))
        tb._cat_talk["tip_at"] = float("inf")
        for lines, cols, cw, ch in ((38, 31, 10, 20), (22, 31, 10, 20), (38, 22, 10, 20), (22, 22, 16, 30)):
            with self.subTest(lines=lines, cols=cols, ch=ch):
                rows = {-2: (0, 1)}
                for t in range(1, 7):
                    rows[t] = (2 * t, 2 * t + 1)
                rows[-1] = (14, 15)
                b = bar([ext(k, a, c) for k, (a, c) in rows.items()], lines=lines, columns=cols)
                b.cell_width, b.cell_height = cw, ch
                b.window_geometry = R(left=0, top=0, right=cols * cw, bottom=lines * ch)
                tm, b, st = self.ready(b)
                tm.active_tab = R(id=6)
                clock = [6000.0]
                tb._cat["quiet_since"] = clock[0]
                item = {"kind": "done", "key": "done:5", "title": "Finished",
                        "text": "Tab 5 “Tidy the docs” is done. Go there?", "action": ("focus", 5)}
                with mock.patch.object(tb.time, "monotonic", lambda: clock[0]), mock.patch.object(tb, "_timer_off"):
                    tb._bubble_open(tm, b, st, [item], prompted=False)
                    seen = []
                    for _ in range(3000):
                        clock[0] += 1 / 120
                        tb._cat_walk_tick()
                        seen.append(st["bubble"]["placed"])
                        if not st["path"] and not tb._cat_growing(st, clock[0]):
                            break
                g = st["geom"]
                spec = st["bubble"]["spec"]
                th = st["bubble"]["tails"][0][1]
                for x, y, tx, ty, down, *_ in [p for p in seen if p is not None]:
                    self.assertTrue(0 <= x and x + spec["w"] <= g["width"], (x, spec["w"], g["width"]))
                    self.assertTrue(0 <= y and y + spec["h"] <= g["height"], (y, spec["h"], g["height"]))
                    self.assertTrue(0 <= ty and ty + th <= g["height"] and 0 <= tx <= g["width"], (tx, ty))
                tb._bubble_close(tm, st)

    def test_one_card_placement_for_the_trip(self):
        import re
        tb = self.tb
        self.fdt.draw_single_line_of_text = lambda wid, s, col, *a: (bytes(4 * 7 * len(s) * 18), 7 * len(s))
        tb._cat_talk["tip_at"] = float("inf")
        tm, b, st = self.ready(sidebar(6))
        clock = [5000.0]
        tb._cat["quiet_since"] = clock[0]
        item = {"kind": "waiting", "key": "waiting:4", "title": "Needs you",
                "text": "Tab 4 needs you.", "action": ("focus", 4)}
        with mock.patch.object(tb.time, "monotonic", lambda: clock[0]), mock.patch.object(tb, "_timer_off"):
            tb._bubble_open(tm, b, st, [item], prompted=False)
            b.screen.fed.clear()
            for _ in range(3000):
                clock[0] += 1 / 120
                tb._cat_walk_tick()
                if not st["path"] and not tb._cat_growing(st, clock[0]):
                    break
        sent = b"".join(b.screen.fed)
        self.assertEqual(len(re.findall(rb"a=p,i=%d,p=%d," % (tb.BUB_BODY, tb.BUB_P), sent)), 0)   # placed once, at open
        tails = re.findall(rb"a=p,i=(%d|%d),p=%d," % (tb.BUB_TAIL_DOWN, tb.BUB_TAIL_UP, tb.TAIL_P), sent)
        self.assertEqual(len(tails), 1)                                         # once, when it's there
        self.assertNotIn(b"a=t,f=32", sent)                                     # nothing uploaded again


class BubbleFollowsTheCat(PicturesStay):
    """The open bubble is made again when the cat is drawn differently: new frames (a new Screen or
    size), a narrower sidebar, or the text cat (then in cells), the words said so far still said;
    and cat.txt is written from the cat's timer, never inside kitty's redraw."""
    def setUp(self):
        super().setUp()
        self.tb._cat_talk["tip_at"] = float("inf")              # (no tip of the day in the way)

    def open_picture(self):
        tb = self.tb
        self.fdt.draw_single_line_of_text = lambda wid, s, col, *a: (bytes(4 * 7 * len(s) * 18), 7 * len(s))
        tm, b, st = self.ready()
        tb._bubble_open(tm, b, st, [{"kind": "tip", "key": "tip:x", "title": "Tip", "text": "A short line to say.",
                                     "action": None}], prompted=True)
        self.assertTrue(st["bubble"]["image"])
        return tm, b, st

    def test_talking_is_cheap(self):
        """While it talks (the talk timer, 30 a second) the words change once a word, not once a
        letter, and only the words' placements are sent: the card and its tail stay put (nothing is
        uploaded either)."""
        import re
        tb = self.tb
        self.fdt.draw_single_line_of_text = lambda wid, s, col, *a: (bytes(4 * 7 * len(s) * 18), 7 * len(s))
        tm, b, st = self.ready()
        text = "Good afternoon! Nothing needs you right now. Two tabs are working."
        clock = [5000.0]
        with mock.patch.object(tb.time, "monotonic", lambda: clock[0]), \
                mock.patch.object(tb, "_timer_off"), mock.patch.object(tb, "_timer_on"):
            tb._bubble_open(tm, b, st, [{"kind": "hello", "key": "hello", "title": "Hello", "text": text,
                                         "action": None}], prompted=True)
            b.screen.fed.clear()
            r, ticks, sending = st["bubble"]["reveal"], 0, 0
            while not r.done(clock[0]):
                clock[0] += 1 / 30
                before = len(b.screen.fed)
                tb._cat_talk_tick()
                ticks += 1
                sending += len(b.screen.fed) > before
        fed = b"".join(b.screen.fed)
        words = len(text.split())
        self.assertNotIn(b"a=t", fed)                                       # no uploads
        self.assertNotIn(f"i={tb.BUB_BODY},p={tb.BUB_P}".encode(), fed)     # the card stays put
        text_cmds = len(re.findall(rb"i=%d,p=(?:%d|%d)" % (tb.BUB_TEXT, tb.LINES_P, tb.PART_P), fed))
        self.assertLessEqual(text_cmds, 2 * words)                          # (a line full: two)
        self.assertGreaterEqual(text_cmds, words - 1)
        self.assertLess(sending, ticks * 0.6)                               # most ticks send nothing
        self.assertLessEqual(len(fed) / (ticks / 30), 2500)                 # bytes a second while it talks

    def test_each_word_cropped_where_it_ends(self):
        """Letters of different widths (a font that isn't monospaced, a fallback glyph for “ ”): the
        words' picture is still cropped exactly at a word's measured end, never inside a letter."""
        import re
        tb = self.tb
        wide = {"i": 3, "l": 3, " ": 4, "m": 11, "w": 11, "“": 6, "”": 6, ".": 3}

        def measure(s):
            return sum(wide.get(c, 7) for c in s)
        self.fdt.draw_single_line_of_text = lambda wid, s, col, *a: (bytes(4 * measure(s) * 18), measure(s))
        tm, b, st = self.ready()
        text = "Tab 3 “Fix the login bug” needs you. Go there? I will wait here, with my tail."
        clock = [5000.0]
        with mock.patch.object(tb.time, "monotonic", lambda: clock[0]), \
                mock.patch.object(tb, "_timer_off"), mock.patch.object(tb, "_timer_on"):
            tb._bubble_open(tm, b, st, [{"kind": "waiting", "key": "w", "title": "Needs you", "text": text,
                                         "action": None}], prompted=True)
            spec = st["bubble"]["spec"]
            self.assertGreater(len(spec["lines"]), 1)
            ends, at = set(), 0
            for chars, w in spec["lines"]:
                words = spec["chars"][at:at + chars].split(" ")
                ends |= {measure(" ".join(words[:k])) for k in range(1, len(words) + 1)}
                at += chars + 1
            while not st["bubble"]["reveal"].done(clock[0]):
                clock[0] += 1 / 30
                tb._cat_talk_tick()
            fed = b"".join(b.screen.fed)
            parts = [int(w) for w in re.findall(rb"i=%d,p=%d,x=0,y=\d+,w=(\d+)" % (tb.BUB_TEXT, tb.PART_P), fed)]
        self.assertGreater(len(parts), 4)
        self.assertTrue(set(parts) <= ends, sorted(set(parts) - ends))

    def test_new_frames_bring_the_bubble_back(self):
        tb = self.tb
        tm, b, st = self.open_picture()
        start = st["bubble"]["reveal"].start
        st["loaded"] = None                                         # the frames sent again (a new size)
        self.assertTrue(tb._cat_ready(tm, b, st))
        self.assertIsNone(st["bubble"]["sent"])
        b.screen.fed.clear()
        tb._cat_tick_one(tm, b, st, time.monotonic())
        self.assertIsNotNone(st["bubble"])
        self.assertEqual(st["bubble"]["sent"], id(b.screen))
        self.assertIn(f"a=p,i={tb.BUB_BODY},p={tb.BUB_P}".encode(), b"".join(b.screen.fed))   # shown again
        self.assertEqual(st["bubble"]["reveal"].start, start)        # not said from the start again

    def test_narrower_sidebar_refits_it(self):
        tb = self.tb
        tm, b, st = self.open_picture()
        b.screen.columns = 18
        tb._cat_settle(b, st)
        tb._cat_tick_one(tm, b, st, time.monotonic())
        spec = st["bubble"]["spec"]
        self.assertLessEqual(spec["w"], 18 * 10)
        self.assertTrue(all(x1 <= spec["w"] for _, _, x1, _, _ in spec["regions"]))

    def test_clear_of_the_edges_and_never_cut_short(self):
        tb = self.tb
        self.fdt.draw_single_line_of_text = lambda wid, s, col, *a: (bytes(4 * 7 * len(s) * 18), 7 * len(s))
        tm, b, st = self.ready()
        long = ("Good afternoon! It's Saturday, November 28. Nothing to report. I'm keeping watch. Three tabs "
                "are busy, two are done, and one is waiting for you. The build in tab two is still going.")
        tb._bubble_open(tm, b, st, [{"kind": "hello", "key": "hello", "title": "Hello", "text": long,
                                     "action": None}], prompted=True)
        g, spec = st["geom"], st["bubble"]["spec"]
        m = tb._bubble_margin(g)
        self.assertGreaterEqual(m, 8)
        self.assertEqual(spec["chars"], long)                        # every word, no …
        for cx in (0.0, g["width"] - g["px"]):                       # the cat at either side
            st["x"] = cx
            x, y, tx, ty, down = tb._bubble_where(st)
            self.assertGreaterEqual(x, m, cx)
            self.assertLessEqual(x + spec["w"], g["width"] - m, cx)
            self.assertGreaterEqual(y, m)
            self.assertLessEqual(y + spec["h"], g["height"] - m)

    def test_text_cat_gets_it_in_cells(self):
        tb = self.tb
        tm, b, st = self.open_picture()
        st["mode"] = "text"
        tb._cat_settle(b, st)
        dirty = tm.dirty
        tb._cat_tick_one(tm, b, st, time.monotonic())
        bub = st["bubble"]
        self.assertIsNotNone(bub)                                   # still open, not invisible
        self.assertFalse(bub["image"])
        self.assertGreater(tm.dirty, dirty)
        tb._cat_settle(b, st)                                       # kitty's redraw: drawn in cells
        self.assertIn("box", st["bubble"])
        tb._cat_speak_up(tm, b, st, ["waiting"], time.monotonic(), force=True)
        self.assertIs(st["bubble"], bub)                            # (and it still says its line)

    def test_no_files_in_the_redraw(self):
        tb = self.tb
        tm, b, st = self.ready()
        with mock.patch.object(tb, "_cat_note") as note:
            tb._cat_settle(b, st)
            note.assert_not_called()
        path = os.path.join(tb.QUEST_DIR, "cat.txt")
        tb._cat_tick_one(tm, b, st, time.monotonic())
        with open(path) as f:
            self.assertIn("mode: floor", f.read())
        open(self.kitty_path("cat-off"), "w").close()
        st["mode"] = "off"                                          # (the layout's choice)
        tb._cat_settle(b, st)
        tb._cat_tick_one(tm, b, st, time.monotonic())
        with open(path) as f:
            self.assertIn("mode: off", f.read())


def kitty_pictures(fed):
    """The pictures fed to a fake Screen, as kitty takes them in: image id -> (width, height), from
    each a=t command's PNG (its chunks joined)."""
    import base64
    import re
    import struct
    out, cur, data = {}, None, b""
    for m in re.finditer(rb"\x1b_G([^;\x1b]*)(?:;([^\x1b]*))?\x1b\\", b"".join(fed)):
        keys = dict(kv.split(b"=", 1) for kv in m.group(1).split(b",") if b"=" in kv)
        if keys.get(b"a") == b"t":
            cur, data = int(keys[b"i"]), b""
        if cur is None or (keys.get(b"a") not in (b"t", None)):
            continue
        data += m.group(2) or b""
        if keys.get(b"m", b"0") == b"0":
            png = base64.standard_b64decode(data)
            out[cur] = struct.unpack(">II", png[16:24]) if png[:4] == b"\x89PNG" else None
            cur = None
    return out


def kitty_draws(cmd, ch, pictures):
    """How tall and wide kitty 0.51 draws a placement fed with the cursor on a row (graphics.c's
    update_dest_rect and the render data): r rows less its Y offset tall (the bottom on a row's
    edge), the source rows h= (no more than the picture has below y=) stretched over that, and as
    wide as that height makes the source's w=."""
    keys = dict(kv.split("=", 1) for kv in cmd.split(",") if "=" in kv)
    w, h = pictures[int(keys["i"])]
    src_w = min(int(keys.get("w", 0)) or w, w)
    src_h = min(int(keys.get("h", 0)) or h, h - int(keys.get("y", 0)))
    rows, yo = int(keys["r"]), int(keys.get("Y", 0))
    tall = rows * ch - yo
    return tall * w / src_h if src_w == w else tall * src_w / src_h, tall * src_w / src_h


class SameSizeAllTheWay(PicturesStay):
    """kitty draws a picture placed by rows part way down a row shorter by that much (graphics.c: its
    bottom stays on a row's edge), which squashed the cat at every hop. Its frames go in with
    see-through rows below them and each placement asks for the source rows that fill what kitty
    draws, so it is the same size wherever it is."""
    def placed(self, b):
        import re
        cmds = re.findall(rb"\x1b_G(a=p,i=\d+,p=%d,[^;\x1b]*)" % self.tb.BODY_P, b"".join(b.screen.fed))
        return cmds[-1].decode() if cmds else None

    def test_a_padded_png_is_the_same_picture_and_more(self):
        import struct
        import zlib
        tb = self.tb
        data = tb._cat_png(192, "hop")
        pad = tb._png_pad(data, 64)
        self.assertEqual(struct.unpack(">II", pad[16:24]), (192, 256))
        def rows(png):
            pos, idat = 8, b""
            while pos < len(png):
                n, = struct.unpack(">I", png[pos:pos + 4])
                if png[pos + 4:pos + 8] == b"IDAT":
                    idat += png[pos + 8:pos + 8 + n]
                pos += 12 + n
            return zlib.decompress(idat)
        a, b2 = rows(data), rows(pad)
        self.assertEqual(b2[:len(a)], a)                             # the frame as it was
        self.assertEqual(set(b2[len(a):]), {0})                      # then see-through rows (index 0, filter 0)
        self.assertIsNone(tb._png_pad(b"not a png", 4))

    def test_every_step_of_a_climb_is_drawn_the_same_size(self):
        tb = self.tb
        tm, b, st = self.ready()
        g = st["geom"]
        pictures = kitty_pictures(b.screen.fed)
        self.assertEqual(pictures[tb._cat_iid("hop")], (192, 192 + 192 // tb.PAD_SHARE))
        st["x"] = st["home_x"] = 60.0
        clock = [5000.0]
        tb._cat["quiet_since"] = clock[0]
        offsets, sizes = set(), []
        with mock.patch.object(tb.time, "monotonic", lambda: clock[0]), mock.patch.object(tb, "_timer_off"):
            self.assertTrue(tb._cat_visit(tm, b, st, 3))
            for leg in ("up", "down"):
                if leg == "down":
                    tb._cat_go_home(st)
                for _ in range(3000):
                    clock[0] += 1 / 60
                    b.screen.fed.clear()
                    tb._cat_walk_tick()
                    cmd = self.placed(b)
                    if cmd is not None and st["shown"][1].startswith("hop"):
                        _, yo = divmod(st["shown"][4], g["ch"])
                        offsets.add(yo)
                        tall, wide = kitty_draws(cmd, g["ch"], pictures)
                        self.assertAlmostEqual(tall, st["shown"][7], delta=1.0, msg=cmd)    # never squashed
                        self.assertAlmostEqual(wide, st["shown"][7], delta=1.0, msg=cmd)
                        sizes.append(st["shown"][7])
                    if not st["path"] and not tb._cat_growing(st, clock[0]):
                        break
        self.assertGreater(len(offsets), 10)                         # (it went through part-row offsets)
        self.assertIn(g["vpx"], sizes)

    def test_without_room_below_it_is_drawn_as_before(self):
        tb = self.tb
        self.assertEqual(tb._cat_fit(100, 120, 192, 256, 20), (6, 192))     # on a whole row: its rows, the frame
        self.assertEqual(tb._cat_fit(105, 120, 192, 256, 20), (7, 216))     # 7 rows less 5 px = 135 px: 216 source rows
        self.assertEqual(tb._cat_fit(105, 120, 192, 192, 20), (6, 192))     # no room below: as kitty draws it

    def test_the_tick_that_ends_a_size_change_draws_it(self):
        """(CodeRabbit) back on the floor, the last tick of the grow draws the full size and a resting
        pose, not the crouch it was drawn in a moment before."""
        tb = self.tb
        tm, b, st = self.ready()
        g = st["geom"]
        st["x"] = st["home_x"] = float(g["width"] - g["px"])           # home under the climb: no floor walk after it
        clock = [5000.0]
        tb._cat["quiet_since"] = clock[0]
        with mock.patch.object(tb.time, "monotonic", lambda: clock[0]), mock.patch.object(tb, "_timer_off") as off:
            self.assertTrue(tb._cat_visit(tm, b, st, 3))
            for leg in ("up", "down"):
                if leg == "down":
                    tb._cat_go_home(st)
                for _ in range(3000):
                    clock[0] += 1 / 60
                    tb._cat_walk_tick()
                    if leg == "down" and not st["path"] and tb._cat_growing(st, clock[0]):
                        break
                    if leg == "up" and not st["path"]:
                        break
            self.assertTrue(tb._cat_growing(st, clock[0]))
            clock[0] += tb.GROW_SECONDS + 0.05                       # one late tick past the end
            off.reset_mock()
            tb._cat_walk_tick()
            self.assertIsNone(st.get("grow"))
            self.assertNotEqual(st["shown"][1], "hop-low")
            self.assertAlmostEqual(st["shown"][7], tb._cat_px(st), delta=1.0)
            self.assertIn(mock.call("walk"), off.call_args_list)     # and no more ticks after it

    def test_the_climb_runs_its_timer_faster_and_keeps_it(self):
        """The walking timer goes to CLIMB_FPS on the way to a tab, and the cat's own timer asking for
        "the walking timer on" (a walk paused while hidden) doesn't slow it back down mid-climb."""
        tb = self.tb
        import kitty.tab_bar as kt
        tm, b, st = self.ready()
        timers = []
        self.fdt.add_timer = lambda fn, interval, repeat: timers.append(interval) or len(timers)
        tb.add_timer = self.fdt.add_timer
        kt._vye_cat_walk_timer = None
        clock = [5000.0]
        tb._cat["quiet_since"] = clock[0]
        with mock.patch.object(tb.time, "monotonic", lambda: clock[0]), mock.patch.object(tb, "_timer_off"):
            self.assertTrue(tb._cat_visit(tm, b, st, 3))
            for _ in range(400):
                clock[0] += 1 / 60
                tb._cat_walk_tick()
                if st.get("climb"):
                    break
            self.assertAlmostEqual(timers[-1], 1 / tb.CLIMB_FPS)
            n = len(timers)
            tb._timer_on("walk")                                     # (_cat_tick_one, 8 times a second)
            self.assertEqual(len(timers), n)
        kt._vye_cat_walk_timer = None


class NeverBlack(BubbleFollowsTheCat):
    """kitty sends a picture to the GPU through the window the sidebar's Screen is tied to; once that
    window has closed, a picture sent is never uploaded and is drawn solid black (the owner saw a
    black bubble and tail). The cat and its bubble get a live window first."""
    def close_window(self, tm, b):
        tb = self.tb
        live = FakeWindow()
        tm.tabs[0].windows[:] = [live]
        self.boss.window_id_map = {live.id: R(os_window_id=1)}       # (the borrowed one is gone)
        made = []

        def screen(*a):
            made.append(a)
            s = FakeScreen(b.screen.lines, b.screen.columns)
            s.color_profile = R(default_fg=0, default_bg=0)
            return s
        self.fdt.Screen = screen
        b.screen.color_profile = R(default_fg=0, default_bg=0)
        b.layout = lambda: None
        self.assertFalse(tb._cat_window_ok(b))
        return live, made

    def test_a_bubble_waits_for_a_live_window(self):
        tb = self.tb
        self.fdt.draw_single_line_of_text = lambda wid, s, col, *a: (bytes(4 * 7 * len(s) * 18), 7 * len(s))
        tm, b, st = self.ready()
        old = b.screen
        live, made = self.close_window(tm, b)
        old.fed.clear()
        tb._bubble_open(tm, b, st, [{"kind": "tip", "key": "tip:x", "title": "Tip", "text": "A short line.",
                                     "action": None}], prompted=True)
        self.assertNotIn(f"i={tb.BUB_BODY}".encode(), b"".join(old.fed))   # nothing sent to the dead window
        self.assertIsNot(b.screen, old)
        self.assertEqual((made[0][-1], b._vye_cat_wid), (live.id, live.id))
        sent = b"".join(b.screen.fed)
        self.assertIn(f"a=t,f=32".encode(), sent)                    # the bubble, through the live window
        self.assertIn(f"a=t,f=100,i={tb._cat_iid('idle')}".encode(), sent)   # and the cat again with it
        self.assertTrue(st["bubble"]["image"])
        self.assertEqual(st["bubble"]["sent"], id(b.screen))

    def test_the_timer_finds_a_new_window_and_the_tail_waits(self):
        tb = self.tb
        tm, b, st = self.open_picture()
        old = b.screen
        live, made = self.close_window(tm, b)
        old.fed.clear()
        st["bubble"]["tail_len"] = {}
        tb._bubble_tail_sent(b, st, True, 30)                        # a longer tail: not into the dead window
        self.assertEqual(old.fed, [])
        tb._cat_tick_one(tm, b, st, time.monotonic())                # the cat's timer: a live window, all again
        self.assertIsNot(b.screen, old)
        self.assertTrue(tb._cat_window_ok(b))
        self.assertEqual(st["bubble"]["sent"], id(b.screen))
        self.assertIn(f"a=p,i={tb.BUB_BODY},p={tb.BUB_P}".encode(), b"".join(b.screen.fed))


class TipKeepsOffTheCat(PicturesStay):
    """The tab tooltip (a right-click on a tab) is drawn in the sidebar's cells, and the cat's
    picture over them: by a tab near the floor it opens above that tab, never over the cat's rows
    (a large cat on the floor used to hide its last lines); higher up it still opens below its tab."""
    def setUp(self):
        super().setUp()
        self.drawn = []
        sys.modules["kitty.tab_bar"].draw_attributed_string = lambda text, s: self.drawn.append(s.cursor.y)
        self.boss.active_tab_manager = None

    def tip(self, b, tab_id):
        tb = self.tb
        tb._shown_marks[tab_id] = {"number": tab_id, "icon": "", "kind": "", "folder": "code/api",
                                   "branch": "fix-parser"}     # 7 rows: below tab 9, rows 28-34
        tb._tip.clear()
        tb._tip.update(os=b.os_window_id, tab=tab_id, at=time.monotonic())
        self.drawn.clear()
        tb._tip_draw(b)
        self.assertTrue(self.drawn, "nothing drawn")                 # (_tip_draw swallows its errors)
        self.assertEqual(tb._tip["rows"], (min(self.drawn), max(self.drawn)))
        return min(self.drawn), max(self.drawn)

    def test_by_the_floor_it_opens_above_the_tab(self):
        tb = self.tb
        tm, b, st = self.ready(sidebar(9))
        g = st["geom"]
        self.assertEqual(g["rows"], 6)                               # the large cat: rows 32-37
        floor = g["floor_y"] // g["ch"]
        last = next(e for e in b.tab_extents if e.tab_id == 9)       # rows 26-27: below it runs into her
        top, bottom = self.tip(b, 9)
        self.assertLess(bottom, floor, (top, bottom, floor))         # every line clear of the cat
        self.assertEqual(bottom, last.y.start - 1)                   # right above its tab
        top, bottom = self.tip(b, 2)                                 # higher up: below its tab, as before
        self.assertEqual(top, next(e for e in b.tab_extents if e.tab_id == 2).y.end + 1)
        self.assertLess(bottom, floor)

    def test_where_it_goes(self):
        spot = self.tb._tip_spot
        self.assertEqual(spot(6, 10, 11, 38, (32, 37)), 12)          # below: room
        self.assertEqual(spot(6, 26, 27, 38, (32, 37)), 20)          # below runs into the cat: above
        self.assertEqual(spot(6, 26, 27, 38, None), 28)              # no cat: below, as before
        self.assertEqual(spot(6, 2, 3, 12, (6, 11)), 0)              # no room either side: over its tab,
        self.assertLess(spot(6, 2, 3, 12, (6, 11)) + 6 - 1, 6)       # still clear of the cat
        up = [(20, 25), (32, 37)]                                    # up at a tab, and the floor
        self.assertEqual(spot(7, 26, 27, 38, up), 13)                # neither side clear: above her
        self.assertEqual(spot(7, 10, 11, 38, up), 12)                # below its tab, clear of both
        self.assertEqual(spot(6, 26, 27, 38, []), 28)                # no cat

    def test_up_at_a_tab_it_keeps_off_her_too(self):
        tb = self.tb
        tm, b, st = self.ready(sidebar(9))
        g = st["geom"]
        floor = g["floor_y"] // g["ch"]
        st["y"] = 20.0 * g["ch"]                                     # perched at rows 20-25, still "floor"
        self.assertEqual(st["mode"], "floor")
        self.assertEqual(tb._tip_cat_rows(b), [(20, 25), (floor, g["lines"] - 1)])
        top, bottom = self.tip(b, 9)                                 # tab 9 on rows 26-27
        self.assertTrue(bottom < 20 or top > 25, (top, bottom))      # not over her
        self.assertTrue(bottom < floor, (top, bottom, floor))        # nor the floor
        st["y"] = 0.0                                                # at the very top: still her rows
        self.assertEqual(tb._tip_cat_rows(b)[0], (0, 5))

    def test_the_small_cats_rows(self):
        tb = self.tb
        b = sidebar(16)                                              # no floor: small at the end of "+ New tab"
        st = tb._cat_state(b)
        st["mode"], st["pad"] = tb._cat_choose(b, st, 0)
        self.assertEqual(st["mode"], "small")
        tb._cat_settle(b, st)
        new = next(e for e in b.tab_extents if e.tab_id == -1)
        self.assertEqual(tb._tip_cat_rows(b), [(new.y.start, new.y.start + 1)])


class CatMenu(PicturesStay):
    """A right-click on Nine opens a menu of its own settings next to it (drawn like the tab
    tooltip): each option shows its value now, a click does it (in the same files kitty-cat and the
    settings list use) and closes the menu; Esc, a click elsewhere, another kitty window or a pause
    close it without doing anything; while it's open the keys are the menu's, never the terminal's."""
    ESC, ENTER, KP_ENTER, UP, DOWN, LEFT, RIGHT, F1 = 57344, 57345, 57414, 57352, 57353, 57350, 57351, 57364
    SHIFT, CTRL = 1, 4

    def setUp(self):
        super().setUp()
        for name, value in {"GLFW_MOUSE_BUTTON_LEFT": 0, "GLFW_MOUSE_BUTTON_RIGHT": 1, "GLFW_PRESS": 1,
                            "GLFW_RELEASE": 0, "GLFW_MOD_SHIFT": 1, "GLFW_MOD_ALT": 2, "GLFW_MOD_CONTROL": 4,
                            "GLFW_MOD_SUPER": 8, "GLFW_FKEY_ESCAPE": self.ESC, "GLFW_FKEY_ENTER": self.ENTER,
                            "GLFW_FKEY_KP_ENTER": self.KP_ENTER, "GLFW_FKEY_UP": self.UP, "GLFW_FKEY_DOWN": self.DOWN,
                            "GLFW_FKEY_LEFT": self.LEFT, "GLFW_FKEY_RIGHT": self.RIGHT, "GLFW_FKEY_BACKSPACE": 57347,
                            "GLFW_REPEAT": 2,
                            "is_modifier_key": lambda k: 57441 <= k <= 57452}.items():
            setattr(self.fdt, name, value)
        self.drawn = []
        sys.modules["kitty.tab_bar"].draw_attributed_string = lambda text, s: self.drawn.append((s.cursor.y, text))
        self.ran = []
        self.boss.combine = lambda a: self.ran.append(a)
        self.orig_keys, self.shortcut = [], False
        test = self

        class Boss:
            def dispatch_possible_special_key(self, ev):
                test.orig_keys.append(ev)
                return test.shortcut
        Boss.mappings = R(keyboard_mode_stack=[], keyboard_modes={"": R(keymap={
            (self.CTRL, 9): [R(definition="next_tab")], (self.CTRL | self.SHIFT, ord("x")): [R(definition="send_text all hi")],
            (0, self.F1): [R(definition="launch --type=overlay sh -c shortcuts.sh")]})})
        keys = types.ModuleType("kitty.keys")
        keys.get_shortcut = lambda km, ev: km.get((ev.mods, ev.key))
        sys.modules["kitty.keys"] = keys
        sys.modules["kitty.boss"].Boss = Boss
        self.tb._patch_field_keys()
        self.kboss = Boss()

    def conf(self, name, text=None):
        path = self.kitty_path(name)
        if text is None:
            open(path, "a").close()
        else:
            with open(path, "w") as f:
                f.write(text)

    def read(self, name):
        try:
            with open(self.kitty_path(name)) as f:
                return f.read().strip()
        except OSError:
            return None

    def open_menu(self):
        tm, b, st = self.ready()
        cx, cy = st["x"] + st["geom"]["px"] / 2, st["y"] + st["geom"]["px"] * 0.6
        self.assertEqual(self.tb._region(tm, cx, cy), ("cat",))
        self.assertTrue(self.tb._sidebar_click(tm, cx, cy, 1, 1))      # a right press on the cat
        self.assertTrue(self.tb._sidebar_click(tm, cx, cy, 1, 0))      # and its release: still open
        self.assertTrue(self.tb._menu)
        self.draw(b)
        return tm, b, st

    def draw(self, b):
        self.drawn.clear()
        self.tb._menu_draw(b)
        return self.tb._menu["drawn"]

    def where(self, b, key):
        """The pixel in the middle of an option, as drawn."""
        r, c0, c1, _ = next(x for x in self.tb._menu["drawn"]["regions"] if x[3] == key)
        return (c0 + c1 + 1) * b.cell_width / 2, r * b.cell_height + b.cell_height / 2

    def click(self, tm, x, y, button=0):
        a = self.tb._sidebar_click(tm, x, y, button, 1)
        return self.tb._sidebar_click(tm, x, y, button, 0) and a

    def key(self, key, text="", mods=0, action=1):
        return self.kboss.dispatch_possible_special_key(R(key=key, text=text, mods=mods, action=action))

    def text(self, lines):
        return ["".join(t for _, t, _ in segs) for segs in lines]

    def test_the_options_and_their_values_now(self):
        tb = self.tb
        rows = self.text(tb._menu_layout(tb._menu_entries(), 31, 99)[0])
        self.assertEqual([r.split()[0] for r in rows if r.strip()][:-1],
                         ["Say", "Talks", "Meows", "Eyes", "Size", "Nine", "Hide", "⚙", "her", "All"])
        self.assertIn("✓on  events  off", rows[2])
        self.assertTrue(rows[3].rstrip().endswith("✓on  off"))        # meows on, eyes follow
        self.assertTrue(rows[5].rstrip().endswith("small  medium ✓large"))
        self.assertTrue(rows[6].rstrip().endswith("✓she  he"))
        self.assertIn("brings", rows[8])
        self.conf("cat-talk", "events\n")
        self.conf("cat-sounds-off")
        self.conf("cat-eyes-off")
        self.conf("cat-size", "small\n")
        self.conf("cat-gender", "he\n")
        rows = self.text(tb._menu_layout(tb._menu_entries(), 31, 99)[0])
        self.assertIn(" on ✓events  off", rows[2])
        self.assertTrue(rows[3].rstrip().endswith(" on ✓off"))
        self.assertTrue(rows[4].rstrip().endswith(" on ✓off"))
        self.assertTrue(rows[5].rstrip().endswith("✓small  medium  large"))
        self.assertTrue(rows[6].rstrip().endswith(" she ✓he"))
        self.assertIn("him back", rows[9])

    def test_each_option_writes_its_setting(self):
        tb = self.tb
        tm, b, st = self.ready()
        for key, check in ((("size", "small"), lambda: self.read("cat-size") == "small"),
                           (("size", "large"), lambda: self.read("cat-size") is None),
                           (("talk", "events only"), lambda: self.read("cat-talk") == "events"),
                           (("talk", "off"), lambda: self.read("cat-talk") == "off"),
                           (("talk", "on"), lambda: self.read("cat-talk") is None),
                           (("sounds", False), lambda: self.read("cat-sounds-off") == ""),
                           (("sounds", True), lambda: self.read("cat-sounds-off") is None),
                           (("eyes", False), lambda: self.read("cat-eyes-off") == ""),
                           (("eyes", True), lambda: self.read("cat-eyes-off") is None),
                           (("gender", "he"), lambda: self.read("cat-gender") == "he"),
                           (("gender", "she"), lambda: self.read("cat-gender") is None),
                           (("size", None), lambda: self.read("cat-size") == "small"),      # its line: the next value
                           (("hide", None), lambda: self.read("cat-off") == "")):
            self.assertTrue(tb._menu_show(tm), key)
            tb._menu_do(tm, key)
            self.assertTrue(check(), key)
            self.assertEqual(tb._menu, {}, key)                       # done: the menu closed
        self.assertTrue(tb._cat_hidden())
        os.remove(self.kitty_path("cat-off"))
        self.assertEqual(tb._cat_prefs["size"], "small")             # looked at now, not a second later
        self.assertTrue(tb._menu_show(tm))
        tb._menu_do(tm, ("settings", None))
        self.assertEqual(self.ran, [tb.ACTIONS["settings"]])         # the ⚙ list, as the ⚙ button
        self.assertTrue(tb._menu_show(tm))
        with mock.patch.object(tb, "_cat_clicked") as said:
            tb._menu_do(tm, ("say", None))
        said.assert_called_once_with(tm)                             # the left-click's bubble

    def test_a_click_on_an_option_does_it_and_closes(self):
        tb = self.tb
        tm, b, st = self.open_menu()
        d = tb._menu["drawn"]
        self.assertLess(d["bottom"], int(st["y"] // 20))             # above the cat, never over it
        self.assertGreaterEqual(d["top"], 0)
        x, y = self.where(b, ("size", "small"))
        self.assertTrue(self.click(tm, x, y))
        self.assertEqual(self.read("cat-size"), "small")
        self.assertEqual(tb._menu, {})
        self.assertEqual(self.ran, [])                               # nothing under it was clicked

    def test_esc_a_click_away_or_a_pause_close_it_doing_nothing(self):
        tb = self.tb
        tm, b, st = self.open_menu()
        self.assertTrue(self.key(self.ESC))
        self.assertEqual((tb._menu, self.orig_keys), ({}, []))       # Esc never reaches the terminal
        tm, b, st = self.open_menu()
        self.assertFalse(tb._sidebar_click(tm, 50, 50, 0, 1))        # a press on a tab: kitty's, and it closes
        self.assertEqual(tb._menu, {})
        tm, b, st = self.open_menu()
        d = tb._menu["drawn"]
        self.assertTrue(self.click(tm, 50, d["top"] * 20 + 10))      # its blank top line: closes, nothing else
        self.assertEqual(tb._menu, {})
        tm, b, st = self.open_menu()
        cx, cy = st["x"] + st["geom"]["px"] / 2, st["y"] + st["geom"]["px"] * 0.6
        self.assertTrue(self.click(tm, cx, cy))                      # a click on the cat: closes (no bubble)
        self.assertEqual((tb._menu, st["bubble"]), ({}, None))
        tm, b, st = self.open_menu()
        x, y = self.where(b, ("size", "small"))
        tb._sidebar_click(tm, x, y, 0, 1)
        tb._sidebar_click(tm, 50, 50, 0, 0)                          # pressed on an option, let go elsewhere
        self.assertEqual((tb._menu, self.read("cat-size")), ({}, None))
        tm, b, st = self.open_menu()
        tb._field_mouse(None, {"button": 0, "repeat_count": 1})      # a click in a terminal
        self.assertEqual(tb._menu, {})
        tm, b, st = self.open_menu()
        tb._menu["at"] -= tb.MENU_SECONDS + 1
        tb._menu_tick(time.monotonic())
        self.assertEqual(tb._menu, {})
        tm, b, st = self.open_menu()
        self.focused = 2                                             # another kitty window has the focus
        tb._menu_tick(time.monotonic())
        self.assertEqual(tb._menu, {})
        self.focused = 1
        for name in ("cat-size", "cat-talk", "cat-off", "cat-gender", "cat-sounds-off", "cat-eyes-off"):
            self.assertIsNone(self.read(name), name)                 # none of that changed a setting

    def test_keys_choose_and_never_reach_the_terminal(self):
        tb = self.tb
        tm, b, st = self.open_menu()
        self.assertTrue(self.key(57441))                             # Shift alone: waits
        self.assertTrue(tb._menu)
        self.assertTrue(self.key(self.DOWN))
        self.assertEqual(tb._menu["sel"], ("say", None))
        self.draw(b)
        self.assertTrue(any(tb._menu_colours()["focus"] in t and "Say something" in t for _, t in self.drawn))
        for k in (self.DOWN, self.DOWN, self.DOWN, self.DOWN):
            self.key(k)
        self.assertEqual(tb._menu["sel"], ("size", "large"))         # on Size: at its value now
        self.key(self.LEFT)
        self.key(self.LEFT)
        self.key(self.LEFT)
        self.assertEqual(tb._menu["sel"], ("size", "small"))
        self.assertTrue(self.key(self.ENTER))
        self.assertEqual((self.read("cat-size"), tb._menu), ("small", {}))
        self.assertEqual(self.orig_keys, [])
        tm, b, st = self.open_menu()
        self.key(self.UP)
        self.assertEqual(tb._menu["sel"], ("settings", None))        # up from nothing: the last line
        self.click(tm, *self.where(b, ("size", "medium")), button=1)  # a right-click on it only closes it
        self.assertEqual((tb._menu, self.read("cat-size")), ({}, "small"))
        tm, b, st = self.open_menu()
        self.assertTrue(self.key(ord("y"), "y"))                     # typing: the menu goes, the key with it
        self.assertEqual((tb._menu, self.orig_keys), ({}, []))
        self.assertFalse(self.key(ord("y"), "y"))                    # then keys go on as usual
        self.assertEqual(len(self.orig_keys), 1)
        tm, b, st = self.open_menu()
        self.assertTrue(self.key(ord("x"), "", self.CTRL | self.SHIFT))   # a shortcut that types: dropped
        self.assertEqual((tb._menu, len(self.orig_keys)), ({}, 1))
        tm, b, st = self.open_menu()
        self.shortcut = True
        self.assertTrue(self.key(9, "", self.CTRL))                  # Ctrl+Tab: kitty runs it, the menu goes
        self.assertEqual((tb._menu, len(self.orig_keys)), ({}, 2))
        tm, b, st = self.open_menu()
        self.shortcut = False
        self.focused = 2                                             # another kitty window: let kitty have it
        self.assertFalse(self.key(ord("a"), "a"))
        self.assertEqual((tb._menu, len(self.orig_keys)), ({}, 3))
        self.focused = 1
        tm, b, st = self.open_menu()
        with mock.patch.object(tb, "_menu_side", side_effect=RuntimeError):
            self.key(self.DOWN)
            self.key(self.DOWN)
            self.assertFalse(self.key(self.LEFT))                    # a failing menu never holds the keys
        self.assertEqual(tb._menu, {})

    def test_a_held_key_that_closed_it_repeats_nowhere(self):
        tb = self.tb
        for close in ((self.ESC, ""), (ord("y"), "y")):
            tm, b, st = self.open_menu()
            self.assertTrue(self.key(*close))
            for _ in range(3):
                self.assertTrue(self.key(*close, action=2))           # its auto-repeats: dropped
            self.assertEqual(self.orig_keys, [])
        tm, b, st = self.open_menu()
        self.key(self.UP)                                            # All cat settings…
        self.assertTrue(self.key(self.ENTER))
        self.assertEqual(self.ran, [tb.ACTIONS["settings"]])
        self.assertTrue(self.key(self.ENTER, action=2))              # held Enter: never into the shell
        self.assertTrue(self.key(self.ENTER, action=2))
        self.assertEqual(self.orig_keys, [])
        self.assertFalse(self.key(self.ENTER))                       # a fresh press: on as usual
        self.assertFalse(self.key(self.ENTER, action=2))             # and its repeats too
        self.assertEqual(len(self.orig_keys), 2)

    def test_a_mapped_key_without_modifiers_still_runs(self):
        tb = self.tb
        tm, b, st = self.open_menu()
        self.shortcut = True
        self.assertTrue(self.key(self.F1))                           # F1: the shortcut sheet opens
        self.assertEqual((tb._menu, len(self.orig_keys)), ({}, 1))

    def test_enter_never_does_a_line_the_menu_no_longer_shows(self):
        tb = self.tb
        tm, b, st = self.open_menu()
        self.key(self.DOWN)
        self.assertEqual(tb._menu["sel"], ("say", None))
        layout = tb._menu_layout
        with mock.patch.object(tb, "_menu_layout", lambda e, w, room, keys=True: layout(e, w, min(room, 4), keys)):
            d = self.draw(b)                                         # a shorter sidebar: Say something left out
        self.assertNotIn("say", [tb._menu["entries"][i]["id"] for i in d["shown"]])
        self.assertIsNone(tb._menu["sel"])
        with mock.patch.object(tb, "_cat_clicked") as said:
            self.assertTrue(self.key(self.ENTER))
        said.assert_not_called()
        self.assertEqual(tb._menu, {})

    def test_right_clicked_mid_walk_it_waits_by_the_menu(self):
        tb = self.tb
        tm, b, st = self.ready()
        floor_y = st["y"]
        st["path"] = [(st["x"], 40.0)]                               # on its way up to a tab
        tb._cat_walk_tick()
        tb._cat_walk_tick.last -= 0.1
        tb._cat_walk_tick()                                          # a step or two up
        x, y = st["x"], st["y"]
        self.assertLess(y, floor_y)
        self.assertTrue(tb._menu_show(tm))
        d = self.draw(b)
        top, bottom, _ = tb._cat_anchor(b, st, here=True)
        self.assertIsNotNone(d)                                      # drawn by where it is, not where it goes
        self.assertTrue(d["bottom"] < top or d["top"] > bottom)
        for _ in range(3):
            tb._cat_walk_tick.last -= 0.1
            tb._cat_walk_tick()
        self.assertEqual((st["x"], st["y"]), (x, y))                 # it waits while the menu is open
        self.assertIsNotNone(st.get("paused"))
        start = (st.get("climb") or {}).get("start")
        st["paused"] -= 5.0                                          # the menu was open 5 s
        tb._menu_hide()
        tb._cat_walk_tick()
        self.assertIsNone(st.get("paused"))
        self.assertIsNotNone(start)
        self.assertAlmostEqual(st["climb"]["start"] - start, 5.0, delta=0.5)   # its hop goes on from there
        for _ in range(20):
            if st.get("climb"):
                st["climb"]["start"] -= 30.0                         # (time passes: the climb's clock)
            tb._cat_walk_tick()
            if not st["path"]:
                break
        self.assertEqual((st["path"], st["y"]), ([], 40.0))          # and it gets there

    def test_a_failed_note_is_written_at_the_next_tick(self):
        tb = self.tb
        tm, b, st = self.ready()
        tb._menu_show(tm)
        self.draw(b)
        path = os.path.join(self.tmp.name, "state", "menu.txt")
        with mock.patch.object(tb, "_write_atomic", side_effect=OSError):
            tb._menu_tick(time.monotonic())
        self.assertFalse(os.path.exists(path))
        tb._menu_tick(time.monotonic())
        with open(path) as f:
            self.assertTrue(f.read().startswith("menu: open"))
        tb._tip_note["text"] = "tab: none\n"
        with mock.patch.object(tb, "_write_atomic", side_effect=OSError):
            tb._tip_tick(time.monotonic())
        tb._tip_tick(time.monotonic())
        with open(os.path.join(self.tmp.name, "state", "tip.txt")) as f:
            self.assertEqual(f.read(), "tab: none\n")

    def test_it_holds_the_cat_and_its_news(self):
        tb = self.tb
        tm, b, st = self.open_menu()
        seen = st["seen"]
        tb._cat["waits"] += 1                                        # a tab starts waiting meanwhile
        tb._cat_tick_one(tm, b, st, time.monotonic())
        self.assertEqual((st["seen"], st["bubble"], st["path"]), (seen, None, []))   # no bubble, no walk yet
        tb._menu_hide()
        tb._cat_talk["tip_at"] = time.monotonic() + 1e6
        tb._cat_tick_one(tm, b, st, time.monotonic())
        self.assertNotEqual(st["seen"], seen)                        # after: its news

    def test_fits_every_sidebar_and_keeps_settings(self):
        tb = self.tb
        entries = tb._menu_entries()
        for width in range(5, 41):
            for room in (1, 3, 6, 9, 14, 40):
                lines, shown = tb._menu_layout(entries, width, room)
                where = (width, room)
                self.assertLessEqual(len(lines), room, where)
                for segs in lines:
                    self.assertEqual(sum(tb._cells(t) for _, t, _ in segs), width, where)
                if room >= 3:
                    self.assertIn("settings", [entries[i]["id"] for i in shown], where)
        lines, shown = tb._menu_layout(entries, 31, 99)
        self.assertEqual(len(shown), len(entries))
        self.assertIn("Esc", self.text(lines)[-1])

    def test_readable_in_both_themes(self):
        tb = self.tb
        from test_tab_bar import rgb_pairs
        for theme in (tb.THEME_FALLBACK, LIGHT_THEME):
            with mock.patch.object(tb, "_theme", lambda t=theme: dict(t)):
                for name, sgr in tb._menu_colours().items():
                    bg, fg = rgb_pairs(sgr)
                    self.assertGreaterEqual(tb._contrast(fg, bg), 4.5, name)

    def test_menu_txt_is_written_by_the_timer_not_while_drawing(self):
        tb = self.tb
        tm, b, st = self.ready()
        tb._menu_show(tm)
        with mock.patch.object(tb, "_write_atomic") as write:
            self.draw(b)
            write.assert_not_called()                                # no file I/O in a redraw
        self.assertTrue(self.drawn)
        tb._menu_tick(time.monotonic())
        with open(os.path.join(self.tmp.name, "state", "menu.txt")) as f:
            note = f.read()
        self.assertTrue(note.startswith("menu: open above\n"))
        self.assertRegex(note, r"\nclick size small: \d+ \d+\n")
        tb._menu_hide()
        tb._menu_tick(time.monotonic())
        with open(os.path.join(self.tmp.name, "state", "menu.txt")) as f:
            self.assertEqual(f.read(), "menu: closed\n")

    def test_the_cat_face_opens_it_too_and_a_tooltip_closes_it(self):
        tb = self.tb
        b = sidebar(5)
        tm = FakeTabManager([FakeTab()])
        tm.tab_bar = b
        self.boss.all_tab_managers = [tm]
        self.boss.active_tab_manager = tm
        st = tb._cat_state(b)
        st["mode"] = "text"
        tb._buttons.setdefault("cat_by", {})[1] = (20, 24)            # the face at the end of "+ New tab"
        new = b.tab_extents[-1]
        y = new.y.start * 20 + 10
        self.assertTrue(self.click(tm, 220, y, 1))
        self.assertTrue(tb._menu)
        d = self.draw(b)
        self.assertTrue(d["top"] > new.y.start or d["bottom"] < new.y.start)   # not over the face
        tb._tip_show(tm, tm.tabs[0].id)                              # a right-click on a tab: one popup at a time
        self.assertEqual(tb._menu, {})
        tb._cat_hidden = lambda: True                                # kitty-cat off: nothing to right-click
        self.assertFalse(tb._menu_show(tm))


if __name__ == "__main__":
    unittest.main()
