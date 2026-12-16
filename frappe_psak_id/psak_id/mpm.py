"""Management-defined performance measures (PSAK 118 paragraphs 117-125, PRD-002 BR-39..BR-41).

What a definition amounts to, in terms of the statement of profit or loss: a subtotal less the lines
it excludes plus the lines it includes. PSAK 118 paragraph 118 names the subtotals that are not
management-defined performance measures, however they are arrived at, so a definition is compared by
its result and not by the base it starts from.

``reconcile`` gives the reconciliation paragraph 123(c) and (d) ask for: the base subtotal as the
statement presents it, each adjustment per line of the statement with its income tax effect, and the
measure. ``get_measures`` gives the definitions a statement on a date presents.
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate

from frappe_psak_id.psak_id.report_lines import PROFIT_OR_LOSS
from frappe_psak_id.psak_id.statement import (
	effective_category,
	evaluate_lines,
	get_lines,
	get_policy,
)

DOCTYPE = "PSAK ID Management Performance Measure"
OPERATING_PROFIT = "PL-SUB-OP"
ASSOCIATES_LINE = "PL-INV-ASSOC"

# The subtotals PSAK 118 lists in paragraph 118 or requires in paragraph 69: what a measure may be
# reconciled to (paragraph 123(c)), and never a measure themselves
STANDARD_SUBTOTALS = (
	"PL-SUB-GP",
	OPERATING_PROFIT,
	"PL-SUB-PBFT",
	"PL-SUB-PBT",
	"PL-SUB-CONT",
	"PL-SUB-PL",
)

# A measure reconciled to one of these is after tax, so its adjustments are too
AFTER_TAX_SUBTOTALS = frozenset({"PL-SUB-CONT", "PL-SUB-PL"})

# Operating profit before these is named in paragraph 118(b). Its impairments are those of PSAK 236
# only: credit losses and inventory write-downs have natures of their own
DEPRECIATION_NATURES = frozenset({"Depreciation", "Amortisation", "Impairment Losses (Reversals)"})

EXCLUDE = "Exclude"
INCLUDE = "Include"

STATUTORY_RATE = "Statutory Rate"
CUSTOM_RATE = "Custom Rate"

SOURCE_FIELDS = {"Report Line": "report_line", "Account": "account", "Expense Nature": "expense_nature"}
PACKAGE_FIELDS = {"Monthly": "show_in_monthly", "Quarterly": "show_in_quarterly", "Annual": "show_in_annual"}


class SubtotalLines:
	"""The lines each subtotal of a company's statement of profit or loss adds up, with their sign."""

	def __init__(self, company: str):
		policy = get_policy(company)
		self.lines = get_lines(PROFIT_OR_LOSS)
		self._categories = {
			code: effective_category(line, policy)
			for code, line in self.lines.items()
			if line.line_type == "Line" and not line.disabled
		}

	def of(self, subtotal: str) -> dict[str, float]:
		signs = {
			code: evaluate_lines(self.lines.values(), {code: 1}, self._categories)[subtotal]
			for code in self._categories
		}
		return {code: sign for code, sign in signs.items() if sign}


def specified_subtotal(base_subtotal: str, adjustments, subtotals: SubtotalLines) -> str | None:
	"""The subtotal of PSAK 118 a definition results in, or None when it is a measure of its own.

	Only report lines and expense natures can be compared; what an account holds depends on its
	mapping.
	"""
	if any(row.source_type == "Account" for row in adjustments):
		return None
	result = subtotals.of(base_subtotal)
	natures = set()
	for row in adjustments:
		if row.source_type == "Expense Nature":
			if row.direction != EXCLUDE:
				return None
			natures.add(row.expense_nature)
		elif row.direction == EXCLUDE:
			result.pop(row.report_line, None)
		else:
			result[row.report_line] = 1

	operating_profit = subtotals.of(OPERATING_PROFIT)
	if natures:
		if natures == DEPRECIATION_NATURES and result == operating_profit:
			return _("operating profit or loss before depreciation, amortisation and impairment")
		return None
	for code in STANDARD_SUBTOTALS:
		if code in subtotals.lines and result == subtotals.of(code):
			return subtotals.lines[code].label_en
	if result == {**operating_profit, ASSOCIATES_LINE: 1}:
		return _("operating profit or loss and the share of profit of associates and joint ventures")
	return None


def get_measures(company: str, date, periodicity: str) -> frappe._dict:
	"""The measures a statement ending on ``date`` presents, and those it leaves out until the CFO
	approves their definition.

	A measure and its amendments are versions of one definition; the last one valid on the date
	counts. A version that was revised is cancelled, yet still applies before its successor starts, so
	an earlier statement that is reopened keeps the definition of its time (BR-41).
	"""
	rows = frappe.get_all(
		DOCTYPE,
		filters={"company": company},
		fields=["name", "amended_from", "docstatus", "valid_from", "stopped_from", *PACKAGE_FIELDS.values()],
		order_by="creation asc, name asc",
	)
	successors = {row.amended_from: row for row in rows if row.amended_from}
	date = getdate(date)
	approved, pending = [], []
	for row in rows:
		if row.amended_from or getdate(row.valid_from) > date:
			continue
		version = row
		while version.name in successors and getdate(successors[version.name].valid_from) <= date:
			version = successors[version.name]
		if not version.get(PACKAGE_FIELDS[periodicity]):
			continue
		if version.stopped_from and getdate(version.stopped_from) <= date:
			continue
		# A cancelled version without a successor lost it when the draft was deleted
		in_force = version.docstatus == 1 or (version.docstatus == 2 and version.name in successors)
		(approved if in_force else pending).append(version.name)
	return frappe._dict(approved=approved, pending=pending)


def reconcile(measure, statement) -> frappe._dict:
	"""Reconcile ``measure`` to its base subtotal in ``statement``, a result of ``statement.compute``.

	Amounts are signed as in the statement: income positive, expenses negative. Excluding an expense
	therefore adds to the measure. An amount two adjustments claim is counted in the first only and
	reported in ``overlaps``, since the reconciliation would otherwise count it twice.
	"""
	base_lines = SubtotalLines(statement.company).of(measure.base_subtotal)
	order = {line.line_code: index for index, line in enumerate(statement.lines)}
	base_amount = next(
		(line.amount for line in statement.lines if line.line_code == measure.base_subtotal), 0.0
	)
	statutory_rate = flt(
		frappe.db.get_value("PSAK ID Company Policy", statement.company, "statutory_tax_rate")
	)

	claimed, overlaps, adjustments = {}, [], []
	for row in measure.adjustments:
		source_field = SOURCE_FIELDS[row.source_type]
		amounts = {}
		for index, part in enumerate(statement.parts):
			in_base = part.report_line in base_lines
			if part[source_field] != row.get(source_field) or in_base != (row.direction == EXCLUDE):
				continue
			if index in claimed:
				overlaps.append(
					frappe._dict(
						rows=(claimed[index], row.idx), account=part.account, report_line=part.report_line
					)
				)
				continue
			claimed[index] = row.idx
			sign = -base_lines[part.report_line] if in_base else 1
			amounts[part.report_line] = flt(amounts.get(part.report_line)) + sign * flt(part.amount)
		amount = flt(sum(amounts.values()), 2)
		rate = _tax_rate(row, statutory_rate)
		adjustments.append(
			frappe._dict(
				idx=row.idx,
				label_id=row.label_id,
				label_en=row.label_en,
				tax_treatment=row.tax_treatment,
				no_tax_reason=row.no_tax_reason,
				tax_rate=rate,
				lines=[
					frappe._dict(report_line=line, amount=flt(amounts[line], 2))
					for line in sorted(amounts, key=order.get)
				],
				amount=amount,
				# More income in the measure means more tax on it
				tax_effect=flt(-amount * rate / 100, 2),
			)
		)

	total = base_amount + sum(row.amount for row in adjustments)
	after_tax = measure.base_subtotal in AFTER_TAX_SUBTOTALS
	if after_tax:
		total += sum(row.tax_effect for row in adjustments)
	return frappe._dict(
		measure=measure.name,
		base_subtotal=measure.base_subtotal,
		base_amount=flt(base_amount, 2),
		adjustments=adjustments,
		after_tax=after_tax,
		amount=flt(total, 2),
		overlaps=overlaps,
	)


def _tax_rate(row, statutory_rate: float) -> float:
	if row.tax_treatment == STATUTORY_RATE:
		return statutory_rate
	return flt(row.tax_rate) if row.tax_treatment == CUSTOM_RATE else 0.0
