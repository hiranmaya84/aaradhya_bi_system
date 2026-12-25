"""Tests for First Aid Box & Combo Kit Builder (4 price-tier presets, pricing & PDF)."""

from __future__ import annotations

import pandas as pd

from core.first_aid_kits import (
    FIRST_AID_KIT_PRESETS,
    build_first_aid_kit_pdf,
    build_first_aid_kit_quote,
)


def test_all_four_first_aid_presets_build_quote_and_pdf() -> None:
    rows = []
    for p in FIRST_AID_KIT_PRESETS.values():
        for it in p["items"]:
            rows.append(
                {
                    "product_code": it["code"],
                    "product_name": it["name"],
                    "company": "LEEFORD",
                    "packing": "1PC",
                    "balance_qty": 20.0,
                    "prate": 50.0,
                    "rate_ptr": 65.0,
                    "mrp": 120.0,
                }
            )
    cat_df = pd.DataFrame(rows).drop_duplicates(subset=["product_code"])

    for key in FIRST_AID_KIT_PRESETS:
        q = build_first_aid_kit_quote(None, snapshot_key="snap1", preset_key=key, catalog_df=cat_df)
        assert q["max_buildable_kits"] >= 6
        assert q["suggested_wholesale"] > q["total_cost"]
        assert q["profit_pct"] > 0
        pdf = build_first_aid_kit_pdf(q)
        assert pdf.startswith(b"%PDF")
