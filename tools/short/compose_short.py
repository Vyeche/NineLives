#!/usr/bin/env python3
"""compose_short.py — put the takes from capture.sh together into a vertical YouTube Short.

    python3 tools/short/compose_short.py WORK_DIR [OUT.mp4] [--cut v16|v15] [--thumb THUMB.png]
        [--thumb-wide WIDE.png] [--srt CAPTIONS.srt] [--no-music] [--preview T ...]

Reads WORK_DIR/take*.meta.json and the takes' .mkv (see capture.sh) and writes a 1080x1920 H.264 +
AAC MP4 at 30 fps: captions on top, the test kitty's window in the middle (1:1, no scaling), and
below it a close-up that follows what's happening: the sidebar with its pixels doubled, the cat and
the last two tabs at 3x, the search box or the settings list (wider, so smaller) while it's open. While kitty restarts (the display is black for
a moment) the last frame before it is held, dimmed. The sounds are NineLives' own (config/sounds), mixed in at the times the test
kitty's stubs logged them, at the volume it asked for, over an original music bed (music.py, the
same synth as the sounds; --no-music leaves it out) that ducks under each sound. The mix is raised
with one static gain (and, only if the peaks need it, a light limiter) to about -14 LUFS with true
peak <= -1 dBTP.
--preview T writes WORK_DIR/preview-T.png (one composed frame at T seconds) and exits. --thumb writes
a 9:16 cover, --thumb-wide a 16:9 one, --srt the captions as SubRip (without OUT.mp4: only those).
Clicks logged by capture.sh's clickat show as a ring that spreads from the pointer (two for a
right-click), on the window and in the close-up.
Needs ffmpeg, numpy and pycairo (python3-cairo)."""
import argparse
import json
import math
import os
import re
import subprocess
import sys

import cairo
import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SOUNDS = os.path.join(REPO, "config", "sounds")
FPS = 30
W, H = 1080, 1920
RATE = 48000
FONT = "DejaVu Sans"
MONO = "DejaVu Sans Mono"

# The cuts: which takes, and which part of each to keep (seconds; "end" is the take's end event), and
# the cover: a frame of one take (just before its first event of that kind, plus `shift` seconds)
# under a headline. v16 (the default): what's new in v1.5.0–v1.6.1; v15: the first Short.
CUTS = {
    "v16": {"edit": [{"take": "search", "start": 0.0, "end_before": 0.4},
                     {"take": "menu", "start": 0.0, "end_before": 0.4},
                     {"take": "climb", "start": 0.0, "end_before": 0.4},
                     {"take": "marks", "start": 0.0, "end_before": 0.4}],
            "thumb": {"take": "climb", "event": "click", "shift": -0.8,
                      "headline": ("NineLives 1.6:", "Nine's new tricks")},
            # (only four sounds in 48 s: their loudness over the whole cut is low, so the bed goes
            # further under it, or the quiet mrrp barely rises over the music)
            "music_under": 10.0},
    "v15": {"edit": [{"take": "take1", "start": 0.0, "end_before": 0.5},
                     {"take": "take2", "start": 0.0, "end_before": 0.4},
                     {"take": "take3", "start": 0.0, "end_before": 0.4}],
            "thumb": {"take": "take1", "event": "key", "shift": -0.25,
                      "headline": ("Meet Nine, the cat", "that watches your tabs."), "accent": False,
                      "footer": False}},
}
EDIT = CUTS["v16"]["edit"]
CLICK_RING = 0.6         # how long a click's ring spreads and fades (s)
END_CARD = 3.6           # seconds
MUSIC_UNDER = 6.0        # the music bed's loudness under the sounds' (dB; a cut may say otherwise)
DUCK = 8.0               # and how far it dips around each sound (dB)
GITHUB = "github.com/Vyeche/NineLives"
NINE = os.path.join(REPO, "config", "cat", "384", "wave.png")   # Nine waving, for the end card

# Layout (px). YouTube draws its own buttons along the right edge and the title and channel over
# the bottom fifth, so nothing important goes right of x≈950 in the lower half or below y≈1536.
BRAND_Y = 168            # "NineLives" over the captions
CAPTION_TOP = 214
APP_Y = 400              # the window (capture.sh: 1080x384) at 1:1, under the captions' keycaps
ZOOM = 2                 # the close-up: its source box as big as fits, 2x at most unless the box says
                         # otherwise (capture.sh: focus X Y W H ZOOM); whole-number zooms are crisp
CLOSE_GAP = 16           # between the window and the close-up
CLOSE_LEFT, CLOSE_RIGHT, CLOSE_BOTTOM = 24, 952, 1536    # where the close-up may go (YouTube's buttons
                                                          # and title); centred when it fits
HOLD_DIM = 0.55          # while kitty restarts: the held frame's brightness,
HOLD_SETTLE = 0.17       # how long it's held after the black (the new window takes a few frames to draw)
HOLD_FADE = 0.25         # and the fade from it into the new window

BG = (0x0d / 255, 0x0c / 255, 0x12 / 255)
ORANGE = (0xf0 / 255, 0x88 / 255, 0x1a / 255)
TEXT = (0.97, 0.96, 0.98)
SOFT = (0.72, 0.70, 0.78)
CHIP = (0x26 / 255, 0x23 / 255, 0x2f / 255)
EDGE = (0x3a / 255, 0x36 / 255, 0x46 / 255)


def ease(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def load_takes(work: str) -> list:
    """The cut as a list of segments: take meta, kept range, where it starts in the Short."""
    segs, at = [], 0.0
    for e in EDIT:
        path = os.path.join(work, e["take"] + ".meta.json")
        with open(path, encoding="utf-8") as f:
            meta = json.load(f)
        end = next(ev["t"] for ev in meta["events"] if ev["kind"] == "end")
        t0, t1 = e["start"], end - e["end_before"]
        seg = {"meta": meta, "t0": t0, "t1": t1, "at": at, "path": os.path.join(work, meta["video"])}
        seg["blank"], seg["held"] = blank_spans(seg), {}
        segs.append(seg)
        at += t1 - t0
    return segs


def blank_spans(seg) -> list:
    """When the display is black while kitty restarts (the old window gone, the new one not yet
    open), as [(from, to)] in the take's seconds, 'to' plus HOLD_SETTLE. Only looked for around
    the take's relaunch events."""
    m = seg["meta"]
    rel = [ev["t"] for ev in m["events"] if ev["kind"] == "relaunch"]
    if not rel:
        return []
    a, b = max(seg["t0"], min(rel) - 0.2), min(seg["t1"], max(rel) + 1.0)
    w, h = (v // 8 for v in m["size"])
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", f"{a:.3f}", "-i", seg["path"], "-t", f"{b - a:.3f}",
                          "-vf", f"fps={FPS},scale={w}:{h}:flags=area", "-pix_fmt", "gray", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    dark = list(np.frombuffer(raw, np.uint8).reshape(-1, h, w).max(axis=(1, 2)) < 8) + [False]
    spans, start = [], None
    for i, d in enumerate(dark):
        if d and start is None:
            start = i
        elif not d and start is not None:
            spans.append((a + start / FPS, a + i / FPS + HOLD_SETTLE))
            start = None
    for s0, s1 in spans:
        print(f"{m['take']}: black {s0:.2f}-{s1 - HOLD_SETTLE:.2f} s while kitty restarts: holding the frame before it")
    return spans


def take_frame(seg, local: float) -> np.ndarray:
    """One RGB frame of the take at `local` seconds."""
    w, h = seg["meta"]["size"]
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", f"{local:.3f}", "-i", seg["path"],
                          "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(h, w, 3)


def restart_hold(seg, local: float, frame: np.ndarray) -> np.ndarray:
    """Instead of black while kitty restarts: the last frame before it, dimming to HOLD_DIM, then a
    fade into the new window."""
    for k, (a, b) in enumerate(seg["blank"]):
        if not (a <= local < b + HOLD_FADE):
            continue
        if k not in seg["held"]:
            seg["held"][k] = take_frame(seg, max(0.0, a - 2 / FPS)).astype(np.float32)
        held = seg["held"][k] * (1 - (1 - HOLD_DIM) * ease((local - a) / 0.15))
        u = ease((local - b) / HOLD_FADE) if local >= b else 0.0
        return np.clip(held * (1 - u) + frame.astype(np.float32) * u, 0, 255).astype(np.uint8)
    return frame


def timeline(segs: list) -> dict:
    """Captions, key presses, close-up targets and sounds on the Short's clock."""
    caps, keys, focus, sounds, pointer, clicks = [], [], [], [], [], []
    for s in segs:
        m, off = s["meta"], s["at"] - s["t0"]
        for ev in m["events"]:
            t = ev["t"] + off
            if not (s["at"] - 0.01 <= t <= s["at"] + (s["t1"] - s["t0"])):
                continue
            if ev["kind"] == "beat":
                if t - s["at"] < 0.5:              # a take's first caption is there from its first frame
                    t = s["at"] - (0.3 if s is segs[0] else 0)    # (the Short's very first, without a fade)
                caps.append({"t": t, "text": ev["text"], "keys": ev.get("keys", "")})
            elif ev["kind"] == "key":
                keys.append({"t": t, "key": ev["args"]})
            elif ev["kind"] == "pointer":               # glide: x0 y0 x1 y1 seconds [linear] (a drag)
                a = ev["args"].split()
                x0, y0, x1, y1, dur = (float(v) for v in a[:5])
                pointer.append({"t": t, "from": (x0, y0), "to": (x1, y1), "dur": dur, "seg": s,
                                "linear": a[5:6] == ["linear"]})
            elif ev["kind"] == "click" and len(ev["args"].split()) >= 2:   # clickat: x y [left|right]
                a = ev["args"].split()
                clicks.append({"t": t, "at": (float(a[0]), float(a[1])), "right": a[2:3] == ["right"], "seg": s})
            elif ev["kind"] == "focus":
                old = m.get("crop", [400, 300])         # (the first Short's takes: a width at most)
                box = (ev["x"], ev["y"], ev.get("w", old[0]), ev.get("h", old[1]), ev.get("zoom", ZOOM))
                focus.append({"t": t, "box": box, "seg": s})
        for snd in m["sounds"]:
            t = snd["t"] + off
            if s["at"] <= t <= s["at"] + (s["t1"] - s["t0"]):
                sounds.append({"t": t, "file": snd["file"], "volume": snd["volume"]})
    total = segs[-1]["at"] + segs[-1]["t1"] - segs[-1]["t0"]
    caps.append({"t": total, "text": "", "keys": "", "end": True})
    return {"caps": caps, "keys": keys, "focus": focus, "sounds": sounds, "pointer": pointer, "clicks": clicks,
            "total": total, "duration": total + END_CARD}


def clicks_at(tl: dict, t: float, seg) -> list:
    """The clicks whose ring shows at t: (x, y, k from 0 to 1, right-click?)."""
    return [(c["at"][0], c["at"][1], (t - c["t"]) / CLICK_RING, c["right"]) for c in tl.get("clicks", [])
            if c["seg"] is seg and 0 <= t - c["t"] < CLICK_RING]


def draw_click(cr, x: float, y: float, k: float, right: bool, scale: float = 1.0):
    """A click: a dot that lands and a ring that spreads and fades; a right-click two rings."""
    a = 1 - ease(k)
    if k < 0.25:
        cr.set_source_rgba(*ORANGE, 0.85 * (1 - k / 0.25))
        cr.arc(x, y, 9 * scale, 0, 2 * math.pi)
        cr.fill()
    cr.set_source_rgba(*ORANGE, a)
    cr.set_line_width(4.5 * scale)
    for r in ((12, 40), (6, 26)) if right else ((12, 40),):
        cr.arc(x, y, (r[0] + (r[1] - r[0]) * ease(k)) * scale, 0, 2 * math.pi)
        cr.stroke()


def pointer_at(tl: dict, t: float, seg):
    """Where the pointer is on the display (x, y) and how strongly to ring it (0..1), or None: a ring
    shows while it glides and for a moment after (the pointer itself is small at 1:1)."""
    gl = [g for g in tl.get("pointer", []) if g["seg"] is seg and g["t"] <= t]
    if not gl:
        return None
    g = gl[-1]
    k = (t - g["t"]) / max(0.01, g["dur"])
    k = min(1.0, max(0.0, k)) if g.get("linear") else ease(k)
    x = g["from"][0] + (g["to"][0] - g["from"][0]) * k
    y = g["from"][1] + (g["to"][1] - g["from"][1]) * k
    since = t - g["t"] - g["dur"]
    alpha = 1.0 if since <= 0.4 else 1 - ease((since - 0.4) / 0.4)
    return (x, y, alpha) if alpha > 0 else None


# ---------- drawing ----------

def font(cr, size, bold=True, mono=False):
    cr.select_font_face(MONO if mono else FONT, cairo.FONT_SLANT_NORMAL,
                        cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    cr.set_font_size(size)


def wrap(cr, text, width):
    """Lines no wider than width, as even as possible (no lone last word); "|" forces a break."""
    if "|" in text:
        return [line for part in text.split("|") for line in wrap(cr, part, width)]
    words = text.split()
    for n in range(1, len(words) + 1):
        best = None
        # try every way to cut into n lines (captions are short), keep the most even
        def cuts(i, k):
            if k == 1:
                yield [" ".join(words[i:])]
                return
            for j in range(i + 1, len(words) - k + 2):
                for rest in cuts(j, k - 1):
                    yield [" ".join(words[i:j])] + rest
        for lines in cuts(0, n):
            widest = max(cr.text_extents(l).x_advance for l in lines)
            if widest <= width and (best is None or widest < best[0]):
                best = (widest, lines)
        if best:
            return best[1]
    return [text]


def centered(cr, text, y, colour=TEXT, alpha=1.0, shadow=True):
    ext = cr.text_extents(text)
    x = (W - ext.x_advance) / 2
    if shadow:
        cr.set_source_rgba(0, 0, 0, 0.55 * alpha)
        cr.move_to(x + 2, y + 3)
        cr.show_text(text)
    cr.set_source_rgba(*colour, alpha)
    cr.move_to(x, y)
    cr.show_text(text)


def rounded(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def draw_chips(cr, keys: str, y: float, alpha: float, pressed: float):
    """Keycaps for e.g. "Ctrl+Shift+Space", centred; pressed (0..1) lights them up."""
    font(cr, 40)
    parts = keys.split("+")
    pad, gap, h = 22, 18, 66
    widths = [cr.text_extents(p).x_advance + 2 * pad for p in parts]
    plus = cr.text_extents("+").x_advance
    total = sum(widths) + (len(parts) - 1) * (2 * gap + plus)
    x = (W - total) / 2
    sink = 4 * pressed
    for i, (p, w) in enumerate(zip(parts, widths)):
        cr.set_source_rgba(0, 0, 0, 0.5 * alpha)
        rounded(cr, x, y + 6, w, h, 14)
        cr.fill()
        mix = [CHIP[j] + (ORANGE[j] - CHIP[j]) * pressed for j in range(3)]
        cr.set_source_rgba(*mix, alpha)
        rounded(cr, x, y + sink, w, h, 14)
        cr.fill()
        cr.set_line_width(2.5)
        cr.set_source_rgba(*ORANGE, alpha * (0.55 + 0.45 * pressed))
        rounded(cr, x, y + sink, w, h, 14)
        cr.stroke()
        tc = [TEXT[j] + (0.08 - TEXT[j]) * pressed for j in range(3)]
        cr.set_source_rgba(*tc, alpha)
        cr.move_to(x + pad, y + sink + 46)
        cr.show_text(p)
        x += w
        if i < len(parts) - 1:
            cr.set_source_rgba(*SOFT, alpha)
            cr.move_to(x + gap, y + 46)
            cr.show_text("+")
            x += 2 * gap + plus


def draw_caption(cr, tl: dict, t: float):
    caps = tl["caps"]
    i = max((k for k, c in enumerate(caps) if c["t"] <= t + 1e-6), default=-1)
    if i < 0 or caps[i].get("end"):
        return
    c = caps[i]
    nxt = caps[i + 1]["t"] if i + 1 < len(caps) else tl["total"]
    a = ease((t - c["t"]) / 0.28) * ease((nxt - t) / 0.18) if not caps[i + 1].get("end") else ease((t - c["t"]) / 0.28)
    rise = (1 - ease((t - c["t"]) / 0.35)) * 18
    for size in (66, 62, 58, 54, 50):          # two lines at most: a long one gets a smaller font
        font(cr, size)
        lines = wrap(cr, c["text"], W - 2 * 70)
        if len(lines) <= 2:
            break
    y = CAPTION_TOP + 62 + rise + (0 if len(lines) > 1 or c["keys"] else 34)
    step = 80
    if c["keys"] and len(lines) > 1:            # two lines and keycaps: smaller and higher, so the
        font(cr, min(size, 58))                 # keycaps stay clear of the window
        y, step = CAPTION_TOP + 16 + rise, 70
    for line in lines:
        centered(cr, line, y, alpha=a)
        y += step
    if c["keys"]:
        pressed = 0.0
        for k in tl["keys"]:
            if c["t"] <= k["t"] <= nxt and k["key"].replace(" ", "").lower() == c["keys"].replace(" ", "").lower():
                pressed = max(pressed, ease((t - k["t"] + 0.08) / 0.08) * (1 - ease((t - k["t"] - 0.35) / 0.4)))
        draw_chips(cr, c["keys"], y - 50 + (0 if len(lines) > 1 else 6), a, pressed)


def draw_brand(cr, alpha=1.0):
    font(cr, 34)
    label = "NineLives"
    ext = cr.text_extents(label)
    sub = "  ·  for the kitty terminal"
    font(cr, 30, bold=False)
    ext2 = cr.text_extents(sub)
    x = (W - ext.x_advance - ext2.x_advance) / 2
    font(cr, 34)
    cr.set_source_rgba(*ORANGE, alpha)
    cr.move_to(x, BRAND_Y)
    cr.show_text(label)
    font(cr, 30, bold=False)
    cr.set_source_rgba(*SOFT, alpha)
    cr.move_to(x + ext.x_advance, BRAND_Y)
    cr.show_text(sub)


def focus_at(tl: dict, t: float, seg) -> tuple:
    """The close-up's source box (x, y, width, height, most zoom) at time t: eases 0.45 s to each
    new one in this take."""
    fs = [(f["t"],) + tuple(f["box"]) for f in tl["focus"] if f["seg"] is seg]
    if not fs:
        w, h = seg["meta"]["size"]
        return 0.0, 0.0, float(w), float(h), float(ZOOM)
    cur = fs[0][1:]
    for prev, f in zip([None] + fs[:-1], fs):
        if f[0] > t:
            break
        if prev is None:
            cur = f[1:]
            continue
        k = ease((t - f[0]) / 0.45)
        cur = tuple(p + (q - p) * k for p, q in zip(prev[1:], f[1:]))
    return cur


def closeup_rect(box: tuple, app_h: int, most: float = ZOOM) -> tuple:
    """Where a source box shows: (zoom, x, y, width, height). As big as fits under the window
    (`most` at most), centred, or moved left to keep clear of YouTube's buttons."""
    bw, bh = box[2], box[3]
    y = APP_Y + app_h + CLOSE_GAP
    zoom = min(most, (CLOSE_RIGHT - CLOSE_LEFT) / bw, (CLOSE_BOTTOM - y) / bh)
    ow, oh = int(round(bw * zoom)), int(round(bh * zoom))
    x = max(CLOSE_LEFT, min((W - ow) // 2, CLOSE_RIGHT - ow))
    return zoom, x, y, ow, oh


def segment_at(segs, t):
    for s in segs:
        if s["at"] <= t < s["at"] + s["t1"] - s["t0"]:
            return s
    return segs[-1]


class Frames:
    """Raw RGB frames of one take's kept range, resampled to FPS by their timestamps."""

    def __init__(self, seg):
        m = seg["meta"]
        self.w, self.h = m["size"]
        self.p = subprocess.Popen(
            ["ffmpeg", "-loglevel", "error", "-ss", f"{seg['t0']:.3f}", "-i", seg["path"],
             "-t", f"{seg['t1'] - seg['t0']:.3f}", "-vf", f"fps={FPS}", "-pix_fmt", "rgb24",
             "-f", "rawvideo", "-"], stdout=subprocess.PIPE)
        self.last = np.zeros((self.h, self.w, 3), np.uint8)

    def next(self):
        buf = self.p.stdout.read(self.w * self.h * 3)
        if len(buf) == self.w * self.h * 3:
            self.last = np.frombuffer(buf, np.uint8).reshape(self.h, self.w, 3)
        return self.last

    def close(self):
        self.p.stdout.close()
        self.p.wait()


def background() -> np.ndarray:
    """BGRA background: near-black with a faint warm glow behind the window."""
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    glow = np.exp(-(((xx - W / 2) / 700) ** 2 + ((yy - 900) / 650) ** 2)) * 0.06
    rgb = np.stack([BG[0] + glow * ORANGE[0], BG[1] + glow * ORANGE[1], BG[2] + glow * ORANGE[2]], -1)
    out = np.empty((H, W, 4), np.uint8)
    out[..., :3] = (np.clip(rgb, 0, 1) * 255).astype(np.uint8)[..., ::-1]
    out[..., 3] = 255
    return out


def compose(canvas: np.ndarray, surf, frame: np.ndarray, box: tuple, tl, t, extra=None, seg=None):
    """One output frame into canvas (BGRA, the cairo surface's memory)."""
    fh, fw = frame.shape[:2]
    canvas[APP_Y:APP_Y + fh, 0:fw, :3] = frame[..., ::-1]
    cw, ch = min(fw, int(round(box[2]))), min(fh, int(round(box[3])))
    x0, y0 = int(round(box[0])), int(round(box[1]))
    x0, y0 = max(0, min(fw - cw, x0)), max(0, min(fh - ch, y0))
    most = box[4] if len(box) > 4 else ZOOM
    zoom, close_x, close_y, ow, oh = closeup_rect((x0, y0, cw, ch), fh, most)
    surf.mark_dirty()
    cr = cairo.Context(surf)
    # the close-up, its corners rounded: at a whole-number zoom (2x, 3x) every pixel repeated
    # (crisp), otherwise (a wide box, or easing between boxes) smoothly scaled
    src = np.empty((ch, cw, 4), np.uint8)
    src[..., :3] = frame[y0:y0 + ch, x0:x0 + cw, ::-1]
    src[..., 3] = 255
    img = cairo.ImageSurface.create_for_data(memoryview(src), cairo.FORMAT_RGB24, cw, ch, cw * 4)
    whole = round(zoom)
    sharp = whole >= 1 and abs(zoom - whole) < 1e-6 and ow == cw * whole and oh == ch * whole
    cr.save()
    rounded(cr, close_x, close_y, ow, oh, 18)
    cr.clip()
    cr.translate(close_x, close_y)
    cr.scale(ow / cw, oh / ch)
    cr.set_source_surface(img, 0, 0)
    cr.get_source().set_filter(cairo.FILTER_NEAREST if sharp else cairo.FILTER_BEST)
    cr.get_source().set_extend(cairo.EXTEND_PAD)
    cr.paint()
    cr.restore()
    # the window's edges, and where the close-up comes from
    cr.set_line_width(2)
    cr.set_source_rgba(*EDGE, 1)
    cr.move_to(0, APP_Y - 1)
    cr.line_to(W, APP_Y - 1)
    cr.move_to(0, APP_Y + fh + 1)
    cr.line_to(W, APP_Y + fh + 1)
    cr.stroke()
    cr.set_source_rgba(*ORANGE, 0.9)
    cr.set_line_width(2.5)
    cr.rectangle(x0 + 1.5, APP_Y + y0 + 1.5, cw - 3, ch - 3)
    cr.stroke()
    # the close-up's frame
    cr.set_source_rgba(*ORANGE, 0.95)
    cr.set_line_width(3)
    rounded(cr, close_x, close_y, ow, oh, 18)
    cr.stroke()
    # thin guides from the source box to the close-up
    cr.set_source_rgba(*ORANGE, 0.28)
    cr.set_line_width(1.5)
    cr.move_to(x0, APP_Y + y0 + ch)
    cr.line_to(close_x, close_y)
    cr.move_to(x0 + cw, APP_Y + y0 + ch)
    cr.line_to(close_x + ow, close_y)
    cr.stroke()
    p = pointer_at(tl, t, seg) if seg is not None else None
    sx, sy = ow / cw, oh / ch                   # the window's px → the close-up's

    def inside(x, y):
        return x0 <= x < x0 + cw and y0 <= y < y0 + ch
    if p:                                       # a ring round the pointer on the window, and in the close-up
        cr.set_source_rgba(*ORANGE, 0.9 * p[2])
        cr.set_line_width(4)
        cr.arc(p[0], APP_Y + p[1], 22, 0, 2 * math.pi)
        cr.stroke()
        if inside(p[0], p[1]):
            cr.save()
            rounded(cr, close_x, close_y, ow, oh, 18)
            cr.clip()
            cr.set_source_rgba(*ORANGE, 0.9 * p[2])
            cr.set_line_width(4)
            cr.arc(close_x + (p[0] - x0) * sx, close_y + (p[1] - y0) * sy, 22 * min(2.0, sx), 0, 2 * math.pi)
            cr.stroke()
            cr.restore()
    for x, y, k, right in (clicks_at(tl, t, seg) if seg is not None else []):   # each click, both places
        draw_click(cr, x, APP_Y + y, k, right)
        if inside(x, y):
            cr.save()
            rounded(cr, close_x, close_y, ow, oh, 18)
            cr.clip()
            draw_click(cr, close_x + (x - x0) * sx, close_y + (y - y0) * sy, k, right, min(2.0, sx))
            cr.restore()
    draw_brand(cr)
    if extra:
        extra(cr)
    else:
        draw_caption(cr, tl, t)
    surf.flush()


def end_card(surf, canvas, bg, k: float, t_in: float):
    """The last frames: Nine (its own drawing, waving), the name and where to get it."""
    canvas[:] = bg
    surf.mark_dirty()
    cr = cairo.Context(surf)
    a = ease(t_in / 0.4)
    nine = cairo.ImageSurface.create_from_png(NINE)
    size = 420
    rise = (1 - ease(t_in / 0.5)) * 30
    cr.save()
    cr.translate((W - size) / 2, 330 + rise)
    cr.scale(size / nine.get_width(), size / nine.get_height())
    cr.set_source_surface(nine, 0, 0)
    cr.get_source().set_filter(cairo.FILTER_BEST)
    cr.paint_with_alpha(a)
    cr.restore()
    font(cr, 118)
    centered(cr, "NineLives", 900, colour=ORANGE, alpha=a)
    font(cr, 52, bold=False)
    centered(cr, "free & open source", 1000, colour=TEXT, alpha=a)
    centered(cr, "for the kitty terminal", 1070, colour=SOFT, alpha=a)
    font(cr, 46, mono=True)
    centered(cr, GITHUB, 1220, colour=TEXT, alpha=ease((t_in - 0.3) / 0.4))
    surf.flush()


# ---------- audio ----------

def decode(path: str) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", path, "-f", "f32le", "-ac", "2",
                          "-ar", str(RATE), "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32).reshape(-1, 2)


def write_wav(path: str, x: np.ndarray):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "f32le", "-ac", "2", "-ar", str(RATE),
                    "-i", "-", "-c:a", "pcm_f32le", path], input=x.astype(np.float32).tobytes(), check=True)


def loudness(path: str, af: str = "") -> tuple:
    """(integrated LUFS, true peak dBTP) of a file, after an optional filter."""
    out = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-af",
                          (af + "," if af else "") + "ebur128=peak=true", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    summ = out[out.rfind("Summary:"):]
    i = float(re.search(r"I:\s+(-?[\d.]+|-inf) LUFS", summ).group(1))
    tp = float(re.search(r"Peak:\s+(-?[\d.]+|-inf) dBFS", summ).group(1))
    return i, tp


def duck_envelope(n: int, times: list, depth_db: float) -> np.ndarray:
    """Gain (1 = untouched) that dips depth_db around each sound: down in 60 ms starting 80 ms
    before it, held 0.7 s, back up over 0.45 s (a sidechain compressor, from the known times)."""
    t = np.arange(n) / RATE
    d = np.zeros(n)
    for at in times:
        a0, a1, h1, r1 = at - 0.08, at - 0.02, at + 0.7, at + 1.15
        shape = np.clip((t - a0) / (a1 - a0), 0, 1) * np.clip((r1 - t) / (r1 - h1), 0, 1)
        d = np.maximum(d, shape * shape * (3 - 2 * shape))
    return 1 - (1 - 10 ** (-depth_db / 20)) * d


def rms_db(x: np.ndarray) -> float:
    return 20 * math.log10(max(1e-9, float(np.sqrt(np.mean(x.astype(np.float64) ** 2)))))


def mix(tl: dict, work: str, music: bool = True) -> str:
    n = int(math.ceil(tl["duration"] * RATE)) + RATE
    snd = np.zeros((n, 2), np.float64)
    cache = {}
    for s in tl["sounds"]:
        if s["file"] not in cache:
            cache[s["file"]] = decode(os.path.join(SOUNDS, s["file"]))
        x = cache[s["file"]] * s["volume"]
        i = int(round(s["t"] * RATE))
        snd[i:i + len(x)] += x[: n - i]
    n = int(round(tl["duration"] * RATE))
    snd = snd[:n]
    stem_s = os.path.join(work, "stem-sounds.wav")
    write_wav(stem_s, snd)
    i_snd, tp_snd = loudness(stem_s)
    print(f"audio: {len(tl['sounds'])} sounds alone {i_snd:.1f} LUFS, true peak {tp_snd:.1f} dBTP")
    bed = np.zeros_like(snd)
    if music:
        import music as bedmusic                # tools/short/music.py
        m = bedmusic.render(tl["duration"], tl["total"])[:n]
        stem_m = os.path.join(work, "stem-music.wav")
        write_wav(stem_m, m)
        i_m, _ = loudness(stem_m)
        # the bed sits MUSIC_UNDER dB under the chimes, and dips DUCK dB more around each one
        bed = m * 10 ** ((i_snd - MUSIC_UNDER - i_m) / 20)
        bed *= duck_envelope(n, [s["t"] for s in tl["sounds"]], DUCK)[:, None]
        write_wav(stem_m, bed)
        print(f"audio: music {bedmusic.describe(tl['duration'], tl['total'])}; "
              f"{MUSIC_UNDER:.0f} dB under the sounds, ducked {DUCK:.0f} dB around each")
    raw = os.path.join(work, "mix-raw.wav")
    write_wav(raw, snd + bed)
    i0, tp0 = loudness(raw)
    print(f"audio: raw mix {i0:.1f} LUFS, true peak {tp0:.1f} dBTP")
    # one static gain to -14 LUFS; if that pushes the true peak over -1.5 dBTP, a fast lookahead
    # limiter takes the tips off the chimes' attacks (their levels against each other stay put)
    gain, target, ceiling = -14.0 - i0, -14.0, -1.5
    af = f"volume={gain:.2f}dB"
    if tp0 + gain > ceiling:
        lim = 10 ** ((ceiling - 1.0) / 20)
        for _ in range(8):
            af = (f"volume={gain:.2f}dB,aresample=192000,alimiter=limit={lim:.4f}:attack=2:release=60:"
                  f"level=disabled:asc=0,aresample={RATE}")
            i1, tp1 = loudness(raw, af)
            if abs(i1 - target) < 0.1:
                break
            gain += target - i1
        print(f"audio: gain {gain:+.1f} dB with a limiter at {ceiling - 1.0:.1f} dBFS → {i1:.1f} LUFS, {tp1:.1f} dBTP"
              f" (the limiter takes up to {tp0 + gain - (ceiling - 1.0):.1f} dB off the loudest attack)")
    out = os.path.join(work, "mix.wav")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", raw, "-af", af, "-c:a", "pcm_f32le", out], check=True)
    if music:
        final = decode(out)
        print("audio: each sound against the bed (RMS dB; 'before' = 1.0-0.2 s before it, unducked bed;"
              " 'at' = the 0.4 s from the sound, in the final mix; 'over bed' = the sound alone vs the ducked bed then)")
        for s in tl["sounds"]:
            i = int(s["t"] * RATE)
            before = rms_db(final[i - RATE: i - int(0.2 * RATE)])
            at = rms_db(final[i: i + int(0.4 * RATE)])
            over = rms_db(snd[i: i + int(0.4 * RATE)]) - rms_db(bed[i: i + int(0.4 * RATE)])
            print(f"  {s['t']:6.2f}  {s['file']:<14} before {before:6.1f}  at {at:6.1f}  (+{at - before:4.1f} dB)"
                  f"   sound over bed {over:+5.1f} dB")
    return out


# ---------- main ----------

def render(work: str, out: str, thumb: str = "", preview=None, music: bool = True, cut=None,
           thumb_wide: str = "", srt: str = ""):
    cut = cut or CUTS["v16"]
    segs = load_takes(work)
    tl = timeline(segs)
    if srt:
        write_srt(tl, srt)
    if thumb_wide:
        make_wide_thumb(segs, thumb_wide, cut["thumb"])
    bg = background()
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    canvas = np.ndarray((H, W, 4), np.uint8, surf.get_data())
    if preview is not None:
        for t in preview:
            if t >= tl["total"]:
                end_card(surf, canvas, bg, 1, t - tl["total"])
                surf.write_to_png(os.path.join(work, f"preview-{t:05.2f}.png"))
                continue
            s = segment_at(segs, t)
            local = s["t0"] + t - s["at"]
            frame = restart_hold(s, local, take_frame(s, local))
            canvas[:] = bg
            compose(canvas, surf, frame, focus_at(tl, t, s), tl, t, seg=s)
            surf.write_to_png(os.path.join(work, f"preview-{t:05.2f}.png"))
        return
    if thumb:
        make_thumb(segs, tl, bg, surf, canvas, thumb, cut["thumb"])
    if not out:
        return
    audio = mix(tl, work, music)
    n_frames = int(round(tl["duration"] * FPS))
    enc = subprocess.Popen(
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{W}x{H}",
         "-r", str(FPS), "-i", "-", "-i", audio, "-map", "0:v", "-map", "1:a",
         "-c:v", "libx264", "-preset", "slow", "-crf", "16", "-tune", "animation", "-pix_fmt", "yuv420p",
         "-profile:v", "high", "-level", "4.2", "-r", str(FPS), "-g", str(FPS * 2),
         "-c:a", "aac", "-b:a", "192k", "-ar", str(RATE), "-movflags", "+faststart",
         "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-shortest", out],
        stdin=subprocess.PIPE)
    readers = {}
    for f in range(n_frames):
        t = f / FPS
        if t < tl["total"]:
            s = segment_at(segs, t)
            r = readers.get(id(s))
            if r is None:
                for old in readers.values():
                    old.close()
                readers.clear()
                r = readers[id(s)] = Frames(s)
            frame = restart_hold(s, s["t0"] + t - s["at"], r.next())
            canvas[:] = bg
            compose(canvas, surf, frame, focus_at(tl, t, s), tl, t, seg=s)
        else:
            end_card(surf, canvas, bg, 1, t - tl["total"])
        enc.stdin.write(canvas.tobytes())
    for r in readers.values():
        r.close()
    enc.stdin.close()
    enc.wait()
    i, tp = loudness(out)
    print(f"wrote {out}: {n_frames / FPS:.2f} s, {os.path.getsize(out) / 1e6:.1f} MB, "
          f"{i:.1f} LUFS integrated, {tp:.1f} dBTP true peak")
    print("beats:")
    for c in tl["caps"][:-1]:
        print(f"  {max(0.0, c['t']):6.2f}  {c['text']}" + (f"  [{c['keys']}]" if c["keys"] else ""))
    print(f"  {tl['total']:6.2f}  end card")
    for s in tl["sounds"]:
        print(f"  sound {s['t']:6.2f}  {s['file']}")


def thumb_frame(segs, spec):
    """The cover's take, the moment in it and that frame (CUTS' "thumb")."""
    s = next(g for g in segs if g["meta"]["take"] == spec["take"])
    at = next(ev["t"] for ev in s["meta"]["events"] if ev["kind"] == spec["event"])
    local = max(s["t0"], at + spec["shift"])
    return s, local, take_frame(s, local)


def make_thumb(segs, tl, bg, surf, canvas, path, spec):
    """A 9:16 still for the Short's cover (YouTube takes one, 9:16 recommended): the cut's chosen
    moment (v16: Nine by the tab that needs you, its bubble said in full) under a bigger headline."""
    s, local, frame = thumb_frame(segs, spec)
    canvas[:] = bg

    def headline(cr):
        lines = spec["headline"]
        size = 84
        while size > 50:                        # as big as fits across
            font(cr, size)
            if max(cr.text_extents(line).x_advance for line in lines) <= W - 120:
                break
            size -= 4
        y = CAPTION_TOP + 70
        for i, line in enumerate(lines):
            centered(cr, line, y, colour=ORANGE if i == 0 and spec.get("accent", True) else TEXT)
            y += size + 16
    compose(canvas, surf, frame, focus_at(tl, s["at"] + local - s["t0"], s), tl, 0, extra=headline, seg=s)
    if spec.get("footer", True):                # under the close-up: Nine waving and where to get it
        cr = cairo.Context(surf)
        nine = cairo.ImageSurface.create_from_png(NINE)
        size = 250
        cr.save()
        cr.translate((W - size) / 2, CLOSE_BOTTOM + 10)
        cr.scale(size / nine.get_width(), size / nine.get_height())
        cr.set_source_surface(nine, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_BEST)
        cr.paint()
        cr.restore()
        font(cr, 44, mono=True)
        centered(cr, GITHUB, H - 90, colour=TEXT)
        surf.flush()
    surf.write_to_png(path)
    print(f"wrote {path}")


def make_wide_thumb(segs, path, spec):
    """A 16:9 still (1280x720) for where a wide picture is wanted (a post, a link preview): the same
    moment's whole sidebar (about 1.5x, smoothly scaled), the headline, the link and Nine waving."""
    tw, th = 1280, 720
    s, local, frame = thumb_frame(segs, spec)
    cells = s["meta"]["cells"]
    sw, sh = cells["cols"] * cells["w"], frame.shape[0]
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, tw, th)
    cr = cairo.Context(surf)
    glow = cairo.RadialGradient(tw * 0.62, th * 0.5, 40, tw * 0.62, th * 0.5, 700)
    glow.add_color_stop_rgb(0, *(BG[j] + 0.07 * ORANGE[j] for j in range(3)))
    glow.add_color_stop_rgb(1, *BG)
    cr.set_source(glow)
    cr.paint()
    src = np.empty((sh, sw, 4), np.uint8)
    src[..., :3] = frame[:, :sw, ::-1]
    src[..., 3] = 255
    img = cairo.ImageSurface.create_for_data(memoryview(src), cairo.FORMAT_RGB24, sw, sh, sw * 4)
    zoom = (th - 48) / sh
    x, y = 40, 24
    cr.save()
    rounded(cr, x, y, sw * zoom, sh * zoom, 16)
    cr.clip()
    cr.translate(x, y)
    cr.scale(zoom, zoom)
    cr.set_source_surface(img, 0, 0)
    cr.get_source().set_filter(cairo.FILTER_BEST)
    cr.paint()
    cr.restore()
    cr.set_source_rgba(*ORANGE, 0.95)
    cr.set_line_width(3)
    rounded(cr, x, y, sw * zoom, sh * zoom, 16)
    cr.stroke()
    left = x + sw * zoom + 50
    room = tw - left - 40
    nine = cairo.ImageSurface.create_from_png(NINE)
    size = 250
    cr.save()
    cr.translate(left + (room - size) / 2, 400)
    cr.scale(size / nine.get_width(), size / nine.get_height())
    cr.set_source_surface(nine, 0, 0)
    cr.get_source().set_filter(cairo.FILTER_BEST)
    cr.paint()
    cr.restore()
    yy = 120
    for i, line in enumerate(spec["headline"]):
        size = 76
        while size > 36:
            font(cr, size)
            if cr.text_extents(line).x_advance <= room:
                break
            size -= 2
        ext = cr.text_extents(line)
        cr.set_source_rgba(0, 0, 0, 0.55)
        cr.move_to(left + (room - ext.x_advance) / 2 + 2, yy + 3)
        cr.show_text(line)
        cr.set_source_rgb(*(ORANGE if i == 0 else TEXT))
        cr.move_to(left + (room - ext.x_advance) / 2, yy)
        cr.show_text(line)
        yy += size + 22
    font(cr, 30, mono=True)
    ext = cr.text_extents(GITHUB)
    cr.set_source_rgb(*SOFT)
    cr.move_to(left + (room - ext.x_advance) / 2, yy + 26)
    cr.show_text(GITHUB)
    surf.write_to_png(path)
    print(f"wrote {path}")


def srt_time(t: float) -> str:
    ms = int(round(max(0.0, t) * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


SOUND_WORDS = {"done": "[soft chime]", "needs-you": "[alert chime]", "error": "[low chime]",
               "badge": "[badge chime]", "rank": "[rank chime]", "drop": "[soft thud]",
               "meow": "[Nine: meow]", "mrrp": "[Nine: mrrp]", "purr": "[Nine purrs]"}


def write_srt(tl: dict, path: str):
    """English captions (.srt) timed to the on-screen ones (a "|" break becomes a line break; a key
    shown as keycaps is added in brackets, and the sounds heard meanwhile on a line of their own),
    then the end card's lines."""
    caps = [c for c in tl["caps"] if not c.get("end")]
    out = []
    for i, c in enumerate(caps):
        a = max(0.0, c["t"])
        b = caps[i + 1]["t"] if i + 1 < len(caps) else tl["total"]
        text = "\n".join(part.strip() for part in c["text"].split("|"))
        if c["keys"]:
            text += f" [{c['keys']}]"
        heard = [SOUND_WORDS.get(s["file"].split(".")[0].rstrip("-23"), "[a chime]")
                 for s in tl["sounds"] if a <= s["t"] < b]
        if heard:                               # what you hear, for anyone who can't
            text += "\n" + " ".join(dict.fromkeys(heard))
        out.append((a, b - 0.05, text))
    out.append((tl["total"], tl["duration"], "NineLives: free & open source,\nfor the kitty terminal. " + GITHUB))
    with open(path, "w", encoding="utf-8") as f:
        for n, (a, b, text) in enumerate(out, 1):
            f.write(f"{n}\n{srt_time(a)} --> {srt_time(b)}\n{text}\n\n")
    print(f"wrote {path}: {len(out)} captions")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("work")
    ap.add_argument("out", nargs="?", default="")
    ap.add_argument("--cut", default="v16", choices=sorted(CUTS), help="which Short (default v16)")
    ap.add_argument("--thumb", default="", help="a 9:16 cover PNG (1080x1920)")
    ap.add_argument("--thumb-wide", default="", help="a 16:9 cover PNG (1280x720)")
    ap.add_argument("--srt", default="", help="English captions as SubRip, timed to the on-screen ones")
    ap.add_argument("--preview", type=float, nargs="+")
    ap.add_argument("--no-music", action="store_true", help="only NineLives' sounds, no music bed")
    a = ap.parse_args()
    if not (a.out or a.thumb or a.thumb_wide or a.srt) and a.preview is None:
        ap.error("OUT.mp4 (or --preview T, --thumb, --thumb-wide, --srt)")
    global EDIT, MUSIC_UNDER
    EDIT = CUTS[a.cut]["edit"]
    MUSIC_UNDER = CUTS[a.cut].get("music_under", MUSIC_UNDER)
    render(a.work, a.out, a.thumb, a.preview, music=not a.no_music, cut=CUTS[a.cut],
           thumb_wide=a.thumb_wide, srt=a.srt)


if __name__ == "__main__":
    sys.exit(main())
