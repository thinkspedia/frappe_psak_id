from frappe_psak_id.psak_id.compliance import ensure_standard_obligations


def execute():
	# Sites installed before 1.25.0 have no compliance obligations
	ensure_standard_obligations()
