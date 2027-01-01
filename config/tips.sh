# tips.sh — shows one kitty tip when a new shell starts in kitty (sourced from ~/.bashrc, or ~/.zshrc:
# it works in bash, 3.2 included, and zsh): half the time your next quest (from tab_bar.py), otherwise
# a random tip. Part of NineLives.
# Turn off: kitty-tips off   Show one now: kitty-tips   Quests and badges: kitty-quests
# Hear the sounds: kitty-sounds   (volume N / classic / ninelives / off / on)
_kitty_tips=(
  "Ctrl+Alt+→ splits this tab side by side; Ctrl+Alt+↓ splits top/bottom"
  "Ctrl+Alt+Z zooms the current pane to full size (press again to go back)"
  "Point the mouse at a pane to focus it, or move with Ctrl+Alt+arrows"
  "Drag a tab in the sidebar to reorder it; a line shows where it lands"
  "Middle-click a tab to close it; Ctrl+Shift+R renames the current tab"
  "Alt+1 … Alt+9 jumps straight to that tab"
  "Ctrl+Shift+Space searches your tabs by name or folder; Enter goes there"
  "Type in Search tabs at the top of the sidebar; Enter shows the matches"
  "Right-click a tab in the sidebar for its whole folder and what its marks mean"
  "Right-click a tab and click a dot to give it a colour (○ takes it off)"
  "kitty-away on: after a break, kitty-away says what your tabs did"
  "Right-click the cat for its menu: talk, meows, size, she or he"
  "Ctrl+Alt+U jumps to the tab waiting for you (press again for the next one)"
  "A git branch other than main shows after the folder: code/api ⌥ fix-parser"
  "Ctrl+Shift+T opens a new tab in the folder you're in"
  "Ctrl+Shift+Z / X jumps to the previous / next command you ran"
  "Ctrl+Shift+G shows just the last command's output, easy to search"
  "Ctrl+Shift+H opens the whole scrollback in a pager (/ to search, q to quit)"
  "Ctrl+Shift+E lets you open any link on screen by typing its hint letter"
  "Ctrl+Shift+P then F types a file path from the screen for you"
  "Ctrl+Shift+U lets you type any emoji or symbol by name"
  "Ctrl+Shift+= / - changes the text size; Ctrl+Shift+Backspace resets it"
  "Ctrl+Shift+A then M / L makes the window more / less see-through (1 = solid)"
  "kitten icat picture.png shows an image right here in the terminal"
  "kitten diff file1 file2 shows a side-by-side, colored diff"
  "kitten themes lets you browse and preview color themes"
  "On a tab: ◐ working, ✓ finished, an amber ⚠ block waiting for you"
  "The 3m or 1h05 on a tab: how long it has been working, waiting or done"
  "Select text with the mouse to copy it; right-click pastes"
  "Ctrl+Alt+M mutes the tab sounds; kitty-sounds plays each so you know them"
  "Tab sounds: notes up = finished, a rising \"mrrp?\" = needs you, down = error"
  "A job of 15 s+ in another tab sends a desktop notification when it's done"
  "F1 shows every shortcut; kitty-tips off hides this tip line"
  "kitty-quests lists the quests: use a shortcut once to earn its badge"
  "Ctrl+Shift+F2 (or ⚙ in the sidebar) opens the NineLives settings"
  "ninelives shows your settings at a glance; ninelives settings changes them"
  "Click the cat in the sidebar: what needs you, then a tip (kitty-cat explains)"
  "Drag the cat somewhere else in the sidebar; it walks home later"
  "kitty-cat talk events: only news about your tabs; talk off: only when clicked"
  "Cat too big? kitty-cat size medium (or small), or Cat size in Ctrl+Shift+F2"
  "Ctrl+Alt+C (or the cat at the end of + New tab) asks the cat what needs you"
  "Sounds too loud? kitty-sounds volume 40 turns the tab sounds down (5-100)"
  "A tab you're looking at doesn't chime when it's done: you can see it"
  "A tab shows just its program (git push); kitty-commands full adds the rest"
)
_nl_state="${NINELIVES_STATE:-$HOME/.local/state/ninelives}"
# macOS (new, not yet tried on a real Mac): afplay plays the .wav copies install.sh makes
_nl_mac=""; case "${OSTYPE:-}" in darwin*) _nl_mac=1;; esac
[ -n "$_nl_mac" ] && _kitty_tips+=("On a Mac, Alt is Option: Ctrl+Option+→ splits, Option+1 goes to tab 1")
_nl_play() {  # _nl_play VOLUME FILE: VOLUME on paplay's scale (65536 = full); afplay's is that cubed
  if [ -n "$_nl_mac" ]; then afplay -v "$(awk -v v="$1" 'BEGIN { printf "%.8f", (v / 65536) ^ 3 }')" "$2" 2>/dev/null
  else paplay --volume="$1" "$2" 2>/dev/null; fi
}
_nl_conf="${KITTY_CONFIG_DIRECTORY:-${XDG_CONFIG_HOME:-$HOME/.config}/kitty}"   # this kitty's config folder (switch files live here)
_nl_cat_gender() {  # she or he: the cat-gender file (he or male; else she), as nine.py's cat_gender
  case "$(cat "$_nl_conf"/cat-gender 2>/dev/null | tr 'A-Z' 'a-z' | tr -d '[:space:]')" in he|male) echo he;; *) echo she;; esac
}
kitty-tips() {
  case "${1:-}" in
    off) touch "$_nl_conf"/tips-off && echo "kitty tips off (kitty-tips on to bring them back)";;
    on)  rm -f "$_nl_conf"/tips-off && echo "kitty tips on";;
    all) printf '  • %s\n' "${_kitty_tips[@]}";;
    *)   local q=""
         if [ ! -e "$_nl_conf"/quests-off ] && (( RANDOM % 2 )) && [ -s "$_nl_state/next-quest" ]; then
           IFS= read -r q < "$_nl_state/next-quest"
         fi
         if [ -n "$q" ]; then
           printf '\e[37m🎯 kitty quest: %s  (kitty-quests = all)\e[0m\n' "$q"
         else
           # (a slice counts from 0 in bash and zsh alike; zsh's [i] counts from 1. The $((…)): zsh would
           # read :RANDOM as a modifier)
           printf '\e[37m💡 kitty tip: %s  (F1 = all shortcuts)\e[0m\n' "${_kitty_tips[@]:$((RANDOM % ${#_kitty_tips[@]})):1}"
         fi;;
  esac
}
kitty-sounds() {
  local k="$_nl_conf"
  case "${1:-}" in
    off) touch "$k/sounds-off" && echo "sounds off (kitty-sounds on, or Ctrl+Alt+M)";;
    on)  rm -f "$k/sounds-off" && echo "sounds on";;
    classic)   touch "$k/sounds-classic" && echo "using the desktop's standard sounds (kitty-sounds ninelives switches back)";;
    ninelives) rm -f "$k/sounds-classic" && echo "using the NineLives sounds";;
    volume)
      # (a case pattern, not =~: zsh's =~ needs its regex module)
      if case "${2:-}" in ""|*[!0-9]*) false;; esac && (( $2 >= 5 && $2 <= 100 )); then
        echo "$2" > "$k/sounds-volume" && echo "tab sounds at $2% (kitty-sounds plays them at that volume)"
      else
        echo "tab sounds at $(cat "$k/sounds-volume" 2>/dev/null || echo 100)%   change: kitty-sounds volume 5-100"
      fi;;
    ""|play)
      local d=/usr/share/sounds/freedesktop/stereo ext=oga row name classic what f
      [ -n "$_nl_mac" ] && d=/System/Library/Sounds && ext=aiff
      local vol=$(( 40000 * $(cat "$k/sounds-volume" 2>/dev/null || echo 100) / 100 ))
      [ -e "$k/sounds-off" ] && echo "(sounds are muted in the tabs: kitty-sounds on, or Ctrl+Alt+M)"
      for row in "done:complete:finished, two notes up" \
                 "done-2:complete:another tab finished soon after: a step higher (then done-3)" \
                 "needs-you:window-question:waiting for you, a rising mrrp? (the loudest)" \
                 "error:dialog-error:something failed, two low notes down" \
                 "badge:complete:you earned a badge" "rank:complete:a new rank" \
                 "drop:-:a dragged tab landed"; do
        IFS=: read -r name classic what <<< "$row"
        f="$k/sounds/$name.oga"
        if [ -n "$_nl_mac" ]; then                 # macOS's own alert sounds for classic
          f="$k/sounds/$name.wav"
          case $classic in complete) classic=Glass;; window-question) classic=Ping;; dialog-error) classic=Basso;; esac
        fi
        if [ -e "$k/sounds-classic" ] || [ ! -e "$f" ]; then f="$d/$classic.$ext"; fi
        printf '  \e[1m%-10s\e[0m %s\n' "$name" "$what"
        [ -e "$f" ] && _nl_play "$vol" "$f"
        sleep 0.5
      done
      echo "kitty-sounds volume 5-100: quieter or louder   classic: the desktop's sounds   off: silence";;
    *) echo "usage: kitty-sounds [play | volume N | classic | ninelives | off | on]";;
  esac
}
kitty-cat() {
  case "${1:-} ${2:-}" in
    "off "*) touch "$_nl_conf"/cat-off && echo "the cat is hiding (kitty-cat on brings it back)";;
    "on "*)  rm -f "$_nl_conf"/cat-off && echo "=^.^=  the cat is back";;
    "talk on")     rm -f "$_nl_conf"/cat-talk && echo "the cat speaks up now and then (briefly; never while you type)";;
    "talk events") echo events > "$_nl_conf"/cat-talk && echo "the cat speaks up only about your tabs and badges (no tips)";;
    "talk off")    echo off > "$_nl_conf"/cat-talk && echo "the cat only talks when you click it";;
    "sounds off")  touch "$_nl_conf"/cat-sounds-off && echo "the cat is quiet (no meows; the tab sounds stay)";;
    "sounds on")   rm -f "$_nl_conf"/cat-sounds-off && echo "the cat meows again (soft, with the other sounds)";;
    "eyes off")    touch "$_nl_conf"/cat-eyes-off && echo "the cat's eyes look ahead (not at the mouse)";;
    "eyes on")     rm -f "$_nl_conf"/cat-eyes-off && echo "the cat's eyes follow the mouse again";;
    "size large")  rm -f "$_nl_conf"/cat-size && echo "the cat is large (as big as the floating cat)";;
    "size medium"|"size small") echo "$2" > "$_nl_conf"/cat-size && echo "the cat is $2 now";;
    "gender she"|"gender female") rm -f "$_nl_conf"/cat-gender && echo "Nine is a she (a little bow on her collar)";;
    "gender he"|"gender male")    echo he > "$_nl_conf"/cat-gender && echo "Nine is a he (a plain collar)";;
    "talk "*|"sounds "*|"size "*|"eyes "*|"gender "*) echo "usage: kitty-cat talk on|events|off   kitty-cat sounds on|off   kitty-cat eyes on|off   kitty-cat size large|medium|small   kitty-cat gender she|he";;
    *)   printf '%s\n' "Nine, the cat in the sidebar, sits under your tabs and watches them for you:" \
           "  it walks up to a tab that needs you (or just finished) and points at it" \
           "  it hops when a tab finishes, looks startled when one starts waiting, naps at night" \
           "  click it: what needs you, today's quest, a tip, a joke (Go / Next / ×); drag it about" \
           "  now and then it says something by itself, briefly, with a soft meow" \
           "  now and then its eyes follow your mouse pointer a few seconds, like a cat's" \
           "With no room for it (a full sidebar), it sits small at the end of \"+ New tab\", or its face:" \
           "  =O.O= !  a tab needs you   =^ω^= ♪  finished   =>.<=  failed   =-.-= zZ  napping" \
           "kitty-cat off | on                 hide it, or bring it back (Ctrl+Alt+C still calls it)" \
           "kitty-cat talk on | events | off   how much it says by itself (now: $(cat "$_nl_conf"/cat-talk 2>/dev/null || echo on))" \
           "kitty-cat sounds on | off          its meows (now: $([ -e "$_nl_conf"/cat-sounds-off ] && echo off || echo on))" \
           "kitty-cat eyes on | off            its eyes follow the mouse (now: $([ -e "$_nl_conf"/cat-eyes-off ] && echo off || echo on))" \
           "kitty-cat size large | medium | small   how big it is (now: $(cat "$_nl_conf"/cat-size 2>/dev/null || echo large))" \
           "kitty-cat gender she | he          she wears a bow on her collar (now: $(_nl_cat_gender))";;
  esac
}
kitty-buttons() {
  case "${1:-}" in
    off) touch "$_nl_conf"/buttons-off && echo "sidebar buttons hidden: no search row, no × (kitty-buttons on brings them back)";;
    on)  rm -f "$_nl_conf"/buttons-off && echo "sidebar buttons on";;
    *)   printf '%s\n' "The sidebar's buttons:" \
           "  Search tabs      the field: click it and type, Enter searches your tabs (or Ctrl+Shift+Space)" \
           "  ⚠2               shown while tabs wait for you (2 = how many): click to go there (Ctrl+Alt+U)" \
           "  ●                talk instead of typing, with voice input on (Ctrl+Alt+V; kitty-voice)" \
           "  ⚙                the NineLives settings (or Ctrl+Shift+F2)" \
           "  +                a new tab in this folder" \
           "  ×                on the tab you're on: close it" \
           "kitty-buttons off hides them, kitty-buttons on brings them back.";;
  esac
}
kitty-voice() {
  case "${1:-}" in
    on)  touch "$_nl_conf"/voice-on || return 1
         echo "voice input on: Ctrl+Alt+V (or ● in the sidebar), talk, then the same again"
         python3 "$_nl_conf/voice.py" status | sed 1d;;
    off) rm -f "$_nl_conf"/voice-on && echo "voice input off: Ctrl+Alt+V only says so, the ● is gone" \
           && echo "(if it was listening, it still is: Ctrl+Alt+V ends that one, and its words are still written)";;
    *)   printf '%s\n' "Talk instead of typing, to Claude, omp or any tab:" \
           "  Ctrl+Alt+V (or ● in the sidebar)   start listening; the same again stops (2 minutes at most)" \
           "  Your words appear in the tab you started in. Nothing is sent until you press Enter." \
           "The recording stays on this computer and is deleted once the words are written." \
           "A speech program on this computer does the writing: whisper.cpp's whisper-cli and a model" \
           "(ggml-*.bin) in ${XDG_DATA_HOME:-$HOME/.local/share}/ninelives/voice, or your own command" \
           "in $_nl_conf/voice-command ({file} is the recording)." \
           "kitty-voice on turns it on, kitty-voice off turns it off. Now:"
         python3 "$_nl_conf/voice.py" status | sed 's/^/  /';;
  esac
}
kitty-away() {
  local away="${XDG_DATA_HOME:-$HOME/.local/share}/ninelives/away/ninelives-away"
  case "${1:-}" in
    on)  touch "$_nl_conf"/history-on || return 1
         echo "tab history on: after a break of 10 minutes or more, kitty-away says what your tabs did"
         [ -x "$away" ] || echo "One more step, the report itself: bash scripts/build-away.sh in the NineLives folder (needs Blood)";;
    off) rm -f "$_nl_conf"/history-on "$_nl_state"/history.{tsv,tmp,seen,alive} && echo "tab history off, and what it had noted is deleted";;
    help|-h|--help) printf '%s\n' "What your tabs did while you were away: finished, failed, waited for you." \
           "  kitty-away              your last break of 10 minutes or more" \
           "  kitty-away --since 2h   the last two hours" \
           "  kitty-away --no-guard   without HOL Guard's line" \
           "With HOL Guard installed it also counts what Guard allowed, held for your OK or blocked." \
           "kitty-away on keeps the history it needs (on this computer, tab names only)," \
           "kitty-away off stops and deletes it. Now: $([ -e "$_nl_conf/history-on" ] && echo on || echo off)";;
    *)   if [ $# -eq 0 ] && [ ! -e "$_nl_state/history.tsv" ]; then   # nothing to read yet: say why
           if [ -e "$_nl_conf/history-on" ]; then echo "Tab history is on, and nothing is noted yet: it starts when a tab finishes, fails or waits for you."
           else echo "Tab history is off. Turn it on with: kitty-away on" >&2; return 1; fi
         elif [ -x "$away" ]; then NINELIVES_STATE="$_nl_state" "$away" "$@"
         else echo "The report isn't built yet: bash scripts/build-away.sh in the NineLives folder (needs Blood)" >&2; return 1; fi;;
  esac
}
kitty-commands() {
  case "${1:-}" in
    full|on)   touch "$_nl_conf"/full-commands && echo "tab names show whole command lines, arguments too (kitty-commands short hides them again)";;
    short|off) rm -f "$_nl_conf"/full-commands && echo "tab names show a command's program and subcommand only";;
    *)   printf '%s\n' "While a command runs, its tab is named after it. A command line can hold a password" \
           "or a token, so the sidebar and the search box show only the program and its subcommand:" \
           "  cd app && npm run build -- --token=…   →   npm run build" \
           "  git push origin main                  →   git push" \
           "  sudo -u db psql -c \"…\"                →   psql" \
           "  python3 scripts/check.py --key …      →   python3 check.py (a script's name shows)" \
           "Names that agents set (✳ Fix the login bug) and names you give a tab (Ctrl+Shift+R) stay." \
           "Now: $([ -e "$_nl_conf"/full-commands ] && echo "whole command lines" || echo "program and subcommand")." \
           "kitty-commands full shows whole command lines, kitty-commands short goes back." \
           "(kitty's own window title, in the taskbar and Alt+Tab, and its \"command finished\"" \
           " notification still show the whole line.)";;
  esac
}
_nl_quest_list() {  # print quests.txt, wrapping each description under itself to fit the window
  local cols=${COLUMNS:-$(tput cols 2>/dev/null || echo 80)} line pre style desc vis ind w part first
  while IFS= read -r line; do
    if [[ $line != *$'\x1f'* ]]; then printf '%s\n' "$line"; continue; fi
    IFS=$'\x1f' read -r pre style desc <<< "$line"
    vis=$(sed $'s/\e\\[[0-9;]*m//g' <<< "$pre"); ind=${#vis}; w=$((cols - ind - 1)); ((w < 20)) && w=20
    first=1
    while IFS= read -r part; do
      if ((first)); then printf '%s%s%s\e[0m\n' "$pre" "$style" "$part"; first=0
      else printf '%*s%s%s\e[0m\n' "$ind" "" "$style" "$part"; fi
    done < <(fold -s -w "$w" <<< "$desc")
  done < "$_nl_state/quests.txt"
}
kitty-quests() {
  case "${1:-}" in
    off) touch "$_nl_conf"/quests-off && echo "quests hidden (kitty-quests on brings them back; badges are kept)";;
    on)  rm -f "$_nl_conf"/quests-off && echo "quests on";;
    *)   if [ -r "$_nl_state/quests.txt" ]; then _nl_quest_list
         else echo "No quests yet: they start after kitty restarts with the NineLives tab_bar.py."; fi;;
  esac
}
ninelives() {  # every NineLives switch at a glance, and the command that changes it
  # ninelives settings: the settings list to change them in (Ctrl+Shift+F2 or ⚙ in the sidebar)
  # ninelives cat: the helper cat (Ctrl+Alt+C, or click the cat at the end of "+ New tab")
  case "${1:-}" in
    settings|set) python3 "$_nl_conf/settings.py"; return;;
    cat) python3 "$_nl_conf/cat-helper.py"; return;;
    "") ;;
    *) echo "usage: ninelives [settings | cat]"; return 2;;
  esac
  local c="$_nl_conf" B=$'\e[1m' D=$'\e[37m' R=$'\e[0m' n=0 rank next="" vol snd
  _nl_row() { local pad=$((48 - ${#2})); ((pad < 1)) && pad=1   # pad by characters: ★ is 3 bytes
          printf '  %-8s %s%*s%s%s%s\n' "$1" "$2" "$pad" "" "$D" "$3" "$R"; }
  [ -r "$_nl_state/badges" ] && n=$(grep -c . "$_nl_state/badges")
  # ranks as in tab_bar.py: Kitten 0, House Cat 4, Alley Cat 9, Nine Lives 16 (all)
  if ((n >= 16)); then rank="Nine Lives"; elif ((n >= 9)); then rank="Alley Cat"
  elif ((n >= 4)); then rank="House Cat"; else rank="Kitten"; fi
  [ -s "$_nl_state/next-quest" ] && IFS= read -r next < "$_nl_state/next-quest"
  vol=$(cat "$c/sounds-volume" 2>/dev/null || echo 100)
  if [ -e "$c/sounds-off" ]; then snd="muted"; else snd="on, ${vol}%"; fi
  [ -e "$c/sounds-classic" ] && snd="$snd, desktop sounds" || snd="$snd, NineLives sounds"
  local shown="$c"; case $c in "$HOME"/*) shown="~${c#"$HOME"}";; esac
  printf '%sNineLives%s  %skitty %s · config %s%s\n' "$B" "$R" "$D" \
    "$(kitty --version 2>/dev/null | cut -d' ' -f2)" "$shown" "$R"
  _nl_row sounds "$snd" "kitty-sounds [volume N|off|on|classic]"
  _nl_row cat "$([ -e "$c/cat-off" ] && echo hidden || echo "shown, $(cat "$c/cat-size" 2>/dev/null || echo large), $(_nl_cat_gender), talk $(cat "$c/cat-talk" 2>/dev/null || echo on), sounds $([ -e "$c/cat-sounds-off" ] && echo off || echo on), eyes $([ -e "$c/cat-eyes-off" ] && echo off || echo on)")" "kitty-cat [off|on|size …|gender …|talk …|sounds …|eyes …]"
  if [ -e "$c/quests-off" ]; then _nl_row quests "hidden (badges kept: $n/16)" "kitty-quests on"
  else local m=0
       [ -r "$_nl_state/uses" ] && m=$(awk -F'\t' '$2 >= 10' "$_nl_state/uses" | grep -c .)
       _nl_row quests "★$n/16, $rank$( ((m)) && echo ", ✪$m mastered")" "kitty-quests [off]"
       [ -n "$next" ] && printf '  %-8s %s\n' "" "${D}next: $next$R"; fi
  _nl_row buttons "$([ -e "$c/buttons-off" ] && echo hidden || echo shown)" "kitty-buttons [off|on]"
  _nl_row voice "$([ -e "$c/voice-on" ] && echo "on: Ctrl+Alt+V" || echo off)" "kitty-voice [on|off]"
  _nl_row history "$([ -e "$c/history-on" ] && echo on || echo off)" "kitty-away [on|off]"
  _nl_row commands "$([ -e "$c/full-commands" ] && echo "whole command lines" || echo "program + subcommand")" "kitty-commands [full|short]"
  _nl_row tips "$([ -e "$c/tips-off" ] && echo off || echo on)" "kitty-tips [all|off|on]"
  # is kitty running the installed tab_bar.py? (it keeps the first-loaded one until a restart)
  local running="" installed=""
  [ -s "$_nl_state/tab_bar.running" ] && IFS= read -r running < "$_nl_state/tab_bar.running"
  # (SHA-256, as tab_bar.py writes it; macOS has shasum -a 256 instead of sha256sum)
  [ -r "$c/tab_bar.py" ] && installed=$({ sha256sum "$c/tab_bar.py" 2>/dev/null || shasum -a 256 "$c/tab_bar.py" 2>/dev/null; } | cut -d' ' -f1)
  if [ -n "$running" ] && [ -n "$installed" ] && [ "$running" != "$installed" ]; then
    printf '  %s!%s %skitty is running an older tab_bar.py: restart kitty to load the installed one%s\n' \
      $'\e[33m' "$R" "$B" "$R"
    printf '    %s(bash scripts/kitty-relaunch.sh --when-idle keeps every tab)%s\n' "$D" "$R"
  fi
  printf '  %sChange them in a list: ninelives settings (or Ctrl+Shift+F2) · F1: every shortcut · ninelives cat: ask the cat%s\n' "$D" "$R"
}
# one tip per new shell (sourced twice, e.g. by the dev kitty's rcfile, it stays quiet the 2nd time)
[ -e "$_nl_conf"/tips-off ] || [ -n "${_NL_TIP_SHOWN:-}" ] || { kitty-tips; _NL_TIP_SHOWN=1; }
