"""nine.py — Nine, NineLives' cat: the parts that don't need kitty. Part of NineLives.

The sidebar's cat (tab_bar.py) uses them inside kitty; anything else that shows Nine (a panel of
its own, tests) can import them as they are:

    moves and poses   MOVES, FIDGETS, pick_frame(), lip()   what it does, which picture shows
    walking           route(), step()                        where it goes, a step at a time
    climbing          hop_at()                               up (or down) the sidebar in even hops
    by a tab          point_spot(), RIGHT_EDGE, PAW_AT       where it sits to point at one
    the eyes          look_way(), gaze_*()                   now and then they follow the mouse a while
    talking           Reveal                                 the words coming out, the mouth in step
    the bubble        Bubble (render())                      a speech bubble as an RGBA picture; the
                                                             text is drawn by a function you hand it
                      place_bubble(), bubble_spot()          where it goes (by a tab: off that tab and
                                                             the active tab's ×, touching the cat)
    memory            Memory                                 what it said lately, so it doesn't repeat
    how big           CAT_SIZES, cat_size(), cat_px()        the cat-size switch (small, medium, large)
    she or he         cat_gender(), frame_path()             the cat-gender switch: her bow, or a plain collar

The pictures themselves are config/cat/ (scripts/make-cat.py); the lines it says come from
cat-helper.py's suggestions().
"""
import hashlib
import json
import math
import os
import time

# ---- moves: (frame, ticks of 1/8 s) in a row, then back to resting ------------------------------------
MOVES = {
    "blink": (("blink", 1),), "wink": (("wink", 5),), "ear": (("ear", 2), ("idle", 2), ("ear", 2)),
    "tail": (("tail-left", 2), ("tail-right", 2), ("tail-left", 2), ("tail-right", 2)),
    "look-left": (("look-left", 8),), "look-right": (("look-right", 8),), "nod": (("nod", 2),),
    "hop": (("hop-low", 1), ("hop", 2), ("hop-low", 1), ("wave", 3), ("happy", 1), ("wave", 3)),
    "surprise": (("surprised", 10),), "cheer": (("hop-low", 1), ("hop", 3), ("hop-low", 1), ("happy", 4)),
    "flinch": (("ear", 1), ("surprised", 4)), "land": (("hop-low", 1), ("happy", 3)),
}
FIDGETS = ("wink", "ear", "tail", "look-left", "look-right", "walk")
BLINK, FIDGET = 0.22, 0.03          # chances at each roll of the dice (once a second)
WALK_STEPS = 4


def pick_frame(walking_to=None, pos=(0.0, 0.0), phase=0.0, facing=1, queue=(), spot="floor",
               pointing=False, asleep=False, carried=False) -> str:
    """The picture to show now. walking_to: the next waypoint while it walks (up or down: it
    bounds, hop frames; along: the walk cycle facing its way); carried: dangling, surprised; a move
    playing (queue: [[frame, ticks]]); sitting by a tab: pointing at it while it talks about it,
    else looking at it; asleep; else sitting."""
    if walking_to is not None:
        dx, dy = walking_to[0] - pos[0], walking_to[1] - pos[1]
        if abs(dy) > abs(dx):
            return "hop" if int(phase) % 2 else "hop-low"
        return f"walk-{'right' if facing > 0 else 'left'}-{int(phase) % WALK_STEPS + 1}"
    if carried:
        return "surprised"
    if queue:
        return queue[0][0]
    if spot == "visit":
        return "point-left" if pointing else "look-left"
    return "sleepy" if asleep else "idle"


def lip(ch: str) -> str:
    """The mouth for a letter it is saying: open on a, e; round on o, u; a little open on the other
    letters; shut between words and at punctuation."""
    c = ch.lower()
    if c in "ae":
        return "open"
    if c in "ou":
        return "o"
    if c.isalnum():
        return "small"
    return "w"


# ---- how big: the cat-size file in kitty's config folder (the settings list's "Cat size", kitty-cat size) --
CAT_SIZES = {"small": 80, "medium": 104, "large": 128}   # px tall; large (the default) is the floating cat's
DEFAULT_SIZE = "large"


def cat_size(conf: str) -> str:
    """small, medium or large (the file missing or saying anything else: large)."""
    try:
        with open(os.path.join(conf, "cat-size"), encoding="utf-8") as f:
            v = f.read(32).strip()
    except OSError:
        return DEFAULT_SIZE
    return v if v in CAT_SIZES else DEFAULT_SIZE


def cat_px(conf: str) -> int:
    """How tall the cat is, in px (the sidebar's cat: the nearest whole number of rows)."""
    return CAT_SIZES[cat_size(conf)]


# ---- she or he: the cat-gender file (the settings list's "Cat is", kitty-cat gender) ----------------------
# Only the drawing changes: she wears a little bow on her collar (config/cat/<size>/, the default), he a
# plain collar (config/cat/he/<size>/, the frames with a collar; the mouths and eyes are the same).
CAT_GENDERS = ("she", "he")
GENDER_WORDS = {"she": "she", "female": "she", "he": "he", "male": "he"}   # what the file may say


def cat_gender(conf: str) -> str:
    """she or he (the file missing or saying anything else: she)."""
    try:
        with open(os.path.join(conf, "cat-gender"), encoding="utf-8") as f:
            v = f.read(32).strip().lower()
    except OSError:
        return CAT_GENDERS[0]
    return GENDER_WORDS.get(v, CAT_GENDERS[0])


def frame_path(cat_dir: str, size: int, name: str, gender: str = "she") -> str:
    """The picture of a frame (make-cat.py's frame_dir): his own where he has one, else the default."""
    if gender != CAT_GENDERS[0] and not name.startswith(("mouth-", "eyes-")):
        p = os.path.join(cat_dir, gender, str(size), name + ".png")
        if os.path.isfile(p):
            return p
    return os.path.join(cat_dir, str(size), name + ".png")


# ---- walking ---------------------------------------------------------------------------------------------
def route(pos, target, floor_y) -> list:
    """The way there, like a cat: down to the floor first (from up the sidebar), along the floor,
    then straight up. Waypoints, the target last."""
    (x, y), (tx, ty) = pos, target
    pts = []
    if abs(y - floor_y) > 1 and abs(tx - x) > 1:
        pts.append((x, floor_y))
        y = floor_y
    if abs(ty - y) > 1 and abs(tx - x) > 1:
        pts.append((tx, y))
    pts.append((tx, ty))
    return pts


# ---- pointing at a tab ---------------------------------------------------------------------------------
RIGHT_EDGE = 163 / 192   # the sitting and hopping frames are empty right of this (of their width): by a
                         # tab it sits with that empty strip past the sidebar's edge (kitty clips it off)
PAW_AT = 0.61            # how far down its frame the pointing paw is (point-left), of its height


def point_spot(tab_y0: float, tab_y1: float, px: float, row_h: float, width: float, floor: float) -> tuple:
    """(x, y) where a cat px tall sits to point at a tab drawn from tab_y0 to tab_y1 (px): flush
    against the sidebar's right edge (its empty strip past it), so it covers as little of the tab's
    words as it can, the frame's top on a whole row (kitty draws a picture with a part-row offset
    shorter by that much) and its paw as near the tab's middle as that allows (on a two-line tab, at
    the medium size, just between its name and its folder); never above the top or below `floor`
    (by a tab in the top rows its paw can end up a little below the tab's middle)."""
    x = max(0.0, width - px * RIGHT_EDGE)
    mid = (tab_y0 + tab_y1) / 2
    rows = round((mid - px * PAW_AT) / max(1.0, row_h))
    y = min(max(0.0, rows * row_h), max(0.0, floor))
    return x, float(y)


def step(pos, target, dt, speed) -> tuple:
    """(x, y, arrived): pos moved toward target by speed × dt at most."""
    dx, dy = target[0] - pos[0], target[1] - pos[1]
    dist = (dx * dx + dy * dy) ** 0.5
    if dist <= max(speed * dt, 0.5):
        return target[0], target[1], True
    k = speed * dt / dist
    return pos[0] + dx * k, pos[1] + dy * k, False


# ---- the eyes: now and then they follow the mouse ----------------------------------------------------
# kitty tells Python nothing about the pointer over the sidebar (only while something is dragged), but
# each terminal window keeps the cell the pointer was last in: the window whose cell changed since the
# last look holds the pointer. The eyes look that way (eyes-<way>, a patch over the sitting poses in
# EYES_ON), and back ahead once the pointer has rested EYES_STILL seconds, or when it's near. Not
# always: like a cat it notices the pointer now and then (gaze_mind), follows it a short spell, and
# loses interest.
EYES = ("left", "right", "up", "down", "up-left", "up-right", "down-left", "down-right")   # (make-cat.py's EYE_LOOK)
EYES_ON = ("idle", "ear", "tail-left", "tail-right", "wave")   # eyes open, looking ahead, head in place
EYE_AT = (57 / 114, 40 / 114)  # where its eyes are, as a part of its frame's width and height
EYES_STILL = 8.0               # seconds the pointer may rest before the eyes drift back
EYES_NEAR = 0.6                # this close (of its height) to its eyes: looking at you
EYES_REST = 2.0                # the pointer still this long, then moving: Nine may notice it
EYES_CATCH = 0.5               # the chance it does
EYES_SPELL = (2.0, 5.0)        # seconds it follows the pointer, then loses interest
EYES_COOL = (20.0, 60.0)       # seconds after a spell before its interest can be caught again
EYES_GLANCE = (90.0, 300.0)    # now and then (seconds apart) a glance at a pointer at rest
EYES_GLANCE_SPELL = (1.0, 2.5) # seconds a glance lasts
_WAYS = ("right", "up-right", "up", "up-left", "left", "down-left", "down", "down-right")   # anticlockwise


def look_way(eye, pointer, near: float = 0.0) -> str:
    """Which way the eyes at eye (x, y) look at pointer (x, y), screen pixels (y down): one of EYES,
    in eight 45° slices; "" (ahead, at you) when the pointer is unknown or within near of them."""
    if pointer is None or eye is None:
        return ""
    import math
    dx, dy = pointer[0] - eye[0], pointer[1] - eye[1]
    if dx * dx + dy * dy <= near * near:
        return ""
    a = math.degrees(math.atan2(-dy, dx)) % 360.0
    return _WAYS[int((a + 22.5) // 45.0) % 8]


def gaze_cells(gaze: dict, cells: dict, now: float) -> None:
    """A look at where the pointer was last seen in each terminal window shown: cells maps a
    window id to (its cell, that cell's middle in screen pixels). A window whose cell changed since
    the last look holds the pointer now; one seen for the first time (just shown: its cell is old
    news) only notes it. gaze is a plain dict, kept by the caller."""
    old = gaze.get("cells") or {}
    for wid, (cell, at) in cells.items():
        if wid in old and old[wid] != cell:
            gaze["at"], gaze["moved"] = at, now
    gaze["cells"] = {wid: cell for wid, (cell, _at) in cells.items()}


def gaze_point(gaze: dict, at, now: float) -> None:
    """The pointer seen right there (screen pixels): a drag over the sidebar."""
    gaze["at"], gaze["moved"] = at, now


def gaze_target(gaze: dict, now: float):
    """Where to look: where the pointer was seen, while it moved in the last EYES_STILL seconds;
    else None (ahead)."""
    if gaze.get("at") is None or now - gaze.get("moved", -1e9) >= EYES_STILL:
        return None
    return gaze["at"]


def gaze_mind(gaze: dict, now: float, rng, able: bool = True):
    """Whether Nine minds the pointer: the point to look at (screen pixels), or None (ahead). It
    follows the pointer only in a spell of interest: when the pointer starts moving after resting
    EYES_REST seconds, it notices with a chance of EYES_CATCH (one roll per start, never per look),
    follows EYES_SPELL seconds, then loses interest for EYES_COOL seconds. Now and then (EYES_GLANCE
    apart) it glances at a pointer at rest. able False (asleep, walking, talking, eyes off): no
    rolls, any spell ends, and a start seen meanwhile is spent. rng: the cat's dice (random(),
    uniform()); gaze: the dict gaze_cells and gaze_point fill. Rolls the dice only on those events."""
    moved, seen = gaze.get("moved"), gaze.get("seen")
    start = moved is not None and moved != seen and (seen is None or moved - seen >= EYES_REST)
    gaze["seen"] = moved
    until = gaze.get("until")
    if until is not None and (not able or now >= until):              # the spell is over
        gaze["until"], gaze["glance"] = None, False
        gaze["calm"] = now + rng.uniform(*EYES_COOL)
        until = None
    calm = not able or now < gaze.get("calm", -1e9)
    if until is None and not calm and start and rng.random() < EYES_CATCH:
        until = gaze["until"] = now + rng.uniform(*EYES_SPELL)
    if able and until is None and gaze.get("at") is not None:
        if gaze.get("glance_at") is None:
            gaze["glance_at"] = now + rng.uniform(*EYES_GLANCE)
        elif now >= gaze["glance_at"]:
            gaze["glance_at"] = now + rng.uniform(*EYES_GLANCE)
            if not calm and moved is not None and now - moved >= EYES_REST:
                until = gaze["until"] = now + rng.uniform(*EYES_GLANCE_SPELL)
                gaze["glance"] = True
    if until is None or gaze.get("at") is None:
        return None
    return gaze["at"] if gaze.get("glance") else gaze_target(gaze, now)


def gaze_curious(gaze: dict, now: float, seconds: float) -> None:
    """A spell of interest right now, seconds long (check.sh: the eyes, without waiting on dice)."""
    gaze["until"], gaze["glance"], gaze["calm"] = now + seconds, False, -1e9


# ---- climbing: up to a tab (and back down) in even little hops, not a slide ------------------------------
HOP_SECONDS = 0.28          # one hop
HOP_RISE = 0.6              # at most this much of its height up (or down) a hop
# how far up its frame the hop pictures draw it (scripts/make-cat.py: HOP_UP × the pose's hop / UNITS):
# while it climbs it is put that much lower, so the arc is the only thing that moves it up and down
LIFT = {"hop": 9 * 1.0 / 114, "hop-low": 9 * 0.45 / 114}


def hops(y0: float, y1: float, px: float) -> int:
    """How many hops from y0 to y1 for a cat px tall (all the same height)."""
    return max(1, -int(-abs(y1 - y0) // max(1.0, HOP_RISE * px)))


def hop_at(y0: float, y1: float, px: float, el: float) -> tuple:
    """(y, frame, done) el seconds into the climb from y0 to y1, in even hops as a thrown ball goes:
    up, each hop springs off quick and slows to the top just as it lands on the next step; down, it
    drops off slowly and lands quick. No pause between hops, never back the other way (no wobble);
    the frame "hop-low" taking off and landing, "hop" in the air. y is where the frame goes (LIFT
    taken off already). The time since the climb began sets it, not the timer's ticks, so an uneven
    timer can't make it wobble."""
    n = hops(y0, y1, px)
    if el >= n * HOP_SECONDS:
        return float(y1), "hop-low", True
    i = min(n - 1, int(max(0.0, el) // HOP_SECONDS))
    t = (max(0.0, el) - i * HOP_SECONDS) / HOP_SECONDS
    a, b = y0 + (y1 - y0) * i / n, y0 + (y1 - y0) * (i + 1) / n
    e = 1 - (1 - t) * (1 - t) if y1 < y0 else t * t
    frame = "hop" if 0.2 <= t < 0.8 else "hop-low"
    y = a + (b - a) * e + LIFT[frame] * px
    return y, frame, False


# ---- talking: the words come out the way it says them ----------------------------------------------------
def _syllables(word: str) -> list:
    """The mouth shapes for a word, one a syllable (a run of vowels; y too, but not at the start:
    you, yes): lip() of its first vowel. A word with no vowels (3m, Ctrl+C) is one little-open syllable."""
    out, prev = [], False
    for i, c in enumerate(word.lower()):
        vowel = c in "aeiou" or (c == "y" and i > 0)
        if vowel and not prev:
            out.append(lip(c) if c != "y" else "small")
        prev = vowel
    return out or ["small"]


class Reveal:
    """How much of a line is said at time t, and the mouth while it's said.

    Word by word, not letter by letter: each word appears whole as the cat starts to say it (its
    picture cropped at a word's end, so nothing half-drawn shows and the bubble changes a few times
    a second, not on every tick). A word takes as long as its letters at `cps` characters a second,
    a short line a little quicker (up to BOOST times at SHORT characters or fewer), never less than
    MIN_WORD. A short breath after a sentence or a comma, only where a space follows (kitty.conf,
    1h05 and e.g. run on), none after the last word. The mouth has a clock of its own: a shape for
    each syllable of the word being said (lip()), held MOUTH_HOLD at least, shut in the breaths and
    once it's said."""
    PAUSE = {".": 0.2, "!": 0.2, "?": 0.2, "…": 0.2, ",": 0.1, ":": 0.1, ";": 0.1, "—": 0.1}
    CLOSERS = "”’\"')]»"     # a pause looks through these: “Done.” and (see below). pause too
    LEAD = 0.05              # a breath before the first word
    MOUTH_HOLD = 0.07        # no mouth shape shorter than this (two frames of the talk timer; a
                             # change of shape is a placement)
    MIN_WORD = MOUTH_HOLD    # no word quicker than this ("a" and "I" don't flash by)
    SHORT, LONG, BOOST = 30, 110, 1.3   # SHORT characters or fewer: BOOST × cps; LONG or more: cps

    def __init__(self, text: str, start: float, cps: float = 50.0):
        self.text, self.start = text, start
        n = len(text)
        k = min(1.0, max(0.0, (self.LONG - n) / (self.LONG - self.SHORT)))
        self.cps = max(1.0, cps) * (1.0 + (self.BOOST - 1.0) * k)
        self.starts, self.ends, self.spoken, self.shapes = [], [], [], []
        t = self.LEAD
        i = 0
        while i < n:
            while i < n and text[i].isspace():
                i += 1
            if i >= n:
                break
            j = i
            while j < n and not text[j].isspace():
                j += 1
            word = text[i:j]
            dur = max(self.MIN_WORD, (len(word) + 1) / self.cps)
            self.starts.append(t)
            self.ends.append(j)
            self.spoken.append(t + dur)
            shapes = _syllables(word)
            fit = max(1, min(len(shapes), int(dur / self.MOUTH_HOLD)))
            self.shapes.append([shapes[s * len(shapes) // fit] for s in range(fit)])
            t += dur
            if j < n:                                 # (a space follows: not the last word)
                end = word.rstrip(self.CLOSERS) or word
                t += self.PAUSE.get(end[-1], 0.0)
            i = j
        self.length = self.spoken[-1] if self.spoken else 0.0

    def _word(self, el: float) -> int:
        """How many words have started by el seconds in."""
        lo, hi = 0, len(self.starts)
        while lo < hi:                                # (bisect: how many starts are <= el)
            mid = (lo + hi) // 2
            if self.starts[mid] <= el:
                lo = mid + 1
            else:
                hi = mid
        return lo

    def count(self, now: float) -> int:
        """Characters said by now: always the end of a word (0 before the first)."""
        k = self._word(now - self.start)
        return self.ends[k - 1] if k else 0

    def done(self, now: float) -> bool:
        return now - self.start >= self.length - 1e-9

    def mouth(self, now: float) -> str:
        el = now - self.start
        k = self._word(el)
        if k == 0 or el >= self.length - 1e-9 or el >= self.spoken[k - 1]:
            return "w"                                # not started, said, or a breath
        t0, t1, shapes = self.starts[k - 1], self.spoken[k - 1], self.shapes[k - 1]
        return shapes[min(len(shapes) - 1, int((el - t0) / (t1 - t0) * len(shapes)))]


# ---- the bubble's colours: the theme's own, each text at least 4.5:1 on what it's on ---------------------
TEXT_MIN = 4.5               # AGENTS.md: text 4.5:1
TITLE_CONTRAST = 5.5         # a title in its line's colour, deepened toward the text colour to this
MUTED_CONTRAST = 5.5         # the count, the ×: quieter than the words, still easy to read
BORDER_CONTRAST = 3.0        # the card's edge (a line, not text: 3:1)
CHIP_EDGE = 2.0              # a chip's fill against the card, so the button's edge shows


def lum(rgb) -> float:
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(rgb[0]) + 0.7152 * ch(rgb[1]) + 0.0722 * ch(rgb[2])


def contrast(a, b) -> float:
    la, lb = lum(a), lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def _mix(a, b, t: float) -> tuple:
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def _toward(c, goal, bg, target: float, closer: bool) -> tuple:
    """c moved toward goal, just as far as it takes: closer True, until it stands `target` apart
    from bg (c itself if it already does; goal if nothing short of it does); closer False, as far
    as it can while it still stands `target` apart (c itself if it doesn't)."""
    if closer and contrast(c, bg) >= target:
        return tuple(c)
    if not closer and contrast(c, bg) <= target:
        return tuple(c)
    lo, hi = 0.0, 1.0
    for _ in range(20):
        mid = (lo + hi) / 2
        ok = contrast(_mix(c, goal, mid), bg) >= target
        if ok == closer:
            hi = mid
        else:
            lo = mid
    return _mix(c, goal, hi if closer else lo)


def bubble_colours(t: dict) -> dict:
    """The speech bubble's colours from the theme's (t: background, foreground, color7, and the
    active tab's and the selection's pairs, as (r, g, b)): the card is the terminal's background with
    its text, a quiet border; the count and × a quieter grey (color7 turned down to MUTED_CONTRAST);
    the action chip in the accent pair, Next in the selection pair with its fill pushed toward the
    text colour until its edge shows on the card (CHIP_EDGE). Every text colour at least 4.5:1 on
    what it's on: a pair that falls short takes the theme's text or background colour instead, or
    black or white when neither of those reads on that fill either."""
    bg, fg = tuple(t["background"]), tuple(t["foreground"])
    if contrast(fg, bg) < TEXT_MIN:
        fg = max(((0, 0, 0), (255, 255, 255)), key=lambda c: contrast(c, bg))
    grey = tuple(t.get("color7") or fg)
    muted = _toward(grey if contrast(grey, bg) >= MUTED_CONTRAST else fg, bg, bg, MUTED_CONTRAST, False)

    def ink(fill, want):
        if want and contrast(want, fill) >= TEXT_MIN:
            return tuple(want)
        best = max((fg, bg), key=lambda c: contrast(c, fill))
        if contrast(best, fill) < TEXT_MIN:           # (black or white always reaches 4.5:1 on a fill)
            best = max(((0, 0, 0), (255, 255, 255)), key=lambda c: contrast(c, fill))
        return best
    do_fill = tuple(t["active_tab_background"])
    do = (do_fill, ink(do_fill, t.get("active_tab_foreground")))
    sel = tuple(t["selection_background"])
    sel_ink = t.get("selection_foreground") or fg
    nxt = (sel, ink(sel, sel_ink))
    for i in range(1, 41):                            # pushed toward the text colour until it shows
        if contrast(nxt[0], bg) >= CHIP_EDGE:
            break
        fill = _mix(sel, fg, i / 40)
        best = max((tuple(sel_ink), fg, bg), key=lambda c: contrast(c, fill))
        if contrast(best, fill) < TEXT_MIN:
            break
        nxt = (fill, tuple(sel_ink) if contrast(sel_ink, fill) >= TEXT_MIN else best)
    return {"bg": bg, "fg": fg, "muted": muted, "close": muted,
            "border": _toward(fg, bg, bg, BORDER_CONTRAST, False), "do": do, "next": nxt}


def title_colour(rgb, colours: dict) -> tuple:
    """A title in its line's colour (a palette colour) on the bubble: deepened toward the bubble's
    text colour until it reads at TITLE_CONTRAST, so it keeps its hue (the text colour itself only
    if nothing short of it gets there)."""
    return _toward(tuple(rgb), colours["fg"], colours["bg"], TITLE_CONTRAST, True)


# ---- the bubble, as a picture ------------------------------------------------------------------------------
def _cov(px, py, x0, y0, x1, y1, r) -> float:
    """How much of pixel (px, py) a rounded rectangle covers (4×4 samples near the corners)."""
    if x0 + r <= px and px + 1 <= x1 - r and y0 <= py and py + 1 <= y1:
        return 1.0
    if y0 + r <= py and py + 1 <= y1 - r and x0 <= px and px + 1 <= x1:
        return 1.0
    if px + 1 <= x0 or px >= x1 or py + 1 <= y0 or py >= y1:
        return 0.0
    hit = 0
    for sy in range(4):
        for sx in range(4):
            x, y = px + (sx + 0.5) / 4, py + (sy + 0.5) / 4
            if not (x0 <= x <= x1 and y0 <= y <= y1):
                continue
            qx, qy = min(max(x, x0 + r), x1 - r), min(max(y, y0 + r), y1 - r)
            if (x - qx) ** 2 + (y - qy) ** 2 <= r * r:
                hit += 1
    return hit / 16


class Canvas:
    """A small RGBA picture (straight alpha) to draw a bubble into."""
    def __init__(self, w: int, h: int):
        self.w, self.h = w, h
        self.px = bytearray(w * h * 4)

    def blend(self, i: int, rgb, a: float) -> None:
        if a <= 0:
            return
        p = self.px
        da = p[i + 3] / 255
        oa = a + da * (1 - a)
        if oa <= 0:
            return
        for k in range(3):
            p[i + k] = min(255, round((rgb[k] * a + p[i + k] * da * (1 - a)) / oa))
        p[i + 3] = min(255, round(oa * 255))

    def rounded(self, x0, y0, x1, y1, r, rgb) -> None:
        """A filled rounded rectangle (x1, y1 exclusive), its edge antialiased."""
        row = bytes((*rgb, 255))
        for y in range(max(0, int(y0)), min(self.h, int(y1 + 0.999))):
            inner = y0 + r <= y and y + 1 <= y1 - r
            a, b = (int(x0 + 0.999), int(x1)) if inner else (int(x0 + r + 0.999), int(x1 - r))
            a, b = max(0, a), min(self.w, b)
            if b > a:
                self.px[(y * self.w + a) * 4:(y * self.w + b) * 4] = row * (b - a)
            for x in list(range(max(0, int(x0)), max(0, a))) + list(range(max(b, 0), min(self.w, int(x1 + 0.999)))):
                self.blend((y * self.w + x) * 4, rgb, _cov(x, y, x0, y0, x1, y1, r))

    def paste(self, src, sw: int, sh: int, x: int, y: int, premultiplied: bool = True) -> None:
        """Lay a picture (RGBA, premultiplied the way kitty's text renderer gives it) over this one."""
        for yy in range(sh):
            ty = y + yy
            if not 0 <= ty < self.h:
                continue
            for xx in range(sw):
                tx = x + xx
                if not 0 <= tx < self.w:
                    continue
                j = (yy * sw + xx) * 4
                a = src[j + 3]
                if not a:
                    continue
                k = a / 255
                rgb = tuple(min(255, round(src[j + c] / k)) for c in range(3)) if premultiplied else src[j:j + 3]
                self.blend((ty * self.w + tx) * 4, rgb, k)


class Bubble:
    """A speech bubble as a picture: a rounded card in the theme's colours with a title (in the
    line's colour), a count and a × in the top right corner, the text, and the buttons as filled
    chips (the action in the accent pair, Next in the selection pair). The text goes in a picture
    of its own (text_px), so it can be revealed bit by bit by cropping it; tail() is the little
    pointer to the cat, also its own picture so it can follow the cat along the bubble's edge.

    text(s, rgb) -> (premultiplied RGBA bytes, width, height): draws one line of text (kitty's own
    renderer in kitty; anything that returns the same will do). Colours are (r, g, b)."""
    def __init__(self, text, scale: float = 1.0):
        self.text = text
        self.s = max(1.0, scale)
        self._w = {}

    def width_of(self, s: str) -> int:
        if s not in self._w:
            self._w[s] = self.text(s, (255, 255, 255))[1] if s else 0
        return self._w[s]

    def fit(self, s: str, width: int) -> str:
        """s as it is if it's at most `width` px wide, else cut short with … to fit. The cut is
        found by halving, and the tries aren't kept (a long word would fill the cache with every
        one of its beginnings)."""
        if self.width_of(s) <= width:
            return s
        lo, hi = 0, len(s)                            # s[:lo] + … fits (or is just …); s[:hi] + … doesn't
        while hi - lo > 1:
            mid = (lo + hi) // 2
            t = s[:mid] + "…"
            if (self._w[t] if t in self._w else self.text(t, (255, 255, 255))[1]) <= width:
                lo = mid
            else:
                hi = mid
        return s[:lo].rstrip() + "…"

    def wrap(self, s: str, width: int, most: int) -> list:
        """The words in lines at most `width` px wide, at most `most` lines (the last cut with …)."""
        out, line = [], ""
        for word in s.split():
            trial = f"{line} {word}" if line else word
            if line and self.width_of(trial) > width:
                out.append(line)
                line = self.fit(word, width)              # (a word wider than a line: cut with …)
            elif not line:
                line = self.fit(word, width)
            else:
                line = trial
        if line:
            out.append(line)
        if len(out) > most:
            out = out[:most - 1] + [self.fit(" ".join(out[most - 1:]), width)]   # (wider than a line: cut with …)
        return out

    def render(self, width: int, title: str, title_rgb, count: str, body: str, buttons, colours,
               most_lines: int = 5) -> dict:
        """Everything about one bubble `width` px wide: {"w", "h", "px" (RGBA bytes), "text": (w, h,
        RGBA bytes) and where it goes ("tx", "ty"), "lines": [(chars, px wide)], "stops": [{chars:
        px} where each of a line's words ends], "lh" (a line's height), "regions": [(x0, y0, x1, y1,
        command)], "chars": the text as said}. buttons:
        [(words, command, "do" or "next")]; colours: bg, border, fg, muted, close, do (fill, text),
        next (fill, text)."""
        s = self.s
        pad, radius = round(9 * s), round(9 * s)
        inner = width - 2 * pad
        lh = self.text("Ag", colours["fg"])[2]
        lines = self.wrap(body, inner, most_lines)
        x_w = self.width_of("×")
        head = lh
        top = round(5 * s)
        text_y = top + head + round(1 * s)
        chip_h = lh + round(4 * s)
        chip_pad = round(8 * s)
        gap = round(8 * s)
        # the buttons in a row, the next one on a row of its own when it doesn't fit beside, and words
        # too long for any row shortened (…): every chip, and so every click region, inside the card
        chips, x, row = [], pad, 0
        for words, cmd, style in buttons:
            words = self.fit(words, inner - 2 * chip_pad)
            w = self.width_of(words) + 2 * chip_pad
            if x > pad and x + w > width - pad:
                row, x = row + 1, pad
            chips.append((x, row, words, cmd, style, w))
            x += w + gap
        rows = chips[-1][1] + 1 if chips else 0
        row_h = chip_h + round(5 * s)
        buttons_y = text_y + len(lines) * lh + round(6 * s)
        h = buttons_y + (rows * row_h - round(5 * s) + round(9 * s) if chips else round(3 * s))
        c = Canvas(width, h)
        bw = max(1, round(1.5 * s))
        c.rounded(0, 0, width, h, radius, colours["border"])
        c.rounded(bw, bw, width - bw, h - bw, max(1, radius - bw), colours["bg"])
        px, w, hh = self.text(title, title_rgb)
        c.paste(px, w, hh, pad, top)
        regions = []
        # the × in the corner, and the count left of it
        close_w = x_w + round(12 * s)
        cx = width - pad - x_w
        px, w, hh = self.text("×", colours["close"])
        c.paste(px, w, hh, cx, top)
        regions.append((width - close_w - round(4 * s), 0, width, top + head + round(2 * s), "quit"))
        if count:
            px, w, hh = self.text(count, colours["muted"])
            c.paste(px, w, hh, cx - round(10 * s) - w, top)
        for x0, row, words, cmd, style, w in chips:
            fill, ink = colours[style]
            y0 = buttons_y + row * row_h
            c.rounded(x0, y0, x0 + w, y0 + chip_h, round(5 * s), fill)
            px, tw, hh = self.text(words, ink)
            c.paste(px, tw, hh, x0 + chip_pad, y0 + (chip_h - hh) // 2)
            regions.append((x0, y0, x0 + w, y0 + chip_h, cmd))
        # the text, a picture of its own
        tw, th = max(1, inner), max(1, len(lines) * lh)
        t = Canvas(tw, th)
        widths, stops = [], []
        for i, line in enumerate(lines):
            px, w, hh = self.text(line, colours["fg"])
            t.paste(px, w, hh, 0, i * lh)
            widths.append((len(line), min(w, tw)))
            # where each word ends, measured (wrap() measured most of these already): the words come
            # out a word at a time (Reveal), cropped right there whatever the font's letters' widths
            words = line.split(" ")
            ends = {}
            for k in range(1, len(words) + 1):
                prefix = " ".join(words[:k])
                ends[len(prefix)] = min(self.width_of(prefix), tw)
            stops.append(ends)
        return {"w": width, "h": h, "px": bytes(c.px), "text": (tw, th, bytes(t.px)), "tx": pad, "ty": text_y,
                "lines": widths, "stops": stops, "lh": lh, "regions": regions, "chars": " ".join(lines)}

    def tail(self, colours, down: bool = True, length: int = 0) -> tuple:
        """(w, h, RGBA bytes): the pointer under the bubble (down) or over it (up), its open side
        covering the bubble's border so they join; `length` px tall in all (more than its own) to
        reach across a gap between the bubble and the cat."""
        s = self.s
        bw = max(1, round(1.5 * s))
        w, h = round(16 * s), max(round(10 * s), int(length) - bw)
        c = Canvas(w, h + bw)
        for y in range(h + bw):
            yy = y - bw if down else h - 1 - y + bw
            for x in range(w):
                d = (x + 0.5) - w / 2
                half = (w / 2) * (1 - max(0, yy) / h)
                if yy < 0:
                    c.blend((y * w + x) * 4, colours["bg"], 1.0 if abs(d) < w / 2 - bw * 1.5 else 0.0)
                    continue
                inside = half - abs(d)
                if inside > bw:
                    c.blend((y * w + x) * 4, colours["bg"], 1.0)
                elif inside > -0.5:
                    c.blend((y * w + x) * 4, colours["border"], min(1.0, inside + 0.5))
        return w, h + bw, bytes(c.px)


def _bubble_sides(cat_y, cat_px, bh, tail_h) -> tuple:
    """(y above the cat, its tail down at its head; y below it, its tail up at its feet)."""
    head = cat_y + cat_px * 0.06                   # (its ears: the frames' top 6 % is empty)
    return head - tail_h - bh + 2, cat_y + cat_px * 0.98 + tail_h - 2


def _band(b) -> tuple:
    """(top, bottom, kind, where its name row ends) of a band: (top, bottom, kind) or with that 4th
    value (a tab's first line holds its name, and on the active tab its ×; the folder line under it)."""
    return (b[0], b[1], b[2], b[3] if len(b) > 3 else b[1])


def bubble_cover(y0: float, y1: float, bands) -> tuple:
    """What a bubble from y0 to y1 (px) covers of the sidebar's rows: bands are (top, bottom, kind)
    or (top, bottom, kind, name row's end), kind "target" (the tab the cat points at), "tab" (another
    tab, or the search row), "active" (the tab you're in, when it isn't the target) or "low" (the
    bottom rows: New tab, the hint). (px of the target, tabs touched, px of tabs, px of low rows)."""
    target = tabs = tab_px = low = 0.0
    for b in bands:
        b0, b1, kind, _ = _band(b)
        over = min(y1, b1) - max(y0, b0)
        if over <= 1:                                  # (a pixel of anti-aliased edge is no cover)
            continue
        if kind == "target":
            target += over
        elif kind in ("tab", "active"):
            tabs, tab_px = tabs + 1, tab_px + over
        else:
            low += over
    return target, tabs, tab_px, low


def bubble_cost(y0: float, y1: float, bands) -> tuple:
    """bubble_cover's, finer: (px of the target, px of the active tab's name row (its × is there),
    name rows of other tabs touched, tabs touched, px of tabs, px of low rows, px of the active tab
    in all). A tab's folder line is cheaper to cover than its name, the active tab's than another's."""
    target = active = names = tabs = tab_px = low = active_px = 0.0
    for b in bands:
        b0, b1, kind, nb = _band(b)
        over = min(y1, b1) - max(y0, b0)
        if over <= 1:
            continue
        if kind == "target":
            target += over
        elif kind in ("tab", "active"):
            name = min(y1, nb) - max(y0, b0)
            tabs, tab_px = tabs + 1, tab_px + over
            if kind == "active":
                active_px += over
            if name > 1:
                names += 1
                if kind == "active":
                    active += name
        else:
            low += over
    return target, active, names, tabs, tab_px, low, active_px


def bubble_spot(rest_y, rest_px, bh, area_h, tail_h, margin: float = 0.0, bands=(), slide: float = 0.0) -> tuple:
    """(y, above) for a bubble bh tall by a cat that sits at rest_y, rest_px tall, pointing at a tab
    (bands: bubble_cover's): above it (its tail down at its head) or below it (its tail up at its
    feet), always touching it: never slid off, as a longer tail would reach across a tab (`slide`
    is no longer used). Never over the tab it points at (only a bubble pushed over the cat by the
    sidebar's edge could be) nor over the active tab's name row (its ×), then off the rest of the
    active tab too (its row is where you are), over as few other tabs' names as it can (a neighbour's
    folder line is cheap, empty and bottom rows cheaper), then above rather than below."""
    m = margin
    best = None
    for down, y in zip((True, False), _bubble_sides(rest_y, rest_px, bh, tail_h)):
        pushed = y < m or y + bh > area_h - m
        y = min(max(m, y), area_h - m - bh)
        # a clamp at the sidebar's edge only matters when it pushes the bubble onto the cat
        over_cat = pushed and min(y + bh, rest_y + rest_px) - max(y, rest_y) > 1
        target, active, names, tabs, tab_px, low, active_px = bubble_cost(y, y + bh, bands)
        key = (target > 1, over_cat, active > 1, active_px > 1, names, pushed, not down, tabs, tab_px, low)
        if best is None or key < best[0]:
            best = (key, y, down)
    assert best is not None                            # (both sides are always tried)
    return best[1], best[2]


def place_bubble(cat_x, cat_y, cat_px, bw, bh, area_w, area_h, tail_h, margin: float = 0.0,
                 bands=(), rest=None, slide: float = 0.0) -> tuple:
    """Where a bubble bw × bh goes for a cat at (cat_x, cat_y), cat_px tall, in an area_w × area_h
    box it must stay inside, margin px clear of its edges: above the cat, its tail pointing down at
    its head; below it when there's no room above. (x, y, tail x, tail y, tail points down).
    Pointing at a tab (bands, see bubble_cover; rest: (y, px), where and how big the cat will sit):
    bubble_spot's place, judged where the cat will sit. (tab_bar.py asks for the cat where it will
    sit, so the bubble waits there, still, while the cat gets there: no following it hop by hop.
    Asked for a cat on its way, it keeps as far off it, on the other side while that doesn't fit.)"""
    m = margin
    mid = cat_x + cat_px * 0.5
    x = min(max(m, mid - bw / 2), max(m, area_w - m - bw))
    above, below = _bubble_sides(cat_y, cat_px, bh, tail_h)

    def fits(y):
        return m <= y and y + bh <= area_h - m
    if bands:
        ry, rpx = rest if rest is not None else (cat_y, cat_px)
        at, down = bubble_spot(ry, rpx, bh, area_h, tail_h, m, bands, slide)
        y = cat_y + (at - ry) if down else cat_y + cat_px + (at - ry - rpx)   # (off its head, or its feet)
        if not fits(y) and fits(below if down else above):
            y, down = (below if down else above), not down
        y = min(max(m, y), area_h - m - bh)
    else:
        y, down = above, True
        if y < m:
            y, down = below, False
            if y + bh > area_h - m:                    # no room either way: over the cat's top
                y, down = max(m, min(area_h - m - bh, cat_y + cat_px * 0.06 - bh)), True
    tx = min(max(x + 12, mid - 8), x + bw - 28)
    ty = y + bh - 2 if down else y - tail_h + 2
    return x, y, tx, ty, down


# ---- memory: what it said lately ------------------------------------------------------------------------------
STATUS = ("waiting", "error", "done", "hello", "badge")
DAILY = ("tip", "joke", "word", "quest")
STATUS_COOLDOWN = 30 * 60.0         # a line about the same thing: not again for 30 minutes
RECENT = 20                         # and none of the last 20 lines again


def fingerprint(text: str) -> str:
    """A line's words as Memory keeps them: a short hash, never the words (a tab's name can be a
    whole command line with kitty-commands full, and the cat-said file is no place for that)."""
    return "#" + hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def _is_fingerprint(x: str) -> bool:
    return len(x) == 17 and x[0] == "#" and all(c in "0123456789abcdef" for c in x[1:])


class Memory:
    """The lines said lately (kept in a small file, so a restart doesn't make it repeat itself):
    the last RECENT of them (as fingerprints), and when each key was said. fresh() says whether a line may be said
    now: never one of the last RECENT texts (news about tabs aside: see below); a tip, joke, word or quest not again the same day; a
    line about a tab or a badge not again for STATUS_COOLDOWN (its key names the event, so a new
    event is a new key)."""
    def __init__(self, path: str = ""):
        self.path = path
        self.said, self.recent = {}, []
        if path:
            try:
                with open(path, encoding="utf-8") as f:
                    d = json.load(f)
            except (OSError, ValueError):
                d = {}
            d = d if isinstance(d, dict) else {}      # (a damaged file: what's good in it stays)
            said = d.get("said")
            for k, v in (said.items() if isinstance(said, dict) else ()):
                try:
                    v = float(v)
                except (TypeError, ValueError):
                    continue                          # (one damaged time, e.g. a null: just that one goes)
                if math.isfinite(v):
                    self.said[str(k)] = v
            recent = d.get("recent")
            # (a file from before kept the words themselves: hashed now, so the next write drops them)
            self.recent = [x if _is_fingerprint(x) else fingerprint(x)
                           for x in (str(x) for x in (recent if isinstance(recent, list) else []))][-RECENT:]

    def fresh(self, item: dict, now=None) -> bool:
        now = time.time() if now is None else now
        if item.get("kind") not in STATUS and fingerprint(item.get("text", "")) in self.recent:
            return False                              # (news about a tab is its event's: a new one is news)
        at = self.said.get(item.get("key", ""))
        if at is None:
            return True
        if item.get("kind") in DAILY:
            return time.strftime("%Y-%m-%d", time.localtime(at)) != time.strftime("%Y-%m-%d", time.localtime(now))
        return now - at >= STATUS_COOLDOWN

    def note(self, item: dict, now=None) -> None:
        now = time.time() if now is None else now
        self.said[item.get("key", "")] = now
        self.recent = (self.recent + [fingerprint(item.get("text", ""))])[-RECENT:]
        if len(self.said) > 400:                         # old keys go (a day is the longest cooldown)
            self.said = {k: v for k, v in self.said.items() if now - v < 2 * 86400}
        if self.path:
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                with open(self.path + ".tmp", "w", encoding="utf-8") as f:
                    json.dump({"said": self.said, "recent": self.recent}, f)
                os.replace(self.path + ".tmp", self.path)
            except OSError:
                pass


ALL_SAID = {"kind": "hello", "key": "all-said", "title": "That's all", "action": None,
            "text": "That's all for now. I'll keep an eye on your tabs."}


def next_line(items, sel: int, shown) -> int:
    """After line `sel`, the next one not shown yet in this bubble (never back to one just
    shown); -1 when every line was shown (then say ALL_SAID)."""
    for i in range(sel + 1, len(items)):
        if items[i].get("key") not in shown:
            return i
    return -1
