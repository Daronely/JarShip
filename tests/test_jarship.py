"""JarShip unit tests — `python3 -m unittest discover -s tests -v`."""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import jarship  # noqa: E402


def write(path, content, mode=None):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)
    if mode is not None:
        os.chmod(path, mode)


class TestGitignorePatterns(unittest.TestCase):
    def test_parse_skips_comments_and_blanks(self):
        lines = ["# a comment", "", "   ", "*.pyc", "!keep.pyc", "build/"]
        self.assertEqual(jarship.parse_gitignore_lines(lines),
                         ["*.pyc", "!keep.pyc", "build/"])

    def test_dir_only_never_matches_a_top_level_file(self):
        self.assertFalse(jarship.is_ignored("logs", ["logs/"]))
        self.assertTrue(jarship.is_ignored("logs", ["logs/"], is_dir=True))

    def test_dir_only_matches_contents_at_any_depth(self):
        self.assertTrue(jarship.is_ignored("logs/x.txt", ["logs/"]))
        self.assertTrue(jarship.is_ignored("a/logs/x.txt", ["logs/"]))
        self.assertFalse(jarship.is_ignored("x/logs.txt", ["logs/"]))

    def test_bare_pattern_matches_any_segment(self):
        self.assertTrue(jarship.is_ignored("x/y.pyc", ["*.pyc"]))
        self.assertTrue(jarship.is_ignored("node_modules/foo/bar.js", ["node_modules/"]))
        self.assertFalse(jarship.is_ignored("src/app.py", ["*.pyc"]))

    def test_leading_slash_anchors_to_root(self):
        self.assertTrue(jarship.is_ignored("dist/x.js", ["/dist"]))
        self.assertTrue(jarship.is_ignored("dist", ["/dist"]))
        self.assertFalse(jarship.is_ignored("src/dist/x.js", ["/dist"]))

    def test_inner_slash_anchors_to_root(self):
        self.assertTrue(jarship.is_ignored("docs/build/x.html", ["docs/build"]))
        self.assertFalse(jarship.is_ignored("build/x.html", ["docs/build"]))
        self.assertFalse(jarship.is_ignored("src/docs/build/x.html", ["docs/build"]))

    def test_negation_last_match_wins(self):
        self.assertTrue(jarship.is_ignored("a.pyc", ["*.pyc"]))
        self.assertFalse(jarship.is_ignored("keep.pyc", ["*.pyc", "!keep.pyc"]))
        self.assertTrue(jarship.is_ignored("keep.pyc", ["!keep.pyc", "*.pyc"]))


class TestCollectFiles(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="jarship-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def test_default_ignores(self):
        write(os.path.join(self.root, "app.py"), "print('hi')\n")
        write(os.path.join(self.root, ".env"), "TOKEN=abc\n")
        os.makedirs(os.path.join(self.root, ".git"))
        write(os.path.join(self.root, ".git", "config"), "[core]\n")
        os.makedirs(os.path.join(self.root, "__pycache__"))
        write(os.path.join(self.root, "__pycache__", "app.pyc"), "junk")
        files = jarship.collect_files(self.root)
        self.assertEqual([rel for rel, _ in files], ["app.py"])

    def test_gitignore_and_negation(self):
        write(os.path.join(self.root, ".gitignore"), "*.log\n!keep.log\n")
        write(os.path.join(self.root, "a.log"), "x")
        write(os.path.join(self.root, "keep.log"), "x")
        write(os.path.join(self.root, "notes.txt"), "x")
        files = jarship.collect_files(self.root, jarship.load_gitignore(self.root))
        self.assertEqual([rel for rel, _ in files],
                         [".gitignore", "keep.log", "notes.txt"])

    def test_gitignore_only_mode_drops_defaults(self):
        write(os.path.join(self.root, ".env"), "TOKEN=abc\n")
        write(os.path.join(self.root, ".gitignore"), "*.log\n")
        files = jarship.collect_files(self.root, jarship.load_gitignore(self.root),
                                      use_defaults=False)
        rels = [rel for rel, _ in files]
        self.assertIn(".env", rels)
        self.assertIn(".gitignore", rels)

    def test_nested_directories_and_order(self):
        os.makedirs(os.path.join(self.root, "src", "deep"))
        write(os.path.join(self.root, "README.md"), "# x\n")
        write(os.path.join(self.root, "src", "main.py"), "x = 1\n")
        write(os.path.join(self.root, "src", "deep", "z.py"), "y = 2\n")
        files = jarship.collect_files(self.root)
        self.assertEqual([rel for rel, _ in files],
                         ["README.md", "src/deep/z.py", "src/main.py"])


class TestSecretScan(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="jarship-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def _scan(self, files):
        return jarship.scan_secrets(self.root, files)

    def test_clean_files_pass(self):
        write(os.path.join(self.root, "ok.py"), "token = os.environ['TOKEN']\n")
        self.assertEqual(self._scan([("ok.py", 10)]), [])

    def test_detects_github_tokens(self):
        write(os.path.join(self.root, "leak.txt"),
              "line one\nthe token is ghp_0123456789abcdefghijklmnopqrstuvwxyz\n")  # jarship:allow fixture
        hits = self._scan([("leak.txt", 60)])
        self.assertEqual(len(hits), 1)
        rel, lineno, kind, red = hits[0]
        self.assertEqual((rel, lineno), ("leak.txt", 2))
        self.assertIn("ghp_", kind)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", red)

    def test_detects_aws_and_private_keys(self):
        write(os.path.join(self.root, "aws.txt"), "AKIAIOSFODNN7EXAMPLE\n")  # jarship:allow fixture
        write(os.path.join(self.root, "key.pem"),
              "-----BEGIN RSA PRIVATE KEY-----\nMIIE...\n")  # jarship:allow fixture
        hits = self._scan([("aws.txt", 20), ("key.pem", 32)])
        kinds = {kind for _, _, kind, _ in hits}
        self.assertIn("AWS access key ID", kinds)
        self.assertIn("private key block", kinds)

    def test_binary_files_are_skipped(self):
        path = os.path.join(self.root, "blob.bin")
        with open(path, "wb") as fh:
            fh.write(b"\x00\x01ghp_" + b"a" * 40 + b"\x00")
        self.assertEqual(self._scan([("blob.bin", 48)]), [])

    def test_allow_marker_exempts_a_line(self):
        write(os.path.join(self.root, "fixture.txt"),
              "token = ghp_0123456789abcdefghijklmnopqrstuvwxyz  # jarship:allow\n")
        self.assertEqual(self._scan([("fixture.txt", 64)]), [])

    def test_missing_file_is_ignored(self):
        self.assertEqual(self._scan([("gone.txt", 5)]), [])


class TestHelpers(unittest.TestCase):
    def test_file_mode(self):
        fd, path = tempfile.mkstemp()
        os.close(fd)
        self.addCleanup(os.unlink, path)
        self.assertEqual(jarship.file_mode(path), "100644")
        os.chmod(path, 0o755)
        self.assertEqual(jarship.file_mode(path), "100755")

    def test_human(self):
        self.assertEqual(jarship._human(512), "512 B")
        self.assertEqual(jarship._human(2048), "2.0 KB")
        self.assertEqual(jarship._human(5 * 1024 * 1024 + 300 * 1024), "5.3 MB")

    def test_split_topics(self):
        self.assertIsNone(jarship._split_topics(None))
        self.assertIsNone(jarship._split_topics(""))
        self.assertEqual(jarship._split_topics("Python, CLI , GitHub-API"),
                         ["python", "cli", "github-api"])


class FakeApi:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def request(self, method, path, body=None, allow_404=False):
        self.calls.append((method, path, body))
        val = self.responses.get((method, path), "missing")
        if val == "missing":
            if allow_404:
                return None
            raise AssertionError(f"unexpected call {method} {path}")
        if val == "404":
            if allow_404:
                return None
            raise AssertionError(f"unexpected 404 {method} {path}")
        if val == "409":
            raise jarship.ApiError(method, path, 409, "Git Repository is empty.")
        return val


def body_of(api, method, path):
    for m, p, b in api.calls:
        if (m, p) == (method, path):
            return b
    raise AssertionError(f"no call {method} {path}")


def make_project(tmpdir):
    write(os.path.join(tmpdir, "README.md"), "# Demo\n")
    write(os.path.join(tmpdir, "app.py"), "print('demo')\n")
    return [("README.md", 8), ("app.py", 15)]


class TestShipFlows(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="jarship-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        make_project(self.root)
        self.lines = []
        self.log = self.lines.append

    def _args(self, **kw):
        argv = ["--repo", "Demo", "--dir", self.root]
        if kw.get("desc"):
            argv += ["--desc", kw["desc"]]
        if kw.get("topics"):
            argv += ["--topics", kw["topics"]]
        if kw.get("dry_run"):
            argv += ["--dry-run"]
        if kw.get("allow_secrets"):
            argv += ["--allow-secrets"]
        return jarship.build_parser().parse_args(argv)

    def test_dry_run_needs_no_token_and_changes_nothing(self):
        old = os.environ.pop("GITHUB_TOKEN", None)
        try:
            rc = jarship.run(self._args(dry_run=True), log=self.log)
        finally:
            if old is not None:
                os.environ["GITHUB_TOKEN"] = old
        self.assertEqual(rc, 0)
        self.assertTrue(any("dry run" in l for l in self.lines))
        self.assertTrue(any(l.startswith("  would ship README.md") for l in self.lines))

    def test_secrets_abort_before_any_api_call(self):
        write(os.path.join(self.root, "leak.env"),
              "token=ghp_0123456789abcdefghijklmnopqrstuvwxyz\n")  # jarship:allow fixture
        api = FakeApi({})
        rc = jarship.run(self._args(allow_secrets=False), log=self.log, api=api)
        self.assertEqual(rc, 2)
        self.assertEqual(api.calls, [])
        self.assertTrue(any("REFUSING" in l for l in self.lines))

    def test_new_repo_is_born_initialised(self):
        responses = {
            ("GET", "/user"): {"login": "Daronely"},
            ("GET", "/repos/Daronely/Demo"): "404",
            ("POST", "/user/repos"):
                {"full_name": "Daronely/Demo", "default_branch": "main"},
            ("GET", "/repos/Daronely/Demo/git/ref/heads/main"):
                {"object": {"sha": "p" * 40}},
            ("GET", "/repos/Daronely/Demo/git/commits/" + "p" * 40):
                {"tree": {"sha": "0" * 40}},
            ("POST", "/repos/Daronely/Demo/git/blobs"): {"sha": "b" * 40},
            ("POST", "/repos/Daronely/Demo/git/trees"): {"sha": "t" * 40},
            ("POST", "/repos/Daronely/Demo/git/commits"): {"sha": "c" * 40},
            ("PATCH", "/repos/Daronely/Demo/git/refs/heads/main"): {},
            ("PATCH", "/repos/Daronely/Demo"): {"full_name": "Daronely/Demo"},
            ("PUT", "/repos/Daronely/Demo/topics"): {"names": []},
        }
        api = FakeApi(responses)
        rc = jarship.run(self._args(desc="demo", topics="python, cli"),
                         log=self.log, api=api)
        self.assertEqual(rc, 0)

        methods = [(m, p) for m, p, _ in api.calls]
        # repo discovery + creation (born with an initial commit, so the Git
        # Data API works from the very first blob)
        self.assertIn(("GET", "/user"), methods)
        self.assertIn(("POST", "/user/repos"), methods)
        create = body_of(api, "POST", "/user/repos")
        self.assertEqual(create["name"], "Demo")
        self.assertEqual(create["description"], "demo")
        self.assertTrue(create["auto_init"])
        # two blobs, one tree on top of the auto-init tree, one commit
        blobs = [c for m, p, c in api.calls if p == "/repos/Daronely/Demo/git/blobs"]
        self.assertEqual(len(blobs), 2)
        tree = body_of(api, "POST", "/repos/Daronely/Demo/git/trees")
        self.assertEqual(tree["base_tree"], "0" * 40)
        self.assertEqual(len(tree["tree"]), 2)
        commit = body_of(api, "POST", "/repos/Daronely/Demo/git/commits")
        self.assertEqual(commit["parents"], ["p" * 40])
        self.assertEqual(commit["message"], "Ship 2 files with JarShip")
        # the branch exists already — fast-forward, never create the ref
        self.assertNotIn(("POST", "/repos/Daronely/Demo/git/refs"), methods)
        ref = body_of(api, "PATCH", "/repos/Daronely/Demo/git/refs/heads/main")
        self.assertEqual(ref, {"sha": "c" * 40, "force": False})
        meta = body_of(api, "PATCH", "/repos/Daronely/Demo")
        self.assertEqual(meta, {"description": "demo"})
        topics = body_of(api, "PUT", "/repos/Daronely/Demo/topics")
        self.assertEqual(topics, {"names": ["python", "cli"]})

    def test_empty_repo_gets_a_bootstrap_commit(self):
        responses = {
            ("GET", "/user"): {"login": "Daronely"},
            ("GET", "/repos/Daronely/Demo"):
                {"full_name": "Daronely/Demo", "default_branch": "main"},
            ("GET", "/repos/Daronely/Demo/git/ref/heads/main"): "409",
            ("PUT", "/repos/Daronely/Demo/contents/" + jarship.PLACEHOLDER): {},
            ("POST", "/repos/Daronely/Demo/git/blobs"): {"sha": "b" * 40},
            ("POST", "/repos/Daronely/Demo/git/trees"): {"sha": "t" * 40},
            ("POST", "/repos/Daronely/Demo/git/commits"): {"sha": "c" * 40},
            ("PATCH", "/repos/Daronely/Demo/git/refs/heads/main"): {},
        }
        # the same ref GET answers 409 (empty) before the bootstrap PUT and
        # resolves afterwards — mimic that by looking at the recorded calls
        def ref_after_bootstrap(method, path, body=None, allow_404=False):
            if (method, path) == ("GET", "/repos/Daronely/Demo/git/ref/heads/main"):
                bootstrapped = any(c[0] == "PUT" and c[1].endswith(jarship.PLACEHOLDER)
                                   for c in api.calls)
                if not bootstrapped:
                    raise jarship.ApiError(method, path, 409,
                                           "Git Repository is empty.")
                return {"object": {"sha": "p" * 40}}
            return FakeApi.request(api, method, path, body, allow_404)

        api = FakeApi(responses)
        api.request = ref_after_bootstrap
        responses[("GET", "/repos/Daronely/Demo/git/commits/" + "p" * 40)] = \
            {"tree": {"sha": "0" * 40}}
        rc = jarship.run(self._args(), log=self.log, api=api)
        self.assertEqual(rc, 0)

        methods = [(m, p) for m, p, _ in api.calls]
        # the bootstrap commit went through the Contents API...
        self.assertIn(("PUT", "/repos/Daronely/Demo/contents/" + jarship.PLACEHOLDER),
                      methods)
        # ...the placeholder is deleted by the tree that follows, and the
        # branch is fast-forwarded, not re-created
        tree = body_of(api, "POST", "/repos/Daronely/Demo/git/trees")
        self.assertEqual(tree["base_tree"], "0" * 40)
        self.assertIn({"path": jarship.PLACEHOLDER, "mode": "100644",
                        "type": "blob", "sha": None}, tree["tree"])
        commit = body_of(api, "POST", "/repos/Daronely/Demo/git/commits")
        self.assertEqual(commit["parents"], ["p" * 40])
        self.assertNotIn(("POST", "/repos/Daronely/Demo/git/refs"), methods)
        # no description/topics given -> no metadata call at all
        self.assertNotIn(("PATCH", "/repos/Daronely/Demo"), methods)

    def test_existing_repo_fast_forwards(self):
        responses = {
            ("GET", "/user"): {"login": "Daronely"},
            ("GET", "/repos/Daronely/Demo"): {"full_name": "Daronely/Demo"},
            ("GET", "/repos/Daronely/Demo/git/ref/heads/main"):
                {"object": {"sha": "p" * 40}},
            ("GET", "/repos/Daronely/Demo/git/commits/" + "p" * 40):
                {"tree": {"sha": "old" * 13 + "o"}},
            ("POST", "/repos/Daronely/Demo/git/blobs"): {"sha": "b" * 40},
            ("POST", "/repos/Daronely/Demo/git/trees"): {"sha": "n" * 40},
            ("POST", "/repos/Daronely/Demo/git/commits"): {"sha": "c" * 40},
            ("PATCH", "/repos/Daronely/Demo/git/refs/heads/main"): {},
        }
        api = FakeApi(responses)
        rc = jarship.run(self._args(), log=self.log, api=api)
        self.assertEqual(rc, 0)
        methods = [(m, p) for m, p, _ in api.calls]
        self.assertNotIn(("POST", "/user/repos"), methods)
        self.assertNotIn(("POST", "/repos/Daronely/Demo/git/refs"), methods)
        tree = body_of(api, "POST", "/repos/Daronely/Demo/git/trees")
        self.assertEqual(tree["base_tree"], "old" * 13 + "o")
        commit = body_of(api, "POST", "/repos/Daronely/Demo/git/commits")
        self.assertEqual(commit["parents"], ["p" * 40])
        ref = body_of(api, "PATCH", "/repos/Daronely/Demo/git/refs/heads/main")
        self.assertEqual(ref, {"sha": "c" * 40, "force": False})

    def test_identical_tree_means_nothing_to_push(self):
        responses = {
            ("GET", "/user"): {"login": "Daronely"},
            ("GET", "/repos/Daronely/Demo"): {"full_name": "Daronely/Demo"},
            ("GET", "/repos/Daronely/Demo/git/ref/heads/main"):
                {"object": {"sha": "p" * 40}},
            ("GET", "/repos/Daronely/Demo/git/commits/" + "p" * 40):
                {"tree": {"sha": "t" * 40}},
            ("POST", "/repos/Daronely/Demo/git/blobs"): {"sha": "b" * 40},
            ("POST", "/repos/Daronely/Demo/git/trees"): {"sha": "t" * 40},
        }
        api = FakeApi(responses)
        rc = jarship.run(self._args(), log=self.log, api=api)
        self.assertEqual(rc, 0)
        methods = [(m, p) for m, p, _ in api.calls]
        self.assertNotIn(("POST", "/repos/Daronely/Demo/git/commits"), methods)
        self.assertNotIn(("PATCH", "/repos/Daronely/Demo/git/refs/heads/main"), methods)
        self.assertTrue(any("nothing to push" in l for l in self.lines))


if __name__ == "__main__":
    unittest.main()
