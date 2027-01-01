"""Messaging & Campaigns hub: segment-wise WhatsApp offers, payment reminders & webhook dispatch."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from app_modules.common import csv_download
from core.auth import has_permission
from core.messaging_engine import (
    CAMPAIGN_TYPES,
    SEGMENT_OPTIONS,
    build_campaign_audience,
    delete_campaign_automation_rule,
    delete_message_template,
    dispatch_aarawacrm_batch,
    dispatch_waha_batch,
    dispatch_webhook_batch,
    execute_campaign_automation_rule,
    import_customer_whatsapp_numbers,
    load_campaign_automation_rules,
    load_message_dispatch_log,
    load_message_templates,
    load_messaging_webhook_settings,
    record_message_dispatch,
    run_due_server_campaign_automations,
    save_messaging_webhook_settings,
    seed_automation_calendar_rules,
    seed_spreadsheet_templates,
    sync_contacts_to_aarawacrm,
    test_aarawacrm_connection,
    upsert_campaign_automation_rule,
    upsert_message_template,
    waha_logout_session,
    waha_session_status,
    waha_start_and_get_qr,
)


def render_messaging_campaigns_section(
    con,
    snapshot_key: str,
    cust: pd.DataFrame,
    cfg: dict,
    *,
    current_user: dict,
) -> None:
    """Render automated WhatsApp / message campaigns with segment customization."""
    st.subheader("Automated WhatsApp & Segment Messaging Hub")
    st.caption(
        "Send payment reminders, trade offer schemes, near-expiry liquidation alerts, and scheduled beat "
        "reminders customized per customer segment via 1-click WhatsApp links or Webhook API."
    )

    if cust is None or cust.empty:
        st.info("Upload a Marg snapshot first so customer segments and balances are populated.")
        return

    user_id = int(current_user["user_id"])
    actor = str(current_user.get("username") or "system")
    can_manage = has_permission(current_user.get("role"), "manage_field_visits")
    is_rep = str(current_user.get("role") or "") == "Sales Representative"

    if "msg_saved_banner" in st.session_state:
        st.success(st.session_state.pop("msg_saved_banner"))

    tabs = st.tabs(
        [
            "Campaign Builder & WhatsApp Queue",
            "Server Automation Rules",
            "Segment Templates",
            "WhatsApp Numbers & Webhook API",
            "Dispatch Audit Log",
        ]
    )

    with tabs[0]:
        c1, c2, c3 = st.columns(3)
        campaign_type = c1.selectbox("Campaign type", list(CAMPAIGN_TYPES), key="msg_camp_type")
        seg_choices = sorted([str(s) for s in cust.get("segment", pd.Series(dtype=str)).dropna().unique().tolist() if str(s).strip()])
        seg_filter = c2.multiselect(
            "Filter customer segments (blank = all)",
            seg_choices,
            key="msg_seg_filter",
        )
        area_vals = set()
        for acol in ("area", "city", "location"):
            if acol in cust.columns:
                area_vals.update([str(a).strip() for a in cust[acol].dropna().unique().tolist() if str(a).strip()])
        area_filter = c3.multiselect(
            "Filter Area / City (blank = all)",
            sorted(area_vals),
            key="msg_area_filter",
        )

        f1, f2, f3, f4 = st.columns(4)
        min_overdue = f1.number_input(
            "Min verified overdue (₹)",
            min_value=0.0,
            value=1.0 if campaign_type == "Payment Recovery" else 0.0,
            step=500.0,
            key="msg_min_overdue",
        )
        use_growth_filter = f2.checkbox("Filter by growth rate (%)", value=False, key="msg_use_growth")
        min_growth = f3.number_input("Min growth %", value=-100.0, step=5.0, key="msg_min_growth", disabled=not use_growth_filter)
        max_growth = f4.number_input("Max growth %", value=200.0, step=5.0, key="msg_max_growth", disabled=not use_growth_filter)

        s1, s2, s3 = st.columns([2, 2, 1])
        scheme_details = s1.text_input(
            "Scheme / offer description (injected into {scheme_details})",
            value="10+2 Free Scheme + extra 3% cash benefit on prompt payment",
            key="msg_scheme_details",
        )
        offer_skus = s2.text_input(
            "Featured SKUs (optional, injected into {offer_skus})",
            value="",
            placeholder="Leave blank to auto-pick near-expiry / seasonal packs",
            key="msg_offer_skus",
        )
        min_days_since = s3.number_input("Min inactive days", min_value=0, value=0, step=5, key="msg_min_days")

        rep_filter = None
        if is_rep:
            identities = list(
                {str(current_user.get("username") or "").strip(), str(current_user.get("display_name") or "").strip()} - {""}
            )
            rep_filter = identities or [actor]

        audience = build_campaign_audience(
            con,
            snapshot_key,
            cust,
            campaign_type=campaign_type,
            segment_filter=seg_filter or None,
            area_filter=area_filter or None,
            rep_filter=rep_filter,
            min_growth_pct=float(min_growth) if use_growth_filter else None,
            max_growth_pct=float(max_growth) if use_growth_filter else None,
            min_days_since=int(min_days_since),
            min_overdue=float(min_overdue),
            scheme_details=scheme_details,
            offer_skus=offer_skus,
        )

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Target stores", len(audience))
        with_phone = int((audience["whatsapp_number"].astype(str).str.strip() != "").sum()) if not audience.empty else 0
        m2.metric("WhatsApp numbers ready", with_phone)
        m3.metric("Segments matched", int(audience["segment"].nunique()) if not audience.empty else 0)
        m4.metric(
            "Campaign overdue exposure",
            f"₹{float(audience['overdue_amount'].sum()):,.0f}" if not audience.empty else "₹0",
        )

        if audience.empty:
            st.info("No customers match the current segment / overdue filters.")
        else:
            webhook_cfg = load_messaging_webhook_settings(con)
            gw_mode = str(webhook_cfg.get("gateway_mode") or "aarawacrm")
            use_waha = bool(
                webhook_cfg.get("webhook_enabled")
                and gw_mode == "waha"
                and str(webhook_cfg.get("waha_base_url") or "").strip()
            )
            use_aara = bool(
                webhook_cfg.get("webhook_enabled")
                and gw_mode == "aarawacrm"
                and str(webhook_cfg.get("aarawacrm_base_url") or "").strip()
                and str(webhook_cfg.get("aarawacrm_api_key") or "").strip()
            )
            use_generic = bool(
                webhook_cfg.get("webhook_enabled")
                and gw_mode == "generic_webhook"
                and str(webhook_cfg.get("webhook_url") or "").strip()
            )
            if use_waha and can_manage and not is_rep:
                if st.button("Dispatch batch via WhatsApp (Self-Hosted WAHA)", type="primary", width="stretch"):
                    try:
                        res = dispatch_waha_batch(
                            con,
                            audience.head(100),
                            base_url=str(webhook_cfg["waha_base_url"]),
                            api_key=str(webhook_cfg.get("waha_api_key") or ""),
                            session=str(webhook_cfg.get("waha_session") or "default"),
                            default_country_code=str(webhook_cfg.get("default_country_code") or "91"),
                            actor=actor,
                            snapshot_key=snapshot_key,
                        )
                        st.session_state["msg_saved_banner"] = (
                            f"WhatsApp (WAHA) batch completed: {res['sent']} sent, {res['failed']} failed, {res['skipped_no_phone']} skipped (no phone)."
                        )
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))
            elif use_aara and can_manage and not is_rep:
                c_disp, c_crm = st.columns([2, 1])
                if c_disp.button("Dispatch batch via AaraWACRM (/api/v1/messages)", type="primary", width="stretch"):
                    try:
                        res = dispatch_aarawacrm_batch(
                            con,
                            audience.head(100),
                            base_url=str(webhook_cfg["aarawacrm_base_url"]),
                            api_key=str(webhook_cfg["aarawacrm_api_key"]),
                            default_country_code=str(webhook_cfg.get("default_country_code") or "91"),
                            actor=actor,
                            snapshot_key=snapshot_key,
                        )
                        st.session_state["msg_saved_banner"] = (
                            f"AaraWACRM batch completed: {res['sent']} sent, {res['failed']} failed, {res['skipped_no_phone']} skipped (no phone)."
                        )
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))
                c_crm.link_button("Open AaraWACRM Inbox", str(webhook_cfg["aarawacrm_base_url"]), width="stretch")
            elif use_generic and can_manage and not is_rep:
                if st.button("Dispatch batch via configured Webhook API", type="primary"):
                    try:
                        res = dispatch_webhook_batch(
                            con,
                            audience.head(100),
                            webhook_url=str(webhook_cfg["webhook_url"]),
                            auth_token=str(webhook_cfg.get("auth_token") or ""),
                            actor=actor,
                            snapshot_key=snapshot_key,
                        )
                        st.session_state["msg_saved_banner"] = (
                            f"Webhook batch completed: {res['sent']} sent, {res['failed']} failed, {res['skipped_no_phone']} skipped (no phone)."
                        )
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

            st.dataframe(
                audience[
                    [
                        c
                        for c in [
                            "customer_code",
                            "customer_name",
                            "area",
                            "segment",
                            "growth_pct",
                            "whatsapp_number",
                            "closing_balance",
                            "overdue_amount",
                            "next_visit_date",
                            "template_name",
                            "whatsapp_url",
                        ]
                        if c in audience.columns
                    ]
                ],
                column_config={
                    "whatsapp_url": st.column_config.LinkColumn(
                        "WhatsApp 1-Click Send",
                        display_text="Open WhatsApp",
                    )
                },
                width="stretch",
                hide_index=True,
                alt="Audience table (Messaging)",
            )
            csv_download(
                audience,
                f"aaradhya_{campaign_type.lower().replace(' ', '_')}_campaign.csv",
                "Download personalized campaign CSV",
            )

            with st.expander("Preview customized message & record manual/offline send"):
                pick_code = st.selectbox(
                    "Select recipient store",
                    audience["customer_code"].tolist(),
                    format_func=lambda c: f"{c} · {audience.loc[audience['customer_code'].eq(c), 'customer_name'].iloc[0]}",
                    key="msg_preview_code",
                )
                row = audience.loc[audience["customer_code"].eq(pick_code)].iloc[0]
                edited_text = st.text_area(
                    f"Message for {row['customer_name']} ({row['segment']})",
                    value=str(row["rendered_message"]),
                    height=150,
                    key="msg_preview_text",
                )
                p1, p2 = st.columns([2, 1])
                p1.link_button("Send on WhatsApp", str(row["whatsapp_url"]), width="stretch")
                if p2.button("Log as Sent", width="stretch") and can_manage:
                    record_message_dispatch(
                        con,
                        customer_code=str(row["customer_code"]),
                        customer_name=str(row["customer_name"]),
                        recipient_phone=str(row["whatsapp_number"]),
                        segment=str(row["segment"]),
                        campaign_type=campaign_type,
                        template_name=str(row["template_name"]),
                        message_text=edited_text,
                        channel="WhatsApp Web",
                        status="Sent",
                        dispatched_by=actor,
                        snapshot_key=snapshot_key,
                    )
                    st.session_state["msg_saved_banner"] = f"Logged WhatsApp dispatch for {row['customer_name']}."
                    st.rerun()

    with tabs[1]:
        st.markdown("**Server-Side Automated Messaging & Task Execution Rules**")
        st.caption(
            "Configure rules segmented by Area, Growth Rate (%), Behaviour Segment, Inactivity Days, and Overdue Balance. "
            "The BI server background scheduler runs due rules automatically on schedule, dispatches via Webhook API (if enabled) or queues WhatsApp + rep Action tasks."
        )
        rules_df = load_campaign_automation_rules(con)
        if not rules_df.empty:
            st.dataframe(rules_df, width="stretch", hide_index=True, alt="Rules table (Messaging)")

        if can_manage and not is_rep:
            b1, b2, b3 = st.columns(3)
            if b1.button("Run Due Server Automations Now", type="primary", key="btn_run_due_rules"):
                res_list = run_due_server_campaign_automations(
                    con, snapshot_key=snapshot_key, cust_df=cust, force=False, actor=actor
                )
                st.session_state["msg_saved_banner"] = (
                    f"Executed {len(res_list)} due automation rule(s)."
                    if res_list
                    else "No scheduled automation rules were due at this time (or outside 09:00–18:30 / Sunday Quiet Day)."
                )
                st.rerun()
            if b2.button("Force-Run All Active Rules Now", key="btn_force_all_rules"):
                res_list = run_due_server_campaign_automations(
                    con, snapshot_key=snapshot_key, cust_df=cust, force=True, actor=actor
                )
                st.session_state["msg_saved_banner"] = (
                    "; ".join(f"{r['name']}: {r['summary']}" for r in res_list)
                    if res_list
                    else "No active automation rules configured."
                )
                st.rerun()
            if b3.button("Load Weekly Automation Calendar", key="btn_seed_cal_rules"):
                cnt_added = seed_automation_calendar_rules(con, actor=actor)
                st.session_state["msg_saved_banner"] = (
                    f"Loaded {cnt_added} new rule(s) from the Weekly Automation Calendar (Mon–Sat + Monthly)."
                )
                st.rerun()

            edit_opts = [0] + (rules_df["rule_id"].astype(int).tolist() if not rules_df.empty else [])
            rule_lookup = rules_df.set_index("rule_id").to_dict("index") if not rules_df.empty else {}
            sel_edit_id = st.selectbox(
                "Edit existing Server Automation Rule or create new",
                edit_opts,
                format_func=lambda rid: "+ Create New Server Automation Rule" if rid == 0 else f"Edit #{rid} · {rule_lookup[rid]['name']}",
                key="auto_r_edit_sel",
            )
            cur_r = rule_lookup.get(sel_edit_id, {}) if sel_edit_id else {}
            f_key_sfx = f"edit_{sel_edit_id}"

            def _idx(opts_list: list[str], val: str, default: int = 0) -> int:
                return opts_list.index(val) if val in opts_list else default

            camp_opts = list(CAMPAIGN_TYPES)
            sched_opts = ["Daily", "Weekly", "Monthly"]
            day_opts = ["ALL", "Mon-Sat", "1st", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
            mode_opts = ["Queue & Webhook If Enabled", "Tasks & Queue Only"]
            pre_segs = [
                s.strip()
                for s in str(cur_r.get("segment_filter") or "").split(",")
                if s.strip() and s.strip() in seg_choices
            ]
            pre_ming = "" if pd.isna(cur_r.get("min_growth_pct")) or cur_r.get("min_growth_pct") is None else str(cur_r.get("min_growth_pct"))
            pre_maxg = "" if pd.isna(cur_r.get("max_growth_pct")) or cur_r.get("max_growth_pct") is None else str(cur_r.get("max_growth_pct"))
            pre_maxd = "" if pd.isna(cur_r.get("max_days_since")) or cur_r.get("max_days_since") is None else str(int(cur_r.get("max_days_since")))

            with st.form(f"campaign_auto_rule_form_{f_key_sfx}"):
                st.markdown(
                    f"**Editing Rule #{sel_edit_id}: {cur_r.get('name', '')}**"
                    if sel_edit_id
                    else "**Create new automated server campaign rule**"
                )
                r1, r2, r3 = st.columns(3)
                r_name = r1.text_input("Rule name", value=str(cur_r.get("name") or ""), placeholder="e.g. Padampur Declining Growth Offer")
                r_camp = r2.selectbox(
                    "Campaign type",
                    camp_opts,
                    index=_idx(camp_opts, str(cur_r.get("campaign_type") or "")),
                    key=f"auto_r_camp_{f_key_sfx}",
                )
                r_areas = r3.text_input(
                    "Area / City filter (comma-separated, blank=all)",
                    value=str(cur_r.get("area_filter") or ""),
                    placeholder="e.g. Padampur, Sohela",
                )

                r4, r5, r6 = st.columns(3)
                r_segs = r4.multiselect("Behaviour segments (blank=all)", seg_choices, default=pre_segs, key=f"auto_r_segs_{f_key_sfx}")
                r_ming = r5.text_input("Min growth rate % (optional)", value=pre_ming, placeholder="e.g. -50")
                r_maxg = r6.text_input("Max growth rate % (optional)", value=pre_maxg, placeholder="e.g. -10")

                r7, r8, r9 = st.columns(3)
                r_min_ov = r7.number_input("Min overdue (₹)", min_value=0.0, value=float(cur_r.get("min_overdue") or 0.0), step=500.0, key=f"auto_r_ov_{f_key_sfx}")
                r_min_days = r8.number_input("Min inactive days", min_value=0, value=int(cur_r.get("min_days_since") or 0), step=5, key=f"auto_r_days_{f_key_sfx}")
                r_max_days = r9.text_input("Max inactive days (optional)", value=pre_maxd, placeholder="e.g. 90")

                r10, r11, r12 = st.columns(3)
                r_sched = r10.selectbox("Schedule", sched_opts, index=_idx(sched_opts, str(cur_r.get("schedule_type") or "Daily")), key=f"auto_r_sched_{f_key_sfx}")
                r_day = r11.selectbox("Run day", day_opts, index=_idx(day_opts, str(cur_r.get("run_day") or "ALL")), key=f"auto_r_day_{f_key_sfx}")
                r_time = r12.text_input("Run time (HH:MM 24h)", value=str(cur_r.get("run_time") or "09:30"), key=f"auto_r_time_{f_key_sfx}")

                r13, r14, r15 = st.columns(3)
                r_mode = r13.selectbox(
                    "Delivery mode",
                    mode_opts,
                    index=_idx(mode_opts, str(cur_r.get("delivery_mode") or mode_opts[0])),
                    key=f"auto_r_mode_{f_key_sfx}",
                )
                r_tpl = r14.text_input("Template name (optional)", value=str(cur_r.get("template_name") or ""))
                r_skus = r15.text_input("Offer SKUs (optional)", value=str(cur_r.get("offer_skus") or ""))

                r_scheme = st.text_input("Scheme / message benefit", value=str(cur_r.get("scheme_details") or "10+2 Bonus Slab Offer"))
                c_task, c_act = st.columns(2)
                r_create_task = c_task.checkbox(
                    "Also create Action Centre follow-up task for Associate",
                    value=bool(int(cur_r.get("create_followup_task", 1))) if cur_r else True,
                )
                r_active = c_act.checkbox(
                    "Rule active",
                    value=bool(int(cur_r.get("is_active", 1))) if cur_r else True,
                )

                if st.form_submit_button("Save Server Automation Rule", type="primary"):
                    try:
                        upsert_campaign_automation_rule(
                            con,
                            rule_id=int(sel_edit_id) if sel_edit_id else None,
                            name=r_name,
                            campaign_type=r_camp,
                            area_filter=r_areas,
                            segment_filter=r_segs,
                            min_growth_pct=float(r_ming) if r_ming.strip() else None,
                            max_growth_pct=float(r_maxg) if r_maxg.strip() else None,
                            min_overdue=float(r_min_ov),
                            min_days_since=int(r_min_days),
                            max_days_since=int(r_max_days) if r_max_days.strip() else None,
                            template_name=r_tpl,
                            scheme_details=r_scheme,
                            offer_skus=r_skus,
                            schedule_type=r_sched,
                            run_day=r_day,
                            run_time=r_time,
                            delivery_mode=r_mode,
                            create_followup_task=r_create_task,
                            is_active=r_active,
                            acting_user_id=user_id,
                            actor=actor,
                        )
                        st.session_state["msg_saved_banner"] = f"Saved server automation rule '{r_name}'."
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

            if not rules_df.empty:
                d_rid = st.selectbox(
                    "Delete or execute rule",
                    rules_df["rule_id"].tolist(),
                    format_func=lambda rid: f"#{rid} · {rules_df.loc[rules_df['rule_id'].eq(rid), 'name'].iloc[0]}",
                    key="auto_r_sel",
                )
                rb1, rb2 = st.columns(2)
                if rb1.button("Execute Selected Rule Now", key="btn_exec_one_rule"):
                    rr = rules_df[rules_df["rule_id"] == d_rid].iloc[0].to_dict()
                    rres = execute_campaign_automation_rule(
                        con, snapshot_key=snapshot_key, cust_df=cust, rule=rr, actor=actor
                    )
                    st.session_state["msg_saved_banner"] = f"{rres['name']}: {rres['summary']}"
                    st.rerun()
                if rb2.button("Delete Selected Rule", key="btn_del_one_rule"):
                    delete_campaign_automation_rule(con, rule_id=int(d_rid), acting_user_id=user_id)
                    st.session_state["msg_saved_banner"] = f"Deleted rule #{d_rid}."
                    st.rerun()

    with tabs[2]:
        if can_manage and not is_rep:
            lc1, lc2, lc3 = st.columns([2, 1, 1])
            tpl_lang = lc1.selectbox(
                "Bilingual Template Pack Language",
                ["en", "hinglish"],
                format_func=lambda x: "English (Formal)" if x == "en" else "Hinglish (Conversational)",
                key="msg_tpl_lang",
            )
            if lc2.button("Load / Switch Templates", type="primary", width="stretch", key="btn_load_bilingual_tpls"):
                n_tpl = seed_spreadsheet_templates(con, language=tpl_lang, replace_existing=True, actor=actor)
                st.session_state["msg_saved_banner"] = f"Loaded {n_tpl} {tpl_lang.upper()} templates from Template Library."
                st.rerun()
        tdf = load_message_templates(con)
        st.dataframe(tdf, width="stretch", hide_index=True, alt="Tdf table (Messaging)")
        if can_manage and not is_rep:
            edit_choices: list[int] = [0] + (tdf["template_id"].astype(int).tolist() if not tdf.empty else [])
            edit_labels: dict[int, str] = {0: "➕ Create New Template"}
            if not tdf.empty:
                for _, tr in tdf.iterrows():
                    tid_int = int(tr["template_id"])
                    edit_labels[tid_int] = f"✏️ #{tid_int} · {tr['name']} ({tr['campaign_type']} / {tr['target_segment']})"

            sel_tpl_id = st.selectbox(
                "Select template to edit or create new",
                edit_choices,
                format_func=lambda tid: edit_labels.get(tid, str(tid)),
                key="tpl_edit_selector",
            )
            sel_row = (
                tdf[tdf["template_id"].astype(int) == int(sel_tpl_id)].iloc[0].to_dict()
                if sel_tpl_id != 0 and not tdf.empty
                else {}
            )

            camp_opts = list(CAMPAIGN_TYPES)
            cur_camp = str(sel_row.get("campaign_type") or camp_opts[0])
            if cur_camp and cur_camp not in camp_opts:
                camp_opts.append(cur_camp)

            seg_opts = list(SEGMENT_OPTIONS)
            cur_seg = str(sel_row.get("target_segment") or "ALL")
            if cur_seg and cur_seg not in seg_opts:
                seg_opts.append(cur_seg)

            with st.form(f"upsert_msg_template_form_{sel_tpl_id}"):
                st.markdown(
                    f"**Editing: {sel_row.get('name')}**"
                    if sel_tpl_id != 0
                    else "**Create new segment-specific template**"
                )
                st.caption(
                    "Available placeholders (`{...}` or `{{...}}`): `{{party_name}}`, `{{rep_name}}`, `{{visit_date}}`, "
                    "`{{overdue_amount}}`, `{{bill_count}}`, `{{oldest_bill_days}}`, `{{valid_till}}`, "
                    "`{{product_name}}`, `{{offer_details}}`, `{{days_since_last_order}}`, `{{top_skus}}`, `{{total_outstanding}}`"
                )
                t1, t2, t3 = st.columns(3)
                t_name = t1.text_input(
                    "Template name",
                    value=str(sel_row.get("name") or ""),
                    placeholder="e.g. Offer Scheme · Champions",
                )
                t_camp = t2.selectbox(
                    "Campaign type",
                    camp_opts,
                    index=camp_opts.index(cur_camp) if cur_camp in camp_opts else 0,
                    key=f"tpl_camp_type_{sel_tpl_id}",
                )
                t_seg = t3.selectbox(
                    "Target customer segment",
                    seg_opts,
                    index=seg_opts.index(cur_seg) if cur_seg in seg_opts else 0,
                    key=f"tpl_target_seg_{sel_tpl_id}",
                )
                t_body = st.text_area(
                    "Message body",
                    value=str(sel_row.get("message_body") or ""),
                    height=160,
                    placeholder="Namaste {{party_name}} Ji, exclusive {{offer_details}}...",
                )
                t_active = st.checkbox(
                    "Template active",
                    value=bool(int(sel_row.get("is_active", 1))) if sel_row else True,
                )
                if st.form_submit_button(
                    "Update template" if sel_tpl_id != 0 else "Save segment template",
                    type="primary",
                ):
                    try:
                        upsert_message_template(
                            con,
                            name=t_name,
                            campaign_type=t_camp,
                            target_segment=t_seg,
                            message_body=t_body,
                            is_active=t_active,
                            acting_user_id=user_id,
                            actor=actor,
                        )
                        st.session_state["msg_saved_banner"] = f"Saved template '{t_name}'."
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

            if sel_tpl_id != 0:
                if st.button(f"Delete '{sel_row.get('name')}'", key=f"btn_del_tpl_{sel_tpl_id}"):
                    delete_message_template(con, template_id=int(sel_tpl_id), acting_user_id=user_id)
                    st.session_state["msg_saved_banner"] = f"Deleted template #{sel_tpl_id}."
                    st.rerun()

    with tabs[3]:
        st.markdown("**Bulk upload customer WhatsApp numbers (CSV)**")
        st.caption("Upload a CSV with columns `customer_code` (or `code`) and `whatsapp_number` (or `phone`).")
        up = st.file_uploader("Upload WhatsApp mapping CSV", type=["csv"], key="wa_csv_upload")
        if up is not None and can_manage and not is_rep:
            try:
                up_df = pd.read_csv(up)
                st.dataframe(up_df.head(10), width="stretch", hide_index=True, alt="Messaging data table")
                if st.button("Import WhatsApp numbers", type="primary"):
                    updated_cnt, errs = import_customer_whatsapp_numbers(con, up_df, acting_user_id=user_id)
                    if errs:
                        st.warning("; ".join(errs[:5]))
                    st.session_state["msg_saved_banner"] = f"Updated WhatsApp numbers for {updated_cnt} store(s)."
                    st.rerun()
            except Exception as exc:
                st.error(f"Could not read CSV: {exc}")

        if can_manage and not is_rep:
            st.divider()
            st.markdown("**WhatsApp Gateway Settings (Self-Hosted WAHA / AaraWACRM / Generic Webhook)**")
            st.caption(
                "Use **Self-Hosted WAHA** (built into the Oracle Cloud server — scan QR code below with WhatsApp) "
                "or connect an external AaraWACRM / Generic Webhook endpoint."
            )
            wcfg = load_messaging_webhook_settings(con)
            gw_opts = ["waha", "aarawacrm", "generic_webhook"]
            cur_gw = str(wcfg.get("gateway_mode") or "waha")
            if cur_gw not in gw_opts:
                cur_gw = "waha"
            gw_labels = {
                "waha": "Self-Hosted WhatsApp (WAHA — QR Scan, Built-in)",
                "aarawacrm": "AaraWACRM (/api/v1 REST API)",
                "generic_webhook": "Generic Webhook API",
            }
            with st.form("webhook_settings_form"):
                gw_mode = st.selectbox(
                    "Gateway provider",
                    gw_opts,
                    index=gw_opts.index(cur_gw),
                    format_func=lambda m: gw_labels.get(m, m),
                )
                w_en = st.checkbox("Enable automated WhatsApp API batch & server-rule dispatch", value=bool(wcfg.get("webhook_enabled")))
                waha_url = st.text_input(
                    "WAHA Base URL (built-in Oracle Docker: http://waha:3000)",
                    value=str(wcfg.get("waha_base_url") or "http://waha:3000"),
                )
                wc1, wc2 = st.columns(2)
                waha_sess = wc1.text_input(
                    "WAHA Session Name",
                    value=str(wcfg.get("waha_session") or "default"),
                )
                waha_key = wc2.text_input(
                    "WAHA API Key (X-Api-Key)",
                    value=str(wcfg.get("waha_api_key") or ""),
                    type="password",
                )
                with st.expander("AaraWACRM / Generic Webhook Settings (optional)", expanded=(cur_gw != "waha")):
                    aara_url = st.text_input(
                        "AaraWACRM Base URL (e.g. https://crm.yourdomain.com or http://localhost:3000)",
                        value=str(wcfg.get("aarawacrm_base_url") or ""),
                    )
                    aara_key = st.text_input(
                        "AaraWACRM API Key (wacrm_live_...)",
                        value=str(wcfg.get("aarawacrm_api_key") or ""),
                        type="password",
                    )
                    w_url = st.text_input("Generic Webhook endpoint URL (if Generic Webhook)", value=str(wcfg.get("webhook_url") or ""))
                    w_tok = st.text_input("Generic Bearer token (optional)", value=str(wcfg.get("auth_token") or ""), type="password")
                if st.form_submit_button("Save messaging gateway settings", type="primary"):
                    save_messaging_webhook_settings(
                        con,
                        {
                            "gateway_mode": gw_mode,
                            "webhook_enabled": bool(w_en),
                            "waha_base_url": waha_url.strip().rstrip("/"),
                            "waha_session": waha_sess.strip() or "default",
                            "waha_api_key": waha_key.strip(),
                            "aarawacrm_base_url": aara_url.strip().rstrip("/"),
                            "aarawacrm_api_key": aara_key.strip(),
                            "webhook_url": w_url.strip(),
                            "auth_token": w_tok.strip(),
                            "default_country_code": "91",
                        },
                        acting_user_id=user_id,
                    )
                    st.session_state["msg_saved_banner"] = "Saved messaging gateway settings."
                    st.rerun()

            if cur_gw == "waha":
                st.markdown("**Link WhatsApp Device (Self-Hosted WAHA)**")
                wb1, wb2, wb3 = st.columns(3)
                _waha_u = str(wcfg.get("waha_base_url") or "http://waha:3000")
                _waha_k = str(wcfg.get("waha_api_key") or "")
                _waha_s = str(wcfg.get("waha_session") or "default")
                if wb1.button("Check WhatsApp Status", width="stretch"):
                    st_res = waha_session_status(_waha_u, _waha_k, session=_waha_s)
                    if st_res.get("ok"):
                        me_info = st_res.get("me") or {}
                        who = f" ({me_info.get('pushName') or ''} {me_info.get('id') or ''})".strip() if me_info else ""
                        st.info(f"WAHA Session `{_waha_s}` status: **{st_res.get('status')}** {who}")
                    else:
                        st.error(f"WAHA status check failed: {st_res.get('error')}")
                if wb2.button("Start & Show WhatsApp QR Code", type="primary", width="stretch"):
                    qr_res = waha_start_and_get_qr(_waha_u, _waha_k, session=_waha_s)
                    if not qr_res.get("ok"):
                        st.error(f"Could not fetch QR code: {qr_res.get('error')}")
                    elif qr_res.get("status") == "WORKING":
                        me_info = qr_res.get("me") or {}
                        st.success(f"WhatsApp is already linked and WORKING! {me_info}")
                    elif qr_res.get("qr_png"):
                        st.image(
                            qr_res["qr_png"],
                            caption="Open WhatsApp on your phone → Linked Devices → Link a Device → Scan this QR code",
                            width=280,
                        )
                    else:
                        st.warning(f"Session status: {qr_res.get('status')}. Click again in 2 seconds if QR hasn't appeared.")
                if wb3.button("Unlink / Logout WhatsApp", width="stretch"):
                    lo_res = waha_logout_session(_waha_u, _waha_k, session=_waha_s)
                    if lo_res.get("ok"):
                        st.success("WhatsApp device unlinked.")
                    else:
                        st.error(f"Logout failed: {lo_res.get('error')}")
            elif cur_gw == "aarawacrm":
                t1, t2 = st.columns(2)
                if t1.button("Test AaraWACRM Connection (GET /api/v1/me)", width="stretch"):
                    res_me = test_aarawacrm_connection(
                        str(wcfg.get("aarawacrm_base_url") or ""),
                        str(wcfg.get("aarawacrm_api_key") or ""),
                    )
                    if res_me.get("ok"):
                        st.success(f"Connected to AaraWACRM! Account info: {res_me.get('data')}")
                    else:
                        st.error(f"AaraWACRM connection failed: {res_me.get('error')}")
                if t2.button("Sync Customer Contacts to AaraWACRM", width="stretch"):
                    try:
                        sres = sync_contacts_to_aarawacrm(
                            con,
                            cust,
                            base_url=str(wcfg.get("aarawacrm_base_url") or ""),
                            api_key=str(wcfg.get("aarawacrm_api_key") or ""),
                            default_country_code=str(wcfg.get("default_country_code") or "91"),
                        )
                        st.success(
                            f"Contact sync complete: {sres['synced']} synced, {sres['failed']} failed, {sres['skipped_no_phone']} skipped (no phone)."
                        )
                    except Exception as exc:
                        st.error(str(exc))

    with tabs[4]:
        log_df = load_message_dispatch_log(con, limit=300)
        if log_df.empty:
            st.info("No messages have been logged yet.")
        else:
            st.dataframe(log_df, width="stretch", hide_index=True, alt="Log table (Messaging)")
            csv_download(log_df, "aaradhya_message_dispatch_log.csv", "Download dispatch audit log CSV")
