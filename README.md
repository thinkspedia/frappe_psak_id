<div align="center">

<img src="frappe_psak_id/public/images/psak-id-logo.svg" alt="PSAK ID logo" width="96">

# PSAK ID

**Indonesian financial statement presentation (PSAK 118) for ERPNext.**

Present ERPNext's ledger in the PSAK 118 format, without changing ERPNext's core or its standard reports.

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL%20v3-blue.svg)](LICENSE)
![Frappe](https://img.shields.io/badge/Frappe-v15%20%7C%20v16-0089FF)
![ERPNext](https://img.shields.io/badge/ERPNext-v15%20%7C%20v16-0089FF)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB)
![Status](https://img.shields.io/badge/release-2-green)

</div>

---

## Why PSAK ID?

PSAK 118 *Penyajian dan Pengungkapan dalam Laporan Keuangan* (the Indonesian adoption of IFRS 18) replaces PSAK 201 and takes effect on 1 January 2027, with 2026 comparatives restated. ERPNext's standard Profit and Loss, Balance Sheet and Cash Flow reports do not present those categories and subtotals.

PSAK ID adds the PSAK 118 presentation on top of ERPNext's General Ledger. It only reads the ledger: posting, closing and ERPNext's own reports stay exactly as they are.

## Scope

> Release 1 is out as version 1.0.0 and release 2 as version 1.24.3: the statement of financial position, other comprehensive income, the statement of cash flows, the statement of changes in equity and management-defined performance measures. The compliance calendar, the first part of release 3, is out as version 1.28.2.

| Release | Scope |
|---|---|
| **1** | Per-company PSAK 118 policy, mapping of the Chart of Accounts to the PSAK 118 categories (with industry templates), a mapping check, the PSAK 118 statement of profit or loss with its three required subtotals and restated comparatives, a review and approval flow, and PDF / Excel export |
| **2** | Statement of financial position, statement of cash flows, statement of changes in equity, management-defined performance measures (MPM) |
| **3** | Compliance calendar, fiscal reconciliation for the annual corporate income tax return (Attachment 1), and regulatory exports |

## Features

- **Company Policy**: one per company. It holds the PSAK 118 adoption date, the main business activities (which move investing or financing lines into Operating), expense presentation (by function, by nature or mixed), the Other Items threshold, the threshold for other changes in equity, the default unit, the letter head and the statutory tax rate.
- **Report Lines**: the standard PSAK 118 statement of profit or loss, other comprehensive income, statement of financial position, statement of cash flows and statement of changes in equity.
  - Lines carry Indonesian and English labels. Profit or loss lines fall into the categories Operating, Investing, Financing, Income Tax and Discontinued Operations; financial position lines are assets, liabilities (current or non-current) or equity; other comprehensive income lines will not or may be reclassified to profit or loss.
  - The three required subtotals are operating profit or loss, profit or loss before financing and income taxes, and profit or loss. Total assets, total equity, total liabilities and equity and total comprehensive income are required too.
  - Subtotals are formulas, which can add the current or non-current lines of a category or the subtotal of another statement. You can add lines; the required subtotals are protected.
- **Account Mapping**: maps each account to a line from a start date. A mapping can be limited to a cost center, project, party or accounting dimension value, with a priority and an unconditional fallback.
  - Each operating expense also records its nature for the by-nature note.
  - Asset, liability and equity accounts go to a financial position line of their own category. Equity accounts name their equity component and, for reserves of other comprehensive income, the line their movements are presented in.
  - Each balance sheet account names the cash flow line of its movements, and optionally another line for decreases. Income and expense accounts name one only for a non-cash item or one presented outside operating activities, such as depreciation.
- **Mapping Templates**: five standard templates (services, trading, manufacturing, property, investment holding) map a company's accounts in one step by name, number or account type pattern, and you can add your own. Version 1.1 of the standard templates (`<Industry> (Standard 1.1)`) also maps the balance sheet of ERPNext's standard chart. Version 1.2 (`<Industry> (Standard 1.2)`) adds the cash flow lines, and **Complete Cash Flow Lines** fills them into the mappings already in force. An income or expense mapping outside operating profit that the template gives no line, such as a conditional mapping to income from investments, gets the default line of its activity (other investing or financing cash flows, interest paid for interest on borrowings, income taxes paid for income tax); review these defaults.
- **Mapping Control**: a report of what blocks a statement:
  - unmapped accounts, including balance sheet accounts with a balance;
  - entries that match no condition;
  - a difference to ERPNext's Profit and Loss;
  - in the first PSAK 118 year, the restated prior year;
  - conditional mappings of the same priority that put an account's balance on different lines;
  - warnings for Other Items above the threshold, and for such conflicting conditions when the account's entries net to nothing.
- **PSAK 118 Profit or Loss**: a report with monthly, quarterly or yearly columns.
  - Comparatives can be the same period last year or the prior year restated with this year's mappings.
  - Filters cover cost center and finance book, with amounts in full, thousands or millions and Indonesian, English or both labels.
  - Clicking an amount opens the General Ledger behind it.
  - Once equity accounts are mapped to other comprehensive income, the statement continues with other comprehensive income and total comprehensive income.
- **PSAK 118 Financial Position**: the statement of financial position on a date, with the prior fiscal year end as comparative.
  - Retained earnings include the profit or loss of the fiscal year so far, before or after a Period Closing Voucher.
  - The report checks that the statement balances and agrees with ERPNext's Balance Sheet, lists unmapped accounts and opens the General Ledger behind an amount.
- **PSAK 118 Cash Flows**: the statement of cash flows by the indirect method for a period, with the same period of the prior year as comparative.
  - Operating cash flows start from operating profit or loss. Balance sheet accounts present their movements on their cash flow line, gross when the mapping names a line for decreases.
  - Non-cash transactions, such as a lease, are left out and listed; the revaluation of cash is the effect of exchange rates.
  - The report checks closing cash against the ledger's cash and cash equivalents, lists accounts without a cash flow line and opens the General Ledger behind an amount.
- **PSAK 118 Changes in Equity**: the statement of changes in equity for a period, one column per component of equity, with the same period of the prior year as a block above it.
  - Profit or loss goes to retained earnings and other comprehensive income to the reserve of its accounts. A voucher of equity accounts only is a transfer between components; dividends and issues of shares follow the cash flow line of the equity account's mapping; anything else is other changes.
  - The report checks closing equity against the statement of financial position, per component too, and total comprehensive income against the statement of profit or loss and other comprehensive income, and opens the General Ledger behind an amount.
- **Management Performance Measure**: the definition of a management-defined performance measure (MPM, *ukuran kinerja tetapan manajemen*) that public communications use, such as an adjusted EBITDA.
  - It starts from a subtotal of the statement of profit or loss and excludes or includes report lines, accounts or natures of expense, each with its income tax effect: the statutory rate, a custom rate, or none with the reason.
  - The CFO approves a definition before any statement presents it. One whose result is a subtotal PSAK 118 already specifies, such as operating profit before depreciation, amortisation and impairment, is refused.
  - **Revise** replaces it from a later date and **Stop Using** ends it, both with the reason and explanation PSAK 118 requires. Earlier statements keep the version of their time.
- **Financial Statement**: a submittable package of PSAK 118 financial statements for one company and period: the statement of financial position, the statement of profit or loss and other comprehensive income, the statements of changes in equity and of cash flows (quarterly and annual packages, from the start of the fiscal year) and the notes.
  - It holds the notes column, the expenses by nature (when presenting by function), the transition reconciliation from PSAK 201 in the first year, the Other Items breakdown and the explanation of other changes in equity above the threshold.
  - It reconciles each approved performance measure to its subtotal, per line of the statement and with the income tax effects, for the period and its comparative. An amount adjusted twice or a subtotal the statement does not present blocks the review.
  - A workflow takes it from Draft to Under Review, Approval CFO and Final.
  - Approval needs the period closed in ERPNext and an unchanged ledger.
  - A Final statement is frozen and locks the mappings it used. Reopen keeps it as a cancelled version and creates an amendment.
- **Export**: a bilingual A4 PDF of the package (each statement on its own pages, letter head, running header, page numbers, DRAFT or CANCELLED watermark, approval sheet, and all performance measures in one note), an Excel workbook with a sheet per statement whose subtotals are formulas, and structured data in Excel or CSV.
- **Compliance Calendar**: the due dates of the reports a company must submit, for the next twelve months. It works for any company, also one that reports under SAK EP or SAK EMKM.
  - The company policy sets who has to report what: the legal form, whether the company is public, and the work of the public accountant on its interim statements. A limited company gets its annual tax return, general meeting and annual report to the Ministry of Law; a public company also its reports to OJK and IDX.
  - **Compliance Obligation** holds the rule of each due date with its regulation and the day it was last checked. Check them when a regulation changes: the app does not follow the regulators.
  - Record the submission with its receipt number or evidence, the deed date that the Ministry of Law's term counts from, or an extension of the tax return.
  - Accounting Heads and CFOs are reminded 14 days and three days before a due date, and when it has passed.
- **Fiscal Reconciliation**: the working paper for Attachment 1 (*Lampiran 1*) of the annual corporate income tax return, with the lines and columns of PER-11/PJ/2025. It works for any company, also one that reports under SAK EP or SAK EMKM.
  - The forms of the general (1A), manufacturing (1B), trading (1C), services (1D) and property (1H) sectors are installed. The other sectors are not.
  - **Fiscal Mapping** puts every account on a line of the form, per tax year. Suggestions come from the account's name, groups and type, and count only after the Accounting Head confirms them. **Fiscal Mapping Control** lists what is still open.
  - Amounts come from the General Ledger and must equal ERPNext's Profit and Loss and Balance Sheet. Purchases are worked back from the cost of goods sold and the inventory balances.
  - Staff enter the fiscal adjustments with their FPO and FNE codes, the kind of difference and an explanation. Adjustments never post to the ledger, and the app never fills in their amounts.
  - The head reviews it and the CFO approves it, which locks the fiscal mapping of that year. **Correct** keeps the approved version and starts a new one, also for a corrected return.
  - **Download Excel** gives a workbook in the order of the form, with formulas, to type the amounts into Coretax from.
- **Workspace** "PSAK 118" with number cards and shortcuts, opened from the PSAK ID tile on the apps screen.

Every statement total reconciles with ERPNext's Profit and Loss and Balance Sheet for the same company, period and filters, and the statement shows the differences, which must be zero. Closing cash agrees with the ledger's cash and cash equivalents, and closing equity with the statement of financial position. PSAK ID never writes to the General Ledger, journal entries or ERPNext's own reports.

## Roles

| Role | Can |
|---|---|
| PSAK ID - Accounting - Staff | Read the policy and mappings, prepare statements and fiscal reconciliations and submit them for review, record submissions and extensions in the compliance calendar |
| PSAK ID - Accounting - Head | Maintain the company policy, report lines, mappings and templates, confirm the fiscal mapping, define performance measures and compliance obligations, reopen a closed deadline, apply templates, review statements and fiscal reconciliations, send them to the CFO or back to draft, reopen a final statement, correct an approved reconciliation |
| PSAK ID - CFO | Approve performance measures or send them back, approve statements (Final) and fiscal reconciliations or return them to review, reopen a final statement, correct an approved reconciliation, record submissions and extensions in the compliance calendar |
| PSAK ID - Auditor | Read everything, including the change history of PSAK ID documents, and print or export |

The Accounting Head reviews what staff prepare, so the role does not create or edit draft statements or reconciliations. In a small company, give one person both the Staff and the Head roles.

The PSAK ID roles grant access to PSAK ID documents only. The statements and reports also read ERPNext's Company, accounts and ledger, so give each user an ERPNext role as well:

- give staff, heads and CFOs **Accounts User** or **Accounts Manager**;
- give auditors **Auditor**.

Limit a user to their companies with a User Permission on Company.

## Getting started

1. As the Accounting Head, create a **PSAK ID Company Policy** for the company: adoption date, main business activities, expense presentation, Other Items threshold, default unit and letter head.
2. Open a **PSAK ID Mapping Template** close to the company's business and choose **Apply to Company**. Pick a version 1.2 template to map the balance sheet and the cash flow lines too. Then map the remaining accounts in **PSAK ID Account Mapping**.
3. Run **PSAK ID Mapping Control** for the period and fix every blocking row.
4. Check the figures in **PSAK 118 Profit or Loss**, **PSAK 118 Financial Position**, **PSAK 118 Changes in Equity** and **PSAK 118 Cash Flows**.
5. If public communications use a performance measure of the company's own, define it as the head in **PSAK ID Management Performance Measure** and send it to the CFO for approval.
6. As staff or head, create a **PSAK ID Financial Statement** for the period, add note numbers and explain Other Items and other changes in equity above their thresholds. Then **Submit for Review**.
7. Close the period in ERPNext (Accounting Period, or a Period Closing Voucher for an annual statement). Then the head sends the statement to the CFO, who approves it.

For the compliance calendar, fill in the **Compliance Calendar** section of the company policy. Only the legal form is needed to start; add a holiday list, so that due dates move past public holidays. The deadlines appear in **PSAK ID Compliance Deadline**, as a list or a calendar.

For the fiscal reconciliation of the annual corporate income tax return:

1. As the head, choose the sector of Attachment 1 in the company policy, and list the parties that have a special relationship with the company under tax law.
2. Open **PSAK ID Fiscal Mapping**, choose **Suggest Mappings** for the tax year, then check the suggestions and confirm them. Map the accounts left over.
3. Run **PSAK ID Fiscal Mapping Control** and fix every row.
4. As staff, create a **PSAK ID Fiscal Reconciliation**, from the deadline of the tax return or the workspace, and enter the fiscal adjustments. Then **Submit for Review**.
5. After the CFO approves it, download the Excel workbook and type the amounts into Coretax. Record the submission on the deadline.

### Good to know

- **A measure used only inside the company is not an MPM.** PSAK 118 asks for the note only for measures used in public communications, such as the annual report, press releases or investor presentations.
- **Adjust the ledger, not the statement.** Corrections, including audit adjustments to the prior year, are journal entries in ERPNext. Post the prior year's audit adjustments before preparing the next year's statements, so that the restated comparatives include them.
- **Mappings are dated.** To reclassify an account, add a mapping with a later start date. A mapping used by a final statement cannot be changed. Restated comparatives use the mappings of the reporting period.
- **The cash flow statement uses the indirect method.** OJK rule VIII.G.7 asks public companies for the direct method, which PSAK ID does not offer yet. A public company needs to prepare that statement outside PSAK ID.
- **The fiscal reconciliation covers Attachment 1 only.** The main form, the other attachments, the tax due and the tax depreciation list are prepared outside PSAK ID. Coretax takes no import of Attachment 1, so its amounts are typed by hand.
- **Check the fiscal reconciliation with a tax adviser.** Suggested lines and hints on adjustment codes read account names; they are not tax advice.
- **The calendar is a reminder, not legal or tax advice.** Confirm the due dates that apply to your company with your adviser.
- **One statement per company, period and finance book.** To correct a Final statement, use **Reopen**: the final version is kept as cancelled and prints with a CANCELLED watermark.

## Compatibility

| Frappe / ERPNext | Branch | Python |
|---|---|---|
| v16 | `version-16` | 3.14 |
| v15 | `version-15` | 3.11+ |

ERPNext is required.

## Languages

English (source), Indonesian (`id`), Simplified Chinese (`zh`), Japanese (`ja`) and Arabic (`ar`, right-to-left). PSAK ID follows each user's language in Desk. A language must be enabled in **Language** on your site before users can pick it.

## Installation

```bash
# Pick the branch that matches your Frappe version: version-16 or version-15
bench get-app https://github.com/thinkspedia/frappe_psak_id --branch version-16
bench --site your-site.com install-app frappe_psak_id
```

### Uninstalling

```bash
bench --site your-site.com uninstall-app frappe_psak_id
bench remove-app frappe_psak_id
```

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Security problems: see [SECURITY.md](SECURITY.md).

## License

[GNU Affero General Public License v3.0](LICENSE). © Thinkspedia.
