"""Write the files the brief asks for, straight from the database."""
import csv
import io
import re
from pathlib import Path

from sqlalchemy import select

from .db import Draft, session
from .questions import ranked
from .visibility import history

OUT = Path(__file__).resolve().parent.parent / "output"


def to_csv(rows):
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    return out.getvalue()


def question_rows(s):
    yield ["group_id", "question", "mentions", "latest_date", "example_urls"]
    for g in ranked(s, 30):
        yield [g["group_id"], g["question"], g["mentions"], g["latest_date"],
               " | ".join(e["url"] for e in g["examples"][:3])]


def voice_rows(s):
    """total_questions counts every time a question was asked, repeats included."""
    yield ["run_date", "model", "brand", "answers_mentioning", "total_questions"]
    for run in history(s):
        for brand, b in run["brands"].items():
            yield [run["date"], f"{run['engine']} ({run['model']})", brand, b["mentioned"], run["answers"]]


def best_drafts(s):
    """Approved first, then waiting for review, each by how much the question matters."""
    rank = {g["group_id"]: i for i, g in enumerate(ranked(s))}
    drafts = s.scalars(select(Draft).where(Draft.status.in_(["approved", "needs_review"]))).all()
    return sorted(drafts, key=lambda d: (d.status != "approved", rank.get(d.group_id, 9999), -d.id))[:3]


def export(out=OUT):
    (out / "content").mkdir(parents=True, exist_ok=True)
    with session() as s:
        for name, rows in (("questions.csv", question_rows(s)), ("share_of_voice.csv", voice_rows(s))):
            (out / name).write_text(to_csv(rows), encoding="utf-8", newline="\n")
        for old in (out / "content").glob("*.md"):
            old.unlink()
        for i, d in enumerate(best_drafts(s), 1):
            slug = re.sub(r"[^a-z0-9]+", "-", d.title.lower()).strip("-")[:60]
            (out / "content" / f"{i}-{slug}.md").write_text(
                f"# {d.title}\n\n{d.body}", encoding="utf-8", newline="\n")
