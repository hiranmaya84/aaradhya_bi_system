"""Product & category intelligence calculations (clearly separating unreconciled dis.AMMMOUNT)."""

from __future__ import annotations

import numpy as np
import pandas as pd


def compute_product_analysis(
    lines_df: pd.DataFrame,
    total_customers: int,
    products_df: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """
    Aggregate matched invoice lines into product-level intelligence.
    All line amounts use dis.AMMMOUNT and are explicitly labelled as unreconciled.
    """
    cols = [
        "product_code",
        "product_name",
        "customers_purchasing",
        "customer_penetration_pct",
        "invoice_count",
        "unreconciled_line_amount",
        "last_recorded_purchase",
        "prior_3m_customers",
        "recent_3m_customers",
        "penetration_change_customers",
        "prior_3m_line_amount",
        "recent_3m_line_amount",
        "line_amount_trend_pct",
        "category",
        "therapeutic_category",
        "brand",
        "manufacturer",
        "product_form",
        "strength",
        "pack_size",
    ]
    if lines_df is None or lines_df.empty:
        return pd.DataFrame(columns=cols)

    df = lines_df.copy()
    df["invoice_date_dt"] = pd.to_datetime(df["invoice_date"], errors="coerce")
    df = df[df["invoice_date_dt"].notna()].copy()
    if df.empty:
        return pd.DataFrame(columns=cols)

    df["month"] = df["invoice_date_dt"].dt.to_period("M").astype(str)
    cutoff = df["invoice_date_dt"].max().normalize()
    complete_end = (
        (cutoff.to_period("M") - 1)
        if cutoff.day < cutoff.days_in_month
        else cutoff.to_period("M")
    )
    start_p = df["invoice_date_dt"].min().to_period("M")
    months = [str(p) for p in pd.period_range(start_p, complete_end, freq="M")]
    if not months:
        months = sorted(df["month"].unique().tolist())

    prior_months = set(months[-6:-3] if len(months) >= 6 else months[:-3])
    recent_months = set(months[-3:] if len(months) >= 3 else months)

    agg = (
        df.groupby("product_code", as_index=False)
        .agg(
            product_name=("product_name", "first"),
            customers_purchasing=("customer_code", "nunique"),
            invoice_count=("invoice_key", "nunique"),
            unreconciled_line_amount=("line_amount", "sum"),
            last_dt=("invoice_date_dt", "max"),
        )
    )
    agg["last_recorded_purchase"] = agg["last_dt"].dt.strftime("%Y-%m-%d")
    agg = agg.drop(columns=["last_dt"])

    denom = max(int(total_customers), 1)
    agg["customer_penetration_pct"] = (agg["customers_purchasing"] / denom * 100).round(1)

    prior_df = df[df["month"].isin(prior_months)]
    recent_df = df[df["month"].isin(recent_months)]

    p_agg = (
        prior_df.groupby("product_code", as_index=False).agg(
            prior_3m_customers=("customer_code", "nunique"),
            prior_3m_line_amount=("line_amount", "sum"),
        )
        if not prior_df.empty
        else pd.DataFrame(columns=["product_code", "prior_3m_customers", "prior_3m_line_amount"])
    )
    r_agg = (
        recent_df.groupby("product_code", as_index=False).agg(
            recent_3m_customers=("customer_code", "nunique"),
            recent_3m_line_amount=("line_amount", "sum"),
        )
        if not recent_df.empty
        else pd.DataFrame(columns=["product_code", "recent_3m_customers", "recent_3m_line_amount"])
    )

    out = agg.merge(p_agg, on="product_code", how="left").merge(r_agg, on="product_code", how="left")
    for c in ["prior_3m_customers", "recent_3m_customers"]:
        out[c] = pd.to_numeric(out[c], errors="coerce").fillna(0).astype(int)
    for c in ["prior_3m_line_amount", "recent_3m_line_amount"]:
        out[c] = pd.to_numeric(out[c], errors="coerce").fillna(0.0)

    out["penetration_change_customers"] = (
        out["recent_3m_customers"] - out["prior_3m_customers"]
    )
    out["line_amount_trend_pct"] = np.where(
        out["prior_3m_line_amount"] > 0,
        ((out["recent_3m_line_amount"] - out["prior_3m_line_amount"]) / out["prior_3m_line_amount"] * 100).round(1),
        np.nan,
    )

    master_cols = [
        "category",
        "therapeutic_category",
        "brand",
        "manufacturer",
        "product_form",
        "strength",
        "pack_size",
    ]
    if products_df is not None and not products_df.empty:
        pm = products_df[["code"] + [c for c in master_cols if c in products_df.columns]].drop_duplicates("code")
        out = out.merge(pm, left_on="product_code", right_on="code", how="left").drop(columns=["code"])

    for c in master_cols:
        if c not in out.columns:
            out[c] = ""
        out[c] = out[c].fillna("").astype(str)

    return out[cols].sort_values(
        ["customers_purchasing", "unreconciled_line_amount"], ascending=[False, False]
    )


def build_customer_product_matrix(
    lines_df: pd.DataFrame,
    cust_df: pd.DataFrame,
    *,
    top_n_products: int = 25,
    selected_codes: list[str] | None = None,
) -> pd.DataFrame:
    """
    Build a Customer x Product purchase matrix ('Purchased' vs 'Not recorded').
    Does not infer unmet demand or automatic opportunities for 'Not recorded' cells.
    """
    if lines_df is None or lines_df.empty or cust_df is None or cust_df.empty:
        return pd.DataFrame()

    top_products = (
        lines_df.groupby(["product_code", "product_name"], as_index=False)
        .agg(custs=("customer_code", "nunique"), amt=("line_amount", "sum"))
        .sort_values(["custs", "amt"], ascending=[False, False])
        .head(top_n_products)
    )
    if selected_codes:
        sub_lines = lines_df[lines_df["customer_code"].isin(selected_codes)].copy()
        sub_cust = cust_df[cust_df["code"].isin(selected_codes)].copy()
    else:
        sub_lines = lines_df.copy()
        sub_cust = cust_df.copy()

    prod_labels = {
        r.product_code: f"{r.product_name[:28]} ({r.product_code})"
        for _, r in top_products.iterrows()
    }
    filtered = sub_lines[sub_lines["product_code"].isin(prod_labels.keys())].copy()
    filtered["product_label"] = filtered["product_code"].map(prod_labels)

    counts = (
        filtered.groupby(["customer_code", "product_label"])["invoice_key"]
        .nunique()
        .unstack(fill_value=0)
    )
    all_cust_idx = sub_cust.sort_values("total_sales", ascending=False)["code"].tolist()
    counts = counts.reindex(index=all_cust_idx, fill_value=0)
    for col in prod_labels.values():
        if col not in counts.columns:
            counts[col] = 0
    counts = counts[list(prod_labels.values())]

    matrix = counts.apply(lambda col: col.map(lambda v: f"Purchased ({v})" if v > 0 else "Not recorded"))
    name_map = sub_cust.set_index("code")["customer_name"].to_dict()
    matrix.insert(0, "Customer", [f"{c} · {name_map.get(c, '')}" for c in matrix.index])
    return matrix.reset_index(drop=True)


def identify_product_insights(
    product_df: pd.DataFrame,
    cust_df: pd.DataFrame,
    *,
    narrow_breadth_threshold: int = 8,
) -> dict[str, pd.DataFrame]:
    """Identify broad-reach, niche, rising-penetration, declining products, and narrow-breadth accounts."""
    if product_df is None or product_df.empty:
        empty_p = pd.DataFrame()
        narrow = (
            cust_df[cust_df["product_breadth"] < narrow_breadth_threshold].copy()
            if cust_df is not None and not cust_df.empty
            else pd.DataFrame()
        )
        return {
            "broad_reach": empty_p,
            "niche": empty_p,
            "rising_penetration": empty_p,
            "declining_purchases": empty_p,
            "narrow_breadth_customers": narrow,
        }

    broad = product_df.sort_values(["customers_purchasing", "invoice_count"], ascending=False).head(25)
    niche = product_df[product_df["customers_purchasing"] <= 3].sort_values(
        ["unreconciled_line_amount", "invoice_count"], ascending=False
    ).head(25)
    rising = product_df[product_df["penetration_change_customers"] > 0].sort_values(
        ["penetration_change_customers", "recent_3m_customers"], ascending=False
    ).head(25)
    declining = product_df[
        pd.to_numeric(product_df["line_amount_trend_pct"], errors="coerce") <= -20
    ].sort_values("line_amount_trend_pct", ascending=True).head(25)
    narrow = (
        cust_df[cust_df["product_breadth"] < narrow_breadth_threshold]
        .sort_values(["total_sales", "product_breadth"], ascending=[False, True])
        .copy()
        if cust_df is not None and not cust_df.empty
        else pd.DataFrame()
    )
    return {
        "broad_reach": broad,
        "niche": niche,
        "rising_penetration": rising,
        "declining_purchases": declining,
        "narrow_breadth_customers": narrow,
    }
