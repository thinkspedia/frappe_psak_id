// Copyright (c) 2026, Thinkspedia and contributors
// For license information, please see license.txt

frappe.ui.form.on("PSAK ID Fiscal Mapping", {
	setup(frm) {
		frm.set_query("account", (doc) => ({ filters: { company: doc.company, is_group: 0 } }));
		const line_query = (doc) => ({
			filters: {
				line_type: "Account",
				section: ["Income", "Expense"].includes(doc.root_type)
					? "Profit or Loss"
					: "Financial Position",
				...(["Asset", "Liability", "Equity"].includes(doc.root_type)
					? { nature: doc.root_type }
					: {}),
				...(frm.fiscal_sector ? { sector: frm.fiscal_sector } : {}),
			},
		});
		frm.set_query("fiscal_account", line_query);
		frm.set_query("related_fiscal_account", line_query);
	},

	async refresh(frm) {
		await frm.events.load_sector(frm);
		if (frm.is_new() || !frm.doc.suggested || !frm.perm[0]?.write) return;
		frm.set_intro(__("This is a suggestion. Confirm it, or choose another line."), "orange");
		frm.add_custom_button(__("Confirm"), () =>
			frappe.call({
				method: "frappe_psak_id.psak_id.fiscal_mapping.confirm_suggestions",
				args: { names: [frm.doc.name] },
				freeze: true,
				callback: () => frm.reload_doc(),
			})
		).addClass("btn-primary");
	},

	company(frm) {
		return frm.events.load_sector(frm);
	},

	async load_sector(frm) {
		if (!frm.doc.company) return;
		const { message } = await frappe.db.get_value(
			"PSAK ID Company Policy",
			frm.doc.company,
			"fiscal_sector"
		);
		frm.fiscal_sector = message?.fiscal_sector;
	},

	outside_form(frm) {
		if (!frm.doc.outside_form) return;
		frm.set_value({ fiscal_account: null, related_fiscal_account: null });
	},
});
