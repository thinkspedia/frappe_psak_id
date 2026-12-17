import frappe

# The states of the PSAK ID workflows, with the colour a new site gets. Workflow State is shared
# by every workflow of a site, so an existing state keeps the colour the site gave it. Approved
# is Frappe's own state.
WORKFLOW_STATES = {
	"Draft": "Info",
	"Under Review": "Warning",
	"Approval CFO": "Primary",
	"Final": "Success",
	"Reopened": "Info",
	"Cancelled": "Danger",
}


def ensure_workflow_states():
	"""Insert the workflow states that are missing; never change one that exists."""
	for name, style in WORKFLOW_STATES.items():
		if frappe.db.exists("Workflow State", name):
			continue
		frappe.get_doc({"doctype": "Workflow State", "workflow_state_name": name, "style": style}).insert(
			ignore_permissions=True
		)
