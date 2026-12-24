"""Christmas-to-New-Year Carnival Event (Dec 25 - Dec 31) Customer-Specific Offer Engine & PDF Export."""

from __future__ import annotations

import csv
import io
import sqlite3
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from core.database import load_customer_assignments, load_invoice_lines, load_invoices
from core.formatting import format_inr
from core.inventory_intelligence import load_company_product_catalog
from core.messaging_engine import build_whatsapp_link, normalize_whatsapp_phone
from core.mr_intelligence import get_scheme_eligibility_config, is_product_scheme_eligible
from exports.pdf_export import build_report_pdf_bytes

CARNIVAL_GIFT_URL = "https://aaradhyacreations.in/"
CARNIVAL_WINDOW_LABEL = "25 Dec – 31 Dec (7 Carnival Days)"
CARNIVAL_ORDER_TARGET = 30000.0
CARNIVAL_GIFT_WORTH = 3000.0


def _load_customer_previous_unit_rates(
    con: sqlite3.Connection | None,
    *,
    snapshot_key: str | None,
    customer_code: str,
    archive_dir: Any = None,
) -> dict[str, float]:
    """Read the most recent unit sale rate (RATE or AMMMOUNT/QTY) sold previously to `customer_code` from archived dis.csv."""
    if con is None or not snapshot_key or not archive_dir:
        return {}
    arch_path = Path(archive_dir)
    if not arch_path.exists():
        return {}
    try:
        srow = con.execute(
            "SELECT source_file FROM snapshots WHERE snapshot_key=?",
            (snapshot_key,),
        ).fetchone()
        src_file = str(srow[0] or "").strip() if srow else ""
    except Exception:
        src_file = ""

    zips = sorted(arch_path.glob(f"*{src_file}")) if src_file else []
    if not zips:
        zips = sorted(arch_path.glob("*.zip"))
    if not zips:
        return {}

    target_cc = customer_code.strip().upper()
    rates_by_prod: dict[str, tuple[str, float]] = {}
    try:
        with zipfile.ZipFile(zips[-1]) as zf:
            dis_candidates = [
                n for n in zf.namelist() if n.lower().endswith("/dis.csv") or n.lower() == "dis.csv"
            ]
            if not dis_candidates:
                return {}
            raw = zf.read(dis_candidates[0]).decode("utf-8", "replace")
            for row in csv.DictReader(io.StringIO(raw)):
                codep = str(row.get("CODEP") or "").strip().upper()
                if codep != target_cc:
                    continue
                pcode = str(row.get("CODE") or "").strip().upper()
                if not pcode:
                    continue
                try:
                    rate_val = float(str(row.get("RATE") or "0").replace(",", "").strip() or 0.0)
                except Exception:
                    rate_val = 0.0
                if rate_val <= 0.0:
                    try:
                        qty_v = float(str(row.get("QTY") or "0").replace(",", "").strip() or 0.0)
                        amt_v = float(str(row.get("AMMMOUNT") or "0").replace(",", "").strip() or 0.0)
                        if qty_v > 0.0 and amt_v > 0.0:
                            rate_val = amt_v / qty_v
                    except Exception:
                        rate_val = 0.0
                if rate_val <= 0.0:
                    continue
                dt_raw = str(row.get("DATE") or "").strip()
                parts = dt_raw.split("-")
                dt_iso = f"{parts[2]}-{parts[1]}-{parts[0]}" if len(parts) == 3 and len(parts[2]) == 4 else dt_raw
                prev = rates_by_prod.get(pcode)
                if prev is None or dt_iso >= prev[0]:
                    rates_by_prod[pcode] = (dt_iso, round(rate_val, 2))
    except Exception:
        return {}
    return {pc: val for pc, (_, val) in rates_by_prod.items()}


def _evaluate_discount_offer(
    *,
    sale_price: float,
    purchase_price: float,
    target_disc_pct: float,
    min_profit_pct: float = 10.0,
) -> dict[str, Any]:
    """Check if applying `target_disc_pct` on `sale_price` keeps profit >= `min_profit_pct` over `purchase_price`."""
    if sale_price <= 0.0 or purchase_price <= 0.0:
        return {
            "eligible": False,
            "offer_disc_pct": 0.0,
            "offer_price": round(sale_price, 2),
            "profit_pct": 0.0,
            "status": "Missing Cost/Sale Price",
        }
    disc_price = sale_price * (1.0 - (target_disc_pct / 100.0))
    profit_pct = ((disc_price - purchase_price) / purchase_price) * 100.0
    if profit_pct >= min_profit_pct:
        return {
            "eligible": True,
            "offer_disc_pct": round(target_disc_pct, 1),
            "offer_price": round(disc_price, 2),
            "profit_pct": round(profit_pct, 1),
            "status": f"Eligible ({target_disc_pct:g}% Off)",
        }
    return {
        "eligible": False,
        "offer_disc_pct": 0.0,
        "offer_price": round(sale_price, 2),
        "profit_pct": round(profit_pct, 1),
        "status": f"Blocked (<{min_profit_pct:g}% profit at {target_disc_pct:g}% off)",
    }


def build_customer_carnival_offers(
    con: sqlite3.Connection | None,
    *,
    snapshot_key: str | None,
    customer_row: pd.Series | dict[str, Any],
    inv_df: pd.DataFrame | None = None,
    lines_df: pd.DataFrame | None = None,
    catalog_df: pd.DataFrame | None = None,
    archive_dir: Any = None,
    min_profit_pct: float = 10.0,
    fast_disc_pct: float = 5.0,
    high_stock_disc_pct: float = 10.0,
    carnival_target: float = CARNIVAL_ORDER_TARGET,
    gift_worth: float = CARNIVAL_GIFT_WORTH,
    gift_url: str = CARNIVAL_GIFT_URL,
    respect_protected_brands: bool = True,
) -> dict[str, Any]:
    """Compute customer-specific Carnival Event offers (5% fast-moving + 10% high-stock, >=10% profit floor)."""
    r = customer_row.to_dict() if isinstance(customer_row, pd.Series) else dict(customer_row)
    ccode = str(r.get("code") or r.get("customer_code") or "").strip()
    cname = str(r.get("customer_name") or ccode).strip()

    if inv_df is None and con is not None and snapshot_key:
        inv_df = load_invoices(con, snapshot_key)
    if lines_df is None and con is not None and snapshot_key:
        lines_df = load_invoice_lines(con, snapshot_key)
    if catalog_df is None and con is not None and snapshot_key:
        catalog_df = load_company_product_catalog(con, snapshot_key, archive_dir=archive_dir)

    elig_cfg = (
        get_scheme_eligibility_config(con)
        if (con is not None and respect_protected_brands)
        else {"excluded_companies": [], "excluded_products": []}
    )

    rep_name = "-"
    wa_phone = ""
    if con is not None:
        try:
            asgn = load_customer_assignments(con)
            if not asgn.empty:
                m = asgn[asgn["customer_code"].astype(str).str.strip() == ccode]
                if not m.empty:
                    rep_name = str(m.iloc[0].get("assigned_rep") or "-").strip() or "-"
                    wa_phone = normalize_whatsapp_phone(str(m.iloc[0].get("whatsapp_number") or ""))
        except Exception:
            pass

    # Build catalog lookup keyed by product_code
    cat_df = catalog_df.copy() if catalog_df is not None else pd.DataFrame()
    cat_map: dict[str, dict[str, Any]] = {}
    if not cat_df.empty and "product_code" in cat_df.columns:
        for _, cr in cat_df.iterrows():
            pc = str(cr.get("product_code") or "").strip()
            if pc:
                cat_map[pc] = cr.to_dict()

    prev_unit_rates = _load_customer_previous_unit_rates(
        con,
        snapshot_key=snapshot_key,
        customer_code=ccode,
        archive_dir=archive_dir,
    )

    # 1. Customer's Fast-Moving Items + customer's actual sale price
    fast_rows: list[dict[str, Any]] = []
    fast_codes: set[str] = set()
    if lines_df is not None and not lines_df.empty and "customer_code" in lines_df.columns:
        clines = lines_df[lines_df["customer_code"].astype(str).str.strip() == ccode].copy()
        if not clines.empty:
            qty_col = next(
                (c for c in ("qty", "quantity", "billed_qty", "sold_qty") if c in clines.columns),
                None,
            )
            clines["_amt"] = pd.to_numeric(clines.get("line_amount"), errors="coerce").fillna(0.0)
            clines["_qty"] = pd.to_numeric(clines[qty_col], errors="coerce").fillna(0.0) if qty_col else 0.0
            agg = (
                clines.groupby(["product_code", "product_name"], as_index=False)
                .agg(
                    Orders=("invoice_key", "nunique") if "invoice_key" in clines.columns else ("product_code", "count"),
                    TotalQty=("_qty", "sum"),
                    TotalAmt=("_amt", "sum"),
                )
                .sort_values(["Orders", "TotalAmt"], ascending=False)
                .head(20)
            )
            for _, fr in agg.iterrows():
                pc = str(fr.get("product_code") or "").strip()
                pname = str(fr.get("product_name") or pc).strip()
                cinfo = cat_map.get(pc, {})
                comp = str(cinfo.get("company") or "").strip()
                if respect_protected_brands and not is_product_scheme_eligible(comp, pc, pname, elig_cfg):
                    continue
                qty = float(fr.get("TotalQty") or 0.0)
                amt = float(fr.get("TotalAmt") or 0.0)
                prev_rate = float(prev_unit_rates.get(pc.upper()) or 0.0)
                unit_ptr = float(cinfo.get("rate_ptr") or 0.0)
                # Sale Price based on the rate sold previously to this customer (fallback to amt/qty or catalog rate_ptr)
                if prev_rate > 0.0:
                    cust_sale_price = round(prev_rate, 2)
                elif qty_col is not None and qty > 0.0 and amt > 0.0:
                    cust_sale_price = round(amt / qty, 2)
                elif unit_ptr > 0.0:
                    cust_sale_price = round(unit_ptr, 2)
                else:
                    cust_sale_price = 0.0
                purchase_price = float(cinfo.get("prate") or 0.0)
                ev = _evaluate_discount_offer(
                    sale_price=cust_sale_price,
                    purchase_price=purchase_price,
                    target_disc_pct=fast_disc_pct,
                    min_profit_pct=min_profit_pct,
                )
                if ev["eligible"]:
                    fast_codes.add(pc)
                    avail_stock = round(float(cinfo.get("balance_qty") or 0.0), 1)
                    fast_rows.append(
                        {
                            "Product Name": pname,
                            "Company": comp or "-",
                            "Available Stock": avail_stock,
                            "Sale Price (INR)": round(cust_sale_price, 2),
                            "Discount %": ev["offer_disc_pct"],
                            "Carnival Price (INR)": ev["offer_price"],
                        }
                    )

    # 2. High-Stock Push Items (apart from customer's fast-moving items, 10% off, >=10% profit)
    high_stock_rows: list[dict[str, Any]] = []
    if not cat_df.empty and "balance_qty" in cat_df.columns:
        stock_df = cat_df.copy()
        stock_df["_bal"] = pd.to_numeric(stock_df["balance_qty"], errors="coerce").fillna(0.0)
        stock_df["_prate"] = pd.to_numeric(stock_df.get("prate"), errors="coerce").fillna(0.0)
        stock_df["_ptr"] = pd.to_numeric(stock_df.get("rate_ptr"), errors="coerce").fillna(0.0)
        stock_df["_val"] = stock_df["_bal"] * stock_df["_prate"].where(stock_df["_prate"] > 0, stock_df["_ptr"])
        stock_df = stock_df[stock_df["_bal"] > 0].sort_values(["_val", "_bal"], ascending=False)
        for _, sr in stock_df.iterrows():
            pc = str(sr.get("product_code") or "").strip()
            if not pc or pc in fast_codes:
                continue
            comp = str(sr.get("company") or "").strip()
            pname = str(sr.get("product_name") or pc)
            if respect_protected_brands and not is_product_scheme_eligible(comp, pc, pname, elig_cfg):
                continue
            prev_rate = float(prev_unit_rates.get(pc.upper()) or 0.0)
            sale_p = round(prev_rate, 2) if prev_rate > 0.0 else float(sr.get("_ptr") or 0.0)
            purch_p = float(sr.get("_prate") or 0.0)
            ev = _evaluate_discount_offer(
                sale_price=sale_p,
                purchase_price=purch_p,
                target_disc_pct=high_stock_disc_pct,
                min_profit_pct=min_profit_pct,
            )
            if ev["eligible"]:
                high_stock_rows.append(
                    {
                        "Product Name": pname,
                        "Company": comp or "-",
                        "Stock Qty": round(float(sr["_bal"]), 1),
                        "Sale Price (INR)": round(sale_p, 2),
                        "Discount %": ev["offer_disc_pct"],
                        "Carnival Price (INR)": ev["offer_price"],
                    }
                )
            if len(high_stock_rows) >= 20:
                break

    fast_df = pd.DataFrame(fast_rows)
    high_stock_df = pd.DataFrame(high_stock_rows)

    summary_metrics = {
        "Event": f"Christmas to New Year Carnival ({CARNIVAL_WINDOW_LABEL})",
        "Customer": f"{cname} ({ccode})",
        "Area / Assigned Rep": f"{r.get('area') or r.get('city') or '-'} / {rep_name}",
        "Fast-Moving Offers (5% Off)": f"{len(fast_df)} eligible items (min {min_profit_pct:g}% profit floor)",
        "High-Stock Push Offers (10% Off)": f"{len(high_stock_df)} eligible items (min {min_profit_pct:g}% profit floor)",
        "Grand Carnival Gift Milestone": (
            f"Order {format_inr(carnival_target)}+ in 7 Carnival days -> Get ANY Gift worth {format_inr(gift_worth)} from {gift_url}"
        ),
    }

    highlights = [
        f"Flat {fast_disc_pct:g}% OFF on your fast-moving items (all verified >= {min_profit_pct:g}% profit).",
        f"Flat {high_stock_disc_pct:g}% OFF on high-stock items (all verified >= {min_profit_pct:g}% profit).",
        f"Milestone Bonus: Total order of {format_inr(carnival_target)} within 25 Dec - 31 Dec unlocks a gift worth {format_inr(gift_worth)} from {gift_url}",
    ]

    bundle = {
        "title": f"Carnival Event Offers — {cname} ({ccode})",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "customer_code": ccode,
        "customer_name": cname,
        "whatsapp_number": wa_phone,
        "assigned_rep": rep_name,
        "summary_metrics": summary_metrics,
        "highlights": highlights,
        "tables": {
            "Fast-Moving Items (5% Off)": fast_df,
            "High-Stock Push Items (10% Off)": high_stock_df,
        },
        "gift_url": gift_url,
        "carnival_target": carnival_target,
        "gift_worth": gift_worth,
    }
    wa_msg = build_carnival_whatsapp_message(bundle)
    bundle["whatsapp_message"] = wa_msg
    bundle["whatsapp_url"] = build_whatsapp_link(wa_phone, wa_msg)
    return bundle


def build_carnival_whatsapp_message(bundle: dict[str, Any]) -> str:
    """Format a customer-ready Carnival Event WhatsApp message."""
    cname = bundle.get("customer_name") or "Partner"
    fast_df: pd.DataFrame = bundle["tables"]["Fast-Moving Items (5% Off)"]
    high_df: pd.DataFrame = bundle["tables"]["High-Stock Push Items (10% Off)"]
    target_txt = format_inr(float(bundle.get("carnival_target") or CARNIVAL_ORDER_TARGET))
    gift_txt = format_inr(float(bundle.get("gift_worth") or CARNIVAL_GIFT_WORTH))
    gift_url = str(bundle.get("gift_url") or CARNIVAL_GIFT_URL)

    lines = [
        f"🎄✨ *Christmas to New Year Carnival Offer — {cname}* ✨🎉",
        f"Valid: *{CARNIVAL_WINDOW_LABEL}*",
        "",
    ]
    if not fast_df.empty:
        lines.append("*1. Flat 5% OFF on Your Fast-Moving Items:*")
        for _, r in fast_df.head(5).iterrows():
            lines.append(
                f"• {r['Product Name']}: ₹{r['Sale Price (INR)']:.2f} → *₹{r['Carnival Price (INR)']:.2f}* (5% Off)"
            )
        lines.append("")
    if not high_df.empty:
        lines.append("*2. Flat 10% OFF on High-Stock Special Items:*")
        for _, r in high_df.head(5).iterrows():
            lines.append(
                f"• {r['Product Name']}: ₹{r['Sale Price (INR)']:.2f} → *₹{r['Carnival Price (INR)']:.2f}* (10% Off)"
            )
        lines.append("")
    lines.extend(
        [
            f"🎁 *Grand Carnival Gift:* Order *{target_txt}+* within these 7 Carnival days & get *ANY Gift worth {gift_txt}* from {gift_url}",
            "",
            "Reply here or share your indent with our representative to lock your Carnival order!",
            "— Aaradhya Pharmaceuticals",
        ]
    )
    return "\n".join(lines)


def build_carnival_offer_pdf(bundle: dict[str, Any]) -> bytes:
    """Render customer-specific Carnival Event offers into a shareable A4 PDF."""
    return build_report_pdf_bytes(bundle, max_rows_per_table=25)
