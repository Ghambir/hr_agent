# HireAgent — Phase 1 Backend

AI hiring agent with human-in-the-loop approval. Multi-tenant, role-scoped,
audit-logged.

**Status:** Backend + React frontend complete. 95 backend tests passing, frontend builds clean.

---

## What works right now

- Multi-tenant signup — each company gets an isolated tenant
- JWT auth with separate access and refresh tokens
- RBAC with three roles: `owner` > `recruiter` > `viewer`
- Job postings scoped to a tenant
- Candidates added by pasted text or file upload (PDF / DOCX / TXT)
- Agent screening: score 0–100, strengths, gaps, written reasoning
- Candidate ranking per job
- Outreach draft generation
- **Approval queue** — nothing is ever sent without a human decision
- Immutable audit log of every agent action and human decision
- Background worker for async screening
- **AI telephonic interview round** — tailored question generation, consent-gated
  calling, transcript evaluation, structured report with recommendation
- Human decision required on every interview outcome; AI recommendation is advisory

---

## Quick start (no Docker, no cloud, no API key)

```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Open http://localhost:8000/docs for interactive API docs.

The agent runs a **deterministic offline stub** by default (`LLM_ENABLED=false`),
so the whole system works with zero API spend. Set `LLM_ENABLED=true` and supply
`LLM_API_KEY` to use a real model.

## Run the tests

```bash
cd backend
python -m pytest -v
```

## Run the full stack with Docker

```bash
docker compose up --build
```

Starts Postgres, the API on :8080, and the worker.

---

## Try it end to end

```bash
# 1. Sign up (creates tenant + owner)
TOKEN=$(curl -s -X POST localhost:8000/auth/signup \
  -H 'Content-Type: application/json' \
  -d '{"company_name":"Acme","email":"hr@acme.com","password":"password123"}' \
  | python3 -c "import sys,json;print(json.load(sys.stdin)['access_token'])")

# 2. Create a job
JOB=$(curl -s -X POST localhost:8000/jobs \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"title":"Backend Engineer","description":"python fastapi postgres docker"}' \
  | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")

# 3. Add a candidate — screening runs automatically
curl -s -X POST localhost:8000/jobs/$JOB/candidates \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"name":"Priya","resume_text":"python fastapi postgres docker, 5 years"}'

# 4. See the ranking
curl -s localhost:8000/jobs/$JOB/ranking -H "Authorization: Bearer $TOKEN"
```

---

## Architecture

```
app/
  core/       config, database, security (JWT + bcrypt)
  models/     SQLAlchemy tables — every row carries tenant_id
  schemas/    Pydantic request/response contracts
  routers/    auth, jobs, candidates, approvals
  services/   audit logging, resume text extraction
  agent/      LLM client + screening/drafting pipeline
workers/      background task consumer
tests/        57 tests
```

**Design rules that must not be broken:**

1. `agent/` imports nothing from HTTP or the database — it stays unit-testable.
2. Every read of tenant data goes through `deps.scoped()` or
   `deps.get_owned_or_404()`. No exceptions.
3. Another tenant's resource returns **404, never 403** — the API must not
   reveal that the resource exists.
4. The agent never sends anything and never decides. It only proposes; a human
   disposes. This applies to outreach drafts AND interview outcomes.
5. No call may be placed and no recording may be processed without a recorded
   consent timestamp. The consent gate is enforced in the router and covered by
   dedicated tests — do not weaken it.

---

## Security notes

- Passwords hashed with bcrypt, truncated to 72 bytes explicitly
- Access tokens expire in 15 minutes; refresh tokens are separate and cannot be
  used for API calls
- Login returns an identical error for unknown email and wrong password
- Tenant is re-verified against the database on every request, not trusted from
  the token alone
- The container runs as a non-root user

**Before production:** move to PostgreSQL and enable row-level security as a
second isolation layer:

```sql
ALTER TABLE candidates ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON candidates
  USING (tenant_id = current_setting('app.tenant_id'));
```

---

## Deploy to Cloud Run

```bash
gcloud builds submit --tag REGION-docker.pkg.dev/$PROJECT/hireagent/api:latest ./backend

gcloud run deploy hireagent-api \
  --image REGION-docker.pkg.dev/$PROJECT/hireagent/api:latest \
  --region asia-south1 --allow-unauthenticated \
  --set-secrets JWT_SECRET=jwt-secret:latest,DATABASE_URL=db-url:latest
```

---

## Frontend

```bash
cd frontend
npm install
npm run dev        # http://localhost:5173, proxies /api to :8000
```

Pages: **Console** (plain-English commands + live/previous calls), **Roles**,
**Calls** (consent, dialling, transcripts), **Approvals**, **Decisions**.

The console never dials from a prompt. It interprets, restates what it
understood, and returns a confirmation card for anything that would reach a
candidate. Read-only questions answer immediately.

## Not built yet

- Real email sending on approval (approval currently only marks status)
- Alembic migrations (tables are created via `init_db()`)
- Redis queue (worker polls the database instead)
- Per-tenant usage quotas and rate limiting
- Billing
