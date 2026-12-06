"""Backend for the ADLC readiness lab.

Two ways to assess a codebase, both over the deterministic ADLC scan (lab_core.py):

  POST /api/scan     the readiness map only: every part scored, no model, no Copilot needed
  POST /api/assess   a Copilot SDK agent with six read-only tools over the same scan. It adds
                     the judgement a script can't make (is the context file true? is the dead
                     code really dead? does the Gherkin say what the product does?)

Run:  python server.py ~/code/blueweb   then open http://127.0.0.1:8000
      (the folder is optional: without it, type the path in the page)

The agent never computes a score: levels and scores come from the scan, the agent explains
them and adds evidence. It gets no shell and no write access: the session only offers the six
tools below, they skip the permission prompt because they are read-only, and the permission
handler rejects anything else. The server binds to localhost and answers only pages served
from localhost (CORS and Host checks), because the tools can read any repo you point them at.
"""

import asyncio
import json
import os
import sys
import threading
import time
from contextlib import asynccontextmanager
from importlib import metadata
from pathlib import Path

import uvicorn
from copilot import CopilotClient, define_tool
from copilot.session import PermissionDecisionUserNotAvailable
from copilot.session_events import AssistantMessageDeltaData
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

import lab_core as L

try:  # documented in copilot/session.py; the module path is generated, so keep a fallback
    from copilot._generated.rpc import PermissionDecisionReject
except ImportError:  # pragma: no cover
    PermissionDecisionReject = None

ROOT = Path(__file__).parent
PORT = int(os.environ.get("PORT", "8000"))
MODEL = os.environ.get("COPILOT_MODEL", "auto")
MODE = os.environ.get("COPILOT_MODE", "coding-agent")       # v2 requires a mode: coding-agent | empty
RUN_TIMEOUT = float(os.environ.get("RUN_TIMEOUT", "900"))    # a readiness map can take 30+ tool calls
ALLOWED_ROOTS = [Path(p).expanduser().resolve() for p in os.environ.get("ADLC_ROOTS", "").split(os.pathsep) if p]
DEFAULT_REPO = os.environ.get("ADLC_REPO", "")                # or: python server.py <repo folder>
HOST = os.environ.get("HOST", "127.0.0.1")                     # the Docker image sets 0.0.0.0; publish it on 127.0.0.1 only
HOSTS = ["127.0.0.1", "localhost"] + [h.strip() for h in os.environ.get("ADLC_HOSTS", "").split(",") if h.strip()]
IN_CONTAINER = os.environ.get("ADLC_CONTAINER") == "1"
# The variables the Copilot runtime reads itself, in its own order of precedence
TOKEN_VAR, TOKEN = next(((k, os.environ[k]) for k in ("COPILOT_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN")
                         if os.environ.get(k, "").strip()), (None, None))
TOKEN_PROBLEM = (f"{TOKEN_VAR} holds a classic token (ghp_), which Copilot ignores. Use a fine-grained personal "
                 "access token owned by your personal account with the Copilot Requests permission."
                 if TOKEN and TOKEN.strip().startswith("ghp_") else None)
ORIGINS = os.environ.get("ADLC_ORIGINS", f"http://127.0.0.1:{PORT},http://localhost:{PORT}").split(",")
TOOL_NAMES = ["list_parts", "scan_part", "get_check", "deep_dive", "read_file", "search_code"]

# One run at a time: the tools read the "current" workspace from this dict.
CURRENT: dict = {"ws": None, "emit": None}
RUN_LOCK = asyncio.Lock()
SCAN_LOCK = threading.Lock()          # scans run in a worker thread; the agent may call tools in parallel
WORKSPACES: dict = {}                 # (repo, by, parts, coverage) → (time, head, Workspace)


# ---------- workspace ----------

def open_workspace(repo: str, by: str, parts: list, coverage: list) -> L.Workspace:
    path = Path(repo).expanduser().resolve()
    if ALLOWED_ROOTS and not any(path == r or path.is_relative_to(r) for r in ALLOWED_ROOTS):
        raise ValueError(f"{path} is outside ADLC_ROOTS")
    if not path.is_dir():
        raise ValueError(f"not a folder on the backend machine: {path}")
    key = (str(path), by, tuple(parts), tuple(coverage))
    with SCAN_LOCK:
        hit = WORKSPACES.get(key)
        if hit:
            t, head, ws = hit
            if time.time() - t < 300 and head == (ws.repo.git("rev-parse", "HEAD") or ""):
                return ws
        ws = L.Workspace(path, by, parts or None, coverage)
        WORKSPACES.clear()            # keep one repo in memory
        WORKSPACES[key] = (time.time(), ws.repo.git("rev-parse", "HEAD") or "", ws)
        return ws


def scan(part: str):
    with SCAN_LOCK:
        return CURRENT["ws"].scan(part)


def why(exc: Exception) -> str:
    return str(exc.args[0]) if exc.args else type(exc).__name__


def emit(event: dict) -> None:
    fn = CURRENT.get("emit")
    if fn:
        fn(event)


def parts_event(ws: L.Workspace) -> dict:
    return {"type": "parts", "repo": ws.root.name, "by": ws.by, "stack": ws.full["repo"]["stack"],
            "whole": L.score_event("(repo)", ws.full),
            "parts": [{"id": k, "roots": e["roots"], "code_files": e.get("code_files"), "projects": e.get("projects", [])[:12]}
                      for k, e in ws.parts.items()]}


def shared_event(ws: L.Workspace) -> dict:
    return {"type": "shared", "blockers": ws.shared_blockers(), "scanned": len([k for k in ws.results if k in ws.parts])}


# ---------- the six read-only tools ----------

class NoParams(BaseModel):
    pass


class PartParams(BaseModel):
    part: str = Field(description="A part id from list_parts, a folder path relative to the repo root, or '(repo)' for the whole repository")


class CheckParams(BaseModel):
    part: str = Field(description="Part id, folder path, or '(repo)'")
    check_id: str = Field(description="A check id such as B1, T2, G1 or D7, or FLAGS for the governed-access flags")


class DeepParams(BaseModel):
    part: str = Field(description="Part id, folder path, or '(repo)'")
    panel: str = Field(description="One of: dead, tests, coverage, ddd, bdd, language")


class ReadParams(BaseModel):
    path: str = Field(description="File path relative to the repository root")
    start_line: int = Field(default=1, ge=1, description="First line to return")
    line_count: int = Field(default=120, ge=1, le=300, description="Number of lines to return (max 300)")


class SearchParams(BaseModel):
    pattern: str = Field(description="Python regular expression, case-insensitive, max 200 characters")
    part: str | None = Field(default=None, description="Limit the search to one part (id or folder); omit for the whole repo")


def tool_event(name: str, args: dict, result: str) -> None:
    emit({"type": "tool", "name": name, "args": args, "result": result})


@define_tool(description="List the parts of the repository (bounded contexts, projects or folders) with their folders and size, plus the whole-repo level", skip_permission=True)
async def list_parts(params: NoParams) -> str:
    ws = CURRENT["ws"]
    emit(parts_event(ws))
    tool_event("list_parts", {}, f"{len(ws.parts)} parts by {ws.by}: " + ", ".join(list(ws.parts)[:8]) + (" …" if len(ws.parts) > 8 else ""))
    return L.parts_text(ws)


@define_tool(description="Run the deterministic ADLC readiness scan on one part: level, blockers to the next level, stage scores, every check's status, top moves and access flags. Scores are final", skip_permission=True)
async def scan_part(params: PartParams) -> str:
    try:
        pid, res = await asyncio.to_thread(scan, params.part)
    except (KeyError, ValueError) as e:
        tool_event("scan_part", {"part": params.part}, why(e))
        return why(e)
    emit(L.score_event(pid, res))
    ws = CURRENT["ws"]
    shared = ws.shared_blockers()
    if pid in ws.parts:
        emit(shared_event(ws))
    lv = res["level"]
    tool_event("scan_part", {"part": pid}, f"{lv['reached']} · overall {res['scores']['overall']} · "
               + (f"blockers to {lv['next']}: {', '.join(b['check'] for b in lv['blockers'])}" if lv["next"] else "top level"))
    text = L.summary_text(pid, res)
    if shared:
        text += f"\nBLOCKERS SHARED by every part scanned so far ({len([k for k in ws.results if k in ws.parts])}): {', '.join(shared)}: fix once, at repo level."
    return text


@define_tool(description="Show one check for one part: score, finding, evidence (file:line), why it matters, the fix and the Autopilot task id. Use check_id FLAGS for the access flags", skip_permission=True)
async def get_check(params: CheckParams) -> str:
    try:
        pid, res = await asyncio.to_thread(scan, params.part)
    except (KeyError, ValueError) as e:
        return why(e)
    out = L.check_text(res, params.check_id)
    tool_event("get_check", {"part": pid, "check_id": params.check_id}, out.split("\n", 2)[1] if "\n" in out else out[:80])
    return out


@define_tool(description="Show the codebase deep dive for one part: dead (unreachable files, unused exports, commented-out code), tests (pairing, hotspots, skipped), coverage, ddd (contexts, layers, violations), bdd (Gherkin features, capabilities, UI language), language (glossary terms in code). Results are candidates, not verdicts", skip_permission=True)
async def deep_dive(params: DeepParams) -> str:
    try:
        pid, res = await asyncio.to_thread(scan, params.part)
    except (KeyError, ValueError) as e:
        return why(e)
    out = L.deep_text(res, params.panel)
    tool_event("deep_dive", {"part": pid, "panel": params.panel}, f"{len(out):,} characters")
    return out


@define_tool(description="Read lines of a text file in the repository, with line numbers. Secrets are redacted; .env and key files are refused", skip_permission=True)
async def read_file(params: ReadParams) -> str:
    out = await asyncio.to_thread(L.read_text, CURRENT["ws"], params.path, params.start_line, params.line_count)
    tool_event("read_file", {"path": params.path, "from": params.start_line}, out.split("\n", 1)[0])
    return out


@define_tool(description="Search the repository (or one part) with a regular expression. Returns up to 40 hits as file:line: text, secrets redacted", skip_permission=True)
async def search_code(params: SearchParams) -> str:
    try:
        out = await asyncio.to_thread(L.search_text, CURRENT["ws"], params.pattern, params.part)
    except (KeyError, ValueError) as e:
        out = why(e)
    tool_event("search_code", {"pattern": params.pattern, **({"part": params.part} if params.part else {})}, out.split("\n", 1)[0])
    return out


TOOLS = [list_parts, scan_part, get_check, deep_dive, read_file, search_code]


def deny_everything_else(request, invocation):
    """Our tools skip the prompt; anything else the runtime asks for is refused."""
    feedback = "The ADLC readiness lab is read-only: use list_parts, scan_part, get_check, deep_dive, read_file or search_code."
    return PermissionDecisionReject(feedback=feedback) if PermissionDecisionReject else PermissionDecisionUserNotAvailable()


# ---------- prompts ----------

INSTRUCTIONS = """You assess how ready the parts of a codebase are for the agentic development lifecycle
(ADLC) of the AF/KLM AI Autopilot programme: where can agents work in the loop (L1), on the
loop behind a draft-PR gate (L2), and what blocks the next level.

Your tools are read-only: list_parts, scan_part, get_check, deep_dive, read_file, search_code.

Rules
- Levels, scores and statuses come from scan_part only. Copy them exactly. Never compute,
  round or adjust a score. If you disagree with one, say so under Judgement, with evidence.
- Every judgement needs evidence: `file:line`, or the tool call and what it returned.
  "Looks fine" is not a finding.
- Dead code and coverage are candidates. Before you call code dead, search for its file name
  and exported names (routes, lazy loading, DI by string) and say what you searched.
- Blockers that every part shares are repo-level work: say "repo-wide" and fix them once.
- Never print a secret. Name the file, the line and the kind of secret only.
- Write for a team lead who decides where agents may work next: short, concrete, no filler.

Reply in Markdown with exactly these sections:
## Summary
Two sentences: the verdict, and the one move that matters most.
## Parts
One heading per part you scanned, most ready first, formatted exactly as:
### [L2] part-id — overall 61 · foundation 70 · agentic 48
(use the part's own level and scores). Under it 1 to 3 bullets: the blocker to the next level
with its check id and task id, and at most one judgement with evidence.
## Judgement
Findings the scan can't make. Each starts with a bold label such as **J1 Context truth** or
**J5 Dead-code spot check**, then the finding and its evidence.
## Next moves
At most three numbered moves. Each names the part (or repo-wide), the check id and the task id."""

SCENARIOS = {
    "map": ("Build the readiness map. Call list_parts, then scan_part for every part, largest first. "
            "Then say which parts agents can work on today and at which level, which blockers every part "
            "shares (repo-wide) and which are specific to one part, and which part is the best pilot for "
            "working on the loop and why. For that pilot, check one concrete claim in its context file "
            "with read_file or search_code (J1)."),
    "deep": ("Assess the part '{focus}' in depth. Call scan_part for it, then do the judgement checks that "
             "apply: J1 context truth (verify three claims from the context file), J2 context gaps (what "
             "would a new agent not find), J4 critical code (auth, payment, personal data, pricing paths vs "
             "the critical-code rule), J5 dead-code spot check (the three largest unreachable files: search "
             "for each), J6 capability map (Gherkin features vs what the code and README say the part does). "
             "Use get_check and deep_dive for evidence. Say which checks you skipped and why."),
    "l2": ("Plan the path to the next level for the part '{focus}'. Call scan_part for it and for one other "
           "part (from list_parts) so you can tell repo-wide blockers from part-specific ones. For every "
           "blocker call get_check. Then order the work: repo-wide first, each step with its check id, task "
           "id, effort (S, M or L) and the evidence that will show it is done. Put the plan under Next moves "
           "(you may use up to five moves here) and the reasoning under Judgement."),
    "access": ("Audit governed access. Call list_parts and scan_part for every part, then get_check with "
               "check_id FLAGS for every part that has flags. Report committed secrets (file, line and kind, "
               "never the value), MCP servers with inline credentials, and auto-approve or bypass settings. "
               "Say which flags block L2 and what to fix first. Under Judgement, check one flagged location "
               "with read_file to see whether it is real or test data."),
}


class AssessRequest(BaseModel):
    scenario: str = "map"
    repo: str = Field(max_length=1000)
    by: str = Field(default="context", pattern="^(context|project|folder)$")
    parts: list[str] = Field(default_factory=list, max_length=60)
    coverage: list[str] = Field(default_factory=list, max_length=10)
    focus: str = ""
    question: str = Field(default="", max_length=4000)


def build_prompt(req: AssessRequest) -> str:
    if req.scenario in SCENARIOS:
        task = SCENARIOS[req.scenario].format(focus=req.focus or "the largest part from list_parts")
    else:
        task = (req.question or "How ready is this codebase for agents?") + \
               "\nAnswer with the tools: start with list_parts, scan the parts the question is about, cite evidence."
    if req.question and req.scenario in SCENARIOS:
        task += f"\nThe user adds: {req.question}"
    return f"Repository: {Path(req.repo).expanduser().name}\n\n{task}"


def sse(event: dict) -> str:
    return f"data: {json.dumps(event, default=str)}\n\n"


# ---------- app ----------

@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.client, app.state.copilot_error = None, None
    try:
        github = {"token": TOKEN.strip()} if TOKEN and not TOKEN_PROBLEM else None
        client = CopilotClient(mode=MODE, github=github)
        await client.start()
        app.state.client = client
    except Exception as exc:  # the scan-only endpoints still work without Copilot
        app.state.copilot_error = f"{type(exc).__name__}: {exc}"
    try:
        yield
    finally:
        if app.state.client:
            await app.state.client.stop()


app = FastAPI(lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=HOSTS)
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in ORIGINS if o.strip()],
                   allow_methods=["GET", "POST"], allow_headers=["Content-Type"])


@app.get("/")
async def index():
    return FileResponse(ROOT / "index.html")


@app.get("/api/health")
async def health():
    try:
        sdk = metadata.version("microsoft-copilot-sdk")
    except metadata.PackageNotFoundError:
        sdk = None
    signed_in, login, error = False, None, app.state.copilot_error
    if app.state.client is not None:
        try:
            auth = await asyncio.wait_for(app.state.client.get_auth_status(), 5)
            signed_in, login = bool(auth.is_authenticated), auth.login
            if not signed_in:
                error = auth.status_message or "Copilot CLI is not signed in"
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
    if not signed_in:
        if TOKEN_PROBLEM:
            error = TOKEN_PROBLEM
        elif IN_CONTAINER and not TOKEN:
            error = "no token: set COPILOT_GITHUB_TOKEN when you start the container"
    repo_path = Path(DEFAULT_REPO).expanduser().resolve() if DEFAULT_REPO else None
    return {"ok": True, "model": MODEL, "sdk": sdk, "rubric": L.S.RUBRIC_VERSION,
            "repo": str(repo_path) if repo_path and repo_path.is_dir() else None,
            "roots": [str(r) for r in ALLOWED_ROOTS if r.is_dir()], "container": IN_CONTAINER,
            "copilot": signed_in, "login": login, "copilot_error": error}


class PartsRequest(BaseModel):
    repo: str = Field(max_length=1000)
    by: str = Field(default="context", pattern="^(context|project|folder)$")
    parts: list[str] = Field(default_factory=list, max_length=60)
    coverage: list[str] = Field(default_factory=list, max_length=10)


@app.post("/api/parts")
async def parts(req: PartsRequest):
    try:
        ws = await asyncio.to_thread(open_workspace, req.repo, req.by, req.parts, req.coverage)
    except ValueError as e:
        return JSONResponse({"error": why(e)}, status_code=400)
    return parts_event(ws)


@app.post("/api/scan")
async def scan_all(req: PartsRequest):
    """The readiness map without a model: deterministic, same input, same output."""
    async def stream():
        async with RUN_LOCK:
            try:
                ws = await asyncio.to_thread(open_workspace, req.repo, req.by, req.parts, req.coverage)
                CURRENT["ws"] = ws
                yield sse(parts_event(ws))
                for pid in ws.parts:
                    _, res = await asyncio.to_thread(scan, pid)
                    yield sse(L.score_event(pid, res))
                yield sse(shared_event(ws))
                yield sse({"type": "done"})
            except Exception as exc:
                yield sse({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/assess")
async def assess(req: AssessRequest):
    async def stream():
        if app.state.client is None:
            yield sse({"type": "error", "message": "The Copilot runtime did not start on the backend"
                       + (f" ({app.state.copilot_error})" if app.state.copilot_error else "")
                       + ". Use Scan only, or authenticate the Copilot CLI and restart the server."})
            return
        try:
            auth = await asyncio.wait_for(app.state.client.get_auth_status(), 5)
            if not auth.is_authenticated:
                yield sse({"type": "error", "message": "The Copilot CLI on the backend is not signed in "
                           f"({auth.status_message or 'not authenticated'}). Sign in and restart the server, or use Scan only."})
                return
        except Exception:
            pass  # let the session report its own error
        async with RUN_LOCK:
            loop = asyncio.get_running_loop()
            queue: asyncio.Queue = asyncio.Queue()

            def push(event: dict) -> None:
                loop.call_soon_threadsafe(queue.put_nowait, event)

            task = session = None
            try:
                CURRENT["ws"] = await asyncio.to_thread(open_workspace, req.repo, req.by, req.parts, req.coverage)
                CURRENT["emit"] = push

                def on_event(event) -> None:
                    if isinstance(event.data, AssistantMessageDeltaData):
                        push({"type": "delta", "text": event.data.delta_content})

                session = await app.state.client.create_session(
                    model=MODEL,
                    system_message={"mode": "append", "content": INSTRUCTIONS},
                    permissions={"on_request": deny_everything_else},
                    tools={"definitions": TOOLS, "available_tools": TOOL_NAMES},  # no shell, no file edits
                    events={"streaming": True, "on_event": on_event},
                )
                task = asyncio.create_task(session.send_and_wait(build_prompt(req), timeout=RUN_TIMEOUT))
                task.add_done_callback(
                    lambda t: push({"type": "error", "message": str(t.exception())})
                    if not t.cancelled() and t.exception()
                    else push({"type": "done"})
                )
                while True:
                    event = await queue.get()
                    yield sse(event)
                    if event["type"] in ("done", "error"):
                        break
            except Exception as exc:  # surface SDK, scan and startup errors to the page
                yield sse({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
            finally:
                if task and not task.done():
                    task.cancel()
                if session:
                    await session.disconnect()
                CURRENT["emit"] = None

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


if __name__ == "__main__":
    if len(sys.argv) > 1:
        DEFAULT_REPO = sys.argv[1]
        if not Path(DEFAULT_REPO).expanduser().is_dir():
            sys.exit(f"not a folder: {DEFAULT_REPO}")
    if IN_CONTAINER and DEFAULT_REPO and not Path(DEFAULT_REPO).is_dir():
        print(f"No repository mounted at {DEFAULT_REPO}: mount one with -v <folder>:{DEFAULT_REPO}:ro, or type a path in the page")
    if TOKEN_PROBLEM:
        print("Warning: " + TOKEN_PROBLEM)
    print(f"ADLC readiness lab: {os.environ.get('ADLC_URL') or f'http://127.0.0.1:{PORT}'}"
          + (f"  ·  repository {Path(DEFAULT_REPO).expanduser().resolve()}" if DEFAULT_REPO and Path(DEFAULT_REPO).expanduser().is_dir()
             else "  ·  type the repository folder in the page"))
    uvicorn.run(app, host=HOST, port=PORT)
