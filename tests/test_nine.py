#!/usr/bin/env python3
"""Unit tests for config/nine.py, the kitty-independent parts of the sidebar's cat: walking, which
picture shows, talking at a steady pace, the bubble picture, where the bubble goes, and the memory
that keeps it from repeating itself. No kitty, no display.
    python3 -m unittest discover -s tests"""
import importlib.util
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


def load():
    spec = importlib.util.spec_from_file_location("nl_nine", os.path.join(HERE, "..", "config", "nine.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def fake_text(s, rgb):
    """A stand-in for kitty's text renderer: 7 px a character, 18 px tall, every pixel ink."""
    w = 7 * len(s)
    return bytes((*rgb, 255)) * (w * 18), w, 18


class Walking(unittest.TestCase):
    def setUp(self):
        self.n = load()

    def test_a_route_goes_down_along_and_up(self):
        r = self.n.route
        self.assertEqual(r((10, 400), (200, 400), 400), [(200, 400)])                 # along the floor
        self.assertEqual(r((10, 400), (230, 100), 400), [(230, 400), (230, 100)])     # along, then up
        self.assertEqual(r((230, 100), (10, 400), 400), [(230, 400), (10, 400)])      # down, then along
        self.assertEqual(r((120, 150), (20, 400), 400), [(120, 400), (20, 400)])      # from a perch

    def test_a_step_never_overshoots(self):
        x, y, done = self.n.step((0, 0), (10, 0), 1.0, 45)
        self.assertEqual((x, y, done), (10, 0, True))
        x, y, done = self.n.step((0, 0), (100, 0), 0.1, 45)
        self.assertAlmostEqual(x, 4.5)
        self.assertFalse(done)

    def test_which_picture_shows(self):
        f = self.n.pick_frame
        self.assertEqual(f(), "idle")
        self.assertEqual(f(asleep=True), "sleepy")
        self.assertEqual(f((100, 0), (0, 0), 2.3, 1), "walk-right-3")
        self.assertEqual(f((0, 0), (100, 0), 0.0, -1), "walk-left-1")
        self.assertIn(f((0, 0), (0, 300), 1.0, 1), ("hop", "hop-low"))              # climbing: bounding
        self.assertEqual(f(queue=[["blink", 1]]), "blink")
        self.assertEqual(f(spot="visit"), "look-left")
        self.assertEqual(f(spot="visit", pointing=True), "point-left")
        self.assertEqual(f(carried=True, queue=[["blink", 1]]), "surprised")
        frames = set()
        for name, steps in self.n.MOVES.items():
            frames |= {fr for fr, ticks in steps}
            self.assertTrue(all(ticks > 0 for _, ticks in steps), name)
        ch = importlib.util.spec_from_file_location("ch", os.path.join(HERE, "..", "config", "cat-helper.py"))
        helper = importlib.util.module_from_spec(ch)
        ch.loader.exec_module(helper)
        self.assertLessEqual(frames | {"point-left", "look-left", "sleepy"}, set(helper.FRAMES))   # all drawn


class Climbing(unittest.TestCase):
    """Up to a tab (and down again) in even hops on a small arc, set by the time since the climb
    began: no sliding, no wobble, the same whatever the timer's ticks."""
    def setUp(self):
        self.n = load()

    def visual(self, y, frame, px):
        return y - self.n.LIFT[frame] * px             # where the cat itself is (its frame lifts it)

    def test_even_hops_that_arrive(self):
        n, px = self.n, 120
        self.assertEqual(n.hops(640, 200, px), 7)       # 440 px, at most 72 a hop
        self.assertEqual(n.hops(200, 640, px), 7)       # the same way down
        self.assertEqual(n.hops(640, 630, px), 1)
        total = n.hops(640, 200, px) * n.HOP_SECONDS
        self.assertEqual(n.hop_at(640, 200, px, total), (200.0, "hop-low", True))
        y, frame, done = n.hop_at(640, 200, px, 0.0)
        self.assertFalse(done)
        self.assertAlmostEqual(self.visual(y, frame, px), 640)
        for i in range(1, 7):                           # each hop lands where the next takes off
            y, frame, _ = n.hop_at(640, 200, px, i * n.HOP_SECONDS)
            self.assertAlmostEqual(self.visual(y, frame, px), 640 - 440 * i / 7, places=6)

    def test_no_wobble(self):
        n, px = self.n, 120
        total = n.hops(640, 200, px) * n.HOP_SECONDS
        prev, prev2, frames = None, None, set()
        for k in range(int(total * 240)):               # 240 samples a second: the motion itself is smooth
            y, frame, done = n.hop_at(640, 200, px, k / 240)
            frames.add(frame)
            v = self.visual(y, frame, px)
            if prev is not None:
                self.assertLess(abs(v - prev), 0.06 * px, k)      # no jumps (a frame swap doesn't move it)
            prev = v
            self.assertLessEqual(v, 640 + 1e-6)                    # never below where it started
            self.assertGreaterEqual(v, 200 - 1e-6)                 # nor over the tab
            if prev2 is not None:
                self.assertLessEqual(v, prev2 + 1e-9, k)           # never back down a little: no wobble
            prev2 = v
        self.assertEqual(frames, {"hop", "hop-low"})
        # the time decides, not the ticks: the same moment gives the same place
        self.assertEqual(n.hop_at(640, 200, px, 0.5), n.hop_at(640, 200, px, 0.5))

    def test_quick_off_soft_landing_and_the_way_down(self):
        n, px = self.n, 120
        T = n.HOP_SECONDS
        def at(y0, y1, el):
            y, frame, _ = n.hop_at(y0, y1, px, el)
            return self.visual(y, frame, px)
        rise = 440 / 7
        # up: most of a hop's height in its first half, no pause at the step between two hops
        self.assertGreater(640 - at(640, 200, T / 2), 0.7 * rise)
        self.assertGreater(at(640, 200, T - 0.001) - at(640, 200, T + 0.01), 0.05 * rise)
        # down: it drops off slowly and lands quick (as a thrown ball does), and never goes back up
        self.assertLess(at(200, 640, T / 2) - 200, 0.3 * rise)
        ys = [at(200, 640, k / 240) for k in range(int(7 * T * 240))]
        self.assertTrue(all(b >= a - 1e-9 for a, b in zip(ys, ys[1:])))

    def test_lift_matches_the_drawing(self):
        spec = importlib.util.spec_from_file_location("mk", os.path.join(HERE, "..", "scripts", "make-cat.py"))
        mk = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mk)
        for frame, lift in self.n.LIFT.items():
            self.assertAlmostEqual(lift, mk.HOP_UP * mk.FRAMES[frame]["hop"] / mk.UNITS, msg=frame)


class Eyes(unittest.TestCase):
    """Where the eyes look: eight ways in 45° slices (screen y goes down), ahead when the pointer is
    unknown, near, or has rested; the window whose pointer cell changed holds the pointer."""
    def setUp(self):
        self.n = load()

    def test_eight_ways(self):
        lw = self.n.look_way
        eye = (100, 500)
        for (dx, dy), want in (((300, 0), "right"), ((300, -300), "up-right"), ((0, -300), "up"),
                               ((-300, -300), "up-left"), ((-300, 0), "left"), ((-300, 300), "down-left"),
                               ((0, 300), "down"), ((300, 300), "down-right")):
            self.assertEqual(lw(eye, (eye[0] + dx, eye[1] + dy)), want, (dx, dy))
        self.assertEqual(lw(eye, (400, 500 - 120)), "right")        # 21.8°: still right
        self.assertEqual(lw(eye, (400, 500 - 130)), "up-right")     # 23.4°: up-right
        self.assertEqual(lw(eye, (400, 500 + 130)), "down-right")
        self.assertEqual(set(self.n.EYES), {lw(eye, (eye[0] + 300 * dx, eye[1] + 300 * dy))
                                            for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy})

    def test_ahead_when_unknown_or_near(self):
        lw = self.n.look_way
        self.assertEqual(lw((100, 500), None), "")
        self.assertEqual(lw(None, (1, 1)), "")
        self.assertEqual(lw((100, 500), (130, 520), 50), "")         # 36 px away, near is 50
        self.assertEqual(lw((100, 500), (160, 500), 50), "right")
        self.assertEqual(lw((100, 500), (100, 500)), "")             # right on it

    def test_the_window_whose_cell_changed(self):
        n, gz = self.n, {}
        n.gaze_cells(gz, {1: ((5, 5), (55, 110)), 2: ((0, 0), (900, 10))}, 10.0)
        self.assertIsNone(n.gaze_target(gz, 10.0))                   # first look: old news
        n.gaze_cells(gz, {1: ((5, 5), (55, 110)), 2: ((3, 0), (930, 10))}, 10.25)
        self.assertEqual(n.gaze_target(gz, 10.25), (930, 10))        # window 2's cell moved
        n.gaze_cells(gz, {1: ((5, 5), (60, 110)), 2: ((3, 0), (930, 10))}, 10.5)
        self.assertEqual(n.gaze_target(gz, 10.5), (930, 10))         # the same cell elsewhere (a resize): no move
        n.gaze_cells(gz, {3: ((7, 7), (400, 400))}, 11.0)            # another tab: its window is new
        self.assertEqual(n.gaze_target(gz, 11.0), (930, 10))
        n.gaze_cells(gz, {2: ((4, 0), (940, 10))}, 11.25)            # back: window 2 seen afresh
        self.assertEqual(n.gaze_target(gz, 11.25), (930, 10))

    def test_rested_eyes_look_ahead(self):
        n, gz = self.n, {}
        self.assertIsNone(n.gaze_target(gz, 0.0))
        n.gaze_point(gz, (10, 20), 100.0)
        self.assertEqual(n.gaze_target(gz, 100.0 + n.EYES_STILL - 0.01), (10, 20))
        self.assertIsNone(n.gaze_target(gz, 100.0 + n.EYES_STILL))


class Dice:
    """The cat's dice, pinned: random() gives roll, uniform() the low or the high end."""
    def __init__(self, roll=0.0, high=True):
        self.roll, self.high, self.rolls = roll, high, 0

    def random(self):
        self.rolls += 1
        return self.roll

    def uniform(self, a, b):
        self.rolls += 1
        return b if self.high else a


class EyesNowAndThen(unittest.TestCase):
    """The eyes follow the pointer only in a spell of interest: caught when the pointer starts
    moving after a rest (one roll per start), held EYES_SPELL seconds, then a cooldown; a rare
    glance at a pointer at rest; nothing while asleep, walking, talking or with the eyes off."""
    def setUp(self):
        self.n = load()

    def moving(self, gz, t0, t1, at=(500, 50)):
        """The pointer moving from t0 to t1 (seen 4 times a second)."""
        t = t0
        while t <= t1 + 1e-9:
            self.n.gaze_point(gz, at, t)
            t += 0.25

    def test_catches_interest_follows_and_gives_up(self):
        n, gz, dice = self.n, {}, Dice(0.0, high=True)
        self.assertIsNone(n.gaze_mind(gz, 0.0, dice))                    # never seen: ahead
        n.gaze_point(gz, (500, 50), 10.0)                                 # it starts moving
        self.assertEqual(n.gaze_mind(gz, 10.0, dice), (500, 50))           # caught
        spell = n.EYES_SPELL[1]
        n.gaze_point(gz, (510, 60), 10.25)
        self.assertEqual(n.gaze_mind(gz, 10.25, dice), (510, 60))          # follows
        n.gaze_point(gz, (520, 60), 10.0 + spell - 0.1)
        self.assertEqual(n.gaze_mind(gz, 10.0 + spell - 0.1, dice), (520, 60))
        n.gaze_point(gz, (530, 60), 10.0 + spell)
        self.assertIsNone(n.gaze_mind(gz, 10.0 + spell, dice))             # lost interest, still moving
        self.assertEqual(gz["calm"], 10.0 + spell + n.EYES_COOL[1])

    def test_one_roll_per_start(self):
        n, gz = self.n, {}
        miss = Dice(0.9)
        n.gaze_point(gz, (500, 50), 10.0)
        self.assertIsNone(n.gaze_mind(gz, 10.0, miss))                     # not this time
        hit = Dice(0.0)
        for i in range(1, 8):                                             # it keeps moving: no new roll
            n.gaze_point(gz, (500 + i, 50), 10.0 + i * 0.25)
            self.assertIsNone(n.gaze_mind(gz, 10.0 + i * 0.25, hit))
        self.assertEqual(hit.rolls, 0)                                     # (the glance was scheduled already)
        t = 11.75 + n.EYES_REST                                           # it rested, then moves again
        n.gaze_point(gz, (600, 50), t)
        self.assertEqual(n.gaze_mind(gz, t, hit), (600, 50))

    def test_the_chance(self):
        n = self.n
        self.assertEqual(n.EYES_CATCH, 0.5)
        for roll, caught in ((0.49, True), (0.5, False)):
            gz = {}
            n.gaze_point(gz, (1, 2), 5.0)
            self.assertEqual(n.gaze_mind(gz, 5.0, Dice(roll)) is not None, caught, roll)

    def test_cooldown(self):
        n, gz, dice = self.n, {}, Dice(0.0, high=False)                   # the shortest spell and cooldown
        n.gaze_point(gz, (500, 50), 0.0)
        self.assertIsNotNone(n.gaze_mind(gz, 0.0, dice))
        end = n.EYES_SPELL[0]
        self.assertIsNone(n.gaze_mind(gz, end, dice))                      # over
        t = end + n.EYES_REST + 1                                         # a new start, too soon
        n.gaze_point(gz, (600, 50), t)
        self.assertIsNone(n.gaze_mind(gz, t, dice))
        t = end + n.EYES_COOL[0] + 1                                      # after the cooldown: caught again
        n.gaze_point(gz, (700, 50), t)
        self.assertEqual(n.gaze_mind(gz, t, dice), (700, 50))

    def test_glances_at_a_still_pointer_now_and_then(self):
        n, gz, dice = self.n, {}, Dice(0.9, high=False)                   # never caught moving
        n.gaze_point(gz, (500, 50), 0.0)
        self.assertIsNone(n.gaze_mind(gz, 0.0, dice))
        due = gz["glance_at"]
        self.assertEqual(due, n.EYES_GLANCE[0])
        self.assertIsNone(n.gaze_mind(gz, due - 1, dice))
        self.assertEqual(n.gaze_mind(gz, due, dice), (500, 50))            # a glance, long after it rested
        self.assertEqual(n.gaze_mind(gz, due + n.EYES_GLANCE_SPELL[0] - 0.1, dice), (500, 50))
        self.assertIsNone(n.gaze_mind(gz, due + n.EYES_GLANCE_SPELL[0], dice))

    def test_stays_put_while_asleep_or_busy(self):
        n, gz, dice = self.n, {}, Dice(0.0)
        n.gaze_point(gz, (500, 50), 10.0)
        self.assertIsNone(n.gaze_mind(gz, 10.0, dice, able=False))         # asleep (or off): no roll
        self.assertEqual(dice.rolls, 0)
        self.assertIsNone(n.gaze_mind(gz, 10.5, dice))                     # awake: that start is spent
        n.gaze_point(gz, (500, 50), 20.0)
        self.assertIsNotNone(n.gaze_mind(gz, 20.0, dice))                  # caught
        self.assertIsNone(n.gaze_mind(gz, 20.25, dice, able=False))        # it walks off: the spell ends
        self.assertIsNone(gz["until"])
        n.gaze_point(gz, (500, 50), 120.0)
        self.assertIsNone(n.gaze_mind(gz, 120.0, dice, able=False))        # glances wait too
        self.assertIsNone(n.gaze_mind(gz, 1e6, dice, able=False))

    def test_curious_on_cue(self):
        n, gz = self.n, {}
        n.gaze_curious(gz, 0.0, 30.0)
        n.gaze_point(gz, (500, 50), 1.0)
        self.assertEqual(n.gaze_mind(gz, 1.0, Dice(0.9)), (500, 50))
        n.gaze_point(gz, (100, 50), 29.0)
        self.assertEqual(n.gaze_mind(gz, 29.0, Dice(0.9)), (100, 50))


class CatGender(unittest.TestCase):
    """She (the default) wears a bow (config/cat/<size>/), he a plain collar (config/cat/he/<size>/,
    the frames with a collar; the mouths and eyes are shared)."""
    def test_the_setting_and_the_pictures(self):
        n = load()
        cat = os.path.join(HERE, "..", "config", "cat")
        with tempfile.TemporaryDirectory() as conf:
            self.assertEqual(n.cat_gender(conf), "she")
            with open(os.path.join(conf, "cat-gender"), "w") as f:
                f.write("male\n")
            self.assertEqual(n.cat_gender(conf), "he")
        self.assertEqual(n.frame_path(cat, 192, "idle"), os.path.join(cat, "192", "idle.png"))
        self.assertEqual(n.frame_path(cat, 192, "idle", "he"), os.path.join(cat, "he", "192", "idle.png"))
        self.assertEqual(n.frame_path(cat, 192, "mouth-w", "he"), os.path.join(cat, "192", "mouth-w.png"))
        self.assertEqual(n.frame_path("/nowhere", 96, "walk-left-1", "he"), os.path.join("/nowhere", "96", "walk-left-1.png"))
        for size in (96, 192, 384):
            for name in os.listdir(os.path.join(cat, str(size))):
                if not name.startswith(("mouth-", "eyes-")):
                    she, he = os.path.join(cat, str(size), name), os.path.join(cat, "he", str(size), name)
                    self.assertTrue(os.path.isfile(he), he)
                    with open(she, "rb") as a, open(he, "rb") as b:
                        self.assertNotEqual(a.read(), b.read(), f"{size}/{name}: no bow")


class CatSize(unittest.TestCase):
    def test_the_setting(self):
        n = load()
        with tempfile.TemporaryDirectory() as conf:
            self.assertEqual((n.cat_size(conf), n.cat_px(conf)), ("large", 128))
            for name, px in (("medium", 104), ("small", 80), ("huge", 128), ("", 128)):
                with open(os.path.join(conf, "cat-size"), "w") as f:
                    f.write(name + "\n")
                self.assertEqual(n.cat_px(conf), px, name)
        self.assertEqual(sorted(n.CAT_SIZES, key=n.CAT_SIZES.get), ["small", "medium", "large"])


class Talking(unittest.TestCase):
    def setUp(self):
        self.n = load()

    def samples(self, r, step=0.001):
        return [r.start + i * step for i in range(int((r.length + 0.5) / step))]

    def test_word_by_word(self):
        text = "Tab 3 “Fix the login bug” needs you. Go there?"
        r = self.n.Reveal(text, 100.0, cps=50)
        counts = [r.count(t) for t in self.samples(r)]
        self.assertEqual(counts, sorted(counts))                          # never backwards
        self.assertEqual(r.count(100.0), 0)                               # a breath first
        ends = {i for i in range(1, len(text) + 1) if i == len(text) or text[i] == " "}
        self.assertTrue(set(counts) - {0} <= ends, set(counts) - ends)   # always a whole word: no half-drawn one
        self.assertEqual(len(set(counts) - {0}), len(text.split()))       # one step a word, not a letter
        self.assertEqual(r.count(100.0 + r.length), len(text))
        self.assertTrue(r.done(100.0 + r.length))
        self.assertFalse(r.done(100.0 + r.length - 0.01))

    def test_pauses_only_where_a_sentence_or_a_clause_ends(self):
        R = self.n.Reveal
        plain = R("Hi  you  Ok", 0.0).length
        self.assertGreater(R("Hi, you. Ok", 0.0).length, plain + 0.25)   # a comma and a full stop: a breath
        self.assertLess(R("Hi, you. Ok", 0.0).length, plain + 0.5)       # (short ones: no dead stops)
        self.assertAlmostEqual(R("kitty.conf 1h05 e.g.x", 0.0).length,   # no space after: it runs on
                               R("kittyxconf 1h05 egxxx", 0.0).length)
        self.assertAlmostEqual(R("All done.", 0.0).length, R("All donex", 0.0).length)   # none at the end
        self.assertAlmostEqual(R("“Done.” Go", 0.0).length, R("“Done!” Go", 0.0).length)  # through a quote
        self.assertGreater(R("“Done.” Go", 0.0).length, R("“Donex” Go", 0.0).length)

    def test_short_lines_a_little_quicker(self):
        R = self.n.Reveal
        short, long = R("abcdefg " * 3, 0.0), R("abcdefg " * 19, 0.0)
        per_short, per_long = (short.length - R.LEAD) / 24, (long.length - R.LEAD) / 152
        self.assertLess(per_short, per_long * 0.85)
        self.assertGreater(per_short, per_long * 0.7)                    # a little: not a blur
        self.assertGreaterEqual(R("I a I a", 0.0, cps=500).length, 4 * R.MIN_WORD)   # no word flashes by

    def test_the_mouth_follows_the_syllables(self):
        lip = self.n.lip
        self.assertEqual([lip(c) for c in "ao xy ,."], ["open", "o", "w", "small", "small", "w", "w", "w"])
        r = self.n.Reveal("ab", 0.0, cps=10)
        self.assertEqual(r.mouth(0.0), "w")                                # not started: shut
        self.assertEqual(r.mouth(0.1), "open")                             # "a"
        self.assertEqual(r.mouth(5.0), "w")                                # said: shut
        r = self.n.Reveal("Hi, you. Ok", 0.0, cps=50)
        hi_said = r.spoken[0]
        self.assertEqual(r.mouth(hi_said + 0.01), "w")                     # shut in the breath after "Hi,"
        self.assertEqual(r.mouth(r.starts[1] + 0.01), "o")                 # "you"

    def test_the_mouth_never_flickers(self):
        """Every shape is held MOUTH_HOLD at least (each change is a placement kitty draws)."""
        for text in ("Tab 3 “Fix the login bug” needs you. Go there?", "a I a I a I", "Ctrl+Shift+G shows it",
                     "Good afternoon! Nothing needs you right now. Two tabs are working."):
            r = self.n.Reveal(text, 0.0, cps=50)
            shapes = [r.mouth(t) for t in self.samples(r)]
            runs, n = [], 1
            for a, b in zip(shapes, shapes[1:]):
                if a == b:
                    n += 1
                else:
                    runs.append(n)
                    n = 1
            self.assertTrue(all(x * 0.001 >= self.n.Reveal.MOUTH_HOLD - 0.002 for x in runs[1:]), (text, runs))
            self.assertGreater(len(runs), len(text.split()) // 2)           # but it does move


class BubbleColours(unittest.TestCase):
    """Every word on the bubble reads at 4.5:1, whatever the theme's pairs are."""
    def test_a_chip_whose_own_pair_and_the_themes_both_fall_short_gets_black_or_white(self):
        nine = load()
        grey = (128, 128, 128)
        t = {"background": (32, 32, 32), "foreground": (224, 224, 224), "color7": (160, 160, 160),
             "active_tab_background": grey, "active_tab_foreground": grey,
             "selection_background": grey, "selection_foreground": grey}
        c = nine.bubble_colours(t)
        for name in ("do", "next"):
            fill, ink = c[name]
            self.assertGreaterEqual(nine.contrast(ink, fill), 4.5, name)
        self.assertEqual(c["do"], (grey, (0, 0, 0)))          # neither 224 (3.0:1) nor 32 (4.1:1) on grey


class BubblePicture(unittest.TestCase):
    def setUp(self):
        self.n = load()
        self.colours = {"bg": (23, 20, 31), "fg": (235, 231, 242), "muted": (200, 195, 210), "close": (235, 231, 242),
                        "border": (120, 115, 130), "do": ((230, 126, 0), (23, 20, 31)),
                        "next": ((74, 63, 95), (242, 239, 247))}

    def render(self, text="Tab 7 “Migrate” needs you. Go there?", buttons=None, width=300):
        b = self.n.Bubble(fake_text)
        buttons = buttons if buttons is not None else [("Go there ↵", "do", "do"), ("Next tip ›", "next", "next")]
        return b.render(width, "Needs you", (207, 174, 124), "1/5", text, buttons, self.colours)

    def test_its_parts_and_where_a_click_lands(self):
        spec = self.render()
        self.assertEqual(len(spec["px"]), spec["w"] * spec["h"] * 4)
        tw, th, tpx = spec["text"]
        self.assertEqual(len(tpx), tw * th * 4)
        self.assertEqual(th, len(spec["lines"]) * spec["lh"])
        self.assertTrue(all(w <= tw for _, w in spec["lines"]))            # the words fit inside
        regions = {r[4]: r for r in spec["regions"]}
        self.assertEqual(set(regions), {"quit", "do", "next"})
        x0, y0, x1, y1, _ = regions["quit"]
        self.assertEqual(x1, spec["w"])                                    # × in the top right corner
        self.assertEqual(y0, 0)
        do, nxt = regions["do"], regions["next"]
        self.assertLess(do[2], nxt[0])                                     # side by side, a gap between
        self.assertGreaterEqual(nxt[0] - do[2], 8)
        self.assertLess(do[3], spec["h"])
        self.assertGreater(do[1], spec["ty"] + th - 1)                     # under the words
        # the corners are rounded (see-through), the middle is the bubble's colour
        self.assertEqual(spec["px"][3], 0)
        mid = (spec["h"] // 2 * spec["w"] + 3) * 4
        self.assertEqual(tuple(spec["px"][mid:mid + 3]), self.colours["bg"])
        self.assertEqual(spec["chars"], "Tab 7 “Migrate” needs you. Go there?")

    def test_buttons_fit_a_narrow_card(self):
        one = self.render(width=300)
        spec = self.render(width=150)                             # two 86 px chips don't fit side by side
        chips = [r for r in spec["regions"] if r[4] in ("do", "next")]
        self.assertEqual(len(chips), 2)
        for x0, y0, x1, y1, cmd in spec["regions"]:
            self.assertTrue(0 <= x0 < x1 <= spec["w"] and 0 <= y0 < y1 <= spec["h"], cmd)
        (a, b) = sorted(chips, key=lambda r: r[1])
        self.assertGreaterEqual(b[1], a[3])                       # Next on a row of its own
        self.assertGreater(spec["h"], self.render("x", width=150, buttons=[("Go ↵", "do", "do")])["h"])
        self.assertEqual(len([r for r in one["regions"] if r[4] in ("do", "next")]), 2)
        tiny = self.render(width=80, buttons=[("Go there, it is waiting ↵", "do", "do")])
        x0, y0, x1, y1, _ = [r for r in tiny["regions"] if r[4] == "do"][0]
        self.assertLessEqual(x1, 80 - 9)                          # shortened with … to fit inside

    def test_a_long_line_wraps_and_is_cut_at_the_last_line(self):
        spec = self.render("word " * 200, buttons=[], width=200)
        self.assertEqual(len(spec["lines"]), 5)
        self.assertTrue(spec["chars"].endswith("…"))
        self.assertEqual({r[4] for r in spec["regions"]}, {"quit"})       # no buttons: just ×

    def test_the_tail(self):
        b = self.n.Bubble(fake_text)
        for down in (True, False):
            w, h, px = b.tail(self.colours, down)
            self.assertEqual(len(px), w * h * 4)
            alpha = [px[(y * w + w // 2) * 4 + 3] for y in range(h)]
            self.assertTrue(all(a > 0 for a in alpha[3:-3]), alpha)       # solid down its middle

    def test_the_bubble_stays_inside_and_points_at_the_cat(self):
        place = self.n.place_bubble
        for cx in range(0, 231, 23):
            for cy in range(0, 681, 40):
                x, y, tx, ty, down = place(cx, cy, 80, 300, 120, 310, 760, 11)
                self.assertTrue(0 <= x and x + 300 <= 310, (cx, cy, x))
                self.assertTrue(0 <= y and y + 120 <= 760, (cx, cy, y))
                self.assertTrue(x <= tx <= x + 300 - 16, (cx, cy, tx))
                if down:
                    self.assertLessEqual(ty + 11, cy + 80 * 0.12 + 3)        # above the cat's head
        x, y, tx, ty, down = place(20, 680, 80, 300, 120, 310, 760, 11)
        self.assertTrue(down)                                              # on the floor: above it
        x, y, tx, ty, down = place(20, 0, 80, 300, 120, 310, 760, 11)
        self.assertFalse(down)                                             # at the top: below it
        self.assertGreater(y, 80 * 0.9)

    def test_the_bubble_keeps_a_margin(self):
        place = self.n.place_bubble
        for cx in range(0, 231, 23):
            for cy in range(0, 681, 40):
                x, y, tx, ty, down = place(cx, cy, 80, 290, 120, 310, 760, 11, margin=8)
                self.assertTrue(8 <= x and x + 290 <= 302, (cx, cy, x))
                self.assertTrue(8 <= y and y + 120 <= 752, (cx, cy, y))


class PointingAtATab(unittest.TestCase):
    """By a tab it points at, it sits flush against the sidebar's right edge (its frames' empty strip
    past it), the frame's top on a whole row (kitty draws a part-row offset that much shorter), its
    paw at the tab's middle as near as whole rows allow."""
    def setUp(self):
        self.n = load()

    def test_flush_on_a_whole_row_paw_at_the_middle(self):
        n = self.n
        for px, ch in ((80, 20), (100, 20), (120, 20), (200, 40), (95, 19)):
            for t in range(4, 20):                                       # (room above: not pushed down)
                y0, y1 = t * ch, (t + 2) * ch                          # a tab of two lines
                x, y = n.point_spot(y0, y1, px, ch, 310, 2000)
                self.assertAlmostEqual(x + px * n.RIGHT_EDGE, 310)      # what's drawn of it: flush
                self.assertEqual(y % ch, 0, (px, t, y))                  # a whole row
                paw = y + px * n.PAW_AT
                self.assertLessEqual(abs(paw - (y0 + y1) / 2), ch / 2 + 1e-9, (px, t))
        x, y = n.point_spot(100, 140, 100, 20, 310, 660)
        self.assertEqual(y + 100 * n.PAW_AT, 121.0)                     # (100 px: just between the lines)
        self.assertEqual(n.point_spot(700, 740, 100, 20, 310, 660)[1], 660)   # never under the floor
        self.assertEqual(n.point_spot(0, 40, 100, 20, 310, 660)[1], 0)        # nor over the top


class BubbleWords(unittest.TestCase):
    def test_a_word_wider_than_a_line_is_cut_to_fit(self):
        b = load().Bubble(fake_text)
        lines = b.wrap("see /a/very/long/path/that/never/breaks/anywhere ok", 70, 5)
        self.assertTrue(all(b.width_of(l) <= 70 for l in lines), lines)
        self.assertEqual(lines[0], "see")
        self.assertTrue(lines[1].endswith("…"))

    def test_a_very_long_word_takes_few_measures_and_isnt_cached_prefix_by_prefix(self):
        calls = []

        def text(s, rgb):
            calls.append(s)
            return b"", 7 * len(s), 18
        b = load().Bubble(text)
        self.assertEqual(b.fit("x" * 5000, 70), "x" * 9 + "…")          # (7 px a character: 10 fit)
        self.assertLess(len(calls), 40)
        self.assertLessEqual(len(b._w), 2)
        lines = b.wrap(" ".join(["word"] * 3000), 70, 3)               # (the last line: the same way)
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[2].endswith("…") and b.width_of(lines[2]) <= 70)
        self.assertLess(len(b._w), 20)


class BubbleByATab(unittest.TestCase):
    """Pointing at a tab, the bubble never covers it, touches the cat (never slid off it: its tail
    would reach across a tab), covers as few other tabs as it can, and prefers above."""
    def setUp(self):
        self.n = load()

    # the owner's layout (20 px rows, 23 of them): search row, tabs 1-4 two lines each with a blank
    # line between, New tab and the hint, then the floor
    ROWS = {"search": (0, 1), 1: (2, 4), 2: (5, 7), 3: (8, 10), 4: (11, 13), "new": (14, 16)}

    def bands(self, target):
        out = []
        for k, (a, b) in self.ROWS.items():
            kind = "target" if k == target else "low" if k == "new" else "tab"
            out.append((a * 20, b * 20, kind))
        return out

    def place(self, target, bh=113, rest=None, cat=None):
        n = self.n
        a, b = self.ROWS[target]
        x, y = n.point_spot(a * 20, b * 20, 100, 20, 310, 460 - 100)
        cx, cy = cat if cat else (x, y)
        return n.place_bubble(cx, cy, 100, 294, bh, 310, 460, 12, 8, self.bands(target),
                              rest or (y, 100), 60), (x, y)

    def test_a_clamp_at_the_edge_loses_only_if_it_reaches_the_cat(self):
        # (CodeRabbit's case) six tabs in a 560 px sidebar, pointing at tab 6: below, clamped from
        # 408 to 401 by the bottom margin, still clears the cat and covers no tab; above covers three
        n = self.n
        bands = [(0, 20, "tab")] + [(50 + k * 50, 90 + k * 50, "target" if k == 5 else "tab") for k in range(6)]
        y, above = n.bubble_spot(300, 100, 151, 560, 8, 8, bands, 0)
        self.assertEqual((y, above), (401, False))
        self.assertEqual(n.bubble_cover(y, y + 151, bands)[:2], (0, 0))
        # pushed onto the cat by the edge, it loses to a side that covers tabs but not the cat
        y, above = n.bubble_spot(300, 100, 200, 560, 8, 8, bands, 0)
        self.assertTrue(above, y)

    def test_tab_three_of_four_touches_the_cat(self):
        # (v1.4.5 slid it below tab 4, its tail reaching up across all of tab 4: now it touches the
        # cat and covers part of tab 4 instead)
        n = self.n
        (x, y, tx, ty, down), (cx, cy) = self.place(3)
        cover = n.bubble_cover(y, y + 113, self.bands(3))
        self.assertEqual(cover[0], 0, (y, cover))                        # not tab 3
        self.assertEqual(cover[1], 1, (y, cover))                        # one other tab, in part
        self.assertFalse(down)                                           # below
        self.assertEqual(y, n._bubble_sides(cy, 100, 113, 12)[1])       # touching its feet
        self.assertLessEqual(y + 113, 460 - 8)

    def test_never_over_the_tab_it_points_at(self):
        n = self.n
        for target in (1, 2, 3, 4):
            for bh in (60, 113, 160, 200):
                (x, y, tx, ty, down), cat = self.place(target, bh)
                self.assertEqual(n.bubble_cover(y, y + bh, self.bands(target))[0], 0, (target, bh, y))
                self.assertTrue(8 <= y and y + bh <= 452, (target, bh, y))

    def test_above_when_it_is_as_good(self):
        n = self.n
        bands = [(0, 20, "tab"), (300, 340, "target")]                   # a tall empty sidebar
        y, above = n.bubble_spot(260, 100, 120, 760, 12, 8, bands, 60)
        self.assertTrue(above)
        self.assertLess(y + 120, 260)

    def test_kept_as_far_off_while_it_climbs(self):
        n = self.n
        (x, y, tx, ty, down), (sx, sy) = self.place(3)
        off = y - (sy + 100)                                             # below its feet, this far
        for cy in range(int(sy), 300, 10):                               # on its way up (fits below)
            (x2, y2, _, _, d2), _ = self.place(3, cat=(sx, cy))
            if cy + 100 + off + 113 <= 452:
                self.assertFalse(d2)
                self.assertAlmostEqual(y2 - (cy + 100), off)
        (x3, y3, _, _, d3), _ = self.place(3, cat=(sx, 360))             # on the floor: no room below yet
        self.assertTrue(d3)                                              # (above, for now)

    def test_no_tab_no_change(self):
        n = self.n
        for cy in range(0, 681, 40):
            self.assertEqual(n.place_bubble(100, cy, 80, 300, 120, 310, 760, 11, 8),
                             n.place_bubble(100, cy, 80, 300, 120, 310, 760, 11, 8, (), None, 60))

    def test_a_longer_tail(self):
        b = self.n.Bubble(fake_text)
        colours = {"bg": (20, 20, 30), "border": (90, 90, 100)}
        w, h, px = b.tail(colours, False)
        w2, h2, px2 = b.tail(colours, False, 50)
        self.assertEqual((w2, h2), (w, 50))
        alpha = [px2[(y * w2 + w2 // 2) * 4 + 3] for y in range(h2)]
        self.assertTrue(all(a > 0 for a in alpha[3:-3]), alpha)         # solid all the way


class BubbleNextToNine(unittest.TestCase):
    """The owner's screenshot (v1.4.6): Nine points at tab 5 (done), tab 6 is the tab you're in (its ×
    at the right end of its first row), empty rows under it. The bubble opened under tab 6 with a
    long tail up across tab 6, over its ×. Now it touches the cat, its short tail never reaches
    across a tab, and it never covers the active tab's name row (its ×) when a side keeps off it."""
    CH, PX, BH, TH, W, H, M = 20, 100, 113, 11, 310, 760, 8

    def setUp(self):
        self.n = load()

    def bands(self, n_tabs, target, active=None, search=3, ch=20, gap=0):
        """A search row (`search` rows), n two-line tabs (name, folder) `gap` blank rows apart, New
        tab, then empty rows down to the floor: (top, bottom, kind, name row's end) as tab_bar.py
        makes them."""
        out, row = [(0, search * ch, "tab", ch)], search
        for t in range(1, n_tabs + 1):
            kind = "target" if t == target else "active" if t == active else "tab"
            out.append((row * ch, (row + 2) * ch, kind, (row + 1) * ch))
            row += 2 + gap
        out.append((row * ch, (row + 2) * ch, "low", (row + 1) * ch))
        return out

    def place(self, bands, target, px=None, bh=None, th=None, w=None, h=None, ch=None):
        n = self.n
        px, bh, th = px or self.PX, bh or self.BH, th or self.TH
        w, h, ch = w or self.W, h or self.H, ch or self.CH
        t0, t1 = next(b[:2] for b in bands if b[2] == "target")
        cx, cy = n.point_spot(t0, t1, px, ch, w, h - px)
        x, y, tx, ty, down = n.place_bubble(cx, cy, px, w - 2 * self.M, bh, w, h, th, self.M, bands, (cy, px), 3 * ch)
        return (x, y, tx, ty, down), (cx, cy)

    def tail_span(self, placed, cat, px, bh, th):
        """(top, bottom) of what the tail spans: from the bubble's edge to the cat's head or feet."""
        x, y, tx, ty, down = placed
        head, feet = cat[1] + px * 0.06, cat[1] + px * 0.98
        return (y + bh, head) if down else (feet, y)

    def crosses(self, span, bands):
        """The tail reaches across a whole row of a tab it doesn't point at."""
        t0, t1 = span
        for b0, b1, kind, _ in bands:
            if kind in ("target", "low"):
                continue
            for r in range(int(b0), int(b1), self.CH):
                if t0 <= r and r + self.CH <= t1:
                    return True
        return False

    def test_the_screenshot(self):
        n = self.n
        for gap in (1, 0):                  # (a blank row between tabs, as kitty lays out a few; none, as a full sidebar)
            bands = self.bands(6, 5, active=6, gap=gap)
            placed, cat = self.place(bands, 5)
            x, y, tx, ty, down = placed
            target, active, names, tabs, tab_px, low, active_px = n.bubble_cost(y, y + self.BH, bands)
            self.assertEqual(target, 0, gap)                             # not over tab 5
            self.assertEqual(active_px, 0, gap)                          # nor any of tab 6 (its ×, its row)
            span = self.tail_span(placed, cat, self.PX, self.BH, self.TH)
            self.assertLessEqual(span[1] - span[0], self.TH, gap)        # touching the cat: its short tail
            self.assertFalse(self.crosses(span, bands), (gap, span))
            t6 = next(b for b in bands if b[2] == "active")
            self.assertTrue(span[1] <= t6[0] or span[0] >= t6[1], (gap, span, t6))   # the tail off tab 6
            # (the choice, pinned: above, over other tabs' names, rather than below over tab 6)
            self.assertTrue(down, gap)
            self.assertTrue(self.M <= y and y + self.BH <= self.H - self.M)

    def test_the_old_rule_would_have_crossed_tab_six(self):
        # (what this replaced: slid below tab 6, the tail across it; kept so the test above means something)
        n = self.n
        bands = self.bands(6, 5, active=6)
        old = [(b0, b1, "tab" if k == "active" else k) for b0, b1, k, _ in bands]
        t0, t1 = 11 * 20, 13 * 20                                        # tab 5's rows here
        self.assertEqual(next(b[:2] for b in bands if b[2] == "target"), (t0, t1))
        cx, cy = n.point_spot(t0, t1, self.PX, 20, self.W, self.H - self.PX)
        below = n._bubble_sides(cy, self.PX, self.BH, self.TH)[1]
        slid = 15 * 20 + 1                                               # just past tab 6, as v1.4.5 did
        self.assertEqual(n.bubble_cover(slid, slid + self.BH, old)[1], 0)
        self.assertTrue(self.crosses((below - self.TH, slid), bands))

    def test_the_tail_never_reaches_across_a_tab(self):
        """Every tab pointed at, every tab active, in sidebars with and without blank rows between
        tabs, at the sizes the tests use (20 px rows; 30 px rows as at font 20; a narrow sidebar):
        never over the target, touching the cat (unless the sidebar's edge pushes it nearer), the
        tail across no tab, inside the sidebar; off the active tab's name row whenever a side is."""
        n = self.n
        sizes = ((20, 100, 113, 11, 310, 760), (30, 150, 170, 16, 465, 750), (20, 80, 150, 11, 200, 760),
                 (20, 100, 200, 11, 310, 500))
        for ch, px, bh, th, w, h in sizes:
            for gap in (0, 1):
                for n_tabs in range(1, 13):
                    for target in range(1, n_tabs + 1):
                        for active in [None] + [t for t in range(1, n_tabs + 1) if t != target]:
                            bands = self.bands(n_tabs, target, active, ch=ch, gap=gap)
                            if next(b[1] for b in bands if b[2] == "target") > h - px or bands[-1][1] > h:
                                continue
                            placed, cat = self.place(bands, target, px, bh, th, w, h, ch)
                            x, y, tx, ty, down = placed
                            why = (ch, gap, n_tabs, target, active, y, down)
                            self.assertTrue(self.M <= y and y + bh <= h - self.M, why)
                            self.assertTrue(self.M <= x and x + w - 2 * self.M <= w - self.M, why)
                            cost = n.bubble_cost(y, y + bh, bands)
                            self.assertEqual(cost[0], 0, why)
                            span = self.tail_span(placed, cat, px, bh, th)
                            self.assertLessEqual(span[1] - span[0], th + 1e-9, why)
                            old_ch, self.CH = self.CH, ch
                            self.assertFalse(self.crosses(span, bands), why)
                            self.CH = old_ch
                            sides = n._bubble_sides(cat[1], px, bh, th)
                            clear = [s for s in sides if self.M <= s <= h - self.M - bh
                                     and n.bubble_cost(s, s + bh, bands)[:2] == (0, 0)]
                            if clear:
                                self.assertEqual(cost[1], 0, why)
                            clear = [s for s in clear if n.bubble_cost(s, s + bh, bands)[6] <= 1]
                            if clear:                            # off the active tab's row too, when a side is
                                self.assertLessEqual(cost[6], 1, why)

    def test_steady_while_it_climbs(self):
        """tab_bar.py asks where the bubble goes for where the cat will sit: the same answer at
        every step of the climb (nothing to bob), whatever the hop's height."""
        n = self.n
        bands = self.bands(6, 5, active=6)
        placed, (cx, cy) = self.place(bands, 5)
        seen = set()
        total = n.hops(self.H - self.PX, cy, self.PX) * n.HOP_SECONDS
        for k in range(0, int(total * 120) + 1):
            y, frame, done = n.hop_at(self.H - self.PX, cy, self.PX, k / 120)
            seen.add(n.place_bubble(cx, cy, self.PX, self.W - 16, self.BH, self.W, self.H, self.TH, self.M,
                                    bands, (cy, self.PX), 60))
        self.assertEqual(seen, {placed})


class Memory(unittest.TestCase):
    """It says each thing once: a tab's news not again for 30 minutes (a new event is a new key), a
    tip or joke not again the same day, none of its last 20 lines again."""
    def setUp(self):
        self.n = load()
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "cat-said")

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_damaged_file_starts_afresh(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write('{"said": {"k": null}, "recent": null}')
        m = self.n.Memory(self.path)                   # (no TypeError)
        self.assertTrue(m.fresh({"kind": "tip", "key": "k", "text": "x"}))

    def test_one_damaged_time_keeps_the_rest(self):
        import json
        good = self.n.fingerprint("said lately")
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"said": {"bad": None, "worse": "x", "good": 1000.0}, "recent": [good]}, f)
        m = self.n.Memory(self.path)
        self.assertEqual(m.said, {"good": 1000.0})
        self.assertEqual(m.recent, [good])
        self.assertFalse(m.fresh({"kind": "joke", "key": "other", "text": "said lately"}))

    def test_no_repeats_across_many_polls(self):
        m = self.n.Memory(self.path)
        item = {"kind": "waiting", "key": "waiting:7@123.0", "text": "Tab 7 is waiting for you."}
        said = 0
        for i in range(200):                       # a poll every second for 200 s: said once
            if m.fresh(item, now=1000.0 + i):
                m.note(item, now=1000.0 + i)
                said += 1
        self.assertEqual(said, 1)
        again = dict(item, key="waiting:7@999.0", text="Psst: tab 7 is waiting on you.")
        self.assertTrue(m.fresh(again, now=1300.0))                       # it started waiting again: news
        self.assertTrue(m.fresh(dict(item, text="other words"), now=1000.0 + 30 * 60))   # 30 min on

    def test_a_daily_line_once_a_day(self):
        import time
        m = self.n.Memory(self.path)
        tip = {"kind": "tip", "key": "tip:abc", "text": "Ctrl+Alt+Z zooms."}
        noon = time.mktime((2026, 11, 27, 12, 0, 0, 0, 0, -1))
        m.note(tip, now=noon)
        self.assertFalse(m.fresh(dict(tip, text="x"), now=noon + 6 * 3600))   # the same day: no
        self.assertTrue(m.fresh(dict(tip, text="x"), now=noon + 24 * 3600))   # tomorrow: yes
        self.assertFalse(m.fresh(dict(tip, key="tip:other"), now=noon + 24 * 3600))   # (its words: recent)

    def test_none_of_the_last_twenty(self):
        m = self.n.Memory(self.path)
        for i in range(25):
            m.note({"kind": "joke", "key": f"joke:{i}", "text": f"joke {i}"}, now=float(i))
        self.assertEqual(len(m.recent), 20)
        self.assertFalse(m.fresh({"kind": "joke", "key": "new", "text": "joke 24"}, now=99.0))
        self.assertTrue(m.fresh({"kind": "joke", "key": "new", "text": "joke 2"}, now=99.0))   # long ago

    def test_the_file_keeps_no_words(self):
        # with kitty-commands full a tab's name is its command line: never written to cat-said
        m = self.n.Memory(self.path)
        m.note({"kind": "waiting", "key": "waiting:7@1.0", "text": "Tab 7 “deploy --token=s3cret” is waiting."})
        m.note({"kind": "tip", "key": "tip:x", "text": "a secret tip"})
        with open(self.path, encoding="utf-8") as f:
            raw = f.read()
        self.assertNotIn("s3cret", raw)
        self.assertNotIn("secret tip", raw)
        self.assertFalse(self.n.Memory(self.path).fresh({"kind": "joke", "key": "j", "text": "a secret tip"}))
        with open(self.path, "w", encoding="utf-8") as f:     # a file from before kept the words
            f.write('{"said": {}, "recent": ["Tab 3 \u201cssh admin@host\u201d is waiting."]}')
        old = self.n.Memory(self.path)
        self.assertFalse(old.fresh({"kind": "joke", "key": "j", "text": "Tab 3 “ssh admin@host” is waiting."}))
        old.note({"kind": "tip", "key": "tip:y", "text": "y"})
        with open(self.path, encoding="utf-8") as f:
            self.assertNotIn("admin", f.read())                   # gone with the next write

    def test_it_remembers_over_a_restart(self):
        m = self.n.Memory(self.path)
        m.note({"kind": "tip", "key": "tip:x", "text": "a tip"})
        m2 = self.n.Memory(self.path)
        self.assertFalse(m2.fresh({"kind": "tip", "key": "tip:x", "text": "other"}))
        self.n.Memory(os.path.join(self.tmp.name, "missing", "file"))      # nothing there: no error

    def test_next_walks_forward_and_never_loops(self):
        items = [{"key": k} for k in ("waiting:7", "done:6", "quest:x", "tip:a", "joke:b")]
        shown, sel, seen = {"waiting:7"}, 0, ["waiting:7"]
        for _ in range(20):                           # many presses of Next
            nxt = self.n.next_line(items, sel, shown)
            if nxt < 0:
                break
            sel = nxt
            shown.add(items[sel]["key"])
            seen.append(items[sel]["key"])
        self.assertEqual(seen, [i["key"] for i in items])               # each once, in order
        self.assertEqual(self.n.next_line(items, sel, shown), -1)       # then "That's all"
        self.assertIn("That's all", self.n.ALL_SAID["text"])


if __name__ == "__main__":
    unittest.main()
