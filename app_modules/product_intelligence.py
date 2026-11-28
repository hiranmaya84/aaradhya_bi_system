"""Product & category intelligence tab (clearly separating unreconciled dis.AMMMOUNT)."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from app_modules.common import csv_download
from core.auth import has_permission
from core.database import (
    ensure_invoice_detail,
    load_invoice_lines,
    load_product_master,
    save_product_master_mapping,
)
from core.formatting import format_inr
from core.product_calculations import (
    build_customer_product_matrix,
    compute_product_analysis,
    identify_product_insights,
)


def render_product_intelligence_tab(
    con, archive_dir: Path, selected, key: str, cust: pd.DataFrame, cfg: dict, *, current_user: dict
) -> None:
    """Render product analysis, customer-product matrix, insights, and manual master mapping."""
    user_id = int(current_user["user_id"])
    can_manage = has_permission(current_user.get("role"), "manage_field_visits")
    st.subheader("Product & category intelligence")
    st.warning(
        "Accounting safeguard: Product-line totals come from `dis.AMMMOUNT`, whose relationship to discounts, "
        "tax, adjustments, and returns is not yet reconciled. Treat line amounts as unreconciled indicators, "
        "never as validated revenue (`mdis.FINAL`)."
    )

    ensure_invoice_detail(con, archive_dir, selected)
    lines_df = load_invoice_lines(con, key)
    if lines_df.empty:
        st.info("No matched invoice-line records are available for this snapshot.")
        return

    products_df = load_product_master(con, key)
    prod_df = compute_product_analysis(lines_df, total_customers=len(cust), products_df=products_df)
    thresholds = cfg.get("thresholds", {})
    reporting = cfg.get("reporting", {})

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Products purchased", f"{len(prod_df):,}")
    k2.metric("Matched invoice lines", f"{len(lines_df):,}")
    k3.metric(
        "Unreconciled line sum (dis.AMMMOUNT)",
        format_inr(float(prod_df["unreconciled_line_amount"].sum())),
    )
    mapped_cats = int(prod_df["category"].astype(str).str.strip().ne("").sum())
    k4.metric("Products with approved category", f"{mapped_cats:,}")

    st.markdown("**Product performance summary (unreconciled dis.AMMMOUNT)**")
    prod_query = st.selectbox(
        "Filter by product category (approved mapping)",
        ["All categories"]
        + sorted([c for c in prod_df["category"].unique().tolist() if str(c).strip()]),
        key="prod_cat_filter",
    )
    view_p = prod_df.copy()
    if prod_query != "All categories":
        view_p = view_p[view_p["category"] == prod_query]

    st.dataframe(view_p, width="stretch", height=420, alt="Product intelligence table")
    csv_download(view_p, "aaradhya_product_intelligence.csv", "Download product intelligence CSV")

    st.divider()
    st.markdown("**Customer-product purchase matrix**")
    st.caption(
        "Cells marked `Not recorded` simply indicate no matched invoice lines for that product in this snapshot. "
        "Do not assume every unrecorded product is a sales opportunity."
    )
    top_n = int(
        st.slider(
            "Number of top products in matrix",
            min_value=10,
            max_value=50,
            value=int(reporting.get("matrix_top_products", 25)),
            step=5,
            key="matrix_top_n",
        )
    )
    seg_filter = st.multiselect(
        "Filter matrix customers by segment",
        sorted(cust["segment"].unique().tolist()),
        default=sorted(cust["segment"].unique().tolist()),
        key="matrix_seg_filter",
    )
    sel_codes = cust[cust["segment"].isin(seg_filter)]["code"].tolist()
    matrix_df = build_customer_product_matrix(
        lines_df, cust, top_n_products=top_n, selected_codes=sel_codes
    )
    if not matrix_df.empty:
        st.dataframe(matrix_df, width="stretch", height=420, alt="Customer product purchase matrix")
        csv_download(matrix_df, "aaradhya_customer_product_matrix.csv", "Download customer-product matrix CSV")
    else:
        st.info("No matrix data for the selected segment filter.")

    st.divider()
    st.markdown("**Product insights & narrow-breadth accounts**")
    insights = identify_product_insights(
        prod_df,
        cust,
        narrow_breadth_threshold=int(thresholds.get("narrow_breadth_threshold", 8)),
    )
    i1, i2 = st.columns(2)
    with i1:
        st.markdown("**Rising customer penetration (recent vs prior 3 months)**")
        st.dataframe(
            insights["rising_penetration"][
                ["product_code", "product_name", "prior_3m_customers", "recent_3m_customers", "penetration_change_customers"]
            ],
            width="stretch",
            alt="Rising penetration products",
        )
        st.markdown("**Niche products (purchased by 3 or fewer customers)**")
        st.dataframe(
            insights["niche"][
                ["product_code", "product_name", "customers_purchasing", "invoice_count", "unreconciled_line_amount"]
            ],
            width="stretch",
            alt="Niche products",
        )
    with i2:
        st.markdown("**Declining recorded line amounts (>=20% drop)**")
        st.dataframe(
            insights["declining_purchases"][
                ["product_code", "product_name", "prior_3m_line_amount", "recent_3m_line_amount", "line_amount_trend_pct"]
            ],
            width="stretch",
            alt="Declining products",
        )
        st.markdown(
            f"**Customers with narrow product breadth (<{int(thresholds.get('narrow_breadth_threshold', 8))} products)**"
        )
        narrow = insights["narrow_breadth_customers"]
        if not narrow.empty:
            st.dataframe(
                narrow[["code", "customer_name", "segment", "product_breadth", "total_sales", "invoice_count"]],
                width="stretch",
                alt="Narrow breadth customers",
            )

    st.divider()
    with st.expander("Approved product master attributes (manual mapping)"):
        st.caption(
            "Populate optional category, therapeutic category, brand, manufacturer, form, strength, and pack size "
            "from verified data. Attributes are never inferred automatically from product names."
        )
        if products_df.empty:
            st.info("No product master records stored for this snapshot.")
        elif not can_manage:
            st.info(
                f"Role **{current_user.get('role')}** cannot edit product master attributes."
            )
        else:
            p_codes = products_df["code"].tolist()
            p_lookup = products_df.set_index("code").to_dict("index")
            sel_p = st.selectbox(
                "Select product to update",
                p_codes,
                format_func=lambda c: f"{c} · {p_lookup[c]['product_name']}",
                key="prod_master_select",
            )
            cur = p_lookup[sel_p]
            with st.form("product_master_form"):
                c1, c2, c3 = st.columns(3)
                cat = c1.text_input("Product category", value=str(cur.get("category", "") or ""))
                tcat = c2.text_input(
                    "Therapeutic category", value=str(cur.get("therapeutic_category", "") or "")
                )
                brand = c3.text_input("Brand", value=str(cur.get("brand", "") or ""))
                c4, c5, c6, c7 = st.columns(4)
                mfr = c4.text_input("Manufacturer", value=str(cur.get("manufacturer", "") or ""))
                pform = c5.text_input("Product form", value=str(cur.get("product_form", "") or ""))
                strength = c6.text_input("Strength", value=str(cur.get("strength", "") or ""))
                pack = c7.text_input("Pack size", value=str(cur.get("pack_size", "") or ""))
                if st.form_submit_button("Save approved product attributes", type="primary"):
                    try:
                        save_product_master_mapping(
                            con,
                            snapshot_key=key,
                            product_code=sel_p,
                            category=cat,
                            therapeutic_category=tcat,
                            brand=brand,
                            manufacturer=mfr,
                            product_form=pform,
                            strength=strength,
                            pack_size=pack,
                            acting_user_id=user_id,
                        )
                        st.success(f"Saved approved attributes for {sel_p}.")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))
