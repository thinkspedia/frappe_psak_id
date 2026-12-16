"""Attachment 1 (Lampiran 1) of the annual corporate income tax return, from the general ledger.

The columns are those of the form: (3) commercial amount, (4) not taxable, (5) final tax,
(6) = (3) - (4) - (5), (7) positive and (8) negative fiscal adjustment, (9) adjustment codes and
(10) fiscal amount. The ledger is only read. Amounts are what is typed into the form, so a
deduction such as sales returns is a positive amount that its subtotal subtracts.

Only confirmed mappings count. Whatever is not mapped or not confirmed shows up as an issue and
as a difference to ERPNext, never inside another line.
"""

import frappe
from frappe.utils import flt

from frappe_psak_id.psak_id.financial_position import get_account_balances, profit_or_loss_before
from frappe_psak_id.psak_id.fiscal_accounts import PROFIT_OR_LOSS, parse_derived, parse_formula
from frappe_psak_id.psak_id.fiscal_mapping import (
	FISCAL_ACCOUNT,
	get_balances,
	get_fiscal_sector,
	get_mappings,
	mapping_issues,
)
from frappe_psak_id.psak_id.statement import check_read_access

# Lines every sector has
PROFIT_BEFORE_TAX = "4800"
TOTAL_ASSETS = "1700"
TOTAL_LIABILITIES_AND_EQUITY = "3300"
RETAINED_EARNINGS = "3200"
# The line of purchases in the sectors whose form works out the cost of goods sold
PURCHASES = {"1A": "5001", "1B": "5022", "1C": "5001"}

NOT_TAXABLE = "Not Taxable"
FINAL_TAX = "Final Tax"
POSITIVE = "Positive"
NEGATIVE = "Negative"
_ADJUSTMENT_COLUMNS = {
	NOT_TAXABLE: "not_taxable",
	FINAL_TAX: "final_tax",
	POSITIVE: "positive",
	NEGATIVE: "negative",
}
# Subtotals follow their formula in these columns. In (7) and (8) they add every line, because an
# adjustment is positive when it raises taxable income, whether on an income or an expense line.
_SIGNED_COLUMNS = ("commercial", "not_taxable", "final_tax", "taxable", "fiscal")
_UNSIGNED_COLUMNS = ("positive", "negative")


def reconcile(company: str, tax_year: str, adjustments: list | None = None) -> frappe._dict:
	"""Attachment 1 of the company for the tax year.

	``adjustments`` are rows with ``fiscal_account``, ``adjustment_type``, ``amount`` and, for
	positive and negative ones, ``adjustment_code``.
	"""
	check_read_access(company)
	sector = get_fiscal_sector(company)
	start, end = frappe.get_cached_value("Fiscal Year", tax_year, ["year_start_date", "year_end_date"])
	lines = _get_lines(sector)
	balances = get_balances(company, tax_year)
	issues = mapping_issues(company, tax_year, balances)

	net_profit = flt(
		sum(_credit(row, "amount") for row in balances if row.root_type in ("Income", "Expense")), 2
	)
	unclosed_profit = profit_or_loss_before(company, start)
	with_issue = {row.account for row in issues}
	mappings = {
		account: mapping
		for account, mapping in get_mappings(company, tax_year).items()
		if account not in with_issue
	}
	related = _related_balances(company, mappings, start, end)
	outside = _add_balances(lines, balances, mappings, related)
	# The year's profit is not in an equity account until a Period Closing Voucher moves it there
	_add(lines[RETAINED_EARNINGS], credit=flt(net_profit + unclosed_profit, 2))
	_derive_inventory(lines, sector)
	_add_adjustments(lines, adjustments or [])
	_calculate(lines)

	outside_profit = flt(
		sum(_credit(row, "amount") for row in outside if row.root_type in ("Income", "Expense")), 2
	)
	ledger_assets = flt(sum(row.amount for row in balances if row.root_type == "Asset"), 2)
	total_assets = lines[TOTAL_ASSETS].commercial
	total_liabilities_and_equity = lines[TOTAL_LIABILITIES_AND_EQUITY].commercial
	return frappe._dict(
		company=company,
		tax_year=tax_year,
		sector=sector,
		from_date=start,
		to_date=end,
		currency=frappe.get_cached_value("Company", company, "default_currency"),
		lines=list(lines.values()),
		issues=issues,
		outside=outside,
		outside_profit=outside_profit,
		net_profit=net_profit,
		commercial_profit=lines[PROFIT_BEFORE_TAX].commercial,
		fiscal_net_income=lines[PROFIT_BEFORE_TAX].fiscal,
		pl_difference=flt(lines[PROFIT_BEFORE_TAX].commercial + outside_profit - net_profit, 2),
		# Both totals must equal ERPNext's total assets; report the side that does not
		bs_difference=flt(total_assets - ledger_assets, 2)
		or flt(total_liabilities_and_equity - ledger_assets, 2),
	)


def related_parties(company: str) -> set:
	"""Parties with a special relationship: those in the Company Policy, and the internal customers
	and suppliers of ERPNext."""
	parties = set(
		frappe.get_all(
			"PSAK ID Related Party",
			filters={"parent": company, "parenttype": "PSAK ID Company Policy"},
			fields=["party_type", "party"],
			as_list=True,
		)
	)
	for party_type, flag in (("Customer", "is_internal_customer"), ("Supplier", "is_internal_supplier")):
		parties.update((party_type, name) for name in frappe.get_all(party_type, {flag: 1}, pluck="name"))
	return parties


def _get_lines(sector: str) -> dict:
	"""Lines of the form by account code, in the order of the form, with empty amounts."""
	return {
		row.account_code: frappe._dict(
			row,
			commercial=0.0,
			opening=0.0,
			taxable=0.0,
			fiscal=0.0,
			not_taxable=0.0,
			final_tax=0.0,
			positive=0.0,
			negative=0.0,
			codes=[],
			accounts=[],
		)
		for row in frappe.get_all(
			FISCAL_ACCOUNT,
			filters={"sector": sector},
			fields=[
				"name as fiscal_account",
				"account_code",
				"label_id",
				"section",
				"line_type",
				"nature",
				"is_contra",
				"formula",
			],
			order_by="sequence, account_code",
		)
	}


def _add_balances(lines: dict, balances: list, mappings: dict, related: dict) -> list:
	"""Add the mapped balances to their lines; returns the accounts left outside the form.

	``mappings`` are the usable ones; ``related`` is the credit balance of related parties per
	account."""
	by_name = {line.fiscal_account: line for line in lines.values()}
	outside = []
	for row in balances:
		mapping = mappings.get(row.account)
		if not mapping:
			continue
		credit, opening_credit = _credit(row, "amount"), _credit(row, "opening")
		if mapping.outside_form:
			outside.append(row)
			if row.root_type == "Equity":
				# Corporate income tax booked in equity has reduced retained earnings
				_add(lines[RETAINED_EARNINGS], credit, opening_credit, row.account)
			continue
		related_credit = related.get(row.account, 0.0)
		if related_credit:
			_add(by_name[mapping.related_fiscal_account], related_credit, account=row.account)
			credit = flt(credit - related_credit, 2)
		_add(by_name[mapping.fiscal_account], credit, opening_credit, row.account)
	return outside


def _related_balances(company: str, mappings: dict, start, end) -> dict:
	"""Credit balance of the related parties, for the accounts that are split by party."""
	split = {account for account, mapping in mappings.items() if mapping.related_fiscal_account}
	parties = related_parties(company) if split else None
	if not parties:
		return {}
	balances = {}
	for row in get_account_balances(company, end, columns=["party"], closing_from=start):
		if row.account in split and (row.party_type, row.party) in parties:
			balances[row.account] = flt(balances.get(row.account, 0.0) - flt(row.balance), 2)
	return balances


def _credit(row, fieldname: str) -> float:
	"""A balance of ``get_balances`` as credit minus debit."""
	return -row[fieldname] if row.root_type in ("Asset", "Expense") else row[fieldname]


def _add(line, credit: float, opening_credit: float = 0.0, account: str | None = None):
	sign = 1 if line.nature in ("Income", "Liability", "Equity") else -1
	if line.is_contra:
		sign = -sign
	line.commercial = flt(line.commercial + sign * credit, 2)
	line.opening = flt(line.opening + sign * opening_credit, 2)
	if account and credit:
		line.accounts.append(frappe._dict(account=account, amount=flt(sign * credit, 2)))


def _derive_inventory(lines: dict, sector: str):
	"""Fill opening and closing inventory, and work purchases back from the ledger (BR-52).

	With perpetual inventory ERPNext books the cost of goods sold, not purchases. The form asks for
	purchases and inventories and adds them up to the cost of goods sold, so what the derived lines
	add has to come off the line of purchases. The total stays what the ledger says.
	"""
	derived_cost = 0.0
	for line in lines.values():
		if line.line_type != "Derived":
			continue
		moment, code = parse_derived(line.formula)
		line.commercial = lines[code].opening if moment == "OPENING" else lines[code].commercial
		derived_cost += -line.commercial if line.is_contra else line.commercial
	purchases = lines.get(PURCHASES.get(sector))
	if purchases and flt(derived_cost, 2):
		purchases.ledger_amount = purchases.commercial
		purchases.commercial = flt(purchases.commercial - derived_cost, 2)


def _add_adjustments(lines: dict, adjustments: list):
	by_name = {line.fiscal_account: line for line in lines.values()}
	for row in adjustments:
		line = by_name[row["fiscal_account"]]
		column = _ADJUSTMENT_COLUMNS[row["adjustment_type"]]
		line[column] = flt(line[column] + flt(row["amount"]), 2)
		code = row.get("adjustment_code")
		if code and code not in line.codes:
			line.codes.append(code)


def _calculate(lines: dict):
	"""Columns (6) and (10) of the lines with an account, then every column of the subtotals."""
	for line in lines.values():
		if line.section == PROFIT_OR_LOSS and line.nature:
			line.taxable = flt(line.commercial - line.not_taxable - line.final_tax, 2)
			# A positive adjustment raises taxable income, so it lowers an expense or a deduction
			# from income (BR-51)
			raises_income = (line.nature == "Income") != bool(line.is_contra)
			adjustment = line.positive - line.negative
			line.fiscal = flt(line.taxable + (adjustment if raises_income else -adjustment), 2)

	done = set()

	def calculate(code):
		line = lines[code]
		if line.line_type != "Subtotal" or code in done:
			return line
		done.add(code)
		terms = [(term.sign, calculate(term.ref)) for term in parse_formula(line.formula)]
		columns = _SIGNED_COLUMNS if line.section == PROFIT_OR_LOSS else ("commercial",)
		for column in columns:
			line[column] = flt(sum(sign * part[column] for sign, part in terms), 2)
		for column in _UNSIGNED_COLUMNS:
			line[column] = flt(sum(part[column] for _sign, part in terms), 2)
		return line

	for code in lines:
		calculate(code)
