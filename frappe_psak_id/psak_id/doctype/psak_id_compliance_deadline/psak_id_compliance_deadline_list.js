// Copyright (c) 2026, Thinkspedia and contributors
// For license information, please see license.txt

frappe.listview_settings["PSAK ID Compliance Deadline"] = {
	// The obligation and the dates need the width
	hide_name_column: true,
	add_fields: ["status", "is_estimated"],
	async onload(listview) {
		// The link title is the English one for everybody
		if (frappe.boot.lang !== "id") return;
		const obligations = await frappe.db.get_list("PSAK ID Compliance Obligation", {
			fields: ["name", "title_id"],
			limit: 0,
		});
		this.titles = Object.fromEntries(obligations.map((row) => [row.name, row.title_id]));
		listview.refresh();
	},
	formatters: {
		obligation(title, df, doc) {
			const { titles } = frappe.listview_settings["PSAK ID Compliance Deadline"];
			return titles?.[doc.obligation] || title;
		},
	},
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
