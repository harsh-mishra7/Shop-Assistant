# AgentX

A customer-support chat agent for online stores that can also act: refund, cancel, change an address. The model proposes; plain code decides.

- [product-spec.md](product-spec.md): what it does
- [technical-architecture.md](technical-architecture.md): how it is built ([short version](technical-architecture-simplified.md))

## Run it locally

Needs Python 3.12+, Node 20+, PostgreSQL, and the Drape test store in `../drape-store`.

```bash
# 1. Backend (port 8000)
cd backend
python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
cp .env.example .env          # set SECRET_KEY and GEMINI_API_KEY (free: https://aistudio.google.com/apikey)
python -m app.db.setup        # creates the agentx database and its tables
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
python -m pytest tests            # no model needed; uses its own database, agentx_test
python -m evals.run --only refund-ok     # one scripted customer against the real model
python -m evals.run --runs 4 --name full # everything; rerun the same command to continue after the daily quota runs out
python -m evals.extraction        # policy values read from test documents
```

`evals.run` resets Drape's database before every scenario (`npm run db:reset`, which drops and reseeds Drape's tables).
