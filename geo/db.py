"""Tables. Postgres in production, SQLite locally; all datetimes are naive UTC."""
from contextlib import contextmanager
from datetime import datetime, timezone

from sqlalchemy import JSON, ForeignKey, Index, String, Text, UniqueConstraint, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from .config import env


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


class Base(DeclarativeBase):
    pass


class Run(Base):
    """One execution. `key` makes the weekly run unique, so re-triggering it resumes it."""
    __tablename__ = "runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(60), unique=True)
    kind: Mapped[str] = mapped_column(String(20))  # weekly | sov
    status: Mapped[str] = mapped_column(String(20))  # running | complete | partial | failed
    started_at: Mapped[datetime] = mapped_column(default=now)
    heartbeat_at: Mapped[datetime] = mapped_column(default=now)
    finished_at: Mapped[datetime | None]
    stats: Mapped[dict] = mapped_column(JSON, default=dict)
    # The database itself guarantees there is never more than one running run.
    __table_args__ = (
        Index("one_running_run", "status", unique=True,
              postgresql_where=text("status = 'running'"), sqlite_where=text("status = 'running'")),
    )


class Group(Base):
    """A recurring question. Ids are permanent, so a question keeps its history week to week."""
    __tablename__ = "question_groups"
    id: Mapped[int] = mapped_column(primary_key=True)
    question: Mapped[str] = mapped_column(Text)
    merged_into: Mapped[int | None] = mapped_column(ForeignKey("question_groups.id"))
    action: Mapped[str | None] = mapped_column(String(20))  # create | skip
    reason: Mapped[str | None] = mapped_column(Text)
    format: Mapped[str | None] = mapped_column(String(20))  # faq | blog | comparison
    product: Mapped[str | None] = mapped_column(String(200))  # Pilgrim product handle
    created_at: Mapped[datetime] = mapped_column(default=now)


class Signal(Base):
    """One public post or comment. No usernames: only a one-way hash to count distinct people."""
    __tablename__ = "signals"
    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(20))
    external_id: Mapped[str] = mapped_column(String(120))
    thread_id: Mapped[str] = mapped_column(String(120))
    thread_title: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    author_hash: Mapped[str] = mapped_column(String(24))
    posted_at: Mapped[datetime]
    collected_at: Mapped[datetime] = mapped_column(default=now)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"))
    state: Mapped[str] = mapped_column(String(12), default="new", index=True)  # new | grouped | irrelevant
    group_id: Mapped[int | None] = mapped_column(ForeignKey("question_groups.id"), index=True)
    __table_args__ = (UniqueConstraint("source", "external_id"),)


class Answer(Base):
    """One raw AI answer. Mentions are worked out when read, so improving the brand
    matching rules corrects the whole history instead of creating a fake jump."""
    __tablename__ = "answers"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"), index=True)
    engine: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(80))
    question_set: Mapped[str] = mapped_column(String(10))
    question_id: Mapped[str] = mapped_column(String(10))
    sample: Mapped[int]
    text: Mapped[str] = mapped_column(Text)
    citations: Mapped[list] = mapped_column(JSON, default=list)  # [{domain, url, title}]
    created_at: Mapped[datetime] = mapped_column(default=now)
    __table_args__ = (UniqueConstraint("run_id", "engine", "question_id", "sample"),)


class Draft(Base):
    __tablename__ = "drafts"
    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("question_groups.id"))
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"))
    format: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    issues: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20))  # needs_review | approved | rejected | blocked
    created_at: Mapped[datetime] = mapped_column(default=now)


def make_engine(url):
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+psycopg://" + url[len(prefix):]
    # Neon's pooler hands each transaction a different connection, which breaks psycopg's
    # automatic prepared statements, so they are switched off.
    options = {"prepare_threshold": None} if url.startswith("postgresql+psycopg") else {}
    # pre_ping: serverless Postgres drops idle connections
    return create_engine(url, pool_pre_ping=True, connect_args=options)


engine = make_engine(env("DATABASE_URL", "sqlite:///geo.db"))
Session = sessionmaker(engine, expire_on_commit=False)


def init_db():
    Base.metadata.create_all(engine)


@contextmanager
def session():
    """Commit on success, roll back on error."""
    with Session() as s:
        try:
            yield s
            s.commit()
        except BaseException:
            s.rollback()
            raise
