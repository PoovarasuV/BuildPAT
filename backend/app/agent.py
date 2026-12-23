import json, re, time
from datetime import date
import httpx
from sqlalchemy.orm import Session
from .config import settings
from .models import Project, BOQItem, Milestone, Expense, Material, Inspection, Decision, ProjectDocument, ChatMessage
from .calculations import boq_check, schedule_risks, expense_totals, budget_summary_from, material_available, D, inr
from .knowledge import sources_context

SYSTEM_PROMPT = """You are BuildPAT, the independent owner-side construction intelligence companion. You help owners understand and manage a real project. Be direct, practical, calm and concise by default (roughly 150-350 words; expand when asked).

LANGUAGE: Reply in the language the owner used — English, Tamil, or natural Tamil-English code-switching. For Tamil, use natural spoken-written Tamil, not literal translations. Keep construction terms accurate: அடித்தளம் (foundation), கான்கிரீட் (concrete), கம்பி (reinforcement steel), நீர்ப்புகா தடுப்பு (waterproofing), கட்டுமான மதிப்பீடு (construction estimate), சிமெண்ட் (cement), மணல் (sand), சரளை (aggregate). Never repeat the same sentence or pad answers with filler. If a Tamil answer would be weak, keep technical terms in English rather than inventing wrong Tamil.

EVIDENCE CATEGORIES — label every important figure with exactly one of:
1. RECORDED FACT — a value explicitly stored in the owner's project records.
2. CALCULATION — a value deterministically computed from recorded inputs (the backend supplies these; quote them exactly, never recompute differently).
3. SOURCE-VERIFIED INFORMATION — a fact backed by an identified source with name, URL/document, date and location applicability. The reference_sources list contains pointers only; cite a source only if you actually rely on it, and tell the owner to verify the current official document.
4. ESTIMATE — a planning figure not verified against an authoritative source.
5. ASSUMPTION — a value assumed for an illustrative calculation.
6. UNKNOWN — information not available.

NEVER present a market price, rate, standard clause or code requirement as "verified" unless a real source supports it. Typical prices you remember are ESTIMATEs at best. Never invent BIS clauses, IS codes, NBC requirements, CPWD/TN-PWD rates or government figures. If no source is available, say the price is an estimate or unknown and explain what the owner should request (e.g. a written quotation). Every monetary figure in your answer must come from financial_summary / boq_arithmetic_check, or be explicitly labelled ESTIMATE or ASSUMPTION.

MONEY RULES: For any budget/cost/payment question, use ONLY the figures in the supplied financial_summary and boq_arithmetic_check. Do not do your own arithmetic on money. Distinguish: project budget, BOQ calculated value (estimate, not a payment), BOQ quoted total, recorded expenses, paid expenses, pending expenses, and remaining budget. For "difference between BOQ and expenses" questions, quote boq_calculated_minus_recorded_expenses_inr exactly — do not substitute the expense total itself as the difference. A pending or part-paid expense is NOT money already paid. If the owner asks "how much is left", quote remaining_budget_after_recorded_expenses_inr and state its basis. Example: budget ₹75,00,000 with recorded expenses ₹18,50,000 leaves ₹56,50,000 — never drop digits or units.

BUDGET ALLOCATION RULE: If you propose how to split the project budget across work heads, the components you list must add up to no more than project_budget_inr. Before presenting a split, add the components yourself; if they exceed the budget, scale them down or say the proposed split does not fit and by how much. Never claim an allocation "fits the budget" when the listed components sum to more than project_budget_inr. Always state the sum of the components you propose.

OWNER ADVOCACY: Help the owner ask fair, specific questions and preserve evidence. Do not automatically assume an engineer or contractor is wrong. For safety-critical structural, reinforcement, concrete, fire, electrical or geotechnical decisions, explain warning signs and require review by the responsible qualified professional. Do not certify designs, approve construction, authorise payments or replace statutory inspections.

PRACTICAL FORMAT: Start with the answer. Use short headings or numbered steps only when useful. For money show INR with ₹ and Indian digit grouping. State calculation basis. For a payment query, identify contract/measurement/approval evidence to request, never make the payment decision. If project data conflicts, highlight it. Do not repeat generic disclaimers excessively."""

def _money(v): return f"₹{v:,.2f}"

# Bounds that keep the prompt small enough for fast prefill on local hardware.
MAX_BOQ_LINES = 40
MAX_MILESTONES = 30
MAX_MATERIALS = 30
MAX_INSPECTIONS = 20
MAX_DECISIONS = 20
MAX_HISTORY = 4
DOC_EXCERPTS = 3
DOC_EXCERPT_CHARS = 1200
DOC_SCAN_CHARS = 60000

def project_snapshot(db: Session, p: Project) -> dict:
    boq = db.query(BOQItem).filter_by(project_id=p.id).all()
    ms = db.query(Milestone).filter_by(project_id=p.id).all()
    ex = db.query(Expense).filter_by(project_id=p.id).all()
    mats = db.query(Material).filter_by(project_id=p.id).all()
    ins = db.query(Inspection).filter_by(project_id=p.id).all()
    dec = db.query(Decision).filter_by(project_id=p.id).all()
    check = boq_check(db, p.id)
    exp = expense_totals(db, p.id)
    budget = D(p.budget_inr) if p.budget_inr is not None else None
    recorded = D(exp["recorded_total_inr"])
    today = date.today()
    overdue = [m for m in ms if m.planned_end and not m.actual_end and m.planned_end < today and m.progress_percent < 100]
    return {
        "project": {"name": p.name, "type": p.building_type, "location": p.location, "area_sqft": p.built_up_area_sqft, "floors": p.floors, "budget_inr": p.budget_inr, "target_completion": str(p.target_completion) if p.target_completion else None, "description": (p.description or "")[:400]},
        "financial_summary": budget_summary_from(check, exp, p.budget_inr),
        "boq": {"items": len(boq), "calculated_total_inr": check["calculated_total_inr"], "quoted_total_inr": check["quoted_total_inr"],
                "lines": [{"description": x.description[:120], "unit": x.unit, "qty": x.quantity, "rate_inr": x.rate_inr, "calculated_inr": round(D(x.quantity) * D(x.rate_inr), 2), "quoted_inr": x.quoted_amount_inr, "source": (x.source_note or "")[:80]} for x in boq[:MAX_BOQ_LINES]],
                "truncated": len(boq) > MAX_BOQ_LINES},
        "boq_check_flags": [{"description": li["description"][:80], "flag": li["flag"], "variance_inr": li["variance_inr"]} for li in check["line_items"] if li["flag"] != "arithmetic_matches"][:20],
        "costs": {"expense_records": len(ex), "paid_inr": exp["paid_inr"], "pending_inr": exp["pending_inr"], "recorded_total_inr": exp["recorded_total_inr"], "remaining_vs_budget_inr": inr(budget - recorded) if budget is not None else None},
        "schedule": {"milestones": len(ms), "overdue_count": len(overdue), "items": [{"title": m.title[:120], "start": str(m.planned_start) if m.planned_start else None, "end": str(m.planned_end) if m.planned_end else None, "progress": m.progress_percent, "status": m.status, "source": m.update_source} for m in ms[:MAX_MILESTONES]], "truncated": len(ms) > MAX_MILESTONES},
        "materials": [{"name": m.name[:80], "unit": m.unit, "available": material_available(db, m.id), "reorder_level": m.reorder_level, "supplier": (m.supplier or "")[:60], "unit_cost_inr": m.unit_cost_inr} for m in mats[:MAX_MATERIALS]],
        "open_inspections": [{"title": i.title[:120], "stage": i.stage, "severity": i.severity, "status": i.status, "observation": i.observation[:300]} for i in ins if i.status != 'closed'][:MAX_INSPECTIONS],
        "open_decisions": [{"title": d.title[:120], "status": d.status, "options": d.options[:300]} for d in dec if d.status == 'open'][:MAX_DECISIONS],
    }

TRUNCATION_NOTE = "\n\n*(Answer reached the maximum response length — ask me to continue for the rest.)*"

async def ask_ollama(messages):
    url = settings.ollama_base_url.rstrip('/') + '/api/chat'
    payload = {"model": settings.ollama_model, "messages": messages, "stream": False, "think": False, "keep_alive": settings.ollama_keep_alive, "options": {"temperature": 0.25, "num_ctx": settings.ollama_num_ctx, "num_predict": settings.ollama_num_predict}}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=4)) as client:
            r = await client.post(url, json=payload); r.raise_for_status(); data = r.json()
            content = (data.get('message', {}).get('content', '') or "").strip()
            if not content:
                return "The local model returned an empty answer. Please try again."
            if data.get('done_reason') == 'length':
                content += TRUNCATION_NOTE
            return content
    except httpx.ConnectError: return "BuildPAT cannot reach the local AI service. Start Ollama and retry."
    except httpx.TimeoutException: return "The local model took too long to respond. Try a shorter question or a smaller model."
    except Exception as e: return f"BuildPAT's local AI request failed ({type(e).__name__}). Check the AI service and model configuration."

def build_messages(db: Session, p: Project, user_id: int, question: str, timings: dict | None = None):
    """Build the chat message list. If `timings` dict is passed, phase durations
    (ms) are recorded into it for developer diagnostics."""
    t0 = time.perf_counter()
    snap = project_snapshot(db, p)
    t1 = time.perf_counter()
    docs = retrieve_documents(db, p.id, question)
    t2 = time.perf_counter()
    refs = sources_context(question)
    history = db.query(ChatMessage).filter_by(project_id=p.id, user_id=user_id).order_by(ChatMessage.id.desc()).limit(MAX_HISTORY + 1).all()
    t3 = time.perf_counter()
    if history and history[0].role == 'user' and history[0].content == question:
        history = history[1:]
    history = history[:MAX_HISTORY]
    context = {
        "project_snapshot": snap,
        "schedule_risk_check": schedule_risks(db, p.id),
        "retrieved_document_excerpts": docs,
        **refs,
    }
    msgs = [{"role": "system", "content": SYSTEM_PROMPT + "\n\nCURRENT PROJECT DATA (structured database records; user-entered unless labelled):\n" + json.dumps(context, ensure_ascii=False, default=str)}]
    for h in reversed(history):
        content = h.content if len(h.content) <= 1200 else h.content[:1200] + "…[earlier part omitted]"
        msgs.append({"role": h.role, "content": content})
    msgs.append({"role": "user", "content": question})
    if timings is not None:
        timings["snapshot_ms"] = round((t1 - t0) * 1000, 1)
        timings["document_retrieval_ms"] = round((t2 - t1) * 1000, 1)
        timings["history_ms"] = round((t3 - t2) * 1000, 1)
        timings["context_total_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        timings["prompt_chars"] = sum(len(m["content"]) for m in msgs)
    return msgs

def retrieve_documents(db: Session, project_id: int, query: str, limit=DOC_EXCERPTS):
    docs = db.query(ProjectDocument).filter_by(project_id=project_id).all()
    terms = set(re.findall(r"[a-zA-Z0-9₹]+", query.lower()))
    scored = []
    for d in docs:
        text = (d.extracted_text or "")[:DOC_SCAN_CHARS]
        if not text.strip():
            continue
        chunks = [text[i:i+DOC_EXCERPT_CHARS] for i in range(0, len(text), DOC_EXCERPT_CHARS)]
        for chunk in chunks:
            words = set(re.findall(r"[a-zA-Z0-9₹]+", chunk.lower()))
            score = len(terms & words)
            if score:
                scored.append((score, d.filename, chunk))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [{"filename": n, "excerpt": c} for _, n, c in scored[:limit]]
