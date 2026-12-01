# Database Schema & Migration Reference (v2.1.0)

SQLite database path: `data/aaradhya_intelligence.sqlite` (`PRAGMA foreign_keys = ON`).

## Schema Migrations (`schema_migrations`)

| Version | Description | Key Objects |
| --- | --- | --- |
| **1** | v1.5 baseline tables & query indexes | `snapshots`, `customer_metrics`, `monthly_sales`, `product_preferences`, `invoice_sales`, `field_visits`, `idx_snapshots_uploaded`, `idx_invoice_sales_snap_cust_date`, `idx_field_visits_cust_status_date` |
| **2** | Normalized masters, lines & audit tables | `customers`, `products`, `invoice_lines`, `import_audit`, `app_settings`, `audit_log` (+ `import_audit` backfill from `snapshots`) |
| **3** | Product intelligence & manual overrides | `product_metrics`, `product_catalog_overrides` |
| **4** | Action Centre & Opportunity Register | `actions` (partial unique index `idx_actions_active_dedup`), `action_history`, `opportunities` |
| **5** | Sales team assignments & follow-ups | `field_visits` columns (`territory`, `priority`, `followup_status`, `followup_closed_at`), `customer_assignments`, `visit_followups`, `visit_sales_conversion` |
| **6** | Alerts, report history & users | `alerts` (partial unique index `idx_alerts_active_dedup`), `report_history`, `users` |
| **7** | v1.7 sales targets & ledger reconciliation | `sales_targets` (`idx_targets_scope_period`), `ledger_imports`, `customer_receivables` (`idx_receivables_ledger_band`) |
| **8** | v1.7.1 accounting reconciliation controls & audit trail | `financial_reconciliation_runs`, `financial_account_controls`, `financial_open_items` (`idx_fin_open_items_run_acc`), `financial_adjustments`, `financial_allocations`, `financial_reconciliation_exceptions`, `financial_customer_metrics` (`idx_fin_cust_metrics_run_status`) |
| **9** | v1.8.0 collection commitments & financial risk scoring | `collection_commitments` (`idx_coll_commitments_acc_status`), `financial_customer_metrics` payment lag, credit limit utilisation, & verified score columns |
| **10** | v1.9.0 Phase 1 data governance, unit conversions & calculation audit | `product_unit_conversions` (`idx_unit_conv_prod_status`), `module_config`, `calculation_audit` (`idx_calc_audit_snap_mod`), `snapshot_data_quality` (`idx_snap_dq_key`) |
| **11** | v2.0.0 Phase 2 inventory, batch expiry & movements | `inventory_products` (`idx_inv_prod_snap_class`), `inventory_batches` (`idx_inv_bat_snap_bucket`), `inventory_movements` (`idx_inv_mov_snap_prod`) |
| **12** | v2.0.0 Phases 3–6 sales cycles, rep scorecard, collection & command centre | `sales_metrics` (`idx_sales_metrics_snap_period`), `customer_sales_cycles`, `rep_performance_metrics`, `bi_alerts` (`idx_bi_alerts_active_dedup`), `bi_action_log`, `bi_targets` |
| **13** | v2.1.0 supporting mobile field companion & offline sync ledger | `mobile_sessions` (`idx_mobile_sessions_user`), `mobile_sync_log` (`client_uuid UNIQUE`, `idx_mobile_sync_user_time`) |
| **14** | v2.1.0 administrator impersonation tracking on mobile sessions | `mobile_sessions.impersonated_by_user_id` |

## Table Summary

- **Snapshot & Core Analytics:** `snapshots`, `customers`, `products`, `invoice_sales` (`mdis.FINAL`), `invoice_lines` (unreconciled `dis.AMMMOUNT`), `customer_metrics`, `monthly_sales`, `product_preferences`, `product_metrics`, `product_catalog_overrides`.
- **Operations, Field Sales & Quotas:** `field_visits`, `customer_assignments`, `visit_followups`, `visit_sales_conversion`, `sales_targets`, `collection_commitments`, `actions`, `action_history`, `opportunities`.
- **Accounting Reconciliation, Ledger & Security:** `financial_reconciliation_runs`, `financial_account_controls`, `financial_open_items`, `financial_adjustments`, `financial_allocations`, `financial_reconciliation_exceptions`, `financial_customer_metrics`, `ledger_imports`, `customer_receivables`, `alerts`, `report_history`, `import_audit`, `app_settings`, `users`, `audit_log`, `schema_migrations`.
