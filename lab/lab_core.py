"""
lab_core.py: score the parts of a codebase, not only the whole.

The ADLC readiness scan (../scripts/adlc_scan.py) scores a whole repository. A monorepo like
Blueweb is rarely ready or not ready as a whole: one UBC has Gherkin and a context file, the
next has neither. This module splits a repository into parts and scores each one with the
same rubric, so the result is a map of where agents can work today.

A part is a set of folders: a bounded context (Nx tag scope:/domain:, or libs/<context>),
one project (project.json, angular.json, package.json, Gradle, Maven), or a top-level folder.
Each part is scanned through a scoped view of the repository:

  - the part's own files decide the code checks: tests, coverage, layering, Gherkin, size,
    nested context files, owners, secrets in that part
  - repository-level files stay visible to every part: pipelines, root config, .github/,
    .claude/, docs/, the root context file. A part inherits the repo's gates; it doesn't
    lose them because the YAML sits at the root
  - dead code comes from the whole-repo import graph, filtered to the part. A scoped graph
    would call a library dead just because its importers live in another part

Deterministic and standard library only, like the scanner. No LLM here: server.py lets a
Copilot agent call these functions as read-only tools.

    python3 lab_core.py ~/code/blueweb                      # parts by bounded context
    python3 lab_core.py ~/code/blueweb --by project         # one row per Nx project
    python3 lab_core.py . --part libs/aftersales --json     # one part, full result as JSON
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import OrderedDict, defaultdict
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import adlc_deep as D  # noqa: E402
import adlc_scan as S  # noqa: E402

# Files every part can see: they describe the repository, not one part of it.
SHARED_DIR_RX = re.compile(
    r"^(\.github|\.claude|\.vscode|\.cursor|\.azuredevops|\.azure-pipelines|\.pipelines|\.gitlab|"
    r"\.husky|\.circleci|\.buildkite|pipelines?|ci|docs?|adrs?)/", re.I)
CONTAINERS = {"apps", "app", "libs", "lib", "packages", "projects", "modules", "services", "src", "features", "domains"}
SCOPE_TAG_RX = re.compile(r"^(scope|domain|ubc|context|bc):(.+)$", re.I)
SUFFIX_RX = re.compile(r"[-_](e2e|it|integration|tests?)$", re.I)
MAX_PARTS = 60

SECRET_FILE_RX = re.compile(r"(^|/)(\.env(\.[\w-]+)?|id_[rd]sa[^/]*|[^/]+\.(pem|key|p12|pfx|jks|keystore|kdbx))$", re.I)
REDACT_RX = [rx for _, rx in S.SECRET_RX] + [S.ASSIGN_RX]


def is_shared(path: str) -> bool:
    return "/" not in path or bool(SHARED_DIR_RX.match(path)) or bool(re.search(S.CI_RX, path, re.I))


def redact(line: str) -> str:
    for rx in REDACT_RX:
        line = rx.sub(lambda m: m.group(0)[:4] + "«redacted»", line)
    return line


# ── parts ─────────────────────────────────────────────────────────────────────────────

def _context_of(root: str, tags) -> str:
    for t in tags or []:
        m = SCOPE_TAG_RX.match(t)
        if m and m.group(2).strip():
            return m.group(2).strip().lower()
    segs = root.split("/")
    i = 0
    while i < len(segs) - 1 and segs[i].lower() in CONTAINERS:
        i += 1
    return SUFFIX_RX.sub("", segs[i]).lower()


# Source and test trees that mirror each other: strip them so a package and its tests meet.
LOGICAL_RX = re.compile(
    r"(^|/)(src/(main|test|it|integration[-_]?test|test[-_]?fixtures|android[-_]?test|[a-z]+Main|[a-z]+Test)/"
    r"(java|kotlin|scala|groovy|swift|resources)/|src/|lib/|tests?/(unit/|integration/)?|specs?/|__tests__/)")


def logical(path: str) -> str:
    m = LOGICAL_RX.search(path)
    return path if not m else path[:m.start()] + m.group(1) + path[m.end():]


def physical_prefix(path: str, n: int) -> str:
    """The physical folder that the first n characters of logical(path) stand for."""
    m = LOGICAL_RX.search(path)
    if not m:
        return path[:n]
    cut = m.start() + len(m.group(1))         # where the removed chunk sat, in both strings
    removed = m.end() - cut
    return path[:n] if n <= cut else path[:n + removed]


def _branch(sources, tests, min_files=3):
    """Folder parts: descend the logical tree (src/ and test/ folded together) while one child
    holds 85% of the source files, then split. Tests join the part of their logical folder."""
    logi = {f: logical(f) for f in sources + tests}
    files = [f for f in sources if "/" in logi[f]]
    prefix = ""
    for _ in range(12):
        groups = defaultdict(list)
        for f in files:
            rest = logi[f][len(prefix):]
            if "/" in rest:
                groups[rest.split("/", 1)[0]].append(f)
        if not groups:
            break
        top, members = max(groups.items(), key=lambda kv: len(kv[1]))
        if len(groups) == 1 or len(members) >= 0.85 * len(files):
            prefix += top + "/"
            files = members
            continue
        break

    def key_of(f):
        rest = logi[f][len(prefix):] if logi[f].startswith(prefix) else None
        if not rest or "/" not in rest:
            return None
        head, tail = rest.split("/", 1)
        if head.lower() in CONTAINERS and "/" in tail:  # apps/, libs/, packages/ hold parts
            head += "/" + tail.split("/", 1)[0]
        return prefix + head

    groups = defaultdict(list)
    for f in files:
        k = key_of(f)
        if k:
            groups[k].append(f)
    groups = {k: v for k, v in groups.items() if len(v) >= min_files}
    out = {}
    for k in groups:
        members = [f for f in sources + tests if key_of(f) == k]
        roots = set()
        for f in members:
            roots.add(physical_prefix(f, len(k)).rstrip("/"))
        roots = sorted(r for r in roots if not any(r != o and r.startswith(o + "/") for o in roots))
        out[k] = roots
    return out


def discover(repo: S.Repo, facts: S.Facts, by: str = "context"):
    """Return an ordered {part_id: {"roots": [...], "kind": ..., "projects": [...]}}."""
    projects = D.projects_of(repo)
    code = [f for f in facts.sources + facts.tests if not is_shared(f)]
    parts = OrderedDict()
    if projects and by in ("context", "project"):
        for root in sorted(projects):
            p = projects[root]
            key = root if by == "project" else _context_of(root, p.get("tags"))
            e = parts.setdefault(key, {"roots": [], "kind": by, "projects": []})
            e["roots"].append(root)
            e["projects"].append(p.get("name") or root)
        # nested roots (a package.json inside a project) collapse into their parent
        for e in parts.values():
            e["roots"] = [r for r in e["roots"] if not any(r != o and r.startswith(o + "/") for o in e["roots"])]
    else:
        tests = set(facts.tests)
        src = [f for f in code if f not in tests and not D.TESTISH.search(f)]
        for key, roots in sorted(_branch(src, [f for f in code if f in tests]).items()):
            parts[key] = {"roots": roots, "kind": "folder", "projects": []}
    # keep parts that hold source code (an e2e project alone is a test of another part), largest first
    tests = set(facts.tests)
    sized = []
    for key, e in parts.items():
        mine = [f for f in code if any(f.startswith(r + "/") for r in e["roots"])]
        if any(f not in tests for f in mine):
            sized.append((key, e, len(mine)))
    sized.sort(key=lambda t: (-t[2], t[0]))
    return OrderedDict((k, {**e, "code_files": n}) for k, e, n in sized[:MAX_PARTS])


def parse_custom(lines):
    """'name: path, path' or a bare path per line → parts."""
    parts = OrderedDict()
    for raw in lines or []:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if ":" in line and not re.match(r"^[A-Za-z]:\\", line):
            name, paths = line.split(":", 1)
        else:
            name, paths = line, line
        roots = [p.strip().strip("/") for p in re.split(r"[,\s]+", paths) if p.strip().strip("/")]
        if roots:
            parts[name.strip().strip("/")] = {"roots": roots, "kind": "custom", "projects": []}
    return parts


# ── scoped view ───────────────────────────────────────────────────────────────────────

class ScopedRepo(S.Repo):
    """The repository as one part sees it: the part's files plus the shared files. No new walk."""

    def __init__(self, full: S.Repo, part_id: str, roots):  # noqa: D107 (no super().__init__: reuse the walk)
        self.root, self.has_git, self.truncated = full.root, full.has_git, full.truncated
        self.name = part_id
        self.part_roots = list(roots)
        inside = lambda p: any(p == r or p.startswith(r + "/") for r in self.part_roots)
        self.files = [f for f in full.files if inside(f) or is_shared(f)]
        self.dirs = {d for d in full.dirs if inside(d) or is_shared(d + "/x")}
        self.pruned = [d for d in full.pruned if inside(d) or "/" not in d]
        self.fileset = set(self.files)
        self.by_name = defaultdict(list)
        for f in self.files:
            self.by_name[S.base(f).lower()].append(f)
        self._text = full._text  # share the read cache


class PartFacts(S.Facts):
    """Facts for one part; dead code comes from the whole-repo graph, filtered to the part."""

    def __init__(self, r: ScopedRepo, full_dead: dict):
        super().__init__(r)
        self._full_dead = full_dead or {}
        # shared files stay visible for config, pipelines and docs, but their code is not the part's code
        inside = lambda p: any(p == x or p.startswith(x + "/") for x in r.part_roots)
        self.sources = [x for x in self.sources if inside(x)]
        self.tests = [x for x in self.tests if inside(x)]
        self.langs = S.Counter(S.LANG_OF[S.ext_of(x)] for x in self.sources + self.tests)
        self.dominant = self.langs.most_common(1)[0][0] if self.langs else None

    @property
    def deep(self):
        if self._deep is None:
            d = D.analyse(self.r, self, S.is_test, S.COVERAGE_PATHS)
            fd = self._full_dead
            if fd.get("analysed"):
                inside = lambda p: any(p == r or p.startswith(r + "/") for r in self.r.part_roots)
                dead = [(x, n) for x, n in fd.get("dead_files", []) if inside(x)]
                unused = [(x, n) for x, n in fd.get("unused_exports", []) if inside(x)]
                d["dead"].update(
                    analysed=True, dead_files=dead, dead_count=len(dead), dead_lines=sum(n for _, n in dead),
                    unused_exports=unused, unused_exports_count=len(unused),
                    test_only_files=[x for x in fd.get("test_only_files", []) if inside(x if isinstance(x, str) else x[0])],
                    unused_deps=fd.get("unused_deps", []), capped=fd.get("dead_count", 0) > len(fd.get("dead_files", [])))
            self._deep = d
        return self._deep


# ── workspace ─────────────────────────────────────────────────────────────────────────

class Workspace:
    """One repository: a whole-repo scan, its parts, and part scans on demand (cached)."""

    def __init__(self, path, by: str = "context", custom=None, coverage=None):
        t0 = time.time()
        self.root = Path(path).expanduser().resolve()
        if not self.root.is_dir():
            raise ValueError(f"not a folder: {path}")
        S.COVERAGE_PATHS[:] = list(coverage or [])
        self.repo = S.Repo(self.root)
        self.facts = S.Facts(self.repo)
        self.full = S.assess(self.root, repo=self.repo, facts=self.facts)
        self.parts = parse_custom(custom) if custom else discover(self.repo, self.facts, by)
        # no projects found means folder parts, whatever was asked for: say so
        self.by = "custom" if custom else next((e["kind"] for e in self.parts.values()), by)
        self.results = {}
        self.seconds = round(time.time() - t0, 1)

    def part(self, part_id: str):
        """Resolve a part id; a folder path that isn't a known part becomes a one-off part."""
        if part_id in self.parts:
            return part_id, self.parts[part_id]
        key = part_id.strip().strip("/")
        if key in ("", ".", "(repo)", "repo"):
            return "(repo)", None
        hit = [k for k, e in self.parts.items() if e["roots"] == [key] or k.lower() == key.lower()]
        if hit:
            return hit[0], self.parts[hit[0]]
        if (self.root / key).is_dir() and (self.root / key).resolve().is_relative_to(self.root):
            return key, {"roots": [key], "kind": "folder", "projects": []}
        raise KeyError(f"unknown part '{part_id}'. Known parts: {', '.join(list(self.parts)[:20])}")

    def shared_blockers(self):
        """Repo-wide blockers: they block the whole repo and every scanned part heading for the
        same level. Fix them once, at repo level, instead of once per team."""
        nxt = self.full["level"]["next"]
        group = [r for k, r in self.results.items() if k in self.parts and r["level"]["next"] == nxt]
        if not nxt or len(group) < 2:
            return []
        common = set.intersection(*[{b["check"] for b in r["level"]["blockers"]} for r in group])
        return sorted(common & {b["check"] for b in self.full["level"]["blockers"]})

    def scan(self, part_id: str):
        pid, spec = self.part(part_id)
        if spec is None:
            return pid, self.full
        if pid not in self.results:
            r = ScopedRepo(self.repo, pid, spec["roots"])
            f = PartFacts(r, (self.full.get("deep") or {}).get("dead"))
            res = S.assess(self.root, repo=r, facts=f)
            res["part"] = {"id": pid, "roots": spec["roots"], "kind": spec["kind"], "projects": spec.get("projects", [])}
            self.results[pid] = res
        return pid, self.results[pid]


# ── compact views for the agent and the page ──────────────────────────────────────────

def score_event(pid: str, res: dict) -> dict:
    """What the page needs to draw one row of the readiness map."""
    lv = res["level"]
    return {
        "type": "score", "part": pid, "roots": (res.get("part") or {}).get("roots", ["."]),
        "level": lv["reached"], "label": lv["label"], "next": lv["next"],
        "blockers": [b["check"] for b in lv["blockers"]],
        "scores": res["scores"], "stages": {s["id"]: s["score"] for s in res["stages"]},
        "flags": {"high": sum(1 for x in res["flags"] if x["severity"] == "high"),
                  "medium": sum(1 for x in res["flags"] if x["severity"] == "medium")},
        "files": {"source": res["repo"]["source_files"], "test": res["repo"]["test_files"]},
    }


def parts_text(ws: Workspace) -> str:
    rows = [f"Repository {ws.root.name} · {ws.full['repo']['source_files']} source files · "
            f"{', '.join(ws.full['repo']['stack']) or 'stack unknown'} · whole-repo level {ws.full['level']['reached']} "
            f"(overall {ws.full['scores']['overall']}, foundation {ws.full['scores']['foundation']}, agentic {ws.full['scores']['agentic']})",
            f"{len(ws.parts)} parts by {ws.by}:"]
    for k, e in ws.parts.items():
        proj = f" · projects: {', '.join(e['projects'][:6])}" if e.get("projects") else ""
        rows.append(f"- {k}: {', '.join(e['roots'][:6])}{' …' if len(e['roots']) > 6 else ''} · {e.get('code_files', '?')} code files{proj}")
    return "\n".join(rows)


def _num(x):
    return "n/a" if x is None else str(x)


def summary_text(pid: str, res: dict) -> str:
    """The scan of one part in ~30 lines: enough to judge, small enough for a prompt."""
    lv, sc, m = res["level"], res["scores"], res["repo"]
    roots = ", ".join((res.get("part") or {}).get("roots", ["(whole repository)"]))
    out = [f"PART {pid} ({roots}) · {m['source_files']} source files, {m['test_files']} test files · "
           f"{', '.join(k for k, _ in m['languages'][:3]) or 'no code'}",
           f"LEVEL {lv['reached']} {lv['label']} · {lv['verdict']}",
           f"SCORES overall {_num(sc['overall'])} · foundation {_num(sc['foundation'])} · agentic {_num(sc['agentic'])}",
           "STAGES " + " · ".join(f"{s['id']} {_num(s['score'])}" for s in res["stages"])]
    if lv["next"]:
        reqs = next((q for lid, _, _, q in S.LEVELS if lid == lv["next"]), [])
        high = {x["id"] for x in res["flags"] if x["severity"] == "high"}
        cells = []
        for key, thr, need in reqs:
            if key.startswith("!"):
                cells.append(f"no {key[1:]} flag ({'met' if key[1:] not in high else 'NOT met'})")
            else:
                best = max(((res["checks"][k]["score"] or 0), k) for k in key.split("|"))
                cells.append(f"{key} ≥ {thr} (now {best[0]}: {'met' if best[0] >= thr else 'NOT met'})")
        out.append(f"{lv['next']} NEEDS " + " · ".join(cells))
        out.append(f"BLOCKERS to {lv['next']} ({lv['next_label']}):")
        for b in lv["blockers"]:
            sc_ = "" if b.get("score") is None else f" score {b['score']}"
            out.append(f"  - {b['check']} {b['title']} — needs: {b['need']}{sc_} · fix: {b['fix']} · task {b['task']}")
    out.append("CHECKS " + " ".join(f"{cid}:{c['status']}" + ("" if c["score"] is None else f"({c['score']})")
                                    for cid, c in res["checks"].items()))
    out.append("TOP MOVES")
    for i, mv in enumerate(res["top_moves"][:5], 1):
        out.append(f"  {i}. {mv['check']} {mv['title']} — {S.clip(mv['finding'], 160)} · task {mv['task']}"
                   + (f" · unblocks {mv['unblocks']}" if mv.get("unblocks") else ""))
    if res["flags"]:
        out.append("ACCESS FLAGS")
        for fx in res["flags"]:
            out.append(f"  - {fx['id']} [{fx['severity']}] {fx['title']}: {S.clip(fx['finding'], 160)}")
    else:
        out.append("ACCESS FLAGS none")
    out.append("Scores, levels and statuses above are final. Use get_check or deep_dive for evidence.")
    return "\n".join(out)


def check_text(res: dict, check_id: str) -> str:
    cid = check_id.strip().upper()
    if cid in ("FLAGS", "A", "ACCESS"):
        if not res["flags"]:
            return "No access flags."
        return "\n\n".join(f"{x['id']} [{x['severity']}] {x['title']} · task {x['task']}\n{x['finding']}\nFix: {x['fix']}\n"
                           + "\n".join("  " + redact(e) for e in x["evidence"][:10]) for x in res["flags"])
    c = res["checks"].get(cid)
    if not c:
        return f"unknown check '{check_id}'. Checks: {', '.join(res['checks'])}, or FLAGS"
    ev = "\n".join("  " + redact(str(e)) for e in c["evidence"][:12]) or "  (no evidence listed)"
    return (f"{cid} {c['title']} · {c['stage']} · {c['lens']} · weight {c['weight']}\n"
            f"status {c['status']} · score {_num(c['score'])}\n"
            f"finding: {c['finding']}\nevidence:\n{ev}\n"
            f"why it matters: {c['why']}\nfix: {c['fix']}\ntask {c['task']} · taught in {c['session']}")


def deep_text(res: dict, panel: str) -> str:
    deep = res.get("deep") or {}
    panel = panel.strip().lower()
    alias = {"dead": "dead", "deadcode": "dead", "tests": "tests", "coverage": "coverage", "ddd": "ddd",
             "architecture": "ddd", "layers": "ddd", "bdd": "bdd", "gherkin": "bdd", "behaviour": "bdd",
             "language": "language"}
    key = alias.get(panel)
    if not key or key not in deep:
        return f"unknown panel '{panel}'. Panels: dead, tests, coverage, ddd, bdd, language"
    data = deep[key]

    def trim(v):
        if isinstance(v, list):
            return [trim(x) for x in v[:10]] + ([f"… {len(v) - 10} more"] if len(v) > 10 else [])
        if isinstance(v, dict):
            return {k: trim(x) for k, x in v.items() if not k.startswith("_")}
        return v
    return json.dumps(trim(data), ensure_ascii=False, indent=None)[:9000]


def read_text(ws: Workspace, path: str, start: int = 1, count: int = 120) -> str:
    rel = path.strip().lstrip("/")
    p = (ws.root / rel).resolve()
    if not p.is_relative_to(ws.root):
        return "refused: path is outside the repository"
    rel = p.relative_to(ws.root).as_posix()
    if SECRET_FILE_RX.search(rel):
        return "refused: secret-bearing file type (.env, keys, keystores); the scan reports these as flags"
    if not p.is_file():
        near = [f for f in ws.repo.files if f.endswith("/" + S.base(rel))][:5]
        return f"not a file: {rel}" + (f". Did you mean: {', '.join(near)}" if near else "")
    text = ws.repo.read(rel, cache=False)
    if not text:
        return f"{rel}: binary, empty or larger than {S.TEXT_LIMIT // 1024} KB"
    lines = text.splitlines()
    start = max(1, int(start or 1))
    count = max(1, min(int(count or 120), 300))
    body = "\n".join(f"{i}: {redact(lines[i - 1])[:240]}" for i in range(start, min(len(lines), start + count - 1) + 1))
    more = f"\n… {len(lines) - (start + count - 1)} more lines" if len(lines) > start + count - 1 else ""
    return f"{rel} ({len(lines)} lines)\n{body}{more}"


def search_text(ws: Workspace, pattern: str, part: str | None = None, limit: int = 40) -> str:
    if len(pattern) > 200:
        return "refused: pattern longer than 200 characters"
    try:
        rx = re.compile(pattern, re.I)
    except re.error as e:
        return f"invalid regular expression: {e}"
    files = ws.repo.files
    if part:
        _, spec = ws.part(part)
        if spec:
            files = [f for f in files if any(f == r or f.startswith(r + "/") for r in spec["roots"])]
    hits, scanned, t0 = [], 0, time.time()
    for f in files:
        if S.ext_of(f) in S.BINARY_EXT or S.base(f).lower() in S.LOCKFILES or SECRET_FILE_RX.search(f) or f.endswith((".map", ".min.js")):
            continue
        scanned += 1
        for i, line in enumerate(ws.repo.read(f).splitlines(), 1):
            if rx.search(line):
                hits.append(f"{f}:{i}: {redact(line.strip())[:160]}")
                if len(hits) >= limit:
                    break
        if len(hits) >= limit or time.time() - t0 > 4:
            break
    head = f"{len(hits)} hit{'s' if len(hits) != 1 else ''} in {scanned} files" + (" (stopped at the limit)" if len(hits) >= limit else "")
    return head + ("\n" + "\n".join(hits) if hits else "")


# ── command line ──────────────────────────────────────────────────────────────────────

def _cell(v):
    return "  –" if v is None else f"{v:>3}"


def main(argv=None):
    ap = argparse.ArgumentParser(description="ADLC readiness per part of a codebase.")
    ap.add_argument("repo")
    ap.add_argument("--by", choices=["context", "project", "folder"], default="context")
    ap.add_argument("--part", action="append", help="custom part: 'name: path, path' or a folder (repeatable)")
    ap.add_argument("--coverage", action="append", default=[])
    ap.add_argument("--json", action="store_true", help="print the full results as JSON")
    a = ap.parse_args(argv)
    ws = Workspace(a.repo, a.by, a.part, a.coverage)
    rows = [("(repo)", ws.full)] + [ws.scan(k) for k in ws.parts]
    if a.json:
        print(json.dumps({k: {x: v for x, v in r.items() if x != "deep"} for k, r in rows}, default=str, indent=1))
        return
    stages = [s[0] for s in S.STAGES]
    w = max(len(k) for k, _ in rows)
    print(f"{'part'.ljust(w)}  lvl  all fnd agt  " + " ".join(s[:4].rjust(4) for s in stages) + "  flags")
    for k, r in rows:
        st = {s["id"]: s["score"] for s in r["stages"]}
        hi = sum(1 for x in r["flags"] if x["severity"] == "high")
        print(f"{k.ljust(w)}  {r['level']['reached']:>3}  {_cell(r['scores']['overall'])} {_cell(r['scores']['foundation'])} "
              f"{_cell(r['scores']['agentic'])}  " + " ".join(f" {_cell(st[s])}" for s in stages) + ("   high:" + str(hi) if hi else ""))


if __name__ == "__main__":
    main()
