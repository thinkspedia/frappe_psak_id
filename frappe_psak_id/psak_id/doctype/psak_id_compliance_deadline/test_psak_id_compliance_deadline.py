# Copyright (c) 2026, Thinkspedia and Contributors
# See license.txt

from unittest.mock import patch

import frappe
from frappe.utils import getdate

from frappe_psak_id.psak_id import compliance_deadlines
from frappe_psak_id.psak_id.compliance_deadlines import update_all_deadlines, update_deadlines
from frappe_psak_id.psak_id.doctype.psak_id_compliance_deadline.psak_id_compliance_deadline import (
	extend_deadline,
	get_calendar_events,
	mark_not_applicable,
	record_submission,
	reopen_deadline,
	set_deed_date,
)
from frappe_psak_id.tests.utils import IntegrationTestCase, make_company

# The tests create their own company; see test_psak_id_company_policy. Frappe v16 reads the first
# name, v15 the second.
IGNORE_TEST_RECORD_DEPENDENCIES = [
	"Company",
	"PSAK ID Compliance Obligation",
	"PSAK ID Financial Statement",
	"PSAK ID Fiscal Reconciliation",
]
test_ignore = IGNORE_TEST_RECORD_DEPENDENCIES

DOCTYPE = "PSAK ID Compliance Deadline"
POLICY = "PSAK ID Company Policy"
OBLIGATION = "PSAK ID Compliance Obligation"


class TestPSAKIDComplianceDeadline(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.company = make_company("_Test PSAK Calendar", "_TPCAL")
		# Its own fiscal years, so the years that happen to exist on the site do not matter
		cls.fiscal_year = cls._make_fiscal_year("2026-01-01", "2026-12-31")

	@classmethod
	def _make_fiscal_year(cls, start, end, short=False):
		return (
			frappe.get_doc(
				{
					"doctype": "Fiscal Year",
					"year": f"_TPCAL {start}",
					"year_start_date": start,
					"year_end_date": end,
					"is_short_year": int(short),
					"companies": [{"company": cls.company}],
				}
			)
			.insert()
			.name
		)

	def setUp(self):
		# Frappe rolls back per class, not per test
		frappe.db.savepoint("deadline")
		self.addCleanup(frappe.db.rollback, save_point="deadline")

	def _policy(self, on="2027-01-04", **values):
		values = {
			"reporting_framework": "SAK EP",
			"legal_form": "Limited Company",
			"is_public_company": 0,
			"compliance_start_date": on,
			**values,
		}
		with self.freeze_time(on):
			if frappe.db.exists(POLICY, self.company):
				return frappe.get_doc(POLICY, self.company).update(values).save()
			return frappe.get_doc({"doctype": POLICY, "company": self.company, **values}).insert()

	def _run(self, on):
		with self.freeze_time(on):
			update_deadlines(self.company)

	def _deadlines(self, **filters):
		return {
			(row.obligation, str(row.period_end)): row
			for row in frappe.get_all(
				DOCTYPE, filters={"company": self.company, **filters}, fields=["*"], order_by="due_date"
			)
		}

	def _due(self, obligation, period_end):
		return str(self._deadlines()[(obligation, period_end)].due_date)

	def _holiday_list(self, *days, from_date="2027-01-01", to_date="2027-12-31"):
		return (
			frappe.get_doc(
				{
					"doctype": "Holiday List",
					"holiday_list_name": "_Test PSAK Holidays",
					"from_date": from_date,
					"to_date": to_date,
					"holidays": [{"holiday_date": day, "description": "Test"} for day in days],
				}
			)
			.insert()
			.name
		)

	def test_private_limited_company(self):
		self._policy()
		deadlines = self._deadlines()
		self.assertEqual(
			{key: str(row.due_date) for key, row in deadlines.items()},
			{
				("DJP-SPT", "2026-12-31"): "2027-04-30",
				("PT-RUPS", "2026-12-31"): "2027-06-30",
				("AHU-LT", "2026-12-31"): "2027-07-30",
			},
		)
		self.assertEqual({row.status for row in deadlines.values()}, {"Open"})
		self.assertEqual(deadlines[("DJP-SPT", "2026-12-31")].name, "DJP-SPT-_TPCAL-2026-12-31")
		self.assertEqual(deadlines[("DJP-SPT", "2026-12-31")].authority, "Tax Office (DJP)")

	def test_sole_shareholder_company_and_partnership(self):
		self._policy(legal_form="Sole-Shareholder Company")
		self.assertEqual({key[0] for key in self._deadlines()}, {"DJP-SPT", "AHU-LK"})
		self._policy(legal_form="Limited Partnership")
		self.assertEqual({key[0] for key in self._deadlines(status="Open")}, {"DJP-SPT"})

	def test_public_company_follows_the_work_of_the_accountant(self):
		self._policy(is_public_company=1, interim_assurance="Unaudited")
		self.assertEqual(self._due("OJK-LKT", "2026-12-31"), "2027-03-31")
		# 31 July 2027 is a Saturday and 31 October 2027 a Sunday
		self.assertEqual(self._due("OJK-LKTT", "2027-06-30"), "2027-08-02")
		self.assertEqual(self._due("IDX-LKI", "2027-09-30"), "2027-11-01")
		self.assertEqual(self._due("IDX-LKI", "2027-03-31"), "2027-04-30")
		saturday = self._deadlines()[("OJK-LKTT", "2027-06-30")].statutory_date
		self.assertEqual(str(saturday), "2027-07-31")
		self.assertNotIn(("PBPK-LK", "2026-12-31"), self._deadlines())

		self._policy(is_public_company=1, interim_assurance="Limited Review")
		self.assertEqual(self._due("OJK-LKTT", "2027-06-30"), "2027-08-31")
		self._policy(is_public_company=1, interim_assurance="Audited")
		self.assertEqual(self._due("OJK-LKTT", "2027-06-30"), "2027-09-30")

	def test_holidays_move_only_the_obligations_that_say_so(self):
		holidays = self._holiday_list("2027-03-31", "2027-04-01", "2027-04-30")
		self._policy(is_public_company=1, interim_assurance="Unaudited", holiday_list=holidays)
		self.assertEqual(self._due("OJK-LKT", "2026-12-31"), "2027-04-02")
		# 30 April is a Friday and a holiday
		self.assertEqual(self._due("IDX-LKI", "2027-03-31"), "2027-05-03")
		self.assertEqual(self._due("DJP-SPT", "2026-12-31"), "2027-04-30")

	def test_holiday_list_of_the_company_is_the_default(self):
		frappe.get_doc("Company", self.company).db_set(
			"default_holiday_list", self._holiday_list("2027-03-31")
		)
		self._policy(is_public_company=1, interim_assurance="Unaudited")
		self.assertEqual(self._due("OJK-LKT", "2026-12-31"), "2027-04-01")

	def test_form_warns_when_the_holidays_are_not_known(self):
		holidays = self._holiday_list(to_date="2027-06-30")
		self._policy(is_public_company=1, interim_assurance="Unaudited", holiday_list=holidays)
		expected = {
			("OJK-LKT", "2026-12-31"): False,
			("OJK-LKTT", "2027-06-30"): True,
			# Never moves, so holidays do not matter
			("PT-RUPS", "2026-12-31"): False,
		}
		for key, unknown in expected.items():
			doc = frappe.get_doc(DOCTYPE, self._deadlines()[key].name)
			doc.run_method("onload")
			self.assertEqual(doc.get_onload("holidays_unknown"), unknown, key)

	def test_filing_counts_from_the_deed_date(self):
		self._policy()
		key = ("AHU-LT", "2026-12-31")
		self.assertTrue(self._deadlines()[key].is_estimated)
		# An estimate is no missed due date
		self._run("2027-09-01")
		self.assertEqual(self._deadlines()[key].status, "Open")

		frappe.db.set_value(DOCTYPE, self._deadlines()[key].name, "deed_date", "2027-06-10")
		self._run("2027-06-11")
		# 10 July 2027 is a Saturday: filing through SABH does not move
		row = self._deadlines()[key]
		self.assertEqual((str(row.due_date), row.is_estimated, row.status), ("2027-07-10", 0, "Open"))
		self._run("2027-07-11")
		self.assertEqual(self._deadlines()[key].status, "Overdue")

	def test_overdue_starts_the_day_after(self):
		self._policy()
		key = ("DJP-SPT", "2026-12-31")
		self._run("2027-04-30")
		self.assertEqual(self._deadlines()[key].status, "Open")
		self._run("2027-05-01")
		self.assertEqual(self._deadlines()[key].status, "Overdue")

	def test_running_again_changes_nothing(self):
		self._policy()
		before = self._deadlines()
		self._run("2027-01-05")
		self.assertEqual(self._deadlines(), before)

	def test_next_year_follows_before_its_fiscal_year_exists(self):
		self._policy()
		self._run("2027-05-01")
		self.assertEqual(self._due("DJP-SPT", "2027-12-31"), "2028-04-30")
		self.assertNotIn(("PT-RUPS", "2027-12-31"), self._deadlines())

	def test_due_dates_before_the_start_are_left_out(self):
		self._policy(on="2027-05-10")
		self.assertNotIn(("DJP-SPT", "2026-12-31"), self._deadlines())
		self.assertIn(("PT-RUPS", "2026-12-31"), self._deadlines())

	def test_fiscal_year_that_does_not_follow_the_calendar(self):
		self._make_fiscal_year("2027-01-01", "2027-03-31", short=True)
		self._make_fiscal_year("2027-04-01", "2028-03-31")
		self._policy(on="2027-07-01", is_public_company=1, interim_assurance="Unaudited")
		self.assertEqual(self._due("DJP-SPT", "2027-03-31"), "2027-07-31")
		self.assertEqual(self._due("OJK-LKTT", "2027-09-30"), "2027-11-01")
		self.assertEqual(self._due("IDX-LKI", "2027-12-31"), "2028-01-31")
		# The short year of three months has no interim period
		self.assertNotIn(("IDX-LKI", "2027-03-31"), self._deadlines())

	def test_deadline_of_a_fiscal_year_that_changes_is_closed(self):
		self._policy(on="2027-05-01")
		self.assertIn(("DJP-SPT", "2027-12-31"), self._deadlines(status="Open"))
		self._make_fiscal_year("2027-01-01", "2027-06-30", short=True)
		self._make_fiscal_year("2027-07-01", "2028-06-30")
		self._run("2027-05-02")
		row = self._deadlines()[("DJP-SPT", "2027-12-31")]
		self.assertEqual((row.status, row.closed_automatically), ("Not Applicable", 1))
		self.assertEqual(self._due("DJP-SPT", "2027-06-30"), "2027-10-31")

	def test_profile_closes_and_opens_deadlines(self):
		self._policy(is_public_company=1, interim_assurance="Unaudited")
		key = ("OJK-LKT", "2026-12-31")
		self._policy()
		row = self._deadlines()[key]
		self.assertEqual((row.status, row.closed_automatically), ("Not Applicable", 1))
		self._policy(is_public_company=1, interim_assurance="Unaudited")
		row = self._deadlines()[key]
		self.assertEqual((row.status, row.closed_automatically), ("Open", 0))

		self._policy(legal_form=None)
		self.assertEqual({row.status for row in self._deadlines().values()}, {"Not Applicable"})

	def test_what_a_user_closed_stays_closed(self):
		self._policy()
		spt, rups = (self._deadlines()[(code, "2026-12-31")].name for code in ("DJP-SPT", "PT-RUPS"))
		frappe.db.set_value(DOCTYPE, spt, "status", "Submitted")
		frappe.db.set_value(DOCTYPE, rups, "status", "Not Applicable")
		self._run("2027-08-01")
		self._policy(legal_form="Other")
		self.assertEqual(frappe.db.get_value(DOCTYPE, spt, "status"), "Submitted")
		self.assertEqual(
			frappe.db.get_value(DOCTYPE, rups, ["status", "closed_automatically"]), ("Not Applicable", 0)
		)

	def test_obligation_change_reaches_open_deadlines(self):
		self._policy()
		with self.freeze_time("2027-01-05"):
			frappe.get_doc(OBLIGATION, "DJP-SPT").update({"months_after": 5}).save()
			self.assertEqual(self._due("DJP-SPT", "2026-12-31"), "2027-05-31")
			frappe.get_doc(OBLIGATION, "DJP-SPT").update({"enabled": 0}).save()
		self.assertEqual(self._deadlines()[("DJP-SPT", "2026-12-31")].status, "Not Applicable")

	def test_deleted_policy_closes_its_deadlines(self):
		self._policy().delete()
		self.assertEqual({row.status for row in self._deadlines().values()}, {"Not Applicable"})

	def test_audited_company(self):
		frappe.get_doc(
			{
				"doctype": OBLIGATION,
				"obligation_code": "_TEST-AUDIT",
				"title_id": "Uji",
				"title_en": "Test",
				"authority": "Other",
				"applies_to": "Audited Company",
				"months_after": 1,
				"legal_basis": "Test",
			}
		).insert()
		self._policy()
		self.assertNotIn(("_TEST-AUDIT", "2026-12-31"), self._deadlines())
		self._policy(audit_required=1)
		self.assertEqual(self._due("_TEST-AUDIT", "2026-12-31"), "2027-01-31")

	def test_one_failing_company_does_not_stop_the_others(self):
		other = make_company("_Test PSAK Calendar 2", "_TPCA2")
		self._policy()
		frappe.get_doc(
			{"doctype": POLICY, "company": other, "reporting_framework": "SAK EP", "legal_form": "Other"}
		).insert()
		done = []

		def update(company):
			if company == self.company:
				raise frappe.ValidationError
			done.append(company)

		with patch.object(compliance_deadlines, "update_deadlines", update):
			update_all_deadlines()
		self.assertIn(other, done)

	def test_rights_of_each_role(self):
		rights = {
			row.role: (row.read, row.write, row.create, row.delete)
			for row in frappe.get_meta(DOCTYPE).permissions
			if row.role.startswith("PSAK ID")
		}
		self.assertEqual(
			rights,
			{
				"PSAK ID - Accounting - Staff": (1, 1, 0, 0),
				"PSAK ID - Accounting - Head": (1, 1, 0, 0),
				"PSAK ID - CFO": (1, 1, 0, 0),
				"PSAK ID - Auditor": (1, 0, 0, 0),
			},
		)

	def test_deadlines_change_only_through_their_actions(self):
		self._policy()
		for values in ({"due_date": "2028-01-01"}, {"status": "Submitted"}, {"receipt_no": "1"}):
			with self.assertRaises(frappe.ValidationError):
				self._doc("DJP-SPT").update(values).save()
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc(
				{
					"doctype": DOCTYPE,
					"company": self.company,
					"obligation": "DJP-SPT",
					"period_end": "2020-12-31",
					"due_date": "2021-04-30",
				}
			).insert()
		self._doc("DJP-SPT").save()

	def _doc(self, obligation, period_end="2026-12-31"):
		return frappe.get_doc(DOCTYPE, f"{obligation}-_TPCAL-{period_end}")

	def _act(self, on, action, obligation, **values):
		with self.freeze_time(on):
			action(self._doc(obligation).name, **values)
		return self._doc(obligation)

	def _file(self, is_private=1):
		return (
			frappe.get_doc(
				{
					"doctype": "File",
					"file_name": f"_test_receipt_{is_private}.txt",
					"content": f"receipt {is_private}",
					"is_private": is_private,
				}
			)
			.insert()
			.file_url
		)

	def test_submission_needs_proof_and_a_possible_date(self):
		self._policy()
		for values in (
			{"submitted_on": "2027-04-20"},
			{"submitted_on": "2027-04-20", "receipt_no": " "},
			{"submitted_on": "2027-04-22", "receipt_no": "BPE-1"},
			{"submitted_on": "2026-12-31", "receipt_no": "BPE-1"},
			{"submitted_on": "", "receipt_no": "BPE-1"},
			{"submitted_on": "2027-04-20", "evidence": "/private/files/_test_no_such_file.txt"},
			{"submitted_on": "2027-04-20", "evidence": self._file(is_private=0)},
		):
			with self.assertRaises(frappe.ValidationError):
				self._act("2027-04-21", record_submission, "DJP-SPT", **values)

		doc = self._act(
			"2027-04-21", record_submission, "DJP-SPT", submitted_on="2027-04-20", receipt_no="BPE-1"
		)
		self.assertEqual(
			(doc.status, str(doc.submitted_on), doc.receipt_no), ("Submitted", "2027-04-20", "BPE-1")
		)
		self._run("2027-06-01")
		self.assertEqual(self._doc("DJP-SPT").status, "Submitted")
		with self.assertRaises(frappe.ValidationError):
			self._act("2027-06-01", mark_not_applicable, "DJP-SPT", reason="Test")

	def test_evidence_is_attached_to_the_deadline(self):
		self._policy()
		file_url = self._file()
		self._act("2027-04-21", record_submission, "DJP-SPT", submitted_on="2027-04-20", evidence=file_url)
		self.assertTrue(
			frappe.db.exists(
				"File",
				{
					"file_url": file_url,
					"attached_to_doctype": DOCTYPE,
					"attached_to_name": self._doc("DJP-SPT").name,
				},
			)
		)

	def test_tax_return_extends_by_two_months_at_most(self):
		self._policy()
		valid = {"extended_to": "2027-06-30", "filed_on": "2027-04-28", "reason": "Audit not finished"}
		for wrong in (
			{"extended_to": "2027-07-01"},
			{"extended_to": "2027-04-30"},
			{"filed_on": "2027-05-01"},
			{"filed_on": "2026-12-31"},
			{"filed_on": "2027-05-04"},
			{"reason": " "},
		):
			with self.assertRaises(frappe.ValidationError):
				self._act("2027-05-03", extend_deadline, "DJP-SPT", **{**valid, **wrong})
		self._run("2027-05-03")
		self.assertEqual(self._doc("DJP-SPT").status, "Overdue")

		doc = self._act("2027-05-03", extend_deadline, "DJP-SPT", **valid)
		self.assertEqual((str(doc.due_date), doc.status), ("2027-06-30", "Open"))
		self.assertEqual(str(doc.statutory_date), "2027-04-30")
		# A correction counts from the original due date, not from the extension
		with self.assertRaises(frappe.ValidationError):
			self._act("2027-05-03", extend_deadline, "DJP-SPT", **{**valid, "extended_to": "2027-07-30"})
		self._run("2027-07-01")
		self.assertEqual(self._doc("DJP-SPT").status, "Overdue")

	def test_other_reports_cannot_be_extended(self):
		self._policy()
		with self.assertRaises(frappe.ValidationError):
			self._act(
				"2027-05-03",
				extend_deadline,
				"PT-RUPS",
				extended_to="2027-07-31",
				filed_on="2027-05-01",
				reason="Test",
			)

	def test_deed_date_replaces_the_estimate(self):
		self._policy()
		for obligation, deed_date in (
			("AHU-LT", "2027-06-12"),
			("AHU-LT", "2026-12-31"),
			("DJP-SPT", "2027-06-10"),
		):
			with self.assertRaises(frappe.ValidationError):
				self._act("2027-06-11", set_deed_date, obligation, deed_date=deed_date)
		doc = self._act("2027-06-11", set_deed_date, "AHU-LT", deed_date="2027-06-10")
		self.assertEqual((str(doc.due_date), doc.is_estimated), ("2027-07-10", 0))

	def test_closed_by_mistake_opens_again(self):
		self._policy()
		with self.assertRaises(frappe.ValidationError):
			self._act("2027-02-01", mark_not_applicable, "PT-RUPS", reason="")
		doc = self._act("2027-02-01", mark_not_applicable, "PT-RUPS", reason="Wrong company")
		self.assertEqual((doc.status, doc.not_applicable_reason), ("Not Applicable", "Wrong company"))
		self._run("2027-02-02")
		self.assertEqual(self._doc("PT-RUPS").status, "Not Applicable")

		doc = self._act("2027-07-02", reopen_deadline, "PT-RUPS", reason="Recorded by mistake")
		self.assertEqual((doc.status, doc.not_applicable_reason), ("Overdue", None))
		with self.assertRaises(frappe.ValidationError):
			self._act("2027-07-02", reopen_deadline, "PT-RUPS", reason="Test")

	def test_only_the_accounting_head_reopens(self):
		self._policy()
		self._act("2027-02-01", mark_not_applicable, "PT-RUPS", reason="Test")
		with patch.object(frappe, "get_roles", return_value=["PSAK ID - Accounting - Staff"]):
			with self.assertRaises(frappe.PermissionError):
				reopen_deadline(self._doc("PT-RUPS").name, "Test")

	def _statement(self, approved_on=None, to_date="2026-12-31", periodicity="Annual", **values):
		# Only what the calendar reads; a real approval is tested with the statement itself
		doc = frappe.get_doc(
			{
				"doctype": "PSAK ID Financial Statement",
				"company": self.company,
				"periodicity": periodicity,
				"from_date": "2026-01-01",
				"to_date": to_date,
				"docstatus": 1 if approved_on else 0,
				"approved_on": approved_on,
				**values,
			}
		)
		doc.name = frappe.generate_hash(length=10)
		doc.db_insert()
		return doc.name

	def test_early_authorisation_brings_the_due_date_forward(self):
		self._policy(is_public_company=1, interim_assurance="Unaudited")
		draft = self._statement()
		self._run("2027-03-01")
		doc = self._doc("OJK-LKT")
		self.assertEqual((doc.financial_statement, str(doc.due_date)), (draft, "2027-03-31"))

		# 12 March 2027 is a Friday: the second working day after it is Tuesday
		final = self._statement("2027-03-12 16:00:00", finance_book="Fiscal")
		self._run("2027-03-12")
		doc = self._doc("OJK-LKT")
		self.assertEqual(
			(doc.financial_statement, str(doc.due_date), str(doc.authorised_on)),
			(final, "2027-03-16", "2027-03-12"),
		)
		self.assertEqual(self._doc("DJP-SPT").financial_statement, final)
		self.assertEqual(str(self._doc("DJP-SPT").due_date), "2027-04-30")

		frappe.db.set_value("PSAK ID Financial Statement", final, "docstatus", 2)
		self._run("2027-03-13")
		doc = self._doc("OJK-LKT")
		self.assertEqual((str(doc.due_date), doc.authorised_on), ("2027-03-31", None))

	def test_late_authorisation_does_not_postpone(self):
		self._policy(is_public_company=1, interim_assurance="Unaudited")
		self._statement("2027-03-30 10:00:00")
		self._run("2027-03-30")
		self.assertEqual(str(self._doc("OJK-LKT").due_date), "2027-03-31")

	def test_example_of_the_regulation(self):
		# Explanation of POJK 14/2022 Article 7: authorised 16 March 2020, due 18 March 2020
		obligation = frappe.get_doc(OBLIGATION, "OJK-LKT")
		policy = frappe._dict(company=self.company, holiday_list=None)
		statement = frappe._dict(docstatus=1, approved_on="2020-03-16 09:00:00")
		moved = compliance_deadlines._moved_due_date(
			obligation, policy, getdate("2020-03-31"), None, statement
		)
		self.assertEqual(str(moved["due_date"]), "2020-03-18")

	def test_quarterly_statement_belongs_to_the_interim_report(self):
		self._policy(is_public_company=1, interim_assurance="Unaudited")
		name = self._statement(to_date="2027-06-30", periodicity="Quarterly")
		self._run("2027-07-01")
		self.assertEqual(self._doc("OJK-LKTT", "2027-06-30").financial_statement, name)

		compliance_deadlines.forget_statement(name)
		self.assertIsNone(self._doc("OJK-LKTT", "2027-06-30").financial_statement)

	def test_calendar_shows_due_dates_by_title(self):
		self._policy()
		name = "DJP-SPT-_TPCAL-2026-12-31"
		company = [[DOCTYPE, "company", "=", self.company]]
		events = get_calendar_events(DOCTYPE, "2027-03-29 00:00:00", "2027-05-10 00:00:00", filters=company)
		self.assertEqual([event["name"] for event in events], [name])
		self.assertEqual(events[0]["start"], getdate("2027-04-30"))
		self.assertEqual(events[0]["title"], "_TPCAL: Annual corporate income tax return")
		self.assertIn(self.company, events[0]["tooltip"])

		frappe.local.lang = "id"
		self.addCleanup(setattr, frappe.local, "lang", "en")
		events = get_calendar_events(DOCTYPE, "2027-04-01", "2027-04-30", filters=company)
		self.assertIn("SPT Tahunan PPh Badan", events[0]["title"])

		mark_not_applicable(name, "Dormant company")
		self.assertEqual(get_calendar_events(DOCTYPE, "2027-04-01", "2027-04-30", filters=company), [])

	def test_deadline_is_shown_in_the_language_of_the_user(self):
		self._policy()
		doc = frappe.get_doc(DOCTYPE, "PT-RUPS-_TPCAL-2026-12-31")
		doc.run_method("onload")
		self.assertNotIn("obligation_title", doc.get_onload())
		# Desk translates the options of a Select, not the text of a Data field
		authority = frappe.get_meta(DOCTYPE).get_field("authority")
		options = frappe.get_meta(OBLIGATION).get_field("authority").options.split("\n")
		self.assertEqual(authority.fieldtype, "Select")
		self.assertLessEqual(set(options), set(authority.options.split("\n")))

		frappe.local.lang = "id"
		self.addCleanup(setattr, frappe.local, "lang", "en")
		doc.run_method("onload")
		self.assertEqual(
			doc.get_onload("obligation_title"), frappe.db.get_value(OBLIGATION, "PT-RUPS", "title_id")
		)

	def _reconciliation_link(self, obligation="DJP-SPT", period_end=None):
		doc = self._doc(obligation)
		doc.period_end = period_end or doc.period_end
		doc.run_method("onload")
		return doc.get("__onload").get("fiscal_reconciliation")

	def test_tax_return_leads_to_its_fiscal_reconciliation(self):
		self._policy(fiscal_sector="1D")
		self.assertEqual(self._reconciliation_link(), {"name": None, "tax_year": self.fiscal_year})
		self.assertIsNone(self._reconciliation_link("PT-RUPS"))
		# The calendar looks further ahead than the fiscal years in ERPNext
		self.assertIsNone(self._reconciliation_link(period_end="2098-07-13"))

		doc = frappe.get_doc(
			{
				"doctype": "PSAK ID Fiscal Reconciliation",
				"company": self.company,
				"tax_year": self.fiscal_year,
			}
		).insert()
		self.assertEqual(self._reconciliation_link(), {"name": doc.name, "tax_year": self.fiscal_year})
