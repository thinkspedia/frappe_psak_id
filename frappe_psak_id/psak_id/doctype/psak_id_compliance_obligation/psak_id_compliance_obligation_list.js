// Copyright (c) 2026, Thinkspedia and contributors
// For license information, please see license.txt

frappe.listview_settings["PSAK ID Compliance Obligation"] = {
	add_fields: ["title_id"],
	formatters: {
		title_en(title, df, doc) {
			return (frappe.boot.lang === "id" && doc.title_id) || title;
		},
	},
};
