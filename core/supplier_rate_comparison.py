"""Supplier Rate Comparison & Purchase Advisor from uploaded item documents."""

from __future__ import annotations

import csv
import difflib
import io
import re
import zipfile
from pathlib import Path
from typing import Any

import pandas as pd

from core.inventory_intelligence import (
    _build_supplier_name_map,
    _link_dis_to_mdis,
    load_inventory_products,
    norm,
    num,
    parse_dates,
)
from core.database import load_snapshots
from exports.customer_profile_export import build_customer_profile_excel, build_customer_profile_pdf


def _clean_text(val: Any) -> str:
    return re.sub(r"\s+", " ", str(val or "").strip())


_PHARM_ABBREV = {
    "TABLET": "TAB",
    "TABLETS": "TAB",
    "TABS": "TAB",
    "CAPSULE": "CAP",
    "CAPSULES": "CAP",
    "CAPS": "CAP",
    "SYRUP": "SYP",
    "SYRUPS": "SYP",
    "INJECTION": "INJ",
    "INJECTIONS": "INJ",
    "OINTMENT": "OINT",
    "CREAM": "CRM",
    "DROPS": "DROP",
    "SUSPENSION": "SUSP",
    "SACHET": "SACH",
    "POWDER": "PWD",
    "SAMPOO": "SHAMPOO",
}


def _norm_key(val: Any) -> str:
    raw = re.sub(r"[^A-Z0-9]+", " ", str(val or "").upper()).strip()
    if not raw:
        return ""
    return " ".join(_PHARM_ABBREV.get(tok, tok) for tok in raw.split())


def build_sample_upload_template_excel() -> bytes:
    """Return a clean sample Excel template for uploading item purchase lists."""
    df = pd.DataFrame(
        [
            {"Item Name": "LIVINAC P TAB", "Product Code": "", "Qty": 100, "Quoted Rate": ""},
            {"Item Name": "LIVINAC SP TAB", "Product Code": "", "Qty": 50, "Quoted Rate": ""},
            {"Item Name": "PAN-D CAP", "Product Code": "", "Qty": 200, "Quoted Rate": ""},
        ]
    )
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="Items_To_Purchase", index=False)
    return buf.getvalue()


def parse_uploaded_item_document(
    file_bytes: bytes | None = None,
    filename: str = "",
    *,
    pasted_text: str = "",
) -> pd.DataFrame:
    """Parse an uploaded Excel/CSV/TXT document or pasted item list into normalized rows."""
    rows: list[dict[str, Any]] = []

    if file_bytes and filename:
        ext = Path(filename).suffix.lower()
        df_raw: pd.DataFrame | None = None
        if ext in (".xlsx", ".xls"):
            df_raw = pd.read_excel(io.BytesIO(file_bytes))
        elif ext == ".csv":
            for enc in ("utf-8-sig", "utf-8", "cp1252", "latin1"):
                try:
                    df_raw = pd.read_csv(io.BytesIO(file_bytes), encoding=enc)
                    break
                except Exception:
                    continue
        else:
            pasted_text = file_bytes.decode("utf-8", errors="replace")

        if df_raw is not None and not df_raw.empty:
            cols_lower = {str(c).strip().lower(): c for c in df_raw.columns}
            item_col = next(
                (
                    cols_lower[k]
                    for k in (
                        "items", "item name", "item_name", "item", "product name", "product_name",
                        "product", "medicine", "medicine name", "particulars", "description", "name",
                    )
                    if k in cols_lower
                ),
                None,
            )
            code_col = next(
                (
                    cols_lower[k]
                    for k in ("product code", "product_code", "item code", "item_code", "code", "sku")
                    if k in cols_lower
                ),
                None,
            )
            qty_col = next(
                (
                    cols_lower[k]
                    for k in ("qty", "quantity", "order qty", "order_qty", "req qty", "req_qty", "nos")
                    if k in cols_lower
                ),
                None,
            )
            rate_col = next(
                (
                    cols_lower[k]
                    for k in ("quoted rate", "quoted_rate", "rate", "price", "target rate", "target_rate")
                    if k in cols_lower
                ),
                None,
            )
            if item_col is None:
                # Fallback to first text column
                item_col = df_raw.columns[0]

            for _, r in df_raw.iterrows():
                item_val = _clean_text(r.get(item_col, ""))
                code_val = _clean_text(r.get(code_col, "")) if code_col else ""
                if not item_val and not code_val:
                    continue
                qty_val = pd.to_numeric(r.get(qty_col), errors="coerce") if qty_col else 1.0
                req_qty = float(qty_val) if pd.notna(qty_val) and float(qty_val) > 0 else 1.0
                q_rate_val = pd.to_numeric(r.get(rate_col), errors="coerce") if rate_col else float("nan")
                quoted_rate = float(q_rate_val) if pd.notna(q_rate_val) and float(q_rate_val) > 0 else None
                rows.append(
                    {
                        "item_query": item_val or code_val,
                        "product_code_hint": code_val.upper(),
                        "req_qty": req_qty,
                        "quoted_rate": quoted_rate,
                    }
                )

    if pasted_text and not rows:
        for raw_line in pasted_text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            parts = [p.strip() for p in re.split(r"[,|\t]+", line) if p.strip()]
            item_val = _clean_text(parts[0])
            if not item_val or item_val.lower() in ("item", "item name", "product", "product name"):
                continue
            req_qty = 1.0
            quoted_rate = None
            if len(parts) >= 2:
                q_num = pd.to_numeric(parts[1], errors="coerce")
                if pd.notna(q_num) and float(q_num) > 0:
                    req_qty = float(q_num)
            if len(parts) >= 3:
                r_num = pd.to_numeric(parts[2], errors="coerce")
                if pd.notna(r_num) and float(r_num) > 0:
                    quoted_rate = float(r_num)
            rows.append(
                {
                    "item_query": item_val,
                    "product_code_hint": "",
                    "req_qty": req_qty,
                    "quoted_rate": quoted_rate,
                }
            )

    if not rows:
        return pd.DataFrame(columns=["item_query", "product_code_hint", "req_qty", "quoted_rate"])
    return pd.DataFrame(rows)


def _read_zip_csv_cols(zf: zipfile.ZipFile, target_name: str, wanted_cols: set[str]) -> pd.DataFrame:
    """Fast-read only needed columns of a CSV inside a Marg ZIP."""
    matches = [n for n in zf.namelist() if n.lower().endswith("/" + target_name) or n.lower() == target_name]
    if not matches:
        return pd.DataFrame()
    raw = zf.read(matches[0])
    for enc in ("utf-8-sig", "cp1252", "latin1"):
        try:
            return pd.read_csv(
                io.BytesIO(raw),
                dtype=str,
                encoding=enc,
                usecols=lambda c: str(c).strip().upper() in wanted_cols,
            )
        except Exception:
            continue
    return pd.DataFrame()


def _extract_purchase_lines_from_zip(
    zip_bytes: bytes,
    *,
    cfg: dict | None = None,
) -> pd.DataFrame:
    """Fast-extract purchase invoice lines (TYPE='P') with supplier, rate, disc, and free qty from a Marg ZIP."""
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        mdis = _read_zip_csv_cols(zf, "mdis.csv", {"TYPE", "CODEP", "VCN", "VOUCHER", "DATE"})
        if mdis.empty or "TYPE" not in mdis.columns:
            return pd.DataFrame()
        mdis_p = mdis[norm(mdis["TYPE"]) == "P"].copy()
        if mdis_p.empty:
            return pd.DataFrame()

        dis = _read_zip_csv_cols(
            zf,
            "dis.csv",
            {"CODEP", "VCN", "VOUCHER", "DATE", "CODE", "QTY", "FREE", "RATE", "LPRATE", "DISC1", "DISC2", "AMMMOUNT"},
        )
        if dis.empty:
            return pd.DataFrame()

        # Pre-filter dis to only vouchers present in mdis_p to avoid merging 100k+ sales rows
        p_vouchers = set(norm(mdis_p["VOUCHER"])) - {""}
        if p_vouchers and "VOUCHER" in dis.columns:
            dis = dis[norm(dis["VOUCHER"]).isin(p_vouchers)].copy()
        if dis.empty:
            return pd.DataFrame()

        pro = _read_zip_csv_cols(zf, "pro.csv", {"CODE", "PRODUCT", "NAME"})

    linked = _link_dis_to_mdis(mdis_p, dis)
    linked["PROD_CODE"] = norm(linked["CODE"]) if "CODE" in linked.columns else ""
    pur = linked[(linked["PROD_CODE"] != "") & (linked["PROD_CODE"] != "0") & (linked["TX_TYPE"] == "P")].copy()
    if pur.empty:
        return pd.DataFrame()

    pro_name_map: dict[str, str] = {}
    if not pro.empty and "CODE" in pro.columns:
        prod_col = pro["PRODUCT"].fillna("").astype(str).str.strip() if "PRODUCT" in pro.columns else pd.Series("", index=pro.index)
        name_col = pro["NAME"].fillna("").astype(str).str.strip() if "NAME" in pro.columns else pd.Series("", index=pro.index)
        eff_pname = prod_col.where(prod_col != "", name_col)
        for pc, pn in zip(norm(pro["CODE"]), eff_pname):
            if pc and pn:
                pro_name_map[pc] = pn

    qty_s = num(pur["QTY"]) if "QTY" in pur.columns else pd.Series(0.0, index=pur.index)
    free_s = num(pur["FREE"]) if "FREE" in pur.columns else pd.Series(0.0, index=pur.index)
    rate_s = num(pur["RATE"]) if "RATE" in pur.columns else pd.Series(0.0, index=pur.index)
    lprate_s = num(pur["LPRATE"]) if "LPRATE" in pur.columns else pd.Series(0.0, index=pur.index)
    amt_s = num(pur["AMMMOUNT"]) if "AMMMOUNT" in pur.columns else pd.Series(0.0, index=pur.index)
    disc1_s = num(pur["DISC1"]) if "DISC1" in pur.columns else pd.Series(0.0, index=pur.index)
    disc2_s = num(pur["DISC2"]) if "DISC2" in pur.columns else pd.Series(0.0, index=pur.index)

    tot_qty = qty_s + free_s
    # Effective net landed rate: prefer LPRATE, else net amount / total units, else gross RATE
    eff_rate = lprate_s.where(lprate_s > 0, (amt_s / tot_qty.where(tot_qty > 0, 1.0)).where((amt_s > 0) & (tot_qty > 0), rate_s))
    eff_rate = eff_rate.where(eff_rate > 0, rate_s)

    tx_dates = pur["TX_DATE"].dt.strftime("%Y-%m-%d").fillna("") if "TX_DATE" in pur.columns else pd.Series("", index=pur.index)
    dis_dates = parse_dates(pur["DATE"]).dt.strftime("%Y-%m-%d").fillna("") if "DATE" in pur.columns else pd.Series("", index=pur.index)
    inv_date = tx_dates.where(tx_dates != "", dis_dates)

    out = pd.DataFrame(
        {
            "product_code": pur["PROD_CODE"].astype(str),
            "product_name": pur["PROD_CODE"].map(pro_name_map).fillna(""),
            "supplier_code": pur["CODEP_N"].astype(str).str.strip().str.upper(),
            "invoice_date": inv_date.astype(str),
            "voucher": (pur["VOUCHER_N"] if "VOUCHER_N" in pur.columns else pd.Series("", index=pur.index)).astype(str).str.strip(),
            "qty": qty_s.round(4),
            "free_qty": free_s.round(4),
            "gross_rate": rate_s.round(4),
            "net_rate": eff_rate.round(4),
            "disc_pct": (disc1_s + disc2_s).round(2),
            "line_amount": amt_s.round(2),
        }
    )
    out = out[(out["supplier_code"] != "") & (out["net_rate"] > 0)].copy()
    return out


def load_supplier_purchase_rate_history(
    con,
    archive_dir: Path,
    snapshot_key: str,
    *,
    cfg: dict | None = None,
    all_snapshots: bool = True,
) -> pd.DataFrame:
    """Load deduplicated supplier purchase invoice rates across the selected or all archived snapshots."""
    snaps_df = load_snapshots(con)
    if snaps_df.empty:
        return pd.DataFrame()
    if not all_snapshots and snapshot_key and "snapshot_key" in snaps_df.columns:
        snaps_df = snaps_df[snaps_df["snapshot_key"].astype(str) == str(snapshot_key)].copy()

    # Build sha256 -> zip_bytes map in a single pass over archive_dir (avoids O(N^2) hashing)
    needed_shas = set(snaps_df["sha256"].dropna().astype(str).tolist()) if "sha256" in snaps_df.columns else set()
    sha_to_bytes: dict[str, bytes] = {}
    if archive_dir is not None and Path(archive_dir).exists() and needed_shas:
        import hashlib

        for zpath in sorted(Path(archive_dir).glob("*.zip")):
            try:
                raw = zpath.read_bytes()
                h = hashlib.sha256(raw).hexdigest()
                if h in needed_shas and h not in sha_to_bytes:
                    sha_to_bytes[h] = raw
            except Exception:
                continue

    frames: list[pd.DataFrame] = []
    for _, srow in snaps_df.iterrows():
        sha = str(srow.get("sha256") or "")
        zbytes = sha_to_bytes.get(sha)
        if not zbytes:
            continue
        try:
            df = _extract_purchase_lines_from_zip(zbytes, cfg=cfg)
            if not df.empty:
                frames.append(df)
        except Exception:
            continue

    if not frames:
        return pd.DataFrame()

    all_pur = pd.concat(frames, ignore_index=True)
    all_pur = all_pur.sort_values(["invoice_date", "voucher"], ascending=[False, False]).drop_duplicates(
        subset=["product_code", "supplier_code", "invoice_date", "voucher", "net_rate"],
        keep="first",
    )

    sup_map = _build_supplier_name_map(con, snapshot_key, archive_dir=archive_dir)
    if not sup_map:
        sup_map = {}
    missing_sups = set(all_pur["supplier_code"].unique()) - set(sup_map.keys())
    if missing_sups:
        for zbytes in sha_to_bytes.values():
            try:
                with zipfile.ZipFile(io.BytesIO(zbytes)) as zf:
                    acm = _read_zip_csv_cols(zf, "acm.csv", {"CODE", "NAME"})
                if not acm.empty and "CODE" in acm.columns and "NAME" in acm.columns:
                    for sc, sn in zip(norm(acm["CODE"]), acm["NAME"].fillna("").astype(str).str.strip()):
                        if sc and sn and sc not in sup_map:
                            sup_map[sc] = sn
            except Exception:
                continue
    sup_mapped = all_pur["supplier_code"].map(sup_map).astype("object")
    all_pur["supplier_name"] = sup_mapped.where(
        sup_mapped.notna() & (sup_mapped.astype(str).str.strip() != ""),
        all_pur["supplier_code"],
    )

    # Always prefer human-readable product_name from inventory_products over pro.csv alias
    try:
        ip = load_inventory_products(con, snapshot_key)
        if not ip.empty:
            name_map = {
                str(pc).strip().upper(): str(pn).strip()
                for pc, pn in zip(ip["product_code"], ip["product_name"])
                if str(pc).strip() and str(pn).strip()
            }
            mapped_pn = all_pur["product_code"].map(name_map).astype("object")
            all_pur["product_name"] = mapped_pn.where(
                mapped_pn.notna() & (mapped_pn.astype(str).str.strip() != ""),
                all_pur["product_name"],
            )
    except Exception:
        pass
    all_pur["product_name"] = all_pur["product_name"].where(
        all_pur["product_name"].astype(str).str.strip() != "",
        all_pur["product_code"],
    )
    return all_pur.reset_index(drop=True)


def _prepare_catalog_index(catalog_df: pd.DataFrame) -> list[tuple[str, str, str, set[str]]]:
    """Precompute fast-lookup tuples (product_code, product_name, product_name_norm, token_set)."""
    if catalog_df.empty:
        return []
    out: list[tuple[str, str, str, set[str]]] = []
    for pc, pn, pnorm in zip(
        catalog_df["product_code"].astype(str),
        catalog_df["product_name"].astype(str),
        catalog_df["product_name_norm"].astype(str),
    ):
        out.append((pc, pn, pnorm, set(pnorm.split())))
    return out


def _match_product(
    item_query: str,
    code_hint: str,
    cat_index: list[tuple[str, str, str, set[str]]],
    code_lookup: dict[str, tuple[str, str]],
    norm_lookup: dict[str, tuple[str, str]],
) -> tuple[str | None, str | None, str]:
    """Match an uploaded item query to (product_code, product_name, match_label)."""
    if not cat_index:
        return None, None, "Not Found"

    q_code = (code_hint or item_query).strip().upper()
    if q_code in code_lookup:
        pc, pn = code_lookup[q_code]
        return pc, pn, "Exact Code"

    q_norm = _norm_key(item_query)
    if not q_norm:
        return None, None, "Not Found"

    if q_norm in norm_lookup:
        pc, pn = norm_lookup[q_norm]
        return pc, pn, "Exact Name"

    q_tokens = set(q_norm.split())
    best_score = 0.0
    best_match: tuple[str, str] | None = None
    sm = difflib.SequenceMatcher(None, q_norm, "")

    for pc, pn, cand, c_tokens in cat_index:
        if not cand:
            continue
        # Fast pre-filter: require at least 1 shared token OR 3-char prefix overlap when query has >1 token
        if len(q_tokens) > 1 and not (q_tokens & c_tokens) and q_norm[:3] not in cand:
            continue
        tok_overlap = len(q_tokens & c_tokens) / max(len(q_tokens), 1)
        bonus = 0.15 if (q_norm in cand or cand in q_norm) else 0.0
        # Upper-bound check using quick_ratio before full .ratio()
        sm.set_seq2(cand)
        if 0.55 * sm.quick_ratio() + 0.45 * tok_overlap + bonus <= best_score:
            continue
        seq_ratio = sm.ratio()
        score = min(1.0, 0.55 * seq_ratio + 0.45 * tok_overlap + bonus)
        if score > best_score:
            best_score = score
            best_match = (pc, pn)

    if best_match is not None and best_score >= 0.55:
        return best_match[0], best_match[1], f"Fuzzy ({int(round(best_score * 100))}%)"

    return None, None, "Not Found"


def compare_suppliers_for_items(
    req_df: pd.DataFrame,
    pur_history_df: pd.DataFrame,
    *,
    prods_df: pd.DataFrame | None = None,
) -> dict[str, Any]:
    """Compare purchase rates across suppliers for each uploaded item and recommend the best supplier."""
    empty_rec = pd.DataFrame(
        columns=[
            "Requested Item", "Req Qty", "Matched Product", "Product Code", "Match Type",
            "Recommended Supplier", "Best Net Rate (INR)", "Quoted Rate (INR)",
            "Last Purchase Date", "Last Voucher", "Est. Order Value (INR)",
            "2nd Best Supplier", "2nd Best Rate (INR)", "Savings vs 2nd Best (INR)",
            "Suppliers Compared",
        ]
    )
    empty_comp = pd.DataFrame(
        columns=[
            "Requested Item", "Matched Product", "Product Code", "Supplier Name",
            "Supplier Code", "Latest Net Rate (INR)", "Gross Rate (INR)", "Disc %",
            "Free Qty", "Last Invoice Date", "Last Voucher", "Min Historical Rate (INR)",
            "Avg Historical Rate (INR)", "Invoices", "Rank",
        ]
    )
    empty_po = pd.DataFrame(
        columns=["Recommended Supplier", "Items to Order", "Total Est. Value (INR)", "Savings vs 2nd Best (INR)"]
    )
    empty_unmatched = pd.DataFrame(columns=["Requested Item", "Product Code Hint", "Req Qty", "Reason"])

    if req_df.empty or pur_history_df.empty:
        unmatched = pd.DataFrame(
            [
                {
                    "Requested Item": r["item_query"],
                    "Product Code Hint": r["product_code_hint"],
                    "Req Qty": r["req_qty"],
                    "Reason": "No purchase invoice history available",
                }
                for _, r in req_df.iterrows()
            ]
        ) if not req_df.empty else empty_unmatched
        return {
            "recommendations": empty_rec,
            "comparisons": empty_comp,
            "supplier_summary": empty_po,
            "unmatched": unmatched,
            "kpis": {
                "items_uploaded": len(req_df),
                "items_matched": 0,
                "suppliers_recommended": 0,
                "total_est_value": 0.0,
                "total_savings_vs_2nd": 0.0,
            },
        }

    # Build searchable catalog from purchase history (+ product master preference for real product names)
    cat_df = pur_history_df[["product_code", "product_name"]].drop_duplicates(subset=["product_code"]).copy()
    if prods_df is not None and not prods_df.empty and "product_code" in prods_df.columns:
        pm = prods_df[["product_code", "product_name"]].drop_duplicates(subset=["product_code"])
        cat_df = cat_df.merge(pm, on="product_code", how="left", suffixes=("", "_pm"))
        cat_df["product_name"] = cat_df["product_name_pm"].where(
            cat_df["product_name_pm"].notna() & (cat_df["product_name_pm"].astype(str).str.strip() != ""),
            cat_df["product_name"],
        )
        cat_df = cat_df[["product_code", "product_name"]]

    cat_df["product_code_u"] = cat_df["product_code"].astype(str).str.strip().str.upper()
    cat_df["product_name_norm"] = cat_df["product_name"].map(_norm_key)
    cat_index = _prepare_catalog_index(cat_df)
    code_lookup = {
        cu: (pc, pn)
        for cu, pc, pn in zip(cat_df["product_code_u"], cat_df["product_code"].astype(str), cat_df["product_name"].astype(str))
    }
    norm_lookup = {
        pnorm: (pc, pn)
        for pnorm, pc, pn in zip(cat_df["product_name_norm"], cat_df["product_code"].astype(str), cat_df["product_name"].astype(str))
        if pnorm
    }

    # Aggregate purchase history per (product_code, supplier_code)
    pur_sorted = pur_history_df.sort_values(["invoice_date", "voucher"], ascending=[False, False]).copy()
    agg_rows: list[dict[str, Any]] = []
    for (pcode, scode), grp in pur_sorted.groupby(["product_code", "supplier_code"], sort=False):
        latest = grp.iloc[0]
        agg_rows.append(
            {
                "product_code": str(pcode),
                "supplier_code": str(scode),
                "supplier_name": str(latest["supplier_name"]),
                "latest_net_rate": float(latest["net_rate"]),
                "latest_gross_rate": float(latest["gross_rate"]),
                "latest_disc_pct": float(latest["disc_pct"]),
                "latest_free_qty": float(latest["free_qty"]),
                "latest_invoice_date": str(latest["invoice_date"]),
                "latest_voucher": str(latest["voucher"]),
                "min_net_rate": float(grp["net_rate"].min()),
                "avg_net_rate": float(grp["net_rate"].mean()),
                "invoice_count": int(len(grp)),
            }
        )
    sup_prod_df = pd.DataFrame(agg_rows)

    rec_rows: list[dict[str, Any]] = []
    comp_rows: list[dict[str, Any]] = []
    unmatched_rows: list[dict[str, Any]] = []

    for _, req in req_df.iterrows():
        q_item = str(req["item_query"])
        q_hint = str(req.get("product_code_hint") or "")
        req_qty = float(req.get("req_qty") or 1.0)
        q_rate = req.get("quoted_rate")

        pcode, pname, match_lbl = _match_product(q_item, q_hint, cat_index, code_lookup, norm_lookup)
        if not pcode:
            unmatched_rows.append(
                {
                    "Requested Item": q_item,
                    "Product Code Hint": q_hint,
                    "Req Qty": req_qty,
                    "Reason": "No matching item found in purchase invoices",
                }
            )
            continue

        quotes = sup_prod_df[sup_prod_df["product_code"] == pcode].sort_values(
            ["latest_net_rate", "latest_invoice_date"], ascending=[True, False]
        )
        if quotes.empty:
            unmatched_rows.append(
                {
                    "Requested Item": q_item,
                    "Product Code Hint": pcode,
                    "Req Qty": req_qty,
                    "Reason": "Matched product has no supplier purchase invoice rates",
                }
            )
            continue

        best = quotes.iloc[0]
        second = quotes.iloc[1] if len(quotes) > 1 else None
        best_rate = float(best["latest_net_rate"])
        second_rate = float(second["latest_net_rate"]) if second is not None else None
        savings_vs_2nd = round((second_rate - best_rate) * req_qty, 2) if second_rate is not None else 0.0

        rec_rows.append(
            {
                "Requested Item": q_item,
                "Req Qty": round(req_qty, 2),
                "Matched Product": pname,
                "Product Code": pcode,
                "Match Type": match_lbl,
                "Recommended Supplier": best["supplier_name"],
                "Best Net Rate (INR)": round(best_rate, 2),
                "Quoted Rate (INR)": round(float(q_rate), 2) if q_rate is not None and pd.notna(q_rate) else None,
                "Last Purchase Date": best["latest_invoice_date"],
                "Last Voucher": best["latest_voucher"],
                "Est. Order Value (INR)": round(best_rate * req_qty, 2),
                "2nd Best Supplier": second["supplier_name"] if second is not None else "—",
                "2nd Best Rate (INR)": round(second_rate, 2) if second_rate is not None else None,
                "Savings vs 2nd Best (INR)": savings_vs_2nd,
                "Suppliers Compared": int(len(quotes)),
            }
        )

        for rank_idx, (_, q) in enumerate(quotes.iterrows(), start=1):
            comp_rows.append(
                {
                    "Requested Item": q_item,
                    "Matched Product": pname,
                    "Product Code": pcode,
                    "Supplier Name": q["supplier_name"],
                    "Supplier Code": q["supplier_code"],
                    "Latest Net Rate (INR)": round(float(q["latest_net_rate"]), 2),
                    "Gross Rate (INR)": round(float(q["latest_gross_rate"]), 2),
                    "Disc %": round(float(q["latest_disc_pct"]), 2),
                    "Free Qty": round(float(q["latest_free_qty"]), 2),
                    "Last Invoice Date": q["latest_invoice_date"],
                    "Last Voucher": q["latest_voucher"],
                    "Min Historical Rate (INR)": round(float(q["min_net_rate"]), 2),
                    "Avg Historical Rate (INR)": round(float(q["avg_net_rate"]), 2),
                    "Invoices": int(q["invoice_count"]),
                    "Rank": "#1 Best" if rank_idx == 1 else f"#{rank_idx}",
                }
            )

    rec_df = pd.DataFrame(rec_rows) if rec_rows else empty_rec
    comp_df = pd.DataFrame(comp_rows) if comp_rows else empty_comp
    unmatched_df = pd.DataFrame(unmatched_rows) if unmatched_rows else empty_unmatched

    if not rec_df.empty:
        po_df = (
            rec_df.groupby("Recommended Supplier", as_index=False)
            .agg(
                **{
                    "Items to Order": ("Matched Product", "count"),
                    "Total Est. Value (INR)": ("Est. Order Value (INR)", "sum"),
                    "Savings vs 2nd Best (INR)": ("Savings vs 2nd Best (INR)", "sum"),
                }
            )
            .sort_values("Total Est. Value (INR)", ascending=False)
        )
        po_df["Total Est. Value (INR)"] = po_df["Total Est. Value (INR)"].round(2)
        po_df["Savings vs 2nd Best (INR)"] = po_df["Savings vs 2nd Best (INR)"].round(2)
    else:
        po_df = empty_po

    return {
        "recommendations": rec_df,
        "comparisons": comp_df,
        "supplier_summary": po_df,
        "unmatched": unmatched_df,
        "kpis": {
            "items_uploaded": int(len(req_df)),
            "items_matched": int(len(rec_df)),
            "suppliers_recommended": int(rec_df["Recommended Supplier"].nunique()) if not rec_df.empty else 0,
            "total_est_value": round(float(rec_df["Est. Order Value (INR)"].sum()), 2) if not rec_df.empty else 0.0,
            "total_savings_vs_2nd": round(float(rec_df["Savings vs 2nd Best (INR)"].sum()), 2) if not rec_df.empty else 0.0,
        },
    }


def build_supplier_comparison_export_bundle(result: dict[str, Any], *, source_label: str = "Uploaded List") -> dict[str, Any]:
    """Wrap supplier comparison results into a PDF/Excel-ready export bundle."""
    k = result["kpis"]
    return {
        "header_title": "AARADHYA PHARMACEUTICALS - SUPPLIER RATE COMPARISON",
        "title": f"Purchase Advisor & Supplier Rate Comparison ({source_label})",
        "generated_at": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M"),
        "summary_metrics": {
            "Items Uploaded": str(k["items_uploaded"]),
            "Matched with Purchase History": str(k["items_matched"]),
            "Recommended Suppliers": str(k["suppliers_recommended"]),
            "Est. Total Purchase Value": f"INR {k['total_est_value']:,.2f}",
            "Total Savings vs 2nd Best": f"INR {k['total_savings_vs_2nd']:,.2f}",
        },
        "tables": {
            "Recommended Purchase Plan": result["recommendations"],
            "Supplier Order Summary": result["supplier_summary"],
            "All Supplier Rates": result["comparisons"],
            "Unmatched Items": result["unmatched"],
        },
    }


def export_supplier_comparison_excel(result: dict[str, Any], *, source_label: str = "Uploaded List") -> bytes:
    return build_customer_profile_excel(build_supplier_comparison_export_bundle(result, source_label=source_label))


def export_supplier_comparison_pdf(result: dict[str, Any], *, source_label: str = "Uploaded List") -> bytes:
    return build_customer_profile_pdf(build_supplier_comparison_export_bundle(result, source_label=source_label))
