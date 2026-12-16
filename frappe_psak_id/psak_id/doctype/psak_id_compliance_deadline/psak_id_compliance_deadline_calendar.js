// Copyright (c) 2026, Thinkspedia and contributors
// For license information, please see license.txt

frappe.views.calendar["PSAK ID Compliance Deadline"] = {
	field_map: {
		id: "name",
		start: "start",
		end: "end",
		title: "title",
		allDay: "all_day",
		// A due date is a day, not a moment: converting it could move it to the day before
		convertToUserTz: "convert_to_user_tz",
	},
	get_events_method:
		"frappe_psak_id.psak_id.doctype.psak_id_compliance_deadline.psak_id_compliance_deadline.get_calendar_events",
	get_css_class(deadline) {
		if (deadline.status === "Open" && deadline.is_estimated) return "gray";
		return { Open: "blue", Overdue: "red", Submitted: "green" }[deadline.status];
	},
	// Due dates follow the regulation; only the buttons on the deadline can move one
	options: {
		editable: false,
		selectable: false,
		eventAllow: () => false,
		// Frappe v15 shows the tooltip by itself
		eventDidMount: (info) => info.el.setAttribute("title", info.event.extendedProps.tooltip),
	},
};
