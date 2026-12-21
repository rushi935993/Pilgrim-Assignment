"""One run, start to finish. Every step skips work already done, so running again is always safe."""
import logging
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError

from . import config, content, questions, sources, visibility
from .db import Run, Signal, engine, now, session

log = logging.getLogger("geo")
STALE = timedelta(minutes=20)  # no heartbeat for this long means the process died


class Busy(Exception):
    pass


def start_run(kind):
    """Claim a run. Weekly runs are keyed by ISO week: the first call creates it, later calls
    resume it, and once complete it returns None. A manual 'sov' run finishes the last one if that
    is under a day old and incomplete, otherwise it starts a new one."""
    key = now().strftime("%G-W%V") if kind == "weekly" else "sov-" + now().isoformat()
    with session() as s:
        s.execute(update(Run).where(Run.status == "running", Run.heartbeat_at < now() - STALE)
                  .values(status="failed", finished_at=now()))
    try:
        with session() as s:
            run = s.scalar(select(Run).where(Run.key == key))
            if kind == "sov":
                last = s.scalar(select(Run).where(Run.kind == "sov").order_by(Run.id.desc()).limit(1))
                if last and last.status in ("partial", "failed") and last.started_at > now() - timedelta(days=1):
                    run = last
            if run and run.status == "complete":
                return None
            if run and run.status == "running":
                raise Busy("This run is already in progress")
            if not run:
                run = Run(key=key, kind=kind, stats={})
                s.add(run)
            # Engines and samples are fixed at the start, so a resumed run stays one measurement.
            if not run.stats.get("engines") or not isinstance(run.stats.get("samples"), dict):
                engines = visibility.active_engines()
                run.stats = {**run.stats, "engines": engines,
                             "samples": {e: config.SAMPLES_BY_ENGINE.get(e, config.SAMPLES) for e in engines}}
            run.status, run.heartbeat_at, run.finished_at = "running", now(), None
            s.flush()
            return run.id
    except IntegrityError:  # the one_running_run index said no
        raise Busy("Another run is in progress") from None


def save_signals(run_id, items):
    """Insert, letting the database ignore anything it already has. Returns how many were new."""
    insert = pg_insert if engine.dialect.name == "postgresql" else sqlite_insert
    added = 0
    with session() as s:
        for item in items:
            # RETURNING gives a row only for real inserts; rowcount is unreliable on Postgres here.
            added += len(s.execute(
                insert(Signal).values(**item, run_id=run_id, state="new", collected_at=now())
                .on_conflict_do_nothing(index_elements=["source", "external_id"])
                .returning(Signal.id)).all())
    return added


def collect(run_id, name, stats):
    found = []
    try:
        for item in sources.SOURCES[name][0]():
            found.append(item)
    finally:  # keep what we got even if the source failed half way
        added = save_signals(run_id, found)
    stats.setdefault("collected", {})[name] = {"found": len(found), "new": added}


def execute(run_id):
    """Run every step. One failing step is recorded and does not stop the others."""
    with session() as s:
        run = s.get(Run, run_id)
        kind, stats = run.kind, dict(run.stats)
    problems = stats["problems"] = {}

    def beat():
        with session() as s:
            s.execute(update(Run).where(Run.id == run_id).values(heartbeat_at=now(), stats=dict(stats)))

    def step(name, work):
        log.info("step: %s", name)
        try:
            return work()
        except Exception as e:
            log.exception("step failed: %s", name)
            problems[name] = f"{type(e).__name__}: {e}"[:400]
        finally:
            beat()

    if kind == "weekly":
        stats["skipped_sources"] = {}
        for name in sources.SOURCES:
            if missing := sources.missing_keys(name):
                stats["skipped_sources"][name] = "not set up: " + ", ".join(missing)
            elif name not in stats.get("collected", {}):
                step(f"collect {name}", lambda: collect(run_id, name, stats))
        step("group", lambda: questions.group_new_signals(beat))
        step("merge", questions.merge_duplicates)
        products = step("products", sources.pilgrim_products) or {}
        if products:
            step("plan", lambda: questions.plan_content(products))
            step("merge again", questions.merge_duplicates)  # better wording can reveal duplicates
            step("drafts", lambda: content.write_drafts(run_id, products, beat))
        with session() as s:
            questions.expire_old_text(s)

    if stats["engines"]:
        stopped = step("measure", lambda: visibility.measure(run_id, stats["engines"], stats["samples"], beat))
        problems.update({name: problem[:400] for name, problem in (stopped or {}).items()})
    else:
        problems["measure"] = "No AI assistant key is set, so nothing was measured"

    status = "partial" if problems else "complete"
    with session() as s:
        s.execute(update(Run).where(Run.id == run_id)
                  .values(status=status, finished_at=now(), heartbeat_at=now(), stats=dict(stats)))
    log.info("run %s finished: %s %s", run_id, status, problems)
    return status
