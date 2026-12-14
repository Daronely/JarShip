<h1 align="center">JarShip</h1>

<p align="center">Publish a folder through the GitHub REST API with Python 3.9+.<br />Preview the file list locally before granting write access.</p>

<p align="center"><a href="jarship.py">Source</a> &nbsp; · &nbsp; <a href="#options">Options</a> &nbsp; · &nbsp; <a href="#exit-codes">Exit codes</a> &nbsp; · &nbsp; <a href="tests/test_jarship.py">Tests</a></p>

<p align="center"><a href="docs/images/dry-run.png"><img src="docs/images/dry-run.png" width="100%" alt="A local JarShip dry run listing the files from a JarLens checkout" /></a></p>

<p align="center"><sub>A dry run lists included files, their sizes and the target branch. It makes no network changes.</sub></p>

## Preview a folder

```sh
git clone https://github.com/Daronely/JarShip.git
cd JarShip
python3 jarship.py --repo my-project --dir ../my-project --dry-run
```

Replace `../my-project` with the folder to publish. Check the list for unwanted files and confirm the target owner and branch. You can run the preview without a token.

## Publish the reviewed files

Use a credential manager to supply `GITHUB_TOKEN` to the process. Give it only the permissions needed for the target repository. Creating a repository or changing its metadata may require additional permissions.

```sh
python3 jarship.py --repo my-project --dir ../my-project --private --message "First release"
```

`--private` selects private visibility **when creating** a repository. An existing repository keeps its visibility. A successful repeat run with identical content exits without creating a duplicate commit.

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
