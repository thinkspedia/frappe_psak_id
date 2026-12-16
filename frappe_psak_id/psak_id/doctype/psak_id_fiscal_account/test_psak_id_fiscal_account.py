# Copyright (c) 2026, Thinkspedia and Contributors
# See license.txt

import frappe

from frappe_psak_id.psak_id.fiscal_accounts import (
	DOCTYPE,
	FORMS,
	ensure_standard_fiscal_accounts,
	parse_derived,
	parse_formula,
	standard_fiscal_accounts,
)
from frappe_psak_id.tests.utils import IntegrationTestCase


def account_signs(lines: dict, code: str) -> dict:
	"""The accounts a subtotal adds up to, each with the number of times and the sign it counts."""
	line = lines[code]
	if line["line_type"] != "Subtotal":
		return {code: 1}
	signs = {}
	for term in parse_formula(line["formula"]):
		for account, sign in account_signs(lines, term.ref).items():
			signs[account] = signs.get(account, 0) + term.sign * sign
	return signs


class TestPSAKIDFiscalAccount(IntegrationTestCase):
	def setUp(self):
		frappe.db.savepoint("fiscal_account")
		self.addCleanup(frappe.db.rollback, save_point="fiscal_account")

	def _line(self, **values):
		return frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"sector": "1D",
				"account_code": "5390",
				"label_id": "Beban uji",
				"section": "Profit or Loss",
				"line_type": "Account",
				"nature": "Expense",
				"sequence": 1,
				**values,
			}
		)

	def test_every_line_of_the_forms_is_installed(self):
		printed_codes = {"1A": 101, "1B": 121, "1C": 102, "1D": 83, "1H": 96}
		for sector, count in printed_codes.items():
			lines = standard_fiscal_accounts(sector)
			codes = [line["account_code"] for line in lines if line["line_type"] != "Heading"]
			self.assertEqual(len(codes), count, sector)
			self.assertEqual(len(set(codes)), count, sector)
			installed = frappe.get_all(
				DOCTYPE, filters={"sector": sector, "is_standard": 1}, pluck="account_code"
			)
			self.assertFalse({line["account_code"] for line in lines} - set(installed), sector)

	def test_profit_before_tax_counts_every_account_once(self):
		self._assert_total("4800", {"Income": 1, "Expense": -1})

	def test_total_assets_counts_every_asset_once(self):
		self._assert_total("1700", {"Asset": 1})

	def test_total_liabilities_and_equity_counts_every_account_once(self):
		self._assert_total("3300", {"Liability": 1, "Equity": 1})

	def _assert_total(self, code, signs):
		for sector in FORMS:
			lines = {line["account_code"]: line for line in standard_fiscal_accounts(sector)}
			expected = {
				account: signs[line["nature"]] * (-1 if line["is_contra"] else 1)
				for account, line in lines.items()
				if line.get("nature") in signs
			}
			self.assertEqual(account_signs(lines, code), expected, sector)

	def test_derived_lines_take_an_inventory_balance(self):
		for sector in FORMS:
			lines = {line["account_code"]: line for line in standard_fiscal_accounts(sector)}
			for line in lines.values():
				if line["line_type"] == "Derived":
					moment, source = parse_derived(line["formula"])
					self.assertIn("Persediaan", lines[source]["label_id"])
					self.assertEqual(bool(line["is_contra"]), moment == "CLOSING")

	def test_installer_keeps_changes(self):
		frappe.db.set_value(DOCTYPE, "1D-5311", "label_id", "Diubah")
		ensure_standard_fiscal_accounts()
		self.assertEqual(frappe.db.get_value(DOCTYPE, "1D-5311", "label_id"), "Diubah")

	def test_standard_line_cannot_be_deleted(self):
		with self.assertRaises(frappe.ValidationError):
			frappe.delete_doc(DOCTYPE, "1D-5311")

	def test_own_line_is_not_standard_and_can_be_deleted(self):
		line = self._line(is_standard=1).insert()
		self.assertEqual(line.name, "1D-5390")
		self.assertFalse(line.is_standard)
		line.delete()

	def test_line_used_in_a_formula_cannot_be_deleted(self):
		line = self._line().insert()
		total = frappe.get_doc(DOCTYPE, "1D-5400")
		total.formula += " +5390"
		total.save()
		with self.assertRaises(frappe.ValidationError):
			line.delete()
		line.reload()
		line.line_type = "Heading"
		with self.assertRaises(frappe.ValidationError):
			line.save()

	def test_nature_fits_the_statement(self):
		for values in ({"nature": "Asset"}, {"nature": None}, {"section": "Financial Position"}):
			with self.assertRaises(frappe.ValidationError):
				self._line(**values).insert()

	def test_wrong_formulas_are_rejected(self):
		for formula in ("", "4021", "+4021 - 5020", "+9999", "+1101", "+5390", "+H01", "+CAT:Asset"):
			with self.assertRaises(frappe.ValidationError, msg=formula):
				self._line(line_type="Subtotal", formula=formula).insert()
		for formula in ("", "1401", "OPENING:4021", "OPENING:1700", "MIDDLE:1401"):
			with self.assertRaises(frappe.ValidationError, msg=formula):
				self._line(line_type="Derived", formula=formula).insert()

	def test_formulas_cannot_form_a_loop(self):
		gross_profit = frappe.get_doc(DOCTYPE, "1D-4300")
		gross_profit.formula = "+4800"
		with self.assertRaises(frappe.ValidationError):
			gross_profit.save()
