import frappe
from frappe.model.workflow import apply_workflow

from frappe_psak_id.psak_id.doctype.psak_id_management_performance_measure.psak_id_management_performance_measure import (
	revise_measure,
	set_return_reason,
	stop_measure,
)
from frappe_psak_id.tests.utils import IntegrationTestCase, get_account, make_company

COMPANY = "_Test PSAK Measure Company"
DOCTYPE = "PSAK ID Management Performance Measure"
USERS = {
	"PSAK ID - Accounting - Staff": "psak-measure-staff@example.com",
	"PSAK ID - Accounting - Head": "psak-measure-head@example.com",
	"PSAK ID - CFO": "psak-measure-cfo@example.com",
	"PSAK ID - Auditor": "psak-measure-auditor@example.com",
}
IMPAIRMENT = "Impairment Losses (Reversals)"


def adjustment(source_type, source, direction="Exclude", **values):
	fieldname = frappe.scrub(source_type)
	return {
		"label_id": source,
		"label_en": source,
		"direction": direction,
		"source_type": source_type,
		fieldname: source,
		"tax_treatment": "Statutory Rate",
		**values,
	}


def natures(*names):
	return [adjustment("Expense Nature", name) for name in names]


class TestManagementPerformanceMeasure(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_company(COMPANY, "_TPMM")
		if not frappe.db.exists("PSAK ID Company Policy", COMPANY):
			frappe.get_doc({"doctype": "PSAK ID Company Policy", "company": COMPANY}).insert()
		for role, user in USERS.items():
			if not frappe.db.exists("User", user):
				frappe.get_doc(
					{"doctype": "User", "email": user, "first_name": role, "send_welcome_email": 0}
				).insert().add_roles(role)

	def setUp(self):
		frappe.db.delete(DOCTYPE, {"company": COMPANY})
		self.set_policy(adoption_date="2026-01-01", main_business_investing=0)
		self.addCleanup(frappe.set_user, "Administrator")

	def set_policy(self, **values):
		frappe.db.set_value("PSAK ID Company Policy", COMPANY, values)

	def make(self, adjustments=None, **values):
		return frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"company": COMPANY,
				"label_id": "EBITDA Disesuaikan",
				"label_en": "Adjusted EBITDA",
				"base_subtotal": "PL-SUB-OP",
				"valid_from": "2026-01-01",
				"public_communication": "Annual report",
				"purpose": "Shows the result before long-term asset costs.",
				"calculation": "Operating profit before depreciation and amortisation.",
				"adjustments": natures("Depreciation", "Amortisation")
				if adjustments is None
				else adjustments,
				**values,
			}
		)

	def approve(self, doc):
		return apply_workflow(apply_workflow(doc, "Send to CFO"), "Approve")

	def assert_refused(self, text, adjustments=None, exc=frappe.ValidationError, **values):
		with self.assertRaisesRegex(exc, text):
			self.make(adjustments, **values).insert()

	def test_defaults_present_the_measure_in_quarterly_and_annual_statements(self):
		doc = self.make().insert()
		self.assertTrue(doc.name.startswith("PSAK-MPM-_TPMM-"))
		self.assertEqual(
			(doc.workflow_state, doc.show_in_monthly, doc.show_in_quarterly, doc.show_in_annual),
			("Draft", 0, 1, 1),
		)
		self.assertFalse(doc.change_note_required)

	def test_at_least_one_kind_of_statement(self):
		self.assert_refused("at least one kind", show_in_quarterly=0, show_in_annual=0)

	def test_base_is_a_subtotal_of_psak_118(self):
		self.make(base_subtotal="PL-SUB-GP").insert()
		self.assert_refused("Choose a subtotal", base_subtotal="PL-OP-REV", label_id="B", label_en="B")
		self.assert_refused("Choose a subtotal", base_subtotal="FP-SUB-TA", label_id="C", label_en="C")

	def test_operating_profit_before_depreciation_is_not_a_measure(self):
		self.assert_refused("before depreciation", natures("Depreciation", "Amortisation", IMPAIRMENT))
		# The same subtotal reached from another base is refused too
		investing = [adjustment("Report Line", line) for line in ("PL-INV-ASSOC", "PL-INV-INC")]
		self.assert_refused(
			"before depreciation",
			natures("Depreciation", "Amortisation", IMPAIRMENT) + investing,
			base_subtotal="PL-SUB-PBFT",
		)
		# Leaving out credit losses as well makes it a measure: they are not impairments of PSAK 236
		self.make(natures("Depreciation", "Amortisation", IMPAIRMENT, "Other")).insert()

	def test_other_subtotals_of_psak_118_are_not_measures(self):
		self.assert_refused("associates", [adjustment("Report Line", "PL-INV-ASSOC", "Include")])
		self.assert_refused(
			"associates", [adjustment("Report Line", "PL-INV-INC")], base_subtotal="PL-SUB-PBFT"
		)
		self.assert_refused(
			"before income taxes",
			[adjustment("Report Line", "PL-TAX"), adjustment("Report Line", "PL-DISC")],
			base_subtotal="PL-SUB-PL",
		)

	def test_lines_follow_the_main_business_activity(self):
		income = [adjustment("Report Line", "PL-INV-INC", "Include"), *natures("Depreciation")]
		self.make(income).insert()
		# An investing entity presents this income in operating profit, so it cannot be added again
		follows = frappe.db.get_value("PSAK ID Report Line", "PL-INV-INC", "follows_operating")
		self.assertTrue(follows)
		self.set_policy(main_business_investing=1)
		self.assert_refused("count it twice", income, label_id="B", label_en="B")

	def test_direction_matches_the_base(self):
		self.assert_refused("cannot be excluded", [adjustment("Report Line", "PL-FIN-INT")])
		self.assert_refused("count it twice", [adjustment("Report Line", "PL-OP-GA", "Include")])

	def test_sources(self):
		self.assert_refused("not a subtotal", [adjustment("Report Line", "PL-SUB-GP")])
		self.assert_refused(
			"income or expense account", [adjustment("Account", get_account(COMPANY, "Cash"))]
		)
		self.assert_refused(
			"income or expense account", [adjustment("Account", get_account(COMPANY, "Indirect Expenses"))]
		)
		self.assert_refused("already adjusted", natures("Depreciation", "Depreciation"))
		self.assert_refused("choose the Account", [adjustment("Account", None)], exc=frappe.MandatoryError)
		row = adjustment("Account", get_account(COMPANY, "Sales"), report_line="PL-OP-REV")
		self.assertIsNone(self.make([row]).insert().adjustments[0].report_line)

	def test_tax_treatment(self):
		def rows(**values):
			return [adjustment("Expense Nature", "Depreciation", **values)]

		self.assert_refused("tax rate above 0", rows(tax_treatment="Custom Rate"))
		self.assert_refused("no tax effect", rows(tax_treatment="No Tax Effect"), exc=frappe.MandatoryError)
		doc = self.make(rows(tax_rate=15, no_tax_reason="Final Tax")).insert()
		self.assertEqual((doc.adjustments[0].tax_rate, doc.adjustments[0].no_tax_reason), (0, None))

	def test_label_is_unique_while_the_measure_is_used(self):
		doc = self.approve(self.make().insert())
		self.assert_refused("Revise that measure", exc=frappe.DuplicateEntryError)
		stop_measure(doc.name, "2026-07-01", "No longer communicated", "The note no longer presents it")
		self.make(valid_from="2026-08-01").insert()

	def test_measure_added_after_the_first_year_is_explained(self):
		doc = self.make(valid_from="2027-01-01").insert()
		self.assertTrue(doc.change_note_required)
		with self.assertRaises(frappe.MandatoryError):
			apply_workflow(doc, "Send to CFO")
		doc.reload()
		doc.update({"change_reason": "New in the annual report", "change_explanation": "Comparatives added"})
		doc.save()
		self.assertEqual(apply_workflow(doc, "Send to CFO").workflow_state, "Approval CFO")

	def test_return_needs_a_reason(self):
		doc = apply_workflow(self.make().insert(), "Send to CFO")
		with self.assertRaises(frappe.MandatoryError):
			apply_workflow(doc, "Return to Draft")
		set_return_reason(doc.name, "Name the press release")
		doc.reload()
		doc = apply_workflow(doc, "Return to Draft")
		self.assertEqual((doc.workflow_state, doc.return_reason), ("Draft", "Name the press release"))
		self.assertIsNone(apply_workflow(doc, "Send to CFO").return_reason)

	def test_revision_keeps_the_approved_version(self):
		doc = self.approve(self.make().insert())
		self.assertEqual((doc.docstatus, doc.workflow_state), (1, "Approved"))
		self.assertEqual(doc.approved_by, "Administrator")
		with self.assertRaises(frappe.ValidationError):
			doc.cancel()

		with self.assertRaises(frappe.MandatoryError):
			revise_measure(doc.name, "2026-04-01", " ")
		amendment = frappe.get_doc(DOCTYPE, revise_measure(doc.name, "2026-04-01", "Add restructuring"))
		doc.reload()
		self.assertEqual((doc.docstatus, doc.workflow_state), (2, "Cancelled"))
		self.assertEqual(
			(
				amendment.amended_from,
				amendment.workflow_state,
				amendment.change_reason,
				amendment.approved_by,
			),
			(doc.name, "Draft", "Add restructuring", None),
		)
		self.assertEqual(len(amendment.adjustments), 2)
		with self.assertRaises(frappe.MandatoryError):
			apply_workflow(amendment, "Send to CFO")

		amendment.reload()
		amendment.valid_from = "2025-12-31"
		with self.assertRaisesRegex(frappe.ValidationError, "Start on that date or later"):
			amendment.save()

	def test_stop_using(self):
		doc = self.approve(self.make(valid_from="2026-03-01").insert())
		with self.assertRaises(frappe.MandatoryError):
			stop_measure(doc.name, "2026-07-01", "No longer communicated", "")
		with self.assertRaisesRegex(frappe.ValidationError, "valid from"):
			stop_measure(doc.name, "2026-02-01", "Reason", "Effects")
		stop_measure(doc.name, "2026-07-01", "No longer communicated", "The note no longer presents it")
		doc.reload()
		self.assertEqual((str(doc.stopped_from), doc.docstatus), ("2026-07-01", 1))
		with self.assertRaises(frappe.ValidationError):
			revise_measure(doc.name, "2026-08-01", "Too late")

	def test_dates_inside_a_final_statement_are_refused(self):
		statement = frappe.get_doc(
			{
				"doctype": "PSAK ID Financial Statement",
				"name": "_Test PSAK Measure Final",
				"company": COMPANY,
				"from_date": "2026-03-01",
				"to_date": "2026-03-31",
				"docstatus": 1,
			}
		)
		statement.db_insert()
		self.addCleanup(frappe.db.delete, statement.doctype, {"name": statement.name})
		self.assert_refused("final until", valid_from="2026-03-31")
		self.make(valid_from="2026-04-01").insert()

	def test_head_defines_and_only_the_cfo_approves(self):
		frappe.set_user(USERS["PSAK ID - Accounting - Head"])
		doc = apply_workflow(self.make().insert(), "Send to CFO")
		with self.assertRaises(frappe.ValidationError):
			apply_workflow(doc, "Approve")
		frappe.set_user(USERS["PSAK ID - CFO"])
		self.assertFalse(frappe.has_permission(DOCTYPE, "create"))
		doc = apply_workflow(frappe.get_doc(DOCTYPE, doc.name), "Approve")
		self.assertEqual(doc.approved_by, USERS["PSAK ID - CFO"])

		for role in ("PSAK ID - Accounting - Staff", "PSAK ID - Auditor"):
			frappe.set_user(USERS[role])
			self.assertTrue(frappe.has_permission(DOCTYPE, "read", doc.name))
			self.assertFalse(frappe.has_permission(DOCTYPE, "write", doc.name))
			with self.assertRaises(frappe.PermissionError):
				revise_measure(doc.name, "2026-04-01", "Not allowed")

		frappe.set_user(USERS["PSAK ID - Accounting - Head"])
		amendment = revise_measure(doc.name, "2026-04-01", "Allowed")
		self.assertEqual(frappe.db.get_value(DOCTYPE, amendment, "workflow_state"), "Draft")

	def test_head_cannot_change_what_the_cfo_is_reading(self):
		doc = apply_workflow(self.make().insert(), "Send to CFO")
		frappe.set_user(USERS["PSAK ID - Accounting - Head"])
		for change in ({"purpose": "Changed"}, {"adjustments": natures("Depreciation")}):
			waiting = frappe.get_doc(DOCTYPE, doc.name).update(change)
			with self.assertRaisesRegex(frappe.PermissionError, "PSAK ID - CFO"):
				waiting.save()
		with self.assertRaises(frappe.PermissionError):
			set_return_reason(doc.name, "Not mine to return")

		frappe.set_user(USERS["PSAK ID - CFO"])
		waiting = frappe.get_doc(DOCTYPE, doc.name)
		waiting.purpose = "Reworded by the CFO"
		waiting.save()
		self.assertEqual(apply_workflow(waiting, "Approve").workflow_state, "Approved")
