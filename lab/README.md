# ADLC readiness lab

**Which parts of a codebase can agents work on today, and what blocks the next level?**

The scanner in `../scripts/` scores a whole repository. A monorepo like Blueweb is rarely ready
or not ready as a whole: one UBC has a context file and Gherkin, the next has neither. The lab
splits a repository into parts, scores each part with the same rubric, and lets a Copilot SDK
agent add the judgement a script can't make. It follows the pattern of the Copilot SDK review
lab (`skorelski/copilot-sdk/Example`): one HTML page, a small Python backend, and two modes.

- **Simulation** runs in the browser with no setup. It replays a recorded run on
  `nrwl/nx-examples`: the tool calls and scores are real scan output; the narratives were
  written in advance from them.
- **Live** calls `server.py`, which scans your repository and drives the Copilot SDK.

## Run it with Docker

One image holds Python, the scanner, the lab and the Copilot runtime. Colleagues need Docker
Desktop and a clone of the repo they want to assess; nothing else. From `adlc-readiness/`:

```bash
REPO=$HOME/code/blueweb docker compose up --build
```

Open http://127.0.0.1:8000. The repo is mounted read-only at `/repo` and already filled in;
**Scan only** works straight away. The first build takes a few minutes (it downloads the
Copilot runtime, about 230 MB); later starts take seconds.

**Assessments need a token.** Create a fine-grained personal access token: resource owner your
personal account (not an organization), account permission **Copilot Requests**. Then:

```bash
export COPILOT_GITHUB_TOKEN=github_pat_...      # or put this line in adlc-readiness/.env
REPO=$HOME/code/blueweb docker compose up
```

Classic tokens (`ghp_…`) are ignored by Copilot; the page says so. Your GitHub organization's
Copilot policy must allow the Copilot CLI. `.env` is excluded from the image and from git.

**Several repos at once:** mount a parent folder at `/repos` and type `/repos/<name>` in the page.

```bash
docker compose build
docker run --rm -p 127.0.0.1:8000:8000 -v "$HOME/code:/repos:ro" -e COPILOT_GITHUB_TOKEN adlc-readiness-lab:1.1
```

**Behind the AF/KLM proxy, or with Nexus:** pass what you need at build time. At run time the
container only talks to GitHub Copilot, and compose passes `HTTPS_PROXY` and `NO_PROXY` through
from your shell when they are set.

```bash
docker compose build \
  --build-arg HTTPS_PROXY=http://proxy.example:8080 \
  --build-arg PIP_INDEX_URL=https://nexus.example/repository/pypi/simple \
  --build-arg COPILOT_CLI_DOWNLOAD_BASE_URL=https://nexus.example/repository/github-releases \
  --build-arg BASE_IMAGE=nexus.example/golden/python:3.12
```

`BASE_IMAGE` takes any Debian-based Python 3.11+ image, such as a golden image. The runtime
download URL must mirror `https://github.com/github/copilot-cli/releases/download`.

**Share an image instead of the folder:** the Copilot runtime is platform-specific, so build
for Apple silicon and Intel together and push to your registry:

```bash
docker buildx build --platform linux/arm64,linux/amd64 -t <registry>/adlc-readiness-lab:1.1 --push .
```

**What the container may do:** read the mounted repo (read-only), run as a non-root user
without Linux capabilities, and listen on 127.0.0.1 of your machine only. The token is read when
the container starts and is never written into the image.

## Run it without Docker

```prerequisite
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python server.py
```

```bash
pip install -r requirements.txt
python server.py ~/code/blueweb        # http://127.0.0.1:8000, with that repo filled in
```

Open http://127.0.0.1:8000 and press **Scan only** or **Run live assessment**. The folder is
optional: without it, type the path under **Codebase** in the page (a path on the machine that
runs the server). The page remembers the last folder you used.

Requirements: Python 3.11+, the scanner next to this folder (`../scripts/adlc_scan.py` and
`adlc_deep.py`), and for assessments a GitHub Copilot subscription with the Copilot CLI signed in.
**Scan only needs no Copilot at all**: it is the deterministic readiness map, the same every run.

Without the page:

```bash
python3 lab_core.py ~/code/blueweb                   # readiness map by bounded context
python3 lab_core.py ~/code/blueweb --by project      # one row per Nx project
python3 lab_core.py . --part "profile: libs/aftersales/profile" --json
```

## What a part is

| Split into | Parts come from |
|---|---|
| Contexts | Nx tags `scope:`, `domain:`, `ubc:` or `context:`, else the folder after `apps/`, `libs/`, `packages/` (with `-e2e` folded in). One row per UBC in Blueweb |
| Projects | Every `project.json`, `angular.json` project, `package.json`, Gradle or Maven module that holds source code |
| Folders | Where the source tree branches. `src/main/java` and `src/test/java` are folded together, so a package and its tests form one part |
| Custom | Lines like `profile: libs/aftersales/profile, apps/profile` in the page or `--part` |

When a repo has no projects, it falls back to folders and the map says so.

## How a part is scored

Each part goes through the unchanged rubric (rubric 1.1, 38 checks) on a scoped view of the repo:

- **The part's own files** decide the code checks: tests, coverage, layering, Gherkin, size,
  nested context files, secrets in that part.
- **Repository-level files stay visible to every part**: pipelines, root config, `.github/`,
  `.claude/`, `docs/`, the root context file. A part inherits the repo's gates; it doesn't
  lose them because the YAML sits at the root.
- **Dead code comes from the whole-repo import graph**, filtered to the part. A scoped graph
  would call a library dead because its importers live in another part.

**Repo-wide blockers** are the ones that block the whole repo and every part heading for the
same level. The map shows them in their own line: fix them once (often the transversal team),
not once per UBC team. On nx-examples, one missing CODEOWNERS file is the only thing between
nine projects and L2.

## The agent

`POST /api/assess` creates a Copilot SDK session with six read-only tools:

| Tool | Returns |
|---|---|
| `list_parts` | The parts, their folders and size, and the whole-repo level |
| `scan_part` | One part's level, what the next level needs (with current scores), blockers, all check statuses, top moves, access flags |
| `get_check` | One check's finding, evidence (`file:line`), why, fix, task id and session; `FLAGS` for access flags |
| `deep_dive` | Dead code, tests, coverage, DDD layering, Gherkin or glossary terms for one part |
| `read_file` | Lines of a file in the repo; secrets redacted, `.env` and key files refused |
| `search_code` | Regex search in the repo or one part; secrets redacted |

Scenarios: **Readiness map** (every part, repo-wide versus part-specific blockers, a pilot pick),
**Part deep dive** (J1 context truth, J2 gaps, J4 critical code, J5 dead-code spot check, J6
capability map), **Path to the next level** (blockers in order, effort, done-when),
**Governed access**, and **Your question**.

The rules from `SKILL.md` hold here too: scores and levels come from the scan only, every
judgement needs evidence, dead code is a candidate until searched for, and no secret is ever printed.

## Safety

- The session only offers the six tools (`available_tools`), so there is no shell and no file
  edits. The tools skip the permission prompt because they only read; the permission handler
  rejects anything else the runtime asks for. That is stricter than the example's `approve_all`.
- The server binds to `127.0.0.1`, accepts only `Host: 127.0.0.1` or `localhost`, and allows
  CORS only from pages it serves itself. A website you visit can't drive it to read your repos.
- `ADLC_ROOTS` (paths separated by `:`) limits which folders can be scanned.

## Settings

| Variable | Default | |
|---|---|---|
| `COPILOT_MODEL` | `auto` | Model for the session |
| `COPILOT_MODE` | `coding-agent` | SDK v2 client mode (`coding-agent` or `empty`) |
| `RUN_TIMEOUT` | `900` | Seconds per assessment; a map of 30 parts makes 30+ tool calls |
| `PORT` | `8000` | |
| `ADLC_REPO` | none (`/repo` in Docker) | Repository to fill in, same as `python server.py <folder>` |
| `COPILOT_GITHUB_TOKEN` | none | Token for assessments; `GH_TOKEN` and `GITHUB_TOKEN` also work, in that order |
| `HOST` | `127.0.0.1` (`0.0.0.0` in Docker) | Address to bind. In Docker, publish the port on 127.0.0.1 only |
| `ADLC_HOSTS` | none | Extra host names to accept, comma-separated |
| `ADLC_ROOTS` | none (`/repo:/repos` in Docker) | Allowed repository roots |
| `ADLC_ORIGINS` | the server's own origin | Extra page origins for CORS, comma-separated |

## Notes

- One run at a time: the tools read the current workspace from a module-level dict, as in the example.
- Scans are cached for five minutes per repo, split and HEAD commit.
- Part scores are comparable between parts of one repo. A part scores lower than the whole
  repo on some checks by design: its own tests and docs count, not the whole repo's.
- Uses `microsoft-copilot-sdk` (v2 API), tested against 2.0.8.
