"""The API and dashboard. Reading is open; starting runs and reviewing drafts needs the team password."""
import hmac
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from fastapi.responses import FileResponse
from markdown_it import MarkdownIt
from pydantic import BaseModel
from sqlalchemy import func, select

from . import config, export, pipeline, sources
from .db import Answer, Draft, Group, Run, Signal, init_db, session
from .questions import ranked
from .visibility import find_brands, history, top_sources

markdown = MarkdownIt("commonmark", {"html": False}).enable("table")  # html off: drafts are AI output


@asynccontextmanager
async def lifespan(_):
    init_db()
    yield


app = FastAPI(title="GEO visibility engine", lifespan=lifespan)


def team_only(x_admin_token: str = Header("")):
    expected = config.env("ADMIN_TOKEN")
    if not expected or not hmac.compare_digest(x_admin_token.encode(), expected.encode()):
        raise HTTPException(401, "Wrong or missing team password")


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/api/health")
def health():
    with session() as s:
        s.execute(select(1))
    return {"ok": True}


@app.get("/api/questions")
def questions(limit: int = 30):
    with session() as s:
        return ranked(s, min(max(limit, 1), 200))


@app.get("/api/visibility")
def visibility():
    with session() as s:
        runs = history(s)
        latest = {r["engine"]: r["run_id"] for r in runs}
        cited = {engine: top_sources(s.scalars(select(Answer).where(
            Answer.engine == engine, Answer.run_id == run_id)).all()) for engine, run_id in latest.items()}
    return {"runs": runs, "sources": cited, "questions": config.BUYER_QUESTIONS,
            "brands": list(config.BRANDS), "own": config.OWN_BRAND}


@app.get("/api/answers")
def answers(run_id: int, engine: str, question_id: str):
    """The raw answers behind one row, so any number can be checked by eye."""
    with session() as s:
        found = s.scalars(select(Answer).where(Answer.run_id == run_id, Answer.engine == engine,
                                               Answer.question_id == question_id).order_by(Answer.sample))
        return [{"sample": a.sample, "html": markdown.render(a.text), "brands": find_brands(a.text),
                 "citations": a.citations} for a in found]


@app.get("/api/drafts")
def drafts():
    with session() as s:
        rows = s.execute(select(Draft, Group.question).join(Group, Draft.group_id == Group.id)
                         .order_by(Draft.id.desc()))
        return [{"id": d.id, "question": q, "format": d.format, "title": d.title, "status": d.status,
                 "issues": d.issues, "body": d.body, "html": markdown.render(d.body),
                 "created": d.created_at.isoformat() + "Z"} for d, q in rows]


class Review(BaseModel):
    status: Literal["approved", "rejected", "needs_review"]


@app.post("/api/drafts/{draft_id}/review", dependencies=[Depends(team_only)])
def review(draft_id: int, body: Review):
    with session() as s:
        draft = s.get(Draft, draft_id)
        if not draft:
            raise HTTPException(404, "No such draft")
        if draft.issues and body.status != "rejected":
            raise HTTPException(409, "This draft failed the claims check and can only be rejected")
        draft.status = body.status
    return {"status": body.status}


@app.get("/api/runs")
def runs():
    with session() as s:
        posts = dict(s.execute(select(Signal.run_id, func.count()).group_by(Signal.run_id)).all())
        asked = dict(s.execute(select(Answer.run_id, func.count()).group_by(Answer.run_id)).all())
        waiting = s.scalar(select(func.count()).where(Signal.state == "new"))
        rows = s.scalars(select(Run).order_by(Run.started_at.desc()).limit(50))
        return {"unread_posts": waiting,
                "sources": {n: sources.missing_keys(n) for n in sources.SOURCES},
                "runs": [{"id": r.id, "key": r.key, "kind": r.kind, "status": r.status,
                          "started": r.started_at.isoformat() + "Z",
                          "finished": r.finished_at and r.finished_at.isoformat() + "Z",
                          "new_posts": posts.get(r.id, 0), "answers": asked.get(r.id, 0),
                          "stats": r.stats} for r in rows]}


class NewRun(BaseModel):
    kind: Literal["weekly", "sov"] = "sov"


@app.post("/api/runs", status_code=202, dependencies=[Depends(team_only)])
def start(body: NewRun):
    """Runs in the background. If the host restarts mid-run, triggering it again resumes a weekly run."""
    try:
        run_id = pipeline.start_run(body.kind)
    except pipeline.Busy as e:
        raise HTTPException(409, str(e))
    if run_id is None:
        raise HTTPException(409, "This week's run is already complete")
    threading.Thread(target=pipeline.execute, args=(run_id,), daemon=True).start()
    return {"run_id": run_id}


@app.get("/api/export/{name}.csv")
def download(name: Literal["questions", "share_of_voice"]):
    rows = {"questions": export.question_rows, "share_of_voice": export.voice_rows}[name]
    with session() as s:
        return Response(export.to_csv(rows(s)), media_type="text/csv",
                        headers={"Content-Disposition": f"attachment; filename={name}.csv"})
