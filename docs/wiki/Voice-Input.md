# Voice input

Talk instead of typing, to Claude, omp or any other tab.

1. Press **Ctrl+Alt+V**, or click **●** at the top of the sidebar.
2. Talk. The sidebar says *Listening…* and the button is a **■**.
3. Press it again. The sidebar says *Writing…*, then your words are in the tab you started in, even if
   you've gone to another tab meanwhile.

Read them, change them if you like, and press **Enter** yourself: NineLives never does.

## Turning it on
It's off until you turn it on: `kitty-voice on`, or **Voice input** in the settings
(**Ctrl+Shift+F2**). `kitty-voice off` turns it off again (a recording that's already
running goes on: press **Ctrl+Alt+V** to end it), and `kitty-voice` shows what is set up.

It needs two programs on your computer:

- **A recorder.** Linux desktops usually have one (`pw-record`, `parecord` or `arecord`). On macOS,
  install SoX (`brew install sox`); macOS then asks whether kitty may use the microphone. Voice input
  hasn't been tried on a real Mac yet.
- **A speech program.** NineLives doesn't come with one and never downloads one. Either:
  - [whisper.cpp](https://github.com/ggml-org/whisper.cpp): put a model (`ggml-*.bin`) in
    `~/.local/share/ninelives/voice` (or `$XDG_DATA_HOME/ninelives/voice`, if you set that), and
    `whisper-cli` there too or on your `PATH`. With several models, the file with the newest
    modification date is used (a copy can keep an old one: `touch` it). It listens for your desktop's language; to talk in another
    one, write its two letters (`de`, `fr`…) in the file `voice-language` in kitty's config folder, or
    `auto` for any language (slower).
  - or any command that prints the words in a sound file. Write it in the file `voice-command` in
    kitty's config folder, for example `my-speech-tool --quiet {file}`; `{file}` becomes the recording
    (a 16 kHz mono WAV).

It listens to your default microphone, the one chosen in your desktop's sound settings.

## Privacy
- The microphone is open only between the two presses, and for two minutes at most.
- The recording goes into a folder only you can open (in memory, not on the disk, on most Linux
  desktops) and is deleted as soon as the words are written, or if anything goes wrong. If voice
  input itself is killed (a crash, a full memory), the next press of Ctrl+Alt+V deletes what was left.
- With the sidebar's buttons hidden (`kitty-buttons off`) nothing on screen shows ■ while it listens.
- NineLives sends nothing anywhere, and your words are never logged. whisper.cpp works on your computer
  too. A `voice-command` of your own does whatever that program does.
- Your words arrive as one line with control characters taken out, so talking can't press Enter or any
  other key.
- NineLives' own panels (the settings, the search box, the F1 sheet, the cat's helper) read single
  keys, so there your words would act as key presses. Voice input doesn't start in one: close the panel first.

## A button on your desk
Any key or button that can send **Ctrl+Alt+V** to kitty works: once to start, once to stop.

## When it doesn't work
A notification says what went wrong. *I didn't hear anything* usually means another microphone is the
default one, or it's muted. *Close this panel first* means a NineLives panel was open in that tab.
*The speech program isn't installed* names the program your `voice-command` asks for.
