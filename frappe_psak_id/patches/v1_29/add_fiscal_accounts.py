from frappe_psak_id.psak_id.fiscal_accounts import ensure_standard_fiscal_accounts


def execute():
	# Sites installed before 1.29.0 have no lines of Attachment 1 of the annual tax return
	ensure_standard_fiscal_accounts()
