# ADLC readiness lab — user guide

**Author and creator of the idea:** Jelle J. Schoorl · 6 December 2026

## What it does

The ADLC readiness lab shows which parts of a codebase AI agents can work on today, and what blocks the next level. It answers per part, not for the repository as a whole: in a monorepo like Blueweb one UBC can be ready while the next is not.

Every part gets a level from the AF/KLM AI Autopilot ADLC map:

| Level | Name | What it means | Needs (score 0 to 1) |
| --- | --- | --- | --- |
| L0 | Not ready | Fix the foundation first: an agent here can't check its own work | |
| L1 | In the loop | You drive, AI assists; you review every step | Agent can run the tests (B2 ≥ 0.4), automated tests exist (T1 ≥ 0.3) |
| L2 | On the loop | The agent works; a person approves at the draft pull request | Context file (B1 ≥ 0.6), tests on every change (T2 ≥ 0.8), two gate types as code (G1 ≥ 0.5), an approver or PR template (G2 or G3 ≥ 0.5), no secrets in the repo |
| L3 | Out of the loop (candidate) | No person starts it, for one class of task | Evals (T5), intervention log (G5), critical code defined (G4), production signals (M1). A scan never awards L3: a falling intervention count earns it |

Next to the level, each part shows what blocks the next one, with the check and the Autopilot task (T1 to T11) that fixes it.

The lab works in two layers. A **scan** scores every part: same code in, same score out, so teams and months can be compared. An **agent** (GitHub Copilot) then adds the judgement a script can't make, such as whether the context file is true and whether "dead" code really is dead. The agent explains the scores; it never changes them.

## How it works

The lab splits a repository into parts, scans each part with the same rubric, and draws the result as a readiness map. On request, an agent then judges the parts with evidence from the code.

![How the lab works: repository, split into parts, scan every part, readiness map; a live assessment adds the Copilot agent and its judgement](img/how-it-works.png)

Scan only runs the top row and ends at the map; a live assessment hands the map to the agent, which adds findings but never changes a score.

### The scan

The rubric (version 1.1) has 38 checks across the six ADLC stages: Plan, Design, Build, Test, Deploy and Maintain. Each check scores 0 to 100%: ready from 75, partial from 35, below that a gap. Checks are read through two lenses:

- **Foundation**: the engineering basics agents rely on, such as tests, coverage, pipeline gates, types, layering and no dead code.
- **Agentic**: the ADLC artefacts, such as the context file (SECOND-BRAIN.md), skills, evals, Gherkin, gates at the seams and the intervention log.

The scan also reports **access flags**: committed secrets, MCP servers with inline credentials, auto-approve settings. Secret values are never shown, and a committed secret blocks L2. The scan needs no network and no model.

### Parts

| Split into | A part is |
| --- | --- |
| Contexts | A bounded context: Nx tags such as `scope:` or `domain:`, else the folder under `apps/` or `libs/`. In Blueweb, roughly one row per UBC |
| Projects | Every Nx, Angular, npm, Gradle or Maven project that holds source code |
| Folders | The places where the source tree branches; a package and its tests form one part |
| Custom | Lines you type, such as `profile: libs/aftersales/profile, apps/profile` |

Each part is scored on its own files: its tests, coverage, layering, Gherkin, size and secrets. Repository-wide files stay visible to every part: pipelines, root configuration, `.github/`, `docs/` and the root context file. So a part keeps the repo's gates even though the pipeline file sits at the root. Dead code comes from the import graph of the whole repo, so a library isn't called dead just because its users live in another part.

### Repo-wide and part-specific blockers

A **repo-wide blocker** blocks the whole repository and every part heading for the same level. It is fixed once, usually by the transversal team, instead of once per UBC team. A **part-specific blocker** is that team's own work.

Example from the public `nrwl/nx-examples` repo: nine of thirteen projects are at L1, and all nine are blocked from L2 by the same check, G2 (no CODEOWNERS file). Adding one CODEOWNERS file at the root lifts all nine to L2.

### The agent

A live assessment runs a GitHub Copilot agent with six read-only tools. It has no shell and can't change files.

| Tool | Gives the agent |
| --- | --- |
| `list_parts` | The parts, their folders and size, and the whole-repo level |
| `scan_part` | One part's level, what the next level needs, blockers, check statuses, top moves and access flags |
| `get_check` | One check's finding, evidence as file and line, the fix and the Autopilot task |
| `deep_dive` | Dead code, tests, coverage, layering, Gherkin or glossary terms for one part |
| `read_file` | Lines of a file, secrets masked; `.env` and key files are refused |
| `search_code` | A search across the repo or one part, secrets masked |

The agent follows three rules: scores and levels come from the scan only; every judgement cites a file and line or a tool result; dead code stays a candidate until it has been searched for.

## Run it with Docker

One image holds everything: Python, the scanner, the lab and the Copilot runtime. You need Docker Desktop, a clone of this repository, and a local clone of the repository you want to assess.

### Start

From the root of this repository (the folder with `compose.yaml`):

```bash
REPO=$HOME/code/blueweb docker compose up --build
```

Then open http://127.0.0.1:8000. The repository is mounted read-only at `/repo` and already filled in, so **Scan only** works straight away. The first build takes a few minutes, because it downloads the Copilot runtime (about 230 MB); later starts take seconds. Replace `$HOME/code/blueweb` with the folder of your own clone.

### Add a Copilot token for assessments

Scan only needs no token. Live assessments do:

1. On GitHub, create a fine-grained personal access token. Resource owner: your personal account, not an organization. Account permission: **Copilot Requests**.
2. Start the container with the token:

```bash
export COPILOT_GITHUB_TOKEN=github_pat_...
REPO=$HOME/code/blueweb docker compose up
```

Or put `COPILOT_GITHUB_TOKEN=github_pat_...` in a `.env` file at the root of this repository. That file stays out of the image and out of git. Classic tokens that start with `ghp_` are ignored by Copilot; the page warns about them. The organization's Copilot policy must allow the Copilot CLI.

### Several repositories

Mount a parent folder at `/repos`, then type `/repos/<name>` in the page:

```bash
docker compose build
docker run --rm -p 127.0.0.1:8000:8000 -v "$HOME/code:/repos:ro" -e COPILOT_GITHUB_TOKEN adlc-readiness-lab:1.1
```

### Behind the AF/KLM proxy, or with Nexus

Pass what you need when you build:

```bash
docker compose build \
  --build-arg HTTPS_PROXY=http://proxy.example:8080 \
  --build-arg PIP_INDEX_URL=https://nexus.example/repository/pypi/simple \
  --build-arg COPILOT_CLI_DOWNLOAD_BASE_URL=https://nexus.example/repository/github-releases \
  --build-arg BASE_IMAGE=nexus.example/golden/python:3.12
```

`BASE_IMAGE` takes any Debian-based Python 3.11+ image, such as a golden image. At run time the container only talks to GitHub Copilot; compose passes `HTTPS_PROXY` and `NO_PROXY` from your shell when they are set.

### Stop, update, share

- **Stop**: press Ctrl+C, or run `docker compose down`.
- **Update**: `git pull` this repository, then start again with `--build`.
- **Other port**: `PORT=8080 REPO=... docker compose up`.
- **Share an image** instead of the repository: build for Apple silicon and Intel together and push it to your registry. Colleagues then only pull and run.

```bash
docker buildx build --platform linux/arm64,linux/amd64 -t <registry>/adlc-readiness-lab:1.1 --push .
```

## Using the page

The page has two modes, switched at the top right. **Simulation** replays a recorded scan of the public `nrwl/nx-examples` repo and works without a backend, for demos. **Live** scans your repository through the running container; the page switches to Live by itself when the backend answers.

### Codebase panel (left)

1. **Repository folder**: filled in when the container has a repo mounted at `/repo`. Paths are inside the container, so type `/repos/<name>` when you mounted a parent folder.
2. **Split into**: Contexts, Projects or Folders (see How it works). Contexts is the right start for Blueweb.
3. **Custom parts** (optional): one part per line, such as `profile: libs/aftersales/profile, apps/profile`.
4. **Scan only**: scores every part with the rubric. No model and no token; the same result every run.

### Assessments (left)

| Assessment | Use it to | Part needed |
| --- | --- | --- |
| Readiness map | See which parts agents can work on, which blockers are repo-wide, and which part makes the best pilot | No |
| Part deep dive | Judge one part: is the context file true, what is missing for a new agent, which code carries risk, is the dead code really dead, does the Gherkin describe what the part does | Yes |
| Path to the next level | Get the blockers for one part in order, repo-wide first, each with effort and how you will know it's done | Yes |
| Governed access | Check for committed secrets, MCP servers with credentials and auto-approve settings, and which of them block L2 | No |
| Your question | Ask anything about readiness; the agent answers with the same tools | No |

Pick a part in the **Part** list, or click its row in the map. Press **Run live assessment**; the tool calls appear as the agent works, then its answer.

### Reading the readiness map (right)

- **One row per part**, with the whole repository on top in italics.
- **Level**: L0 to L3 as described in What it does.
- **Overall, Foundation, Agentic**: the part's scores per lens.
- **Plan to Maintain**: the score per ADLC stage. Green is ready (75 or more), amber is partial (35 or more), red is a gap; a dash means the stage doesn't apply.
- **Flags**: the number of high or medium access flags.
- **Hover a row** to see its folders and blockers. Under the table, a note names the **repo-wide blockers**.

### Reading an assessment

Every answer has the same four sections: **Summary** (the verdict and the one move that matters most), **Parts** (each part's level and blocker, with one finding), **Judgement** (what the scan can't see, each with a file and line as evidence) and **Next moves** (at most three, each naming the part, the check and the Autopilot task).

## Acting on the results

The map turns "is our codebase ready for AI?" into a list of owned work. Use it in three steps.

1. **Fix repo-wide blockers once.** They block every part, so they go to the team that owns the repository setup (in Blueweb, the transversal team), not to each UBC team.
2. **Give each UBC team its own blockers.** Each blocker names the check, the fix and the Autopilot task (T1 to T11), so it fits straight into a backlog or PI planning.
3. **Pick the pilot where a mistake is cheap.** The best place to start agents on the loop is a part with the highest foundation score and no pricing, payment or personal-data code. For a planned pilot such as Profile, scan it as a custom part and close its blockers first.

**Track progress** by running Scan only every month (or weekly in CI) and comparing levels per part. Use the scan as a readiness report, not as a merge gate: a gate on it invites people to game the checks.

**What a scan can't see:** process mapping (the Codeshare SIPOC), access decisions for Dynatrace, Jira and the LLM API, value measurement and community. Discuss these in the team; the scanner's own HTML report ends with one question for each.

## Security and data

**Scan only sends nothing anywhere.** It reads the mounted repository inside the container and shows the result on your own machine.

**A live assessment sends code to GitHub Copilot.** Scan summaries, and the files and search results the agent reads, go to the Copilot model under your organization's Copilot terms. Recognised secret patterns are masked before anything leaves, and `.env` and key files are never read. Decide per repository whether that is acceptable, just as for Copilot in the IDE.

What the container may do:

- **Read** the mounted repository; the mount is read-only, so nothing in it can change.
- **Listen on 127.0.0.1 only**: colleagues on the network can't reach your lab, and websites you visit can't drive it.
- **Run without privileges**: a non-root user without Linux capabilities.
- **Use only six read-only tools** in a live assessment: no shell, no file edits, and anything else the agent asks for is rejected.

**The token** is read when the container starts and is never written into the image. Keep it in your shell or in `.env`, which git and the image build both ignore. Give it the Copilot Requests permission and the minimum repository access (public repositories, read-only): it then can't read your private repositories or change anything on GitHub.

## Troubleshooting

| You see | Why | What to do |
| --- | --- | --- |
| `required variable REPO is missing a value` | `docker compose up` was started without a repository | Start it as `REPO=/path/to/repo docker compose up` |
| "No repository mounted" in the page | The container runs, but nothing is mounted at `/repo` | Restart with `REPO=...`, or mount a parent folder at `/repos` |
| "Type the repository folder" | The Repository folder field is empty | Type the path inside the container: `/repo`, or `/repos/<name>` |
| "outside ADLC_ROOTS" | The path is not a mounted folder, such as `/Users/...` | Use the path inside the container, not the path on your Mac |
| "Copilot not signed in: Scan only" | No token, or Copilot rejected it | Set `COPILOT_GITHUB_TOKEN` and restart; Scan only keeps working meanwhile |
| "classic token (ghp_)" | Copilot ignores classic tokens | Create a fine-grained token with Copilot Requests |
| An "access denied" error in an assessment | The organization's Copilot policy blocks the Copilot CLI | Ask your GitHub organization admins |
| "Backend not reachable" | The container isn't running, or runs on another port | Check `docker compose ps`; open the port you set with `PORT` |
| `port is already allocated` | Port 8000 is in use | `PORT=8080 REPO=... docker compose up`, then open http://127.0.0.1:8080 |
| The build fails downloading packages or the runtime | Proxy or blocked download | Build with `HTTPS_PROXY`, `PIP_INDEX_URL` or `COPILOT_CLI_DOWNLOAD_BASE_URL` (see Run it with Docker) |
| A part shows L0 or a gap you don't expect | A check didn't find what it looks for | Run a Part deep dive, or open the check's evidence through the agent (`get_check`) |

## Reference

### Settings

Set these in your shell or in `.env` before `docker compose up`.

| Variable | Default | What it does |
| --- | --- | --- |
| `REPO` | required | Folder of the repository to assess, mounted read-only at `/repo` |
| `COPILOT_GITHUB_TOKEN` | none | Token for live assessments; without it you get Scan only |
| `COPILOT_MODEL` | `auto` | The Copilot model for assessments |
| `PORT` | `8000` | Port on your machine |
| `HTTPS_PROXY`, `NO_PROXY` | not set | Proxy for the Copilot runtime |

### Without Docker

With Python 3.11 or newer, from the `lab` folder:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python server.py ~/code/blueweb
```

The server then listens on http://127.0.0.1:8000. For assessments, sign in to the Copilot CLI or set `COPILOT_GITHUB_TOKEN`.

### Command line, without the page

```bash
python3 lab/lab_core.py ~/code/blueweb                # readiness map by bounded context
python3 lab/lab_core.py ~/code/blueweb --by project   # one row per project
python3 scripts/adlc_scan.py ~/code/blueweb           # the full report of the whole repo (HTML, Markdown, JSON)
```

### Credits

Idea and author: Jelle J. Schoorl. Built on the ADLC readiness scanner (rubric 1.1) of the AF/KLM AI Autopilot programme and the GitHub Copilot SDK. The technical details are in the [README](../README.md) and [lab/README.md](../lab/README.md). The presentation is [ADLC-readiness-lab.pptx](ADLC-readiness-lab.pptx).
