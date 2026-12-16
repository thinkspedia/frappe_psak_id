# Copyright (c) 2026, Thinkspedia and contributors
# For license information, please see license.txt

"""Excel and structured data exports of a PSAK ID Financial Statement (FR-10, FR-30, BR-14).

The Excel workbook follows the Export Layout Standard: one sheet per statement of the package, in
the order of the PDF, with the same title block and wording, amounts stored in full with the unit applied by the number format, and subtotals written as
formulas over the cells of the lines they add up, so the workbook still adds up when an auditor
changes a line. The structured data is one row per line of every statement with fixed English
column names: the contract later releases map to XBRL.
"""

import csv
import io

import frappe
from frappe.utils import flt, getdate, now_datetime
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.utils import get_column_letter

from frappe_psak_id.psak_id.mpm import PERFORMANCE_MEASURES
from frappe_psak_id.psak_id.print_statement import (
	ADJUSTMENTS_TAX_LABEL,
	CASH_FLOW_TITLE,
	CHANGES_IN_EQUITY_TITLE,
	DOCTYPE,
	FINANCIAL_POSITION_TITLE,
	MEASURES_TITLE,
	PROFIT_OR_LOSS_AND_OCI_TITLE,
	TOTAL_COLUMN,
	cash_flow_rows,
	equity_matrix,
	file_name,
	financial_position_rows,
	get_print_context,
	line_classifications,
	measure_changes,
	performance_measures,
	profit_or_loss_rows,
)
from frappe_psak_id.psak_id.report_lines import CHANGES_IN_EQUITY, PROFIT_OR_LOSS, parse_subtotal_formula

# Amounts are stored in full; thousands and millions are shown by scaling in the number format
NUMBER_FORMATS = {
	"Full": '#,##0;(#,##0);"-"',
	"Thousands": '#,##0,;(#,##0,);"-"',
	"Millions": '#,##0,,;(#,##0,,);"-"',
}
STRUCTURED_COLUMNS = (
	"line_code",
	"label_id",
	"label_en",
	"category",
	"line_type",
	"period_from",
	"period_to",
	"amount",
	"comparative_amount",
	"psak201_amount",
	"unit",
	"currency",
	"company",
	"statement_name",
	"status",
	# Last, so the columns of exports made before the package keep their place
	"statement",
	# The component of equity of a line of the statement of changes in equity
	"component",
	# The management-defined performance measure and the row of its adjustment, and the income tax
	# effects of the adjustment
	"measure",
	"adjustment",
	"tax_effect",
	"comparative_tax_effect",
)
LABEL_WIDTH, NOTE_WIDTH, AMOUNT_WIDTH = 48, 10, 18
A4 = 9  # openpyxl paper size code

BOLD = Font(bold=True)
ITALIC = Font(italic=True)
THIN = Side(style="thin")
TOP_LINE = Border(top=THIN)
TOTAL_LINES = Border(top=THIN, bottom=Side(style="double"))


@frappe.whitelist()
def export_excel(name: str) -> None:
	"""The statement as an Excel workbook: Financial Position, Profit or Loss (and other
	comprehensive income), Changes in Equity, Cash Flows, Expenses by Nature, the management-defined
	performance measures and Transition Reconciliation when the statement has them, and an Info
	sheet."""
	doc = _get_statement(name)
	context = get_print_context(doc)
	number_format = NUMBER_FORMATS.get(doc.unit, NUMBER_FORMATS["Full"])
	show_headings = frappe.db.get_value("PSAK ID Company Policy", doc.company, "show_category_headings")

	workbook = Workbook()
	sheet = workbook.active
	if context.position:
		_statement_sheet(
			sheet,
			doc,
			context,
			number_format,
			name="Posisi Keuangan",
			title=FINANCIAL_POSITION_TITLE,
			period=context.position.period,
			columns=context.position.columns,
			rows=financial_position_rows(doc, show_headings),
			classifications=line_classifications(),
		)
		sheet = workbook.create_sheet()
	_statement_sheet(
		sheet,
		doc,
		context,
		number_format,
		name="Laba Rugi dan PKL" if context.title == PROFIT_OR_LOSS_AND_OCI_TITLE else "Laba Rugi",
		title=context.title,
		period=context.period,
		columns=context.columns,
		rows=profit_or_loss_rows(doc, show_headings),
	)
	if context.changes_in_equity:
		_equity_sheet(workbook.create_sheet(), doc, context, number_format)
	if context.cash_flows:
		_statement_sheet(
			workbook.create_sheet(),
			doc,
			context,
			number_format,
			name="Arus Kas",
			title=CASH_FLOW_TITLE,
			period=context.cash_flows.period,
			columns=context.cash_flows.columns,
			rows=cash_flow_rows(doc, show_headings),
		)
	if doc.nature_lines:
		_nature_sheet(workbook.create_sheet(), doc, context, number_format)
	if context.measures:
		_measures_sheet(workbook.create_sheet(), doc, context, number_format)
	if doc.is_transition:
		_transition_sheet(workbook.create_sheet(), doc, context, number_format)
	_info_sheet(workbook.create_sheet(), doc, context)

	output = io.BytesIO()
	workbook.save(output)
	_respond(file_name(doc, "xlsx"), output.getvalue())


@frappe.whitelist()
def export_structured(name: str, fmt: str = "xlsx") -> None:
	"""One row per line of the statement, amounts in full (BR-14)."""
	if fmt not in ("xlsx", "csv"):
		frappe.throw(frappe._("Choose Excel or CSV."))
	doc = _get_statement(name)
	rows = [[row.get(column) for column in STRUCTURED_COLUMNS] for row in get_structured_rows(doc)]
	base = file_name(doc, fmt).rsplit(".", 1)[0]

	if fmt == "csv":
		output = io.StringIO()
		writer = csv.writer(output, lineterminator="\n")
		writer.writerow(STRUCTURED_COLUMNS)
		writer.writerows(rows)
		_respond(f"{base}_data.csv", output.getvalue().encode("utf-8"))
		return

	workbook = Workbook()
	sheet = workbook.active
	sheet.title = "Data"
	sheet.append(STRUCTURED_COLUMNS)
	for cell in sheet[1]:
		cell.font = BOLD
	for row in rows:
		sheet.append(row)
	sheet.freeze_panes = "A2"
	sheet.auto_filter.ref = f"A1:{get_column_letter(len(STRUCTURED_COLUMNS))}{len(rows) + 1}"
	output = io.BytesIO()
	workbook.save(output)
	_respond(f"{base}_data.xlsx", output.getvalue())


def get_structured_rows(doc) -> list[dict]:
	"""Every line with an amount, of every statement in the package, every cell of the statement of
	changes in equity and every row of the performance measures; the PSAK 201 amount only for profit or loss in the transition year, from
	the transition reconciliation."""
	psak201 = {}
	for row in doc.transition_lines if doc.is_transition else ():
		if row.report_line:
			psak201[row.report_line] = flt(psak201.get(row.report_line)) + flt(row.amount)
	has_comparative = doc.comparative != "None"
	common = {
		"period_from": str(getdate(doc.from_date)),
		"period_to": str(getdate(doc.to_date)),
		"unit": doc.unit,
		"currency": doc.currency,
		"company": doc.company,
		"statement_name": doc.name,
		"status": doc.workflow_state,
	}
	rows = [
		{
			**common,
			"line_code": line.report_line,
			"label_id": line.label_id or "",
			"label_en": line.label_en or "",
			"category": line.category or "",
			"line_type": line.line_type,
			"amount": flt(line.amount, 2),
			"comparative_amount": flt(line.comparative_amount, 2) if has_comparative else None,
			"psak201_amount": flt(psak201.get(line.report_line), 2)
			if doc.is_transition and (line.statement or PROFIT_OR_LOSS) == PROFIT_OR_LOSS
			else None,
			# Lines saved before the package existed are all profit or loss
			"statement": line.statement or PROFIT_OR_LOSS,
			"component": None,
		}
		for line in doc.lines
		if line.line_type != "Heading"
	]
	rows += [
		{
			**common,
			"line_code": row.movement_line,
			"label_id": row.label_id or "",
			"label_en": row.label_en or "",
			"category": "",
			"line_type": row.line_type,
			"amount": flt(row.amount, 2),
			"comparative_amount": flt(row.comparative_amount, 2) if has_comparative else None,
			"psak201_amount": None,
			"statement": CHANGES_IN_EQUITY,
			"component": row.component,
		}
		for row in doc.get("equity_lines") or []
	]
	return rows + [
		{
			**common,
			# The line of the statement a base subtotal or a part of an adjustment is; other rows have none
			"line_code": row.report_line or "",
			"label_id": row.label_id or "",
			"label_en": row.label_en or "",
			"category": "",
			"line_type": row.line_type,
			"amount": flt(row.amount, 2),
			"comparative_amount": flt(row.comparative_amount, 2) if has_comparative else None,
			"statement": PERFORMANCE_MEASURES,
			"measure": row.mpm,
			"adjustment": row.adjustment or None,
			"tax_effect": flt(row.tax_effect, 2),
			"comparative_tax_effect": flt(row.comparative_tax_effect, 2) if has_comparative else None,
		}
		for row in doc.get("mpm_lines") or []
	]


def subtotal_terms(
	lines: list, line_codes: set, formulas: dict, code: str, classifications: dict | None = None
) -> list[tuple[int, str]]:
	"""The lines of a sheet a subtotal adds up, with their signs.

	A subtotal left off the statement (hidden, BR-20) is replaced by its own terms, a category by
	its lines (of the classification it names, for assets and liabilities), and a line not on the
	sheet counts as zero.
	"""
	classifications = classifications or {}
	terms = []
	for term in parse_subtotal_formula(formulas[code]):
		if term.kind == "category":
			terms.extend(
				(term.sign, line.report_line)
				for line in lines
				if line.line_type == "Line"
				and line.category == term.ref
				and (not term.classification or classifications.get(line.report_line) == term.classification)
			)
		elif term.ref in line_codes:
			terms.append((term.sign, term.ref))
		elif formulas.get(term.ref):
			terms.extend(
				(term.sign * sign, ref)
				for sign, ref in subtotal_terms(lines, line_codes, formulas, term.ref, classifications)
			)
	return terms


def _get_statement(name: str):
	doc = frappe.get_doc(DOCTYPE, name)
	doc.check_permission("export")
	return doc


def _respond(filename: str, content: bytes) -> None:
	frappe.local.response.filename = filename
	frappe.local.response.filecontent = content
	frappe.local.response.type = "binary"


def _statement_sheet(
	sheet, doc, context, number_format, name, title, period, columns, rows, classifications=None
):
	"""One statement of the package; subtotals are formulas over the lines on the sheet."""
	sheet.title = name
	amount_fields = _amount_columns(doc)
	header = _title_block(sheet, context, title, 3 + len(amount_fields), period)
	_header_row(sheet, header, ("Pos", "Line item", "Catatan / Notes"), columns)
	_layout(sheet, header, [LABEL_WIDTH, LABEL_WIDTH, NOTE_WIDTH] + [AMOUNT_WIDTH] * len(amount_fields))

	formulas = dict(
		frappe.get_all(
			"PSAK ID Report Line",
			filters={"line_type": "Subtotal"},
			fields=["name", "subtotal_formula"],
			as_list=True,
		)
	)
	presented = [row for row in rows if row.kind != "Heading"]
	lines = [row.line for row in presented]
	line_codes = {line.report_line for line in lines}
	row_of = {}
	for row_number, row in enumerate(rows, start=header + 1):
		_labels(sheet, row_number, (row.label_id, row.label_en), indented=row.indented)
		if row.kind == "Heading":
			sheet.cell(row_number, 1).font = BOLD
			continue
		row_of[row.line.report_line] = row_number
		sheet.cell(row_number, 3, row.line.note_no or None)

	amounts = {field: {line.report_line: flt(line.get(field)) for line in lines} for field in amount_fields}
	for row in presented:
		line, row_number = row.line, row_of[row.line.report_line]
		terms = (
			subtotal_terms(lines, line_codes, formulas, line.report_line, classifications)
			if line.line_type == "Subtotal" and formulas.get(line.report_line)
			else None
		)
		for index, field in enumerate(amount_fields):
			cell = sheet.cell(row_number, 4 + index)
			cell.value = _formula_or_value(terms, flt(line.get(field)), amounts[field], row_of, 4 + index)
			cell.number_format = number_format
			if line.line_type == "Subtotal":
				cell.border = TOTAL_LINES if row.total else TOP_LINE
		if line.line_type == "Subtotal":
			for column in (1, 2):
				sheet.cell(row_number, column).font = Font(bold=True, italic=column == 2)

	_footnotes(sheet, context)


def _equity_sheet(sheet, doc, context, number_format):
	"""The statement of changes in equity: one column per component and a total, a block of rows per
	period with the comparative first. Subtotals are formulas over the lines of their block and the
	total of each row a sum over its components."""
	sheet.title = "Perubahan Ekuitas"
	matrix = equity_matrix(doc, doc.comparative != "None")
	components = [component.code for component in matrix.components]
	columns = [component.labels for component in matrix.components] + [TOTAL_COLUMN]
	header = _title_block(sheet, context, CHANGES_IN_EQUITY_TITLE, 2 + len(columns), matrix.period)
	_header_row(sheet, header, ("Pos", "Line item"), columns)
	_layout(sheet, header, [LABEL_WIDTH, LABEL_WIDTH] + [AMOUNT_WIDTH] * len(columns))
	if len(columns) > 5:
		sheet.page_setup.orientation = "landscape"

	formulas = dict(
		frappe.get_all(
			"PSAK ID Report Line",
			filters={"statement": CHANGES_IN_EQUITY, "line_type": "Subtotal"},
			fields=["name", "subtotal_formula"],
			as_list=True,
		)
	)
	line_codes = {line.report_line for line in matrix.lines}
	first, last = get_column_letter(3), get_column_letter(2 + len(components))
	row_number = header
	for block in matrix.blocks:
		row_number += 1
		_labels(sheet, row_number, block.period, bold=True)
		row_of = {line.report_line: row_number + index for index, line in enumerate(matrix.lines, 1)}
		for line in matrix.lines:
			row_number = row_of[line.report_line]
			_labels(sheet, row_number, (line.label_id, line.label_en), indented=True)
			terms = (
				subtotal_terms(matrix.lines, line_codes, formulas, line.report_line)
				if line.line_type == "Subtotal" and formulas.get(line.report_line)
				else None
			)
			values = line.cells[block.field]
			for index, component in enumerate(components):
				amounts = {other.report_line: other.cells[block.field][component] for other in matrix.lines}
				cell = sheet.cell(row_number, 3 + index)
				cell.value = _formula_or_value(terms, values[component], amounts, row_of, 3 + index)
			total = sheet.cell(
				row_number, 3 + len(components), f"=SUM({first}{row_number}:{last}{row_number})"
			)
			total.font = BOLD
			for column in range(3, 4 + len(components)):
				cell = sheet.cell(row_number, column)
				cell.number_format = number_format
				if line.line_type == "Subtotal":
					cell.border = TOTAL_LINES if line.total else TOP_LINE
			if line.line_type == "Subtotal":
				for column in (1, 2):
					sheet.cell(row_number, column).font = Font(bold=True, italic=column == 2)
		row_number += 1
	_footnotes(sheet, context)


def _footnotes(sheet, context):
	footnotes = []
	if context.restated_note:
		footnotes.append(
			(
				"* Disajikan kembali dengan pemetaan PSAK 118; lihat Rekonsiliasi Transisi.",
				"* Restated with the PSAK 118 mappings; see the Transition Reconciliation.",
			)
		)
	if context.rounded:
		footnotes.append(
			(
				"Selisih penjumlahan dapat timbul karena pembulatan.",
				"Totals may differ from the sum of their parts because of rounding.",
			)
		)
	row_number = sheet.max_row + 1
	# One language per row: a long note spills over the empty cells to its right
	for label_id, label_en in footnotes:
		sheet.cell(row_number + 1, 1, label_id)
		sheet.cell(row_number + 2, 1, label_en).font = ITALIC
		row_number += 2


def _nature_sheet(sheet, doc, context, number_format):
	sheet.title = "Beban per Sifat"
	columns = _amount_columns(doc)
	header = _title_block(
		sheet, context, ("Beban Operasi menurut Sifat", "Operating Expenses by Nature"), 2 + len(columns)
	)
	_header_row(sheet, header, ("Sifat / pos fungsi", "Nature / function line"), context.columns)
	_layout(sheet, header, [LABEL_WIDTH, LABEL_WIDTH] + [AMOUNT_WIDTH] * len(columns))

	group_rows, row_number = [], header
	for group in context.natures.groups:
		row_number += 1
		group_row = row_number
		group_rows.append(group_row)
		_labels(sheet, group_row, (group.label_id, group.label_en), bold=True)
		details = [row for row in doc.nature_lines if row.expense_nature == group.label_en]
		for row in details:
			row_number += 1
			_labels(
				sheet, row_number, (row.label_id or row.label_en, row.label_en or row.label_id), indented=True
			)
			for index, field in enumerate(columns):
				cell = sheet.cell(row_number, 3 + index, flt(row.get(field), 2))
				cell.number_format = number_format
		for index in range(len(columns)):
			letter = get_column_letter(3 + index)
			cell = sheet.cell(group_row, 3 + index, f"=SUM({letter}{group_row + 1}:{letter}{row_number})")
			cell.number_format = number_format
			cell.font = BOLD

	row_number += 1
	_labels(
		sheet,
		row_number,
		("Jumlah beban operasi menurut sifat", "Total operating expenses by nature"),
		bold=True,
	)
	for index in range(len(columns)):
		letter = get_column_letter(3 + index)
		cell = sheet.cell(row_number, 3 + index, "=" + "+".join(f"{letter}{row}" for row in group_rows))
		cell.number_format = number_format
		cell.font = BOLD
		cell.border = TOTAL_LINES


def _measures_sheet(sheet, doc, context, number_format):
	"""Every management-defined performance measure reconciled to its subtotal: an adjustment is the
	sum of the statement lines below it, and the measure adds up its base subtotal, its adjustments
	and, after tax, their tax effects."""
	sheet.title = "UKTM"
	periods = [("amount", "tax_effect"), ("comparative_amount", "comparative_tax_effect")]
	periods = periods[: len(_amount_columns(doc))]
	columns = context.measures.columns
	basis_column = 3 + len(columns)
	header = _title_block(sheet, context, MEASURES_TITLE, basis_column)
	_header_row(sheet, header, ("Ukuran / penyesuaian", "Measure / adjustment"), columns)
	basis = sheet.cell(header, basis_column, "Dasar efek pajak\nBasis of the tax effect")
	basis.font, basis.border = BOLD, Border(bottom=THIN)
	basis.alignment = Alignment(wrap_text=True, vertical="bottom", indent=1)
	_layout(sheet, header, [LABEL_WIDTH, LABEL_WIDTH] + [AMOUNT_WIDTH] * len(columns) + [LABEL_WIDTH])
	sheet.page_setup.orientation = "landscape"

	def write(row_number, index, value, border=None, bold=True):
		cell = sheet.cell(row_number, 3 + index, value)
		cell.number_format = number_format
		cell.font = Font(bold=bold)
		if border:
			cell.border = border

	row_number = header
	for measure in performance_measures(doc):
		row_number += 1
		base_row = row_number
		base = measure.base
		_labels(sheet, base_row, (base.label_id or base.label_en, base.label_en or base.label_id), bold=True)
		adjustment_rows = []
		for adjustment in measure.adjustments:
			row_number += 1
			adjustment_rows.append(row_number)
			_labels(sheet, row_number, adjustment.labels, bold=True)
			basis = sheet.cell(row_number, basis_column, " / ".join(adjustment.tax_basis))
			basis.alignment = Alignment(indent=1)
			for line in adjustment.lines:
				row_number += 1
				_labels(
					sheet,
					row_number,
					(line.label_id or line.label_en, line.label_en or line.label_id),
					indented=True,
				)
				for period, (amount_field, _tax_field) in enumerate(periods):
					write(row_number, 2 * period, flt(line.get(amount_field), 2), bold=False)
		tax_row = None
		if measure.after_tax:
			row_number += 1
			tax_row = row_number
			_labels(sheet, tax_row, ADJUSTMENTS_TAX_LABEL, bold=True)
		row_number += 1
		_labels(sheet, row_number, measure.labels, bold=True)

		for period, (amount_field, tax_field) in enumerate(periods):
			amount_column, tax_column = (get_column_letter(3 + 2 * period + offset) for offset in (0, 1))
			write(base_row, 2 * period, flt(base.get(amount_field), 2))
			for adjustment, adjustment_row in zip(measure.adjustments, adjustment_rows, strict=True):
				first, last = adjustment_row + 1, adjustment_row + len(adjustment.lines)
				parts = f"=SUM({amount_column}{first}:{amount_column}{last})" if adjustment.lines else 0
				write(adjustment_row, 2 * period, parts)
				write(adjustment_row, 2 * period + 1, flt(adjustment.row.get(tax_field), 2))
			effects = "=" + "+".join(f"{tax_column}{row}" for row in adjustment_rows)
			if tax_row:
				write(tax_row, 2 * period, effects)
			terms = [base_row, *adjustment_rows, *([tax_row] if tax_row else [])]
			write(
				row_number, 2 * period, "=" + "+".join(f"{amount_column}{row}" for row in terms), TOTAL_LINES
			)
			write(row_number, 2 * period + 1, effects, TOTAL_LINES)

		texts = [
			(("Alasan ukuran ini berguna", "Why the measure is useful"), measure.purpose),
			(("Cara penghitungan", "How the measure is calculated"), measure.calculation),
		] + [(adjustment.labels, adjustment.explanation) for adjustment in measure.adjustments]
		row_number = _text_rows(sheet, row_number, texts) + 1

	changes = [
		(
			change.labels,
			f"{' / '.join(change.change)}, {change.date}: {change.reason}\n{change.explanation}",
		)
		for change in measure_changes(doc)
	]
	if changes:
		row_number += 1
		_labels(
			sheet,
			row_number,
			("Perubahan ukuran pada tahun buku ini", "Changes to the measures in this fiscal year"),
			bold=True,
		)
		row_number = _text_rows(sheet, row_number, changes)
	for index, text in enumerate(context.measures.statement):
		cell = sheet.cell(row_number + 2 + index, 1, text)
		cell.font = Font(italic=bool(index))
	_footnotes(sheet, context)


def _text_rows(sheet, row_number, texts) -> int:
	"""A row per text a user wrote, with its labels; returns the last row used."""
	for labels, text in texts:
		if not text:
			continue
		row_number += 1
		_labels(sheet, row_number, labels, indented=True)
		# Text, also when it starts like a formula
		cell = sheet.cell(row_number, 3, text)
		cell.data_type = "s"
	return row_number


def _transition_sheet(sheet, doc, context, number_format):
	sheet.title = "Rekonsiliasi Transisi"
	title = (
		"Rekonsiliasi Transisi PSAK 201 ke PSAK 118",
		"Transition Reconciliation from PSAK 201 to PSAK 118",
	)
	header = _title_block(sheet, context, title, 3)
	_header_row(
		sheet,
		header,
		("Pos PSAK 201 / pos PSAK 118", "PSAK 201 line / PSAK 118 line"),
		[context.transition.column],
	)
	_layout(sheet, header, [LABEL_WIDTH, LABEL_WIDTH, AMOUNT_WIDTH])

	groups = {}
	for row in doc.transition_lines:
		groups.setdefault(row.psak201_line, []).append(row)
	group_rows, detail_rows, row_number = [], [], header
	for psak201_line, rows in groups.items():
		row_number += 1
		group_row = row_number
		group_rows.append(group_row)
		_labels(sheet, group_row, (psak201_line, None), bold=True)
		details = [row for row in rows if row.report_line]
		for row in details:
			row_number += 1
			detail_rows.append(row_number)
			_labels(
				sheet, row_number, (row.label_id or row.label_en, row.label_en or row.label_id), indented=True
			)
			sheet.cell(row_number, 3, flt(row.amount, 2)).number_format = number_format
		# An account without a mapping has no PSAK 118 line to list: its group shows the amount
		value = (
			f"=SUM(C{group_row + 1}:C{row_number})"
			if len(details) == len(rows)
			else flt(sum(flt(row.amount) for row in rows), 2)
		)
		cell = sheet.cell(group_row, 3, value)
		cell.number_format = number_format
		cell.font = BOLD

	totals = (
		(("Laba (rugi) menurut PSAK 201", "Profit (loss) under PSAK 201"), group_rows, TOP_LINE),
		(
			("Laba (rugi) disajikan kembali menurut PSAK 118", "Profit (loss) restated under PSAK 118"),
			detail_rows,
			TOTAL_LINES,
		),
	)
	for labels, rows, border in totals:
		row_number += 1
		_labels(sheet, row_number, labels, bold=True)
		cell = sheet.cell(row_number, 3, "=" + "+".join(f"C{row}" for row in rows) if rows else 0)
		cell.number_format = number_format
		cell.font = BOLD
		cell.border = border


def _info_sheet(sheet, doc, context):
	sheet.title = "Info"
	approvals = [
		(approval.step, " ".join(part for part in (approval.name, approval.on) if part))
		for approval in context.approvals
	]
	rows = [
		(("Perusahaan", "Company"), doc.company),
		(("Periode", "Period"), f"{getdate(doc.from_date)} - {getdate(doc.to_date)}"),
		(("Buku keuangan", "Finance book"), doc.finance_book or ""),
		(("Status", "Status"), doc.workflow_state),
		(("Dokumen", "Document"), doc.name),
		(("Versi", "Version"), context.version),
		*approvals,
		(("Waktu ekspor", "Exported on"), now_datetime().strftime("%Y-%m-%d %H:%M")),
	]
	for row_number, ((label_id, label_en), value) in enumerate(rows, start=1):
		sheet.cell(row_number, 1, label_id).font = BOLD
		sheet.cell(row_number, 2, label_en).font = ITALIC
		sheet.cell(row_number, 3, value)
	_layout(sheet, None, [24, 24, LABEL_WIDTH])


def _title_block(sheet, context, title, width, period=None) -> int:
	"""Company, title, period (or date), unit and status, each centred across the table; returns
	the row of the column headers."""
	period = period or context.period
	lines = [
		(context.company, BOLD),
		(title[0], BOLD),
		(title[1], Font(bold=True, italic=True)),
		(period[0], None),
		(period[1], ITALIC),
		(context.unit[0], None),
		(context.unit[1], ITALIC),
		("Tidak diaudit / Unaudited", ITALIC),
	]
	if context.watermark:
		lines.append((context.watermark, Font(bold=True, color="BE0000")))
	for row_number, (text, font) in enumerate(lines, start=1):
		sheet.cell(row_number, 1, text)
		if font:
			sheet.cell(row_number, 1).font = font
		# Centre across selection instead of merged cells, which break sorting and copying
		for column in range(1, width + 1):
			sheet.cell(row_number, column).alignment = Alignment(horizontal="centerContinuous")
	return len(lines) + 2


def _header_row(sheet, row_number, labels, columns):
	for column, label in enumerate(
		[*labels, *(f"{label_id}\n{label_en}" for label_id, label_en in columns)], 1
	):
		cell = sheet.cell(row_number, column, label)
		cell.font = BOLD
		cell.border = Border(bottom=THIN)
		cell.alignment = Alignment(
			wrap_text=True, vertical="bottom", horizontal="right" if column > len(labels) else None
		)


def _layout(sheet, header, widths):
	for column, width in enumerate(widths, 1):
		sheet.column_dimensions[get_column_letter(column)].width = width
	sheet.page_setup.paperSize = A4
	sheet.page_setup.orientation = "portrait"
	sheet.page_setup.fitToWidth = 1
	sheet.page_setup.fitToHeight = 0
	sheet.sheet_properties.pageSetUpPr.fitToPage = True
	sheet.oddFooter.right.text = "Halaman &P dari &N / Page &P of &N"
	if header:
		sheet.freeze_panes = sheet.cell(header + 1, 1)
		sheet.print_title_rows = f"{header}:{header}"


def _labels(sheet, row_number, labels, indented=False, bold=False):
	label_id, label_en = labels
	cell = sheet.cell(row_number, 1, label_id)
	cell.font = Font(bold=bold)
	if indented:
		cell.alignment = Alignment(indent=1)
	if label_en:
		cell = sheet.cell(row_number, 2, label_en)
		cell.font = Font(bold=bold, italic=True)
		if indented:
			cell.alignment = Alignment(indent=1)


def _amount_columns(doc) -> list[str]:
	return ["amount", "comparative_amount"] if doc.comparative != "None" else ["amount"]


def _formula_or_value(terms, amount: float, amounts: dict, row_of: dict, column: int):
	"""A formula over the cells of the subtotal's lines, or the stored amount when there is no
	formula or it does not give the stored amount (the report line's formula changed after the
	statement was computed)."""
	if terms is None:
		return flt(amount, 2)
	if flt(sum(sign * amounts.get(code, 0.0) for sign, code in terms) - amount, 2):
		return flt(amount, 2)
	if not terms:
		return 0
	letter = get_column_letter(column)
	formula = "".join(f"{'+' if sign > 0 else '-'}{letter}{row_of[code]}" for sign, code in terms)
	return "=" + formula.removeprefix("+")
