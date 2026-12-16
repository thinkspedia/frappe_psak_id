# Copyright (c) 2026, Thinkspedia and contributors
# For license information, please see license.txt

"""What a reviewer reads is what they approve.

A Frappe workflow names the roles that edit a document in each state, but only the form obeys it:
a save through the API by anyone with write permission is accepted. These checks hold the content
of a document under review or awaiting approval to the same roles on the server.
"""

import frappe
from frappe import _
from frappe.core.doctype.version.version import get_diff
from frappe.model.workflow import get_workflow_name

# The preparer works here and nobody relies on the content yet
PREPARATION_STATES = ("Draft", "Reopened")


def validate_content_lock(doc) -> None:
	"""Refuse changed content unless the user edits the state the document was in.

	Call it first in ``validate``: what the controller itself sets on a transition is no edit.
	"""
	previous = doc.get_doc_before_save()
	if not previous or may_edit_content(previous):
		return
	diff = get_diff(previous, doc)
	if not diff:
		return
	changed = [row for row in diff.changed if row[0] not in ("workflow_state", "docstatus")]
	if changed or diff.added or diff.removed or diff.row_changed:
		throw_content_locked(previous)


def may_edit_content(doc) -> bool:
	"""Whether the user may edit ``doc`` in its present workflow state."""
	if not doc.workflow_state or doc.workflow_state in PREPARATION_STATES:
		return True
	roles = _editor_roles(doc)
	return not roles or bool(roles & set(frappe.get_roles()))


def throw_content_locked(doc) -> None:
	frappe.throw(
		_("{0} is in the state {1}. Only {2} can change it, or send it back to be corrected.").format(
			doc.name, _(doc.workflow_state), ", ".join(sorted(_(role) for role in _editor_roles(doc)))
		),
		frappe.PermissionError,
		title=_("The content is locked"),
	)


def _editor_roles(doc) -> set[str]:
	"""The roles the active workflow lets edit ``doc`` in its state; empty without a workflow."""
	workflow = get_workflow_name(doc.doctype)
	if not workflow:
		return set()
	states = frappe.get_cached_doc("Workflow", workflow).states
	return {row.allow_edit for row in states if row.state == doc.workflow_state and row.allow_edit}
