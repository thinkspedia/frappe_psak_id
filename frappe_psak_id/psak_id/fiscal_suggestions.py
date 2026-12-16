"""Which line of Attachment 1 (Lampiran 1) an account probably belongs to.

Account names decide first, then the names of the groups the account is in, then the account type
and the expense nature of its PSAK 118 mapping: in real charts most expense accounts have the same
type, and some types are wrong. The names are the Indonesian and English ones that are common in
charts of accounts. A suggestion always waits for an Accounting Head; an account whose name says
nothing, such as "Suspense", gets none.

The first matching rule wins, so specific rules come first. A rule lists codes in order of
preference, because the forms of the sectors do not have the same lines.
"""

import re
from typing import NamedTuple

OUTSIDE_FORM = "OUTSIDE"

_INCOME_TAX = r"pajak penghasilan|income tax|corporate tax|tax expense|pph badan|pph (pasal |psl )?(25|29)\b|(beban|manfaat) pajak (kini|tangguhan)|deferred tax (expense|benefit)"
_OTHER_TAX = r"21\b|23\b|final|ayat|karyawan|pegawai|employee|contract|kontrak|indirect"
_UNCLEAR = r"unclear|tidak jelas|suspense|clearing|sementara|temporary|spe[sc]ial"
_RELATED = r"hubungan istimewa|berelasi|afiliasi|affiliate|related part|inter ?company"
_PREPAID = r"\b(di ?|d )?bayar di ?muka|prepaid|prepayment"
_OTHER = r"lain|other|misc|serba"

# Groups of the costs of what is sold, in charts that name them
_DIRECT_COST = r"\bhpp\b|harga pokok|cost of (goods|sales|revenue)|\bdirect (expense|cost)|(biaya|beban) (langsung|pokok|proyek|produksi|pabrik)|stock expense|barang rusak|susut barang|overhead pabrik|manufacturing (cost|expense|overhead)"
# Groups that are not the cost of what is sold, even inside a group of direct costs
_INDIRECT_COST = r"penjualan|selling|kantor|office|\bumum|general|administra|indirect|tidak langsung"
# Names that only repeat what kind of account it is, so the group says more
_GENERIC_NAME = (
	r"\s*(h?utang|piutang|pinjaman|aktiva|aset|beban|biaya|pendapatan|others?|lain[ -]*lain|lainnya)\s*"
)
_PERSONNEL = r"gaji|personn?el|salary|payroll|pegawai|karyawan|employee|tenaga kerja"
_LONG_TERM = r"jangka panjang|long.term|non.current|tidak lancar"
_NON_OPERATING = r"non.?operat|non.?usaha|di ?luar usaha"
_OTHER_EXPENSES = _NON_OPERATING + r"|(beban|biaya|expenses?) lain|others? expense"


class Rule(NamedTuple):
	codes: tuple
	pattern: str
	# Must also be found in the name of the account or of one of its groups
	context: str | None = None


def _rules(*rows) -> list[Rule]:
	return [Rule(tuple(codes.split()), *patterns) for codes, *patterns in rows]


_ASSET = _rules(
	("1611", r"pajak tangguhan|deferred tax"),
	("1651", r"restitusi|klaim.*pajak|pengembalian pajak|tax refund"),
	("1423", r"pajak|\bppn\b|\bpph\b|\bvat\b|\btax"),
	("1601 1522", r"akumulasi amorti|accumulated amorti"),
	("1534", r"(akumulasi|accumulated).*(hak.guna(?! (bangunan|usaha))|right.of.use)"),
	("1528 1530 1522", r"(akumulasi|accumulated).*(mesin|machine)"),
	("1524 1522", r"(akumulasi|accumulated).*(tanah|bangunan|gedung|land|building)"),
	("1526 1530 1522", r"(akumulasi|accumulated).*(peralatan|perlatan|equipment)"),
	("1530 1522", r"akumulasi|accumulated|\bakum\b"),
	("1131", r"cadangan|penyisihan|allowance|tak tertagih|doubtful"),
	("1421", _PREPAID),
	("1422", r"uang muka|advance|\bdp\b|panjar"),
	("1499", r"bank garansi|jaminan|security deposit|earnest|garansi"),
	("1123 1213", _RELATED, r"piutang usaha|piutang dagang|trade|receivable"),
	("1125 1180", _RELATED),
	("1214 1122", r"retensi|retention"),
	("1181", r"aset kontrak|contract asset|belum ditagih|unbilled"),
	("1124 1180", r"piutang (karyawan|pinjaman|lain)|pendapatan.*(akan|masih|yang).*terima|accrued income"),
	("1122 1213", r"piutang (usaha|dagang)|debtors|debitur|trade receivable|progress billing"),
	("1402 1401", r"(persediaan|stock|stok|inventory).*(bahan|raw|material)"),
	("1403 1401", r"barang dalam proses|work.in.progress|\bwip\b", r"persediaan|stock|inventory"),
	("1404 1401", r"persediaan|stock|stok|inventory|barang jadi|finished good"),
	("1200 1211", r"deposito|time deposit|short.term invest|investasi jangka pendek"),
	("1520 1621", r"properti investasi|investment propert|investasi (perumahan|properti|tanah)"),
	("1551", r"saham|penyertaan|anak perusahaan|asosiasi|ventura|subsidiar|associate|joint venture"),
	("1405 1499", r"dimiliki untuk dijual|held for sale"),
	("1101", r"\bkas\b|\bcash\b|\bbank\b|\bgiro\b"),
	("1533", r"hak.guna(?! (bangunan|usaha))|right.of.use"),
	(
		"1600 1521",
		r"tak berwujud|tidak berwujud|intangible|goodwill|software|perangkat lunak|paten|lisensi|licen[sc]e|merek",
	),
	("1531 1529 1521", r"biologis|biological|tanaman"),
	("1529 1521", r"dalam (pengerjaan|penyelesaian|konstruksi|pembangunan)|\bcwip\b|work.in.progress"),
	("1523 1521", r"\btanah\b|bangunan|gedung|\bland\b|building"),
	("1527 1529 1521", r"mesin|machiner"),
	("1525 1529 1521", r"peralatan|equipment"),
	(
		"1529 1521",
		r"kendaraan|vehicle|inventaris|perlengkapan|furniture|komputer|computer|aktiva tetap|aset tetap|fixed asset",
	),
	("1501 1519", r"piutang", _LONG_TERM),
	("1124 1180", r"piutang|receivable|pinjaman|loan"),
	("1599 1542", r"investasi|investment"),
	("1499", r"(aktiva|aset) lancar lain|other current asset"),
	("1698 1612", r"(aktiva|aset) (tidak lancar )?lain|other non.current asset"),
)

_LIABILITY = _rules(
	("2321", r"pajak tangguhan|deferred tax"),
	("2191", r"pajak|\bppn\b|\bpph\b|\bvat\b|\btax"),
	("2192", r"d[ei]viden"),
	("2186 2203", r"liabilitas kontrak|contract liabilit"),
	("2203", r"(di ?)?terima di ?muka|uang muka|advance|\bdp\b|unearned|deferred (income|revenue)"),
	("2151", r"uang jaminan|security deposit"),
	("2312", r"sewa|leas", _LONG_TERM),
	("2187", r"sewa|leas"),
	("2111 2195", r"bunga|interest"),
	("2322", r"imbalan kerja|pesangon|pensiun|employee benefit|post.?employment"),
	(
		"2195",
		r"gaji|salar|payroll|bonus|\bthr\b|bpjs|jamsostek|astek|masih harus|akan di ?bayar|bymhd|accrued|akru|belum ditagih",
	),
	("2304 2306", _RELATED, _LONG_TERM),
	("2103 2121", _RELATED),
	("2202", r"jatuh tempo.*(satu|1) tahun|current portion"),
	("2201", r"overdraft|rekening koran"),
	("2301", r"bank|briguna|secured loan", _LONG_TERM + r"|\bsecured loan"),
	("2201", r"\bbank\b|pinjaman jangka pendek|short.term (loan|borrowing)"),
	("2302 2303", r"obligasi|\bbond|surat utang|\bmtn\b"),
	("2303 2306", r"lembaga|keuangan|pinjaman|hutang|utang|loan", _LONG_TERM + r"|unsecured|pinjaman pihak"),
	("2998", r"provisi|provision|kewajiban|liabilit", _LONG_TERM),
	("2228", r"provisi|provision|(kewajiban|liabilitas|h?utang) lain|other (current )?(liabilit|payable)"),
	("2102 2121", r"h?utang|payable|creditors|kreditur|received but not billed|diterima tapi"),
)

_EQUITY = _rules(
	("3120", r"tambahan modal|agio|paid.in capital|share premium"),
	("3297", r"revaluasi|revaluation|komprehensif|comprehensive|translation|penjabaran"),
	("3298", r"opening|pembukaan"),
	("3200", r"laba|rugi|retained|earning|d[ei]viden|prive|profit|tahun (sebelum|berjalan)"),
	("3102", r"modal|capital"),
)

# Lines of the costs of what is sold; manufacturing has its own, property and services have one line
_DIRECT = _rules(
	("5029 5001 5020", r"retur|return", r"pembelian|purchase"),
	(
		"5050 5020 5007",
		r"gaji|salar|upah|buruh|lembur|overtime|tunjangan|allowance|tenaga kerja|labou?r|\bthr\b",
	),
	("5058 5020 5007", r"penyusutan|depresiasi|depreciation|amorti"),
	("5052 5020 5007", r"pemeliharaan|perawatan|perbaikan|maintenance|repair"),
	("5059 5020 5007", r"listrik|\bair\b|\bgas\b|utilit|electric|\bpln\b|\bpam\b"),
	("5003 5069 5020", r"angkut|freight|ongkos kirim|biaya kirim|forwarding"),
	(
		"5001 5022 5020",
		r"pembelian|purchase|harga pokok|cost of (goods|sales)|\bhpp\b|bahan|material|stock|stok|persediaan|barang|valuation",
	),
	("5007 5069 5020", r"."),
)

_EXPENSE = _rules(
	("5421", r"selisih kurs|exchange|conversion|\bkurs\b|foreign currency"),
	(
		"5405",
		r"(rugi|loss|laba).*(penjualan|pelepasan|selling|sale|disposal).*(aset|aktiva|asset)|asset disposal",
	),
	("5409", r"sumbangan|donasi|donation|zakat|\bcsr\b"),
	("5499", r"denda|penalty|pinalty|sanksi|\bfine"),
	("5316 4031", r"bunga|interest"),
	("5314", r"penyusutan|depresiasi|depreciation|amorti|\bpeny\b|\bsusut aktiva"),
	("5318", r"penurunan nilai|impairment|tak tertagih|bad debt|penghapusan piutang"),
	("5319", r"royalt"),
	("5321", r"entertain|jamuan|pergaulan|representasi"),
	(
		"5311",
		r"gaji|salar|upah|\bwage|honor|\bthr\b|bonus|tantiem|tunjangan|lembur|overtime|komisi karyawan",
	),
	(
		"5312",
		r"bpjs|jamsostek|astek|pesangon|termination|pensiun|imbalan|training|pelatihan|rekrut|recruit|medical|pengobatan|kesehatan|psikotest|employee benefit",
	),
	("5312", r"asuransi|insurance", _PERSONNEL),
	("5311", r"pph 21|pajak|income tax", _PERSONNEL),
	("5315", r"\bsewa\b|\brent|leasing"),
	(
		"5313 5003",
		r"transport|travel|perjalanan|\bbbm\b|\btoll?\b|parkir|kendaraan|vehicle|freight|angkut|angkat|\bkuli\b|uang (dinas|saku)|akomodasi|hotel",
	),
	("5317", r"legal|notaris|konsultan|consult|audit|profes|\bjasa\b|sub ?contract|subkon"),
	(
		"5324 5320",
		r"marketing|pemasaran|promosi|iklan|adverti|penjualan|\bsales\b|komisi|commission|tender|sample|sampel|prequalif|hadiah|souvenir",
	),
	(
		"5322 5399",
		r"administra|kantor|office|\bktr\b|umum|general|telepon|telephone|\btlp\b|internet|listrik|\bpln\b|\bpam\b|utilit|electric|alat tulis|station|fot?ocopy|photocop|\bpos\b|postal|mail|dokumen|print|bank|provisi|ijin|izin|licen[sc]|asuransi|insurance|seragam|uniform|pantry|konsumsi|iuran|perawatan|pemeliharaan|perbaikan|servis|maintenance|repair|service|newspaper|sistem|aplikasi|software|\bpbb\b|pajak bumi|bangunan|building|perlengkapan|peralatan|\bhumas\b|qshe|hsse|safety",
	),
	("5399", r"pajak|\bppn\b|\bpph\b|\btax|round off|pembulatan|write off"),
	("5311", _PERSONNEL),
	("5499", _OTHER, _OTHER_EXPENSES),
	("5399", _OTHER),
)

_INCOME = _rules(
	("5001 5022 5020", _DIRECT_COST),
	("4501 4153", r"selisih kurs|exchange|conversion|\bkurs\b"),
	(
		"4503 4599",
		r"(gain|laba|untung|keuntungan|profit).*(penjualan|pelepasan|selling|sale|disposal).*(aset|aktiva|asset)",
	),
	("4511", r"bunga|interest"),
	("4071 4599", r"nilai wajar|fair value"),
	("4101 4599", r"\bsewa\b|\brent"),
	("4011 4013", r"retur|return"),
	("4012 4013", r"potongan|diskon|discount"),
	("4199", r"penjualan|\bsales\b|jasa|service|komisi|commission", r"lain|other"),
	("4003 4021 4001", r"ekspor|export"),
	("4021 4002 4001", r"\bjasa\b|service"),
	("4002 4021 4001", r"penjualan|\bsales\b|pendapatan usaha|revenue"),
	("4199", r"komisi|commission"),
	("4599", _OTHER + r"|indirect income|" + _NON_OPERATING),
)

RULES = {"Asset": _ASSET, "Liability": _LIABILITY, "Equity": _EQUITY, "Income": _INCOME, "Expense": _EXPENSE}

_TYPE_CODES = {
	"Cash": "1101",
	"Bank": "1101",
	"Receivable": "1122 1213",
	"Stock": "1404 1401",
	"Fixed Asset": "1529 1521",
	"Capital Work in Progress": "1529 1521",
	"Accumulated Depreciation": "1530 1522",
	"Payable": "2102 2121",
	"Stock Received But Not Billed": "2102 2121",
	"Asset Received But Not Billed": "2102 2121",
	"Cost of Goods Sold": "5001 5022 5020",
	"Stock Adjustment": "5001 5022 5020",
	"Expenses Included In Valuation": "5001 5022 5020",
	"Expenses Included In Asset Valuation": "5007 5069 5020",
	"Depreciation": "5314",
	"Round Off": "5399",
}
_DIRECT_COST_TYPES = (
	"Cost of Goods Sold",
	"Stock Adjustment",
	"Expenses Included In Valuation",
	"Expenses Included In Asset Valuation",
)
_TYPE_CODES_OF_TAX = {"Asset": "1423", "Liability": "2191", "Expense": "5399"}
_EXPENSE_NATURE_CODES = {
	"Raw Materials and Goods": "5001 5022 5020",
	"Employee Benefits": "5311",
	"Depreciation": "5314",
	"Amortisation": "5314",
	"Impairment Losses (Reversals)": "5318",
}

# The other party's line of a receivable or payable line, when the party is related (BR-50)
RELATED_CODES = {"1122": "1123", "1124": "1125", "2102": "2103"}


class Account(NamedTuple):
	name: str
	root_type: str
	account_type: str | None = None
	account_number: str | None = None
	# Names of the groups, the nearest one first
	groups: tuple = ()
	expense_nature: str | None = None


def suggest(account: Account, codes: set, numbered_direct_cost: bool = False) -> str | None:
	"""The code of the line for the account among ``codes`` of the sector, ``OUTSIDE_FORM`` for
	corporate income tax, or None when the account gives no hint."""
	if account.root_type in ("Expense", "Equity") and _is_income_tax(account):
		return OUTSIDE_FORM
	if account.account_type == "Temporary" or _found(_UNCLEAR, account.name):
		return None
	texts = " | ".join((account.name, *account.groups))
	rules = RULES[account.root_type]
	if account.root_type == "Expense" and _is_direct_cost(account, numbered_direct_cost):
		rules = _DIRECT
	names = (account.name, *account.groups)
	if re.fullmatch(_GENERIC_NAME, account.name, re.IGNORECASE):
		names = (*account.groups, account.name)
	for text in names:
		for rule in rules:
			if _found(rule.pattern, text) and (not rule.context or _found(rule.context, texts)):
				code = _first(rule.codes, codes)
				if code:
					return code
	return _from_type(account, codes)


def has_numbered_direct_cost(accounts: list[Account]) -> bool:
	"""Whether the chart numbers the costs of what is sold 5, operating expenses 6 and other
	expenses 7 or higher, as many Indonesian charts do without naming the groups so."""
	first_digits = {
		(account.account_number or " ")[0] for account in accounts if account.root_type == "Expense"
	}
	return {"5", "6"} <= first_digits and bool(first_digits & {"7", "8", "9"})


def _is_income_tax(account: Account) -> bool:
	if not _found(_INCOME_TAX, account.name):
		return False
	return not _found(_OTHER_TAX, account.name)


def _is_direct_cost(account: Account, numbered_direct_cost: bool) -> bool:
	# ERPNext posts stock entries to accounts of these types, whatever group they are in
	if account.account_type in _DIRECT_COST_TYPES:
		return True
	if numbered_direct_cost and (account.account_number or "").startswith("5"):
		return True
	for text in (account.name, *account.groups):
		if _found(_DIRECT_COST, text):
			return True
		if _found(_INDIRECT_COST, text):
			return False
	return False


def _from_type(account: Account, codes: set) -> str | None:
	candidates = _TYPE_CODES.get(account.account_type)
	if account.account_type == "Tax":
		candidates = _TYPE_CODES_OF_TAX.get(account.root_type)
	if not candidates and account.root_type == "Expense":
		candidates = _EXPENSE_NATURE_CODES.get(account.expense_nature)
	return _first(candidates.split(), codes) if candidates else None


def _first(candidates, codes: set) -> str | None:
	return next((code for code in candidates if code in codes), None)


def _found(pattern: str, text: str) -> bool:
	return bool(re.search(pattern, text, re.IGNORECASE))
