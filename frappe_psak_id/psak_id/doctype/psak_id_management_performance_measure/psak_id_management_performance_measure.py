# Copyright (c) 2026, Thinkspedia and contributors
# For license information, please see license.txt

"""The definition of one management-defined performance measure, approved by the CFO before any
statement presents it (BR-39).

The workflow (fixture ``PSAK ID Management Performance Measure``) moves it from Draft through
Approval CFO to Approved. An approved definition is never edited: Revise cancels it and creates an
amendment, so the version in force on an earlier date stays on record (BR-41), and Stop Using ends
it. PSAK 118 paragraph 124 asks for an explanation and a reason when a measure is added, changed or
no longer used; both are required here, except for the measures of the first PSAK 118 year.
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.model.naming import make_autoname
from frappe.utils import add_years, flt, formatdate, getdate, now

from frappe_psak_id.psak_id.mapping import final_until
from frappe_psak_id.psak_id.mpm import (
	EXCLUDE,
	STANDARD_SUBTOTALS,
	SubtotalLines,
	specified_subtotal,
)
from frappe_psak_id.psak_id.statement import check_read_access

DRAFT = "Draft"
APPROVAL_CFO = "Approval CFO"
CANCELLED = "Cancelled"

CHANGE_ROLES = ("PSAK ID - Accounting - Head", "PSAK ID - CFO")
SOURCE_FIELDS = {"Report Line": "report_line", "Account": "account", "Expense Nature": "expense_nature"}


class PSAKIDManagementPerformanceMeasure(Document):
	def autoname(self):
		abbr = frappe.get_cached_value("Company", self.company, "abbr")
		self.name = make_autoname(f"PSAK-MPM-{abbr}-.##", doc=self)

	def validate(self):
		check_read_access(self.company)
		self._validate_packages()
		self._validate_valid_from()
		self._validate_unique_label()
		self._validate_base_subtotal()
		for row in self.adjustments:
			self._validate_source(row)
			self._validate_tax(row)
		self._validate_definition()
		self._set_change_note_required()
		self._on_state_change()

	def before_submit(self):
		previous = self.get_doc_before_save()
		if not previous or previous.workflow_state != APPROVAL_CFO:
			frappe.throw(_("A measure is approved only by the CFO, after it is sent for approval."))
		self.approved_by = frappe.session.user
		self.approved_on = now()

	def before_cancel(self):
		# Only revise_measure cancels, so an approved definition always has a successor and a reason
		if not self.flags.change_reason:
			frappe.throw(
				_(
					"An approved measure is not cancelled. Use Revise to change it or Stop Using to end it: "
					"both keep this version."
				)
			)
		# Frappe sets the workflow state on cancel only through a workflow action, and Revise is not one
		self.workflow_state = CANCELLED

	def _validate_packages(self):
		if not (self.show_in_monthly or self.show_in_quarterly or self.show_in_annual):
			frappe.throw(_("Choose at least one kind of statement that presents this measure."))

	def _validate_valid_from(self):
		_validate_open_date(self.company, self.valid_from)
		if not self.amended_from:
			return
		previous = frappe.db.get_value(self.doctype, self.amended_from, "valid_from")
		if getdate(self.valid_from) < getdate(previous):
			frappe.throw(
				_("The version this one replaces is valid from {0}. Start on that date or later.").format(
					formatdate(previous)
				)
			)

	def _validate_unique_label(self):
		for fieldname in ("label_id", "label_en"):
			duplicate = frappe.db.exists(
				self.doctype,
				{
					"name": ("!=", self.name),
					"company": self.company,
					fieldname: self.get(fieldname),
					"docstatus": ("<", 2),
					"stopped_from": ("is", "not set"),
				},
			)
			if duplicate:
				frappe.throw(
					_("{0} already defines {1} for this company. Revise that measure instead.").format(
						duplicate, frappe.bold(self.get(fieldname))
					),
					frappe.DuplicateEntryError,
				)

	def _validate_base_subtotal(self):
		if self.base_subtotal not in STANDARD_SUBTOTALS:
			frappe.throw(
				_(
					"Choose a subtotal that PSAK 118 specifies as the base, such as gross profit, operating "
					"profit or loss, or profit or loss. {0} is not one of them."
				).format(self.base_subtotal)
			)
		if frappe.db.get_value("PSAK ID Report Line", self.base_subtotal, "disabled"):
			frappe.throw(_("{0} is disabled, so statements do not present it.").format(self.base_subtotal))

	def _validate_source(self, row):
		source_field = SOURCE_FIELDS[row.source_type]
		for fieldname in SOURCE_FIELDS.values():
			if fieldname != source_field:
				row.set(fieldname, None)
		if not row.get(source_field):
			frappe.throw(
				_("Row {0}: choose the {1} of the adjustment.").format(
					row.idx, _(row.meta.get_label(source_field))
				),
				frappe.MandatoryError,
			)
		if any(
			other.idx < row.idx and other.get(source_field) == row.get(source_field)
			for other in self.adjustments
		):
			frappe.throw(
				_("Row {0}: {1} is already adjusted in another row.").format(row.idx, row.get(source_field))
			)
		if row.source_type == "Account":
			self._validate_account(row)

	def _validate_account(self, row):
		account = frappe.db.get_value(
			"Account", row.account, ["company", "is_group", "root_type"], as_dict=True
		)
		if (
			account.company != self.company
			or account.is_group
			or account.root_type not in ("Income", "Expense")
		):
			frappe.throw(
				_("Row {0}: {1} must be an income or expense account of {2}, and not a group.").format(
					row.idx, row.account, self.company
				)
			)

	def _validate_tax(self, row):
		if row.tax_treatment != "Custom Rate":
			row.tax_rate = 0
		elif not 0 < flt(row.tax_rate) <= 100:
			frappe.throw(_("Row {0}: enter a tax rate above 0% and up to 100%.").format(row.idx))
		if row.tax_treatment != "No Tax Effect":
			row.no_tax_reason = None
		elif not row.no_tax_reason:
			frappe.throw(
				_("Row {0}: choose why the adjustment has no tax effect. It is disclosed.").format(row.idx),
				frappe.MandatoryError,
			)

	def _validate_definition(self):
		subtotals = SubtotalLines(self.company)
		base_lines = subtotals.of(self.base_subtotal)
		for row in self.adjustments:
			if row.source_type != "Report Line":
				continue
			line = subtotals.lines.get(row.report_line)
			if not line or line.line_type != "Line" or line.disabled:
				frappe.throw(
					_(
						"Row {0}: {1} must be an enabled line of the statement of profit or loss, not a "
						"subtotal."
					).format(row.idx, row.report_line)
				)
			in_base = row.report_line in base_lines
			if row.direction == EXCLUDE and not in_base:
				frappe.throw(
					_("Row {0}: {1} is not part of {2}, so it cannot be excluded from it.").format(
						row.idx, row.report_line, self.base_subtotal
					)
				)
			if row.direction != EXCLUDE and in_base:
				frappe.throw(
					_("Row {0}: {1} is already part of {2}. Including it would count it twice.").format(
						row.idx, row.report_line, self.base_subtotal
					)
				)
		specified = specified_subtotal(self.base_subtotal, self.adjustments, subtotals)
		if specified:
			frappe.throw(
				_(
					"This definition results in {0}, a subtotal PSAK 118 specifies. Such a subtotal is not a "
					"management-defined performance measure and needs no reconciliation."
				).format(frappe.bold(specified)),
				title=_("Not a management-defined performance measure"),
			)

	def _set_change_note_required(self):
		"""A revision always explains the change; a new measure does after the first PSAK 118 year, when
		there are earlier statements without it."""
		adoption_date = frappe.db.get_value("PSAK ID Company Policy", self.company, "adoption_date")
		added_later = adoption_date and getdate(self.valid_from) >= getdate(add_years(adoption_date, 1))
		self.change_note_required = int(bool(self.amended_from or added_later))

	def _on_state_change(self):
		previous = self.get_doc_before_save()
		old_state = previous.workflow_state if previous else None
		if not old_state or old_state == self.workflow_state:
			return
		if self.workflow_state == APPROVAL_CFO:
			self._validate_change_note()
			self.return_reason = None
		elif (old_state, self.workflow_state) == (APPROVAL_CFO, DRAFT):
			if not (self.return_reason or "").strip():
				frappe.throw(_("Give the reason for sending the measure back."), frappe.MandatoryError)
			self.add_comment(
				"Comment", _("Sent back to {0}: {1}").format(_(self.workflow_state), self.return_reason)
			)

	def _validate_change_note(self):
		if not self.change_note_required:
			return
		if not (self.change_reason or "").strip() or not (self.change_explanation or "").strip():
			frappe.throw(
				_(
					"PSAK 118 requires an explanation when a measure is added or changed. Fill in Reason for "
					"the Change and What Changed and Its Effects before sending it to the CFO."
				),
				frappe.MandatoryError,
			)


def _validate_open_date(company: str, date) -> None:
	"""Refuse a date inside a final statement: what that statement presented stays as it was."""
	final = final_until(company)
	if final and getdate(date) <= getdate(final):
		frappe.throw(
			_("Statements of {0} are final until {1}. Choose a later date.").format(
				company, formatdate(final)
			)
		)


def _get_approved_measure(name: str):
	"""The measure, when the user may revise or stop it."""
	doc = frappe.get_doc("PSAK ID Management Performance Measure", name)
	doc.check_permission("read")
	if not set(CHANGE_ROLES) & set(frappe.get_roles()):
		frappe.throw(
			_("Only an Accounting Head or the CFO can change an approved measure."), frappe.PermissionError
		)
	if doc.docstatus != 1 or doc.stopped_from:
		frappe.throw(_("Only an approved measure that is still used can be changed."))
	return doc


@frappe.whitelist()
def set_return_reason(name: str, reason: str) -> None:
	"""Record why a measure is sent back, just before the workflow action that sends it back."""
	doc = frappe.get_doc("PSAK ID Management Performance Measure", name)
	doc.check_permission("write")
	if doc.workflow_state != APPROVAL_CFO:
		frappe.throw(_("Only a measure awaiting approval is sent back."))
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Give the reason for sending the measure back."), frappe.MandatoryError)
	doc.db_set("return_reason", reason)


@frappe.whitelist()
def revise_measure(name: str, valid_from: str, reason: str) -> str:
	"""Cancel an approved measure and return the amendment that replaces it from ``valid_from``."""
	doc = _get_approved_measure(name)
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Give the reason for revising the measure."), frappe.MandatoryError)

	# The roles were checked above; ignore_permissions because Cancel is otherwise granted to no one,
	# which keeps the standard Cancel button off approved measures
	doc.flags.change_reason = reason
	doc.flags.ignore_permissions = True
	doc.cancel()
	doc.add_comment("Comment", _("Revised: {0}").format(reason))

	amendment = frappe.copy_doc(doc, ignore_no_copy=False)
	amendment.update(
		{
			"docstatus": 0,
			"amended_from": doc.name,
			"valid_from": valid_from,
			"change_reason": reason,
		}
	)
	amendment.flags.ignore_permissions = True
	amendment.insert()
	return amendment.name


@frappe.whitelist()
def stop_measure(name: str, stopped_from: str, reason: str, explanation: str) -> None:
	"""Stop presenting an approved measure in statements ending on or after ``stopped_from``."""
	doc = _get_approved_measure(name)
	reason, explanation = (reason or "").strip(), (explanation or "").strip()
	if not reason or not explanation:
		frappe.throw(
			_("PSAK 118 requires the reason for no longer using a measure and the effects of stopping."),
			frappe.MandatoryError,
		)
	if getdate(stopped_from) < getdate(doc.valid_from):
		frappe.throw(
			_("The measure is valid from {0}. Stop using it on that date or later.").format(
				formatdate(doc.valid_from)
			)
		)
	_validate_open_date(doc.company, stopped_from)
	doc.db_set(
		{
			"stopped_from": getdate(stopped_from),
			"stop_reason": reason,
			"stop_explanation": explanation,
			"stopped_by": frappe.session.user,
			"stopped_on": now(),
		}
	)
	doc.add_comment("Comment", _("Not used from {0}: {1}").format(formatdate(stopped_from), reason))
