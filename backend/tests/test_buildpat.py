"""Backend tests for BuildPAT deterministic calculations and document intelligence.
Run:  cd backend && .venv/bin/python -m unittest discover -s tests -v
Uses an isolated in-memory SQLite database; never touches real user data.
"""
import os, sys, unittest
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.pop("DATABASE_URL", None)  # avoid shell-level postgres override

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.database import Base
from app.models import User, Project, BOQItem, Expense, Material, MaterialTransaction
from app.calculations import boq_line_calc, boq_check, expense_totals, budget_summary, material_available, D, inr
from app.docintel import classify_document, find_invoice_section, deterministic_invoice_extract, validate_invoice_fields, parse_llm_json, figures_present_in


def make_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


class TestBOQCalc(unittest.TestCase):
    def test_multiplication(self):
        c = boq_line_calc(10, 250.5, 2600)
        self.assertEqual(c["calculated_inr"], 2505.0)
        self.assertEqual(c["variance_inr"], 95.0)
        self.assertEqual(c["flag"], "quote_mismatch")

    def test_match(self):
        c = boq_line_calc(5, 100, 500)
        self.assertEqual(c["flag"], "arithmetic_matches")
        self.assertEqual(c["variance_inr"], 0.0)

    def test_missing_quote(self):
        c = boq_line_calc(3, 100, None)
        self.assertEqual(c["flag"], "quote_missing")
        self.assertIsNone(c["variance_inr"])

    def test_variance_pct(self):
        c = boq_line_calc(100, 100, 12000)  # calc 10000, quoted 12000 → +20%
        self.assertAlmostEqual(c["variance_pct"], 20.0, places=2)

    def test_zero_denominator(self):
        c = boq_line_calc(0, 100, 500)
        self.assertIsNone(c["variance_pct"])  # no division by zero

    def test_rounding(self):
        c = boq_line_calc(3, 33.333, None)
        self.assertEqual(c["calculated_inr"], 100.0)  # 99.999 → 100.00


class TestExpensesAndBudget(unittest.TestCase):
    def setUp(self):
        self.db = make_db()
        self.u = User(phone="9999999999", password_hash="x")
        self.db.add(self.u); self.db.commit()
        self.p = Project(owner_id=self.u.id, name="T", budget_inr=6000000)
        self.db.add(self.p); self.db.commit()

    def test_budget_remaining_example(self):
        # Spec example: ₹60,00,000 budget, ₹13,40,000 expenses → ₹46,60,000 left
        self.db.add(Expense(project_id=self.p.id, category="Materials", description="a", amount_inr=1340000, payment_status="paid"))
        self.db.commit()
        s = budget_summary(self.db, self.p)
        self.assertEqual(s["remaining_budget_after_recorded_expenses_inr"], 4660000.0)
        self.assertEqual(s["remaining_budget_after_paid_expenses_inr"], 4660000.0)

    def test_paid_pending_part_paid_split(self):
        self.db.add(Expense(project_id=self.p.id, category="M", description="paid", amount_inr=1000, payment_status="paid"))
        self.db.add(Expense(project_id=self.p.id, category="M", description="pend", amount_inr=2000, payment_status="pending"))
        self.db.add(Expense(project_id=self.p.id, category="M", description="part", amount_inr=3000, payment_status="part_paid", paid_amount_inr=1000))
        self.db.add(Expense(project_id=self.p.id, category="M", description="part2", amount_inr=4000, payment_status="part_paid", paid_amount_inr=None))
        self.db.commit()
        t = expense_totals(self.db, self.p.id)
        self.assertEqual(t["recorded_total_inr"], 10000.0)
        self.assertEqual(t["paid_inr"], 2000.0)      # 1000 paid + 1000 part-paid portion
        self.assertEqual(t["pending_inr"], 8000.0)   # 2000 pending + 2000 part remainder + 4000 unknown part-paid
        self.assertEqual(t["part_paid_records_missing_amount"], 1)

    def test_empty_expenses(self):
        t = expense_totals(self.db, self.p.id)
        self.assertEqual(t["recorded_total_inr"], 0.0)
        s = budget_summary(self.db, self.p)
        self.assertEqual(s["remaining_budget_after_recorded_expenses_inr"], 6000000.0)

    def test_no_budget(self):
        self.p.budget_inr = None; self.db.commit()
        s = budget_summary(self.db, self.p)
        self.assertIsNone(s["remaining_budget_after_recorded_expenses_inr"])

    def test_large_inr_and_rounding(self):
        self.db.add(Expense(project_id=self.p.id, category="M", description="big", amount_inr=12345678.99, payment_status="paid"))
        self.db.commit()
        t = expense_totals(self.db, self.p.id)
        self.assertEqual(t["paid_inr"], 12345678.99)

    def test_boq_check_integration(self):
        self.db.add(BOQItem(project_id=self.p.id, description="steel", unit="kg", quantity=100, rate_inr=72, quoted_amount_inr=5000))
        self.db.commit()
        c = boq_check(self.db, self.p.id)
        self.assertEqual(c["calculated_total_inr"], 7200.0)
        self.assertEqual(c["quoted_total_inr"], 5000.0)
        self.assertEqual(c["line_items"][0]["flag"], "quote_mismatch")
        self.assertAlmostEqual(c["line_items"][0]["variance_pct"], -30.56, places=1)


class TestMaterialLedger(unittest.TestCase):
    def test_signed_ledger(self):
        db = make_db()
        u = User(phone="8888888888", password_hash="x"); db.add(u); db.commit()
        p = Project(owner_id=u.id, name="M"); db.add(p); db.commit()
        m = Material(project_id=p.id, name="Cement", unit="bag", opening_qty=100, received_qty=50, used_qty=120, reorder_level=50)
        db.add(m); db.commit()
        db.add(MaterialTransaction(project_id=p.id, material_id=m.id, txn_type="opening_stock", quantity=100, unit="bag", user_id=u.id))
        db.add(MaterialTransaction(project_id=p.id, material_id=m.id, txn_type="received", quantity=50, unit="bag", user_id=u.id))
        db.add(MaterialTransaction(project_id=p.id, material_id=m.id, txn_type="consumed", quantity=-120, unit="bag", user_id=u.id))
        db.commit()
        self.assertEqual(material_available(db, m.id), 30.0)


# The mixed BOQ + invoice sample described in the test report.
MIXED_DOC = """BUILDQUOTATION
BOQ Materials
Cement ₹2,00,000
Steel ₹3,60,000
Sand ₹2,00,000
Aggregate ₹1,20,000
Bricks ₹90,000
Materials subtotal ₹9,70,000

INVOICE
Invoice number: TEST-INV-104
Invoice date: 22 December 2026
Supplier: Test Supplier
Description: Part payment towards cement supply
Quantity: 125 bags
Rate: ₹400 per bag
Amount: ₹50,000
Total: ₹50,000
"""

PURE_INVOICE = """TAX INVOICE
Invoice No: INV-2026-001
Date: 01/01/2026
Supplier: ABC Traders
Cement 50 bags @ ₹400 = ₹20,000
Total Amount ₹20,000
"""


class TestDocIntel(unittest.TestCase):
    def test_classify_mixed(self):
        c = classify_document(MIXED_DOC, "quotation.pdf")
        self.assertEqual(c["document_type"], "mixed_document")

    def test_classify_pure_invoice(self):
        c = classify_document(PURE_INVOICE, "inv.pdf")
        self.assertEqual(c["document_type"], "invoice")

    def test_invoice_section_isolation(self):
        sec = find_invoice_section(MIXED_DOC)
        self.assertTrue(sec["found"])
        self.assertIn("TEST-INV-104", sec["section_text"])
        self.assertIn("50,000", sec["section_text"])
        # The BOQ materials subtotal must NOT be treated as invoice total
        self.assertNotIn("9,70,000", sec["section_text"])

    def test_deterministic_extract_sample(self):
        sec = find_invoice_section(MIXED_DOC)["section_text"]
        f = deterministic_invoice_extract(sec)
        self.assertEqual(f["invoice_number"], "TEST-INV-104")
        self.assertEqual(f["total_inr"], 50000.0)   # NOT 970000
        self.assertEqual(f["supplier_name"], "Test Supplier")
        self.assertIn("22 December 2026", f["invoice_date"])

    def test_pure_invoice_extract(self):
        sec = find_invoice_section(PURE_INVOICE)["section_text"]
        f = deterministic_invoice_extract(sec)
        self.assertEqual(f["invoice_number"], "INV-2026-001")
        self.assertEqual(f["total_inr"], 20000.0)

    def test_no_invoice_section(self):
        sec = find_invoice_section("Just a plain note about the site progress and labour.")
        self.assertFalse(sec["found"])

    def test_validate_clears_invented_figures(self):
        sec = find_invoice_section(MIXED_DOC)["section_text"]
        bad = {"total_inr": 970000, "invoice_number": "TEST-INV-104", "line_items": [{"description": "x", "amount_inr": 970000}]}
        v = validate_invoice_fields(bad, sec)
        self.assertIsNone(v["fields"]["total_inr"])          # 9,70,000 not in invoice section → cleared
        self.assertTrue(any("not found verbatim" in w for w in v["warnings"]))
        self.assertIsNone(v["fields"]["line_items"][0]["amount_inr"])

    def test_figures_present(self):
        sec = find_invoice_section(MIXED_DOC)["section_text"]
        self.assertTrue(figures_present_in(sec, 50000))
        self.assertFalse(figures_present_in(sec, 970000))

    def test_parse_llm_json(self):
        self.assertEqual(parse_llm_json('{"a":1}'), {"a": 1})
        self.assertEqual(parse_llm_json('```json\n{"a":2}\n```'), {"a": 2})
        self.assertIsNone(parse_llm_json("not json at all"))
        self.assertIsNone(parse_llm_json(""))

    def test_missing_invoice_number_uncertainty(self):
        text = "INVOICE\nDate: 05/05/2025\nTotal ₹10,000\n"
        f = deterministic_invoice_extract(text)
        self.assertIsNone(f["invoice_number"])
        self.assertTrue(any("Invoice number not found" in u for u in f["uncertainties"]))


if __name__ == "__main__":
    unittest.main()
