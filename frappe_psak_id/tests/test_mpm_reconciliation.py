import frappe
from frappe.model.workflow import apply_workflow

from frappe_psak_id.psak_id.doctype.psak_id_management_performance_measure.psak_id_management_performance_measure import (
	revise_measure,
	stop_measure,
)
from frappe_psak_id.psak_id.mpm import get_measures, reconcile
from frappe_psak_id.psak_id.statement import compute
from frappe_psak_id.tests.test_financial_statement import make_mapping, make_policy
from frappe_psak_id.tests.test_management_performance_measure import DOCTYPE, IMPAIRMENT, adjustment
from frappe_psak_id.tests.utils import (
	IntegrationTestCase,
	erpnext_net_profit,
	get_account,
	make_account,
	make_company,
	make_fiscal_year,
	make_journal_entry,
)

COMPANY = "_Test PSAK Reconciliation Company"
PERIOD = ("2026-01-01", "2026-12-31")
NO_TAX = {"tax_treatment": "No Tax Effect", "no_tax_reason": "Permanent Difference"}


class TestMPMReconciliation(IntegrationTestCase):
	"""The ledger of the company gives the profit or loss of XYZ Group in 20X2, the example entity of
	the Illustrative Examples of IFRS 18 (Note 2)."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_company(COMPANY, "_TPRC")
		make_fiscal_year(2026)
		make_policy(COMPANY, "2026-01-01", statutory_tax_rate=22)
		frappe.db.delete("PSAK ID Account Mapping", {"company": COMPANY})
		cash = get_account(COMPANY, "Cash")
		cls.accounts = {}
		# Account, group, report line, debit, expense nature
		for name, group, line, amount, nature in (
			("Revenue", "Direct Income", "PL-OP-REV", -367_000, None),
			("Operating Costs", "Direct Expenses", "PL-OP-COS", 301_900, "Other"),
			("Research Impairment", "Indirect Expenses", "PL-OP-OTH", 1_600, IMPAIRMENT),
			("Goodwill Impairment", "Indirect Expenses", "PL-OP-GA", 4_500, IMPAIRMENT),
			("Restructuring", "Indirect Expenses", "PL-OP-GA", 3_800, "Other"),
			("Gain on Disposal", "Indirect Income", "PL-OP-OTH", -1_800, None),
			("Share of Associates", "Indirect Income", "PL-INV-ASSOC", -5_300, None),
			("Interest", "Indirect Expenses", "PL-FIN-INT", 19_500, None),
			("Current Tax", "Indirect Expenses", "PL-TAX", 10_700, None),
		):
			account = cls.accounts[name] = make_account(COMPANY, f"Reconciliation {name}", group)
			make_mapping(COMPANY, account, line, expense_nature=nature)
			make_journal_entry(COMPANY, "2026-06-15", account, amount, cash)

	def setUp(self):
		frappe.db.delete(DOCTYPE, {"company": COMPANY})
		frappe.db.set_value("PSAK ID Company Policy", COMPANY, "statutory_tax_rate", 22)

	def account_row(self, name, direction="Exclude", **values):
		return adjustment("Account", self.accounts[name], direction, **values)

	def make(self, base, rows, **values):
		return frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"company": COMPANY,
				"label_id": "Laba Disesuaikan",
				"label_en": "Adjusted Profit",
				"base_subtotal": base,
				"valid_from": "2026-01-01",
				"public_communication": "Annual report",
				"purpose": "Purpose",
				"calculation": "Calculation",
				"adjustments": rows,
				**values,
			}
		).insert()

	def example_rows(self):
		return [
			adjustment("Expense Nature", IMPAIRMENT, **NO_TAX),
			self.account_row("Restructuring", tax_treatment="Custom Rate", tax_rate=15.5),
			self.account_row("Gain on Disposal", tax_treatment="Custom Rate", tax_rate=16.5),
		]

	def test_adjusted_operating_profit_of_the_illustrative_example(self):
		statement = compute(COMPANY, *PERIOD)
		self.assertEqual(statement.profit_or_loss, erpnext_net_profit(COMPANY, *PERIOD))
		result = reconcile(self.make("PL-SUB-OP", self.example_rows()), statement)
		self.assertEqual((result.base_amount, result.amount), (57_000, 65_100))
		self.assertEqual([row.amount for row in result.adjustments], [6_100, 3_800, -1_800])
		# The tax effects are disclosed but not part of a measure before tax
		self.assertEqual([row.tax_effect for row in result.adjustments], [0, -589, 297])
		self.assertFalse(result.after_tax)
		self.assertEqual(
			[[(line.report_line, line.amount) for line in row.lines] for row in result.adjustments],
			[
				[("PL-OP-GA", 4_500), ("PL-OP-OTH", 1_600)],
				[("PL-OP-GA", 3_800)],
				[("PL-OP-OTH", -1_800)],
			],
		)
		self.assertEqual(result.overlaps, [])

	def test_adjusted_profit_after_tax_of_the_illustrative_example(self):
		statement = compute(COMPANY, *PERIOD)
		for base in ("PL-SUB-CONT", "PL-SUB-PL"):
			with self.subTest(base=base):
				frappe.db.delete(DOCTYPE, {"company": COMPANY})
				result = reconcile(self.make(base, self.example_rows()), statement)
				self.assertTrue(result.after_tax)
				self.assertEqual((result.base_amount, result.amount), (32_100, 39_908))

	def test_statutory_rate_comes_from_the_policy(self):
		measure = self.make("PL-SUB-PL", [self.account_row("Restructuring", tax_rate=5)])
		statement = compute(COMPANY, *PERIOD)
		self.assertEqual(reconcile(measure, statement).adjustments[0].tax_effect, -836)
		frappe.db.set_value("PSAK ID Company Policy", COMPANY, "statutory_tax_rate", 19)
		self.assertEqual(reconcile(measure, statement).adjustments[0].tax_effect, -722)

	def test_include_takes_only_what_the_base_leaves_out(self):
		rows = [
			adjustment("Report Line", "PL-INV-ASSOC", "Include", **NO_TAX),
			self.account_row("Interest", "Include"),
			# Part of operating profit already, so there is nothing to include
			self.account_row("Restructuring", "Include"),
		]
		result = reconcile(self.make("PL-SUB-OP", rows), compute(COMPANY, *PERIOD))
		self.assertEqual([row.amount for row in result.adjustments], [5_300, -19_500, 0])
		self.assertEqual(result.adjustments[2].lines, [])
		self.assertEqual(result.adjustments[1].tax_effect, 4_290)
		self.assertEqual(result.amount, 57_000 + 5_300 - 19_500)

	def test_exclude_takes_only_what_is_in_the_base(self):
		rows = [self.account_row("Interest"), self.account_row("Restructuring")]
		result = reconcile(self.make("PL-SUB-OP", rows), compute(COMPANY, *PERIOD))
		self.assertEqual([row.amount for row in result.adjustments], [0, 3_800])

	def test_amount_claimed_twice_is_counted_once_and_reported(self):
		rows = [
			adjustment("Expense Nature", IMPAIRMENT),
			self.account_row("Goodwill Impairment"),
		]
		result = reconcile(self.make("PL-SUB-OP", rows), compute(COMPANY, *PERIOD))
		self.assertEqual([row.amount for row in result.adjustments], [6_100, 0])
		self.assertEqual(
			[(overlap.rows, overlap.account) for overlap in result.overlaps],
			[((1, 2), self.accounts["Goodwill Impairment"])],
		)

	def test_period_without_entries(self):
		result = reconcile(
			self.make("PL-SUB-OP", self.example_rows()), compute(COMPANY, "2026-01-01", "2026-03-31")
		)
		self.assertEqual((result.base_amount, result.amount), (0, 0))

	def test_only_approved_measures_of_the_periodicity(self):
		draft = self.make("PL-SUB-OP", self.example_rows())
		measures = get_measures(COMPANY, "2026-12-31", "Annual")
		self.assertEqual((measures.approved, measures.pending), ([], [draft.name]))
		self.approve(draft)
		measures = get_measures(COMPANY, "2026-12-31", "Annual")
		self.assertEqual((measures.approved, measures.pending), ([draft.name], []))
		monthly = get_measures(COMPANY, "2026-12-31", "Monthly")
		self.assertEqual((monthly.approved, monthly.pending), ([], []))
		self.assertEqual(get_measures(COMPANY, "2025-12-31", "Annual").approved, [])

	def test_version_in_force_on_the_date(self):
		first = self.approve(self.make("PL-SUB-OP", self.example_rows()))
		second = revise_measure(first.name, "2026-07-01", "Reason")

		def versions(date):
			measures = get_measures(COMPANY, date, "Quarterly")
			return measures.approved, measures.pending

		self.assertEqual(versions("2026-06-30"), ([first.name], []))
		self.assertEqual(versions("2026-09-30"), ([], [second]))
		doc = frappe.get_doc(DOCTYPE, second)
		doc.change_explanation = "Effects"
		doc.save()
		self.approve(doc)
		self.assertEqual(versions("2026-06-30"), ([first.name], []))
		self.assertEqual(versions("2026-09-30"), ([second], []))

		stop_measure(second, "2026-12-01", "Reason", "Effects")
		self.assertEqual(versions("2026-09-30"), ([second], []))
		self.assertEqual(versions("2026-12-31"), ([], []))

	def approve(self, doc):
		return apply_workflow(apply_workflow(doc, "Send to CFO"), "Approve")
