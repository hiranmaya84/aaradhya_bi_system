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
    compute_cross_sell_gaps,
    compute_product_analysis,
    compute_product_basket_affinity,
    compute_product_repeat_stability,
    identify_product_insights,
)


def render_product_intelligence_tab(
    con, archive_dir: Path, selected, key: str, cust: pd.DataFrame, cfg: dict, *, current_user: dict
) -> None:
    """Render product analysis, customer-product matrix, insights, and manual master mapping."""
    user_id = int(current_user["user_id"])
    can_manage = has_permission(current_user.get("role"), "manage_field_visits")
    st.subheader(":material/science: Product & category intelligence")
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

    st.markdown(":material/currency_rupee: Product performance summary (unreconciled dis.AMMMOUNT)")
    prod_query = st.selectbox(
        "Filter by product category (approved mapping)",
        ["All categories"]
        + sorted([c for c in prod_df["category"].unique().tolist() if str(c).strip()]),
        key="prod_cat_filter",
    )
    view_p = prod_df.copy()
    if prod_query != "All categories":
        view_p = view_p[view_p["category"] == prod_query]

    st.dataframe(view_p, width="stretch", height=420, alt="Product intelligence table", hide_index=True)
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
        st.dataframe(matrix_df, width="stretch", height=420, alt="Customer product purchase matrix", hide_index=True)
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
            hide_index=True,
        )
        st.markdown("**Niche products (purchased by 3 or fewer customers)**")
        st.dataframe(
            insights["niche"][
                ["product_code", "product_name", "customers_purchasing", "invoice_count", "unreconciled_line_amount"]
            ],
            width="stretch",
            alt="Niche products",
            hide_index=True,
        )
    with i2:
        st.markdown("**Declining recorded line amounts (>=20% drop)**")
        st.dataframe(
            insights["declining_purchases"][
                ["product_code", "product_name", "prior_3m_line_amount", "recent_3m_line_amount", "line_amount_trend_pct"]
            ],
            width="stretch",
            alt="Declining products",
            hide_index=True,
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
                hide_index=True,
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
                comp_val = st.text_input("Composition (Salt / Generic Formula)", value=str(cur.get("composition", "") or ""))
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
                            composition=comp_val,
                            acting_user_id=user_id,
                        )
                        st.success(f"Saved approved attributes for {sel_p}.")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))


def render_basket_cross_sell_tab(
    con,
    archive_dir: Path,
    selected,
    key: str,
    cust: pd.DataFrame,
) -> None:
    """Render product repeat-order stability, basket co-occurrence affinity, and cross-sell prompts."""
    st.subheader(":material/payments: Product basket affinity, repeat stability & cross-sell gaps")
    st.warning(
        "Accounting & interpretation safeguard: Line amounts use unreconciled `dis.AMMMOUNT`. "
        "Basket pairs reflect invoice co-occurrence only; unrecorded products are prompts for field discussion, not proof of demand."
    )
    ensure_invoice_detail(con, archive_dir, selected)
    lines_df = load_invoice_lines(con, key)
    if lines_df.empty:
        st.info("No matched invoice-line records are available for this snapshot.")
        return

    stab_df = compute_product_repeat_stability(lines_df, min_customers=2)
    min_co = int(
        st.slider(
            "Minimum co-occurring invoices for basket affinity",
            min_value=2,
            max_value=15,
            value=3,
            key="basket_min_co_slider",
        )
    )
    aff_df = compute_product_basket_affinity(lines_df, min_co_invoices=min_co, top_n=40)
    gaps_df = compute_cross_sell_gaps(lines_df, cust, aff_df)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric(
        "Core anchor SKUs",
        f"{int((stab_df['stability_band'] == 'Core anchor SKU').sum()) if not stab_df.empty else 0:,}",
    )
    m2.metric("Steady repeat SKUs", f"{int((stab_df['stability_band'] == 'Steady repeat').sum()) if not stab_df.empty else 0:,}")
    m3.metric("High-lift SKU pairs", f"{len(aff_df):,}")
    m4.metric("Cross-sell discussion leads", f"{len(gaps_df):,}")

    st.markdown("**SKU repeat-order stability**")
    if stab_df.empty:
        st.info("Insufficient repeat purchase lines to compute SKU stability.")
    else:
        bands = sorted(stab_df["stability_band"].unique().tolist())
        sel_bands = st.multiselect("Stability band", bands, default=bands, key="sku_stab_band")
        sview = stab_df[stab_df["stability_band"].isin(sel_bands)]
        st.dataframe(sview, width="stretch", height=320, alt="Product repeat stability", hide_index=True)
        csv_download(sview, "aaradhya_sku_repeat_stability.csv", "Download SKU stability CSV")

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Top co-purchased product basket pairs (Lift > 1.0)**")
        if aff_df.empty:
            st.info("No product pairs meet the minimum co-occurrence threshold.")
        else:
            st.dataframe(aff_df, width="stretch", height=320, alt="Product basket affinity pairs", hide_index=True)
            csv_download(aff_df, "aaradhya_basket_affinity.csv", "Download basket affinity CSV")
    with c2:
        st.markdown("**Cross-sell discussion candidates (repeated anchor SKU, companion not recorded)**")
        if gaps_df.empty:
            st.info("No cross-sell gap prompts identified at current thresholds.")
        else:
            st.dataframe(gaps_df, width="stretch", height=320, alt="Cross-sell discussion leads", hide_index=True)
            csv_download(gaps_df, "aaradhya_cross_sell_leads.csv", "Download cross-sell leads CSV")


def render_first_aid_kits_tab(con, archive_dir, selected, key: str, cust: pd.DataFrame) -> None:
    """Render 4 tiered First Aid Box concepts with live stock, pricing, PDF brochure & WhatsApp pitch."""
    from core.first_aid_kits import (
        FIRST_AID_KIT_PRESETS,
        build_first_aid_kit_pdf,
        build_first_aid_kit_quote,
    )
    from core.inventory_intelligence import load_company_product_catalog

    st.subheader(":material/medical_services: First Aid Box & Combo Kit Builder")
    st.caption(
        "4 ready-to-pack First Aid Box concepts built from your live inventory (`PRATE`, `RATEA`, `MRP`, and current stock). "
        "Adjust box/pouch packaging cost or download a shareable PDF & WhatsApp pitch."
    )

    cat_df = load_company_product_catalog(con, key, archive_dir=archive_dir)
    if cat_df.empty:
        st.info("Upload a Marg snapshot with product catalog first.")
        return

    preset_keys = list(FIRST_AID_KIT_PRESETS.keys())
    c1, c2 = st.columns([2, 1])
    sel_preset = c1.selectbox(
        "Select First Aid Kit concept",
        preset_keys,
        format_func=lambda k: FIRST_AID_KIT_PRESETS[k]["name"],
        key="fak_preset_sel",
    )
    default_box = float(FIRST_AID_KIT_PRESETS[sel_preset]["default_box_cost"])
    box_cost = c2.number_input(
        "Box / pouch packaging cost (₹)",
        min_value=0.0,
        max_value=1000.0,
        value=default_box,
        step=5.0,
        key=f"fak_box_cost_{sel_preset}",
    )

    quote = build_first_aid_kit_quote(
        con,
        snapshot_key=key,
        preset_key=sel_preset,
        box_packaging_cost=float(box_cost),
        catalog_df=cat_df,
        archive_dir=archive_dir,
    )
    df = quote["tables"]["Kit Contents & Pricing"]

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Items in kit", len(df))
    k2.metric("Buildable kits", f"{quote['max_buildable_kits']:,}")
    k3.metric("Cost (incl. box)", f"₹{quote['total_cost']:,.2f}")
    k4.metric("Wholesale price", f"₹{quote['suggested_wholesale']:,.2f}")
    k5.metric("Margin %", f"{quote['profit_pct']:.1f}%")

    if quote["max_buildable_kits"] <= 2:
        st.warning(
            f"Only **{quote['max_buildable_kits']}** complete kit(s) can be packed from current stock "
            "(check low-stock items highlighted in the table below before taking bulk orders)."
        )

    b1, b2 = st.columns(2)
    b1.download_button(
        "Download Kit Brochure / Quote (PDF)",
        data=build_first_aid_kit_pdf(quote),
        file_name=f"first_aid_kit_{sel_preset}.pdf",
        mime="application/pdf",
        type="primary",
        width="stretch",
        key=f"dl_fak_pdf_{sel_preset}",
    )
    b2.link_button("Share Pitch on WhatsApp", quote["whatsapp_url"], width="stretch")

    st.dataframe(df, width="stretch", hide_index=True, alt="Product Intelligence data table")
    with st.expander("Preview WhatsApp pitch"):
        st.text_area("WhatsApp message", value=quote["whatsapp_message"], height=220, key=f"fak_wa_{sel_preset}")


def render_product_composition_tab(
    con,
    archive_dir: Path,
    selected,
    key: str,
    *,
    current_user: dict,
) -> None:
    """Render Product Composition (Salt / Generic Formula) repository, auto-resolver, and bulk import/export."""
    from core.product_composition import (
        auto_populate_compositions,
        build_composition_brand_comparison_table,
        canonical_composition_key,
        export_composition_brand_comparison_excel,
        export_composition_brand_comparison_pdf,
        export_composition_items_excel,
        export_composition_items_pdf,
        export_compositions_excel,
        import_compositions_file,
        load_composition_wise_item_list,
        save_product_composition,
    )

    st.subheader(":material/medication: Product Compositions (Salt / Generic Repository)")
    st.caption(
        "View, auto-fetch, search by salt/molecule, and store compositions for every product in your catalog."
    )

    products_df = load_product_master(con, key)
    if products_df.empty:
        st.info("No product master records stored for this snapshot.")
        return

    can_manage = has_permission(str(current_user.get("role", "")), "manage_field_visits")
    _raw_uid = current_user.get("user_id") or current_user.get("id")
    user_id = int(_raw_uid) if _raw_uid is not None else None

    comp_s = products_df["composition"].fillna("").astype(str).str.strip()
    total_p = len(products_df)
    with_comp = int((comp_s != "").sum())
    missing_comp = total_p - with_comp
    cov_pct = (with_comp / total_p * 100.0) if total_p else 0.0

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Total Products", f"{total_p:,}")
    k2.metric("With Composition", f"{with_comp:,}")
    k3.metric("Missing Composition", f"{missing_comp:,}")
    k4.metric("Coverage", f"{cov_pct:.1f}%")

    if can_manage:
        st.markdown("##### Auto-Fetch & Store Compositions")
        c_opt1, c_opt2, c_opt3, c_btn = st.columns([2, 1, 1, 1.4])
        use_online = c_opt1.checkbox(
            "Also query OpenFDA / RxNorm online for unmatched products",
            value=False,
            key="comp_use_online",
        )
        max_online = int(
            c_opt2.number_input("Max online lookups/run", min_value=5, max_value=250, value=40, step=10, key="comp_max_online")
        )
        overwrite = c_opt3.checkbox("Overwrite existing", value=False, key="comp_overwrite")
        if c_btn.button("Get & Store Compositions", type="primary", width="stretch", key="comp_auto_btn"):
            with st.spinner("Resolving and storing compositions..."):
                stats = auto_populate_compositions(
                    con,
                    key,
                    use_online=use_online,
                    max_online=max_online,
                    overwrite=overwrite,
                    acting_user_id=user_id,
                )
            st.success(
                f"Done: {stats['newly_populated']:,} newly stored, "
                f"{stats['already_had']:,} already had compositions, "
                f"{stats['still_missing']:,} still missing."
            )
            st.rerun()

    st.markdown("##### Composition-wise Item List (MRP, Company & Rates)")
    comp_items_df = load_composition_wise_item_list(con, key, archive_dir=archive_dir)
    comp_items_df["_canon_comp"] = comp_items_df["Composition"].map(canonical_composition_key)
    distinct_comps = sorted(
        {c for c in comp_items_df["_canon_comp"].fillna("").astype(str).str.strip().tolist() if c}
    )

    f1, f2, f3 = st.columns([1.4, 1.4, 1.0])
    sel_comp = f1.selectbox(
        "Filter by Composition",
        ["All Compositions"] + distinct_comps,
        key="comp_sel_filter",
    )
    q_search = f2.text_input("Search product, company, code, or composition", key="comp_search_q")
    status_filter = f3.selectbox("Status", ["All Products", "With Composition", "Missing Composition"], key="comp_filter_sel")

    view = comp_items_df.copy()
    if sel_comp != "All Compositions":
        view = view[view["_canon_comp"] == sel_comp]
    view = view.drop(columns=["_canon_comp"], errors="ignore")
    if status_filter == "With Composition":
        view = view[view["Composition"].astype(str).str.strip() != ""]
    elif status_filter == "Missing Composition":
        view = view[view["Composition"].astype(str).str.strip() == ""]

    if q_search.strip():
        ql = q_search.strip().lower()
        mask = (
            view["Product Code"].fillna("").astype(str).str.lower().str.contains(ql, regex=False)
            | view["Product Name"].fillna("").astype(str).str.lower().str.contains(ql, regex=False)
            | view["Composition"].fillna("").astype(str).str.lower().str.contains(ql, regex=False)
            | view["Company"].fillna("").astype(str).str.lower().str.contains(ql, regex=False)
        )
        view = view[mask]

    st.markdown("##### Composition-Wise Brand Comparison Table (1 Composition per Row)")
    r_c1, r_c2 = st.columns([1.4, 1.0])
    rate_choice = r_c1.radio(
        "Rate Column",
        ["Trade Rate (PTR)", "Purchase Rate (PRATE)"],
        horizontal=True,
        key="comp_rate_choice",
    )
    max_brands = int(
        r_c2.selectbox("Brands per Row", [4, 5, 6], index=0, key="comp_max_brands")
    )
    eff_rate_col = "PTR / Sale Rate (INR)" if rate_choice.startswith("Trade") else "Purchase Rate (INR)"
    pivoted_df = build_composition_brand_comparison_table(
        view,
        max_brands=max_brands,
        rate_col=eff_rate_col,
    )

    if not pivoted_df.empty:
        import html as _html

        # Render 2-tier grouped HTML table matching the side-by-side comparison format (light & dark mode safe)
        bdr = "rgba(148,163,184,0.32)"
        group_bg = ["#1D4ED8", "#0F766E", "#475569", "#64748B", "#2563EB", "#0D9488"]
        hdr1 = [
            f"<th style='background:#1E3A8A;color:#fff;padding:8px;border:1px solid {bdr};'>S.No.</th>",
            f"<th style='background:#1E3A8A;color:#fff;padding:8px;border:1px solid {bdr};'>Composition &amp; Strength</th>",
        ]
        hdr2 = [
            f"<th style='background:#1E3A8A;color:#fff;padding:6px;border:1px solid {bdr};'>—</th>",
            f"<th style='background:#1E3A8A;color:#fff;padding:6px;border:1px solid {bdr};'>Active Ingredient (Pack Size)</th>",
        ]
        for b_i in range(1, max_brands + 1):
            bg = group_bg[(b_i - 1) % len(group_bg)]
            sub_lbl = "Primary" if b_i == 1 else "Alternative"
            hdr1.append(
                f"<th colspan='3' style='background:{bg};color:#fff;padding:8px;border:1px solid {bdr};text-align:center;'>BRAND {b_i} ({sub_lbl})</th>"
            )
            for sc in ("Brand", "MRP", "Rate"):
                hdr2.append(
                    f"<th style='background:{bg};color:#fff;padding:6px;border:1px solid {bdr};text-align:center;'>{sc}</th>"
                )
        hdr1.append(f"<th style='background:#0F766E;color:#fff;padding:8px;border:1px solid {bdr};text-align:center;'>Best Price / Lowest Rate</th>")
        hdr2.append(f"<th style='background:#0F766E;color:#fff;padding:6px;border:1px solid {bdr};text-align:center;'>Lowest Rate (Brand)</th>")

        body_rows: list[str] = []
        for idx_r, (_, r) in enumerate(pivoted_df.head(150).iterrows()):
            row_bg = "var(--secondary-background-color)" if idx_r % 2 == 0 else "rgba(148,163,184,0.10)"
            tds = [
                f"<td style='padding:7px;border:1px solid {bdr};text-align:center;font-weight:700;'>{r['S.No.']}</td>",
                f"<td style='padding:7px;border:1px solid {bdr};font-weight:600;'>{_html.escape(str(r['Composition & Strength'])).replace(chr(10), '<br/>')}</td>",
            ]
            for b_i in range(1, max_brands + 1):
                b_txt = _html.escape(str(r[f"Brand {b_i}"])).replace("\n", "<br/>")
                m_txt = _html.escape(str(r[f"Brand {b_i} MRP"]))
                r_txt = _html.escape(str(r[f"Brand {b_i} Rate"]))
                tds.append(f"<td style='padding:7px;border:1px solid {bdr};'>{b_txt}</td>")
                tds.append(f"<td style='padding:7px;border:1px solid {bdr};text-align:center;'>{m_txt}</td>")
                tds.append(f"<td style='padding:7px;border:1px solid {bdr};text-align:center;font-weight:700;'>{r_txt}</td>")
            best_txt = _html.escape(str(r["Best Price / Lowest Rate"])).replace("\n", "<br/>")
            tds.append(
                f"<td style='padding:7px;border:1px solid {bdr};background:rgba(22,163,74,0.16);color:var(--text-color);text-align:center;font-weight:700;'>{best_txt}</td>"
            )
            body_rows.append(f"<tr style='background:{row_bg};color:var(--text-color);'>{''.join(tds)}</tr>")

        html_tbl = (
            f"<div style='overflow-x:auto;border:1px solid {bdr};border-radius:8px;'>"
            "<table style='width:100%;border-collapse:collapse;font-size:12px;line-height:1.35;'>"
            f"<thead><tr>{''.join(hdr1)}</tr><tr>{''.join(hdr2)}</tr></thead>"
            f"<tbody>{''.join(body_rows)}</tbody></table></div>"
        )
        st.markdown(html_tbl, unsafe_allow_html=True)
        if len(pivoted_df) > 150:
            st.caption(f"Showing first 150 of {len(pivoted_df):,} compositions in preview; download Excel/PDF for the full table.")
    else:
        st.info("No products with stored compositions match the current filter.")

    cdl1, cdl2 = st.columns(2)
    cdl1.download_button(
        "Download Brand Comparison Table (Excel)",
        data=export_composition_brand_comparison_excel(pivoted_df, max_brands=max_brands, rate_label=rate_choice),
        file_name=f"composition_brand_comparison_{key}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        width="stretch",
        key="comp_brand_cmp_xlsx",
    )
    cdl2.download_button(
        "Download Brand Comparison Table (PDF)",
        data=export_composition_brand_comparison_pdf(pivoted_df, max_brands=max_brands, rate_label=rate_choice),
        file_name=f"composition_brand_comparison_{key}.pdf",
        mime="application/pdf",
        width="stretch",
        key="comp_brand_cmp_pdf",
    )

    with st.expander("Flat Item List View (1 Item per Row)", expanded=False):
        st.dataframe(view, width="stretch", hide_index=True, alt="Product Intelligence data table")

    d1, d2, d3 = st.columns(3)
    d1.download_button(
        "Download Composition Item List (Excel)",
        data=export_composition_items_excel(view, title_label=sel_comp),
        file_name=f"composition_wise_items_{key}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        width="stretch",
        key="comp_items_dl_xlsx",
    )
    d2.download_button(
        "Download Composition Item List (PDF)",
        data=export_composition_items_pdf(view, title_label=sel_comp),
        file_name=f"composition_wise_items_{key}.pdf",
        mime="application/pdf",
        width="stretch",
        key="comp_items_dl_pdf",
    )
    d3.download_button(
        "Download Bulk Edit Template (Excel)",
        data=export_compositions_excel(products_df),
        file_name=f"product_compositions_template_{key}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        width="stretch",
        key="comp_dl_xlsx",
    )

    if can_manage:
        with st.expander("Bulk Upload Compositions (.xlsx / .csv)", expanded=False):
            up_file = st.file_uploader(
                "Bulk Upload Compositions (.xlsx / .csv with Product Code or Product Name & Composition)",
                type=["xlsx", "xls", "csv"],
                key="comp_bulk_upload",
            )
            if up_file is not None and st.button("Import Uploaded Compositions", key="comp_import_btn"):
                try:
                    imp_stats = import_compositions_file(
                        con,
                        up_file.getvalue(),
                        up_file.name,
                        snapshot_key=key,
                        acting_user_id=user_id,
                    )
                    st.success(
                        f"Imported compositions: {imp_stats['updated']:,} updated, "
                        f"{imp_stats['skipped']:,} skipped, {imp_stats.get('unmatched', 0):,} unmatched."
                    )
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))

        st.markdown("##### Edit Single Product Composition")
        p_codes = products_df["code"].tolist()
        p_lookup = products_df.set_index("code").to_dict("index")
        sel_p = st.selectbox(
            "Select product",
            p_codes,
            format_func=lambda c: f"{c} · {p_lookup[c]['product_name']}",
            key="comp_single_sel",
        )
        cur_comp = str(p_lookup[sel_p].get("composition") or "")
        with st.form("comp_single_form"):
            new_comp = st.text_input("Composition (Salt / Generic Formula)", value=cur_comp)
            if st.form_submit_button("Save Composition", type="primary"):
                try:
                    save_product_composition(
                        con,
                        snapshot_key=key,
                        product_code=sel_p,
                        composition=new_comp,
                        acting_user_id=user_id,
                    )
                    st.success(f"Saved composition for {sel_p}.")
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))

