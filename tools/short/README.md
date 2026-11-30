# The NineLives YouTube Short

Vertical (1080x1920) Shorts of NineLives and Nine, its cat: captions on top, the kitty window in the
middle at 1:1 (1080x460, kitty's own font size 12: four tabs and Nine's floor under them), and below
it a close-up that follows what happens: the whole sidebar from top to floor (about 1.4x), part of it
with its pixels doubled (or tripled: the search field, Nine itself), and the search box or the
settings list while it's open (about 1.2x). Every click shows as a ring that spreads from the
pointer (two rings for a right-click), on the window and in the close-up. Recorded live from the real program in the hidden test kitty, with the
real shortcuts pressed and NineLives' own sounds mixed in where they played, over an original music
bed made with the same synth as the sounds.

Two steps, both re-runnable:

| Step | What | Writes |
| --- | --- | --- |
| `capture.sh WORK_DIR [TAKE…]` | starts the hidden test kitty (`scripts/test-kitty.sh`: display `:97`, its own socket, stubbed sounds), builds each take's made-up tabs with `scripts/record.sh`'s helpers, presses the shortcuts with `scripts/xkey.py`, drives Nine with `tests/cat_ctl.py`, moves the pointer and clicks with XTest (`glide`, `clickat`), and records the display losslessly. Refuses to start while the test kitty is in use | per take: `NAME.mkv`, `NAME.meta.json` (captions, keys, clicks, state changes, close-up boxes and the stub-logged sounds, all in seconds since the first frame, and the sidebar's cell grid), `NAME.stub.log`, `NAME.text.txt` (every window's text, and the sidebar's, cat's, menu's and tooltip's state files at the moments the take noted them, for the privacy check) |
| `compose_short.py WORK_DIR [OUT.mp4] [--cut v16\|v15] [--thumb PNG] [--thumb-wide PNG] [--srt SRT] [--no-music]` | cuts the takes together (`--cut`: which Short), draws captions, keycaps, the close-up, a ring round the pointer while it moves, one for each click, and an end card with Nine's own drawing, holds a dimmed frame over a restart's black (none of today's takes restarts), mixes the sounds over the music bed (`music.py`) and encodes | the MP4 (H.264 + AAC, 30 fps), a 9:16 cover (`--thumb`, 1080x1920: YouTube takes a custom Shorts thumbnail, 9:16 recommended), a 16:9 one (`--thumb-wide`, 1280x720, for posts), English captions timed to the on-screen ones (`--srt`), and in `WORK_DIR` the mix and its stems (`stem-sounds.wav`, `stem-music.wav`) |

```bash
W="$HOME/Videos/ninelives-short/v16/work"          # anywhere outside the repo
bash tools/short/capture.sh "$W"                   # about two minutes: search menu climb marks (or name some)
python3 tools/short/compose_short.py "$W" --preview 4 14 29 37   # a few frames as PNGs in $W
python3 tools/short/compose_short.py "$W" "$W/../ninelives_v16_short.mp4" --thumb "$W/../thumb_9x16.png" \
    --thumb-wide "$W/../thumb_16x9.png" --srt "$W/../ninelives_v16_short.en.srt"
# the first Short: capture.sh "$W1" take1 take2 take3; compose_short.py "$W1" OUT.mp4 --cut v15
```

Needs Xvfb, kitty, ffmpeg (libx264), numpy and pycairo (`python3-cairo`). Fonts: DejaVu Sans and
DejaVu Sans Mono.

## The story (v16, the default: what's new in v1.5.0–v1.6.1)
- **search** (a fresh test kitty, dark): four sessions (Claude ✳, omp π). A click on **Search tabs**,
  `mig` typed into the field (its caret and underline at 3x), **Enter** opens the search box with
  the words already in it (only *Migrate database schema* left), **Enter** again goes there.
- **menu** (dark, `cat-talk` events, Nine frozen so the clicks find it): a right-click on Nine opens
  its menu (talks, meows, eyes, size, she/he, hide, all settings); **Size: small**, a right-click
  again and **large**; a click on Nine and it talks, a word at a time (`mrrp.oga`).
- **climb** (dark, `cat-talk` off so its line comes on cue): tab 4 finishes (✓, `done.oga`, Nine
  hops); tab 3 needs you (⚠1, `needs-you.oga`), and 1.6 s later (a sound within 1.2 s of a more
  important one isn't played) `cat_ctl.py say`: the bubble opens by tab 3 and keeps still while Nine
  walks over and hops up to it (`meow.oga`); a click on **Go there**. The close-up: tab 3 to the
  floor at 2x.
- **marks** (light): a right-click on tab 2 (it needs you) shows what its marks mean (Nine is small
  in this take: kitty draws its picture over the tooltip, and a large Nine would cover the
  tooltip's last rows); a click away closes it;
  four clicks on **+** fill the list: cards with gaps between them, then, crowded, one line each with
  a gap in the sidebar's colour (Nine becomes its little face at the end of **+ New tab**).
- the end card. Each take checks that its sounds were logged (`need_sounds`); NineLives has no click
  sound, and `purr.oga` has no trigger on the sidebar's cat.

## The first Short's story (`--cut v15`)
- **take1** (a fresh test kitty): four sessions at work (Claude ✳, omp π) and Nine on the floor under
  them. The close-up moves to the last two tabs and Nine (2x) as it winks; one tab finishes (sparkle,
  ✓, Nine hops and waves, `done.oga`), the other needs you (amber pulse, `⚠1`, `needs-you.oga`): the
  close-up widens to the whole sidebar as Nine hops up its right edge to the tab, points at it and
  says so in its bubble, letter by letter with its mouth moving (`meow.oga`). Ctrl+Alt+U goes there.
  The cat's own talking is off (`cat-talk`) so its one line comes on cue (`cat_ctl.py visit`, `say`).
- **take2** (another fresh kitty, in the light theme): Nine up close (3x) while the pointer glides over
  the terminal (`cat_ctl.py curious` starts a spell, so its eyes follow now rather than on the dice);
  then it's dragged up the sidebar (`xclick.py … drag`), walks home, and a click opens its bubble
  (`mrrp.oga`).
- **take3** (dark again): Ctrl+Shift+F2 opens the settings list; **Cat is** goes to he and back to she
  (the bow on its collar goes and comes back) while the close-up watches Nine at 3x, then **Cat size**
  goes to medium, small and back to large.
- an end card with Nine waving (`config/cat/384/wave.png`) and the GitHub link.

The cat's idle moves are dice rolls. capture.sh sets `NL_TEST_CAT_DICE` (see `scripts/test-kitty.sh`):
the test kitty's copy of `tab_bar.py` gets seeded dice, and `cat_move wink` makes the cat play that
move at its next roll (within a second; it waits while another move plays), so a take shows the
same moves every time. The test kitty's cat also ignores the clock: it doesn't nap from 23:00 to
06:00, so a take recorded at night still shows its idle moves.

Captions are written in `capture.sh` (`beat "First line|second line" "Ctrl+Alt+U"`), next to the
actions they describe, and so are the close-up's boxes (`focus X Y WIDTH HEIGHT`, worked out from the
sidebar's cell grid in `sidebar.txt` and Nine's place in `cat.txt` by `full_box`, `floor_box N`, `cat_box`
and `settings_box`, so they follow the font size; `focus X Y W H 3` lets a box show at 3x). The pointer
moves with `glide X Y [SECONDS]`, which logs where it goes for the ring. The cut (`EDIT`), layout and colours are at the top of `compose_short.py`.

## The close-up and the restart
- A box shows as big as fits under the window: 2x at most unless the box asks for more (the cat's,
  3x), every pixel repeated at a whole-number zoom (crisp), smoothly scaled otherwise (a wide box); centred, or moved left so it stays clear of YouTube's buttons (x ≤ 952)
  and above its title (y ≤ 1536). With font 12 the sidebar is 310 px wide, so the whole of it
  (310x460) shows at about 1.4x, the last two tabs and the floor (310x300) at 2x and Nine (180x144)
  at 3x; the settings list (760x460) at about 1.2x. It eases 0.45 s from one box to the next.
- While kitty restarts the display is black for about 0.7 s. `compose_short.py` finds that (only
  around the take's `relaunch` events), holds the last frame before it, dimming to `HOLD_DIM`, keeps
  holding `HOLD_SETTLE` after (the new window takes a few frames to draw all of itself), then fades
  into the new window over `HOLD_FADE`. Nothing is cut, so the sounds and music stay in time.
- (A take that restarts kitty should keep the pointer on the focused pane: kitty's `focus_follows_mouse`
  would otherwise hand the focus to the pane under it as the restarted window opens.)

## How it lines up
- ffmpeg's x11grab stamps frames with the wall clock; `capture.sh` keeps the first frame's time from
  ffmpeg's `start:` line, and logs every action with `date +%s.%N`. The test kitty's `paplay` stub logs
  each sound it would have played (time of day, volume, file). Both are turned into seconds since the
  first frame in `NAME.meta.json`. A state change shows on screen within about two frames of its log
  line, and its sound is logged about 0.1 s later.
- Audio: each sound scaled by the `--volume` NineLives passed to `paplay` (taken as a linear factor
  out of 65536; the same for every sound but take3's 95 % chime), then one static gain for the whole mix
  (sounds and music) to -14 LUFS. A limiter is added only if that would push the true peak over -1.5 dBTP (the chimes'
  levels against each other stay as they are). The finished MP4 is measured again and printed.
- Music (`music.py`): original, synthesized in Python with `scripts/make-sounds.py`'s own timbres
  (marimba, glockenspiel, warm, wood) and felt-mallet attack; no samples. C major pentatonic, the
  notes the chimes use, with chords C, Am, Fmaj9 and G6sus so only the bass plays F or B; the tune
  stays at D5 and below, under the chimes. About 104 BPM, nudged so a whole number of bars ends
  where the end card starts: a two-bar intro swell, C Am F G three times (marimba eighths, a soft
  bass, tiny wooden ticks, a glockenspiel note per bar from the second time), a three-bar lead-in,
  and a rolled C major chord that rings out on the end card. Deterministic.
  `python3 tools/short/music.py OUT.wav DURATION END_CARD_AT` writes it alone.
- The bed sits 6 dB under the sounds (`MUSIC_UNDER`; 10 dB in the v16 cut, which has only four
  sounds, so their loudness over the whole cut is low) and ducks 8 dB more around each one (`DUCK`,
  a sidechain-style envelope from the logged times), so every chime stands out; the end of a render
  prints, per sound, how far it rises over the bed just before it. `--no-music` leaves the bed out.
- Quests are switched off in the test kitty (`quests-off`), so no badge pops up mid-story.

## Rules (from AGENTS.md)
Only the hidden test kitty is used: every `kitty @` goes `--to unix:@ninelives-test-kitty`, the restart
goes through `test-kitty.sh relaunch`, keys and the pointer only go to display `:97`, and sounds are
mixed into the file, never played. Only one user of the test kitty at a time (`check.sh` uses it too).
Before publishing, look at full-size frames and grep `NAME.text.txt` for user names, host names and
paths.
