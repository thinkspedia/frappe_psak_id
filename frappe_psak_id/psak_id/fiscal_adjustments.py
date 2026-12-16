"""Fiscal adjustments on Attachment 1: their codes, what is wrong with them, and where one may be
missing (BR-54).

Hints only point at an account. Whether an amount is adjusted, and by how much, stays the decision
of the taxpayer.
"""

import re

import frappe
from frappe import _
from frappe.utils import flt, fmt_money

from frappe_psak_id.psak_id.fiscal import FINAL_TAX, NEGATIVE, NOT_TAXABLE, POSITIVE
from frappe_psak_id.psak_id.fiscal_accounts import PROFIT_OR_LOSS

PERMANENT = "Permanent"
# Codes of Coretax. FPO-03 is missing on purpose: the tax office no longer uses it
_CODE_PREFIXES = {POSITIVE: "FPO-", NEGATIVE: "FNE-"}
COSTS_OF_EXCLUDED_INCOME = "FPO-11"
EXCLUDED_INCOME = "FNE-01"

# Account names, Indonesian and English, that often need an adjustment. Either of the codes on a
# line silences its hint
_EXPENSE_HINTS = (
	(r"\bdenda\b|\bsanksi\b|\bpenalt(y|ies)\b", ("FPO-08",)),
	(r"\bpph\b|pajak penghasilan|\bincome tax\b", ("FPO-06",)),
	(r"\bsumbangan\b|\bdonasi\b|\bhibah\b|\bdonations?\b", ("FPO-05",)),
	(r"\b(beban|biaya) penyusutan\b|^penyusutan\b|\bdepreciation\b", ("FPO-09", "FNE-02")),
	(r"\bamorti[sz]a", ("FPO-10", "FNE-03")),
)
# Interest on deposits and rent of land and buildings are usually under final tax; a name often leaves
# out which interest or rent it is, so those are worth a check too. Rent of movable assets is not.
_FINAL_INCOME = (
	r"\bjasa giro\b|\bdeposito\b"
	r"|\bbunga (bank|tabungan)\b|\b(pendapatan|penghasilan) bunga\b"
	r"|\b(bank|deposit) interest\b|\binterest (income|received)\b"
	r"|^(?!.*\b(kendaraan|mobil|motor|truk|alat|peralatan|mesin|vehicles?|cars?|trucks?|equipment|tools?"
	r"|machines?|machinery)\b).*\b((pendapatan|penghasilan) sewa|rent(al)? income|income from rent(al)?)\b"
)


def adjustment_codes() -> dict:
	"""What each code is for, in the language of the user."""
	return {
		"FPO-01": _("Costs for the personal benefit of shareholders, partners or members"),
		"FPO-02": _("Health, accident, life, endowment and scholarship insurance premiums"),
		"FPO-04": _("Payments above fair value to parties with a special relationship"),
		"FPO-05": _("Donated assets, aid and donations"),
		"FPO-06": _("Income tax"),
		"FPO-07": _("Salaries paid to the owner or their dependants"),
		"FPO-08": _("Administrative penalties"),
		"FPO-09": _("Commercial depreciation above fiscal depreciation"),
		"FPO-10": _("Commercial amortisation above fiscal amortisation"),
		"FPO-11": _("Costs of income under final tax or not taxable"),
		"FPO-12": _("Other positive adjustments"),
		"FNE-01": _("Income under final tax or not taxable that is part of turnover"),
		"FNE-02": _("Commercial depreciation below fiscal depreciation"),
		"FNE-03": _("Commercial amortisation below fiscal amortisation"),
		"FNE-04": _("Other negative adjustments"),
	}


def validate_adjustments(rows: list, sector: str) -> None:
	"""Refuse rows the calculation cannot use. What is merely incomplete blocks the review instead."""
	names = {row.fiscal_account for row in rows}
	lines = {
		line.name: line
		for line in frappe.get_all(
			"PSAK ID Fiscal Account",
			filters={"name": ("in", list(names))},
			fields=["name", "sector", "section", "nature"],
		)
	}
	for row in rows:
		line = lines[row.fiscal_account]
		if line.sector != sector:
			frappe.throw(
				_("Row {0}: {1} is not a line of sector {2}.").format(row.idx, row.fiscal_account, sector)
			)
		if line.section != PROFIT_OR_LOSS or not line.nature:
			frappe.throw(
				_("Row {0}: {1} takes no adjustment. Choose an income or expense line.").format(
					row.idx, row.fiscal_account
				)
			)
		prefix = _CODE_PREFIXES.get(row.adjustment_type)
		if not prefix:
			# Columns (4) and (5) have no code, and income they take out never comes back
			row.adjustment_code = None
			row.difference_type = PERMANENT
		elif not (row.adjustment_code or "").startswith(prefix):
			frappe.throw(
				_("Row {0}: choose a code that starts with {1} for this type of adjustment.").format(
					row.idx, prefix
				)
			)


def adjustment_errors(rows: list, lines: list, currency: str) -> list[str]:
	"""What keeps the adjustments from being reviewed."""
	by_name = {line.fiscal_account: line for line in lines}
	errors = []
	# Income taken out in columns (4) and (5), and again with FNE-01, would be deducted twice
	excluded = {}
	for row in rows:
		line = by_name[row.fiscal_account]
		amount = flt(row.amount, 2)
		if not amount:
			errors.append(_("Adjustment row {0}: enter the amount.").format(row.idx))
		elif row.adjustment_type in _CODE_PREFIXES and amount < 0:
			errors.append(
				_("Adjustment row {0}: enter a positive amount. The type gives the direction.").format(
					row.idx
				)
			)
		if not row.difference_type:
			errors.append(
				_("Adjustment row {0}: choose whether the difference is permanent or temporary.").format(
					row.idx
				)
			)
		if not (row.explanation or "").strip():
			errors.append(_("Adjustment row {0}: explain the adjustment.").format(row.idx))
		if row.adjustment_type in (NOT_TAXABLE, FINAL_TAX) or row.adjustment_code == EXCLUDED_INCOME:
			excluded[line.fiscal_account] = flt(excluded.get(line.fiscal_account, 0) + amount, 2)
	for name, amount in excluded.items():
		line = by_name[name]
		commercial = flt(line.commercial, 2)
		if amount * commercial < 0 or abs(amount) > abs(commercial):
			errors.append(
				_(
					"{0} {1}: {2} is taken out as not taxable or under final tax (FNE-01 included), but the commercial amount is {3}."
				).format(
					line.account_code,
					line.label_id,
					fmt_money(amount, currency=currency),
					fmt_money(commercial, currency=currency),
				)
			)
	return errors


def adjustment_warnings(rows: list) -> list[str]:
	excludes_income = any(row.adjustment_type in (NOT_TAXABLE, FINAL_TAX) for row in rows)
	if excludes_income and not any(row.adjustment_code == COSTS_OF_EXCLUDED_INCOME for row in rows):
		return [
			_(
				"Income is taken out as not taxable or under final tax, but no cost of earning it is adjusted with {0}."
			).format(COSTS_OF_EXCLUDED_INCOME)
		]
	return []


def adjustment_hints(company: str, rows: list, lines: list, to_date) -> list[str]:
	"""Accounts that often need an adjustment, on lines that do not have it yet."""
	codes = adjustment_codes()
	used = {(row.fiscal_account, row.adjustment_code or row.adjustment_type) for row in rows}
	final_tax_accounts = _final_tax_accounts(company, to_date)
	names = dict(
		frappe.get_all(
			"Account",
			filters={"name": ("in", [row.account for line in lines for row in line.accounts])},
			fields=["name", "account_name"],
			as_list=True,
		)
	)
	hints = []
	for line in lines:
		if line.section != PROFIT_OR_LOSS:
			continue
		for row in line.accounts:
			name = names[row.account].lower()
			if line.nature == "Income":
				is_final = row.account in final_tax_accounts or may_be_final_income(name)
				if is_final and not used & {
					(line.fiscal_account, FINAL_TAX),
					(line.fiscal_account, NOT_TAXABLE),
				}:
					hints.append(
						_("{0}, on line {1}: check whether it is under final tax.").format(
							row.account, line.account_code
						)
					)
				continue
			for pattern, expected in _EXPENSE_HINTS:
				if not re.search(pattern, name):
					continue
				if not used & {(line.fiscal_account, code) for code in expected}:
					hints.append(
						_("{0}, on line {1}: check {2}.").format(
							row.account,
							line.account_code,
							"; ".join(f"{code} ({codes[code]})" for code in expected),
						)
					)
				break
	return hints


def may_be_final_income(account_name: str) -> bool:
	"""Whether the name of an income account is one that is often under final tax."""
	return bool(re.search(_FINAL_INCOME, account_name.lower()))


def _final_tax_accounts(company: str, to_date) -> set:
	"""Accounts marked as final tax in their PSAK 118 mapping (FR-40)."""
	return set(
		frappe.get_all(
			"PSAK ID Account Mapping",
			filters={"company": company, "is_final_tax": 1, "valid_from": ("<=", to_date)},
			pluck="account",
		)
	)
