# odd-things.py: the "Odd things" checks of scripts/check.sh (a pull request shouldn't slip these in),
# run on a git checkout: python3 scripts/odd-things.py REPO. It reads what git has staged (the index
# and its blobs), so a working copy that differs can't hide anything, and NUL-separated, so odd names
# come through as they are. It prints one line per result, "kind<TAB>text" (ok, fail, detail, skip),
# for check.sh to show; each failure lists the files and the fix. tests/test_odd_things.py plants one
# violation per rule. The Tripwire (.github/workflows/tripwire.yml) guards this file.
import ast, re, shlex, subprocess, sys
repo = sys.argv[1]
def emit(kind, text):        # one line per message, for check.sh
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
        funcs, mods = set(), set()   # only names this file binds to the real importlib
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
           hits, "no new dependencies or network access; the list is in scripts/odd-things.py")
    report("no dynamic imports (__import__, importlib.import_module)", dyn, "import it by name at the top")

# 5. Scripts stay per user: no sudo, nothing downloaded piped into a shell, no writes into system
#    folders. (Not this script, which names them. scripts/ci-apt.sh and scripts/ci-ffmpeg.sh install
#    packages on the Gauntlet's throwaway runner and may use sudo: SUDO_OK.)
SUDO_OK = {"scripts/ci-apt.sh", "scripts/ci-ffmpeg.sh"}
shells = [f for f in text if f not in ("scripts/check.sh", "scripts/odd-things.py") and (f.endswith(".sh") or
          re.match(r"#!\s*\S*(/|env\s+)(ba|z|da|k)?sh\b", text[f]))]
rules = [(re.compile(r"(^|[;&|({`]|\$\()\s*sudo\b|\b(then|else|do|if|elif|while|until|exec|time|xargs|env|command|nohup)\s+sudo\b|(^|\s)!\s+sudo\b"), "sudo"),
         (re.compile(r"\b(curl|wget)\b[^#\n]*\|\s*(sudo\s+)?(env\s+)?(ba|z|da|k)?sh\b"
                     r"|\b(ba|z|da|k)?sh\b[^#\n]*(<\(|\$\()\s*(curl|wget)\b"), "a download run by a shell"),
         # a write into a system folder: a redirect, a command that writes to every path it's given, or
         # the destination (the last operand) of a copy; reading from /etc into $HOME is fine
         # (a redirect's target starts with '>(' or with neither '>' nor '(', so '>>x' and '>>(x' parse one
         # way only: CodeQL py/redos)
         (re.compile(r"([0-9&]?>>?\|?)\s*[\"']?/(etc|usr|opt|var|boot)(/|[\"'\s;]|$)"
                     r"|\b(tee|touch|mkdir|chmod|chown|rm|truncate|mv)\b[^#;&|\n]*\s[\"']?/(etc|usr|opt|var|boot)(/|[\"'\s;]|$)"
                     r"|\b(cp|install|ln|rsync)\b[^#;&|\n]*\s[\"']?/(etc|usr|opt|var|boot)(/[^\s;&|#>]*)?[\"']?(\s+[0-9&]?>>?\s*(>\(|[^\s>(])\S*)*\s*($|[;&|#])"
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
#    pull_request_target (which runs with the repo's secrets) only in the Tripwire and the welcome note,
#    which never check out or run a pull request's code.
hits = []
# the Tripwire reads file names and labels; the welcome note posts a comment (a fork's PR gets no token
# that may comment otherwise). Neither may check out code.
PULL_REQUEST_TARGET_OK = {".github/workflows/tripwire.yml", ".github/workflows/welcome.yml"}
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
        if f not in PULL_REQUEST_TARGET_OK:
            hits.append(f"{f}: pull_request_target (only tripwire.yml and welcome.yml may use it)")
        elif checkout.search(code):
            hits.append(f"{f}: checks out code ({checkout.search(code).group()}) under pull_request_target")
report("workflows pin every action and keep pull request code away from secrets", hits,
       "pin actions to a 40-character commit SHA; use pull_request")
