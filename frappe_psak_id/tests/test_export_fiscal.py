import io
import re

import frappe
from frappe.utils import flt
from openpyxl import load_workbook

from frappe_psak_id.psak_id.export_fiscal import FIELDS, export_excel
from frappe_psak_id.psak_id.fiscal_accounts import PROFIT_OR_LOSS
from frappe_psak_id.psak_id.fiscal_mapping import DOCTYPE as MAPPING
from frappe_psak_id.tests.test_fiscal import COMPANY, FiscalTestCase

SUMIFS = r"SUMIFS\([^)]*\)"
CELL = r"(?:'[^']+'!)?[A-Z]+\d+"
RANGE = re.compile(r"'([^']+)'!\$([A-Z]+)\$(\d+):\$[A-Z]+\$(\d+)")


def evaluate(workbook, sheet, value) -> float:
	"""The result of a cell: an amount, or signed cells and SUMIFS over another sheet."""
	if not isinstance(value, str):
		return flt(value)
	total, expression = 0.0, value.removeprefix("=")
	terms = re.findall(rf"([+-]?)({SUMIFS}|{CELL})", expression)
	assert "".join(sign + term for sign, term in terms) == expression, f"cannot evaluate {value}"
	for sign, term in terms:
		if term.startswith("SUMIFS"):
			result = _sumifs(workbook, sheet, term)
		else:
			other, _separator, address = term.rpartition("!")
			target = workbook[other.strip("'")] if other else sheet
			result = evaluate(workbook, target, target[address].value)
		total += -result if sign == "-" else result
	return total


def _sumifs(workbook, sheet, term: str) -> float:
	amounts, *criteria = term[len("SUMIFS(") : -1].split(",")
	name, column, first, last = RANGE.fullmatch(amounts).groups()
	pairs = [
		(
			RANGE.fullmatch(criteria[index]).group(2),
			criteria[index + 1].strip('"')
			if criteria[index + 1].startswith('"')
			else sheet[criteria[index + 1].replace("$", "")].value,
		)
		for index in range(0, len(criteria), 2)
	]
	source = workbook[name]
	return sum(
		flt(source[f"{column}{row}"].value)
		for row in range(int(first), int(last) + 1)
		if all(source[f"{letter}{row}"].value == wanted for letter, wanted in pairs)
	)


class TestExportFiscal(FiscalTestCase):
	def _export(self, *adjustments):
		doc = frappe.get_doc(
			{
				"doctype": "PSAK ID Fiscal Reconciliation",
				"company": COMPANY,
				"tax_year": self.year,
				"adjustments": [
					{
						"fiscal_account": line,
						"adjustment_type": adjustment_type,
						"amount": amount,
						"adjustment_code": code,
						"difference_type": "Permanent",
						"explanation": explanation,
					}
					for line, adjustment_type, amount, code, explanation in adjustments
				],
			}
		).insert()
		return doc, self._download(doc)

	def _download(self, doc):
		export_excel(doc.name)
		self.assertTrue(frappe.local.response.filename.startswith(doc.name))
		return load_workbook(io.BytesIO(frappe.local.response.filecontent))

	def _assert_equals_document(self, doc, workbook):
		"""Every amount on the form equals the document; returns the row of each code."""
		sheet = workbook["Lampiran 1"]
		rows = {
			sheet.cell(row, 1).value: row
			for row in range(1, sheet.max_row + 1)
			if re.fullmatch(r"\d{4}", str(sheet.cell(row, 1).value or ""))
		}
		lines = [line for line in doc.lines if line.line_type != "Heading"]
		# In the order of the form, none left out
		self.assertEqual(list(rows), [line.account_code for line in lines])
		for line in lines:
			for fieldname, letter in FIELDS.items():
				if line.section != PROFIT_OR_LOSS and fieldname != "commercial":
					continue
				value = sheet[f"{letter}{rows[line.account_code]}"].value
				with self.subTest(code=line.account_code, column=fieldname):
					self.assertAlmostEqual(evaluate(workbook, sheet, value), flt(line.get(fieldname)), 2)
		return rows

	def _checks(self, workbook) -> list:
		sheet = workbook["Kecocokan"]
		return [
			evaluate(workbook, sheet, sheet.cell(row, 2).value)
			for row in range(1, sheet.max_row + 1)
			if str(sheet.cell(row, 1).value or "").startswith("Selisih")
		]

	def test_services(self):
		self._map(
			"1D",
			cash="1101",
			capital="3102",
			sales="4021",
			returns="4013",
			interest="4511",
			salary="5311",
			tax="outside",
			equity_tax="outside",
		)
		self._post("2034-06-01", "cash", 300, "sales")
		self._post("2035-01-05", "cash", 1000, "capital")
		self._post("2035-02-01", "cash", 900, "sales")
		self._post("2035-02-01", "cash", 200, "interest")
		self._post("2035-03-01", "returns", 50, "cash")
		self._post("2035-04-01", "salary", 100, "cash")
		self._post("2035-12-31", "tax", 99, "cash")
		self._post("2035-12-31", "equity_tax", 11, "cash")
		doc, workbook = self._export(
			("1D-5311", "Positive", 50, "FPO-06", "=1+1"),
			("1D-5311", "Positive", 30, "FPO-08", "Denda"),
			("1D-4013", "Positive", 10, "FPO-12", "Retur"),
			("1D-4511", "Final Tax", 200, None, "Bunga bank"),
		)
		rows = self._assert_equals_document(doc, workbook)
		self.assertEqual(self._checks(workbook), [0, 0, 0, 0])
		form = workbook["Lampiran 1"]
		self.assertIn("SUMIFS", form[f"C{rows['5311']}"].value)
		self.assertIn("SUMIFS", form[f"G{rows['5311']}"].value)
		self.assertTrue(form[f"J{rows['4800']}"].value.startswith("="))
		self.assertEqual(form[f"I{rows['5311']}"].value, "FPO-06, FPO-08")
		# Someone's text is never a formula
		self.assertEqual(workbook["Penyesuaian"]["H5"].data_type, "s")
		accounts = [row[2].value for row in workbook["Pemetaan Akun"].iter_rows(min_row=5)]
		self.assertIn(self.accounts.tax, accounts)
		# The consultant sees what a changed adjustment does
		workbook["Penyesuaian"]["F6"].value = 40
		self.assertEqual(evaluate(workbook, form, form[f"J{rows['5311']}"].value), 10)

	def test_manufacturing_inventories(self):
		self._map("1B", cash="1101", capital="3102", cogs="5022", raw="1402", wip="1403", inventory="1404")
		self._post("2034-05-01", "cash", 5000, "capital")
		self._post("2034-06-01", "raw", 100, "cash")
		self._post("2034-06-01", "inventory", 70, "cash")
		self._post("2035-02-01", "raw", 1000, "cash")
		self._post("2035-03-01", "wip", 800, "raw")
		self._post("2035-04-01", "inventory", 600, "wip")
		self._post("2035-05-01", "cogs", 500, "inventory")
		doc, workbook = self._export()
		rows = self._assert_equals_document(doc, workbook)
		self.assertIn("SUMIFS", workbook["Lampiran 1"][f"C{rows['5022']}"].value)
		self.assertEqual(self._checks(workbook), [0, 0, 0, 0])

	def test_amounts_stay_when_the_form_changed_later(self):
		self._map("1D", cash="1101", sales="4021")
		self._post("2035-02-01", "cash", 900, "sales")
		doc, _workbook = self._export()
		frappe.db.set_value("PSAK ID Fiscal Account", "1D-4021", {"nature": "Expense"})
		frappe.db.set_value("PSAK ID Fiscal Account", "1D-4800", "formula", "+4021 +4021")
		workbook = self._download(doc)
		rows = self._assert_equals_document(doc, workbook)
		self.assertEqual(workbook["Lampiran 1"][f"C{rows['4800']}"].value, 900)

	def test_open_issues_are_on_the_checks_sheet(self):
		self._map("1D", cash="1101")
		self._post("2035-02-01", "cash", 900, "sales")
		doc, workbook = self._export()
		self._assert_equals_document(doc, workbook)
		self.assertEqual(self._checks(workbook)[0], -900)
		text = [row[0].value for row in workbook["Kecocokan"].iter_rows()]
		self.assertTrue(any(self.accounts.sales in str(value) for value in text))
		self.assertFalse(frappe.db.exists(MAPPING, {"company": COMPANY, "account": self.accounts.sales}))
