# Copyright (c) 2026, Thinkspedia and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from frappe_psak_id.psak_id.fiscal_accounts import (
	FINANCIAL_POSITION,
	PROFIT_OR_LOSS,
	SECTION_NATURES,
	parse_derived,
	parse_formula,
)
from frappe_psak_id.psak_id.report_lines import find_cycle


class PSAKIDFiscalAccount(Document):
	def validate(self):
		self._keep_standard_flag()
		self._clear_fields_that_do_not_apply()
		self._validate_nature()
		# The installer adds the lines of a form in their order, so a formula can name a later one
		if not self.flags.psak_id_standard:
			self._validate_formula()
			self._validate_lines_that_use_this_one()

	def on_trash(self):
		if self.is_standard:
			frappe.throw(_("{0} is shipped with PSAK ID and cannot be deleted.").format(self.name))
		users = self._lines_that_use_this_one()
		if users:
			frappe.throw(
				_("{0} is used in the formula of {1}. Change those formulas first.").format(
					self.account_code, ", ".join(line.account_code for line in users)
				)
			)

	def _keep_standard_flag(self):
		# Only the installer marks a line as standard, and the mark can never be removed
		if self.is_new():
			self.is_standard = 1 if self.flags.psak_id_standard else 0
		else:
			self.is_standard = cint(frappe.db.get_value(self.doctype, self.name, "is_standard"))

	def _clear_fields_that_do_not_apply(self):
		if self.line_type not in ("Account", "Derived"):
			self.nature = None
			self.is_contra = 0
		if self.line_type not in ("Derived", "Subtotal"):
			self.formula = None

	def _validate_nature(self):
		if self.line_type not in ("Account", "Derived"):
			return
		if not self.nature:
			frappe.throw(_("Choose the nature of this line."), frappe.MandatoryError)
		if self.nature not in SECTION_NATURES[self.section]:
			frappe.throw(
				_("A {0} line has one of these natures: {1}.").format(
					_(self.section), ", ".join(_(nature) for nature in SECTION_NATURES[self.section])
				)
			)

	def _validate_formula(self):
		if self.line_type == "Derived":
			self._validate_derived()
		elif self.line_type == "Subtotal":
			self._validate_subtotal()

	def _validate_derived(self):
		_moment, code = parse_derived(self.formula)
		if self.section != PROFIT_OR_LOSS:
			frappe.throw(_("Only a Profit or Loss line can be derived from another line."))
		source = self._other_lines().get(code)
		if not source or source.section != FINANCIAL_POSITION or source.line_type != "Account":
			frappe.throw(
				_("{0} is not an account of the Financial Position of sector {1}.").format(code, self.sector)
			)

	def _validate_subtotal(self):
		terms = parse_formula(self.formula)
		lines = self._other_lines()
		for term in terms:
			if term.ref == self.account_code:
				frappe.throw(_("A subtotal cannot refer to itself."))
			line = lines.get(term.ref)
			if not line or line.section != self.section:
				frappe.throw(
					_("The formula refers to {0}, which is not a {1} line of sector {2}.").format(
						term.ref, _(self.section), self.sector
					)
				)
			if line.line_type == "Heading":
				frappe.throw(_("{0} is a heading and has no amount to add.").format(term.ref))
		formulas = {
			code: parse_formula(line.formula)
			for code, line in lines.items()
			if line.line_type == "Subtotal" and line.formula
		}
		formulas[self.account_code] = terms
		cycle = find_cycle(formulas)
		if cycle:
			frappe.throw(_("The formulas refer to each other in a loop: {0}.").format(" → ".join(cycle)))

	def _validate_lines_that_use_this_one(self):
		before = self.get_doc_before_save()
		if not before or (before.section == self.section and before.line_type == self.line_type):
			return
		for line in self._lines_that_use_this_one():
			fits = (
				self.section == line.section and self.line_type != "Heading"
				if line.line_type == "Subtotal"
				else self.section == FINANCIAL_POSITION and self.line_type == "Account"
			)
			if not fits:
				frappe.throw(
					_("{0} is used in the formula of {1}. Change those formulas first.").format(
						self.account_code, line.account_code
					)
				)

	def _other_lines(self) -> dict:
		return {
			line.account_code: line
			for line in frappe.get_all(
				self.doctype,
				filters={"sector": self.sector, "name": ("!=", self.name or "")},
				fields=["account_code", "section", "line_type", "formula"],
			)
		}

	def _lines_that_use_this_one(self) -> list:
		users = []
		for line in self._other_lines().values():
			if line.line_type == "Subtotal" and line.formula:
				used = [term.ref for term in parse_formula(line.formula)]
			elif line.line_type == "Derived":
				used = [parse_derived(line.formula)[1]]
			else:
				continue
			if self.account_code in used:
				users.append(line)
		return users
