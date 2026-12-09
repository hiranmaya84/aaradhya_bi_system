"""Pure business calculations for visit conversion, territory coverage, reports, alerts, and snapshot diffs."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from core.marg_parser import complete_month_cutoff

STANDARD_VISIT_OUTCOMES = (
    "Pending",
    "Order received",
    "Order discussed, not received",
    "Product enquiry",
    "Price discussion",
    "Payment discussion",
    "Stock availability discussion",
    "Customer unavailable",
    "Follow-up required",
    "No business discussion",
)

VISIT_PRIORITIES = ("Critical", "High", "Medium", "Normal")


def _summarize_conversion_group(visit_out: pd.DataFrame, group_col: str) -> pd.DataFrame:
    if visit_out.empty or group_col not in visit_out.columns:
        return pd.DataFrame()
    grp = (
        visit_out.groupby(group_col, as_index=False)
        .agg(
            completed_visits=("visit_id", "count"),
            visits_followed_by_purchase=("subsequent_invoices", lambda x: int((x > 0).sum())),
            subsequent_sales=("subsequent_sales", "sum"),
            avg_days_to_purchase=("days_to_purchase", lambda x: round(float(x.dropna().mean()), 1) if x.notna().any() else np.nan),
        )
    )
    grp["observed_conversion_pct"] = (
        grp["visits_followed_by_purchase"] / grp["completed_visits"] * 100
    ).round(1)
    return grp.sort_values(["observed_conversion_pct", "completed_visits"], ascending=[False, False])


def compute_visit_conversion(
    invdf: pd.DataFrame,
    vdf: pd.DataFrame,
    cutoff_date: str,
    lookahead_days: int,
    cust_df: pd.DataFrame | None = None,
) -> dict:
    """Compute observed post-visit purchase associations, time-to-purchase, and group breakdowns."""
    visits = vdf.copy()
    visits["visit_date"] = pd.to_datetime(visits["visit_date"], errors="coerce")
    visits["visit_end"] = visits["visit_date"] + timedelta(days=lookahead_days)

    if "territory" not in visits.columns:
        visits["territory"] = ""
    visits["territory"] = visits["territory"].fillna("").astype(str)
    if cust_df is not None and not cust_df.empty and "location" in cust_df.columns:
        loc_map = cust_df.set_index("code")["location"].to_dict()
        visits["territory"] = visits.apply(
            lambda r: r["territory"] if r["territory"].strip() else str(loc_map.get(r["customer_code"], "") or ""),
            axis=1,
        )
    visits.loc[visits["territory"].str.strip().eq(""), "territory"] = "Territory not recorded"

    invoices = invdf.copy()
    invoices["invoice_date"] = pd.to_datetime(invoices["invoice_date"], errors="coerce")

    snapshot_cutoff = pd.to_datetime(cutoff_date)
    mature = visits[visits["visit_end"] <= snapshot_cutoff].copy()
    immature = len(visits) - len(mature)

    links = []
    for _, iv in invoices.iterrows():
        eligible = mature[
            (mature["customer_code"] == iv["customer_code"])
            & (mature["visit_date"] <= iv["invoice_date"])
            & (mature["visit_end"] >= iv["invoice_date"])
        ]
        if not eligible.empty:
            vv = eligible.sort_values(["visit_date", "visit_id"]).iloc[-1]
            links.append(
                {
                    "visit_id": int(vv["visit_id"]),
                    "invoice_date": iv["invoice_date"],
                    "invoice_key": iv["invoice_key"],
                    "invoice_amount": float(iv["final_amount"]),
                    "customer_code": iv["customer_code"],
                }
            )

    linkdf = pd.DataFrame(
        links, columns=["visit_id", "invoice_date", "invoice_key", "invoice_amount", "customer_code"]
    )
    attributed = set(linkdf["visit_id"].tolist()) if not linkdf.empty else set()
    total_visits = len(mature)
    converted = len(attributed)
    rate = converted / total_visits * 100 if total_visits else 0.0
    subsequent_sales = float(linkdf["invoice_amount"].sum()) if not linkdf.empty else 0.0

    visit_out = mature[
        ["visit_id", "visit_date", "representative", "customer_code", "customer_name", "territory", "purpose", "outcome"]
    ].copy()
    if not linkdf.empty:
        agg = (
            linkdf.groupby("visit_id")
            .agg(
                subsequent_invoices=("invoice_key", "nunique"),
                subsequent_sales=("invoice_amount", "sum"),
                first_subsequent_invoice=("invoice_date", "min"),
            )
            .reset_index()
        )
        visit_out = visit_out.merge(agg, on="visit_id", how="left")
    else:
        visit_out["subsequent_invoices"] = 0
        visit_out["subsequent_sales"] = 0.0
        visit_out["first_subsequent_invoice"] = pd.NaT

    visit_out["subsequent_invoices"] = visit_out["subsequent_invoices"].fillna(0).astype(int)
    visit_out["subsequent_sales"] = visit_out["subsequent_sales"].fillna(0.0)
    visit_out["days_to_purchase"] = np.where(
        visit_out["first_subsequent_invoice"].notna(),
        (visit_out["first_subsequent_invoice"] - visit_out["visit_date"]).dt.days,
        np.nan,
    )
    avg_days_to_purchase = (
        round(float(visit_out["days_to_purchase"].dropna().mean()), 1)
        if visit_out["days_to_purchase"].notna().any()
        else None
    )

    rep_summary = _summarize_conversion_group(visit_out, "representative")
    purpose_summary = _summarize_conversion_group(visit_out, "purpose")
    territory_summary = _summarize_conversion_group(visit_out, "territory")

    return {
        "total_visits": total_visits,
        "converted": converted,
        "rate": rate,
        "subsequent_sales": subsequent_sales,
        "avg_days_to_purchase": avg_days_to_purchase,
        "immature": immature,
        "visit_out": visit_out,
        "rep_summary": rep_summary,
        "purpose_summary": purpose_summary,
        "territory_summary": territory_summary,
    }


def compute_rep_activity_dashboard(
    visits: pd.DataFrame,
    followups: pd.DataFrame | None = None,
    conversion_result: dict | None = None,
    today: date | None = None,
) -> pd.DataFrame:
    """Summarize planned, completed, overdue visits, coverage, follow-ups, and observed post-visit sales per rep."""
    cols = [
        "representative",
        "visits_planned",
        "visits_completed",
        "visits_overdue",
        "customers_covered",
        "followups_pending",
        "followups_completed",
        "recorded_sales_following_visits",
        "observed_conversion_pct",
        "reported_order_value_manual",
    ]
    if visits is None or visits.empty:
        return pd.DataFrame(columns=cols)

    ref_ts = pd.Timestamp(today or date.today())
    v = visits.copy()
    v["visit_date_dt"] = pd.to_datetime(v["visit_date"], errors="coerce")

    reps = sorted(v["representative"].dropna().astype(str).unique().tolist())
    fup_df = followups.copy() if followups is not None else pd.DataFrame()
    if not fup_df.empty and "assigned_to" in fup_df.columns:
        reps = sorted(set(reps) | set(fup_df["assigned_to"].dropna().astype(str).unique().tolist()))

    conv_map: dict[str, tuple[float, float]] = {}
    if conversion_result and not conversion_result.get("rep_summary", pd.DataFrame()).empty:
        for _, cr in conversion_result["rep_summary"].iterrows():
            conv_map[str(cr["representative"])] = (
                float(cr["subsequent_sales"]),
                float(cr["observed_conversion_pct"]),
            )

    rows = []
    for rep in reps:
        if not rep.strip():
            continue
        rv = v[v["representative"] == rep]
        planned = int((rv["status"] == "Planned").sum())
        completed_df = rv[rv["status"] == "Completed"]
        completed = int(len(completed_df))
        overdue = int(((rv["status"] == "Planned") & rv["visit_date_dt"].notna() & (rv["visit_date_dt"] < ref_ts)).sum())
        covered = int(completed_df["customer_code"].nunique())
        reported_val = float(pd.to_numeric(rv["order_value"], errors="coerce").fillna(0).sum())

        f_pending = 0
        f_comp = 0
        if not fup_df.empty and "assigned_to" in fup_df.columns:
            rf = fup_df[fup_df["assigned_to"] == rep]
            f_pending = int(rf["status"].isin(["Pending", "In Progress"]).sum())
            f_comp = int((rf["status"] == "Completed").sum())

        sub_sales, conv_pct = conv_map.get(rep, (0.0, 0.0))
        rows.append(
            {
                "representative": rep,
                "visits_planned": planned,
                "visits_completed": completed,
                "visits_overdue": overdue,
                "customers_covered": covered,
                "followups_pending": f_pending,
                "followups_completed": f_comp,
                "recorded_sales_following_visits": sub_sales,
                "observed_conversion_pct": conv_pct,
                "reported_order_value_manual": reported_val,
            }
        )

    out = pd.DataFrame(rows, columns=cols)
    if out.empty:
        return out
    return out.sort_values(["visits_completed", "visits_planned"], ascending=False).reset_index(drop=True)


def compute_territory_coverage(
    cust: pd.DataFrame,
    completed_visits: pd.DataFrame,
    today: date | None = None,
    assignments: pd.DataFrame | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Compute customer-level and territory-level visit coverage summaries."""
    if completed_visits.empty:
        last_visit = pd.DataFrame(
            columns=["customer_code", "last_completed_visit", "last_visit_representative"]
        )
    else:
        v = completed_visits.copy()
        v["visit_date"] = pd.to_datetime(v["visit_date"], errors="coerce")
        v = v.sort_values(["visit_date", "visit_id"])
        latest = v.groupby("customer_code", as_index=False).tail(1)
        last_visit = latest[["customer_code", "visit_date", "representative"]].rename(
            columns={
                "visit_date": "last_completed_visit",
                "representative": "last_visit_representative",
            }
        )

    coverage = cust.copy().merge(last_visit, left_on="code", right_on="customer_code", how="left")
    coverage["last_completed_visit"] = pd.to_datetime(
        coverage["last_completed_visit"], errors="coerce"
    )
    today_ts = pd.Timestamp(today or date.today())
    coverage["days_since_completed_visit"] = (today_ts - coverage["last_completed_visit"]).dt.days
    coverage["visit_coverage_status"] = np.select(
        [
            coverage["last_completed_visit"].isna(),
            coverage["days_since_completed_visit"] > 90,
            coverage["days_since_completed_visit"] > 60,
            coverage["days_since_completed_visit"] > 30,
        ],
        ["No completed visit recorded", "Over 90 days", "61–90 days", "31–60 days"],
        default="Visited within 30 days",
    )
    coverage["planning_priority"] = np.select(
        [
            coverage["last_completed_visit"].isna(),
            coverage["days_since_completed_visit"] > 90,
            coverage["days_since_completed_visit"] > 60,
            coverage["days_since_completed_visit"] > 30,
        ],
        ["Establish first visit", "High – overdue", "High – overdue", "Review this month"],
        default="Routine coverage",
    )
    coverage["territory"] = (
        coverage["city"].fillna("").astype(str).str.strip()
        + " · "
        + coverage["area"].fillna("").astype(str).str.strip()
    ).str.strip(" ·")
    if assignments is not None and not assignments.empty:
        asgn = assignments.rename(
            columns={"customer_code": "_acode", "assigned_rep": "assigned_rep", "territory": "assigned_territory"}
        )[["_acode", "assigned_rep", "assigned_territory"]]
        coverage = coverage.merge(asgn, left_on="code", right_on="_acode", how="left").drop(columns=["_acode"])
        coverage["assigned_rep"] = coverage["assigned_rep"].fillna("").astype(str)
        coverage["assigned_territory"] = coverage["assigned_territory"].fillna("").astype(str)
        has_assigned_terr = coverage["assigned_territory"].str.strip().ne("")
        coverage.loc[has_assigned_terr, "territory"] = coverage.loc[has_assigned_terr, "assigned_territory"]
    else:
        coverage["assigned_rep"] = ""
        coverage["assigned_territory"] = ""

    coverage.loc[coverage["territory"].eq(""), "territory"] = (
        "Location not recorded in customer master"
    )

    area_summary = (
        coverage.groupby("territory")
        .agg(
            customers=("code", "count"),
            no_completed_visit=("last_completed_visit", lambda x: int(x.isna().sum())),
            over_60_days=("days_since_completed_visit", lambda x: int((x > 60).sum())),
            visited_within_30_days=(
                "days_since_completed_visit",
                lambda x: int((x.notna() & (x <= 30)).sum()),
            ),
            recorded_sales=("total_sales", "sum"),
        )
        .reset_index()
    )
    area_summary["no_visit_pct"] = (
        area_summary["no_completed_visit"] / area_summary["customers"] * 100
    ).round(1)
    return coverage, area_summary


def compute_management_attention(cust: pd.DataFrame) -> pd.DataFrame:
    """Build management contact-priority list from recency and sales-trend thresholds."""
    priorities = cust.copy()
    trend_col = (
        pd.to_numeric(priorities["trend_pct"], errors="coerce")
        if "trend_pct" in priorities.columns
        else pd.Series(np.nan, index=priorities.index)
    )
    priorities["management_reason"] = np.select(
        [priorities.days_since > 60, priorities.days_since.between(31, 60), trend_col <= -20],
        [
            "No purchase for over 60 days",
            "No purchase for 31–60 days",
            "Recent sales trend down 20% or more",
        ],
        default="Routine monitoring",
    )
    return priorities[priorities["management_reason"] != "Routine monitoring"].sort_values(
        ["days_since", "growth_score"], ascending=[False, False]
    )


def compute_report_period_metrics(
    report_type: str,
    cutoff_date: str,
    monthly: pd.DataFrame,
    total_sales: float,
    total_invoices: int,
    total_customers: int,
    invdf: pd.DataFrame | None = None,
    today: date | None = None,
) -> tuple[str, float, int, int]:
    """Compute period label, sales, distinct invoice count, and customer count for reports."""
    current_day = today or date.today()
    if report_type == "Daily operations":
        return (
            f"As of {current_day.isoformat()} (selected sales snapshot cutoff {cutoff_date})",
            float(total_sales),
            int(total_invoices),
            int(total_customers),
        )
    if report_type == "Weekly review":
        label = f"Latest 7 calendar days represented in snapshot ending {cutoff_date}"
        if invdf is None or invdf.empty:
            return label, 0.0, 0, 0
        cutoff = pd.Timestamp(cutoff_date)
        inv = invdf.copy()
        inv["invoice_date"] = pd.to_datetime(inv["invoice_date"], errors="coerce")
        win = inv[(inv["invoice_date"] > cutoff - timedelta(days=7)) & (inv["invoice_date"] <= cutoff)]
        return (
            label,
            float(win["final_amount"].sum()),
            int(win["invoice_key"].nunique()),
            int(win["customer_code"].nunique()),
        )

    complete_months = monthly[monthly["month"] <= complete_month_cutoff(cutoff_date)]
    if complete_months.empty:
        return "No complete month available", 0.0, 0, 0
    last = complete_months.iloc[-1]
    return (
        f"Complete month {last['month']}",
        float(last["sales"]),
        int(last["invoices"]),
        int(last["customers"]),
    )


def compute_alert_register(cust: pd.DataFrame, alert_drop: float) -> pd.DataFrame:
    """Build management alert register dataframe from snapshot customer metrics."""
    alert_cols = [
        "customer_code",
        "customer_name",
        "city",
        "area",
        "recorded_sales",
        "last_purchase",
        "days_since_purchase",
        "trend_pct",
        "alert_reason",
    ]
    alerts = []
    for _, r in cust.iterrows():
        reason = []
        if r.days_since > 60:
            reason.append("No purchase for over 60 days")
        elif r.days_since > 30:
            reason.append("No purchase for 31–60 days")
        t_val = pd.to_numeric(r.get("trend_pct", np.nan), errors="coerce")
        if pd.notna(t_val) and float(t_val) <= -alert_drop:
            reason.append(f"Sales trend declined {abs(float(t_val)):.1f}% or more")
        if reason:
            alerts.append(
                {
                    "customer_code": r.code,
                    "customer_name": r.customer_name,
                    "city": r.get("city", ""),
                    "area": r.get("area", ""),
                    "recorded_sales": r.total_sales,
                    "last_purchase": r.last_purchase,
                    "days_since_purchase": r.days_since,
                    "trend_pct": float(t_val) if pd.notna(t_val) else np.nan,
                    "alert_reason": "; ".join(reason),
                }
            )
    return pd.DataFrame(alerts, columns=alert_cols)


def compare_snapshots(latest_cust: pd.DataFrame, prev_cust: pd.DataFrame) -> pd.DataFrame:
    """Outer-join latest and previous snapshot customer metrics with type-safe fills."""
    cols = [
        "code",
        "customer_name",
        "total_sales",
        "invoice_count",
        "behaviour_score",
        "growth_score",
        "segment",
    ]
    merged = latest_cust[cols].merge(
        prev_cust[cols], on="code", how="outer", suffixes=("_latest", "_previous")
    )
    merged["customer_name"] = (
        merged["customer_name_latest"].fillna(merged["customer_name_previous"]).fillna("")
    )
    merged = merged.drop(columns=["customer_name_latest", "customer_name_previous"])
    for col in [
        "total_sales_latest",
        "total_sales_previous",
        "invoice_count_latest",
        "invoice_count_previous",
        "behaviour_score_latest",
        "behaviour_score_previous",
        "growth_score_latest",
        "growth_score_previous",
    ]:
        merged[col] = pd.to_numeric(merged[col], errors="coerce").fillna(0)
    for col in ["segment_latest", "segment_previous"]:
        merged[col] = merged[col].fillna("").astype(str)
    ordered = [
        "code",
        "customer_name",
        "total_sales_latest",
        "invoice_count_latest",
        "behaviour_score_latest",
        "growth_score_latest",
        "segment_latest",
        "total_sales_previous",
        "invoice_count_previous",
        "behaviour_score_previous",
        "growth_score_previous",
        "segment_previous",
    ]
    merged = merged[ordered]
    merged["sales_change"] = merged["total_sales_latest"] - merged["total_sales_previous"]
    return merged


def compare_snapshots_detailed(
    *,
    latest_cust: pd.DataFrame,
    prev_cust: pd.DataFrame,
    latest_cutoff: str,
    prev_cutoff: str,
    latest_inv: pd.DataFrame | None = None,
    prev_inv: pd.DataFrame | None = None,
    latest_lines: pd.DataFrame | None = None,
    prev_lines: pd.DataFrame | None = None,
    latest_monthly: pd.DataFrame | None = None,
) -> dict:
    """
    Compare two snapshots across customer sales, newly active/inactive accounts,
    historical source data revisions vs new post-cutoff transactions, quarterly totals,
    and product-level unreconciled line totals.
    """
    cust_diff = compare_snapshots(latest_cust, prev_cust)
    cust_diff["activity_status"] = np.select(
        [
            (cust_diff["invoice_count_previous"] == 0) & (cust_diff["invoice_count_latest"] > 0),
            (cust_diff["invoice_count_previous"] > 0) & (cust_diff["invoice_count_latest"] == 0),
        ],
        ["Newly active / added", "Inactive / absent in later snapshot"],
        default="Present in both",
    )

    overlap_cutoff = min(str(latest_cutoff), str(prev_cutoff))
    source_diff_summary = {
        "overlap_cutoff": overlap_cutoff,
        "overlap_sales_latest": 0.0,
        "overlap_sales_previous": 0.0,
        "historical_sales_revision": 0.0,
        "overlap_invoices_latest": 0,
        "overlap_invoices_previous": 0,
        "new_period_sales": 0.0,
        "new_period_invoices": 0,
        "has_historical_revision": False,
    }

    if latest_inv is not None and prev_inv is not None and not latest_inv.empty and not prev_inv.empty:
        linv = latest_inv.copy()
        pinv = prev_inv.copy()
        linv["invoice_date_str"] = pd.to_datetime(linv["invoice_date"], errors="coerce").dt.strftime("%Y-%m-%d")
        pinv["invoice_date_str"] = pd.to_datetime(pinv["invoice_date"], errors="coerce").dt.strftime("%Y-%m-%d")

        l_over = linv[linv["invoice_date_str"] <= overlap_cutoff]
        p_over = pinv[pinv["invoice_date_str"] <= overlap_cutoff]
        l_new = linv[linv["invoice_date_str"] > overlap_cutoff]

        l_over_sales = float(l_over["final_amount"].sum())
        p_over_sales = float(p_over["final_amount"].sum())
        hist_delta = l_over_sales - p_over_sales
        l_over_keys = set(l_over["invoice_key"].astype(str))
        p_over_keys = set(p_over["invoice_key"].astype(str))

        source_diff_summary = {
            "overlap_cutoff": overlap_cutoff,
            "overlap_sales_latest": l_over_sales,
            "overlap_sales_previous": p_over_sales,
            "historical_sales_revision": hist_delta,
            "overlap_invoices_latest": int(l_over["invoice_key"].nunique()),
            "overlap_invoices_previous": int(p_over["invoice_key"].nunique()),
            "new_period_sales": float(l_new["final_amount"].sum()),
            "new_period_invoices": int(l_new["invoice_key"].nunique()),
            "has_historical_revision": abs(hist_delta) > 0.01 or l_over_keys != p_over_keys,
        }

    quarterly = pd.DataFrame(columns=["quarter", "sales", "invoices"])
    if latest_monthly is not None and not latest_monthly.empty:
        qm = latest_monthly.copy()
        month_col = "month" if "month" in qm.columns else "MONTH"
        qm["quarter"] = pd.PeriodIndex(qm[month_col], freq="M").asfreq("Q").astype(str)
        quarterly = (
            qm.groupby("quarter", as_index=False)
            .agg(sales=("sales", "sum"), invoices=("invoices", "sum"))
            .sort_values("quarter")
        )

    product_diff = pd.DataFrame(
        columns=[
            "product_code",
            "product_name",
            "line_amount_latest",
            "line_amount_previous",
            "line_amount_change",
            "invoices_latest",
            "invoices_previous",
        ]
    )
    if (
        latest_lines is not None
        and prev_lines is not None
        and (not latest_lines.empty or not prev_lines.empty)
    ):
        def _agg_prod(df: pd.DataFrame) -> pd.DataFrame:
            if df.empty:
                return pd.DataFrame(
                    columns=["product_code", "product_name", "line_amount", "invoices"]
                )
            return (
                df.groupby("product_code", as_index=False)
                .agg(
                    product_name=("product_name", "first"),
                    line_amount=("line_amount", "sum"),
                    invoices=("invoice_key", "nunique"),
                )
            )

        lp = _agg_prod(latest_lines)
        pp = _agg_prod(prev_lines)
        pm = lp.merge(pp, on="product_code", how="outer", suffixes=("_latest", "_previous"))
        pm["product_name"] = pm["product_name_latest"].fillna(pm["product_name_previous"]).fillna("")
        pm = pm.drop(columns=["product_name_latest", "product_name_previous"])
        for c in ["line_amount_latest", "line_amount_previous", "invoices_latest", "invoices_previous"]:
            pm[c] = pd.to_numeric(pm[c], errors="coerce").fillna(0)
        pm["invoices_latest"] = pm["invoices_latest"].astype(int)
        pm["invoices_previous"] = pm["invoices_previous"].astype(int)
        pm["line_amount_change"] = pm["line_amount_latest"] - pm["line_amount_previous"]
        product_diff = pm[
            [
                "product_code",
                "product_name",
                "line_amount_latest",
                "line_amount_previous",
                "line_amount_change",
                "invoices_latest",
                "invoices_previous",
            ]
        ]

    return {
        "customer_diff": cust_diff,
        "source_diff": source_diff_summary,
        "quarterly": quarterly,
        "product_diff": product_diff,
    }


def compute_sales_trends(invdf: pd.DataFrame, cutoff_date: str) -> dict:
    """Compute daily, weekly, monthly, quarterly, and YTD sales trends from validated mdis.FINAL invoices."""
    empty_df = pd.DataFrame()
    if invdf is None or invdf.empty:
        return {
            "daily": empty_df,
            "weekly": empty_df,
            "monthly": empty_df,
            "quarterly": empty_df,
            "ytd_summary": {
                "fy_label": "",
                "fy_ytd_sales": 0.0,
                "fy_ytd_invoices": 0,
                "cal_ytd_sales": 0.0,
                "cal_ytd_invoices": 0,
                "latest_complete_month": "",
                "mom_growth_pct": None,
                "qoq_growth_pct": None,
            },
        }

    df = invdf.copy()
    df["invoice_dt"] = pd.to_datetime(df["invoice_date"], errors="coerce")
    df = df[df["invoice_dt"].notna()].copy()
    if df.empty:
        return compute_sales_trends(pd.DataFrame(), cutoff_date)

    df["date_str"] = df["invoice_dt"].dt.strftime("%Y-%m-%d")
    df["week_start"] = df["invoice_dt"].dt.to_period("W-SUN").apply(lambda p: p.start_time.strftime("%Y-%m-%d"))
    df["month"] = df["invoice_dt"].dt.to_period("M").astype(str)
    df["quarter"] = df["invoice_dt"].dt.to_period("Q").astype(str)

    daily = (
        df.groupby("date_str", as_index=False)
        .agg(sales=("final_amount", "sum"), invoices=("invoice_key", "nunique"), customers=("customer_code", "nunique"))
        .rename(columns={"date_str": "date"})
        .sort_values("date")
    )
    weekly = (
        df.groupby("week_start", as_index=False)
        .agg(sales=("final_amount", "sum"), invoices=("invoice_key", "nunique"), customers=("customer_code", "nunique"))
        .sort_values("week_start")
    )
    monthly = (
        df.groupby("month", as_index=False)
        .agg(sales=("final_amount", "sum"), invoices=("invoice_key", "nunique"), customers=("customer_code", "nunique"))
        .sort_values("month")
    )
    monthly["prev_sales"] = monthly["sales"].shift(1)
    monthly["growth_pct"] = np.where(
        monthly["prev_sales"] > 0,
        ((monthly["sales"] - monthly["prev_sales"]) / monthly["prev_sales"] * 100).round(1),
        np.nan,
    )

    quarterly = (
        df.groupby("quarter", as_index=False)
        .agg(sales=("final_amount", "sum"), invoices=("invoice_key", "nunique"), customers=("customer_code", "nunique"))
        .sort_values("quarter")
    )
    quarterly["prev_sales"] = quarterly["sales"].shift(1)
    quarterly["growth_pct"] = np.where(
        quarterly["prev_sales"] > 0,
        ((quarterly["sales"] - quarterly["prev_sales"]) / quarterly["prev_sales"] * 100).round(1),
        np.nan,
    )

    cutoff_ts = pd.Timestamp(cutoff_date)
    cal_start = pd.Timestamp(year=cutoff_ts.year, month=1, day=1)
    fy_year = cutoff_ts.year if cutoff_ts.month >= 4 else cutoff_ts.year - 1
    fy_start = pd.Timestamp(year=fy_year, month=4, day=1)
    fy_label = f"FY {fy_year}-{str(fy_year + 1)[-2:]}"

    fy_df = df[(df["invoice_dt"] >= fy_start) & (df["invoice_dt"] <= cutoff_ts)]
    cal_df = df[(df["invoice_dt"] >= cal_start) & (df["invoice_dt"] <= cutoff_ts)]

    complete_end = complete_month_cutoff(cutoff_date)
    comp_m = monthly[monthly["month"] <= complete_end]
    mom_growth = None
    latest_complete_month = ""
    if len(comp_m) >= 2:
        latest_complete_month = str(comp_m.iloc[-1]["month"])
        val = comp_m.iloc[-1]["growth_pct"]
        mom_growth = float(val) if pd.notna(val) else None
    elif len(comp_m) == 1:
        latest_complete_month = str(comp_m.iloc[-1]["month"])

    qoq_growth = None
    if len(quarterly) >= 2 and pd.notna(quarterly.iloc[-1]["growth_pct"]):
        qoq_growth = float(quarterly.iloc[-1]["growth_pct"])

    return {
        "daily": daily,
        "weekly": weekly,
        "monthly": monthly,
        "quarterly": quarterly,
        "ytd_summary": {
            "fy_label": fy_label,
            "fy_ytd_sales": float(fy_df["final_amount"].sum()),
            "fy_ytd_invoices": int(fy_df["invoice_key"].nunique()),
            "cal_ytd_sales": float(cal_df["final_amount"].sum()),
            "cal_ytd_invoices": int(cal_df["invoice_key"].nunique()),
            "latest_complete_month": latest_complete_month,
            "mom_growth_pct": mom_growth,
            "qoq_growth_pct": qoq_growth,
        },
    }


def compute_sales_concentration(cust: pd.DataFrame) -> dict:
    """Identify Top 5 / Top 10 / Top 20 customer concentration and largest 3-month declines."""
    if cust is None or cust.empty:
        return {
            "total_sales": 0.0,
            "top_5_sales": 0.0,
            "top_5_share_pct": 0.0,
            "top_10_sales": 0.0,
            "top_10_share_pct": 0.0,
            "top_20_sales": 0.0,
            "top_20_share_pct": 0.0,
            "top_customers": pd.DataFrame(),
            "largest_declines": pd.DataFrame(),
        }

    ranked = cust.sort_values("total_sales", ascending=False).copy()
    total = float(ranked["total_sales"].sum())
    ranked["sales_share_pct"] = (ranked["total_sales"] / total * 100).round(2) if total > 0 else 0.0
    ranked["cumulative_share_pct"] = ranked["sales_share_pct"].cumsum().round(2)

    top5 = ranked.head(5)
    top10 = ranked.head(10)
    top20 = ranked.head(20)
    top5_sales = float(top5["total_sales"].sum())
    top10_sales = float(top10["total_sales"].sum())
    top20_sales = float(top20["total_sales"].sum())

    dec = cust.copy()
    dec["sales_delta_3m"] = pd.to_numeric(dec.get("recent3_sales", 0), errors="coerce").fillna(0.0) - pd.to_numeric(
        dec.get("prior3_sales", 0), errors="coerce"
    ).fillna(0.0)
    largest_declines = (
        dec[dec["sales_delta_3m"] < 0]
        .sort_values("sales_delta_3m", ascending=True)
        .head(15)
    )

    return {
        "total_sales": total,
        "top_5_sales": top5_sales,
        "top_5_share_pct": round(top5_sales / total * 100, 1) if total > 0 else 0.0,
        "top_10_sales": top10_sales,
        "top_10_share_pct": round(top10_sales / total * 100, 1) if total > 0 else 0.0,
        "top_20_sales": top20_sales,
        "top_20_share_pct": round(top20_sales / total * 100, 1) if total > 0 else 0.0,
        "top_customers": top20,
        "largest_declines": largest_declines,
    }


def compute_sales_stability(monthly: pd.DataFrame, cutoff_date: str) -> dict:
    """Compute monthly average, variation (CV), highest month, lowest month, and consistency."""
    if monthly is None or monthly.empty:
        return {
            "complete_months": 0,
            "avg_monthly_sales": 0.0,
            "std_monthly_sales": 0.0,
            "cv_pct": 0.0,
            "consistency_score": 0.0,
            "highest_month": "",
            "highest_sales": 0.0,
            "lowest_month": "",
            "lowest_sales": 0.0,
        }

    mcol = "month" if "month" in monthly.columns else "MONTH"
    complete_end = complete_month_cutoff(cutoff_date)
    comp = monthly[monthly[mcol] <= complete_end].copy()
    if comp.empty:
        comp = monthly.copy()

    avg = float(comp["sales"].mean())
    std = float(comp["sales"].std(ddof=0))
    cv = (std / avg * 100) if avg > 0 else 0.0
    consistency = float(np.clip(100.0 - cv, 0.0, 100.0))
    hi = comp.loc[comp["sales"].idxmax()]
    lo = comp.loc[comp["sales"].idxmin()]

    return {
        "complete_months": int(len(comp)),
        "avg_monthly_sales": avg,
        "std_monthly_sales": std,
        "cv_pct": round(cv, 1),
        "consistency_score": round(consistency, 1),
        "highest_month": str(hi[mcol]),
        "highest_sales": float(hi["sales"]),
        "lowest_month": str(lo[mcol]),
        "lowest_sales": float(lo["sales"]),
    }


def classify_period_customer_mix(
    invdf: pd.DataFrame,
    cutoff_date: str,
    *,
    period_days: int = 30,
    inactive_gap_days: int = 60,
) -> dict:
    """
    Classify customers active in the recent window (cutoff - period_days, cutoff]
    into New, Existing, or Reactivated using only historical invoice dates.
    """
    if invdf is None or invdf.empty:
        return {
            "summary": pd.DataFrame(columns=["customer_type", "customers", "sales"]),
            "detail": pd.DataFrame(columns=["customer_code", "customer_type", "period_sales", "period_invoices", "gap_before_window_days"]),
        }

    df = invdf.copy()
    df["invoice_dt"] = pd.to_datetime(df["invoice_date"], errors="coerce")
    df = df[df["invoice_dt"].notna()].copy()

    cutoff_ts = pd.Timestamp(cutoff_date)
    win_start = cutoff_ts - timedelta(days=int(period_days))
    in_win = df[(df["invoice_dt"] > win_start) & (df["invoice_dt"] <= cutoff_ts)]
    before_win = df[df["invoice_dt"] <= win_start]

    if in_win.empty:
        return {
            "summary": pd.DataFrame(columns=["customer_type", "customers", "sales"]),
            "detail": pd.DataFrame(columns=["customer_code", "customer_type", "period_sales", "period_invoices", "gap_before_window_days"]),
        }

    prior_last = before_win.groupby("customer_code")["invoice_dt"].max().to_dict()
    rows = []
    for code, grp in in_win.groupby("customer_code"):
        first_in_win = grp["invoice_dt"].min()
        prev_dt = prior_last.get(code)
        if prev_dt is None:
            ctype = "New"
            gap_days = None
        else:
            gap_days = int((first_in_win - prev_dt).days)
            ctype = "Reactivated" if gap_days > inactive_gap_days else "Existing"
        rows.append(
            {
                "customer_code": code,
                "customer_type": ctype,
                "period_sales": float(grp["final_amount"].sum()),
                "period_invoices": int(grp["invoice_key"].nunique()),
                "gap_before_window_days": gap_days,
            }
        )

    detail = pd.DataFrame(rows)
    summary = (
        detail.groupby("customer_type", as_index=False)
        .agg(customers=("customer_code", "count"), sales=("period_sales", "sum"))
        .sort_values("sales", ascending=False)
    )
    return {"summary": summary, "detail": detail}


def compute_growth_decomposition(
    invdf: pd.DataFrame,
    lines_df: pd.DataFrame | None,
    prior_months: list[str],
    recent_months: list[str],
) -> dict:
    """
    Decompose sales change between prior and recent complete-month windows across
    active customers, purchase frequency, average invoice value, and product breadth.
    """
    if invdf is None or invdf.empty or not prior_months or not recent_months:
        return {"available": False}

    df = invdf.copy()
    df["invoice_dt"] = pd.to_datetime(df["invoice_date"], errors="coerce")
    df = df[df["invoice_dt"].notna()].copy()
    df["month"] = df["invoice_dt"].dt.to_period("M").astype(str)

    ldf = pd.DataFrame()
    if lines_df is not None and not lines_df.empty:
        ldf = lines_df.copy()
        ldf["month"] = pd.to_datetime(ldf["invoice_date"], errors="coerce").dt.to_period("M").astype(str)

    def _window_stats(months_set: set[str]) -> dict:
        sub = df[df["month"].isin(months_set)]
        sales = float(sub["final_amount"].sum())
        custs = int(sub["customer_code"].nunique())
        invs = int(sub["invoice_key"].nunique())
        freq = invs / custs if custs > 0 else 0.0
        aov = sales / invs if invs > 0 else 0.0
        breadth = 0.0
        if not ldf.empty:
            lsub = ldf[ldf["month"].isin(months_set)]
            if not lsub.empty:
                breadth = float(lsub.groupby("customer_code")["product_code"].nunique().mean())
        return {
            "sales": sales,
            "active_customers": custs,
            "invoices": invs,
            "invoices_per_customer": round(freq, 2),
            "avg_invoice_value": aov,
            "avg_product_breadth": round(breadth, 1),
        }

    p = _window_stats(set(prior_months))
    r = _window_stats(set(recent_months))
    return {
        "available": True,
        "prior_months": prior_months,
        "recent_months": recent_months,
        "prior": p,
        "recent": r,
        "sales_delta": r["sales"] - p["sales"],
        "customer_delta": r["active_customers"] - p["active_customers"],
        "frequency_delta": round(r["invoices_per_customer"] - p["invoices_per_customer"], 2),
        "aov_delta": r["avg_invoice_value"] - p["avg_invoice_value"],
        "breadth_delta": round(r["avg_product_breadth"] - p["avg_product_breadth"], 1),
    }


def classify_customer_lifecycle(
    cust: pd.DataFrame,
    invdf: pd.DataFrame,
    cutoff_date: str,
    *,
    new_window_days: int = 30,
    dormant_days: int = 60,
    reactivated_gap_days: int = 60,
    growth_pct: float = 20.0,
    decline_pct: float = 20.0,
) -> pd.DataFrame:
    """
    Add lifecycle classification (New, Reactivated, Dormant, Declining, Growing, Active)
    while leaving existing behavioural 'segment' intact.
    """
    out = cust.copy()
    if out.empty:
        out["first_purchase"] = ""
        out["max_prior_gap_days"] = 0
        out["lifecycle_stage"] = ""
        return out

    first_map: dict[str, str] = {}
    reactivated_set: set[str] = set()
    gap_map: dict[str, int] = {}

    cutoff_ts = pd.Timestamp(cutoff_date)
    if invdf is not None and not invdf.empty:
        df = invdf.copy()
        df["invoice_dt"] = pd.to_datetime(df["invoice_date"], errors="coerce")
        df = df[df["invoice_dt"].notna()].sort_values(["customer_code", "invoice_dt"])
        for code, grp in df.groupby("customer_code"):
            dates = grp["invoice_dt"].dt.normalize().drop_duplicates().sort_values().tolist()
            first_map[code] = dates[0].strftime("%Y-%m-%d")
            if len(dates) >= 2:
                diffs = [(dates[i] - dates[i - 1]).days for i in range(1, len(dates))]
                gap_map[code] = max(diffs)
                last_gap = diffs[-1]
                days_since_last = int((cutoff_ts - dates[-1]).days)
                if last_gap > reactivated_gap_days and days_since_last <= dormant_days:
                    reactivated_set.add(code)
            else:
                gap_map[code] = 0

    out["first_purchase"] = out["code"].map(first_map).fillna(out["last_purchase"])
    out["max_prior_gap_days"] = out["code"].map(gap_map).fillna(0).astype(int)

    first_dt = pd.to_datetime(out["first_purchase"], errors="coerce")
    days_since_first = (cutoff_ts - first_dt).dt.days.fillna(9999)
    trend_val = pd.to_numeric(out.get("trend_pct", np.nan), errors="coerce")

    stages = []
    for idx, row in out.iterrows():
        code = row["code"]
        ds = int(row["days_since"])
        ds_first = int(days_since_first.loc[idx])
        tv = trend_val.loc[idx]
        if ds > dormant_days:
            stages.append("Dormant")
        elif ds_first <= new_window_days:
            stages.append("New")
        elif code in reactivated_set:
            stages.append("Reactivated")
        elif pd.notna(tv) and float(tv) <= -decline_pct:
            stages.append("Declining")
        elif pd.notna(tv) and float(tv) >= growth_pct:
            stages.append("Growing")
        else:
            stages.append("Active")

    out["lifecycle_stage"] = stages
    return out


def build_customer_comparison(cust_df: pd.DataFrame, selected_codes: list[str]) -> pd.DataFrame:
    """Build a side-by-side comparison table for 2 or more selected customers."""
    if cust_df is None or cust_df.empty or not selected_codes:
        return pd.DataFrame()
    sub = cust_df[cust_df["code"].isin(selected_codes)].copy()
    cols = [
        c
        for c in [
            "code",
            "customer_name",
            "segment",
            "lifecycle_stage",
            "total_sales",
            "invoice_count",
            "invoices_per_month",
            "avg_bill",
            "product_breadth",
            "monthly_cv",
            "prior3_sales",
            "recent3_sales",
            "trend_pct",
            "behaviour_score",
            "growth_score",
            "last_purchase",
            "days_since",
        ]
        if c in sub.columns
    ]
    return sub[cols].sort_values("total_sales", ascending=False)


def compute_customer_reorder_cadence(
    cust_df: pd.DataFrame,
    invdf: pd.DataFrame,
    cutoff_date: str,
    *,
    overdue_factor: float = 1.5,
    min_invoices: int = 3,
) -> dict[str, object]:
    """
    Compute per-customer inter-order purchase intervals from validated mdis.FINAL invoice dates
    and detect customers overdue relative to their own historical cadence.
    """
    cols = [
        "code",
        "customer_name",
        "segment",
        "total_sales",
        "distinct_order_days",
        "last_purchase",
        "days_since_last",
        "median_cycle_days",
        "mean_cycle_days",
        "cadence_cv",
        "cadence_regularity",
        "expected_next_date",
        "days_overdue",
        "overdue_ratio",
        "cadence_status",
    ]
    empty_summary = {
        "eligible_repeat_customers": 0,
        "early_churn_risk": 0,
        "overdue_reorder": 0,
        "due_soon": 0,
        "on_schedule": 0,
        "insufficient_history": int(len(cust_df)) if cust_df is not None else 0,
        "median_portfolio_cycle_days": None,
    }
    if cust_df is None or cust_df.empty:
        return {"detail": pd.DataFrame(columns=cols), "summary": empty_summary}

    cutoff_ts = pd.Timestamp(cutoff_date).normalize()
    date_map: dict[str, list[pd.Timestamp]] = {}
    if invdf is not None and not invdf.empty:
        iv = invdf.copy()
        iv["invoice_dt"] = pd.to_datetime(iv["invoice_date"], errors="coerce")
        iv = iv[iv["invoice_dt"].notna()].copy()
        iv["customer_code"] = iv["customer_code"].fillna("").astype(str)
        for code, grp in iv.groupby("customer_code"):
            dates = grp["invoice_dt"].dt.normalize().drop_duplicates().sort_values().tolist()
            date_map[code] = dates

    rows: list[dict] = []
    min_req = max(int(min_invoices), 2)
    eff_factor = max(float(overdue_factor), 1.05)

    for _, crow in cust_df.iterrows():
        code = str(crow["code"])
        dates = date_map.get(code, [])
        n_days = len(dates)
        last_dt = dates[-1] if n_days > 0 else pd.to_datetime(crow.get("last_purchase"), errors="coerce")
        days_since = int((cutoff_ts - last_dt).days) if pd.notna(last_dt) else int(crow.get("days_since", 0))
        last_str = last_dt.strftime("%Y-%m-%d") if pd.notna(last_dt) else str(crow.get("last_purchase", ""))

        if n_days < min_req:
            rows.append(
                {
                    "code": code,
                    "customer_name": str(crow["customer_name"]),
                    "segment": str(crow.get("segment", "")),
                    "total_sales": float(crow.get("total_sales", 0.0) or 0.0),
                    "distinct_order_days": n_days,
                    "last_purchase": last_str,
                    "days_since_last": days_since,
                    "median_cycle_days": None,
                    "mean_cycle_days": None,
                    "cadence_cv": None,
                    "cadence_regularity": "Insufficient history",
                    "expected_next_date": "",
                    "days_overdue": None,
                    "overdue_ratio": None,
                    "cadence_status": "Insufficient history",
                }
            )
            continue

        diffs = [max(1, int((dates[i] - dates[i - 1]).days)) for i in range(1, len(dates))]
        s_diffs = pd.Series(diffs, dtype=float)
        med_cycle = float(s_diffs.median())
        mean_cycle = float(s_diffs.mean())
        std_cycle = float(s_diffs.std(ddof=0)) if len(s_diffs) > 1 else 0.0
        cv = round(std_cycle / mean_cycle, 2) if mean_cycle > 0 else 0.0
        if cv <= 0.35:
            regularity = "Highly regular"
        elif cv <= 0.70:
            regularity = "Moderate"
        else:
            regularity = "Irregular"

        expected_dt = last_dt + timedelta(days=int(round(med_cycle)))
        ratio = round(days_since / med_cycle, 2) if med_cycle > 0 else 0.0
        overdue_days = max(0, int(round(days_since - med_cycle)))

        churn_ratio = max(eff_factor * 1.33, 2.0)
        if ratio >= churn_ratio:
            status = "Early churn risk"
        elif ratio >= eff_factor:
            status = "Overdue reorder"
        elif ratio >= 0.85:
            status = "Due soon"
        else:
            status = "On schedule"

        rows.append(
            {
                "code": code,
                "customer_name": str(crow["customer_name"]),
                "segment": str(crow.get("segment", "")),
                "total_sales": float(crow.get("total_sales", 0.0) or 0.0),
                "distinct_order_days": n_days,
                "last_purchase": last_str,
                "days_since_last": days_since,
                "median_cycle_days": round(med_cycle, 1),
                "mean_cycle_days": round(mean_cycle, 1),
                "cadence_cv": cv,
                "cadence_regularity": regularity,
                "expected_next_date": expected_dt.strftime("%Y-%m-%d"),
                "days_overdue": overdue_days,
                "overdue_ratio": ratio,
                "cadence_status": status,
            }
        )

    out = pd.DataFrame(rows, columns=cols)
    eligible = out[out["cadence_status"] != "Insufficient history"]
    status_order = {
        "Early churn risk": 0,
        "Overdue reorder": 1,
        "Due soon": 2,
        "On schedule": 3,
        "Insufficient history": 4,
    }
    out["_sort_band"] = out["cadence_status"].map(status_order).fillna(5)
    out = (
        out.sort_values(["_sort_band", "total_sales"], ascending=[True, False])
        .drop(columns=["_sort_band"])
        .reset_index(drop=True)
    )

    summary = {
        "eligible_repeat_customers": int(len(eligible)),
        "early_churn_risk": int((out["cadence_status"] == "Early churn risk").sum()),
        "overdue_reorder": int((out["cadence_status"] == "Overdue reorder").sum()),
        "due_soon": int((out["cadence_status"] == "Due soon").sum()),
        "on_schedule": int((out["cadence_status"] == "On schedule").sum()),
        "insufficient_history": int((out["cadence_status"] == "Insufficient history").sum()),
        "median_portfolio_cycle_days": (
            round(float(eligible["median_cycle_days"].median()), 1) if not eligible.empty else None
        ),
    }
    return {"detail": out, "summary": summary}


def classify_cycle_confidence(distinct_order_days: int, cadence_cv: float | None) -> str:
    """Assign Section 9.4 purchase-cycle confidence label (High / Medium / Low / Insufficient)."""
    if distinct_order_days < 3 or cadence_cv is None or pd.isna(cadence_cv):
        return "Insufficient"
    if distinct_order_days >= 6 and float(cadence_cv) <= 0.45:
        return "High"
    if distinct_order_days >= 4 and float(cadence_cv) <= 0.75:
        return "Medium"
    return "Low"


def sync_phase3_sales_and_cycles(
    con,
    *,
    snapshot_key: str,
    cust_df: pd.DataFrame,
    invdf: pd.DataFrame,
    lines_df: pd.DataFrame | None,
    cutoff_date: str,
    run_by: str = "system",
) -> dict[str, int]:
    """Persist Phase 3 monthly sales_metrics and customer_sales_cycles rows deterministically."""
    from core.data_quality import record_calculation_audit

    now = datetime.now().isoformat(timespec="seconds")
    con.execute("DELETE FROM sales_metrics WHERE snapshot_key=?", (snapshot_key,))
    con.execute("DELETE FROM customer_sales_cycles WHERE snapshot_key=?", (snapshot_key,))

    # 1. Monthly sales_metrics (keeping validated mdis.FINAL and unreconciled dis.AMMMOUNT strictly separated)
    sm_count = 0
    if invdf is not None and not invdf.empty:
        iv = invdf.copy()
        iv["dt"] = pd.to_datetime(iv["invoice_date"], errors="coerce")
        iv = iv[iv["dt"].notna()].copy()
        iv["ym"] = iv["dt"].dt.strftime("%Y-%m")
        line_by_ym: dict[str, float] = {}
        if lines_df is not None and not lines_df.empty and "invoice_date" in lines_df.columns:
            ld = lines_df.copy()
            ld["dt"] = pd.to_datetime(ld["invoice_date"], errors="coerce")
            ld = ld[ld["dt"].notna()].copy()
            ld["ym"] = ld["dt"].dt.strftime("%Y-%m")
            line_by_ym = {
                str(ym): float(s)
                for ym, s in ld.groupby("ym")["line_amount"].sum().items()
            }

        m_agg = (
            iv.groupby("ym", as_index=False)
            .agg(
                period_start=("dt", lambda s: s.min().strftime("%Y-%m-%d")),
                period_end=("dt", lambda s: s.max().strftime("%Y-%m-%d")),
                invoice_count=("invoice_key", "nunique"),
                validated_sales=("final_amount", "sum"),
            )
            .sort_values("ym")
        )
        con.executemany(
            """INSERT INTO sales_metrics
               (snapshot_key, period_type, period_start, period_end, customer_code, product_code,
                category, salesman_code, invoice_count, quantity, validated_sales, line_sales_unreconciled,
                return_amount, calculation_version, created_at)
               VALUES (?, 'Monthly', ?, ?, NULL, NULL, NULL, NULL, ?, NULL, ?, ?, NULL, '2.0.0', ?)""",
            [
                (
                    snapshot_key,
                    str(r["period_start"]),
                    str(r["period_end"]),
                    int(r["invoice_count"]),
                    float(r["validated_sales"]),
                    line_by_ym.get(str(r["ym"]), None),
                    now,
                )
                for _, r in m_agg.iterrows()
            ],
        )
        sm_count = len(m_agg)

    # 2. Customer sales cycles
    cad = compute_customer_reorder_cadence(cust_df, invdf, cutoff_date)
    det = cad["detail"]
    first_map: dict[str, str] = {}
    if invdf is not None and not invdf.empty:
        iv_f = invdf.copy()
        iv_f["dt"] = pd.to_datetime(iv_f["invoice_date"], errors="coerce")
        iv_f = iv_f[iv_f["dt"].notna()]
        first_map = {
            str(c): d.strftime("%Y-%m-%d")
            for c, d in iv_f.groupby("customer_code")["dt"].min().items()
        }

    if not det.empty:
        con.executemany(
            """INSERT INTO customer_sales_cycles
               (snapshot_key, customer_code, product_code, first_purchase_date, last_purchase_date,
                purchase_count, avg_days_between_orders, expected_next_purchase_date, observed_cycle_days,
                cycle_confidence, created_at)
               VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    snapshot_key,
                    str(r["code"]),
                    first_map.get(str(r["code"]), str(r["last_purchase"])),
                    str(r["last_purchase"]),
                    int(r["distinct_order_days"]),
                    None if pd.isna(r["mean_cycle_days"]) else float(r["mean_cycle_days"]),
                    str(r["expected_next_date"]) or None,
                    None if pd.isna(r["median_cycle_days"]) else float(r["median_cycle_days"]),
                    classify_cycle_confidence(
                        int(r["distinct_order_days"]),
                        None if pd.isna(r["cadence_cv"]) else float(r["cadence_cv"]),
                    ),
                    now,
                )
                for _, r in det.iterrows()
            ],
        )

    con.commit()
    record_calculation_audit(
        con,
        snapshot_key=snapshot_key,
        module="Advanced Sales Intelligence",
        calculation_name="sales_metrics_and_cycles",
        calculation_version="2.0.0",
        source_table="invoice_sales + invoice_lines",
        source_row_count=len(invdf) if invdf is not None else 0,
        excluded_row_count=0,
        run_status="Success",
        run_by=run_by,
    )
    return {"sales_metrics": sm_count, "customer_sales_cycles": len(det)}


def load_customer_sales_cycles(con, snapshot_key: str) -> pd.DataFrame:
    """Load persisted customer_sales_cycles rows."""
    return pd.read_sql_query(
        """SELECT customer_code, first_purchase_date, last_purchase_date, purchase_count,
                  avg_days_between_orders, expected_next_purchase_date, observed_cycle_days, cycle_confidence
           FROM customer_sales_cycles WHERE snapshot_key=? ORDER BY purchase_count DESC""",
        con,
        params=(snapshot_key,),
    )


def load_sales_metrics(con, snapshot_key: str) -> pd.DataFrame:
    """Load persisted sales_metrics rows."""
    return pd.read_sql_query(
        """SELECT period_type, period_start, period_end, invoice_count, validated_sales, line_sales_unreconciled
           FROM sales_metrics WHERE snapshot_key=? ORDER BY period_start""",
        con,
        params=(snapshot_key,),
    )


def compute_customer_profit_from_snapshot(
    con,
    archive_dir,
    selected_snapshot,
    cust_df: pd.DataFrame,
) -> pd.DataFrame:
    """Compute per-customer profit using purchase rate (LPRATE/prate) vs sold rate (AMMMOUNT)."""
    import csv
    import io
    import zipfile
    from pathlib import Path

    cols = [
        "customer_code",
        "customer_name",
        "city",
        "sold_lines",
        "billed_qty",
        "free_qty",
        "costed_lines",
        "sold_amount",
        "purchase_cost",
        "profit_amount",
        "margin_pct",
    ]
    skey = str(getattr(selected_snapshot, "snapshot_key", "") or "").strip()
    if not skey:
        return pd.DataFrame(columns=cols)

    valid_keys = {
        str(r[0])
        for r in con.execute(
            "SELECT invoice_key FROM invoice_sales WHERE snapshot_key=?", (skey,)
        ).fetchall()
    }
    prate_map = {
        str(r[0]).strip().upper(): float(r[1] or 0.0)
        for r in con.execute(
            "SELECT product_code, prate FROM product_commercial_catalog WHERE snapshot_key=?",
            (skey,),
        ).fetchall()
    }
    cust_map: dict[str, tuple[str, str]] = {}
    if cust_df is not None and not cust_df.empty:
        for _, cr in cust_df.iterrows():
            cc = str(cr.get("code") or "").strip().upper()
            if cc:
                cust_map[cc] = (
                    str(cr.get("customer_name") or cc),
                    str(cr.get("city") or ""),
                )

    def _f(v) -> float:
        try:
            return float(str(v or "").strip() or 0.0)
        except Exception:
            return 0.0

    src_file = str(getattr(selected_snapshot, "source_file", "") or "").strip()
    arch_path = Path(archive_dir)
    zips = sorted(arch_path.glob(f"*{src_file}")) if src_file and arch_path.exists() else []
    line_rows: list[tuple[str, float, float, float, float, int]] = []

    if zips and valid_keys:
        with zipfile.ZipFile(zips[-1]) as zf:
            dis_candidates = [
                n for n in zf.namelist() if n.lower().endswith("/dis.csv") or n.lower() == "dis.csv"
            ]
            if dis_candidates:
                raw = zf.read(dis_candidates[0]).decode("utf-8", "replace")
                for row in csv.DictReader(io.StringIO(raw)):
                    codep = str(row.get("CODEP") or "").strip().upper()
                    vcn = str(row.get("VCN") or "").strip().upper()
                    dt_raw = str(row.get("DATE") or "").strip()
                    parts = dt_raw.split("-")
                    dt_iso = (
                        f"{parts[2]}-{parts[1]}-{parts[0]}"
                        if len(parts) == 3 and len(parts[2]) == 4
                        else dt_raw
                    )
                    if f"{codep}|{dt_iso}|{vcn}" not in valid_keys:
                        continue
                    pcode = str(row.get("CODE") or "").strip().upper()
                    qty = _f(row.get("QTY"))
                    free = _f(row.get("FREE"))
                    sold_amt = _f(row.get("AMMMOUNT"))
                    lprate = _f(row.get("LPRATE"))
                    pur_rate = lprate if lprate > 0 else prate_map.get(pcode, 0.0)
                    cost = (qty + free) * pur_rate if pur_rate > 0 else 0.0
                    line_rows.append((codep, qty, free, sold_amt, cost, 1 if pur_rate > 0 else 0))

    if not line_rows:
        # Fallback using SQLite invoice_lines + product_commercial_catalog (rate_ptr & prate)
        sql_rows = con.execute(
            """SELECT il.customer_code, il.product_code, COALESCE(il.line_amount, 0),
                      COALESCE(p.rate_ptr, 0), COALESCE(p.prate, 0)
               FROM invoice_lines il
               LEFT JOIN product_commercial_catalog p
                 ON p.snapshot_key = il.snapshot_key AND p.product_code = il.product_code
               WHERE il.snapshot_key = ?""",
            (skey,),
        ).fetchall()
        for cc_raw, _pc, lamt, rptr, prate in sql_rows:
            cc = str(cc_raw or "").strip().upper()
            amt = float(lamt or 0.0)
            est_qty = (amt / float(rptr)) if float(rptr or 0.0) > 0 else 0.0
            has_cost = 1 if (float(prate or 0.0) > 0 and est_qty > 0) else 0
            cost = est_qty * float(prate) if has_cost else 0.0
            line_rows.append((cc, est_qty, 0.0, amt, cost, has_cost))

    if not line_rows:
        return pd.DataFrame(columns=cols)

    df = pd.DataFrame(
        line_rows,
        columns=["customer_code", "qty", "free", "sold_amt", "cost", "has_cost"],
    )
    agg = df.groupby("customer_code", as_index=False).agg(
        sold_lines=("qty", "count"),
        billed_qty=("qty", "sum"),
        free_qty=("free", "sum"),
        costed_lines=("has_cost", "sum"),
        sold_amount=("sold_amt", "sum"),
        purchase_cost=("cost", "sum"),
    )
    agg["sold_amount"] = agg["sold_amount"].round(2)
    agg["purchase_cost"] = agg["purchase_cost"].round(2)
    agg["profit_amount"] = (agg["sold_amount"] - agg["purchase_cost"]).round(2)
    agg["margin_pct"] = np.where(
        agg["sold_amount"] > 0,
        (agg["profit_amount"] / agg["sold_amount"] * 100.0).round(2),
        0.0,
    )
    agg["customer_name"] = agg["customer_code"].map(lambda c: cust_map.get(c, (c, ""))[0])
    agg["city"] = agg["customer_code"].map(lambda c: cust_map.get(c, ("", ""))[1])
    agg = agg[cols].sort_values("profit_amount", ascending=False).reset_index(drop=True)
    return agg
