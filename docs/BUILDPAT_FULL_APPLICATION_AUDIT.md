# BuildPAT — Full Application Audit (Phase 1: Inspection)

Date: 2026-12-23 · Auditor: Cascade (Senior QA/Full-Stack audit) · Scope: entire BuildPAT_Full repository.

## 1. Architecture overview

- **Frontend**: Next.js 15 (App Router) + React 19, single-page app at `frontend/app/page.tsx` (~95 dense lines), global CSS design system in `frontend/app/globals.css`. Fonts declared as Manrope (display) + DM Sans (body) via CSS tokens; fonts are referenced by name with system fallbacks (note: `next/font` loading was reverted — fonts rely on system availability).
- **Backend**: FastAPI + SQLAlchemy, SQLite (`backend/data/buildpat.db`), JWT auth (python-jose), passlib bcrypt. Entry: `backend/app/main.py` (~505 lines, all REST endpoints). Business logic split: `agent.py` (LLM context/prompt), `calculations.py` (deterministic Decimal money/schedule math), `docintel.py` (document classification + invoice extraction), `knowledge.py` (source registry), `security.py`, `config.py`.
- **AI**: self-hosted Ollama (`qwen3:8b` configured; also `llama3.2:3b`, `qwen2.5:7b/3b` installed). No external fallback. Chat via `/api/chat` streaming; invoice extraction uses deterministic parsing + optional LLM enrichment validated against source text; document compare via LLM; optional vision model for site photos (`OLLAMA_VISION_MODEL`, currently unset).
- **Data flow**: React `request()` helper → FastAPI → SQLAlchemy → SQLite; chat streams SSE (`data:` lines) parsed incrementally with ~90 ms buffered rendering.

## 2. Feature inventory (frontend tabs ↔ backend)

| Tab | Features | Endpoints |
|---|---|---|
| Overview | metric cards (budget, expenses, BOQ, schedule flags), signals, progress, quick actions, recent activity | `/projects/{id}/dashboard`, `/projects` |
| Ask BuildPAT | streaming chat, history, clear, voice in/out, copy | `/chat`, `/chat/stream`, `/chat/history`, `/chat/diagnostics`, `/ai/status`, `/ai/warmup` |
| Cost Guardian | BOQ CRUD + arithmetic check, expenses (paid/pending/part-paid), financial summary | `/boq`, `/boq/check`, `/expenses` |
| Time Guardian | milestones CRUD, progress update, schedule risk | `/milestones`, `/milestones/{id}/progress`, `/schedule-risk` |
| Material Intelligence | materials + signed transaction ledger, low-stock flags | `/materials`, `/materials/{id}/transactions`, `/material-transactions` |
| Quality Guardian | inspections (severity/status), site photo upload (+optional vision) | `/inspections`, `/site-photos` |
| Document Intelligence | upload PDF/DOCX/TXT/MD, text extraction, classify, invoice extract, compare | `/documents`, `/documents/{id}/classify`, `/extract-invoice`, `/documents/compare` |
| Decision Journal | decisions with options/cost/time impact/status | `/decisions` |
| Team | member invite by phone, roles engineer/contractor/viewer | `/members` |
| Auth | register/login (phone+password), JWT, `/me`, sign-out | `/auth/register`, `/auth/login`, `/me` |
| Audit | owner-only audit log | `/audit` |

## 3. Database schema (12 tables)

`users`, `projects`, `project_members` (unique project+user), `boq_items`, `milestones` (predecessor_ids JSON text), `expenses` (paid_amount_inr for part-paid), `materials`, `material_transactions` (signed ledger; available = Σquantity), `inspections`, `decisions`, `project_documents` (extracted_text ≤500k chars), `chat_messages`, `audit_logs`, `project_photos`.

Additive auto-migration `_ensure_schema` backfills `paid_amount_inr` and material ledger rows on startup. No destructive migrations.

## 4. Roles & permissions

- `owner`: everything incl. project edit, member invite, audit log, expenses.
- `engineer`/`contractor`/`viewer` (member roles): read all project data; write allowed except `viewer` (read-only, enforced in `project_role(write=True)`).
- `contractor` explicitly blocked from expense endpoints (403).
- Non-member access returns **404** (not 403) — deliberate existence hiding.

## 5. AI architecture

`build_messages` = SYSTEM_PROMPT (evidence categories, money rules, allocation rule, language mirroring) + bounded project snapshot (financial_summary, boq_check_flags, schedule risks, materials, open inspections/decisions) + ≤3 doc excerpts + ≤4 history messages (≤1200 chars each). Deterministic money figures injected; LLM forbidden from arithmetic. Streaming endpoint auto-continues on `done_reason=length` (≤2×), emits diagnostics timings. Invoice extraction: section isolation → deterministic fields → optional LLM fill validated verbatim against section text.

## 6. Existing limitations (pre-audit)

- Fonts not loaded via `next/font` (name references only; system fallback).
- No document deletion endpoint; no member removal endpoint; no milestone delete; no BOQ/expense edit (only delete for BOQ).
- No OCR for scanned PDFs (documented in API responses).
- Vision analysis disabled (`OLLAMA_VISION_MODEL` empty).
- Chat history capped at 300 messages; diagnostics stored in-memory only.
- Frontend is a single 95-line component — no component tests exist.
- Existing automated tests: `backend/tests/test_buildpat.py` (23 unit tests, unittest-style, no pytest).

## 7. Testing strategy

- **Environment**: live backend :8000 (uvicorn --reload), frontend :3001/:3000, Ollama :11434. DB backed up before testing (`data/buildpat.db.bak-*`). Dedicated QA user + "BuildPAT QA Test House" project; all records QA-prefixed.
- **Method**: full workflow execution via authenticated API calls (the only automation channel available — no browser-automation tool in this environment; UI-visual checks done via served-HTML/CSS inspection and flagged as such).
- **AI**: 25-question suite (EN+TA) via `/chat/stream`, capturing diagnostics timings, completeness, evidence labels, financial accuracy.
- **Security**: unauthenticated/expired/invalid-token calls, cross-project isolation, RBAC enforcement, upload restrictions, injection probes.
- **Regression**: existing 23 unit tests + `tsc` + production build after any fix.
