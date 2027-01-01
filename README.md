# Golden Hour

Stolen money crosses Byte City's five banks in minutes, while each bank works alone under its own rules. Golden Hour is
one service that all five can subscribe to. It reads every customer message, follows the money, finds the right bank's
rule, freezes what it can defend, and writes down why.

Built for Mission 02 of the Byte City AI Hackathon, RUET CSE Fest 2K27.

| Folder | What is in it |
|---|---|
| `backend/` | FastAPI service: receives events, works on cases, serves the portals |
| `backend/knowledge/` | The banks' documents, prepared once, and the freezing rules taken from them |
| `frontend/` | React portals for the administrator and for each bank's fraud officers |
| `render.yaml` | The whole deployment: web service, static site and Postgres |

## Run it on your computer

You need Python 3.13 or newer, Node 22 or newer, PostgreSQL, and the Test Runner on port 12027.

```sh
cp .env.example .env              # then fill it in
python -m venv .venv && .venv/bin/pip install -r backend/requirements-dev.txt
cd backend && ../.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
cd frontend && npm ci && npm run dev
```

The backend creates its own tables at the first start. Register `http://host.docker.internal:8000/events` in the Test
Runner.

```sh
cd backend && ../.venv/bin/python -m pytest -q          # tests
cd backend && ../.venv/bin/python scripts/play.py D1    # plays a problem and reports how we did
```

## AI tools

We used Claude Code while building. At run time the service uses Google Gemini.
