"""Document intelligence: classification, section detection and invoice extraction.

Design rules:
- Classify the document before extracting.
- Isolate the invoice section; never treat a quotation/BOQ subtotal as an
  invoice total.
- Deterministic regex extraction runs first; the LLM may enrich line items but
  every money figure it returns must appear verbatim in the invoice section,
  otherwise it is flagged as unverified.
- Output is always a draft for human verification.
"""
import json
import re
from typing import Optional

DOC_TYPES = ["invoice", "quotation", "boq", "purchase_order", "contract", "payment_receipt", "mixed_document", "unknown"]

_INVOICE_HINTS = ["invoice", "tax invoice", "bill no", "invoice no", "invoice number", "gst invoice"]
_QUOTE_HINTS = ["quotation", "quote", "estimate", "proforma", "offer"]
_BOQ_HINTS = ["bill of quantities", "boq", "item rate", "schedule of quantities", "quantity rate"]
_PO_HINTS = ["purchase order", "p.o.", "po no", "po number"]
_CONTRACT_HINTS = ["agreement", "contract", "terms and conditions", "work order"]
_RECEIPT_HINTS = ["receipt", "payment received", "acknowledgement of payment"]

_MONEY_RE = re.compile(r"(?:₹|rs\.?|inr)\s*([0-9][0-9,]*(?:\.\d{1,2})?)", re.IGNORECASE)
_NUM_RE = re.compile(r"[0-9][0-9,]*(?:\.\d{1,2})?")

def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower())

def _score(text_l: str, hints) -> int:
    return sum(1 for h in hints if h in text_l)

def classify_document(text: str, filename: str = "") -> dict:
    """Deterministic document-type classification from text + filename."""
    t = _norm(text or "")
    name = _norm(filename or "")
    scores = {
        "invoice": _score(t, _INVOICE_HINTS) + _score(name, ["invoice", "inv"]),
        "quotation": _score(t, _QUOTE_HINTS) + _score(name, ["quotation", "quote", "estimate"]),
        "boq": _score(t, _BOQ_HINTS) + _score(name, ["boq"]),
        "purchase_order": _score(t, _PO_HINTS) + _score(name, ["po", "purchase"]),
        "contract": _score(t, _CONTRACT_HINTS) + _score(name, ["contract", "agreement"]),
        "payment_receipt": _score(t, _RECEIPT_HINTS) + _score(name, ["receipt"]),
    }
    positive = {k: v for k, v in scores.items() if v > 0}
    if not positive:
        return {"document_type": "unknown", "signals": scores, "warnings": ["No clear document-type signals found; treat all extracted fields as unverified."]}
    ranked = sorted(positive.items(), key=lambda kv: kv[1], reverse=True)
    top, top_score = ranked[0]
    second_score = ranked[1][1] if len(ranked) > 1 else 0
    # Mixed when two unrelated strong signals coexist (e.g. quotation + invoice)
    if len(ranked) > 1 and second_score >= max(1, top_score // 2):
        return {"document_type": "mixed_document", "signals": scores,
                "warnings": ["This document appears to contain multiple document sections (e.g. quotation and invoice). Extract each section separately."]}
    warnings = []
    if top_score <= 1:
        warnings.append("Classification confidence is low; verify manually.")
    return {"document_type": top, "signals": scores, "warnings": warnings}

def find_invoice_section(text: str) -> dict:
    """Locate the invoice portion of a (possibly mixed) document.

    Strategy: find lines/positions mentioning invoice headings; take a window
    around the strongest cluster. Returns section text + provenance.
    """
    if not text or not text.strip():
        return {"found": False, "section_text": "", "reason": "Document has no extractable text."}
    lines = text.split("\n")
    hits = []
    for i, line in enumerate(lines):
        low = line.lower()
        if any(h in low for h in _INVOICE_HINTS):
            hits.append(i)
    if not hits:
        return {"found": False, "section_text": "", "reason": "No invoice heading or invoice reference found in the document."}
    # Cluster hits: choose the cluster with the most hits; window = cluster ± context
    best_start, best_end, best_count = hits[0], hits[0], 0
    i = 0
    while i < len(hits):
        j = i
        while j + 1 < len(hits) and hits[j + 1] - hits[j] <= 8:
            j += 1
        count = j - i + 1
        if count > best_count:
            best_count, best_start, best_end = count, hits[i], hits[j]
        i = j + 1
    start = max(0, best_start - 1)
    end = min(len(lines), best_end + 40)
    section = "\n".join(lines[start:end])
    return {"found": True, "section_text": section,
            "reason": f"Invoice section located around line {best_start + 1} ({best_count} invoice reference(s)).",
            "line_range": [start + 1, end]}

def _parse_money(s: str) -> Optional[float]:
    try:
        return float(s.replace(",", ""))
    except (ValueError, AttributeError):
        return None

def _money_values(text: str) -> list:
    return [v for v in (_parse_money(m.group(1)) for m in _MONEY_RE.finditer(text)) if v is not None]

def deterministic_invoice_extract(section_text: str) -> dict:
    """Regex-based extraction of core invoice fields. Conservative: null when unsure."""
    out = {
        "supplier_name": None, "invoice_number": None, "invoice_date": None,
        "gstin": None, "place_of_supply": None,
        "subtotal_inr": None, "cgst_inr": None, "sgst_inr": None, "igst_inr": None,
        "total_inr": None, "due_date": None,
        "line_items": [], "uncertainties": [],
    }
    text = section_text or ""
    # Invoice number: 'invoice no' / 'inv no' / 'bill no' followed by token.
    # Iterate matches and reject keyword-like captures (invoice/date/total...).
    blacklist = {"invoice", "date", "no", "number", "total", "amount", "supplier", "bill", "tax"}
    invnum_re = re.compile(r"(?:invoice|inv|bill)\b\s*(?:(?:no\.?|number|#)\s*[:\-]?\s*|[:\-#]\s*)([A-Za-z0-9][A-Za-z0-9\-/]{2,})", re.IGNORECASE)
    for m in invnum_re.finditer(text):
        cand = m.group(1).strip().rstrip(".,;")
        if cand.lower() in blacklist or cand.lower().startswith("invoice"):
            continue
        if not re.search(r"[A-Za-z]", cand) and len(cand) < 4:
            continue
        out["invoice_number"] = cand
        break
    # Dates: dd/mm/yyyy, dd-mm-yyyy, or '22 December 2026'
    m = re.search(r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\b", text)
    if m:
        out["invoice_date"] = m.group(1)
    else:
        m = re.search(r"\b(\d{1,2}\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{4})\b", text, re.IGNORECASE)
        if m:
            out["invoice_date"] = m.group(1)
    # GSTIN
    m = re.search(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][A-Z0-9]Z[A-Z0-9]\b", text)
    if m:
        out["gstin"] = m.group(0)
    # Supplier: line after 'supplier'/'from'/'sold by'/'billed by'
    m = re.search(r"\b(?:supplier|sold by|billed by|from)\b\s*[:\-]?\s*\n?\s*([A-Za-z0-9 &.,()'-]{3,80})", text, re.IGNORECASE)
    if m:
        out["supplier_name"] = m.group(1).strip()
    # Labelled totals. Word-boundary guard prevents 'subtotal' matching 'total'.
    def labelled(*labels):
        for lab in labels:
            pat = r"(?<![A-Za-z])" + re.escape(lab) + r"(?![A-Za-z])" + r"[^₹\n]{0,20}(?:₹|rs\.?|inr)?\s*([0-9][0-9,]*(?:\.\d{1,2})?)"
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                return _parse_money(m.group(1))
        return None
    out["subtotal_inr"] = labelled("subtotal", "sub total", "taxable amount", "taxable value")
    out["cgst_inr"] = labelled("cgst", "c.g.s.t")
    out["sgst_inr"] = labelled("sgst", "s.g.s.t", "utgst")
    out["igst_inr"] = labelled("igst", "i.g.s.t")
    out["total_inr"] = labelled("grand total", "total amount", "invoice total", "net payable", "amount payable", "total")
    # Fallback: if no labelled total, use the LAST money value in the section
    # (invoice totals conventionally appear at the end, after line items).
    if out["total_inr"] is None:
        vals = _money_values(text)
        if vals:
            out["total_inr"] = vals[-1]
            out["uncertainties"].append("Total amount was inferred as the last monetary figure in the invoice section; verify against the original.")
    # Line items: lines containing a money value
    items = []
    for line in text.split("\n"):
        vals = _money_values(line)
        if vals and len(line.strip()) > 3:
            items.append({"description": re.sub(r"[₹]\s*[0-9,]+(?:\.\d+)?", "", line).strip()[:120],
                          "amount_inr": vals[-1]})
    out["line_items"] = items[:25]
    if not out["invoice_number"]:
        out["uncertainties"].append("Invoice number not found.")
    if out["total_inr"] is None:
        out["uncertainties"].append("No invoice total could be determined; do not assume one.")
    return out

def figures_present_in(text: str, value) -> bool:
    """Check a numeric claim appears verbatim (allowing comma/format variants)."""
    if value is None:
        return False
    try:
        v = float(str(value).replace(",", ""))
    except (ValueError, TypeError):
        return False
    for m in _MONEY_RE.finditer(text or ""):
        if _parse_money(m.group(1)) == v:
            return True
    # also allow bare numbers with same value
    for m in _NUM_RE.finditer(text or ""):
        if _parse_money(m.group(0)) == v:
            return True
    return False

def validate_invoice_fields(fields: dict, section_text: str) -> dict:
    """Flag any money/date field whose value does not appear in the section."""
    warnings = []
    money_keys = ["subtotal_inr", "cgst_inr", "sgst_inr", "igst_inr", "total_inr", "due_date"]
    for k in money_keys:
        v = fields.get(k)
        if v is not None and k != "due_date" and not figures_present_in(section_text, v):
            warnings.append(f"{k}={v} was not found verbatim in the invoice section; treat as unverified.")
            fields[k] = None
    for item in fields.get("line_items") or []:
        amt = item.get("amount_inr")
        if amt is not None and not figures_present_in(section_text, amt):
            item["amount_inr"] = None
            warnings.append("A line-item amount was not found verbatim in the invoice section and was cleared.")
    return {"fields": fields, "warnings": warnings}

def parse_llm_json(raw: str) -> Optional[dict]:
    """Robustly parse a JSON object from an LLM response."""
    if not raw:
        return None
    text = raw.strip()
    # strip code fences
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.MULTILINE).strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            return None
    return None
