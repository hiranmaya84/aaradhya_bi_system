"""Customer behavioural scoring, segmentation, growth ranking, and product preferences."""

from __future__ import annotations

import numpy as np
import pandas as pd


def recency_score(days: int) -> int:
    """Score customer recency from days since last recorded purchase."""
    if days <= 14:
        return 100
    if days <= 30:
        return 85
    if days <= 45:
        return 65
    if days <= 60:
        return 40
    if days <= 90:
        return 15
    return 0


def trend_score(prior: float, recent: float) -> tuple[int, str]:
    """Score 3-month vs prior 3-month sales trend without altering v1.5 weights."""
    if prior == 0 and recent > 0:
        return 60, "New/restarted baseline"
    if prior == 0 and recent == 0:
        return 10, "No sales in either period"
    t = (recent - prior) / prior * 100
    if t >= 20:
        return 100, "Comparable"
    if t >= 5:
        return 80, "Comparable"
    if t >= -5:
        return 60, "Comparable"
    if t >= -20:
        return 35, "Comparable"
    return 10, "Comparable"


def build_customer_and_preference_rows(
    m: pd.DataFrame,
    matched_lines: pd.DataFrame,
    custmap: dict[str, str],
    loc: dict[str, dict],
    months: list[str],
    cutoff: pd.Timestamp,
) -> tuple[pd.DataFrame, list[dict], list[str], list[str]]:
    """Compute per-customer behavioural/growth metrics and product preference lists."""
    prior_months = months[-6:-3] if len(months) >= 6 else months[:-3]
    recent_months = months[-3:] if len(months) >= 3 else months
    gap_kind = (
        f"Purchased {prior_months[0]} to {prior_months[-1]}; not seen {recent_months[0]} to {recent_months[-1]}"
        if prior_months and recent_months
        else "Purchased in prior window; not seen recently"
    )

    customer_rows: list[dict] = []
    pref_rows: list[dict] = []

    for code, g in m.groupby("CODEP_N"):
        inv_count = g.INVKEY.nunique()
        sales = float(g.FINAL_N.sum())
        last = g.DATE_N.max().normalize()
        days = int((cutoff - last).days)
        monthly = g.groupby("MONTH").FINAL_N.sum().reindex(months, fill_value=0.0)
        active = int((monthly > 0).sum())
        cv = float(monthly.std(ddof=0) / monthly.mean()) if monthly.mean() != 0 else 0.0
        ipm = inv_count / max(len(months), 1)
        prior = float(monthly.reindex(prior_months, fill_value=0).sum())
        recent = float(monthly.reindex(recent_months, fill_value=0).sum())
        ts, tlabel = trend_score(prior, recent)
        rs = recency_score(days)
        fs = min(100, ipm / 4 * 100)
        cs = float(np.clip(65 * active / max(len(months), 1) + 35 * (100 - cv * 60), 0, 100))
        bs = int(round(rs * 0.30 + fs * 0.25 + cs * 0.20 + ts * 0.25))

        if days > 60:
            segment = "Reactivation priority"
        elif bs >= 80:
            segment = "Core regular"
        elif bs >= 65:
            segment = "Growth customer"
        elif bs >= 45:
            segment = "Developing customer"
        else:
            segment = "At-risk / nurture"

        lines = matched_lines[matched_lines.CODEP_N.eq(code)]
        breadth = int(lines.PRODUCT_CODE.nunique())
        avg = sales / inv_count if inv_count else 0
        info = loc.get(code, {})
        raw_city = info.get("CITY")
        raw_area = info.get("AREA")
        city = "" if pd.isna(raw_city) else str(raw_city).strip()
        area = "" if pd.isna(raw_area) else str(raw_area).strip()

        actions = []
        if days > 60:
            actions.append(
                "Reactivation call or field visit; confirm current requirements and reason for purchase gap."
            )
        elif days > 30:
            actions.append("Contact this week and confirm upcoming replenishment requirements.")
        if prior > 0 and (recent - prior) / prior <= -0.20:
            actions.append(
                "Investigate declining demand, pricing, product availability and service issues; do not assume the cause."
            )
        elif prior > 0 and (recent - prior) / prior >= 0.20:
            actions.append(
                "Protect growth; review fast-moving historical products and plan proactive replenishment."
            )
        elif prior == 0 and recent > 0:
            actions.append(
                "New/restarted baseline: monitor purchasing over the next two complete months."
            )
        if ipm < 1 and days <= 60:
            actions.append("Test a small, regular replenishment order based on actual past purchases.")
        if breadth < 8:
            actions.append(
                "Explore two or three adjacent product categories supported by the validated catalogue and customer discussion."
            )
        if avg < 1000:
            actions.append(
                "Offer a convenient mixed basket of frequently ordered essentials; avoid unnecessary stock loading."
            )
        if not actions:
            actions.append("Routine service review and confirmation of upcoming requirements.")

        customer_rows.append(
            {
                "code": code,
                "customer_name": custmap.get(code, "UNMATCHED CUSTOMER"),
                "city": city,
                "area": area,
                "total_sales": sales,
                "invoice_count": inv_count,
                "avg_bill": avg,
                "last_purchase": last.strftime("%Y-%m-%d"),
                "days_since": days,
                "active_months": active,
                "eligible_months": len(months),
                "invoices_per_month": ipm,
                "monthly_cv": cv,
                "recency_score": rs,
                "frequency_score": fs,
                "consistency_score": cs,
                "prior3_sales": prior,
                "recent3_sales": recent,
                "trend_pct": ((recent - prior) / prior * 100 if prior else None),
                "trend_score": ts,
                "trend_baseline": tlabel,
                "behaviour_score": bs,
                "segment": segment,
                "product_breadth": breadth,
                "recommended_actions": " ".join(actions),
                "location": (city + " · " + area).strip(" ·"),
            }
        )

        pg = (
            lines.groupby(["PRODUCT_CODE", "PRODUCT_NAME"])
            .agg(
                line_value=("LINE_VALUE", "sum"),
                invoice_count=("INVKEY", "nunique"),
                months=("MONTH", "nunique"),
            )
            .reset_index()
            .sort_values("line_value", ascending=False)
        )
        prefs = []
        for _, r in pg.head(3).iterrows():
            prefs.append(
                {
                    "product_code": r.PRODUCT_CODE,
                    "product_name": r.PRODUCT_NAME,
                    "line_value": float(r.line_value),
                    "invoice_count": int(r.invoice_count),
                    "kind": "Top historical preference",
                }
            )
        for _, r in pg[pg.months >= 2].head(20).iterrows():
            prefs.append(
                {
                    "product_code": r.PRODUCT_CODE,
                    "product_name": r.PRODUCT_NAME,
                    "line_value": float(r.line_value),
                    "invoice_count": int(r.invoice_count),
                    "kind": "Repeat purchase across months",
                }
            )
        priorp = set(lines[lines.MONTH.isin(prior_months)].PRODUCT_CODE)
        recentp = set(lines[lines.MONTH.isin(recent_months)].PRODUCT_CODE)
        for pc in list(priorp - recentp)[:50]:
            rr = pg[pg.PRODUCT_CODE.eq(pc)]
            if len(rr):
                r = rr.iloc[0]
                prefs.append(
                    {
                        "product_code": pc,
                        "product_name": r.PRODUCT_NAME,
                        "line_value": float(r.line_value),
                        "invoice_count": int(r.invoice_count),
                        "kind": gap_kind,
                    }
                )
        pref_rows.append({"code": code, "preferences": prefs})

    customers = pd.DataFrame(customer_rows)
    if customers.empty:
        raise ValueError("No customer records remained after processing.")

    maxbread = max(int(customers.product_breadth.max()), 1)
    customers["breadth_score"] = np.log1p(customers.product_breadth) / np.log1p(maxbread) * 100
    customers["frequency_headroom"] = customers.invoices_per_month.apply(
        lambda x: 30 if x < 0.5 else 60 if x < 1 else 90 if x < 2 else 75 if x < 3 else 55
    )
    customers["avg_bill_percentile"] = customers.avg_bill.rank(pct=True) * 100
    customers["growth_score"] = (
        (
            customers.trend_score * 0.30
            + customers.breadth_score * 0.20
            + customers.recency_score * 0.15
            + customers.frequency_headroom * 0.15
            + customers.avg_bill_percentile * 0.20
        )
        .round()
        .astype(int)
    )
    customers["growth_rank"] = customers.growth_score.rank(method="min", ascending=False).astype(int)
    return customers, pref_rows, prior_months, recent_months
