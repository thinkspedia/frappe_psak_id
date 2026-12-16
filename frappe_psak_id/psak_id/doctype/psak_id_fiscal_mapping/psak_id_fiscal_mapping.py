# Copyright (c) 2026, Thinkspedia and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from frappe_psak_id.psak_id.doctype.psak_id_fiscal_reconciliation.psak_id_fiscal_reconciliation import (
	validate_not_approved,
)
from frappe_psak_id.psak_id.fiscal_accounts import FINANCIAL_POSITION, PROFIT_OR_LOSS
from frappe_psak_id.psak_id.fiscal_mapping import PARTY_ACCOUNT_TYPES, get_fiscal_sector

_UNIQUE_FIELDS = ["company", "tax_year", "account"]
_LINE_FIELDS = ("fiscal_account", "related_fiscal_account", "outside_form")


class PSAKIDFiscalMapping(Document):
	def validate(self):
		validate_not_approved(self.company, self.tax_year)
		self._validate_account()
		self._validate_outside_form()
		self._validate_fiscal_account()
		self._validate_related_fiscal_account()
		self._validate_unique()
		self._set_suggested()

	def on_trash(self):
		validate_not_approved(self.company, self.tax_year)

	def _validate_account(self):
		account = frappe.db.get_value(
			"Account", self.account, ["company", "is_group", "root_type", "account_type"], as_dict=True
		)
		if account.company != self.company:
			frappe.throw(_("Account {0} does not belong to company {1}.").format(self.account, self.company))
		if account.is_group:
			frappe.throw(_("{0} is a group. Map the accounts below it.").format(self.account))
		self.root_type = account.root_type
		self.account_type = account.account_type

	def _validate_outside_form(self):
		if not self.outside_form:
			return
		if self.root_type not in ("Expense", "Equity"):
			frappe.throw(
				_(
					"Only corporate income tax can be left outside Attachment 1, and {0} is neither an expense nor an equity account."
				).format(self.account)
			)
		self.fiscal_account = None
		self.related_fiscal_account = None

	def _validate_fiscal_account(self):
		if self.outside_form:
			return
		if not self.fiscal_account:
			frappe.throw(
				_("Choose the line of Attachment 1 for {0}.").format(self.account), frappe.MandatoryError
			)
		line = self._line(self.fiscal_account)
		section = PROFIT_OR_LOSS if self.root_type in ("Income", "Expense") else FINANCIAL_POSITION
		if line.section != section:
			frappe.throw(
				_("{0} is a {1} account and cannot be reported on {2}, a {3} line.").format(
					self.account, _(self.root_type), self.fiscal_account, _(line.section)
				)
			)
		# Total assets must equal ERPNext's Balance Sheet, so a balance cannot change sides
		if section == FINANCIAL_POSITION and line.nature != self.root_type:
			frappe.throw(
				_("{0} is a {1} account and cannot be reported on {2}, a {3} line.").format(
					self.account, _(self.root_type), self.fiscal_account, _(line.nature)
				)
			)

	def _validate_related_fiscal_account(self):
		if not self.related_fiscal_account:
			return
		if self.account_type not in PARTY_ACCOUNT_TYPES:
			frappe.throw(_("Only receivable and payable accounts can be split by related party."))
		if self.related_fiscal_account == self.fiscal_account:
			self.related_fiscal_account = None
			return
		if self._line(self.related_fiscal_account).nature != self._line(self.fiscal_account).nature:
			frappe.throw(_("The line for related parties must have the same nature as the fiscal account."))

	def _line(self, name: str):
		line = frappe.db.get_value(
			"PSAK ID Fiscal Account", name, ["sector", "section", "line_type", "nature"], as_dict=True
		)
		sector = get_fiscal_sector(self.company)
		if line.sector != sector:
			frappe.throw(
				_("{0} is not a line of sector {1}, the sector of {2}.").format(name, sector, self.company)
			)
		if line.line_type != "Account":
			frappe.throw(_("{0} is calculated or a heading, so no account can be mapped to it.").format(name))
		return line

	def _validate_unique(self):
		filters = {field: self.get(field) for field in _UNIQUE_FIELDS}
		existing = frappe.db.get_value(self.doctype, {**filters, "name": ("!=", self.name or "")})
		if existing:
			frappe.throw(
				_("{0} is already mapped for tax year {1}, in {2}.").format(
					self.account, self.tax_year, existing
				),
				frappe.DuplicateEntryError,
			)

	def _set_suggested(self):
		# Only the suggestion itself may set the mark; confirming or changing the line removes it
		if self.is_new():
			self.suggested = 1 if self.flags.psak_id_suggested else 0
			return
		before = self.get_doc_before_save()
		changed = any((self.get(field) or None) != (before.get(field) or None) for field in _LINE_FIELDS)
		self.suggested = 0 if changed or self.flags.psak_id_confirm else cint(before.suggested)


def on_doctype_update():
	frappe.db.add_unique(
		"PSAK ID Fiscal Mapping", _UNIQUE_FIELDS, constraint_name="unique_account_per_tax_year"
	)
