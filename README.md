<div align="center">

# 🫙 JarShip

**One folder → one GitHub repository. One command. No git required.**

[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-0b0b0f.svg)](jarship.py)
[![License: MIT](https://img.shields.io/badge/license-MIT-0b0b0f.svg)](LICENSE)
[![No dependencies](https://img.shields.io/badge/dependencies-0-4ade80.svg)](pyproject.toml)
[![tests](https://img.shields.io/badge/tests-unittest_26-0b0b0f.svg)](tests/test_jarship.py)

</div>

---

## Why

`git push` needs a git binary, an SSH key or a credential helper, and a local
clone. Sometimes you have none of those — a CI sandbox, a container, a coding
agent, a phone. What you almost always have is a folder and a token.

JarShip ships the folder with **the REST API alone**:

```
scan the folder (respecting .gitignore)
  → refuse if anything looks like a token or a private key
  → create the repository if it does not exist
  → upload every file as a blob, build the tree, create the commit
  → move the branch (fast-forward only, never a force push)
  → set description, homepage and topics
```

Zero dependencies. Python 3.9+, standard library only. Works with any
classic or fine-grained token that has `contents: write`.

## Quick start

```bash
# one file, no install:
curl -fsSL https://raw.githubusercontent.com/Daronely/JarShip/main/jarship.py -o jarship.py

export GITHUB_TOKEN=ghp_...          # needs 'contents: write'

python3 jarship.py --repo my-new-project --dir ./my-project --dry-run
python3 jarship.py --repo my-new-project --dir ./my-project \
    --message "First release" \
    --desc "What the project does, in one line" \
    --topics "python, cli, automation"
```

That's the whole interface. Run the dry-run first — it lists every file that
would be shipped and needs no token at all.

## What you get

| Behaviour | Detail |
| --- | --- |
| **Secret guard** | Files containing `ghp_…`, `github_pat_…`, AWS `AKIA…` keys, Slack tokens or `PRIVATE KEY` blocks abort the ship with exit code `2`. Nothing is sent. Intentional fixtures get a `jarship:allow` comment on the same line; `--allow-secrets` overrides everything. |
| **`.gitignore` respected** | Plus a built-in ignore list (`.git/`, `__pycache__/`, `node_modules/`, `.env`, …). `--gitignore-only` drops the built-ins; a `!pattern` in your `.gitignore` re-includes anything. |
| **Idempotent** | If the content already matches the branch head, JarShip says `nothing to push` and exits `0` — safe to run from cron or a loop. |
| **Fast-forward only** | The branch is never force-moved. If it cannot move, it fails loudly. |
| **Executable bit** | Files marked executable locally are committed with mode `100755`. |
| **Orgs too** | `--repo my-org/name` creates the repository under the organisation (token needs the org scope). |

## Options

| Option | Default | Meaning |
| --- | --- | --- |
| `--repo` | *(required)* | `Name` or `owner/Name`. Bare names go to the token's user. |
| `--dir` | `.` | The folder to ship. |
| `--message` | `Ship N files with JarShip` | Commit message. |
| `--branch` | `main` | Branch to create or fast-forward. |
| `--desc` | — | Repository description (also set at creation time). |
| `--homepage` | — | Homepage URL shown on the repo page. |
| `--topics` | — | Comma-separated topics, lowercased, max 20. |
| `--private` | public | Create the repository as private. |
| `--dry-run` | — | List what would ship; touch nothing; no token needed. |
| `--allow-secrets` | — | Ship even when the secret guard fires. |
| `--gitignore-only` | — | Ignore only what `.gitignore` says. |
| `--author-name`, `--author-email` | token identity | Commit author shown in history. |

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Shipped, or nothing needed shipping. |
| `1` | API error (auth, network, rate limit that would not clear). |
| `2` | The secret guard fired — fix the files first. |

## How it works

The Git Data API, no shortcuts: `POST /git/blobs` for each file (base64, so
binary and Unicode survive), `POST /git/trees` (with `base_tree` when the
branch exists, so history is preserved), `POST /git/commits` with the parent,
then `PATCH` the branch — or `POST` the ref when the branch has to be created.

One GitHub quirk is handled for you: the whole Git Data API refuses to work on
a repository without a single commit. New repositories are therefore born
with `auto_init`, and an existing-but-empty one gets one bootstrap commit
through the Contents API (`.jarship-init`), which the very tree that follows
deletes again.

Commits created through the API are signed by GitHub and show **Verified**.

Limits it respects for you: one blob ≤ 100 MB, retries with `Retry-After` on
rate limits (up to three attempts, capped at 30 s each).

## For agents

JarShip is written to be handed to a coding agent:

```text
Ship the finished project: python3 jarship.py --repo NAME --dir . --message "..."
It refuses secrets, it is idempotent, and it never forces a branch.
```

The tests cover the gitignore matcher, the secret guard and all three ship
flows (new repository, fast-forward, nothing-to-push) against a fake API —
`python3 -m unittest discover -s tests -v`.

## Philosophy

- A tool you can read in one sitting — one file, standard library only.
- Secrets are refused, not warned about.
- Idempotent beats clever: the second run of the same command is a no-op.

---

## راهنمای سریع (فارسی)

**جارشیپ** یک پروژه‌ی محلی را با یک فرمان به گیت‌هاب می‌فرستد — بدون نیاز به
گیت، بدون کلید SSH؛ فقط یک توکن.

```bash
export GITHUB_TOKEN=ghp_...        # دسترسی contents: write لازم است
python3 jarship.py --repo پروژه‌ی‌من --dir . --dry-run   # اول لیست فایل‌ها را ببین
python3 jarship.py --repo پروژه‌ی‌من --dir . --message "نسخه اول"
```

- اگر فایلی شامل توکن یا کلید خصوصی باشد، ارسال متوقف می‌شود (کد خروج `2`).
- `‏.gitignore` رعایت می‌شود و اگر محتوا با شاخه‌ی فعلی یکسان باشد، چیزی
  پوش نمی‌شود؛ یعنی اجرای دوباره بی‌خطر است.
- شاخه هرگز force نمی‌شود؛ فقط fast-forward.
