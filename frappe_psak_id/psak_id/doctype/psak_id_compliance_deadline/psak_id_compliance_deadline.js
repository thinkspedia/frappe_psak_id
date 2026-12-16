// Copyright (c) 2026, Thinkspedia and contributors
// For license information, please see license.txt

const DEADLINE_METHODS =
	"frappe_psak_id.psak_id.doctype.psak_id_compliance_deadline.psak_id_compliance_deadline";

frappe.ui.form.on("PSAK ID Compliance Deadline", {
	// The side panel reads the title only once, and Frappe does not wait for onload to draw it
	before_load: translate_obligation,

	refresh(frm) {
		const { holidays_unknown, counts_from_deed, max_extension_months, obligation_title } =
			frm.doc.__onload || {};
		if (obligation_title) {
			translate_obligation(frm);
			frm.refresh_field("obligation");
			frm.page.set_title(obligation_title);
		}
		// Every change goes through a button below
		frm.disable_save();
		frm.set_intro("");
		if (holidays_unknown) {
			frm.set_intro(
				__(
					"The holiday list of the company does not cover this due date, so only weekends were taken into account. Check public holidays, or choose a holiday list for that year in the Company Policy."
				),
				"orange"
			);
		}
		add_reconciliation_button(frm);
		if (!frm.perm[0]?.write) return;

		if (["Open", "Overdue"].includes(frm.doc.status)) {
			frm.add_custom_button(__("Record Submission"), () => record_submission(frm)).addClass(
				"btn-primary"
			);
			if (counts_from_deed) {
				frm.add_custom_button(__("Set Deed Date"), () => set_deed_date(frm));
			}
			if (max_extension_months) {
				frm.add_custom_button(__("Extend"), () => extend(frm, max_extension_months));
			}
			frm.add_custom_button(__("Not Applicable"), () => mark_not_applicable(frm));
		} else if (
			!frm.doc.closed_automatically &&
			frappe.user.has_role("PSAK ID - Accounting - Head")
		) {
			frm.add_custom_button(__("Reopen"), () => reopen(frm));
		}
	},
});

// The return is typed from this working paper
function add_reconciliation_button(frm) {
	const { fiscal_reconciliation } = frm.doc.__onload || {};
	if (!fiscal_reconciliation) return;
	const { name, tax_year } = fiscal_reconciliation;
	const doctype = "PSAK ID Fiscal Reconciliation";
	if (name) {
		frm.add_custom_button(__("Fiscal Reconciliation"), () =>
			frappe.set_route("Form", doctype, name)
		);
	} else if (frappe.model.can_create(doctype)) {
		frm.add_custom_button(__("Create Fiscal Reconciliation"), () =>
			frappe.new_doc(doctype, { company: frm.doc.company, tax_year })
		);
	}
}

function translate_obligation(frm) {
	const { obligation_title } = frm.doc.__onload || {};
	if (!obligation_title) return;
	frappe.utils.add_link_title(
		"PSAK ID Compliance Obligation",
		frm.doc.obligation,
		obligation_title
	);
}

function ask(frm, method, title, fields, action) {
	const dialog = new frappe.ui.Dialog({
		title,
		fields,
		primary_action_label: action,
		primary_action(values) {
			frappe
				.call({
					method: `${DEADLINE_METHODS}.${method}`,
					args: { name: frm.doc.name, ...values },
					freeze: true,
					btn: dialog.get_primary_btn(),
				})
				.then(() => {
					dialog.hide();
					frm.reload_doc();
				});
		},
	});
	dialog.show();
}

function record_submission(frm) {
	ask(
		frm,
		"record_submission",
		__("Record Submission"),
		[
			{
				fieldname: "submitted_on",
				label: __("Submitted On"),
				fieldtype: "Date",
				reqd: 1,
				default: frappe.datetime.get_today(),
			},
			{
				fieldname: "receipt_no",
				label: __("Receipt No."),
				fieldtype: "Data",
				description: __("Enter the receipt number, attach the evidence, or both."),
			},
			{
				fieldname: "evidence",
				label: __("Evidence"),
				fieldtype: "Attach",
				description: __(
					"For example the electronic receipt. Upload it as a private file."
				),
			},
		],
		__("Record")
	);
}

function extend(frm, months) {
	ask(
		frm,
		"extend_deadline",
		__("Extend"),
		[
			{
				fieldname: "extended_to",
				label: __("Extended To"),
				fieldtype: "Date",
				reqd: 1,
				default: frm.doc.extended_to,
				description: __("At most {0} months after the original due date.", [months]),
			},
			{
				fieldname: "filed_on",
				label: __("Notice Filed On"),
				fieldtype: "Date",
				reqd: 1,
				default: frm.doc.extension_filed_on,
				description: __(
					"Day the authority was notified, no later than the original due date. This records the notice; it does not send one."
				),
			},
			{
				fieldname: "reason",
				label: __("Reason"),
				fieldtype: "Small Text",
				reqd: 1,
				default: frm.doc.extension_reason,
			},
		],
		__("Extend")
	);
}

function set_deed_date(frm) {
	ask(
		frm,
		"set_deed_date",
		__("Set Deed Date"),
		[
			{
				fieldname: "deed_date",
				label: __("Deed Date"),
				fieldtype: "Date",
				reqd: 1,
				default: frm.doc.deed_date,
				description: __(
					"Date of the notarial deed that records the approval of the shareholders. The due date is counted from this day."
				),
			},
		],
		__("Save")
	);
}

function mark_not_applicable(frm) {
	const description = __("Why the company does not have to submit this report.");
	ask(
		frm,
		"mark_not_applicable",
		__("Not Applicable"),
		[reason_field(description)],
		__("Close")
	);
}

function reopen(frm) {
	const description = __("What was recorded by mistake. It is kept in the history.");
	ask(frm, "reopen_deadline", __("Reopen"), [reason_field(description)], __("Reopen"));
}

function reason_field(description) {
	return {
		fieldname: "reason",
		label: __("Reason"),
		fieldtype: "Small Text",
		reqd: 1,
		description,
	};
}
