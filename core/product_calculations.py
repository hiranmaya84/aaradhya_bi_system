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


def compute_product_repeat_stability(
    lines_df: pd.DataFrame,
    *,
    min_customers: int = 2,
) -> pd.DataFrame:
    """
    Measure SKU replenishment consistency across customers and months.
    Line amounts remain unreconciled dis.AMMMOUNT indicators.
    """
    cols = [
        "product_code",
        "product_name",
        "customers_purchasing",
        "repeat_customers",
        "repeat_rate_pct",
        "invoice_count",
        "distinct_months_sold",
        "avg_invoices_per_customer",
        "unreconciled_line_amount",
        "stability_band",
    ]
    if lines_df is None or lines_df.empty:
        return pd.DataFrame(columns=cols)

    df = lines_df.copy()
    df["invoice_dt"] = pd.to_datetime(df["invoice_date"], errors="coerce")
    df = df[df["invoice_dt"].notna()].copy()
    if df.empty:
        return pd.DataFrame(columns=cols)
    df["month"] = df["invoice_dt"].dt.to_period("M").astype(str)

    cust_prod = (
        df.groupby(["product_code", "customer_code"], as_index=False)["invoice_key"]
        .nunique()
        .rename(columns={"invoice_key": "cust_inv_cnt"})
    )
    rep_agg = (
        cust_prod.groupby("product_code", as_index=False)
        .agg(
            repeat_customers=("cust_inv_cnt", lambda s: int((s >= 2).sum())),
        )
    )

    agg = (
        df.groupby("product_code", as_index=False)
        .agg(
            product_name=("product_name", "first"),
            customers_purchasing=("customer_code", "nunique"),
            invoice_count=("invoice_key", "nunique"),
            distinct_months_sold=("month", "nunique"),
            unreconciled_line_amount=("line_amount", "sum"),
        )
        .merge(rep_agg, on="product_code", how="left")
    )
    agg["repeat_customers"] = agg["repeat_customers"].fillna(0).astype(int)
    agg["repeat_rate_pct"] = (
        agg["repeat_customers"] / agg["customers_purchasing"].clip(lower=1) * 100.0
    ).round(1)
    agg["avg_invoices_per_customer"] = (
        agg["invoice_count"] / agg["customers_purchasing"].clip(lower=1)
    ).round(2)

    agg = agg[agg["customers_purchasing"] >= max(int(min_customers), 1)].copy()
    if agg.empty:
        return pd.DataFrame(columns=cols)

    def _band(r) -> str:
        if r["repeat_rate_pct"] >= 50.0 and r["distinct_months_sold"] >= 4:
            return "Core anchor SKU"
        if r["repeat_rate_pct"] >= 25.0 and r["distinct_months_sold"] >= 2:
            return "Steady repeat"
        if r["repeat_customers"] >= 1:
            return "Occasional / seasonal"
        return "One-off"

    agg["stability_band"] = agg.apply(_band, axis=1)
    return (
        agg[cols]
        .sort_values(["repeat_customers", "invoice_count", "unreconciled_line_amount"], ascending=False)
        .reset_index(drop=True)
    )


def compute_product_basket_affinity(
    lines_df: pd.DataFrame,
    *,
    min_co_invoices: int = 3,
    top_n: int = 40,
) -> pd.DataFrame:
    """
    Compute multi-SKU invoice basket co-occurrence, support, confidence, and lift.
    Only invoices containing 2+ distinct products contribute pairs.
    """
    cols = [
        "product_a_code",
        "product_a_name",
        "product_b_code",
        "product_b_name",
        "co_invoices",
        "a_invoices",
        "b_invoices",
        "support_pct",
        "confidence_a_to_b_pct",
        "confidence_b_to_a_pct",
        "lift",
    ]
    if lines_df is None or lines_df.empty:
        return pd.DataFrame(columns=cols)

    dedup = lines_df[["invoice_key", "product_code", "product_name"]].drop_duplicates(
        ["invoice_key", "product_code"]
    )
    total_invoices = int(dedup["invoice_key"].nunique())
    if total_invoices == 0:
        return pd.DataFrame(columns=cols)

    prod_names = dedup.groupby("product_code")["product_name"].first().to_dict()
    sku_counts = dedup.groupby("product_code")["invoice_key"].nunique().to_dict()

    baskets = dedup.groupby("invoice_key")["product_code"].apply(lambda s: sorted(set(s.tolist())))
    pair_counts: dict[tuple[str, str], int] = {}
    for skus in baskets:
        if len(skus) < 2:
            continue
        # Cap giant outlier invoices softly if ever huge? Keep exact combinations up to 60 SKUs/invoice.
        n_skus = len(skus)
        for i in range(n_skus):
            a = skus[i]
            for j in range(i + 1, n_skus):
                b = skus[j]
                key = (a, b)
                pair_counts[key] = pair_counts.get(key, 0) + 1

    min_co = max(int(min_co_invoices), 2)
    rows: list[dict] = []
    for (a, b), co in pair_counts.items():
        if co < min_co:
            continue
        cnt_a = int(sku_counts.get(a, 0))
        cnt_b = int(sku_counts.get(b, 0))
        if cnt_a <= 0 or cnt_b <= 0:
            continue
        sup = co / total_invoices
        conf_ab = co / cnt_a
        conf_ba = co / cnt_b
        prob_b = cnt_b / total_invoices
        lift = round(conf_ab / prob_b, 2) if prob_b > 0 else 0.0
        if lift <= 1.0:
            continue
        rows.append(
            {
                "product_a_code": a,
                "product_a_name": str(prod_names.get(a, a)),
                "product_b_code": b,
                "product_b_name": str(prod_names.get(b, b)),
                "co_invoices": co,
                "a_invoices": cnt_a,
                "b_invoices": cnt_b,
                "support_pct": round(sup * 100.0, 2),
                "confidence_a_to_b_pct": round(conf_ab * 100.0, 1),
                "confidence_b_to_a_pct": round(conf_ba * 100.0, 1),
                "lift": lift,
            }
        )

    if not rows:
        return pd.DataFrame(columns=cols)

    return (
        pd.DataFrame(rows, columns=cols)
        .sort_values(["co_invoices", "lift"], ascending=[False, False])
        .head(int(top_n))
        .reset_index(drop=True)
    )


def compute_cross_sell_gaps(
    lines_df: pd.DataFrame,
    cust_df: pd.DataFrame,
    affinity_df: pd.DataFrame,
    *,
    min_confidence_pct: float = 25.0,
    min_lift: float = 1.15,
    max_rows: int = 100,
) -> pd.DataFrame:
    """
    Identify discussion candidates where an active customer repeatedly buys SKU A (>=2 invoices)
    and has no recorded purchase of high-lift companion SKU B. Does not claim guaranteed demand.
    """
    cols = [
        "customer_code",
        "customer_name",
        "segment",
        "total_sales",
        "anchor_product_code",
        "anchor_product_name",
        "anchor_invoices",
        "companion_product_code",
        "companion_product_name",
        "pair_confidence_pct",
        "pair_lift",
        "note",
    ]
    if (
        lines_df is None
        or lines_df.empty
        or cust_df is None
        or cust_df.empty
        or affinity_df is None
        or affinity_df.empty
    ):
        return pd.DataFrame(columns=cols)

    cp = (
        lines_df.groupby(["customer_code", "product_code"], as_index=False)["invoice_key"]
        .nunique()
        .rename(columns={"invoice_key": "inv_cnt"})
    )
    bought_by_cust: dict[str, dict[str, int]] = {}
    for _, r in cp.iterrows():
        bought_by_cust.setdefault(str(r["customer_code"]), {})[str(r["product_code"])] = int(r["inv_cnt"])

    # Expand both A->B and B->A directed rules exceeding confidence and lift thresholds
    rules: list[tuple[str, str, str, str, float, float]] = []
    for _, ar in affinity_df.iterrows():
        lift = float(ar["lift"])
        if lift < min_lift:
            continue
        if float(ar["confidence_a_to_b_pct"]) >= min_confidence_pct:
            rules.append(
                (
                    str(ar["product_a_code"]),
                    str(ar["product_a_name"]),
                    str(ar["product_b_code"]),
                    str(ar["product_b_name"]),
                    float(ar["confidence_a_to_b_pct"]),
                    lift,
                )
            )
        if float(ar["confidence_b_to_a_pct"]) >= min_confidence_pct:
            rules.append(
                (
                    str(ar["product_b_code"]),
                    str(ar["product_b_name"]),
                    str(ar["product_a_code"]),
                    str(ar["product_a_name"]),
                    float(ar["confidence_b_to_a_pct"]),
                    lift,
                )
            )

    if not rules:
        return pd.DataFrame(columns=cols)

    rows: list[dict] = []
    for _, cr in cust_df.sort_values("total_sales", ascending=False).iterrows():
        ccode = str(cr["code"])
        skus = bought_by_cust.get(ccode, {})
        if not skus:
            continue
        for a_code, a_name, b_code, b_name, conf_pct, lift in rules:
            a_cnt = skus.get(a_code, 0)
            if a_cnt >= 2 and b_code not in skus:
                rows.append(
                    {
                        "customer_code": ccode,
                        "customer_name": str(cr["customer_name"]),
                        "segment": str(cr.get("segment", "")),
                        "total_sales": float(cr.get("total_sales", 0.0) or 0.0),
                        "anchor_product_code": a_code,
                        "anchor_product_name": a_name,
                        "anchor_invoices": a_cnt,
                        "companion_product_code": b_code,
                        "companion_product_name": b_name,
                        "pair_confidence_pct": conf_pct,
                        "pair_lift": lift,
                        "note": "Not recorded on customer invoices; verify demand in conversation",
                    }
                )
                break  # Keep at most 1 top prompt per customer unless filtered specifically

    if not rows:
        return pd.DataFrame(columns=cols)
    return (
        pd.DataFrame(rows, columns=cols)
        .sort_values(["pair_lift", "total_sales"], ascending=[False, False])
        .head(int(max_rows))
        .reset_index(drop=True)
    )
