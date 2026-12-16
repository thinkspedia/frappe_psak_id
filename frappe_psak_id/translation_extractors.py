# Copyright (c) 2026, Thinkspedia and contributors
# For license information, please see license.txt

"""Strings ``bench generate-pot-file`` collects for this app besides Frappe's own, as registered in
``babel_extractors.csv``."""

import json


def extract_workflow(fileobj, *args, **kwargs):
	"""The states and actions of the workflow fixtures. Desk translates them on its buttons and
	indicators, but Frappe has no extractor for workflows."""
	text = fileobj.read().decode()
	comments = {}
	for workflow in json.loads(text):
		name = workflow["name"]
		for state in workflow["states"]:
			comments.setdefault(state["state"], f"State of the workflow {name}")
		for transition in workflow["transitions"]:
			comments.setdefault(transition["action"], f"Action of the workflow {name}")
	for label, comment in comments.items():
		line = text[: text.index(json.dumps(label))].count("\n") + 1
		yield line, "_", label, [comment]
