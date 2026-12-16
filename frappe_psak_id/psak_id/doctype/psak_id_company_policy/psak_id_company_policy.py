# Copyright (c) 2026, Thinkspedia and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, today

from frappe_psak_id.psak_id.compliance import LIMITED_COMPANY
from frappe_psak_id.psak_id.compliance_deadlines import update_deadlines


class PSAKIDCompanyPolicy(Document):
	def validate(self):
		self._validate_adoption_date()
		self._validate_other_items_threshold()
		self._validate_financing_choice()
		self._validate_statutory_tax_rate()
		self._validate_compliance_profile()
		self._validate_related_parties()

	def on_update(self):
		update_deadlines(self.company)

	def after_delete(self):
		update_deadlines(self.company)

	def _validate_adoption_date(self):
		# Companies under another framework only use the compliance calendar
		if self.reporting_framework != "SAK Indonesia":
			self.adoption_date = None
		elif not self.adoption_date:
			frappe.throw(_("Enter the first day PSAK 118 applies to this company."), frappe.MandatoryError)

	def _validate_other_items_threshold(self):
		percent = flt(self.other_items_threshold_percent)
		amount = flt(self.other_items_threshold_amount)
		if percent < 0 or amount < 0:
			frappe.throw(_("The Other Items threshold cannot be negative."))
		if percent > 100:
			frappe.throw(_("The Other Items threshold cannot be more than 100% of revenue."))

	def _validate_financing_choice(self):
		# PSAK 118 offers this choice only to entities whose main business is financing customers
		if self.financing_all_operating and not self.main_business_financing:
			frappe.throw(
				_(
					"All Financing Expenses in Operating can only be ticked when customer financing is a main "
					"business activity of the company. Tick Main Business: Customer Financing first."
				)
			)

	def _validate_statutory_tax_rate(self):
		if not 0 <= flt(self.statutory_tax_rate) <= 100:
			frappe.throw(_("The statutory tax rate must be between 0% and 100%."))

	def _validate_related_parties(self):
		seen = set()
		for row in self.related_parties:
			party = (row.party_type, row.party)
			if party in seen:
				frappe.throw(_("{0} is listed twice as a related party.").format(row.party))
			seen.add(party)

	def _validate_compliance_profile(self):
		if self.is_public_company and self.legal_form != LIMITED_COMPANY:
			frappe.throw(_("Only a limited company (PT) can be a public company."))
		if not self.is_public_company:
			self.interim_assurance = None
		elif not self.interim_assurance:
			frappe.throw(
				_("Choose what the public accountant does on the interim statements of this public company."),
				frappe.MandatoryError,
			)
		if self.legal_form and not self.compliance_start_date:
			# A company that starts today must not open its calendar on a list of missed due dates
			self.compliance_start_date = today()
