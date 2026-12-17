import json

import frappe

from frappe_psak_id.psak_id.workflow_states import WORKFLOW_STATES, ensure_workflow_states
from frappe_psak_id.tests.utils import IntegrationTestCase


class TestWorkflowStates(IntegrationTestCase):
	def test_every_state_of_the_workflows_is_created(self):
		with open(frappe.get_app_path("frappe_psak_id", "fixtures", "workflow.json")) as f:
			states = {row["state"] for workflow in json.load(f) for row in workflow["states"]}
		self.assertEqual(states - set(WORKFLOW_STATES), {"Approved"})
		for state in states:
			self.assertTrue(frappe.db.exists("Workflow State", state), state)

	def test_a_state_of_the_site_keeps_its_colour(self):
		frappe.db.set_value("Workflow State", "Draft", "style", "Inverse")
		ensure_workflow_states()
		self.assertEqual(frappe.db.get_value("Workflow State", "Draft", "style"), "Inverse")

	def test_a_missing_state_is_created(self):
		frappe.db.delete("Workflow State", {"name": "Reopened"})
		ensure_workflow_states()
		self.assertEqual(frappe.db.get_value("Workflow State", "Reopened", "style"), "Info")

	def test_states_are_no_fixture(self):
		self.assertNotIn(
			"Workflow State", [f["dt"] for f in frappe.get_hooks("fixtures", app_name="frappe_psak_id")]
		)
