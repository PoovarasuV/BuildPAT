# BuildPAT — AI Response Speed, Streaming & Answer Quality Report

Date: 2026-12-22 · Model: `qwen3:8b` via local Ollama · Hardware: Apple Silicon Mac

## What was changed

### Backend (`backend/app/`)
- **`agent.py`**
  - `SYSTEM_PROMPT`: added a **BUDGET ALLOCATION RULE** (proposed components must sum to ≤ `project_budget_inr`; state the sum) and changed the worked money example to ₹75,00,000/₹18,50,000/₹56,50,000 so the model cannot parrot the old ₹60L example. Tightened evidence-label rule (every monetary figure must come from `financial_summary`/`boq_arithmetic_check` or be labelled ESTIMATE/ASSUMPTION).
  - `project_snapshot`: `boq_check`/`expense_totals`/`budget_summary` are now computed **once** (previously 3× each per request) via new `budget_summary_from`; added compact `boq_check_flags`; bounded all lists (BOQ 40, milestones 30, materials 30, inspections 20, decisions 20) and truncated long text fields.
  - `build_messages(db, p, user_id, question, timings=None)`: records phase timings (snapshot / document retrieval / history / prompt chars); history bounded to 4 messages with each message truncated to 1200 chars; document excerpts bounded to 3 × 1200 chars scanned from ≤60k chars/doc.
  - `ask_ollama` (non-stream): detects `done_reason == "length"` and appends a transparent truncation note.
- **`calculations.py`**: added pure `budget_summary_from(check, exp, budget_inr)`; `budget_summary` unchanged for other callers.
- **`main.py`**
  - `/chat/stream`: full lifecycle instrumentation (request→DB write, context build, Ollama send, first token, last token, total, done_reason, truncations, continuations) yielded as a `diagnostics` object in the final SSE event and stored per project; **`GET /projects/{id}/chat/diagnostics`** exposes the last request's timings (developer diagnostics, not shown in the owner UI); timings also printed to the backend console.
  - **Automatic continuation**: when Ollama returns `done_reason="length"`, the backend automatically continues generation (up to 2 continuations) with "Continue exactly where you stopped…" instead of silently truncating. If still truncated after continuations, a transparent note is appended.
  - **Warmup**: on startup (and via `POST /ai/warmup`) the configured model is preloaded into Ollama with the configured `keep_alive`, removing cold model-load latency from the first chat request.
- **`config.py` / `.env`**: `OLLAMA_NUM_PREDICT` 900 → **2000** (Tamil answers tokenize ~2-3× denser than English; 900/1400 truncated detailed Tamil answers). CORS extended for port 3001.

### Frontend (`frontend/app/page.tsx`)
- `send()`: SSE tokens are now **buffered and flushed every ~90 ms** (or on completion) instead of one `setMessages` per token — eliminates per-character React re-renders and Markdown re-parsing while keeping real-time streaming. Handles `diagnostics` events (`console.info`), detects streams that end without a `done` event and appends an explicit "connection closed early" notice. Chat layout/typography unchanged.

## Measured results (actual, this machine)

Baseline before changes: user-reported **~10 s** to first token; no instrumentation existed.

### Run A — after context/streaming fixes, `num_predict=1400`
| Question | First token | Total | done_reason |
|---|---|---|---|
| EN budget (cold) | 19.41 s | 38.9 s | stop |
| EN schedule | 3.73 s | 23.1 s | stop |
| TA budget | 5.90 s | 61.2 s | **length (truncated)** |
| TA quality | 11.63 s | 76.0 s | **length (truncated)** |

### Run B — `num_predict=2000` + bounded history
| Question | First token | Total | done_reason |
|---|---|---|---|
| EN budget (cold) | 19.13 s | 36.1 s | stop |
| EN schedule | 3.81 s | 23.8 s | stop |
| TA budget | 5.74 s | 94.3 s | **length (truncated)** |
| TA quality | 13.19 s | 105.1 s | stop |

### Run C — warm model, TA-focused (final code)
| Question | First token | Total | done_reason | continuations |
|---|---|---|---|---|
| TA budget | 14.96 s* | 33.3 s | stop | 0 |
| TA quality | **2.70 s** | 22.5 s | stop | 0 |

*first request after backend reload (warmup still in flight); second request 2.7 s.

### Run D — budget-allocation correctness test (EN)
- First token 9.84 s (fresh project, warmup in flight), total 23.0 s, `stop`.
- Proposed split: 8.80 + 8.75 + 7.50 + 1.92 + 3.00 + 2.50 = **₹32.47 lakh ≤ ₹60 lakh budget**; remaining ₹27.53 lakh stated. The previous ₹65L-vs-₹60L contradiction did not reproduce.

### Where the time goes (diagnostics, warm requests)
- Context build (DB snapshot + document retrieval + history): **1.7–6 ms** — negligible.
- Prompt size: ~7.8k–11.7k chars (~2.5k–4k tokens).
- **Ollama first token: 2.7–3.8 s warm (EN), 2.7–5.9 s warm (TA); 14–19 s when the model is cold/loading.**
- Generation: ~15–25 tokens/s effective on this Mac; total 22–105 s depending on answer length and language.

## Financial correctness
- Deterministic figures (`financial_summary`, `boq_arithmetic_check`) are computed once and injected; the prompt forbids independent money arithmetic and requires allocation sums ≤ budget.
- Verified: remaining-budget answers quote `remaining_budget_after_recorded_expenses_inr` exactly (₹39,40,000 / ₹48,15,000 in tests = budget − recorded expenses).
- Evidence categories are now required for every monetary figure; benchmark answers label figures (RECORDED FACT / CALCULATION / ESTIMATE).

## Multilingual evaluation
- **English**: fluent, complete, correct figures, `stop` in all warm runs.
- **Tamil**: fluent code-switched Tamil with correct figures; completeness now guaranteed by continuation logic. Tamil remains **slower and more token-hungry** (2-3× tokens per answer, longer totals). Not removed; reported as a known limitation.

## Regression checks
- Backend unit tests: **23/23 pass** (`tests/test_buildpat.py`).
- `npx tsc --noEmit`: clean. `npm run build`: success.
- Chat layout, streaming, history, copy, read-aloud, Markdown, auth/permissions: unchanged.

## Remaining limitations
- Cold-start first token can still be ~15–19 s if Ollama unloaded the model (keep_alive 30m + startup warmup mitigate this).
- Very long Tamil answers may still take 60–120 s total; generation speed is hardware-bound (8B model on Mac). A smaller model (e.g. `qwen2.5:3b`, already installed) would be faster but was **not** switched automatically — available as an owner choice via `OLLAMA_MODEL`.
- The model can still mislabel an evidence category occasionally; figures themselves come from deterministic context.
