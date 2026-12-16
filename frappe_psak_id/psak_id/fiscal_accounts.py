"""Lines of Attachment 1 (Lampiran 1) of the annual corporate income tax return, per sector.

Codes, names and order follow the form in PER-11/PJ/2025. They are data: an Accounting Head can
correct a line when the form in Coretax differs, and the installer never overwrites a line.
"""

import re

import frappe
from frappe import _

from frappe_psak_id.psak_id.report_lines import FormulaError, FormulaTerm

DOCTYPE = "PSAK ID Fiscal Account"
PROFIT_OR_LOSS = "Profit or Loss"
FINANCIAL_POSITION = "Financial Position"

SECTION_NATURES = {
	PROFIT_OR_LOSS: ("Income", "Expense"),
	FINANCIAL_POSITION: ("Asset", "Liability", "Equity"),
}
_NATURES = {"I": "Income", "E": "Expense", "A": "Asset", "L": "Liability", "Q": "Equity"}

# One line of the form per row: code, kind, name and, after a bar, the formula.
#   I E A L Q   income, expense, asset, liability, equity; with "-" it is deducted
#   D           an expense derived from the balance of a financial position line
#   =           subtotal; @heading adds the lines since the last heading, @Asset all assets
#   #           heading
_SALES = """
# Penjualan
4002 I Penjualan Domestik
4003 I Penjualan Ekspor
4004 = Penjualan Bruto | +4002 +4003
# Dikurangi:
4011 I- Retur
4012 I- Potongan Penjualan
4013 I- Penyesuaian Penjualan
4020 = Penjualan Bersih | +4004 -4011 -4012 -4013
"""

_COST_OF_GOODS_SOLD = """
# Harga Pokok Penjualan (HPP)
5001 E Pembelian
5003 E Beban Pengangkutan
5007 E Beban Lainnya
5008 D Persediaan - Awal | OPENING:1401
5009 D- Dikurangi: Persediaan - Akhir | CLOSING:1401
5020 = Jumlah HPP | +5001 +5003 +5007 +5008 -5009
4300 = Laba Kotor | +4020 -5020
4199 I Pendapatan Usaha Lainnya
"""

_COST_OF_GOODS_MANUFACTURED = """
# Harga Pokok Produksi
# Biaya Bahan Baku
5021 D Persediaan Awal Bahan Baku | OPENING:1402
5022 E Pembelian Bahan Baku
5029 E- (Retur Pembelian Bahan Baku)
5030 = Jumlah Pembelian Bahan Baku | +5022 -5029
5031 = Bahan Baku Yang Tersedia Untuk Produksi | +5021 +5030
5032 D- (Persediaan Akhir Bahan Baku) | CLOSING:1402
5040 = Jumlah Biaya Bahan Baku | +5031 -5032
5050 E Biaya Tenaga Kerja Langsung
# Biaya Pabrikasi
5051 E Biaya Tenaga Kerja Tidak Langsung
5052 E Biaya Pemeliharaan dan Perbaikan Mesin
5058 E Biaya Penyusutan dan Amortisasi
5059 E Biaya Utilitas
5069 E Biaya Pabrikasi Lainnya (termasuk pita cukai)
5070 = Jumlah Biaya Pabrikasi | @heading
5080 = Jumlah Biaya Produksi | +5040 +5050 +5070
5090 D Persediaan Awal Barang Dalam Proses | OPENING:1403
5099 D- (Persediaan Akhir Barang Dalam Proses) | CLOSING:1403
5100 = Jumlah Harga Pokok Produksi | +5080 +5090 -5099
5008 D Persediaan Awal Barang Jadi | OPENING:1404
5009 D- (Persediaan Akhir Barang Jadi) | CLOSING:1404
5020 = Jumlah Harga Pokok Penjualan | +5100 +5008 -5009
4300 = Laba Kotor | +4020 -5020
4199 I Pendapatan Usaha Lainnya
"""

_SERVICE_INCOME = """
# Pendapatan:
4021 I Pendapatan Jasa
4013 I- Penyesuaian Penjualan
5020 E Biaya Pokok Jasa
4300 = Laba Kotor | +4021 -4013 -5020
4199 I Pendapatan Usaha Lainnya
"""

_OPERATING_EXPENSES = """
# Beban Usaha
5311 E Gaji, Tunjangan, Bonus, Honorarium, THR, dsb
5312 E Beban Imbalan Kerja Lainnya
5313 E Beban Transportasi
5314 E Beban Penyusutan dan Amortisasi
5315 E Beban Sewa
5316 E Beban Bunga
5317 E Beban Sehubungan dengan Jasa
5318 E Beban Penurunan Nilai
5319 E Beban Royalti
5320 E Beban Pemasaran atau Promosi
5321 E Beban Entertainment
"""

_GENERAL_EXPENSES = """
5322 E Beban Umum dan Administrasi
"""

_OPERATING_PROFIT = """
5399 E Beban Usaha Lainnya
5400 = Jumlah Beban Usaha | @heading
4500 = Laba (Rugi) Usaha | +4300 +4199 -5400
"""

_OTHER_INCOME = """
# Pendapatan Non Usaha
4501 I Keuntungan Selisih Kurs
4503 I Keuntungan Penjualan Aset selain Persediaan
4511 I Pendapatan Bunga
4599 I Pendapatan Non Usaha Lainnya
4600 = Jumlah Pendapatan Non Usaha | @heading
"""

_OTHER_EXPENSES = """
# Beban Non Usaha
5405 E Kerugian Penjualan Aset selain Persediaan
5409 E Sumbangan
5421 E Kerugian Selisih Kurs
5499 E Beban Non Usaha Lainnya
5500 = Jumlah Beban Non Usaha | @heading
4700 = Laba (Rugi) Non Usaha | +4600 -5500
4800 = Laba (Rugi) Sebelum Pajak | +4500 +4700
"""

_PROPERTY_INCOME = """
4001 I Penjualan dan Pendapatan Usaha
4013 I- Penyesuaian Penjualan
4026 I Pendapatan Bunga (Komponen Pembiayaan pada Kontrak Pelanggan)
4101 I Pendapatan Sewa
4071 I Keuntungan dari peningkatan nilai wajar aset
5020 E Beban pokok penjualan dan pendapatan
4300 = Laba Kotor | +4001 -4013 +4026 +4101 +4071 -5020
4153 I Keuntungan (Kerugian) selisih kurs mata uang asing
4199 I Pendapatan Usaha Lainnya
5324 E Beban Penjualan
# Beban Usaha
5311 E Gaji, Tunjangan, Bonus, Honorarium, THR, dsb
5312 E Beban Imbalan Kerja Lainnya
5003 E Beban Transportasi
5314 E Beban Penyusutan dan Amortisasi
5315 E Beban Sewa
4031 E Beban Bunga
5317 E Beban Sehubungan dengan Jasa
5318 E Beban Penurunan Nilai
5319 E Beban Royalti
5320 E Beban Pemasaran atau Promosi
5321 E Beban Entertainment
5322 E Beban Administrasi
5399 E Beban usaha lainnya
5400 = Jumlah Beban Usaha | @heading
4500 = Laba (Rugi) Usaha | +4300 +4153 +4199 -5324 -5400
# Pendapatan Non Usaha
4511 I Pendapatan bunga
4501 I Keuntungan Selisih Kurs
4599 I Pendapatan Non Usaha Lainnya
4600 = Jumlah Pendapatan Non Usaha | @heading
"""

_GENERAL_ASSETS = """
# Aset Lancar
1101 A Kas dan Setara Kas
1122 A Piutang Usaha - Pihak Ketiga
1123 A Piutang Usaha - Pihak yang Mempunyai Hubungan Istimewa
1124 A Piutang Lainnya - Pihak Ketiga
1125 A Piutang Lainnya - Pihak yang Mempunyai Hubungan Istimewa
1131 A- Cadangan Kerugian Penurunan Nilai - Aset Lancar
1181 A Aset Kontrak
1200 A Investasi
1401 A Persediaan
1421 A Beban Dibayar di Muka
1423 A Pajak Dibayar di Muka
1405 A Aset yang Dimiliki untuk Dijual
1422 A Uang Muka
1499 A Aset Lancar Lainnya
# Aset Tidak Lancar
1501 A Piutang Jangka Panjang
1520 A Properti Investasi
1523 A Tanah dan Bangunan
1524 A- Dikurangi: Akumulasi Penyusutan - Tanah dan Bangunan
1529 A Aset Tetap Lainnya
1530 A- Dikurangi: Akumulasi Penyusutan - Aset Tetap Lainnya
1531 A Aset Biologis
1533 A Aset Hak Guna
1534 A- Dikurangi: Akumulasi Penyusutan - Aset Hak Guna
1551 A Investasi pada Perusahaan Asosiasi, Ventura Bersama, dan Anak Perusahaan
1599 A Investasi Jangka Panjang Lainnya
1600 A Aset Tak Berwujud
1601 A- Dikurangi: Akumulasi Amortisasi - Aset Tak Berwujud
1611 A Aset Pajak Tangguhan
1651 A Klaim atas Pengembalian Pajak
1658 A- Cadangan Kerugian Penurunan Nilai - Aset Tidak Lancar
1698 A Aset Tidak Lancar Lainnya
1700 = Jumlah Aset | @Asset
"""

_MANUFACTURING_ASSETS = """
# Aset Lancar
1101 A Kas dan Setara Kas
1122 A Piutang Usaha - Pihak Ketiga
1123 A Piutang Usaha - Pihak yang Mempunyai Hubungan Istimewa
1124 A Piutang Lainnya - Pihak Ketiga
1125 A Piutang Lainnya - Pihak yang Mempunyai Hubungan Istimewa
1131 A- Cadangan Kerugian Penurunan Nilai - Aset Lancar
1181 A Aset Kontrak
1200 A Investasi
1402 A Persediaan Bahan Baku
1403 A Persediaan Barang Dalam Proses
1404 A Persediaan Barang Jadi
1405 A Aset yang Dimiliki untuk Dijual
1421 A Beban Dibayar di Muka
1422 A Uang Muka
1423 A Pajak Dibayar di Muka
1499 A Aset Lancar Lainnya
# Aset Tidak Lancar
1501 A Piutang Jangka Panjang
1520 A Properti Investasi
1523 A Tanah dan Bangunan
1524 A- Dikurangi: Akumulasi Penyusutan - Tanah dan Bangunan
1525 A Peralatan
1526 A- Dikurangi: Akumulasi Penyusutan - Peralatan
1527 A Mesin
1528 A- Dikurangi: Akumulasi Penyusutan - Mesin
1529 A Aset Tetap Lainnya
1530 A- Dikurangi: Akumulasi Penyusutan - Aset Tetap Lainnya
1533 A Aset Hak Guna
1534 A- Dikurangi: Akumulasi Penyusutan - Aset Hak Guna
1551 A Investasi pada Perusahaan Asosiasi, Ventura Bersama, dan Anak Perusahaan
1599 A Investasi Jangka Panjang Lainnya
1600 A Aset Tak Berwujud
1601 A- Dikurangi: Akumulasi Amortisasi - Aset Tak Berwujud
1611 A Aktiva Pajak Tangguhan
1651 A Klaim atas Pengembalian Pajak
1658 A- Cadangan Kerugian Penurunan Nilai - Aset Tidak Lancar
1698 A Aset Tidak Lancar Lainnya
1700 = Jumlah Aset | @Asset
"""

_TRADING_ASSETS = """
# Aset Lancar
1101 A Kas dan Setara Kas
1200 A Investasi
1122 A Piutang Usaha - Pihak Ketiga
1123 A Piutang Usaha - Pihak yang Mempunyai Hubungan Istimewa
1124 A Piutang Lainnya - Pihak Ketiga
1125 A Piutang Lainnya - Pihak yang Mempunyai Hubungan Istimewa
1181 A Aset Kontrak
1131 A- Cadangan Kerugian Penurunan Nilai - Aset Lancar
1401 A Persediaan
1423 A Pajak Dibayar di Muka
1421 A Beban Dibayar di Muka
1422 A Uang Muka
1499 A Aset Lancar Lainnya
1500 = Jumlah Aset Lancar | @heading
# Aset Tidak Lancar
1501 A Piutang Jangka Panjang
1520 A Properti Investasi
1523 A Tanah dan Bangunan
1524 A- Dikurangi: Akumulasi Penyusutan - Tanah dan Bangunan
1529 A Aset Tetap Lainnya
1530 A- Dikurangi: Akumulasi Penyusutan - Aset Tetap Lainnya
1533 A Aset Hak Guna
1534 A- Dikurangi: Akumulasi Penyusutan - Aset Hak Guna
1551 A Investasi pada Perusahaan Asosiasi, Ventura Bersama, dan Anak Perusahaan
1599 A Investasi Jangka Panjang Lainnya
1600 A Aset Tak Berwujud
1601 A- Dikurangi: Akumulasi Amortisasi - Aset Tak Berwujud
1611 A Aktiva Pajak Tangguhan
1651 A Klaim atas Pengembalian Pajak
1658 A- Cadangan Kerugian Penurunan Nilai - Aset Tidak Lancar
1698 A Aset Tidak Lancar Lainnya
1699 = Jumlah Aset Tidak Lancar | @heading
1700 = Jumlah Aset | +1500 +1699
"""

_SERVICE_ASSETS = """
# Aset Lancar
1101 A Kas dan Setara Kas
1122 A Piutang Usaha - Pihak Ketiga
1123 A Piutang Usaha - Pihak yang Mempunyai Hubungan Istimewa
1124 A Piutang Lainnya - Pihak Ketiga
1125 A Piutang Lainnya - Pihak yang Mempunyai Hubungan Istimewa
1131 A- Cadangan kerugian penurunan nilai Aset Keuangan
1181 A Aset Kontrak
1200 A Investasi
1401 A Persediaan
1421 A Beban Dibayar di Muka
1422 A Uang Muka
1423 A Pajak Dibayar di Muka
1499 A Aset Lancar Lainnya
# Aset Tidak Lancar
1501 A Piutang Jangka Panjang
1521 A Aset tetap dan inventaris
1522 A- Dikurangi: Akumulasi penyusutan aset tetap dan inventaris
1551 A Investasi pada Perusahaan Asosiasi, Ventura Bersama, dan Anak Perusahaan
1599 A Investasi Jangka Panjang Lainnya
1600 A Aset Tak Berwujud
1601 A- Dikurangi: Akumulasi Amortisasi - Aset Tak Berwujud
1611 A Aset Pajak Tangguhan
1651 A Klaim atas Pengembalian Pajak
1658 A- Cadangan Kerugian Penurunan Nilai - Aset Tidak Lancar
1698 A Aset Tidak Lancar Lainnya
1700 = Jumlah Aset | @Asset
"""

_PROPERTY_ASSETS = """
# Aset
# Aset Lancar
1101 A Kas dan Setara Kas
1211 A Investasi jangka pendek
1212 A Aset Keuangan Lancar
1213 A Piutang Usaha
1181 A Aset Kontrak
1131 A- Cadangan Kerugian Penurunan Nilai - Aset Lancar
1214 A Piutang Retensi
1180 A Piutang Lain-Lain
1401 A Persediaan lancar
1421 A Beban Dibayar di Muka
1422 A Uang muka
1423 A Pajak Dibayar di Muka
1499 A Aset lancar lainnya
1500 = Jumlah aset lancar | @heading
# Aset Tidak Lancar
1519 A Piutang tidak lancar lainnya
1542 A Investasi yang dicatat dengan menggunakan metode ekuitas
1551 A Investasi pada Perusahaan Asosiasi, Ventura Bersama, dan Anak Perusahaan
1573 A Beban dibayar di muka-tidak lancar
1574 A Pajak dibayar di muka-tidak lancar
1611 A Aset pajak tangguhan
1583 A Persediaan tidak lancar
1621 A Properti investasi
1521 A Aset tetap
1522 A- Dikurangi: Akumulasi penyusutan aset tetap dan inventaris
1533 A Hak Guna
1534 A- Dikurangi: Akumulasi penyusutan-Hak Guna
1612 A Beban tangguhan
1658 A- Cadangan Kerugian Penurunan Nilai - Aset Tidak Lancar
1699 = Jumlah Aset Tidak Lancar | @heading
1700 = Jumlah Aset | +1500 +1699
"""

_LIABILITIES = """
# Liabilitas Jangka Pendek
2102 L Utang Usaha - Pihak Ketiga
2103 L Utang Usaha - Pihak yang Mempunyai Hubungan Istimewa
2111 L Utang Bunga
2186 L Liabilitas Kontrak
2187 L Liabilitas Sewa Jangka Pendek
2191 L Utang Pajak
2192 L Utang Dividen
2195 L Beban yang Masih Harus Dibayar
2201 L Utang Bank Jangka Pendek
2202 L Utang Jangka Panjang yang Jatuh Tempo dalam Satu Tahun
2203 L Pendapatan Diterima di Muka
2228 L Liabilitas Jangka Pendek Lainnya
# Liabilitas Jangka Panjang
2301 L Utang Bank Jangka Panjang
2303 L Utang Jangka Panjang - Pihak Ketiga
2304 L Utang Jangka Panjang - Pihak yang Mempunyai Hubungan Istimewa
2312 L Liabilitas Sewa Jangka Panjang
2321 L Liabilitas Pajak Tangguhan
2322 L Liabilitas Imbalan Kerja
2998 L Liabilitas Jangka Panjang Lainnya
2999 = Jumlah Liabilitas | @Liability
"""

# The general form lists the last two liabilities in another order
_GENERAL_LIABILITIES = _LIABILITIES.replace(
	"2321 L Liabilitas Pajak Tangguhan\n2322 L Liabilitas Imbalan Kerja\n",
	"2322 L Liabilitas Imbalan Kerja\n2321 L Liabilitas Pajak Tangguhan\n",
)

_TRADING_LIABILITIES = """
# Liabilitas Jangka Pendek
2102 L Utang Usaha - Pihak Ketiga
2103 L Utang Usaha - Pihak yang Mempunyai Hubungan Istimewa
2111 L Utang Bunga
2191 L Utang Pajak
2186 L Liabilitas Kontrak
2187 L Liabilitas Sewa Jangka Pendek
2192 L Utang Dividen
2195 L Beban yang Masih Harus Dibayar
2201 L Utang Bank Jangka Pendek
2202 L Utang Jangka Panjang yang Jatuh Tempo dalam Satu Tahun
2203 L Pendapatan Diterima di Muka
2228 L Liabilitas Jangka Pendek Lainnya
2229 = Jumlah Liabilitas Jangka Pendek | @heading
# Liabilitas Jangka Panjang
2301 L Utang Bank Jangka Panjang
2303 L Utang Jangka Panjang - Pihak Ketiga
2304 L Utang Jangka Panjang - Pihak yang Mempunyai Hubungan Istimewa
2312 L Liabilitas Sewa Jangka Panjang
2322 L Liabilitas Imbalan Kerja
2321 L Liabilitas Pajak Tangguhan
2998 L Liabilitas Jangka Panjang Lainnya
2999 = Jumlah Liabilitas | @Liability
"""

_PROPERTY_LIABILITIES = """
# Liabilitas
# Liabilitas Jangka Pendek
2201 L Pinjaman jangka pendek
2121 L Utang Usaha
2194 L Utang Lainnya
2203 L Pendapatan Diterima di Muka
2192 L Utang Dividen
2195 L Biaya yang Masih Harus Dibayar-Jangka Pendek
2191 L Utang Pajak
2186 L Liabilitas Kontrak
2187 L Liabilitas Sewa Jangka Pendek
2151 L Uang Jaminan Jangka Pendek
2228 L Liabilitas Jangka Pendek Lainnya
2229 = Jumlah Liabilitas Jangka Pendek | @heading
# Liabilitas Jangka Panjang
2321 L Liabilitas Pajak Tangguhan
2312 L Liabilitas Sewa Jangka Panjang
2322 L Liabilitas Imbalan Kerja
2301 L Pinjaman Jangka Panjang-Pinjaman Lembaga Keuangan
2302 L Pinjaman Jangka Panjang-Surat Berharga
2306 L Pinjaman Jangka Panjang-Lainnya
2341 L Uang Jaminan Jangka Panjang
2342 L Uang Muka Pelanggan Jangka Panjang
2998 L Liabilitas Jangka Panjang Lainnya
2900 = Jumlah liabilitas jangka panjang | @heading
2999 = Jumlah liabilitas | +2229 +2900
"""

_EQUITY = """
# Ekuitas
3102 Q Modal Saham
3120 Q Tambahan Modal Disetor
3200 Q Laba Ditahan
3297 Q Pendapatan Komprehensif Lainnya
3298 Q Ekuitas Lainnya
3299 = Jumlah Ekuitas | @heading
3300 = Jumlah Liabilitas dan Ekuitas | +2999 +3299
"""

_EXPENSES_WITH_GENERAL = _OPERATING_EXPENSES + _GENERAL_EXPENSES + _OPERATING_PROFIT
_NON_OPERATING = _OTHER_INCOME + _OTHER_EXPENSES

FORMS = {
	"1A": (
		_SALES + _COST_OF_GOODS_SOLD + _EXPENSES_WITH_GENERAL + _NON_OPERATING,
		_GENERAL_ASSETS + _GENERAL_LIABILITIES + _EQUITY,
	),
	"1B": (
		_SALES + _COST_OF_GOODS_MANUFACTURED + _EXPENSES_WITH_GENERAL + _NON_OPERATING,
		_MANUFACTURING_ASSETS + _LIABILITIES + _EQUITY,
	),
	"1C": (
		_SALES + _COST_OF_GOODS_SOLD + _EXPENSES_WITH_GENERAL + _NON_OPERATING,
		_TRADING_ASSETS + _TRADING_LIABILITIES + _EQUITY,
	),
	"1D": (
		_SERVICE_INCOME + _OPERATING_EXPENSES + _OPERATING_PROFIT + _NON_OPERATING,
		_SERVICE_ASSETS + _LIABILITIES + _EQUITY,
	),
	"1H": (
		_PROPERTY_INCOME + _OTHER_EXPENSES,
		_PROPERTY_ASSETS + _PROPERTY_LIABILITIES + _EQUITY,
	),
}

_ROW = re.compile(
	r"(?P<code>\d{4}) (?P<kind>[IEALQD=])(?P<contra>-?) (?P<label>[^|]+?)(?: \| (?P<formula>.+))?"
)
_TERM = re.compile(r"[+-][A-Za-z0-9]+")
_DERIVED = re.compile(r"(OPENING|CLOSING):([A-Za-z0-9]+)")


def parse_formula(formula: str | None) -> list[FormulaTerm]:
	"""Terms of a subtotal formula such as ``+4002 +4003``."""
	parts = (formula or "").split()
	if not parts:
		raise FormulaError(_("The subtotal formula is empty."))
	terms = []
	for part in parts:
		if not _TERM.fullmatch(part):
			raise FormulaError(
				_(
					"Write the formula as account codes that start with + or -, for example {0}. Found: {1}"
				).format("+4002 +4003", part)
			)
		terms.append(FormulaTerm(1 if part[0] == "+" else -1, "line", part[1:]))
	return terms


def parse_derived(formula: str | None) -> tuple[str, str]:
	"""``OPENING:1401`` as the moment and the code of the financial position line."""
	match = _DERIVED.fullmatch((formula or "").strip())
	if not match:
		raise FormulaError(
			_("Write OPENING or CLOSING and the code of a financial position line, for example {0}.").format(
				"OPENING:1401"
			)
		)
	return match[1], match[2]


def standard_fiscal_accounts(sector: str) -> list[dict]:
	"""The lines of the form of a sector, in the order of the form."""
	accounts = []
	headings = 0
	for section, text in zip((PROFIT_OR_LOSS, FINANCIAL_POSITION), FORMS[sector], strict=True):
		since_heading = []
		for row in text.split("\n"):
			if not row:
				continue
			account = {"sector": sector, "section": section, "sequence": (len(accounts) + 1) * 10}
			accounts.append(account)
			if row.startswith("# "):
				headings += 1
				account.update(account_code=f"H{headings:02d}", label_id=row[2:], line_type="Heading")
				since_heading = []
				continue
			match = _ROW.fullmatch(row)
			account.update(account_code=match["code"], label_id=match["label"], formula=match["formula"])
			if match["kind"] == "=":
				account["line_type"] = "Subtotal"
				if match["formula"] == "@heading":
					account["formula"] = _sum_of(since_heading)
				elif match["formula"].startswith("@"):
					account["formula"] = _sum_of(
						[line for line in accounts if line.get("nature") == match["formula"][1:]]
					)
				continue
			account.update(
				line_type="Derived" if match["kind"] == "D" else "Account",
				nature=_NATURES.get(match["kind"], "Expense"),
				is_contra=1 if match["contra"] else 0,
			)
			since_heading.append(account)
	return accounts


def _sum_of(lines: list[dict]) -> str:
	return " ".join(f"{'-' if line['is_contra'] else '+'}{line['account_code']}" for line in lines)


def ensure_standard_fiscal_accounts():
	"""Insert the lines of the form that are missing; never overwrite one the user has changed."""
	existing = set(frappe.get_all(DOCTYPE, pluck="name"))
	for sector in FORMS:
		for account in standard_fiscal_accounts(sector):
			if f"{sector}-{account['account_code']}" in existing:
				continue
			doc = frappe.get_doc({"doctype": DOCTYPE, **account})
			doc.flags.psak_id_standard = True
			doc.insert(ignore_permissions=True)
