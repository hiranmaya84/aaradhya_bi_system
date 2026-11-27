# Aaradhya Retail Chemist Intelligence – v1.5

Standalone local Streamlit application for Marg ERP9 ZIP exports. v1.5 adds Automated Business Reports & Management Alerts: daily/weekly/monthly report views, configurable transaction-derived sales-decline alerts, due follow-up counts, field activity summaries, and TXT/CSV exports.

## Run on Windows
1. Extract this ZIP.
2. Install Python 3.10 or newer.
3. Double-click `run_windows.bat`.
4. Open the local address shown by Streamlit.

## Run on macOS/Linux
Run `chmod +x run_mac_linux.sh` then `./run_mac_linux.sh`.

The first launch imports the bundled initial Marg export if the database is empty. Upload future Marg export ZIPs from the sidebar. Preserve `data/` and `snapshots/` when upgrading; back them up regularly.

This app is local-only; it is not cloud hosted or connected to Marg ERP9. Visit entries are manually recorded. Visit-reported order values are not verified sales. Credit scoring remains disabled. Customer code AKYK is excluded from customer calculations. Product line values from dis.AMMMOUNT remain subject to accounting-stage uncertainty.

## v1.5 report definitions
- Daily operations report: totals for the selected snapshot, alongside current manually recorded visit/follow-up counts.
- Weekly review: invoices dated in the final seven calendar days through the selected snapshot cutoff.
- Monthly review: latest complete month available in the selected snapshot.
- Alerts: customer recency and optional sales-trend thresholds; alerts are prompts for review, not evidence of customer motivation or satisfaction.
- TXT management report and CSV alert register can be downloaded from the Reports & management alerts tab.

For upgrades from v1.4, preserve the existing `data/` and `snapshots/` folders and replace the application files.
