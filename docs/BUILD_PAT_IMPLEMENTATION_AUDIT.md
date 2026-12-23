# BuildPAT — Implementation Audit

Date: 2026-12-22. Scope: repository at `BuildPAT_Full/` (backend FastAPI + frontend Next.js). This audit describes what was actually found in code, not what documentation claims.

## 1. Actual architecture discovered

- **Frontend**: Next.js 15 (App Router), React 19, TypeScript. The entire product UI lives in a single file `frontend/app/page.tsx` (~66 dense lines, ~48 KB) plus `frontend/app/globals.css` (~23 KB, mostly minified single-line rules). No component library; icons via `lucide-react`; markdown via `react-markdown` + `remark-gfm`.
- **Backend**: FastAPI in `backend/app/` — `main.py` (all REST endpoints, ~300 lines), `models.py` (SQLAlchemy models), `agent.py` (Ollama client, prompt, context builder, BOQ/schedule checks), `security.py` (bcrypt + JWT), `config.py` (pydantic-settings), `database.py` (SQLite via SQLAlchemy).
- **AI**: Ollama at `http://127.0.0.1:11434`, default model `qwen3:8b`, non-streaming `/api/chat` for one-shot calls and SSE streaming for chat. Optional vision model for site photos. No hosted API fallback — confirmed in code.
- **Database**: SQLite `backend/data/buildpat.db`, tables created via `Base.metadata.create_all` (no Alembic migrations).
- **Auth**: phone + password → JWT bearer. Roles: `owner` (global), `engineer`/`contractor`/`viewer` per project via `project_members`. Contractors are blocked from expense endpoints.

## 2. Existing modules and responsibilities

| Module | File(s) | Responsibility |
|---|---|---|
| Auth | `main.py` `/auth/*`, `security.py` | Register/login, JWT |
| Projects | `main.py` `/projects*` | CRUD, membership, roles |
| Cost Guardian | `main.py` `/boq*`, `/expenses*`, `agent.py` `boq_check` | BOQ lines, expenses, arithmetic check |
| Time Guardian | `main.py` `/milestones*`, `/schedule-risk`, `agent.py` `schedule_risks` | Milestones, overdue/predecessor flags |
| Materials | `main.py` `/materials` | Aggregate stock fields only (no transaction ledger) |
| Quality | `main.py` `/inspections`, `/site-photos` | Observations + optional vision analysis |
| Documents | `main.py` `/documents*` | Upload, text extract (pypdf/docx), lexical retrieval, invoice extraction, comparison |
| Decisions | `main.py` `/decisions` | Free-text options + chosen option |
| Chat | `main.py` `/chat*`, `agent.py` | Streaming Ollama chat with project snapshot context |
| Dashboard | `main.py` `/dashboard`, `agent.py` `project_snapshot` | Aggregated snapshot for UI |

## 3. Existing API endpoints (verified in `main.py`)

`/health`, `/`, `/auth/register`, `/auth/login`, `/me`, `/projects` (GET/POST), `/projects/{id}` (GET/PATCH), `/projects/{id}/members` (GET/POST), `/projects/{id}/boq` (GET/POST), `/projects/{id}/boq/{item_id}` (DELETE), `/projects/{id}/boq/check`, `/projects/{id}/milestones` (GET/POST), `/projects/{id}/milestones/{mid}` (PATCH), `/projects/{id}/milestones/{mid}/progress` (PATCH), `/projects/{id}/schedule-risk`, `/projects/{id}/expenses` (GET/POST), `/projects/{id}/materials` (GET/POST), `/projects/{id}/inspections` (GET/POST), `/projects/{id}/decisions` (GET/POST), `/projects/{id}/documents` (GET/POST), `/projects/{id}/documents/{id}/extract-invoice`, `/projects/{id}/documents/compare`, `/projects/{id}/site-photos` (GET/POST), `/projects/{id}/dashboard`, `/projects/{id}/chat`, `/projects/{id}/chat/stream`, `/projects/{id}/chat/history` (GET/DELETE), `/projects/{id}/audit`, `/ai/status`.

## 4. Existing database tables

`users`, `projects`, `project_members`, `boq_items`, `milestones`, `expenses`, `materials`, `inspections`, `decisions`, `project_documents`, `chat_messages`, `audit_logs`, `project_photos`.

## 5. Existing frontend components

Single-page app with tabs: overview, chat (Ask BuildPAT), costs, schedule, materials, quality, documents, decisions, team. Auth screen, project-creation modal, project switcher, voice input (Web Speech API), text-to-speech. No routing — one `page.tsx`.

## 6. Existing AI architecture

`build_messages()` injects a system prompt + JSON context (project snapshot, BOQ check, schedule risks, retrieved document excerpts) + last 8 chat messages, then calls Ollama `/api/chat`. Chat UI consumes `/chat/stream` SSE. `ask_ollama()` is used for invoice extraction and document comparison.

## 7. Features confirmed by user test report (user-reported, not independently verified)

- Project-aware AI identified project details but produced an **incorrect remaining-budget calculation** in one answer.
- BOQ arithmetic correctly detected the steel quotation mismatch.
- Time Guardian correctly detected the overdue foundation milestone.
- Material Intelligence correctly calculated 30 bags and identified low stock.
- Quality Guardian recorded a foundation reinforcement observation.
- Document Q&A identified major quotation components.
- **Invoice extraction incorrectly used the BOQ materials subtotal (₹9,70,000) as the invoice amount** instead of the actual invoice section (₹50,000).
- Decision Journal saved the waterproofing decision.
- Terminal Qwen3 8B benchmark ≈17.8 s for one prompt (not an app-level streaming benchmark).

## 8. Features present in code but not yet tested

- Site photo upload + optional vision analysis (`OLLAMA_VISION_MODEL` unset by default).
- Document comparison endpoint.
- Team member invite flow with role enforcement (contractor finance block).
- Audit log endpoint.
- Voice input/output (browser-dependent).
- PATCH milestone progress endpoint.
- `/ai/status` model-availability check.

## 9. Demonstrated bugs

1. **Financial arithmetic delegated to the LLM** — `project_snapshot` computes `remaining_vs_budget_inr` but the model can still invent figures; no deterministic budget breakdown (paid vs pending vs part-paid) is supplied.
2. **Invoice extraction on mixed documents** — the whole document text is passed to the extractor; the first/large subtotal wins. No document classification or invoice-section isolation.
3. **No form reset after save** — every form keeps stale values after a successful POST.
4. **Typography too small** — body 14 px, many labels 9–12 px.
5. **Technical status text exposed** — "AI online", "Qwen3 8B · Local", "No hosted API" shown in owner UI.
6. **Part-paid expenses have no paid-amount field** — `payment_status='part_paid'` stores only total amount; paid portion is unknowable.
7. **No material transaction ledger** — only aggregate opening/received/used fields.

## 10. Missing features and technical limitations

- No Alembic migrations; schema changes require manual `ALTER TABLE` guards.
- No OCR for scanned PDFs; no DWG/CAD/BIM parsing.
- No authoritative construction-knowledge base; retrieval is lexical over uploaded docs only.
- No rate-comparison engine; no supplier comparison.
- No structured decision-option comparison (options are free text).
- No material transaction history.
- No automated test suite exists in the repo.
- Single-file frontend makes maintenance harder but is functional.

## 11. Risks of modifying existing functionality

- `page.tsx` is dense minified-style JSX; careless edits can break the whole UI. Changes must be surgical.
- `project_snapshot`/`boq_check` feed the AI context; changing their shape affects chat answers.
- SQLite `create_all` will not alter existing tables — new columns need additive `ALTER TABLE` guards.
- Existing `materials` rows must be preserved when introducing a transaction ledger (backfill, no double counting).
- Expense `payment_status` values are lowercase strings (`paid`, `pending`, `part_paid`); keep API payloads unchanged.

## 12. Recommended implementation order

1. Deterministic financial calculations + budget summary + tests (P0).
2. Document classification + invoice-section extraction + tests (P0).
3. Agent prompt hardening (evidence categories, Tamil, deterministic figures) (P0/P1).
4. Typography + dropdowns + form resets + technical-text removal (P1 UX).
5. Material transaction ledger with safe backfill (P2).
6. BOQ variance %, decision comparison view, material history UI (P2).
7. Source registry metadata module (P1, metadata only — no copyrighted text).
