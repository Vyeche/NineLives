#!/usr/bin/env python3
"""Unit tests for config/cat-helper.py (the helper cat: Ctrl+Alt+C, a click on the sidebar's cat,
`ninelives cat`). A temp config and state folder, a pinned date and dice, no kitty, no terminal:
    python3 -m unittest discover -s tests          (or: python3 tests/test_cat_helper.py)"""
import base64
import datetime
import importlib.util
import io
import os
import re
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "..", "config")
HELPER = os.path.join(CONFIG, "cat-helper.py")
MAKE_CAT = os.path.join(HERE, "..", "scripts", "make-cat.py")
NOON = datetime.datetime(2026, 11, 26, 14, 0)          # a Thursday afternoon


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def plain(s: str) -> str:
    return re.sub("\x1b\\[[0-9;?]*[a-zA-Z]", "", s)


def tab(n, state="", name=None, active=False):
    return {"n": n, "id": 100 + n, "name": name or f"task {n}", "folder": "code/webapp", "state": state,
            "agent": "", "branch": "", "active": active}


class Dice:
    def __init__(self, *rolls):
        self.rolls = list(rolls)

    def random(self):
        return self.rolls.pop(0) if self.rolls else 0.99

    def choice(self, seq):
        return seq[0]


class HelperCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conf = os.path.join(self.tmp.name, "kitty")
        self.state = os.path.join(self.tmp.name, "state")
        os.makedirs(self.conf)
        os.makedirs(self.state)
        env = {k: v for k, v in os.environ.items() if k not in ("KITTY_LISTEN_ON", "NINELIVES_QUIET")}
        env.update(HOME=self.tmp.name, KITTY_CONFIG_DIRECTORY=self.conf, NINELIVES_STATE=self.state)
        self.env = mock.patch.dict(os.environ, env, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)                  # (registered at once: a failing load() can't leak)
        self.h = load(HELPER, "nl_cat_helper")
        self.pool = ["tip one", "tip two", "tip three", "tip four"]

    def say(self, tabs=(), now=NOON):
        return self.h.suggestions(list(tabs), now, self.state, self.conf, self.h.load_hidden(self.state), self.pool)

    def kinds(self, items):
        return [s["kind"] for s in items]


class WhatItSays(HelperCase):
    def test_a_waiting_tab_comes_first_and_enter_goes_there(self):
        tabs = [tab(1, active=True), tab(5, "working"), tab(6, "done", "Write release notes"),
                tab(7, "blocked", "Migrate database schema to v2"), tab(8, "error", "Deploy to staging")]
        items = self.say(tabs)
        self.assertEqual(self.kinds(items), ["waiting", "error", "done", "tip", "joke", "word"])
        self.assertEqual(items[0]["text"], "Tab 7 “Migrate database schema to v2” needs you. Go there?")
        self.assertEqual(items[0]["action"], ("focus", 107))
        self.assertEqual(items[1]["text"], "Tab 8 “Deploy to staging” hit an error. Go there?")
        self.assertEqual(items[2]["text"], "Tab 6 “Write release notes” is done. Go there?")
        self.assertEqual([s["title"] for s in items], ["Needs you", "Error", "Done", "Today's tip",
                                                       "Today's joke", "Today's word"])
        self.assertFalse(items[0]["hideable"])          # about your tabs: never hidden

    def test_several_tabs_are_counted_and_another_tab_goes_first(self):
        tabs = [tab(1, "blocked", "here", active=True), tab(3, "blocked", "API"), tab(9, "blocked")]
        first = self.say(tabs)[0]
        self.assertEqual(first["text"], "Three tabs need you. First up: tab 3 “API”. Go there?")
        self.assertEqual(first["action"], ("focus", 103))
        alone = self.say([tab(1, "blocked", "here", active=True)])[0]
        self.assertEqual(alone["text"], "This tab “here” needs you. Have a look?")
        errors = self.say([tab(1, active=True), tab(2, "error", "a"), tab(4, "error", "b")])[0]
        self.assertEqual(errors["text"], "Two tabs hit errors. First up: tab 2 “a”. Go there?")

    def test_finished_tabs_are_named_then_numbered(self):
        tabs = [tab(1, active=True)] + [tab(n, "done", f"job {n}") for n in (5, 8, 9, 10, 11)]
        done = self.say(tabs)[0]
        self.assertEqual(done["text"], "Five tabs are done: tab 5 “job 5”, 8, 9 and 2 more. Go to tab 5?")
        two = self.say([tab(1, active=True), tab(2, "done", "a"), tab(4, "done", "b")])[0]
        self.assertEqual(two["text"], "Two tabs are done: tab 2 “a” and 4. Go to tab 2?")

    def test_nothing_pending_says_hello_and_how_things_stand(self):
        items = self.say([tab(1, active=True), tab(2, "working"), tab(3, "working")])
        self.assertEqual(items[0]["kind"], "hello")
        self.assertEqual(items[0]["text"], "Good afternoon! Nothing needs you right now. Two tabs are working.")
        self.assertIsNone(items[0]["action"])
        night = self.say([], datetime.datetime(2026, 11, 26, 23, 30))[0]["text"]
        self.assertTrue(night.startswith("Hi, night owl!"), night)

    def test_the_days_lines_stay_all_day_and_change_the_next(self):
        morning = self.say(now=datetime.datetime(2026, 11, 26, 6, 1))
        evening = self.say(now=datetime.datetime(2026, 11, 26, 23, 59))
        pick = lambda items: [s["key"] for s in items if s["kind"] in ("tip", "joke", "word")]
        self.assertEqual(pick(morning), pick(evening))
        days = {tuple(pick(self.say(now=NOON + datetime.timedelta(days=d)))) for d in range(6)}
        self.assertGreater(len(days), 3)

    def test_dont_suggest_this_again(self):
        tip = next(s for s in self.say() if s["kind"] == "tip")
        self.assertTrue(tip["hideable"])
        self.h.hide(self.state, tip["key"])
        for d in range(30):                              # never again, whatever the day
            again = [s for s in self.say(now=NOON + datetime.timedelta(days=d)) if s["kind"] == "tip"]
            self.assertTrue(again)
            self.assertNotEqual(again[0]["key"], tip["key"])
        for t in self.pool:                              # all hidden: no tip at all
            self.h.hide(self.state, self.h.key_of("tip", t))
        self.assertNotIn("tip", self.kinds(self.say()))

    def test_every_joke_and_word_is_short(self):
        """One line of 60 characters where it can be (a word and its meaning: 64), at most two short
        sentences; it fits the helper's bubble in 2 lines and the sidebar's (roughly 26 a line at the
        usual font size) in 3."""
        for x in self.h.JOKES:
            self.assertLessEqual(len(x), 60, x)
        for w, m in self.h.WORDS:
            self.assertLessEqual(len(f"{w}: {m}"), 64, w)
        for x in self.h.JOKES + tuple(f"{w}: {m}" for w, m in self.h.WORDS):
            self.assertLessEqual(len(self.h.wrap(x, 50 - 4, 99)), 2, x)
            self.assertLessEqual(len(self.h.wrap(x, 26, 99)), 3, x)
            self.assertLessEqual(len(re.findall(r"[.!?](?:\s|$)", x)), 2, x)
            self.assertNotIn("It looks like", x)      # (its own voice)
        self.assertEqual(len(set(self.h.JOKES)), len(self.h.JOKES))

    def test_news_is_short_and_says_who_and_what(self):
        """Every way of saying a tab's news names the tab and stays short; a long name is cut after
        a word, so the line still is."""
        h = self.h
        for kind, forms in h.SAY.items():
            self.assertGreaterEqual(len(forms), 3, kind)
            for f in forms:
                s = f.format(who="Tab 7", who_l="tab 7", n=7, name="Deploy")
                self.assertLessEqual(len(s) + len(" Go there?"), 54, s)   # (the name: up to 30 more)
                if kind != "hello":
                    self.assertIn("7 “Deploy”", s)
                    self.assertTrue(s[0].isupper(), s)
        long = "Refactor the authentication middleware for the new session store"
        text = self.say([tab(1, active=True), tab(3, "blocked", long)])[0]["text"]
        self.assertEqual(text, "Tab 3 “Refactor the authentication…” needs you. Go there?")
        self.assertEqual(h._short("x" * 40), "x" * 29 + "…")              # no space: cut at the limit

    def test_the_sidebar_cat_takes_turns(self):
        """vary (the sidebar's cat): never the same words as the last few times for that kind of
        news; without it (the helper), always the plainest."""
        h = self.h
        tabs = [tab(1, active=True), tab(4, "blocked", "API")]
        said = [h.suggestions(tabs, NOON, self.state, self.conf, set(), self.pool, vary=True)[0]["text"]
                for _ in range(len(h.SAY["waiting"]) * 2)]
        n = len(h.SAY["waiting"])
        for i in range(len(said) - 1):
            window = said[i:i + n]
            self.assertEqual(len(set(window)), len(window), said)       # all of them before one comes back
        self.assertTrue(all(s.endswith(" Go there?") and "4 “API”" in s for s in said), said)
        plain = {h.suggestions(tabs, NOON, self.state, self.conf, set(), self.pool)[0]["text"] for _ in range(3)}
        self.assertEqual(plain, {"Tab 4 “API” needs you. Go there?"})


class Quests(HelperCase):
    """Badges and the next quest come from what tab_bar.py writes (quests.txt), by its own code."""
    def write_quests(self, earned):
        ttb = sys.modules.get("test_tab_bar") or load(os.path.join(HERE, "test_tab_bar.py"), "test_tab_bar")
        case = ttb.TabBarCase("run")
        case.setUp()
        try:
            for qid, day in earned.items():
                case.tb._earned[qid] = day
            case.tb._write_quest_files()
            with open(os.path.join(os.environ["NINELIVES_STATE"], "quests.txt"), encoding="utf-8") as f:
                text = f.read()
            nxt = case.tb._next_quest()
        finally:
            case.tearDown()
        with open(os.path.join(self.state, "quests.txt"), "w", encoding="utf-8") as f:
            f.write(text)
        return nxt

    def test_a_badge_earned_today_and_the_next_quest(self):
        nxt = self.write_quests({"zoom": "2026-11-26", "split": "2026-11-20"})
        items = self.say()
        badge = [s for s in items if s["kind"] == "badge"]
        self.assertEqual(len(badge), 1)                   # today's only
        self.assertEqual(badge[0]["text"], "You earned the Zoom Lens badge! ★ 2 of 16, rank Kitten.")
        self.assertEqual(badge[0]["title"], "New badge")
        quest = next(s for s in items if s["kind"] == "quest")
        self.assertEqual(quest["text"], f"{nxt[3].rstrip('.')}. Try it once for the {nxt[1]} badge.")
        self.assertEqual(quest["action"], ("help",))
        self.assertEqual(self.kinds(items)[:3], ["hello", "badge", "quest"])
        # don't suggest the quest again: hidden until the next quest comes round
        self.h.hide(self.state, quest["key"])
        self.assertNotIn("quest", self.kinds(self.say()))

    def test_quests_off_hides_them(self):
        self.write_quests({"zoom": "2026-11-26"})
        open(os.path.join(self.conf, "quests-off"), "w").close()
        self.assertEqual(self.kinds(self.say()), ["hello", "tip", "joke", "word"])


class TheTips(HelperCase):
    def test_the_tip_pool_is_tips_sh_s(self):
        out = subprocess.run(["bash", "-c", 'eval "$(sed -n "/^_kitty_tips=(/,/^)/p" "$1")"; '
                              'printf "%s\\n" "${_kitty_tips[@]}"', "-", os.path.join(CONFIG, "tips.sh")],
                             capture_output=True, text=True, check=True).stdout.splitlines()
        self.assertGreater(len(out), 20)
        self.assertEqual(self.h.tips(os.path.join(CONFIG, "tips.sh")), out)
        self.assertTrue(any('"' in t for t in out))     # an escaped quote, read as bash reads it

    def test_one_of_them_tells_you_about_the_helper(self):
        self.assertTrue(any("Ctrl+Alt+C" in t for t in self.h.tips(os.path.join(CONFIG, "tips.sh"))))

    def test_tips_are_a_quick_read(self):
        """A tip is one line under the prompt and at most 3 in the sidebar's bubble (80 characters)."""
        with open(os.path.join(CONFIG, "tips.sh"), encoding="utf-8") as f:
            mac = re.search(r'_kitty_tips\+=\("(.*)"\)', f.read()).group(1)
        for t in self.h.tips(os.path.join(CONFIG, "tips.sh")) + [mac]:
            self.assertLessEqual(len(t), 80, t)


class CellColours(HelperCase):
    """The helper's bubble (cells: palette colours by number, no picture): each kind's title colour
    and the muted grey (colour 7) at least 4.5:1 on the background of every theme file."""
    def test_every_theme_file(self):
        def lum(c):
            def ch(v):
                v /= 255
                return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
            return 0.2126 * ch(c[0]) + 0.7152 * ch(c[1]) + 0.0722 * ch(c[2])

        def contrast(a, b):
            la, lb = lum(a), lum(b)
            return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)
        self.assertEqual(self.h.MUTED, "\x1b[37m")
        for name in ("cosmic-dark.conf", "cosmic-light.conf", "dark-theme.auto.conf", "light-theme.auto.conf",
                     "no-preference-theme.auto.conf"):
            t = {}
            with open(os.path.join(CONFIG, name), encoding="utf-8") as f:
                for line in f:
                    m = re.match(r"^(\w+)\s+#([0-9a-fA-F]{6})\b", line)
                    if m:
                        t[m.group(1)] = tuple(int(m.group(2)[i:i + 2], 16) for i in (0, 2, 4))
            for kind, n in list(self.h.KIND_COLOUR.items()) + [("muted", 7)]:
                self.assertGreaterEqual(contrast(t[f"color{n}"], t["background"]), 4.5, (name, kind))


class Pictures(HelperCase):
    def test_the_graphics_protocol_chunks(self):
        data = bytes(range(256)) * 40                      # 10240 bytes: 13656 base64, four chunks
        s = self.h.graphics("a=t,f=100,i=3", data)
        parts = re.findall("\x1b_G([^;]*);([^\x1b]*)\x1b\\\\", s)
        self.assertEqual(len(parts), 4)
        self.assertEqual(parts[0][0], "a=t,f=100,i=3,q=2,m=1")
        self.assertEqual([p[0] for p in parts[1:]], ["m=1", "m=1", "m=0"])
        self.assertTrue(all(len(p[1]) <= 4096 for p in parts))
        self.assertTrue(all(len(p[1]) % 4 == 0 for p in parts[:-1]))
        self.assertEqual(base64.b64decode("".join(p[1] for p in parts)), data)
        self.assertEqual(self.h.graphics("a=d,d=A"), "\x1b_Ga=d,d=A,q=2\x1b\\")
        one = self.h.graphics("a=t,i=1", b"x" * 30)
        self.assertEqual(one.count("\x1b_G"), 1)
        self.assertIn("m=0;", one)

    def test_every_frame_is_shipped_small(self):
        mk = load(MAKE_CAT, "nl_make_cat")                 # (no cairo needed to read its lists)
        self.assertEqual(tuple(n for n in mk.names() if not n.startswith(("mouth-", "eyes-"))), self.h.FRAMES)
        self.assertEqual(tuple(mk.MOUTHS), self.h.MOUTHS)
        self.assertEqual(mk.MOUTH_OF, self.h.MOUTH)              # which mouth each sitting pose wears
        self.assertEqual(tuple(mk.SIZES), self.h.SIZES)
        for size in self.h.SIZES:
            for name in self.h.FRAMES + tuple(f"mouth-{m}" for m in self.h.MOUTHS):
                path = os.path.join(CONFIG, "cat", str(size), name + ".png")
                with open(path, "rb") as f:
                    head = f.read(32)
                self.assertEqual(head[:8], b"\x89PNG\r\n\x1a\n", path)
                self.assertEqual(struct.unpack(">II", head[16:24]), (size, size), path)
                self.assertLess(os.path.getsize(path), 8000 if size <= 192 else 16000, path)
        for size in self.h.SIZES:                          # the eye patches (the sidebar's: nine.py's EYES)
            for way in mk.EYE_LOOK:
                path = os.path.join(CONFIG, "cat", str(size), f"eyes-{way}.png")
                self.assertLess(os.path.getsize(path), 8000, path)
        every = self.h.FRAMES + tuple(f"mouth-{m}" for m in self.h.MOUTHS)
        ids = {self.h.image_id(f, s) for f in every for s in self.h.SIZES}
        self.assertEqual(len(ids), len(every) * len(self.h.SIZES))

    def helper(self, *rolls):
        out = io.StringIO()
        h = self.h.Helper(out, self.conf, self.state, now=lambda: NOON, rng=Dice(*rolls))
        h.size = (77, 37, 10, 20)
        return h, out

    def test_frames_go_once_and_swap_in_place(self):
        h, out = self.helper()
        h.refresh([tab(1, active=True)])
        h.queue = []
        h.draw()
        first = out.getvalue()
        self.assertNotIn("\x1b[2J", first)               # it would free the frames kitty keeps
        self.assertEqual(h.lay["size"], 384)             # 10 rows of 20 px: the 384 px frames, scaled down
        self.assertIn(f"a=t,f=100,i={self.h.image_id('idle', 384)},q=2", first)
        self.assertIn(f"a=p,i={self.h.image_id('idle', 384)},p=7,r=10,z=1,C=1,q=2", first)
        self.assertIn(f"a=p,i={self.h.image_id('mouth-w', 384)},p=8,r=10,z=2,C=1,q=2", first)   # its mouth, over it
        out.truncate(0); out.seek(0)
        h.draw_cat()
        self.assertEqual(out.getvalue(), "")             # nothing changed: nothing written
        h.play("blink")
        h.draw_cat()
        blink = out.getvalue()
        self.assertLess(blink.index("a=p,i=" + str(self.h.image_id("blink", 384))),
                        blink.index(f"a=d,d=i,i={self.h.image_id('idle', 384)}"))   # new, then old off
        h.step()
        out.truncate(0); out.seek(0)
        h.draw_cat()
        back = out.getvalue()
        self.assertNotIn("a=t", back)                    # idle was sent before: only placed again
        self.assertIn(f"a=p,i={self.h.image_id('idle', 384)}", back)

    def test_without_its_frames_the_bubble_shows_alone(self):
        out = io.StringIO()
        h = self.h.Helper(out, self.conf, self.state, now=lambda: NOON, rng=Dice(),
                          cat_dir=os.path.join(self.tmp.name, "nowhere"))
        h.size = (77, 37, 10, 20)
        h.refresh([tab(1, active=True)])
        h.draw()
        self.assertEqual(h.lay["mode"], "alone")
        self.assertNotIn("\x1b_G", out.getvalue())
        self.assertIn("Hello", plain(out.getvalue()))

    def test_the_dice(self):
        h, _ = self.helper(0.1, 0.23, 0.5)
        h.refresh([])
        h.queue = []
        h.roll()
        self.assertEqual(h.frame(), "blink")
        h.queue = []
        h.roll()
        self.assertEqual(h.frame(), "wink")              # a fidget (Dice picks the first)
        h.queue = []
        h.roll()
        self.assertEqual(h.frame(), "idle")
        h.now = lambda: datetime.datetime(2026, 11, 26, 2, 0)
        self.assertEqual(h.frame(), "sleepy")            # at night, nothing waiting: it naps
        h.refresh([tab(2, "blocked")])
        h.queue = []
        self.assertEqual(h.frame(), "idle")              # ... but not while a tab needs you

    def test_it_reacts_to_your_tabs(self):
        h, _ = self.helper()
        h.refresh([tab(1, active=True), tab(2, "working")])
        h.queue = []
        h.sel = 2
        h.refresh([tab(1, active=True), tab(2, "working"), tab(3, "blocked", "API")])
        self.assertEqual(h.frame(), "surprised")
        self.assertEqual(h.items[h.sel]["kind"], "waiting")
        h.queue = []
        h.refresh([tab(1, active=True), tab(2, "done"), tab(3, "blocked", "API")])
        self.assertEqual(h.frame(), "hop-low")
        self.assertEqual(h.items[h.sel]["kind"], "waiting")   # still on what it was showing
        # on the word of the day when a tab finishes (a new line in front of it): still the word
        h.sel = next(i for i, s in enumerate(h.items) if s["kind"] == "word")
        h.queue = []
        h.refresh([tab(1, active=True), tab(2, "done"), tab(3, "blocked", "API"), tab(4, "done")])
        self.assertEqual(h.frame(), "hop-low")
        self.assertEqual(h.items[h.sel]["kind"], "word")
        h.refresh([tab(1, active=True), tab(2, "error"), tab(3, "blocked", "API"), tab(4, "done")])
        self.assertEqual(h.items[h.sel]["kind"], "word")      # an error: a flinch, the bubble stays


def alpha_rows(path):
    """The alpha of every pixel of one of make-cat.py's frames (8-bit palette PNGs, filter 0 on every
    row, transparency in tRNS), as rows of ints."""
    import zlib
    with open(path, "rb") as f:
        d = f.read()
    i, idat, trns, w, h = 8, b"", b"", 0, 0
    while i < len(d):
        n, = struct.unpack(">I", d[i:i + 4])
        kind, body = d[i + 4:i + 8], d[i + 8:i + 8 + n]
        i += 12 + n
        if kind == b"IHDR":
            w, h = struct.unpack(">II", body[:8])
            assert body[8:10] == b"\x08\x03", path
        elif kind == b"tRNS":
            trns = body
        elif kind == b"IDAT":
            idat += body
    raw = zlib.decompress(idat)
    rows = []
    for y in range(h):
        line = raw[y * (w + 1):(y + 1) * (w + 1)]
        assert line[0] == 0, path
        rows.append([trns[p] if p < len(trns) else 255 for p in line[1:]])
    return rows


class WholeCat(unittest.TestCase):
    """The pictures themselves: nothing cut off at the frame's edges (the tail's outline went past
    the bottom), the walking head on its body, and the mouth only over the frames it was drawn for."""
    def setUp(self):
        self.h = load(HELPER, "nl_cat_helper_whole")
        self.mk = load(MAKE_CAT, "nl_make_cat_whole")

    def frame(self, size, name):
        return alpha_rows(os.path.join(CONFIG, "cat", str(size), name + ".png"))

    def test_nothing_cut_off(self):
        for size in self.h.SIZES:
            spare = max(1, size // 64)                  # a few px under the outline, at every size
            for name in self.h.FRAMES:
                a = self.frame(size, name)
                used = [y for y, row in enumerate(a) if any(row)]
                self.assertLessEqual(used[-1], size - 1 - spare, f"{size}/{name}: its bottom is cut off")
                self.assertGreaterEqual(used[0], 1, f"{size}/{name}: its top is cut off")
                cols = [x for row in a for x, v in enumerate(row) if v]
                self.assertGreaterEqual(min(cols), 1, f"{size}/{name}")
                self.assertLessEqual(max(cols), size - 2, f"{size}/{name}")

    def test_the_walking_head_sits_on_its_body(self):
        # down the middle of the head (make-cat.py's WALK_HEAD_X for the walk it draws, drawn at
        # x + 7; walking left is the mirror image), from the top of the head down into its body (84
        # units down the drawing, above where its legs show): no see-through gap, no neck
        for size in self.h.SIZES:
            for way in ("right", "left"):
                for i in range(1, self.mk.WALK_STEPS + 1):
                    a = self.frame(size, f"walk-{way}-{i}")
                    hx = self.mk.WALK_HEAD_X[self.mk.walk_style] + 7
                    u = hx if way == "right" else self.mk.UNITS - hx
                    x = round(u * size / self.mk.UNITS)
                    col = [a[y][x] for y in range(size)]
                    used = [y for y, v in enumerate(col) if v]
                    body = round((84 + self.mk.SIT_Y) * size / self.mk.UNITS)
                    self.assertTrue(col[body], f"{size}/walk-{way}-{i}: no body under the head")
                    gap = [y for y in range(used[0], body) if not col[y]]
                    self.assertEqual(gap, [], f"{size}/walk-{way}-{i}: the head floats over the body")

    def test_a_mouth_only_over_its_own_frames(self):
        self.assertEqual(set(self.h.MOUTH), {n for n, p in self.mk.FRAMES.items()
                                             if p.get("mouth") is None and not p.get("hop") and not p.get("sleep")})
        self.assertFalse(any(n.startswith("walk-") for n in self.h.MOUTH))       # walking: drawn in
        for size in self.h.SIZES:
            for name, m in self.h.MOUTH.items():
                body, mouth = self.frame(size, name), self.frame(size, f"mouth-{m}")
                off = sum(1 for y in range(size) for x in range(size) if mouth[y][x] > 128 and body[y][x] < 128)
                self.assertEqual(off, 0, f"{size}/{name}: mouth-{m} lands off its face")


    def test_eyes_only_over_their_own_frames(self):
        nine = load(os.path.join(CONFIG, "nine.py"), "nl_nine_eyes")
        self.assertEqual(tuple(self.mk.EYE_LOOK), nine.EYES)
        self.assertEqual(tuple(self.mk.EYES_ON), nine.EYES_ON)
        p = self.mk.pose
        self.assertEqual(set(nine.EYES_ON), {n for n, kw in self.mk.FRAMES.items()       # open, looking ahead,
                                             if (lambda q: q["eyes"] == "open" and not q["blink_l"] and not q["blink_r"]
                                                 and not q["look"] and not q["hop"] and not q["sleep"]
                                                 and not q["point"])(p(**kw))})              # the head in place
        for size in self.h.SIZES:
            box = (round((7 + 39 - 7) * size / self.mk.UNITS) - 1, round((self.mk.SIT_Y + 36 - 7) * size / self.mk.UNITS) - 1,
                   round((7 + 61 + 7) * size / self.mk.UNITS) + 1, round((self.mk.SIT_Y + 36 + 7) * size / self.mk.UNITS) + 1)
            for way in nine.EYES:
                patch = self.frame(size, f"eyes-{way}")
                drawn = [(x, y) for y in range(size) for x in range(size) if patch[y][x]]
                self.assertTrue(drawn, way)
                self.assertTrue(all(box[0] <= x <= box[2] and box[1] <= y <= box[3] for x, y in drawn),
                                f"{size}/eyes-{way}: paints outside the eyes")
                for name in nine.EYES_ON:
                    body = self.frame(size, name)
                    off = sum(1 for x, y in drawn if patch[y][x] > 128 and body[y][x] < 200)
                    self.assertEqual(off, 0, f"{size}/{name}: eyes-{way} lands off its eyes")

    def test_eyes_looking_ahead_are_the_pose_itself(self):
        try:
            import cairo
        except ImportError:
            self.skipTest("needs pycairo")
        self.mk.EYE_LOOK["ahead"] = (0.0, 0.0)
        try:
            for size in (96, 192):
                body = self.mk.render(cairo, "idle", size)
                over = self.mk.render(cairo, "idle", size)
                cr = cairo.Context(over)
                cr.set_source_surface(self.mk.render(cairo, "eyes-ahead", size), 0, 0)
                cr.paint()
                a, b = bytes(body.get_data()), bytes(over.get_data())
                worst = max(abs(x - y) for x, y in zip(a, b))
                self.assertLessEqual(worst, 16, size)                 # (only a few antialiased edges differ)
                self.assertLess(sum(1 for x, y in zip(a, b) if abs(x - y) > 8), size // 2, size)
        finally:
            del self.mk.EYE_LOOK["ahead"]


class Keys(HelperCase):
    def test_keys(self):
        c = self.h.command
        for k, want in (("\r", "do"), ("n", "next"), (" ", "next"), ("\x1b[C", "next"), ("p", "prev"),
                        ("\x1b[D", "prev"), ("d", "hide"), ("\x1b", "quit"), ("q", "quit"), ("x", None)):
            self.assertEqual(c(k), want, repr(k))
        got = list(self.h.keys("\x1b_Gi=1;OK\x1b\\n\x1b[C\x1b[<0;30;12M"))
        self.assertEqual(got[:2], ["n", "\x1b[C"])       # a graphics answer is never a key (nor Esc)
        self.assertEqual(got[2], ("mouse", 0, 30, 12, True))

    def test_clicks_hit_the_bubbles_buttons_and_the_cat(self):
        h = self.h
        items = h.suggestions([tab(1, active=True), tab(7, "blocked", "API")], NOON, self.state, self.conf,
                              set(), ["a tip"])
        lay = h.layout(77, 37, 10, 20)
        canvas, cat, regions = h.screen(items, 0, 77, 37, lay)
        found = {r[3]: r for r in regions if r[0] != "cat"}
        self.assertEqual(set(found), {"do", "next", "quit"})
        for cmd, (row, c0, c1, _) in found.items():
            line = plain(canvas[row])
            self.assertEqual(h.hit(regions, c0, row), cmd)
            self.assertEqual(h.hit(regions, c1, row), cmd)
            word = {"do": "Go there", "next": "Next", "quit": "×"}[cmd]
            self.assertIn(word, line[c0 - 1:c1])
        self.assertEqual(h.hit(regions, cat[0] + 2, cat[1] + 2), "pet")
        self.assertIsNone(h.hit(regions, 1, 1))

    def test_what_a_command_does(self):
        out = io.StringIO()
        h = self.h.Helper(out, self.conf, self.state, now=lambda: NOON, rng=Dice())
        h.refresh([tab(1, active=True), tab(4, "blocked", "API")])
        self.assertEqual(h.act("do"), "focus:104")
        self.assertEqual(h.act("hide"), "")              # about a tab: stays, and says why
        self.assertIn("stays", h.notice)
        self.assertFalse(os.path.exists(os.path.join(self.state, "cat-helper-hidden")))
        h.act("next")
        tip = h.items[h.sel]
        self.assertEqual(h.act("do"), "")                # nothing to do: the next one
        self.assertEqual(h.sel, 2)
        h.act("prev")
        self.assertEqual(h.items[h.sel], tip)
        h.act("hide")
        self.assertIn(tip["key"], self.h.load_hidden(self.state))
        self.assertNotIn(tip["key"], [s["key"] for s in h.items])
        self.assertEqual(h.act("quit"), "quit")


class Layout(HelperCase):
    def test_it_fits_every_window(self):
        h = self.h
        items = h.suggestions([tab(1, active=True), tab(7, "blocked", "A tab with a rather long name indeed")],
                              NOON, self.state, self.conf, set(), ["a tip"])
        modes = set()
        for cols in (20, 30, 40, 50, 77, 120, 200):
            for lines in (6, 10, 16, 24, 37, 60):
                for cw, ch in ((10, 20), (8, 17), (20, 40)):
                    lay = h.layout(cols, lines, cw, ch)
                    modes.add(lay["mode"])
                    for sel in range(len(items)):
                        canvas, cat, _ = h.screen(items, sel, cols, lines, lay, "Got it.")
                        self.assertTrue(all(1 <= y <= lines for y in canvas), (cols, lines))
                        for y, text in canvas.items():
                            self.assertLessEqual(h.cells(plain(text)), cols, (cols, lines, y, plain(text)))
                        if cat:
                            left, top, rows, ccols = cat
                            self.assertLessEqual(left + ccols - 1, cols)
                            self.assertLess(top + rows - 1, lines)   # above the footer
        self.assertEqual(modes, {"side", "stacked", "alone"})


class Polish(HelperCase):
    """The bubble's tail, the frames' size, the buttons in a narrow bubble, where clicks land."""
    def items(self, *more):
        return self.h.suggestions([tab(1, active=True), tab(7, "blocked", "API"), *more], NOON, self.state,
                                  self.conf, set(), ["a tip"])

    def test_the_tail_joins_the_bubble_and_points_at_the_cat(self):
        h = self.h
        items = self.items()
        # beside the cat: ╶─┤ on the bubble's left border, at the cat's cheek
        lay = h.layout(77, 37, 10, 20)
        canvas, cat, _ = h.screen(items, 0, 77, 37, lay)
        rows = [y for y, t in canvas.items() if "╶─┤" in plain(t)]
        self.assertEqual(len(rows), 1)
        left, top, crows, ccols = cat
        self.assertTrue(top + crows // 4 <= rows[0] <= top + crows * 3 // 4, (rows, cat))
        x = plain(canvas[rows[0]]).index("╶─┤")
        self.assertEqual(x + 3, lay["bubble_col"])         # ┤ (1-based x + 3) is the bubble's left border
        self.assertNotIn("◂", "".join(map(plain, canvas.values())))
        # the cat above: ╷ under it, on the top border's ┴
        lay = h.layout(40, 37, 10, 20)
        self.assertEqual(lay["mode"], "stacked")
        canvas, cat, _ = h.screen(items, 0, 40, 37, lay)
        left, top, crows, ccols = cat
        stem = plain(canvas[top + crows])
        self.assertEqual(stem.strip(), "╷")
        x = stem.index("╷")
        self.assertEqual(plain(canvas[top + crows + 1])[x], "┴")
        self.assertLessEqual(abs(x + 1 - (left + ccols // 2)), 2)   # under the cat's mouth
        # a narrow bubble whose title fills its middle: the cat moves over the ─ the tail can join
        for cols in range(16, 60):
            for cw, ch in ((10, 20), (20, 40)):
                lay = h.layout(cols, 40, cw, ch)
                if lay["mode"] != "stacked":
                    continue
                for sel in range(len(items)):
                    canvas, cat, _ = h.screen(items, sel, cols, 40, lay)
                    left, top, crows, ccols = cat
                    x = plain(canvas[top + crows]).index("╷")
                    self.assertEqual(plain(canvas[top + crows + 1])[x], "┴", (cols, cw, sel))
                    self.assertTrue(left <= x + 1 < left + ccols, (cols, cw, sel, cat, x))   # under the picture
                    # where a ─ of the top border is one the cat can sit right over, its mouth is there
                    spots = h.top_border(items[sel], sel, len(items), lay["width"])[2]
                    if any(ccols // 2 + 1 <= lay["bubble_col"] + c <= cols - ccols + ccols // 2 + 1 for c in spots):
                        self.assertLessEqual(abs(x + 1 - (left + ccols // 2)), 1, (cols, cw, sel, cat, x))
                    self.assertLessEqual(left + ccols - 1, cols)
        # alone: no tail
        lay = h.layout(30, 12, 10, 20)
        self.assertEqual(lay["mode"], "alone")
        canvas, _, _ = h.screen(items, 0, 30, 12, lay)
        self.assertFalse(set("┤┴╷╶") & set("".join(map(plain, canvas.values()))))

    def test_the_stacked_tail_finds_the_border_past_a_long_title(self):
        item = {"kind": "tip", "title": "Today's tip", "text": "x", "action": None}
        lines, _, col = self.h.bubble(item, 0, 3, 26, tail=("top", 8))
        top = plain(lines[0])
        self.assertEqual(top[col], "┴")
        self.assertIn("Today's tip", top)                # the title stays whole
        self.assertEqual(len(top), 26)

    def test_the_cat_is_never_scaled_up(self):
        h = self.h
        for ch in range(8, 97, 4):
            for cols, lines in ((40, 30), (80, 40), (200, 60), (60, 14)):
                lay = h.layout(cols, lines, max(4, ch // 2), ch)
                if lay["cat"]:
                    px = lay["cat"][1] * ch
                    self.assertGreaterEqual(lay["size"], px, (ch, cols, lines))
                    self.assertEqual(lay["size"], min(s for s in h.SIZES if s >= px), (ch, cols, lines))
        self.assertEqual(h.layout(77, 37, 10, 20)["size"], 384)     # 200 px: the big frames
        self.assertEqual(h.layout(77, 37, 20, 40)["cat"][1], 6)     # a 2x screen: 6 rows of 40 px
        self.assertEqual(h.layout(77, 37, 20, 40)["size"], 384)
        self.assertEqual(h.layout(77, 37, 32, 64)["cat"][1], 6)     # 6 rows still fit 384 px
        self.assertEqual(h.layout(120, 60, 40, 80)["cat"][1], 4)
        self.assertEqual(h.layout(120, 60, 60, 120)["cat"][1], 3)   # fewer rows rather than a soft cat

    def test_a_narrow_bubble_keeps_every_button(self):
        h = self.h
        go = self.items()[0]
        quest = {"kind": "quest", "title": "Today's quest", "text": "Use it once.", "action": ("help",),
                 "button": "All shortcuts"}
        tip = {"kind": "tip", "title": "Today's tip", "text": "A tip.", "action": None}
        for item, n, want in ((go, 5, {"do", "next", "quit"}), (quest, 5, {"do", "next", "quit"}),
                              (tip, 5, {"next", "quit"}), (go, 1, {"do", "quit"}), (tip, 1, {"quit"})):
            for width in range(10, 60):
                lines, regions, _ = h.bubble(item, 0, n, width)
                self.assertEqual({r[3] for r in regions}, want, (item["kind"], n, width))
                self.assertTrue(all(h.cells(plain(x)) == width for x in lines), (width, lines))
        lines = [plain(x) for x in h.bubble(quest, 0, 5, 30)[0]]
        self.assertIn("Shortcuts ↵", lines[-2])
        self.assertIn("Next ›", lines[-2])
        self.assertNotIn("×", lines[-2])                       # close is the × in the top right corner
        self.assertTrue(lines[0].endswith(" × ╮"), lines[0])
        self.assertIn(" Go there ↵    Next tip › ", plain(h.bubble(go, 0, 5, 40, next_kind="tip")[0][-2]))
        # the buttons are filled chips: the action and Next in different fills
        row = h.bubble(go, 0, 5, 40, chips={"do": "<DO>", "next": "<NX>"})[0][-2]
        self.assertIn("<DO> Go there ↵ ", row)
        self.assertIn("<NX> Next › ", row)

    def test_clicks_land_only_on_buttons_drawn(self):
        h = self.h
        items = self.items(tab(8, "done"))
        labels = {"do": ("↵",), "next": ("›",), "quit": ("×",)}
        for cols in (20, 30, 40, 77, 120):
            for lines in (4, 5, 6, 8, 10, 16, 37):
                for cw, ch in ((10, 20), (20, 40)):
                    lay = h.layout(cols, lines, cw, ch)
                    for sel in range(len(items)):
                        for notice in ("", "Got it: I won't suggest that one again."):
                            canvas, cat, regions = h.screen(items, sel, cols, lines, lay, notice)
                            for r in regions:
                                if r[0] == "cat":
                                    continue
                                row, c0, c1, cmd = r
                                where = (cols, lines, cw, sel, notice, r)
                                self.assertLess(row, lines, where)          # never the footer
                                text = plain(canvas.get(row, ""))
                                self.assertTrue(any(w in text[c0 - 1:c1] for w in labels[cmd]), (where, text))
                            if lines >= 6 and cols >= 14:                    # room for the buttons: all there
                                self.assertIn("quit", {r[3] for r in regions if r[0] != "cat"}, (cols, lines, sel))


class Behaviour(HelperCase):
    """What a review asked for: the day's picks rotate, dismissals are kept safely, the tab that
    just started waiting is offered, the clocks keep running."""
    def test_a_line_hidden_before_the_sha256_keys_stays_hidden(self):
        import hashlib
        old = "tip:" + hashlib.new("sha1", b"t0", usedforsecurity=False).hexdigest()[:10]
        self.assertTrue(self.h.is_hidden("tip", "t0", {old}))
        self.assertTrue(self.h.is_hidden("tip", "t0", {self.h.key_of("tip", "t0")}))
        self.assertFalse(self.h.is_hidden("tip", "t1", {old}))
        self.assertNotEqual(self.h.daily("tip", ["t0", "t1"], 0, 0, {old}), 0)

    def test_every_remaining_daily_line_comes_round(self):
        pool = [f"t{i}" for i in range(7)]
        hidden = {self.h.key_of("tip", "t0"), self.h.key_of("tip", "t3")}    # five left
        for offset in (3, 5, 7):
            picks = {self.h.daily("tip", pool, 739000 + d, offset, hidden) for d in range(5)}
            self.assertEqual(picks, {1, 2, 4, 5, 6}, offset)

    def test_two_helpers_hiding_at_once_lose_nothing(self):
        code = ("import importlib.util, sys; s = importlib.util.spec_from_file_location('h', sys.argv[1]); "
                "h = importlib.util.module_from_spec(s); s.loader.exec_module(h)\n"
                "for i in range(30): h.hide(sys.argv[2], f'{sys.argv[3]}:{i}')")
        procs = [subprocess.Popen([sys.executable, "-c", code, HELPER, self.state, f"p{n}"]) for n in range(4)]
        for p in procs:
            self.assertEqual(p.wait(timeout=60), 0)
        self.assertEqual(len(self.h.load_hidden(self.state)), 120)

    def test_a_read_only_state_folder_keeps_the_line_and_says_so(self):
        h = self.h.Helper(io.StringIO(), self.conf, self.state, now=lambda: NOON, rng=Dice())
        h.refresh([tab(1, active=True)])
        h.sel = next(i for i, s in enumerate(h.items) if s["kind"] == "tip")
        before = list(h.items)
        with mock.patch.object(self.h, "hide", side_effect=PermissionError("read-only")):
            self.assertEqual(h.act("hide"), "")
        self.assertIn("Not saved", h.notice)
        self.assertEqual(h.items, before)
        self.assertEqual(h.items[h.sel]["kind"], "tip")

    def test_the_tab_that_just_started_waiting_is_offered(self):
        h = self.h.Helper(io.StringIO(), self.conf, self.state, now=lambda: NOON, rng=Dice())
        h.refresh([tab(1, active=True), tab(2, "blocked", "old")])
        self.assertEqual(h.items[h.sel]["action"], ("focus", 102))
        tabs = [tab(1, active=True), tab(2, "blocked", "old"), tab(5, "blocked", "new")]
        self.assertTrue(h.refresh(tabs))
        self.assertEqual(h.items[h.sel]["action"], ("focus", 105))
        self.assertIn("tab 5", h.items[h.sel]["text"])
        self.assertFalse(h.refresh(tabs))                  # a second later: still tab 5
        self.assertEqual(h.items[h.sel]["action"], ("focus", 105))
        h.refresh([tab(1, active=True), tab(2, "blocked", "old"), tab(5, "done", "new")])
        self.assertEqual(h.items[h.sel]["action"], ("focus", 102))   # done waiting: the usual order

    def test_a_jump_alone_still_redraws(self):
        h = self.h.Helper(io.StringIO(), self.conf, self.state, now=lambda: NOON, rng=Dice())
        tabs = [tab(1, active=True), tab(7, "blocked", "API")]
        h.refresh(tabs)
        h.sel = len(h.items) - 1                          # reading the word of the day
        h.seen = (set(), h.seen[1], h.seen[2])            # ... when tab 7 (already listed) starts waiting
        self.assertTrue(h.refresh(tabs))                  # same lines, but the bubble moved to it
        self.assertEqual(h.items[h.sel]["kind"], "waiting")

    def test_the_clocks_run_while_keys_keep_coming(self):
        h = self.h.Helper(io.StringIO(), self.conf, self.state, now=lambda: NOON, rng=Dice())
        h.refresh([tab(1, active=True)])
        h.queue = []
        h.start_clocks(0.0)
        looks = []
        h.play("hop")
        t = 0.0
        while t < 2.05:                                  # a held arrow: a batch of keys every 30 ms
            h.due(t, lambda: looks.append(t) or [tab(1, active=True)])
            t += 0.03
        self.assertEqual(len(looks), 2)                  # the tabs looked at once a second
        self.assertFalse(h.queue)                        # the hop played through (11 ticks of 1/8 s)
        self.assertLess(h.wait(t), 1.0)

    def test_without_kitty_the_day_still_turns(self):
        day = [datetime.datetime(2026, 11, 26, 23, 59, 59)]
        h = self.h.Helper(io.StringIO(), self.conf, self.state, now=lambda: day[0], rng=Dice())
        h.refresh([])
        h.start_clocks(0.0)
        daily = lambda: [s["key"] for s in h.items if s["kind"] in ("tip", "joke", "word")]
        before = daily()
        day[0] = datetime.datetime(2026, 11, 27, 0, 0, 1)
        self.assertTrue(h.due(1.5, lambda: None))        # kitty can't be asked: the rows it had
        self.assertNotEqual(daily(), before)             # the next day's lines
        self.assertTrue(h.items[0]["text"].startswith("Hi, night owl!"))


class Toggle(HelperCase):
    def test_which_windows_are_helpers(self):
        conf_dir = os.path.join(self.tmp.name, "kc")
        os.makedirs(conf_dir)
        open(os.path.join(conf_dir, "kitty.conf"), "w").close()
        h = self.h
        self.assertTrue(h._is_helper(["python3", os.path.join(conf_dir, "cat-helper.py")]))
        self.assertTrue(h._is_helper(["sh", "-c", 'exec python3 "${KITTY_CONFIG_DIRECTORY:-x}/cat-helper.py"']))
        self.assertFalse(h._is_helper(["python3", os.path.join(conf_dir, "cat-helper.py"), "say"]))
        self.assertFalse(h._is_helper(["vim", "cat-helper.py"]))
        # only the script counts, not an argument that happens to be the helper's path
        self.assertFalse(h._is_helper(["python3", "report.py", os.path.join(conf_dir, "cat-helper.py")]))
        self.assertTrue(h._is_helper(["python3", "-u", os.path.join(conf_dir, "cat-helper.py"), "panel"]))
        self.assertTrue(h._is_helper(["python3", os.path.join(conf_dir, "cat-helper.py"), "panel"]))
        self.assertFalse(h._is_helper(["bash"]))
        data = [{"tabs": [
            {"windows": [{"id": 1, "cmdline": ["bash"]},
                         {"id": 2, "cmdline": ["sh", "-c", 'exec python3 "${KITTY_CONFIG_DIRECTORY:-x}/cat-helper.py"'],
                          "is_self": True}]},
            {"windows": [{"id": 3, "cmdline": ["sh", "-c", 'exec python3 "${KITTY_CONFIG_DIRECTORY:-x}/cat-helper.py"']}]}]}]
        self.assertEqual(h.other_helpers(data), [3])
        self.assertEqual(h.other_helpers(data, here_only=True), [])
        data[0]["tabs"][0]["windows"].insert(1, dict(data[0]["tabs"][1]["windows"][0], id=4))
        self.assertEqual(h.other_helpers(data, here_only=True), [4])
        with mock.patch.object(h, "kitty") as k:
            self.assertEqual(h.toggle_off_others(data), (True, ""))
            self.assertEqual(sorted(c.args[2] for c in k.call_args_list), ["id:3", "id:4"])
        gone = subprocess.CalledProcessError(1, "kitty", stderr="Error: No matching windows for expression: id:4")
        with mock.patch.object(h, "kitty", side_effect=gone):
            self.assertEqual(h.toggle_off_others(data), (True, ""))     # gone already: closed
        refused = subprocess.CalledProcessError(1, "kitty", stderr="Error: remote control is disabled")
        with mock.patch.object(h, "kitty", side_effect=refused):
            self.assertEqual(h.toggle_off_others(data), (False, h.CLOSE_FAILED))   # this one stays open

    def test_run_from_a_shell_its_own_tab_isnt_working(self):
        h = self.h
        me = {"id": 2, "is_self": True, "is_active": True, "title": "~", "cwd": "/w/proj", "cmdline": ["bash"],
              "foreground_processes": [{"cmdline": ["python3", "/k/cat-helper.py"]}], "program_status": []}
        busy = {"id": 3, "is_active": True, "title": "npm run build", "cwd": "/w/proj", "cmdline": ["bash"],
                "foreground_processes": [{"cmdline": ["npm", "run", "build"]}], "program_status": []}
        data = [{"is_focused": True, "tabs": [
            {"id": 1, "is_active": True, "title": "~", "windows": [me]},
            {"id": 5, "is_active": False, "title": "npm run build", "windows": [busy]}]}]
        rows = h.own_tab_state(h._finder.rows(data), data)
        self.assertEqual([r["state"] for r in rows], ["", "working"])
        hello = h.suggestions(rows, NOON, self.state, self.conf, set(), [])[0]["text"]
        self.assertTrue(hello.endswith("Nothing needs you right now. One tab is working."), hello)

    def test_without_a_terminal_it_prints(self):
        r = subprocess.run([sys.executable, HELPER], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           env=os.environ, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, r"^Hello: (Good (morning|afternoon|evening)|Hi, night owl)!")
        self.assertIn("Today's tip: ", r.stdout)


if __name__ == "__main__":
    unittest.main()
