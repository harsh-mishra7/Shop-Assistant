# Shop Assistant

A customer-support chat agent for online stores that can also act: refund, cancel, change an address. The model proposes; plain code decides.

- [product-spec.md](product-spec.md): what it does
- [technical-architecture.md](technical-architecture.md): how it is built ([short version](technical-architecture-simplified.md))

## Run it locally

Needs Python 3.12+, Node 20+, PostgreSQL with the [pgvector](https://github.com/pgvector/pgvector) extension, and the Drape test store in `../drape-store`.

```bash
# 1. Backend (port 8000)
cd backend
python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
cp .env.example .env          # set SECRET_KEY and GEMINI_API_KEY (free: https://aistudio.google.com/apikey)
python -m app.db.setup        # creates the agentx database and its tables
                              # if it stops asking for pgvector, run the one command it prints, then run it again
uvicorn app.main:app --port 8000

# 2. Frontend (port 3001)
cd frontend && npm install && npm run dev

# 3. Drape, the test store (port 3000)
cd ../drape-store && npm run dev
```

Then either register a store yourself at http://localhost:3001/register, or set Drape up in one step:

```bash
cd backend && python -m scripts.demo_drape --install    # registers Drape, uploads test documents, writes the widget values into ../drape-store/.env
```

Restart Drape, open http://localhost:3000, log in as `aarav.sharma@example.com` / `password123`, and use the chat button. The operator dashboard is at http://localhost:3001/login (`demo@drape.test` / `drape-demo-123`).

## Tests

```bash
cd backend
python -m pytest tests            # no model needed; uses its own database, agentx_test (which also needs pgvector)
python -m evals.run --only refund-ok     # one scripted customer against the real model
python -m evals.run --runs 4 --name full # everything; rerun the same command to continue after the daily quota runs out
python -m evals.extraction        # policy values read from test documents
```

`evals.run` resets Drape's database before every scenario (`npm run db:reset`, which drops and reseeds Drape's tables).

## Reading the backend

Every file starts with a short description of what it is for. A good order to read them in:

| Step | File | What you learn |
|---|---|---|
| 1 | `backend/db/schema.sql` | The tables, and that each one carries a tenant id |
| 2 | `backend/app/policy/engine.py` | The rules: plain functions that answer allow, deny or needs approval |
| 3 | `backend/app/agent/loop.py` | The agent loop: call the model, run its tools, repeat |
| 4 | `backend/app/agent/tools.py` | The nine tools, and `run_tool()` at the bottom |
| 5 | `backend/app/actions/executor.py` | How a proposal is confirmed and carried out |
| 6 | `backend/app/api/chat.py` | What happens when the widget sends a message or a button press |
| 7 | `backend/app/agent/prompt.py` | What the model is told |

The rest supports these: `connectors/` talks to the store, `documents/` handles PDFs, `api/` holds the other routes, `db/` holds every SQL query.

Code style is kept by `ruff` (`ruff format app tests evals scripts`, `ruff check app tests evals scripts`).
