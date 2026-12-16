import csv
import io
import shutil
import unicodedata

import frappe
from frappe.model.workflow import apply_workflow
from frappe.utils import flt
from openpyxl import load_workbook
from pypdf import PdfReader

from frappe_psak_id.psak_id.doctype.psak_id_financial_statement.psak_id_financial_statement import (
	StatementNotReady,
	reopen_statement,
)
from frappe_psak_id.psak_id.doctype.psak_id_management_performance_measure.psak_id_management_performance_measure import (
	revise_measure,
	stop_measure,
)
from frappe_psak_id.psak_id.export_statement import export_excel, export_structured
from frappe_psak_id.psak_id.mpm import PERFORMANCE_MEASURES, get_changes
from frappe_psak_id.psak_id.print_statement import MEASURES_STATEMENT, PRINT_FORMAT, download_pdf
from frappe_psak_id.tests.test_export_statement import evaluate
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

	def make_final_statement(self, from_date, to_date):
		doc = make_statement(COMPANY, from_date, to_date).insert()
		for action in ("Submit for Review", "Send to CFO"):
			doc = apply_workflow(doc, action)
		close_period(COMPANY, from_date, to_date)
		return apply_workflow(doc, "Approve")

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

	def test_messages_name_the_measure_in_the_language_of_the_user(self):
		measure = self.make_measure()
		frappe.db.set_value(DOCTYPE, measure.name, "label_id", "Laba Disesuaikan")
		frappe.db.set_value(DOCTYPE, measure.name, {"docstatus": 0, "workflow_state": "Approval CFO"})
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		doc = self.make_statement()
		for language, label in (("id", "Laba Disesuaikan"), ("en", measure.label_en)):
			frappe.local.lang = language
			doc.compute()
			self.assertTrue(doc.mpm_warnings.startswith(label))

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
		final = self.make_final_statement("2026-02-01", "2026-02-28")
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

		# Readers saw the measure, even when its statement is reopened since
		reopen_statement(final.name, "Correction")
		self.assertEqual(types("2026-01-01", "2026-04-30"), ["Added", "Changed", "Stopped"])

	def test_measure_stopped_before_it_was_presented_is_not_a_change(self):
		measure = self.make_measure(
			valid_from="2026-02-01", change_reason="Added reason", change_explanation="Added effects"
		)
		# A draft is not issued, so it does not count
		self.assertEqual({row.mpm for row in self.make_statement().mpm_lines}, {measure.name})
		stop_measure(measure.name, "2026-05-15", "Stopped reason", "Stopped effects")
		self.assertEqual(
			[row.change_type for row in get_changes(COMPANY, "2026-01-01", "2026-04-30", "Monthly")],
			["Added"],
		)
		self.assertEqual(get_changes(COMPANY, "2026-01-01", "2026-05-31", "Monthly"), [])

	def make_exported_statement(self, **values):
		"""A measure before tax and one after tax, the second added this year."""
		before_tax = self.make_measure()
		after_tax = self.make_measure(
			[
				adjustment(
					"Account",
					self.severance,
					tax_treatment="Custom Rate",
					tax_rate=15.5,
					explanation="=Closure of <b>one</b> branch",
				),
				adjustment(
					"Account",
					self.interest,
					tax_treatment="No Tax Effect",
					no_tax_reason="Permanent Difference",
				),
			],
			label="Adjusted Profit",
			base_subtotal="PL-SUB-PL",
			valid_from="2026-02-01",
			change_reason="Added reason",
			change_explanation="Added effects",
		)
		return self.make_statement(**values), before_tax, after_tax

	def test_note_of_the_pdf(self):
		doc, _before_tax, _after_tax = self.make_exported_statement()
		note = doc.get_print_context().measures
		self.assertEqual(
			[column[0] for column in note.columns],
			[
				"April 2026",
				"Efek pajak penghasilan April 2026",
				"April 2025",
				"Efek pajak penghasilan April 2025",
			],
		)
		before_tax, after_tax = note.measures
		self.assertEqual(
			[(row.label_en, row.amounts) for row in before_tax.rows],
			[
				("Operating profit or loss", ["800.000", "", "650.000", ""]),
				(self.severance, ["200.000", "(44.000)", "50.000", "(11.000)"]),
				("General and administrative expenses", ["200.000", "", "50.000", ""]),
				("Adjusted Operating Profit", ["1.000.000", "(44.000)", "700.000", "(11.000)"]),
			],
		)
		# After tax the effects are one more term of the amounts
		self.assertEqual(
			[(row.label_en, row.amounts[:2]) for row in after_tax.rows[-2:]],
			[
				("Income tax effect of the adjustments", ["(31.000)", ""]),
				("Adjusted Profit", ["969.000", "(31.000)"]),
			],
		)
		self.assertEqual(
			[adjustment.tax_basis for adjustment in (*before_tax.adjustments, *after_tax.adjustments)],
			[
				("Tarif pajak statutori 22%", "Statutory tax rate of 22%"),
				(
					"Tarif pajak yang berlaku atas transaksi, 15,5%",
					"Tax rate applicable to the transaction, 15.5%",
				),
				("Tanpa efek pajak: beda tetap", "No tax effect: permanent difference"),
			],
		)
		self.assertEqual([change.change[1] for change in note.changes], ["Added"])

		html = frappe.get_print(doc.doctype, doc.name, print_format=PRINT_FORMAT, doc=doc)
		self.assertIn(MEASURES_STATEMENT[0], html)
		self.assertIn("Added effects", html)
		self.assertIn("Closure of &lt;b&gt;one&lt;/b&gt; branch", html)
		# CI has no wkhtmltopdf; the Dev bench renders the PDF
		if shutil.which("wkhtmltopdf"):
			download_pdf(doc.name)
			pages = PdfReader(io.BytesIO(frappe.local.response.filecontent)).pages
			text = "".join(page.extract_text() for page in pages)
			# The PDF joins "fi" into one glyph
			self.assertIn("Adjusted Profit", unicodedata.normalize("NFKC", text))

	def test_note_is_left_off_without_measures(self):
		doc = self.make_statement()
		self.assertIsNone(doc.get_print_context().measures)
		html = frappe.get_print(doc.doctype, doc.name, print_format=PRINT_FORMAT, doc=doc)
		self.assertNotIn("Ukuran Kinerja Tetapan Manajemen", html)
		export_excel(doc.name)
		self.assertNotIn("UKTM", load_workbook(io.BytesIO(frappe.local.response.filecontent)).sheetnames)

	def test_excel_sheet_adds_up(self):
		for comparative in ("Same Period Last Year", "None"):
			with self.subTest(comparative=comparative):
				frappe.db.rollback(save_point="statement_measures")
				doc, before_tax, after_tax = self.make_exported_statement(comparative=comparative)
				export_excel(doc.name)
				sheet = load_workbook(io.BytesIO(frappe.local.response.filecontent))["UKTM"]
				rows = {}
				for row in range(1, sheet.max_row + 1):
					rows.setdefault(sheet.cell(row, 2).value, row)
				fields = ["amount", "tax_effect"]
				if comparative != "None":
					fields += ["comparative_amount", "comparative_tax_effect"]
				for measure in (before_tax, after_tax):
					stored = next(
						row for row in doc.mpm_lines if row.mpm == measure.name and row.line_type == "Measure"
					)
					for column, field in enumerate(fields, 3):
						cell = sheet.cell(rows[measure.label_en], column)
						self.assertTrue(cell.value.startswith("="), field)
						self.assertAlmostEqual(evaluate(sheet, cell.value), flt(stored.get(field)), places=2)
				values = [cell for row in sheet.iter_rows() for cell in row if cell.value]
				self.assertIn(MEASURES_STATEMENT[0], [cell.value for cell in values])
				explanation = next(cell for cell in values if "Closure of" in str(cell.value))
				# Text a user typed is never a formula
				self.assertEqual(explanation.data_type, "s")

	def test_structured_data_names_the_measure_and_adjustment(self):
		doc, before_tax, after_tax = self.make_exported_statement()
		export_structured(doc.name, "csv")
		rows = [
			row
			for row in csv.DictReader(io.StringIO(frappe.local.response.filecontent.decode("utf-8")))
			if row["statement"] == PERFORMANCE_MEASURES
		]
		self.assertEqual(len(rows), len(doc.mpm_lines))
		self.assertEqual({row["measure"] for row in rows}, {before_tax.name, after_tax.name})
		self.assertEqual(
			[
				(row["line_type"], row["line_code"], row["adjustment"], row["amount"], row["tax_effect"])
				for row in rows[:4]
			],
			[
				("Base Subtotal", "PL-SUB-OP", "", "800000.0", "0.0"),
				("Adjustment", "", "1", "200000.0", "-44000.0"),
				("Adjustment Line", "PL-OP-GA", "1", "200000.0", "0.0"),
				("Measure", "", "", "1000000.0", "-44000.0"),
			],
		)
		self.assertEqual(rows[3]["comparative_tax_effect"], "-11000.0")
