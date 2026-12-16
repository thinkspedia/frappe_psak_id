"""Due dates of the compliance obligations of each company.

The calendar is worked out again every day and whenever the company policy or an obligation
changes, so running it twice never adds a deadline twice. Deadlines that are submitted or that a
user closed are history and stay as they are.
"""

from datetime import date

import frappe
from frappe.utils import add_days, add_months, cint, get_last_day, getdate

from frappe_psak_id.psak_id.compliance import (
	ANNUAL,
	DEED_DATE,
	FIRST_AND_THIRD_QUARTER,
	HALF_YEARLY,
	LIMITED_COMPANY,
	NEXT_WORKING_DAY,
	PUBLIC_COMPANY,
	SOLE_SHAREHOLDER_COMPANY,
)
from frappe_psak_id.psak_id.compliance_reminders import notify_early_authorisation, send_reminders

DOCTYPE = "PSAK ID Compliance Deadline"
OPEN = "Open"
OVERDUE = "Overdue"
SUBMITTED = "Submitted"
NOT_APPLICABLE = "Not Applicable"

MONTHS_AHEAD = 12
WORKING_DAYS_AFTER_AUTHORISATION = 2
# Without an accountant's report the shortest period applies, also when the policy does not say
MONTHS_BY_ASSURANCE = {"Unaudited": 1, "Limited Review": 2, "Audited": 3}
INTERIM_MONTHS = {HALF_YEARLY: (6,), FIRST_AND_THIRD_QUARTER: (3, 9)}


def update_calendar() -> None:
	"""Daily job: reminders follow the due dates of today, so they come second."""
	update_all_deadlines()
	send_reminders()


def update_all_deadlines() -> None:
	"""Work out the calendar of every company; one that fails does not stop the others."""
	companies = set(frappe.get_all("PSAK ID Company Policy", pluck="company"))
	companies.update(
		frappe.get_all(DOCTYPE, filters={"status": ("in", (OPEN, OVERDUE))}, pluck="company", distinct=True)
	)
	for company in sorted(companies):
		try_update_deadlines(company)


def try_update_deadlines(company: str) -> None:
	"""Update the calendar from work that must go on when the calendar cannot be updated."""
	frappe.db.savepoint("compliance_deadlines")
	try:
		update_deadlines(company)
	except Exception:
		frappe.db.rollback(save_point="compliance_deadlines")
		frappe.log_error(
			title="PSAK ID compliance deadlines", reference_doctype="Company", reference_name=company
		)


def update_deadlines(company: str) -> None:
	"""Create the deadlines due within a year, and bring the ones still open up to date."""
	policy = _get_policy(company)
	existing = {
		(row.obligation, getdate(row.period_end)): row
		for row in frappe.get_all(
			DOCTYPE,
			filters={"company": company},
			fields=[
				"name",
				"obligation",
				"period_end",
				"status",
				"closed_automatically",
				"deed_date",
				"extended_to",
			],
		)
	}
	today = getdate()
	horizon = getdate(add_months(today, MONTHS_AHEAD))
	required = set()

	if policy:
		fiscal_years = get_fiscal_years(company, horizon)
		statements = _get_statements(company)
		for obligation in _get_obligations(policy):
			for period_end in get_period_ends(obligation.frequency, fiscal_years):
				key = (obligation.name, period_end)
				row = existing.get(key)
				values = get_due_dates(obligation, policy, period_end, row and row.deed_date)
				if values["due_date"] < getdate(policy.compliance_start_date):
					continue
				statement = statements.get((_periodicity(obligation), period_end))
				values.update(_moved_due_date(obligation, policy, values["due_date"], row, statement))
				due_date = values["due_date"]
				if not row and due_date > horizon:
					continue
				required.add(key)
				if row and not _is_open(row):
					continue
				overdue = due_date < today and not values["is_estimated"]
				values.update(
					authority=obligation.authority,
					financial_statement=statement and statement.name,
					status=OVERDUE if overdue else OPEN,
					closed_automatically=0,
				)
				_save(row, values, company=company, obligation=obligation.name, period_end=period_end)

	for key, row in existing.items():
		if key not in required and row.status in (OPEN, OVERDUE):
			_save(row, {"status": NOT_APPLICABLE, "closed_automatically": 1})


def forget_statement(name: str) -> None:
	"""Unlink a statement that is being deleted, so a deadline never stands in the way."""
	for deadline in frappe.get_all(DOCTYPE, filters={"financial_statement": name}, pluck="name"):
		frappe.db.set_value(DOCTYPE, deadline, "financial_statement", None)


def get_due_dates(obligation, policy, period_end: date, deed_date: date | str | None = None) -> dict:
	"""Return the due date of a period before and after the holiday rule of the obligation."""
	from_deed = obligation.due_basis == DEED_DATE
	if from_deed and deed_date:
		base = getdate(deed_date)
	else:
		months = cint(obligation.months_after)
		if obligation.months_by_assurance:
			months = MONTHS_BY_ASSURANCE.get(policy.interim_assurance, 1)
		base = getdate(get_last_day(add_months(period_end, months))) if months else period_end
	statutory_date = getdate(add_days(base, cint(obligation.days_after)))

	due_date = statutory_date
	if obligation.holiday_rule == NEXT_WORKING_DAY:
		due_date = next_working_day(statutory_date, get_holiday_list(policy))
	return {
		"statutory_date": statutory_date,
		"due_date": due_date,
		"is_estimated": cint(from_deed and not deed_date),
	}


def get_regular_due_date(deadline) -> date:
	"""Return the due date of a deadline without its extension."""
	policy = _get_policy(deadline.company)
	obligation = frappe.get_cached_doc("PSAK ID Compliance Obligation", deadline.obligation)
	return get_due_dates(obligation, policy, getdate(deadline.period_end), deadline.deed_date)["due_date"]


def _moved_due_date(obligation, policy, due_date: date, row, statement) -> dict:
	"""Return the due date after an extension or an early authorisation of the statements."""
	if row and row.extended_to:
		return {"due_date": getdate(row.extended_to), "authorised_on": None}
	if obligation.early_authorisation and statement and statement.docstatus == 1:
		authorised_on = getdate(statement.approved_on)
		day = authorised_on
		for _working_day in range(WORKING_DAYS_AFTER_AUTHORISATION):
			day = next_working_day(getdate(add_days(day, 1)), get_holiday_list(policy))
		if day < due_date:
			return {"due_date": day, "authorised_on": authorised_on}
	return {"due_date": due_date, "authorised_on": None}


def next_working_day(day: date, holiday_list: str | None) -> date:
	"""Return the day itself, or the first day after it that is no weekend and no holiday."""
	while day.weekday() >= 5 or (
		holiday_list and frappe.db.exists("Holiday", {"parent": holiday_list, "holiday_date": day})
	):
		day = getdate(add_days(day, 1))
	return day


def get_holiday_list(policy) -> str | None:
	return policy.holiday_list or frappe.get_cached_value("Company", policy.company, "default_holiday_list")


def are_holidays_known(company: str, day: date | str) -> bool:
	"""Whether the holiday list of the company covers a day. Lists are usually made per year."""
	policy = _get_policy(company)
	holiday_list = policy and get_holiday_list(policy)
	if not holiday_list:
		return False
	from_date, to_date = frappe.db.get_value("Holiday List", holiday_list, ["from_date", "to_date"])
	return getdate(from_date) <= getdate(day) <= getdate(to_date)


def get_period_ends(frequency: str, fiscal_years: list[tuple[date, date]]) -> list[date]:
	"""Return the period ends an obligation covers. A short year leaves out what it does not reach."""
	if frequency == ANNUAL:
		return [end for _start, end in fiscal_years]
	period_ends = []
	for start, end in fiscal_years:
		for months in INTERIM_MONTHS[frequency]:
			period_end = getdate(add_days(add_months(start, months), -1))
			if period_end < end:
				period_ends.append(period_end)
	return period_ends


def get_fiscal_years(company: str, until: date) -> list[tuple[date, date]]:
	"""Return the fiscal years of a company that started by a day, oldest first.

	Years that are not created yet follow from the last one. A company with fiscal years of its
	own only shares the years before its first one.
	"""
	rows = frappe.get_all(
		"Fiscal Year",
		filters={"disabled": 0},
		fields=["name", "year_start_date", "year_end_date"],
		order_by="year_start_date",
	)
	companies = {}
	for row in frappe.get_all("Fiscal Year Company", fields=["parent", "company"]):
		companies.setdefault(row.parent, set()).add(row.company)

	years = [
		(getdate(row.year_start_date), getdate(row.year_end_date))
		for row in rows
		if company in companies.get(row.name, ())
	]
	shared = [
		(getdate(row.year_start_date), getdate(row.year_end_date))
		for row in rows
		if row.name not in companies
	]
	if years:
		first_start = years[0][0]
		shared = [year for year in shared if year[1] < first_start]
	years = shared + years

	while years and years[-1][1] < until:
		start = getdate(add_days(years[-1][1], 1))
		years.append((start, getdate(add_days(add_months(start, 12), -1))))
	return [year for year in years if year[0] <= until]


def _get_policy(company: str):
	"""Return the compliance profile, or nothing when the company stays out of the calendar."""
	return frappe.db.get_value(
		"PSAK ID Company Policy",
		{"company": company, "legal_form": ("is", "set"), "compliance_start_date": ("is", "set")},
		[
			"company",
			"legal_form",
			"is_public_company",
			"audit_required",
			"interim_assurance",
			"holiday_list",
			"compliance_start_date",
		],
		as_dict=True,
	)


def _get_statements(company: str) -> dict:
	"""Return the statement of each period: the final one, and the one without a finance book first."""
	statements = {}
	for row in frappe.get_all(
		"PSAK ID Financial Statement",
		filters={"company": company, "docstatus": ("<", 2), "periodicity": ("in", ("Annual", "Quarterly"))},
		fields=["name", "periodicity", "to_date", "docstatus", "approved_on", "finance_book"],
		order_by="creation",
	):
		key = (row.periodicity, getdate(row.to_date))
		best = statements.get(key)
		if not best or _preference(row) > _preference(best):
			statements[key] = row
	return statements


def _preference(statement) -> tuple:
	return statement.docstatus, not statement.finance_book


def _periodicity(obligation) -> str:
	return "Annual" if obligation.frequency == ANNUAL else "Quarterly"


def _get_obligations(policy) -> list:
	applies_to = ["All"]
	if policy.legal_form in (LIMITED_COMPANY, SOLE_SHAREHOLDER_COMPANY):
		applies_to.append(policy.legal_form)
	if policy.is_public_company:
		applies_to.append(PUBLIC_COMPANY)
	if policy.audit_required:
		applies_to.append("Audited Company")
	return frappe.get_all(
		"PSAK ID Compliance Obligation",
		filters={"enabled": 1, "applies_to": ("in", applies_to)},
		fields=[
			"name",
			"authority",
			"frequency",
			"due_basis",
			"months_by_assurance",
			"months_after",
			"days_after",
			"holiday_rule",
			"early_authorisation",
		],
	)


def _is_open(row) -> bool:
	# What the system closed opens again when the profile asks for it; what a user closed does not
	return row.status in (OPEN, OVERDUE) or bool(row.closed_automatically)


def _save(row, values: dict, **key) -> None:
	doc = frappe.get_doc(DOCTYPE, row.name) if row else frappe.get_doc({"doctype": DOCTYPE, **key})
	if row and not _differs(doc, values):
		return
	authorised_on = values.get("authorised_on")
	is_brought_forward = row and authorised_on and getdate(doc.authorised_on or "1900-01-01") != authorised_on
	doc.update(values)
	# Nobody edits due dates by hand; the controller refuses a change without this mark
	doc.flags.deadline_action = True
	doc.save(ignore_permissions=True)
	if is_brought_forward:
		notify_early_authorisation(doc)


def _differs(doc, values: dict) -> bool:
	for fieldname, value in values.items():
		current = doc.get(fieldname)
		if (getdate(current) if isinstance(value, date) and current else current) != value:
			return True
	return False
