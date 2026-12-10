"""The GitHub repo bots' own logic: welcome.yml's script (run as it is in the workflow, against a fake
`gh`) greets only someone's first issue or first pull request, and never a bot; and the All
Contributors settings give no credit a symbol that check.sh's hidden-character rule would reject."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
WELCOME = os.path.join(ROOT, ".github", "workflows", "welcome.yml")

# A stand-in for `gh api`: the issues list (filtered by creator, as GitHub does) through the real
# jq, and a POSTed comment recorded in $FAKE_POSTS.
FAKE_GH = r'''#!/usr/bin/env python3
import json, os, subprocess, sys, urllib.parse
args = sys.argv[1:]
assert args[0] == "api", args
if "-X" in args:
    url = [a for a in args[1:] if a.startswith("repos/")][0]
    body = args[args.index("-f") + 1].split("=", 1)[1]
    with open(os.environ["FAKE_POSTS"], "a") as f:
        f.write(json.dumps({"url": url, "body": body}) + "\n")
    print("{}")
    sys.exit(0)
url = [a for a in args if a.startswith("repos/")][0]
creator = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["creator"][0]
with open(os.environ["FAKE_ISSUES"]) as f:
    items = [i for i in json.load(f) if i["user"]["login"] == creator]
jq = args[args.index("--jq") + 1]
sys.exit(subprocess.run(["jq", "-r", jq], input=json.dumps(items), text=True).returncode)
'''


def welcome_script():
    """The `run: |` block of welcome.yml, dedented."""
    with open(WELCOME, encoding="utf-8") as f:
        lines = f.read().splitlines()
    start = next(n for n, l in enumerate(lines) if re.match(r"^\s+run: \|\s*$", l)) + 1
    indent = len(lines[start]) - len(lines[start].lstrip())
    block = []
    for l in lines[start:]:
        if l.strip() and len(l) - len(l.lstrip()) < indent:
            break
        block.append(l)
    return textwrap.dedent("\n".join(block)) + "\n"


def issue(number, login, pr=False):
    item = {"number": number, "user": {"login": login}}
    if pr:
        item["pull_request"] = {"url": f"https://example.invalid/pulls/{number}"}
    return item


@unittest.skipUnless(shutil.which("jq") and shutil.which("bash"), "needs jq and bash")
class Welcome(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        os.mkdir(os.path.join(d, "bin"))
        gh = os.path.join(d, "bin", "gh")
        with open(gh, "w") as f:
            f.write(FAKE_GH)
        os.chmod(gh, 0o755)
        self.issues = os.path.join(d, "issues.json")
        self.posts = os.path.join(d, "posts.jsonl")
        self.script = os.path.join(d, "welcome.sh")
        with open(self.script, "w") as f:
            f.write(welcome_script())

    def tearDown(self):
        self.tmp.cleanup()

    def run_it(self, existing, event, number, author, author_type="User"):
        with open(self.issues, "w") as f:
            json.dump(existing, f)
        env = dict(os.environ, PATH=os.path.join(self.tmp.name, "bin") + os.pathsep + os.environ["PATH"],
                   FAKE_ISSUES=self.issues, FAKE_POSTS=self.posts, REPO="o/r",
                   EVENT=event, NUMBER=str(number), AUTHOR=author, AUTHOR_TYPE=author_type)
        r = subprocess.run(["bash", self.script], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        if not os.path.exists(self.posts):
            return []
        with open(self.posts) as f:
            posts = [json.loads(l) for l in f]
        os.remove(self.posts)
        return posts

    def test_a_first_pull_request_is_welcomed_even_after_issues(self):
        posts = self.run_it([issue(3, "ann"), issue(7, "ann", pr=True)], "pull_request_target", 7, "ann")
        self.assertEqual([p["url"] for p in posts], ["repos/o/r/issues/7/comments"])
        self.assertIn("first pull request", posts[0]["body"])

    def test_a_second_pull_request_is_not(self):
        existing = [issue(5, "ann", pr=True), issue(9, "ann", pr=True)]
        self.assertEqual(self.run_it(existing, "pull_request_target", 9, "ann"), [])

    def test_a_first_issue_after_pull_requests_is_welcomed_and_a_second_is_not(self):
        existing = [issue(5, "ann", pr=True), issue(6, "ann"), issue(8, "ann")]
        posts = self.run_it(existing, "issues", 6, "ann")
        self.assertEqual(len(posts), 1)
        self.assertIn("first issue", posts[0]["body"])
        self.assertEqual(self.run_it(existing, "issues", 8, "ann"), [])

    def test_someone_elses_history_doesnt_count(self):
        existing = [issue(2, "bob", pr=True), issue(4, "ann", pr=True)]
        self.assertEqual(len(self.run_it(existing, "pull_request_target", 4, "ann")), 1)

    def test_bots_get_no_welcome(self):
        self.assertEqual(self.run_it([issue(4, "dependabot[bot]", pr=True)], "pull_request_target", 4,
                                     "dependabot[bot]", "Bot"), [])


class AllContributors(unittest.TestCase):
    def test_no_credit_symbol_has_a_hidden_character(self):
        """All Contributors' own mentoring emoji holds a zero-width joiner (U+200D), which the
        hidden-character check rejects in README.md, so .all-contributorsrc gives it another."""
        with open(os.path.join(ROOT, ".all-contributorsrc"), encoding="utf-8") as f:
            conf = json.load(f)
        hidden = re.compile("[\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")
        self.assertIn("mentoring", conf.get("types", {}))
        for name, t in conf["types"].items():
            self.assertFalse(hidden.search(t["symbol"]), name)
            self.assertTrue(t.get("description"), name)   # a type here replaces the default whole



class PlainWordsFirst(unittest.TestCase):
    """Every issue form and the pull request template open in plain words (what, type, who notices,
    why) and keep the technical part for the end, so anyone can tell what a change is about."""

    def test_issue_forms_open_with_plain_words_type_and_who(self):
        folder = os.path.join(ROOT, ".github", "ISSUE_TEMPLATE")
        forms = [f for f in sorted(os.listdir(folder)) if f.endswith(".yml") and f != "config.yml"]
        self.assertTrue(forms)
        for name in forms:
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                ids = re.findall(r"^    id: (\S+)$", f.read(), re.M)
            self.assertEqual(ids[:3], ["plain", "type", "who"], name)

    def test_the_pull_request_template_runs_from_plain_to_technical(self):
        with open(os.path.join(ROOT, ".github", "pull_request_template.md"), encoding="utf-8") as f:
            heads = re.findall(r"^## (.+)$", f.read(), re.M)
        self.assertEqual(heads, ["In plain words", "Type", "Who notices", "Why", "What changed",
                                 "How it was checked", "Technical details"])

    def test_agents_md_asks_for_the_same_order(self):
        with open(os.path.join(ROOT, "AGENTS.md"), encoding="utf-8") as f:
            text = f.read()
        order = ["**In plain words**", "**Type**", "**Who notices**", "**Why**", "**How it was checked**",
                 "**Technical details**"]
        where = [text.find(w) for w in order]
        self.assertNotIn(-1, where)
        self.assertEqual(where, sorted(where))

if __name__ == "__main__":
    unittest.main()
