import frappe

from frappe_psak_id.psak_id.fiscal import FINAL_TAX, NEGATIVE, NOT_TAXABLE, POSITIVE, reconcile
from frappe_psak_id.psak_id.fiscal_mapping import DOCTYPE, NOT_CONFIRMED, NOT_MAPPED
from frappe_psak_id.tests.utils import (
	IntegrationTestCase,
	erpnext_net_profit,
	erpnext_total_assets,
	get_account,
	make_account,
	make_company,
	make_fiscal_year,
	make_journal_entry,
)

COMPANY = "_Test PSAK Fiscal"
START, END = "2035-01-01", "2035-12-31"


class FiscalTestCase(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_company(COMPANY, "_TPFI")
		make_fiscal_year(2034)
		cls.year = make_fiscal_year(2035)
		if not frappe.db.exists("PSAK ID Company Policy", COMPANY):
			frappe.get_doc({"doctype": "PSAK ID Company Policy", "company": COMPANY}).insert()
		cls.accounts = frappe._dict(
			cash=get_account(COMPANY, "Cash"),
			capital=get_account(COMPANY, "Capital Stock"),
			debtors=get_account(COMPANY, "Debtors"),
			sales=get_account(COMPANY, "Sales"),
			returns=make_account(COMPANY, "Retur Penjualan", "Direct Income"),
			interest=make_account(COMPANY, "Pendapatan Bunga Bank", "Indirect Income"),
			cogs=make_account(COMPANY, "Beban Pokok", "Direct Expenses"),
			# Plain accounts: ERPNext accepts journal entries on them, unlike on stock accounts
			inventory=make_account(COMPANY, "Barang Dagangan", "Current Assets"),
			raw=make_account(COMPANY, "Bahan Baku", "Current Assets"),
			wip=make_account(COMPANY, "Barang Dalam Proses", "Current Assets"),
			salary=get_account(COMPANY, "Salary"),
			depreciation=make_account(COMPANY, "Beban Penyusutan", "Indirect Expenses"),
			tax=make_account(COMPANY, "Beban Pajak Penghasilan", "Indirect Expenses"),
			equity_tax=make_account(COMPANY, "Pajak Penghasilan Perusahaan", "Equity"),
		)

	def setUp(self):
		frappe.db.savepoint("fiscal")
		self.addCleanup(frappe.db.rollback, save_point="fiscal")

	def _map(self, sector, **codes):
		frappe.db.set_value("PSAK ID Company Policy", COMPANY, "fiscal_sector", sector)
		for key, code in codes.items():
			code, _separator, related = code.partition("/")
			values = {"fiscal_account": f"{sector}-{code}"} if code != "outside" else {"outside_form": 1}
			if related:
				values["related_fiscal_account"] = f"{sector}-{related}"
			frappe.get_doc(
				{
					"doctype": DOCTYPE,
					"company": COMPANY,
					"tax_year": self.year,
					"account": self.accounts[key],
					**values,
				}
			).insert()

	def _post(self, posting_date, debit, amount, credit):
		return make_journal_entry(COMPANY, posting_date, self.accounts[debit], amount, self.accounts[credit])

	def _reconcile(self, *adjustments):
		result = reconcile(
			COMPANY,
			self.year,
			[
				{
					"fiscal_account": fiscal_account,
					"adjustment_type": adjustment_type,
					"amount": amount,
					"adjustment_code": code,
				}
				for fiscal_account, adjustment_type, amount, code in adjustments
			],
		)
		return result, {line.account_code: line for line in result.lines}

	def _assert_equals_erpnext(self, result):
		self.assertFalse(result.issues)
		self.assertEqual((result.pl_difference, result.bs_difference), (0, 0))
		lines = {line.account_code: line for line in result.lines}
		self.assertEqual(
			lines["4800"].commercial + result.outside_profit, erpnext_net_profit(COMPANY, START, END)
		)
		self.assertEqual(lines["1700"].commercial, erpnext_total_assets(COMPANY, START, END))
		self.assertEqual(lines["3300"].commercial, lines["1700"].commercial)


class TestFiscal(FiscalTestCase):
	def test_amounts_equal_erpnext(self):
		self._map(
			"1D",
			cash="1101",
			capital="3102",
			sales="4021",
			returns="4013",
			salary="5311",
			tax="outside",
			equity_tax="outside",
		)
		self._post("2034-05-01", "cash", 1000, "capital")
		# Profit of the year before that no Period Closing Voucher has closed
		self._post("2034-06-01", "cash", 300, "sales")
		self._post("2035-02-01", "cash", 900, "sales")
		self._post("2035-03-01", "returns", 50, "cash")
		self._post("2035-04-01", "salary", 400, "cash")
		self._post("2035-12-31", "tax", 99, "cash")
		self._post("2035-12-31", "equity_tax", 11, "cash")
		result, lines = self._reconcile()
		self._assert_equals_erpnext(result)
		self.assertEqual(lines["4013"].commercial, 50)
		self.assertEqual(lines["4300"].commercial, 850)
		self.assertEqual((result.commercial_profit, result.outside_profit), (450, -99))
		self.assertEqual(lines["3200"].commercial, 300 + 450 - 99 - 11)
		self.assertEqual(
			{row.account for row in result.outside}, {self.accounts.tax, self.accounts.equity_tax}
		)
		self.assertEqual(
			[(row.account, row.amount) for row in lines["5311"].accounts], [(self.accounts.salary, 400)]
		)
		# Without adjustments the fiscal amount is the commercial one
		self.assertEqual(result.fiscal_net_income, 450)

	def test_unmapped_and_unconfirmed_accounts_show_as_a_difference(self):
		self._map("1D", cash="1101", sales="4021", salary="5311")
		self._post("2035-02-01", "cash", 900, "sales")
		self._post("2035-02-01", "cash", 100, "capital")
		self._post("2035-04-01", "salary", 400, "cash")
		frappe.db.set_value(DOCTYPE, {"company": COMPANY, "account": self.accounts.salary}, "suggested", 1)
		result, lines = self._reconcile()
		self.assertEqual(
			{row.account: row.issue for row in result.issues},
			{self.accounts.capital: NOT_MAPPED, self.accounts.salary: NOT_CONFIRMED},
		)
		self.assertEqual(lines["5311"].commercial, 0)
		self.assertEqual((result.pl_difference, result.bs_difference), (400, -100))

	def test_adjustments_of_income_and_expenses(self):
		self._map("1D", cash="1101", sales="4021", interest="4511", salary="5311", depreciation="5314")
		self._post("2035-02-01", "cash", 1000, "sales")
		self._post("2035-02-01", "cash", 200, "interest")
		self._post("2035-04-01", "salary", 100, "cash")
		self._post("2035-04-01", "depreciation", 60, "cash")
		result, lines = self._reconcile(
			("1D-5311", POSITIVE, 50, "FPO-06"),
			("1D-5311", POSITIVE, 30, "FPO-08"),
			("1D-5314", NEGATIVE, 40, "FNE-02"),
			("1D-4511", FINAL_TAX, 200, None),
			("1D-4021", NOT_TAXABLE, 150, None),
			("1D-4021", POSITIVE, 25, "FPO-12"),
			("1D-4021", NEGATIVE, 5, "FNE-04"),
		)
		self._assert_equals_erpnext(result)
		self.assertEqual((lines["5311"].fiscal, lines["5311"].codes), (20, ["FPO-06", "FPO-08"]))
		self.assertEqual(lines["5314"].fiscal, 100)
		self.assertEqual((lines["4511"].taxable, lines["4511"].fiscal), (0, 0))
		self.assertEqual((lines["4021"].taxable, lines["4021"].fiscal), (850, 870))
		total = lines["4800"]
		self.assertEqual((total.commercial, total.taxable), (1040, 690))
		self.assertEqual((total.positive, total.negative), (105, 45))
		# The same rule holds on the total as on an income line
		self.assertEqual(total.fiscal, total.taxable + total.positive - total.negative)
		self.assertEqual(result.fiscal_net_income, 870 - 20 - 100)

	def test_positive_adjustment_lowers_a_deduction_from_income(self):
		self._map("1A", cash="1101", sales="4002", returns="4011")
		self._post("2035-02-01", "cash", 1000, "sales")
		self._post("2035-02-01", "returns", 100, "cash")
		result, lines = self._reconcile(("1A-4011", POSITIVE, 40, "FPO-12"))
		self.assertEqual(lines["4011"].fiscal, 60)
		self.assertEqual((result.commercial_profit, result.fiscal_net_income), (900, 940))

	def test_purchases_are_worked_back_from_the_cost_of_goods_sold(self):
		self._map("1C", cash="1101", capital="3102", sales="4002", cogs="5001", inventory="1401")
		self._post("2034-05-01", "cash", 5000, "capital")
		self._post("2034-06-01", "inventory", 300, "cash")
		self._post("2035-02-01", "inventory", 1000, "cash")
		self._post("2035-03-01", "cogs", 900, "inventory")
		self._post("2035-03-01", "cash", 1500, "sales")
		result, lines = self._reconcile()
		self._assert_equals_erpnext(result)
		self.assertEqual((lines["5008"].commercial, lines["5009"].commercial), (300, 400))
		self.assertEqual((lines["5001"].commercial, lines["5001"].ledger_amount), (1000, 900))
		self.assertEqual((lines["5020"].commercial, lines["4300"].commercial), (900, 600))

	def test_manufacturing_has_three_inventories(self):
		self._map("1B", cash="1101", capital="3102", cogs="5022", raw="1402", wip="1403", inventory="1404")
		self._post("2034-05-01", "cash", 5000, "capital")
		self._post("2034-06-01", "raw", 100, "cash")
		self._post("2034-06-01", "inventory", 70, "cash")
		self._post("2035-02-01", "raw", 1000, "cash")
		self._post("2035-03-01", "wip", 800, "raw")
		self._post("2035-04-01", "inventory", 600, "wip")
		self._post("2035-05-01", "cogs", 500, "inventory")
		result, lines = self._reconcile()
		self._assert_equals_erpnext(result)
		self.assertEqual(lines["5022"].commercial, 1000)
		self.assertEqual(lines["5040"].commercial, 800)
		self.assertEqual(lines["5100"].commercial, 600)
		self.assertEqual(lines["5020"].commercial, 500)

	def test_related_parties_are_split_by_party(self):
		self._map("1D", sales="4021", debtors="1122/1123", cash="1101")
		# The setup wizard creates this one, so a fresh site does not have it
		if not frappe.db.exists("Party Type", "Customer"):
			frappe.get_doc(
				{"doctype": "Party Type", "party_type": "Customer", "account_type": "Receivable"}
			).insert()
		customers = {}
		for name, internal in (("Listed", 0), ("Internal", 1), ("Third", 0)):
			customer = frappe.get_doc(
				{
					"doctype": "Customer",
					"customer_name": f"_Test PSAK Fiscal {name}",
					"customer_type": "Company",
				}
			).insert(ignore_mandatory=True)
			# ERPNext wants a represented company for an internal customer; the flag is enough here
			customer.db_set("is_internal_customer", internal)
			customers[name] = customer.name
		policy = frappe.get_doc("PSAK ID Company Policy", COMPANY)
		policy.append("related_parties", {"party_type": "Customer", "party": customers["Listed"]})
		policy.save()
		for amount, name in ((100, "Listed"), (20, "Internal"), (3, "Third")):
			entry = frappe.get_doc(
				{
					"doctype": "Journal Entry",
					"company": COMPANY,
					"posting_date": "2035-02-01",
					"accounts": [
						{
							"account": self.accounts.debtors,
							"party_type": "Customer",
							"party": customers[name],
							"debit_in_account_currency": amount,
						},
						{
							"account": self.accounts.sales,
							"credit_in_account_currency": amount,
							"cost_center": frappe.get_cached_value("Company", COMPANY, "cost_center"),
						},
					],
				}
			)
			entry.insert()
			entry.submit()
		result, lines = self._reconcile()
		self._assert_equals_erpnext(result)
		self.assertEqual((lines["1123"].commercial, lines["1122"].commercial), (120, 3))

	def test_closed_years_count_once(self):
		self._map("1D", cash="1101", capital="3102", sales="4021")
		self._post("2034-06-01", "cash", 300, "sales")
		self._post("2035-02-01", "cash", 900, "sales")
		if frappe.get_meta("Accounts Settings").has_field("use_legacy_controller_for_pcv"):
			frappe.db.set_single_value("Accounts Settings", "use_legacy_controller_for_pcv", 1)
		for year in (2034, 2035):
			self._close(year)
		result, lines = self._reconcile()
		self.assertEqual((result.net_profit, lines["4800"].commercial), (900, 900))
		self.assertEqual((lines["3200"].commercial, lines["3102"].commercial), (900, 300))
		self.assertEqual((result.pl_difference, result.bs_difference), (0, 0))

	def _close(self, year):
		voucher = frappe.get_doc(
			{
				"doctype": "Period Closing Voucher",
				"company": COMPANY,
				"fiscal_year": make_fiscal_year(year),
				"transaction_date": f"{year}-12-31",
				"posting_date": f"{year}-12-31",
				"period_start_date": f"{year}-01-01",
				"period_end_date": f"{year}-12-31",
				"closing_account_head": self.accounts.capital,
				"remarks": "Year end closing",
			}
		)
		voucher.insert()
		voucher.submit()
		if not frappe.db.exists("GL Entry", {"voucher_no": voucher.name}):
			from erpnext.accounts.doctype.period_closing_voucher.period_closing_voucher import (
				process_gl_and_closing_entries,
			)

			process_gl_and_closing_entries(voucher)
