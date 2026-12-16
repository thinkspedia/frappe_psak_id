import frappe
from frappe.model.workflow import apply_workflow
from frappe.utils import add_days, now_datetime

from frappe_psak_id.psak_id.doctype.psak_id_financial_statement.psak_id_financial_statement import (
	reopen_statement,
)
from frappe_psak_id.psak_id.doctype.psak_id_fiscal_reconciliation.psak_id_fiscal_reconciliation import (
	DOCTYPE,
	ReconciliationNotReady,
	copy_adjustments,
	correct_reconciliation,
	refresh_reconciliation,
	set_return_reason,
)
from frappe_psak_id.psak_id.fiscal_adjustments import may_be_final_income
from frappe_psak_id.psak_id.fiscal_mapping import DOCTYPE as MAPPING
from frappe_psak_id.tests.test_fiscal import COMPANY, FiscalTestCase
from frappe_psak_id.tests.utils import make_fiscal_year

IGNORE_TEST_RECORD_DEPENDENCIES = [
	"Company",
	"Fiscal Year",
	"Currency",
	"User",
	"PSAK ID Fiscal Account",
	"PSAK ID Financial Statement",
	"PSAK ID Fiscal Reconciliation",
	"Workflow State",
]
test_ignore = IGNORE_TEST_RECORD_DEPENDENCIES

USERS = {
	"PSAK ID - Accounting - Staff": "psak-fiscal-staff@example.com",
	"PSAK ID - Accounting - Head": "psak-fiscal-head@example.com",
	"PSAK ID - CFO": "psak-fiscal-cfo@example.com",
	"PSAK ID - Auditor": "psak-fiscal-auditor@example.com",
}
STAFF, HEAD, CFO, AUDITOR = USERS.values()


def adjustment(line, adjustment_type, amount, code=None, **values):
	return {
		"fiscal_account": line,
		"adjustment_type": adjustment_type,
		"adjustment_code": code,
		"amount": amount,
		"difference_type": "Permanent",
		"explanation": "Worked out from the ledger",
		**values,
	}


class TestPSAKIDFiscalReconciliation(FiscalTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for role, user in USERS.items():
			if not frappe.db.exists("User", user):
				frappe.get_doc(
					{"doctype": "User", "email": user, "first_name": role, "send_welcome_email": 0}
				).insert().add_roles(role)

	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.set_user, "Administrator")
		self._map(
			"1D",
			cash="1101",
			capital="3102",
			sales="4021",
			interest="4511",
			salary="5311",
			depreciation="5314",
		)
		self._post("2035-01-05", "cash", 1000, "capital")
		self._post("2035-02-01", "cash", 900, "sales")
		self._post("2035-02-01", "cash", 200, "interest")
		self._post("2035-04-01", "salary", 100, "cash")
		self._post("2035-04-01", "depreciation", 60, "cash")

	def _make(self, *adjustments, year=None):
		return frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"company": COMPANY,
				"tax_year": year or self.year,
				"adjustments": list(adjustments),
			}
		).insert()

	def _apply(self, user, doc, action):
		frappe.set_user(user)
		try:
			return apply_workflow(frappe.get_doc(DOCTYPE, doc.name), action)
		finally:
			frappe.set_user("Administrator")

	def _approve(self, doc):
		for user, action in ((STAFF, "Submit for Review"), (HEAD, "Send to CFO"), (CFO, "Approve")):
			doc = self._apply(user, doc, action)
		return doc

	def _refused(self, doc, text, user=STAFF, action="Submit for Review"):
		with self.assertRaisesRegex(frappe.ValidationError, text):
			self._apply(user, doc, action)

	def test_amounts_and_adjustments(self):
		doc = self._make(
			adjustment("1D-5311", "Positive", 50, "FPO-06"),
			adjustment("1D-5311", "Positive", 30, "FPO-08"),
			adjustment("1D-5314", "Negative", 40, "FNE-02", difference_type="Temporary"),
			adjustment("1D-4511", "Final Tax", 200),
			adjustment("1D-5311", "Positive", 1, "FPO-11"),
		)
		self.assertEqual(doc.name, f"PSAK-FR-_TPFI-{self.year}")
		self.assertEqual((doc.sector, doc.workflow_state, doc.blocking_issues), ("1D", "Draft", 0))
		lines = {row.account_code: row for row in doc.lines}
		self.assertEqual(lines["5311"].fiscal, 19)
		self.assertEqual(lines["5311"].adjustment_codes, "FPO-06, FPO-08, FPO-11")
		self.assertEqual((lines["5314"].fiscal, lines["4511"].fiscal), (100, 0))
		self.assertEqual((doc.commercial_profit, doc.fiscal_net_income), (940, 900 - 19 - 100))
		self.assertEqual((doc.pl_difference, doc.bs_difference), (0, 0))
		self.assertEqual(
			frappe.parse_json(lines["5311"].accounts), [{"account": self.accounts.salary, "amount": 100}]
		)
		self.assertFalse(doc.warnings)

	def test_lines_cannot_be_set_by_hand(self):
		doc = self._make()
		rows = [row.name for row in doc.lines]
		doc.lines[5].commercial = 12345
		doc.fiscal_net_income = 1
		doc.save()
		self.assertNotIn(12345, [row.commercial for row in doc.lines])
		self.assertEqual(doc.fiscal_net_income, 940)
		# The rows stay, so the change history shows what changed
		self.assertEqual([row.name for row in doc.lines], rows)

	def test_one_reconciliation_per_year(self):
		self._make()
		self.assertRaises(frappe.DuplicateEntryError, self._make)

	def test_unusable_adjustments_are_refused(self):
		for row, text in (
			(adjustment("1D-5311", "Positive", 5, "FNE-02"), "starts with FPO-"),
			(adjustment("1D-5311", "Negative", 5), "starts with FNE-"),
			(adjustment("1D-4800", "Positive", 5, "FPO-12"), "takes no adjustment"),
			(adjustment("1D-1101", "Positive", 5, "FPO-12"), "takes no adjustment"),
			(adjustment("1A-5311", "Positive", 5, "FPO-12"), "not a line of sector 1D"),
		):
			with self.assertRaisesRegex(frappe.ValidationError, text):
				self._make(row)

	def test_incomplete_adjustments_block_the_review(self):
		doc = self._make(
			adjustment("1D-5311", "Positive", 0, "FPO-06"),
			adjustment("1D-5314", "Negative", -4, "FNE-02", difference_type=None),
			adjustment("1D-4021", "Positive", 4, "FPO-12", explanation=" "),
		)
		self.assertEqual(doc.blocking_issues, 4)
		self._refused(doc, "row 1: enter the amount")
		self._refused(doc, "row 2: enter a positive amount")
		self._refused(doc, "row 2: choose whether")
		self._refused(doc, "row 3: explain")

	def test_income_is_not_taken_out_twice(self):
		doc = self._make(
			adjustment("1D-4511", "Final Tax", 200), adjustment("1D-4511", "Negative", 1, "FNE-01")
		)
		self._refused(doc, "4511 .*FNE-01 included")
		doc.reload()
		doc.adjustments[0].amount = 199
		doc.save()
		self.assertFalse(doc.blocking_issues)
		self.assertIn("FPO-11", doc.warnings)

	def test_unmapped_accounts_block_the_review_by_name(self):
		frappe.delete_doc(
			MAPPING, frappe.db.get_value(MAPPING, {"company": COMPANY, "account": self.accounts.salary})
		)
		doc = self._make()
		self._refused(doc, f"Map these accounts.*{self.accounts.salary}")
		self.assertIn("Profit and Loss", doc.check_messages)

	def test_hints_stop_when_the_adjustment_is_there(self):
		doc = self._make()
		self.assertIn(self.accounts.interest, doc.hints)
		self.assertIn("FPO-09", doc.hints)
		doc.append("adjustments", adjustment("1D-4511", "Final Tax", 200))
		doc.append("adjustments", adjustment("1D-5314", "Negative", 4, "FNE-02"))
		doc.save()
		self.assertFalse(doc.hints)

	def test_names_of_income_often_under_final_tax(self):
		for name in (
			"Jasa Giro",
			"Pendapatan Bunga Deposito",
			"Pendapatan Bunga",
			"Interest Income",
			"Bank Interest",
			"Pendapatan Sewa Gedung",
			"Penghasilan Sewa",
			"Rental Income",
			"Office Rent Income",
		):
			self.assertTrue(may_be_final_income(name), name)
		for name in (
			"Pendapatan Jasa",
			"Pendapatan Sewa Kendaraan",
			"Pendapatan Sewa Alat Berat",
			"Equipment Rental Income",
			"Car Rental Income",
			"Current Income",
			"Disinterest Income",
		):
			self.assertFalse(may_be_final_income(name), name)

	def test_approval_locks_the_content_and_the_mapping(self):
		doc = self._approve(self._make())
		self.assertEqual((doc.docstatus, doc.workflow_state), (1, "Approved"))
		self.assertEqual((doc.prepared_by, doc.reviewed_by, doc.approved_by), (STAFF, HEAD, CFO))

		doc.append("adjustments", adjustment("1D-5311", "Positive", 5, "FPO-06"))
		self.assertRaises(frappe.UpdateAfterSubmitError, doc.save)
		doc = frappe.get_doc(DOCTYPE, doc.name)
		self.assertRaisesRegex(frappe.ValidationError, "Use Correct", doc.cancel)

		mapping = frappe.get_doc(MAPPING, {"company": COMPANY, "account": self.accounts.salary})
		mapping.fiscal_account = "1D-5399"
		self.assertRaisesRegex(frappe.ValidationError, "locked", mapping.save)
		self.assertRaisesRegex(frappe.ValidationError, "locked", mapping.delete)

	def test_content_is_locked_during_the_review(self):
		doc = self._apply(STAFF, self._make(), "Submit for Review")
		frappe.set_user(STAFF)
		doc = frappe.get_doc(DOCTYPE, doc.name)
		doc.append("adjustments", adjustment("1D-5311", "Positive", 5, "FPO-06"))
		self.assertRaises(frappe.PermissionError, doc.save)
		frappe.set_user(HEAD)
		doc = frappe.get_doc(DOCTYPE, doc.name)
		doc.append("adjustments", adjustment("1D-5311", "Positive", 5, "FPO-06"))
		doc.save()
		self.assertEqual(doc.fiscal_net_income, 945)
		# An adjustment of the reviewer is no change of the ledger
		self.assertEqual(self._apply(HEAD, doc, "Send to CFO").workflow_state, "Approval CFO")

	def test_ledger_change_after_the_review(self):
		doc = self._apply(STAFF, self._make(), "Submit for Review")
		doc = self._apply(HEAD, doc, "Send to CFO")
		self._post("2035-05-01", "salary", 7, "cash")
		self._refused(doc, "changed after the review, on lines .*5311", CFO, "Approve")

	def test_sending_back_needs_a_reason(self):
		doc = self._apply(STAFF, self._make(), "Submit for Review")
		self._refused(doc, "reason", HEAD, "Return to Draft")
		frappe.set_user(STAFF)
		self.assertRaises(frappe.PermissionError, set_return_reason, doc.name, "No")
		frappe.set_user(HEAD)
		set_return_reason(doc.name, "Add the penalties")
		doc = self._apply(HEAD, doc, "Return to Draft")
		self.assertEqual((doc.workflow_state, doc.return_reason), ("Draft", "Add the penalties"))
		self.assertFalse(self._apply(STAFF, doc, "Submit for Review").return_reason)

	def test_correction_keeps_the_approved_version(self):
		doc = self._approve(self._make(adjustment("1D-5311", "Positive", 5, "FPO-06")))
		frappe.set_user(STAFF)
		self.assertRaises(frappe.PermissionError, correct_reconciliation, doc.name, "Penalty")
		frappe.set_user(HEAD)
		self.assertRaises(frappe.MandatoryError, correct_reconciliation, doc.name, " ")
		amendment = frappe.get_doc(DOCTYPE, correct_reconciliation(doc.name, "Penalty"))
		frappe.set_user("Administrator")
		doc.reload()
		self.assertEqual((doc.docstatus, doc.workflow_state, doc.fiscal_net_income), (2, "Cancelled", 945))
		self.assertEqual(
			(amendment.amended_from, amendment.revision_no, amendment.correction_reason),
			(doc.name, 1, "Penalty"),
		)
		self.assertEqual((amendment.workflow_state, amendment.approved_by), ("Draft", None))
		self.assertEqual(amendment.fiscal_net_income, 945)
		# The mapping is open again until the correction is approved
		frappe.get_doc(MAPPING, {"company": COMPANY, "account": self.accounts.salary}).save()

	def test_adjustments_of_an_earlier_year_come_without_amounts(self):
		self._make(adjustment("1D-5311", "Positive", 5, "FPO-06"), adjustment("1D-4511", "Final Tax", 200))
		later = self._make(adjustment("1D-5311", "Positive", 3, "FPO-06"), year=make_fiscal_year(2036))
		self.assertEqual(copy_adjustments(later.name)["copied"], 1)
		later.reload()
		self.assertEqual(
			[(row.fiscal_account, row.adjustment_type, row.amount) for row in later.adjustments],
			[("1D-5311", "Positive", 3), ("1D-4511", "Final Tax", 0)],
		)
		self.assertEqual(later.adjustments[1].explanation, "Worked out from the ledger")
		# Nothing is earlier than the first one
		first = frappe.db.get_value(DOCTYPE, {"company": COMPANY, "tax_year": self.year})
		self.assertRaisesRegex(frappe.ValidationError, "earlier tax year", copy_adjustments, first)

	def test_ledger_changes_after_the_final_statement_are_explained(self):
		doc = self._make()
		self.assertFalse(doc.financial_statement)
		# Only these fields matter here; the approval of a statement has its own tests
		statement = frappe.get_doc(
			{
				"doctype": "PSAK ID Financial Statement",
				"company": COMPANY,
				"periodicity": "Annual",
				"comparative": "None",
				"from_date": "2035-01-01",
				"to_date": "2035-12-31",
				"docstatus": 1,
				"approved_on": add_days(now_datetime(), 1),
				"name": "_Test PSAK Fiscal Statement",
			}
		)
		statement.db_insert()
		refresh_reconciliation(doc.name)
		doc.reload()
		self.assertEqual(doc.financial_statement, statement.name)
		self.assertFalse(doc.ledger_changes)

		statement.db_set("approved_on", add_days(now_datetime(), -1))
		refresh_reconciliation(doc.name)
		doc.reload()
		self.assertIn("5 vouchers", doc.ledger_changes)
		self._refused(doc, "Explanation of the Changes")
		doc.reload()
		doc.ledger_change_note = "Audit adjustments"
		doc.save()
		self._approve(doc)
		# The approved reconciliation does not keep the statement from being reopened
		frappe.get_doc(statement.doctype, reopen_statement(statement.name, "Audit adjustments"))
		self.assertEqual(frappe.db.get_value(statement.doctype, statement.name, "docstatus"), 2)

	def test_permissions(self):
		doc = self._make()
		frappe.set_user(AUDITOR)
		self.assertTrue(doc.has_permission("read"))
		self.assertFalse(doc.has_permission("write"))
		self.assertRaises(frappe.PermissionError, refresh_reconciliation, doc.name)
		frappe.set_user(HEAD)
		self.assertFalse(frappe.has_permission(DOCTYPE, "create"))
		self.assertFalse(doc.has_permission("cancel"))
