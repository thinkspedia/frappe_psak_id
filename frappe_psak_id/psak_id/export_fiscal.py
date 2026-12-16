# Copyright (c) 2026, Thinkspedia and contributors
# For license information, please see license.txt

"""Excel workbook of a PSAK ID Fiscal Reconciliation (FR-39).

Coretax takes no import of Attachment 1, so the workbook is what someone types from: the lines and
the numbered columns are in the order of the form, in Indonesian like the form. The amounts are
formulas over the accounts and the adjustments on the other sheets, so a tax consultant can follow
each one, and see what changes when an adjustment does.

Every formula is checked against the amount in the document first. When they differ, because a
line of the form was changed after the document was calculated, the cell holds the amount.
"""

import io

import frappe
from frappe.utils import cint, flt, format_datetime, now_datetime
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border

from frappe_psak_id.psak_id.export_statement import (
	BOLD,
	ITALIC,
	NUMBER_FORMATS,
	THIN,
	TOP_LINE,
	TOTAL_LINES,
	_layout,
	_respond,
)
from frappe_psak_id.psak_id.fiscal import (
	FINAL_TAX,
	NEGATIVE,
	NOT_TAXABLE,
	POSITIVE,
	PROFIT_BEFORE_TAX,
	PURCHASES,
	RETAINED_EARNINGS,
	TOTAL_ASSETS,
	TOTAL_LIABILITIES_AND_EQUITY,
)
from frappe_psak_id.psak_id.fiscal_accounts import PROFIT_OR_LOSS, parse_derived, parse_formula
from frappe_psak_id.psak_id.fiscal_adjustments import adjustment_codes

DOCTYPE = "PSAK ID Fiscal Reconciliation"
FORM, ADJUSTMENTS, ACCOUNTS, CHECKS, INFO = (
	"Lampiran 1",
	"Penyesuaian",
	"Pemetaan Akun",
	"Kecocokan",
	"Info",
)
AMOUNT_FORMAT = NUMBER_FORMATS["Full"]

# Names of the sectors and columns as on the form
SECTOR_NAMES = {"1A": "UMUM", "1B": "MANUFAKTUR", "1C": "DAGANG", "1D": "JASA", "1H": "PROPERTI"}
COLUMNS = (
	"KODE AKUN",
	"NAMA AKUN",
	"NILAI (KOMERSIAL)",
	"TIDAK TERMASUK OBJEK PAJAK",
	"DIKENAKAN PPh BERSIFAT FINAL",
	"OBJEK PAJAK TIDAK FINAL",
	"PENYESUAIAN FISKAL POSITIF",
	"PENYESUAIAN FISKAL NEGATIF",
	"KODE PENYESUAIAN FISKAL",
	"NILAI FISKAL SEBELUM FASILITAS PERPAJAKAN",
)
# Field of each column with an amount; the letter on the sheet is the number on the form
FIELDS = {
	"commercial": "C",
	"not_taxable": "D",
	"final_tax": "E",
	"taxable": "F",
	"positive": "G",
	"negative": "H",
	"fiscal": "J",
}
ADJUSTMENT_FIELDS = {
	"not_taxable": NOT_TAXABLE,
	"final_tax": FINAL_TAX,
	"positive": POSITIVE,
	"negative": NEGATIVE,
}
# The types on the sheet, which the formulas of the form look for
TYPE_LABELS = {
	NOT_TAXABLE: "Tidak termasuk objek pajak",
	FINAL_TAX: "PPh final",
	POSITIVE: "Positif",
	NEGATIVE: "Negatif",
}
DIFFERENCE_LABELS = {"Permanent": "Tetap", "Temporary": "Temporer"}
STATUS_LABELS = {0: "DRAF, belum disetujui", 1: "Disetujui", 2: "Dibatalkan, diganti versi berikutnya"}
CORETAX_NOTE = (
	"Coretax tidak menyediakan impor untuk Lampiran 1. Ketik angkanya menurut kode akun, lalu cocokkan "
	"nilai baris 4800 dan total posisi keuangan dengan lembar ini."
)
HEADER_ROW = 4  # of the two supporting sheets


@frappe.whitelist()
def export_excel(name: str) -> None:
	"""The reconciliation as an Excel workbook: Attachment 1, the adjustments, the accounts of each
	line, and the checks against ERPNext."""
	doc = frappe.get_doc(DOCTYPE, name)
	doc.check_permission("export")
	output = io.BytesIO()
	build_workbook(doc).save(output)
	_respond(f"{doc.name}_{('Draft', 'Approved', 'Cancelled')[doc.docstatus]}.xlsx", output.getvalue())


def build_workbook(doc) -> Workbook:
	workbook = Workbook()
	form = workbook.active
	last_adjustment = _adjustments_sheet(workbook.create_sheet(ADJUSTMENTS), doc)
	last_account = _accounts_sheet(workbook.create_sheet(ACCOUNTS), doc)
	row_of = _form_sheet(form, doc, last_adjustment, last_account)
	_checks_sheet(workbook.create_sheet(CHECKS), doc, row_of)
	_info_sheet(workbook.create_sheet(INFO), doc)
	return workbook


def _form_sheet(sheet, doc, last_adjustment: int, last_account: int) -> dict:
	"""Attachment 1; returns the row of each account code."""
	sheet.title = FORM
	title = (
		(f"LAMPIRAN {doc.sector} - REKONSILIASI LAPORAN KEUANGAN ({SECTOR_NAMES[doc.sector]})", BOLD),
		(doc.company, BOLD),
		(f"NPWP: {frappe.get_cached_value('Company', doc.company, 'tax_id') or '-'}", None),
		(f"Tahun Pajak: {doc.tax_year}", None),
		(f"Dalam {doc.currency}. Status: {STATUS_LABELS[doc.docstatus]}", ITALIC),
		(CORETAX_NOTE, ITALIC),
	)
	for row_number, (text, font) in enumerate(title, start=1):
		_text(sheet, row_number, 1, text, font)

	sections = {
		section: [line for line in doc.lines if (line.section == PROFIT_OR_LOSS) == section]
		for section in (True, False)
	}
	first_header = len(title) + 2
	# Rows first: lines of one part refer to lines of the other
	row_of, number = {}, first_header + 2
	second_header = None
	for is_profit_or_loss, lines in sections.items():
		if not is_profit_or_loss:
			second_header = number + 1
			number = second_header + 2
		for line in lines:
			number += 1
			row_of[line.account_code] = number

	_form_header(sheet, first_header, "A. LAPORAN LABA RUGI", len(COLUMNS))
	_form_header(sheet, second_header, "B. LAPORAN POSISI KEUANGAN", 3)
	cells = _FormCells(doc, row_of, last_adjustment, last_account)
	for line in doc.lines:
		row_number = row_of[line.account_code]
		is_subtotal = line.line_type == "Subtotal"
		font = BOLD if line.line_type in ("Heading", "Subtotal") else None
		# Headings have a code of our own, which the form does not print
		_text(sheet, row_number, 1, None if line.line_type == "Heading" else line.account_code, font)
		_text(sheet, row_number, 2, line.label_id, font).alignment = Alignment(
			wrap_text=True, vertical="top", indent=0 if font else 1
		)
		if line.line_type == "Heading":
			continue
		for fieldname, letter in FIELDS.items():
			if line.section != PROFIT_OR_LOSS and fieldname != "commercial":
				continue
			cell = sheet[f"{letter}{row_number}"]
			cell.value = cells.value(line, fieldname)
			cell.number_format = AMOUNT_FORMAT
			cell.alignment = Alignment(vertical="top")
			if is_subtotal:
				cell.font = BOLD
				cell.border = TOTAL_LINES if line.account_code == PROFIT_BEFORE_TAX else TOP_LINE
		if line.section == PROFIT_OR_LOSS and not is_subtotal:
			_text(sheet, row_number, 9, line.adjustment_codes or None).alignment = Alignment(
				wrap_text=True, horizontal="center", vertical="top"
			)

	_layout(sheet, first_header + 2, [9, 46, 18, 16, 16, 18, 16, 16, 16, 20])
	sheet.print_title_rows = f"{first_header + 1}:{first_header + 2}"
	sheet.page_setup.orientation = "landscape"
	return row_of


def _form_header(sheet, row_number: int, title: str, columns: int):
	_text(sheet, row_number, 1, title, BOLD)
	for column, label in enumerate(COLUMNS[:columns], start=1):
		for offset, text in ((1, label), (2, f"({column})")):
			cell = _text(sheet, row_number + offset, column, text, BOLD if offset == 1 else ITALIC)
			cell.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
			if offset == 2:
				cell.border = Border(bottom=THIN)
	if columns == len(COLUMNS):
		_text(sheet, row_number + 2, 6, "(6) = (3)-(4)-(5)", ITALIC)
	sheet.row_dimensions[row_number + 1].height = 48


class _FormCells:
	"""The formula of each amount on the form, or the amount itself when the formula would not give
	what the document says."""

	def __init__(self, doc, row_of: dict, last_adjustment: int, last_account: int):
		self.sector = doc.sector
		self.row_of = row_of
		self.lines = {line.account_code: line for line in doc.lines}
		self.adjustments = doc.adjustments
		self.master = {
			row.account_code: row
			for row in frappe.get_all(
				"PSAK ID Fiscal Account",
				filters={"sector": doc.sector},
				fields=["account_code", "nature", "is_contra", "formula"],
			)
		}
		self.account_amounts = _account_amounts(doc)
		self.last_adjustment = last_adjustment
		self.last_account = last_account

	def value(self, line, fieldname: str):
		amount = flt(line.get(fieldname), 2)
		formula, result = self._formula(line, fieldname)
		if not formula or flt(result - amount, 2):
			return amount
		return "=" + formula.removeprefix("+")

	def _formula(self, line, fieldname: str) -> tuple[str | None, float]:
		if line.line_type == "Subtotal":
			return self._subtotal(line, fieldname)
		if fieldname == "commercial":
			return self._commercial(line)
		if fieldname in ADJUSTMENT_FIELDS:
			return self._adjustment(line, fieldname)
		if fieldname == "taxable":
			return self._combine(line, (("+", "commercial"), ("-", "not_taxable"), ("-", "final_tax")))
		master = self.master.get(line.account_code)
		if not master:
			return None, 0.0
		# BR-51: a positive adjustment raises an income line and lowers an expense line
		raises = (master.nature == "Income") != bool(master.is_contra)
		plus, minus = ("+", "-") if raises else ("-", "+")
		return self._combine(line, (("+", "taxable"), (plus, "positive"), (minus, "negative")))

	def _combine(self, line, parts) -> tuple[str, float]:
		row = self.row_of[line.account_code]
		formula = "".join(f"{sign}{FIELDS[fieldname]}{row}" for sign, fieldname in parts)
		return formula, sum((1 if sign == "+" else -1) * flt(line.get(name)) for sign, name in parts)

	def _subtotal(self, line, fieldname: str) -> tuple[str | None, float]:
		master = self.master.get(line.account_code)
		if not master:
			return None, 0.0
		letter, formula, result = FIELDS[fieldname], "", 0.0
		for term in parse_formula(master.formula):
			part = self.lines.get(term.ref)
			if not part:
				return None, 0.0
			# Adjustments add up whatever the sign of the line, as in fiscal.reconcile
			sign = 1 if fieldname in ("positive", "negative") else term.sign
			formula += f"{'+' if sign > 0 else '-'}{letter}{self.row_of[term.ref]}"
			result += sign * flt(part.get(fieldname))
		return formula, result

	def _commercial(self, line) -> tuple[str | None, float]:
		if line.line_type == "Derived":
			return self._derived(line)
		row = self.row_of[line.account_code]
		formula = (
			f"SUMIFS('{ACCOUNTS}'!$D${HEADER_ROW + 1}:$D${self.last_account},"
			f"'{ACCOUNTS}'!$A${HEADER_ROW + 1}:$A${self.last_account},$A{row})"
		)
		result = self.account_amounts.get(line.account_code, 0.0)
		if line.account_code == PURCHASES.get(self.sector):
			# Purchases are the cost in the ledger less what the inventory lines add to it (BR-52)
			for other in self.lines.values():
				if other.line_type == "Derived":
					sign = 1 if other.is_contra else -1
					formula += f"{'+' if sign > 0 else '-'}C{self.row_of[other.account_code]}"
					result += sign * flt(other.commercial)
		return formula, result

	def _derived(self, line) -> tuple[str | None, float]:
		master = self.master.get(line.account_code)
		moment, code = parse_derived(master.formula) if master else (None, None)
		# Opening inventory is last year's balance, which is on no other line of the form
		if moment != "CLOSING" or code not in self.lines:
			return None, 0.0
		return f"C{self.row_of[code]}", flt(self.lines[code].commercial)

	def _adjustment(self, line, fieldname: str) -> tuple[str, float]:
		adjustment_type = ADJUSTMENT_FIELDS[fieldname]
		first, last = HEADER_ROW + 1, self.last_adjustment
		formula = (
			f"SUMIFS('{ADJUSTMENTS}'!$F${first}:$F${last},'{ADJUSTMENTS}'!$A${first}:$A${last},"
			f"$A{self.row_of[line.account_code]},'{ADJUSTMENTS}'!$C${first}:$C${last},"
			f'"{TYPE_LABELS[adjustment_type]}")'
		)
		return formula, sum(
			flt(row.amount)
			for row in self.adjustments
			if row.fiscal_account == line.fiscal_account and row.adjustment_type == adjustment_type
		)


def _adjustments_sheet(sheet, doc) -> int:
	"""The adjustments; returns the last row the form adds up, an empty one when there are none."""
	_text(sheet, 1, 1, "PENYESUAIAN FISKAL", BOLD)
	_text(sheet, 2, 1, "Kolom (4), (5), (7), dan (8) di Lampiran 1 menjumlahkan lembar ini.", ITALIC)
	_table_header(
		sheet,
		("Kode akun", "Nama akun", "Jenis", "Kode", "Uraian kode", "Jumlah", "Sifat beda", "Penjelasan"),
	)
	lines = {line.fiscal_account: line for line in doc.lines}
	codes = adjustment_codes()
	row_number = HEADER_ROW
	for row_number, row in enumerate(doc.adjustments, start=HEADER_ROW + 1):
		line = lines[row.fiscal_account]
		for column, value in enumerate(
			(
				line.account_code,
				line.label_id,
				TYPE_LABELS[row.adjustment_type],
				row.adjustment_code,
				codes.get(row.adjustment_code),
				flt(row.amount, 2),
				DIFFERENCE_LABELS.get(row.difference_type),
				row.explanation,
			),
			start=1,
		):
			if column == 6:
				sheet.cell(row_number, column, value).number_format = AMOUNT_FORMAT
			else:
				_text(sheet, row_number, column, value)
			sheet.cell(row_number, column).alignment = Alignment(
				wrap_text=True, vertical="top", indent=1 if column == 7 else 0
			)
	_layout(sheet, HEADER_ROW, [11, 36, 24, 9, 40, 18, 12, 60])
	sheet.page_setup.orientation = "landscape"
	return max(row_number, HEADER_ROW + 1)


def _accounts_sheet(sheet, doc) -> int:
	"""The accounts behind each line; returns the last row the form adds up."""
	_text(sheet, 1, 1, "PEMETAAN AKUN", BOLD)
	_text(
		sheet,
		2,
		1,
		"Akun ERPNext di balik setiap baris Lampiran 1. Jumlahnya bertanda seperti di formulir.",
		ITALIC,
	)
	_table_header(sheet, ("Kode akun", "Nama akun Lampiran 1", "Akun ERPNext", "Jumlah"))
	row_number = HEADER_ROW
	amounts = _account_amounts(doc)
	for line in doc.lines:
		rows = [(row["account"], row["amount"]) for row in _accounts(line)]
		if line.account_code == RETAINED_EARNINGS:
			rest = flt(amounts[line.account_code] - sum(amount for _account, amount in rows), 2)
			if rest:
				rows.append(("Laba (rugi) yang belum ditutup ke ekuitas, termasuk tahun ini", rest))
		for account, amount in rows:
			row_number += 1
			_account_row(sheet, row_number, line.account_code, line.label_id, account, amount)
	last = max(row_number, HEADER_ROW + 1)

	outside = frappe.parse_json(doc.outside_accounts or "[]")
	if outside:
		row_number = last + 2
		_text(sheet, row_number, 1, "Di luar Lampiran 1 (PPh badan)", BOLD)
		for row in outside:
			row_number += 1
			_account_row(sheet, row_number, None, None, row["account"], row["amount"])
	_layout(sheet, HEADER_ROW, [11, 44, 60, 20])
	return last


def _account_row(sheet, row_number: int, code, label, account: str, amount: float):
	for column, value in enumerate((code, label, account), start=1):
		_text(sheet, row_number, column, value)
	sheet.cell(row_number, 4, flt(amount, 2)).number_format = AMOUNT_FORMAT


def _accounts(line) -> list[dict]:
	return frappe.parse_json(line.accounts or "[]")


def _account_amounts(doc) -> dict:
	"""What the accounts sheet adds up to for each line. Retained earnings also hold profit that is in
	no equity account yet, so there it is the amount of the line."""
	amounts = {line.account_code: flt(sum(row["amount"] for row in _accounts(line)), 2) for line in doc.lines}
	for line in doc.lines:
		if line.account_code == RETAINED_EARNINGS:
			amounts[line.account_code] = flt(line.commercial, 2)
	return amounts


def _checks_sheet(sheet, doc, row_of: dict):
	_text(sheet, 1, 1, "KECOCOKAN", BOLD)
	_text(sheet, 2, 1, "Setiap selisih harus nol sebelum angka diketik ke Coretax.", ITALIC)

	def form(column: str, code: str) -> str:
		return f"='{FORM}'!{column}{row_of[code]}"

	net = PROFIT_BEFORE_TAX
	blocks = (
		(
			"Laba rugi",
			(
				("Laba (rugi) sebelum pajak, baris 4800 kolom (3)", form("C", net)),
				("PPh badan di luar Lampiran 1", flt(doc.outside_profit, 2)),
				("Laba (rugi) bersih menurut Profit and Loss ERPNext", flt(doc.net_profit, 2)),
			),
			("+", "+", "-"),
		),
		(
			"Posisi keuangan",
			(
				(f"Total aset, baris {TOTAL_ASSETS}", form("C", TOTAL_ASSETS)),
				(
					f"Total liabilitas dan ekuitas, baris {TOTAL_LIABILITIES_AND_EQUITY}",
					form("C", TOTAL_LIABILITIES_AND_EQUITY),
				),
			),
			("+", "-"),
		),
		(
			"Dari laba komersial ke penghasilan neto fiskal, baris 4800",
			(
				("Nilai komersial, kolom (3)", form("C", net)),
				("Tidak termasuk objek pajak, kolom (4)", form("D", net)),
				("Dikenakan PPh bersifat final, kolom (5)", form("E", net)),
				("Penyesuaian fiskal positif, kolom (7)", form("G", net)),
				("Penyesuaian fiskal negatif, kolom (8)", form("H", net)),
				("Nilai fiskal, kolom (10)", form("J", net)),
			),
			("+", "-", "-", "+", "-", "-"),
		),
	)
	row_number = 3
	for title, rows, signs in blocks:
		row_number += 1
		_text(sheet, row_number, 1, title, BOLD)
		first = row_number + 1
		for label, value in rows:
			row_number += 1
			_text(sheet, row_number, 1, label)
			sheet.cell(row_number, 2, value).number_format = AMOUNT_FORMAT
		row_number += 1
		_text(sheet, row_number, 1, "Selisih", BOLD)
		formula = "".join(f"{sign}B{first + index}" for index, sign in enumerate(signs))
		_total(sheet, row_number, "=" + formula.removeprefix("+"))
		if title == "Posisi keuangan":
			row_number += 1
			_text(sheet, row_number, 1, "Selisih ke Balance Sheet ERPNext, dihitung sistem", BOLD)
			_total(sheet, row_number, flt(doc.bs_difference, 2))
		row_number += 1

	for title, text in (
		("Belum beres", doc.check_messages),
		("Perlu diperiksa", doc.warnings),
		("Perubahan buku besar setelah laporan keuangan final", doc.ledger_changes),
		("Penjelasan perubahan", doc.ledger_change_note),
	):
		if not text:
			continue
		row_number += 1
		_text(sheet, row_number, 1, title, BOLD)
		for part in text.split("\n"):
			row_number += 1
			_text(sheet, row_number, 1, part).alignment = Alignment(wrap_text=True, vertical="top")
		row_number += 1
	_layout(sheet, None, [70, 22])


def _total(sheet, row_number: int, value):
	cell = sheet.cell(row_number, 2, value)
	cell.number_format = AMOUNT_FORMAT
	cell.font = BOLD
	cell.border = TOP_LINE


def _info_sheet(sheet, doc):
	def step(user, on):
		if not user:
			return None
		return f"{frappe.db.get_value('User', user, 'full_name') or user}, {format_datetime(on, 'dd-MM-yyyy HH:mm')}"

	for row_number, (label, value) in enumerate(
		(
			("Perusahaan", doc.company),
			("Tahun pajak", doc.tax_year),
			("Sektor Lampiran 1", f"{doc.sector} ({SECTOR_NAMES[doc.sector]})"),
			("Dokumen", doc.name),
			("Status", STATUS_LABELS[doc.docstatus]),
			("Perbaikan ke-", str(cint(doc.revision_no))),
			("Alasan perbaikan", doc.correction_reason),
			("Laporan keuangan", doc.financial_statement),
			("Disusun", step(doc.prepared_by, doc.prepared_on)),
			("Direview", step(doc.reviewed_by, doc.reviewed_on)),
			("Disetujui", step(doc.approved_by, doc.approved_on)),
			("Dihitung", format_datetime(doc.computed_on, "dd-MM-yyyy HH:mm")),
			("Diekspor", now_datetime().strftime("%d-%m-%Y %H:%M")),
		),
		start=1,
	):
		_text(sheet, row_number, 1, label, BOLD)
		_text(sheet, row_number, 2, value).alignment = Alignment(wrap_text=True, vertical="top")
	_layout(sheet, None, [24, 60])


def _table_header(sheet, labels):
	for column, label in enumerate(labels, start=1):
		cell = _text(sheet, HEADER_ROW, column, label, BOLD)
		cell.border = Border(bottom=THIN)
		cell.alignment = Alignment(
			wrap_text=True, vertical="bottom", horizontal="right" if label == "Jumlah" else None
		)


def _text(sheet, row_number: int, column: int, value, font=None):
	"""Text stays text, also an explanation that starts with an equals sign."""
	cell = sheet.cell(row_number, column, value)
	if value is not None:
		cell.data_type = "s"
	if font:
		cell.font = font
	return cell
