// Copyright (c) 2026, Thinkspedia and contributors
// For license information, please see license.txt

frappe.listview_settings["PSAK ID Compliance Deadline"] = {
	// The obligation and the dates need the width
	hide_name_column: true,
	add_fields: ["status", "is_estimated"],
	get_indicator(doc) {
		if (doc.status === "Open" && doc.is_estimated) {
			return [__("Estimated"), "gray", "status,=,Open|is_estimated,=,1"];
		}
		const colors = {
			Open: "blue",
			Overdue: "red",
			Submitted: "green",
			"Not Applicable": "gray",
		};
		return [__(doc.status), colors[doc.status], `status,=,${doc.status}`];
	},
};
