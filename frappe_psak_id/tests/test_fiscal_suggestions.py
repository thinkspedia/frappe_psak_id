import frappe

from frappe_psak_id.psak_id.fiscal_accounts import FORMS, standard_fiscal_accounts
from frappe_psak_id.psak_id.fiscal_mapping import _accounts
from frappe_psak_id.psak_id.fiscal_suggestions import _DIRECT as DIRECT_RULES
from frappe_psak_id.psak_id.fiscal_suggestions import (
	OUTSIDE_FORM,
	RELATED_CODES,
	RULES,
	Account,
	has_numbered_direct_cost,
	suggest,
)
from frappe_psak_id.tests.utils import IntegrationTestCase, make_company

CODES = {
	sector: {
		line["account_code"] for line in standard_fiscal_accounts(sector) if line["line_type"] == "Account"
	}
	for sector in FORMS
}


class TestFiscalSuggestions(IntegrationTestCase):
	def _assert_suggestions(self, sector, root_type, expected, **values):
		for (name, *groups), code in expected.items():
			account = Account(name, root_type, groups=tuple(groups), **values)
			self.assertEqual(suggest(account, CODES[sector]), code, f"{name} in {sector}")

	def test_every_account_of_the_standard_chart_gets_a_suggestion(self):
		accounts = _accounts(make_company("_Test PSAK Fiscal Suggestions", "_TPFS"))
		for sector, codes in CODES.items():
			without = [
				account.name
				for account in accounts.values()
				# Its balance is zero once the opening entries are complete
				if account.account_type != "Temporary" and not suggest(account, codes)
			]
			self.assertFalse(without, sector)

	def test_every_rule_fits_a_line_of_some_sector(self):
		every_code = set.union(*CODES.values())
		for rule in (*DIRECT_RULES, *(rule for rules in RULES.values() for rule in rules)):
			self.assertFalse(set(rule.codes) - every_code, rule.pattern)
		self.assertFalse({*RELATED_CODES, *RELATED_CODES.values()} - every_code)

	def test_name_is_stronger_than_type(self):
		for name, account_type, code in (
			("Saham PT Contoh", "Fixed Asset", "1551"),
			("Uang Muka Operasional", "Receivable", "1422"),
			("Deposito Berjangka", "Bank", "1200"),
			("Piutang PPN", "Receivable", "1423"),
			("BCA 001", "Bank", "1101"),
		):
			account = Account(name, "Asset", account_type)
			self.assertEqual(suggest(account, CODES["1A"]), code, name)

	def test_group_decides_when_the_name_says_little(self):
		self._assert_suggestions(
			"1D",
			"Expense",
			{
				("Asuransi", "Personnel"): "5312",
				("Asuransi", "Kantor"): "5399",
				("Pajak", "Biaya Karyawan"): "5311",
				("Salary", "Biaya Proyek"): "5020",
				("Salary", "Biaya Kantor"): "5311",
				("Lain-lain", "Beban Lain-lain"): "5499",
				("Biaya BBM", "Beban Penjualan", "Biaya Langsung"): "5313",
			},
		)
		self._assert_suggestions(
			"1A",
			"Liability",
			{
				("Hutang", "Hutang Bank", "Kewajiban Lancar"): "2201",
				("Hutang Bank", "Kewajiban Jangka Panjang"): "2301",
				("Hutang Pihak Berelasi", "Kewajiban Jangka Panjang"): "2304",
				("Hutang Deviden", "Kewajiban Lancar"): "2192",
			},
		)

	def test_manufacturing_costs_have_their_own_lines(self):
		group = "Biaya Produksi"
		self._assert_suggestions(
			"1B",
			"Expense",
			{
				("Pembelian Bahan Baku", group): "5022",
				("Retur Pembelian", group): "5029",
				("Upah Langsung", group): "5050",
				("Pemeliharaan Mesin", group): "5052",
				("Penyusutan Pabrik", group): "5058",
				("Listrik Pabrik", group): "5059",
				("Pita Cukai", group): "5069",
			},
		)

	def test_corporate_income_tax_is_outside_the_form(self):
		self._assert_suggestions(
			"1A",
			"Expense",
			{
				("Beban Pajak Penghasilan",): OUTSIDE_FORM,
				("PPh Pasal 29",): OUTSIDE_FORM,
				("Beban Pajak Tangguhan",): OUTSIDE_FORM,
				("PPh 21 Karyawan", "Biaya Gaji"): "5311",
				("PPh Final Pasal 4 Ayat 2",): "5399",
				("Denda Pajak",): "5499",
			},
		)
		self._assert_suggestions("1A", "Equity", {("Pajak Penghasilan Badan",): OUTSIDE_FORM})

	def test_unclear_names_get_no_suggestion(self):
		self._assert_suggestions(
			"1D", "Expense", {("Suspense",): None, ("Biaya Tidak Jelas", "Kantor"): None, ("Xyz",): None}
		)

	def test_numbering_tells_direct_costs_apart(self):
		accounts = [
			Account("Salary", "Expense", account_number=number, groups=("Personnel",))
			for number in ("5101", "6101", "7101")
		]
		self.assertTrue(has_numbered_direct_cost(accounts))
		self.assertEqual(suggest(accounts[0], CODES["1D"], True), "5020")
		self.assertEqual(suggest(accounts[1], CODES["1D"], True), "5311")
		# ERPNext's numbered chart has every expense under 5
		self.assertFalse(has_numbered_direct_cost(accounts[:1]))

	def test_expense_nature_is_the_last_resort(self):
		account = Account("Xyz", "Expense", expense_nature="Employee Benefits")
		self.assertEqual(suggest(account, CODES["1A"]), "5311")
