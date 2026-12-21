# GEO visibility engine

Every week this tells Pilgrim's brand team what shoppers ask about hair fall and hair growth, drafts content for the top questions, and measures how often AI assistants name Pilgrim compared with five competitors.

See [BUILD_LOG.md](BUILD_LOG.md) for how it works and why.

## Run it locally

```
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env            # then fill in the keys
python -m geo weekly              # full run; safe to repeat
python -m geo sov                 # one extra share-of-voice measurement
uvicorn geo.app:app --reload      # dashboard at http://127.0.0.1:8000
pytest
```

Without `DATABASE_URL` it uses a local SQLite file, `geo.db`.

`neon.ts` and `package.json` only serve the Neon command line tool. The app itself is all Python.

## Deploy

1. **Database:** run `neon init` to link a Neon project. It writes `DATABASE_URL` to `.env`.
2. **Dashboard:** on Render choose New > Blueprint, pick this repo, and fill in the variables it asks for.
3. **Schedule:** in GitHub, under Settings > Secrets and variables > Actions, add the same values as secrets. Use the same `ADMIN_TOKEN` in both places. `.github/workflows/weekly.yml` then runs by itself and commits `output/`.

## API

| Method    | Path                                                              | Purpose                                             |
| --------- | ----------------------------------------------------------------- | --------------------------------------------------- |
| GET       | `/api/questions`                                                | Ranked question groups with source links            |
| GET       | `/api/visibility`                                               | Share of voice for every run, plus cited sites      |
| GET       | `/api/answers?run_id&engine&question_id`                        | Raw AI answers behind a number                      |
| GET       | `/api/drafts`                                                   | Content drafts                                      |
| POST      | `/api/drafts/{id}/review`                                       | Approve or reject (header `X-Admin-Token`)        |
| GET, POST | `/api/runs`                                                     | Run history; start a run (header `X-Admin-Token`) |
| GET       | `/api/export/questions.csv`, `/api/export/share_of_voice.csv` | Downloads                                           |
