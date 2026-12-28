# Commands and switches

These shell commands come from `~/.config/kitty/tips.sh` (see [Installing](Installing#prompt-tips)).
Each switch is just a file in kitty's config folder (`~/.config/kitty/`, or `$KITTY_CONFIG_DIRECTORY` for a kitty
started with one), so you can also create or delete it by hand.
`install.sh` never creates or removes them.

## The settings list
**Ctrl+Shift+F2**, the **⚙** at the top of the sidebar, or `ninelives settings` in a shell opens
NineLives' settings as a list over the current tab, one row per setting with its value on the right:
```
 NineLives settings   kitty 0.51.0 · ~/.config/kitty

 ❯ Sounds                         ‹ on ›
   Volume                ■■■■■■■■□□  80%
   Sound set                   NineLives
   The cat                         shown
   Cat size                        large
   Cat is                            she
   The cat talks                      on
   Cat sounds                         on
   Eyes follow the mouse              on
   Quests                     on · ★3/16
   Sidebar buttons                 shown
   Full commands in tab names        off
   Prompt tips                        on

   Edit kitty.conf in your editor…
```
**↑/↓** (or **j/k**) choose, **Enter**, **Space** or **←/→** change (the volume moves 5 % a step and
plays the "finished" chime at the new level), **Esc** or **q** closes; a click on a row changes it too.
The line at the bottom says what the chosen setting does. Changes apply at once: each row writes the
same file as the command below, so the sidebar, the commands and the list always agree. The last row
opens `kitty.conf` in your editor, which is what Ctrl+Shift+F2 does in plain kitty (Ctrl+Shift+F5 then
reloads it). Pressing Ctrl+Shift+F2 (or ⚙) again closes the list. In a short window the list scrolls
to keep the chosen row in view; "↑ 3 more" and "↓ 2 more" say how many rows are hidden.

## At a glance
`ninelives` prints them all at once: sounds (on/muted, volume, which set), the cat, quests (badges,
rank, next quest), the buttons, how commands are named and tips, each with the command that changes it. It also warns when kitty is still
running an older `tab_bar.py` than the installed one, which means a restart is due.

## The commands

| Command | Does | File |
| --- | --- | --- |
| `ninelives` | every setting below at a glance | |
| `ninelives settings`, **Ctrl+Shift+F2**, **⚙** | the settings list: change them with the arrow keys | |
| `ninelives cat`, **Ctrl+Alt+C**, a click on the sidebar's cat | ask the cat: what needs you, today's quest, a tip of the day (see [The cat](The-Cat#ask-the-cat)) | `cat-helper-hidden` in the state folder: what you said not to suggest again |
| `kitty-sounds` | play each sound with its meaning | |
| `kitty-sounds volume N` | tab sound volume, 5–100 % | `sounds-volume` |
| `kitty-sounds off` / `on`, **Ctrl+Alt+M** | mute / unmute | `sounds-off` |
| `kitty-sounds classic` / `ninelives` | desktop sounds / NineLives sounds | `sounds-classic` |
| `kitty-buttons` / `off` / `on` | explain / hide / show the sidebar's search field and buttons and the × on the current tab | `buttons-off` |
| `kitty-cat` / `off` / `on` | explain / hide / show the cat | `cat-off` |
| `kitty-cat size large` / `medium` / `small` | how big the cat is: as big as the floating cat (128 px), 104 px, 80 px; the floating cat follows it too | `cat-size` (medium, small; missing: large) |
| `kitty-cat gender she` / `he` | Nine's gender (`female` / `male` work too): she wears a little pink bow on her collar, he a plain collar; the floating cat follows it too | `cat-gender` (he; missing: she) |
| `kitty-cat talk on` / `events` / `off` | how much the cat says by itself: all (news and tips), only news about your tabs, nothing (only when clicked) | `cat-talk` |
| `kitty-cat sounds on` / `off` | the cat's meows (on by default; the sounds' mute and volume apply too) | `cat-sounds-off` |
| `kitty-cat eyes on` / `off` | now and then the cat's eyes follow the mouse pointer a few seconds (on by default) | `cat-eyes-off` |
| `kitty-voice` / `on` / `off` | explain, and show what records and writes / turn [voice input](Voice-Input) on / off | `voice-on` (there: on); `voice-command` is your own speech command, `voice-language` the language you talk in |
| `kitty-away` / `on` / `off` / `help` | [what your tabs did while you were away](While-You-Were-Away) (`--since 2h`: the last two hours) / keep the history it needs / stop and delete it / explain | `history-on` (there: on) |
| `kitty-commands` / `full` / `short` | explain / whole command lines / program and subcommand only, in tab names (see [The sidebar](The-Sidebar#commands-in-tab-names)) | `full-commands` (there: whole lines) |
| `kitty-quests` / `off` / `on` | list / hide / show quests | `quests-off` |
| `kitty-tips` / `all` / `off` / `on` | one tip / every tip / prompt tips off / on | `tips-off` |

Changes show up within a moment; nothing needs a restart.

## Environment
| Variable | Does |
| --- | --- |
| `NINELIVES_STATE` | where quest progress lives, and what the cat shouldn't suggest again (default `~/.local/state/ninelives`) |
| `NINELIVES_QUIET` | set: no desktop notifications (the dev and test kittys use it) |
| `KITTY_CONFIG_DIRECTORY` | where `install.sh` installs (default `~/.config/kitty`) |
| `NL_KEEP_BACKUPS` | how many backups of each file `install.sh` keeps (default 3, or `all`) |
| `XDG_CACHE_HOME` | the restart's log and session file go to `$XDG_CACHE_HOME/ninelives` (default `~/.cache/ninelives`) |
| `NL_KITTY_SOCKET` | point `kitty-relaunch.sh` at one kitty's socket and keep your environment (for the test kitty; normally it picks the kitty it runs in) |
| `NL_TEST_DIR`, `NL_TEST_DISPLAY` | folder and X display for `scripts/test-kitty.sh` |
| `NL_DEV_DIR` | folder for `scripts/dev-kitty.sh` (default `~/.cache/ninelives-dev`) |
| `WIKI_URL`, `WIKI_REMOTE`, `WIKI_BRANCH` | where `scripts/publish-wiki.sh` publishes (default: the `origin` remote's wiki, on its default branch) |
