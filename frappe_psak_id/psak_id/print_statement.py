# Copyright (c) 2026, Thinkspedia and contributors
# For license information, please see license.txt

"""What the PDF of a PSAK ID Financial Statement shows (FR-10, FR-30, Export Layout Standard).

The Print Format ``PSAK 118 Financial Statement`` renders the template
``templates/print_formats/psak_118_financial_statement.html`` from this context: each statement of
the package on its own pages, the statement of financial position first, then profit or loss and
other comprehensive income, then changes in equity, then cash flows, then the notes, with every
management-defined performance measure in one note (PSAK 118 paragraph 122). The PDF is bilingual by design, Indonesian with
English below, whatever the reader's interface language: the wording follows PSAK, so it is fixed
here instead of translated. Amounts are scaled to the statement's unit and rounded for display
only (BR-22).
"""

import io

import frappe
from frappe import _
from frappe.utils import add_years, flt, format_datetime, formatdate, get_fullname, getdate, now_datetime
from frappe.utils.pdf import get_pdf
from pypdf import PdfReader, PdfWriter

from frappe_psak_id.psak_id.cash_flow import CLOSING_LINE as CLOSING_CASH_LINE
from frappe_psak_id.psak_id.changes_in_equity import CLOSING_LINE as CLOSING_EQUITY_LINE
from frappe_psak_id.psak_id.doctype.psak_id_financial_statement.psak_id_financial_statement import (
	MPM_ADJUSTMENT,
	MPM_ADJUSTMENT_LINE,
	MPM_BASE,
	MPM_MEASURE,
	cash_flow_dates,
	statement_lines,
	strip_text,
)
from frappe_psak_id.psak_id.financial_position import (
	TOTAL_ASSETS_LINE,
	TOTAL_LIABILITIES_AND_EQUITY_LINE,
	prior_year_end,
)
from frappe_psak_id.psak_id.mpm import (
	ADDED,
	AFTER_TAX_SUBTOTALS,
	CHANGED,
	CUSTOM_RATE,
	STATUTORY_RATE,
	STOPPED,
)
from frappe_psak_id.psak_id.mpm import (
	DOCTYPE as MEASURE,
)
from frappe_psak_id.psak_id.report.psak_118_cash_flows.psak_118_cash_flows import (
	HEADING_LABELS as CASH_FLOW_HEADING_LABELS,
)
from frappe_psak_id.psak_id.report.psak_118_financial_position.psak_118_financial_position import (
	HEADING_LABELS,
)
from frappe_psak_id.psak_id.report.psak_118_profit_or_loss.psak_118_profit_or_loss import (
	CATEGORY_LABELS,
	OCI_HEADING,
	TOTAL_LINES,
	UNITS,
)
from frappe_psak_id.psak_id.report_lines import (
	CASH_FLOW,
	FINANCIAL_POSITION,
	OTHER_COMPREHENSIVE_INCOME,
	PROFIT_OR_LOSS,
)

DOCTYPE = "PSAK ID Financial Statement"
PRINT_FORMAT = "PSAK 118 Financial Statement"
# wkhtmltopdf fills in [page] and [topage] itself: Frappe renders with JavaScript off
PAGE_FOOTER = {
	"footer-right": "Halaman [page] dari [topage] / Page [page] of [topage]",
	"footer-font-name": "DejaVu Sans",
	"footer-font-size": "7",
	"footer-spacing": "8",
}
PRINT_EVERY_STATUS = {"allow_print_for_draft": 1, "allow_print_for_cancelled": 1}
# Stamped on the pages after rendering. wkhtmltopdf cannot leave its header off page 1 with
# JavaScript off, reloads a header page (and the site's stylesheet) for every page, and places a
# fixed element on one page only.
# Read by Frappe from the page's .print-format style, which overrides margins passed in options
OVERLAY_PAGE = (
	"<style>.print-format { margin-top: 0; margin-bottom: 0; margin-left: 0; margin-right: 0; "
	"page-size: A4; }</style>"
)
RUNNING_HEADER_HTML = """<div style="position: absolute; top: 12mm; left: 20mm; width: 170mm;
	font-family: 'DejaVu Sans', sans-serif; font-size: 9pt; border-bottom: 1px solid #000;
	padding-bottom: 1mm;"><b>{company}</b><br>Laporan Keuangan (lanjutan) /
	<i>Financial Statements (continued)</i></div>"""
WATERMARK_HTML = """<div style="position: absolute; top: 110mm; left: 0; width: 210mm; text-align: center;
	font-family: 'DejaVu Sans', sans-serif; font-size: {size}pt; font-weight: bold;
	color: rgba(190, 0, 0, 0.12); -webkit-transform: rotate(-35deg);">{text}</div>"""

MONTHS_ID = (
	"Januari",
	"Februari",
	"Maret",
	"April",
	"Mei",
	"Juni",
	"Juli",
	"Agustus",
	"September",
	"Oktober",
	"November",
	"Desember",
)
MONTHS_EN = (
	"January",
	"February",
	"March",
	"April",
	"May",
	"June",
	"July",
	"August",
	"September",
	"October",
	"November",
	"December",
)
FINANCIAL_POSITION_TITLE = ("Laporan Posisi Keuangan", "Statement of Financial Position")
PROFIT_OR_LOSS_TITLE = ("Laporan Laba Rugi", "Statement of Profit or Loss")
PROFIT_OR_LOSS_AND_OCI_TITLE = (
	"Laporan Laba Rugi dan Penghasilan Komprehensif Lain",
	"Statement of Profit or Loss and Other Comprehensive Income",
)
CASH_FLOW_TITLE = ("Laporan Arus Kas", "Statement of Cash Flows")
CHANGES_IN_EQUITY_TITLE = ("Laporan Perubahan Ekuitas", "Statement of Changes in Equity")
TOTAL_COLUMN = ("Jumlah", "Total")
MEASURES_TITLE = ("Ukuran Kinerja Tetapan Manajemen", "Management-defined Performance Measures")
# Required wherever a measure is disclosed (PSAK 118 paragraph 122), so no setting leaves it off
MEASURES_STATEMENT = (
	"Ukuran kinerja tetapan manajemen menyajikan pandangan manajemen mengenai aspek kinerja keuangan "
	"entitas secara keseluruhan dan belum tentu dapat dibandingkan dengan ukuran yang memiliki label atau "
	"deskripsi serupa yang disajikan oleh entitas lain.",
	"Management-defined performance measures provide management's view of an aspect of the financial "
	"performance of the entity as a whole and are not necessarily comparable with measures sharing similar "
	"labels or descriptions provided by other entities.",
)
TAX_EFFECT_LABEL = ("Efek pajak penghasilan", "Income tax effect")
ADJUSTMENTS_TAX_LABEL = (
	"Efek pajak penghasilan atas penyesuaian",
	"Income tax effect of the adjustments",
)
NO_TAX_REASONS = {
	"Final Tax": ("dikenai pajak penghasilan final", "subject to final income tax"),
	"Permanent Difference": ("beda tetap", "permanent difference"),
	"Unrecognised Deferred Tax": ("pajak tangguhan tidak diakui", "deferred tax not recognised"),
}
CHANGE_LABELS = {
	ADDED: ("Ditambahkan", "Added"),
	CHANGED: ("Diubah", "Changed"),
	STOPPED: ("Tidak lagi digunakan", "No longer used"),
}
# Above this many amount columns the matrix of changes in equity is set in a smaller type: the PDF
# is one portrait document, wkhtmltopdf cannot turn a single page to landscape
COMPACT_EQUITY_COLUMNS = 5
# Closing amounts of each statement, double underlined
FINANCIAL_POSITION_TOTALS = (TOTAL_ASSETS_LINE, TOTAL_LIABILITIES_AND_EQUITY_LINE)
# Who signs each step of the workflow, in the words of the Approval Sheet (BR-15)
APPROVAL_STEPS = (
	("prepared_by", "prepared_on", ("Disusun oleh", "Prepared by"), ("Akuntansi", "Accounting")),
	(
		"reviewed_by",
		"reviewed_on",
		("Direviu oleh", "Reviewed by"),
		("Kepala Akuntansi", "Head of Accounting"),
	),
	("approved_by", "approved_on", ("Disetujui oleh", "Approved by"), ("CFO", "CFO")),
)


@frappe.whitelist()
def download_pdf(name: str) -> None:
	"""The statement as a PDF: letter head on page 1, running header and page numbers on every
	page after it (Export Layout Standard)."""
	doc = frappe.get_doc(DOCTYPE, name)
	doc.check_permission("print")
	# Frappe renders the letter head into the print context; empty uses the default letter head
	letter_head = frappe.db.get_value("PSAK ID Company Policy", doc.company, "letter_head")
	# Every version prints, with its DRAFT or CANCELLED watermark, whatever Print Settings allow
	# for other documents. Frappe's print view reads these overrides from the request.
	frappe.local.form_dict.settings = PRINT_EVERY_STATUS
	html = frappe.get_print(DOCTYPE, name, print_format=PRINT_FORMAT, doc=doc, letterhead=letter_head)
	pages = PdfReader(io.BytesIO(get_pdf(html, dict(PAGE_FOOTER)))).pages

	watermark = _watermark(doc)
	watermark = (
		WATERMARK_HTML.format(size=90 if len(watermark) < 10 else 48, text=watermark) if watermark else ""
	)
	running_header = RUNNING_HEADER_HTML.format(company=frappe.utils.escape_html(doc.company))
	# Page 1 carries the letter head instead of the running header
	overlays = [_overlay(watermark) if watermark else None, _overlay(running_header + watermark)]

	writer = PdfWriter()
	for index, page in enumerate(pages):
		overlay = overlays[min(index, 1)]
		if overlay:
			# Over the content: wkhtmltopdf paints each page white, which would hide it underneath
			page.merge_page(PdfReader(io.BytesIO(overlay)).pages[0])
		writer.add_page(page)
	output = io.BytesIO()
	writer.write(output)

	frappe.local.response.filename = file_name(doc, "pdf")
	frappe.local.response.filecontent = output.getvalue()
	frappe.local.response.type = "pdf"


def file_name(doc, extension: str) -> str:
	"""``PSAK118_<company abbr>_<YYYY-MM>_<status>.<extension>``, the same for every export."""
	abbr = frappe.get_cached_value("Company", doc.company, "abbr")
	status = "Final" if doc.docstatus == 1 else ("Cancelled" if doc.docstatus == 2 else "Draft")
	return f"PSAK118_{abbr}_{getdate(doc.to_date).strftime('%Y-%m')}_{status}.{extension}"


def _overlay(html: str) -> bytes:
	return get_pdf(OVERLAY_PAGE + html)


def get_print_context(doc) -> frappe._dict:
	"""Everything the PDF prints, formatted: one section per page group, in the standard's order."""
	policy = (
		frappe.db.get_value(
			"PSAK ID Company Policy",
			doc.company,
			["show_category_headings"],
			as_dict=True,
		)
		or frappe._dict()
	)
	divisor = UNITS.get(doc.unit, 1)
	has_comparative = doc.comparative != "None"
	end = getdate(doc.to_date)

	show_headings = policy.show_category_headings
	has_oci = bool(statement_lines(doc, OTHER_COMPREHENSIVE_INCOME))

	return frappe._dict(
		company=doc.company,
		watermark=_watermark(doc),
		period=_period_phrase(end, doc.periodicity == "Annual"),
		unit=_unit_phrase(doc.unit, doc.currency),
		rounded=divisor != 1,
		columns=_columns(doc, has_comparative),
		restated_note=bool(doc.is_transition and has_comparative),
		position=_position(doc, divisor, has_comparative, show_headings),
		title=PROFIT_OR_LOSS_AND_OCI_TITLE if has_oci else PROFIT_OR_LOSS_TITLE,
		lines=_format_rows(profit_or_loss_rows(doc, show_headings), divisor, has_comparative),
		changes_in_equity=_changes_in_equity(doc, divisor, has_comparative),
		cash_flows=_cash_flows(doc, divisor, has_comparative, show_headings),
		natures=_natures(doc, divisor, has_comparative),
		measures=_measures(doc, divisor, has_comparative),
		transition=_transition(doc, divisor),
		other_items=_other_items(doc, divisor, has_comparative),
		equity_other_note=strip_text(doc.equity_other_note) and doc.equity_other_note,
		non_cash=_non_cash(doc, divisor),
		approvals=_approvals(doc),
		document=doc.name,
		version=_version(doc),
		printed_on=format_datetime(now_datetime(), "dd-MM-yyyy HH:mm"),
	)


def format_amount(value, divisor: int = 1) -> str:
	"""Indonesian number format: dot thousands, negatives in parentheses, zero as a dash."""
	amount = flt(flt(value) / divisor, 0)
	if not amount:
		return "-"
	text = f"{abs(amount):,.0f}".replace(",", ".")
	return f"({text})" if amount < 0 else text


def _watermark(doc) -> str | None:
	if doc.docstatus == 1:
		return None
	return "DIBATALKAN / CANCELLED" if doc.docstatus == 2 else "DRAFT"


def _period_phrase(end, annual: bool) -> tuple[str, str]:
	day_id = f"{end.day} {MONTHS_ID[end.month - 1]} {end.year}"
	day_en = f"{end.day} {MONTHS_EN[end.month - 1]} {end.year}"
	if annual:
		return f"Untuk tahun yang berakhir {day_id}", f"For the year ended {day_en}"
	return f"Untuk periode yang berakhir {day_id}", f"For the period ended {day_en}"


def _unit_phrase(unit: str, currency: str) -> tuple[str, str]:
	name = "Rupiah" if currency == "IDR" else currency
	if unit == "Thousands":
		return (
			f"Dinyatakan dalam ribuan {name}, kecuali dinyatakan lain",
			f"Expressed in thousands of {name}, unless otherwise stated",
		)
	if unit == "Millions":
		return (
			f"Dinyatakan dalam jutaan {name}, kecuali dinyatakan lain",
			f"Expressed in millions of {name}, unless otherwise stated",
		)
	return f"Dinyatakan dalam {name}", f"Expressed in {name}"


def _period_label(start, end) -> tuple[str, str]:
	if (start.month, end.month) == (1, 12):
		return str(end.year), str(end.year)
	if start.month == end.month:
		return f"{MONTHS_ID[end.month - 1]} {end.year}", f"{MONTHS_EN[end.month - 1]} {end.year}"
	return (
		f"{MONTHS_ID[start.month - 1]} \u2013 {MONTHS_ID[end.month - 1]} {end.year}",
		f"{MONTHS_EN[start.month - 1]} \u2013 {MONTHS_EN[end.month - 1]} {end.year}",
	)


def _columns(doc, has_comparative: bool) -> list[tuple[str, str]]:
	start, end = getdate(doc.from_date), getdate(doc.to_date)
	columns = [_period_label(start, end)]
	if has_comparative:
		label_id, label_en = _period_label(start.replace(year=start.year - 1), end.replace(year=end.year - 1))
		columns.append(_restated_label(doc, label_id, label_en))
	return columns


def _amounts(row, divisor: int, has_comparative: bool) -> list[str]:
	amounts = [format_amount(row.amount, divisor)]
	if has_comparative:
		amounts.append(format_amount(row.comparative_amount, divisor))
	return amounts


def financial_position_rows(doc, show_headings) -> list[frappe._dict]:
	"""The statement of financial position as presented: lines under a heading per category and
	classification when the policy shows headings. Empty for a statement saved before the package."""
	lines = statement_lines(doc, FINANCIAL_POSITION)
	classifications = line_classifications() if lines else {}
	return _presented_rows(
		_without_nil_lines(lines),
		show_headings,
		# Equity has no classification, stored empty
		lambda line: (line.category, classifications.get(line.report_line) or None),
		HEADING_LABELS,
		FINANCIAL_POSITION_TOTALS,
	)


def profit_or_loss_rows(doc, show_headings) -> list[frappe._dict]:
	"""The statement of profit or loss as presented, continued with other comprehensive income
	under its own heading when the statement has it (FR-24)."""
	rows = _presented_rows(
		statement_lines(doc, PROFIT_OR_LOSS),
		show_headings,
		lambda line: line.category,
		CATEGORY_LABELS,
		TOTAL_LINES,
	)
	oci_lines = statement_lines(doc, OTHER_COMPREHENSIVE_INCOME)
	if oci_lines:
		rows.append(_heading_row(OCI_HEADING))
		rows += _presented_rows(
			_without_nil_lines(oci_lines), show_headings, lambda line: None, {}, TOTAL_LINES
		)
	return rows


def cash_flow_rows(doc, show_headings) -> list[frappe._dict]:
	"""The statement of cash flows as presented, lines under a heading per activity when the policy
	shows headings. Empty for a monthly package or one saved before the statement of cash flows."""
	return _presented_rows(
		_without_nil_lines(statement_lines(doc, CASH_FLOW)),
		show_headings,
		lambda line: line.category,
		CASH_FLOW_HEADING_LABELS,
		(CLOSING_CASH_LINE,),
	)


def equity_matrix(doc, has_comparative: bool) -> frappe._dict | None:
	"""The statement of changes in equity as presented: one column per component of equity, and a
	block of lines per period, the comparative period first as listed companies present it. A line
	PSAK 118 does not require is left off when it is nil in every cell of both blocks. None for a
	monthly package or one saved before the statement of changes in equity."""
	if not doc.get("equity_lines"):
		return None
	components = list(dict.fromkeys(row.component for row in doc.equity_lines))
	cells = {(row.movement_line, row.component): row for row in doc.equity_lines}
	fields = ["comparative_amount", "amount"] if has_comparative else ["amount"]
	mandatory = set(frappe.get_all("PSAK ID Report Line", filters={"mandatory": 1}, pluck="name"))

	lines, seen = [], set()
	for row in doc.equity_lines:
		if row.movement_line in seen:
			continue
		seen.add(row.movement_line)
		values = {
			field: {
				component: flt(cells[(row.movement_line, component)].get(field)) for component in components
			}
			for field in fields
		}
		if row.movement_line not in mandatory and not any(
			flt(amount, 2) for amounts in values.values() for amount in amounts.values()
		):
			continue
		lines.append(
			frappe._dict(
				report_line=row.movement_line,
				label_id=row.label_id or row.label_en,
				label_en=row.label_en or row.label_id,
				line_type=row.line_type,
				total=row.movement_line == CLOSING_EQUITY_LINE,
				cells=values,
			)
		)

	start, end = cash_flow_dates(doc)
	periods = {"amount": _period_label(start, end)}
	if has_comparative:
		prior = _period_label(getdate(add_years(start, -1)), getdate(add_years(end, -1)))
		periods["comparative_amount"] = _restated_label(doc, *prior)
	return frappe._dict(
		components=[frappe._dict(code=code, labels=_component_labels(doc, code)) for code in components],
		blocks=[frappe._dict(field=field, period=periods[field]) for field in fields],
		lines=lines,
		period=_period_phrase(end, doc.periodicity == "Annual"),
	)


def _component_labels(doc, code: str) -> tuple[str, str]:
	"""The labels of an equity component as its line in the package's statement of financial
	position presents them, which a final statement keeps (BR-14)."""
	line = next((line for line in statement_lines(doc, FINANCIAL_POSITION) if line.report_line == code), None)
	if not line:
		line = frappe.db.get_value("PSAK ID Report Line", code, ["label_id", "label_en"], as_dict=True)
	if not line:
		return code, code
	return line.label_id or line.label_en, line.label_en or line.label_id


def _changes_in_equity(doc, divisor: int, has_comparative: bool) -> frappe._dict | None:
	matrix = equity_matrix(doc, has_comparative)
	if not matrix:
		return None
	codes = [component.code for component in matrix.components]
	blocks = []
	for block in matrix.blocks:
		rows = []
		for line in matrix.lines:
			values = line.cells[block.field]
			rows.append(
				frappe._dict(
					label_id=line.label_id,
					label_en=line.label_en,
					kind=line.line_type,
					total=line.total,
					amounts=[format_amount(values[code], divisor) for code in codes]
					+ [format_amount(sum(values.values()), divisor)],
				)
			)
		blocks.append(frappe._dict(period=block.period, rows=rows))
	return frappe._dict(
		period=matrix.period,
		columns=[component.labels for component in matrix.components] + [TOTAL_COLUMN],
		blocks=blocks,
		compact=len(codes) + 1 > COMPACT_EQUITY_COLUMNS,
	)


def _without_nil_lines(lines) -> list:
	"""The lines to present: a line or subtotal PSAK 118 does not require is left off when it is
	nil in every column. The statement of financial position and other comprehensive income list
	every minimum line item, most of them nil for a given company; the report still shows them."""
	if not lines:
		return lines
	mandatory = set(frappe.get_all("PSAK ID Report Line", filters={"mandatory": 1}, pluck="name"))
	return [
		line
		for line in lines
		if line.line_type == "Heading"
		or line.report_line in mandatory
		or flt(line.amount, 2)
		or flt(line.comparative_amount, 2)
	]


def line_classifications() -> dict:
	"""Current or non-current per financial position line, which the statement lines do not keep."""
	return dict(
		frappe.get_all(
			"PSAK ID Report Line",
			filters={"statement": FINANCIAL_POSITION},
			fields=["name", "classification"],
			as_list=True,
		)
	)


def _presented_rows(lines, show_headings, heading_key, heading_labels, totals) -> list[frappe._dict]:
	rows, heading = [], None
	for line in lines:
		key = heading_key(line)
		if show_headings and line.line_type == "Line" and key != heading and key in heading_labels:
			heading = key
			rows.append(_heading_row(heading_labels[key]))
		rows.append(
			frappe._dict(
				label_id=line.label_id or line.label_en,
				label_en=line.label_en or line.label_id,
				kind=line.line_type,
				indented=bool(show_headings and line.line_type == "Line"),
				total=line.report_line in totals,
				line=line,
			)
		)
	return rows


def _heading_row(labels) -> frappe._dict:
	return frappe._dict(label_id=labels[0], label_en=labels[1], kind="Heading", line=None)


def _format_rows(rows, divisor: int, has_comparative: bool) -> list[frappe._dict]:
	return [
		frappe._dict(
			row,
			note=(row.line.note_no or "") if row.line else "",
			amounts=[] if row.kind == "Heading" else _amounts(row.line, divisor, has_comparative),
		)
		for row in rows
	]


def _position(doc, divisor: int, has_comparative: bool, show_headings) -> frappe._dict | None:
	rows = financial_position_rows(doc, show_headings)
	if not rows:
		return None
	return frappe._dict(
		period=_as_at_phrase(getdate(doc.to_date)),
		columns=position_columns(doc, has_comparative),
		lines=_format_rows(rows, divisor, has_comparative),
	)


def position_columns(doc, has_comparative: bool) -> list[tuple[str, str]]:
	"""The reporting date and, as comparative, the end of the prior fiscal year."""
	end = getdate(doc.to_date)
	columns = [_date_label(end)]
	if has_comparative:
		label_id, label_en = _date_label(prior_year_end(doc.company, end))
		columns.append(_restated_label(doc, label_id, label_en))
	return columns


def _cash_flows(doc, divisor: int, has_comparative: bool, show_headings) -> frappe._dict | None:
	"""From the start of the fiscal year to the end date (BR-42), and the same period a year
	earlier as comparative."""
	rows = cash_flow_rows(doc, show_headings)
	if not rows:
		return None
	start, end = cash_flow_dates(doc)
	columns = [_period_label(start, end)]
	if has_comparative:
		prior = _period_label(getdate(add_years(start, -1)), getdate(add_years(end, -1)))
		columns.append(_restated_label(doc, *prior))
	return frappe._dict(
		period=_period_phrase(end, doc.periodicity == "Annual"),
		columns=columns,
		lines=_format_rows(rows, divisor, has_comparative),
	)


def _date_label(day) -> tuple[str, str]:
	return (
		f"{day.day} {MONTHS_ID[day.month - 1]} {day.year}",
		f"{day.day} {MONTHS_EN[day.month - 1]} {day.year}",
	)


def _as_at_phrase(day) -> tuple[str, str]:
	label_id, label_en = _date_label(day)
	return f"Pada {label_id}", f"As at {label_en}"


def _restated_label(doc, label_id: str, label_en: str) -> tuple[str, str]:
	if doc.comparative != "Restated Prior Year":
		return label_id, label_en
	# The asterisk points to the transition reconciliation, printed only in the first year
	mark = "*" if doc.is_transition else ""
	return f"{label_id} (Disajikan kembali{mark})", f"{label_en} (Restated{mark})"


def _natures(doc, divisor: int, has_comparative: bool) -> frappe._dict | None:
	"""Each nature with the function lines it is included in (BR-05, R-06)."""
	groups = {}
	for row in doc.nature_lines:
		group = groups.setdefault(
			row.expense_nature,
			frappe._dict(
				label_id=_(row.expense_nature, lang="id"),
				label_en=row.expense_nature,
				amount=0.0,
				comparative_amount=0.0,
				rows=[],
			),
		)
		group.amount += flt(row.amount)
		group.comparative_amount += flt(row.comparative_amount)
		group.rows.append(
			frappe._dict(
				label_id=row.label_id or row.label_en,
				label_en=row.label_en or row.label_id,
				amounts=_amounts(row, divisor, has_comparative),
			)
		)
	if not groups:
		return None
	total = frappe._dict(
		amount=sum(group.amount for group in groups.values()),
		comparative_amount=sum(group.comparative_amount for group in groups.values()),
	)
	for group in groups.values():
		group.amounts = _amounts(group, divisor, has_comparative)
	return frappe._dict(groups=list(groups.values()), total=_amounts(total, divisor, has_comparative))


def performance_measures(doc) -> list[frappe._dict]:
	"""The management-defined performance measures of the package, each with its base subtotal, its
	adjustments with the statement lines they come from, and the measure. The wording comes from the
	version the amounts were computed with, which is never edited once approved."""
	measures = []
	for row in doc.get("mpm_lines") or []:
		if not measures or measures[-1].name != row.mpm:
			definition = frappe.get_doc(MEASURE, row.mpm)
			measures.append(
				frappe._dict(
					name=row.mpm,
					labels=_row_labels(definition),
					purpose=definition.purpose,
					calculation=definition.calculation,
					after_tax=definition.base_subtotal in AFTER_TAX_SUBTOTALS,
					definitions={adjustment.idx: adjustment for adjustment in definition.adjustments},
					adjustments=[],
				)
			)
		measure = measures[-1]
		if row.line_type == MPM_BASE:
			measure.base = row
		elif row.line_type == MPM_ADJUSTMENT:
			definition = measure.definitions[row.adjustment]
			measure.adjustments.append(
				frappe._dict(
					row=row,
					labels=_row_labels(row),
					lines=[],
					explanation=definition.explanation,
					tax_basis=_tax_basis(definition, row.tax_rate),
				)
			)
		elif row.line_type == MPM_ADJUSTMENT_LINE:
			measure.adjustments[-1].lines.append(row)
		elif row.line_type == MPM_MEASURE:
			measure.total = row
	return measures


def measure_changes(doc) -> list[frappe._dict]:
	"""The measures added, changed or no longer used in the fiscal year (PSAK 118 paragraph 124)."""
	return [
		frappe._dict(
			date=formatdate(row.effective_date, "dd-MM-yyyy"),
			change=CHANGE_LABELS[row.change_type],
			labels=_row_labels(row),
			reason=row.reason,
			explanation=row.explanation,
		)
		for row in doc.get("mpm_changes") or []
	]


def measure_columns(columns) -> list[tuple[str, str]]:
	"""Each period, followed by its income tax effects."""
	tax_id, tax_en = TAX_EFFECT_LABEL
	return [
		column
		for label_id, label_en in columns
		for column in ((label_id, label_en), (f"{tax_id} {label_id}", f"{tax_en} {label_en}"))
	]


def _row_labels(row) -> tuple[str, str]:
	return row.label_id or row.label_en, row.label_en or row.label_id


def _tax_basis(definition, tax_rate) -> tuple[str, str]:
	"""How the income tax effect of an adjustment was determined (PSAK 118 paragraph 123(e))."""
	rate_en = f"{flt(tax_rate, 3):g}%"
	rate_id = rate_en.replace(".", ",")
	if definition.tax_treatment == STATUTORY_RATE:
		return f"Tarif pajak statutori {rate_id}", f"Statutory tax rate of {rate_en}"
	if definition.tax_treatment == CUSTOM_RATE:
		return (
			f"Tarif pajak yang berlaku atas transaksi, {rate_id}",
			f"Tax rate applicable to the transaction, {rate_en}",
		)
	reason_id, reason_en = NO_TAX_REASONS[definition.no_tax_reason]
	return f"Tanpa efek pajak: {reason_id}", f"No tax effect: {reason_en}"


def _measures(doc, divisor: int, has_comparative: bool) -> frappe._dict | None:
	measures, changes = performance_measures(doc), measure_changes(doc)
	if not measures and not changes:
		return None
	periods = [("amount", "tax_effect")]
	if has_comparative:
		periods.append(("comparative_amount", "comparative_tax_effect"))

	def table_row(labels, row, kind, with_tax=True, total=False):
		amounts = []
		for amount_field, tax_field in periods:
			amounts.append(format_amount(row.get(amount_field), divisor))
			amounts.append(format_amount(row.get(tax_field), divisor) if with_tax else "")
		return frappe._dict(label_id=labels[0], label_en=labels[1], kind=kind, total=total, amounts=amounts)

	for measure in measures:
		rows = [table_row(_row_labels(measure.base), measure.base, "Subtotal", with_tax=False)]
		for adjustment in measure.adjustments:
			rows.append(table_row(adjustment.labels, adjustment.row, "Heading"))
			rows += [table_row(_row_labels(line), line, "Line", with_tax=False) for line in adjustment.lines]
		if measure.after_tax:
			# In the amount columns the tax effects are one more term, so they add up to the measure
			effects = {amount: measure.total.get(tax) for amount, tax in periods}
			rows.append(table_row(ADJUSTMENTS_TAX_LABEL, effects, "Heading", with_tax=False))
		rows.append(table_row(measure.labels, measure.total, "Subtotal", total=True))
		measure.rows = rows
	return frappe._dict(
		statement=MEASURES_STATEMENT,
		columns=measure_columns(_columns(doc, has_comparative)),
		measures=measures,
		changes=changes,
	)


def _transition(doc, divisor: int) -> frappe._dict | None:
	"""The prior year from PSAK 201 lines to PSAK 118 lines (BR-11), first year only."""
	if not doc.is_transition:
		return None
	groups = {}
	for row in doc.transition_lines:
		group = groups.setdefault(row.psak201_line, frappe._dict(label=row.psak201_line, amount=0.0, rows=[]))
		group.amount += flt(row.amount)
		if row.report_line:
			group.rows.append(
				frappe._dict(
					label_id=row.label_id or row.label_en,
					label_en=row.label_en or row.label_id,
					amount=format_amount(row.amount, divisor),
				)
			)
	for group in groups.values():
		group.amount = format_amount(group.amount, divisor)
	start, end = getdate(doc.from_date), getdate(doc.to_date)
	return frappe._dict(
		column=_period_label(start.replace(year=start.year - 1), end.replace(year=end.year - 1)),
		groups=list(groups.values()),
		psak201=format_amount(doc.psak201_profit_or_loss, divisor),
		restated=format_amount(doc.restated_profit_or_loss, divisor),
	)


def _other_items(doc, divisor: int, has_comparative: bool) -> frappe._dict | None:
	if not strip_text(doc.other_items_note):
		return None
	rows = [
		frappe._dict(
			label_id=line.label_id or line.label_en,
			label_en=line.label_en or line.label_id,
			amounts=_amounts(line, divisor, has_comparative),
		)
		# The Other Items threshold (BR-06) applies to profit or loss
		for line in statement_lines(doc, PROFIT_OR_LOSS)
		if line.is_other_items
	]
	# Text Editor content is sanitised by Frappe when the statement is saved
	return frappe._dict(rows=rows, note=doc.other_items_note)


def _non_cash(doc, divisor: int) -> list[frappe._dict] | None:
	"""The investing and financing transactions left out of the cash flows (BR-35), each account of
	a voucher with its debit, or its credit in parentheses."""
	if not doc.non_cash_transactions:
		return None
	return [
		frappe._dict(
			date=formatdate(row.posting_date, "dd-MM-yyyy"),
			voucher=f"{row.voucher_type} {row.voucher_no}",
			account=row.account,
			amount=format_amount(row.amount, divisor),
		)
		for row in doc.non_cash_transactions
	]


def _approvals(doc) -> list[frappe._dict]:
	return [
		frappe._dict(
			step=step,
			function=function,
			name=get_fullname(doc.get(user_field)) if doc.get(user_field) else "",
			on=format_datetime(doc.get(time_field), "dd-MM-yyyy HH:mm") if doc.get(time_field) else "",
		)
		for user_field, time_field, step, function in APPROVAL_STEPS
	]


def _version(doc) -> int:
	"""1 for the first statement of the period, plus one for each reopening (BR-08)."""
	version, amended_from = 1, doc.amended_from
	while amended_from:
		version += 1
		amended_from = frappe.db.get_value(doc.doctype, amended_from, "amended_from")
	return version
