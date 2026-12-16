"""Mapping of a company's accounts to Attachment 1 (Lampiran 1) of its annual tax return.

A mapping belongs to one tax year (BR-49). It starts as a suggestion or as a copy of the year
before, and only counts once an Accounting Head has confirmed it.
"""

import frappe
from frappe import _
from frappe.query_builder import Case
from frappe.query_builder.functions import Sum
from frappe.utils import flt

from frappe_psak_id.psak_id.financial_position import finance_books
from frappe_psak_id.psak_id.fiscal_suggestions import (
	OUTSIDE_FORM,
	RELATED_CODES,
	Account,
	has_numbered_direct_cost,
	suggest,
)
from frappe_psak_id.psak_id.statement import (
	PERIOD_CLOSING_VOUCHER,
	PROFIT_OR_LOSS_ROOT_TYPES,
	check_read_access,
)

DOCTYPE = "PSAK ID Fiscal Mapping"
FISCAL_ACCOUNT = "PSAK ID Fiscal Account"

NOT_MAPPED = "Not Mapped"
NOT_CONFIRMED = "Not Confirmed"
OTHER_SECTOR = "Other Sector"
# The order in which the control report lists them
ISSUES = (NOT_MAPPED, OTHER_SECTOR, NOT_CONFIRMED)

PARTY_ACCOUNT_TYPES = ("Receivable", "Payable")


def get_fiscal_sector(company: str) -> str:
	"""The Attachment 1 sector of the company."""
	sector = frappe.db.get_value("PSAK ID Company Policy", company, "fiscal_sector")
	if not sector:
		frappe.throw(
			_("Choose the Attachment 1 Sector in the PSAK ID Company Policy of {0} first.").format(company)
		)
	return sector


@frappe.whitelist(methods=["POST"])
def suggest_mappings(company: str, tax_year: str) -> dict:
	"""Suggest a line for every account of the company that has no mapping in the tax year.

	Returns the number of suggestions (``created``) and the accounts whose name, groups and type
	give no hint (``unmatched``).
	"""
	_check_create_access(company)
	sector = get_fiscal_sector(company)
	codes = set(
		frappe.get_all(FISCAL_ACCOUNT, {"sector": sector, "line_type": "Account"}, pluck="account_code")
	)
	mapped = _mapped_accounts(company, tax_year)
	accounts = _accounts(company)
	numbered_direct_cost = has_numbered_direct_cost(list(accounts.values()))

	result = frappe._dict(created=0, unmatched=[])
	for name, account in accounts.items():
		if name in mapped:
			continue
		code = suggest(account, codes, numbered_direct_cost)
		if not code:
			result.unmatched.append(name)
			continue
		values = {"outside_form": 1}
		if code != OUTSIDE_FORM:
			values = {"fiscal_account": f"{sector}-{code}"}
			related = RELATED_CODES.get(code)
			if related in codes and account.account_type in PARTY_ACCOUNT_TYPES:
				values["related_fiscal_account"] = f"{sector}-{related}"
		_insert(company, tax_year, name, values, suggested=True)
		result.created += 1
	return result


@frappe.whitelist(methods=["POST"])
def copy_mappings(company: str, tax_year: str, from_tax_year: str) -> dict:
	"""Copy the mappings of another tax year for the accounts that have none in this one.

	A confirmed mapping stays confirmed. Mappings to the form of another sector are left out
	(``other_sector``).
	"""
	_check_create_access(company)
	if tax_year == from_tax_year:
		frappe.throw(_("Choose another tax year to copy from."))
	sector = get_fiscal_sector(company)
	sectors = dict(frappe.get_all(FISCAL_ACCOUNT, fields=["name", "sector"], as_list=True))
	mapped = _mapped_accounts(company, tax_year)

	result = frappe._dict(created=0, other_sector=[])
	for row in frappe.get_all(
		DOCTYPE,
		filters={"company": company, "tax_year": from_tax_year},
		fields=["account", "fiscal_account", "related_fiscal_account", "outside_form", "suggested"],
		order_by="account",
	):
		suggested = row.pop("suggested")
		account = row.pop("account")
		if account in mapped:
			continue
		if row.fiscal_account and sectors.get(row.fiscal_account) != sector:
			result.other_sector.append(account)
			continue
		_insert(company, tax_year, account, row, suggested=bool(suggested))
		result.created += 1
	return result


@frappe.whitelist(methods=["POST"])
def confirm_suggestions(names: list | str) -> int:
	"""Confirm suggested mappings; returns how many were still waiting."""
	confirmed = 0
	for name in frappe.parse_json(names):
		mapping = frappe.get_doc(DOCTYPE, name)
		mapping.check_permission("write")
		if mapping.suggested:
			mapping.flags.psak_id_confirm = True
			mapping.save()
			confirmed += 1
	return confirmed


def get_mappings(company: str, tax_year: str) -> dict:
	"""The mappings of the tax year by account, suggestions included."""
	return {
		row.account: row
		for row in frappe.get_all(
			DOCTYPE,
			filters={"company": company, "tax_year": tax_year},
			fields=[
				"name",
				"account",
				"fiscal_account",
				"related_fiscal_account",
				"outside_form",
				"suggested",
			],
		)
	}


def mapping_issues(company: str, tax_year: str, balances: list | None = None) -> list:
	"""Accounts with a balance in the tax year that keep the reconciliation from being complete.

	``balances`` is the result of ``get_balances`` when the caller already has it."""
	sector = get_fiscal_sector(company)
	mappings = get_mappings(company, tax_year)
	sectors = dict(frappe.get_all(FISCAL_ACCOUNT, fields=["name", "sector"], as_list=True))
	issues = []
	for balance in get_balances(company, tax_year) if balances is None else balances:
		mapping = mappings.get(balance.account)
		if not mapping:
			issue = NOT_MAPPED
		elif mapping.fiscal_account and sectors.get(mapping.fiscal_account) != sector:
			issue = OTHER_SECTOR
		elif mapping.suggested:
			issue = NOT_CONFIRMED
		else:
			continue
		issues.append(
			frappe._dict(
				balance,
				issue=issue,
				mapping=mapping.name if mapping else None,
				fiscal_account=mapping.fiscal_account if mapping else None,
				outside_form=mapping.outside_form if mapping else 0,
			)
		)
	return sorted(issues, key=lambda row: (ISSUES.index(row.issue), row.account))


def get_balances(company: str, tax_year: str) -> list:
	"""Accounts with an amount in the tax year: the profit or loss of the year, or a balance at its
	start or end. ``amount`` is positive for a normal balance of the account's root type."""
	start, end = frappe.get_cached_value("Fiscal Year", tax_year, ["year_start_date", "year_end_date"])
	accounts = {
		row.name: row
		for row in frappe.get_all(
			"Account",
			filters={"company": company},
			fields=["name", "root_type", "parent_account"],
		)
	}
	result = []
	for row in _get_totals(company, start, end):
		account = accounts.get(row.account)
		if not account:
			continue
		is_profit_or_loss = account.root_type in PROFIT_OR_LOSS_ROOT_TYPES
		# Opening inventory is on the form too, so an account that is empty at year end still counts
		opening = 0.0 if is_profit_or_loss else flt(row.opening)
		credit = flt(row.movement) + opening
		if not (flt(opening, 2) or flt(credit, 2)):
			continue
		sign = -1 if account.root_type in ("Asset", "Expense") else 1
		result.append(
			frappe._dict(
				account=row.account,
				root_type=account.root_type,
				account_group=account.parent_account,
				amount=flt(sign * credit, 2),
				opening=flt(sign * opening, 2),
			)
		)
	return sorted(result, key=lambda row: row.account)


def _get_totals(company: str, start, end) -> list:
	"""Credit minus debit of every account before the tax year and in it. The Period Closing Vouchers
	of the year are left out, those of earlier years moved their profit into equity.

	One pass over the ledger, since each pass takes seconds with many entries.
	"""
	gle = frappe.qb.DocType("GL Entry")
	amount = gle.credit - gle.debit
	in_year = (gle.posting_date >= start) & (gle.voucher_type != PERIOD_CLOSING_VOUCHER)
	query = (
		frappe.qb.from_(gle)
		.select(
			gle.account,
			Sum(Case().when(gle.posting_date < start, amount).else_(0)).as_("opening"),
			Sum(Case().when(in_year, amount).else_(0)).as_("movement"),
		)
		.where(gle.company == company)
		.where(gle.posting_date <= end)
		.where(gle.is_cancelled == 0)
		.where(gle.finance_book.isin(finance_books(company, None)) | gle.finance_book.isnull())
		.groupby(gle.account)
	)
	if frappe.db.db_type == "mariadb" and frappe.db.has_index("tabGL Entry", "company"):
		# Grouping by account tempts MariaDB to fetch every row through the index on account, which is
		# many times slower than reading the rows of the company, or the whole table, in order
		query = query.use_index("company")
	return query.run(as_dict=True)


def _check_create_access(company: str):
	frappe.has_permission(DOCTYPE, "create", throw=True)
	check_read_access(company)


def _mapped_accounts(company: str, tax_year: str) -> set:
	return set(frappe.get_all(DOCTYPE, {"company": company, "tax_year": tax_year}, pluck="account"))


def _insert(company: str, tax_year: str, account: str, values: dict, suggested: bool):
	mapping = frappe.get_doc(
		{"doctype": DOCTYPE, "company": company, "tax_year": tax_year, "account": account, **values}
	)
	mapping.flags.psak_id_suggested = suggested
	mapping.insert()


def _accounts(company: str) -> dict[str, Account]:
	"""The company's enabled accounts with what a suggestion is based on, in the order of the chart."""
	rows = {
		row.name: row
		for row in frappe.get_all(
			"Account",
			filters={"company": company},
			fields=[
				"name",
				"account_name",
				"account_number",
				"parent_account",
				"is_group",
				"root_type",
				"account_type",
				"disabled",
			],
			order_by="lft",
		)
	}
	natures = dict(
		frappe.get_all(
			"PSAK ID Account Mapping",
			filters={"company": company, "expense_nature": ("is", "set")},
			fields=["account", "expense_nature"],
			order_by="valid_from",
			as_list=True,
		)
	)
	accounts = {}
	for row in rows.values():
		if row.is_group or row.disabled:
			continue
		groups = []
		parent = rows.get(row.parent_account)
		while parent:
			groups.append(parent.account_name)
			parent = rows.get(parent.parent_account)
		accounts[row.name] = Account(
			row.account_name,
			row.root_type,
			row.account_type,
			row.account_number,
			tuple(groups),
			natures.get(row.name),
		)
	return accounts
