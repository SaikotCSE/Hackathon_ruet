# Golden Hour

Stolen money crosses Byte City's five banks in minutes, while each bank works alone under its own rules. Golden Hour is
one service that all five can subscribe to. It reads every customer message, follows the money, finds the right bank's
rule, freezes what it can defend, and writes down why. Nobody has to click anything.

Built for Mission 02 of the Byte City AI Hackathon, RUET CSE Fest 2K27.

| | |
|---|---|
| Portals | https://goldenhour-desk.onrender.com |
| Event address for Byte City | `https://goldenhour-desk-api.onrender.com/events` |
| How it works, and why | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |

Logins: one administrator and one approved officer each for Byte City Bank and Neon Bank. Their passwords are on our
submission form, not here. The free plan falls asleep without visitors, so the first page can take a minute.

## What to look at first

1. Sign in as a bank officer and choose a run at the top right. **Cases** lists what the service did. Urgent and unsure
   cases are marked.
2. Open a theft case. **Why we decided this** shows each condition with its evidence, **Money map** shows where the
   money went, and **Step by step** is the whole story in city time.
3. Sign in as an officer of the other bank and open the same case. It shows only what that bank needs.
4. Sign in as the administrator. **Overview** shows health, failures in every bank and what the language model cost.
   **Check connections** asks the city and every Gemini key for something tiny, and shows who answers.

## The four optional tasks, and how to check each

| Task | How to check it |
|---|---|
| Linked cases | When two victims' money reaches the same account, each case page shows **Linked cases** with the other case and the shared account, and the other report counts as a warning sign. We met no such pair in the practice problems, so one of our tests plays it with invented people: `pytest -k linked`. [This is the page it makes](docs/linked-cases.png) |
| Money map | Open any theft case. Accounts are drawn bank by bank with amounts and times, and what was frozen is green. Select an account for details, or open the table below the map |
| Officer corrections | On a case, choose **Mark as wrong** and say why. Play a similar problem again: its page shows **Used an officer's correction** with your words and what changed. **Corrections** lists and removes them |
| Private logs | Search the service's log on Render for a customer's phone number, in any spelling. It isn't there. [`privacy.py`](backend/app/privacy.py) masks numbers in every log line, and its tests are in [`test_privacy.py`](backend/tests/test_privacy.py) |

## Stop and restart the backend

- As the administrator, open **Overview** and choose **Restart backend**. The process ends and Render starts a new one.
- Or in Render: open `goldenhour-desk-api`, then **Manual Deploy**, **Restart service**. **Suspend** stops it, **Resume**
  starts it.

It may happen in the middle of a run. Open cases continue from the database, and missed events are fetched from the
city. The overview shows since when the process runs, and which commit it is.

## Folders

| Folder | What is in it |
|---|---|
| `backend/` | FastAPI service: receives events, works on cases, serves the portals |
| `backend/knowledge/` | The banks' documents, prepared once, and the freezing rules taken from them |
| `backend/tests/` | Tests with invented people, including a small invented city for restarts and outages |
| `frontend/` | React portals for the administrator and for each bank's fraud officers |
| `docs/` | Architecture, decisions, limits |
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
cd backend && ../.venv/bin/python -m pytest -q          # tests; some need a database named golden_hour_test
cd backend && ../.venv/bin/python scripts/play.py D1    # plays a problem and reports how we did
```

## Deploy it on Render

1. In Render choose **New**, **Blueprint**, and this repository. [`render.yaml`](render.yaml) creates the web service, the
   static site and the database.
2. Render asks for the values that aren't in the repository: the Byte City address and key, the Gemini keys and the
   three logins. [`.env.example`](.env.example) explains each one. Afterwards, **Check connections** on the
   administrator's overview shows whether they are right.
3. Let a free service such as cron-job.org open `/healthz` every 10 minutes, so that the service doesn't fall asleep.

## AI tools

We used Claude Code while building. At run time the service uses Google Gemini.
