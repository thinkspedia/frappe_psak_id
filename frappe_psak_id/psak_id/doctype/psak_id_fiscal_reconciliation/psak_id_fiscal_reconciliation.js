// Copyright (c) 2026, Thinkspedia and contributors
// For license information, please see license.txt

const RECONCILIATION_METHODS =
	"frappe_psak_id.psak_id.doctype.psak_id_fiscal_reconciliation.psak_id_fiscal_reconciliation";
const RETURN_ACTIONS = ["Return to Draft", "Return to Review"];
const CORRECTION_ROLES = ["PSAK ID - Accounting - Head", "PSAK ID - CFO"];
const FISCAL_COLUMNS = [
	["commercial", 3],
	["not_taxable", 4],
	["final_tax", 5],
	["taxable", 6],
	["positive", 7],
	["negative", 8],
	["adjustment_codes", 9],
	["fiscal", 10],
];

frappe.ui.form.on("PSAK ID Fiscal Reconciliation", {
	setup(frm) {
		frm.set_query("fiscal_account", "adjustments", (doc) => ({
			filters: {
				sector: doc.sector,
				section: "Profit or Loss",
				line_type: ["in", ["Account", "Derived"]],
			},
		}));
	},

	refresh(frm) {
		show_checks(frm);
		show_lines(frm);
		if (frm.is_new()) return;
		set_grid_labels(frm);

		if (frm.doc.workflow_state === "Draft" && frm.perm[0]?.write) {
			frm.add_custom_button(__("Recompute"), () =>
				call(frm, "refresh_reconciliation").then(() => frm.reload_doc())
			);
			frm.add_custom_button(__("Copy Adjustments from Earlier Year"), () =>
				call(frm, "copy_adjustments").then(({ message }) => {
					frappe.show_alert({
						message: __("{0} adjustments copied from {1}. Enter their amounts.", [
							message.copied,
							message.source,
						]),
						indicator: message.copied ? "green" : "orange",
					});
					frm.reload_doc();
				})
			);
		}
		if (
			frm.doc.docstatus === 1 &&
			CORRECTION_ROLES.some((role) => frappe.user.has_role(role))
		) {
			frm.add_custom_button(__("Correct"), () => correct(frm));
		}
		frm.add_custom_button(__("Download Excel"), () => {
			const query = new URLSearchParams({ name: frm.doc.name });
			window.open(
				frappe.urllib.get_full_url(
					`/api/method/frappe_psak_id.psak_id.export_fiscal.export_excel?${query}`
				)
			);
		});
		frm.add_custom_button(
			__("Fiscal Mapping Control"),
			() =>
				frappe.set_route("query-report", "PSAK ID Fiscal Mapping Control", {
					company: frm.doc.company,
					tax_year: frm.doc.tax_year,
				}),
			__("View")
		);
		frm.add_custom_button(
			__("Fiscal Mapping"),
			() =>
				frappe.set_route("List", "PSAK ID Fiscal Mapping", {
					company: frm.doc.company,
					tax_year: frm.doc.tax_year,
				}),
			__("View")
		);
	},

	before_workflow_action(frm) {
		if (!RETURN_ACTIONS.includes(frm.selected_workflow_action)) return;
		// Frappe freezes the page before this event; the dialog needs it unfrozen
		frappe.dom.unfreeze();
		return new Promise((resolve, reject) => {
			let sent = false;
			const dialog = new frappe.ui.Dialog({
				title: __(frm.selected_workflow_action),
				fields: [
					{
						fieldname: "reason",
						label: __("Reason"),
						fieldtype: "Small Text",
						reqd: 1,
						description: __("Tell the preparer what to change."),
					},
				],
				primary_action_label: __(frm.selected_workflow_action),
				primary_action({ reason }) {
					sent = true;
					dialog.hide();
					frappe
						.call(`${RECONCILIATION_METHODS}.set_return_reason`, {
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

frappe.ui.form.on("PSAK ID Fiscal Adjustment", {
	adjustment_code(frm, cdt, cdn) {
		// The code tells the direction, so choosing it first is enough
		const row = frappe.get_doc(cdt, cdn);
		if (!row.adjustment_code) return;
		const type = row.adjustment_code.startsWith("FPO") ? "Positive" : "Negative";
		if (row.adjustment_type !== type) {
			frappe.model.set_value(cdt, cdn, "adjustment_type", type);
		}
	},

	adjustment_type(frm, cdt, cdn) {
		const row = frappe.get_doc(cdt, cdn);
		const prefix = { Positive: "FPO", Negative: "FNE" }[row.adjustment_type];
		if (row.adjustment_code && !(prefix && row.adjustment_code.startsWith(prefix))) {
			frappe.model.set_value(cdt, cdn, "adjustment_code", null);
		}
	},
});

function call(frm, method, args = {}) {
	return frappe.call({
		method: `${RECONCILIATION_METHODS}.${method}`,
		args: { name: frm.doc.name, ...args },
		freeze: true,
	});
}

function set_grid_labels(frm) {
	const grid = frm.fields_dict.adjustments.grid;
	// People know the lines by their code, and some names occur twice on a form
	const formatter = (value) => {
		if (!value) return "";
		const title = frappe.utils.get_link_title("PSAK ID Fiscal Account", value) || "";
		return frappe.utils.escape_html(`${value.split("-")[1]} ${title}`);
	};
	// Frappe 16 reads the formatter from the DocType's field, Frappe 15 from the field of the row
	frappe.meta.get_docfield("PSAK ID Fiscal Adjustment", "fiscal_account").formatter = formatter;
	grid.update_docfield_property("fiscal_account", "formatter", formatter);
	const codes = frm.doc.__onload?.adjustment_codes;
	if (!codes) return;
	const options = Object.entries(codes).map(([value, title]) => ({
		value,
		label: `${value}: ${title}`,
	}));
	grid.update_docfield_property("adjustment_code", "options", [
		{ value: "", label: "" },
		...options,
	]);
}

function show_checks(frm) {
	if (frm.is_new() || !frm.doc.computed_on) return;
	const list = (text) =>
		`<ul class="small mb-0">${text
			.split("\n")
			.filter(Boolean)
			.map((line) => `<li>${frappe.utils.escape_html(line)}</li>`)
			.join("")}</ul>`;
	const part = (title, text) => (text ? `<div class="mt-2">${title}</div>${list(text)}` : "");
	const unexplained = frm.doc.ledger_changes && !(frm.doc.ledger_change_note || "").trim();

	let message, color;
	if (frm.doc.blocking_issues) {
		color = "red";
		message = `<div>${__("{0} checks fail. The reconciliation cannot be sent for review.", [
			frm.doc.blocking_issues,
		])}</div>${list(frm.doc.check_messages || "")}`;
	} else if (unexplained) {
		color = "orange";
		message = `<div>${__(
			"Checks pass. The ledger changed after the financial statement was final: explain it below."
		)}</div>`;
	} else {
		color = frm.doc.warnings ? "orange" : "green";
		message = `<div>${__("All checks pass. Computed on {0}.", [
			frappe.datetime.str_to_user(frm.doc.computed_on),
		])}</div>`;
	}
	message += part(__("Please check:"), frm.doc.warnings);
	if (frm.doc.docstatus === 0) {
		message += part(__("Accounts that often need an adjustment:"), frm.doc.hints);
		// The preparer reads why it came back where they open it
		message += part(__("Sent back:"), frm.doc.return_reason);
		message += part(__("Reason for the Correction"), frm.doc.correction_reason);
	}
	// Frappe adds to the messages above the form, and draws a new document twice after its first save
	frm.layout.message.find(".check-results").closest(".form-message").remove();
	frm.dashboard.set_headline_alert(`<div class="check-results">${message}</div>`, color);
}

function show_lines(frm) {
	const $wrapper = frm.fields_dict.lines_view.$wrapper.empty();
	const lines = frm.doc.lines || [];
	if (!lines.length) return;
	const is_empty = (line) =>
		["Account", "Derived"].includes(line.line_type) &&
		!FISCAL_COLUMNS.some(([fieldname]) => line[fieldname] && line[fieldname] !== "0");

	$wrapper.append(`
		<div class="checkbox">
			<label><input type="checkbox" class="show-empty"> ${__("Show lines without an amount")}</label>
		</div>
		<style>
			.fiscal-lines td, .fiscal-lines th { padding: 4px 5px !important; }
			.fiscal-lines .line-code, .fiscal-lines .line-fiscal {
				position: sticky; z-index: 1; background-color: var(--fg-color);
				box-shadow: inset 0 0 0 0.5px var(--border-color);
			}
			.fiscal-lines .line-code { inset-inline-start: -1px; }
			.fiscal-lines .line-fiscal { inset-inline-end: -1px; }
			.fiscal-lines .line-code::after, .fiscal-lines .line-fiscal::after {
				content: ""; position: absolute; inset-block: 0; width: 2px;
				background-color: var(--gray-500);
			}
			.fiscal-lines .line-code::after { inset-inline-end: 0; }
			.fiscal-lines .line-fiscal::after { inset-inline-start: 0; }
		</style>
		<div class="fiscal-lines"></div>`);
	const render = () => {
		const show_empty = $wrapper.find(".show-empty").prop("checked");
		const shown = lines.filter((line) => show_empty || !is_empty(line));
		$wrapper.find(".fiscal-lines").html(
			table(
				frm,
				__("Profit or Loss"),
				shown.filter((line) => line.section === "Profit or Loss"),
				FISCAL_COLUMNS
			) +
				table(
					frm,
					__("Financial Position"),
					shown.filter((line) => line.section === "Financial Position"),
					FISCAL_COLUMNS.slice(0, 1)
				)
		);
	};
	$wrapper.on("change", ".show-empty", render);
	$wrapper.on("click", "a[data-line]", (event) => {
		event.preventDefault();
		open_ledger(
			frm,
			lines.find((line) => line.name === event.currentTarget.dataset.line)
		);
	});
	render();
}

function table(frm, title, lines, columns) {
	const label = (fieldname) =>
		__(frappe.meta.get_label("PSAK ID Fiscal Reconciliation Line", fieldname));
	// The columns are wider than the form: the code and the result stay in view while the rest scrolls
	const stay = (fieldname) => (fieldname === "fiscal" ? "line-fiscal" : "");
	const header = columns
		.map(
			([fieldname, number]) =>
				`<th class="text-right ${stay(fieldname)}">${label(
					fieldname
				)}<div class="text-muted small">(${number})</div></th>`
		)
		.join("");
	const body = lines
		.map((line) => {
			if (line.line_type === "Heading") {
				return `<tr><td class="line-code"></td><td colspan="${
					columns.length + 1
				}"><b>${frappe.utils.escape_html(line.label_id)}</b></td></tr>`;
			}
			const total = line.line_type === "Subtotal";
			const cells = columns
				.map(
					([fieldname]) =>
						`<td class="text-right text-nowrap ${stay(fieldname)}">${cell(
							line,
							fieldname
						)}</td>`
				)
				.join("");
			const note =
				line.line_type === "Derived" || line.ledger_amount
					? `<div class="text-muted small">${derived_note(line)}</div>`
					: "";
			return `<tr class="${
				total ? "font-weight-bold" : ""
			}"><td class="line-code">${frappe.utils.escape_html(
				line.account_code
			)}</td><td>${frappe.utils.escape_html(line.label_id)}${note}</td>${cells}</tr>`;
		})
		.join("");
	return `<h5 class="mt-3">${title} (${frappe.utils.escape_html(frm.doc.currency)})</h5>
		<div class="table-responsive"><table class="table table-bordered table-sm" style="font-size: 11px">
			<thead><tr><th class="line-code">${__("Code")}</th><th style="min-width: 130px">${__(
		"Account Name"
	)}</th>${header}</tr></thead>
			<tbody>${body}</tbody>
		</table></div>`;
}

function derived_note(line) {
	if (line.line_type === "Derived") return __("From the inventory balance");
	return __("Worked back from {0} in the ledger and the inventory balances", [
		format_currency(line.ledger_amount, line.currency),
	]);
}

function cell(line, fieldname) {
	if (fieldname === "adjustment_codes") return frappe.utils.escape_html(line[fieldname] || "");
	const amount = flt(line[fieldname], 2);
	// The currency is named once above the table: its symbol in every cell would break the numbers
	const text =
		amount || line.line_type === "Subtotal"
			? format_number(amount, get_number_format(line.currency), 2)
			: "";
	if (fieldname !== "commercial" || !text || !accounts_of(line).length) return text;
	return `<a href="#" style="text-decoration: underline" data-line="${line.name}" title="${__(
		"Open the General Ledger"
	)}">${text}</a>`;
}

function accounts_of(line) {
	const accounts = line.accounts;
	return (typeof accounts === "string" ? JSON.parse(accounts || "[]") : accounts) || [];
}

async function open_ledger(frm, line) {
	const { message: year } = await frappe.db.get_value("Fiscal Year", frm.doc.tax_year, [
		"year_start_date",
		"year_end_date",
	]);
	frappe.set_route("query-report", "General Ledger", {
		company: frm.doc.company,
		from_date: year.year_start_date,
		to_date: year.year_end_date,
		account: accounts_of(line).map((row) => row.account),
	});
}

function correct(frm) {
	frappe.prompt(
		[
			{
				fieldname: "reason",
				label: __("Reason"),
				fieldtype: "Small Text",
				reqd: 1,
				description: __(
					"This version is cancelled and kept. A new version is created to correct, review and approve again."
				),
			},
		],
		({ reason }) =>
			call(frm, "correct_reconciliation", { reason }).then(({ message }) =>
				frappe.set_route("Form", frm.doctype, message)
			),
		__("Correct {0}", [frm.doc.name]),
		__("Correct")
	);
}
