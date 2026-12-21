# Build log

> Sections marked **TO FILL** need a real run with API keys. Nothing in this file is an invented result.

## The problem, and who this is for

Shoppers now ask AI assistants what to buy. Pilgrim's brand team cannot see what is being asked, what to publish in response, or whether publishing changes anything.

I designed for a brand manager who opens this once a week, has no training, and has to defend the numbers to someone else. So every number links to the posts or AI answers behind it, and the tool says "no clear change" when the data cannot support more than that.

## How it works

```mermaid
flowchart LR
  GH[GitHub Actions, daily trigger] --> P[Pipeline]
  UI[Dashboard button] --> P
  YT[YouTube API] --> P
  SE[Stack Exchange API] --> P
  RD[Reddit API, once approved] --> P
  P -->|sort posts, write drafts| LLM[Gemini, two models]
  P -->|20 buyer questions x 2| AI[GPT-OSS with web search, Gemini without, Perplexity optional]
  P <--> DB[(Postgres)]
  DB --> API[FastAPI] --> UI
  P --> OUT[output/ committed to the repo]
```

One run: collect posts, sort them into question groups, merge duplicate groups, decide create or skip, write up to 3 drafts, measure share of voice, export files.

| File | Job |
|---|---|
| `geo/config.py` | Brands, buyer questions, searches |
| `geo/sources.py` | One collector per platform |
| `geo/questions.py` | Grouping and ranking |
| `geo/content.py` | Drafting and the claims check |
| `geo/visibility.py` | Asking AI assistants and counting brands |
| `geo/pipeline.py` | Run order, locking, resuming |
| `geo/app.py` | API and dashboard |

## Key decisions

**Reddit is built but off.** Reddit blocks crawlers in `robots.txt`, refuses unauthenticated JSON, and since November 2025 needs manual approval for API access. Third-party archives of Reddit do respond, but the brief says official APIs or access the platform allows, so I did not use them. The official connector switches on when approved credentials are added.

**YouTube comments are the main source.** The official API is free, there is a lot of Indian hair-fall discussion, and people write the way they talk, including in Hinglish.

**The AI sorts, code counts.** I considered embeddings with clustering. Clusters shift every week, so a question would lose its history, and short Hinglish comments cluster badly. Instead the AI matches each post to an existing group or proposes a new one, and group ids are permanent. Counting and ranking are plain code.

**Ranking.** Each post loses half its weight every 90 days. Within one video or thread the total is square-rooted, so one viral video cannot outrank a question asked in many places. `mentions` counts distinct people.

**Share of voice.**
- 20 fixed buyer questions. None names a brand, so the prompt cannot cause the mention.
- Each is sent exactly as a shopper would type it, with no system prompt, twice, because answers vary. Gemini answers twice per question; the web-search assistant once, because its answers cost far more tokens and Groq allows 200,000 a day.
- `total_questions` in the CSV counts every time a question was asked: 40 for Gemini, 20 for the search assistant.
- The range on the chart treats 20 questions as 20 observations, not 40, because repeats are not independent. The range is wide, and that is accurate.
- "Up" or "down" appears only if a question-by-question comparison holds in 95% of resamples.
- Changing the model or the question set starts a new trend instead of faking a jump.
- Raw answers are stored and brands are matched when read, so a better matching rule corrects all history.

**Two kinds of assistant.** One searches the web and one answers from memory. The first reacts to new content within weeks; the second shows how well known the brand is and moves only when models are retrained.

**Weekly by key, triggered daily.** Each weekly run is keyed by ISO week. The first trigger does the work, later ones finish anything a quota or outage stopped, then do nothing. This is how it lives within free daily limits.

**GitHub Actions instead of a scheduler in the web app.** Free web hosts sleep, and a sleeping app cannot wake itself.

## Cases handled

- Second run on the same data: the database rejects duplicates by source and id.
- Two runs at once: a database index allows only one running run. A run silent for 20 minutes is released.
- Quota used up or a host restart midway: progress is saved per batch and per answer, and the run resumes.
- One source or assistant failing: it is recorded on the Runs page and the rest continues.
- Incomplete measurement: shown, but not compared until at least 90% of answers are in.
- Brand names that are ordinary words: "plum seed oil", "a minimalist routine" and "WOW!" do not count.
- A link to a brand's site counts as a citation, not a mention.
- The AI inventing group ids, links or sources: ids are checked, unknown links fail the draft, and source links are added by code.
- Medical claims: checked in code, sent back for up to 3 rewrites, then blocked. A blocked draft cannot be approved. Pilgrim's own product page says "clinically proven to promote new hair growth in 28 days", so product copy is not trusted either.
- Instructions hidden in comments: prompts treat posts as data, the AI has no tools, and its output is validated and escaped.
- Privacy: no usernames stored, only a one-way hash. YouTube text is deleted after 30 days to follow its API policy; links and counts stay.

## What didn't work, and where I corrected the AI

- The first plan assumed Reddit data was freely available. It is not.
- The first plan considered Groq's search models. They were shut down in September 2026.
- The first claims check also flagged shopper questions such as "Can rosemary oil regrow hair?". It now checks statements only.
- I first chose Gemini with Google Search for measurement. Google closed that model to new accounts and refuses search on free keys. GPT-OSS with browser search replaced it, and it shows which pages it opened.
- The first real run missed "The Derma Co" because the AI wrote it with narrow non-breaking spaces. Brand matching now normalises spaces, and since mentions are worked out from stored answers, the fix corrected past runs too.
- Web-search answers used far more tokens than my small tests: Groq's 200,000-token daily limit ran out after 12 answers. The search assistant now asks each question once, on the smaller GPT-OSS model.
- The first version counted new posts with `rowcount`, which worked on SQLite but returned negative numbers on Postgres. Running the tests against Neon caught it.
- **TO FILL:** what the first real run got wrong (groups, drafts, brand matching) and what changed.

## Missing or fragile

- No Reddit data until Reddit approves access. This is the biggest gap.
- ChatGPT and Google AI Overviews are not measured directly. GPT-OSS is OpenAI's open model with a different search engine behind it, so it is a stand-in for ChatGPT, not the same thing. Perplexity is ready but paid.
- API answers can differ from what a person sees in the app, which knows their location and history.
- 20 questions can only detect large changes. More questions would help more than more repeats.
- A mention counts even if it is negative. Next step: label each mention as recommended, neutral or warned against.
- The claims check is a word list. It is a safety net, not legal review.
- The comment filter covers English, Hinglish and a little Hindi, not other Indian languages.
- Next: link each draft to the buyer questions it targets, to see whether publishing moved them.

## Running cost

Designed for Rs 0 a month on free tiers: GitHub Actions, Render, Neon, YouTube (about 900 of 10,000 daily units per run), Gemini and Groq. Perplexity, if added, is paid.

**TO FILL:** actual API usage of one full run.

## Assumptions

- The rules say not to use real Pilgrim data, while this brief asks me to pick product pages. I read only public product listings and nothing else.
