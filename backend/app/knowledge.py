"""Construction knowledge source registry.

Stores METADATA about authoritative sources only — titles, identifiers, dates,
URLs and applicability. No copyrighted standard text is stored or redistributed.
When a user asks a technical question, matching source pointers are injected
into the chat context so the model can cite them honestly as references the
owner should consult, never as proof the model 'read' the standard.
"""
import re

SOURCES = [
    {
        "id": "bis-sp-34",
        "title": "Safety Code for Plain and Reinforced Concrete Structures",
        "organisation": "Bureau of Indian Standards (BIS)",
        "identifier": "IS 456",
        "edition": "2000 ( reaffirmed )",
        "topics": ["concrete", "rcc", "reinforcement", "structural", "column", "beam", "slab", "foundation"],
        "url": "https://www.services.bis.gov.in/php/BIS_2.0/bisconnect/standard_review/Standard_review/Isdetails?ID=MTQzOQ==",
        "applicability": "Plain and reinforced concrete design and construction in India",
        "note": "Standard text is copyrighted by BIS; consult the official document. Do not quote clauses from memory.",
    },
    {
        "id": "nbc-2016",
        "title": "National Building Code of India 2016",
        "organisation": "Bureau of Indian Standards (BIS)",
        "identifier": "SP 7:2016",
        "edition": "2016",
        "topics": ["building", "fire", "electrical", "plumbing", "ventilation", "accessibility", "safety"],
        "url": "https://www.bis.gov.in/standards",
        "applicability": "Building regulations and construction practice across India",
        "note": "Part-wise publication; verify the specific part for the topic.",
    },
    {
        "id": "cpwd-general-specs",
        "title": "CPWD General Specifications for Building Works",
        "organisation": "Central Public Works Department (CPWD)",
        "identifier": "General Specifications for Building Works",
        "edition": "2023 edition (verify current)",
        "topics": ["workmanship", "materials", "concrete", "masonry", "finishes", "measurement"],
        "url": "https://cpwd.gov.in",
        "applicability": "Government building works; widely used as a workmanship benchmark for private work",
        "note": "Edition changes; always confirm the edition applicable to the contract.",
    },
    {
        "id": "tn-pwd-sor",
        "title": "Tamil Nadu PWD Schedule of Rates",
        "organisation": "Public Works Department, Government of Tamil Nadu",
        "identifier": "SOR (district-wise)",
        "edition": "Updated periodically — check current district schedule",
        "topics": ["rates", "estimate", "boq", "material", "labour", "cost"],
        "url": "https://www.tnpwd.gov.in",
        "applicability": "Government rate benchmark for Tamil Nadu; NOT a guaranteed private-market price",
        "note": "Rates vary by district, zone and edition. Private quotations differ by specification, location, transport and margin.",
    },
    {
        "id": "gst-invoice-rules",
        "title": "GST invoice and tax invoice requirements",
        "organisation": "CBIC / GSTN",
        "identifier": "CGST Rules 2017, Rule 46",
        "edition": "As amended",
        "topics": ["invoice", "gst", "tax", "supplier", "hsn", "payment"],
        "url": "https://www.cbic.gov.in",
        "applicability": "Tax invoice fields and compliance for goods/services in India",
        "note": "Verify current rules; this is a pointer, not legal advice.",
    },
]

def search_sources(query: str, limit: int = 3) -> list:
    """Return source metadata matching query terms. Never returns standard text."""
    terms = set(re.findall(r"[a-z]+", (query or "").lower()))
    if not terms:
        return []
    scored = []
    for s in SOURCES:
        hay = set(re.findall(r"[a-z]+", (s["title"] + " " + s["organisation"] + " " + " ".join(s["topics"])).lower()))
        score = len(terms & hay)
        if score:
            scored.append((score, s))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [s for _, s in scored[:limit]]

def sources_context(query: str) -> dict:
    matches = search_sources(query)
    return {
        "reference_sources": matches,
        "instruction": ("These are pointers to authoritative sources, not extracted standard text. "
                        "Cite them by title/identifier only when relevant. If you did not actually use a source, do not cite it. "
                        "For rates or clauses, say the owner should verify the current official document."),
    }
