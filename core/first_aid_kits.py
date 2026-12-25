"""First Aid Box & Combo Kit Builder using live inventory catalog, stock, PRATE, PTR, and MRP."""

from __future__ import annotations

import math
import sqlite3
from datetime import datetime
from typing import Any

import pandas as pd

from core.formatting import format_inr
from core.inventory_intelligence import load_company_product_catalog
from core.messaging_engine import build_whatsapp_link
from exports.pdf_export import build_report_pdf_bytes

FIRST_AID_KIT_PRESETS: dict[str, dict[str, Any]] = {
    "pocket_travel": {
        "name": "Pocket Travel & Bike First Aid Pouch",
        "target_buyer": "Commuters, travellers, medical reps, retail impulse counter",
        "default_box_cost": 15.0,
        "items": [
            {"code": "1000591", "name": "COTTON 25GM", "qty": 1},
            {"code": "1000263", "name": "POVIREX OINT", "qty": 1},
            {"code": "1000624", "name": "SUMO GEL", "qty": 1},
            {"code": "1000305", "name": "ORALYTE SACHET(ORS)-21GM", "qty": 1},
            {"code": "1000048", "name": "3PLY MASK", "qty": 2},
            {"code": "1003682", "name": "INTAS BELLADONA PLASTER", "qty": 1},
            {"code": "1000638", "name": "CETRIZ TAB", "qty": 1},
            {"code": "1000992", "name": "ROLLED BANDAGE 15CM X 3M (PS)", "qty": 1},
        ],
    },
    "home_family": {
        "name": "Essential Home & Family First Aid Kit",
        "target_buyer": "Households, apartments, chemist retail display",
        "default_box_cost": 35.0,
        "items": [
            {"code": "1000221", "name": "S.SPIRIT 100ML", "qty": 1},
            {"code": "1000592", "name": "COTTON 50GM", "qty": 1},
            {"code": "1000262", "name": "POVIREX PLUS OINT", "qty": 1},
            {"code": "1000536", "name": "BURNOSEPT PLUS CREAM", "qty": 1},
            {"code": "1000339", "name": "SUMO GEL 30GM", "qty": 1},
            {"code": "1000739", "name": "LEEFORD CREPE BANDAGE 10CMX", "qty": 1},
            {"code": "1000242", "name": "ORS INSTA LIQ(O)", "qty": 1},
            {"code": "1000338", "name": "OFLOKEM E/E DROP", "qty": 1},
            {"code": "1000606", "name": "OMEE D CAP", "qty": 1},
            {"code": "1002342", "name": "LEEFORD DIGITAL THERMOMETER", "qty": 1},
        ],
    },
    "office_school": {
        "name": "Office, School & Factory Safety Box",
        "target_buyer": "Schools, offices, workshops, small clinics",
        "default_box_cost": 80.0,
        "items": [
            {"code": "1002928", "name": "SEPTIPLAST ANTIBACT BANDAGE 200PC JAR", "qty": 1},
            {"code": "1003002", "name": "SEPTIPLAST CREPEBANDAGE[10X4]", "qty": 1},
            {"code": "1001256", "name": "ROLL BANDAGE 6'", "qty": 1},
            {"code": "1000220", "name": "S.SPIRIT 400ML", "qty": 1},
            {"code": "1000592", "name": "COTTON 50GM", "qty": 2},
            {"code": "1000593", "name": "POVIREX M OINT", "qty": 2},
            {"code": "1000953", "name": "ORTHO-AID SPRAY", "qty": 1},
            {"code": "1000246", "name": "LIVINAC SP TAB", "qty": 1},
            {"code": "1000242", "name": "ORS INSTA LIQ(O)", "qty": 3},
            {"code": "633", "name": "SURGICARE GLOVES 6", "qty": 2},
            {"code": "1002342", "name": "LEEFORD DIGITAL THERMOMETER", "qty": 1},
        ],
    },
    "clinic_master": {
        "name": "Clinic & Executive Home Care Master Kit",
        "target_buyer": "Senior-citizen homes, nursing stations, corporate wellness",
        "default_box_cost": 150.0,
        "items": [
            {"code": "1001217", "name": "DR MOREPEN BP MONITOR BP-14", "qty": 1},
            {"code": "1002025", "name": "LEEFORD NEBULIZER", "qty": 1},
            {"code": "1002342", "name": "LEEFORD DIGITAL THERMOMETER", "qty": 1},
            {"code": "1000297", "name": "LEEFORD CREPE BANDAGE", "qty": 1},
            {"code": "1000561", "name": "ORTHO-AID OIL 100ML", "qty": 1},
            {"code": "1000262", "name": "POVIREX PLUS OINT", "qty": 1},
            {"code": "1000592", "name": "COTTON 50GM", "qty": 1},
            {"code": "1000221", "name": "S.SPIRIT 100ML", "qty": 1},
            {"code": "1124333", "name": "EXAM GLOVES(LATEX)INCOLAB", "qty": 1},
        ],
    },
}


def build_first_aid_kit_quote(
    con: sqlite3.Connection | None,
    *,
    snapshot_key: str,
    preset_key: str = "home_family",
    custom_items: list[dict[str, Any]] | None = None,
    box_packaging_cost: float | None = None,
    catalog_df: pd.DataFrame | None = None,
    archive_dir: Any = None,
) -> dict[str, Any]:
    """Compute live stock, cost, wholesale PTR, MRP, and buildable kit count for a First Aid Box."""
    preset = FIRST_AID_KIT_PRESETS.get(preset_key, FIRST_AID_KIT_PRESETS["home_family"])
    items_spec = custom_items if custom_items is not None else preset["items"]
    pkg_cost = float(preset["default_box_cost"] if box_packaging_cost is None else box_packaging_cost)

    if catalog_df is None and con is not None and snapshot_key:
        catalog_df = load_company_product_catalog(con, snapshot_key, archive_dir=archive_dir)

    cat_map: dict[str, dict[str, Any]] = {}
    if catalog_df is not None and not catalog_df.empty:
        for _, r in catalog_df.iterrows():
            pc = str(r.get("product_code") or "").strip()
            if pc:
                cat_map[pc] = r.to_dict()

    rows: list[dict[str, Any]] = []
    tot_cost = 0.0
    tot_ptr = 0.0
    tot_mrp = 0.0
    max_buildable: int | None = None

    for it in items_spec:
        pc = str(it.get("code") or "").strip()
        qty = max(1, int(it.get("qty") or 1))
        info = cat_map.get(pc, {})
        pname = str(info.get("product_name") or it.get("name") or pc)
        comp = str(info.get("company") or "-")
        pack = str(info.get("packing") or "-")
        bal = float(info.get("balance_qty") or 0.0)
        prate = float(info.get("prate") or 0.0)
        ptr = float(info.get("rate_ptr") or 0.0)
        mrp = float(info.get("mrp") or 0.0)

        buildable_here = int(math.floor(max(0.0, bal) / qty))
        max_buildable = buildable_here if max_buildable is None else min(max_buildable, buildable_here)

        line_cost = round(prate * qty, 2)
        line_ptr = round(ptr * qty, 2)
        line_mrp = round(mrp * qty, 2)
        tot_cost += line_cost
        tot_ptr += line_ptr
        tot_mrp += line_mrp

        rows.append(
            {
                "Code": pc,
                "Product Name": pname,
                "Company": comp,
                "Pack": pack,
                "Qty/Kit": qty,
                "Stock": round(bal, 1),
                "Cost (PRATE)": line_cost,
                "Wholesale PTR": line_ptr,
                "MRP": line_mrp,
            }
        )

    tot_cost_with_box = round(tot_cost + pkg_cost, 2)
    suggested_wholesale = round(tot_ptr + pkg_cost * 1.2, 2)
    profit_amt = round(suggested_wholesale - tot_cost_with_box, 2)
    profit_pct = round((profit_amt / tot_cost_with_box * 100.0), 1) if tot_cost_with_box > 0 else 0.0

    df = pd.DataFrame(rows)
    title = f"First Aid Kit Concept — {preset['name']}"
    summary_metrics = {
        "Kit Concept": preset["name"],
        "Target Buyer": preset["target_buyer"],
        "Items in Kit": f"{len(df)} SKUs",
        "Max Buildable Kits (Live Stock)": f"{int(max_buildable or 0)} kits",
        "Product Cost (PRATE) + Box": f"{format_inr(tot_cost)} + {format_inr(pkg_cost)} = {format_inr(tot_cost_with_box)}",
        "Suggested Wholesale Kit Price": f"{format_inr(suggested_wholesale)} (Margin: {profit_pct:.1f}%)",
        "Combined Retail MRP": format_inr(tot_mrp),
    }
    highlights = [
        f"Ready-to-pack bundle using {len(df)} in-stock items from Aaradhya Pharmaceuticals.",
        f"Wholesale Margin: {profit_pct:.1f}% ({format_inr(profit_amt)} profit per kit) | Retail Savings vs MRP: {format_inr(max(0.0, tot_mrp - suggested_wholesale))}.",
    ]
    bundle = {
        "header_title": "AARADHYA PHARMACEUTICALS - FIRST AID KIT",
        "title": title,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "preset_key": preset_key,
        "kit_name": preset["name"],
        "max_buildable_kits": int(max_buildable or 0),
        "total_cost": tot_cost_with_box,
        "suggested_wholesale": suggested_wholesale,
        "total_mrp": round(tot_mrp, 2),
        "profit_pct": profit_pct,
        "summary_metrics": summary_metrics,
        "highlights": highlights,
        "tables": {"Kit Contents & Pricing": df},
    }
    bundle["whatsapp_message"] = build_first_aid_kit_whatsapp_message(bundle)
    bundle["whatsapp_url"] = build_whatsapp_link("", bundle["whatsapp_message"])
    return bundle


def build_first_aid_kit_whatsapp_message(quote: dict[str, Any]) -> str:
    """Create a concise WhatsApp pitch for a First Aid Kit concept."""
    df: pd.DataFrame = quote["tables"]["Kit Contents & Pricing"]
    lines = [
        f"🩺 *{quote['kit_name']}* — Aaradhya Pharmaceuticals",
        f"• Items Included: {len(df)} essential medical products",
        f"• Special Wholesale Kit Price: *{format_inr(quote['suggested_wholesale'])}* (Combined MRP: {format_inr(quote['total_mrp'])})",
        "",
        "*Inside the Kit:*",
    ]
    for _, r in df.head(12).iterrows():
        lines.append(f"• {r['Product Name']} ({r['Pack']}) × {r['Qty/Kit']}")
    lines.extend(["", "Reply with required kit quantity to book stock!", "— Aaradhya Pharmaceuticals"])
    return "\n".join(lines)


def build_first_aid_kit_pdf(quote: dict[str, Any]) -> bytes:
    """Render a First Aid Kit quote/brochure into a formatted A4 PDF."""
    return build_report_pdf_bytes(quote, max_rows_per_table=30)
