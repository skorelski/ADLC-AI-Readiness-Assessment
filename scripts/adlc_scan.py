#!/usr/bin/env python3
"""
adlc_scan.py: how ready is a codebase for the agentic development lifecycle (ADLC)?

Scores a repository against the AF/KLM AI Autopilot ADLC route: the six stages (Plan,
Design, Build, Test, Deploy, Maintain), with governed access as risk flags underneath.
Every gap points to the workstream task (T1 to T11) and the session that taught it.

Deterministic: same repo in, same score out. No network, no LLM, standard library only
(Python 3.8+). Secrets are never printed: a finding names the file, the line and the
kind of secret, nothing more.

    python3 adlc_scan.py <repo>                           # reports into ./adlc-reports/
    python3 adlc_scan.py repo-a repo-b --out reports/     # one report each + portfolio.html
    python3 adlc_scan.py <repo> --print md                # also print Markdown (CI summary)
    python3 adlc_scan.py <repo> --coverage coverage/      # use coverage reports from a test run
    python3 adlc_scan.py --rubric                         # the rubric as Markdown

The deep dive (dead code, test coverage, DDD layering, Gherkin and the capability map) lives
in adlc_deep.py next to this file. --quick skips it.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

RUBRIC_VERSION = "1.1"
COVERAGE_PATHS: list = []   # extra coverage reports, from --coverage
QUICK = False               # --quick: skip the deep dive

sys.dont_write_bytecode = True   # no __pycache__ inside a repo's skills folder
sys.path.insert(0, str(Path(__file__).resolve().parent))
import adlc_deep  # noqa: E402
MAX_FILES = 300_000
TEXT_LIMIT = 512 * 1024

IGNORE_DIRS = {
    ".git", "node_modules", "dist", "build", "out", ".nx", ".angular", "coverage", ".next",
    ".nuxt", "vendor", "target", ".gradle", "Pods", ".venv", "venv", "__pycache__", ".tox",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", "obj", ".idea", ".terraform", ".cache",
    ".turbo", ".yarn", "bower_components", "DerivedData", ".build", ".dart_tool",
    "storybook-static", ".svelte-kit", "jspm_packages", "site-packages", ".adlc", "adlc-reports",
    ".parcel-cache", ".sass-cache", ".docusaurus", "tmp",
}
LANG_OF = {
    ".ts": "TypeScript", ".tsx": "TypeScript", ".js": "JavaScript", ".jsx": "JavaScript",
    ".mjs": "JavaScript", ".cjs": "JavaScript", ".vue": "Vue", ".svelte": "Svelte",
    ".py": "Python", ".java": "Java", ".kt": "Kotlin", ".swift": "Swift", ".go": "Go",
    ".cs": "C#", ".rb": "Ruby", ".php": "PHP", ".scala": "Scala", ".rs": "Rust",
    ".dart": "Dart", ".groovy": "Groovy", ".m": "Objective-C", ".mm": "Objective-C", ".c": "C", ".cc": "C++",
    ".cpp": "C++", ".h": "C/C++", ".hpp": "C++",
}
TYPED_LANGS = {"Java", "Kotlin", "Swift", "Go", "C#", "Scala", "Rust", "Dart", "C", "C++",
               "C/C++", "Objective-C"}
BINARY_EXT = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".icns", ".bmp", ".tiff", ".psd", ".pdf",
    ".zip", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".jar", ".war", ".aar", ".apk", ".ipa",
    ".so", ".dylib", ".dll", ".exe", ".class", ".o", ".a", ".woff", ".woff2", ".ttf", ".otf",
    ".eot", ".mp3", ".mp4", ".mov", ".wav", ".ogg", ".webm", ".sqlite", ".db", ".pyc", ".bin",
    ".pptx", ".docx", ".xlsx", ".key", ".pages", ".numbers", ".stl", ".3mf", ".glb", ".fbx",
}
LOCKFILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "cargo.lock",
             "gemfile.lock", "composer.lock", "podfile.lock", "go.sum", "uv.lock", "bun.lockb",
             "package.resolved", "gradle.lockfile", "pipfile.lock"}

STAGES = [
    ("plan", "1 · Plan", "Capture intent", "S2 · S3 · Q4"),
    ("design", "2 · Design", "Requirements + design with the agent", "S2 · S4 · S9"),
    ("build", "3 · Build", "Agent builds with context & skills", "S1 · S3 · S4 · S5 · S6"),
    ("test", "4 · Test", "Continuous evals", "S6 · S7"),
    ("deploy", "5 · Deploy", "Agentic review & executable gates", "S5 · S8 · S9"),
    ("maintain", "6 · Maintain", "Production signals create new intent", "S2 · S7 · S9"),
]
STAGE_NAME = {s[0]: s for s in STAGES}

NOT_VISIBLE = [
    ("Step 0 · Map the work first", "T1",
     "Is there a SIPOC, a time map and the four baseline numbers (volume, lead time, work "
     "time, first-time-right) for the work this repo serves? Never automate waste."),
    ("Governed access", "T2.1 to T2.4 · T2.6",
     "Can an agent read Dynatrace, Jira, GitHub and Confluence for this team: read-only, "
     "least privilege, and under whose identity?"),
    ("Measure the value", "T10",
     "Which before-and-after number will show that AI helped here: lead time, interventions "
     "per run, pass rate or cost per run?"),
    ("Community", "T11",
     "Who from this team shows a part at Show & Fly, and which part could another team reuse?"),
]

# ── small helpers ─────────────────────────────────────────────────────────────────────

def ext_of(rel: str) -> str:
    name = rel.rsplit("/", 1)[-1].lower()
    if name.endswith(".d.ts"):
        return ".d.ts"
    i = name.rfind(".")
    return name[i:] if i > 0 else ""


def base(rel: str) -> str:
    return rel.rsplit("/", 1)[-1]


def parent(rel: str) -> str:
    return rel.rsplit("/", 1)[0] if "/" in rel else ""


TEST_RX = re.compile(
    r"\.(spec|test|e2e-spec|cy)\.[cm]?[jt]sx?$|(^|/)(__tests__|__mocks__)/|(^|/)test_[^/]+\.py$"
    r"|_tests?\.(py|go|rs)$|[._-](spec|test)\.[cm]?[jt]sx?$|(^|/)step[-_]?definitions?/|(^|/)features/(support|steps)/|(^|/)(fixtures?|testdata|test-data|__fixtures__)/|(^|/)src/(test|androidTest|testFixtures|integrationTest|testDebug|"
    r"sharedTest)/|(Tests?|IT|Spec)\.(java|kt|swift|cs|scala|groovy)$|(^|/)(tests?|e2e|cypress|"
    r"playwright|uitests|integration-tests|spec)/|-e2e/|(^|/)[^/]*Tests/|_spec\.rb$", re.I)
GENERATED_RX = re.compile(
    r"(^|/)(generated|__generated__|gen|autogen|\.generated)/|\.generated\.|\.g\.dart$|\.pb\.go$"
    r"|_pb2(_grpc)?\.py$|\.min\.js$|(^|/)graphql\.ts$|(^|/)[^/]*\.(config|conf)\.[cm]?[jt]s$"
    r"|(^|/)(eslint|vite|vitest|jest|karma|webpack|rollup|babel|tailwind|postcss)\.config\.", re.I)


def is_test(rel: str) -> bool:
    return bool(TEST_RX.search(rel))


def load_json(text: str):
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        pass
    # tolerate comments and trailing commas (tsconfig, mcp.json, settings.json)
    t = re.sub(r'("(?:\\.|[^"\\])*")|/\*.*?\*/|//[^\n]*', lambda m: m.group(1) or "", text, flags=re.S)
    t = re.sub(r",(\s*[}\]])", r"\1", t)
    try:
        return json.loads(t)
    except ValueError:
        return None


def frontmatter(text: str):
    text = text.lstrip("﻿").replace("\r\n", "\n")
    m = re.match(r"^---[ \t]*\n(.*?)\n---[ \t]*(?:\n|$)(.*)$", text, re.S)
    if not m:
        return None, text
    raw, body = m.group(1), m.group(2)
    fields, key = {}, None
    for line in raw.splitlines():
        top = re.match(r"^([A-Za-z][\w-]*):\s*(.*)$", line)
        if top:
            key, v = top.group(1), top.group(2).strip()
            fields[key] = "" if v in (">", "|", ">-", "|-", ">+", "|+") else v.strip("'\"")
        elif key and line[:1] in (" ", "\t"):
            fields[key] = (fields[key] + " " + line.strip()).strip()
    return fields, body


def words(text: str) -> int:
    return len(re.findall(r"[A-Za-z][A-Za-z'-]+", text))


def pct(x) -> str:
    return "n/a" if x is None else f"{round(x * 100)}%"


def plural(n, one, many=None):
    return f"{n} {one if n == 1 else (many or one + 's')}"


def clip(s: str, n=140) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


# ── the repository ────────────────────────────────────────────────────────────────────

class Repo:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.name = self.root.name
        self.files, self.dirs = [], set()
        self.truncated = False
        self.pruned = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            rd = os.path.relpath(dirpath, self.root)
            rd = "" if rd == "." else rd.replace(os.sep, "/")
            self.pruned += [f"{rd}/{d}" if rd else d for d in dirnames
                            if d in ("coverage", "build", "target", "reports", "test-results", ".nyc_output", "out")]
            dirnames[:] = sorted(d for d in dirnames
                                 if d not in IGNORE_DIRS and not d.endswith(".egg-info"))
            if rd:
                self.dirs.add(rd)
            for fn in sorted(filenames):
                if fn == ".DS_Store":
                    continue
                self.files.append(f"{rd}/{fn}" if rd else fn)
            if len(self.files) >= MAX_FILES:
                self.truncated = True
                break
        self.fileset = set(self.files)
        self.by_name = defaultdict(list)
        for f in self.files:
            self.by_name[base(f).lower()].append(f)
        self._text = {}
        self.has_git = bool(shutil.which("git")) and (self.git("rev-parse", "--is-inside-work-tree") or "").strip() == "true"

    def git(self, *args):
        try:
            p = subprocess.run(["git", "-c", "safe.directory=*", "-C", str(self.root), *args],
                               capture_output=True, text=True, timeout=60)
            return p.stdout if p.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            return None

    def read(self, rel: str, limit: int = TEXT_LIMIT, cache: bool = True) -> str:
        if rel in self._text:
            return self._text[rel]
        p = self.root / rel
        txt = ""
        try:
            if not p.is_symlink() and p.stat().st_size <= limit:
                data = p.read_bytes()
                if b"\x00" not in data[:2048]:
                    txt = data.decode("utf-8", "replace")
        except OSError:
            pass
        if cache:
            self._text[rel] = txt
        return txt

    def lines(self, rel: str) -> int:
        try:
            with open(self.root / rel, "rb") as fh:
                return sum(chunk.count(b"\n") for chunk in iter(lambda: fh.read(1 << 16), b"")) + 1
        except OSError:
            return 0

    def match(self, pattern: str, flags=re.I):
        rx = re.compile(pattern, flags)
        return [f for f in self.files if rx.search(f)]

    def named(self, *names):
        out = []
        for n in names:
            out += self.by_name.get(n.lower(), [])
        return sorted(set(out))

    def grep(self, files, pattern, flags=re.I, limit=TEXT_LIMIT):
        rx = re.compile(pattern, flags)
        hits = []
        for f in files:
            t = self.read(f, limit)
            for i, line in enumerate(t.splitlines(), 1):
                if rx.search(line):
                    hits.append((f, i, line))
        return hits


# ── facts every check shares ──────────────────────────────────────────────────────────

CI_RX = (r"(^|/)\.github/workflows/[^/]+\.ya?ml$|(^|/)azure-pipelines[^/]*\.ya?ml$"
         r"|(^|/)\.azure-?pipelines/.+\.ya?ml$|(^|/)\.azuredevops/.+\.ya?ml$|(^|/)\.gitlab-ci\.ya?ml$"
         r"|(^|/)jenkinsfile[^/]*$|(^|/)bitbucket-pipelines\.ya?ml$|(^|/)\.circleci/config\.ya?ml$"
         r"|(^|/)(pipelines?|\.pipelines|ci)/[^/]+\.ya?ml$|(^|/)\.drone\.ya?ml$|(^|/)\.travis\.ya?ml$"
         r"|(^|/)\.buildkite/[^/]+\.ya?ml$")
CONTEXT_KINDS = [
    (r"(^|/)second-brain\.md$", "SECOND-BRAIN.md", "Autopilot, tool-agnostic"),
    (r"(^|/)agents\.md$", "AGENTS.md", "Copilot, Codex, Cursor and others"),
    (r"(^|/)\.github/copilot-instructions\.md$", "copilot-instructions.md", "GitHub Copilot"),
    (r"(^|/)\.github/instructions/[^/]+\.instructions\.md$", "*.instructions.md", "GitHub Copilot, per path"),
    (r"(^|/)claude\.md$", "CLAUDE.md", "Claude Code"),
    (r"(^|/)\.cursorrules$|(^|/)\.cursor/rules/[^/]+$", "Cursor rules", "Cursor"),
    (r"(^|/)gemini\.md$", "GEMINI.md", "Gemini CLI"),
    (r"(^|/)\.windsurfrules$", ".windsurfrules", "Windsurf"),
]
TEMPLATE_RX = re.compile(r"(^|/)_?templates?/|(^|/)_template/|(^|/)examples?/|(^|/)samples?/|(^|/)fixtures?/", re.I)
CMD_RX = re.compile(
    r"\b(npm|npx|yarn|pnpm|bun|nx|ng|gradlew|gradle|mvn|mvnw|make|pytest|tox|poetry|uv|go|cargo|"
    r"dotnet|xcodebuild|swift|fastlane|bundle|rake|just|task)\b[^\n`]*\b(test|lint|build|run|check|"
    r"verify|serve|start|format|e2e|typecheck|install|ci)\b", re.I)


class Facts:
    def __init__(self, r: Repo):
        self.r = r
        self.sources, self.tests = [], []
        for f in r.files:
            e = ext_of(f)
            if e not in LANG_OF or GENERATED_RX.search(f):
                continue
            (self.tests if is_test(f) else self.sources).append(f)
        self.langs = Counter(LANG_OF[ext_of(f)] for f in self.sources + self.tests)
        rs = [x for x in self.sources if x.endswith(".rs")][:20000]
        self.inline_tests = sum(1 for x in rs if "#[cfg(test)]" in r.read(x, cache=False) or "#[test]" in r.read(x, cache=False))
        self.dominant = self.langs.most_common(1)[0][0] if self.langs else None

        self.root_pkg = load_json(r.read("package.json")) or {} if "package.json" in r.fileset else {}
        if not isinstance(self.root_pkg, dict):
            self.root_pkg = {}
        self.scripts = self.root_pkg.get("scripts") or {}
        if not isinstance(self.scripts, dict):
            self.scripts = {}
        self.manifests = r.match(
            r"(^|/)(package\.json|pom\.xml|build\.gradle(\.kts)?|libs\.versions\.toml|requirements[^/]*\.txt"
            r"|pyproject\.toml|setup\.cfg|setup\.py|podfile|package\.swift|go\.mod|cargo\.toml|gemfile"
            r"|[^/]+\.csproj|directory\.packages\.props|pubspec\.yaml|composer\.json)$")

        # pipelines
        self.ci_files = r.match(CI_RX)
        raw = "\n".join(r.read(f) for f in self.ci_files)
        self.ci_text = self._expand_ci(raw).lower()
        self.ci_external = bool(re.search(
            r"uses:\s*[\w.-]+/[\w.-]+/\.github/workflows/|template:\s*\S+@\S+|^\s*-\s*project:\s"
            r"|^include:\s*\n\s*-\s*(project|remote):|@library\(", raw, re.I | re.M))

        # context files
        self.context = []
        for f in r.files:
            for rx, label, tool in CONTEXT_KINDS:
                if re.search(rx, f, re.I) and not TEMPLATE_RX.search(f):
                    self.context.append((f, label, tool))
                    break
        top = lambda f: f.count("/") == 0 or re.match(r"^(\.github|\.claude|\.cursor|docs)/", f, re.I)
        self.context_root = [c for c in self.context if top(c[0])]
        self.context_nested = [c for c in self.context if not top(c[0])]

        # AI parts
        notpl = lambda fs: [f for f in fs if not TEMPLATE_RX.search(f)]
        self.skills = notpl(r.named("SKILL.md"))
        self.agents = notpl(r.match(
            r"\.agent\.md$|(^|/)\.github/chatmodes/[^/]+\.chatmode\.md$|(^|/)\.claude/agents/[^/]+\.md$"
            r"|(^|/)(sub)?agents/[^/]+/agent\.md$"))
        self.prompts = notpl(r.match(r"\.prompt\.md$|(^|/)\.claude/commands/[^/]+\.md$"))
        self.blocks = notpl(r.named("BLOCK.md"))
        self.chains = notpl(r.named("CHAIN.md"))
        self.registry = notpl(r.named("REGISTRY.md"))
        self.has_parts = bool(self.skills or self.agents or self.blocks or self.chains)
        self.evaluable = self.skills + self.blocks

        self.stack = self._stack()
        self._deep = None

    @property
    def deep(self):
        if self._deep is None:
            self._deep = {} if QUICK else adlc_deep.analyse(self.r, self, is_test, COVERAGE_PATHS)
        return self._deep

    def _expand_ci(self, raw: str) -> str:
        t, seen = raw, set()
        for _ in range(2):  # follow npm scripts two levels deep
            for name in re.findall(r"(?:npm run|npm|yarn|pnpm(?: run)?|bun run)\s+([\w:.-]+)", t):
                if name in self.scripts and name not in seen:
                    seen.add(name)
                    t += f"\n{name}: {self.scripts[name]}"
        if re.search(r"\bmake\s+[\w-]+", t) and "Makefile" in self.r.fileset:
            t += "\n" + self.r.read("Makefile")
        if re.search(r"gradlew?\b[^\n]*\b(build|check)\b", t):
            t += "\n(gradle build/check runs: test build lint)"
        if re.search(r"mvnw?\b[^\n]*\b(verify|install|package|deploy)\b", t) and "skiptests" not in t.lower():
            t += "\n(maven lifecycle runs: test build)"
        return t

    def _stack(self):
        r, s = self.r, []
        deps = json.dumps({k: v for k, v in self.root_pkg.items() if "ependencies" in k}).lower()
        if "nx.json" in r.fileset:
            s.append("Nx monorepo")
        if r.named("angular.json") or "@angular/core" in deps:
            s.append("Angular")
        if '"react"' in deps:
            s.append("React")
        if '"vue"' in deps:
            s.append("Vue")
        if "package.json" in r.fileset:
            s.append("Node.js")
        if r.named("pom.xml"):
            s.append("Maven")
        if r.match(r"(^|/)build\.gradle(\.kts)?$"):
            s.append("Gradle")
        if r.named("AndroidManifest.xml"):
            s.append("Android")
        if r.named("Package.swift") or any(d.endswith(".xcodeproj") for d in r.dirs):
            s.append("iOS/Swift")
        if r.named("pyproject.toml", "requirements.txt", "setup.py"):
            s.append("Python")
        if "go.mod" in r.fileset:
            s.append("Go")
        if r.match(r"\.csproj$"):
            s.append(".NET")
        if "Cargo.toml" in r.fileset:
            s.append("Rust")
        if r.named("Dockerfile"):
            s.append("Docker")
        if r.match(r"(^|/)(charts|helm|k8s|kubernetes|manifests)/"):
            s.append("Kubernetes")
        return s

    def manifest_text(self):
        return "\n".join(self.r.read(f) for f in self.manifests[:400]).lower()


# ── the rubric ────────────────────────────────────────────────────────────────────────

CHECKS = []


def check(cid, stage, lens, weight, title, why, fix, task, session):
    def deco(fn):
        CHECKS.append(dict(id=cid, stage=stage, lens=lens, weight=weight, title=title, why=why,
                           fix=fix, task=task, session=session, fn=fn))
        return fn
    return deco


def res(score, finding, evidence=None, **data):
    return {"score": None if score is None else round(max(0.0, min(1.0, score)), 2),
            "finding": finding, "evidence": evidence or [], "data": data}


def ls(files, n=5):
    out = list(files[:n])
    if len(files) > n:
        out.append(f"… and {len(files) - n} more")
    return out


# 1 · PLAN ──────────────────────────────────────────────────────────────────────────────

@check("P1", "plan", "agentic", 2, "Intent has a template",
       "Agents guess when intent is vague. A template makes the what, the why and done-when explicit before work starts.",
       "Add an issue or intent template with: what, why, customer, the pain in one sentence, done when.",
       "T3.1", "S2 · Q4")
def c_intent(r, f):
    """Issue/story/intent templates (.github/ISSUE_TEMPLATE, intent*.md, readiness policy) and whether they ask for a why and done-when."""
    cands = r.match(r"(^|/)\.github/issue_template/[^/]+$|(^|/)\.gitlab/issue_templates/|"
                    r"(^|/)\.azuredevops/.*(issue|work).*template|(^|/)intent[^/]*\.md$|"
                    r"(^|/)templates?/[^/]*(intent|story|feature|request)[^/]*\.md$|"
                    r"(^|/)assets/[^/]*(intent|readiness|story)[^/]*\.md$|(^|/)readiness-policy\.md$|"
                    r"(^|/)definition[-_ ]of[-_ ]ready[^/]*\.md$")
    if not cands:
        return res(0, "No issue, story or intent template found.")
    t = "\n".join(r.read(x) for x in cands)
    why = bool(re.search(r"\b(why|problem|pain|motivation|business value|so that|context|impact)\b", t, re.I))
    done = bool(re.search(r"done when|acceptance|definition of (done|ready)|success criteria|expected (result|outcome|behaviou?r)", t, re.I))
    s = 0.5 + 0.25 * why + 0.25 * done
    miss = [n for n, ok in (("a why", why), ("done-when / acceptance criteria", done)) if not ok]
    return res(s, f"{plural(len(cands), 'template')} found" + (f"; missing {', '.join(miss)}." if miss else ", with a why and done-when."), ls(cands))


@check("P2", "plan", "foundation", 2, "Every change traces back to an intent",
       "When a commit can't be traced to a ticket, neither a person nor an agent can find the why behind the code.",
       "Put the Jira key in every commit or PR title, and check it with a commit-msg hook or a PR check.",
       "T3.2", "Q4")
def c_trace(r, f):
    """Share of the last 200 commits whose subject carries a ticket key (ABC-123) or PR number."""
    if not r.has_git:
        return res(None, "Not a git checkout, so commit history can't be read.")
    log = r.git("log", "-n", "200", "--no-merges", "--pretty=%s", "--", ".")
    subjects = [s for s in (log or "").splitlines() if s.strip()]
    if not subjects:
        return res(None, "No commit history found.")
    rx = re.compile(r"\b[A-Z][A-Z0-9]{1,9}-\d+\b|(?:AB)?#\d+\b")
    hit = sum(bool(rx.search(s)) for s in subjects)
    share = hit / len(subjects)
    return res(min(1.0, share / 0.8),
               f"{hit} of the last {plural(len(subjects), 'commit')} reference a ticket or PR ({pct(share)}).",
               share=round(share, 2))


# 2 · DESIGN ────────────────────────────────────────────────────────────────────────────

@check("D1", "design", "foundation", 2, "Design decisions are written down",
       "An agent can't follow a decision it can't read. Decisions that live in heads get re-made, differently, by every agent run.",
       "Start an ADR folder (docs/adr) and record the next three decisions; add ARCHITECTURE.md with the big picture.",
       "T4", "S4")
def c_adr(r, f):
    """ADR folders (docs/adr, decisions/) and an ARCHITECTURE.md or architecture docs."""
    adrs = [x for x in r.match(r"(^|/)(adrs?|decisions|architecture[-_]decisions|architecture/decisions)/[^/]+\.(md|adoc|rst)$"
                               r"|(^|/)adr[-_ ]?\d+[^/]*\.(md|adoc)$") if not base(x).lower().startswith(("readme", "template", "index"))]
    arch = r.match(r"(^|/)architecture[^/]*\.(md|adoc|rst)$|(^|/)docs?/architecture/[^/]+\.(md|adoc)$|(^|/)design[-_]?docs?/[^/]+\.md$")
    if len(adrs) >= 3 or (adrs and arch):
        s = 1.0
    elif adrs:
        s = 0.7
    elif arch:
        s = 0.6
    else:
        s = 0
    found = (f"{plural(len(adrs), 'ADR')}" if adrs else "no ADRs") + (", architecture doc present" if arch else ", no architecture doc")
    return res(s, found[0].upper() + found[1:] + ".", ls(arch + adrs))


@check("D2", "design", "foundation", 2, "Interfaces are machine-readable",
       "An agent that reads the contract stops guessing the payload from the code.",
       "Check the interface spec into the repo: OpenAPI, GraphQL schema, protobuf or AsyncAPI. If this repo has no interface, ignore this check.",
       "T4.6", "S4 · S9")
def c_contracts(r, f):
    """OpenAPI, AsyncAPI, GraphQL, protobuf, Avro or JSON-schema files checked into the repo."""
    specs = r.match(r"(^|/)[^/]*(openapi|swagger|asyncapi)[^/]*\.(ya?ml|json)$|\.(graphql|gql|graphqls|proto|avsc)$"
                    r"|\.schema\.json$|(^|/)schemas?/[^/]+\.json$")
    if specs:
        kinds = sorted({k for k in ("openapi", "swagger", "asyncapi", "graphql", "gql", "proto", "avsc", "schema")
                        for x in specs if k in x.lower()})
        return res(1.0, f"{plural(len(specs), 'interface file')} ({', '.join(kinds)}).", ls(specs))
    m = f.manifest_text()
    if re.search(r"springdoc|swashbuckle|@nestjs/swagger|drf-spectacular|fastapi|nswag|apollo-server|type-graphql|@nestjs/graphql", m):
        return res(0.5, "The API spec is generated at runtime, not checked in: an agent can't read it offline.")
    return res(0, "No OpenAPI, GraphQL, protobuf or JSON schema files found.")


@check("D3", "design", "foundation", 3, "Architecture rules run as code",
       "Agents break layering when the rule only lives in a wiki. A boundary check catches it on every run, at no cost.",
       "Turn your layering rules into a lint rule: Nx module boundaries with real tags, dependency-cruiser, ArchUnit, Konsist or import-linter.",
       "T5.4", "S9")
def c_boundaries(r, f):
    """Nx enforce-module-boundaries with real tag rules, eslint boundaries, dependency-cruiser, ArchUnit, Konsist, import-linter."""
    eslint = r.match(r"(^|/)(\.eslintrc(\.[\w]+)?|eslint\.config\.[cm]?[jt]s|tslint\.json)$")
    t = "\n".join(r.read(x) for x in eslint[:300])
    m = f.manifest_text()
    ev, strong, weak = [], False, False
    if re.search(r"enforce-module-boundaries", t):
        tags = set(re.findall(r"sourceTag['\"]?\s*:\s*['\"]([^'\"]+)", t))
        real = tags - {"*"}
        if real:
            strong = True
            ev.append(f"Nx enforce-module-boundaries with {plural(len(real), 'tag rule')}: {', '.join(sorted(real)[:6])}")
        else:
            weak = True
            ev.append("Nx enforce-module-boundaries is on, but only with the default '*' → '*' constraint, which allows every dependency")
    if re.search(r"eslint-plugin-boundaries|boundaries/element-types|import/no-restricted-paths", t + m):
        strong = True
        ev.append("eslint boundaries / no-restricted-paths rules")
    dc = r.match(r"(^|/)\.dependency-cruiser\.[cm]?[jt]s(on)?$")
    if dc:
        strong = True
        ev.append(f"dependency-cruiser: {dc[0]}")
    for word, label in (("archunit", "ArchUnit"), ("konsist", "Konsist"), ("netarchtest", "NetArchTest"),
                        ("import-linter", "import-linter"), ("importlinter", "import-linter"), ("depguard", "depguard"),
                        ("tach", "tach")):
        if re.search(rf"\b{word}\b", m) or (word == "importlinter" and r.named(".importlinter")):
            strong = True
            ev.append(label)
    if not (strong or weak):
        if re.search(r"no-restricted-imports", t):
            weak = True
            ev.append("eslint no-restricted-imports (rules on imports, not on layers)")
        if r.match(r"(^|/)project\.json$") and any('"tags": ["' in r.read(x) for x in r.match(r"(^|/)project\.json$")[:200]):
            weak = True
            ev.append("Nx project tags exist but no rule enforces them")
    if strong:
        return res(1.0, "Layering is enforced by a tool.", ev)
    if weak:
        return res(0.5, "There is a hook for boundaries, but it doesn't enforce your layering yet.", ev)
    return res(0, "No architecture rule runs as code.")


@check("D4", "design", "agentic", 2, "Specifications are executable",
       "A spec that runs as a test is one format that agents and people both read, and it can't drift from the code.",
       "Write the acceptance criteria of one feature in Given/When/Then and bind every step to a step definition, so the .feature file runs in CI.",
       "T4.6", "S2 · S9")
def c_spec(r, f):
    """Gherkin .feature files, step definitions (Cucumber JS/JVM, SpecFlow, behave, pytest-bdd) and the share of steps that match one; Markdown spec files."""
    b = f.deep.get("bdd") or {}
    feats, defs = b.get("features", 0), b.get("stepdefs", 0)
    specs = r.match(r"(^|/)specs?/[^/]+\.md$|(^|/)spec\.md$|(^|/)[^/]*\.spec\.md$|(^|/)assets/spec[^/]*\.md$")
    if QUICK:
        feats = len(r.match(r"\.feature$"))
        return res(0.5 if feats else 0.4 if specs else 0, f"{plural(feats, '.feature file')} (quick scan: step binding not checked).")
    if feats and defs:
        bp = b.get("bound_pct") or 0
        ev = [f"unbound: “{clip(t, 90)}” ×{n}" for t, n in b.get("unbound", [])[:5]]
        return res(0.5 + 0.5 * bp / 100, f"{plural(feats, '.feature file')}, {plural(defs, 'step definition')}: {bp}% of steps are bound to code"
                   + (f"; {plural(b.get('unbound_distinct', 0), 'distinct step')} without a definition." if b.get("unbound_distinct") else "."), ev)
    if feats:
        return res(0.5, f"{plural(feats, '.feature file')}, but no step definitions found: Gherkin is documentation, not a test yet.", ls(r.match(r"\.feature$")))
    if specs:
        return res(0.4, f"{plural(len(specs), 'spec file')} in Markdown. Readable, but not executable.", ls(specs))
    return res(0, "No Gherkin features or spec files found.")


@check("D5", "design", "agentic", 1, "Policy lives outside the parts",
       "A part that decides can't be reused. Thresholds, channels and project keys belong in policy files (the S9 Policy Wall).",
       "Create policy/<domain>.md for the decisions your skills and agents now hard-code, each with a team-lead owner.",
       "T4.1 · T4.2", "S9")
def c_policy(r, f):
    """policy/*.md or *-policy.md next to the AI parts (only scored when the repo has AI parts)."""
    if not f.has_parts:
        return res(None, "No AI parts (skills, agents, blocks) in this repo yet.")
    pol = r.match(r"(^|/)polic(y|ies)/[^/]+\.(md|ya?ml|json)$|(^|/)[^/]*-policy\.md$")
    if pol:
        return res(1.0, f"{plural(len(pol), 'policy file')} next to the parts.", ls(pol))
    return res(0, "AI parts exist, but there is no policy file: decisions are probably inside the parts.")


# 3 · BUILD ─────────────────────────────────────────────────────────────────────────────

@check("B1", "build", "agentic", 3, "Team knowledge is in a context file",
       "The context file is the first thing an agent reads. Knowledge in heads is invisible to agents.",
       "Write SECOND-BRAIN.md (architecture rules, naming, Golden Path, commands) and point AGENTS.md or copilot-instructions.md at it.",
       "T5.1", "S1 · S3")
def c_context(r, f):
    """SECOND-BRAIN.md, AGENTS.md, copilot-instructions.md, CLAUDE.md: size, commands, architecture, conventions, tests, placeholders, freshness, and whether a tool loads it."""
    prim = f.context_root or f.context_nested
    if not prim:
        return res(0, "No context file for agents (SECOND-BRAIN.md, AGENTS.md, copilot-instructions.md, CLAUDE.md).")
    text = "\n".join(r.read(c[0]) for c in prim)
    n = words(text)
    ev = [f"{c[0]}  ({c[2]})" for c in prim[:6]]
    if f.context_nested and f.context_root:
        ev.append(f"+ {plural(len(f.context_nested), 'nested context file')} for sub-projects")
    parts = {
        "size": 1.0 if n >= 300 else 0.5 if n >= 120 else 0.0,
        "commands": 1.0 if CMD_RX.search(text) else 0.0,
        "architecture": 1.0 if re.search(r"\b(architecture|layers?|folder structure|directory|modules?|boundar\w*|domain|monorepo|package structure)\b", text, re.I) else 0.0,
        "conventions": 1.0 if re.search(r"\b(naming|conventions?|code style|patterns?|always|never|do not|don't|must)\b", text, re.I) else 0.0,
        "testing": 1.0 if re.search(r"\b(tests?|testing|spec|coverage|e2e)\b", text, re.I) else 0.0,
    }
    s = 0.2 + 0.2 * parts["size"] + 0.15 * parts["commands"] + 0.15 * parts["architecture"] + 0.1 * parts["conventions"] + 0.1 * parts["testing"]
    notes = []
    holes = len(re.findall(r"\b(TODO|TBD)\b|to be (written|filled|added)|\(to be |lorem ipsum|- \[ \] Rule", text, re.I))
    if holes >= 3:
        s -= 0.15
        notes.append(f"{holes} placeholders (TODO, TBD, 'to be written'): the file is still a template")
    fresh = 1.0
    if r.has_git:
        newest = (r.git("log", "-1", "--format=%ct", "--", ".") or "").strip()
        last = [(r.git("log", "-1", "--format=%ct", "--", c[0]) or "").strip() for c in prim]
        last = [int(x) for x in last if x.isdigit()]
        if newest.isdigit() and last:
            lag = (int(newest) - max(last)) / 86400
            if lag > 120:
                fresh = 0.0
                notes.append(f"last updated {int(lag)} days before the latest commit: probably stale")
    s += 0.1 * fresh
    labels = {c[1] for c in prim}
    if n < 120:
        s = min(s, 0.5)
    if not f.context_root:
        s = min(s, 0.5)
        notes.append("only nested context files: an agent working from the repo root starts without context")
    if labels == {"SECOND-BRAIN.md"}:
        s = min(s, 0.5)
        notes.append("only SECOND-BRAIN.md: no tool loads it automatically. Link it from AGENTS.md or .github/copilot-instructions.md")
    elif "SECOND-BRAIN.md" in labels:
        entry = "\n".join(r.read(c[0]) for c in f.context if c[1] != "SECOND-BRAIN.md")
        if "second-brain" not in entry.lower():
            notes.append("SECOND-BRAIN.md exists, but no tool entry file links to it")
            s -= 0.1
    missing = [k for k, v in parts.items() if v == 0 and k != "size"]
    if parts["size"] == 0:
        notes.append(f"only {n} words")
    if missing:
        notes.append("doesn't cover " + ", ".join(missing))
    head = f"{plural(len(prim), 'context file')}, {n} words"
    return res(s, head + (": " + "; ".join(notes) + "." if notes else ", covering commands, architecture, conventions and tests."), ev, words=n)


@check("B2", "build", "foundation", 3, "The agent can check its own work",
       "An agent that can't run the build, the linter and the tests hands you unverified work, and you become the test suite.",
       "Make sure test, lint and build each run with one command, and write those commands in the context file.",
       "T5.1", "S6")
def c_commands(r, f):
    """One-command test, lint and build (package scripts, Nx, Gradle, Maven, Make, pytest…) and whether they are written where an agent reads."""
    cmds = set()
    sc = {k.lower(): v for k, v in f.scripts.items()}
    for k in sc:
        for kind in ("test", "lint", "build"):
            if k == kind or k.startswith(kind + ":") or k.endswith(":" + kind):
                cmds.add(kind)
    if "nx.json" in r.fileset:
        cmds |= {"test", "lint", "build"}
    if r.match(r"(^|/)gradlew$") or r.match(r"(^|/)build\.gradle(\.kts)?$"):
        cmds |= {"test", "build"}
        if re.search(r"detekt|ktlint|spotless|checkstyle|lint", f.manifest_text()):
            cmds.add("lint")
    if r.named("pom.xml"):
        cmds |= {"test", "build"}
    if "Makefile" in r.fileset:
        mk = r.read("Makefile")
        for kind in ("test", "lint", "build"):
            if re.search(rf"^{kind}\s*:", mk, re.M):
                cmds.add(kind)
    if r.named("pytest.ini", "tox.ini", "noxfile.py") or "pytest" in f.manifest_text():
        cmds.add("test")
    if r.named("go.mod"):
        cmds |= {"test", "build"}
    if r.named("Cargo.toml"):
        cmds |= {"test", "build", "lint"}
    for jf in r.named("justfile", ".justfile", "Taskfile.yml", "taskfile.yaml"):
        for recipe in re.findall(r"^([A-Za-z_][\w-]*)[^\n:=]*:(?!=)", r.read(jf), re.M):
            for kind, names in (("test", ("test",)), ("lint", ("lint", "clippy", "fmt", "format", "check")), ("build", ("build", "compile"))):
                if recipe.lower().startswith(names):
                    cmds.add(kind)
    if r.match(r"\.(sln|csproj)$"):
        cmds |= {"test", "build"}
    if r.named("Package.swift"):
        cmds |= {"test", "build"}
    docs = [c[0] for c in f.context] + [x for x in r.named("README.md") if x.count("/") == 0] + r.named("CONTRIBUTING.md")
    documented = [d for d in docs if CMD_RX.search(r.read(d))]
    s = 0.4 * ("test" in cmds) + 0.1 * ("lint" in cmds) + 0.1 * ("build" in cmds) + 0.4 * bool(documented)
    found = ", ".join(sorted(cmds)) or "none"
    documented = sorted(set(documented), key=documented.index)
    where = (f"documented in {', '.join(documented[:3])}" if documented
             else "not documented where an agent reads")
    return res(s, f"Commands found: {found}; {where}.", ls(documented))


SKILL_NAME_RX = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
TRIGGER_RX = re.compile(r"\buse (?:this |it )?(?:skill |agent )?(?:when|whenever|for|to|if|after|before)\b|\bwhen (?:the )?user\b|\btriggers?\b|\bwhenever\b|\binvoke\b", re.I)
BOUNDARY_RX = re.compile(r"\bnot for\b|\bdo not use\b|\bdon'?t use\b|\bnot when\b|\bnever use\b|\binstead\b|\bnear[- ]miss\b|\bnot (?:to be )?used for\b|\bnot (?:suitable|meant|intended) for\b|\bonly for\b|\bexcept\b", re.I)


def skill_review(r, path):
    fm, body = frontmatter(r.read(path))
    issues = []
    if fm is None:
        return 0.0, ["no frontmatter"]
    name, desc = fm.get("name", ""), fm.get("description", "")
    folder = base(parent(path))
    if not name:
        issues.append("name missing")
    elif not SKILL_NAME_RX.match(name) or len(name) > 64:
        issues.append(f"name '{name}' breaks the spec (lowercase, hyphens, max 64)")
    elif folder and name != folder:
        issues.append(f"name '{name}' doesn't match folder '{folder}'")
    if not desc:
        issues.append("description missing")
    elif len(desc) > 1024:
        issues.append(f"description is {len(desc)} chars (max 1024)")
    if len(body.splitlines()) > 500:
        issues.append("body over 500 lines: move detail to references/")
    trig, bound = bool(TRIGGER_RX.search(desc)), bool(BOUNDARY_RX.search(desc))
    if desc and not trig:
        issues.append("description doesn't say when to use it")
    if desc and not bound:
        issues.append("description has no boundary (Not for … / near miss)")
    spec_ok = not any(i.startswith(("name", "description missing", "description is", "body", "no front")) for i in issues)
    return 0.4 * spec_ok + 0.3 * trig + 0.3 * bound, issues


def agent_review(r, path):
    fm, _ = frontmatter(r.read(path))
    if fm is None:
        return 0.0, ["no frontmatter (no description, no tools line)"]
    issues = []
    if not fm.get("description"):
        issues.append("description missing")
    tools = fm.get("tools", "").replace(" ", "")
    explicit = bool(tools) and tools not in ("*", "['*']", '["*"]', "[]")
    if not explicit:
        issues.append("no explicit tools line: the agent gets every tool (not least privilege)")
    return 0.5 * bool(fm.get("description")) + 0.5 * explicit, issues


@check("B3", "build", "agentic", 2, "Skills and agents: valid, findable, least privilege",
       "A skill nobody can trigger reliably is noise. An agent without a tools line can do anything.",
       "Move the rule you retype most into a skill. Give each description a 'Use when' and a 'Not for'; give each agent an explicit tools line.",
       "T5.3 · T5.5", "S4 · S5 · S6")
def c_skills(r, f):
    """SKILL.md against the agentskills.io spec plus a "Use when" and a "Not for" in the description; agents with an explicit tools line."""
    if not (f.skills or f.agents):
        if f.prompts:
            return res(0.3, f"{plural(len(f.prompts), 'prompt file')}, but no skills or agents yet.", ls(f.prompts))
        return res(0, "No skills, agents or prompt files in the repo.")
    scores, issues = [], []
    for p in f.skills[:400]:
        s, iss = skill_review(r, p)
        scores.append(s)
        issues += [f"{p}: {i}" for i in iss]
    for p in f.agents[:400]:
        s, iss = agent_review(r, p)
        scores.append(s)
        issues += [f"{p}: {i}" for i in iss]
    s = sum(scores) / len(scores)
    head = f"{plural(len(f.skills), 'skill')}, {plural(len(f.agents), 'agent')}, {plural(len(f.prompts), 'prompt file')}"
    clean = sum(1 for x in scores if x >= 0.99)
    return res(s, f"{head}; {clean} of {len(scores)} pass every check.", ls(issues, 8),
               skills=len(f.skills), agents=len(f.agents), prompts=len(f.prompts))


@check("B4", "build", "agentic", 1, "Guardrails run as hooks",
       "A guardrail that depends on good habits fails on the busy day. A hook runs every time (Second Brain layer 3).",
       "Add a pre-commit hook (husky + lint-staged, pre-commit or lefthook), then one agent hook that blocks a known pitfall.",
       "T5.4", "S6")
def c_hooks(r, f):
    """Git hooks (husky, lint-staged, pre-commit, lefthook) and agent hooks (.claude/settings.json, .github/hooks)."""
    git_h = (r.match(r"(^|/)\.husky/[^/_][^/]*$") + r.match(r"(^|/)\.pre-commit-config\.ya?ml$|(^|/)\.?lefthook\.ya?ml$|(^|/)\.lintstagedrc")
             + r.match(r"(^|/)\.githooks/"))
    if "lint-staged" in f.root_pkg or "simple-git-hooks" in f.root_pkg:
        git_h.append("package.json (lint-staged / simple-git-hooks)")
    agent_h = [x for x in r.match(r"(^|/)\.claude/settings(\.local)?\.json$") if '"hooks"' in r.read(x)]
    agent_h += r.match(r"(^|/)\.github/hooks/[^/]+\.json$|(^|/)\.cursor/hooks\.json$")
    s = 0.5 * bool(git_h) + 0.5 * bool(agent_h)
    msg = ("Git hooks" if git_h else "No git hooks") + (", agent hooks." if agent_h else ", no agent hooks.")
    return res(s, msg, ls(git_h, 3) + ls(agent_h, 3))


@check("B5", "build", "foundation", 2, "The code gives fast, deterministic feedback",
       "Types, a linter and a formatter tell an agent it's wrong in seconds, before a reviewer has to.",
       "Turn on strict typing (tsconfig strict, mypy), and commit the linter and formatter configs so every run uses the same rules.",
       "T5.4", "S6 · S7")
def c_checkable(r, f):
    """Static or strict types, a linter config and a formatter config for the main language."""
    ev = []
    lang = f.dominant
    m = f.manifest_text()
    types = 0.0
    if lang in TYPED_LANGS:
        types = 1.0
        ev.append(f"{lang} is statically typed")
    elif lang == "TypeScript":
        tsc = r.match(r"(^|/)tsconfig[^/]*\.json$")[:300]
        strict = [x for x in tsc if re.search(r'"strict"\s*:\s*true', r.read(x))]
        types = 1.0 if strict else 0.5
        ev.append(f"TypeScript, strict mode {'on in ' + strict[0] if strict else 'off'}")
    elif lang == "Python":
        if r.named("mypy.ini", ".mypy.ini", "pyrightconfig.json") or re.search(r"\[tool\.(mypy|pyright)\]", m):
            types = 1.0
            ev.append("Python with mypy/pyright")
        else:
            ev.append("Python without a type checker")
    elif lang == "JavaScript":
        if r.named("jsconfig.json") and '"checkjs": true' in r.read(r.named("jsconfig.json")[0]).lower():
            types = 0.5
        ev.append("JavaScript (untyped)")
    lint = bool(r.match(r"(^|/)(\.eslintrc(\.\w+)?|eslint\.config\.[cm]?[jt]s|tslint\.json|biome\.jsonc?|\.swiftlint\.ya?ml"
                        r"|\.golangci\.ya?ml|detekt[^/]*\.ya?ml|checkstyle[^/]*\.xml|\.?ruff\.toml|\.flake8|\.pylintrc|\.rubocop\.yml|clippy\.toml)$")
                or re.search(r"\b(eslint|detekt|ktlint|spotless|checkstyle|ruff|flake8|pylint|swiftlint|stylecop|roslynator|pmd|spotbugs)\b", m)
                or "Cargo.toml" in r.fileset)
    fmt = bool(r.match(r"(^|/)(\.prettierrc[^/]*|prettier\.config\.[cm]?[jt]s|biome\.jsonc?|\.swiftformat|rustfmt\.toml|\.editorconfig|\.clang-format)$")
               or re.search(r"\b(prettier|black|ruff|spotless|ktfmt|ktlint|swiftformat|dotnet-format)\b", m)
               or "go.mod" in r.fileset)
    ev.append("linter config: " + ("yes" if lint else "no"))
    ev.append("formatter config: " + ("yes" if fmt else "no"))
    s = (types + lint + fmt) / 3
    miss = [n for n, v in (("strict types", types >= 1), ("a linter", lint), ("a formatter", fmt)) if not v]
    return res(s, "Types, linter and formatter in place." if not miss else f"Missing: {', '.join(miss)}.", ev)


@check("B6", "build", "foundation", 1, "Code fits in the agent's context",
       "Giant files cost tokens on every run and hide the part that matters (context and token management, S3).",
       "Split the largest files along their responsibilities; start with the ones agents touch most.",
       "T5.6", "S3")
def c_size(r, f):
    """Share of source files over 500 lines; lists the largest."""
    src = f.sources[:60000]
    if not src:
        return res(None, "No source files found.")
    sizes = [(r.lines(x), x) for x in src]
    big = sorted([s for s in sizes if s[0] > 500], reverse=True)
    share = len(big) / len(sizes)
    s = 1.0 if share <= 0.03 else 0.7 if share <= 0.08 else 0.4 if share <= 0.15 else 0.15
    ev = [f"{x} ({n:,} lines)" for n, x in big[:5]]
    return res(s, f"{len(big)} of {len(sizes):,} source files are over 500 lines ({pct(share)}).", ev, share=round(share, 3))


@check("B7", "build", "foundation", 2, "Domain knowledge is written down",
       "Most domain knowledge lives in heads or in a wiki that drifts. An agent can only use what is in the repo.",
       "Write down the top five things only seniors know (rules, terms, edge cases) as docs or as a domain skill with references/.",
       "T5.2", "S3")
def c_knowledge(r, f):
    """README length, docs/ folder, glossary or domain files, references/ inside skills."""
    readme = [x for x in r.named("README.md", "README.adoc", "README.rst", "README") if x.count("/") == 0]
    rw = words(r.read(readme[0])) if readme else 0
    docs = r.match(r"(^|/)(docs?|wiki|documentation)/.+\.(md|mdx|adoc|rst)$")
    glossary = r.match(r"(glossary|ubiquitous|domain[-_ ]?(model|knowledge|language|rules)|business[-_ ]rules|terminology)[^/]*\.(md|adoc|rst|ya?ml)$")
    glossary += [x for x in r.match(r"(^|/)references/[^/]+\.md$") if (parent(parent(x)) + "/SKILL.md").lstrip("/") in r.fileset]
    s = (0.35 if rw >= 400 else 0.2 if rw >= 150 else 0) + (0.35 if len(docs) >= 5 else 0.2 if docs else 0) + (0.3 if glossary else 0)
    return res(s, f"README {rw} words, {plural(len(docs), 'doc')}, " + ("domain or glossary files present." if glossary else "no glossary or domain reference."),
               ls(glossary, 3) + ls(docs, 3))


BLOCK_FIELDS = ["name", "description", "version", "owner", "kind", "user-invocable", "side_effects",
                "inputs", "outputs", "tools", "used_by"]


@check("B8", "build", "agentic", 1, "Parts are registered, with a contract",
       "Forty near-duplicates nobody trusts is the failure mode. A plate on every part (name, version, owner, callers) prevents it.",
       "Keep REGISTRY.md current and give every BLOCK.md all eleven contract fields; run check_library.py on every change.",
       "T8.1 · T4.1", "S9")
def c_registry(r, f):
    """REGISTRY.md and the eleven contract fields on every BLOCK.md (only scored when blocks or chains exist)."""
    if not (f.blocks or f.chains or f.registry):
        return res(None, "No building blocks or chains in this repo (the registry lives in the shared library).")
    complete, ev = 0, []
    for b in f.blocks:
        fm, _ = frontmatter(r.read(b))
        miss = [k for k in BLOCK_FIELDS if not fm or k not in fm]
        complete += not miss
        if miss:
            ev.append(f"{b}: missing {', '.join(miss)}")
    if not f.blocks:
        s = 0.4 * bool(f.registry) + 0.3
        head = ("REGISTRY.md present" if f.registry else "No REGISTRY.md") + f"; {plural(len(f.chains), 'chain')} but no BLOCK.md files in this repo."
        return res(s, head, ls(f.registry + f.chains, 4))
    ratio = complete / len(f.blocks)
    s = 0.4 * bool(f.registry) + 0.6 * ratio
    head = ("REGISTRY.md present" if f.registry else "No REGISTRY.md") + f"; {complete} of {len(f.blocks)} blocks carry the full contract."
    return res(s, head, ls(f.registry, 1) + ls(ev, 6))


# 4 · TEST ──────────────────────────────────────────────────────────────────────────────

@check("T1", "test", "foundation", 3, "There are automated tests",
       "Tests are how an agent proves its change works. Without them every run needs a human to check it by hand.",
       "Start where the agent will work first: add tests around that module before you let an agent change it.",
       "Foundation", "S7")
def c_tests(r, f):
    """Ratio of test files to source files."""
    if not f.sources:
        return res(None, "No source files found.")
    n = len(f.tests) + f.inline_tests
    ratio = n / len(f.sources)
    s = 1.0 if ratio >= 0.5 else 0.7 if ratio >= 0.25 else 0.4 if ratio >= 0.1 else 0.2 if ratio > 0 else 0
    extra = f" (incl. {f.inline_tests:,} Rust files with inline tests)" if f.inline_tests else ""
    return res(s, f"{n:,} test files{extra} for {len(f.sources):,} source files (ratio {ratio:.2f}).", ratio=round(ratio, 2))


@check("T2", "test", "foundation", 3, "Tests run on every change",
       "A test that only runs on a laptop doesn't gate anything. The pipeline is where an agent's change meets the truth.",
       "Run the test suite in the pipeline on every pull request (for Nx: nx affected -t test).",
       "Foundation", "S8")
def c_tests_ci(r, f):
    """A test step in the pipeline definition, and a pull-request trigger."""
    if not f.ci_files:
        return res(0, "No pipeline definition in the repo.")
    has_test = bool(re.search(r"\b(test|tests|jest|vitest|karma|pytest|xctest|verify|e2e|playwright|cypress)\b", f.ci_text))
    ev = ls(f.ci_files, 4)
    if has_test:
        s, msg = 1.0, "Tests run in the pipeline."
        if any("/.github/workflows/" in "/" + x for x in f.ci_files) and not re.search(r"pull_request|merge_group", f.ci_text):
            s, msg = 0.8, "Tests run in the pipeline, but no workflow triggers on pull requests."
        return res(s, msg, ev)
    if f.ci_external:
        return res(0.5, "The pipeline uses a shared template; tests may run there. Check it by hand.", ev)
    return res(0.3, "There is a pipeline, but no test step found in it.", ev)


@check("T3", "test", "foundation", 1, "Coverage is measured, with a floor",
       "A floor stops an agent (or a person) from quietly shipping untested code.",
       "Measure coverage in CI and set a threshold the build enforces; raise it when the number moves up.",
       "Foundation", "S7")
def c_coverage(r, f):
    """Coverage measured (jest, karma, jacoco, kover, pytest-cov, Sonar…) and an enforced threshold."""
    cfg = r.match(r"(^|/)(jest\.config|karma\.conf|vitest\.config|vite\.config|\.nycrc|codecov|sonar-project|\.coveragerc|tox|setup|pyproject|build\.gradle|pom)[^/]*$|(^|/)project\.json$")[:400]
    t = "\n".join(r.read(x) for x in cfg).lower() + "\n" + f.ci_text
    measured = bool(re.search(r"coverage|codecov|coveralls|sonar|jacoco|kover|pytest-cov|--cov\b|istanbul|c8\b", t))
    floor = bool(re.search(r"coveragethreshold|fail_under|--cov-fail-under|jacocotestcoverageverification|minimumcoverage|koververify|"
                           r"thresholds\s*:|check-coverage|qualitygate\.wait|minbound|check:\s*\{", t))
    return res(0.5 * measured + 0.5 * floor,
               ("Coverage measured" if measured else "Coverage not measured") + (" with an enforced threshold." if floor else ", no threshold."))


@check("T4", "test", "foundation", 1, "Behaviour is tested end to end",
       "Unit tests prove the parts; end-to-end tests prove the customer journey still works after an agent's change.",
       "Add one end-to-end test for the most important journey (Playwright or Cypress for web, Espresso/XCUITest/Maestro for mobile).",
       "Foundation", "S7")
def c_e2e(r, f):
    """Playwright, Cypress, WebdriverIO, Detox, Maestro, androidTest or XCUITest set-ups."""
    run = r.match(r"(^|/)(playwright\.config|cypress\.config|wdio\.conf|\.detoxrc|detox\.config)[^/]*$|(^|/)cypress\.json$|(^|/)\.maestro/|(^|/)src/androidTest/|UITests/"
                  r"|(^|/)\.?cucumber\.(js|mjs|cjs|json|ya?ml)$|(^|/)(behave|cucumber)\.ini$")
    if not run and r.match(r"\.feature$") and re.search(r"cucumber|behave|pytest-bdd|specflow|reqnroll|karate", f.manifest_text()):
        run = ["a BDD runner in the dependencies (Cucumber, behave, pytest-bdd, SpecFlow, Karate)"]
    dirs = [d for d in r.dirs if re.search(r"(^|/)(e2e|[\w-]+-e2e)$", d)]
    proto = r.match(r"(^|/)protractor\.conf\.js$")
    if run:
        return res(1.0, "End-to-end tests with a runner.", ls(run, 4))
    if proto:
        return res(0.4, "Protractor config found: Protractor is end-of-life. Move to Playwright or Cypress.", ls(proto))
    if dirs:
        return res(0.6, "E2E folders exist, but no runner config found.", ls(sorted(dirs), 4))
    return res(0, "No end-to-end tests found.")


def eval_review(r, part):
    d = parent(part)
    files = [x for x in r.files if x.startswith(d + "/evals/") or x.startswith(d + "/eval/")]
    cases, near = 0, False
    for x in files:
        t = r.read(x)
        e = ext_of(x)
        if e == ".md":
            cases += len(re.findall(r"^\|\s*\d", t, re.M)) + len(re.findall(r"^#{2,4}\s*(case|eval|test)\b", t, re.M | re.I))
        elif e == ".jsonl":
            cases += sum(1 for line in t.splitlines() if line.strip())
        elif e == ".json":
            j = load_json(t)
            if isinstance(j, list):
                cases += len(j)
            elif isinstance(j, dict):
                lst = next((v for k, v in j.items() if k in ("evals", "cases", "tests", "examples") and isinstance(v, list)), None)
                cases += len(lst) if lst is not None else 1
        elif e in (".yaml", ".yml"):
            cases += len(re.findall(r"^\s*-\s*(prompt|input|query|vars|description|id|name)\s*:", t, re.M)) or 1
        if re.search(r"near[- ]?miss|should not (use|trigger)|must not (use|trigger)|should_trigger\"?\s*:\s*false|negative", t, re.I):
            near = True
    s = (0.8 if cases >= 3 else 0.4 if cases else 0.0) + (0.2 if near and cases else 0.0)
    return s, cases, near


@check("T5", "test", "agentic", 2, "Every AI part has evals",
       "One run is not evidence. Three cases (two should-use, one near miss), run 3 to 5 times, give you a pass rate.",
       "Add evals/cases.md next to each skill: define FAIL before you run, include a near miss, record the pass rate.",
       "T6.1 · T6.2", "S7")
def c_evals(r, f):
    """evals/ next to every skill and block: three or more cases and a near miss."""
    if not f.evaluable:
        return res(None, "No skills or blocks to evaluate.")
    rows, total = [], 0.0
    for p in f.evaluable[:400]:
        s, n, near = eval_review(r, p)
        total += s
        if s < 1:
            rows.append(f"{parent(p) or '.'}: {plural(n, 'case')}" + ("" if near or not n else ", no near miss"))
    s = total / len(f.evaluable[:400])
    full = len(f.evaluable[:400]) - len(rows)
    capped = f" (first 400 of {len(f.evaluable)} checked)" if len(f.evaluable) > 400 else ""
    return res(s, f"{full} of {len(f.evaluable[:400])} parts have three or more cases including a near miss{capped}.", ls(rows, 8))


@check("T6", "test", "agentic", 1, "Evals and validation run automatically",
       "Evals that run by hand stop running. In the pipeline they catch a skill that drifted.",
       "Run the skill validator (validate_skills.py / check_library.py) in CI first; add an eval runner when the tool verdict (T6.4) is in.",
       "T6.4 · T6.5", "S7")
def c_evals_ci(r, f):
    """Skill validation or an eval runner in the pipeline (validate_skills.py, check_library.py, skillgrade, promptfoo…)."""
    if not f.has_parts:
        return res(None, "No AI parts to evaluate.")
    rx = r"validate_skills|check_library|skillgrade|promptfoo|evalite|deepeval|ragas|inspect[_-]ai|langsmith|braintrust|skill-?lint|agentskills|\bevals?\b"
    if f.ci_files and re.search(rx, f.ci_text):
        return res(1.0, "Validation or evals run in the pipeline.", ls(f.ci_files, 3))
    local = r.match(r"(^|/)(validate_skills|check_library)\.py$|(^|/)promptfooconfig\.[^/]+$|(^|/)evalite\.config")
    local += [f"package.json script '{k}'" for k in f.scripts if "eval" in k.lower()]
    if local:
        return res(0.5, "A validator or eval runner exists, but the pipeline doesn't run it.", ls(local, 4))
    return res(0, "Nothing validates or evaluates the AI parts automatically.")


# 5 · DEPLOY ────────────────────────────────────────────────────────────────────────────

@check("G1", "deploy", "foundation", 3, "Gates run as code in the pipeline",
       "Agents review against rules that run as code; people keep the judgment calls. Lint, build, test and a security scan are the minimum.",
       "Add the missing gate types to the PR pipeline: lint, build/type-check, test, security scan (CodeQL, Sonar, Trivy, Snyk).",
       "Foundation", "S8")
def c_gates(r, f):
    """Lint, build/type-check, test and security-scan steps in the pipeline (npm scripts it calls are followed)."""
    if not f.ci_files:
        return res(0, "No pipeline definition in the repo.")
    t = f.ci_text
    kinds = {
        "lint": r"\b(lint|eslint|tslint|ktlint|detekt|swiftlint|ruff|flake8|pylint|checkstyle|spotless|golangci|stylelint|rubocop|clippy|format:check|prettier\s+--check)\b",
        "build": r"\b(build|tsc|typecheck|type-check|compile|assemble|xcodebuild|mypy|ng build)\b",
        "test": r"\b(test|tests|jest|vitest|karma|pytest|xctest|verify)\b",
        "security": r"\b(codeql|trivy|snyk|sonar\w*|dependency-check|gitleaks|trufflehog|semgrep|checkmarx|fortify|npm audit|yarn audit|veracode|black ?duck|xray|grype|osv-scanner|bandit|owasp|mend|whitesource|dependency-review)\b",
    }
    found = [k for k, rx in kinds.items() if re.search(rx, t)]
    miss = [k for k in kinds if k not in found]
    s = len(found) / 4
    msg = f"{len(found)} of 4 gate types: {', '.join(found) or 'none'}" + (f"; missing {', '.join(miss)}." if miss else ".")
    if f.ci_external and miss:
        msg += " The pipeline uses a shared template: missing gates may live there."
    return res(s, msg, ls(f.ci_files, 4), gates=found)


@check("G2", "deploy", "foundation", 2, "Every part of the code has an owner",
       "The gate needs a named approver. Ownership per path also tells an agent what it may touch (blast radius).",
       "Add CODEOWNERS with path-specific owners, so every agent PR gets the right reviewer automatically.",
       "T7.5", "S9")
def c_owners(r, f):
    """CODEOWNERS and how many rules are path-specific."""
    co = r.match(r"(^|/)(\.github/|docs/|\.gitlab/)?CODEOWNERS$", 0)
    if not co:
        return res(0, "No CODEOWNERS file.")
    rules = [l.split()[0] for l in r.read(co[0]).splitlines() if l.strip() and not l.strip().startswith("#") and len(l.split()) > 1]
    specific = [x for x in rules if x not in ("*", "/*", "**", "/**")]
    s = 0.6 + (0.4 if len(specific) >= 2 else 0.2 if specific else 0)
    return res(s, f"CODEOWNERS with {plural(len(rules), 'rule')}, {len(specific)} path-specific.", ls(co, 1))


@check("G3", "deploy", "agentic", 2, "The PR carries the evidence",
       "The draft PR is the gate. A template that asks for test output, AI use and eval results makes the approver's job a check, not a hunt.",
       "Add a PR template with: what changed and why (ticket), test evidence, AI/agent use, eval results for changed parts.",
       "T7.3", "S9")
def c_pr(r, f):
    """A PR template, and whether it asks for test evidence and for AI use / eval results."""
    pr = r.match(r"(^|/)pull_request_template\.md$|(^|/)\.github/pull_request_template/[^/]+\.md$|(^|/)\.gitlab/merge_request_templates/[^/]+\.md$", re.I)
    if not pr:
        return res(0, "No pull request template.")
    t = "\n".join(r.read(x) for x in pr)
    ev = bool(re.search(r"\btest(ed|s|ing)?\b|screenshot|verification|how (was|to) (this )?test|checklist", t, re.I))
    ai = bool(re.search(r"\b(ai|copilot|agent|claude|llm|generated|evals?)\b", t, re.I))
    s = 0.5 + 0.25 * ev + 0.25 * ai
    miss = [n for n, v in (("test evidence", ev), ("AI use / eval results", ai)) if not v]
    return res(s, "PR template present" + (f"; doesn't ask for {', '.join(miss)}." if miss else ", asking for test evidence and AI use."), ls(pr, 2))


@check("G4", "deploy", "agentic", 2, "Critical code is defined",
       "People keep the judgment on critical changes. That only works if 'critical' is written down where agents and reviewers read it.",
       "Write one rule per repo: these paths always get a human review (auth, payments, personal data, pricing), and link it from the context file.",
       "T7.4", "S8")
def c_critical(r, f):
    """A written rule, in the context file, policy, SECURITY.md or CODEOWNERS, that names where a human must always review."""
    scope = [c[0] for c in f.context] + r.match(r"(^|/)polic(y|ies)/[^/]+\.md$|(^|/)security\.md$|(^|/)CODEOWNERS$|(^|/)contributing\.md$|(^|/)docs?/[^/]*(review|security|critical)[^/]*\.md$")
    hits = r.grep(scope[:200], r"critical (code|paths?|areas?|modules?|files?|changes?)|always (needs?|requires?|gets?) (a )?human review|human review (is )?(required|mandatory)|must be reviewed by|never (let|allow) (ai|an agent|agents|copilot)|out of scope for ai|no ai[- ](changes|edits|generated)|requires? (a )?(senior|security|architect) review")
    if hits:
        return res(1.0, "A rule says where a human must always review.", [f"{h[0]}:{h[1]}  “{clip(h[2], 110)}”" for h in hits[:4]])
    co = r.match(r"(^|/)CODEOWNERS$")
    if co and len([l for l in r.read(co[0]).splitlines() if l.strip() and not l.startswith("#")]) > 2:
        return res(0.3, "Ownership exists, but no rule says where a human must always review.")
    return res(0, "Nothing defines critical code.")


@check("G5", "deploy", "agentic", 2, "Gates sit at the seams, and every run is logged",
       "Human on the loop needs a gate on a file and a count of what happens there. L2 to L3 is a falling intervention count, not a feeling.",
       "Describe one chain in CHAIN.md with its gate, and log every run in INTERVENTION_LOG.md: approved, edited, rejected or took over.",
       "T7.1 · T7.2", "S8")
def c_gate_log(r, f):
    """CHAIN.md files with gates >= 1 and INTERVENTION_LOG.md entries counted as approved, edited, rejected, took over."""
    gated = [c for c in f.chains if re.search(r"^gates:\s*[1-9]", r.read(c), re.M)]
    logs = r.match(r"(^|/)intervention[-_]?log[^/]*\.md$")
    counts = Counter()
    for lg in logs:
        for line in r.read(lg).splitlines():
            if not re.match(r"^\s*(\||[-*]\s)", line) or re.match(r"^\s*\|?\s*-{3,}", line):
                continue
            for w in ("approved", "edited", "rejected", "took over"):
                if re.search(rf"\b{w}\b", line, re.I) and not re.search(r"approved\s*·\s*edited|approved.*edited.*rejected", line, re.I):
                    counts[w] += 1
                    break
    runs = sum(counts.values())
    s = 0.4 * bool(gated) + 0.3 * bool(logs) + 0.3 * (runs >= 3)
    ev = ls(gated, 3) + ls(logs, 3)
    if runs:
        ev.append("logged: " + " · ".join(f"{w} {counts[w]}" for w in ("approved", "edited", "rejected", "took over")))
    msg = f"{plural(len(gated), 'chain')} with a gate, {plural(len(logs), 'intervention log')}, {plural(runs, 'logged run')}."
    return res(s, msg, ev, interventions=dict(counts))


# 6 · MAINTAIN ──────────────────────────────────────────────────────────────────────────

@check("M1", "maintain", "foundation", 2, "The code emits production signals",
       "An agent can only investigate an incident if the code emits traces and structured logs it can read (Dynatrace, OpenTelemetry).",
       "Instrument with OpenTelemetry or the Dynatrace SDK and log in a structured format. If OneAgent is injected by the platform, note that in the context file.",
       "T9.1", "S9")
def c_telemetry(r, f):
    """OpenTelemetry, Dynatrace, App Insights, Sentry, Prometheus… in manifests, deploy files or the context file; structured logging libraries."""
    infra = r.match(r"(^|/)(k8s|helm|charts|kubernetes|manifests|deploy|deployment|infra)/.+\.ya?ml$|(^|/)dockerfile[^/]*$")[:300]
    t = f.manifest_text() + "\n" + "\n".join(r.read(x) for x in infra).lower() + "\n" + "\n".join(r.read(c[0]) for c in f.context).lower()
    apm = sorted(set(re.findall(r"opentelemetry|dynatrace|oneagent|applicationinsights|application-insights|@sentry|sentry[-_]sdk|"
                                r"datadog|dd-trace|newrelic|elastic-apm|honeycomb|crashlytics|micrometer|prometheus|@grafana/faro", t)))
    logs = sorted(set(re.findall(r"\b(pino|winston|bunyan|logback|log4j2?|slf4j|structlog|loguru|serilog|nlog|timber|cocoalumberjack|swift-log|zerolog|logrus|ngx-logger)\b", t)))
    if apm:
        return res(1.0, f"Telemetry: {', '.join(apm[:5])}" + (f"; logging: {', '.join(logs[:3])}." if logs else "."))
    if logs:
        return res(0.5, f"Logging library ({', '.join(logs[:3])}), no tracing or APM found. Dynatrace OneAgent may be injected by the platform: check.")
    return res(0, "No telemetry or structured logging found. If Dynatrace is injected by the platform, write that in the context file.")


@check("M2", "maintain", "foundation", 1, "Signals open pull requests automatically",
       "Dependency and CVE updates are the simplest loop of signal to change. If a bot opens the PR, people only approve.",
       "Turn on Dependabot or Renovate for this repo.",
       "T9", "S9")
def c_bots(r, f):
    """Dependabot or Renovate configuration."""
    bots = r.match(r"(^|/)\.github/dependabot\.ya?ml$|(^|/)\.?renovate(rc)?(\.json5?)?$|(^|/)\.github/renovate\.json5?$|(^|/)\.renovaterc")
    if "renovate" in f.root_pkg:
        bots.append("package.json (renovate)")
    return res(1.0 if bots else 0, ("Dependency bot configured." if bots else "No Dependabot or Renovate config."), ls(bots, 2))


@check("M3", "maintain", "foundation", 1, "Operations knowledge is written down",
       "Runbooks and SLOs are what an agent needs to triage an incident the way your on-call engineer would.",
       "Write a runbook for the top three alerts: symptom, where to look, what to do, who to call.",
       "T9", "S2")
def c_runbooks(r, f):
    """Runbook, playbook, on-call, troubleshooting or SLO files."""
    rb = r.match(r"(^|/)[^/]*(runbook|playbook|on-?call|troubleshoot|incident[-_]response|slo)[^/]*\.(md|adoc|ya?ml)$|(^|/)runbooks?/")
    rb = [x for x in rb if "/workflows/" not in x]
    return res(1.0 if rb else 0, (f"{plural(len(rb), 'runbook or SLO file')}." if rb else "No runbooks or SLO definitions."), ls(rb, 3))


@check("M4", "maintain", "agentic", 2, "Production signals turn into intent",
       "This closes the loop: a production signal writes the next intent, and a failure becomes a library record and an eval case.",
       "Feed INCIDENTS.md for one team, run the incident chain (S9), and turn each failure into a record and an eval case.",
       "T9.1 to T9.3", "S9 · S7")
def c_loop(r, f):
    """INCIDENTS.md, CODE-ANALYSIS.md, incident chains, failure records or postmortems."""
    inc = r.match(r"(^|/)incidents?\.md$|(^|/)code-analysis\.md$|(^|/)[^/]*incident[^/]*/(chain|block)\.md$")
    inc += [c for c in f.chains if "incident" in r.read(c).lower()]
    fail = r.match(r"(^|/)failures?/|(^|/)failure[-_][^/]*\.md$|(^|/)postmortems?/|(^|/)post-?mortem[^/]*\.md$")
    s = 0.5 * bool(inc) + 0.5 * bool(fail)
    msg = {(True, True): "Incident artefacts and failure records present.", (True, False): "Incident artefacts present, no failure records.",
           (False, True): "Failure records present, no incident feed.", (False, False): "No incident feed, no failure records."}[(bool(inc), bool(fail))]
    return res(s, msg, ls(sorted(set(inc)), 3) + ls(fail, 3))


# ── deep dive checks (adlc_deep.py) ───────────────────────────────────────────────────

def _quick():
    return res(None, "Skipped (--quick).")


@check("P3", "plan", "agentic", 2, "Business capabilities live in the code as behaviour",
       "Gherkin features are business knowledge an agent can read and run: what the product does, per bounded context, in the business's own words.",
       "Write one .feature per business capability (Feature, then a line on why), tag it with its bounded context (@domain-<name>) and link the capability map from SECOND-BRAIN.md.",
       "T4.6 · T5.2", "S2 · S9")
def c_capabilities(r, f):
    """Gherkin features per bounded context, features that say why (a description or As a / So that), and the capability map the scan builds from them."""
    if QUICK:
        return _quick()
    b = f.deep["bdd"]
    if not b.get("features"):
        return res(0, "No Gherkin features: the business capabilities live in heads, tickets and code.")
    total, cov = b["contexts_total"], len(b["contexts_covered"])
    if total:
        part = cov / total
        ctx = f"{cov} of {plural(total, 'bounded context')} have behaviour specs" + (f" (missing: {', '.join(b['contexts_missing'][:5])})" if b["contexts_missing"] else "")
    else:
        part = 0.5
        ctx = "no bounded contexts found, so coverage per context can't be measured"
    s = 0.65 * part + 0.35 * b["desc_pct"] / 100
    ev = [f"{c['context'] or '(no context)'} · {c['capability']} ({plural(c['scenarios'], 'scenario')})" for c in b["capabilities"][:6]]
    return res(s, f"{plural(b['features'], 'feature')}, {plural(b['scenarios'], 'scenario')}; {ctx}; {b['desc_pct']}% of features say why.", ev)


@check("D6", "design", "foundation", 2, "Bounded contexts are explicit",
       "An agent needs to know which business area a file belongs to and what it may touch. Contexts and layers in the structure tell it, without a wiki.",
       "Give every library a bounded context and a layer (Nx tags domain:<name> and type:<layer>, or <context>/<layer> folders), one context per UBC.",
       "T4", "S9")
def c_contexts(r, f):
    """Bounded contexts and layers from Nx tags (domain:, scope:, type:), <context>/<layer> folders or packages (domain, application, infrastructure, ui, feature, data-access, util); share of source files that sit in a layer."""
    if QUICK:
        return _quick()
    if not f.sources:
        return res(None, "No source files found.")
    d = f.deep["ddd"]
    lp = (d["layered_pct"] or 0) / 100
    names = [c for c, _, _ in d["contexts"]]
    has_domain = any("domain" in layers for _, _, layers in d["contexts"])
    s = 0.5 * lp + 0.3 * (1 if names and has_domain else 0.5 if names else 0) + 0.2 * (1 if d["enforced"] else 0.5 if d["tag_contexts"] else 0)
    if not names and not lp:
        return res(0, "No layers or bounded contexts recognisable in the folder structure or project tags.")
    msg = (f"{plural(len(names), 'bounded context')} ({', '.join(names[:6])})" if names else "No bounded contexts") + \
          f"; {d['layered_pct']}% of source files sit in a layer" + ("; boundaries enforced through tags." if d["enforced"] else
                                                                   "; tags present but not enforced." if d["tag_contexts"] else "; not enforced by a tool.")
    ev = [f"{c}: {n} files · layers {', '.join(l) or 'none'}" for c, n, l in d["contexts"][:8]]
    return res(s, msg, ev)


@check("D7", "design", "foundation", 2, "Layers point inward and the domain stays pure",
       "When the domain imports Angular, GraphQL or another UBC's internals, an agent copies that coupling into every change it makes.",
       "Move framework code out of the domain layer, import another context only through its public API (index.ts), and turn the layer table into a lint rule.",
       "T4 · T5.4", "S9")
def c_layers(r, f):
    """Imports that break the layer table (domain → only domain; application → domain; infrastructure → application, domain; ui → application, domain; feature → ui, data-access, domain), framework imports inside the domain layer, and deep imports into another bounded context."""
    if QUICK:
        return _quick()
    d = f.deep["ddd"]
    if not d["consistent"] or (not d["edges_checked"] and not d["domain_files"]):
        return res(None, "No consistent layering found, so there is no direction to check.")
    v, imp, deep = d["violations_count"], d["impure_count"], d["deep_count"]
    rate = v / max(1, d["edges_checked"])
    s_layer = 1.0 if v == 0 else 0.8 if rate < 0.01 else 0.5 if rate < 0.05 else 0.2
    s_pure = 1.0 if not d["domain_files"] else 1 - min(1, imp / d["domain_files"] * 3)
    s_deep = 1.0 if deep == 0 else 0.6 if deep < 10 else 0.3
    ev = [f"{a} → {b}  ({la} → {lb})" for a, b, la, lb in d["violations"][:4]]
    ev += [f"{x} imports {', '.join(bad)}" for x, bad in d["impure"][:3]]
    ev += [f"deep import {a} → {b}" for a, b in d["deep"][:3]]
    return res(0.45 * s_layer + 0.35 * s_pure + 0.2 * s_deep,
               f"{plural(v, 'layer violation')} in {d['edges_checked']:,} checked imports; {imp} of {plural(d['domain_files'], 'domain file')} import a framework; "
               f"{plural(deep, 'deep import')} into another context.", ev)


@check("D8", "design", "agentic", 1, "The business language is the code's language",
       "When the glossary says 'ancillary' and the code says 'extra', an agent has to guess the mapping, and it guesses wrong.",
       "Name domain classes and fields after the glossary terms. Add missing terms to the glossary, or rename the code, one context at a time.",
       "T5.2", "S3")
def c_language(r, f):
    """Terms from glossary files and the most frequent business words in Gherkin, looked up in the code's identifiers (camelCase and snake_case split)."""
    if QUICK:
        return _quick()
    lg = f.deep["language"]
    if not lg.get("terms"):
        return res(None, "No glossary and no Gherkin to take business terms from.")
    src = (f"{lg['from_glossary']} from a glossary" if lg["from_glossary"] else "") + (", " if lg["from_glossary"] and lg["from_gherkin"] else "") + \
          (f"{lg['from_gherkin']} from Gherkin" if lg["from_gherkin"] else "")
    return res(min(1.0, lg["pct"] / 80), f"{lg['found']} of {lg['terms']} business terms ({src}) appear in the code ({lg['pct']}%).",
               ["not in code: " + ", ".join(lg["missing"][:10])] if lg["missing"] else [])


@check("B9", "build", "foundation", 2, "No dead code to mislead the agent",
       "Agents read dead code as live context: they copy its patterns, revive it, and spend tokens on it.",
       "Check and delete the unreachable files and unused exports, remove commented-out code (git keeps the history), and run knip (TS) or vulture (Python) in CI.",
       "T5.6", "S3")
def c_dead(r, f):
    """Files no entry point reaches in the TS/JS and Python import graphs, exports nothing imports, commented-out code blocks (3+ lines), npm dependencies nothing imports, and whether a dead-code tool is configured."""
    if QUICK:
        return _quick()
    if not f.sources:
        return res(None, "No source files found.")
    d = f.deep["dead"]
    parts, msg, ev = [], [], []
    if d["analysed"]:
        ratio = d["dead_count"] / max(1, d["checked_files"])
        parts += [(0.45, 1 - min(1, ratio * 5)), (0.15, 1 - min(1, d["unused_exports_count"] / max(1, d["exports_checked"]) * 4))]
        msg.append(f"{d['dead_count']} of {d['checked_files']:,} files unreachable from {plural(d['entry_points'], 'entry point')} ({d['dead_lines']:,} lines)")
        msg.append(plural(d["unused_exports_count"], "unused export"))
        ev += [f"unreachable: {x} ({n:,} lines)" for x, n in d["dead_files"][:4]]
        ev += [f"unused export: {x} · {n}" for x, n in d["unused_exports"][:3]]
    elif d.get("reason"):
        msg.append(d["reason"].rstrip("."))
    density = d["commented_lines"] / max(1, d["source_lines"])
    parts += [(0.25, 1 - min(1, density * 25)), (0.15, 1.0 if d["tools"] else 0.5 if d["weak_tools"] else 0)]
    msg.append(f"{plural(d['commented_blocks_count'], 'commented-out code block')} ({d['commented_lines']:,} lines)")
    if d.get("unused_deps"):
        msg.append(plural(len(d["unused_deps"]), "unused dependency", "unused dependencies"))
        ev.append("unused dependencies: " + ", ".join(d["unused_deps"][:6]))
    ev += [f"commented-out: {x}:{st} ({n} lines)" for x, st, n in d["commented_blocks"][:2]]
    msg.append("tool: " + (", ".join(d["tools"] + d["weak_tools"]) or "none"))
    s = sum(w * v for w, v in parts) / sum(w for w, _ in parts)
    return res(s, "; ".join(msg) + ".", ev)


@check("T7", "test", "foundation", 2, "Tests sit where the change happens",
       "An agent changes the files that change most. If those have no test, nobody notices when it breaks them.",
       "Add tests to the untested hotspots first (the files changed most in the last six months), and never park a test with .skip or xit.",
       "Foundation", "S7")
def c_pairing(r, f):
    """Share of source files with logic that have a matching test file (x.ts ↔ x.spec.ts, Foo ↔ FooTest, foo ↔ test_foo); untested hotspots (changed 2+ times in 180 days without a test or below 50% coverage); skipped tests (xit, .skip, @Disabled)."""
    if QUICK:
        return _quick()
    t = f.deep["tests"]
    if not t["need"]:
        return res(None, "No source files with logic found.")
    s = min(1.0, t["pair_pct"] / 80) - min(0.3, t["hotspot_count"] * 0.03) - min(0.15, t["skipped"] * 0.01)
    ev = [f"hotspot: {x} (changed {c}× in 180 days, {'no test' if p is None else str(p) + '% covered'})" for x, c, p in t["hotspots"][:5]]
    ev += [f"skipped: {x} ({n}×)" for x, n in t["skipped_files"][:3]]
    return res(s, f"{t['pair_pct']}% of {t['need']:,} files with logic have a matching test; {plural(t['hotspot_count'], 'untested hotspot')}; "
                  f"{plural(t['skipped'], 'skipped test')}.", ev)


@check("T8", "test", "foundation", 2, "Measured coverage is high enough to trust a change",
       "Line coverage from a real run is the only number that says how much of an agent's change gets checked. 80% is a common floor.",
       "Generate the report in CI (jest --coverage, JaCoCo, Kover, pytest-cov), keep it as a pipeline artefact, and raise the floor module by module.",
       "Foundation", "S7")
def c_measured(r, f):
    """Coverage reports already on disk (lcov.info, coverage-summary.json, coverage-final.json, Cobertura, JaCoCo, Kover, Clover), also inside coverage/, build/ and target/, or given with --coverage. Not scored when there is no report."""
    if QUICK:
        return _quick()
    c = f.deep["coverage"]
    if c["line_pct"] is None:
        return res(None, "No coverage report on disk. Run the tests with coverage and re-scan, or pass --coverage <report or folder>.")
    age = c.get("report_age_days")
    s = min(1.0, c["line_pct"] / 80) * (0.85 if age and age > 30 else 1)
    msg = f"{c['line_pct']}% line coverage" + (f", {c['branch_pct']}% branch" if c["branch_pct"] is not None else "") + \
          f", from {plural(len(c['reports']), 'report')}" + (f"; the newest report is {age} days older than the latest commit" if age and age > 14 else "") + "."
    return res(s, msg, [f"{p} ({k})" for p, k in c["reports"][:4]])


@check("T9", "test", "agentic", 1, "Scenarios speak business, not clicks",
       "A declarative scenario survives a UI redesign and tells an agent the business rule. 'When I click the blue button' tells it neither.",
       "Rewrite UI steps as business steps (When the customer adds a bag), keep one When per scenario, and fix or delete parked (@wip, @ignore) scenarios.",
       "T4.6", "S2")
def c_gherkin(r, f):
    """Share of steps in UI language (click, button, field, page…), scenarios with more than one When or without a Then, scenarios over 10 steps, parked scenarios (@wip, @ignore, @skip…) and step definitions that no step uses."""
    if QUICK:
        return _quick()
    b = f.deep["bdd"]
    if not b.get("features"):
        return res(None, "No Gherkin features.")
    sc = max(1, b["scenarios"])
    business = 1 - min(1, b["ui_pct"] / 40)
    structure = 1 - min(1, (b["multi_when"] + b["no_then"] + b["long"]) / sc * 2)
    rot = 1 - min(1, b["rot"] / sc * 5)
    unused = 1 - min(1, b["unused_defs_count"] / max(1, b["stepdefs"]) * 2) if b["stepdefs"] else 1.0
    ev = [f"UI step: “{clip(t, 90)}”" for t in b["ui_examples"][:3]] + [f"unused step definition: {x}:{n} “{clip(p, 60)}”" for x, n, p in b["unused_defs"][:3]]
    return res(0.4 * business + 0.25 * structure + 0.2 * rot + 0.15 * unused,
               f"{100 - b['ui_pct']}% of steps in business language; {b['multi_when']} scenarios with several Whens, {b['no_then']} without a Then, "
               f"{b['long']} over 10 steps; {plural(b['rot'], 'parked scenario')}; {plural(b['unused_defs_count'], 'unused step definition')}.", ev)


# ── governed access: flags, not scores ────────────────────────────────────────────────

SECRET_RX = [
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY-----")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}\b|\bgithub_pat_[A-Za-z0-9_]{60,}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b")),
    ("Azure storage key", re.compile(r"AccountKey=[A-Za-z0-9+/]{60,}={0,2}")),
    ("LLM API key", re.compile(r"\bsk-(?:proj-|ant-(?:api03-)?)?[A-Za-z0-9_-]{32,}\b")),
]
SECRET_HINT = re.compile(r"PRIVATE KEY|AKIA|gh[pousr]_|github_pat_|xox[baprs]-|AIza|AccountKey=|\bsk-")
ASSIGN_RX = re.compile(r"(?i)\b(password|passwd|client_?secret|api_?key|secret_?key|access_?token)\b\s*[:=]\s*[\"']([^\"'\s${}<>]{10,})[\"']")
FAKE_RX = re.compile(r"(?i)example|synthetic|fake|dummy|sample|placeholder|redacted|your[_-]?|x{4,}|0{6,}|1234567|abcdefgh|\.\.\.")
PLACEHOLDER_RX = re.compile(r"(?i)xxx|changeme|example|dummy|fake|test|sample|placeholder|your[_-]|\*\*\*|redacted|secret$|password$")


def access_flags(r: Repo, f: Facts):
    flags = []
    # 1. secrets
    envs = [x for x in r.match(r"(^|/)\.env(\.[\w-]+)?$") if not re.search(r"\.(example|sample|template|dist|defaults|tpl)$", x, re.I)]
    hits = []
    soft_path = re.compile(r"(^|/)(docs?|examples?|samples?|fixtures?|testdata|test-data|mocks?|__mocks__|evals?)/|\.(md|mdx|rst|adoc|txt)$", re.I)
    for x in r.files:
        e = ext_of(x)
        if e in BINARY_EXT or base(x).lower() in LOCKFILES or x.endswith((".map", ".min.js", ".svg")):
            continue
        t = r.read(x, 400_000, cache=False)
        if not t:
            continue
        if SECRET_HINT.search(t):
            soft = is_test(x) or bool(soft_path.search(x))
            cfg_test = t.find("#[cfg(test)]") if x.endswith(".rs") else -1
            test_from = t.count("\n", 0, cfg_test) + 1 if cfg_test >= 0 else None
            for i, line in enumerate(t.splitlines(), 1):
                for kind, rx in SECRET_RX:
                    m = rx.search(line)
                    if m:
                        if FAKE_RX.search(m.group(0) if kind != "private key" else "\n".join(t.splitlines()[i:i + 2])):
                            break
                        in_test = soft or (test_from is not None and i > test_from)
                        hits.append((x, i, kind + (" (in tests or docs)" if in_test else ""), "possible" if in_test else "high"))
                        break
        low = t.lower()
        if not is_test(x) and e != ".md" and any(k in low for k in ("password", "secret", "api_key", "apikey", "access_token")):
            for i, line in enumerate(t.splitlines(), 1):
                m = ASSIGN_RX.search(line)
                if m and not PLACEHOLDER_RX.search(m.group(2)):
                    hits.append((x, i, f"hard-coded {m.group(1).lower()}", "possible"))
        if len(hits) > 200:
            break
    high = [h for h in hits if h[3] == "high"]
    possible = [h for h in hits if h[3] == "possible"]
    soft_env = [x for x in envs if soft_path.search(x) or is_test(x)]
    envs = [x for x in envs if x not in soft_env]
    if envs or high:
        ev = [f"{x}  (.env file committed)" for x in envs[:5]] + [f"{h[0]}:{h[1]}  {h[2]}" for h in high[:8]]
        flags.append(dict(id="A1", severity="high", task="T2", title="Secrets in the repository",
                          finding=f"{plural(len(envs), '.env file')} and {plural(len(high), 'likely secret')}. An agent that reads this repo reads the secrets too, and may paste them into a prompt.",
                          fix="Rotate them, remove them from the repo and its history, and load secrets from the vault at runtime.",
                          evidence=ev))
    if possible or soft_env:
        flags.append(dict(id="A1b", severity="medium", task="T2", title="Secret-like values to check",
                          finding=f"{plural(len(possible) + len(soft_env), 'value')} that look like a credential, in tests, fixtures, docs or config. "
                                  "Probably test data, but an agent can't tell the difference. Values are not shown.",
                          fix="Check each line; make test values obviously fake (EXAMPLE, FAKE) and move real credentials to the vault.",
                          evidence=[f"{x}  (.env file in tests or fixtures)" for x in soft_env[:3]] + [f"{h[0]}:{h[1]}  {h[2]}" for h in possible[:8]]))
    # 2. MCP servers
    servers, inline = [], []
    for x in r.match(r"(^|/)\.vscode/mcp\.json$|(^|/)\.?mcp\.json$|(^|/)\.cursor/mcp\.json$|(^|/)\.github/copilot/mcp\.json$"):
        j = load_json(r.read(x)) or {}
        block = j.get("servers") or j.get("mcpServers") or {}
        if not isinstance(block, dict):
            continue
        for name, cfg in block.items():
            cfg = cfg if isinstance(cfg, dict) else {}
            where = cfg.get("url") or " ".join([str(cfg.get("command", ""))] + [str(a) for a in (cfg.get("args") or [])][:3])
            servers.append(f"{name}: {clip(where, 70)}  ({x})")
            for k, v in list((cfg.get("env") or {}).items()) + list((cfg.get("headers") or {}).items()):
                if isinstance(v, str) and re.search(r"token|key|secret|password|auth", k, re.I) and v and not v.startswith(("${", "$")) and not PLACEHOLDER_RX.search(v):
                    inline.append(f"{x}: server '{name}' has a literal value for {k}")
    if servers:
        flags.append(dict(id="A2", severity="high" if inline else "info", task="T2.5", title="MCP servers declared in the repo",
                          finding=f"{plural(len(servers), 'server')} declared." + (f" {len(inline)} with a credential written inline." if inline else " Check them against the approved server list."),
                          fix="Keep only approved servers; pass credentials through inputs or environment variables, never inline.",
                          evidence=inline[:4] + servers[:8]))
    # 3. permissions
    perm = []
    for x in r.match(r"(^|/)\.claude/settings(\.local)?\.json$"):
        t = r.read(x)
        if "bypassPermissions" in t:
            perm.append(f"{x}: defaultMode bypassPermissions")
        if re.search(r'"Bash(\(\*\))?"', t):
            perm.append(f"{x}: allows every shell command")
    for x in r.match(r"(^|/)\.vscode/settings\.json$"):
        if re.search(r'"chat\.tools\.(global\.)?autoApprove"\s*:\s*true', r.read(x)):
            perm.append(f"{x}: chat.tools.autoApprove is on (every tool call runs without approval)")
    loose = [a for a in f.agents if any("tools line" in i for i in agent_review(r, a)[1])]
    if perm or loose:
        flags.append(dict(id="A3", severity="high" if perm else "medium", task="T5.5", title="Agent permissions are wide open",
                          finding=(f"{plural(len(perm), 'workspace setting')} {'skips' if len(perm) == 1 else 'skip'} approval. " if perm else "")
                                  + (f"{plural(len(loose), 'agent')} without an explicit tools line." if loose else ""),
                          fix="Remove auto-approve settings from the repo; give every agent the smallest tools list that does the job.",
                          evidence=perm[:4] + ls(loose, 4)))
    return flags


# ── scoring ───────────────────────────────────────────────────────────────────────────

LEVELS = [
    ("L1", "In the loop", "You drive, AI assists. You review every step.",
     [("B2", 0.4, "The agent can run the tests"), ("T1", 0.3, "There are automated tests to run")]),
    ("L2", "On the loop", "The agent works; a human approves at the seam (the draft PR).",
     [("B1", 0.6, "A context file the agent reads first"), ("T2", 0.8, "Tests run on every change"),
      ("G1", 0.5, "At least two gate types run as code"), ("G2|G3", 0.5, "A named approver or a PR template at the gate"),
      ("!A1", None, "No secrets in the repo")]),
    ("L3", "Out of the loop (candidate)", "No human starts it, for one class of task, earned by a falling intervention count.",
     [("T5", 0.6, "Evals for the AI parts"), ("G5", 0.6, "Gates and an intervention log with runs in it"),
      ("G4", 1.0, "Critical code defined"), ("M1", 0.5, "The code emits production signals")]),
]
VERDICT = {
    "L0": "Fix the foundation first: an agent here can't check its own work.",
    "L1": "Agents can assist. Close the L2 blockers to let them work on the loop, behind a draft-PR gate.",
    "L2": "Ready for agents on the loop: run one chain behind a draft-PR gate and log every intervention.",
    "L3": "The prerequisites for L3 are in place. Move a class of task out of the loop only when its intervention count falls.",
}


def assess(path: Path, repo: "Repo | None" = None, facts: "Facts | None" = None):
    """Score one codebase. `repo` and `facts` let a caller pass a scoped view (lab/lab_core.py
    scores one part of a monorepo this way); by default the whole folder is scanned."""
    t0 = time.time()
    r = repo or Repo(path)
    f = facts or Facts(r)
    results = {}
    for c in CHECKS:
        try:
            out = c["fn"](r, f)
        except Exception as e:  # a broken check must not break the scan
            out = res(None, f"Check failed: {type(e).__name__}: {e}")
        status = ("n/a" if out["score"] is None else "ready" if out["score"] >= 0.75
                  else "partial" if out["score"] >= 0.35 else "gap")
        results[c["id"]] = {**{k: v for k, v in c.items() if k != "fn"}, **out, "status": status}
    flags = access_flags(r, f)
    flag_ids = {x["id"] for x in flags if x["severity"] == "high"}

    def wavg(items):
        items = [i for i in items if i["score"] is not None]
        w = sum(i["weight"] for i in items)
        return None if not w else round(100 * sum(i["score"] * i["weight"] for i in items) / w)

    stages = []
    for sid, num, name, sessions in STAGES:
        cs = [results[c["id"]] for c in CHECKS if c["stage"] == sid]
        stages.append(dict(id=sid, number=num, name=name, sessions=sessions, score=wavg(cs),
                           foundation=wavg([x for x in cs if x["lens"] == "foundation"]),
                           agentic=wavg([x for x in cs if x["lens"] == "agentic"]),
                           checks=[c["id"] for c in cs]))
    allc = list(results.values())
    scores = dict(overall=wavg(allc), foundation=wavg([x for x in allc if x["lens"] == "foundation"]),
                  agentic=wavg([x for x in allc if x["lens"] == "agentic"]))

    def met(req):
        key, thr, _ = req
        if key.startswith("!"):
            return key[1:] not in flag_ids
        return any((results[k]["score"] or 0) >= thr for k in key.split("|"))

    reached, blockers, nxt = "L0", [], None
    for lid, label, desc, reqs in LEVELS:
        miss = [q for q in reqs if not met(q)]
        if miss:
            nxt = (lid, label, desc)
            for key, thr, need in miss:
                k = key.lstrip("!").split("|")[0]
                if key.startswith("!"):
                    fx = next(x for x in flags if x["id"] == k)
                    blockers.append(dict(check=k, title=fx["title"], need=need, fix=fx["fix"], task=fx["task"]))
                else:
                    c = results[k]
                    blockers.append(dict(check=k, title=c["title"], need=need, fix=c["fix"], task=c["task"],
                                         score=c["score"], finding=c["finding"]))
            break
        reached = lid
    label = {"L0": "Not ready"}.get(reached) or next(l[1] for l in LEVELS if l[0] == reached)
    verdict = VERDICT[reached]
    if not f.sources or (len(f.sources) < 10 and f.has_parts):
        verdict = "Little or no source code: this looks like a docs or AI-parts library, and the level only applies to a codebase. Read the agentic checks."
    level = dict(reached=reached, label=label, verdict=verdict,
                 next=nxt[0] if nxt else None, next_label=nxt[1] if nxt else None,
                 next_desc=nxt[2] if nxt else None, blockers=blockers)

    blocking = {b["check"] for b in blockers}
    cand = [c for c in allc if c["score"] is not None and c["score"] < 0.75]
    order = [s[0] for s in STAGES]
    cand.sort(key=lambda c: (-(c["weight"] * (1 - c["score"]) + (2 if c["id"] in blocking else 0)),
                             c["lens"] != "foundation", order.index(c["stage"]), c["id"]))
    moves = [dict(check=c["id"], title=c["title"], stage=c["stage"], finding=c["finding"], fix=c["fix"],
                  task=c["task"], session=c["session"], unblocks=next_level_if(c["id"], blocking, nxt)) for c in cand[:5]]

    meta = dict(name=r.name, path=str(r.root), files=len(r.files), truncated=r.truncated,
                source_files=len(f.sources), test_files=len(f.tests),
                languages=[[k, v] for k, v in f.langs.most_common(5)], stack=f.stack,
                ai_parts=dict(skills=len(f.skills), agents=len(f.agents), prompts=len(f.prompts),
                              blocks=len(f.blocks), chains=len(f.chains)),
                context_files=[c[0] for c in f.context][:20])
    if r.has_git:
        meta["commit"] = (r.git("rev-parse", "--short", "HEAD") or "").strip()
        meta["branch"] = (r.git("rev-parse", "--abbrev-ref", "HEAD") or "").strip()
        meta["last_commit"] = (r.git("log", "-1", "--format=%cs") or "").strip()
        remote = (r.git("config", "--get", "remote.origin.url") or "").strip()
        meta["remote"] = re.sub(r"//[^/@]+@", "//", remote)  # never keep credentials from the URL
    deep = f.deep if not QUICK else {}
    return dict(tool="adlc-readiness", rubric_version=RUBRIC_VERSION, deep=deep,
                scanned_at=dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                seconds=round(time.time() - t0, 1), repo=meta, level=level, scores=scores,
                stages=stages, checks=results, flags=flags, top_moves=moves,
                not_visible=[dict(area=a, task=t, question=q) for a, t, q in NOT_VISIBLE])


def next_level_if(cid, blocking, nxt):
    return nxt[0] if nxt and cid in blocking else None


# ── rendering ─────────────────────────────────────────────────────────────────────────

def esc(x) -> str:
    return html.escape("" if x is None else str(x), quote=True)


STATUS_ICON = {"ready": "✓", "partial": "◐", "gap": "✕", "n/a": "–"}
STATUS_LABEL = {"ready": "Ready", "partial": "Partial", "gap": "Gap", "n/a": "N/A"}
SEV_STATUS = {"high": "gap", "medium": "partial", "info": "n/a"}
LEVEL_ORDER = ["L0", "L1", "L2", "L3"]
LEVEL_NAMES = {"L0": "Not ready", "L1": "In the loop", "L2": "On the loop", "L3": "Out of the loop"}

CSS = """
.viz-root{color-scheme:light;--surface:#ffffff;--page:#f9f9f9;--ink:#191919;--ink2:#666666;--grid:#e7e7e7;
--axis:#c2c2c2;--border:rgba(11,11,11,.10);--s1:#257de0;--s2:#f47230;--good:#0aac23;--warn:#fbb315;--crit:#dc3c3d;
--goodtext:#006c10;--chip:#f1f1f1;
--h0:#cce3fd;--h1:#9dc8f7;--h2:#6aabf1;--h3:#338ced;--h4:#2370cd;--h5:#1757ac;--h6:#0e3d7e;
--t0:#191919;--t1:#191919;--t2:#191919;--t3:#191919;--t4:#fff;--t5:#fff;--t6:#fff}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme="light"])) .viz-root{color-scheme:dark;--surface:#191919;
--page:#0b0b0b;--ink:#efefef;--ink2:#9c9c9c;--grid:#303030;--axis:#474747;--border:rgba(255,255,255,.10);--s1:#338ced;
--s2:#e76624;--goodtext:#53c556;--chip:#262626;
--h0:#0e3d7e;--h1:#1757ac;--h2:#1b64be;--h3:#2370cd;--h4:#338ced;--h5:#6aabf1;--h6:#9dc8f7;
--t0:#fff;--t1:#fff;--t2:#fff;--t3:#fff;--t4:#191919;--t5:#191919;--t6:#191919}}
:root[data-theme="dark"] .viz-root{color-scheme:dark;--surface:#191919;--page:#0b0b0b;--ink:#efefef;--ink2:#9c9c9c;
--grid:#303030;--axis:#474747;--border:rgba(255,255,255,.10);--s1:#338ced;--s2:#e76624;--goodtext:#53c556;--chip:#262626;
--h0:#0e3d7e;--h1:#1757ac;--h2:#1b64be;--h3:#2370cd;--h4:#338ced;--h5:#6aabf1;--h6:#9dc8f7;
--t0:#fff;--t1:#fff;--t2:#fff;--t3:#fff;--t4:#191919;--t5:#191919;--t6:#191919}
*{box-sizing:border-box}html,body{margin:0}
.viz-root{background:var(--page);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;min-height:100vh}
main{max-width:1120px;margin:0 auto;padding:32px 24px 64px}
h1{font-size:28px;line-height:1.2;margin:4px 0 6px}h2{font-size:19px;margin:0 0 4px}h3{font-size:15px;margin:0}
.eyebrow{font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--ink2);margin:0}
.meta,.sub{color:var(--ink2);margin:0 0 12px;font-size:14px}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0 0}
.chip{background:var(--chip);border:1px solid var(--border);border-radius:999px;padding:1px 10px;font-size:12.5px;color:var(--ink);white-space:nowrap}
.card{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:20px 22px;margin:16px 0}
.hero{display:grid;grid-template-columns:1.35fr 1fr;gap:16px;margin-top:20px}
.hero .card{margin:0}
.level{display:flex;gap:20px;align-items:flex-start}
.lvl{font-size:56px;font-weight:700;line-height:1;letter-spacing:-.02em}
.lvl-label{font-size:20px;font-weight:600}
.ladder{display:flex;gap:4px;margin-top:14px;flex-wrap:wrap}
.rung{font-size:12.5px;padding:3px 10px;border-radius:6px;border:1px solid var(--border);color:var(--ink2)}
.rung.on{background:var(--s1);border-color:var(--s1);color:#fff;font-weight:600}
.rung.done{color:var(--ink)}
.tiles{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
.tile{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:16px}
.tile .v{font-size:34px;font-weight:700;line-height:1.1}.tile .v small{font-size:14px;color:var(--ink2);font-weight:400}
.tile .k{font-size:13px;color:var(--ink2)}.tile .d{font-size:12.5px;color:var(--ink2);margin-top:6px;line-height:1.4}
.tile .sw{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px;vertical-align:0}
.blockers{list-style:none;padding:0;margin:8px 0 0}
.blockers li{display:grid;grid-template-columns:28px 1fr;gap:8px;padding:10px 0;border-top:1px solid var(--grid)}
.box{width:18px;height:18px;border:2px solid var(--axis);border-radius:4px;margin-top:3px}
.legend{display:flex;gap:18px;font-size:13px;color:var(--ink2);margin:6px 0 12px;flex-wrap:wrap}
.legend span::before{content:"";display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:6px;vertical-align:-1px;background:var(--c)}
.chart{display:grid;grid-template-columns:240px 1fr;row-gap:14px;column-gap:16px;align-items:center}
.slabel .n{font-size:12px;color:var(--ink2)}.slabel .t{font-weight:600}.slabel .sc{float:right;font-weight:700;font-variant-numeric:tabular-nums}
.plot{padding:2px 44px 2px 0}.track{position:relative}
.grid{position:absolute;inset:-4px 0;pointer-events:none}
.grid i{position:absolute;top:0;bottom:0;width:1px;background:var(--grid)}.grid i:first-child{background:var(--axis)}
.barrow{position:relative;height:16px}
.bar{position:absolute;left:0;top:3px;height:10px;border-radius:0 4px 4px 0;background:var(--c)}
.bv{position:absolute;top:0;font-size:12px;line-height:16px;color:var(--ink2);font-variant-numeric:tabular-nums;white-space:nowrap}
.axis{grid-column:2;position:relative;height:16px;margin-right:44px;font-size:11px;color:var(--ink2);font-variant-numeric:tabular-nums}
.axis span{position:absolute;transform:translateX(-50%)}
.moves{list-style:none;counter-reset:m;padding:0;margin:8px 0 0}
.moves li{counter-increment:m;display:grid;grid-template-columns:34px 1fr;gap:10px;padding:12px 0;border-top:1px solid var(--grid)}
.moves li::before{content:counter(m);font-weight:700;font-size:20px;color:var(--ink2)}
.fix{margin:4px 0 0}.fix b{font-weight:600}
.tags{display:flex;gap:6px;flex-wrap:wrap;margin-top:6px}
.pill{display:inline-flex;align-items:center;gap:5px;border-radius:999px;padding:1px 9px 1px 7px;font-size:12.5px;font-weight:600;white-space:nowrap;
background:color-mix(in srgb,var(--c) 18%,transparent);border:1px solid color-mix(in srgb,var(--c) 55%,transparent);color:var(--ink)}
.pill i{font-style:normal;display:inline-grid;place-items:center;width:15px;height:15px;border-radius:50%;background:var(--c);color:#fff;font-size:10px}
.pill.partial i,.pill.medium i{color:#0b0b0b}
.ready,.info-good{--c:var(--good)}.partial,.medium{--c:var(--warn)}.gap,.high{--c:var(--crit)}.na,.info{--c:var(--axis)}
table{width:100%;border-collapse:collapse;font-size:14px}
th{text-align:left;font-size:12px;font-weight:600;color:var(--ink2);border-bottom:1px solid var(--axis);padding:6px 8px}
td{border-top:1px solid var(--grid);padding:10px 8px;vertical-align:top}
td.num{text-align:right;font-variant-numeric:tabular-nums;font-weight:600}
.why{color:var(--ink2);font-size:13px;margin-top:2px}
details{margin-top:4px}summary{cursor:pointer;color:var(--ink2);font-size:12.5px}
details ul{margin:4px 0 0;padding-left:18px;font-size:12.5px;color:var(--ink2);word-break:break-word}
.stagehead{display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap}
.flag{display:grid;grid-template-columns:auto 1fr;gap:12px;align-items:start;padding:12px 0;border-top:1px solid var(--grid)}
.q{padding:10px 0;border-top:1px solid var(--grid)}
footer{color:var(--ink2);font-size:13px;margin-top:28px}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.9em;background:var(--chip);padding:1px 5px;border-radius:4px}
.heat td.h{text-align:center;font-weight:600;font-variant-numeric:tabular-nums;border:2px solid var(--surface);min-width:68px}
.heat td.na{text-align:center;color:var(--ink2);border:2px solid var(--surface);background:var(--chip)}
.h0{background:var(--h0);color:var(--t0)}.h1{background:var(--h1);color:var(--t1)}.h2{background:var(--h2);color:var(--t2)}
.h3{background:var(--h3);color:var(--t3)}.h4{background:var(--h4);color:var(--t4)}.h5{background:var(--h5);color:var(--t5)}.h6{background:var(--h6);color:var(--t6)}
.ramp{display:flex;gap:2px;align-items:center;font-size:12px;color:var(--ink2);margin:8px 0 0}.ramp b{width:28px;height:12px;display:inline-block;border-radius:2px}
a{color:var(--s1)}
.tip{position:fixed;z-index:9;pointer-events:none;opacity:0;transition:opacity .08s;background:var(--ink);color:var(--surface);
font-size:12.5px;padding:6px 9px;border-radius:6px;max-width:320px;box-shadow:0 2px 10px rgba(0,0,0,.2)}
@media (max-width:820px){.hero{grid-template-columns:1fr}.chart{grid-template-columns:1fr}.axis{grid-column:1}.tiles{grid-template-columns:repeat(3,1fr)}}
@media print{.viz-root{background:#fff}.card{break-inside:avoid}details{display:block}details>*{display:block}}
"""
TIP_JS = """<script>(function(){var t=document.createElement('div');t.className='tip';document.querySelector('.viz-root').appendChild(t);
document.addEventListener('mouseover',function(e){var el=e.target.closest&&e.target.closest('[data-tip]');if(!el){t.style.opacity=0;return}t.textContent=el.getAttribute('data-tip');t.style.opacity=1});
document.addEventListener('mousemove',function(e){var w=t.offsetWidth,h=t.offsetHeight,x=e.clientX+14,y=e.clientY+14;
if(x+w>innerWidth-8)x=e.clientX-w-14;if(y+h>innerHeight-8)y=e.clientY-h-14;t.style.left=x+'px';t.style.top=y+'px'})})();</script>"""


def pill(status, label=None):
    cls = {"n/a": "na"}.get(status, status)
    return f'<span class="pill {cls}"><i aria-hidden="true">{STATUS_ICON.get(status, "!")}</i>{esc(label or STATUS_LABEL.get(status, status))}</span>'


def sev_pill(sev):
    return f'<span class="pill {sev}"><i aria-hidden="true">{ {"high": "!", "medium": "◐", "info": "i"}[sev] }</i>{ {"high": "High", "medium": "Check", "info": "Review"}[sev] }</span>'


def score_txt(x):
    return "n/a" if x is None else str(x)


def page(title, body):
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{esc(title)}</title><style>{CSS}{DEEP_CSS}</style></head><body><div class="viz-root"><main>{body}</main>{TIP_JS}</div></body></html>')


GRID = "".join(f'<i style="left:{x}%"></i>' for x in (0, 25, 50, 75)) + '<i style="left:calc(100% - 1px)"></i>'


def stage_chart(res):
    rows = []
    for s in res["stages"]:
        n = len(s["checks"])
        bars = ""
        for key, var, lab in (("foundation", "--s1", "Foundation"), ("agentic", "--s2", "Agentic")):
            v = s[key]
            tip = f'{s["number"]} {s["name"]} · {lab}: {score_txt(v)}'
            if v is None:
                bars += f'<div class="barrow" data-tip="{esc(tip + " (no checks apply)")}"><span class="bv" style="left:6px">{lab}: n/a</span></div>'
            else:
                bars += (f'<div class="barrow" data-tip="{esc(tip)}"><div class="bar" style="--c:var({var});width:{v}%"></div>'
                         f'<span class="bv" style="left:calc({v}% + 6px)">{v}</span></div>')
        rows.append(f'<div class="slabel"><span class="sc">{score_txt(s["score"])}</span><div class="n">{esc(s["number"])} · sessions {esc(s["sessions"])}</div>'
                    f'<div class="t">{esc(s["name"])}</div></div>'
                    f'<div class="plot" role="img" aria-label="{esc(s["name"])}: foundation {score_txt(s["foundation"])}, agentic {score_txt(s["agentic"])}">'
                    f'<div class="track"><div class="grid">{GRID}</div>{bars}</div></div>')
    axis = '<div class="axis">' + "".join(f'<span style="left:{x}%">{x}</span>' for x in (0, 25, 50, 75, 100)) + '</div>'
    return ('<div class="legend"><span style="--c:var(--s1)">Foundation: engineering basics agents rely on</span>'
            '<span style="--c:var(--s2)">Agentic: the ADLC artefacts</span></div>'
            f'<div class="chart">{"".join(rows)}<div></div>{axis}</div>')


def render_html(res, portfolio=None, capfile=None):
    rp, lv, sc = res["repo"], res["level"], res["scores"]
    meta = [rp.get("remote") or rp["path"]]
    if rp.get("branch"):
        meta.append(f'{rp["branch"]} @ {rp.get("commit", "")}')
    meta.append(f'scanned {res["scanned_at"][:16].replace("T", " ")}')
    meta.append(f'{rp["files"]:,} files, {rp["source_files"]:,} source, {rp["test_files"]:,} test')
    chips = "".join(f'<span class="chip">{esc(x)}</span>' for x in rp["stack"])
    chips += "".join(f'<span class="chip">{esc(k)} {v:,}</span>' for k, v in rp["languages"][:4])
    ai = rp["ai_parts"]
    if any(ai.values()):
        chips += f'<span class="chip">AI parts: {ai["skills"]} skills · {ai["agents"]} agents · {ai["prompts"]} prompts · {ai["blocks"]} blocks</span>'
    back = f'<p class="eyebrow"><a href="{esc(portfolio)}">← Portfolio</a></p>' if portfolio else ""
    head = (f'{back}<p class="eyebrow">AF/KLM AI Autopilot · ADLC readiness</p><h1>{esc(rp["name"])}</h1>'
            f'<p class="meta">{" · ".join(esc(m) for m in meta)}</p><div class="chips">{chips}</div>')

    cur = LEVEL_ORDER.index(lv["reached"])
    ladder = "".join(f'<span class="rung {"on" if i == cur else "done" if i < cur else ""}">{l} · {LEVEL_NAMES[l]}</span>'
                     for i, l in enumerate(LEVEL_ORDER))
    tiles = "".join(f'<div class="tile" data-tip="{esc(tip)}"><div class="k">{sw}{esc(k)}</div><div class="v">{score_txt(v)}<small> /100</small></div><div class="d">{esc(tip)}</div></div>'
                    for k, v, sw, tip in (
                        ("Overall", sc["overall"], "", "Weighted mean of every check that applies"),
                        ("Foundation", sc["foundation"], '<span class="sw" style="background:var(--s1)"></span>', "Tests, pipeline gates, types, boundaries, telemetry"),
                        ("Agentic", sc["agentic"], '<span class="sw" style="background:var(--s2)"></span>', "Context, skills, evals, gates at the seams, intervention log")))
    hero = (f'<section class="hero"><div class="card"><div class="level"><div class="lvl">{esc(lv["reached"])}</div><div>'
            f'<div class="eyebrow">Dark Code Factory level reached</div><div class="lvl-label">{esc(lv["label"])}</div>'
            f'<p style="margin:6px 0 0">{esc(lv["verdict"])}</p></div></div><div class="ladder">{ladder}</div></div>'
            f'<div class="tiles">{tiles}</div></section>')

    if lv["next"]:
        items = "".join(f'<li><span class="box" aria-hidden="true"></span><div><b>{esc(b["need"])}</b> '
                        f'<span class="why">({esc(b["check"])}{" · now " + str(round(b["score"] * 100)) + "%" if b.get("score") is not None else ""})</span>'
                        f'<p class="fix"><b>Do:</b> {esc(b["fix"])}</p><div class="tags"><span class="chip">{esc(b["task"])}</span></div></div></li>'
                        for b in lv["blockers"])
        nxt = (f'<section class="card"><h2>To reach {esc(lv["next"])} · {esc(lv["next_label"])}</h2>'
               f'<p class="sub">{esc(lv["next_desc"])} {plural(len(lv["blockers"]), "blocker")}:</p><ul class="blockers">{items}</ul></section>')
    else:
        nxt = ('<section class="card"><h2>Every level prerequisite is in place</h2><p class="sub">L3 is earned per class of task, '
               'by a falling intervention count in INTERVENTION_LOG.md, not by a scan.</p></section>')

    chart = f'<section class="card"><h2>The loop, stage by stage</h2><p class="sub">Score per ADLC stage, out of 100. Hover a bar for detail.</p>{stage_chart(res)}</section>'

    mv = "".join(f'<li><div><b>{esc(m["title"])}</b> <span class="why">· stage {esc(STAGE_NAME[m["stage"]][1])}</span>'
                 f'<div class="why">{esc(m["finding"])}</div><p class="fix"><b>Try it on Monday:</b> {esc(m["fix"])}</p>'
                 f'<div class="tags"><span class="chip">{esc(m["task"])}</span><span class="chip">Go back to {esc(m["session"])}</span>'
                 + (f'<span class="chip"><b>unblocks {esc(m["unblocks"])}</b></span>' if m["unblocks"] else "") + '</div></div></li>'
                 for m in res["top_moves"])
    moves = f'<section class="card"><h2>Top five moves</h2><p class="sub">Ranked by weight × gap; anything that blocks the next level comes first.</p><ol class="moves">{mv}</ol></section>'

    if res["flags"]:
        fl = "".join(f'<div class="flag">{sev_pill(x["severity"])}<div><b>{esc(x["title"])}</b> <span class="why">· {esc(x["task"])}</span>'
                     f'<div>{esc(x["finding"])}</div><p class="fix"><b>Do:</b> {esc(x["fix"])}</p>'
                     + (f'<details><summary>{plural(len(x["evidence"]), "item")}</summary><ul>{"".join(f"<li>{esc(e)}</li>" for e in x["evidence"])}</ul></details>' if x["evidence"] else "")
                     + '</div></div>' for x in res["flags"])
    else:
        fl = '<div class="flag">' + pill("ready", "Clear") + '<div>No secrets, inline MCP credentials or auto-approve settings found.</div></div>'
    access = f'<section class="card"><h2>Governed access</h2><p class="sub">Under every stage. A high flag blocks L2 or shows a risk to fix before agents read this repo.</p>{fl}</section>'

    stages = ""
    for s in res["stages"]:
        rows = ""
        for cid in s["checks"]:
            c = res["checks"][cid]
            evd = (f'<details><summary>Evidence ({len(c["evidence"])})</summary><ul>{"".join(f"<li>{esc(e)}</li>" for e in c["evidence"])}</ul></details>'
                   if c["evidence"] else "")
            rows += (f'<tr><td>{pill(c["status"])}</td><td><b>{esc(c["id"])} · {esc(c["title"])}</b><div class="why">{esc(c["why"])}</div></td>'
                     f'<td>{esc(c["finding"])}{evd}</td><td>{esc(c["fix"])}</td>'
                     f'<td><span class="chip">{esc(c["task"])}</span><div class="why">{esc(c["session"])} · {esc(c["lens"])}</div></td>'
                     f'<td class="num">{pct(c["score"])}</td></tr>')
        stages += (f'<section class="card"><div class="stagehead"><h2>{esc(s["number"])} · {esc(s["name"])}</h2>'
                   f'<span class="why">Score {score_txt(s["score"])} · foundation {score_txt(s["foundation"])} · agentic {score_txt(s["agentic"])} · go back to {esc(s["sessions"])}</span></div>'
                   f'<table><thead><tr><th>Status</th><th>Check</th><th>Finding</th><th>Fix</th><th>Task</th><th style="text-align:right">Score</th></tr></thead><tbody>{rows}</tbody></table></section>')

    qs = "".join(f'<div class="q"><b>{esc(q["area"])}</b> <span class="why">· {esc(q["task"])}</span><div>{esc(q["question"])}</div></div>' for q in res["not_visible"])
    blind = f'<section class="card"><h2>What a code scan can\'t see</h2><p class="sub">Ask the team. These topics live outside the repo.</p>{qs}</section>'
    foot = (f'<footer>Deterministic scan, rubric v{esc(res["rubric_version"])}: same repo in, same score out. No network, no LLM; secrets are never printed. '
            f'A check scores 0–100%: ready ≥ 75, partial ≥ 35. Stage and overall scores are weighted means; N/A checks are left out. '
            f'Stage model and artefact chain follow the Autopilot ADLC map. Scanned in {res["seconds"]} s. '
            f'Re-run: <code>python3 adlc_scan.py {esc(rp["name"])}</code></footer>')
    return page(f'ADLC readiness · {rp["name"]}', head + hero + nxt + chart + moves + deep_html(res, capfile) + access + stages + blind + foot)


# ── deep dive rendering ───────────────────────────────────────────────────────────────

DEEP_CSS = """
.dd{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:14px 0 8px}
.dt{border:1px solid var(--border);border-radius:10px;padding:10px 12px;background:var(--surface)}
.dt .k{font-size:12.5px;color:var(--ink2)}.dt .v{font-size:24px;font-weight:700;line-height:1.25;font-variant-numeric:tabular-nums}
.dt .d{font-size:12px;color:var(--ink2);line-height:1.35}
.cb{display:inline-block;width:84px;height:8px;background:var(--grid);border-radius:4px;vertical-align:middle;margin-right:6px;overflow:hidden}
.cbf{height:100%;background:var(--s1);border-radius:0 4px 4px 0}
.note{font-size:13px;color:var(--ink2);margin:6px 0}
.dlists{margin-top:8px}.dlists details{border-top:1px solid var(--grid);padding:6px 0}
.ddhead{margin:28px 0 0}.ddhead p{margin:2px 0 0}
td.cap{max-width:420px}
"""


def _dt(label, value, sub=""):
    return f'<div class="dt"><div class="k">{esc(label)}</div><div class="v">{value}</div><div class="d">{esc(sub)}</div></div>'


def _dl(title, items, total=None):
    if not items:
        return ""
    n = total if total is not None else len(items)
    more = f'<li>… and {n - len(items)} more (see the JSON)</li>' if n > len(items) else ""
    return (f'<details><summary>{esc(title)} ({n})</summary><ul>' + "".join(f"<li>{esc(i)}</li>" for i in items) + more + "</ul></details>")


def _bar(v):
    if v is None:
        return '<span class="why">–</span>'
    return f'<span class="cb" aria-hidden="true"><span class="cbf" style="display:block;width:{v}%"></span></span>{v}%'


def deep_html(res, capfile=None):
    d = res.get("deep") or {}
    if not d:
        return ""
    dead, cov, tst, ddd, bdd, lang = d["dead"], d["coverage"], d["tests"], d["ddd"], d["bdd"], d["language"]
    out = ['<div class="ddhead"><h2>Codebase deep dive</h2><p class="sub">Dead code, tests, architecture and behaviour, read from the code. '
           'Every list is a set of candidates with evidence: confirm before you act on one.</p></div>']

    # dead code
    tiles = _dt("Unreachable files", dead.get("dead_count", "n/a") if dead.get("analysed") else "n/a",
                f'{dead.get("dead_lines", 0):,} lines · {dead.get("checked_files", 0):,} files checked' if dead.get("analysed") else "no import graph for this language")
    tiles += _dt("Unused exports", dead.get("unused_exports_count", "n/a") if dead.get("analysed") else "n/a",
                 f'of {dead.get("exports_checked", 0):,} exports' if dead.get("analysed") else "")
    tiles += _dt("Commented-out code", dead["commented_blocks_count"], f'{dead["commented_lines"]:,} lines in blocks of 3+')
    tiles += _dt("Unused dependencies", len(dead["unused_deps"]) if "unused_deps" in dead else "n/a",
                 f'of {dead.get("deps_checked", 0)} declared' if "unused_deps" in dead else "npm only")
    tiles += _dt("Dead-code tool", esc(", ".join(dead["tools"] + dead["weak_tools"]) or "none"), "knip, ts-prune, vulture, periphery…")
    lists = _dl("Files no entry point reaches", [f"{x} · {n:,} lines" for x, n in dead.get("dead_files", [])[:40]], dead.get("dead_count"))
    lists += _dl("Files only tests reach", [f"{x} · {n:,} lines" for x, n in dead.get("test_only_files", [])[:20]], dead.get("test_only_count"))
    lists += _dl("Exports nothing imports", [f"{x} · {n}" for x, n in dead.get("unused_exports", [])[:40]], dead.get("unused_exports_count"))
    lists += _dl("Commented-out code", [f"{x}:{st} · {n} lines" for x, st, n in dead["commented_blocks"][:30]], dead["commented_blocks_count"])
    lists += _dl("Dependencies nothing imports", dead.get("unused_deps", []))
    note = f'<p class="note">{esc(dead["reason"])}</p>' if dead.get("reason") else ""
    note += ('<p class="note">Entry points: main files, files named in angular.json, project.json, package.json and other config, '
             'scripts/ and tools/. Lazy loading by string, DI and reflection can hide a real use.</p>') if dead.get("analysed") else ""
    out.append(f'<section class="card"><h2>Dead code</h2>{note}<div class="dd">{tiles}</div><div class="dlists">{lists}</div></section>')

    # tests and coverage
    lp = cov.get("line_pct")
    tiles = _dt("Line coverage", f"{lp}%" if lp is not None else "no report",
                (f'{cov["lines_hit"]:,} of {cov["lines_found"]:,} lines' + (f' · report {cov["report_age_days"]} days old' if cov.get("report_age_days") else ""))
                if lp is not None else "run tests with coverage, then re-scan")
    tiles += _dt("Branch coverage", f'{cov["branch_pct"]}%' if cov.get("branch_pct") is not None else "n/a", "from the same reports")
    tiles += _dt("Files with a test", f'{tst["pair_pct"]}%' if tst["pair_pct"] is not None else "n/a", f'{tst["paired"]} of {tst["need"]} files with logic')
    tiles += _dt("Untested hotspots", tst["hotspot_count"], "changed 2+ times in 180 days, no test")
    tiles += _dt("Skipped tests", tst["skipped"], "xit, .skip, @Disabled, @Ignore")
    rows = "".join(f'<tr><td>{esc(m)}</td><td class="num">{n:,}</td><td>{_bar(p)}</td><td>{_bar(c)}</td><td class="num">{ln:,}</td></tr>'
                   for m, n, p, c, ln in tst["modules"][:15])
    table = ('<table><thead><tr><th>Module</th><th style="text-align:right">Files with logic</th><th>With a test</th><th>Measured coverage</th>'
             f'<th style="text-align:right">Lines</th></tr></thead><tbody>{rows}</tbody></table>') if rows else ""
    lists = _dl("Untested hotspots", [f"{x} · changed {c}× · {'no test' if p is None else str(p) + '% covered'}" for x, c, p in tst["hotspots"]], tst["hotspot_count"])
    lists += _dl("Large files under 50% coverage", [f"{x} · {n:,} lines · {p}%" for x, n, p in tst["low_covered"]])
    lists += _dl("Largest files without a test", tst["unpaired_largest"])
    lists += _dl("Skipped tests", [f"{x} · {n}×" for x, n in tst["skipped_files"]], tst["skipped"])
    lists += _dl("Coverage reports used", [f"{p} ({k})" for p, k in cov["reports"]])
    out.append(f'<section class="card"><h2>Tests and coverage</h2><div class="dd">{tiles}</div>{table}<div class="dlists">{lists}</div></section>')

    # architecture
    names = [c for c, _, _ in ddd["contexts"]]
    tiles = _dt("Bounded contexts", len(names), ", ".join(names[:4]) + (" …" if len(names) > 4 else ""))
    tiles += _dt("Files in a layer", f'{ddd["layered_pct"]}%' if ddd["layered_pct"] is not None else "n/a", f'{ddd["structure"]} structure' if names else "")
    tiles += _dt("Layer violations", ddd["violations_count"], f'in {ddd["edges_checked"]:,} checked imports')
    tiles += _dt("Framework in the domain", ddd["impure_count"], f'of {ddd["domain_files"]} domain files')
    tiles += _dt("Cross-context imports", ddd["cross_total"], f'{ddd["deep_count"]} bypass the public API')
    covered = set(bdd.get("contexts_covered") or [])
    feats_per = Counter(c["context"] for c in bdd.get("capabilities") or [])
    rows = "".join(f'<tr><td><b>{esc(c)}</b></td><td class="num">{n:,}</td><td>{"".join(f"<span class=chip>{esc(l)}</span> " for l in layers) or "–"}</td>'
                   f'<td>{pill("ready", plural(feats_per[c], "feature")) if c in covered else pill("gap", "none")}</td></tr>'
                   for c, n, layers in ddd["contexts"][:20])
    table = ('<table><thead><tr><th>Bounded context</th><th style="text-align:right">Files</th><th>Layers</th><th>Behaviour specs</th></tr></thead>'
             f'<tbody>{rows}</tbody></table>') if rows else '<p class="note">No bounded contexts recognisable: no Nx domain/scope tags and no consistent &lt;context&gt;/&lt;layer&gt; folders.</p>'
    lists = _dl("Imports against the layer table", [f"{a} → {b}  ({la} → {lb})" for a, b, la, lb in ddd["violations"]], ddd["violations_count"])
    lists += _dl("Domain files that import a framework", [f"{x} · {', '.join(bad)}" for x, bad in ddd["impure"]], ddd["impure_count"])
    lists += _dl("Imports between bounded contexts", [f"{a} → {b} · {n}×" for (a, b), n in ddd["cross"]])
    lists += _dl("Deep imports into another context", [f"{a} → {b}" for a, b in ddd["deep"]], ddd["deep_count"])
    if ddd["tactical"]:
        lists += _dl("DDD building blocks by name", [f"{k}: {n}" for k, n in ddd["tactical"]])
    if lang.get("terms"):
        lists += _dl(f'Business terms not found in the code ({lang["found"]} of {lang["terms"]} found)', lang["missing"] or ["none: every term is used in the code"])
    rules = ('<p class="note">Layer table (blueweb-ddd): domain → domain · application → domain · infrastructure → application, domain · '
             'ui → application, domain · feature → ui, data-access, domain · util → util. Change it in adlc_deep.py (ALLOWED).</p>')
    out.append(f'<section class="card"><h2>Architecture: bounded contexts and layers</h2><div class="dd">{tiles}</div>{table}{rules}<div class="dlists">{lists}</div></section>')

    # behaviour
    if not bdd.get("features"):
        out.append('<section class="card"><h2>Behaviour: Gherkin and the capability map</h2><p class="note">No .feature files. '
                   'Gherkin is where business capabilities can live next to the code, readable by people and agents and runnable as tests. '
                   'Start with the capability the team explains most often: one Feature, a line on why, three scenarios, tagged with its bounded context.</p></section>')
    else:
        tiles = _dt("Features", bdd["features"], f'{plural(bdd["rules"], "rule")} · {bdd["narrative"]} with As a / So that')
        tiles += _dt("Scenarios", bdd["scenarios"], f'+ {bdd["examples"]} example rows' if bdd["examples"] else "")
        tiles += _dt("Steps bound to code", f'{bdd["bound_pct"]}%' if bdd.get("bound_pct") is not None else "n/a", f'{bdd["stepdefs"]} step definitions')
        tiles += _dt("Business language", f'{100 - bdd["ui_pct"]}%', "steps without click, button, field…")
        tiles += _dt("Parked scenarios", bdd["rot"], "@wip, @ignore, @skip…")
        tiles += _dt("Contexts with specs", f'{len(covered)} of {bdd["contexts_total"]}' if bdd["contexts_total"] else "n/a",
                     ("missing: " + ", ".join(bdd["contexts_missing"][:3])) if bdd["contexts_missing"] else "")
        caps = bdd["capabilities"]
        rows = "".join(f'<tr><td>{esc(c["context"] or "–")}</td><td class="cap"><b>{esc(c["capability"])}</b>'
                       f'{"<div class=why>" + esc(clip(c["why"], 160)) + "</div>" if c["why"] else ""}</td>'
                       f'<td class="num">{c["scenarios"]}</td><td class="why">{esc(c["path"])}</td></tr>' for c in caps[:40])
        more = f'<p class="note">{len(caps) - 40} more in {esc(capfile or "the capabilities file")}.</p>' if len(caps) > 40 else ""
        table = ('<h3 style="margin-top:14px">Capability map</h3><p class="note">What the product does, per bounded context, from the Feature titles and descriptions'
                 + (f'. Also written to <code>{esc(capfile)}</code>: review it, commit it as docs/CAPABILITIES.md and link it from SECOND-BRAIN.md.' if capfile else ".")
                 + '</p><table><thead><tr><th>Context</th><th>Capability</th><th style="text-align:right">Scenarios</th><th>Feature file</th></tr></thead>'
                 f'<tbody>{rows}</tbody></table>{more}')
        lists = _dl("Steps without a step definition", [f"“{t}” · {n}×" for t, n in bdd["unbound"]], bdd["unbound_distinct"])
        lists += _dl("Steps in UI language", [f"“{t}”" for t in bdd["ui_examples"]])
        lists += _dl("Step definitions no step uses", [f"{x}:{n} · “{clip(p, 80)}”" for x, n, p in bdd["unused_defs"]], bdd["unused_defs_count"])
        lists += _dl("Bounded contexts without behaviour specs", bdd["contexts_missing"])
        out.append(f'<section class="card"><h2>Behaviour: Gherkin and the capability map</h2><div class="dd">{tiles}</div>{table}<div class="dlists">{lists}</div></section>')
    return "".join(out)


def render_capabilities(res):
    b = (res.get("deep") or {}).get("bdd") or {}
    caps = b.get("capabilities") or []
    if not caps:
        return None
    cell = lambda s: str(s).replace("|", "/").replace("\n", " ")
    out = [f"# Business capabilities: {res['repo']['name']}", "",
           f"Generated from {plural(b['features'], 'Gherkin feature')} by adlc_scan.py on {res['scanned_at'][:10]}. Review it, then commit it as "
           "`docs/CAPABILITIES.md` and link it from SECOND-BRAIN.md, so agents know what the product does and where each behaviour is specified.", ""]
    groups = defaultdict(list)
    for c in caps:
        groups[c["context"]].append(c)
    for ctx in sorted(groups, key=lambda k: (k == "", k)):
        out += [f"## {ctx or 'Not linked to a bounded context'}", "", "| Capability | Scenarios | Rules | Why | Specified in |", "|---|---:|---:|---|---|"]
        out += [f"| {cell(c['capability'])} | {c['scenarios']} | {c['rules']} | {cell(clip(c['why'], 160)) if c['why'] else ''} | `{c['path']}` |" for c in groups[ctx]]
        out.append("")
    if b.get("contexts_missing"):
        out += ["## Bounded contexts without behaviour specs", ""] + [f"- {c}" for c in b["contexts_missing"]] + [""]
    return "\n".join(out)


def deep_md(res):
    d = res.get("deep") or {}
    if not d:
        return []
    dead, cov, t, dd, b = d["dead"], d["coverage"], d["tests"], d["ddd"], d["bdd"]
    lines = ["## Deep dive", ""]
    lines.append("- **Dead code:** " + (f"{dead['dead_count']} of {dead['checked_files']} files unreachable ({dead['dead_lines']:,} lines), "
                                         f"{plural(dead['unused_exports_count'], 'unused export')}, " if dead.get("analysed") else (dead.get("reason", "") + " "))
                 + f"{plural(dead['commented_blocks_count'], 'commented-out block')}; tool: {', '.join(dead['tools'] + dead['weak_tools']) or 'none'}")
    lines.append("- **Tests:** " + (f"{t['pair_pct']}% of {t['need']} files with logic have a test; " if t["need"] else "no source files with logic; ")
                 + (f"{cov['line_pct']}% line coverage from {plural(len(cov['reports']), 'report')}" if cov.get("line_pct") is not None else "no coverage report on disk")
                 + f"; {plural(t['hotspot_count'], 'untested hotspot')}; {plural(t['skipped'], 'skipped test')}")
    lines.append(f"- **Architecture:** {plural(len(dd['contexts']), 'bounded context')}" + (f" ({', '.join(c for c, _, _ in dd['contexts'][:6])})" if dd["contexts"] else "")
                 + f"; {dd['layered_pct']}% of files in a layer; {plural(dd['violations_count'], 'layer violation')}; "
                 f"{plural(dd['impure_count'], 'domain file')} importing a framework; {plural(dd['cross_total'], 'cross-context import')}")
    if b.get("features"):
        lines.append(f"- **Behaviour:** {b['features']} features, {b['scenarios']} scenarios; {b.get('bound_pct')}% of steps bound; "
                     f"{100 - b['ui_pct']}% business language; contexts with specs: {len(b['contexts_covered'])} of {b['contexts_total']}")
    else:
        lines.append("- **Behaviour:** no Gherkin features")
    return lines + [""]


def heat_class(v):
    if v is None:
        return None
    return "h" + str(min(6, int(v // 15)))


def render_portfolio(results, links):
    cols = [s for s in STAGES]
    head = ("<tr><th>Repository</th><th>Level</th><th>Overall</th><th>Foundation</th><th>Agentic</th>"
            + "".join(f'<th style="text-align:center">{esc(s[1])}</th>' for s in cols) + "<th>Access flags</th></tr>")
    rows = ""
    for res, link in sorted(zip(results, links), key=lambda x: (-(x[0]["scores"]["overall"] or 0), x[0]["repo"]["name"])):
        st = {s["id"]: s for s in res["stages"]}

        def cell(v, tip):
            k = heat_class(v)
            return f'<td class="na" data-tip="{esc(tip)}: n/a">n/a</td>' if k is None else f'<td class="h {k}" data-tip="{esc(tip)}: {v}">{v}</td>'
        name = res["repo"]["name"]
        high = sum(1 for x in res["flags"] if x["severity"] == "high")
        med = sum(1 for x in res["flags"] if x["severity"] == "medium")
        flag = pill("gap", f"{high} high") if high else pill("partial", f"{med} to check") if med else pill("ready", "none")
        rows += (f'<tr><td><a href="{esc(link)}"><b>{esc(name)}</b></a><div class="why">{esc(", ".join(res["repo"]["stack"][:3]))}</div></td>'
                 f'<td><b>{esc(res["level"]["reached"])}</b> <span class="why">{esc(res["level"]["label"])}</span></td>'
                 + cell(res["scores"]["overall"], f"{name} · overall") + cell(res["scores"]["foundation"], f"{name} · foundation")
                 + cell(res["scores"]["agentic"], f"{name} · agentic")
                 + "".join(cell(st[s[0]]["score"], f"{name} · {s[1]} {s[2]}") for s in cols)
                 + f'<td>{flag}</td></tr>')
    ramp = ('<div class="ramp">0' + "".join(f'<b class="h{i}"></b>' for i in range(7)) + '100</div>')

    rep = Counter()
    part = Counter()
    for res in results:
        for c in res["checks"].values():
            if c["status"] == "gap":
                rep[c["id"]] += 1
            elif c["status"] == "partial":
                part[c["id"]] += 1
    first = results[0]["checks"]
    common = sorted(set(rep) | set(part), key=lambda k: (-rep[k], -part[k], k))[:10]
    crow = "".join(f'<tr><td><b>{esc(k)} · {esc(first[k]["title"])}</b><div class="why">{esc(first[k]["fix"])}</div></td>'
                   f'<td>{esc(STAGE_NAME[first[k]["stage"]][1])}</td><td><span class="chip">{esc(first[k]["task"])}</span></td>'
                   f'<td class="num">{rep[k]}</td><td class="num">{part[k]}</td></tr>' for k in common)
    n = len(results)
    body = (f'<p class="eyebrow">AF/KLM AI Autopilot · ADLC readiness</p><h1>Portfolio: {plural(n, "repository", "repositories")}</h1>'
            f'<p class="meta">Scanned {esc(results[0]["scanned_at"][:16].replace("T", " "))} · rubric v{RUBRIC_VERSION} · click a repository for its full report</p>'
            f'<section class="card"><h2>Readiness by stage</h2><p class="sub">Score out of 100 per repository and ADLC stage, sorted by overall score.</p>'
            f'<div style="overflow-x:auto"><table class="heat"><thead>{head}</thead><tbody>{rows}</tbody></table></div>{ramp}</section>'
            f'<section class="card"><h2>Gaps that repeat</h2><p class="sub">Fix these once, centrally (a shared template, skill or pipeline step), instead of {n} times.</p>'
            f'<table><thead><tr><th>Check</th><th>Stage</th><th>Task</th><th style="text-align:right">Gap</th><th style="text-align:right">Partial</th></tr></thead><tbody>{crow}</tbody></table></section>'
            f'<footer>Same rubric for every repository: the numbers are comparable. Re-scan after a change and keep the JSON files to see the trend (T10).</footer>')
    return page("ADLC readiness · portfolio", body)


def render_md(res):
    rp, lv, sc = res["repo"], res["level"], res["scores"]
    out = [f"# ADLC readiness: {rp['name']}", "",
           f"**{lv['reached']} · {lv['label']}**: {lv['verdict']}", "",
           f"Overall **{score_txt(sc['overall'])}** · Foundation **{score_txt(sc['foundation'])}** · Agentic **{score_txt(sc['agentic'])}** (out of 100)"
           + (f" · `{rp.get('branch')}@{rp.get('commit')}`" if rp.get("commit") else ""), ""]
    if lv["next"]:
        out += [f"## To reach {lv['next']} · {lv['next_label']}", ""]
        out += [f"- [ ] **{b['need']}** ({b['check']}, {b['task']}): {b['fix']}" for b in lv["blockers"]] + [""]
    out += ["## Stages", "", "| Stage | Score | Foundation | Agentic |", "|---|---:|---:|---:|"]
    out += [f"| {s['number']} {s['name']} | {score_txt(s['score'])} | {score_txt(s['foundation'])} | {score_txt(s['agentic'])} |" for s in res["stages"]]
    out += ["", "## Top moves", ""]
    out += [f"{i}. **{m['title']}** ({m['task']}, {m['session']}){' · unblocks ' + m['unblocks'] if m['unblocks'] else ''}  \n   {m['finding']}  \n   *Try it on Monday:* {m['fix']}"
            for i, m in enumerate(res["top_moves"], 1)]
    out += [""] + deep_md(res)[:-1] if res.get("deep") else []
    if res["flags"]:
        out += ["", "## Governed access flags", ""]
        out += [f"- **{x['severity'].upper()} · {x['title']}** ({x['task']}): {x['finding']}" for x in res["flags"]]
    out += ["", "## All checks", "", "| | ID | Check | Score | Finding | Task |", "|---|---|---|---:|---|---|"]
    for s in res["stages"]:
        for cid in s["checks"]:
            c = res["checks"][cid]
            out.append(f"| {STATUS_ICON[c['status']]} | {cid} | {c['title']} | {pct(c['score'])} | {c['finding'].replace('|', '/')} | {c['task']} |")
    out += ["", "## What a code scan can't see", ""] + [f"- **{q['area']}** ({q['task']}): {q['question']}" for q in res["not_visible"]]
    out += ["", f"_Deterministic scan, rubric v{res['rubric_version']}, {res['scanned_at'][:10]}._", ""]
    return "\n".join(out)


def render_rubric():
    out = [f"# ADLC readiness rubric (v{RUBRIC_VERSION})", "",
           "Generated by `python3 scripts/adlc_scan.py --rubric`. The script is the source of truth; regenerate this file after changing it.", "",
           "## How scoring works", "",
           "- Every check scores 0 to 100%: **ready** ≥ 75, **partial** ≥ 35, **gap** below. **N/A** checks (for example evals when there are no AI parts) are left out.",
           "- Stage, foundation, agentic and overall scores are weighted means (weights 1 to 3).",
           "- **Foundation** checks are engineering basics agents rely on; a low foundation score means Codeshare exit B: fix the foundation first.",
           "  **Agentic** checks are the ADLC artefacts: context, skills, evals, gates at the seams, the intervention log.",
           "- Governed-access findings are flags, not scores. A high secrets flag blocks L2.",
           "- P3, D6, D7, D8, B9, T7, T8 and T9 come from the codebase deep dive (`scripts/adlc_deep.py`): dead code, tests and coverage, "
           "bounded contexts and layering, Gherkin. `--quick` skips them (they become N/A). T8 is only scored when a coverage report is on disk.", "",
           "## Dark Code Factory levels", "", "| Level | Meaning | Needs |", "|---|---|---|"]
    for lid, label, desc, reqs in LEVELS:
        need = "; ".join(f"{n} (`{k.lstrip('!').replace('|', '` or `')}`" + (f" ≥ {round(t * 100)}%)" if t is not None else " flag absent)") for k, t, n in reqs)
        out.append(f"| {lid} · {label} | {desc} | {need} |")
    out += ["", "Each level also needs every level below it. L3 is a candidate status only: it is earned per class of task, by a falling intervention count.", ""]
    for sid, num, name, sessions in STAGES:
        out += [f"## {num} · {name}", "", f"Taught in {sessions}.", ""]
        for c in [c for c in CHECKS if c["stage"] == sid]:
            out += [f"### {c['id']} · {c['title']}", "",
                    f"*{c['lens']} · weight {c['weight']} · {c['task']} · {c['session']}*", "",
                    f"- **Why:** {c['why']}", f"- **Looks for:** {(c['fn'].__doc__ or '').strip()}", f"- **Fix:** {c['fix']}", ""]
    out += ["## Governed access (flags)", "",
            "- **A1 Secrets in the repository** (high, blocks L2): committed `.env` files, private keys, cloud and LLM tokens. Only file, line and kind are reported.",
            "- **A1b Possible hard-coded credentials** (check): `password = \"…\"`-style assignments outside tests, placeholders ignored.",
            "- **A2 MCP servers declared in the repo** (review; high if a credential is inline): `.vscode/mcp.json`, `.mcp.json`. Compare with the approved list (T2.5).",
            "- **A3 Agent permissions wide open**: auto-approve settings committed (`chat.tools.autoApprove`, `bypassPermissions`), agents without a tools line (T5.5).", "",
            "## What a code scan can't see", ""]
    out += [f"- **{a}** ({t}): {q}" for a, t, q in NOT_VISIBLE]
    return "\n".join(out) + "\n"


def slug(name, taken):
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-") or "repo"
    base_s, i = s, 2
    while s in taken:
        s, i = f"{base_s}-{i}", i + 1
    taken.add(s)
    return s


def main(argv=None):
    ap = argparse.ArgumentParser(description="Score a codebase for the agentic development lifecycle (Autopilot ADLC).")
    ap.add_argument("repos", nargs="*", help="one or more repository folders")
    ap.add_argument("--out", default="adlc-reports", help="output folder (default: ./adlc-reports)")
    ap.add_argument("--format", default="html,json,md", help="comma-separated: html, json, md (default: all three)")
    ap.add_argument("--print", dest="stdout", choices=["md", "json"], help="also print one format to stdout")
    ap.add_argument("--coverage", action="append", default=[], metavar="PATH",
                    help="a coverage report or a folder with reports (lcov, Istanbul, Cobertura, JaCoCo, Kover, Clover); repeatable")
    ap.add_argument("--quick", action="store_true", help="skip the deep dive (dead code, coverage, DDD, Gherkin)")
    ap.add_argument("--rubric", action="store_true", help="print the rubric as Markdown and exit")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    if a.rubric:
        sys.stdout.write(render_rubric())
        return 0
    if not a.repos:
        ap.error("give at least one repository folder")
    global QUICK
    QUICK = a.quick
    COVERAGE_PATHS[:] = [str(Path(c).expanduser().resolve()) for c in a.coverage]
    fmts = {x.strip() for x in a.format.split(",") if x.strip()}
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    results, links, taken = [], [], set()
    multi = len(a.repos) > 1
    for p in a.repos:
        path = Path(p).expanduser()
        if not path.is_dir():
            print(f"skip: {p} is not a folder", file=sys.stderr)
            continue
        res = assess(path)
        name = slug(res["repo"]["name"], taken)
        if "json" in fmts:
            (out / f"{name}.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
        if "md" in fmts:
            (out / f"{name}.md").write_text(render_md(res), encoding="utf-8")
        caps = render_capabilities(res)
        if caps and ("md" in fmts or "html" in fmts):
            (out / f"{name}.capabilities.md").write_text(caps, encoding="utf-8")
        if "html" in fmts:
            (out / f"{name}.html").write_text(render_html(res, "portfolio.html" if multi else None,
                                                          f"{name}.capabilities.md" if caps else None), encoding="utf-8")
        results.append(res)
        links.append(f"{name}.html")
        if a.stdout == "md":
            sys.stdout.write(render_md(res) + "\n")
        elif a.stdout == "json":
            sys.stdout.write(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
        if not a.quiet:
            lv, sc = res["level"], res["scores"]
            print(f"{res['repo']['name']}: {lv['reached']} {lv['label']} · overall {score_txt(sc['overall'])} "
                  f"(foundation {score_txt(sc['foundation'])}, agentic {score_txt(sc['agentic'])}) · {res['seconds']} s → {out / (name + '.html')}",
                  file=sys.stderr)
    if multi and results and "html" in fmts:
        (out / "portfolio.html").write_text(render_portfolio(results, links), encoding="utf-8")
        if not a.quiet:
            print(f"portfolio → {out / 'portfolio.html'}", file=sys.stderr)
    return 0 if results else 1


if __name__ == "__main__":
    sys.exit(main())
