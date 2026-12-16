# Copyright (c) 2026, Thinkspedia and Contributors
# See license.txt

from unittest.mock import patch

import frappe

from frappe_psak_id.psak_id import compliance_deadlines
from frappe_psak_id.psak_id.compliance_deadlines import update_all_deadlines, update_deadlines
from frappe_psak_id.tests.utils import IntegrationTestCase, make_company

# The tests create their own company; see test_psak_id_company_policy. Frappe v16 reads the first
# name, v15 the second.
IGNORE_TEST_RECORD_DEPENDENCIES = ["Company", "PSAK ID Compliance Obligation"]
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

	def test_nobody_edits_deadlines_by_hand(self):
		rows = [row for row in frappe.get_meta(DOCTYPE).permissions if row.role.startswith("PSAK ID")]
		self.assertEqual(len(rows), 4)
		for row in rows:
			self.assertEqual((row.read, row.write, row.create, row.delete), (1, 0, 0, 0), row.role)
