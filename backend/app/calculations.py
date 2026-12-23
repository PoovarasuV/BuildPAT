"""Deterministic financial and schedule calculations for BuildPAT.

All money math uses Decimal and rounds to 2 dp (INR paise) with ROUND_HALF_UP.
The LLM must never perform these calculations itself; results are injected
into the chat context as authoritative figures.
"""
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from datetime import date
import json
from sqlalchemy.orm import Session
from .models import Project, BOQItem, Milestone, Expense, Material, MaterialTransaction

CENT = Decimal("0.01")

def D(value) -> Decimal:
    """Convert a stored float/str/None to Decimal safely."""
    if value is None:
        return Decimal("0")
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal("0")

def inr(value) -> float:
    """Round a Decimal/number to 2 dp and return float for JSON."""
    return float(D(value).quantize(CENT, rounding=ROUND_HALF_UP))

def boq_line_calc(quantity, rate_inr, quoted_amount_inr=None) -> dict:
    """Deterministic BOQ line arithmetic."""
    qty, rate = D(quantity), D(rate_inr)
    calculated = qty * rate
    quoted = D(quoted_amount_inr) if quoted_amount_inr is not None else None
    variance = (quoted - calculated) if quoted is not None else None
    variance_pct = None
    if variance is not None and calculated != 0:
        variance_pct = float((variance / calculated * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    if quoted is None:
        flag = "quote_missing"
    elif abs(variance) <= Decimal("1"):
        flag = "arithmetic_matches"
    else:
        flag = "quote_mismatch"
    return {
        "calculated_inr": inr(calculated),
        "quoted_inr": inr(quoted) if quoted is not None else None,
        "variance_inr": inr(variance) if variance is not None else None,
        "variance_pct": variance_pct,
        "flag": flag,
    }

def boq_check(db: Session, project_id: int) -> dict:
    rows = db.query(BOQItem).filter_by(project_id=project_id).all()
    out = []
    calc_total = Decimal("0")
    quoted_total = Decimal("0")
    for x in rows:
        c = boq_line_calc(x.quantity, x.rate_inr, x.quoted_amount_inr)
        calc_total += D(x.quantity) * D(x.rate_inr)
        quoted_total += D(x.quoted_amount_inr) if x.quoted_amount_inr is not None else D(x.quantity) * D(x.rate_inr)
        out.append({
            "id": x.id,
            "description": x.description,
            "unit": x.unit,
            "quantity": x.quantity,
            "rate_inr": x.rate_inr,
            **c,
        })
    return {
        "line_items": out,
        "calculated_total_inr": inr(calc_total),
        "quoted_total_inr": inr(quoted_total),
        "basis": "quantity × rate; arithmetic validation only, not market-rate validation",
    }

def expense_totals(db: Session, project_id: int) -> dict:
    """Split expenses into paid / pending / part-paid buckets.

    paid_inr      = full 'paid' amounts + recorded paid_amount_inr of part-paid rows
    pending_inr   = 'pending' amounts + unpaid remainder of part-paid rows
                    (when paid_amount_inr is missing, the whole amount is treated
                    as outstanding — we never invent a paid portion)
    recorded_total_inr = sum of every expense amount (commitment basis)
    """
    rows = db.query(Expense).filter_by(project_id=project_id).all()
    paid = Decimal("0")
    pending = Decimal("0")
    recorded = Decimal("0")
    part_paid_missing = 0
    for x in rows:
        amt = D(x.amount_inr)
        recorded += amt
        status = (x.payment_status or "").lower()
        if status == "paid":
            paid += amt
        elif status == "pending":
            pending += amt
        elif status == "part_paid":
            pa = getattr(x, "paid_amount_inr", None)
            if pa is None:
                pending += amt
                part_paid_missing += 1
            else:
                pad = D(pa)
                paid += pad
                pending += max(Decimal("0"), amt - pad)
        else:
            # Unknown status: count as recorded commitment, flag as pending-ish
            pending += amt
    return {
        "expense_records": len(rows),
        "recorded_total_inr": inr(recorded),
        "paid_inr": inr(paid),
        "pending_inr": inr(pending),
        "part_paid_records_missing_amount": part_paid_missing,
    }

def budget_summary_from(check: dict, exp: dict, budget_inr) -> dict:
    """Pure budget summary from already-computed boq_check/expense_totals results."""
    budget = D(budget_inr) if budget_inr is not None else None
    recorded = D(exp["recorded_total_inr"])
    return {
        "project_budget_inr": inr(budget) if budget is not None else None,
        "boq_calculated_total_inr": check["calculated_total_inr"],
        "boq_quoted_total_inr": check["quoted_total_inr"],
        "total_recorded_expenses_inr": exp["recorded_total_inr"],
        "paid_expenses_inr": exp["paid_inr"],
        "pending_expenses_inr": exp["pending_inr"],
        "remaining_budget_after_recorded_expenses_inr": inr(budget - recorded) if budget is not None else None,
        "remaining_budget_after_paid_expenses_inr": inr(budget - D(exp["paid_inr"])) if budget is not None else None,
        "boq_calculated_minus_recorded_expenses_inr": inr(D(check["calculated_total_inr"]) - recorded),
        "basis": ("remaining_budget_after_recorded_expenses = project budget − all recorded expenses "
                  "(paid + pending + part-paid commitment basis). BOQ totals are estimates, not payments. "
                  "Part-paid rows without a recorded paid amount are treated as fully outstanding."),
    }

def budget_summary(db: Session, p: Project) -> dict:
    """Authoritative budget figures. All money questions must use this."""
    check = boq_check(db, p.id)
    exp = expense_totals(db, p.id)
    return budget_summary_from(check, exp, p.budget_inr)

def schedule_risks(db: Session, project_id: int) -> dict:
    today = date.today()
    rows = db.query(Milestone).filter_by(project_id=project_id).all()
    risks = []
    by_id = {m.id: m for m in rows}
    for m in rows:
        try:
            predecessors = json.loads(m.predecessor_ids or "[]")
        except Exception:
            predecessors = []
        blocked = [by_id[x].title for x in predecessors if x in by_id and (by_id[x].progress_percent < 100 and not by_id[x].actual_end)]
        missing = [x for x in predecessors if x not in by_id]
        if blocked:
            risks.append({"milestone": m.title, "risk": "predecessor_incomplete", "detail": "Recorded predecessor activities are not complete: " + ", ".join(blocked)})
        if missing:
            risks.append({"milestone": m.title, "risk": "predecessor_missing", "detail": "Unknown predecessor IDs: " + ", ".join(map(str, missing))})
        if not m.planned_end:
            risks.append({"milestone": m.title, "risk": "baseline_date_missing", "detail": "Cannot assess slippage without a planned end date."})
        elif m.planned_end < today and not m.actual_end and m.progress_percent < 100:
            risks.append({"milestone": m.title, "risk": "overdue", "planned_end": str(m.planned_end), "progress": m.progress_percent})
    return {"as_of": str(today), "reviewed": len(rows), "risks": risks, "note": "Rule-based flags from recorded dates; not a resource-loaded critical-path forecast."}

def material_available(db: Session, material_id: int) -> float:
    """Available stock derived from the transaction ledger."""
    total = db.query(MaterialTransaction).filter_by(material_id=material_id).all()
    return round(sum(t.quantity for t in total), 3)
