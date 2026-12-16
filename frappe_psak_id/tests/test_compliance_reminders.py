from unittest.mock import patch

import frappe

from frappe_psak_id.psak_id.compliance_deadlines import update_deadlines
from frappe_psak_id.psak_id.compliance_reminders import EmailAccount, get_recipients, send_reminders
from frappe_psak_id.psak_id.doctype.psak_id_compliance_deadline.psak_id_compliance_deadline import (
	extend_deadline,
	record_submission,
)
from frappe_psak_id.tests.utils import IntegrationTestCase, make_company

DEADLINE = "PSAK ID Compliance Deadline"
HEAD = "psak-reminder-head@example.com"
CFO = "psak-reminder-cfo@example.com"
OTHER_HEAD = "psak-reminder-other@example.com"
DISABLED_HEAD = "psak-reminder-disabled@example.com"
STAFF = "psak-reminder-staff@example.com"
USERS = {
	HEAD: "PSAK ID - Accounting - Head",
	CFO: "PSAK ID - CFO",
	OTHER_HEAD: "PSAK ID - Accounting - Head",
	DISABLED_HEAD: "PSAK ID - Accounting - Head",
	STAFF: "PSAK ID - Accounting - Staff",
}


class TestComplianceReminders(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.company = make_company("_Test PSAK Reminder", "_TPREM")
		other = make_company("_Test PSAK Reminder 2", "_TPRE2")
		frappe.get_doc(
			{
				"doctype": "Fiscal Year",
				"year": "_TPREM 2026",
				"year_start_date": "2026-01-01",
				"year_end_date": "2026-12-31",
				"companies": [{"company": cls.company}],
			}
		).insert()
		for email, role in USERS.items():
			if not frappe.db.exists("User", email):
				frappe.get_doc(
					{"doctype": "User", "email": email, "first_name": email, "send_welcome_email": 0}
				).insert().add_roles(role)
		frappe.db.set_value("User", CFO, "language", "id")
		frappe.db.set_value("User", DISABLED_HEAD, "enabled", 0)
		for user, company in ((HEAD, cls.company), (OTHER_HEAD, other)):
			frappe.get_doc(
				{"doctype": "User Permission", "user": user, "allow": "Company", "for_value": company}
			).insert()

	def setUp(self):
		# Frappe rolls back per class, not per test
		frappe.db.savepoint("reminder")
		self.addCleanup(frappe.db.rollback, save_point="reminder")
		self._policy()

	def _policy(self, **values):
		with self.freeze_time("2027-01-04"):
			frappe.get_doc(
				{
					"doctype": "PSAK ID Company Policy",
					"company": self.company,
					"reporting_framework": "SAK EP",
					"legal_form": "Limited Company",
					**values,
				}
			).insert()

	def _run(self, day):
		with self.freeze_time(day):
			update_deadlines(self.company)
			send_reminders()

	def _messages(self, obligation="DJP-SPT", user=HEAD):
		return frappe.get_all(
			"Notification Log",
			filters={"document_name": f"{obligation}-_TPREM-2026-12-31", "for_user": user},
			pluck="subject",
			order_by="creation, name",
		)

	def _deadline(self, obligation="DJP-SPT"):
		return frappe.get_doc(DEADLINE, f"{obligation}-_TPREM-2026-12-31")

	def test_each_reminder_is_sent_once(self):
		sent = {}
		for day in (
			"2027-04-15",
			"2027-04-16",
			"2027-04-17",
			"2027-04-26",
			"2027-04-27",
			"2027-04-28",
			"2027-04-30",
			"2027-05-01",
			"2027-05-02",
		):
			self._run(day)
			sent[day] = len(self._messages())
		self.assertEqual(list(sent.values()), [0, 1, 1, 1, 2, 2, 2, 3, 3])

	def test_missed_days_are_caught_up_without_repeating_earlier_reminders(self):
		self._run("2027-04-29")
		self._run("2027-04-30")
		self.assertEqual(len(self._messages()), 1)
		self.assertIn("Days left: 1", self._messages()[0])

	def test_obligation_sets_the_first_reminder(self):
		frappe.db.set_value("PSAK ID Compliance Obligation", "DJP-SPT", "reminder_days", 30)
		self._run("2027-03-31")
		self.assertEqual(len(self._messages()), 1)
		frappe.db.set_value("PSAK ID Compliance Obligation", "PT-RUPS", "reminder_days", 0)
		self._run("2027-06-20")
		self.assertEqual(self._messages("PT-RUPS"), [])
		self._run("2027-06-27")
		self.assertEqual(len(self._messages("PT-RUPS")), 1)

	def test_only_head_and_cfo_with_access_are_told(self):
		recipients = get_recipients(self._deadline())
		self.assertIn(HEAD, recipients)
		self.assertIn(CFO, recipients)
		for user in (OTHER_HEAD, DISABLED_HEAD, STAFF, "Administrator"):
			self.assertNotIn(user, recipients)
		self._run("2027-04-16")
		self.assertEqual(self._messages(user=OTHER_HEAD), [])

	def test_message_is_in_the_language_of_the_user(self):
		self._run("2027-04-16")
		self.assertIn("Annual corporate income tax return", self._messages()[0])
		self.assertIn("SPT Tahunan PPh Badan", self._messages(user=CFO)[0])

	def test_names_are_escaped(self):
		frappe.db.set_value("PSAK ID Compliance Obligation", "DJP-SPT", "title_en", "<img src=x>")
		self._run("2027-04-16")
		self.assertIn("&lt;img src=x&gt;", self._messages()[0])

	def test_extended_deadline_is_reminded_again(self):
		self._run("2027-04-28")
		with self.freeze_time("2027-04-28"):
			extend_deadline(self._deadline().name, "2027-06-30", "2027-04-28", "Audit not finished")
		self._run("2027-05-01")
		self.assertEqual(len(self._messages()), 1)
		self._run("2027-06-16")
		self.assertEqual(len(self._messages()), 2)

	def test_submitted_deadline_is_not_reminded(self):
		with self.freeze_time("2027-04-10"):
			record_submission(self._deadline().name, "2027-04-10", "BPE-1")
		self._run("2027-05-01")
		self.assertEqual(self._messages(), [])

	def test_estimate_asks_for_the_deed_date_and_is_never_overdue(self):
		self._run("2027-07-16")
		self._run("2027-08-10")
		messages = self._messages("AHU-LT")
		self.assertEqual(len(messages), 1)
		self.assertIn("deed date", messages[0])

	def test_email_follows_the_settings_of_the_user(self):
		frappe.db.set_value("Notification Settings", CFO, "enable_email_notifications", 0)
		frappe.db.set_value("Notification Settings", HEAD, "enabled", 0)
		with (
			patch.object(EmailAccount, "find_outgoing", return_value={"default": 1}),
			patch.object(frappe, "sendmail") as sendmail,
		):
			self._run("2027-04-16")
		emailed = [call.kwargs["recipients"][0] for call in sendmail.call_args_list]
		self.assertEqual(emailed.count(HEAD), 1)
		self.assertNotIn(CFO, emailed)
		self.assertEqual(self._messages(), [])
		self.assertEqual(len(self._messages(user=CFO)), 1)

	def test_email_is_rendered_and_queued(self):
		with patch.object(EmailAccount, "find_outgoing", return_value={"default": 1}):
			with patch.object(frappe, "sendmail") as sendmail:
				self._run("2027-04-16")
		message = next(call.kwargs for call in sendmail.call_args_list if call.kwargs["recipients"] == [HEAD])
		html = frappe.render_template(f"templates/emails/{message['template']}.html", message["args"])
		self.assertIn("Annual corporate income tax return", html)
		self.assertIn(self._deadline().name, message["args"]["doc_link"])

	def test_failing_reminder_is_tried_again(self):
		with patch(
			"frappe_psak_id.psak_id.compliance_reminders.get_recipients", side_effect=frappe.ValidationError
		):
			self._run("2027-04-16")
		self.assertFalse(self._deadline().last_reminder)
		self._run("2027-04-17")
		self.assertEqual(len(self._messages()), 1)

	def test_early_authorisation_is_told_at_once(self):
		frappe.get_doc("PSAK ID Company Policy", self.company).update(
			{"is_public_company": 1, "interim_assurance": "Unaudited", "compliance_start_date": "2027-01-04"}
		).save()
		with self.freeze_time("2027-03-01"):
			update_deadlines(self.company)
		statement = frappe.get_doc(
			{
				"doctype": "PSAK ID Financial Statement",
				"name": frappe.generate_hash(length=10),
				"company": self.company,
				"periodicity": "Annual",
				"from_date": "2026-01-01",
				"to_date": "2026-12-31",
				"docstatus": 1,
				"approved_on": "2027-03-01 10:00:00",
			}
		)
		statement.db_insert()
		with self.freeze_time("2027-03-01"):
			update_deadlines(self.company)
			update_deadlines(self.company)
			send_reminders()
		messages = self._messages("OJK-LKT")
		self.assertEqual(len(messages), 1)
		self.assertIn("03-03-2027", messages[0].replace("2027-03-03", "03-03-2027"))
		self._run("2027-03-04")
		self.assertEqual(len(self._messages("OJK-LKT")), 2)
