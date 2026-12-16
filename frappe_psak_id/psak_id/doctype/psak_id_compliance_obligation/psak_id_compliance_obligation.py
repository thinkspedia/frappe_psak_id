# Copyright (c) 2026, Thinkspedia and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from frappe_psak_id.psak_id.compliance import ANNUAL, DEED_DATE, PERIOD_END
from frappe_psak_id.psak_id.compliance_deadlines import update_all_deadlines


class PSAKIDComplianceObligation(Document):
	def validate(self):
		self._keep_standard_flag()
		self._clear_fields_that_do_not_apply()
		self._validate_numbers()
		self._validate_due_date_is_set()

	def on_update(self):
		# The installer adds several at once; the daily run picks them up
		if not self.flags.psak_id_standard:
			update_all_deadlines()

	def on_trash(self):
		if self.is_standard:
			frappe.throw(
				_("{0} is shipped with PSAK ID and cannot be deleted. Disable it instead.").format(self.name)
			)

	def _keep_standard_flag(self):
		# Only the installer marks an obligation as standard, and the mark can never be removed
		if self.is_new():
			self.is_standard = 1 if self.flags.psak_id_standard else 0
		else:
			self.is_standard = cint(frappe.db.get_value(self.doctype, self.name, "is_standard"))

	def _clear_fields_that_do_not_apply(self):
		if self.due_basis != PERIOD_END:
			self.early_authorisation = 0
			self.max_extension_months = 0
		if self.due_basis != PERIOD_END or self.frequency == ANNUAL:
			self.months_by_assurance = 0
		if self.months_by_assurance:
			self.months_after = 0

	def _validate_numbers(self):
		# The form refuses negative numbers; Frappe v15 does not check them on the server
		for fieldname in ("months_after", "days_after", "max_extension_months", "reminder_days"):
			if cint(self.get(fieldname)) < 0:
				frappe.throw(_("{0} cannot be negative.").format(_(self.meta.get_label(fieldname))))

	def _validate_due_date_is_set(self):
		if not self.enabled:
			return
		if self.due_basis == DEED_DATE and not cint(self.days_after):
			frappe.throw(_("Enter how many days after the deed date the report is due."))
		if not (self.months_by_assurance or cint(self.months_after) or cint(self.days_after)):
			frappe.throw(_("Enter when the report is due before you enable this obligation."))
