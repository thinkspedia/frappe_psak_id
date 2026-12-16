import frappe
from frappe.model.workflow import apply_workflow

from frappe_psak_id.psak_id.doctype.psak_id_financial_statement.psak_id_financial_statement import (
	StatementNotReady,
)
from frappe_psak_id.psak_id.doctype.psak_id_management_performance_measure.psak_id_management_performance_measure import (
	revise_measure,
	stop_measure,
)
from frappe_psak_id.psak_id.mpm import get_changes
from frappe_psak_id.tests.test_financial_statement import (
	close_period,
	make_mapping,
	make_policy,
	make_statement,
)
from frappe_psak_id.tests.test_management_performance_measure import DOCTYPE, adjustment
from frappe_psak_id.tests.utils import (
	IntegrationTestCase,
	get_account,
	make_account,
	make_company,
	make_fiscal_year,
	make_journal_entry,
)

COMPANY = "_Test PSAK Measures Company"
APRIL = ("2026-04-01", "2026-04-30")


class TestStatementMeasures(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_company(COMPANY, "_TPSM")
		make_fiscal_year(2025)
		make_fiscal_year(2026)
		make_policy(
			COMPANY,
			"2025-01-01",
			statutory_tax_rate=22,
			other_items_threshold_percent=0,
			other_items_threshold_amount=0,
		)
		frappe.db.delete("PSAK ID Account Mapping", {"company": COMPANY})
		cash = get_account(COMPANY, "Cash")
		sales = get_account(COMPANY, "Sales")
		cls.severance = make_account(COMPANY, "Measures Severance", "Indirect Expenses")
		cls.interest = make_account(COMPANY, "Measures Interest", "Indirect Expenses")
		for account, line, nature in (
			(cash, "FP-CA-CASH", None),
			(sales, "PL-OP-REV", None),
			(cls.severance, "PL-OP-GA", "Employee Benefits"),
			(cls.interest, "PL-FIN-INT", None),
		):
			make_mapping(COMPANY, account, line, valid_from="2025-01-01", expense_nature=nature)
		for posting_date, account, amount in (
			("2025-04-10", sales, -700_000),
			("2025-04-11", cls.severance, 50_000),
			("2026-04-10", sales, -1_000_000),
			("2026-04-11", cls.severance, 200_000),
			("2026-04-12", cls.interest, 30_000),
		):
			make_journal_entry(COMPANY, posting_date, account, amount, cash)

	def setUp(self):
		# Final statements and measures of one test would lock the period for the next
		frappe.db.savepoint("statement_measures")
		self.addCleanup(frappe.db.rollback, save_point="statement_measures")

	def make_measure(self, rows=None, approve=True, **values):
		label = values.pop("label", "Adjusted Operating Profit")
		doc = frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"company": COMPANY,
				"label_id": f"{label} (ID)",
				"label_en": label,
				"base_subtotal": "PL-SUB-OP",
				"valid_from": "2025-01-01",
				"show_in_monthly": 1,
				"public_communication": "Annual report",
				"purpose": "Purpose",
				"calculation": "Calculation",
				"adjustments": rows or [adjustment("Account", self.severance)],
				**values,
			}
		).insert()
		return self.approve(doc) if approve else doc

	def approve(self, doc):
		return apply_workflow(apply_workflow(doc, "Send to CFO"), "Approve")

	def make_statement(self, **values):
		return make_statement(COMPANY, *APRIL, **{"comparative": "Same Period Last Year", **values}).insert()

	def rows(self, doc, *fields):
		return [tuple(row.get(field) for field in fields) for row in doc.mpm_lines]

	def test_measure_is_reconciled_with_its_comparative(self):
		measure = self.make_measure()
		doc = self.make_statement()
		self.assertEqual({row.mpm for row in doc.mpm_lines}, {measure.name})
		self.assertEqual(
			self.rows(
				doc,
				"line_type",
				"report_line",
				"amount",
				"tax_effect",
				"comparative_amount",
				"comparative_tax_effect",
			),
			[
				("Base Subtotal", "PL-SUB-OP", 800_000, 0, 650_000, 0),
				("Adjustment", None, 200_000, -44_000, 50_000, -11_000),
				("Adjustment Line", "PL-OP-GA", 200_000, 0, 50_000, 0),
				("Measure", None, 1_000_000, -44_000, 700_000, -11_000),
			],
		)
		self.assertEqual(doc.mpm_lines[1].tax_rate, 22)
		self.assertEqual(doc.mpm_lines[3].label_id, measure.label_id)
		# A measure of the first PSAK 118 year is not a change
		self.assertEqual(doc.mpm_changes, [])
		self.assertFalse(doc.mpm_warnings)
		self.assertEqual(doc.blocking_issues, 0)

		without_comparative = make_statement(COMPANY, "2026-05-01", "2026-05-31").insert()
		self.assertEqual([row[0] for row in self.rows(without_comparative, "comparative_amount")], [0] * 3)

	def test_final_statement_keeps_its_measures(self):
		measure = self.make_measure()
		doc = apply_workflow(apply_workflow(self.make_statement(), "Submit for Review"), "Send to CFO")
		close_period(COMPANY, *APRIL)
		doc = apply_workflow(doc, "Approve")
		self.assertEqual(doc.workflow_state, "Final")
		presented = self.rows(doc, "mpm", "line_type", "amount")

		# The measure may still change for later statements
		revised = revise_measure(measure.name, "2026-05-01", "Reason")
		doc.reload()
		self.assertEqual(self.rows(doc, "mpm", "line_type", "amount"), presented)
		frappe.get_doc(DOCTYPE, revised).delete()
		with self.assertRaises(frappe.LinkExistsError):
			frappe.get_doc(DOCTYPE, measure.name).delete()

	def test_approval_refused_when_a_measure_changed_after_review(self):
		measure = self.make_measure()
		doc = apply_workflow(apply_workflow(self.make_statement(), "Submit for Review"), "Send to CFO")
		close_period(COMPANY, *APRIL)
		revise_measure(measure.name, "2026-04-01", "Reason")
		with self.assertRaisesRegex(frappe.ValidationError, "performance measure changed"):
			apply_workflow(doc, "Approve")

	def test_unapproved_measure_is_left_out_with_a_warning(self):
		measure = self.make_measure(approve=False)
		doc = self.make_statement()
		self.assertEqual(doc.mpm_lines, [])
		self.assertIn(measure.name, doc.mpm_warnings)
		self.assertEqual(doc.blocking_issues, 0)
		self.assertEqual(apply_workflow(doc, "Submit for Review").workflow_state, "Under Review")

	def test_amount_adjusted_twice_blocks_review(self):
		self.make_measure(
			[adjustment("Account", self.severance), adjustment("Expense Nature", "Employee Benefits")]
		)
		doc = self.make_statement()
		self.assertEqual(doc.blocking_issues, 1)
		self.assertIn("rows 1 and 2 both adjust", doc.check_messages)
		with self.assertRaises(StatementNotReady):
			apply_workflow(doc, "Submit for Review")

	def test_adjustment_on_the_other_side_of_the_base_is_reported(self):
		self.make_measure([adjustment("Account", self.severance), adjustment("Account", self.interest)])
		doc = self.make_statement()
		self.assertIn("row 2 has no effect", doc.mpm_warnings)
		self.assertEqual(doc.blocking_issues, 0)

	def test_profit_or_loss_stands_in_for_continuing_operations(self):
		self.make_measure(base_subtotal="PL-SUB-CONT")
		doc = self.make_statement()
		self.assertNotIn("PL-SUB-CONT", [row.report_line for row in doc.lines])
		self.assertEqual(
			(doc.mpm_lines[0].report_line, doc.mpm_lines[0].amount),
			("PL-SUB-PL", 770_000),
		)
		# After tax, as the subtotal is
		self.assertEqual(doc.mpm_lines[-1].amount, 770_000 + 200_000 - 44_000)
		self.assertEqual(doc.blocking_issues, 0)

	def test_base_the_statement_does_not_present_blocks_review(self):
		measure = self.make_measure(base_subtotal="PL-SUB-PBFT")
		doc = self.make_statement()
		self.assertEqual(doc.blocking_issues, 0)
		make_policy(COMPANY, "2025-01-01", main_business_financing=1, financing_all_operating=1)
		doc.compute()
		self.assertNotIn("PL-SUB-PBFT", [row.report_line for row in doc.lines])
		self.assertIn(measure.name, doc.check_messages)
		self.assertIn("does not present", doc.check_messages)

	def test_definition_that_no_longer_fits_blocks_review(self):
		measure = self.make_measure([adjustment("Report Line", "PL-OP-GA")])
		frappe.db.set_value("PSAK ID Report Line", "PL-OP-GA", "disabled", 1)
		doc = self.make_statement()
		self.assertEqual(doc.mpm_lines, [])
		self.assertIn(f"{measure.name}) no longer fits", doc.check_messages)

	def test_changes_of_the_fiscal_year(self):
		first = self.make_measure()
		added = self.make_measure(
			label="Later Measure",
			valid_from="2026-02-01",
			change_reason="Added reason",
			change_explanation="Added effects",
		)
		revised = frappe.get_doc(DOCTYPE, revise_measure(first.name, "2026-03-01", "Changed reason"))
		revised.change_explanation = "Changed effects"
		revised.save()
		stop_measure(added.name, "2026-04-15", "Stopped reason", "Stopped effects")

		# Until the CFO approves the revision, the measure and its change are left out
		doc = self.make_statement()
		self.assertEqual([row.change_type for row in doc.mpm_changes], ["Added", "Stopped"])
		self.assertEqual(doc.mpm_lines, [])
		self.assertIn(revised.name, doc.mpm_warnings)

		self.approve(revised)
		doc.compute()
		self.assertEqual(
			[(row.mpm, row.change_type, row.reason, row.explanation) for row in doc.mpm_changes],
			[
				(added.name, "Added", "Added reason", "Added effects"),
				(revised.name, "Changed", "Changed reason", "Changed effects"),
				(added.name, "Stopped", "Stopped reason", "Stopped effects"),
			],
		)
		self.assertEqual({row.mpm for row in doc.mpm_lines}, {revised.name})

		def types(year_start, date, periodicity="Monthly"):
			return [row.change_type for row in get_changes(COMPANY, year_start, date, periodicity)]

		self.assertEqual(types("2026-01-01", "2026-02-28"), ["Added"])
		self.assertEqual(types("2027-01-01", "2027-01-31"), [])
