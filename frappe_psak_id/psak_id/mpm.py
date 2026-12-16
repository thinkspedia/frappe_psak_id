"""Management-defined performance measures (PSAK 118 paragraphs 117-125, PRD-002 BR-39..BR-41).

What a definition amounts to, in terms of the statement of profit or loss: a subtotal less the lines
it excludes plus the lines it includes. PSAK 118 paragraph 118 names the subtotals that are not
management-defined performance measures, however they are arrived at, so a definition is compared by
its result and not by the base it starts from.
"""

from frappe import _

from frappe_psak_id.psak_id.report_lines import PROFIT_OR_LOSS
from frappe_psak_id.psak_id.statement import (
	effective_category,
	evaluate_lines,
	get_lines,
	get_policy,
)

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

# Operating profit before these is named in paragraph 118(b). Its impairments are those of PSAK 236
# only: credit losses and inventory write-downs have natures of their own
DEPRECIATION_NATURES = frozenset({"Depreciation", "Amortisation", "Impairment Losses (Reversals)"})

EXCLUDE = "Exclude"
INCLUDE = "Include"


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
