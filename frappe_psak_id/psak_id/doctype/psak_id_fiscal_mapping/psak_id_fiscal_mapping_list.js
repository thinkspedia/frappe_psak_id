// Copyright (c) 2026, Thinkspedia and contributors
// For license information, please see license.txt

frappe.listview_settings["PSAK ID Fiscal Mapping"] = {
	hide_name_column: true,
	add_fields: ["suggested", "outside_form"],

	formatters: {
		// The link title is only the name, but the code is what is looked up on the form
		fiscal_account(name, df, doc) {
			if (!name) return "";
			// The list adds the title field of a link to the row under this name
			const title = doc.fiscal_account_label_id || "";
			return frappe.utils.escape_html(`${name.split("-")[1]} ${title}`);
		},
	},

	get_indicator(doc) {
		if (doc.suggested) return [__("Suggested"), "orange", "suggested,=,1"];
		if (doc.outside_form) return [__("Outside Attachment 1"), "gray", "outside_form,=,1"];
		return [__("Confirmed"), "green", "suggested,=,0"];
	},

	onload(listview) {
		if (frappe.model.can_create("PSAK ID Fiscal Mapping")) {
			listview.page.add_inner_button(__("Suggest Mappings"), () => suggest(listview));
			listview.page.add_inner_button(__("Copy from Another Year"), () => copy(listview));
		}
		if (frappe.model.can_write("PSAK ID Fiscal Mapping")) {
			listview.page.add_action_item(__("Confirm"), () => confirm(listview));
		}
	},
};

function ask(listview, title, label, extra_fields, action) {
	const filter = (fieldname) =>
		listview.filter_area.get().find((row) => row[1] === fieldname && row[2] === "=")?.[3];
	frappe.prompt(
		[
			{
				fieldname: "company",
				label: __("Company"),
				fieldtype: "Link",
				options: "Company",
				reqd: 1,
				default: filter("company") || frappe.defaults.get_user_default("Company"),
			},
			{
				fieldname: "tax_year",
				label: __("Tax Year"),
				fieldtype: "Link",
				options: "Fiscal Year",
				reqd: 1,
				default: filter("tax_year"),
			},
			...extra_fields,
		],
		action,
		title,
		label
	);
}

function list_accounts(title, accounts) {
	if (!accounts.length) return "";
	const rows = accounts.map((name) => `<li>${frappe.utils.escape_html(name)}</li>`).join("");
	return `<p>${title}</p><ul>${rows}</ul>`;
}

function suggest(listview) {
	ask(listview, __("Suggest Mappings"), __("Suggest"), [], (values) =>
		frappe.call({
			method: "frappe_psak_id.psak_id.fiscal_mapping.suggest_mappings",
			args: values,
			freeze: true,
			freeze_message: __("Suggesting mappings..."),
			callback({ message }) {
				listview.refresh();
				frappe.msgprint({
					title: __("Suggest Mappings"),
					indicator: message.unmatched.length ? "orange" : "green",
					message:
						`<p>${__("{0} mappings suggested. Check them, then confirm them.", [
							message.created,
						])}</p>` +
						list_accounts(
							__("No suggestion for these accounts. Map them by hand:"),
							message.unmatched
						),
				});
			},
		})
	);
}

function copy(listview) {
	const from_tax_year = {
		fieldname: "from_tax_year",
		label: __("Copy from Tax Year"),
		fieldtype: "Link",
		options: "Fiscal Year",
		reqd: 1,
	};
	ask(listview, __("Copy from Another Year"), __("Copy"), [from_tax_year], (values) =>
		frappe.call({
			method: "frappe_psak_id.psak_id.fiscal_mapping.copy_mappings",
			args: values,
			freeze: true,
			callback({ message }) {
				listview.refresh();
				frappe.msgprint({
					title: __("Copy from Another Year"),
					indicator: message.other_sector.length ? "orange" : "green",
					message:
						`<p>${__("{0} mappings copied.", [message.created])}</p>` +
						list_accounts(
							__(
								"Not copied, because they are mapped to the form of another sector:"
							),
							message.other_sector
						),
				});
			},
		})
	);
}

function confirm(listview) {
	const names = listview.get_checked_items(true);
	frappe.call({
		method: "frappe_psak_id.psak_id.fiscal_mapping.confirm_suggestions",
		args: { names },
		freeze: true,
		callback({ message }) {
			listview.clear_checked_items();
			listview.refresh();
			frappe.show_alert({
				message: __("{0} mappings confirmed.", [message]),
				indicator: "green",
			});
		},
	});
}
