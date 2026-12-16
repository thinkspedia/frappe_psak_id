// Copyright (c) 2026, Thinkspedia and contributors
// For license information, please see license.txt

frappe.query_reports["PSAK ID Fiscal Mapping Control"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
			reqd: 1,
		},
		{
			fieldname: "tax_year",
			label: __("Tax Year"),
			fieldtype: "Link",
			options: "Fiscal Year",
			default: frappe.defaults.get_user_default("fiscal_year"),
			reqd: 1,
		},
	],

	onload(report) {
		report.page.add_inner_button(__("Open Mappings"), () =>
			frappe.set_route("List", "PSAK ID Fiscal Mapping", {
				company: report.get_filter_value("company"),
				tax_year: report.get_filter_value("tax_year"),
			})
		);
		report.page.wrapper.on("click", "a.psak-map", (event) => {
			event.preventDefault();
			frappe.new_doc("PSAK ID Fiscal Mapping", {
				company: report.get_filter_value("company"),
				tax_year: report.get_filter_value("tax_year"),
				account: $(event.currentTarget).attr("data-account"),
			});
		});
	},

	formatter(value, row, column, data, default_formatter) {
		if (column.fieldname === "mapping" && data && !data.mapping) {
			if (!frappe.model.can_create("PSAK ID Fiscal Mapping")) return "";
			const account = frappe.utils.escape_html(data.account);
			return `<a href="#" class="psak-map" data-account="${account}">${__(
				"Add Mapping"
			)}</a>`;
		}
		return default_formatter(value, row, column, data);
	},
};
