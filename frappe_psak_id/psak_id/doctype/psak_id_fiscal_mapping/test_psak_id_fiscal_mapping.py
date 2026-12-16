# Copyright (c) 2026, Thinkspedia and Contributors
# See license.txt

from unittest.mock import patch

import frappe

from frappe_psak_id.psak_id.fiscal_mapping import (
	DOCTYPE,
	NOT_CONFIRMED,
	NOT_MAPPED,
	OTHER_SECTOR,
	confirm_suggestions,
	copy_mappings,
	get_balances,
	mapping_issues,
	suggest_mappings,
)
from frappe_psak_id.psak_id.report.psak_id_fiscal_mapping_control.psak_id_fiscal_mapping_control import (
	execute,
)
from frappe_psak_id.tests.utils import (
	IntegrationTestCase,
	get_account,
	make_account,
	make_company,
	make_fiscal_year,
	make_journal_entry,
)

# The test makes its own records; Frappe would build one for every linked DocType
IGNORE_TEST_RECORD_DEPENDENCIES = ["Company", "Fiscal Year", "Account", "PSAK ID Fiscal Account"]
test_ignore = IGNORE_TEST_RECORD_DEPENDENCIES  # Frappe v15

COMPANY = "_Test PSAK Fiscal Mapping"


class TestPSAKIDFiscalMapping(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_company(COMPANY, "_TPFM")
		cls.last_year = make_fiscal_year(2026)
		cls.year = make_fiscal_year(2027)
		cls.sales = get_account(COMPANY, "Sales")
		cls.rent = get_account(COMPANY, "Office Rent")
		cls.cash = get_account(COMPANY, "Cash")
		cls.debtors = get_account(COMPANY, "Debtors")
		cls.tax = make_account(COMPANY, "Beban Pajak Penghasilan", "Indirect Expenses")
		if not frappe.db.exists("PSAK ID Company Policy", COMPANY):
			frappe.get_doc({"doctype": "PSAK ID Company Policy", "company": COMPANY}).insert()

	def setUp(self):
		frappe.db.savepoint("fiscal_mapping")
		self.addCleanup(frappe.db.rollback, save_point="fiscal_mapping")
		self.addCleanup(frappe.set_user, "Administrator")
		self._set_sector("1D")

	def _set_sector(self, sector):
		frappe.db.set_value("PSAK ID Company Policy", COMPANY, "fiscal_sector", sector)

	def _mapping(self, account, fiscal_account=None, **values):
		return frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"company": COMPANY,
				"tax_year": self.year,
				"account": account,
				"fiscal_account": fiscal_account,
				**values,
			}
		)

	def _get(self, account, tax_year=None):
		filters = {"company": COMPANY, "tax_year": tax_year or self.year, "account": account}
		return frappe.get_doc(DOCTYPE, filters)

	def _user(self, role):
		email = f"fiscal-{frappe.scrub(role)}@example.com"
		if not frappe.db.exists("User", email):
			frappe.get_doc(
				{"doctype": "User", "email": email, "first_name": role, "send_welcome_email": 0}
			).insert()
		frappe.get_doc("User", email).add_roles(role)
		return email

	def test_suggestions_wait_for_confirmation(self):
		result = suggest_mappings(COMPANY, self.year)
		self.assertEqual(result.unmatched, [get_account(COMPANY, "Temporary Opening")])
		rent = self._get(self.rent)
		self.assertEqual((rent.fiscal_account, rent.suggested), ("1D-5315", 1))
		tax = self._get(self.tax)
		self.assertEqual((tax.fiscal_account, tax.outside_form), (None, 1))
		debtors = self._get(self.debtors)
		self.assertEqual(debtors.related_fiscal_account, "1D-1123")

		self.assertEqual(confirm_suggestions([rent.name, tax.name]), 2)
		self.assertFalse(self._get(self.rent).suggested)
		self.assertEqual(confirm_suggestions([rent.name]), 0)
		# Nothing is suggested again
		self.assertEqual(suggest_mappings(COMPANY, self.year).created, 0)

	def test_changing_the_line_confirms_a_suggestion(self):
		suggest_mappings(COMPANY, self.year)
		mapping = self._get(self.rent)
		mapping.save()
		self.assertTrue(mapping.suggested)
		mapping.suggested = 0
		mapping.save()
		self.assertTrue(mapping.suggested)
		mapping.fiscal_account = "1D-5399"
		mapping.save()
		self.assertFalse(mapping.suggested)

	def test_mapping_by_hand_is_confirmed(self):
		self.assertFalse(self._mapping(self.rent, "1D-5315", suggested=1).insert().suggested)

	def test_account_is_mapped_once_per_year(self):
		self._mapping(self.rent, "1D-5315").insert()
		self._mapping(self.rent, "1D-5315", tax_year=self.last_year).insert()
		with self.assertRaises(frappe.DuplicateEntryError):
			self._mapping(self.rent, "1D-5399").insert()

	def test_wrong_lines_are_rejected(self):
		for account, values in (
			(self.rent, {}),
			(self.rent, {"fiscal_account": "1A-5315"}),
			(self.rent, {"fiscal_account": "1D-1101"}),
			(self.cash, {"fiscal_account": "1D-2102"}),
			(self.rent, {"fiscal_account": "1D-5400"}),
			(self.rent, {"fiscal_account": "1D-H01"}),
			(self.rent, {"fiscal_account": "1D-5315", "related_fiscal_account": "1D-5399"}),
			(self.debtors, {"fiscal_account": "1D-1122", "related_fiscal_account": "1D-2103"}),
			(self.sales, {"outside_form": 1}),
			(self.cash, {"outside_form": 1}),
			(get_account(COMPANY, "Indirect Expenses"), {"fiscal_account": "1D-5399"}),
		):
			with self.assertRaises(frappe.ValidationError, msg=f"{account} {values}"):
				self._mapping(account, **values).insert()

	def test_sector_is_required(self):
		self._set_sector(None)
		with self.assertRaises(frappe.ValidationError):
			suggest_mappings(COMPANY, self.year)

	def test_copy_from_another_year(self):
		self._mapping(self.rent, "1D-5399", tax_year=self.last_year).insert()
		self._mapping(self.sales, "1D-4021", tax_year=self.last_year).insert()
		self._mapping(self.sales, "1D-4199").insert()
		self.assertEqual(copy_mappings(COMPANY, self.year, self.last_year).created, 1)
		rent = self._get(self.rent)
		self.assertEqual((rent.fiscal_account, rent.suggested), ("1D-5399", 0))
		self.assertEqual(self._get(self.sales).fiscal_account, "1D-4199")

		rent.delete()
		self._set_sector("1A")
		result = copy_mappings(COMPANY, self.year, self.last_year)
		self.assertEqual((result.created, result.other_sector), (0, [self.rent]))

	def test_control_lists_accounts_with_a_balance(self):
		make_journal_entry(COMPANY, "2026-06-30", self.cash, 500, self.sales)
		make_journal_entry(COMPANY, "2027-03-31", self.rent, 500, self.cash)
		balances = {row.account: row for row in get_balances(COMPANY, self.year)}
		# Sales are of the year before; cash is empty at year end but not at its start
		self.assertEqual(set(balances), {self.cash, self.rent})
		self.assertEqual((balances[self.cash].opening, balances[self.cash].amount), (500, 0))
		self.assertEqual(balances[self.rent].amount, 500)

		def issues():
			return {row.account: row.issue for row in mapping_issues(COMPANY, self.year)}

		self.assertEqual(issues(), {self.cash: NOT_MAPPED, self.rent: NOT_MAPPED})
		suggest_mappings(COMPANY, self.year)
		self.assertEqual(issues(), {self.cash: NOT_CONFIRMED, self.rent: NOT_CONFIRMED})
		confirm_suggestions([self._get(self.cash).name, self._get(self.rent).name])
		self.assertEqual(issues(), {})
		self._set_sector("1A")
		self.assertEqual(issues(), {self.cash: OTHER_SECTOR, self.rent: OTHER_SECTOR})

		data = execute({"company": COMPANY, "tax_year": self.year})[1]
		self.assertEqual({row["account"] for row in data}, {self.cash, self.rent})

	def test_balances_read_the_ledger_once(self):
		make_journal_entry(COMPANY, "2027-03-31", self.rent, 500, self.cash)
		with patch.object(frappe.db, "sql", wraps=frappe.db.sql) as sql:
			self.assertEqual(len(get_balances(COMPANY, self.year)), 2)
		queries = [str(call.args[0]) for call in sql.call_args_list]
		reads = [query for query in queries if "tabGL Entry" in query and "SUM(" in query]
		self.assertEqual(len(reads), 1)

	def test_balances_leave_out_other_finance_books(self):
		book = (
			frappe.get_doc({"doctype": "Finance Book", "finance_book_name": "_Test Fiscal Book"})
			.insert()
			.name
		)
		make_journal_entry(COMPANY, "2027-03-31", self.rent, 500, self.cash)
		entry = make_journal_entry(COMPANY, "2027-04-30", self.rent, 70, self.cash)
		frappe.db.set_value("GL Entry", {"voucher_no": entry.name}, "finance_book", book)

		def rent():
			return {row.account: row.amount for row in get_balances(COMPANY, self.year)}[self.rent]

		self.assertEqual(rent(), 500)
		# The default book of the company counts, as in ERPNext's reports
		frappe.db.set_value("Company", COMPANY, "default_finance_book", book)
		frappe.clear_document_cache("Company", COMPANY)
		self.addCleanup(frappe.clear_document_cache, "Company", COMPANY)
		self.assertEqual(rent(), 570)

	def test_only_the_head_can_map(self):
		suggest_mappings(COMPANY, self.year)
		name = self._get(self.rent).name
		for role in ("PSAK ID - Accounting - Staff", "PSAK ID - CFO", "PSAK ID - Auditor"):
			frappe.set_user(self._user(role))
			self.assertTrue(frappe.has_permission(DOCTYPE, "read", name))
			for action in (
				lambda: suggest_mappings(COMPANY, self.year),
				lambda: copy_mappings(COMPANY, self.year, self.last_year),
				lambda: confirm_suggestions([name]),
			):
				with self.assertRaises(frappe.PermissionError, msg=role):
					action()
			frappe.set_user("Administrator")
		frappe.set_user(self._user("PSAK ID - Accounting - Head"))
		self.assertEqual(confirm_suggestions([name]), 1)
