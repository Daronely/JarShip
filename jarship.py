#!/usr/bin/env python3
"""JarShip — push a local project to GitHub with one command, no git required.

Creates the repository if it does not exist, then commits every file through
the pure REST Git Data API (blobs -> tree -> commit -> branch), then sets the
description, homepage and topics. Refuses to ship files that look like they
contain tokens or private keys. Python 3.9+, standard library only.
"""

import argparse
import base64
import fnmatch
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

API_ROOT = "https://api.github.com"
USER_AGENT = "jarship/1.0 (+https://github.com/Daronely/JarShip)"
MAX_BLOB_BYTES = 95_000_000  # GitHub's hard blob limit is 100 MiB

DEFAULT_IGNORES = [
    ".git/",
    "__pycache__/",
    ".pytest_cache/",
    ".mypy_cache/",
    ".ruff_cache/",
    "node_modules/",
    ".venv/",
    "venv/",
    "dist/",
    "build/",
    "*.egg-info/",
    ".DS_Store",
    "*.py[cod]",
    ".env",
]

SECRET_PATTERNS = [
    (re.compile(r"ghp_[A-Za-z0-9]{36,}"), "GitHub classic token (ghp_)"),
    (re.compile(r"github_pat_[A-Za-z0-9_]{36,}"), "GitHub fine-grained token"),
    (re.compile(r"gh[o_usr]_[A-Za-z0-9]{36,}"), "GitHub server/user token"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "AWS access key ID"),
    (re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"), "Slack token"),
    (re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY(?: BLOCK)?-----"),
     "private key block"),
]

TOPIC_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


# --------------------------------------------------------------------------
# GitHub REST helper
# --------------------------------------------------------------------------

class ApiError(RuntimeError):
    def __init__(self, method, url, status, detail=""):
        super().__init__(f"{method} {url} -> HTTP {status}{': ' + detail if detail else ''}")
        self.status = status


class Api:
    """A tiny JSON-over-HTTPS client for the GitHub REST API."""

    def __init__(self, token=None, root=API_ROOT, max_attempts=3):
        self.token = token
        self.root = root.rstrip("/")
        self.max_attempts = max_attempts

    def request(self, method, path, body=None, allow_404=False):
        url = path if path.startswith("http") else self.root + path
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        for attempt in range(self.max_attempts):
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req) as resp:
                    raw = resp.read()
                    return json.loads(raw) if raw.strip() else {}
            except urllib.error.HTTPError as err:
                payload = {}
                try:
                    payload = json.loads(err.read() or b"{}")
                except Exception:
                    payload = {}
                if err.code == 404 and allow_404:
                    return None
                if err.code in (403, 429) and attempt + 1 < self.max_attempts:
                    wait = _retry_seconds(err)
                    if wait is not None:
                        time.sleep(wait)
                        continue
                raise ApiError(method, url, err.code,
                               str(payload.get("message", ""))) from err
            except urllib.error.URLError as err:
                if attempt + 1 < self.max_attempts:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise ApiError(method, url, 0, str(err.reason)) from err
        raise ApiError(method, url, 0, "retries exhausted")


def _retry_seconds(err):
    """How long to sleep for a rate-limited request, or None to give up."""
    header = err.headers.get("Retry-After") if err.headers else None
    if header is not None:
        try:
            return min(int(header), 30)
        except ValueError:
            pass
    remaining = (err.headers.get("X-RateLimit-Remaining") if err.headers else None)
    if remaining == "0":
        try:
            reset = int(err.headers.get("X-RateLimit-Reset", "0"))
        except ValueError:
            reset = 0
        if reset:
            return max(0.0, min(reset - time.time() + 1, 60))
    return None


# --------------------------------------------------------------------------
# .gitignore — a practical subset
# --------------------------------------------------------------------------

def parse_gitignore_lines(lines):
    """Return the list of patterns in a .gitignore file, in order."""
    patterns = []
    for raw in lines:
        line = raw.rstrip("\r\n").rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        patterns.append(line.strip())
    return patterns


def load_gitignore(root):
    path = os.path.join(root, ".gitignore")
    if not os.path.isfile(path):
        return []
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return parse_gitignore_lines(fh.readlines())


def _pattern_match(pattern, path, is_dir=False):
    """True if a single (already un-negated) pattern matches `path`.

    Implements the practical subset of gitignore used by real projects:
    `dir/` matches directories and everything inside them, `*.pyc` matches at
    any depth, a leading `/` (or any slash) anchors the pattern to the root,
    and `fnmatch` handles `*`, `?` and `[...]`.
    """
    dir_only = pattern.endswith("/")
    if dir_only:
        pattern = pattern[:-1]
        if not pattern:
            return False
    anchored = "/" in pattern
    pattern = pattern.lstrip("/")
    segments = path.split("/")
    if anchored:
        candidates = ["/".join(segments[:i]) for i in range(1, len(segments))]
        candidates.append(path)
        matched = any(fnmatch.fnmatch(c, pattern) for c in candidates)
    else:
        matched = any(fnmatch.fnmatch(s, pattern) for s in segments)
    if matched and dir_only and not is_dir:
        # "x/" never matches a top-level FILE named x — only directories and
        # whatever lives inside them.
        if len(segments) == 1:
            matched = False
    return matched


def is_ignored(path, patterns, is_dir=False):
    """Apply the patterns in order; the last matching one wins (gitignore)."""
    result = False
    for raw in patterns:
        negated = raw.startswith("!")
        pattern = raw[1:] if negated else raw
        if _pattern_match(pattern, path, is_dir):
            result = not negated
    return result


def collect_files(root, extra_patterns=(), use_defaults=True):
    """Return the sorted list of (relpath, size) files that will be shipped."""
    patterns = (list(DEFAULT_IGNORES) if use_defaults else []) + list(extra_patterns)
    root = os.path.abspath(root)
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        keep = []
        for name in sorted(dirnames):
            rel = _relpath(os.path.join(dirpath, name), root)
            if not is_ignored(rel, patterns, is_dir=True):
                keep.append(name)
        dirnames[:] = keep
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            if not os.path.isfile(full):  # broken symlinks etc.
                continue
            rel = _relpath(full, root)
            if is_ignored(rel, patterns):
                continue
            out.append((rel, os.path.getsize(full)))
    return sorted(out)


def _relpath(path, root):
    return os.path.relpath(path, root).replace(os.sep, "/")


# --------------------------------------------------------------------------
# Secret guard
# --------------------------------------------------------------------------

def _looks_binary(chunk):
    return b"\x00" in chunk


def scan_secrets(root, files, max_scan_bytes=2_000_000):
    """Return [(relpath, lineno, kind, redacted)] for secret-looking content.

    Binary files are skipped, only the first `max_scan_bytes` of each file are
    read, and what is found is never echoed — only a redacted prefix/suffix.
    """
    hits = []
    for rel, _size in files:
        try:
            with open(os.path.join(root, rel), "rb") as fh:
                chunk = fh.read(max_scan_bytes)
        except OSError:
            continue
        if _looks_binary(chunk[:8192]):
            continue
        for lineno, line in enumerate(chunk.decode("utf-8", "replace").splitlines(), 1):
            if "jarship:allow" in line:  # intentional fixture on this very line
                continue
            for rx, kind in SECRET_PATTERNS:
                m = rx.search(line)
                if m:
                    token = m.group(0)
                    red = (token[:4] + "..." + token[-4:]) if len(token) > 8 else "..."
                    hits.append((rel, lineno, kind, red))
    return hits


# --------------------------------------------------------------------------
# Shipping — the Git Data API flow
# --------------------------------------------------------------------------

def repo_full(api, repo_name):
    """Accept both `Name` and `owner/Name`; the bare name is resolved against
    the authenticated user."""
    if "/" in repo_name:
        return repo_name
    if not getattr(api, "_login", None):
        api._login = api.request("GET", "/user")["login"]
    return api._login + "/" + repo_name


def create_repo(api, repo_full_name, description="", private=False):
    """Return (repo_dict, created_bool). Creating an `owner/Name` repository
    under a different owner (an organisation) uses the org endpoint."""
    existing = api.request("GET", f"/repos/{repo_full_name}", allow_404=True)
    if existing is not None:
        return existing, False
    owner, name = repo_full_name.split("/", 1)
    body = {"name": name, "private": private, "auto_init": True}
    if description:
        body["description"] = description
    if owner == getattr(api, "_login", None):
        return api.request("POST", "/user/repos", body), True
    return api.request("POST", f"/orgs/{owner}/repos", body), True


PLACEHOLDER = ".jarship-init"


def resolve_head(api, repo, branch):
    """Return (parent_sha, base_tree_sha, repo_is_empty) for the branch.

    A repository without a single commit answers 409 "Git Repository is
    empty" — the whole Git Data API refuses to work there — so that case is
    reported as `repo_is_empty` for the caller to bootstrap.
    """
    try:
        ref = api.request("GET", f"/repos/{repo}/git/ref/heads/{branch}", allow_404=True)
    except ApiError as err:
        if err.status != 409:
            raise
        ref = None
        return None, None, True
    if ref is None:
        return None, None, False
    parent = ref["object"]["sha"]
    commit = api.request("GET", f"/repos/{repo}/git/commits/{parent}")
    return parent, commit["tree"]["sha"], False


def initialise_empty_repo(api, repo):
    """Give an empty repository its first commit through the Contents API —
    the only endpoint that works there. The placeholder file is deleted again
    by the tree that follows."""
    api.request("PUT", f"/repos/{repo}/contents/{PLACEHOLDER}", {
        "message": "JarShip: initialise repository",
        "content": base64.b64encode(b"# bootstrap commit by JarShip\n").decode("ascii"),
    })


def file_mode(path):
    return "100755" if os.access(path, os.X_OK) else "100644"


def build_tree(api, repo, root, files, base_tree_sha=None, delete_paths=(), log=None):
    """Upload every file as a blob and build the tree. Returns the tree.

    `delete_paths` removes files from the base tree (GitHub: an entry whose
    `sha` is null deletes the path) — used to drop our own bootstrap file.
    """
    entries = []
    for i, (rel, size) in enumerate(files, 1):
        if size > MAX_BLOB_BYTES:
            raise ApiError("blob", rel, 0,
                           f"{size} bytes exceeds the {MAX_BLOB_BYTES}-byte blob limit")
        with open(os.path.join(root, rel), "rb") as fh:
            content = base64.b64encode(fh.read()).decode("ascii")
        blob = api.request("POST", f"/repos/{repo}/git/blobs",
                           {"content": content, "encoding": "base64"})
        entries.append({"path": rel, "mode": file_mode(os.path.join(root, rel)),
                        "type": "blob", "sha": blob["sha"]})
        if log:
            log(f"blob [{i}/{len(files)}] {rel}")
    for path in delete_paths:
        entries.append({"path": path, "mode": "100644", "type": "blob", "sha": None})
    tree_body = {"tree": entries}
    if base_tree_sha:
        tree_body["base_tree"] = base_tree_sha
    tree = api.request("POST", f"/repos/{repo}/git/trees", tree_body)
    if log:
        log(f"tree {tree['sha'][:10]}")
    return tree


def create_commit(api, repo, message, tree_sha, parent_sha=None, author=None, log=None):
    """Create the commit on top of parent_sha (or as the first commit)."""
    body = {"message": message, "tree": tree_sha,
            "parents": [parent_sha] if parent_sha else []}
    if author:
        body["author"] = author
    commit = api.request("POST", f"/repos/{repo}/git/commits", body)
    if log:
        log(f"commit {commit['sha'][:10]} — {message.splitlines()[0][:60]}")
    return commit


def update_branch(api, repo, branch, commit_sha, parent_sha, log=None):
    """Point the branch at the new commit; create it on a fresh repository."""
    if parent_sha:
        api.request("PATCH", f"/repos/{repo}/git/refs/heads/{branch}",
                    {"sha": commit_sha, "force": False})
    else:
        try:
            api.request("POST", f"/repos/{repo}/git/refs",
                        {"ref": f"refs/heads/{branch}", "sha": commit_sha})
        except ApiError as err:
            if "Reference already exists" not in str(err):
                raise
            api.request("PATCH", f"/repos/{repo}/git/refs/heads/{branch}",
                        {"sha": commit_sha, "force": False})
    if log:
        log(f"branch {branch} -> {commit_sha[:10]}")


def set_metadata(api, repo, description=None, homepage=None, topics=None,
                 default_branch=None, log=None):
    body = {}
    if description is not None:
        body["description"] = description
    if homepage is not None:
        body["homepage"] = homepage
    if default_branch is not None:
        body["default_branch"] = default_branch
    if body:
        api.request("PATCH", f"/repos/{repo}", body)
        if log:
            log("metadata " + ", ".join(body))
    if topics:
        names = [t for t in topics if TOPIC_RE.match(t)][:20]
        api.request("PUT", f"/repos/{repo}/topics", {"names": names})
        if log:
            log("topics " + ", ".join(names))


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def build_parser():
    p = argparse.ArgumentParser(
        prog="jarship",
        description="Push a local project to GitHub with one command — no git required.")
    p.add_argument("--repo", required=True,
                   help="repository name, or owner/name (default owner = the token's user)")
    p.add_argument("--dir", default=".", help="project folder to ship (default: .)")
    p.add_argument("--message", default=None, help="commit message")
    p.add_argument("--branch", default="main", help="branch to update (default: main)")
    p.add_argument("--desc", default=None, help="repository description to set")
    p.add_argument("--homepage", default=None, help="repository homepage to set")
    p.add_argument("--topics", default=None,
                   help="comma-separated repository topics")
    p.add_argument("--private", action="store_true", help="create the repository as private")
    p.add_argument("--dry-run", action="store_true",
                   help="list what would be shipped, change nothing")
    p.add_argument("--allow-secrets", action="store_true",
                   help="ship even when the secret guard fires (not recommended)")
    p.add_argument("--gitignore-only", action="store_true",
                   help="use only .gitignore, not the built-in default ignores")
    p.add_argument("--author-name", default=None, help="commit author name")
    p.add_argument("--author-email", default=None, help="commit author email")
    return p


def run(args, log=print, api=None):
    root = os.path.abspath(args.dir)
    if not os.path.isdir(root):
        raise SystemExit(f"jarship: {root} is not a directory")

    files = collect_files(root, load_gitignore(root), use_defaults=not args.gitignore_only)
    if not files:
        raise SystemExit("jarship: nothing to ship (every file is ignored)")

    total = sum(size for _, size in files)
    log(f"JarShip -> {args.repo} (branch {args.branch})")
    log(f"files {len(files)} ({_human(total)}), gitignore-only={args.gitignore_only}")

    if args.dry_run:
        for rel, size in files:
            log(f"  would ship {rel} ({_human(size)})")
        log("dry run — nothing was changed")
        return 0

    if not args.allow_secrets:
        hits = scan_secrets(root, files)
        if hits:
            log("REFUSING TO SHIP — secrets detected:")
            for rel, lineno, kind, red in hits:
                log(f"  {rel}:{lineno} {kind} ({red})")
            log("fix the files, or pass --allow-secrets to override")
            log("   (intentional fixtures: put 'jarship:allow' on the same line)")
            return 2

    if api is None:
        token = os.environ.get("GITHUB_TOKEN", "").strip()
        if not token:
            raise SystemExit("jarship: GITHUB_TOKEN is not set — create a token with "
                             "'contents: write' at https://github.com/settings/tokens")
        api = Api(token)

    repo = repo_full(api, args.repo)
    repo_obj, created = create_repo(api, repo, args.desc or "", args.private)
    log(f"repo {repo_obj['full_name']} {'created' if created else 'ready'}")

    parent_sha, base_tree, empty = resolve_head(api, repo, args.branch)
    placeholder = False
    if empty:
        # An existing repository without a single commit rejects the whole
        # Git Data API; the Contents API is the only way in.
        initialise_empty_repo(api, repo)
        placeholder = True
        parent_sha, base_tree, empty = resolve_head(api, repo, args.branch)

    author = None
    if args.author_name or args.author_email:
        author = {"name": args.author_name or "JarShip",
                  "email": args.author_email or "jarship@users.noreply.github.com"}

    delete_paths = [PLACEHOLDER] if (placeholder and parent_sha) else []
    tree = build_tree(api, repo, root, files, base_tree, delete_paths, log=log)
    if parent_sha and tree["sha"] == base_tree:
        log(f"nothing to push — {args.branch} already has this content")
        return 0
    message = args.message or f"Ship {len(files)} files with JarShip"
    commit = create_commit(api, repo, message, tree["sha"], parent_sha,
                           author=author, log=log)
    update_branch(api, repo, args.branch, commit["sha"], parent_sha, log=log)
    fix_default = None
    if (created or placeholder) and repo_obj.get("default_branch") != args.branch:
        fix_default = args.branch  # a fresh repository should open on our branch
    set_metadata(api, repo, args.desc, args.homepage,
                 _split_topics(args.topics), default_branch=fix_default, log=log)
    log(f"done -> https://github.com/{repo}")
    return 0


def _split_topics(raw):
    if not raw:
        return None
    return [t.strip().lower() for t in raw.split(",") if t.strip()]


def _human(n):
    value = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except ApiError as err:
        print(f"jarship: {err}", file=sys.stderr)
        return 1


def main_cli():
    sys.exit(main(sys.argv[1:]))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
