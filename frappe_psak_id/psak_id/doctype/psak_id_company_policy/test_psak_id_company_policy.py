# Copyright (c) 2026, Thinkspedia and Contributors
# See license.txt

import frappe
from frappe.utils import today

from frappe_psak_id.tests.utils import IntegrationTestCase, make_company

# The tests create their own company. ERPNext's Company and Letter Head test records are skipped:
# they fail on a site where ERPNext's setup wizard never ran. Frappe v16 reads the first name,
# v15 the second.
IGNORE_TEST_RECORD_DEPENDENCIES = ["Company", "Letter Head", "Holiday List"]
test_ignore = IGNORE_TEST_RECORD_DEPENDENCIES

PSAK_ID_ROLES = (
	"PSAK ID - Accounting - Staff",
	"PSAK ID - Accounting - Head",
	"PSAK ID - CFO",
	"PSAK ID - Auditor",
)


class TestPSAKIDCompanyPolicy(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.company = make_company("_Test PSAK Policy Company", "_TPP")

	def setUp(self):
		frappe.db.delete("PSAK ID Company Policy", {"company": self.company})

	def _policy(self, **values):
		return frappe.get_doc({"doctype": "PSAK ID Company Policy", "company": self.company, **values})

	def test_roles_are_installed(self):
		for role in PSAK_ID_ROLES:
			self.assertTrue(frappe.db.exists("Role", role), role)

	def test_defaults(self):
		policy = self._policy().insert()
		self.assertEqual(policy.name, self.company)
		self.assertEqual(policy.reporting_framework, "SAK Indonesia")
		self.assertEqual(str(policy.adoption_date), "2027-01-01")
		self.assertEqual(policy.expense_presentation, "By Function")
		self.assertEqual(policy.default_unit, "Full")
		self.assertEqual(policy.statutory_tax_rate, 22)
		self.assertEqual(policy.currency, frappe.db.get_value("Company", self.company, "default_currency"))

	def test_statutory_tax_rate_is_a_percentage(self):
		self._policy(statutory_tax_rate=0).insert()
		for rate in (-1, 101):
			with self.assertRaises(frappe.ValidationError):
				self._policy(statutory_tax_rate=rate).insert()

	def test_related_party_is_listed_once(self):
		customer = frappe.get_doc(
			{
				"doctype": "Customer",
				"customer_name": "_Test PSAK Related Customer",
				"customer_type": "Company",
			}
		).insert(ignore_mandatory=True)
		row = {"party_type": "Customer", "party": customer.name}
		policy = self._policy(fiscal_sector="1D", related_parties=[row]).insert()
		policy.append("related_parties", row)
		with self.assertRaises(frappe.ValidationError):
			policy.save()

	def test_one_policy_per_company(self):
		self._policy().insert()
		with self.assertRaises(frappe.DuplicateEntryError):
			self._policy().insert()

	def test_negative_threshold_is_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			self._policy(other_items_threshold_amount=-1).insert()
		with self.assertRaises(frappe.ValidationError):
			self._policy(other_items_threshold_percent=-0.5).insert()

	def test_threshold_percent_above_100_is_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			self._policy(other_items_threshold_percent=100.5).insert()

	def test_all_financing_in_operating_needs_customer_financing(self):
		with self.assertRaises(frappe.ValidationError):
			self._policy(financing_all_operating=1).insert()

		policy = self._policy(main_business_financing=1, financing_all_operating=1).insert()
		self.assertEqual(policy.financing_all_operating, 1)

	def test_adoption_date_is_only_for_sak_indonesia(self):
		with self.assertRaises(frappe.MandatoryError):
			self._policy(adoption_date="").insert()

		policy = self._policy(reporting_framework="SAK EP").insert()
		self.assertIsNone(policy.adoption_date)
		policy.reload()
		policy.save()

	def test_company_without_a_legal_form_has_no_compliance_calendar(self):
		policy = self._policy().insert()
		self.assertFalse(policy.legal_form)
		self.assertIsNone(policy.compliance_start_date)

		policy.legal_form = "Limited Company"
		policy.save()
		self.assertEqual(str(policy.compliance_start_date), today())

	def test_calendar_start_date_is_kept(self):
		policy = self._policy(legal_form="Limited Partnership", compliance_start_date="2027-01-01").insert()
		self.assertEqual(str(policy.compliance_start_date), "2027-01-01")

	def test_public_company_is_a_limited_company_and_states_its_interim_assurance(self):
		with self.assertRaises(frappe.ValidationError):
			self._policy(
				legal_form="Sole-Shareholder Company", is_public_company=1, interim_assurance="Audited"
			).insert()
		with self.assertRaises(frappe.MandatoryError):
			self._policy(legal_form="Limited Company", is_public_company=1).insert()

		policy = self._policy(
			legal_form="Limited Company", is_public_company=1, interim_assurance="Limited Review"
		).insert()
		policy.is_public_company = 0
		policy.save()
		self.assertIsNone(policy.interim_assurance)
