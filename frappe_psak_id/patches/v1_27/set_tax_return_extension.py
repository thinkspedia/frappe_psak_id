import frappe


def execute():
	# Obligations installed before 1.27.0 do not know how long a due date can be extended
	frappe.db.set_value("PSAK ID Compliance Obligation", "DJP-SPT", "max_extension_months", 2)
