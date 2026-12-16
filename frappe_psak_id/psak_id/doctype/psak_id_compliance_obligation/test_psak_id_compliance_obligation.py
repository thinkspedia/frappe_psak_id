# Copyright (c) 2026, Thinkspedia and Contributors
# See license.txt

import frappe

from frappe_psak_id.psak_id.compliance import STANDARD_OBLIGATIONS, ensure_standard_obligations
from frappe_psak_id.tests.utils import IntegrationTestCase

DOCTYPE = "PSAK ID Compliance Obligation"


class TestPSAKIDComplianceObligation(IntegrationTestCase):
	def setUp(self):
		# The tests change standard obligations; Frappe rolls back per class, not per test
		frappe.db.savepoint("obligation")
		self.addCleanup(frappe.db.rollback, save_point="obligation")

	def _obligation(self, **values):
		return frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"obligation_code": "_TEST-LAPOR",
				"title_id": "Laporan uji",
				"title_en": "Test report",
				"authority": "Other",
				"months_after": 1,
				"legal_basis": "Test",
				**values,
			}
		)

	def test_standard_obligations_are_installed(self):
		for obligation in STANDARD_OBLIGATIONS:
			self.assertTrue(
				frappe.db.get_value(DOCTYPE, obligation["obligation_code"], "is_standard"),
				obligation["obligation_code"],
			)

	def test_standard_due_dates(self):
		rows = {
			row.name: row
			for row in frappe.get_all(
				DOCTYPE,
				filters={"is_standard": 1},
				fields=["name", "enabled", "due_basis", "months_after", "days_after", "holiday_rule"],
			)
		}
		self.assertEqual(rows["DJP-SPT"].months_after, 4)
		self.assertEqual(rows["DJP-SPT"].holiday_rule, "No Shift")
		self.assertEqual(rows["OJK-LKT"].holiday_rule, "Next Working Day")
		self.assertEqual((rows["AHU-LT"].due_basis, rows["AHU-LT"].days_after), ("Deed Date", 30))
		# Its due date has not been regulated yet
		self.assertFalse(rows["PBPK-LK"].enabled)

	def test_installing_again_keeps_what_the_user_changed(self):
		frappe.get_doc(DOCTYPE, "DJP-SPT").update({"months_after": 5, "enabled": 0}).save()
		ensure_standard_obligations()
		self.assertEqual(frappe.db.get_value(DOCTYPE, "DJP-SPT", ["months_after", "enabled"]), (5, 0))

	def test_standard_obligation_cannot_be_deleted_or_unmarked(self):
		obligation = frappe.get_doc(DOCTYPE, "DJP-SPT")
		obligation.is_standard = 0
		obligation.save()
		self.assertEqual(obligation.is_standard, 1)
		with self.assertRaises(frappe.ValidationError):
			obligation.delete()

	def test_own_obligation_is_never_standard_and_can_be_deleted(self):
		obligation = self._obligation(is_standard=1).insert()
		self.assertEqual(obligation.is_standard, 0)
		self.assertEqual(obligation.reminder_days, 14)
		obligation.delete()

	def test_enabled_obligation_needs_a_due_date(self):
		with self.assertRaises(frappe.ValidationError):
			self._obligation(months_after=0).insert()
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc(DOCTYPE, "PBPK-LK").update({"enabled": 1}).save()
		with self.assertRaises(frappe.ValidationError):
			self._obligation(due_basis="Deed Date", months_after=6).insert()
		self._obligation(months_after=0, enabled=0).insert()

	def test_negative_numbers_are_rejected(self):
		for fieldname in ("months_after", "days_after", "reminder_days"):
			with self.assertRaises(frappe.ValidationError):
				self._obligation(**{fieldname: -1}).insert()

	def test_rules_that_do_not_apply_are_cleared(self):
		annual = self._obligation(months_by_assurance=1).insert()
		self.assertEqual((annual.months_by_assurance, annual.months_after), (0, 1))
		annual.update(
			{"due_basis": "Deed Date", "days_after": 30, "early_authorisation": 1, "max_extension_months": 2}
		).save()
		self.assertEqual((annual.early_authorisation, annual.max_extension_months), (0, 0))

		annual.update(
			{"due_basis": "Period End", "frequency": "Half-Yearly", "months_by_assurance": 1}
		).save()
		self.assertEqual((annual.months_by_assurance, annual.months_after), (1, 0))

	def test_only_the_accounting_head_maintains_obligations(self):
		rights = {
			row.role: (row.read, row.write, row.create, row.delete)
			for row in frappe.get_meta(DOCTYPE).permissions
			if row.role.startswith("PSAK ID")
		}
		self.assertEqual(
			rights,
			{
				"PSAK ID - Accounting - Head": (1, 1, 1, 0),
				"PSAK ID - Accounting - Staff": (1, 0, 0, 0),
				"PSAK ID - CFO": (1, 0, 0, 0),
				"PSAK ID - Auditor": (1, 0, 0, 0),
			},
		)
