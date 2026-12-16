// Copyright (c) 2026, Thinkspedia and contributors
// For license information, please see license.txt

const MEASURE_METHODS =
	"frappe_psak_id.psak_id.doctype.psak_id_management_performance_measure.psak_id_management_performance_measure";
const CHANGE_ROLES = ["PSAK ID - Accounting - Head", "PSAK ID - CFO"];
// As STANDARD_SUBTOTALS in mpm.py, which checks the choice
const STANDARD_SUBTOTALS = [
	"PL-SUB-GP",
	"PL-SUB-OP",
	"PL-SUB-PBFT",
	"PL-SUB-PBT",
	"PL-SUB-CONT",
	"PL-SUB-PL",
];

frappe.ui.form.on("PSAK ID Management Performance Measure", {
	setup(frm) {
		frm.set_query("base_subtotal", () => ({
			filters: { name: ["in", STANDARD_SUBTOTALS], disabled: 0 },
		}));
		frm.set_query("report_line", "adjustments", () => ({
			filters: { statement: "Profit or Loss", line_type: "Line", disabled: 0 },
		}));
		frm.set_query("account", "adjustments", () => ({
			filters: {
				company: frm.doc.company,
				is_group: 0,
				root_type: ["in", ["Income", "Expense"]],
			},
		}));
	},

	refresh(frm) {
		show_status(frm);
		const can_change = CHANGE_ROLES.some((role) => frappe.user.has_role(role));
		if (frm.doc.docstatus === 1 && !frm.doc.stopped_from && can_change) {
			frm.add_custom_button(__("Revise"), () => revise(frm));
			frm.add_custom_button(__("Stop Using"), () => stop_using(frm));
		}
	},

	before_workflow_action(frm) {
		if (frm.selected_workflow_action !== "Return to Draft") return;
		// Frappe freezes the page before this event; the dialog needs it unfrozen
		frappe.dom.unfreeze();
		return new Promise((resolve, reject) => {
			let sent = false;
			const dialog = new frappe.ui.Dialog({
				title: __("Return to Draft"),
				fields: [
					{
						fieldname: "reason",
						label: __("Reason"),
						fieldtype: "Small Text",
						reqd: 1,
						description: __("Tell the preparer what to change."),
					},
				],
				primary_action_label: __("Return to Draft"),
				primary_action({ reason }) {
					sent = true;
					dialog.hide();
					frappe
						.call(`${MEASURE_METHODS}.set_return_reason`, {
							name: frm.doc.name,
							reason,
						})
						.then(() => {
							frappe.dom.freeze();
							resolve();
						}, reject);
				},
				on_hide() {
					if (!sent) reject();
				},
			});
			dialog.show();
		});
	},
});

function show_status(frm) {
	if (frm.doc.stopped_from) {
		const date = frappe.datetime.str_to_user(frm.doc.stopped_from);
		frm.dashboard.set_headline_alert(__("Not used from {0}.", [date]), "orange");
	} else if (frm.doc.docstatus === 0 && frm.doc.return_reason) {
		// The preparer reads why the measure came back where they open it
		const reason = frappe.utils.escape_html(frm.doc.return_reason).replace(/\n/g, "<br>");
		frm.dashboard.set_headline_alert(__("Sent back: {0}", [reason]), "orange");
	}
}

function revise(frm) {
	frappe.prompt(
		[
			{
				fieldname: "valid_from",
				label: __("Valid From"),
				fieldtype: "Date",
				reqd: 1,
				description: __("Statements ending on or after this date use the new version."),
			},
			{
				fieldname: "reason",
				label: __("Reason for the Change"),
				fieldtype: "Small Text",
				reqd: 1,
				description: __(
					"This version is kept for earlier statements. From the new date, statements leave the measure out until the CFO approves the new version."
				),
			},
		],
		(values) =>
			frappe
				.call({
					method: `${MEASURE_METHODS}.revise_measure`,
					args: { name: frm.doc.name, ...values },
					freeze: true,
				})
				.then(({ message }) => frappe.set_route("Form", frm.doctype, message)),
		__("Revise {0}", [frm.doc.name]),
		__("Revise")
	);
}

function stop_using(frm) {
	frappe.prompt(
		[
			{
				fieldname: "stopped_from",
				label: __("Not Used From"),
				fieldtype: "Date",
				reqd: 1,
				description: __(
					"Statements ending on or after this date no longer present the measure."
				),
			},
			{
				fieldname: "reason",
				label: __("Reason for Stopping"),
				fieldtype: "Small Text",
				reqd: 1,
			},
			{
				fieldname: "explanation",
				label: __("Effects of Stopping"),
				fieldtype: "Small Text",
				reqd: 1,
				description: __("Both are printed in the statements of that year."),
			},
		],
		(values) =>
			frappe
				.call({
					method: `${MEASURE_METHODS}.stop_measure`,
					args: { name: frm.doc.name, ...values },
					freeze: true,
				})
				.then(() => frm.reload_doc()),
		__("Stop Using {0}", [frm.doc.name]),
		__("Stop Using")
	);
}
