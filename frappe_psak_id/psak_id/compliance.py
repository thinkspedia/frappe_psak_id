"""Compliance obligations shared by their doctype, the company policy and the installer.

Due dates are data, not code: regulations change more often than releases, so an Accounting Head
can correct an obligation without waiting for one.
"""

import frappe

PERIOD_END = "Period End"
DEED_DATE = "Deed Date"
ANNUAL = "Annual"
HALF_YEARLY = "Half-Yearly"
FIRST_AND_THIRD_QUARTER = "First and Third Quarter"
NEXT_WORKING_DAY = "Next Working Day"

LIMITED_COMPANY = "Limited Company"
SOLE_SHAREHOLDER_COMPANY = "Sole-Shareholder Company"
PUBLIC_COMPANY = "Public Company"

_POJK_14_2022 = "https://peraturan.go.id/files/pojk14-2022.pdf"
_IDX_I_E = (
	"https://www.idx.id/Media/gmddcpw4/signed_peraturan_nomor_ie_tentang_kewajiban_penyampaian_informasi.pdf"
)
_PER_11_2025 = (
	"https://perpajakan.ddtc.co.id/id/sumber-hukum/peraturan-pusat/"
	"peraturan-direktur-jenderal-pajak-per-11pj2025"
)
_PERMENKUM_24_2026 = "https://peraturan.bpk.go.id/Download/425617/Permenkum%20Nomor%2024%20Tahun%202026.pdf"
_PP_43_2025 = (
	"https://perpajakan.ddtc.co.id/id/sumber-hukum/peraturan-pusat/peraturan-pemerintah-43-tahun-2025"
)
_CHECKED_ON = "2026-12-16"

STANDARD_OBLIGATIONS = (
	{
		"obligation_code": "OJK-LKT",
		"title_id": "Laporan keuangan tahunan ke OJK dan BEI",
		"title_en": "Annual financial statements to OJK and IDX",
		"authority": "OJK",
		"applies_to": PUBLIC_COMPANY,
		"frequency": ANNUAL,
		"months_after": 3,
		"holiday_rule": NEXT_WORKING_DAY,
		"early_authorisation": 1,
		"legal_basis": "POJK 14/POJK.04/2022 Pasal 4, 7, 8; Peraturan BEI Nomor I-E III.1.1.6",
		"source_url": _POJK_14_2022,
		"verified_on": _CHECKED_ON,
	},
	{
		"obligation_code": "OJK-LKTT",
		"title_id": "Laporan keuangan tengah tahunan ke OJK dan BEI",
		"title_en": "Half-yearly financial statements to OJK and IDX",
		"authority": "OJK",
		"applies_to": PUBLIC_COMPANY,
		"frequency": HALF_YEARLY,
		"months_by_assurance": 1,
		"holiday_rule": NEXT_WORKING_DAY,
		"early_authorisation": 1,
		"legal_basis": "POJK 14/POJK.04/2022 Pasal 6, 7, 8; Peraturan BEI Nomor I-E III.1.1.5",
		"source_url": _POJK_14_2022,
		"verified_on": _CHECKED_ON,
	},
	{
		"obligation_code": "IDX-LKI",
		"title_id": "Laporan keuangan interim kuartal I dan III ke BEI",
		"title_en": "First and third quarter interim financial statements to IDX",
		"authority": "IDX",
		"applies_to": PUBLIC_COMPANY,
		"frequency": FIRST_AND_THIRD_QUARTER,
		"months_by_assurance": 1,
		"holiday_rule": NEXT_WORKING_DAY,
		"legal_basis": "Peraturan BEI Nomor I-E (Kep-00087/BEI/12-2025) II.20, III.1.1.5",
		"source_url": _IDX_I_E,
		"verified_on": _CHECKED_ON,
	},
	{
		"obligation_code": "DJP-SPT",
		"title_id": "SPT Tahunan PPh Badan",
		"title_en": "Annual corporate income tax return",
		"authority": "Tax Office (DJP)",
		"applies_to": "All",
		"frequency": ANNUAL,
		"months_after": 4,
		# PMK 81/2024 Article 173 moves holidays for monthly returns only
		"holiday_rule": "No Shift",
		"max_extension_months": 2,
		"legal_basis": "UU KUP Pasal 3; PMK 81 Tahun 2024 Pasal 173, 174; PER-11/PJ/2025",
		"source_url": _PER_11_2025,
		"verified_on": _CHECKED_ON,
	},
	{
		"obligation_code": "PT-RUPS",
		"title_id": "Laporan tahunan PT disampaikan ke RUPS",
		"title_en": "Annual report to the general meeting of shareholders",
		"authority": "General Meeting of Shareholders",
		"applies_to": LIMITED_COMPANY,
		"frequency": ANNUAL,
		"months_after": 6,
		"holiday_rule": "No Shift",
		"legal_basis": "UU 40 Tahun 2007 Pasal 66; Permenkum 24 Tahun 2026 Pasal 16 ayat (1)",
		"source_url": _PERMENKUM_24_2026,
		"verified_on": _CHECKED_ON,
	},
	{
		"obligation_code": "AHU-LT",
		"title_id": "Persetujuan laporan tahunan PT melalui SABH",
		"title_en": "Approval of the annual report filed through SABH",
		"authority": "Ministry of Law",
		"applies_to": LIMITED_COMPANY,
		"frequency": ANNUAL,
		"due_basis": DEED_DATE,
		"months_after": 6,
		"days_after": 30,
		"holiday_rule": "No Shift",
		"legal_basis": "Permenkum 24 Tahun 2026 Pasal 16 ayat (3)",
		"source_url": _PERMENKUM_24_2026,
		"verified_on": _CHECKED_ON,
	},
	{
		"obligation_code": "AHU-LK",
		"title_id": "Laporan keuangan PT Perorangan melalui SABH",
		"title_en": "Financial statements of a sole-shareholder company filed through SABH",
		"authority": "Ministry of Law",
		"applies_to": SOLE_SHAREHOLDER_COMPANY,
		"frequency": ANNUAL,
		"months_after": 6,
		"holiday_rule": "No Shift",
		"legal_basis": "Permenkum 24 Tahun 2026 Pasal 27 ayat (1)",
		"source_url": _PERMENKUM_24_2026,
		"verified_on": _CHECKED_ON,
	},
	{
		# No due date yet: the ministerial regulation that sets it has not been issued
		"obligation_code": "PBPK-LK",
		"title_id": "Laporan keuangan melalui PBPK",
		"title_en": "Financial statements through the single reporting window (PBPK)",
		"authority": "Other",
		"applies_to": PUBLIC_COMPANY,
		"frequency": ANNUAL,
		"enabled": 0,
		"legal_basis": "PP 43 Tahun 2025; menunggu Peraturan Menteri tentang PBPK",
		"source_url": _PP_43_2025,
	},
)


def ensure_standard_obligations():
	"""Insert standard obligations that are missing; never overwrite one the user has changed."""
	for obligation in STANDARD_OBLIGATIONS:
		if frappe.db.exists("PSAK ID Compliance Obligation", obligation["obligation_code"]):
			continue
		doc = frappe.get_doc({"doctype": "PSAK ID Compliance Obligation", **obligation})
		doc.flags.psak_id_standard = True
		doc.insert(ignore_permissions=True)
