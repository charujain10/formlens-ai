# FormLens AI

**Intelligent Transformer Inspection Form Analytics Agent** — an admin-facing, conversational AI assistant that explains how field engineers interact with digital inspection forms, where they hit friction, and what to improve.

> ⚠️ **Prototype — synthetic data only.** No real customer, asset, or engineer data is used anywhere in this repository.

---

## 1. What problem does it solve?

Field engineers complete digital inspection/testing forms (built in SurveyJS) for oil-immersed transformers, for example:

- Winding Resistance Test
- Transformer Turns Ratio (TTR) Test
- Insulation Resistance Test
- Oil Quality Testing
- Visual Inspection

The inspection application already records **field-level interaction analytics** (time per field, corrections, validation errors, skips, abandonment). Interpreting those raw metrics by hand is slow. FormLens AI lets an administrator **ask questions in natural language** and get **evidence-backed answers**, such as:

- "Which inspection form has the highest overall friction?"
- "Why are engineers struggling with the Winding Resistance Test form?"
- "What are the top three improvements we should prioritise?"

### Scope boundaries

| FormLens AI **does** | FormLens AI **does not** |
|---|---|
| Analyse form usability and engineer interaction | Diagnose transformer electrical health |
| Compute metrics with deterministic Python/SQL | Judge whether a measured reading is technically acceptable |
| Explain findings and recommend improvements, grounded in evidence | Create or modify SurveyJS forms |
| State clearly when data is missing or insufficient | Replace the inspection application |
| | Let the LLM invent or calculate numbers |

---

## 2. Architecture

```mermaid
flowchart TD
    A["Admin chat interface (Next.js)"] -->|REST| B["FastAPI backend"]
    B --> C["Conversational agent (Gemini Flash)"]
    C -->|function calling| D["Analytics tools (deterministic Python/SQL)"]
    D --> E[("SQLite: synthetic analytics data")]
    D -->|structured results| C
    C -->|evidence-backed answer| B
    B --> A
```

**Key design principle:** the LLM is the *orchestrator and explainer*, not the calculator. Gemini decides which analytics function(s) to call. The backend computes the metrics deterministically, and Gemini explains the structured results. This keeps numbers reproducible and testable, and stops the model from hallucinating figures.

| Layer | Technology | Responsibility |
|---|---|---|
| Frontend | Next.js (App Router), TypeScript, Tailwind CSS | Chat UI, metric cards/tables/charts |
| API | Python, FastAPI, Uvicorn | REST endpoints, agent orchestration |
| LLM | Google Gemini Flash (Google AI Studio) | Intent understanding, tool selection, explanation |
| Analytics | Python + SQL | Metric definitions and calculations |
| Data | SQLite | Synthetic customers → transformers → forms → fields → submissions → events |

The Gemini API key lives **only** in `backend/.env` and is never sent to the browser.

---

## 3. Repository structure

```
Formlens-AI/
├── README.md
├── .gitignore                 # root ignores (secrets, envs, build output, DBs)
├── backend/
│   ├── app/
│   │   ├── __init__.py        # package + version
│   │   ├── main.py            # FastAPI app factory, CORS, router registration
│   │   ├── core/
│   │   │   └── config.py      # typed settings from env / .env (pydantic-settings)
│   │   └── api/
│   │       └── health.py      # GET /health
│   ├── tests/
│   │   └── test_health.py     # pytest: health + CORS
│   ├── .env.example           # template; copy to .env
│   ├── .gitignore
│   ├── pytest.ini
│   ├── requirements.txt       # runtime deps (pinned)
│   └── requirements-dev.txt   # + test deps
└── frontend/
    ├── src/
    │   ├── app/               # layout.tsx, page.tsx, globals.css
    │   ├── components/
    │   │   └── BackendStatus.tsx  # live backend connectivity indicator
    │   └── lib/
    │       └── api.ts         # typed client for the FastAPI backend
    ├── .env.example           # template; copy to .env.local
    ├── .gitignore
    ├── next.config.ts
    ├── package.json
    └── tsconfig.json
```

---

## 4. Prerequisites

- **Node.js** ≥ 20 (developed on 22.17) and npm
- **Python** ≥ 3.11 (developed on 3.13.5)

---

## 5. Installation (first time)

### Backend

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env            # then edit values if needed
```

### Frontend

```bash
cd frontend
npm install
cp .env.example .env.local      # optional; defaults to http://localhost:8000
```

---

## 6. Running the apps

Use two terminals.

**Terminal 1 — backend (http://localhost:8000):**

```bash
cd backend
source .venv/bin/activate
uvicorn app.main:app --reload --port 8000
```

- Health check: http://localhost:8000/health
- Interactive API docs (Swagger): http://localhost:8000/docs

**Terminal 2 — frontend (http://localhost:3000):**

```bash
cd frontend
npm run dev
```

Open http://localhost:3000. The status card should show **Connected** when the backend is running.

---

## 7. Testing & quality checks

```bash
# Backend
cd backend && source .venv/bin/activate
pytest -v
curl http://localhost:8000/health

# Frontend
cd frontend
npx tsc --noEmit     # type-check
npm run lint         # ESLint
npm run build        # production build
```

Example `/health` response:

```json
{
  "status": "ok",
  "service": "FormLens AI API",
  "version": "0.1.0",
  "environment": "development",
  "timestamp": "2026-12-06T10:03:43.593527Z"
}
```

---

## 8. Configuration & secrets

| File | Purpose | Committed? |
|---|---|---|
| `backend/.env.example` | Template for backend settings | ✅ |
| `backend/.env` | Real backend settings, incl. `GEMINI_API_KEY` | ❌ never |
| `frontend/.env.example` | Template for `NEXT_PUBLIC_API_BASE_URL` | ✅ |
| `frontend/.env.local` | Local frontend overrides | ❌ never |

Only `NEXT_PUBLIC_*` variables reach the browser, so **never put secrets in frontend env files**.

---

## 9. Roadmap (staged build)

1. ✅ **Project setup**: frontend + backend scaffolds, health endpoint, tooling
2. ⬜ Data model and SQLite schema
3. ⬜ Synthetic dataset generator (clearly labelled, reproducible seed)
4. ⬜ Deterministic analytics functions with explicit metric definitions (completion time, correction, validation error, skip, abandonment, composite friction)
5. ⬜ Gemini agent with function calling and grounding rules
6. ⬜ Conversational admin UI with supporting metric cards/tables/charts
7. ⬜ Evaluation suite (intent, tool selection, numerical accuracy, groundedness, ambiguity handling)
