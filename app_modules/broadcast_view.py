"""Dedicated WhatsApp Broadcast Section (Message Context, Image Upload, Phone Numbers, Schedule / Broadcast Now)."""

from __future__ import annotations

from datetime import datetime, time as dtime, timedelta

import pandas as pd
import streamlit as st

from core.broadcast_engine import (
    cancel_broadcast_campaign,
    dispatch_existing_broadcast,
    list_broadcast_campaigns,
    parse_phone_numbers,
    run_due_scheduled_broadcasts,
    schedule_broadcast,
    send_broadcast_now,
)
from core.messaging_engine import load_messaging_webhook_settings, waha_session_status


def render_broadcast_section(
    con,
    snapshot_key: str,
    cust: pd.DataFrame,
    cfg: dict,
    *,
    current_user: dict,
) -> None:
    """Render standalone Broadcast section with message context, image upload, phone list, schedule, and broadcast now."""
    st.subheader(":material/campaign: WhatsApp Broadcast Studio")
    st.caption(
        "Create and send custom WhatsApp broadcasts with optional image attachments to any list of phone numbers — "
        "either immediately (**Broadcast Now**) or at a chosen date & time (**Schedule Message**)."
    )

    actor = str(current_user.get("username") or "admin")
    gw = load_messaging_webhook_settings(con)
    gw_mode = str(gw.get("gateway_mode") or "waha").strip().lower()
    if gw_mode == "waha":
        base_url = str(gw.get("waha_base_url") or "").strip()
        if base_url:
            st_info = waha_session_status(
                base_url,
                str(gw.get("waha_api_key") or ""),
                session=str(gw.get("waha_session") or "default"),
            )
            if st_info.get("ok") and st_info.get("status") == "WORKING":
                st.success(f"WhatsApp Gateway Connected ({gw.get('waha_session') or 'default'})")
            else:
                st.warning(
                    f"WhatsApp Gateway Status: {st_info.get('status') or st_info.get('error') or 'Not connected'}. "
                    "Check **Messaging & Campaigns → WhatsApp Numbers & Webhook API** if needed."
                )
        else:
            st.warning("WAHA Base URL is not configured yet.")

    st.markdown("#### 1. Broadcast Message & Image")
    b_title = st.text_input(
        "Broadcast Title / Campaign Name",
        placeholder="e.g. New Year Stock Offer / Carnival Reminder",
        key="bc_title",
    )
    b_msg = st.text_area(
        "Message Context",
        height=140,
        placeholder="Write your broadcast message or image caption here...",
        key="bc_message",
    )

    c_img, c_prev = st.columns([1.4, 1.0])
    with c_img:
        img_file = st.file_uploader(
            "Upload Image (optional — PNG, JPG, JPEG, WEBP)",
            type=["png", "jpg", "jpeg", "webp"],
            key="bc_image_upload",
        )
    with c_prev:
        if img_file is not None:
            st.image(img_file, caption=img_file.name, width=220)

    st.markdown("#### 2. Add Phone Numbers")
    p_c1, p_c2 = st.columns(2)
    with p_c1:
        raw_phones = st.text_area(
            "Enter / Paste Phone Numbers (one per line or comma-separated)",
            height=130,
            placeholder="9876543210\n+91 9123456789, 8888877777",
            key="bc_raw_phones",
        )
        phone_file = st.file_uploader(
            "Or Upload Phone List (.csv, .xlsx, .txt)",
            type=["csv", "xlsx", "xls", "txt"],
            key="bc_phone_file",
        )
    with p_c2:
        cust_phones_selected: list[str] = []
        if cust is not None and not cust.empty and "code" in cust.columns:
            has_ph = "phone" in cust.columns or "whatsapp_number" in cust.columns
            if has_ph:
                c_records = []
                for _, r in cust.iterrows():
                    ph = str(r.get("whatsapp_number") or r.get("phone") or "").strip()
                    if ph:
                        c_records.append((f"{r.get('customer_name', r['code'])} ({ph})", ph))
                if c_records:
                    label_to_ph = {lbl: ph for lbl, ph in c_records}
                    picked = st.multiselect(
                        "Pick from Customers with Phone Numbers (optional)",
                        list(label_to_ph.keys()),
                        key="bc_pick_custs",
                    )
                    cust_phones_selected = [label_to_ph[lbl] for lbl in picked]
                else:
                    st.caption("No customer phone numbers saved yet. You can add them under Customer Intelligence → Edit Customer Details (Admin).")
            else:
                st.caption("Tip: Paste numbers on the left or upload a CSV/Excel phone list.")

    parsed_phones = parse_phone_numbers(
        raw_phones,
        extra_phones=cust_phones_selected,
        file_bytes=phone_file.getvalue() if phone_file is not None else None,
        filename=phone_file.name if phone_file is not None else "",
    )
    if parsed_phones:
        st.info(f"Ready to target **{len(parsed_phones)}** unique normalized phone number(s): `{', '.join(parsed_phones[:8])}{' ...' if len(parsed_phones) > 8 else ''}`")
    else:
        st.caption("Add at least one valid 10+ digit phone number above.")

    st.markdown("#### 3. Broadcast Now or Schedule Message")
    act_now, act_sched = st.columns([1.0, 1.6])

    img_bytes = img_file.getvalue() if img_file is not None else None
    img_name = img_file.name if img_file is not None else ""
    img_mime = (img_file.type or "image/jpeg") if img_file is not None else ""

    with act_now:
        st.markdown("**Immediate Dispatch**")
        if st.button("Broadcast Now", type="primary", width="stretch", key="bc_send_now_btn"):
            try:
                with st.spinner("Sending broadcast..."):
                    res = send_broadcast_now(
                        con,
                        title=b_title,
                        message_text=b_msg,
                        phone_numbers=parsed_phones,
                        image_bytes=img_bytes,
                        image_filename=img_name,
                        image_mime=img_mime,
                        cfg=cfg,
                        actor=actor,
                        snapshot_key=snapshot_key,
                    )
                if res["failed"] == 0:
                    st.success(f"Broadcast #{res['broadcast_id']} sent: {res['sent']} sent, {res['skipped']} skipped.")
                else:
                    st.warning(
                        f"Broadcast #{res['broadcast_id']} finished: {res['sent']} sent, {res['failed']} failed, "
                        f"{res['skipped']} skipped. {res['last_error']}"
                    )
            except Exception as exc:
                st.error(str(exc))

    with act_sched:
        st.markdown("**Schedule Message**")
        sc1, sc2, sc3 = st.columns([1, 1, 1])
        default_dt = datetime.now() + timedelta(minutes=30)
        sched_date = sc1.date_input("Date", value=default_dt.date(), key="bc_sched_date")
        sched_time = sc2.time_input("Time", value=dtime(default_dt.hour, default_dt.minute), key="bc_sched_time")
        sched_iso = datetime.combine(sched_date, sched_time).isoformat(timespec="seconds")
        with sc3:
            st.write("")
            st.write("")
            if st.button("Schedule Message", width="stretch", key="bc_sched_btn"):
                try:
                    bid = schedule_broadcast(
                        con,
                        title=b_title,
                        message_text=b_msg,
                        phone_numbers=parsed_phones,
                        scheduled_at=sched_iso,
                        image_bytes=img_bytes,
                        image_filename=img_name,
                        image_mime=img_mime,
                        actor=actor,
                    )
                    st.success(f"Scheduled Broadcast #{bid} for {sched_iso} ({len(parsed_phones)} recipients).")
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))

    st.divider()
    h1, h2 = st.columns([2, 1])
    h1.markdown("#### Scheduled & Sent Broadcasts")
    if h2.button("Run Due Scheduled Broadcasts Now", width="stretch", key="bc_run_due_btn"):
        ran = run_due_scheduled_broadcasts(con, cfg=cfg)
        st.info(f"Processed {len(ran)} due scheduled broadcast(s).")
        st.rerun()

    hist_df = list_broadcast_campaigns(con)
    if hist_df.empty:
        st.caption("No broadcasts created yet.")
    else:
        st.dataframe(hist_df, width="stretch", hide_index=True)
        sched_ids = hist_df[hist_df["Status"] == "Scheduled"]["ID"].tolist()
        if sched_ids:
            m1, m2, m3 = st.columns([1.4, 1, 1])
            sel_bid = m1.selectbox("Manage Scheduled Broadcast", sched_ids, key="bc_manage_sel")
            if m2.button("Send Selected Now", width="stretch", key="bc_send_sel_btn"):
                try:
                    res = dispatch_existing_broadcast(con, int(sel_bid), cfg=cfg, actor=actor)
                    st.success(f"Broadcast #{sel_bid}: {res['sent']} sent, {res['failed']} failed.")
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))
            if m3.button("Cancel Selected", width="stretch", key="bc_cancel_sel_btn"):
                cancel_broadcast_campaign(con, int(sel_bid))
                st.warning(f"Cancelled Broadcast #{sel_bid}.")
                st.rerun()
