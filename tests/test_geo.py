import os
import tempfile

# The tests drop every table, so they never use DATABASE_URL. Set TEST_DATABASE_URL to try Postgres.
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or \
    "sqlite:///" + os.path.join(tempfile.mkdtemp(), "test.db").replace("\\", "/")
os.environ["ADMIN_TOKEN"] = "secret"
for key in ("GEMINI_API_KEY", "GROQ_API_KEY", "PERPLEXITY_API_KEY", "YOUTUBE_API_KEY", "REDDIT_CLIENT_ID"):
    os.environ[key] = ""

from datetime import timedelta  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import func, select  # noqa: E402

from geo import content, export, http, pipeline, questions, sources, visibility  # noqa: E402
from geo.app import app  # noqa: E402
from geo.db import Answer, Base, Draft, Group, Run, Signal, engine, now, session  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db(monkeypatch):
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    monkeypatch.setattr(http.time, "sleep", lambda _: None)


def post(n, thread="t1", author=None, days=1, text="why is my hair falling so much?"):
    return sources._signal("youtube", f"c{n}", thread, "Hair fall video", f"https://yt/{n}", text,
                           author or f"user{n}", now() - timedelta(days=days))


def count(table):
    with session() as s:
        return s.scalar(select(func.count()).select_from(table))


# --- reading answers ---

@pytest.mark.parametrize("text, expected", [
    ("Try **Pilgrim** or Mamaearth's onion oil", ["Pilgrim", "Mamaearth"]),
    ("The Derma Co. 3% Redensyl, then Minimalist", ["The Derma Co", "Minimalist"]),
    ("A minimalist routine with plum seed oil. Wow! WOW!", []),
    ("Plum seed oil in a Minimalist routine", []),
    ("Plum and WOW Skin Science", ["Plum", "WOW Skin Science"]),
    ("See https://discoverpilgrim.com/Pilgrim", []),
    ("Try The\u202fDerma\u202fCo. serum", ["The Derma Co"]),
])
def test_find_brands(text, expected):
    assert visibility.find_brands(text) == expected


def test_cited_brands_matches_whole_domains():
    cite = lambda d: [{"domain": d}]  # noqa: E731
    assert visibility.cited_brands(cite("shop.mamaearth.in")) == {"Mamaearth"}
    assert visibility.cited_brands(cite("notmamaearth.in")) == set()


def test_pages_read_takes_opened_pages_not_search_results():
    pages = visibility.pages_read({"content": "See [this](https://www.nykaa.com/x).", "executed_tools": [
        {"type": "browser_search", "output": "L1: URL: https://exa.ai/search?q=x"},
        {"type": "browser.open", "output": "L0: \nL1: URL:\nL2: https://www.femina.in/a.html\nL3: Hi"}]})
    assert [p["domain"] for p in pages] == ["femina.in", "nykaa.com"]


def test_change_needs_more_than_noise():
    flat = {f"q{i}": 0.5 for i in range(20)}
    one_moved = {**flat, "q1": 1.0}
    all_moved = {q: 0.9 for q in flat}
    assert visibility.change(flat, one_moved)["verdict"] == "no clear change"
    assert visibility.change(flat, all_moved) == {"points": 40.0, "verdict": "up"}


# --- grouping and ranking ---

def test_same_posts_are_never_stored_twice():
    run = pipeline.start_run("weekly")
    assert pipeline.save_signals(run, [post(1), post(2)]) == 2
    assert pipeline.save_signals(run, [post(2), post(3)]) == 1
    assert count(Signal) == 3


def test_grouping_ignores_ids_the_ai_made_up():
    pipeline.save_signals(pipeline.start_run("weekly"), [post(1), post(2), post(3)])
    with session() as s:
        batch = s.scalars(select(Signal).order_by(Signal.id)).all()
    questions.save_decisions(batch, {"posts": [
        {"n": 1, "group": 999, "new": None},
        {"n": 2, "group": None, "new": "Why is my hair falling?"},
        {"n": 3, "group": None, "new": "why is my hair falling"}]})
    with session() as s:
        assert [x.state for x in s.scalars(select(Signal).order_by(Signal.id))] == ["irrelevant", "grouped", "grouped"]
    assert count(Group) == 1
    with pytest.raises(http.ApiError):
        questions.save_decisions(batch, {"posts": []})


def test_one_person_or_one_viral_thread_does_not_dominate():
    pipeline.save_signals(pipeline.start_run("weekly"),
                          [post(i, "viral") for i in range(16)] + [post(100 + i, f"t{i}") for i in range(6)]
                          + [post(200 + i, "spam", author="same") for i in range(3)])
    with session() as s:
        for name, threads in (("viral", ["viral"]), ("spread", [f"t{i}" for i in range(6)]), ("spam", ["spam"])):
            g = Group(question=name)
            s.add(g)
            s.flush()
            for x in s.scalars(select(Signal).where(Signal.thread_id.in_(threads))):
                x.group_id, x.state = g.id, "grouped"
    with session() as s:
        rows = questions.ranked(s)
    assert [(r["question"], r["mentions"]) for r in rows] == [("spread", 6), ("viral", 16), ("spam", 1)]


def test_merge_moves_posts_and_hides_duplicate(monkeypatch):
    pipeline.save_signals(pipeline.start_run("weekly"), [post(1), post(2)])
    with session() as s:
        s.add_all([Group(id=1, question="a"), Group(id=2, question="b")])
        s.flush()
        for x in s.scalars(select(Signal)):
            x.group_id, x.state = x.id, "grouped"
    monkeypatch.setattr(questions, "ask_json", lambda _: {"merge": [{"keep": 1, "duplicates": [2, 77, 1]}]})
    assert questions.merge_duplicates() == 1
    with session() as s:
        assert [(r["group_id"], r["mentions"]) for r in questions.ranked(s)] == [(1, 2)]


# --- runs ---

def fake_engine(fail_after=None):
    calls = []

    def ask(question):
        if fail_after is not None and len(calls) >= fail_after:
            raise http.QuotaExhausted("daily limit")
        calls.append(question)
        return "model-1", "Pilgrim is an option", [{"domain": "reddit.com", "url": "u", "title": "t"}]
    return ask, calls


@pytest.fixture
def one_engine(monkeypatch):
    def use(ask):
        monkeypatch.setattr(visibility, "ENGINES", {"fake": (ask, "ADMIN_TOKEN", "Fake")})
    monkeypatch.setattr(sources, "SOURCES", {})
    monkeypatch.setattr(sources, "pilgrim_products", dict)
    return use


def test_weekly_run_resumes_after_quota_then_becomes_a_no_op(one_engine):
    ask, first = fake_engine(fail_after=25)
    one_engine(ask)
    run = pipeline.start_run("weekly")
    assert pipeline.execute(run) == "partial"
    ask, second = fake_engine()
    one_engine(ask)
    assert pipeline.start_run("weekly") == run
    assert pipeline.execute(run) == "complete"
    assert len(first) + len(second) == 40 == count(Answer)
    assert pipeline.start_run("weekly") is None


def test_manual_measurement_finishes_an_incomplete_one_first(one_engine):
    one_engine(fake_engine(fail_after=5)[0])
    run = pipeline.start_run("sov")
    assert pipeline.execute(run) == "partial"
    one_engine(fake_engine()[0])
    assert pipeline.start_run("sov") == run
    assert pipeline.execute(run) == "complete" and count(Answer) == 40


def test_second_measurement_adds_rows_and_compares(one_engine, monkeypatch):
    ask, _ = fake_engine()
    one_engine(ask)
    times = iter([now(), now() + timedelta(days=7)])
    for moment in times:
        monkeypatch.setattr(pipeline, "now", lambda m=moment: m)
        pipeline.execute(pipeline.start_run("sov"))
    with session() as s:
        for i, r in enumerate(s.scalars(select(Run).order_by(Run.id))):
            r.started_at = now() + timedelta(days=i)
    with session() as s:
        rows = list(export.voice_rows(s))[1:]
        assert visibility.history(s)[1]["brands"]["Pilgrim"]["change"]["verdict"] == "no clear change"
    assert len(rows) == 12 and len({r[0] for r in rows}) == 2
    assert rows[0][2:] == ["Pilgrim", 40, 40]


def test_only_one_run_at_a_time_and_dead_runs_are_released():
    pipeline.start_run("sov")
    with pytest.raises(pipeline.Busy):
        pipeline.start_run("weekly")
    with session() as s:
        s.scalar(select(Run)).heartbeat_at = now() - timedelta(hours=1)
    assert pipeline.start_run("weekly")


# --- drafts ---

@pytest.mark.parametrize("claim", [
    "This serum cures hair fall.", "It helps regrow hair.", "Clinically proven formula.",
    "Our shampoo stops hair fall.", "It boosts hair growth.", "Reduces hair fall fast.",
    "Get 40% less breakage.", "See results in 4 weeks.", "It cannot cure hair fall.",
])
def test_claims_are_caught(claim):
    assert content.check("Title", claim + " word" * 300, None)


@pytest.mark.parametrize("fine", [
    "## Can rosemary oil regrow hair?\nThe evidence is limited.",
    "It conditions hair and leaves it looking fuller.",
    "It helps reduce hair fall caused by breakage.",
    "[Serum](https://p.com/a) suits an oily scalp.",
])
def test_fair_wording_passes(fine):
    assert content.check("What helps with hair fall?", fine + " word" * 300, "https://p.com/a") == []


def test_invented_links_are_caught():
    assert "link we did not provide" in content.check("T", "https://fake.com" + " word" * 300, "https://p.com")[0]


# --- http and API ---

def test_retries_then_succeeds_and_hides_keys(monkeypatch):
    replies = iter([httpx.Response(503), httpx.Response(200, json={"ok": 1}),
                    httpx.Response(400, text="bad key=ABC123")])
    monkeypatch.setattr(httpx, "request", lambda *a, **k: next(replies))
    assert http.request("GET", "https://x") == {"ok": 1}
    with pytest.raises(http.ApiError) as e:
        http.request("GET", "https://x")
    assert "ABC123" not in str(e.value)


def test_api_protects_writes_and_blocked_drafts():
    with TestClient(app) as web:
        assert web.get("/").status_code == web.get("/api/visibility").status_code == 200
        assert web.post("/api/runs", json={"kind": "sov"}).status_code == 401
        run = pipeline.start_run("weekly")
        with session() as s:
            s.add(Group(id=1, question="q"))
            s.flush()
            s.add(Draft(id=1, group_id=1, run_id=run, format="faq", title="<script>", body="<script>x</script>",
                        issues=["medical claim"], status="blocked"))
        ok = {"X-Admin-Token": "secret"}
        assert "<script>" not in web.get("/api/drafts").json()[0]["html"]
        assert web.post("/api/drafts/1/review", json={"status": "approved"}, headers=ok).status_code == 409
        assert web.post("/api/drafts/1/review", json={"status": "rejected"}, headers=ok).status_code == 200
        assert web.post("/api/runs", json={"kind": "sov"}, headers=ok).status_code == 409
        assert web.get("/api/export/questions.csv").text.startswith("group_id,question,mentions,latest_date")
