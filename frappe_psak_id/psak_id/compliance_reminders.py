"""Reminders of compliance deadlines (BR-46).

The Accounting Head and the CFO who can read a deadline are told a number of days before it is due,
again three days before, and once when it is overdue. Each reminder is sent once per due date, so an
extended deadline is reminded again. A day the scheduler did not run is caught up on the next.
"""

import frappe
from frappe import _
from frappe.desk.doctype.notification_settings.notification_settings import (
	is_email_notifications_enabled,
	is_notifications_enabled,
)
from frappe.email.doctype.email_account.email_account import EmailAccount
from frappe.utils import cint, date_diff, escape_html, formatdate, get_url_to_form, getdate

DEADLINE = "PSAK ID Compliance Deadline"
RECIPIENT_ROLES = ("PSAK ID - Accounting - Head", "PSAK ID - CFO")

FIRST = "First"
FINAL = "Final"
OVERDUE = "Overdue"
# In the order they are sent: an earlier one is never sent after a later one
REMINDERS = (FIRST, FINAL, OVERDUE)
FINAL_REMINDER_DAYS = 3


def send_reminders() -> None:
	"""Send the reminders that are due today; one that fails does not stop the others."""
	reminder_days = dict(
		frappe.get_all("PSAK ID Compliance Obligation", fields=["name", "reminder_days"], as_list=True)
	)
	for row in frappe.get_all(
		DEADLINE,
		filters={"status": ("in", ("Open", "Overdue"))},
		fields=["name", "obligation", "status", "due_date", "last_reminder", "reminded_due_date"],
		order_by="due_date",
	):
		reminder = _reminder_due(row, cint(reminder_days.get(row.obligation)))
		if not reminder:
			continue
		_try_notify(frappe.get_doc(DEADLINE, row.name), _reminder_text, reminder)


def notify_early_authorisation(deadline) -> None:
	"""Tell at once that approving the statements brought a due date forward (BR-45)."""
	if getdate(deadline.due_date) < getdate():
		return
	# At most two working days are left, so only the overdue reminder still makes sense
	_try_notify(deadline, _authorisation_text, FINAL)


def get_recipients(deadline) -> list[str]:
	"""Return the enabled users with a recipient role who can read this deadline."""
	users = frappe.get_all(
		"Has Role", filters={"role": ("in", RECIPIENT_ROLES), "parenttype": "User"}, pluck="parent"
	)
	enabled = frappe.get_all(
		"User",
		filters={"name": ("in", users), "enabled": 1, "user_type": "System User"},
		pluck="name",
		order_by="name",
	)
	return [
		user
		for user in enabled
		if user != "Administrator" and frappe.has_permission(DEADLINE, "read", deadline, user=user)
	]


def _reminder_due(row, reminder_days: int) -> str | None:
	days_left = date_diff(row.due_date, getdate())
	if row.status == OVERDUE:
		reminder = OVERDUE
	elif days_left < 0:
		# An estimate that has passed: it is never overdue
		return None
	elif days_left <= FINAL_REMINDER_DAYS:
		reminder = FINAL
	elif days_left <= reminder_days:
		reminder = FIRST
	else:
		return None
	if row.last_reminder and getdate(row.reminded_due_date) == getdate(row.due_date):
		if REMINDERS.index(reminder) <= REMINDERS.index(row.last_reminder):
			return None
	return reminder


def _try_notify(deadline, get_text, reminder: str) -> None:
	"""Notify and remember it. A failure is logged: the calendar itself must go on."""
	frappe.db.savepoint("compliance_reminder")
	try:
		_notify(deadline, get_text)
		deadline.db_set(
			{"last_reminder": reminder, "reminded_due_date": deadline.due_date}, update_modified=False
		)
	except Exception:
		frappe.db.rollback(save_point="compliance_reminder")
		frappe.log_error(
			title="PSAK ID compliance reminder", reference_doctype=DEADLINE, reference_name=deadline.name
		)


def _notify(deadline, get_text) -> None:
	titles = frappe.db.get_value(
		"PSAK ID Compliance Obligation", deadline.obligation, ["title_id", "title_en"], as_dict=True
	)
	can_email = bool(EmailAccount.find_outgoing())
	for user in get_recipients(deadline):
		email, language = frappe.db.get_value("User", user, ["email", "language"])
		language = language or frappe.db.get_default("lang") or "en"
		title = titles.title_id if language == "id" else titles.title_en
		text = get_text(deadline, f"{title} ({deadline.company})", language)
		if is_notifications_enabled(user):
			frappe.get_doc(
				{
					"doctype": "Notification Log",
					# Frappe never emails an Alert by itself, so the email below is the only one
					"type": "Alert",
					"for_user": user,
					"from_user": frappe.session.user,
					"document_type": DEADLINE,
					"document_name": deadline.name,
					"subject": escape_html(text),
				}
			).insert(ignore_permissions=True)
		if can_email and is_email_notifications_enabled(user):
			_send_email(deadline, email, text, language)


def _send_email(deadline, email: str, text: str, language: str) -> None:
	frappe.sendmail(
		recipients=[email],
		subject=text,
		template="new_notification",
		args={
			"body_content": escape_html(text),
			"description": None,
			"document_type": DEADLINE,
			"document_name": deadline.name,
			"doc_link": get_url_to_form(DEADLINE, deadline.name),
		},
		header=[_("Compliance Calendar", lang=language), "orange"],
		reference_doctype=DEADLINE,
		reference_name=deadline.name,
	)


def _reminder_text(deadline, title: str, language: str) -> str:
	due_date = formatdate(deadline.due_date)
	if deadline.status == OVERDUE:
		return _("{0}: overdue, it was due on {1}.", lang=language).format(title, due_date)
	if deadline.is_estimated:
		return _(
			"{0}: estimated due date {1}. Enter the deed date to set the actual one.", lang=language
		).format(title, due_date)
	days_left = date_diff(deadline.due_date, getdate())
	if not days_left:
		return _("{0}: due today, {1}.", lang=language).format(title, due_date)
	return _("{0}: due on {1}. Days left: {2}.", lang=language).format(title, due_date, days_left)


def _authorisation_text(deadline, title: str, language: str) -> str:
	return _(
		"{0}: the CFO approved the statements on {1}, so the report is now due on {2}.", lang=language
	).format(title, formatdate(deadline.authorised_on), formatdate(deadline.due_date))
