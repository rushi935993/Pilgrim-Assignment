"""Share of voice: ask AI assistants a fixed set of buyer questions and count who they name."""
import math
import random
import re
from collections import Counter, defaultdict
from urllib.parse import urlparse

from sqlalchemy import select

from . import config
from .config import BRANDS, BUYER_QUESTIONS, env
from .db import Answer, Run, session
from .http import ApiError, QuotaExhausted, request
from .llm import GEMINI_URL

# --- Asking -----------------------------------------------------------------
# The question is sent exactly as a shopper would type it. No system prompt, no mention
# of brands, default temperature: we want what a customer would see.


def _domain(url):
    return (urlparse(url if "//" in url else "//" + url).hostname or "").removeprefix("www.")


def ask_gemini(question):
    """Gemini without web search: what a model says about us from training alone."""
    data = request("POST", GEMINI_URL.format(config.GEMINI_MEASURE_MODEL),
                   headers={"x-goog-api-key": env("GEMINI_API_KEY")},
                   json={"contents": [{"role": "user", "parts": [{"text": question}]}]})
    parts = data["candidates"][0]["content"]["parts"]
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    return data.get("modelVersion", config.GEMINI_MEASURE_MODEL), text, []


def _chat(url, key, model, question, **extra):
    data = request("POST", url, headers={"Authorization": f"Bearer {env(key)}"},
                   json={"model": model, "messages": [{"role": "user", "content": question}], **extra})
    return data.get("model", model), data["choices"][0]["message"], data


def pages_read(message):
    """Web pages the assistant opened before answering, plus any it linked to in the answer."""
    urls = []
    for tool in message.get("executed_tools") or []:
        if tool.get("type") == "browser.open":
            # Page text comes with line numbers, and the address may sit on the line after "URL:"
            found = re.search(r"URL:\s*(?:L\d+:\s*)?(https?://\S+)", tool.get("output") or "")
            urls += [found[1]] if found else []
    urls += re.findall(r"https?://[^\s)\]>\"|]+", message.get("content") or "")
    return [{"domain": _domain(u), "url": u, "title": ""} for u in dict.fromkeys(urls)]


def ask_gpt_oss(question):
    """OpenAI's open model with live web search, the closest free stand-in for ChatGPT search."""
    model, message, _ = _chat("https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY",
                              config.GROQ_MEASURE_MODEL, question, tools=[{"type": "browser_search"}],
                              tool_choice="required", reasoning_effort="low")
    text = re.sub(r"【[^】]*】", "", message.get("content") or "")  # drop inline citation markers
    return model, text, pages_read(message)


def ask_perplexity(question):
    model, message, data = _chat("https://api.perplexity.ai/chat/completions", "PERPLEXITY_API_KEY",
                                 config.PERPLEXITY_MODEL, question)
    results = data.get("search_results") or [{"url": u} for u in data.get("citations") or []]
    return model, message["content"] or "", [
        {"domain": _domain(r["url"]), "url": r["url"], "title": r.get("title", "")} for r in results]


# name -> (function, key it needs, label shown to the brand team)
ENGINES = {
    "gpt-oss-search": (ask_gpt_oss, "GROQ_API_KEY", "GPT-OSS with web search"),
    "gemini-memory": (ask_gemini, "GEMINI_API_KEY", "Gemini without web search"),
    "perplexity": (ask_perplexity, "PERPLEXITY_API_KEY", "Perplexity"),
}


def active_engines():
    return [name for name, (_, key, _) in ENGINES.items() if env(key)]


def measure(run_id, engines, samples, beat=lambda: None):
    """Ask whatever this run has not asked yet. Returns {engine: problem} for engines that stopped."""
    problems = {}
    with session() as s:
        done = {tuple(r) for r in s.execute(select(Answer.engine, Answer.question_id, Answer.sample)
                                            .where(Answer.run_id == run_id))}
    for engine in engines:
        ask, failures = ENGINES[engine][0], 0
        rounds = samples.get(engine, config.SAMPLES) if isinstance(samples, dict) else samples
        # Whole rounds at a time: if quota runs out, every question has been asked about equally.
        for sample in range(1, rounds + 1):
            for qid, question in BUYER_QUESTIONS.items():
                if (engine, qid, sample) in done or engine in problems:
                    continue
                try:
                    model, text, citations = ask(question)
                    if not text.strip():
                        raise ApiError("empty answer")
                except QuotaExhausted as e:
                    problems[engine] = f"quota used up: {e}"
                    continue
                except (ApiError, KeyError, IndexError) as e:
                    failures += 1
                    if failures >= 3:
                        problems[engine] = f"stopped after 3 failed answers: {e}"
                    continue
                with session() as s:
                    s.add(Answer(run_id=run_id, engine=engine, model=model, sample=sample, text=text,
                                 question_set=config.QUESTION_SET, question_id=qid, citations=citations))
                beat()
        if failures and engine not in problems:
            problems[engine] = f"{failures} answers failed"
    return problems


# --- Reading answers --------------------------------------------------------
PATTERNS = {name: re.compile(b["pattern"]) for name, b in BRANDS.items()}


def find_brands(text):
    """Brands named in an answer, in order of first appearance."""
    text = re.sub(r"https?://\S+", " ", text)  # a link is a citation, not a mention
    text = re.sub(r"\s+", " ", text)  # AI text uses narrow and non-breaking spaces: "The\u202fDerma Co"
    hits = {name: m.start() for name, p in PATTERNS.items() if (m := p.search(text))}
    return sorted(hits, key=hits.get)


def cited_brands(citations):
    return {name for name, b in BRANDS.items() for c in citations
            if any(c["domain"] == d or c["domain"].endswith("." + d) for d in b["domains"])}


def wilson(hits, total, n):
    """95% interval for hits/total, with n independent observations.

    n is the number of *questions*, not answers: asking one question three times is not
    three independent facts. That makes the interval wide on purpose.
    """
    if not total or not n:
        return 0.0, 0.0
    p, z = hits / total, 1.96
    middle, spread = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (middle - spread) / (1 + z * z / n)), min(1.0, (middle + spread) / (1 + z * z / n))


def change(before, after):
    """Compare two runs question by question. Says up/down only if 95% of resamples agree."""
    shared = sorted(set(before) & set(after))
    if not shared:
        return None
    diffs = [after[q] - before[q] for q in shared]
    rng = random.Random(0)  # fixed seed: the same data always gives the same verdict
    means = sorted(sum(rng.choices(diffs, k=len(diffs))) / len(diffs) for _ in range(2000))
    low, high = means[49], means[1949]
    verdict = "up" if low > 0 else "down" if high < 0 else "no clear change"
    return {"points": round(100 * sum(diffs) / len(diffs), 1), "verdict": verdict}


def summarise(answers):
    """Per-brand numbers for the answers of one engine in one run."""
    total, asked = len(answers), Counter(a.question_id for a in answers)
    named = [(a, find_brands(a.text)) for a in answers]
    brands = {}
    for brand in BRANDS:
        hits = Counter(a.question_id for a, names in named if brand in names)
        mentioned = sum(hits.values())
        low, high = wilson(mentioned, total, len(asked))
        brands[brand] = {
            "mentioned": mentioned, "share": mentioned / total if total else 0, "low": low, "high": high,
            "first": sum(names[:1] == [brand] for _, names in named),
            "cited": sum(brand in cited_brands(a.citations) for a in answers),
            "by_question": {q: hits[q] / n for q, n in asked.items()},
        }
    # How often the repeats of one question agree on whether a brand appears.
    repeated = [b["by_question"][q] for b in brands.values() for q, n in asked.items() if n > 1]
    return {"answers": total, "questions": len(asked), "brands": brands,
            "consistency": sum(v in (0, 1) for v in repeated) / len(repeated) if repeated else None}


def history(s):
    """Every measured run, oldest first, with change against the last comparable run."""
    answers = defaultdict(list)
    for a in s.scalars(select(Answer).order_by(Answer.id)):
        answers[a.run_id, a.engine].append(a)
    rows, previous = [], {}
    for run in s.scalars(select(Run).order_by(Run.started_at, Run.id)):
        for engine in ENGINES:
            got = answers.get((run.id, engine))
            if not got:
                continue
            row = summarise(got)
            samples = run.stats.get("samples", config.SAMPLES)
            planned = len(BUYER_QUESTIONS) * (samples.get(engine, config.SAMPLES) if isinstance(samples, dict) else samples)
            row.update(run_id=run.id, date=run.started_at.isoformat() + "Z", engine=engine,
                       label=ENGINES[engine][2], model=got[-1].model, question_set=got[-1].question_set,
                       planned=planned, comparable=row["answers"] >= config.MIN_COVERAGE * planned)
            # A model swap moves the numbers too, so it starts a new comparison.
            series = engine, row["model"], row["question_set"]
            for brand, b in row["brands"].items():
                b["change"] = change(previous[series]["brands"][brand]["by_question"], b["by_question"]) \
                    if row["comparable"] and series in previous else None
            if row["comparable"]:
                previous[series] = row
            rows.append(row)
    return rows


def top_sources(answers, limit=15):
    """Sites the assistants used, counted once per answer."""
    counts = Counter(d for a in answers for d in {c["domain"] for c in a.citations} if d)
    owner = {d: name for name, b in BRANDS.items() for d in b["domains"]}
    return [{"domain": d, "answers": n, "brand": owner.get(d)} for d, n in counts.most_common(limit)]
