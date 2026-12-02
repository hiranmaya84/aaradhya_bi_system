# Aaradhya Continuous BI System — User & Report Guide

Welcome to **Aaradhya Retail Chemist Intelligence** (Aaradhya Pharmaceuticals, Padampur).  
This guide explains every downloadable report, interactive dashboard, scoring formula, threshold, and workflow available inside the application.

---

## 1. Core Principles & Data Rules

Every number in the application follows strict Marg ERP9 data integrity rules:

1. **Snapshot-Preserving Architecture:** Each Marg ERP9 export ZIP uploaded to the sidebar is hashed (SHA-256) and stored untouched in `snapshots/`. Duplicate uploads of the exact same ZIP are rejected automatically, while later exports create new snapshots so historical states remain auditable.
2. **Validated Revenue (`mdis.FINAL`):** Customer sales totals, monthly trends, growth decomposition, target attainment, and reorder cadence are calculated strictly from `mdis.csv` (`TYPE = 'S'`) using `mdis.FINAL` (final invoice payable amount).
3. **Unreconciled Product Lines (`dis.AMMMOUNT`):** Product-level sales, penetration, repeat stability, and cross-sell calculations use `dis.csv` (`dis.AMMMOUNT`). Because line-level discounts, taxes, and adjustments are not reconciled to `mdis.FINAL`, product values are always labelled **unreconciled** and never reported as validated revenue.
4. **Customer Code `AKYK` Exclusion vs. Accounting Completeness:**
   - **Commercial & Customer Intelligence:** `AKYK` is excluded before customer rankings, cohorts, monthly sales totals, product preferences, and legacy ledger CSV summaries.
   - **Accounting Reconciliation (`v1.7.1+`):** `AKYK` remains **included** in full Marg ledger control (`acgroup.csv` + `order.csv` + `gledger.csv`) so ledger reconciliation balances stay 100% complete.
5. **Complete-Month Cutoff Rule:** When comparing monthly growth or stability, the latest calendar month is included as a **complete month** only if the snapshot's `cutoff_date` is on the final day of that month (otherwise it is flagged as a partial/in-progress month).
6. **Verified Financial Risk Score Guardrail:** Customer financial risk scoring (`0–100`) is computed **strictly** for accounts whose Marg ledger closing balance and bill-wise pending balance (`pendings.csv` / `pend.csv` / `gledger.csv`) reconcile within `₹0.01` (`reconciliation_status = 'Reconciled'`). Financial risk scoring is disabled/withheld for mismatched, quarantined, or unreconciled accounts, and never uses sales volume.
7. **No Unverified Causation:** Behavioural scores, churn warnings, cross-sell prompts, and visit-to-sales associations highlight patterns for review—they never claim proof of customer motivation, satisfaction, or competitor activity.

---

## 2. Reports & Alerts Quick Reference

All structured reports can be previewed on screen, exported to **Multi-Sheet Excel (`.xlsx`)** and **Formatted PDF (`.pdf`)**, optionally emailed via SMTP, and logged to **Report History** under **Reports & Alerts**.

| Report Name | Recommended Cadence | Primary Users | Key Focus |
| --- | --- | --- | --- |
| **Quick management summary & alert register** | Daily / Weekly / Monthly | Management, Sales Manager | Period KPIs (`Daily` / `Weekly` / `Monthly`), decline slider alerts (`TXT` + `CSV`) |
| **Daily business summary** | Daily | Management, Sales Manager | Customer decline/recency alerts, top 25 customers, visit count |
| **Customer attention report** | Daily | Sales Manager, Sales Rep | Inactive (>30d / >60d) and declining customers needing immediate calls/visits |
| **Sales performance report** | Weekly | Management, Sales Manager | Weekly & monthly trends, Top 10 / Top 20 customer concentration, top 20 accounts |
| **Customer growth report** | Weekly | Management, Sales Manager | Growth Opportunity Ranking (`growth_score`), behavioural score, breadth, 3-month trend |
| **Product intelligence report** | Weekly | Management, Purchase/Category Lead | Top 100 matched SKUs by unreconciled `dis.AMMMOUNT`, customer penetration, overrides |
| **Inventory stock & expiry report** | Weekly | Management, Purchase Lead, Sales Manager | Stock movement reconciliation, slow/non-moving velocity, stock coverage, separated expired vs near-expiry batches |
| **Territory coverage report** | Weekly | Sales Manager, Sales Rep | Area/territory visit coverage gaps (`No completed visit`, `>60 days`) & planning priority |
| **Accounting & receivables reconciliation report** | Weekly | Administrator, Management, Accounts | Reconciled debtor balances, 6-bucket `DUEDATE` ageing, Financial Risk Score, exceptions, collection commitments |
| **Saturday evening management status report** | Weekly | Management, Administrator | Consolidated weekly digest covering Business Health, Credit Health, and Product Expiry Status |
| **Monthly management review** | Monthly | Management, Administrator | Monthly & quarterly revenue summary plus customer behavioural segment breakdown |
| **Sales team activity report** | Monthly | Sales Manager, Management | Rep-wise visits, completed calls, order values, outcomes, and open follow-up register |

---

## 3. Detailed Guide to Every Report (How to Read & Use Them)

### 3.1 Quick Management Summary & Alert Register (`TXT` + `CSV`)
- **Where to find it:** **Reports & Alerts → Quick management summary & alert register**
- **Controls:**
  - **Reporting period:** `Daily operations` (latest day vs snapshot), `Weekly review` (trailing 7-day invoice window ending at snapshot cutoff), or `Monthly review` (latest complete month).
  - **Decline slider (`alert_drop`, default `20%`):** Flags customers whose recent 3-month sales dropped at or below `-alert_drop%` vs the prior 3 months, or whose `days_since` purchase exceeds recency thresholds.
- **How to use it:**
  1. Choose `Daily operations` in the morning standup, `Weekly review` on Mondays, or `Monthly review` at month-end.
  2. Download the **Alert register CSV** for quick WhatsApp/field call distribution, or **Management report (TXT)** for a clean plain-text daily/weekly digest showing recorded sales, invoice counts, completed visits, and due follow-ups.

---

### 3.2 Daily Business Summary (`Daily`)
- **Excel Sheets / PDF Tables:**
  - `Management Alerts`: Customers triggering the selected decline percentage or recency alert rules.
  - `Top Customers`: Top 25 customers sorted by snapshot `total_sales`, with `segment`, `invoice_count`, and `days_since`.
- **Summary KPIs:** Snapshot totals, Period sales/invoices/customers, Customer alerts count, Visit records count.
- **How to use it:**
  1. Review the top-line daily KPIs against yesterday's run.
  2. Check `Management Alerts` for high-value accounts whose `days_since` jumped or 3-month sales fell.
  3. Cross-check whether field visits have already been scheduled in **Sales Team & Territory → Visit planner & activity**.

---

### 3.3 Customer Attention Report (`Daily`)
- **Excel Sheets / PDF Tables:**
  - `Management Attention List`: Customers filtered by attention rules (`days_since`, declining trend, reactivation priority), sorted by `days_since` descending then `growth_score` descending, including `city`, `area`, `last_purchase`, `segment`, and `management_reason`.
- **How to use it:**
  1. Group rows by `area` / `city` before dispatching field reps to a route.
  2. Prioritize accounts with high historical `total_sales` or high `growth_score` whose `management_reason` shows `>30` or `>60` days without an order.
  3. Log outreach outcomes in **Action Centre** or **Visit planner & activity** so the same customer is not contacted repeatedly without context.

---

### 3.4 Sales Performance Report (`Weekly`)
- **Excel Sheets / PDF Tables:**
  - `Weekly Sales Trend`: Week-by-week invoice revenue (`mdis.FINAL`), invoice counts, and active customer counts.
  - `Monthly Sales Trend`: Month-by-month revenue, invoices, and active customers.
  - `Top 20 Customers`: Largest 20 chemists by `total_sales`, `sales_share_pct`, and `invoice_count`.
- **Summary KPIs:** `Top 10 concentration` (%) and `Top 20 concentration` (%).
- **How to use it:**
  1. Track whether Top 10 / Top 20 share is becoming over-concentrated (high dependency risk if a single top chemist drops off).
  2. Inspect `Weekly Sales Trend` dips right after price changes, stock-outs, or seasonal shifts.
  3. Cross-check top 20 customers against **Customer Intelligence → Reorder cadence** to ensure anchor buyers are ordering on cycle.

---

### 3.5 Customer Growth Report (`Weekly`)
- **Excel Sheets / PDF Tables:**
  - `Growth Opportunity Ranking`: All active customers ranked by `growth_rank`, displaying `growth_score`, `behaviour_score`, `total_sales`, `trend_pct` (3-month vs prior 3-month %), and `product_breadth` (unique SKUs purchased).
- **How `growth_score` is calculated (`0–100`):**
  - `30%` 3-month sales trend (`trend_score`)
  - `20%` SKU breadth (`log1p(product_breadth)` relative to top breadth)
  - `15%` Purchase recency (`recency_score`)
  - `15%` Monthly consistency
  - `20%` Average monthly frequency
- **How to use it:**
  1. Target top-ranked accounts with narrow `product_breadth` (<8 SKUs) for structured cross-sell discussions (pair with **Product Intelligence → Basket affinity & cross-sell gaps**).
  2. Compare `growth_score` against `behaviour_score` to spot emerging chemists growing rapidly from a moderate base.

---

### 3.6 Product Intelligence Report (`Weekly`)
- **Excel Sheets / PDF Tables:**
  - `Product Intelligence (Unreconciled dis.AMMMOUNT)`: Top 100 products ranked by unreconciled line amount, with SKU code, product name/category (incorporating any approved manual overrides from `product_catalog_overrides`), active customer count, penetration %, and invoice frequency.
- **Important Caveat:** Line totals come from `dis.AMMMOUNT` and **never** represent validated net invoice revenue (`mdis.FINAL`).
- **How to use it:**
  1. Monitor category/SKU customer penetration to spot hero products with wide reach vs niche lines bought by only a few chemists.
  2. If product names or categories need standardization for internal reporting, record an approved mapping under **Product Intelligence → Product analysis & matrix** (preserved across future snapshot imports).

---

### 3.6b Inventory Stock & Expiry Report (`Weekly`)
- **Excel Sheets / PDF Tables:**
  - `Inventory Stock Control`: Product-level opening, purchase, sales, returns, actual vs expected closing quantities, `quantity_confidence`, velocity class (`Fast moving`, `Moving`, `Slow moving`, `Non-moving`), coverage days, and suggested reorder quantities.
  - `Batch Expiry Exposure`: Positive-stock batches in `Expired`, `0–30 days`, `31–60 days`, `61–90 days`, and `Unknown` buckets with validated `batch_value` where `PRATE`/`LPRATE` cost is valid.
- **How to use it:**
  1. Keep `Expired` stock strictly isolated from near-expiry `0–30 day` batches when assigning field or supplier return actions.
  2. Review `Critical` stock-outs and `Suggested Reorder Qty` before ordering.
  3. Investigate negative stock and movement mismatches under **Inventory Intelligence**.

---

### 3.7 Territory Coverage Report (`Weekly`)
- **Excel Sheets / PDF Tables:**
  - `Territory Coverage Summary`: Area/territory rollup sorted by `no_completed_visit` and `over_60_days` unvisited counts.
  - `Customer Coverage Detail`: Account-level territory, `assigned_rep`, `visit_coverage_status`, `planning_priority`, and `days_since_completed_visit`.
- **How to use it:**
  1. Identify territories with the highest `no_completed_visit` or `over_60_days` gap every Monday.
  2. Assign unmapped customers to representatives under **Sales Team & Territory → Visit planner & activity** (`customer_assignments`).
  3. Build weekly beat plans directly from `planning_priority`.

---

### 3.8 Accounting & Receivables Reconciliation Report (`Weekly`)
- **Prerequisite:** Run a full Marg accounting reconciliation under **Customer Intelligence → Accounting & receivables reconciliation** (using a Marg ZIP containing `acgroup.csv`, `order.csv`, `gledger.csv`, `pendings.csv`, `pend.csv`).
- **Excel Sheets / PDF Tables:**
  - `Verified Customer Receivables & Risk`: Up to 150 **strictly Reconciled** debtor accounts (`C6`, `C6z`, `C6ý`), showing `ledger_closing`, `open_bill_outstanding`, 6 `DUEDATE` ageing buckets (`Current`, `1–30`, `31–60`, `61–90`, `90+`), `financial_risk_score`, and `financial_risk_band`.
  - `Reconciliation Exception Register`: Unresolved ledger/bill differences, quarantined `INVTYPE=X` / duplicate / blank-VCN / missing-`DUEDATE` items, and structured diagnostics (e.g. `STAPKZ` missing bill tracking, `AKYH` purchase/GST offset notes).
  - `Collection Commitments`: Logged payment promises (`Open`, `Honoured`, `Partial`, `Broken`) with promised dates, amounts, actual receipts, and assigned reps.
- **How to use it:**
  1. Review **Summary metrics** (`Reconciled debtor accounts` vs total debtors and `Total debtor ledger balance`) to confirm reconciliation completeness before sharing credit numbers.
  2. Follow up first on `Reconciled` accounts with high `bucket_90_plus` overdue exposure or `Broken` commitments.
  3. Clear items in `Reconciliation Exception Register` using audited receipt/credit allocations or adjustments inside the **Accounting & receivables reconciliation** tab—never assume risk status for an `Exception` account (`financial_risk_score` stays hidden until reconciled).

---

### 3.8b Saturday evening management status report (`Weekly`)
- **Automated Schedule:** Compiled and shared automatically every Saturday evening by the server scheduler (configurable under **Reports & Alerts → Saturday Evening Management Status Report**).
- **Excel Sheets / PDF Tables / Digest:**
  - `Business Health — Top Growth & Declining Accounts`: Active vs dormant customer counts, stores declining `>=20%`, and weekly visit execution totals.
  - `Credit Health — High-Risk Reconciled Receivables`: Verified closing balance, `1–90+d` overdue ageing exposure, critical/high risk parties, and collection commitments (`Open / Broken`).
  - `Product Expiry Status (Expired & 0-90d Batches)`: Positive-stock batches already expired or expiring in `0–30`, `31–60`, and `61–90` days with `batch_value` at risk.
- **How to use it:** Review the automated Saturday evening digest via WhatsApp, Email PDF, or in-app Management alerts to prioritize Monday morning collections and near-expiry liquidation drives.

---

### 3.9 Monthly Management Review (`Monthly`)
- **Excel Sheets / PDF Tables:**
  - `Monthly Sales Summary`: Complete and partial-month validated revenue, invoice counts, and customer counts.
  - `Quarterly Summary`: Quarter-by-quarter totals.
  - `Customer Segmentation`: Customer count and revenue split across the 5 behavioural segments (`Core regular`, `Growth customer`, `Developing customer`, `At-risk / nurture`, `Reactivation priority`).
- **How to use it:**
  1. Present `Quarterly Summary` and `Monthly Sales Summary` in monthly leadership reviews.
  2. Watch migration between `Core regular` and `At-risk / nurture` / `Reactivation priority` to judge overall portfolio retention health.

---

### 3.10 Sales Team Activity Report (`Monthly`)
- **Excel Sheets / PDF Tables:**
  - `Representative Activity`: Per-rep visit totals, completed vs scheduled/cancelled counts, recorded order values, and completion rates.
  - `Follow-up Register`: Scheduled next follow-up tasks (`Pending`, `Completed`, `Overdue`) with priority, assignee, and closure timestamps.
- **How to use it:**
  1. Review rep completion ratios and overdue follow-ups during monthly team coaching.
  2. Pair with **Sales Team & Territory → Visit-to-sales conversion** and **Targets & quota attainment** to compare field effort against actual `mdis.FINAL` revenue quotas.

---

## 4. Scores, Thresholds & In-App Alerts Explained

### 4.1 Behavioural Score (`0–100`) & Segments
- **Weights:** `30%` Recency + `25%` Frequency + `20%` Monthly Consistency + `25%` 3-Month Trend.
- **Recency points:** `≤14d = 100`, `15–30d = 85`, `31–45d = 65`, `46–60d = 40`, `61–90d = 15`, `>90d = 0`.
- **Segment mapping:**
  - `days_since > 60` → **Reactivation priority**
  - `behaviour_score >= 80` → **Core regular**
  - `behaviour_score >= 65` → **Growth customer**
  - `behaviour_score >= 45` → **Developing customer**
  - Otherwise → **At-risk / nurture**

### 4.2 Reorder Cadence & Early Churn (`v1.7.0+`)
- Calculated for repeat buyers with at least `reorder_min_invoices` (`3` by default, configurable in `Settings & Administration`).
- Compares `days_since` last purchase against the customer's **median inter-order gap** multiplied by `reorder_overdue_factor` (`1.5x` by default):
  - **On cycle** → within expected gap
  - **Due soon** → approaching expected reorder date
  - **Overdue reorder** / **Early churn risk** → past `1.5 × median gap`

### 4.3 Verified Financial Risk Score (`0–100`, `v1.8.0+`)
- Computed **only** for `Reconciled` accounts (`reconciliation_status == 'Reconciled'`), using:
  - Bill-wise `DUEDATE` ageing severity (`Current` through `90+ days`)
  - Historical `pend.csv` receipt lag punctuality (`avg_days_to_pay` / `median_days_to_pay` / `payment_punctuality_pct`)
  - Overdue exposure & `order.LIMIT` credit utilisation (`credit_utilization_pct`)
  - Broken collection commitments (`broken_commitments_count`)
- **Zero sales-volume bias:** A small chemist who pays on time scores healthy; a large chemist with 90+ day unpaid bills or broken promises scores high risk.

### 4.4 In-App Alert Categories
Alerts are deduplicated per snapshot/entity and can be filtered by status (`Active`, `Acknowledged`) and severity (`Critical`, `High`, `Medium`, `Info`):
- `Sudden decline in recorded sales`
- `Customer inactive beyond threshold`
- `Customer reactivated` / `New customer recorded`
- `Major customer sales decline`
- `Reorder cycle overdue`
- `Follow-up overdue`
- `Snapshot import failure` / `Data quality warning`
- `Receivables 90+ days overdue` (legacy ledger) / `Verified receivables 90+ days overdue` (accounting reconciliation)
- `Accounting reconciliation exception`
- `Collection commitment broken`

---

## 5. Role-Based Access & Operational Workflows

| Role | Navigation & Capabilities |
| --- | --- |
| **Administrator** | All sections including `Settings & Administration`, user CRUD, password resets, `Data & Audit Centre`, snapshot deletion, full backup & restore |
| **Management** | All business intelligence, reports, alerts, audit viewing, threshold changes, snapshot import, target/visit management (no user management or backup restore) |
| **Sales Manager** | `Management Dashboard`, `Customer Intelligence`, `Product Intelligence`, `Sales Team & Territory`, `Action Centre`, `Reports & Alerts`, `Help & Report Guide` + targets & visits |
| **Sales Representative** | `Management Dashboard`, `Customer Intelligence`, `Sales Team & Territory`, `Action Centre`, `Help & Report Guide` + field visit logging |
| **Read-only** | `Management Dashboard`, `Sales Intelligence`, `Reports & Alerts`, `Help & Report Guide` (view & export only) |

---

## 6. Troubleshooting & FAQ

- **Why do product amounts differ from Management Dashboard total sales?**  
  Management Dashboard and Customer sales use reconciled invoice headers (`mdis.FINAL`), whereas Product Intelligence sums invoice line amounts (`dis.AMMMOUNT`), which do not reflect header-level discounts, credit adjustments, or tax rounding.
- **Why does an account show "Financial risk score disabled / ineligible"?**  
  To comply with Section 10 accounting integrity controls, financial risk scoring is withheld whenever an account has an unresolved ledger-to-bill difference (`> ₹0.01`), missing `DUEDATE`, quarantined `INVTYPE=X`/duplicate records, or has not yet had a Marg accounting reconciliation run.
- **Why are my login credentials missing after extracting a new release ZIP?**  
  Release ZIPs exclude runtime databases so your existing production data is never overwritten. Copy your existing `data/` and `snapshots/` folders into the new version directory (or restore a verified full backup ZIP under `Data & Audit Centre`). Schema migrations upgrade automatically with an online pre-migration backup.
- **How do I recover Administrator access if locked out locally?**  
  Run on the host machine inside the app folder:  
  `python scripts/recover_admin.py --username <your-username>`
- **How do field representatives use the Mobile Field Companion?**  
  Open `http://<office-LAN-or-Tailscale-IP>:8501/mobile/` on Android/iOS Chrome or Safari while connected to office Wi-Fi/Tailscale, sign in once to download your assigned chemist Field Pack for offline use, log visits/follow-ups/collection promises in the field, and sync automatically on reconnect. Inside the main desktop/tablet app, select **Mobile Field App** (or open `http://<host>:8501/?mode=mobile`).
