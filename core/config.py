"""YAML configuration loader with safe defaults for Aaradhya Continuous BI System."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml

APP_VERSION = "3.0.0"
APK_FILENAME = f"AaradhyaFieldCompanion-v{APP_VERSION}.apk"
RELEASE_ROOT_NAME = f"aaradhya_bi_system_v{APP_VERSION}"

DEFAULT_CONFIG: dict[str, Any] = {
    "thresholds": {
        "attention_days": 30,
        "dormant_days": 60,
        "critical_inactive_days": 90,
        "decline_threshold_pct": 20.0,
        "moderate_decline_pct": 5.0,
        "growth_threshold_pct": 20.0,
        "new_customer_window_days": 30,
        "reactivated_gap_days": 60,
        "narrow_breadth_threshold": 8,
        "dedup_cooldown_days": 14,
        "default_action_due_days": 7,
        "reorder_overdue_factor": 1.5,
        "reorder_min_invoices": 3,
    },
    "reporting": {
        "default_period": "Daily operations",
        "matrix_top_products": 25,
    },
    "data_quality": {
        "high_confidence_min": 95.0,
        "review_confidence_min": 80.0,
    },
    "inventory": {
        "expiry_critical_days": 30,
        "expiry_high_days": 60,
        "expiry_medium_days": 90,
        "expiry_review_days": 180,
        "slow_moving_window_days": 90,
        "fast_moving_min_days": 8,
        "moving_min_days": 4,
        "slow_moving_min_days": 1,
        "stock_coverage_warning_days": 30,
        "stock_coverage_critical_days": 14,
        "estimated_lead_time_days": 7,
        "safety_stock_days": 14,
    },
    "rep_scorecard": {
        "visit_productivity_window_days": 14,
        "weight_sales_achievement": 30,
        "weight_customer_coverage": 20,
        "weight_productive_visit": 15,
        "weight_acquisition_reactivation": 10,
        "weight_collection_performance": 15,
        "weight_followup_completion": 10,
    },
    "collections": {
        "high_overdue_threshold": 25000.0,
        "critical_overdue_threshold": 75000.0,
        "commitment_overdue_grace_days": 1,
    },
    "field_ops": {
        "default_geofence_radius_m": 150,
        "warn_credit_utilization_pct": 85.0,
        "block_orders_on_critical_credit": False,
    },
    "business_rules": {
        "monthly_sales_target": 900000.0,
        "fy_target_months": 12,
        "fy_label": "FY2627",
        "collection_target_min_days": 30,
        "smooth_run_max_overdue_days": 60,
        "must_collect_min_days": 90,
        "stock_dilution_max_days": 60,
        "stock_age_60_90_discount_pct": 5.0,
        "stock_age_90_plus_discount_pct": 8.0,
        "near_expiry_3m_discount_pct": 10.0,
    },
    "marg_schema": {
        "mapping_version": "1.9.0",
        "tables": {},
    },
}


def load_config(config_path: Path | None = None) -> dict[str, Any]:
    """Load config.yaml merged onto safe defaults."""
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    path = config_path or (Path(__file__).resolve().parent.parent / "config.yaml")
    if not path.exists():
        return cfg
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return cfg
    if isinstance(raw, dict):
        for section, vals in raw.items():
            if isinstance(vals, dict) and isinstance(cfg.get(section), dict):
                cfg[section].update(vals)
            else:
                cfg[section] = vals
    return cfg
