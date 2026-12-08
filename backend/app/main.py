"""AlgoBridge EX001 Guest Web MVP — single-process FastAPI server.

Guest credentials are unguessable per-attempt capability tokens. The server stores
only token hashes, pins content to EX001 v1, and never exposes private validators.
This is a prototype, not the planned Supabase-based registered-user system.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .engine import InvalidResponse, dp_table, validate_task, worked_solution

ROOT = Path(__file__).resolve().parents[2]
CONTENT_PATH = ROOT / "content" / "exercises" / "ex001.guided.v2.json"
WEB_DIR = ROOT / "apps" / "web"
DATA_DIR = Path(os.getenv("ALGOBRIDGE_DATA_DIR", str(ROOT / ".data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "guest_sessions_v2.sqlite3"
EXERCISE = json.loads(CONTENT_PATH.read_text(encoding="utf-8"))
STAGES = EXERCISE["stages"]
TOTAL_TASKS = sum(len(stage["public_config"]["tasks"]) for stage in STAGES)

# Stage positions come from the exercise data, not hardcoded UI indices.
TRACE_STAGE_INDEX = next(i for i, stage in enumerate(STAGES) if stage["stage_key"] == "K04")
STRATEGY_STAGE_INDEX = next(i for i, stage in enumerate(STAGES) if stage["stage_key"] == "S01")
# The sidebar reads these bounds from the server, so new content does not
# require another set of hardcoded stage numbers in Web or Mobile.
PHASE_RANGES = []
for phase in dict.fromkeys(stage["phase"] for stage in STAGES):
    indices = [i for i, stage in enumerate(STAGES) if stage["phase"] == phase]
    PHASE_RANGES.append({"key": phase, "start": indices[0], "end": indices[-1] + 1})
TTL_SECONDS = 7 * 24 * 3600

app = FastAPI(title="AlgoBridge EX001 Guest API", version="0.1.0")


class AttemptCreate(BaseModel):
    exercise_key: str = "EX001"


class TaskSubmission(BaseModel):
    client_submission_id: uuid.UUID
    stage_key: str
    task_key: str
    response: dict[str, Any]


class HintRequest(BaseModel):
    stage_key: str


class SupportRequest(BaseModel):
    client_submission_id: uuid.UUID
    stage_key: str
    task_key: str


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def secret_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def open_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    with open_db() as db:
        db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS attempts (
          id TEXT PRIMARY KEY,
          secret_hash TEXT NOT NULL,
          exercise_key TEXT NOT NULL,
          exercise_version INTEGER NOT NULL,
          stage_index INTEGER NOT NULL DEFAULT 0,
          task_index INTEGER NOT NULL DEFAULT 0,
          status TEXT NOT NULL DEFAULT 'in_progress',
          created_at INTEGER NOT NULL,
          expires_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS submissions (
          id TEXT PRIMARY KEY,
          attempt_id TEXT NOT NULL REFERENCES attempts(id),
          client_submission_id TEXT NOT NULL,
          request_json TEXT NOT NULL,
          result_json TEXT NOT NULL,
          stage_key TEXT NOT NULL,
          task_key TEXT NOT NULL,
          outcome TEXT NOT NULL,
          misconceptions_json TEXT NOT NULL,
          created_at INTEGER NOT NULL,
          UNIQUE(attempt_id, client_submission_id)
        );
        CREATE TABLE IF NOT EXISTS hint_unlocks (
          attempt_id TEXT NOT NULL REFERENCES attempts(id),
          stage_key TEXT NOT NULL,
          task_key TEXT NOT NULL,
          level INTEGER NOT NULL,
          created_at INTEGER NOT NULL,
          PRIMARY KEY(attempt_id,stage_key,task_key,level)
        );
        """)


init_db()


def _get_attempt(db: sqlite3.Connection, attempt_id: str, token: str | None) -> sqlite3.Row:
    try:
        uuid.UUID(attempt_id)
    except ValueError:
        raise HTTPException(404, "Attempt not found") from None
    row = db.execute("SELECT * FROM attempts WHERE id=?", (attempt_id,)).fetchone()
    if not row or not token or not secrets.compare_digest(secret_hash(token), row["secret_hash"]):
        raise HTTPException(403, "Invalid or missing attempt token")
    if row["expires_at"] <= int(time.time()):
        raise HTTPException(410, "Guest attempt expired. Start a new practice session.")
    return row


def _task_at(row: sqlite3.Row):
    if row["status"] == "completed":
        return None, None
    stage = STAGES[row["stage_index"]]
    task = stage["public_config"]["tasks"][row["task_index"]]
    return stage, task


def _hint_rows(db, attempt_id: str, stage_key: str, task_key: str):
    return [x["level"] for x in db.execute(
        "SELECT level FROM hint_unlocks WHERE attempt_id=? AND stage_key=? AND task_key=? ORDER BY level",
        (attempt_id, stage_key, task_key)).fetchall()]


def _progress(db, attempt_id: str):
    rows = db.execute("SELECT outcome, misconceptions_json FROM submissions WHERE attempt_id=? ORDER BY created_at, rowid",
                      (attempt_id,)).fetchall()
    task_completions = [r for r in rows if r["outcome"] in ("correct", "valid_alternative", "acknowledged", "completed_with_support")]
    wrong = [r for r in rows if r["outcome"] == "incorrect"]
    misconceptions = {}
    for r in wrong:
        for code in json.loads(r["misconceptions_json"]):
            misconceptions[code] = misconceptions.get(code, 0) + 1
    hint_count = db.execute("SELECT count(*) FROM hint_unlocks WHERE attempt_id=?", (attempt_id,)).fetchone()[0]
    # The only graded first-attempt statistic excludes ungraded reflection and supported completion.
    first: dict[tuple[str, str], str] = {}
    all_rows = db.execute("SELECT stage_key, task_key, outcome FROM submissions WHERE attempt_id=? ORDER BY rowid",
                          (attempt_id,)).fetchall()
    for r in all_rows:
        first.setdefault((r["stage_key"], r["task_key"]), r["outcome"])
    eligible_first = [outcome for outcome in first.values() if outcome not in ("acknowledged", "completed_with_support")]
    return {
        "completed_tasks": len(task_completions),
        "total_tasks": TOTAL_TASKS,
        "wrong_submissions": len(wrong),
        "hints_unlocked": hint_count,
        "first_try_correct": sum(outcome in ("correct", "valid_alternative") for outcome in eligible_first),
        "first_try_attempted": len(eligible_first),
        "completed_with_support": sum(x["outcome"] == "completed_with_support" for x in task_completions),
        "common_mistakes": [
            {"code": key, "count": value} for key, value in
            sorted(misconceptions.items(), key=lambda x: (-x[1], x[0]))
        ],
    }


def _public_problem():
    return {
        "exercise_key": EXERCISE["exercise_key"],
        "version": EXERCISE["version"],
        "title": EXERCISE["title"],
        "difficulty": EXERCISE["difficulty"],
        "problem": EXERCISE["problem"],
        "case": EXERCISE["cases"]["main"],
        # Category is intentionally hidden until Strategy to support blind discovery.
    }


def _view(db, row: sqlite3.Row):
    """Return only unlocked content. Private validation rules never reach clients."""
    result = {
        "attempt_id": row["id"],
        "status": row["status"],
        "exercise": _public_problem(),
        "progress": _progress(db, row["id"]),
        "total_stages": len(STAGES),
        "phase_ranges": PHASE_RANGES,
        "trace_available": row["status"] == "completed" or row["stage_index"] >= TRACE_STAGE_INDEX,
    }
    if row["status"] == "completed":
        result["stage"] = None
        result["current_task"] = None
        result["stage_index"] = len(STAGES)
        result["algorithm_name"] = "0/1 Knapsack"
        result["blueprint"] = {
            "objective": "Maximize total usefulness under a capacity limit",
            "decision_rule": "Each item is taken once or skipped",
            "problem_model": "max Σ vᵢxᵢ subject to Σ wᵢxᵢ ≤ W, xᵢ ∈ {0,1}",
            "strategies": "Brute force is exact; ratio Greedy is not generally exact; O(nW) DP is exact for this integer-capacity formulation",
            "dp_state": "dp[i][c] = best value using first i items with capacity at most c",
            "result": "Items B + C, total weight 7, maximum usefulness 9",
        }
        return result

    stage, task = _task_at(row)
    levels = _hint_rows(db, row["id"], stage["stage_key"], task["task_key"])
    result["stage_index"] = row["stage_index"]
    result["stage"] = {
        "stage_key": stage["stage_key"],
        "title": stage["title"],
        "prompt": stage["prompt"],
        "phase": stage["phase"],
        "position": stage["position"],
        "kind": stage["kind"],
        "skill_codes": stage["skill_codes"],
        "task_index": row["task_index"],
        "task_count": len(stage["public_config"]["tasks"]),
        "hints": [h for h in stage["hints"] if h["level"] in levels],
        "hint_count": len(stage["hints"]),
        "can_complete_with_support": len(levels) == len(stage["hints"]) and len(levels) > 0,
    }
    result["current_task"] = {key: task[key] for key in ("task_key", "type", "prompt", "config")}
    if row["stage_index"] > STRATEGY_STAGE_INDEX:
        result["algorithm_name"] = "0/1 Knapsack"
    return result


def _advance(db, row: sqlite3.Row) -> tuple[str | None, str | None, bool]:
    """Advance one accepted task atomically inside the caller's transaction."""
    stage_index, task_index = row["stage_index"], row["task_index"]
    current = STAGES[stage_index]
    tasks = current["public_config"]["tasks"]
    if task_index + 1 < len(tasks):
        new_stage, new_task = stage_index, task_index + 1
    else:
        new_stage, new_task = stage_index + 1, 0
    complete = new_stage >= len(STAGES)
    db.execute("UPDATE attempts SET stage_index=?,task_index=?,status=? WHERE id=?",
               (new_stage, new_task, "completed" if complete else "in_progress", row["id"]))
    if complete:
        return None, None, True
    upcoming = STAGES[new_stage]
    return upcoming["stage_key"], upcoming["public_config"]["tasks"][new_task]["task_key"], False


def _respond_submission(db, row, *, client_id: str, request_content: dict,
                        stage_key: str, task_key: str, grade, solution: str | None = None):
    accepted = grade.accepted if hasattr(grade, "accepted") else True
    is_correct = grade.is_correct if hasattr(grade, "is_correct") else False
    outcome = grade.outcome
    next_stage, next_task = None, None
    completed = False
    if accepted:
        next_stage, next_task, completed = _advance(db, row)
    next_stage_status = "completed" if accepted and (completed or next_stage != stage_key) else "in_progress"
    if not accepted:
        next_stage_status = "in_progress"
    result = {
        "submission_id": str(uuid.uuid4()),
        "stage_key": stage_key,
        "task_key": task_key,
        "outcome": outcome,
        "accepted": accepted,
        "is_correct": is_correct,
        "feedback": {"kind": "diagnostic" if outcome == "incorrect" else "explanation",
                     "message": grade.feedback},
        "misconception_codes": list(grade.misconceptions),
        "task_status": "completed" if accepted else "in_progress",
        "stage_status": next_stage_status,
        "attempt_status": "completed" if completed else "in_progress",
        "next_stage_key": next_stage,
        "next_task_key": next_task,
        "replayed": False,
    }
    if solution is not None:
        result["worked_solution"] = solution
    if accepted and (completed or next_stage != stage_key):
        stage = next(s for s in STAGES if s["stage_key"] == stage_key)
        if "on_complete" in stage["validation_config"]:
            result["stage_completion_message"] = stage["validation_config"]["on_complete"].get("message", "")
        if stage_key == "S01":
            result["stage_completion_message"] = "This is the 0/1 Knapsack problem. Next we will build a dynamic programming solution."
    db.execute("""INSERT INTO submissions
       (id,attempt_id,client_submission_id,request_json,result_json,stage_key,task_key,outcome,misconceptions_json,created_at)
       VALUES (?,?,?,?,?,?,?,?,?,?)""",
       (result["submission_id"], row["id"], client_id, canonical(request_content),
        canonical(result), stage_key, task_key, outcome, canonical(list(grade.misconceptions)), int(time.time())))
    return result


def _with_idempotency(db, row, client_id: str, request_content: dict):
    """Replay the original result for network retries without double progression."""
    prev = db.execute("SELECT request_json,result_json FROM submissions WHERE attempt_id=? AND client_submission_id=?",
                      (row["id"], client_id)).fetchone()
    if prev is None:
        return None
    if prev["request_json"] != canonical(request_content):
        raise HTTPException(409, "Submission ID already used with different content")
    return {**json.loads(prev["result_json"]), "replayed": True}


@app.get("/api/health")
def health():
    return {"status": "ok", "exercise": "EX001", "version": EXERCISE["version"]}


@app.get("/api/exercises/EX001")
def exercise():
    return _public_problem()


@app.post("/api/attempts", status_code=201)
def create_attempt(request: AttemptCreate):
    if request.exercise_key != "EX001":
        raise HTTPException(404, "This MVP supports EX001 only")
    attempt_id = str(uuid.uuid4())
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with open_db() as db:
        db.execute("INSERT INTO attempts (id,secret_hash,exercise_key,exercise_version,created_at,expires_at) VALUES (?,?,?,?,?,?)",
                   (attempt_id, secret_hash(token), "EX001", EXERCISE["version"], now, now + TTL_SECONDS))
    return {"attempt_id": attempt_id, "attempt_token": token, "expires_at": now + TTL_SECONDS}


@app.get("/api/attempts/{attempt_id}")
def get_attempt(attempt_id: str, x_attempt_token: str | None = Header(default=None)):
    with open_db() as db:
        row = _get_attempt(db, attempt_id, x_attempt_token)
        return _view(db, row)


@app.post("/api/attempts/{attempt_id}/submissions")
def submit(attempt_id: str, request: TaskSubmission, x_attempt_token: str | None = Header(default=None)):
    payload = request.model_dump(mode="json")
    with open_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = _get_attempt(db, attempt_id, x_attempt_token)
        replay = _with_idempotency(db, row, str(request.client_submission_id), payload)
        if replay is not None:
            db.commit()
            return replay
        stage, task = _task_at(row)
        if stage is None:
            raise HTTPException(409, "Attempt is already complete")
        if stage["stage_key"] != request.stage_key or task["task_key"] != request.task_key:
            raise HTTPException(409, "Task is locked or no longer current")
        rule = stage["validation_config"]["tasks"][task["task_key"]]
        try:
            grade = validate_task(task, rule, request.response, EXERCISE["cases"])
        except InvalidResponse as exc:
            raise HTTPException(422, str(exc)) from None
        response = _respond_submission(db, row, client_id=str(request.client_submission_id),
                                       request_content=payload, stage_key=request.stage_key,
                                       task_key=request.task_key, grade=grade)
        db.commit()
        return response


@app.post("/api/attempts/{attempt_id}/hints")
def unlock_hint(attempt_id: str, request: HintRequest, x_attempt_token: str | None = Header(default=None)):
    with open_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = _get_attempt(db, attempt_id, x_attempt_token)
        stage, task = _task_at(row)
        if not stage or stage["stage_key"] != request.stage_key:
            raise HTTPException(409, "Hints are only available for the current stage")
        unlocked = _hint_rows(db, row["id"], stage["stage_key"], task["task_key"])
        hint_index = len(unlocked)
        if hint_index < len(stage["hints"]):
            level = stage["hints"][hint_index]["level"]
            db.execute("INSERT OR IGNORE INTO hint_unlocks(attempt_id,stage_key,task_key,level,created_at) VALUES (?,?,?,?,?)",
                       (row["id"],stage["stage_key"],task["task_key"],level,int(time.time())))
        db.commit()
        return {"hints": stage["hints"][:min(hint_index + 1, len(stage["hints"]))],
                "can_complete_with_support": hint_index + 1 >= len(stage["hints"]) and len(stage["hints"]) > 0}


@app.post("/api/attempts/{attempt_id}/support")
def complete_with_support(attempt_id: str, request: SupportRequest,
                          x_attempt_token: str | None = Header(default=None)):
    payload = request.model_dump(mode="json")
    with open_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = _get_attempt(db, attempt_id, x_attempt_token)
        replay = _with_idempotency(db, row, str(request.client_submission_id), {"action": "support", **payload})
        if replay is not None:
            db.commit()
            return replay
        stage, task = _task_at(row)
        if not stage or stage["stage_key"] != request.stage_key or task["task_key"] != request.task_key:
            raise HTTPException(409, "Task is locked or no longer current")
        if len(_hint_rows(db, row["id"], stage["stage_key"], task["task_key"])) < len(stage["hints"]) or not stage["hints"]:
            raise HTTPException(409, "Unlock all available hints before requesting worked support")
        private = stage["validation_config"]["tasks"][task["task_key"]]
        solution = worked_solution(task, private, EXERCISE["cases"])
        from .engine import Grade
        grade = Grade("completed_with_support", "Completed with support. This will not count as an independently correct answer.")
        response = _respond_submission(db, row, client_id=str(request.client_submission_id),
                                       request_content={"action": "support", **payload},
                                       stage_key=request.stage_key, task_key=request.task_key,
                                       grade=grade, solution=solution)
        db.commit()
        return response


@app.get("/api/attempts/{attempt_id}/trace")
def trace(attempt_id: str, x_attempt_token: str | None = Header(default=None)):
    with open_db() as db:
        row = _get_attempt(db, attempt_id, x_attempt_token)
        if row["status"] != "completed" and row["stage_index"] < TRACE_STAGE_INDEX:
            raise HTTPException(403, "DP visualization is not unlocked yet")
        dp = dp_table(EXERCISE["cases"]["main"])
        revealed = set()
        all_visible = row["status"] == "completed" or row["stage_index"] > TRACE_STAGE_INDEX
        if not all_visible:
            accepted = db.execute("SELECT task_key FROM submissions WHERE attempt_id=? AND stage_key='K04' AND outcome IN ('correct','valid_alternative','completed_with_support')", (row["id"],)).fetchall()
            for x in accepted:
                name = x["task_key"]
                if name.startswith("probe_"):
                    _, i, c = name.split("_")
                    revealed.add((int(i), int(c)))
        cells = [[val if all_visible or i == 0 or c == 0 or (i, c) in revealed else None
                  for c, val in enumerate(line)] for i, line in enumerate(dp)]
        stage, task = _task_at(row)
        active = None
        if stage and stage["stage_key"] == "K04":
            active = {"row": task["config"]["row"], "capacity": task["config"]["capacity"]}
        return {"table": cells, "row_labels": ["None", "A", "A+B", "A+B+C"],
                "capacity": EXERCISE["cases"]["main"]["capacity"], "active": active,
                "full_trace_unlocked": all_visible}


# Static Web app is intentionally dependency-free so this MVP is runnable now.
app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
