from frappe_psak_id.permissions import grant_auditor_version_read, revoke_auditor_version_read
from frappe_psak_id.psak_id.compliance import ensure_standard_obligations
from frappe_psak_id.psak_id.fiscal_accounts import ensure_standard_fiscal_accounts
from frappe_psak_id.psak_id.mapping_templates import ensure_standard_mapping_templates
from frappe_psak_id.psak_id.report_lines import ensure_standard_report_lines
from frappe_psak_id.psak_id.workflow_states import ensure_workflow_states


def after_install():
	# Before the workflow fixtures, which Frappe syncs after after_install
	ensure_workflow_states()
	ensure_standard_report_lines()
	# Templates link to report lines, so they come second
	ensure_standard_mapping_templates()
	ensure_standard_obligations()
	ensure_standard_fiscal_accounts()


def after_migrate():
	ensure_workflow_states()


def after_sync():
	# The auditor role arrives with the fixtures, which Frappe syncs after after_install
	grant_auditor_version_read()


def before_uninstall():
	revoke_auditor_version_read()
