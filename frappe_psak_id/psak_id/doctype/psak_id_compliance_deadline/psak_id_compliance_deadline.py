# Copyright (c) 2026, Thinkspedia and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import getdate

from frappe_psak_id.psak_id.compliance import NEXT_WORKING_DAY
from frappe_psak_id.psak_id.compliance_deadlines import OPEN, OVERDUE, are_holidays_known


class PSAKIDComplianceDeadline(Document):
	def autoname(self):
		# One deadline per company, obligation and period: the name keeps a second one out
		abbr = frappe.get_cached_value("Company", self.company, "abbr")
		self.name = f"{self.obligation}-{abbr}-{getdate(self.period_end)}"

	def onload(self):
		self.set_onload("holidays_unknown", self._holidays_unknown())

	def _holidays_unknown(self) -> bool:
		if self.status not in (OPEN, OVERDUE):
			return False
		rule = frappe.db.get_value("PSAK ID Compliance Obligation", self.obligation, "holiday_rule")
		return rule == NEXT_WORKING_DAY and not are_holidays_known(self.company, self.due_date)
