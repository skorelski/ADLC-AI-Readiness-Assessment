# ADLC readiness

**AF/KLM AI Autopilot Programme · ADLC workstreams T3 to T10**

How ready is a codebase for the agentic development lifecycle? This tool scores a
repository against the Autopilot ADLC map: the six stages, the Dark Code Factory level and
governed access. It also digs into the code itself: dead code, tests and coverage, DDD
layering, and Gherkin as the place where the business capabilities live. Every gap points
to the workstream task (T1 to T11) and the session that taught it.

## Documentation

- [User guide](docs/USER-GUIDE.md): what the lab does, how it works, the Docker commands, using the page, security and troubleshooting
- [Presentation](docs/ADLC-readiness-lab.pptx): the idea and the approach in 13 slides, with speaker notes

Author and creator of the idea: Jelle J. Schoorl.

## Run it

```bash
python3 scripts/adlc_scan.py ~/code/bw-aftersales                   # → ./adlc-reports/
python3 scripts/adlc_scan.py ~/code/bw-* --out reports/              # + reports/portfolio.html
python3 scripts/adlc_scan.py . --coverage coverage/ --out adlc       # use reports from a test run
python3 scripts/adlc_scan.py . --print md >> "$GITHUB_STEP_SUMMARY"  # CI job summary
python3 scripts/adlc_scan.py . --quick                               # skip the deep dive
python3 scripts/adlc_scan.py --rubric                                # the rubric as Markdown
```

You need Python 3.8+ and nothing else: no packages, no network, no LLM. Keep both files in
`scripts/` together. A typical repo takes a few seconds; the largest we tried (6,000
source files) about 10.

## What you get

| File | For |
|---|---|
| `<repo>.html` | The report: level and its blockers, stage scores, top five moves, the codebase deep dive, access flags, every check with its evidence, and what a scan can't see |
| `<repo>.capabilities.md` | The business capabilities found in the Gherkin, per bounded context. Review it, commit it as `docs/CAPABILITIES.md` and link it from SECOND-BRAIN.md |
| `<repo>.md` | The report in Markdown, for a PR comment or a CI summary |
| `<repo>.json` | Everything, for trends (T10): keep one per month and compare |
| `portfolio.html` | When you scan several repos: a stage heatmap and the gaps that repeat across teams |

## The codebase deep dive

| Panel | What it reads | Checks |
|---|---|---|
| **Dead code** | Import graphs for TypeScript/JavaScript and Python from the real entry points (main files, angular.json, project.json, package.json, other config, scripts/). Files nothing reaches, exports nothing imports, commented-out code, npm dependencies nothing imports, and whether knip, ts-prune or vulture runs | B9 |
| **Tests and coverage** | Coverage reports already on disk (lcov, Istanbul, Cobertura, JaCoCo, Kover, Clover), file-level test pairing (`x.ts` ↔ `x.spec.ts`, `Foo` ↔ `FooTest`), untested hotspots (changed 2+ times in 180 days without a test), skipped tests (`xit`, `.skip`, `@Disabled`) | T7, T8 |
| **Architecture** | Bounded contexts and layers from Nx tags or `<context>/<layer>` folders and packages; imports checked against the blueweb-ddd layer table; framework imports in the domain; deep imports into another UBC; glossary and Gherkin terms looked up in the code | D6, D7, D8 |
| **Behaviour** | Gherkin features (English, Dutch, French), step definitions (Cucumber JS/JVM, SpecFlow, behave, pytest-bdd) and how many steps they bind, UI versus business language, parked scenarios, and the capability map per bounded context | P3, D4, T9 |

Everything in the deep dive is a candidate with evidence, never a verdict. Lazy loading by
string, DI and reflection can hide a real use, so confirm before you delete anything. The
skill's judgement pass (J5) does that check for the three largest candidates.

Coverage needs a report: run the tests with coverage first (for example
`npx nx run-many -t test --coverage`), or pass the CI artefact with `--coverage`. Without a
report T8 is N/A and the report says how to get one.

## How it scores

- **38 checks** across Plan, Design, Build, Test, Deploy and Maintain. Each scores 0 to 100%
  (ready ≥ 75, partial ≥ 35). Checks that don't apply are N/A and left out.
- **Two lenses.** *Foundation* checks are the engineering basics agents rely on: tests,
  coverage, pipeline gates, types, boundaries, layering, no dead code. *Agentic* checks are
  the ADLC artefacts: SECOND-BRAIN.md, skills, evals, Gherkin, CHAIN.md gates,
  INTERVENTION_LOG.md, INCIDENTS.md. Low foundation means Codeshare exit B: fix the
  foundation first.
- **Level.** L1 (in the loop), L2 (on the loop, draft-PR gate) and L3 candidate each have
  hard prerequisites. The report lists the blockers to the next level. L3 is never awarded
  by a scan: it is earned per class of task by a falling intervention count.
- **Governed access** is flags, not scores: committed secrets (these block L2), MCP servers
  with inline credentials, auto-approve settings, agents without a tools line. Secret values
  are never printed.

The full rubric is in `references/rubric.md`. Rubric v1.1 added the deep dive; scores from
v1.0 and v1.1 are not comparable.

## Use it as a skill

Copy this folder to `.github/skills/adlc-readiness/` (GitHub Copilot) or
`.claude/skills/adlc-readiness/` (Claude Code). Then ask: *"How AI-ready is this repo?"* or
*"Which code in this UBC is dead, and does our Gherkin cover the business?"*. The agent runs
the scan, adds a judgement pass and writes `ADLC-READINESS.md`. See `SKILL.md`.

## Per part, with an agent: the lab

`lab/` scores every part of a monorepo (bounded context, Nx project or folder) with the same
rubric, shows the result as a readiness map, and separates repo-wide blockers (fix once) from
part-specific ones. A Copilot SDK agent with six read-only tools adds the judgement pass live.
`python3 lab/lab_core.py <repo>` prints the map; `python lab/server.py` serves the page. In
Docker: `REPO=$HOME/code/blueweb docker compose up --build`, then open http://127.0.0.1:8000.
See `lab/README.md`.

## In the pipeline

```yaml
- name: ADLC readiness
  run: python3 tools/adlc-readiness/scripts/adlc_scan.py . --coverage coverage/ --out adlc --print md >> "$GITHUB_STEP_SUMMARY"
- uses: actions/upload-artifact@v4
  with: { name: adlc-readiness, path: adlc }
```

Run it on a schedule (weekly) after the test job, not as a merge gate. It is a readiness
report, and a gate on it invites people to game the checks.

## What it can't see

Step 0 (SIPOC, time map, baseline numbers), access decisions (Dynatrace, Jira, LLM API),
value measurement and community. The report ends with one question for each.

Blind spots to check by hand:
- pipelines that call shared templates (the report says when it sees one)
- Dynatrace OneAgent injected by the platform rather than the code
- dead code in Java, Kotlin and Swift (no import graph yet; layering is checked)
- Gherkin keywords in languages other than English, Dutch and French

## Change the rubric

Every check is one decorated function in `scripts/adlc_scan.py`; the deep-dive analyses are
in `scripts/adlc_deep.py`, with the layer table (`ALLOWED`) at the top. A check's docstring
says what it looks for. To change a check: edit it, bump `RUBRIC_VERSION`, and regenerate
the reference with `python3 scripts/adlc_scan.py --rubric > references/rubric.md`.
