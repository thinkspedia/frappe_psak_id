// Copyright (c) 2026, Thinkspedia and contributors
// For license information, please see license.txt

frappe.ui.form.on("PSAK ID Compliance Deadline", {
	refresh(frm) {
		frm.set_intro("");
		if (frm.doc.__onload?.holidays_unknown) {
			frm.set_intro(
				__(
					"The holiday list of the company does not cover this due date, so only weekends were taken into account. Check public holidays, or choose a holiday list for that year in the Company Policy."
				),
				"orange"
			);
		}
	},
});
