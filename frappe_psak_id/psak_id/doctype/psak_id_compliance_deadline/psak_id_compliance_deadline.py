# Copyright (c) 2026, Thinkspedia and contributors
# For license information, please see license.txt

"""A report one company has to submit for one period.

The calendar (``compliance_deadlines``) sets the due date and whether it is overdue. What people
record, such as a submission or an extension, goes through the functions below, which keep the
evidence complete (BR-47). Any other change is refused, also through the API.
"""

import frappe
from frappe import _
from frappe.core.doctype.version.version import get_diff
from frappe.model.document import Document
from frappe.utils import add_months, cint, formatdate, get_last_day, getdate

from frappe_psak_id.psak_id.compliance import DEED_DATE, NEXT_WORKING_DAY
from frappe_psak_id.psak_id.compliance_deadlines import (
	NOT_APPLICABLE,
	OPEN,
	OVERDUE,
	SUBMITTED,
	are_holidays_known,
	get_regular_due_date,
	update_deadlines,
)

DOCTYPE = "PSAK ID Compliance Deadline"
HEAD = "PSAK ID - Accounting - Head"
TAX_RETURN = "DJP-SPT"
RECONCILIATION = "PSAK ID Fiscal Reconciliation"


class PSAKIDComplianceDeadline(Document):
	def autoname(self):
		# One deadline per company, obligation and period: the name keeps a second one out
		abbr = frappe.get_cached_value("Company", self.company, "abbr")
		self.name = f"{self.obligation}-{abbr}-{getdate(self.period_end)}"

	def onload(self):
		is_open = self.status in (OPEN, OVERDUE)
		obligation = frappe.get_cached_doc("PSAK ID Compliance Obligation", self.obligation)
		self.set_onload(
			"holidays_unknown",
			is_open
			and obligation.holiday_rule == NEXT_WORKING_DAY
			and not are_holidays_known(self.company, self.due_date),
		)
		# The link title is the English one for everybody
		if frappe.local.lang == "id":
			self.set_onload("obligation_title", obligation.title_id)
		self.set_onload("counts_from_deed", obligation.due_basis == DEED_DATE)
		self.set_onload("max_extension_months", cint(obligation.max_extension_months))
		if self.obligation == TAX_RETURN:
			self.set_onload("fiscal_reconciliation", _fiscal_reconciliation(self.company, self.period_end))

	def validate(self):
		if self.flags.deadline_action:
			return
		previous = self.get_doc_before_save()
		if not previous or get_diff(previous, self):
			frappe.throw(_("Deadlines are kept by the compliance calendar. Use the buttons on the deadline."))


@frappe.whitelist()
def record_submission(
	name: str, submitted_on: str, receipt_no: str | None = None, evidence: str | None = None
) -> None:
	"""Close a deadline with the day the report was submitted and the proof of it."""
	doc = _get_open_deadline(name)
	submitted_on = _past_date(doc, submitted_on, _("Submitted On"))
	receipt_no = (receipt_no or "").strip()
	if not (receipt_no or evidence):
		frappe.throw(_("Enter the receipt number or attach the evidence."), frappe.MandatoryError)
	if evidence:
		_validate_evidence(evidence)
	_save(
		doc,
		status=SUBMITTED,
		submitted_on=submitted_on,
		receipt_no=receipt_no,
		evidence=evidence,
	)


@frappe.whitelist()
def extend_deadline(name: str, extended_to: str, filed_on: str, reason: str) -> None:
	"""Move the due date to the day the authority was notified of, within what it allows."""
	doc = _get_open_deadline(name)
	months = cint(
		frappe.db.get_value("PSAK ID Compliance Obligation", doc.obligation, "max_extension_months")
	)
	if not months:
		frappe.throw(_("This report cannot be extended."))
	regular = get_regular_due_date(doc)
	latest = getdate(add_months(regular, months))
	if regular == getdate(get_last_day(regular)):
		latest = getdate(get_last_day(latest))
	extended_to = getdate(extended_to)
	if not regular < extended_to <= latest:
		frappe.throw(
			_("The extended due date must be after {0} and no later than {1}.").format(
				formatdate(regular), formatdate(latest)
			)
		)
	filed_on = _past_date(doc, filed_on, _("Notice Filed On"))
	if filed_on > regular:
		frappe.throw(
			_("The authority must be notified by the original due date, {0}.").format(formatdate(regular))
		)
	_save(
		doc,
		extended_to=extended_to,
		extension_filed_on=filed_on,
		extension_reason=_required_reason(reason),
	)
	update_deadlines(doc.company)


@frappe.whitelist()
def set_deed_date(name: str, deed_date: str) -> None:
	"""Count the due date from the notarial deed instead of an estimate (BR-59)."""
	doc = _get_open_deadline(name)
	if frappe.db.get_value("PSAK ID Compliance Obligation", doc.obligation, "due_basis") != DEED_DATE:
		frappe.throw(_("The due date of this report does not count from a deed."))
	deed_date = _past_date(doc, deed_date, _("Deed Date"))
	_save(doc, deed_date=deed_date)
	update_deadlines(doc.company)


@frappe.whitelist()
def mark_not_applicable(name: str, reason: str) -> None:
	"""Close a deadline the company does not have, with the reason."""
	doc = _get_open_deadline(name)
	_save(doc, status=NOT_APPLICABLE, not_applicable_reason=_required_reason(reason))


@frappe.whitelist()
def reopen_deadline(name: str, reason: str) -> None:
	"""Undo a submission or a closure recorded by mistake; the history keeps what it said."""
	doc = _get_deadline(name)
	if HEAD not in frappe.get_roles():
		frappe.throw(_("Only an Accounting Head can reopen a deadline."), frappe.PermissionError)
	if doc.status in (OPEN, OVERDUE):
		frappe.throw(_("This deadline is already open."))
	if doc.closed_automatically:
		frappe.throw(
			_("The system closed this deadline. It opens again when the Company Policy asks for the report.")
		)
	reason = _required_reason(reason)
	_save(
		doc,
		status=OPEN,
		submitted_on=None,
		receipt_no=None,
		evidence=None,
		not_applicable_reason=None,
	)
	doc.add_comment("Comment", _("Reopened: {0}").format(frappe.utils.escape_html(reason)))
	update_deadlines(doc.company)


@frappe.whitelist()
def get_calendar_events(
	doctype: str,
	start: str,
	end: str,
	field_map: str | None = None,
	filters: str | list | None = None,
	fields: str | list | None = None,
	order_by: str | None = None,
) -> list[dict]:
	"""Return the deadlines due between two dates, as the calendar view asks for them.

	Reports that do not apply are left out: there is nothing to do on that day.
	"""
	filters = [
		*(frappe.parse_json(filters) or []),
		[DOCTYPE, "due_date", "between", [getdate(start), getdate(end)]],
		[DOCTYPE, "status", "!=", NOT_APPLICABLE],
	]
	deadlines = frappe.get_list(
		DOCTYPE,
		filters=filters,
		fields=["name", "obligation", "company", "due_date", "status", "is_estimated"],
		order_by="due_date, company, obligation",
	)
	title_field = "title_id" if frappe.local.lang == "id" else "title_en"
	titles = dict(frappe.get_all("PSAK ID Compliance Obligation", fields=["name", title_field], as_list=True))
	return [
		{
			"name": row.name,
			# A day is narrow and cuts the title, so the company comes first and briefly
			"title": frappe.utils.escape_html(
				f"{frappe.get_cached_value('Company', row.company, 'abbr')}: {titles.get(row.obligation)}"
			),
			"tooltip": f"{titles.get(row.obligation)} ({row.company})",
			"start": row.due_date,
			"end": row.due_date,
			"all_day": 1,
			"convert_to_user_tz": 0,
			"status": row.status,
			"is_estimated": row.is_estimated,
		}
		for row in deadlines
	]


def _get_deadline(name: str):
	doc = frappe.get_doc(DOCTYPE, name)
	doc.check_permission("write")
	return doc


def _get_open_deadline(name: str):
	doc = _get_deadline(name)
	if doc.status not in (OPEN, OVERDUE):
		frappe.throw(_("This deadline is closed. An Accounting Head can reopen it."))
	return doc


def _save(doc, **values) -> None:
	doc.update(values)
	doc.flags.deadline_action = True
	doc.save()


def _past_date(doc, value: str, label: str):
	if not value:
		frappe.throw(_("Enter {0}.").format(label), frappe.MandatoryError)
	day = getdate(value)
	if day > getdate():
		frappe.throw(_("{0} cannot be in the future.").format(label))
	if day <= getdate(doc.period_end):
		frappe.throw(_("{0} must be after the period ends on {1}.").format(label, formatdate(doc.period_end)))
	return day


def _required_reason(reason: str) -> str:
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Give the reason."), frappe.MandatoryError)
	return reason


def _validate_evidence(file_url: str) -> None:
	"""Accept only a private file the user can read: a receipt holds tax data of the company."""
	files = frappe.get_all("File", filters={"file_url": file_url}, pluck="name")
	if not any(frappe.has_permission("File", "read", file) for file in files):
		frappe.throw(_("Upload the evidence again: the file was not found."))
	if not file_url.startswith("/private/"):
		frappe.throw(_("Upload the evidence as a private file."))


def _fiscal_reconciliation(company: str, period_end) -> dict | None:
	"""The tax year of an annual return, and the reconciliation behind it that the user can read.
	Nothing while ERPNext has no fiscal year for the period."""
	owners = {}
	for row in frappe.get_all(
		"Fiscal Year Company",
		filters={"parenttype": "Fiscal Year"},
		fields=["parent", "company"],
	):
		owners.setdefault(row.parent, set()).add(row.company)
	years = [
		year
		for year in frappe.get_all(
			"Fiscal Year",
			filters={"year_end_date": period_end, "disabled": 0},
			order_by="year_start_date",
			pluck="name",
		)
		if company in owners.get(year, (company,))
	]
	if not years:
		return None
	if frappe.has_permission(RECONCILIATION, "read"):
		# get_list applies the user's permissions
		existing = frappe.get_list(
			RECONCILIATION,
			filters={"company": company, "tax_year": ["in", years], "docstatus": ["<", 2]},
			fields=["name", "tax_year"],
			limit=1,
		)
		if existing:
			return existing[0]
	# A fiscal year of the company itself comes before a shared one, as in the calendar
	return {"name": None, "tax_year": next((year for year in years if year in owners), years[0])}
