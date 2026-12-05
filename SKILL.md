---
name: adlc-readiness
description: >
  Assess how ready a codebase is for the Autopilot agentic development lifecycle (ADLC). A
  deterministic scan scores the six stages, the Dark Code Factory level (L1 to L3) and the
  governed-access risks, and digs into dead code, test coverage, DDD layering and Gherkin,
  including a map of the business capabilities. A judgement pass then checks what a
  script can't. Use when someone asks how AI-ready, agent-ready or ADLC-ready a repository
  is, wants a readiness report or a portfolio across repos, asks about dead code, coverage,
  bounded contexts or Gherkin in a repo, or asks what blocks agents from working on the
  loop. Not for reviewing a pull request (profile-reviewer), not for validating one skill
  (validate_skills.py), and not for step 0 process mapping (the Codeshare SIPOC).
compatibility: Python 3.8+, standard library only. Runs in GitHub Copilot (VS Code, CLI) and Claude Code.
metadata:
  owner: AI Autopilot programme
  version: "1.1"
  status: pilot
  stages: plan, design, build, test, deploy, maintain
---

# ADLC readiness

Two layers, on purpose. The **scan** is deterministic: same repo in, same score out, so
numbers are comparable between teams and over time. The **judgement pass** adds what only a
reader can see. The judgement never changes a score; it goes in its own section.

## Contract

| | |
|---|---|
| Input | `repo`: path to the repository (or a sub-project folder of a monorepo). Optional: coverage reports from a test run |
| Output | one file: `ADLC-READINESS.md` in the repo root, with the fixed headings below. The scan also writes `.adlc/<name>.html`, `.json`, `.md` and, when there is Gherkin, `.capabilities.md` |
| Tools | read, search, run commands. Write only `ADLC-READINESS.md` and `.adlc/` |
| Stops when | `ADLC-READINESS.md` is written. Fixing gaps is a separate task, behind its own gate |

## Procedure

1. **Scan.** Run `python3 scripts/adlc_scan.py <repo> --out <repo>/.adlc --print md`
   (the script sits in this skill's folder, next to `scripts/adlc_deep.py`). If coverage
   reports exist outside the usual `coverage/`, `build/` or `target/` folders, add
   `--coverage <path>`. Paste the level line it prints. If it fails, stop and report the
   error. Do not score anything yourself.
2. **Read** `<repo>/.adlc/<name>.json`: `level`, `scores`, `top_moves`, `flags`, the evidence
   per check, and `deep` (dead code, coverage, DDD, Gherkin).
3. **Judge.** Do the six checks below. Every finding needs evidence as `file:line` or a
   command and its output. "Looks fine" is not a finding.
   - **J1 Context truth.** Take three concrete claims from the context file (a command, a
     folder, a rule). Verify each against the code: true, false or unclear.
   - **J2 Context gaps.** Could a new agent find the layers, the naming, where the domain
     logic lives and how to verify a change? List what is missing as questions for the team.
   - **J3 Skill findability.** For up to five skills, write one near-miss prompt each and
     say which skill would trigger. Flag overlaps and skills nothing would trigger.
   - **J4 Critical code fit.** Compare the critical-code rule (or its absence) with the
     paths that carry risk: auth, payment, personal data, pricing. Name paths missing from it.
   - **J5 Dead-code spot check.** Take the three largest unreachable files from
     `deep.dead.dead_files`. Search the repo for each file name and its exported names
     (routes, string-based loading, config). Report each as confirmed dead or a false
     positive, with the search you ran.
   - **J6 Capability map.** Compare `<name>.capabilities.md` with what the README, the routes
     and the domain code say the product does. List capabilities with no Feature, and
     Features written as UI clicks instead of business behaviour.
   Skip a check only when the scan marks it N/A (for example, no skills means no J3), and
   say so.
4. **Write** `ADLC-READINESS.md` with exactly these headings:

   ```
   # ADLC readiness: <repo>
   ## Verdict                      level, verdict sentence, the three scores (from the scan)
   ## Blockers to the next level   copied from the scan, with task IDs
   ## Judgement findings           J1 to J6, each with evidence
   ## Top three moves              from the scan's top moves; re-order only with a reason from J1 to J6
   ## Questions for the team       step 0, governed access, value, plus what J2 and J6 found
   ## Scan details                 .adlc/<name>.html, .capabilities.md, rubric version, commit
   ```

5. **Stop.**

## Rules

- Scores, levels and statuses come from the script only. If you disagree, say so under
  Judgement findings with evidence. Don't edit the number.
- Never delete code on the strength of the scan. Dead-code lists are candidates: J5 is
  how you find out which are real.
- Never print a secret. Refer to `file:line` and the kind of secret, as the scan does.
- A high access flag goes at the top of the Verdict, whatever the level.
- Too slow on a very large monorepo? Scan the sub-project folder you were asked about, or
  add `--quick` to skip the deep dive.

## Several repositories

`python3 scripts/adlc_scan.py repo-a repo-b repo-c --out reports/` writes one report per
repository and `reports/portfolio.html`: a stage heatmap plus the gaps that repeat across
teams. Those are the ones to fix once, centrally. No judgement pass in this mode.

## Reference

- `references/rubric.md`: every check, its weight, what it looks for, the fix, the task ID
  and the session that taught it, plus the level rules. Read it only when someone asks why
  a check scored the way it did.
- The layer table the scan checks against sits at the top of `scripts/adlc_deep.py`
  (`ALLOWED`). It follows the blueweb-ddd skill; change it there if your table differs.
- `evals/cases.md`: four cases. Run each 3 to 5 times and record the pass rate.
