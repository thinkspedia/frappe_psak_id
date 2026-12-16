# Copyright (c) 2026, Thinkspedia and contributors
# For license information, please see license.txt

"""Attachment 1 (Lampiran 1) of the annual corporate income tax return of one company and tax year.

The amounts come from the ledger through ``fiscal.reconcile`` and are calculated again on every save;
people only enter the fiscal adjustments. The workflow (fixture ``PSAK ID Fiscal Reconciliation``)
moves it from Draft through Under Review and Approval CFO to Approved (BR-56). Every step forward
needs the checks to pass (BR-49, BR-53, BR-54, BR-55), and after the review the ledger may not have
changed. An approved reconciliation is corrected only through an amendment with a reason, which is
also how a corrected return (pembetulan) is recorded.
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.model.naming import append_number_if_name_exists
from frappe.query_builder.functions import Max
from frappe.utils import cint, flt, fmt_money, now

from frappe_psak_id.psak_id.fiscal import PURCHASES, reconcile
from frappe_psak_id.psak_id.fiscal_adjustments import (
	adjustment_codes,
	adjustment_errors,
	adjustment_hints,
	adjustment_warnings,
	validate_adjustments,
)
from frappe_psak_id.psak_id.fiscal_mapping import NOT_CONFIRMED, NOT_MAPPED, OTHER_SECTOR, get_fiscal_sector
from frappe_psak_id.psak_id.statement import check_read_access
from frappe_psak_id.psak_id.workflow_lock import (
	may_edit_content,
	throw_content_locked,
	validate_content_lock,
)

DOCTYPE = "PSAK ID Fiscal Reconciliation"
DRAFT = "Draft"
UNDER_REVIEW = "Under Review"
APPROVAL_CFO = "Approval CFO"
CANCELLED = "Cancelled"
CORRECTION_ROLES = ("PSAK ID - Accounting - Head", "PSAK ID - CFO")

# Names in one message; the Fiscal Mapping Control lists them all
_MAX_NAMES = 10
_LINE_FIELDS = (
	"fiscal_account",
	"account_code",
	"label_id",
	"section",
	"line_type",
	"is_contra",
	"commercial",
	"not_taxable",
	"final_tax",
	"taxable",
	"positive",
	"negative",
	"fiscal",
)


class ReconciliationNotReady(frappe.ValidationError):
	pass


class PSAKIDFiscalReconciliation(Document):
	def autoname(self):
		abbr = frappe.get_cached_value("Company", self.company, "abbr")
		self.name = append_number_if_name_exists(DOCTYPE, f"PSAK-FR-{abbr}-{self.tax_year}")

	def onload(self):
		self.set_onload("adjustment_codes", adjustment_codes())

	def validate(self):
		check_read_access(self.company)
		validate_content_lock(self)
		self._validate_unique()
		previous = self.get_doc_before_save()
		old_state = previous.workflow_state if previous else None
		moved = bool(old_state) and old_state != self.workflow_state
		sent_back = (old_state, self.workflow_state) in ((UNDER_REVIEW, DRAFT), (APPROVAL_CFO, UNDER_REVIEW))
		if moved and sent_back:
			self._record_return()
			return
		if not previous or moved or may_edit_content(previous):
			self.compute()
		if moved:
			self._validate_ready(previous)
			self._record_step()

	def before_submit(self):
		previous = self.get_doc_before_save()
		if not previous or previous.workflow_state != APPROVAL_CFO:
			frappe.throw(_("A reconciliation is approved only by the CFO, after the review."))
		self.approved_by, self.approved_on = frappe.session.user, now()

	def before_cancel(self):
		# Only correct_reconciliation cancels, so an approved reconciliation always has a successor
		if not self.flags.correction_reason:
			frappe.throw(
				_(
					"An approved reconciliation is not cancelled. Use Correct: it keeps this version and creates a new one."
				)
			)
		# Frappe sets the workflow state on cancel only through a workflow action, and Correct is not one
		self.workflow_state = CANCELLED

	def compute(self):
		"""Fill the lines, the results and the checks from the General Ledger and the adjustments."""
		self.sector = get_fiscal_sector(self.company)
		validate_adjustments(self.adjustments, self.sector)
		result = reconcile(self.company, self.tax_year, [row.as_dict() for row in self.adjustments])
		self.currency = result.currency
		for row in self.adjustments:
			row.currency = result.currency
		self._set_lines(result)
		self._set_financial_statement(result)
		self.update(
			{
				field: result[field]
				for field in (
					"commercial_profit",
					"fiscal_net_income",
					"outside_profit",
					"net_profit",
					"pl_difference",
					"bs_difference",
				)
			}
		)
		self.outside_accounts = frappe.as_json(
			[{"account": row.account, "amount": row.amount} for row in result.outside]
		)
		errors = self._mapping_errors(result) + adjustment_errors(
			self.adjustments, result.lines, result.currency
		)
		self.blocking_issues = len(errors)
		self.check_messages = "\n".join(errors)
		self.warnings = "\n".join(self._amount_warnings(result) + adjustment_warnings(self.adjustments))
		self.hints = "\n".join(adjustment_hints(self.company, self.adjustments, result.lines, result.to_date))
		self.computed_on = now()

	def _set_lines(self, result):
		# Rows are kept while the form is the same, so the change history shows changed amounts and
		# not a hundred rows removed and added on every save
		if [row.fiscal_account for row in self.lines] != [line.fiscal_account for line in result.lines]:
			self.set("lines", [])
			for _line in result.lines:
				self.append("lines", {})
		for row, line in zip(self.lines, result.lines, strict=True):
			row.update({field: line[field] for field in _LINE_FIELDS})
			row.update(
				{
					"currency": result.currency,
					"adjustment_codes": ", ".join(line.codes),
					"ledger_amount": flt(line.get("ledger_amount")),
					"accounts": frappe.as_json(line.accounts),
				}
			)

	def _set_financial_statement(self, result):
		"""The final annual statement of the year, and what entered its books afterwards (BR-55)."""
		statement = frappe.db.get_value(
			"PSAK ID Financial Statement",
			{
				"company": self.company,
				"periodicity": "Annual",
				"from_date": result.from_date,
				"to_date": result.to_date,
				"finance_book": ("is", "not set"),
				"docstatus": 1,
			},
			["name", "approved_on"],
			as_dict=True,
		)
		self.financial_statement = statement.name if statement else None
		self.ledger_changes = None
		vouchers = _vouchers_since(self.company, result.to_date, statement.approved_on) if statement else []
		if vouchers:
			self.ledger_changes = _("{0} vouchers entered or cancelled after {1} was final: {2}").format(
				len(vouchers), statement.name, _names([row.voucher_no for row in vouchers])
			)

	def _mapping_errors(self, result) -> list[str]:
		errors = []
		for issue, message in (
			(NOT_MAPPED, _("Map these accounts to Attachment 1: {0}")),
			(OTHER_SECTOR, _("These accounts are mapped to the form of another sector: {0}")),
			(NOT_CONFIRMED, _("Confirm the mapping of these accounts: {0}")),
		):
			accounts = [row.account for row in result.issues if row.issue == issue]
			if accounts:
				errors.append(message.format(_names(accounts)))
		if result.pl_difference:
			errors.append(
				_("Profit differs from ERPNext's Profit and Loss by {0}.").format(
					fmt_money(result.pl_difference, currency=result.currency)
				)
			)
		if result.bs_difference:
			errors.append(
				_("The financial position differs from ERPNext's Balance Sheet by {0}.").format(
					fmt_money(result.bs_difference, currency=result.currency)
				)
			)
		return errors

	def _amount_warnings(self, result) -> list[str]:
		warnings = []
		equity = [row.account for row in result.outside if row.root_type == "Equity"]
		if equity:
			warnings.append(
				_(
					"Corporate income tax is booked in equity, so ERPNext's net profit does not include it. It is shown in retained earnings: {0}"
				).format(_names(equity))
			)
		purchases = PURCHASES.get(result.sector)
		negative = [
			line.account_code
			for line in result.lines
			if line.line_type in ("Account", "Derived") and line.commercial < 0
		]
		if purchases in negative:
			negative.remove(purchases)
			warnings.append(
				_(
					"Purchases ({0}) come out negative. Check the accounts mapped to the cost of goods sold and to inventory."
				).format(purchases)
			)
		if negative:
			warnings.append(
				_("These lines have a negative amount. Check their accounts: {0}").format(_names(negative))
			)
		return warnings

	def _validate_ready(self, previous):
		messages = [message for message in (self.check_messages or "").split("\n") if message]
		if self.ledger_changes and not (self.ledger_change_note or "").strip():
			messages.append(
				_(
					"The ledger changed after the financial statement was final. Explain it in Explanation of the Changes."
				)
			)
		if messages:
			frappe.throw(
				"<br>".join(frappe.utils.escape_html(message) for message in messages),
				title=_("The reconciliation is not ready"),
				exc=ReconciliationNotReady,
			)
		if previous.workflow_state == DRAFT:
			return
		# What was reviewed must be what goes on: adjustments may change here, the ledger may not
		reviewed = {row.fiscal_account: flt(row.commercial, 2) for row in previous.lines}
		changed = [
			row.account_code
			for row in self.lines
			if reviewed.get(row.fiscal_account) != flt(row.commercial, 2)
		]
		if changed:
			frappe.throw(
				_(
					"The ledger or the mapping changed after the review, on lines {0}. Send the reconciliation back to be reviewed again."
				).format(_names(changed)),
				title=_("The amounts no longer match the ledger"),
			)

	def _record_step(self):
		user = {
			UNDER_REVIEW: ("prepared_by", "prepared_on"),
			APPROVAL_CFO: ("reviewed_by", "reviewed_on"),
		}.get(self.workflow_state)
		if user:
			self.set(user[0], frappe.session.user)
			self.set(user[1], now())
		self.return_reason = None

	def _record_return(self):
		if not (self.return_reason or "").strip():
			frappe.throw(_("Give the reason for sending the reconciliation back."), frappe.MandatoryError)
		self.add_comment(
			"Comment", _("Sent back to {0}: {1}").format(_(self.workflow_state), self.return_reason)
		)

	def _validate_unique(self):
		duplicate = frappe.db.exists(
			DOCTYPE,
			{
				"name": ("!=", self.name),
				"company": self.company,
				"tax_year": self.tax_year,
				"docstatus": ("<", 2),
			},
		)
		if duplicate:
			frappe.throw(
				_("{0} already covers this company and tax year. Open that reconciliation.").format(
					duplicate
				),
				frappe.DuplicateEntryError,
			)


def _names(names: list) -> str:
	if len(names) <= _MAX_NAMES:
		return ", ".join(names)
	return _("{0} and {1} more").format(", ".join(names[:_MAX_NAMES]), len(names) - _MAX_NAMES)


def _vouchers_since(company: str, to_date, approved_on) -> list:
	"""Vouchers of the statement's books with an entry made, or reversed by a cancellation, after
	``approved_on``. Closing the year changes no amount that the return reports."""
	gle = frappe.qb.DocType("GL Entry")
	return (
		frappe.qb.from_(gle)
		.select(gle.voucher_no, Max(gle.creation).as_("last_entry"))
		.where(gle.company == company)
		.where(gle.posting_date <= to_date)
		.where(gle.creation > approved_on)
		.where(gle.voucher_type != "Period Closing Voucher")
		.groupby(gle.voucher_no)
		.orderby(Max(gle.creation))
		.run(as_dict=True)
	)


@frappe.whitelist(methods=["POST"])
def refresh_reconciliation(name: str) -> None:
	"""Calculate a draft again, after the ledger or the mapping changed."""
	doc = frappe.get_doc(DOCTYPE, name)
	doc.check_permission("write")
	if doc.docstatus != 0 or doc.workflow_state != DRAFT:
		frappe.throw(_("Only a draft is recomputed. Send this reconciliation back to Draft first."))
	doc.save()


@frappe.whitelist(methods=["POST"])
def copy_adjustments(name: str) -> dict:
	"""Add the adjustments of the latest earlier year, without their amounts (OQ-23)."""
	doc = frappe.get_doc(DOCTYPE, name)
	doc.check_permission("write")
	if doc.docstatus != 0 or doc.workflow_state != DRAFT:
		frappe.throw(_("Adjustments are copied only into a draft."))
	source = _previous_reconciliation(doc)
	if not source:
		frappe.throw(_("{0} has no reconciliation of an earlier tax year.").format(doc.company))
	lines = {row.account_code: row.fiscal_account for row in doc.lines if row.line_type != "Heading"}
	present = {
		(row.fiscal_account, row.adjustment_type, row.adjustment_code or "") for row in doc.adjustments
	}
	copied = 0
	for row in source.adjustments:
		# The company may use the form of another sector this year; most codes are on every form
		fiscal_account = lines.get(row.fiscal_account.split("-", 1)[1])
		key = (fiscal_account, row.adjustment_type, row.adjustment_code or "")
		if not fiscal_account or key in present:
			continue
		present.add(key)
		doc.append(
			"adjustments",
			{
				"fiscal_account": fiscal_account,
				"adjustment_type": row.adjustment_type,
				"adjustment_code": row.adjustment_code,
				"difference_type": row.difference_type,
				"explanation": row.explanation,
				"amount": 0,
			},
		)
		copied += 1
	if copied:
		doc.save()
	return {"copied": copied, "source": source.name}


def _previous_reconciliation(doc):
	start = frappe.get_cached_value("Fiscal Year", doc.tax_year, "year_start_date")
	reconciliations = dict(
		frappe.get_all(
			DOCTYPE,
			filters={"company": doc.company, "docstatus": ("<", 2), "name": ("!=", doc.name)},
			fields=["tax_year", "name"],
			as_list=True,
		)
	)
	years = frappe.get_all(
		"Fiscal Year",
		filters={"name": ("in", list(reconciliations)), "year_end_date": ("<", start)},
		order_by="year_end_date desc",
		limit=1,
		pluck="name",
	)
	return frappe.get_doc(DOCTYPE, reconciliations[years[0]]) if years else None


@frappe.whitelist(methods=["POST"])
def set_return_reason(name: str, reason: str) -> None:
	"""Record why a reconciliation is sent back, just before the workflow action that does it."""
	doc = frappe.get_doc(DOCTYPE, name)
	doc.check_permission("write")
	if doc.workflow_state not in (UNDER_REVIEW, APPROVAL_CFO):
		frappe.throw(_("Only a reconciliation under review or awaiting approval is sent back."))
	if not may_edit_content(doc):
		throw_content_locked(doc)
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Give the reason for sending the reconciliation back."), frappe.MandatoryError)
	doc.db_set("return_reason", reason)


@frappe.whitelist(methods=["POST"])
def correct_reconciliation(name: str, reason: str) -> str:
	"""Cancel an approved reconciliation and return the amendment that corrects it (BR-56)."""
	doc = frappe.get_doc(DOCTYPE, name)
	doc.check_permission("read")
	if not set(CORRECTION_ROLES) & set(frappe.get_roles()):
		frappe.throw(
			_("Only an Accounting Head or the CFO can correct an approved reconciliation."),
			frappe.PermissionError,
		)
	if doc.docstatus != 1:
		frappe.throw(_("Only an approved reconciliation can be corrected."))
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Give the reason for the correction."), frappe.MandatoryError)

	# The roles were checked above; ignore_permissions because Cancel is otherwise granted to no one,
	# which keeps the standard Cancel button off approved reconciliations
	doc.flags.correction_reason = reason
	doc.flags.ignore_permissions = True
	doc.cancel()
	doc.add_comment("Comment", _("Corrected: {0}").format(reason))

	amendment = frappe.copy_doc(doc, ignore_no_copy=False)
	amendment.update(
		{
			"docstatus": 0,
			"amended_from": doc.name,
			"revision_no": cint(doc.revision_no) + 1,
			"correction_reason": reason,
			# Still about the same entries; the preparer adds to it when more came in
			"ledger_change_note": doc.ledger_change_note,
		}
	)
	amendment.flags.ignore_permissions = True
	amendment.insert()
	return amendment.name


def validate_not_approved(company: str, tax_year: str) -> None:
	"""Refuse a change to what an approved reconciliation is based on."""
	approved = frappe.db.exists(DOCTYPE, {"company": company, "tax_year": tax_year, "docstatus": 1})
	if approved:
		frappe.throw(
			_("The mapping of tax year {0} is locked: {1} is approved. Use Correct on it first.").format(
				tax_year, approved
			),
			title=_("The content is locked"),
		)
