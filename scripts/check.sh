#!/usr/bin/env bash
# check.sh — run every NineLives check before committing. Touches nothing outside a temp folder.
#   bash scripts/check.sh          everything (the last step needs Xvfb, ffmpeg and kitty)
#   bash scripts/check.sh --quick  skip the test-kitty step
# Steps: syntax · odd things (hidden characters, binaries, run permissions, imports, sudo, unpinned
# actions) · unit tests (tests/, no kitty needed) · install + kitty's config check · sound files
# and loudness · wiki/README links · tab_bar.py's process lookups against real processes (kitty's own
# Python, both its Linux and its macOS branch) · a hidden test kitty (no errors, the right sounds, a
# working cat) · upgrade in place (the last release, still running, under this install; then its
# restart). macOS: scripts/check-macos.sh.
set -uo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"
QUICK=0; [ "${1:-}" = --quick ] && QUICK=1
TMP="$(mktemp -d)"
# stop the test kitty first: its pid files live in $TMP
trap '[ -n "${NL_STARTED:-}" ] && bash scripts/test-kitty.sh stop; rm -rf "$TMP"' EXIT
fails=0
ok()   { printf '  \e[32mok\e[0m    %s\n' "$1"; }
fail() { printf '  \e[31mFAIL\e[0m  %s\n' "$1"; fails=$((fails + 1)); }
skip() { printf '  \e[2mskip  %s\e[0m\n' "$1"; }

echo "Syntax"
if out="$(PYTHONDONTWRITEBYTECODE=1 python3 - <<'EOF' 2>&1
import ast, sys
for f in ("config/tab_bar.py", "config/tab-finder.py", "config/settings.py", "config/command_title.py", "config/cat-helper.py", "scripts/make-sounds.py", "scripts/make-cat.py", "scripts/vmouse.py", "tests/live_agent_lookup.py", "tools/cat-mcp/server.py"):
    ast.parse(open(f, encoding="utf-8").read(), f)
EOF
)"; then ok "python parses"; else fail "python: $out"; fi
bad=""; for f in config/*.sh scripts/*.sh; do bash -n "$f" 2>/dev/null || bad="$bad $f"; done
[ -z "$bad" ] && ok "shell scripts parse" || fail "shell syntax:$bad"

echo "Odd things (a pull request shouldn't slip these in)"
# Read from what git has staged (the index and its blobs), so a working copy that differs can't hide
# anything, and NUL-separated, so odd names come through as they are. Each failure lists the files and
# the fix (paths shell-quoted). The guard files (this script, the workflows, AGENTS.md, ...) are
# watched by the Tripwire (.github/workflows/tripwire.yml), so a PR can't switch these off unseen.
if git -C "$REPO" rev-parse --git-dir >/dev/null 2>&1; then
  out="$(PYTHONDONTWRITEBYTECODE=1 python3 - "$REPO" <<'EOF' 2>&1
import ast, re, shlex, subprocess, sys
repo = sys.argv[1]
def emit(kind, text):        # one line per message, for the bash loop below
    print(f"{kind}\t" + text.replace("\n", "\\n").replace("\t", " "))
def report(name, hits, fix):
    if not hits:
        return emit("ok", name)
    emit("fail", f"{name} ({fix}):")
    for h in hits[:20]:
        emit("detail", h)
    if len(hits) > 20:
        emit("detail", f"... and {len(hits) - 20} more")
def q(path):                 # shell-quoted, on one line: control characters as $'\\x09' escapes
    if not any(ord(c) < 32 or ord(c) == 127 for c in path):
        return shlex.quote(path)
    out = "".join(c if 32 <= ord(c) < 127 and c not in "'\\" else "\\x%02x" % ord(c) if ord(c) < 128
                  else c for c in path)
    return "$'" + out + "'"

files, blob = [], {}         # [(mode, path)], path -> staged sha
for entry in subprocess.run(["git", "-C", repo, "ls-files", "-s", "-z"], capture_output=True, check=True).stdout.split(b"\0"):
    if entry:
        meta, path = entry.decode("utf-8", "surrogateescape").split("\t", 1)
        mode, sha = meta.split()[:2]
        files.append((mode, path))
        blob[path] = sha
# every staged blob in one go (symlinks are read as their target; submodules have none)
want = [blob[f] for mode, f in files if mode != "160000"]
raw = subprocess.run(["git", "-C", repo, "cat-file", "--batch"], input="".join(s + "\n" for s in want).encode(),
                     capture_output=True, check=True).stdout
content, i = {}, 0
for sha in want:
    nl = raw.index(b"\n", i)
    head = raw[i:nl].split()
    if len(head) == 3:
        size = int(head[2])
        content[sha] = raw[nl + 1:nl + 1 + size]
        i = nl + 1 + size + 1
    else:
        content[sha] = b""
        i = nl + 1
def data(f):
    return content.get(blob[f], b"")
def is_binary(b):            # a NUL anywhere, or not UTF-8 text
    if b"\0" in b:
        return True
    try:
        b.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False
regular = [(m, f) for m, f in files if m in ("100644", "100755")]
text = {f: data(f).decode("utf-8") for m, f in regular if not is_binary(data(f))}

# 1. Invisible and right-to-left control characters can make code read differently than it runs
#    ("Trojan Source"); and a symlink or a submodule can point a reader somewhere else.
hidden = re.compile("[\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")
hits = []
for f, t in text.items():
    for n, line in enumerate(t.splitlines(), 1):
        m = hidden.search(line)
        if m:
            hits.append(f"{f}:{n}: U+{ord(m.group()):04X}")
report("no invisible or right-to-left control characters", hits, "delete them; type the text plainly")
report("no symlinks or submodules", [f"{f} ({'symlink' if m == '120000' else 'submodule'})" for m, f in files
                                     if m in ("120000", "160000")], "commit the real file instead")

# 2. Binary files live only where NineLives keeps them: the sounds, the cat's frames and the docs'
#    pictures. Nothing over 2 MB (the biggest file is a docs gif of about 300 KB). An exception for one
#    path goes in BIG_OK, with the reason, after a maintainer has looked.
binary_ok = re.compile(r"^(config/sounds/[^/]+\.oga|config/cat/(he/)?(96|192|384)/[^/]+\.png"
                       r"|docs/images/(steps/)?[^/]+\.png|docs/images/gifs/[^/]+\.gif)$")
BIG_OK = {}
report("binary files only where NineLives keeps them (sounds, the cat's frames, docs pictures)",
       [f for m, f in regular if f not in text and not binary_ok.match(f)],
       "keep binaries out of the repo; text files must be UTF-8")
report("no file over 2 MB", [f"{f} ({len(data(f)) // 1024} KB)" for m, f in regular
                             if len(data(f)) > BIG_OK.get(f, 2 * 1024 * 1024)], "shrink it or leave it out")

# 3. Run permission both ways: a script (#!) is executable (100755), and only scripts are.
#    (The fix stages each file as it is now, so commit or stash other edits to them first.)
noexec = [f for m, f in files if m == "100644" and data(f)[:2] == b"#!"]
report("scripts (#!) keep their run permission", noexec,
       "git update-index --chmod=+x " + " ".join(q(f) for f in noexec) + "; it stages each file as it is now")
onlyexec = [f for m, f in files if m == "100755" and data(f)[:2] != b"#!"]
report("only scripts (#!) are executable", onlyexec,
       "git update-index --chmod=-x " + " ".join(q(f) for f in onlyexec) + "; it stages each file as it is now")

# 4. Imports from an allow-list. NineLives runs inside kitty and never goes online (README,
#    "Authoring"): the standard library, kitty's own modules and the files beside it, nothing that
#    talks to a network. Per file: config/cat-float.py draws its bubble with pycairo when it's there
#    (it falls back without) and talks to kitty's remote control over a unix socket (AF_UNIX only);
#    scripts/make-cat.py draws the cat's frames with pycairo; scripts/vmouse.py is a virtual mouse for
#    testing (evdev). tests/ and tools/ may also use pycairo and numpy (tools/short's video).
if not hasattr(sys, "stdlib_module_names"):
    emit("skip", "imports from an allow-list (needs Python 3.10+)")
else:
    net = {"socket", "socketserver", "ssl", "http", "urllib", "ftplib", "smtplib", "poplib", "imaplib",
           "nntplib", "telnetlib", "xmlrpc", "webbrowser", "asyncio", "requests", "httpx", "aiohttp",
           "urllib3", "websocket", "websockets", "paramiko"}
    base = (set(sys.stdlib_module_names) | {"kitty", "kittens"}) - net
    extra = {"config/cat-float.py": {"cairo", "socket"}, "scripts/make-cat.py": {"cairo"},
             "scripts/vmouse.py": {"evdev"}}
    wider = {"cairo", "numpy"}            # tests/ and tools/
    pyfiles = [f for f in text if f.endswith(".py")]
    unix_only = {"socket", "AF_UNIX", "SOCK_STREAM", "timeout", "error"}
    hits, dyn = [], []
    def importers(tree):      # the names import_module and importlib go by in this file
        funcs, mods = set(), {"importlib"}
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.module == "importlib":
                funcs |= {a.asname or a.name for a in n.names if a.name == "import_module"}
            elif isinstance(n, ast.Import):
                mods |= {a.asname or a.name for a in n.names if a.name == "importlib"}
        return funcs, mods
    for f in pyfiles:
        folder = f.rsplit("/", 1)[0] if "/" in f else ""
        siblings = {p.rsplit("/", 1)[-1][:-3] for p in pyfiles if (p.rsplit("/", 1)[0] if "/" in p else "") == folder}
        ok_here = base | siblings | extra.get(f, set()) | (wider if f.startswith(("tests/", "tools/")) else set())
        try:
            tree = ast.parse(text[f], f)
        except SyntaxError as e:
            hits.append(f"{f}:{e.lineno}: doesn't parse"); continue
        dyn_funcs, dyn_mods = importers(tree)
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level:
                mod = node.module or ""
                if mod == "importlib" and any(a.name == "import_module" for a in node.names):
                    dyn.append(f"{f}:{node.lineno}: from importlib import import_module")
                names = [f"{mod}.{a.name}" for a in node.names] if mod == "urllib" else [mod]
            for n in names:
                top = n.split(".")[0]
                if n == "urllib.parse" or n.startswith("urllib.parse."):
                    continue      # string handling, no network
                # (the network ban wins over a file of the same name beside it, such as config/http.py)
                if top in net and top not in extra.get(f, set()):
                    hits.append(f"{f}:{node.lineno}: import {n} (goes online)")
                elif top not in ok_here:
                    hits.append(f"{f}:{node.lineno}: import {n} (not on the list)")
            if isinstance(node, ast.Call):
                fn = node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else ""
                if (isinstance(node.func, ast.Name) and (fn == "__import__" or fn in dyn_funcs)) or \
                        (isinstance(node.func, ast.Attribute) and fn == "import_module"
                         and getattr(node.func.value, "id", "") in dyn_mods):
                    dyn.append(f"{f}:{node.lineno}: {fn}()")
                # the one socket: unix sockets only (socket.socket() alone would be the internet)
                if "socket" in extra.get(f, ()) and isinstance(node.func, ast.Attribute) and node.func.attr == "socket" \
                        and getattr(node.func.value, "id", "") == "socket":
                    fam = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "family"), None)
                    if not (isinstance(fam, ast.Attribute) and fam.attr == "AF_UNIX"):
                        hits.append(f"{f}:{node.lineno}: socket.socket() without AF_UNIX")
            if "socket" in extra.get(f, ()) and isinstance(node, ast.Attribute) \
                    and getattr(node.value, "id", "") == "socket" and node.attr not in unix_only:
                hits.append(f"{f}:{node.lineno}: socket.{node.attr} (only unix sockets to kitty)")
            if "socket" in extra.get(f, ()) and isinstance(node, ast.ImportFrom) and node.module == "socket":
                hits.append(f"{f}:{node.lineno}: from socket import ... (use socket.X, unix sockets only)")
            if "socket" in extra.get(f, ()) and isinstance(node, ast.Import) \
                    and any(a.name == "socket" and a.asname for a in node.names):
                hits.append(f"{f}:{node.lineno}: import socket as ... (keep the name socket, so the unix-only check sees it)")
    report("Python imports only the standard library, kitty and its own files, nothing that goes online",
           hits, "no new dependencies or network access; the list is in scripts/check.sh")
    report("no dynamic imports (__import__, importlib.import_module)", dyn, "import it by name at the top")

# 5. Scripts stay per user: no sudo, nothing downloaded piped into a shell, no writes into system
#    folders. (Not this script, which names them. scripts/ci-apt.sh and scripts/ci-ffmpeg.sh install
#    packages on the Gauntlet's throwaway runner and may use sudo: SUDO_OK.)
SUDO_OK = {"scripts/ci-apt.sh", "scripts/ci-ffmpeg.sh"}
shells = [f for f in text if f != "scripts/check.sh" and (f.endswith(".sh") or
          re.match(r"#!\s*\S*(/|env\s+)(ba|z|da|k)?sh\b", text[f]))]
rules = [(re.compile(r"(^|[;&|({`]|\$\()\s*sudo\b|\b(then|else|do|if|elif|while|until|exec|time|xargs|env|command|nohup)\s+sudo\b|(^|\s)!\s+sudo\b"), "sudo"),
         (re.compile(r"\b(curl|wget)\b[^#\n]*\|\s*(sudo\s+)?(env\s+)?(ba|z|da|k)?sh\b"
                     r"|\b(ba|z|da|k)?sh\b[^#\n]*(<\(|\$\()\s*(curl|wget)\b"), "a download run by a shell"),
         # a write into a system folder: a redirect, a command that writes to every path it's given, or
         # the destination (the last operand) of a copy; reading from /etc into $HOME is fine
         (re.compile(r"([0-9&]?>>?\|?)\s*[\"']?/(etc|usr|opt|var|boot)(/|[\"'\s;]|$)"
                     r"|\b(tee|touch|mkdir|chmod|chown|rm|truncate|mv)\b[^#;&|\n]*\s[\"']?/(etc|usr|opt|var|boot)(/|[\"'\s;]|$)"
                     r"|\b(cp|install|ln|rsync)\b[^#;&|\n]*\s[\"']?/(etc|usr|opt|var|boot)(/[^\s;&|#>]*)?[\"']?(\s+[0-9&]?>>?\s*\S+)*\s*($|[;&|#])"
                     r"|\bdd\b[^#;&|\n]*\bof=[\"']?/(etc|usr|opt|var|boot)\b"), "a system folder")]
hits = []
for f in shells:
    lines, start, buf = text[f].splitlines(), None, ""
    for n, line in enumerate(lines, 1):     # whole commands: a backslash-newline joins the next line
        if start is None:
            if line.lstrip().startswith("#"):
                continue
            start = n
        buf += line[:-1] if line.endswith("\\") else line      # (bash drops it: cu\<newline>rl is curl)
        if line.endswith("\\") and n < len(lines):
            continue
        hits += [f"{f}:{start}: {what}" for rx, what in rules if rx.search(buf) and not (what == "sudo" and f in SUDO_OK)]
        start, buf = None, ""
report("scripts stay per user (no sudo, no download piped into a shell, no system folders)", hits,
       "everything lives under ~/.config, ~/.cache and ~/.local/share")

# 6. Workflows: every action pinned to a full commit SHA (./ actions are the repo's own), and
#    pull_request_target (which runs with the repo's secrets) only in the Tripwire, which never checks
#    out or runs a pull request's code.
hits = []
checkout = re.compile(r"actions/checkout|\bgit\s+(clone|checkout|fetch|pull|switch|worktree)\b"
                      r"|\bgh\s+(pr\s+checkout|repo\s+clone)\b|pull_request\.head\.(sha|ref)|\bhead_ref\b")
for f in text:
    if not re.match(r"^\.(github|gitea)/workflows/[^/]+\.ya?ml$", f):
        continue
    for n, line in enumerate(text[f].splitlines(), 1):
        m = re.match(r"^\s*(-\s+)?['\"]?uses['\"]?\s*:\s*['\"]?([^'\"\s#]+)", line)
        if m and not (m.group(2).startswith("./") or re.search(r"@[0-9a-f]{40}$", m.group(2))
                      or re.match(r"docker://.+@sha256:[0-9a-f]{64}$", m.group(2))):
            hits.append(f"{f}:{n}: {m.group(2)} isn't pinned to a full commit SHA")
    code = "\n".join(l for l in text[f].splitlines() if not l.lstrip().startswith("#"))
    if "pull_request_target" in code:
        if f != ".github/workflows/tripwire.yml":
            hits.append(f"{f}: pull_request_target (only tripwire.yml may use it)")
        elif checkout.search(code):
            hits.append(f"{f}: checks out code ({checkout.search(code).group()}) under pull_request_target")
report("workflows pin every action and keep pull request code away from secrets", hits,
       "pin actions to a 40-character commit SHA; use pull_request")
EOF
)"; rc=$?
  while IFS=$'\t' read -r kind msg; do
    case "$kind" in
      ok) ok "$msg" ;;
      fail) fail "$msg" ;;
      skip) skip "$msg" ;;
      detail) printf '          %s\n' "$msg" ;;
    esac
  done <<< "$out"
  [ "$rc" = 0 ] || fail "odd things: the check itself broke: $(tail -3 <<< "$out" | tr '\n' ' ')"
else skip "odd things (not a git checkout)"; fi

echo "Unit tests"
if out="$(PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests 2>&1)"; then
  ok "$(grep -oE 'Ran [0-9]+ tests?' <<< "$out") (tab_bar.py against a fake kitty; kitty-tabs.py; settings.py; cat-helper.py; tips.sh)"
else fail "unit tests: $(grep -E '^(FAIL|ERROR):' <<< "$out" | head -5 | tr '\n' ' ')"; fi

echo "Install"
if command -v kitty >/dev/null; then
  out="$(KITTY_CONFIG_DIRECTORY="$TMP/inst" bash scripts/install.sh 2>&1)"; rc=$?
  if [ "$rc" = 0 ] && grep -q "Config check skipped" <<< "$out"; then
    ok "installs into a temp folder (config check skipped: kitty older than 0.50)"
  elif [ "$rc" = 0 ] && grep -q "Config check: OK" <<< "$out"; then
    ok "installs into a temp folder; kitty's config check passes"
  else fail "install: $(tail -3 <<< "$out")"; fi
  n="$(find config -type f ! -path '*/__pycache__/*' | wc -l)"; m="$(find "$TMP/inst" -type f ! -name '*.bak-*' ! -name '*.wav' | wc -l)"   # (.wav: made on macOS)
  [ "$n" = "$m" ] && ok "every config file installed ($n, sounds and the cat's frames included)" || fail "installed $m of $n files"
else skip "kitty not found"; fi

echo "Sounds"
missing=""; for s in done done-2 done-3 needs-you error badge rank drop meow mrrp purr; do [ -s "config/sounds/$s.oga" ] || missing="$missing $s"; done
[ -z "$missing" ] && ok "all eleven sound files present (the cat's meow, mrrp and purr too)" || fail "missing sounds:$missing"
if command -v ffmpeg >/dev/null; then
  # loudness targets (LUFS) from scripts/make-sounds.py, ±1.5
  loud=""
  for pair in done:-25 done-2:-25 done-3:-25 needs-you:-22 error:-25 badge:-25 rank:-24 drop:-35 meow:-27 mrrp:-28 purr:-32; do
    s="${pair%%:*}"; want="${pair#*:}"
    got="$(ffmpeg -hide_banner -nostats -i "config/sounds/$s.oga" -af "apad=pad_dur=2,ebur128" -f null - 2>&1 \
          | awk '/Summary/{f=1} f&&/I:/{print $2; exit}')"
    awk -v g="$got" -v w="$want" 'BEGIN{d=g-w; exit !(d<=1.5 && d>=-1.5)}' || loud="$loud $s=$got"
  done
  [ -z "$loud" ] && ok "loudness on target (subtle; needs-you a little louder, the cat's voice under the chimes)" || fail "loudness off target:$loud"
else skip "ffmpeg not found: loudness"; fi

echo "The cat's frames"
# (scripts/make-cat.py draws them; the sidebar and the helper show them with kitty's graphics protocol;
# the list is cat-helper.py's: every pose, the walk cycle both ways, and the mouths laid over the body)
if out="$(PYTHONDONTWRITEBYTECODE=1 python3 - <<'EOF'
import importlib.util, os, struct
spec = importlib.util.spec_from_file_location("ch", "config/cat-helper.py"); ch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ch)
frames = list(ch.FRAMES) + [f"mouth-{m}" for m in ch.MOUTHS]
bad, total = [], 0
for size in (96, 192, 384):
    for f in frames:
        p = f"config/cat/{size}/{f}.png"
        try:
            head = open(p, "rb").read(24)
        except OSError:
            bad.append(p + " missing"); continue
        total += os.path.getsize(p)
        if head[:8] != b"\x89PNG\r\n\x1a\n" or struct.unpack(">II", head[16:24]) != (size, size) or os.path.getsize(p) > (8000 if size <= 192 else 16000):
            bad.append(p)
print(" ".join(bad) if bad else f"ok {len(frames)} {total // 1024}")
EOF
)" && [ "${out%% *}" = ok ]; then read -r _ n kb <<< "$out"; ok "all $((n * 3)) frames there ($n in 3 sizes), PNGs of the right size, $kb KB in all"
else fail "cat frames: $out"; fi

echo "Docs"
if out="$(python3 - <<'EOF'
import re, os, glob
pages = {os.path.basename(p)[:-3] for p in glob.glob("docs/wiki/*.md")}
bad = []
for p in glob.glob("docs/wiki/*.md"):
    for t in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", open(p, encoding="utf-8").read()):
        if not t.startswith("http") and t not in pages:
            bad.append(f"{p}->{t}")
for t in re.findall(r"\]\(((?:docs|config|scripts)/[^)#]+)", open("README.md", encoding="utf-8").read()):
    if not os.path.exists(t):
        bad.append(f"README->{t}")
print(" ".join(bad))
EOF
)" && [ -z "$out" ]; then ok "wiki and README links resolve"; else fail "broken links: $out"; fi

echo "Live processes"
if command -v kitty >/dev/null; then
  # a fake agent below bash in a terminal of its own, found the way the sidebar finds it: Linux's
  # /proc branch, then the macOS branch (kitty.child, which reads /proc on Linux)
  for how in "" --mac-path; do
    if out="$(NINELIVES_STATE="$TMP/live/state" KITTY_CONFIG_DIRECTORY="$TMP/live/conf" \
              kitty +launch tests/live_agent_lookup.py $how 2>&1)"; then
      ok "agent marks from real processes (tab_bar.py's $([ -n "$how" ] && echo macOS || echo Linux) branch, $(grep -c '^ok' <<< "$out") checks)"
    else fail "live process lookup $how: $(grep -E '^FAIL|Error' <<< "$out" | head -3 | tr '\n' ' ')"; fi
  done
else skip "kitty not found"; fi

echo "Test kitty"
if [ "$QUICK" = 1 ]; then skip "--quick"
elif ! command -v Xvfb >/dev/null || ! command -v ffmpeg >/dev/null; then skip "needs Xvfb and ffmpeg"
else
  export NL_TEST_DIR="$TMP/kitty"
  if bash scripts/test-kitty.sh start dark >/dev/null 2>&1; then
    NL_STARTED=1; sleep 4
    # the drawn cat keeps still and quiet unless a test asks (tests/cat_ctl.py drives it in the test
    # kitty): no words of its own, no wandering, no night nap (check.sh may run at night)
    catctl() { bash scripts/test-kitty.sh k kitten "$REPO/tests/cat_ctl.py" "$@" 2>/dev/null; }
    echo off > "$NL_TEST_DIR/home/.config/kitty/cat-talk"
    catctl day >/dev/null; catctl freeze >/dev/null; catctl home >/dev/null
    errs="$(grep -ci 'traceback\|invalid tab title' "$NL_TEST_DIR/kitty.log")"
    [ "$errs" = 0 ] && ok "no errors in the kitty log" || fail "$errs error(s) in $NL_TEST_DIR/kitty.log"
    snd="$(bash scripts/test-kitty.sh sounds)"
    grep -q "needs-you.oga" <<< "$snd" && ok "needs-you plays for a waiting tab" || fail "no needs-you sound: $snd"
    st="$(NL_KITTY_SOCKET=unix:@ninelives-test-kitty bash scripts/kitty-relaunch.sh --status)"
    grep -q "needs you" <<< "$st" && grep -q "working" <<< "$st" && ok "--when-idle sees working and waiting tabs" \
      || fail "relaunch --status: $st"
    bash scripts/test-kitty.sh k action toggle_layout stack >/dev/null 2>&1; sleep 1
    grep -q "^zoom" "$NL_TEST_DIR/state/badges" 2>/dev/null && ok "a shortcut earns its badge" || fail "badge not earned"
    # Ctrl+Alt+U's action: goes to the waiting tab (7) and earns First Responder
    bash scripts/test-kitty.sh k action launch --type=background --allow-remote-control \
      python3 "$NL_TEST_DIR/home/.config/kitty/tab-finder.py" waiting >/dev/null 2>&1; sleep 1.5
    act="$(bash scripts/test-kitty.sh k ls 2>/dev/null | python3 -c 'import json,sys; print([i+1 for i,t in enumerate(json.load(sys.stdin)[0]["tabs"]) if t["is_active"]])')"
    if [ "$act" = "[7]" ] && grep -q "^waiting" "$NL_TEST_DIR/state/badges" 2>/dev/null; then
      ok "Ctrl+Alt+U goes to the waiting tab (and earns its badge)"
    else fail "Ctrl+Alt+U: active tab $act, badges: $(cut -f1 "$NL_TEST_DIR/state/badges" 2>/dev/null | tr '\n' ' ')"; fi
    bash scripts/test-kitty.sh k focus-tab --match index:0 >/dev/null 2>&1; sleep 0.5
    # the search row's + opens a tab; the × on the current tab closes it again
    ntabs() { bash scripts/test-kitty.sh k ls 2>/dev/null | python3 -c 'import json,sys; print(len(json.load(sys.stdin)[0]["tabs"]))'; }
    btn() { grep "^button $1: " "$NL_TEST_DIR/state/sidebar.txt" 2>/dev/null | cut -d' ' -f3-; }
    before="$(ntabs)"; read -r bx by <<< "$(btn new)"
    python3 scripts/xclick.py "${NL_TEST_DISPLAY:-:97}" "${bx:-0}" "${by:-0}" >/dev/null 2>&1; sleep 1
    added="$(ntabs)"; read -r cx cy <<< "$(btn close)"
    python3 scripts/xclick.py "${NL_TEST_DISPLAY:-:97}" "${cx:-0}" "${cy:-0}" >/dev/null 2>&1; sleep 1
    after="$(ntabs)"
    if [ "$added" = "$((before + 1))" ] && [ "$after" = "$before" ]; then ok "sidebar buttons: + opens a tab, × closes it"
    else fail "sidebar buttons: tabs $before → + → $added → × → $after"; fi
    # ⚙ opens the settings list over the current tab, and a second click closes it again
    panels() { bash scripts/test-kitty.sh k ls 2>/dev/null | python3 -c 'import json, sys
print(sum(1 for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"]
          if any("settings.py" in a for a in (w.get("cmdline") or []) + [x for p in w.get("foreground_processes") or [] for x in p.get("cmdline") or []])))'; }
    read -r gx gy <<< "$(btn settings)"
    python3 scripts/xclick.py "${NL_TEST_DISPLAY:-:97}" "${gx:-0}" "${gy:-0}" >/dev/null 2>&1; sleep 1.5
    p1="$(panels)"; shown="$(bash scripts/test-kitty.sh k get-text --match state:focused 2>/dev/null | head -3)"
    python3 scripts/xclick.py "${NL_TEST_DISPLAY:-:97}" "${gx:-0}" "${gy:-0}" >/dev/null 2>&1; sleep 1.5
    p2="$(panels)"
    if [ "$p1" = 1 ] && [ "$p2" = 0 ] && grep -q "NineLives settings" <<< "$shown"; then
      ok "sidebar ⚙ opens the settings list, and closes it again"
    else fail "sidebar ⚙: settings panels open $p1 → $p2; it showed: $(tr '\n' ' ' <<< "$shown")"; fi
    bash scripts/test-kitty.sh k focus-tab --match index:0 >/dev/null 2>&1; sleep 0.5
    if shot="$(bash scripts/test-kitty.sh shot check)" && cp "$shot" "${TMPDIR:-/tmp}/ninelives-check.png"; then
      ok "sidebar screenshot: ${TMPDIR:-/tmp}/ninelives-check.png"
    else fail "screenshot"; fi
    # The helper cat (Ctrl+Alt+C, or a click on the sidebar's cat): an overlay with the drawn cat
    # (kitty's graphics protocol) and a bubble about the waiting tab. The cat's ginger fur is looked
    # for right of the sidebar in full screenshots: none before, plenty while it's open, none after.
    helpers() { bash scripts/test-kitty.sh k ls 2>/dev/null | python3 -c 'import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("ch", "config/cat-helper.py"); ch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ch)
print(sum(1 for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"] if ch._is_helper(w.get("cmdline") or [])))'; }
    fur() {  # fur NAME: how many pixels right of the sidebar are the cat's fur colour (#a8b0bf)
      local px cw cols; read -r _ px _ cw _ cols <<< "$(grep '^cells: ' "$NL_TEST_DIR/state/sidebar.txt")"
      px=$(( ${px:-0} + ${cw:-10} * ${cols:-31} ))
      bash scripts/test-kitty.sh shot "$1" null >/dev/null 2>&1
      ffmpeg -loglevel error -i "$NL_TEST_DIR/shots/$1.png" -vf "crop=iw-$px:ih:$px:0" -f rawvideo -pix_fmt rgb24 - 2>/dev/null \
        | python3 -c 'import sys; d = sys.stdin.buffer.read()
print(sum(1 for i in range(0, len(d) - 2, 3) if abs(d[i] - 168) < 12 and abs(d[i + 1] - 176) < 12 and abs(d[i + 2] - 191) < 12))'; }
    cat_key() { bash scripts/test-kitty.sh k action "$(sed -n 's/^map ctrl+alt+c *//p' config/kitty.conf)" >/dev/null 2>&1; sleep 2; }
    f0="$(fur helper-0)"; cat_key; h1="$(helpers)"; f1="$(fur helper-1)"
    what="$(sed -n 's/^showing: //p' "$NL_TEST_DIR/state/cat-helper.txt" 2>/dev/null)"
    cat_key; h2="$(helpers)"; f2="$(fur helper-2)"
    if [ "$h1" = 1 ] && [ "$h2" = 0 ] && [ "${f0:-1}" -lt 50 ] && [ "${f1:-0}" -gt 3000 ] && [ "${f2:-1}" -lt 50 ] \
        && [[ "$what" == "1/"*" waiting waiting:"* ]]; then
      ok "Ctrl+Alt+C opens the helper cat (drawn: $f1 fur pixels; about the waiting tab), and closes it again"
    else fail "helper cat key: open $h1 → $h2, fur pixels $f0 → $f1 → $f2, showing '$what'"; fi
    # Nine, the drawn cat living in the sidebar (kitty's graphics protocol in the sidebar's own
    # screen): its silver fur inside the sidebar, it walks, a click opens its bubble and it goes to
    # point at the waiting tab, Go goes there, × closes it, a click elsewhere still works (and closes
    # the bubble), it speaks up by itself word by word with a meow, and kitty-cat off removes it.
    bash scripts/test-kitty.sh k focus-tab --match index:0 >/dev/null 2>&1
    catval() { sed -n "s/^$1: //p" "$NL_TEST_DIR/state/cat.txt" 2>/dev/null; }
    click() { python3 scripts/xclick.py "${NL_TEST_DISPLAY:-:97}" "${1:-0}" "${2:-0}" >/dev/null 2>&1; }
    waitcat() {  # waitcat KEY PATTERN: up to 10 s for cat.txt's KEY to match
      for _ in $(seq 1 40); do [[ "$(catval "$1")" =~ $2 ]] && return 0; sleep 0.25; done; return 1; }
    sidefur() {  # sidefur NAME: how many pixels at the bottom of the sidebar (its floor) are the cat's fur colour (#a8b0bf)
      local px cw cols; read -r _ px _ cw _ cols <<< "$(grep '^cells: ' "$NL_TEST_DIR/state/sidebar.txt")"
      px=$(( ${px:-0} + ${cw:-10} * ${cols:-31} ))
      bash scripts/test-kitty.sh shot "$1" null >/dev/null 2>&1
      ffmpeg -loglevel error -i "$NL_TEST_DIR/shots/$1.png" -vf "crop=$px:120:0:ih-120" -f rawvideo -pix_fmt rgb24 - 2>/dev/null \
        | python3 -c 'import sys; d = sys.stdin.buffer.read()
print(sum(1 for i in range(0, len(d) - 2, 3) if abs(d[i] - 168) < 12 and abs(d[i + 1] - 176) < 12 and abs(d[i + 2] - 191) < 12))'; }
    waitcat spot '^floor$'; sleep 1
    m0="$(catval mode)"; n0="$(sidefur nine-0)"; read -r x0 _ <<< "$(catval cat)"
    catctl walk 200 >/dev/null; waitcat cat '^2[0-9][0-9] '; read -r x1 _ <<< "$(catval cat)"
    if [ "$m0" = floor ] && [ "${n0:-0}" -gt 300 ] && [ -n "$x0" ] && [ -n "$x1" ] && [ "$x0" != "$x1" ]; then
      ok "the drawn cat sits on the sidebar's floor ($n0 fur pixels there) and walks ($x0 → $x1 px)"
    else fail "drawn cat: mode $m0, $n0 fur pixels in the sidebar, x $x0 → $x1 ($(tr '\n' ' ' < "$NL_TEST_DIR/state/cat.txt"))"; fi
    read -r cx cy <<< "$(catval click)"; click "$cx" "$cy"
    waitcat spot '^visit$'; waitcat 'bubble said' '^all$'; sleep 0.3
    b1="$(catval bubble)"; d1="$(catval 'bubble drawn')"; s1="$(catval spot)"
    read -r gx gy <<< "$(catval 'bubble do')"; click "$gx" "$gy"; sleep 1
    b2="$(catval bubble)"
    act="$(bash scripts/test-kitty.sh k ls 2>/dev/null | python3 -c 'import json,sys; print([i+1 for i,t in enumerate(json.load(sys.stdin)[0]["tabs"]) if t["is_active"]])')"
    if [[ "$b1" == "open waiting asked 1/"*" waiting:"* ]] && [ "$d1" = picture ] && [ "$s1" = visit ] \
        && [ "$b2" = closed ] && [ "$act" = "[7]" ]; then
      ok "a click on the cat opens its bubble (a picture that floats with it; it goes to point at the waiting tab); Go goes there"
    else fail "cat bubble: '$b1' / '$d1' (spot $s1); after Go: '$b2', active tab $act"; fi
    bash scripts/test-kitty.sh k focus-tab --match index:0 >/dev/null 2>&1; catctl home >/dev/null; sleep 1; waitcat spot '^floor$'
    read -r cx cy <<< "$(catval click)"; click "$cx" "$cy"; waitcat bubble '^open'; sleep 1; waitcat spot 'visit'
    waitcat 'bubble said' '^all$'
    read -r qx qy <<< "$(catval 'bubble quit')"; click "$qx" "$qy"; sleep 1; b3="$(catval bubble)"
    catctl home >/dev/null; sleep 1; waitcat spot '^floor$'
    waitcat frame '^(idle|blink|ear|tail-left|tail-right|look-left|look-right|wave|nod|happy)$'   # done walking home
    read -r cx cy <<< "$(catval click)"; click "$cx" "$cy"; waitcat bubble '^open'; waitcat spot 'visit'; sleep 1
    read -r _ _ y0 cw ch _ <<< "$(grep '^cells: ' "$NL_TEST_DIR/state/sidebar.txt")"
    # a tab the bubble doesn't cover (pointing at a tab, it keeps off that tab and as many others as
    # it can, but it may cover some): tab 10 if it can, else the nearest one clear of it
    read -r tn row2 <<< "$(python3 - "$NL_TEST_DIR/state/sidebar.txt" "$(catval 'bubble box')" "${ch:-20}" "${y0:-0}" <<'PY'
import re, sys
tabs = dict(re.findall(r"\b(\d+):(\d+)", next((l for l in open(sys.argv[1]) if l.startswith("tabs: ")), "")))
box = [int(v) for v in sys.argv[2].split()] or [0, 0, 0, 0]
ch, top = int(sys.argv[3]), int(sys.argv[4])
clear = [int(n) for n, r in tabs.items() if int(n) not in (1, 7) and not box[1] - ch < top + int(r) * ch < box[3]]
n = min(clear, key=lambda n: abs(n - 10)) if clear else 10
print(n, tabs.get(str(n), 0))
PY
)"
    click $(( ${cw:-10} * 6 )) $(( ${row2:-0} * ${ch:-20} + ${ch:-20} / 2 )); sleep 1
    b4="$(catval bubble)"
    act="$(bash scripts/test-kitty.sh k ls 2>/dev/null | python3 -c 'import json,sys; print([i+1 for i,t in enumerate(json.load(sys.stdin)[0]["tabs"]) if t["is_active"]])')"
    if [ "$b3" = closed ] && [ "$b4" = closed ] && [ "$act" = "[${tn:-10}]" ]; then
      ok "× closes the bubble; a click on a tab while it's open goes to the tab (tab ${tn:-10}, and closes it)"
    else fail "cat bubble: after × '$b3'; click on tab ${tn:-?} (row ${row2:-?}): bubble '$b4', active tab $act"; fi
    bash scripts/test-kitty.sh k focus-tab --match index:0 >/dev/null 2>&1; catctl home >/dev/null; sleep 1; waitcat spot '^floor$'
    : > "$NL_TEST_DIR/stub.log"
    catctl say >/dev/null; sleep 0.4; w1="$(catctl state | sed -n 's/.* said=\([a-z-]*\).*/\1/p')"; waitcat 'bubble said' '^all$'
    w2="$(catval 'bubble said')"; b5="$(catval bubble)"; t1="$(catctl timing)"
    if [[ "$b5" == "open waiting said 1/1 waiting:"* ]] && [ "$w1" = talking ] && [ "$w2" = all ] \
        && grep -q "meow.oga" "$NL_TEST_DIR/stub.log"; then
      ok "it speaks up by itself, word by word with a soft meow ($t1)"
    else fail "cat speaking: '$b5', said $w1 then $w2, sounds: $(tr '\n' ' ' < "$NL_TEST_DIR/stub.log")"; fi
    catctl home >/dev/null; sleep 1; waitcat spot '^floor$'
    # Its bubble while it climbs: in tab 8 (just under the waiting tab 7) it speaks up and climbs to
    # tab 7 with the bubble open. The sidebar is filmed (20 frames a second, x11grab): the bubble's
    # button (its "Go there", the colour it has at the end) must not move at all on the way (v1.4.6's
    # bubble followed the cat, jumped when it changed size and flipped sides half way up: 119 moves,
    # one of 298 px). Where it ends: touching the cat, never over tab 8's first row (its ×).
    bash scripts/test-kitty.sh k focus-tab --match index:7 >/dev/null 2>&1; sleep 0.5
    catctl home >/dev/null; sleep 1; waitcat spot '^floor$'
    waitcat frame '^(idle|blink|ear|tail-left|tail-right|look-left|look-right|wave|nod|happy)$'   # done walking home
    read -r _ _ _ cw ch cols <<< "$(grep '^cells: ' "$NL_TEST_DIR/state/sidebar.txt")"
    sw=$(( ${cw:-10} * ${cols:-31} )); sh="$(cut -dx -f2 "$NL_TEST_DIR/screen" 2>/dev/null)"
    read -r _ cy0 _ <<< "$(catval cat)"
    ffmpeg -loglevel error -y -f x11grab -framerate 20 -video_size "${sw}x${sh:-760}" -i "${NL_TEST_DISPLAY:-:97}+0,0" \
      -t 5 -f rawvideo -pix_fmt rgb24 "$TMP/climb.rgb" 2>/dev/null & rec=$!
    sleep 0.5; catctl say >/dev/null; wait "$rec"
    waitcat spot '^visit$'; waitcat 'bubble said' '^all$'; sleep 0.3
    bash scripts/test-kitty.sh shot climb-end null >/dev/null 2>&1
    ffmpeg -loglevel error -y -i "$NL_TEST_DIR/shots/climb-end.png" -vf "crop=$sw:${sh:-760}:0:0" -f rawvideo -pix_fmt rgb24 "$TMP/climb-end.rgb" 2>/dev/null
    read -r _ cy1 _ <<< "$(catval cat)"
    climb="$(python3 - "$TMP/climb.rgb" "$TMP/climb-end.rgb" "$sw" "${sh:-760}" "$(catval 'bubble box')" "$(catval 'bubble do')" \
        "$(catval cat)" "$(grep '^tabs: ' "$NL_TEST_DIR/state/sidebar.txt")" "${ch:-20}" <<'PY'
import sys
clip, end, W, H, box, do, cat, tabs, ch = sys.argv[1:]
W, H, ch = int(W), int(H), int(ch)
x0, y0, x1, y1 = (int(v) for v in box.split()) if box.strip() else (0, 0, 0, 0)
dx, dy = (int(v) for v in do.split()) if do.strip() else (0, 0)
cat = [int(v) for v in cat.split()] + [0, 0, 0, 0]
cy, cpx = cat[1], cat[3]                        # (cat.txt's cat: x y w h)
size = W * H * 3
last = open(end, "rb").read()[:size]
px = lambda f, x, y: f[(y * W + x) * 3:(y * W + x) * 3 + 3]
# the button's colour: the one most often met along its row, left of its words
seen = {}
for x in range(x0 + 4, max(x0 + 5, dx - 30)):
    c = bytes(px(last, x, dy)) if 0 <= dy < H and x < W else b""
    seen[c] = seen.get(c, 0) + 1
chip = max(seen, key=seen.get) if seen else b"\0\0\0"
near = lambda p: all(abs(p[i] - chip[i]) <= 24 for i in range(3))
def top(f):  # the button's top row: its colour along much of a row in the bubble's left part, not at the edge
    for y in range(H):
        o = y * W * 3
        if any(near(f[o + 3 * x:o + 3 * x + 3]) for x in range(0, 6)):
            continue              # (a tab's fill starts at the edge: the tab you're in)
        n = sum(1 for x in range(x0 + 4, min(W, x0 + 140), 2) if near(f[o + 3 * x:o + 3 * x + 3]))
        if n >= 20:
            return y
    return None
data = open(clip, "rb").read()
tops = [t for t in (top(data[i:i + size]) for i in range(0, len(data) - size + 1, size)) if t is not None]
spread = max(tops) - min(tops) if tops else -1
moves = sum(1 for a, b in zip(tops, tops[1:]) if a != b)
rows = dict(r.split(":") for r in tabs.split()[1:])
a0 = int(rows.get("8", 0)) * ch                  # tab 8's first row (its ×)
over_x = min(y1, a0 + ch) - max(y0, a0) > 1
touch = abs(y1 - (cy + cpx * 0.06)) <= ch or abs(y0 - (cy + cpx * 0.98)) <= ch
print(len(tops), spread, moves, "over-tab-8" if over_x else "clear", "touching" if touch else "off", sep=" ")
PY
)"
    read -r nf spread moves over touch <<< "$climb"
    if [ "${nf:-0}" -ge 30 ] && [ "${spread:--1}" -ge 0 ] && [ "${spread:-9}" -le 1 ] && [ "${cy0:-0}" -ge $(( ${cy1:-0} + 150 )) ] \
        && [ "$over" = clear ] && [ "$touch" = touching ]; then
      ok "its bubble waits still while it climbs ($nf frames, the cat $cy0 → $cy1 px, the bubble ${spread} px), next to it, off the active tab's ×"
    else fail "bubble on the climb: '$climb' (frames, spread px, moves, tab 8's ×, by the cat), cat y $cy0 → $cy1, box $(catval 'bubble box')"; fi
    bash scripts/test-kitty.sh k focus-tab --match index:0 >/dev/null 2>&1; catctl home >/dev/null; sleep 1; waitcat spot '^floor$'
    # its eyes follow the pointer over the terminals (moved with XTest on the hidden display only); it
    # does so now and then, on the dice: curious makes it follow now
    move() { python3 scripts/xclick.py "${NL_TEST_DISPLAY:-:97}" "$(( $1 - 15 ))" "$2" move >/dev/null 2>&1; sleep 0.3
             python3 scripts/xclick.py "${NL_TEST_DISPLAY:-:97}" "$1" "$2" move >/dev/null 2>&1; }
    catctl curious 60 >/dev/null
    move 1080 690; waitcat eyes '^right$'; e1="$(catval eyes)"
    move 340 20; waitcat eyes '^up$'; e2="$(catval eyes)"
    if [ "$e1" = right ] && [ "$e2" = up ]; then ok "curious, its eyes follow the mouse (far right: $e1, top left: $e2)"
    else fail "cat eyes: pointer far right → '$e1' (want right), top left → '$e2' (want up)"; fi
    touch "$NL_TEST_DIR/home/.config/kitty/cat-off"; sleep 1.5; waitcat mode '^off$'; m1="$(catval mode)"; n1="$(sidefur nine-off)"
    rm -f "$NL_TEST_DIR/home/.config/kitty/cat-off"; sleep 1.5; waitcat mode '^floor$'; m2="$(catval mode)"
    if [ "$m1" = off ] && [ "${n1:-1}" -lt 20 ] && [ "$m2" = floor ]; then ok "kitty-cat off takes the cat away ($n1 fur pixels left), on brings it back"
    else fail "kitty-cat off: mode $m1 ($n1 fur pixels), on: $m2"; fi
    bash scripts/test-kitty.sh k focus-tab --match index:0 >/dev/null 2>&1; sleep 0.5
    # a short window (after the screenshot: focusing tabs clears their ✓ and ● marks): the waiting
    # tab (7), the active one (11) and "+ New tab" must stay in view
    bash scripts/test-kitty.sh k focus-tab --match index:10 >/dev/null 2>&1
    bash scripts/test-kitty.sh k resize-os-window --width 1100 --height 420 --unit pixels >/dev/null 2>&1; sleep 1.5
    lay="$(cat "$NL_TEST_DIR/state/sidebar.txt" 2>/dev/null)"
    if grep -qE "^shown: .*\b7\b.*\b11 \+$" <<< "$lay" && grep -q "^hidden: [0-9]" <<< "$lay"; then
      ok "short window keeps the waiting tab, the active tab and + New tab ($(sed -n 2p <<< "$lay"))"
      read -r _ cx cy <<< "$(grep '^click: ' <<< "$lay")"      # where the "hidden: 1–2" line is
      python3 scripts/xclick.py "${NL_TEST_DISPLAY:-:97}" "${cx:-0}" "${cy:-0}" >/dev/null 2>&1; sleep 1
      act="$(bash scripts/test-kitty.sh k ls 2>/dev/null | python3 -c 'import json,sys; print([i+1 for i,t in enumerate(json.load(sys.stdin)[0]["tabs"]) if t["is_active"]])')"
      [ "$act" = "[1]" ] && ok "clicking the hidden line goes to the first hidden tab" || fail "hidden-line click at $cx,$cy: active tab $act"
    else fail "short window layout: $(tr '\n' ' ' <<< "$lay")"; fi
    # Ctrl+Shift+Space toggles: a second press in the same tab closes the box; a box left open in
    # another tab is closed, and the new one opens where you are
    boxes() { bash scripts/test-kitty.sh k ls 2>/dev/null | python3 -c 'import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("tf", "config/tab-finder.py"); tf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tf)
print(" ".join(str(i + 1) for i, t in enumerate(json.load(sys.stdin)[0]["tabs"]) for w in t["windows"]
               if any(tf._is_search_box(c) for c in [w.get("cmdline") or []] + [p.get("cmdline") or [] for p in w.get("foreground_processes") or []])))'; }
    search_key() { bash scripts/test-kitty.sh k action "$(sed -n 's/^map ctrl+shift+space *//p' config/kitty.conf)" >/dev/null 2>&1; sleep 1.2; }
    bash scripts/test-kitty.sh k focus-tab --match index:0 >/dev/null 2>&1; sleep 0.3
    search_key; b1="$(boxes)"; search_key; b2="$(boxes)"; search_key
    bash scripts/test-kitty.sh k focus-tab --match index:1 >/dev/null 2>&1; sleep 0.3
    search_key; b3="$(boxes)"; search_key; b4="$(boxes)"
    if [ "$b1" = 1 ] && [ -z "$b2" ] && [ "$b3" = 2 ] && [ -z "$b4" ]; then
      ok "the search key toggles its box, and a box left in another tab doesn't swallow it"
    else fail "search toggle: tabs with a box: '$b1' → '$b2'; from tab 2: '$b3' → '$b4'"; fi
    # the box is an overlay (kitty's start folder, no agent): while it's open, its tab's row still
    # describes the window under it. Tab 6 runs Claude in code/api, on branch fix-parser.
    folder_line() { sed -n 's/^drawn folder: //p' "$NL_TEST_DIR/state/sidebar.txt" 2>/dev/null; }
    bash scripts/test-kitty.sh k focus-tab --match index:5 >/dev/null 2>&1; sleep 0.8
    f1="$(folder_line)"; search_key; f2="$(folder_line)"; b5="$(boxes)"; search_key
    if [ "$b5" = 6 ] && [[ "$f1" == "✳ code/api ⌥ fix-parser"* ]] && [[ "$f2" == "✳ code/api ⌥ fix-parser"* ]]; then
      ok "the search box keeps its tab's folder, agent mark and branch in the sidebar ($f2)"
    else fail "sidebar row under the search box (tab with a box: '$b5'): '$f1' → '$f2' (want ✳ code/api ⌥ fix-parser)"; fi
    # A narrow window and a big font make kitty's sidebar narrower (a third of the window at
    # most): the search row must stay whole, sidebar.txt's button columns must be where kitty drew
    # ⚠, ⚙, + and × (read back from the sidebar's cells), and clicking them must work
    sidebar_buttons() {  # LABEL: compare and click; prints nothing, ok/fail lines only
      local lay left top cw ch _cols b g x y col drawn bad="" t0 t1 t2 act
      lay="$(cat "$NL_TEST_DIR/state/sidebar.txt" 2>/dev/null)"
      read -r _ left top cw ch _cols <<< "$(grep '^cells: ' <<< "$lay")"
      for b in waiting:⚠ settings:⚙ new:+ close:×; do
        g="${b#*:}"; b="${b%%:*}"
        read -r x y <<< "$(grep "^button $b: " <<< "$lay" | cut -d' ' -f3-)"
        drawn="$(grep "^drawn $g: " <<< "$lay" | cut -d' ' -f3)"
        col=$(( (${x:-0} - ${left:-0}) / ${cw:-1} ))
        [ -n "$x" ] && [ -n "$drawn" ] && [ "$col" = "$drawn" ] || bad="$bad $b(col ${col:-?}, $g drawn at ${drawn:-nowhere})"
      done
      if [ -n "$bad" ]; then fail "$1: sidebar.txt buttons don't match what kitty drew:$bad ($(tr '\n' ' ' <<< "$lay"))"; return; fi
      ok "$1: the search row is whole ($((_cols - 1)) cells) and sidebar.txt's ⚠, ⚙, + and × are where kitty drew them"
      read -r x y <<< "$(grep '^button waiting: ' <<< "$lay" | cut -d' ' -f3-)"
      python3 scripts/xclick.py "${NL_TEST_DISPLAY:-:97}" "$x" "$y" >/dev/null 2>&1; sleep 1.2
      act="$(bash scripts/test-kitty.sh k ls 2>/dev/null | python3 -c 'import json,sys; print([i+1 for i,t in enumerate(json.load(sys.stdin)[0]["tabs"]) if t["is_active"]])')"
      bash scripts/test-kitty.sh k focus-tab --match index:0 >/dev/null 2>&1; sleep 0.8
      t0="$(ntabs)"; read -r x y <<< "$(btn new)"
      python3 scripts/xclick.py "${NL_TEST_DISPLAY:-:97}" "$x" "$y" >/dev/null 2>&1; sleep 1
      t1="$(ntabs)"; read -r x y <<< "$(btn close)"
      python3 scripts/xclick.py "${NL_TEST_DISPLAY:-:97}" "$x" "$y" >/dev/null 2>&1; sleep 1
      t2="$(ntabs)"
      if [ "$act" = "[7]" ] && [ "$t1" = "$((t0 + 1))" ] && [ "$t2" = "$t0" ]; then
        ok "$1: clicking ⚠ goes to the waiting tab, + opens a tab, × closes it"
      else fail "$1: ⚠ went to tab $act (want [7]); tabs $t0 → + → $t1 → × → $t2"; fi
      bash scripts/test-kitty.sh k focus-tab --match index:0 >/dev/null 2>&1; sleep 0.5
    }
    bash scripts/test-kitty.sh k resize-os-window --width 860 --height 760 --unit pixels >/dev/null 2>&1; sleep 1.5
    sidebar_buttons "860 px window"
    bash scripts/test-kitty.sh k resize-os-window --width 1100 --height 760 --unit pixels >/dev/null 2>&1
    bash scripts/test-kitty.sh k set-font-size 20 >/dev/null 2>&1; sleep 1.5
    sidebar_buttons "font size 20"
    bash scripts/test-kitty.sh k set-font-size 0 >/dev/null 2>&1; sleep 1
    # The search field takes typing: a click turns it into an input, the keys go into it (not into
    # the terminal under it), Esc puts the button back, Enter opens the search box with the words
    # typed in. Keys are pressed with XTest on the hidden display, as a person would.
    xkey() { python3 scripts/xkey.py "${NL_TEST_DISPLAY:-:97}" "$@" >/dev/null 2>&1; }
    bash scripts/test-kitty.sh k focus-tab --match index:0 >/dev/null 2>&1; sleep 0.8
    read -r sx sy <<< "$(btn search)"
    python3 scripts/xclick.py "${NL_TEST_DISPLAY:-:97}" "${sx:-0}" "${sy:-0}" >/dev/null 2>&1; sleep 0.5
    xkey --type "zqleak"; xkey Escape; sleep 0.5
    leaked="$(bash scripts/test-kitty.sh k get-text --match state:focused 2>/dev/null | grep -c zqleak)"
    b6="$(boxes)"
    python3 scripts/xclick.py "${NL_TEST_DISPLAY:-:97}" "${sx:-0}" "${sy:-0}" >/dev/null 2>&1; sleep 0.5
    xkey --type "api"; sleep 0.3; xkey Return; sleep 1.5
    b7="$(boxes)"; shown="$(bash scripts/test-kitty.sh k get-text --match state:focused 2>/dev/null)"
    xkey Escape; sleep 0.8
    if [ "$leaked" = 0 ] && [ -z "$b6" ] && [ "$b7" = 1 ] && grep -q "❯ api" <<< "$shown" \
        && grep -q "omp: refactor the parser" <<< "$shown" && ! grep -q "Deploy to staging" <<< "$shown"; then
      ok "typing in the search field: Esc keeps it out of the terminal, Enter opens the box filtered by it"
    else fail "search field: leaked $leaked, boxes after Esc '$b6', after Enter '$b7'; the box showed: $(head -6 <<< "$shown" | tr '\n' ' ')"; fi
    # Ctrl+Shift+V while typing there pastes into the field, not into the terminal under it (the
    # clipboard is set from the shell; its command line never spells the word, and is cleared)
    bash scripts/test-kitty.sh k send-text --match state:focused "printf 'zq%s' paste | kitten clipboard; clear"$'\n' >/dev/null 2>&1; sleep 1.2
    python3 scripts/xclick.py "${NL_TEST_DISPLAY:-:97}" "${sx:-0}" "${sy:-0}" >/dev/null 2>&1; sleep 0.5
    xkey ctrl+shift+v; sleep 0.4; xkey Return; sleep 1.5
    shown="$(bash scripts/test-kitty.sh k get-text --match state:focused 2>/dev/null | head -3)"
    xkey Escape; sleep 0.8
    leaked="$(bash scripts/test-kitty.sh k get-text --match state:focused 2>/dev/null | grep -c zqpaste)"
    if grep -q "❯ zqpaste" <<< "$shown" && [ "$leaked" = 0 ]; then
      ok "a paste (Ctrl+Shift+V) while typing in the search field goes into the field, not the terminal"
    else fail "paste in the search field: the box showed '$(tr '\n' ' ' <<< "$shown")', the terminal has it $leaked time(s)"; fi
    # the buttons stand on half rows (▄ above, ▀ below), and the tabs are spaced: this sidebar is too
    # full for kitty's blank rows, so each tab but the current one gives its folder line to a gap in
    # the sidebar's colour (spacing: in sidebar.txt), every pixel of it across the sidebar's width
    gap_rows() {  # gap_rows SHOT ROW... -> "full/expected" pixels of the sidebar's colour on those rows
      local l; l="$(cat "$NL_TEST_DIR/state/sidebar.txt" 2>/dev/null)"
      read -r _ gx gy gw gh gc <<< "$(grep '^cells: ' <<< "$l")"
      read -r _ sr sg sb <<< "$(grep '^sidebar: ' <<< "$l")"
      local shot="$1"; shift
      ffmpeg -loglevel error -i "$NL_TEST_DIR/shots/$shot.png" -vf "crop=$(( ${gw:-10} * ${gc:-31} )):ih:${gx:-0}:0" \
        -f rawvideo -pix_fmt rgb24 - 2>/dev/null | python3 -c 'import sys
d = sys.stdin.buffer.read(); w, top, ch, r, g, b = (int(x) for x in sys.argv[1:7]); rows = [int(x) for x in sys.argv[7:]]
n = 0
for row in rows:
    for y in range(top + row * ch, top + (row + 1) * ch):
        for x in range(w):
            i = (y * w + x) * 3
            n += abs(d[i] - r) < 8 and abs(d[i + 1] - g) < 8 and abs(d[i + 2] - b) < 8
print(f"{n}/{len(rows) * ch * w}")' "$(( ${gw:-10} * ${gc:-31} ))" "${gy:-0}" "${gh:-20}" "${sr:-0}" "${sg:-0}" "${sb:-0}" "$@"
    }
    # (a 600 px window: too short for kitty's blank rows between these 11 tabs whatever the font's
    # cell height, yet tall enough for all of them)
    bash scripts/test-kitty.sh k resize-os-window --width 1100 --height 600 --unit pixels >/dev/null 2>&1
    for _ in $(seq 1 20); do grep -q '^spacing: folded' "$NL_TEST_DIR/state/sidebar.txt" 2>/dev/null && break; sleep 0.25; done
    sleep 0.5
    lay="$(cat "$NL_TEST_DIR/state/sidebar.txt" 2>/dev/null)"
    read -r _ _ p1 p2 <<< "$(grep '^drawn pads: ' <<< "$lay")"
    read -r -a folded <<< "$(sed -n 's/^spacing: folded//p' <<< "$lay")"
    crow="$(sed -n 's/^button close: //p' <<< "$lay")"
    bash scripts/test-kitty.sh shot spaced null >/dev/null 2>&1
    full="$(gap_rows spaced "${folded[@]}")"
    tabs_n="$(sed -n 's/^tabs: //p' <<< "$lay" | wc -w)"
    bash scripts/test-kitty.sh k resize-os-window --width 1100 --height 760 --unit pixels >/dev/null 2>&1; sleep 1
    if [ "${p1:-0}" -gt 10 ] && [ "${p2:-0}" -gt 10 ] && [ "$tabs_n" -ge 8 ] && [ "${#folded[@]}" -eq $(( tabs_n - 1 )) ] \
        && [ "${full%/*}" = "${full#*/}" ] && [ "${full%/*}" -gt 0 ] && [ -n "$crow" ]; then
      ok "the buttons stand on half rows ($p1 ▄, $p2 ▀); a full sidebar spaces its tabs: ${#folded[@]} gaps, edge to edge ($full pixels)"
    else fail "tall buttons and spaced tabs: pads '$p1' '$p2', folded rows '${folded[*]}' of $tabs_n tabs, sidebar-coloured pixels $full"; fi
    # with room for kitty's blank rows (a smaller font) nothing is drawn between the tabs: each keeps
    # its folder line, and the blank rows are the gaps
    bash scripts/test-kitty.sh k set-font-size 8 >/dev/null 2>&1
    for _ in $(seq 1 20); do grep -q '^spacing: gaps' "$NL_TEST_DIR/state/sidebar.txt" 2>/dev/null && break; sleep 0.25; done
    sleep 0.5
    lay="$(cat "$NL_TEST_DIR/state/sidebar.txt" 2>/dev/null)"
    starts="$(sed -n 's/^tabs: //p' <<< "$lay" | tr ' ' '\n' | cut -d: -f2)"
    read -r -a between <<< "$(awk 'NR > 1 { print prev + 2 } { prev = $1 }' <<< "$starts" | tr '\n' ' ')"
    read -r -a folders <<< "$(awk '{ print $1 + 1 }' <<< "$starts" | tr '\n' ' ')"
    bash scripts/test-kitty.sh shot gaps null >/dev/null 2>&1
    gfull="$(gap_rows gaps "${between[@]}")"; ffull="$(gap_rows gaps "${folders[@]}")"
    bash scripts/test-kitty.sh k set-font-size 0 >/dev/null 2>&1; sleep 1
    for _ in $(seq 1 20); do grep -q '^spacing: folded' "$NL_TEST_DIR/state/sidebar.txt" 2>/dev/null && break; sleep 0.25; done
    glay="$lay"; lay="$(cat "$NL_TEST_DIR/state/sidebar.txt" 2>/dev/null)"     # (the steps below read it)
    if grep -q '^spacing: gaps' <<< "$glay" && [ "${#between[@]}" -gt 3 ] && [ "${gfull%/*}" = "${gfull#*/}" ] \
        && [ "${ffull%/*}" -lt "${ffull#*/}" ]; then
      ok "with room for kitty's blank rows nothing is drawn between tabs: ${#between[@]} blank rows ($gfull), folder lines kept"
    else fail "spacing with blank rows: '$(grep '^spacing' <<< "$glay")', blank rows ${between[*]} ($gfull), folder lines ($ffull)"; fi
    # a right-click on a tab says what its marks mean (kitty reports no hover over the sidebar); a
    # key puts it away. Tab 7 waits for you, runs Claude, on branch fix-parser.
    tip7() { sed -n 's/^tabs: //p' "$NL_TEST_DIR/state/sidebar.txt" | tr ' ' '\n' | sed -n 's/^7://p'; }
    read -r _ _ _ _ ch _ <<< "$(grep '^cells: ' <<< "$lay")"; ty=$(( $(tip7) * ${ch:-20} + ${ch:-20} / 2 ))
    python3 scripts/xclick.py "${NL_TEST_DISPLAY:-:97}" 150 "$ty" 3 >/dev/null 2>&1; sleep 0.8
    tip="$(cat "$NL_TEST_DIR/state/tip.txt" 2>/dev/null)"
    xkey shift; sleep 0.5
    gone="$(sed -n 's/^tab: //p' "$NL_TEST_DIR/state/tip.txt" 2>/dev/null)"
    # a click on the tooltip closes it, and doesn't go to the tab drawn under it
    python3 scripts/xclick.py "${NL_TEST_DISPLAY:-:97}" 150 "$ty" 3 >/dev/null 2>&1; sleep 0.8
    read -r _ r0 _ <<< "$(grep '^rows: ' "$NL_TEST_DIR/state/tip.txt" 2>/dev/null)"
    python3 scripts/xclick.py "${NL_TEST_DISPLAY:-:97}" 150 "$(( (${r0:-0} + 2) * ${ch:-20} + ${ch:-20} / 2 ))" >/dev/null 2>&1; sleep 0.8
    gone2="$(sed -n 's/^tab: //p' "$NL_TEST_DIR/state/tip.txt" 2>/dev/null)"
    act="$(bash scripts/test-kitty.sh k ls 2>/dev/null | python3 -c 'import json,sys; print([i+1 for i,t in enumerate(json.load(sys.stdin)[0]["tabs"]) if t["is_active"]])')"
    if grep -q "^tab: 7$" <<< "$tip" && grep -q "needs you: Claude is" <<< "$tip" && grep -q "fix-parser" <<< "$tip" \
        && [ "$gone" = none ] && [ "$gone2" = none ] && [ "$act" = "[1]" ]; then
      ok "a right-click on a tab explains its marks; a key or a click on it puts it away (the tab under it isn't clicked)"
    else fail "tab tooltip: '$(tr '\n' ' ' <<< "$tip")', after a key: '$gone', after a click on it: '$gone2', active tab $act"; fi
    # a right-click on Nine opens its menu, above it on the floor and never over it; a click on
    # Size: small makes it small (the cat-size file kitty-cat size writes) and closes the menu; Esc
    # and a click away close it without changing anything
    menuval() { sed -n "s/^$1: //p" "$NL_TEST_DIR/state/menu.txt" 2>/dev/null; }
    rclick() { python3 scripts/xclick.py "${NL_TEST_DISPLAY:-:97}" "${1:-0}" "${2:-0}" 3 >/dev/null 2>&1; }
    still() {  # until the cat stands still on the floor (cat.txt isn't written while it walks)
      for _ in $(seq 1 40); do catctl state | grep -q ' spot=floor .*path=0 ' && break; sleep 0.25; done; sleep 0.5; }
    catctl home >/dev/null; sleep 0.5; still
    read -r _ _ px0 _ <<< "$(catval cat)"; read -r cx cy <<< "$(catval click)"
    rclick "$cx" "$cy"; sleep 0.8
    m1="$(menuval menu)"; read -r _ mb <<< "$(menuval rows)"; read -r ct _ <<< "$(menuval 'cat rows')"
    read -r sx sy <<< "$(menuval 'click size small')"
    [ -n "$sx" ] && click "$sx" "$sy"; sleep 0.5; m2="$(menuval menu)"; size="$(cat "$NL_TEST_DIR/home/.config/kitty/cat-size" 2>/dev/null)"
    for _ in $(seq 1 20); do read -r _ _ px1 _ <<< "$(catval cat)"; [ "${px1:-0}" -lt "${px0:-0}" ] && break; sleep 0.25; done
    still; read -r cx cy <<< "$(catval click)"; rclick "$cx" "$cy"; sleep 0.8; m3="$(menuval menu)"
    xkey Escape; sleep 0.6; m4="$(menuval menu)"
    rclick "$cx" "$cy"; sleep 0.8; m5="$(menuval menu)"
    t1="$(sed -n 's/^tabs: //p' "$NL_TEST_DIR/state/sidebar.txt" | tr ' ' '\n' | sed -n 's/^1://p')"
    click 150 "$(( ${t1:-3} * ${ch:-20} + ${ch:-20} / 2 ))"; sleep 0.6; m6="$(menuval menu)"
    size2="$(cat "$NL_TEST_DIR/home/.config/kitty/cat-size" 2>/dev/null)"
    rm -f "$NL_TEST_DIR/home/.config/kitty/cat-size"
    bash scripts/test-kitty.sh k focus-tab --match index:0 >/dev/null 2>&1
    for _ in $(seq 1 20); do read -r _ _ px2 _ <<< "$(catval cat)"; [ "${px2:-0}" = "${px0:-x}" ] && break; sleep 0.25; done
    if [ "$m1" = "open above" ] && [ "${mb:-99}" -lt "${ct:-0}" ] && [ "$m2" = closed ] && [ "$size" = small ] \
        && [ "${px1:-0}" -lt "${px0:-0}" ] && [[ "$m3" == open* ]] && [ "$m4" = closed ] && [[ "$m5" == open* ]] \
        && [ "$m6" = closed ] && [ "$size2" = small ] && [ "$px2" = "$px0" ]; then
      ok "a right-click on the cat opens its menu above it; Size: small makes it small ($px0 → $px1 px); Esc or a click away closes it"
    else fail "cat menu: '$m1' (rows to $mb, cat from row $ct); after Size: small '$m2', cat-size '$size', $px0 → ${px1:-?} px; again '$m3', Esc '$m4', again '$m5', click away '$m6' (cat-size '$size2'); back to ${px2:-?} px"; fi
    # A running command's tab is named after its program and subcommand, never its arguments (they
    # can hold a password): in the sidebar, the search box and relaunch --status, and nothing on
    # disk holds them. The second tab runs a bash builtin: its title comes a moment before bash
    # reports the command. Both tabs are closed again (the relaunch below counts tabs).
    pm="zq7PRIVzq"; drawn_name() { sed -n 's/^drawn name: //p' "$NL_TEST_DIR/state/sidebar.txt" 2>/dev/null; }
    w1="$(bash scripts/test-kitty.sh k launch --type=tab --cwd "$NL_TEST_DIR/code/api" bash --norc 2>/dev/null)"; sleep 0.5
    bash scripts/test-kitty.sh k send-text --match "id:$w1" "API_KEY=$pm npm run deploy --token=$pm"$'\n' >/dev/null 2>&1
    bash scripts/test-kitty.sh k focus-window --match "id:$w1" >/dev/null 2>&1; sleep 1.5
    n1="$(drawn_name)"
    found="$(bash scripts/test-kitty.sh k ls 2>/dev/null | KITTY_CONFIG_DIRECTORY="$NL_TEST_DIR/home/.config/kitty" python3 -c 'import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("tf", "config/tab-finder.py"); tf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tf)
rows = tf.rows(json.load(sys.stdin))
print(" | ".join(r["name"] for r in rows if "deploy" in r["name"]), len(tf.matches(rows, sys.argv[1])))' "$pm")"
    st="$(NL_KITTY_SOCKET=unix:@ninelives-test-kitty bash scripts/kitty-relaunch.sh --status 2>&1)"
    w2="$(bash scripts/test-kitty.sh k launch --type=tab --cwd "$NL_TEST_DIR/code/api" bash --norc 2>/dev/null)"; sleep 0.5
    bash scripts/test-kitty.sh k send-text --match "id:$w2" "KEY=$pm read -t 20 v"$'\n' >/dev/null 2>&1
    bash scripts/test-kitty.sh k focus-window --match "id:$w2" >/dev/null 2>&1; sleep 1.5
    n2="$(drawn_name)"
    dry0="$(bash scripts/test-kitty.sh relaunch --dry-run 2>&1)"   # kitty's own save holds the command: deleted
    leak="$(grep -rl -- "$pm" "$NL_TEST_DIR/state" "$NL_TEST_DIR/home/.cache" 2>/dev/null | tr '\n' ' ')"
    bash scripts/test-kitty.sh k close-window --match "id:$w1" >/dev/null 2>&1
    bash scripts/test-kitty.sh k close-window --match "id:$w2" >/dev/null 2>&1; sleep 0.5
    bash scripts/test-kitty.sh k focus-tab --match index:0 >/dev/null 2>&1; sleep 0.5
    hide() { sed "s/$pm/<secret>/g" <<< "$1" | tr '\n' ' '; }
    if [[ "$n1" == *" npm run deploy "* ]] && [[ "$n2" == *" read "* ]] && [ "$found" = "npm run deploy 0" ] \
        && grep -q "npm run deploy$" <<< "$st" && [[ "$n1$n2$found$st$dry0" != *"$pm"* ]] && [ -z "$leak" ]; then
      ok "a command's tab shows 'npm run deploy' and 'read', never their arguments (sidebar, search, --status, --dry-run, files)"
    else fail "command names: sidebar '$(hide "$n1")' / '$(hide "$n2")', search '$(hide "$found")', --status '$(hide "$st")', --dry-run has it: $([[ "$dry0" == *"$pm"* ]] && echo yes || echo no), files with it: '$leak'"; fi
    # Last (it replaces the test kitty): kitty-relaunch.sh brings split tabs back. Tab 1 split
    # left | right with the right half split top / bottom (a Claude pane at the bottom, sizes not
    # even), the renamed tab 10 split top / bottom with the bottom split left | right, tab 11 split
    # and zoomed (Ctrl+Alt+Z). Compared by folder: names, layouts, split trees and sizes, panes,
    # the active pane and the active tab; tab 3's name has $ signs that must stay literal. Tab 12
    # runs Claude in a folder named "$HOME x" (kitty would expand it in --cwd), tab 13 runs a
    # resumed Claude. Claude and omp are stubs here (test-kitty.sh).
    k() { bash scripts/test-kitty.sh k "$@" 2>/dev/null; }
    wid() { k ls | python3 -c "import json,sys; print(json.load(sys.stdin)[0]['tabs'][$1]['windows'][0]['id'])"; }
    sp="$NL_TEST_DIR/code/split"; mkdir -p "$sp/a" "$sp/b" "$sp/c" "$sp/d" "$sp/e"
    w="$(wid 0)"; a="$(k launch --match "id:$w" --location=vsplit --cwd "$sp/a" bash --norc)"
    b="$(k launch --match "id:$a" --location=hsplit --cwd "$sp/b" bash --norc)"; sleep 0.3
    k send-text --match "id:$b" $'claude --resume abc-123\n'
    k resize-window --match "id:$w" --increment 8 --axis horizontal >/dev/null; k focus-window --match "id:$a"
    w="$(wid 9)"; c="$(k launch --match "id:$w" --location=hsplit --cwd "$sp/c" bash --norc)"
    k launch --match "id:$c" --location=vsplit --cwd "$sp/d" bash --norc >/dev/null; k focus-window --match "id:$w"
    w="$(wid 10)"; k launch --match "id:$w" --location=vsplit --cwd "$sp/e" bash --norc >/dev/null
    mkdir -p "$sp/\$HOME x"
    w="$(k launch --type=tab --cwd "$sp" bash --norc)"; sleep 0.3
    k send-text --match "id:$w" $'cd \'$HOME x\' && claude --resume dollar-1\n'
    w="$(k launch --type=tab --cwd "$sp/d" bash --norc)"; sleep 0.3
    k send-text --match "id:$w" $'claude --resume abc-456\n'
    k focus-tab --match index:10; k action toggle_layout stack; k focus-tab --match index:9
    k set-tab-title --match "id:$(wid 2)" 'cost $HOME ${PATH} $$'; sleep 1    # kitty expands $ in a session
    # each tab without window ids: name, layout, splits tree by folder (axis, size), panes, active pane
    desc='import json, sys
out = []
def where(w):     # like kitty: the folder of the newest foreground process (an agent under a wrapper)
    fg = [p for p in w.get("foreground_processes") or [] if p.get("cwd")]
    return max(fg, key=lambda p: p["pid"])["cwd"] if fg else w["cwd"]
for o in json.load(sys.stdin):
    for t in o["tabs"]:
        cwd = {w["id"]: where(w) for w in t["windows"]}
        st = t.get("layout_state") or {}
        g2w = {g["id"]: g["window_ids"][0] for g in st.get("all_windows", {}).get("window_groups", [])}
        def norm(p):
            if isinstance(p, dict):
                return [p.get("horizontal", True), round(p.get("bias", 0.5), 2), norm(p["one"]), norm(p.get("two"))]
            return cwd.get(g2w.get(p, p)) if p is not None else None
        out.append([t["title"] if t.get("title_overridden") else "", t["layout"], norm(st.get("pairs")),
                    len(t["windows"]), next((where(w) for w in t["windows"] if w["is_active"]), None), t["is_active"]])
print(json.dumps(out))'
    before="$(k ls | python3 -c "$desc")"
    dry="$(bash scripts/test-kitty.sh relaunch --dry-run 2>&1)"
    # The restored agents' marks must be there within 1.5 s of the new kitty's first sidebar
    # (an agent still starting when the new kitty first drew its tab used to get its mark only at
    # some later redraw, seconds later). sidebar.txt is watched while the restart runs: its
    # "kitty:" line (the writer's pid) tells the new kitty's first write from the old one's.
    side="$NL_TEST_DIR/state/sidebar.txt"; poll="$NL_TEST_DIR/marks-poll.txt"; : > "$poll"; rm -f "$poll.stop"
    oldk="$(sed -n 's/^kitty: //p' "$side" 2>/dev/null)"
    ( for _ in $(seq 1 600); do
        [ -e "$poll.stop" ] && break
        lay="$(cat "$side" 2>/dev/null)"
        printf '%s|%s|%s|%s\n' "$(date +%s.%N)" "$(sed -n 's/^kitty: //p' <<< "$lay")" \
          "$(sed -n 's/^shown: //p' <<< "$lay")" "$(sed -n 's/^agents: //p' <<< "$lay")" >> "$poll"
        sleep 0.05
      done ) &
    poller=$!
    if out="$(bash scripts/test-kitty.sh relaunch 2>&1)"; then
      sleep 1.6; touch "$poll.stop"; wait "$poller" 2>/dev/null   # (watch past the 1.5 s)
      # (agents: lists the tabs shown, so only those count)
      marks="$(python3 - "$poll" "$oldk" <<'PY'
import sys
rows = [l.rstrip("\n").split("|") for l in open(sys.argv[1], encoding="utf-8")]
new = [(float(t), s.split(), a.split()) for t, k, s, a in (r for r in rows if len(r) == 4) if k and k != sys.argv[2]]
if not new:
    print("fail the new kitty never wrote sidebar.txt")
    sys.exit()
t0, last = new[0][0], ""
for t, shown, agents in new:
    if t > t0 + 1.5:
        break
    want = [m for m in ("3:π", "12:✳", "13:✳") if m.split(":")[0] in shown]
    last = f"shown {' '.join(shown)}; agents {' '.join(agents) or 'none'}"
    if want and all(m in agents for m in want):
        print(f"ok {t - t0:.1f} s after the new sidebar ({' '.join(want)})")
        sys.exit()
print(f"fail not all marks 1.5 s after the new sidebar ({last})")
PY
)"
      if [ "${marks%% *}" = ok ]; then ok "after the restart every shown agent tab has its mark: ${marks#ok }"
      else fail "agent marks after the restart: ${marks#fail }"; fi
      after="$(k ls | python3 -c "$desc")"
      k focus-tab --match index:10; k action toggle_layout stack; sleep 0.5      # unzoom tab 11
      unzoomed="$(k ls | python3 -c 'import json,sys; t=json.load(sys.stdin)[0]["tabs"][10]; print(t["layout"], len(t["layout_state"].get("pairs", {})))')"
      resumed="$(grep -c "claude --resume abc-123" "$NL_TEST_DIR/agents.log" 2>/dev/null)"
      resumed2="$(grep -c "claude --resume dollar-1" "$NL_TEST_DIR/agents.log" 2>/dev/null)"
      splits="$(python3 -c 'import json,sys; print(sum(1 for t in json.loads(sys.argv[1]) if t[3] > 1))' "$after")"
      if [ -n "$before" ] && [ "$before" = "$after" ] && [ "$splits" = 3 ] && [ "$unzoomed" = "splits 2" ] \
          && [ "$resumed" = 2 ] && [ "$resumed2" = 2 ]; then
        ok "kitty-relaunch.sh brings back $splits split tabs (layout, sizes, folders, Claude pane, active pane, zoom; a \$ folder)"
      else fail "relaunch with splits: unzoomed '$unzoomed', Claude resumed $resumed and $resumed2 of 2; before $before; after $after"; fi
      # --dry-run and the log list what the session file opens, pane by pane (folder, command)
      sess="$NL_TEST_DIR/home/.cache/ninelives/kitty-relaunch.kitty-session"
      logged="$(sed -n '/ reopening [0-9]* tabs/,/ closing old kitty/p' <<< "$out" | sed '1d;$d')"
      # (the parsers are the unit tests' own: tests/test_kitty_tabs.py launches, shown, agrees)
      match="$(python3 -c 'import importlib.util, sys
spec = importlib.util.spec_from_file_location("t", "tests/test_kitty_tabs.py"); t = importlib.util.module_from_spec(spec)
spec.loader.exec_module(t)
said = t.shown(sys.stdin.read().splitlines())
got = t.launches(open(sys.argv[1], encoding="utf-8").read().splitlines())
bad = [(f, w, c, cmd) for (_, c, cmd), (f, w) in zip(got, said)
       if c != f or not t.agrees(w, cmd.split(" 2>/dev/null; ", 1)[1] if cmd.startswith("cd -- ") else cmd)]
print(len(got), "ok" if said and len(got) == len(said) and not bad else f"{len(said)} shown; {bad[:2]}")' "$sess" <<< "$dry")"
      if [ "$dry" = "$logged" ] && [ "${match#* }" = ok ]; then
        ok "--dry-run, the log and the session file agree on all ${match% *} panes"
      else fail "dry-run vs session: $match; dry-run and log differ: $(diff <(echo "$dry") <(echo "$logged") | head -4 | tr '\n' ' ')"; fi
      # the sidebar's agent marks come back (omp in tab 3, Claude in 12 and 13): resumed agents run
      # under launch --hold (kitten, then bash -lc, then the agent: one process group led by
      # kitten), tab 12's under kitten run-shell
      marks=""
      for i in 2 11 12 0 2 11 12 0 2 11 12; do
        k focus-tab --match "index:$i"; sleep 0.8
        marks="$(sed -n 's/^agents: //p' "$NL_TEST_DIR/state/sidebar.txt" 2>/dev/null)"
        grep -qw "3:π" <<< "$marks" && grep -qw "12:✳" <<< "$marks" && grep -qw "13:✳" <<< "$marks" && break
      done
      if grep -qw "3:π" <<< "$marks" && grep -qw "12:✳" <<< "$marks" && grep -qw "13:✳" <<< "$marks"; then
        ok "restored agents keep their sidebar marks (omp π, Claude ✳; $marks)"
      else fail "agent marks after the restart: '$marks' (want 3:π 12:✳ 13:✳)"; fi
      # a second restart from here brings the restored agents back again, each in its folder
      # (kitty reports kitten's folder for tab 12 while its Claude runs: kitten run-shell --cwd says)
      dry2="$(bash scripts/test-kitty.sh relaunch --dry-run 2>&1)"
      if grep -A1 -F "/split/\$HOME x" <<< "$dry2" | grep -q "claude --resume dollar-1" \
          && grep -A1 -E "/split/d$" <<< "$dry2" | grep -q "claude --resume abc-456" \
          && grep -A1 -E "/split/b$" <<< "$dry2" | grep -q "claude --resume abc-123"; then
        ok "a second restart would resume the restored agents, each in its folder"
      else fail "second restart's plan: $(grep -B1 'claude' <<< "$dry2" | tr '\n' ' ')"; fi
      # restored shells are kitty's own, with shell integration: prompt marks, so the last
      # command's output can be read back (Ctrl+Shift+G); and so is the shell an agent leaves
      # behind when it exits (tab 13: --hold; tab 12: kitten run-shell in the $ folder)
      wins="$(k ls | python3 -c 'import json, sys
for t in json.load(sys.stdin)[0]["tabs"]:
    for w in t["windows"]:
        if w["cwd"].endswith(("/split/a", "/split/c", "/code/notes")): print(w["id"], w["cwd"]); break' | head -3)"
      for i in 11 12; do k send-text --match "id:$(wid $i)" $'\x04'; done; sleep 1.5      # the Claude stubs exit
      integrated=0; checked=0; why=""
      while read -r id _; do
        [ -n "$id" ] || continue
        checked=$((checked + 1))
        k send-text --match "id:$id" $'echo nl-marker-$((6*7))\n'; sleep 0.6
        got="$(k get-text --match "id:$id" --extent last_cmd_output)"
        if [ "$got" = nl-marker-42 ]; then integrated=$((integrated + 1)); else why="$why $id:'$got'"; fi
      done <<< "$(printf '%s\n' "$wins"; echo "$(wid 11) tab-12"; echo "$(wid 12) tab-13")"
      held="$(k ls | python3 -c 'import json, sys
t = json.load(sys.stdin)[0]["tabs"]; print(t[11]["windows"][0]["cwd"].endswith("/split/$HOME x"), t[12]["windows"][0]["at_prompt"])')"
      if [ "$checked" -ge 4 ] && [ "$integrated" = "$checked" ] && [ "$held" = "True True" ]; then
        ok "restored shells have kitty's shell integration ($integrated shells: last command output read back, the agents' too)"
      else fail "shell integration after the restart: $integrated of $checked;$why; \$ tab in its folder / at prompt: $held"; fi
      # and the sidebar (and the search box, same rule) names restored plain shells by their folder
      names="$(k ls | python3 -c 'import importlib.util, json, os, sys
spec = importlib.util.spec_from_file_location("tf", "config/tab-finder.py"); tf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tf)
data = json.load(sys.stdin); rows = tf.rows(data)
plain = [(r["name"], os.path.basename(next(w for w in t["windows"] if w["is_active"])["cwd"]))
         for r, t in zip(rows, data[0]["tabs"])
         if not t.get("title_overridden") and len(t["windows"]) == 1 and t["windows"][0].get("at_prompt")]
print(len(plain), "ok" if plain and all(n == f for n, f in plain) else plain)')"
      if [ "${names#* }" = ok ]; then ok "restarted plain shells are named by their folder (${names% *} tabs)"
      else fail "restarted plain shells' names: $names"; fi
      # the restart's own marker must not reach the new kitty (it did once: the next restart from a
      # tab then ran in the foreground and died with the old kitty)
      kpid="$(pgrep -f -- "[-]-listen-on unix:@ninelives-test-kitty" | head -1)"
      # nor its lock: a kitty holding it turned every later restart away
      if [ -n "$kpid" ] && ! tr '\0' '\n' < "/proc/$kpid/environ" | grep -q "^_KR_DETACHED=" \
          && ! ls -l "/proc/$kpid/fd" 2>/dev/null | grep -q "kitty-relaunch.*lock"; then
        ok "the restarted kitty doesn't inherit the restart's internals (its marker, its lock)"
      else fail "the restarted kitty inherited _KR_DETACHED or the restart's lock (pid ${kpid:-none})"; fi
      # the window Nine sends its pictures through closes (its tab closes): the next bubble goes
      # through another open window, not drawn as a solid black box (it was, before v1.4.6)
      catctl day >/dev/null; catctl freeze >/dev/null; catctl home >/dev/null; sleep 3
      bwid="$(catctl state | sed -n 's/.* wid=\([0-9]*\).*/\1/p' | tail -1)"
      if [ -n "$bwid" ] && [ "$bwid" != 0 ]; then
        k close-window --match "id:$bwid" >/dev/null 2>&1; sleep 1.5
        read -r cx cy <<< "$(catval click)"; click "$cx" "$cy"; sleep 3
        bst="$(catctl state | tail -1)"
        read -r _ px _ cw _ cols <<< "$(grep '^cells: ' "$NL_TEST_DIR/state/sidebar.txt")"
        px=$(( ${px:-0} + ${cw:-10} * ${cols:-31} ))
        rm -f "$NL_TEST_DIR/shots/no-black.png"
        bash scripts/test-kitty.sh shot no-black null >/dev/null 2>&1
        blk="$(ffmpeg -loglevel error -i "$NL_TEST_DIR/shots/no-black.png" -vf "crop=$px:ih:0:0" -f rawvideo -pix_fmt rgb24 - 2>/dev/null \
          | python3 -c 'import sys; d = sys.stdin.buffer.read()
print(sum(1 for i in range(0, len(d) - 2, 3) if d[i] < 8 and d[i + 1] < 8 and d[i + 2] < 8) if len(d) > 3000 else "no picture")')"
        if grep -q "bubble=picture" <<< "$bst" && ! grep -q " wid=$bwid " <<< "$bst" && [[ "$blk" =~ ^[0-9]+$ ]] && [ "$blk" -lt 200 ]; then
          ok "after the window Nine drew through closes, its bubble is drawn, not a black box ($blk black pixels)"
        else fail "bubble after its window closed: ${blk:-no picture} (black pixels in the sidebar); cat: $bst"; fi
      else fail "no window for Nine's pictures: $(catctl state | tail -1)"; fi
    else touch "$poll.stop"; fail "relaunch: $(tail -3 <<< "$out")"; fi
  else fail "test kitty did not start"; fi
fi

echo "Upgrade in place"
# install.sh over a kitty that keeps running the last release's tab_bar.py (what you do before you
# restart): that old code loads nine.py, cat-helper.py and the frames lazily, so it must keep
# working with the new ones; then the restart moves it onto the new tab_bar.py
prev="$(git describe --tags --abbrev=0 --match 'v[0-9]*' HEAD^ 2>/dev/null)"
if [ "$QUICK" = 1 ]; then skip "--quick"
elif [ -z "$prev" ] || ! command -v kitty >/dev/null || ! command -v Xvfb >/dev/null || ! command -v ffmpeg >/dev/null; then
  skip "needs a release tag before HEAD, kitty, Xvfb and ffmpeg"
else
  [ -n "${NL_STARTED:-}" ] && bash scripts/test-kitty.sh stop
  mkdir -p "$TMP/prev"; git archive "$prev" | tar -x -C "$TMP/prev"
  export NL_TEST_DIR="$TMP/upgrade"
  conf="$NL_TEST_DIR/home/.config/kitty"
  if bash "$TMP/prev/scripts/test-kitty.sh" start dark >/dev/null 2>&1; then
    NL_STARTED=1; sleep 4
    catctl() { bash scripts/test-kitty.sh k kitten "$REPO/tests/cat_ctl.py" "$@" 2>/dev/null; }
    echo off > "$conf/cat-talk"; catctl day >/dev/null; catctl freeze >/dev/null
    if HOME="$NL_TEST_DIR/home" KITTY_CONFIG_DIRECTORY="$conf" bash scripts/install.sh >/dev/null 2>&1; then
      echo off > "$conf/cat-talk"
      visits=""
      catctl walk 150 >/dev/null; sleep 2; visits+="$(catctl visit)"; sleep 5; catctl home >/dev/null; sleep 4
      echo he > "$conf/cat-gender"; echo medium > "$conf/cat-size"; sleep 2      # frames it hasn't read yet
      visits+="$(catctl visit)"; sleep 5; catctl home >/dev/null; sleep 4
      # a config reload (Ctrl+Shift+F5, which install.sh suggests) runs the new tab_bar.py under the
      # old patches, which reach it through the kitty.tab_bar hooks
      # (tab_bar.py writes tab_bar.running at every load: its time moving shows the reload ran it)
      t0="$(stat -c %y "$NL_TEST_DIR/state/tab_bar.running" 2>/dev/null)"; sleep 1.1
      bash scripts/test-kitty.sh k load-config >/dev/null 2>&1 && reloaded=yes || reloaded="load-config failed"
      # (kitty runs the new tab_bar.py when it next draws the sidebar: give it up to 10 s)
      for _ in $(seq 20); do
        [ "$(stat -c %y "$NL_TEST_DIR/state/tab_bar.running" 2>/dev/null)" != "$t0" ] && break; sleep 0.5
      done
      [ "$reloaded" = yes ] && [ "$(stat -c %y "$NL_TEST_DIR/state/tab_bar.running" 2>/dev/null)" = "$t0" ] \
        && reloaded="the reload didn't run tab_bar.py"
      sleep 1
      catctl day >/dev/null; catctl freeze >/dev/null
      catctl walk 120 >/dev/null; sleep 2; visits+="$(catctl visit)"; sleep 5; catctl home >/dev/null; sleep 4
      state="$(catctl state)"
      errs="$(grep -ci 'traceback\|invalid tab title' "$NL_TEST_DIR/kitty.log")"
      if [ "$errs" = 0 ] && [ "$reloaded" = yes ] && [ "$(grep -o visiting <<< "$visits" | wc -l)" = 3 ] \
          && grep -q "^mode=floor" <<< "$state" && ! grep -q "failed=True" <<< "$state"; then
        ok "$prev's running sidebar keeps working after install.sh puts this version's files under it (walks, visits, he, medium), and after a config reload"
      else fail "$prev running over this install: $errs error(s) in $NL_TEST_DIR/kitty.log; reload: $reloaded; visits: $(grep -o visiting <<< "$visits" | wc -l) of 3; cat: $state"; fi
      rm -f "$NL_TEST_DIR/state/tab_bar.running"      # (only the new kitty may write the one that counts)
      if out="$(bash scripts/test-kitty.sh relaunch 2>&1)"; then
        for _ in $(seq 40); do [ -s "$NL_TEST_DIR/state/tab_bar.running" ] && \
          [ "$(cat "$NL_TEST_DIR/state/tab_bar.running")" = "$(sha256sum < "$conf/tab_bar.py" | cut -d' ' -f1)" ] && break
          sleep 0.5; done
        if [ "$(cat "$NL_TEST_DIR/state/tab_bar.running" 2>/dev/null)" = "$(sha256sum < "$conf/tab_bar.py" | cut -d' ' -f1)" ]; then
          ok "the restart moves it onto this version's tab_bar.py"
        else fail "after the restart the kitty runs $(cat "$NL_TEST_DIR/state/tab_bar.running" 2>/dev/null), not the installed tab_bar.py"; fi
      else fail "relaunch after the upgrade: $(tail -3 <<< "$out")"; fi
    else fail "install.sh over $prev failed"; fi
  else fail "test kitty did not start on $prev"; fi
fi

echo
if [ "$fails" = 0 ]; then echo "All checks passed."; else echo "$fails check(s) failed."; exit 1; fi
