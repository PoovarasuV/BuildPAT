# BuildPAT — Implementation Report

Date: 2026-12-22. Follows `docs/BUILD_PAT_IMPLEMENTATION_AUDIT.md`.

## What was implemented

### P0 — Deterministic financial calculations
- New `backend/app/calculations.py`: all money math in `Decimal`, rounded to paise (`ROUND_HALF_UP`).
- `budget_summary()`: project budget, BOQ calculated/quoted totals, recorded/paid/pending expenses, remaining budget on both commitment and paid bases, with an explicit `basis` string.
- `expense_totals()`: splits paid / pending / part-paid; part-paid rows without a recorded paid amount are treated as fully outstanding (never invented).
- `Expense.paid_amount_inr` column added via additive migration; API validates paid ≤ total.
- `financial_summary` injected into every chat context and the `/dashboard` response. The system prompt now forbids the model from doing its own money arithmetic.

### P0 — Document intelligence
- New `backend/app/docintel.py`: deterministic document classification (invoice/quotation/BOQ/PO/contract/receipt/mixed), invoice-section isolation, regex invoice extraction, verbatim-figure validation, robust LLM-JSON parsing.
- `POST /documents/{id}/extract-invoice` now: classifies → isolates the invoice section → deterministic extraction → optional LLM enrichment restricted to that section → clears any figure not found verbatim in the section.
- `GET /documents/{id}/classify` added.
- **Verified on the real uploaded file** (`BuildPAT_Sample_BOQ_Quotation.pdf`): classified `mixed_document`, invoice section isolated to lines 69–77, extracted `total_inr = 50000` (the actual invoice) instead of the previous incorrect ₹9,70,000 BOQ subtotal.

### P0/P1 — Agent prompt
- Six evidence categories: RECORDED FACT, CALCULATION, SOURCE-VERIFIED INFORMATION, ESTIMATE, ASSUMPTION, UNKNOWN.
- "Verified" claims now require an identified source; remembered prices are ESTIMATE at best.
- Tamil guidance: natural Tamil, correct construction terms, no repetition.
- Money rules: quote `financial_summary` figures exactly.

### P1 — Knowledge source registry
- `backend/app/knowledge.py`: metadata-only registry (BIS IS 456, NBC 2016, CPWD specs, TN PWD SOR, GST rules) with topics/URLs/applicability notes. No copyrighted standard text stored. Matching source pointers are injected into chat context with instructions to cite only when actually used.

### P2 — Material transaction ledger
- `MaterialTransaction` model (signed quantity deltas), additive backfill of existing materials (verified: Cement 100+50−120 = 30 bags available, matching prior aggregate).
- Endpoints: `POST/GET /materials/{id}/transactions`, `GET /material-transactions`.
- Stock list now derives `available_qty` from the ledger; low-stock flags use it.
- Materials tab: stock-movement form + history table.

### P1 — UX
- Typography: full `globals.css` rewrite with design tokens; body 15px, minimum readable sizes, larger headings/tables/inputs.
- Dropdowns with "Other…" custom entry (new `Combo` component) for: building type, BOQ unit, material name/unit, quality stage, chosen option.
- All forms reset after successful save; file inputs cleared after upload.
- Technical status text removed ("Qwen3 8B · Local", "AI online", "Local AI · Connected"); replaced with user-facing "Assistant ready/unavailable".
- BOQ table: Difference + Diff % columns, largest discrepancy marked.
- Costs tab: Paid / Pending / Budget remaining from `financial_summary`.
- Decisions: option comparison cards with chosen option highlighted.
- Expense form: paid-amount field for part-paid; status/category dropdowns.

## Verified
- 23 backend unit tests pass (`backend/tests/test_buildpat.py`, stdlib unittest, in-memory DB).
- `tsc --noEmit` clean; `npm run build` succeeds.
- Migration applied to the real `buildpat.db`: `paid_amount_inr` column + `material_transactions` table + backfill; all existing rows preserved.
- Live API smoke test: `/dashboard` returns `financial_summary`; `/materials` returns ledger-derived stock; `/material-transactions` returns history; `/documents/1/classify` → `mixed_document`; `/documents/1/extract-invoice` → total ₹50,000.
- Live chat: English budget question answered with exact deterministic figures (₹6,000,000 remaining, correct grouping); Tamil question answered in natural Tamil with correct figures.

## Not verified / limitations
- Streaming chat path (`/chat/stream`) not re-tested end-to-end after changes (shares the same `build_messages` context).
- Site-photo vision flow unchanged; `OLLAMA_VISION_MODEL` still unset by default.
- LLM invoice enrichment depends on Ollama availability; deterministic extraction works without it.
- `parseOptions` decision comparison is heuristic — works for "Option A: …" style text; free-form options fall back to plain display.
- No OCR, no DWG/CAD/BIM, no live market rates — unchanged honesty boundaries.
- Alembic still not introduced; additive `_ensure_schema()` guards remain the migration mechanism.

## Files changed
- `backend/app/calculations.py` (new), `backend/app/docintel.py` (new), `backend/app/knowledge.py` (new), `backend/app/agent.py` (rewritten), `backend/app/models.py`, `backend/app/main.py`
- `backend/tests/test_buildpat.py` (new)
- `frontend/app/page.tsx`, `frontend/app/globals.css`
- `README.md`, `docs/BUILD_PAT_IMPLEMENTATION_AUDIT.md` (new), this report
