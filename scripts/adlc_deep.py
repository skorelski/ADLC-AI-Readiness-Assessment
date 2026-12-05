"""
adlc_deep.py: the codebase deep dive behind adlc_scan.py.

Four static analyses. No build, no network, standard library only:

  dead code      import graphs (TS/JS, Python), files nothing reaches, exports nothing uses,
                 commented-out code, declared dependencies nothing imports
  test coverage  coverage reports already on disk (lcov, Istanbul, Cobertura, JaCoCo, Kover,
                 Clover), file-level test pairing, untested hotspots (churn without a test),
                 skipped tests
  architecture   bounded contexts and layers (Nx tags, folders, packages), layer direction,
                 domain purity, cross-context coupling, ubiquitous language
  behaviour      Gherkin: features, scenarios, bound and unbound steps, unused step
                 definitions, business versus UI language, and a capability map

Everything here is a candidate with evidence, never a verdict. Dynamic loading, DI by string
and reflection can hide a real use: confirm before deleting.
"""
from __future__ import annotations

import json
import os
import posixpath
import re
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict

LIMIT_FILES = 40000
JS_EXT = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
RES_EXT = [".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte", ".astro"]
JVM_EXT = (".java", ".kt")

# Layering. Defaults follow the blueweb-ddd skill (domain imports nothing outside domain;
# application → domain; infrastructure → domain, application; ui → application) plus the
# Nx library types (feature, ui, data-access, util, api). Change it here if your table differs.
LAYER_OF = {
    "domain": "domain", "domains": "domain", "model": "domain", "models": "domain",
    "entities": "domain", "entity": "domain",
    "application": "application", "usecases": "application", "use-cases": "application",
    "usecase": "application", "ports": "application", "port": "application",
    "infrastructure": "infrastructure", "infra": "infrastructure", "adapters": "infrastructure",
    "adapter": "infrastructure", "persistence": "infrastructure",
    "data-access": "data-access", "feature": "feature",
    "ui": "ui", "presentation": "ui", "util": "util", "utils": "util", "shell": "shell",
}
# Folder names that are layers in Java/Kotlin/Python/C#/Go back ends, but mean something else
# in a TypeScript front end (interfaces/ holds types, web/ is often an app).
BACKEND_LAYER_OF = {"interfaces": "interface", "web": "interface", "rest": "interface",
                    "controller": "interface", "controllers": "interface", "api": "api"}
BACKEND_EXT = (".java", ".kt", ".py", ".cs", ".go", ".scala")
TAG_TYPE = {"state": "data-access", "data": "data-access", "store": "data-access", "types": "util", "model": "domain",
            "models": "domain", "domain-logic": "domain", "utils": "util", "app": "shell", "e2e": None}
INFRA_SEG = {"database", "db", "persistence", "network", "remote", "local", "dto", "dtos", "datastore", "data", "api"}
TECH_SEG = {"database", "db", "data", "network", "datastore", "designsystem", "analytics", "notifications", "sync",
            "navigation", "testing", "platform", "storage", "cache", "logging", "remote", "local", "jpa", "jdbc", "hibernate", "messaging", "jms", "kafka", "http", "persistence", "routing", "sampledata",
            "config", "configuration", "impl", "dto", "dtos", "mapper", "mappers", "repository", "repositories",
            "service", "services", "facade", "facades", "helpers", "helper", "events", "event", "handler", "handlers",
            "scheduling", "security", "auth", "lib", "src", "store", "state", "components", "pages", "graphql"}
VENDOR_RX = re.compile(r"(^|/)(static|public|assets|vendor|wwwroot|third[-_]party|thirdparty|external)/|\.min\.js$", re.I)
LAYER_PREFIX = [("feature-", "feature"), ("ui-", "ui"), ("data-access-", "data-access"),
                ("util-", "util"), ("domain-", "domain"), ("api-", "api")]
ALLOWED = {
    "domain": {"domain", "util"},
    "application": {"application", "domain", "util"},
    "infrastructure": {"infrastructure", "application", "domain", "util", "api"},
    "data-access": {"data-access", "domain", "util", "api"},
    "ui": {"ui", "application", "domain", "util"},
    "feature": {"feature", "ui", "application", "data-access", "domain", "util", "api"},
    "interface": {"interface", "application", "domain", "util"},
    "api": {"api", "application", "domain", "util"},
    "util": {"util"},
}
GENERIC_SEG = {"libs", "lib", "src", "source", "sources", "packages", "modules", "module", "main",
               "java", "kotlin", "scala", "swift", "app", "apps", "com", "org", "net", "nl", "fr",
               "io", "internal", "pkg", "cmd", "code", "impl", "projects", "test", "tests", "shared",
               "common", "core", "kernel", "base", "generic"}
SHARED_CTX = {"shared", "common", "core", "util", "utils", "kernel", "shared-kernel", "sharedkernel"}
FRAMEWORK = {
    "js": re.compile(r"^(@angular/|@nestjs/|express$|koa$|fastify$|axios$|@ngrx/|typeorm$|mongoose$|"
                     r"@apollo/|apollo-angular|graphql-request|react$|react-dom|vue$|next/|@prisma/|pg$|"
                     r"mysql|redis|ioredis|aws-sdk|@aws-sdk/|@azure/|firebase)"),
    "jvm": re.compile(r"^(org\.springframework|jakarta\.(persistence|ws|servlet)|javax\.(persistence|ws|servlet)|"
                      r"com\.fasterxml\.jackson|android\.|androidx\.|retrofit2|okhttp3|io\.micronaut|io\.quarkus|"
                      r"org\.hibernate|software\.amazon|com\.azure)"),
    "py": re.compile(r"^(django|flask|fastapi|sqlalchemy|requests|boto3|celery)\b"),
    "swift": re.compile(r"^(UIKit|SwiftUI|Alamofire|CoreData|Combine)$"),
}

# ── per-file extraction ───────────────────────────────────────────────────────────────

JS_SPEC_RX = [
    re.compile(r"""\bfrom\s*['"]([^'"\n]+)['"]"""),
    re.compile(r"""(?:^|[;\s])import\s*['"]([^'"\n]+)['"]""", re.M),
    re.compile(r"""\bimport\s*\(\s*['"`]([^'"`\n]+)['"`]\s*\)"""),
    re.compile(r"""\brequire\s*\(\s*['"]([^'"\n]+)['"]\s*\)"""),
    re.compile(r"""\bnew\s+URL\s*\(\s*['"]([^'"\n]+)['"]\s*,\s*import\.meta\.url"""),
    re.compile(r"""\b(?:jest|vi)\.mock\s*\(\s*['"]([^'"\n]+)['"]"""),
]
EXPORT_DECL_RX = re.compile(
    r"^[ \t]*export[ \t]+(?:declare[ \t]+)?(?:default[ \t]+)?(?:abstract[ \t]+)?(?:async[ \t]+)?"
    r"(?:class|function\*?|const|let|var|interface|type|enum|namespace)[ \t]+([A-Za-z_$][\w$]*)", re.M)
EXPORT_LIST_RX = re.compile(r"^[ \t]*export[ \t]*(?:type[ \t]*)?\{([^}]*)\}[ \t]*;?[ \t]*$", re.M)
TOKEN_RX = re.compile(r"[A-Za-z_$][\w$]*")
PY_FROM_RX = re.compile(r"^[ \t]*from[ \t]+(\.*)([\w.]*)[ \t]+import[ \t]+\(?([^)\n#]+)", re.M)
PY_IMPORT_RX = re.compile(r"^[ \t]*import[ \t]+([\w.]+(?:[ \t]*,[ \t]*[\w.]+)*)", re.M)
PY_STR_RX = re.compile(r"""['"]([a-z_]\w*(?:\.[a-z_]\w*)+)['"]""")
JVM_PKG_RX = re.compile(r"^\s*package\s+([\w.]+)", re.M)
JVM_IMPORT_RX = re.compile(r"^\s*import\s+(?:static\s+)?([\w.]+?)(\.\*)?\s*;?\s*$", re.M)
SWIFT_IMPORT_RX = re.compile(r"^\s*import\s+(\w+)", re.M)
TACTICAL_RX = re.compile(r"\b(?:class|interface|record|struct|object|enum)\s+[A-Z]\w*?"
                         r"(Entity|ValueObject|AggregateRoot|Aggregate|Repository|Factory|DomainEvent|"
                         r"Policy|Specification|UseCase|Command|Query)\b")
IDENT_RX = re.compile(r"[A-Za-z][A-Za-z0-9_]{2,}")
CAMEL_RX = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+")
LOGIC_RX = re.compile(r"\bfunction\b|=>|\bclass\b|\bif\s*\(|\bfor\s*\(|\bswitch\s*\(|^\s*def\s|\bfun\s|\bfunc\s", re.M)
SKIP_TEST_RX = re.compile(r"\b(?:xit|xdescribe|xtest)\s*\(|\b(?:it|test|describe)\.(?:skip|todo)\s*\(|@Disabled\b|"
                          r"@Ignore\b|@pytest\.mark\.(?:skip|xfail)|\bunittest\.skip|\bt\.Skip\(|XCTSkip")
GEN_HEADER_RX = re.compile(r"GENERATED CODE|@generated|auto-?generated|do not (edit|modify)|Code generated by|"
                           r"This file (was|is) (automatically )?generated|generated by [\w.-]+", re.I)
SFC_EXT = (".vue", ".svelte", ".astro", ".mdx")
CODEY_END = re.compile(r"(;|\{|\}|\)|\]|,)\s*$")
CODEY_START = re.compile(r"^(if|for|while|return|const|let|var|function|import|export|public|private|protected|"
                         r"class|def|val|fun|func|else|switch|case|try|catch|throw|new|await|async|from|elif|"
                         r"print|self\.|this\.)\b")
NOT_CODE = ("TODO", "FIXME", "NOTE", "eslint", "prettier", "@ts-", "istanbul", "noinspection", "type:",
            "pylint", "noqa", "region", "endregion", "#region", "language:", "c8 ", "tslint", "jshint")

STEPDEF_RX = [
    ("js", re.compile(r"""\b(?:Given|When|Then|And|But|defineStep|Step)\s*\(\s*(['"`])((?:\\.|(?!\1).)*?)\1""")),
    ("jsre", re.compile(r"""\b(?:Given|When|Then|And|But|defineStep|Step)\s*\(\s*/((?:\\/|[^/\n])+)/[gimsuy]*""")),
    ("jvm", re.compile(r"""@(?:Given|When|Then|And|But|Gegeven|Als|Dan|En|Soit|Quand|Alors)\s*\(\s*"((?:\\.|[^"\\])*)"\s*\)""")),
    ("py", re.compile(r"""@(?:given|when|then|step)\s*\(\s*(?:parsers\.(\w+)\s*\(\s*)?[rRuUbB]*(['"])((?:\\.|(?!\2).)*?)\2""")),
    ("cs", re.compile(r"""\[(?:Given|When|Then|StepDefinition)\s*\(\s*@?"((?:""|[^"])*)"\s*\)\]""")),
]


def _ext(p):
    n = p.rsplit("/", 1)[-1].lower()
    if n.endswith(".d.ts"):
        return ".d.ts"
    i = n.rfind(".")
    return n[i:] if i > 0 else ""


def _base(p):
    return p.rsplit("/", 1)[-1]


def _dir(p):
    return p.rsplit("/", 1)[0] if "/" in p else ""


def _load_json(text):
    try:
        return json.loads(text)
    except ValueError:
        t = re.sub(r'("(?:\\.|[^"\\])*")|/\*.*?\*/|//[^\n]*', lambda m: m.group(1) or "", text, flags=re.S)
        try:
            return json.loads(re.sub(r",(\s*[}\]])", r"\1", t))
        except ValueError:
            return None


def _codey(body):
    if body.startswith(NOT_CODE) or len(body) < 3:
        return False
    if CODEY_END.search(body) and re.search(r"[=(){};]", body):
        return True
    return bool(CODEY_START.match(body) and re.search(r"[=({;:]", body))


def commented_code_blocks(text, marker):
    blocks, cur, start = [], 0, 0
    for i, ln in enumerate(text.splitlines(), 1):
        s = ln.strip()
        if s.startswith(marker) and not s.startswith(marker + "/") and not s.startswith("#!"):
            if _codey(s[len(marker):].strip()):
                if not cur:
                    start = i
                cur += 1
                continue
        if cur >= 3:
            blocks.append((start, cur))
        cur = 0
    if cur >= 3:
        blocks.append((start, cur))
    return blocks


def split_words(ident):
    out = []
    for part in re.split(r"[_\-$]+", ident):
        out += [w.lower() for w in CAMEL_RX.findall(part) if len(w) >= 3]
    return out


def file_pass(r, files, is_test):
    """Read each source file once and keep only what the analyses need."""
    recs, code_words, code_joined = {}, set(), set()
    stepdefs = []
    for x in files[:LIMIT_FILES]:
        e = _ext(x)
        t = r.read(x, 1_000_000, cache=False)
        if not t:
            continue
        rec = {"lines": t.count("\n") + 1, "test": is_test(x), "generated": bool(GEN_HEADER_RX.search(t[:600]))}
        if e in SFC_EXT:
            rec.update(specs=[s for rx in JS_SPEC_RX for s in rx.findall(t)], sfc=True, cc=[], deprecated=0, logic=False, tactical=[])
            recs[x] = rec
            continue
        marker = "#" if e in (".py", ".rb") else "//"
        rec["cc"] = commented_code_blocks(t, marker)
        rec["deprecated"] = len(re.findall(r"@deprecated\b|@Deprecated\b", t))
        rec["logic"] = bool(LOGIC_RX.search(t))
        if rec["test"]:
            rec["skipped"] = len(SKIP_TEST_RX.findall(t))
        rec["tactical"] = TACTICAL_RX.findall(t)
        if e in JS_EXT:
            specs = []
            for rx in JS_SPEC_RX:
                specs += rx.findall(t)
            rec["specs"] = specs
            exports = EXPORT_DECL_RX.findall(t)
            for grp in EXPORT_LIST_RX.findall(t):
                for item in grp.split(","):
                    item = item.strip().replace("type ", "")
                    if item:
                        exports.append(item.split(" as ")[-1].strip())
            rec["exports"] = [n for n in exports if n and n != "default"]
            rec["tokens"] = set(TOKEN_RX.findall(t))
        elif e == ".py":
            imps = []
            for dots, mod, names in PY_FROM_RX.findall(t):
                imps.append((len(dots), mod, [n.strip().split(" as ")[0] for n in names.split(",") if n.strip()]))
            for grp in PY_IMPORT_RX.findall(t):
                for mod in grp.split(","):
                    imps.append((0, mod.strip(), []))
            rec["py"] = imps
            rec["pystr"] = PY_STR_RX.findall(t)[:200]
            rec["main"] = "__name__" in t and "__main__" in t
        elif e in JVM_EXT:
            m = JVM_PKG_RX.search(t)
            rec["pkg"] = m.group(1) if m else ""
            rec["jimports"] = [(a, bool(b)) for a, b in JVM_IMPORT_RX.findall(t)]
        elif e == ".swift":
            rec["simports"] = SWIFT_IMPORT_RX.findall(t)
        for ident in set(IDENT_RX.findall(t)):
            code_joined.add(ident.lower().replace("_", ""))
            code_words.update(split_words(ident))
        if re.search(r"\b(Given|When|Then|given|when|then|Gegeven|Soit)\b", t):
            for kind, rx in STEPDEF_RX:
                for m in rx.finditer(t):
                    if kind == "js":
                        pat, regex = m.group(2), False
                    elif kind == "jsre":
                        pat, regex = m.group(1), True
                    elif kind == "jvm":
                        pat = m.group(1).replace("\\\\", "\\").replace('\\"', '"')
                        regex = pat.startswith("^") or pat.endswith("$")
                    elif kind == "py":
                        pat, regex = m.group(3), m.group(1) == "re"
                    else:
                        pat = m.group(1).replace('""', '"')
                        regex = True
                    stepdefs.append({"file": x, "line": t.count("\n", 0, m.start()) + 1, "pattern": pat, "regex": regex})
        recs[x] = rec
    return recs, code_words, code_joined, stepdefs


# ── JS/TS module resolution ───────────────────────────────────────────────────────────

def pkg_name(spec):
    if spec.startswith("@"):
        return "/".join(spec.split("/")[:2])
    return spec.split("/")[0]


class JsResolver:
    def __init__(self, r):
        self.fs = r.fileset
        self.alias, self.base_dirs, self.pkgs = [], [], {}
        for tc in sorted(x for x in r.files if re.match(r"^tsconfig[^/]*\.json$", x)) + \
                [x for x in r.files if x.count("/") <= 2 and _base(x) == "tsconfig.base.json" and "/" in x]:
            j = _load_json(r.read(tc)) or {}
            co = j.get("compilerOptions") or {}
            base = posixpath.normpath(posixpath.join(_dir(tc), co.get("baseUrl", "."))) if isinstance(co, dict) else ""
            base = "" if base == "." else base
            if isinstance(co, dict) and co.get("baseUrl"):
                self.base_dirs.append(base)
            for key, targets in ((co.get("paths") or {}) if isinstance(co, dict) else {}).items():
                if isinstance(targets, list):
                    self.alias.append((key, targets, base))
        for pj in r.files:
            if _base(pj) == "package.json" and "/" in pj:
                j = _load_json(r.read(pj)) or {}
                if isinstance(j, dict) and isinstance(j.get("name"), str):
                    self.pkgs[j["name"]] = (_dir(pj), j)

    def file(self, p):
        p = posixpath.normpath(p)
        if p.startswith("..") or p in (".", ""):
            return None
        if p in self.fs and p.endswith(JS_EXT + (".vue", ".svelte", ".astro")):
            return p
        stem = re.sub(r"\.(js|mjs|cjs|jsx)$", "", p)
        for e in RES_EXT:
            if stem + e in self.fs:
                return stem + e
        for e in RES_EXT:
            if p + "/index" + e in self.fs:
                return p + "/index" + e
        if re.search(r"(^|/)(lib|dist|build|out)/", p):   # a build-output path: look for the source
            return self.file(re.sub(r"(^|/)(lib|dist|build|out)/", r"\1src/", p, count=1))
        return None

    def resolve(self, frm, spec):
        """Returns (internal file or None, external package name or None)."""
        if spec.startswith("."):
            return self.file(posixpath.join(_dir(frm), spec)), None
        if spec.startswith("/"):
            return self.file(spec.lstrip("/")), None
        for key, targets, base in self.alias:
            star = None
            if "*" in key:
                pre, suf = key.split("*", 1)
                if spec.startswith(pre) and spec.endswith(suf) and len(spec) >= len(pre) + len(suf):
                    star = spec[len(pre):len(spec) - len(suf)]
                else:
                    continue
            elif spec != key:
                if spec.startswith(key + "/"):        # a deep import through an alias: @scope/lib/src/lib/x
                    for t in targets:
                        root = re.sub(r"/(src/)?(lib/)?index\.[cm]?[jt]sx?$", "", posixpath.normpath(posixpath.join(base, t)))
                        f = self.file(posixpath.join(root, spec[len(key) + 1:]))
                        if f:
                            return f, None
                continue
            for t in targets:
                f = self.file(posixpath.join(base, t.replace("*", star or "")))
                if f:
                    return f, None
        name = pkg_name(spec)
        if name in self.pkgs:
            d, j = self.pkgs[name]
            sub = spec[len(name):].lstrip("/")
            cands = [posixpath.join(d, sub), posixpath.join(d, "src", sub)] if sub else []
            for fld in ("source", "module", "main", "types"):
                if isinstance(j.get(fld), str):
                    cands.append(posixpath.join(d, j[fld]))
            cands += [posixpath.join(d, "src/index"), posixpath.join(d, "index"), posixpath.join(d, "src/main")]
            for c in cands:
                f = self.file(c) or self.file(re.sub(r"^((?:.*/)?)(dist|lib|build)/", r"\1src/", c))
                if f:
                    return f, None
            return None, None
        for b in self.base_dirs:
            f = self.file(posixpath.join(b, spec))
            if f:
                return f, None
        return None, name


QUOTED_FILE_RX = re.compile(r"""["'`]((?:\{projectRoot\}/|\{workspaceRoot\}/|<rootDir>/|\.{0,2}/)?[\w@.{}/-]+\.(?:[cm]?[jt]sx?|py|vue|svelte))["'`]""")
BARE_FILE_RX = re.compile(r"(?:^|[\s:=,\[(])((?:\./)?[\w@.-]+(?:/[\w@.-]+)+\.(?:[cm]?[jt]sx?|py))\b", re.M)


def config_refs(r, files, projects):
    """Files named in config (angular.json, project.json, package.json, bundler and test configs, HTML)."""
    out = set()
    for cf in files:
        t = r.read(cf)
        proot = projects.get(_dir(cf), _dir(cf))
        for s in set(QUOTED_FILE_RX.findall(t)) | set(BARE_FILE_RX.findall(t)):
            s2 = s.replace("{projectRoot}", proot).replace("{workspaceRoot}/", "").replace("<rootDir>", _dir(cf) or ".")
            cands = [posixpath.join(_dir(cf), s2), s2.lstrip("./"), posixpath.join("src", s2.lstrip("./"))]
            cands += [re.sub(r"(^|/)(dist|lib|build|out)/", r"\1src/", c, count=1) for c in cands]
            for c in cands:
                c = posixpath.normpath(c)
                hit = c if c in r.fileset else next((re.sub(r"\.[cm]?js$", e, c) for e in (".ts", ".tsx", ".mts")
                                                    if re.sub(r"\.[cm]?js$", e, c) in r.fileset), None)
                if hit:
                    out.add(hit)
                    break
    return out


def reach(graph, roots):
    seen, stack = set(roots), list(roots)
    while stack:
        n = stack.pop()
        for m in graph.get(n, ()):
            if m not in seen:
                seen.add(m)
                stack.append(m)
    return seen


# ── analyses ──────────────────────────────────────────────────────────────────────────

def projects_of(r):
    """Nx/Angular/Gradle/Maven/workspace project roots → (name, tags, type)."""
    projs = {}
    for pj in r.files:
        b = _base(pj)
        if b == "project.json":
            j = _load_json(r.read(pj)) or {}
            if isinstance(j, dict):
                projs[_dir(pj)] = {"name": j.get("name") or _base(_dir(pj)), "tags": [t for t in j.get("tags") or [] if isinstance(t, str)],
                                   "type": j.get("projectType", "")}
    if "angular.json" in r.fileset:
        j = _load_json(r.read("angular.json")) or {}
        for name, p in ((j.get("projects") or {}) if isinstance(j, dict) else {}).items():
            if isinstance(p, dict) and isinstance(p.get("root"), str):
                projs.setdefault(p["root"].strip("/"), {"name": name, "tags": [], "type": p.get("projectType", "")})
    if "nx.json" in r.fileset:
        j = _load_json(r.read("nx.json")) or {}
        named = {v["name"]: k for k, v in projs.items()}
        for name, p in ((j.get("projects") or {}) if isinstance(j, dict) else {}).items():
            if isinstance(p, dict) and name in named:
                projs[named[name]]["tags"] += [t for t in p.get("tags") or [] if isinstance(t, str)]
    for pj in r.files:
        if _base(pj) in ("build.gradle", "build.gradle.kts", "pom.xml") and "/" in pj:
            app = bool(re.search(r"android[._-]application", r.read(pj)))
            projs.setdefault(_dir(pj), {"name": _base(_dir(pj)), "tags": [], "type": "application" if app else ""})
        if _base(pj) == "package.json" and "/" in pj:
            projs.setdefault(_dir(pj), {"name": _base(_dir(pj)), "tags": [], "type": ""})
    projs.pop("", None)
    return projs


def project_of(path, roots_sorted):
    for root in roots_sorted:
        if path.startswith(root + "/"):
            return root
    return None


def module_of(path, roots_sorted):
    p = project_of(path, roots_sorted)
    if p:
        return p
    segs = path.split("/")
    if len(segs) > 2 and segs[0] in ("src", "lib", "libs", "apps", "packages", "modules"):
        return "/".join(segs[:2])
    return segs[0] if len(segs) > 1 else "(root)"


def analyse_graph(r, f, recs, projects):
    """Build the internal import graph for TS/JS, Python and JVM files."""
    js = [x for x in recs if x.endswith(JS_EXT + SFC_EXT)]
    py = [x for x in recs if x.endswith(".py")]
    jvm = [x for x in recs if x.endswith(JVM_EXT)]
    graph, ext_imports = defaultdict(set), defaultdict(set)
    res = JsResolver(r) if js else None
    for x in js:
        for spec in recs[x].get("specs", []):
            to, ext = res.resolve(x, spec)
            if to and to != x:
                graph[x].add(to)
            elif ext:
                ext_imports[x].add(spec)
    if py:
        idx = defaultdict(list)
        for x in py:
            parts = x[:-3].split("/")
            if parts[-1] == "__init__":
                parts = parts[:-1]
            for k in range(1, len(parts) + 1):
                idx[".".join(parts[-k:])].append(x)
        pick = lambda key: min(idx[key], key=len) if key in idx else None

        def rel_target(x, dots, mod):
            base_parts = _dir(x).split("/") if _dir(x) else []
            if dots > 1:
                base_parts = base_parts[:len(base_parts) - (dots - 1)]
            p = "/".join(base_parts + ([m for m in mod.split(".") if m] if mod else []))
            for c in (p + ".py", p + "/__init__.py"):
                c = c.lstrip("/")
                if c in r.fileset:
                    return c, p
            return None, p
        for x in py:
            rec = recs[x]
            for dots, mod, names in rec.get("py", []):
                if dots:
                    t, p = rel_target(x, dots, mod)
                    if t and t != x:
                        graph[x].add(t)
                    for n in names:
                        c = (p + "/" + n + ".py").lstrip("/")
                        if c in r.fileset:
                            graph[x].add(c)
                    continue
                t = pick(mod)
                if t and t != x:
                    graph[x].add(t)
                    for n in names:
                        sub = pick(mod + "." + n)
                        if sub and sub != x:
                            graph[x].add(sub)
                elif mod:
                    ext_imports[x].add(mod)
            for s in rec.get("pystr", []):
                t = pick(s) or pick(s.rsplit(".", 1)[0])
                if t and t != x:
                    graph[x].add(t)
    if jvm:
        fq = {}
        for x in jvm:
            stem = _base(x).rsplit(".", 1)[0]
            pkg = recs[x].get("pkg", "")
            fq[(pkg + "." if pkg else "") + stem] = x
        for x in jvm:
            for name, wild in recs[x].get("jimports", []):
                t = None if wild else (fq.get(name) or fq.get(name.rsplit(".", 1)[0]))
                if t and t != x:
                    graph[x].add(t)
                elif not t:
                    ext_imports[x].add(name)
    return graph, ext_imports, res


def analyse_dead(r, f, recs, graph, ext_imports, projects, stepdef_files=frozenset()):
    out = {"analysed": False}
    js = [x for x in recs if x.endswith(JS_EXT)]
    py = [x for x in recs if x.endswith(".py")]
    if not (js or py):
        out["reason"] = "Import-graph analysis covers TypeScript/JavaScript and Python; this repo's main language isn't one of them."
    cfg_prod = [x for x in r.files if re.search(r"(^|/)(angular\.json|workspace\.json|project\.json|package\.json|"
                                                r"(webpack|vite|rollup|esbuild|tsup|next|nuxt|astro|svelte)\.config\.[cm]?[jt]s)$", x)]
    cfg_prod += [x for x in r.files if x.endswith(".html") and not TESTISH.search(x)][:500]
    cfg_prod += [x for x in r.files if re.search(r"(^|/)(pyproject\.toml|setup\.cfg|setup\.py|procfile|dockerfile[^/]*|makefile|justfile)$", x, re.I)]
    cfg_prod += [x for x in r.files if re.search(r"\.(json|jsonc|ya?ml|toml)$", x) and _base(x).lower() not in
                 ("package-lock.json", "pnpm-lock.yaml", "yarn.lock", "composer.lock") and not TESTISH.search(x)][:3000]
    cfg_test = [x for x in r.files if re.search(r"(^|/)(jest|karma|vitest|playwright|cypress|wdio|protractor)[^/]*\.(config\.)?[cm]?[jt]s(on)?$", x)]
    prod_roots = config_refs(r, cfg_prod, {k: k for k in projects}) & set(recs)
    test_roots = config_refs(r, cfg_test, {k: k for k in projects}) & set(recs)
    deps_text = " ".join(f.root_pkg.get(k, "") and json.dumps(f.root_pkg.get(k)) for k in ("dependencies", "devDependencies")).lower()
    route_dirs = []
    if '"next"' in deps_text:
        route_dirs += [r"(^|/)pages/", r"(^|/)app/"]
    if '"nuxt"' in deps_text:
        route_dirs += [r"(^|/)pages/", r"(^|/)server/"]
    if "@remix-run" in deps_text:
        route_dirs += [r"(^|/)app/routes/"]
    if "@sveltejs/kit" in deps_text:
        route_dirs += [r"(^|/)src/routes/"]
    pkg_dirs = {_dir(x) for x in r.files if _base(x) == "package.json"}
    # Cucumber loads support code under a features/ folder by glob, not by import
    bdd_roots = {x.split("/features/")[0] + "/features/" if "/features/" in x else (_dir(x) + "/" if _dir(x) else "")
                 for x in r.files if x.endswith(".feature")}
    bdd_roots = {b.lstrip("/") for b in bdd_roots}
    for x in recs:
        rec, b = recs[x], _base(x).lower()
        stem = re.sub(r"\.[^.]+$", "", b)
        if rec.get("sfc") and x.endswith((".astro", ".mdx")):
            prod_roots.add(x)
            continue
        if rec["test"] or ".stories." in b or TESTISH.search(x) or any(b_ and x.startswith(b_) for b_ in bdd_roots) \
                or x in stepdef_files or re.match(r"(test-setup|setup-?tests?|jest\.setup|vitest\.setup)\.", b):
            test_roots.add(x)
            continue
        if (stem in ("main", "main.server", "server", "bootstrap", "cli", "entry", "entry.client", "entry.server", "__main__",
                     "manage", "wsgi", "asgi", "app", "setup", "noxfile", "tasks", "fabfile", "conftest")
                or stem.endswith(".worker") or rec.get("main")
                or re.search(r"(^|/)(scripts|tools|bin|tasks|migrations)/", x)
                or (stem == "index" and (_dir(x) in pkg_dirs or _dir(_dir(x)) in pkg_dirs and _base(_dir(x)) == "src"))
                or any(re.search(rd, x) for rd in route_dirs)):
            prod_roots.add(x)
    js_py = [x for x in recs if (x.endswith(JS_EXT) or x.endswith(".py")) and not recs[x].get("sfc")]
    if len(js_py) < 30 and len(js_py) < 0.2 * max(1, sum(1 for x in recs if not recs[x]["test"])):
        js_py = []
    roots_jp = {x for x in prod_roots if x in set(js_py)}
    if js_py and not roots_jp:
        out["reason"] = "No entry points found (main.ts, project.json, package.json main …), so unreachable files can't be judged."
    elif js_py:
        out["analysed"] = True
        rp = reach(graph, prod_roots)
        rt = reach(graph, test_roots)
        dead, test_only = [], []
        for x in js_py:
            rec = recs[x]
            if rec["test"] or rec.get("generated") or x in rp or x in test_roots or _base(x) == "__init__.py" or x.endswith(".d.ts"):
                continue
            (test_only if x in rt else dead).append(x)
        out["dead_count"], out["test_only_count"] = len(dead), len(test_only)
        out["dead_files"] = [(x, recs[x]["lines"]) for x in sorted(dead, key=lambda x: -recs[x]["lines"])[:200]]
        out["dead_lines"] = sum(recs[x]["lines"] for x in dead)
        out["test_only_files"] = [(x, recs[x]["lines"]) for x in sorted(test_only, key=lambda x: -recs[x]["lines"])[:100]]
        out["checked_files"] = sum(1 for x in js_py if not recs[x]["test"])
        out["entry_points"] = len(roots_jp)
        # unused exports (name-based, conservative)
        prod_df, test_df = Counter(), Counter()
        for x in recs:
            toks = recs[x].get("tokens")
            if toks:
                (test_df if recs[x]["test"] or x in test_roots else prod_df).update(toks)
        unused, test_only_exp = [], 0
        deadset = set(dead)
        for x in recs:
            rec = recs[x]
            if not rec.get("exports") or rec["test"] or rec.get("generated") or x in deadset or x in prod_roots or x in test_roots \
                    or _base(x).startswith("index."):
                continue
            for name in set(rec["exports"]):
                if prod_df[name] - 1 > 0:
                    continue
                if test_df[name] > 0:
                    test_only_exp += 1
                else:
                    unused.append((x, name))
        out["unused_exports_count"] = len(unused)
        out["unused_exports"] = sorted(unused)[:200]
        out["test_only_exports"] = test_only_exp
        out["exports_checked"] = sum(len(set(recs[x].get("exports", []))) for x in recs if not recs[x]["test"])
    # commented-out code, deprecated
    cc = [(x, s, n) for x in recs for s, n in recs[x]["cc"] if not recs[x]["test"]]
    out["commented_blocks_count"] = len(cc)
    out["commented_blocks"] = sorted(cc, key=lambda c: -c[2])[:100]
    out["commented_lines"] = sum(c[2] for c in cc)
    out["source_lines"] = sum(recs[x]["lines"] for x in recs if not recs[x]["test"])
    out["deprecated"] = sum(recs[x]["deprecated"] for x in recs)
    # unused npm dependencies
    declared = {}
    for pj in [x for x in r.files if _base(x) == "package.json"]:
        j = _load_json(r.read(pj)) or {}
        for d in ((j.get("dependencies") or {}) if isinstance(j, dict) else {}):
            declared.setdefault(d, pj)
    if declared and js:
        used = {pkg_name(s) for x in ext_imports for s in ext_imports[x]}
        cfg_text = "\n".join(r.read(x) for x in cfg_prod + cfg_test if not x.endswith(".html") and _base(x) != "package.json")
        for pj in [x for x in r.files if _base(x) == "package.json"]:
            j = _load_json(r.read(pj)) or {}
            if isinstance(j, dict):     # everything except the dependency lists themselves
                cfg_text += "\n" + json.dumps({k: v for k, v in j.items() if "ependencies" not in k})
        cfg_text += "\n".join(r.read(x) for x in r.files if re.search(r"(^|/)(\.babelrc|babel\.config\.[cm]?js|postcss\.config\.[cm]?js|tailwind\.config\.[cm]?[jt]s|\.eslintrc[^/]*|eslint\.config\.[cm]?[jt]s|\.storybook/.+)$", x))
        allow = {"tslib", "zone.js", "@angular/compiler", "@angular/platform-browser-dynamic", "core-js",
                 "regenerator-runtime", "reflect-metadata", "typescript", "@angular/localize", "@angular/animations"}
        out["unused_deps"] = sorted(d for d, src in declared.items()
                                    if d not in used and d not in allow and not d.startswith("@types/")
                                    and f'"{d}' not in cfg_text and f"'{d}" not in cfg_text and f" {d} " not in cfg_text)
        out["deps_checked"] = len(declared)
    # tooling
    m = f.manifest_text()
    tsc = "\n".join(r.read(x) for x in r.files if re.match(r"^tsconfig[^/]*\.json$", x)).lower()
    strong = [n for n, ok in (("knip", "knip" in m or r.match(r"(^|/)\.?knip\.(jsonc?|config\.[cm]?[jt]s)$")),
                              ("ts-prune", "ts-prune" in m), ("ts-unused-exports", "ts-unused-exports" in m),
                              ("unimported", '"unimported"' in m), ("depcheck", "depcheck" in m),
                              ("vulture", "vulture" in m), ("periphery", r.match(r"(^|/)\.periphery\.ya?ml$")),
                              ("staticcheck", "staticcheck" in m or "honnef.co/go/tools" in m)) if ok]
    weak = [n for n, ok in (("noUnusedLocals", '"nounusedlocals": true' in tsc), ("detekt", "detekt" in m),
                            ("eslint unused-imports", "unused-imports" in m)) if ok]
    out["tools"] = strong
    out["weak_tools"] = weak
    return out


TESTISH = re.compile(r"(^|/)(e2e|cypress|playwright|[\w-]+-e2e|__tests__|tests?|test-\w+|spec|testing|mocks?|__mocks__|fixtures?|stories)/", re.I)
REPORT_NAMES = re.compile(r"^(lcov\.info|[\w.-]*\.lcov|coverage-final\.json|coverage-summary\.json|cobertura[\w.-]*\.xml|"
                          r"coverage\.xml|jacoco[\w.-]*\.xml|clover\.xml|report\.xml)$", re.I)


def find_reports(r, extra):
    found = []
    for x in r.files:
        if REPORT_NAMES.match(_base(x)) and not (_base(x).lower() == "report.xml" and "kover" not in x.lower()):
            found.append(str(r.root / x))
    for d in getattr(r, "pruned", []):
        n = 0
        for dp, dns, fns in os.walk(r.root / d):
            dns[:] = [z for z in dns if z not in ("node_modules", ".git")]
            if dp.count(os.sep) - str(r.root).count(os.sep) > 8:
                dns[:] = []
            for fn in fns:
                n += 1
                if REPORT_NAMES.match(fn) and not (fn.lower() == "report.xml" and "kover" not in dp.lower()):
                    found.append(os.path.join(dp, fn))
            if n > 20000:
                break
    for e in extra or []:
        if os.path.isdir(e):
            for dp, dns, fns in os.walk(e):
                dns[:] = [z for z in dns if z not in ("node_modules", ".git")]
                found += [os.path.join(dp, fn) for fn in fns if REPORT_NAMES.match(fn)]
        elif os.path.isfile(e):
            found.append(e)
    seen, out = set(), []
    for p in found:
        rp = os.path.realpath(p)
        if rp not in seen:
            seen.add(rp)
            out.append(p)
    return out


def _map_path(r, by_base, p):
    p = p.replace("\\", "/")
    root = str(r.root).replace("\\", "/") + "/"
    if p.startswith(root):
        p = p[len(root):]
    if p in r.fileset:
        return p
    cands = by_base.get(_base(p), [])
    if len(cands) == 1:
        return cands[0]
    segs = p.split("/")
    for k in range(len(segs), 0, -1):
        suf = "/".join(segs[-k:])
        hit = [c for c in cands if c == suf or c.endswith("/" + suf)]
        if len(hit) == 1:
            return hit[0]
    return None


def parse_reports(r, paths):
    by_base = defaultdict(list)
    for x in r.files:
        by_base[_base(x)].append(x)
    files, totals, branch, used, unmatched = {}, [0, 0], [0, 0], [], 0

    def add(path, found, hit):
        nonlocal unmatched
        rp = _map_path(r, by_base, path)
        if not rp:
            unmatched += 1
            return
        if rp not in files or files[rp][0] < found:
            files[rp] = (found, hit)
    for p in paths:
        try:
            if os.path.getsize(p) > 150_000_000:
                continue
            name = os.path.basename(p).lower()
            kind = None
            if name.endswith((".info", ".lcov")):
                kind = "lcov"
                cur, lf, lh = None, 0, 0
                with open(p, encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        if line.startswith("SF:"):
                            cur, lf, lh = line[3:].strip(), 0, 0
                        elif line.startswith("LF:"):
                            lf = int(line[3:] or 0)
                        elif line.startswith("LH:"):
                            lh = int(line[3:] or 0)
                        elif line.startswith("BRF:"):
                            branch[0] += int(line[4:] or 0)
                        elif line.startswith("BRH:"):
                            branch[1] += int(line[4:] or 0)
                        elif line.startswith("end_of_record") and cur:
                            add(cur, lf, lh)
            elif name == "coverage-summary.json":
                kind = "istanbul-summary"
                j = json.load(open(p, encoding="utf-8"))
                for k, v in j.items():
                    if k != "total" and isinstance(v, dict) and "lines" in v:
                        add(k, v["lines"].get("total", 0), v["lines"].get("covered", 0))
                if isinstance(j.get("total"), dict) and "branches" in j["total"]:
                    branch[0] += j["total"]["branches"].get("total", 0)
                    branch[1] += j["total"]["branches"].get("covered", 0)
            elif name == "coverage-final.json":
                kind = "istanbul"
                j = json.load(open(p, encoding="utf-8"))
                for k, v in j.items():
                    s = (v or {}).get("s") or {}
                    add(v.get("path", k), len(s), sum(1 for c in s.values() if c))
            elif name.endswith(".xml"):
                root = ET.parse(p).getroot()
                tag = root.tag.lower()
                if tag == "coverage" and root.find(".//packages") is not None or tag == "coverage" and root.get("line-rate"):
                    kind = "cobertura"
                    srcs = [s.text.strip() for s in root.iter("source") if s.text]
                    per = 0
                    for c in root.iter("class"):
                        lines = c.findall("./lines/line")
                        fn = c.get("filename", "")
                        if lines and fn:
                            per += 1
                            path = fn if not srcs else posixpath.join(srcs[0].replace("\\", "/"), fn)
                            add(path if _map_path(r, by_base, path) else fn, len(lines), sum(1 for ln in lines if int(ln.get("hits", "0") or 0) > 0))
                    if not per and root.get("lines-valid"):
                        totals[0] += int(root.get("lines-valid"))
                        totals[1] += int(root.get("lines-covered", 0))
                elif tag == "report":
                    kind = "jacoco"
                    for pkg in root.iter("package"):
                        for sf in pkg.findall("sourcefile"):
                            c = next((c for c in sf.findall("counter") if c.get("type") == "LINE"), None)
                            if c is not None:
                                missed, cov = int(c.get("missed", 0)), int(c.get("covered", 0))
                                add(pkg.get("name", "") + "/" + sf.get("name", ""), missed + cov, cov)
                    bc = next((c for c in root.findall("counter") if c.get("type") == "BRANCH"), None)
                    if bc is not None:
                        branch[0] += int(bc.get("missed", 0)) + int(bc.get("covered", 0))
                        branch[1] += int(bc.get("covered", 0))
                elif tag == "coverage" and root.find("project") is not None:
                    kind = "clover"
                    for fe in root.iter("file"):
                        mt = fe.find("metrics")
                        if mt is not None:
                            add(fe.get("path") or fe.get("name", ""), int(mt.get("statements", 0)), int(mt.get("coveredstatements", 0)))
            if kind:
                used.append((p, kind))
        except (OSError, ValueError, ET.ParseError, KeyError, TypeError, AttributeError):
            continue
    found = sum(v[0] for v in files.values()) or totals[0]
    hit = sum(v[1] for v in files.values()) or totals[1]
    newest = 0
    for p, _ in used:
        try:
            newest = max(newest, os.path.getmtime(p))
        except OSError:
            pass
    return {"reports": [(os.path.relpath(p, r.root) if p.startswith(str(r.root)) else p, k) for p, k in used],
            "line_pct": round(100 * hit / found, 1) if found else None, "lines_found": found, "lines_hit": hit,
            "branch_pct": round(100 * branch[1] / branch[0], 1) if branch[0] else None,
            "files": files, "unmatched": unmatched, "report_mtime": newest}


NO_TEST_NEEDED = re.compile(r"(^|/)(index\.[cm]?[jt]sx?|[\w.-]+\.module\.ts|[\w.-]+\.routes?\.ts|[\w.-]+-routing\.module\.ts|"
                            r"[\w.-]+\.(model|models|interface|interfaces|types|type|enum|enums|constants?|const|"
                            r"tokens?|providers?|config|environment(\.\w+)?)\.ts|environment[\w.]*\.ts|main\.ts|polyfills\.ts|"
                            r"__init__\.py|package-info\.java|[\w]*Application\.(java|kt)|BuildConfig\.\w+)$", re.I)


def test_stem(path):
    b = _base(path).lower()
    b = re.sub(r"\.(d\.ts|[a-z]+)$", "", b)
    b = re.sub(r"\.(spec|test|e2e-spec|cy|it|unit|integration)$", "", b)
    b = re.sub(r"(_tests?|tests?|it|spec)$", "", b) if not b.startswith("test_") else b[5:]
    return b.strip("._-")


def analyse_tests(r, f, recs, cov, projects):
    roots_sorted = sorted(projects, key=len, reverse=True)
    stems = Counter(test_stem(x) for x in recs if recs[x]["test"])
    need = [x for x in recs if not recs[x]["test"] and recs[x]["logic"] and recs[x]["lines"] >= 8 and not recs[x].get("generated")
            and not NO_TEST_NEEDED.search(x) and not TESTISH.search(x) and not x.endswith((".d.ts", ".rs"))]
    paired = {x for x in need if re.sub(r"\.[^.]+$", "", _base(x).lower()) in stems}
    mods = defaultdict(lambda: {"need": 0, "paired": 0, "found": 0, "hit": 0, "lines": 0})
    for x in need:
        m = mods[module_of(x, roots_sorted)]
        m["need"] += 1
        m["paired"] += x in paired
        m["lines"] += recs[x]["lines"]
    for x, (fnd, hit) in (cov.get("files") or {}).items():
        m = mods[module_of(x, roots_sorted)]
        m["found"] += fnd
        m["hit"] += hit
    churn = Counter()
    if r.has_git:
        log = r.git("log", "--since=180.days", "-n", "3000", "--name-only", "--relative", "--pretty=format:", "--", ".") or ""
        churn.update(line.strip() for line in log.splitlines() if line.strip())
    cfiles = cov.get("files") or {}
    hot = []
    for x in need:
        c = churn.get(x, 0)
        pc = (100 * cfiles[x][1] / cfiles[x][0]) if x in cfiles and cfiles[x][0] else None
        untested = (pc is not None and pc < 50) or (pc is None and x not in paired)
        if c >= 2 and untested:
            hot.append((x, c, None if pc is None else round(pc)))
    hot.sort(key=lambda h: (-h[1], h[0]))
    low = sorted(((x, v[0], round(100 * v[1] / v[0])) for x, v in cfiles.items() if v[0] >= 40 and v[1] / v[0] < 0.5),
                 key=lambda t: -(t[1] * (100 - t[2])))
    skipped = sum(recs[x].get("skipped", 0) for x in recs if recs[x]["test"])
    skipped_files = sorted(((x, recs[x]["skipped"]) for x in recs if recs[x].get("skipped")), key=lambda t: -t[1])
    return {"need": len(need), "paired": len(paired), "pair_pct": round(100 * len(paired) / len(need)) if need else None,
            "unpaired_largest": sorted((x for x in need if x not in paired), key=lambda x: -recs[x]["lines"])[:10],
            "modules": sorted(([k, v["need"], round(100 * v["paired"] / v["need"]) if v["need"] else None,
                                round(100 * v["hit"] / v["found"]) if v["found"] else None, v["lines"]] for k, v in mods.items() if v["need"] or v["found"]),
                              key=lambda m: -m[4])[:25],
            "hotspots": hot[:12], "hotspot_count": len(hot), "churn_files": len(churn), "low_covered": low[:10],
            "skipped": skipped, "skipped_files": skipped_files[:6]}


def _layer(seg, backend=False):
    s = seg.lower()
    if s in LAYER_OF:
        return LAYER_OF[s]
    if backend and s in BACKEND_LAYER_OF:
        return BACKEND_LAYER_OF[s]
    for pre, lay in LAYER_PREFIX:
        if s.startswith(pre):
            return lay
    return None


def analyse_ddd(r, f, recs, graph, ext_imports, projects):
    roots_sorted = sorted(projects, key=len, reverse=True)
    tag_ctx, tag_layer = {}, {}
    for root, p in projects.items():
        for t in p["tags"]:
            k, _, v = t.partition(":")
            if k in ("domain", "scope", "context", "bc", "ubc") and v and v not in ("shared", "*"):
                tag_ctx[root] = v
            elif k in ("domain", "scope") and v == "shared":
                tag_ctx[root] = "shared"
            if k in ("type", "layer") and v:
                lay = _layer(v) or TAG_TYPE.get(v)
                if lay:
                    tag_layer[root] = lay
        if p.get("type") == "application":
            tag_layer[root] = "shell"
    src = [x for x in recs if not recs[x]["test"] and not TESTISH.search(x)]
    info = {}
    before, after = Counter(), Counter()
    for x in src:
        segs = x.split("/")[:-1]
        be = x.endswith(BACKEND_EXT)
        pr = project_of(x, roots_sorted)
        hits = [i for i, s in enumerate(segs) if _layer(s, be)]
        idx = hits[-1] if hits else None          # the deepest layer folder wins
        lay = _layer(segs[idx], be) if idx is not None else (tag_layer.get(pr) if pr else None)
        if pr and tag_layer.get(pr) == "shell":
            lay, idx = "shell", None                # an application wires everything together
        elif idx is not None and segs[idx].lower() in ("model", "models", "entities", "entity") and \
                any(s.lower() in INFRA_SEG for s in segs[:idx]):
            lay = "infrastructure"                  # database or API models, not the domain
        skip = lambda s: s.lower() in GENERIC_SEG or s.lower() in TECH_SEG or _layer(s, be)
        b = a = None
        if idx is not None:
            b = next((segs[j].lower() for j in range(idx - 1, -1, -1) if not skip(segs[j])), None)
            a = next((segs[j].lower() for j in range(idx + 1, len(segs)) if not skip(segs[j])), None)
            if b:
                before[b] += 1
            if a:
                after[a] += 1
        info[x] = {"layer": lay, "before": b, "after": a, "proj": pr}
    top_share = before.most_common(1)[0][1] / sum(before.values()) if before else 1.0
    layer_first = len(after) >= 2 and (len(before) < 2 or top_share >= 0.8)
    for x, d in info.items():
        ctx = tag_ctx.get(d["proj"]) if d["proj"] else None
        if not ctx and d["layer"]:
            ctx = d["after"] if layer_first else (d["before"] or d["after"])
        d["ctx"] = ctx
    layered = [x for x in src if info[x]["layer"] and info[x]["layer"] != "shell"]
    consistent = bool(tag_ctx) or (src and len(layered) / len(src) >= 0.15)
    if not consistent:
        for d in info.values():
            d["ctx"] = None
    ctxs = Counter(info[x]["ctx"] for x in src if info[x]["ctx"] and info[x]["ctx"] not in SHARED_CTX)
    ctx_layers = defaultdict(set)
    for x in src:
        if info[x]["ctx"] and info[x]["layer"]:
            ctx_layers[info[x]["ctx"]].add(info[x]["layer"])
    # layer direction and cross-context coupling
    violations, cross, deep, checked = [], Counter(), [], 0
    for a in src:
        ia = info[a]
        barrel = _base(a).startswith("index.")      # a public API re-exports; that's not a dependency
        for b in graph.get(a, ()):
            ib = info.get(b)
            if not ib:
                continue
            if ia["layer"] and ib["layer"] and ia["layer"] in ALLOWED and not barrel:
                checked += 1
                if ib["layer"] not in ALLOWED[ia["layer"]] and ia["layer"] != "shell":
                    violations.append((a, b, ia["layer"], ib["layer"]))
            ca, cb = ia["ctx"], ib["ctx"]
            if ca and cb and ca != cb and ca not in SHARED_CTX and cb not in SHARED_CTX:
                cross[(ca, cb)] += 1
                if a.endswith(JS_EXT) and not _base(b).startswith("index.") and ib["layer"] != "api":
                    deep.append((a, b))
    # domain purity
    impure = []
    for x in src:
        if info[x]["layer"] != "domain" or re.search(r"(\.module|\.providers?|\.routes?)\.ts$|(^|/)index\.[jt]s$|package-info\.java$", x):
            continue
        lang = "js" if x.endswith(JS_EXT) else "py" if x.endswith(".py") else "jvm" if x.endswith(JVM_EXT) else "swift" if x.endswith(".swift") else None
        if not lang:
            continue
        ext = ext_imports.get(x, set()) if lang != "swift" else set(recs[x].get("simports", []))
        if lang == "jvm":
            ext = {n for n, _ in recs[x].get("jimports", [])}
        bad = sorted(e for e in ext if FRAMEWORK[lang].search(e))
        if bad:
            impure.append((x, bad[:3]))
    tactical = Counter(t for x in recs for t in recs[x]["tactical"])
    domain_files = sum(1 for x in src if info[x]["layer"] == "domain")
    enforced = any(re.search(r"enforce-module-boundaries", r.read(x)) and re.search(r"sourceTag['\"]?\s*:\s*['\"](domain|scope|type):", r.read(x))
                   for x in r.match(r"(^|/)(\.eslintrc(\.\w+)?|eslint\.config\.[cm]?[jt]s|tslint\.json)$")[:200])
    return {"contexts": [[c, n, sorted(ctx_layers.get(c, []))] for c, n in ctxs.most_common(30)],
            "layered_pct": round(100 * len(layered) / len(src)) if src else None, "src_files": len(src), "consistent": bool(consistent),
            "layer_counts": Counter(info[x]["layer"] for x in layered).most_common(),
            "structure": "layer-first" if layer_first else "context-first",
            "violations_count": len(violations), "violations": violations[:50], "edges_checked": checked,
            "impure_count": len(impure), "impure": impure[:50], "domain_files": domain_files,
            "cross": cross.most_common(10), "cross_total": sum(cross.values()), "deep_count": len(deep), "deep": deep[:50],
            "tag_contexts": sorted(set(tag_ctx.values())), "enforced": enforced, "tactical": tactical.most_common(),
            "_info": info}


# ── Gherkin ───────────────────────────────────────────────────────────────────────────

GK = {
    "en": dict(feature=["Feature", "Business Need", "Ability"], background=["Background"], rule=["Rule"],
               scenario=["Scenario", "Example"], outline=["Scenario Outline", "Scenario Template"], examples=["Examples", "Scenarios"],
               given=["Given"], when=["When"], then=["Then"], and_=["And"], but=["But"]),
    "nl": dict(feature=["Functionaliteit"], background=["Achtergrond"], rule=["Regel"], scenario=["Scenario", "Voorbeeld"],
               outline=["Abstract Scenario"], examples=["Voorbeelden"], given=["Gegeven", "Stel"], when=["Als", "Wanneer"],
               then=["Dan"], and_=["En"], but=["Maar"]),
    "fr": dict(feature=["Fonctionnalité"], background=["Contexte"], rule=["Règle"], scenario=["Scénario", "Exemple"],
               outline=["Plan du scénario", "Plan du Scénario"], examples=["Exemples"],
               given=["Étant donné que", "Etant donné que", "Étant donné qu'", "Etant donné qu'", "Étant donné", "Etant donné",
                      "Sachant que", "Sachant qu'", "Sachant", "Soit"],
               when=["Lorsqu'", "Lorsque", "Quand"], then=["Alors", "Donc"], and_=["Et que", "Et qu'", "Et"], but=["Mais que", "Mais qu'", "Mais"]),
}
UI_RX = re.compile(r"\b(click|clicks|clicked|press|presses|tap|taps|type|types|typed|enters?|fill(?:s)? in|select(?:s)? .+ from|"
                   r"button|field|dropdown|checkbox|textbox|input box|page|url|navigates?|scrolls?|waits? \d|xpath|css|selector|"
                   r"link|klik|klikt|knop|veld|pagina|clique|bouton|champ)\b|#[\w-]+", re.I)
ROT_TAGS = {"@wip", "@ignore", "@skip", "@pending", "@manual", "@todo", "@disabled", "@broken", "@flaky", "@notimplemented"}
NARRATIVE_RX = re.compile(r"^(as an?|in order to|so that|i want|als|wil ik|zodat|om te|en tant que|je veux|afin de|afin que)\b", re.I)


def parse_feature(text):
    m = re.search(r"^\s*#\s*language:\s*([\w-]+)", text, re.M)
    kw = GK.get((m.group(1) if m else "en")[:2].lower(), GK["en"])
    heads = sorted([(k, w) for k in ("feature", "background", "rule", "scenario", "outline", "examples") for w in kw[k]], key=lambda t: -len(t[1]))
    steps_kw = sorted([(k, w) for k in ("given", "when", "then", "and_", "but") for w in kw[k]], key=lambda t: -len(t[1]))
    feat = {"title": "", "desc": [], "tags": [], "scenarios": [], "rules": [], "bg": []}
    tags, cur, section, in_doc = [], None, None, False
    for raw in text.splitlines():
        s = raw.strip()
        if s.startswith('"""') or s.startswith("```"):
            in_doc = not in_doc
            continue
        if in_doc or not s or s.startswith("#"):
            continue
        if s.startswith("@"):
            tags += [t.lower() for t in re.findall(r"@[^\s@]+", s)]
            continue
        head = next(((k, s[len(w) + 1:].strip()) for k, w in heads if s.startswith(w + ":")), None)
        if head:
            k, rest = head
            if k == "feature":
                feat.update(title=rest, tags=tags)
                section = "fdesc"
            elif k == "rule":
                feat["rules"].append(rest)
                section = "rdesc"
            elif k == "background":
                section = "background"
            elif k in ("scenario", "outline"):
                cur = {"title": rest, "tags": tags, "outline": k == "outline", "steps": [], "rows": 0, "header": None, "first": None}
                feat["scenarios"].append(cur)
                section = "scenario"
            elif k == "examples":
                section = "examples"
                if cur:
                    cur["header"] = None
            tags = []
            continue
        st = next(((k, s[len(w):].strip()) for k, w in steps_kw if s.startswith(w) and (len(s) == len(w) or s[len(w)] in " '" or w.endswith("'"))), None)
        if st is None and s.startswith("* "):
            st = ("and_", s[2:].strip())
        if st and section in ("scenario", "background"):
            (feat["bg"] if section == "background" else cur["steps"]).append(st)
            continue
        if s.startswith("|") and section == "examples" and cur is not None:
            cells = [c.strip() for c in s.strip().strip("|").split("|")]
            if cur["header"] is None:
                cur["header"] = cells
            else:
                cur["rows"] += 1
                if cur["first"] is None and cur["rows"] == 1:
                    cur["first"] = dict(zip(cur["header"], cells))
            continue
        if section == "fdesc":
            feat["desc"].append(s)
    for sc in feat["scenarios"] + [{"steps": feat["bg"]}]:
        last = "given"
        fixed = []
        for k, t in sc["steps"]:
            if k in ("and_", "but"):
                k = last
            last = k
            fixed.append((k, t))
        sc["steps"] = fixed
    return feat


PARAM_RX = {"int": r"-?\d+", "float": r"-?\d*[.,]?\d+", "double": r"-?\d*[.,]?\d+", "bigdecimal": r"-?\d*[.,]?\d+",
            "word": r"\S+", "string": r"(?:\"[^\"]*\"|'[^']*')", "byte": r"-?\d+", "short": r"-?\d+", "long": r"-?\d+",
            "biginteger": r"-?\d+"}


def step_regex(pat, is_regex):
    try:
        if is_regex:
            p = pat.replace("(?<", "(?P<").replace("(?P<=", "(?<=").replace("(?P<!", "(?<!")
            return re.compile(p), False
        out = []
        for part in re.split(r"(\{[^}]*\}|\((?:\\\)|[^)])*\))", pat):
            if not part:
                continue
            if part.startswith("{") and part.endswith("}"):
                out.append(PARAM_RX.get(part[1:-1].split(":")[0].strip().lower(), r".+?"))
            elif part.startswith("(") and part.endswith(")"):
                out.append("(?:" + re.escape(part[1:-1]) + ")?")
            else:
                for w in re.split(r"(\s+)", part):
                    if "/" in w and not w.isspace() and not w.startswith("/") and not w.endswith("/"):
                        out.append("(?:" + "|".join(re.escape(a) for a in w.split("/")) + ")")
                    else:
                        out.append(re.escape(w))
        return re.compile("^" + "".join(out) + "$"), True
    except re.error:
        return None, True


def analyse_bdd(r, f, stepdefs, ddd, projects):
    feats = r.match(r"\.feature$")
    out = {"features": len(feats), "stepdefs": len(stepdefs)}
    if not feats:
        return out
    parsed = []
    for x in feats[:3000]:
        try:
            p = parse_feature(r.read(x))
        except Exception:
            continue
        p["path"] = x
        parsed.append(p)
    scen = [s for p in parsed for s in p["scenarios"]]
    steps = [(k, t, s) for p in parsed for s in p["scenarios"] + [{"steps": p["bg"], "first": None}] for k, t in s["steps"]]
    # binding
    compiled = []
    for d in stepdefs[:3000]:
        rx, full = step_regex(d["pattern"], d["regex"])
        if rx is not None:
            first = re.match(r"[A-Za-z]+", d["pattern"]) if full else None
            compiled.append((rx, full, first.group(0).lower() if first and not re.match(r"[A-Za-z]+[/(]", d["pattern"]) else None, d))
    by_first, generic = defaultdict(list), []
    for c in compiled:
        (by_first[c[2]] if c[2] else generic).append(c)
    used_defs, unbound = set(), Counter()
    bound_occ = 0
    cache = {}
    for k, t, s in steps:
        text = t
        if s.get("first"):
            text = re.sub(r"<([^>]+)>", lambda m: s["first"].get(m.group(1), m.group(0)), t)
        if text not in cache:
            fw = (re.match(r"[A-Za-z]+", text) or [""])[0].lower()
            hit = None
            for rx, full, _, d in by_first.get(fw, []) + generic:
                if (rx.match(text) if full else rx.search(text)):
                    hit = id(d)
                    break
            cache[text] = hit
        if cache[text] is not None:
            bound_occ += 1
            used_defs.add(cache[text])
        else:
            unbound[t] += 1
    out.update(scenarios=len(scen), examples=sum(s["rows"] for s in scen if s["outline"]), steps=len(steps),
               rules=sum(len(p["rules"]) for p in parsed),
               bound_pct=round(100 * bound_occ / len(steps)) if steps and stepdefs else 0 if steps else None,
               unbound=unbound.most_common(10), unbound_distinct=len(unbound),
               unused_defs=[(d["file"], d["line"], d["pattern"]) for _, _, _, d in compiled if id(d) not in used_defs][:10],
               unused_defs_count=sum(1 for _, _, _, d in compiled if id(d) not in used_defs))
    # language and structure
    stexts = [t for _, t, _ in steps]
    ui = sum(1 for t in stexts if UI_RX.search(t))
    rot = [s for p in parsed for s in p["scenarios"] if (set(s["tags"]) | set(p["tags"])) & ROT_TAGS]
    long_ = [s for s in scen if len(s["steps"]) > 10]
    multi_when = 0
    for s in scen:
        kinds = [k for k, _ in s["steps"]]
        groups = [k for i, k in enumerate(kinds) if k == "when" and (i == 0 or kinds[i - 1] != "when")]
        multi_when += len(groups) > 1
    no_then = sum(1 for s in scen if not any(k == "then" for k, _ in s["steps"]))
    with_desc = [p for p in parsed if p["desc"]]
    out.update(ui_pct=round(100 * ui / len(stexts)) if stexts else 0, ui_examples=[t for t in stexts if UI_RX.search(t)][:5],
               rot=len(rot), long=len(long_), multi_when=multi_when, no_then=no_then,
               desc_pct=round(100 * len(with_desc) / len(parsed)) if parsed else 0,
               narrative=sum(1 for p in parsed if any(NARRATIVE_RX.match(d) for d in p["desc"])))
    # capability map, per bounded context
    ctx_names = [c for c, n, _ in ddd["contexts"] if c not in SHARED_CTX]
    caps, covered = [], set()
    for p in parsed:
        segs = [s.lower() for s in re.split(r"[/_.-]", p["path"])]
        tags = [t.lstrip("@").split(":")[-1].split("-")[-1] for t in p["tags"]]
        title_words = set(re.findall(r"[a-z]+", p["title"].lower()))
        ctx = next((c for c in ctx_names if c in segs or c in tags or c in title_words or c in p["path"].lower().split("/")), None)
        if ctx:
            covered.add(ctx)
        n_scen = sum(max(1, s["rows"]) if s["outline"] else 1 for s in p["scenarios"])
        caps.append({"context": ctx or "", "capability": p["title"] or _base(p["path"]), "scenarios": n_scen,
                     "rules": len(p["rules"]), "why": " ".join(d.rstrip(",.") + "," for d in p["desc"][:3]).rstrip(",") if p["desc"] else "", "path": p["path"],
                     "tags": [t for t in p["tags"] if t not in ROT_TAGS][:4]})
    caps.sort(key=lambda c: (c["context"] or "~", c["capability"].lower()))
    out["capabilities"] = caps
    out["contexts_total"] = len(ctx_names)
    out["contexts_covered"] = sorted(covered)
    out["contexts_missing"] = [c for c in ctx_names if c not in covered]
    out["_parsed"] = parsed
    return out


STOP = set("""a an the and or but for with without from into onto that this these those then than when given should
shall will would can could must may might have has had having is are was were be been being do does did not no yes
of to in on at by as it its it's their there they them he she we you your our my me i us all any each every some
more most less least new old one two three first last next same other such only also just very via per after before
while where which who whom whose what why how again once user users system page click button field screen see sees
get gets got set sets use uses used want wants need needs able make makes made show shows shown display displays
displayed enter enters entered select selects selected open opens opened go goes going come comes valid invalid
should correct correctly successfully success successful error errors message messages following given scenario
feature example examples background rule outline data value values list item items number text option options
de het een en van is dat die niet met op voor te zijn wordt worden heeft als dan gegeven wanneer moet kan
le la les des un une et est que qui pour dans avec sur pas alors quand soit""".split())


def analyse_language(r, f, bdd, code_words, code_joined):
    terms, src = [], []
    gl = r.match(r"(glossary|ubiquitous|terminology|begrippen|woordenlijst|domain[-_ ]?(language|terms))[^/]*\.(md|adoc|ya?ml)$")
    for g in gl[:20]:
        t = r.read(g)
        found = []
        found += [m.strip() for m in re.findall(r"^\|\s*\**([^|*\n]{2,40}?)\**\s*\|", t, re.M)]
        found += [m.strip() for m in re.findall(r"^\s*(?:[-*]\s*)?\*\*([^*\n]{2,40})\*\*", t, re.M)]
        found += [m.strip() for m in re.findall(r"^#{2,4}\s+([^\n#]{2,40})$", t, re.M)]
        for term in found:
            low = term.lower().strip(" :")
            if re.fullmatch(r"[-: ]+", low) or low in ("term", "terms", "definition", "begrip", "name", "description", "glossary",
                                                        "meaning", "betekenis", "example", "notes", "synonyms", "avoid"):
                continue
            terms.append(low)
    terms = list(dict.fromkeys(terms))[:80]
    words = Counter()
    for p in (bdd.get("_parsed") or []):
        texts = [p["title"]] + p["rules"] + [s["title"] for s in p["scenarios"]] + [t for s in p["scenarios"] for _, t in s["steps"]]
        for t in texts:
            for w in re.findall(r"[A-Za-zÀ-ÿ]{4,}", re.sub(r"\"[^\"]*\"|'[^']*'|<[^>]+>", " ", t)):
                w = w.lower()
                if w not in STOP:
                    words[w] += 1
    for w in list(words):
        if w.endswith("s") and w[:-1] in words:
            words[w[:-1]] += words.pop(w)
    top = [w for w, n in words.most_common(25) if n >= 2]
    vocab = terms + [w for w in top if w not in terms]
    if not vocab:
        return {"terms": 0}

    def in_code(term):
        ws = [w for w in re.findall(r"[a-zà-ÿ]+", term) if len(w) >= 3]
        if not ws:
            return True
        if "".join(ws) in code_joined:
            return True
        return all(w in code_words or (w.endswith("s") and w[:-1] in code_words) for w in ws)
    found = [t for t in vocab if in_code(t)]
    missing = [t for t in vocab if t not in found]
    return {"terms": len(vocab), "from_glossary": len(terms), "from_gherkin": len(vocab) - len(terms),
            "found": len(found), "pct": round(100 * len(found) / len(vocab)), "missing": missing[:12], "glossaries": gl[:5]}


def analyse(r, f, is_test, coverage_paths=None):
    t0 = time.time()
    files = [x for x in f.sources + f.tests + r.match(r"\.(astro|mdx)$") if not VENDOR_RX.search(x)]
    recs, code_words, code_joined, stepdefs = file_pass(r, files, is_test)
    projects = projects_of(r)
    graph, ext_imports, _ = analyse_graph(r, f, recs, projects)
    dead = analyse_dead(r, f, recs, graph, ext_imports, projects, {d["file"] for d in stepdefs})
    cov = parse_reports(r, find_reports(r, coverage_paths))
    if cov["report_mtime"] and r.has_git:
        head = (r.git("log", "-1", "--format=%ct") or "").strip()
        if head.isdigit():
            cov["report_age_days"] = round((int(head) - cov["report_mtime"]) / 86400)
    tests = analyse_tests(r, f, recs, cov, projects)
    ddd = analyse_ddd(r, f, recs, graph, ext_imports, projects)
    bdd = analyse_bdd(r, f, stepdefs, ddd, projects)
    lang = analyse_language(r, f, bdd, code_words, code_joined)
    cov.pop("files", None)
    ddd.pop("_info", None)
    bdd.pop("_parsed", None)
    return {"dead": dead, "coverage": cov, "tests": tests, "ddd": ddd, "bdd": bdd, "language": lang,
            "truncated": len(files) > LIMIT_FILES, "seconds": round(time.time() - t0, 1)}
