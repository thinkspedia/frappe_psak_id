# Copyright (c) 2026, Thinkspedia and contributors
# For license information, please see license.txt

"""The PSAK 118 financial statements of one company and period, reviewed and made final as one
package (BR-42): the statement of financial position, profit or loss and other comprehensive
income and, in a quarterly or annual package, the statements of cash flows and of changes in
equity from the start of the fiscal year, and the management-defined performance measures the CFO
approved, reconciled to the statement of profit or loss.

Recompute fills the lines from the statement engines and records the checks of the Mapping
Control. The workflow (fixture ``PSAK ID Financial Statement``) moves it from Draft through
Under Review and Approval CFO to Final; this controller enforces what each step needs: the
checks pass before review (BR-02, BR-06, BR-07, BR-19, BR-30, BR-31, BR-36, BR-37), the period is closed in ERPNext before
the CFO approves (BR-13), and the approved values still match the ledger. A final statement keeps
its values (BR-14) and is only reopened with a reason, which cancels it and creates an amendment
(BR-08).
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.model.naming import make_autoname
from frappe.utils import (
	add_days,
	add_months,
	add_years,
	flt,
	fmt_money,
	formatdate,
	get_last_day,
	getdate,
	now,
)

from frappe_psak_id.compat import accounting_period_filters
from frappe_psak_id.psak_id.cash_flow import NO_CASH_FLOW_LINE, compute_cash_flows
from frappe_psak_id.psak_id.changes_in_equity import INVALID_EQUITY_COMPONENT, compute_changes_in_equity
from frappe_psak_id.psak_id.checks import (
	BLOCKING,
	COMPREHENSIVE_INCOME_DIFFERENCE,
	CURRENT,
	EQUITY_COMPONENT_DIFFERENCE,
	OTHER_CHANGES_IN_EQUITY,
	OTHER_ITEMS,
	RESTATED,
	cash_flow_period,
	cash_flow_statement_issues,
	changes_in_equity_statement_issues,
	financial_position_issues,
	is_transition_period,
	run_checks,
)
from frappe_psak_id.psak_id.compliance_deadlines import forget_statement, try_update_deadlines
from frappe_psak_id.psak_id.financial_position import (
	compute_financial_position,
	fiscal_year_start,
	prior_year_end,
)
from frappe_psak_id.psak_id.mpm import (
	DOCTYPE as MEASURE,
)
from frappe_psak_id.psak_id.mpm import (
	SubtotalLines,
	definition_error,
	get_changes,
	get_measures,
	reconcile,
)
from frappe_psak_id.psak_id.report_lines import (
	CASH_FLOW,
	FINANCIAL_POSITION,
	OTHER_COMPREHENSIVE_INCOME,
	PROFIT_OR_LOSS,
	label_field,
)
from frappe_psak_id.psak_id.statement import (
	CONTINUING_OPERATIONS_LINE,
	DISABLED_LINE,
	NO_MATCHING_CONDITION,
	NOT_MAPPED,
	PROFIT_OR_LOSS_LINE,
	check_read_access,
	compute,
)
from frappe_psak_id.psak_id.workflow_lock import (
	may_edit_content,
	throw_content_locked,
	validate_content_lock,
)

DRAFT = "Draft"
UNDER_REVIEW = "Under Review"
APPROVAL_CFO = "Approval CFO"
FINAL = "Final"
REOPENED = "Reopened"
CANCELLED = "Cancelled"
EDITABLE_STATES = (DRAFT, REOPENED)

NO_COMPARATIVE = "None"
SAME_PERIOD_LAST_YEAR = "Same Period Last Year"
RESTATED_PRIOR_YEAR = "Restated Prior Year"

PERIOD_MONTHS = {"Monthly": 1, "Quarterly": 3, "Annual": 12}
# The periodicity of the cash flow checks of each package that presents cash flows (BR-42)
CASH_FLOW_PERIODICITIES = {"Quarterly": "Quarterly", "Annual": "Yearly"}
REOPEN_ROLES = ("PSAK ID - Accounting - Head", "PSAK ID - CFO")
# The rows of a measure in the reconciliation: its base subtotal, each adjustment followed by the lines
# of the statement it comes from, and the measure
MPM_BASE = "Base Subtotal"
MPM_ADJUSTMENT = "Adjustment"
MPM_ADJUSTMENT_LINE = "Adjustment Line"
MPM_MEASURE = "Measure"
UNMAPPED_CHECKS = (NOT_MAPPED, NO_MATCHING_CONDITION, DISABLED_LINE)


class PSAKIDFinancialStatement(Document):
	def autoname(self):
		abbr = frappe.get_cached_value("Company", self.company, "abbr")
		self.name = make_autoname(f"PSAK-{abbr}-{getdate(self.to_date).strftime('%Y-%m')}-.##", doc=self)

	def validate(self):
		check_read_access(self.company)
		validate_content_lock(self)
		self._validate_period()
		self._set_defaults()
		self._validate_comparative()
		self._validate_unique()
		if self.is_new():
			self.compute()
		self._on_state_change()

	def before_submit(self):
		previous = self.get_doc_before_save()
		if not previous or previous.workflow_state != APPROVAL_CFO:
			frappe.throw(_("A statement becomes final only when the CFO approves it."))
		self._validate_period_closed()
		self._validate_unchanged_ledger()
		self.approved_by = frappe.session.user
		self.approved_on = now()

	def before_cancel(self):
		# Only reopen_statement cancels, so a final statement is never undone without a reason and
		# a new version
		if not self.flags.reopen_reason:
			frappe.throw(
				_(
					"A final statement is not cancelled. Use Reopen: it keeps this version and creates a new "
					"one to correct."
				)
			)
		# Frappe sets the workflow state on cancel only through a workflow action, and Reopen is not one
		self.workflow_state = CANCELLED

	def after_insert(self):
		try_update_deadlines(self.company)

	def on_submit(self):
		# Approval can bring a due date forward (BR-45)
		try_update_deadlines(self.company)

	def on_cancel(self):
		# An approved fiscal reconciliation names this statement, but does not keep it from being reopened:
		# its next version picks up the statement that replaces this one
		self.ignore_linked_doctypes = ("PSAK ID Fiscal Reconciliation",)
		try_update_deadlines(self.company)

	def on_trash(self):
		forget_statement(self.name)

	def get_print_context(self) -> dict:
		"""What the Print Format PSAK 118 Financial Statement prints (FR-10)."""
		# Imported here: the print module imports this controller
		from frappe_psak_id.psak_id.print_statement import get_print_context

		return get_print_context(self)

	def compute(self):
		"""Fill the lines and the check results from the General Ledger."""
		result = run_checks(self.company, self.from_date, self.to_date, self.finance_book)
		current, comparative = result.current, self._comparative_statement(result)

		position, prior_position = self._positions()
		cash_flows, prior_cash_flows = self._cash_flows()
		equity, prior_equity = self._changes_in_equity()

		notes = {row.report_line: row.note_no for row in self.lines if row.note_no}
		self.set("lines", [])
		# In the order of the package: financial position, then profit or loss and its OCI
		self._append_lines(FINANCIAL_POSITION, position.lines, prior_position, notes)
		self._append_lines(PROFIT_OR_LOSS, current.lines, comparative, notes)
		if current.has_other_comprehensive_income or (
			comparative and comparative.has_other_comprehensive_income
		):
			self._append_lines(OTHER_COMPREHENSIVE_INCOME, current.oci_lines, comparative, notes, "oci_lines")
		if cash_flows:
			self._append_lines(CASH_FLOW, cash_flows.lines, prior_cash_flows, notes)

		self._set_nature_lines(current, comparative)
		self._set_transition_lines(result.restated)
		self._set_non_cash_transactions(cash_flows)
		self._set_equity_lines(equity, prior_equity)
		self._set_measures(current, comparative)

		issues = result.issues + financial_position_issues(position, CURRENT)
		if cash_flows:
			issues += cash_flow_statement_issues(cash_flows, CASH_FLOW_PERIODICITIES[self.periodicity])
		if equity:
			issues += changes_in_equity_statement_issues(equity, CASH_FLOW_PERIODICITIES[self.periodicity])
		# The restated comparative is classified with this period's mappings, so its gaps are this
		# statement's to fix; it has no field, the message is built from this flag
		self.flags.restated_position = None
		if prior_position and self.comparative == RESTATED_PRIOR_YEAR:
			issues += financial_position_issues(prior_position, RESTATED)
			self.flags.restated_position = prior_position
		self.unmapped_count = len({issue.account for issue in issues if issue.check in UNMAPPED_CHECKS})
		self.erpnext_pl_difference = current.ledger_difference
		self.erpnext_bs_difference = position.ledger_difference
		self.restatement_difference = result.restated.ledger_difference if result.restated else 0
		self.cash_difference = cash_flows.cash_difference if cash_flows else 0
		# Like the restated position, the count has no field: the message is built from this flag
		self.flags.accounts_without_cash_flow_line = len(
			{issue.account for issue in issues if issue.check == NO_CASH_FLOW_LINE}
		)
		self.equity_difference = equity.equity_difference if equity else 0
		self.flags.invalid_equity_components = len(
			{issue.account for issue in issues if issue.check == INVALID_EQUITY_COMPONENT}
		)
		self.flags.equity_component_differences = [
			issue for issue in issues if issue.check == EQUITY_COMPONENT_DIFFERENCE
		]
		self.flags.comprehensive_income_difference = sum(
			flt(issue.amount) for issue in issues if issue.check == COMPREHENSIVE_INCOME_DIFFERENCE
		)
		self.blocking_issues = len([issue for issue in issues if issue.severity == BLOCKING]) + len(
			self.flags.measure_errors
		)
		self.other_items_warnings = "\n".join(
			_("{0}: {1} is above the threshold of {2}.").format(
				issue.report_line, self._money(abs(issue.amount)), self._money(issue.threshold)
			)
			for issue in issues
			if issue.check == OTHER_ITEMS
		)
		self.equity_other_warnings = "\n".join(
			_("{0}: {1} is above the threshold of {2}.").format(
				issue.component, self._money(abs(issue.amount)), self._money(issue.threshold)
			)
			for issue in issues
			if issue.check == OTHER_CHANGES_IN_EQUITY
		)
		self.check_messages = "\n".join(self._blocking_messages())
		self.computed_on = now()

	def _append_lines(self, statement, lines, comparative, notes, comparative_lines="lines"):
		prior_lines = (
			{line.line_code: line for line in comparative.get(comparative_lines) or []} if comparative else {}
		)
		for line in lines:
			prior = prior_lines.get(line.line_code)
			if line.get("hidden") and (not prior or prior.get("hidden")):
				continue
			self.append(
				"lines",
				{
					"statement": statement,
					"report_line": line.line_code,
					"label_id": line.label_id,
					"label_en": line.label_en,
					"category": line.category,
					"line_type": line.line_type,
					"is_other_items": line.is_other_items,
					"note_no": notes.get(line.line_code),
					"amount": line.amount,
					"comparative_amount": prior.amount if prior else 0,
				},
			)

	def _positions(self):
		"""The statement of financial position on the end date and, with a comparative, on the end of
		the prior fiscal year; restated with this period's mappings in the first PSAK 118 year (FR-31)."""
		position = compute_financial_position(self.company, self.to_date, self.finance_book)
		if self.comparative == NO_COMPARATIVE:
			return position, None
		mapping_date = self.to_date if self.comparative == RESTATED_PRIOR_YEAR else None
		prior = compute_financial_position(
			self.company,
			prior_year_end(self.company, self.to_date),
			self.finance_book,
			mapping_date=mapping_date,
		)
		return position, prior

	def _cash_flows(self):
		"""The statement of cash flows of a quarterly or annual package, from the start of the fiscal
		year to the end date (BR-42), and the same period of the prior year as its comparative.

		As in the PSAK 118 Cash Flows report, the comparative is classified with this period's
		mappings (FR-31): mappings in force before the cash flow lines existed have none.
		"""
		dates = cash_flow_dates(self)
		if not dates:
			return None, None
		from_date, to_date = dates
		cash_flows = compute_cash_flows(self.company, from_date, to_date, self.finance_book)
		if self.comparative == NO_COMPARATIVE:
			return cash_flows, None
		prior = compute_cash_flows(
			self.company,
			add_years(from_date, -1),
			add_years(to_date, -1),
			self.finance_book,
			mapping_date=to_date,
		)
		return cash_flows, prior

	def _changes_in_equity(self):
		"""The statement of changes in equity of a quarterly or annual package, over the period of its
		cash flows (BR-42), and the same period of the prior year as its comparative block.

		As in the PSAK 118 Changes in Equity report, the comparative is classified with this period's
		mappings (FR-31).
		"""
		dates = cash_flow_dates(self)
		if not dates:
			return None, None
		from_date, to_date = dates
		equity = compute_changes_in_equity(self.company, from_date, to_date, self.finance_book)
		if self.comparative == NO_COMPARATIVE:
			return equity, None
		prior = compute_changes_in_equity(
			self.company,
			add_years(from_date, -1),
			add_years(to_date, -1),
			self.finance_book,
			mapping_date=to_date,
		)
		return equity, prior

	def _set_equity_lines(self, equity, prior_equity):
		"""One row per line and component of the statement of changes in equity, with the same cell of
		the comparative block. Components of either period are kept, so both blocks have every column;
		as in the report, those only in the comparative come last."""
		self.set("equity_lines", [])
		if not equity:
			return
		prior_rows = {row.line_code: row for row in prior_equity.rows} if prior_equity else {}
		components = [component.line_code for component in equity.components]
		components += [
			component.line_code
			for component in (prior_equity.components if prior_equity else [])
			if component.line_code not in components
		]
		for row in equity.rows:
			prior = prior_rows.get(row.line_code)
			for component in components:
				self.append(
					"equity_lines",
					{
						"movement_line": row.line_code,
						"label_id": row.label_id,
						"label_en": row.label_en,
						"line_type": row.line_type,
						"component": component,
						"amount": flt(row.amounts.get(component)),
						"comparative_amount": flt(prior.amounts.get(component)) if prior else 0,
					},
				)

	def _set_measures(self, current, comparative):
		"""The management-defined performance measures approved for this package, each reconciled to its
		subtotal in the current and the comparative statement with the same definition (BR-39, BR-40),
		and what changed in them this fiscal year (BR-41)."""
		self.set("mpm_lines", [])
		measures = get_measures(self.company, self.to_date, self.periodicity)
		errors, warnings = [], []
		subtotals = SubtotalLines(self.company) if measures.approved else None
		for name in measures.approved:
			measure = frappe.get_doc(MEASURE, name)
			error = definition_error(measure, subtotals)
			if error:
				errors.append(
					_("{0} ({1}) no longer fits the statement. Revise it. {2}").format(
						measure.get(label_field()), name, strip_text(error)
					)
				)
				continue
			result = reconcile(measure, current)
			prior = reconcile(measure, comparative) if comparative else None
			self._append_measure(measure, result, prior, current, comparative, errors)
			for reconciliation in (result, prior) if prior else (result,):
				for overlap in reconciliation.overlaps:
					errors.append(
						_("{0} ({1}): rows {2} and {3} both adjust {4}. Revise the measure.").format(
							measure.get(label_field()), name, *overlap.rows, overlap.account
						)
					)
				for row in reconciliation.misplaced:
					warnings.append(
						_(
							"{0} ({1}): row {2} has no effect, because {3} is on the other side of the base "
							"subtotal. Check its direction."
						).format(measure.get(label_field()), name, row.row, row.account)
					)
		for name in measures.pending:
			label = frappe.db.get_value(MEASURE, name, label_field())
			warnings.append(_("{0} ({1}) is left out until the CFO approves it.").format(label, name))
		self.set(
			"mpm_changes",
			get_changes(
				self.company, fiscal_year_start(self.company, self.to_date), self.to_date, self.periodicity
			),
		)
		# Like the restated position, the errors have no field: the messages are built from this flag
		self.flags.measure_errors = list(dict.fromkeys(errors))
		self.mpm_warnings = "\n".join(dict.fromkeys(warnings))

	def _append_measure(self, measure, result, prior, current, comparative, errors):
		lines = {line.line_code: line for line in current.lines}
		prior_lines = {line.line_code: line for line in comparative.lines} if comparative else {}

		def append(line_type, source, amounts, report_line=None, **values):
			self.append(
				"mpm_lines",
				{
					"mpm": measure.name,
					"line_type": line_type,
					"report_line": report_line,
					"label_id": source.label_id,
					"label_en": source.label_en,
					"amount": amounts[0],
					"comparative_amount": amounts[1],
					# As they are read back, so that approval compares equal rows
					"adjustment": 0,
					"tax_effect": 0,
					"comparative_tax_effect": 0,
					**values,
				},
			)

		base = measure.base_subtotal
		if lines[base].hidden and (not prior_lines or prior_lines[base].hidden):
			if base == CONTINUING_OPERATIONS_LINE:
				# Without discontinued operations it equals profit or loss, which is presented instead
				base = PROFIT_OR_LOSS_LINE
			else:
				errors.append(
					_(
						"{0} ({1}) is reconciled to {2}, which this statement does not present. Revise the "
						"measure with another base subtotal."
					).format(measure.get(label_field()), measure.name, lines[base].get(label_field()))
				)
		append(MPM_BASE, lines[base], (result.base_amount, prior.base_amount if prior else 0), base)

		tax_effects = [0.0, 0.0]
		for index, row in enumerate(result.adjustments):
			prior_row = prior.adjustments[index] if prior else None
			row_effects = (row.tax_effect, prior_row.tax_effect if prior_row else 0)
			tax_effects = [total + effect for total, effect in zip(tax_effects, row_effects, strict=True)]
			append(
				MPM_ADJUSTMENT,
				row,
				(row.amount, prior_row.amount if prior_row else 0),
				adjustment=row.idx,
				tax_effect=row_effects[0],
				comparative_tax_effect=row_effects[1],
				tax_rate=row.tax_rate,
			)
			parts = {line.report_line: line.amount for line in row.lines}
			prior_parts = {line.report_line: line.amount for line in prior_row.lines} if prior_row else {}
			for code, line in lines.items():
				if code in parts or code in prior_parts:
					append(
						MPM_ADJUSTMENT_LINE,
						line,
						(flt(parts.get(code)), flt(prior_parts.get(code))),
						code,
						adjustment=row.idx,
					)
		append(
			MPM_MEASURE,
			measure,
			(result.amount, prior.amount if prior else 0),
			tax_effect=tax_effects[0],
			comparative_tax_effect=tax_effects[1],
		)

	def _set_non_cash_transactions(self, cash_flows):
		"""The investing and financing transactions without cash, left out of the cash flows and
		disclosed in the notes (BR-35)."""
		self.set(
			"non_cash_transactions",
			[
				{
					"posting_date": row.posting_date,
					"voucher_type": row.voucher_type,
					"voucher_no": row.voucher_no,
					"account": row.account,
					"amount": row.amount,
				}
				for row in (cash_flows.non_cash if cash_flows else [])
			],
		)

	def _set_nature_lines(self, current, comparative):
		"""Operating expenses by nature per function line, for a statement presented by function or
		mixed (BR-05): each nature with the amount included in each function line (R-06)."""
		self.set("nature_lines", [])
		presentation = frappe.db.get_value("PSAK ID Company Policy", self.company, "expense_presentation")
		if presentation not in ("By Function", "Mixed"):
			return

		lines = {line.line_code: line for line in current.lines}
		amounts = {}
		for column, statement in ((0, current), (1, comparative)):
			for row in statement.natures if statement else []:
				line = lines.get(row.report_line)
				if line and line.category == "Operating":
					key = (row.expense_nature, row.report_line)
					amounts.setdefault(key, [0.0, 0.0])[column] += row.amount

		natures = frappe.get_meta("PSAK ID Expense Nature Line").get_options("expense_nature").split("\n")
		order = {code: index for index, code in enumerate(lines)}
		for (nature, code), (amount, comparative_amount) in sorted(
			amounts.items(), key=lambda item: (natures.index(item[0][0]), order[item[0][1]])
		):
			self.append(
				"nature_lines",
				{
					"expense_nature": nature,
					"report_line": code,
					"label_id": lines[code].label_id,
					"label_en": lines[code].label_en,
					"amount": amount,
					"comparative_amount": comparative_amount,
				},
			)

	def _set_transition_lines(self, restated):
		"""The prior year reconciled from PSAK 201 lines to PSAK 118 lines (BR-11).

		PSAK 201 amounts are ERPNext's Profit and Loss per account; each account's PSAK 201 line is
		the PSAK 201 line of the PSAK 118 line it is mapped to, so one PSAK 201 line may split over
		several PSAK 118 lines. Accounts without a mapping stay in their own row, and the two totals
		differ by exactly that row (BR-19).
		"""
		self.set("transition_lines", [])
		self.is_transition = bool(restated)
		if not restated:
			self.psak201_profit_or_loss = self.restated_profit_or_loss = 0
			return
		self.psak201_profit_or_loss = restated.ledger_profit_or_loss
		self.restated_profit_or_loss = restated.profit_or_loss

		psak201_lines = dict(
			frappe.get_all(
				"PSAK ID Report Line",
				filters={"statement": "Profit or Loss"},
				fields=["name", "psak201_line"],
				as_list=True,
			)
		)
		groups = {}
		for line in restated.lines:
			if line.line_type == "Line" and flt(line.amount, 2):
				psak201_line = psak201_lines.get(line.line_code) or _("No PSAK 201 line")
				groups.setdefault(psak201_line, []).append(
					{
						"psak201_line": psak201_line,
						"report_line": line.line_code,
						"label_id": line.label_id,
						"label_en": line.label_en,
						"category": line.category,
						"amount": line.amount,
					}
				)
		if flt(restated.ledger_difference, 2):
			groups.setdefault(_("Not mapped"), []).append(
				{"psak201_line": _("Not mapped"), "amount": -restated.ledger_difference}
			)
		# Rows of one PSAK 201 line together, in the order its first PSAK 118 line is presented
		for rows in groups.values():
			for row in rows:
				self.append("transition_lines", row)

	def _comparative_statement(self, result):
		if self.comparative == NO_COMPARATIVE:
			return None
		if self.comparative == RESTATED_PRIOR_YEAR and result.restated:
			return result.restated
		# Restated: the prior year classified with this period's mappings (BR-11)
		mapping_date = self.to_date if self.comparative == RESTATED_PRIOR_YEAR else None
		return compute(
			self.company,
			add_years(self.from_date, -1),
			add_years(self.to_date, -1),
			finance_book=self.finance_book,
			mapping_date=mapping_date,
		)

	def _blocking_messages(self) -> list[str]:
		"""What stops the statement from being sent for review, in plain words (FR-12)."""
		messages = []
		if self.unmapped_count:
			messages.append(
				_("{0} accounts with a balance have no PSAK 118 line. Map them in Mapping Control.").format(
					self.unmapped_count
				)
			)
		if flt(self.erpnext_pl_difference):
			messages.append(
				_(
					"The profit or loss differs from ERPNext's Profit and Loss by {0}. Open Mapping Control to "
					"find the accounts."
				).format(self._money(self.erpnext_pl_difference))
			)
		if flt(self.erpnext_bs_difference):
			messages.append(
				_(
					"The statement of financial position differs from ERPNext's Balance Sheet by {0}. Open "
					"Mapping Control to find the accounts."
				).format(self._money(self.erpnext_bs_difference))
			)
		restated = self.flags.restated_position
		if restated and restated.ledger_difference:
			messages.append(
				_(
					"The restated statement of financial position on {0} differs from ERPNext's Balance Sheet "
					"by {1}. Map the prior year's accounts in Mapping Control."
				).format(formatdate(restated.to_date), self._money(restated.ledger_difference))
			)
		if self.flags.accounts_without_cash_flow_line:
			messages.append(
				_(
					"{0} accounts with a balance or movements have no cash flow line. Mapping Control lists "
					"them; set the Cash Flow Line of their mappings in PSAK ID Account Mapping."
				).format(self.flags.accounts_without_cash_flow_line)
			)
		if flt(self.cash_difference):
			messages.append(
				_(
					"The closing cash of the statement of cash flows differs from the cash and cash equivalents "
					"in the ledger by {0}. Open Mapping Control to find the accounts."
				).format(self._money(self.cash_difference))
			)
		if self.flags.invalid_equity_components:
			messages.append(
				_(
					"{0} equity accounts have an Equity Component that is not an enabled equity line of the "
					"statement of financial position. Correct their mappings in PSAK ID Account Mapping."
				).format(self.flags.invalid_equity_components)
			)
		if flt(self.equity_difference):
			messages.append(
				_(
					"The closing equity of the statement of changes in equity differs from the statement of "
					"financial position by {0}. Open Mapping Control to find the accounts."
				).format(self._money(self.equity_difference))
			)
		elif self.flags.equity_component_differences:
			messages.append(
				_(
					"The closing balance of {0} in the statement of changes in equity differs from its line "
					"in the statement of financial position. Open Mapping Control to find the accounts."
				).format(", ".join(issue.report_line for issue in self.flags.equity_component_differences))
			)
		if flt(self.flags.comprehensive_income_difference):
			messages.append(
				_(
					"Total comprehensive income in the statement of changes in equity differs from the "
					"statement of profit or loss and other comprehensive income by {0}. Open Mapping "
					"Control to find the accounts."
				).format(self._money(self.flags.comprehensive_income_difference))
			)
		if flt(self.restatement_difference):
			messages.append(
				_(
					"The restated prior year differs from its PSAK 201 profit or loss by {0}. Map the prior "
					"year's accounts in Mapping Control."
				).format(self._money(self.restatement_difference))
			)
		return messages + (self.flags.measure_errors or [])

	def _money(self, amount) -> str:
		return fmt_money(flt(amount), currency=self.currency)

	def _validate_period(self):
		months = PERIOD_MONTHS[self.periodicity]
		from_date, to_date = getdate(self.from_date), getdate(self.to_date)
		expected_end = getdate(get_last_day(add_months(from_date, months - 1)))
		if from_date.day != 1 or to_date != expected_end:
			frappe.throw(
				_(
					"A {0} statement covers {1} whole months: from the first day of a month to the last day "
					"of its last month. Starting {2}, it ends {3}."
				).format(_(self.periodicity).lower(), months, formatdate(from_date), formatdate(expected_end))
			)

	def _set_defaults(self):
		policy = frappe.db.get_value(
			"PSAK ID Company Policy", self.company, ["default_unit", "currency"], as_dict=True
		)
		if not self.unit:
			self.unit = (policy and policy.default_unit) or "Full"
		self.currency = (policy and policy.currency) or frappe.get_cached_value(
			"Company", self.company, "default_currency"
		)
		start, end = getdate(self.from_date), getdate(self.to_date)
		period = formatdate(start, "MMM yyyy")
		if (start.year, start.month) != (end.year, end.month):
			period = f"{period} \u2013 {formatdate(end, 'MMM yyyy')}"
		self.title = f"{self.company} {period}"

	def _validate_comparative(self):
		if self.comparative != RESTATED_PRIOR_YEAR and is_transition_period(
			self.company, self.from_date, self.to_date
		):
			adoption_date = frappe.db.get_value("PSAK ID Company Policy", self.company, "adoption_date")
			frappe.throw(
				_(
					"{0} applies PSAK 118 from {1}. In that first year the comparative is the prior year "
					"restated with this year's mappings: choose Restated Prior Year."
				).format(self.company, formatdate(adoption_date))
			)

	def _validate_unique(self):
		duplicate = frappe.db.exists(
			self.doctype,
			{
				"name": ("!=", self.name),
				"company": self.company,
				"from_date": self.from_date,
				"to_date": self.to_date,
				"finance_book": self.finance_book or ("is", "not set"),
				"docstatus": ("<", 2),
			},
		)
		if duplicate:
			frappe.throw(
				_("{0} already covers this company, period and finance book. Open that statement.").format(
					duplicate
				),
				frappe.DuplicateEntryError,
			)

	def _on_state_change(self):
		previous = self.get_doc_before_save()
		old_state = previous.workflow_state if previous else None
		if not old_state or old_state == self.workflow_state:
			return
		if self.workflow_state == UNDER_REVIEW and old_state in EDITABLE_STATES:
			# Review always starts from the ledger as it is now, never from values computed earlier
			self.compute()
			self._validate_ready_for_review()
			self.prepared_by, self.prepared_on = frappe.session.user, now()
			self.return_reason = None
		elif self.workflow_state == APPROVAL_CFO:
			self.reviewed_by, self.reviewed_on = frappe.session.user, now()
			self.return_reason = None
		elif (old_state, self.workflow_state) in ((UNDER_REVIEW, DRAFT), (APPROVAL_CFO, UNDER_REVIEW)):
			if not (self.return_reason or "").strip():
				frappe.throw(_("Give the reason for sending the statement back."), frappe.MandatoryError)
			self.add_comment(
				"Comment", _("Sent back to {0}: {1}").format(_(self.workflow_state), self.return_reason)
			)

	def _validate_ready_for_review(self):
		messages = self._blocking_messages()
		if self.other_items_warnings and not strip_text(self.other_items_note):
			messages.append(
				_(
					"Other Items lines are above the company threshold. Explain what they consist of in Other "
					"Items Breakdown."
				)
			)
		if self.equity_other_warnings and not strip_text(self.equity_other_note):
			messages.append(
				_(
					"Other changes in equity are above the company threshold. Explain them in Other Changes "
					"in Equity Explanation."
				)
			)
		if messages:
			frappe.throw(
				"<br>".join(messages), title=_("The statement is not ready for review"), exc=StatementNotReady
			)

	def _validate_period_closed(self):
		if not period_is_closed(self.company, self.from_date, self.to_date, self.periodicity == "Annual"):
			frappe.throw(
				_(
					"Close {0} to {1} in ERPNext before approving: a closed Accounting Period covering it, or "
					"a Period Closing Voucher for an annual statement. Then no entry can change the approved "
					"amounts."
				).format(formatdate(self.from_date), formatdate(self.to_date)),
				title=_("The period is not closed"),
			)

	def _validate_unchanged_ledger(self):
		fresh = frappe.get_doc(self.as_dict())
		fresh.compute()
		changed = sorted(
			set(_changed_lines(self.lines, fresh.lines, "report_line"))
			| set(_changed_lines(self.equity_lines, fresh.equity_lines, "movement_line", "component"))
			| set(
				_changed_lines(
					self.mpm_lines,
					fresh.mpm_lines,
					"mpm",
					"line_type",
					"adjustment",
					"report_line",
					"tax_effect",
					"comparative_tax_effect",
				)
			)
		)
		if (
			changed
			or len(fresh.lines) != len(self.lines)
			or len(fresh.equity_lines) != len(self.equity_lines)
			or len(fresh.mpm_lines) != len(self.mpm_lines)
			or len(fresh.mpm_changes) != len(self.mpm_changes)
			or fresh.blocking_issues
		):
			frappe.throw(
				_(
					"The ledger or a performance measure changed after the statement was reviewed ({0}). Send "
					"it back to Draft, where it is recomputed on the next review."
				).format(", ".join(changed) or _("check results")),
				title=_("The amounts no longer match the ledger"),
			)


class StatementNotReady(frappe.ValidationError):
	pass


def _changed_lines(stored_rows, fresh_rows, *keys) -> list[str]:
	"""The lines of ``fresh_rows`` whose amounts are not among ``stored_rows``."""

	def values(row):
		return (*(row.get(key) for key in keys), flt(row.amount, 2), flt(row.comparative_amount, 2))

	stored = {values(row) for row in stored_rows}
	return [row.get(keys[0]) for row in fresh_rows if values(row) not in stored]


def statement_lines(doc, statement: str = PROFIT_OR_LOSS) -> list:
	"""The lines of one statement of the package.

	Lines saved before the package existed have no statement and are all profit or loss lines.
	"""
	return [line for line in doc.lines if (line.statement or PROFIT_OR_LOSS) == statement]


def cash_flow_dates(doc) -> tuple | None:
	"""The period the statement of cash flows of the package covers: from the start of the fiscal
	year in a quarterly or annual package (BR-42); None for a monthly one."""
	periodicity = CASH_FLOW_PERIODICITIES.get(doc.periodicity)
	if not periodicity:
		return None
	return cash_flow_period(doc.company, doc.from_date, doc.to_date, periodicity)


def strip_text(html) -> str:
	return frappe.utils.strip_html(html or "").strip()


def period_is_closed(company: str, from_date, to_date, annual: bool) -> bool:
	"""Whether ERPNext no longer accepts entries in the period (BR-13).

	Closed Accounting Periods may cover it together, e.g. three closed months for a quarter; an
	annual statement may instead rely on a submitted Period Closing Voucher for the year.
	"""
	from_date, to_date = getdate(from_date), getdate(to_date)
	if annual and frappe.db.exists(
		"Period Closing Voucher",
		{
			"company": company,
			"docstatus": 1,
			"period_start_date": ("<=", from_date),
			"period_end_date": (">=", to_date),
		},
	):
		return True

	periods = frappe.get_all(
		"Accounting Period",
		filters={
			"company": company,
			"start_date": ("<=", to_date),
			"end_date": (">=", from_date),
			**accounting_period_filters(),
		},
		fields=["name", "start_date", "end_date"],
		order_by="start_date",
	)
	closed = set(
		frappe.get_all(
			"Closed Document",
			filters={
				"parenttype": "Accounting Period",
				"parent": ("in", [period.name for period in periods] or [""]),
				"closed": 1,
			},
			pluck="parent",
		)
	)
	covered_until = getdate(add_days(from_date, -1))
	for period in periods:
		if period.name not in closed:
			continue
		if getdate(period.start_date) > getdate(add_days(covered_until, 1)):
			break
		covered_until = max(covered_until, getdate(period.end_date))
	return covered_until >= to_date


@frappe.whitelist()
def refresh_statement(name: str) -> None:
	"""Recompute a Draft or Reopened statement from the General Ledger (FR-07)."""
	doc = frappe.get_doc("PSAK ID Financial Statement", name)
	doc.check_permission("write")
	if doc.docstatus != 0 or doc.workflow_state not in EDITABLE_STATES:
		frappe.throw(
			_("Only Draft or Reopened statements are recomputed. Send this one back to Draft first.")
		)
	doc.compute()
	doc.save()


@frappe.whitelist()
def set_return_reason(name: str, reason: str) -> None:
	"""Record why a statement is sent back, just before the workflow action that sends it back."""
	doc = frappe.get_doc("PSAK ID Financial Statement", name)
	doc.check_permission("write")
	if doc.workflow_state not in (UNDER_REVIEW, APPROVAL_CFO):
		frappe.throw(_("Only a statement under review or awaiting approval is sent back."))
	if not may_edit_content(doc):
		throw_content_locked(doc)
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Give the reason for sending the statement back."), frappe.MandatoryError)
	doc.db_set("return_reason", reason)


@frappe.whitelist()
def reopen_statement(name: str, reason: str) -> str:
	"""Cancel a final statement and return the amendment created to correct it (FR-09, BR-08)."""
	doc = frappe.get_doc("PSAK ID Financial Statement", name)
	doc.check_permission("read")
	if not set(REOPEN_ROLES) & set(frappe.get_roles()):
		frappe.throw(
			_("Only an Accounting Head or the CFO can reopen a final statement."), frappe.PermissionError
		)
	if doc.docstatus != 1:
		frappe.throw(_("Only a final statement can be reopened."))
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Give the reason for reopening the statement."), frappe.MandatoryError)

	# The roles were checked above; ignore_permissions because Cancel is otherwise granted to no one,
	# which keeps the standard Cancel button off final statements
	doc.flags.reopen_reason = reason
	doc.flags.ignore_permissions = True
	doc.cancel()
	doc.add_comment("Comment", _("Reopened: {0}").format(reason))

	amendment = frappe.copy_doc(doc, ignore_no_copy=False)
	amendment.update(
		{
			"docstatus": 0,
			"amended_from": doc.name,
			"reopen_reason": reason,
			"reopened_by": frappe.session.user,
			"reopened_on": now(),
		}
	)
	amendment.flags.ignore_permissions = True
	amendment.insert()
	# Frappe's workflow starts every new document in its first state; Reopened tells reviewers this
	# version replaces a final one
	amendment.db_set("workflow_state", REOPENED)
	return amendment.name
