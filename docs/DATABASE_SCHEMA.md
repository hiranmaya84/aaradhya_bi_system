# Database Schema & Migration Reference (v1.6)

SQLite database path: `data/aaradhya_intelligence.sqlite` (`PRAGMA foreign_keys = ON`).

## Schema Migrations (`schema_migrations`)

| Version | Description | Key Objects |
| --- | --- | --- |
| **1** | v1.5 baseline tables & query indexes | `snapshots`, `customer_metrics`, `monthly_sales`, `product_preferences`, `invoice_sales`, `field_visits`, `idx_snapshots_uploaded`, `idx_invoice_sales_snap_cust_date`, `idx_field_visits_cust_status_date` |
| **2** | Normalized masters, lines & audit tables | `customers`, `products`, `invoice_lines`, `import_audit`, `app_settings`, `audit_log` (+ `import_audit` backfill from `snapshots`) |
| **3** | Product intelligence & manual overrides | `product_metrics`, `product_catalog_overrides` |
| **4** | Action Centre & Opportunity Register | `actions` (partial unique index `idx_actions_active_dedup`), `action_history`, `opportunities` |
| **5** | Sales team assignments & follow-ups | `field_visits` columns (`territory`, `priority`, `followup_status`, `followup_closed_at`), `customer_assignments`, `visit_followups`, `visit_sales_conversion` |
| **6** | Alerts, report history & optional RBAC | `alerts` (partial unique index `idx_alerts_active_dedup`), `report_history`, `users` |

## Table Summary

- **Snapshot & Core Analytics:** `snapshots`, `customers`, `products`, `invoice_sales` (`mdis.FINAL`), `invoice_lines` (unreconciled `dis.AMMMOUNT`), `customer_metrics`, `monthly_sales`, `product_preferences`, `product_metrics`, `product_catalog_overrides`.
- **Operations & Field Sales:** `field_visits`, `customer_assignments`, `visit_followups`, `visit_sales_conversion`, `actions`, `action_history`, `opportunities`.
- **Governance & Reporting:** `alerts`, `report_history`, `import_audit`, `app_settings`, `users`, `audit_log`, `schema_migrations`.
