# Copyright (c) 2026, Thinkspedia and contributors
# For license information, please see license.txt

"""Accounts with a balance that still need a confirmed line of Attachment 1 in the tax year."""

import frappe
from frappe import _

from frappe_psak_id.psak_id.fiscal_mapping import (
	ISSUES,
	NOT_CONFIRMED,
	NOT_MAPPED,
	OTHER_SECTOR,
	mapping_issues,
)
from frappe_psak_id.psak_id.statement import check_read_access


def execute(filters: dict | None = None):
	filters = frappe._dict(filters or {})
	if not filters.company or not filters.tax_year:
		frappe.throw(_("Choose the company and the tax year."), frappe.MandatoryError)
	check_read_access(filters.company)
	currency = frappe.get_cached_value("Company", filters.company, "default_currency")
	issues = mapping_issues(filters.company, filters.tax_year)
	lines = {
		row.name: f"{row.account_code} {row.label_id}"
		for row in frappe.get_all("PSAK ID Fiscal Account", fields=["name", "account_code", "label_id"])
	}
	data = [
		{
			**row,
			"currency": currency,
			"issue_label": _issue_label(row.issue),
			"fiscal_line": lines.get(row.fiscal_account),
			"detail": _detail(row),
		}
		for row in issues
	]
	message = None if data else _("Every account with a balance has a confirmed line of Attachment 1.")
	return _columns(), data, message, None, _summary(issues)


def _columns() -> list[dict]:
	return [
		{
			"fieldname": "account",
			"label": _("Account"),
			"fieldtype": "Link",
			"options": "Account",
			"width": 260,
		},
		{
			"fieldname": "account_group",
			"label": _("Account Group"),
			"fieldtype": "Link",
			"options": "Account",
			"width": 220,
		},
		{
			"fieldname": "amount",
			"label": _("Amount"),
			"fieldtype": "Currency",
			"options": "currency",
			"width": 150,
		},
		{"fieldname": "issue_label", "label": _("Issue"), "fieldtype": "Data", "width": 130},
		{
			"fieldname": "fiscal_line",
			"label": _("Fiscal Account"),
			"fieldtype": "Data",
			"align": "left",
			"width": 260,
		},
		{"fieldname": "detail", "label": _("What To Do"), "fieldtype": "Data", "width": 320},
		{
			"fieldname": "mapping",
			"label": _("Fix"),
			"fieldtype": "Link",
			"options": "PSAK ID Fiscal Mapping",
			"width": 140,
		},
	]


def _issue_label(issue: str) -> str:
	return {NOT_MAPPED: _("Not mapped"), OTHER_SECTOR: _("Other sector"), NOT_CONFIRMED: _("Not confirmed")}[
		issue
	]


def _detail(row) -> str:
	if row.issue == NOT_MAPPED:
		return _("Map it to a line of Attachment 1.")
	if row.issue == OTHER_SECTOR:
		return _("Its line belongs to the form of another sector. Choose a line of the company's sector.")
	if row.outside_form:
		return _("Suggested as corporate income tax, outside Attachment 1. Confirm it or choose a line.")
	return _("Confirm the suggested line or choose another one.")


def _summary(issues: list) -> list[dict]:
	summary = []
	for issue in ISSUES:
		count = sum(1 for row in issues if row.issue == issue)
		summary.append(
			{
				"label": _issue_label(issue),
				"value": count,
				"datatype": "Int",
				"indicator": "Red" if count else "Green",
			}
		)
	return summary
