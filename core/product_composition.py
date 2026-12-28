"""Product Composition (Salt / Generic Formula) resolver, online fetcher, and bulk import/export."""

from __future__ import annotations

import io
import json
import re
import sqlite3
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from core.auth import require_permission
from core.database import load_product_master


# Ordered combination & brand-to-composition rules (most specific combinations first)
_COMPOSITION_RULES: list[tuple[re.Pattern[str], str]] = [
    # Common Indian Pharma Flagship Brands & Combinations
    (re.compile(r"\bSKINSHINE\b.*\bSOAP\b", re.I), "Kojic Acid + Vitamin E + Glycerin + Aloe Vera"),
    (re.compile(r"\bSKINSHINE\b", re.I), "Hydroquinone 2% + Tretinoin 0.025% + Mometasone Furoate 0.1%"),
    (re.compile(r"\bOMNIGEL\b|\bVOLINI\b|\bDICLO.*GEL\b|\bMAHAGESIC\b", re.I), "Diclofenac Diethylamine + Linseed Oil + Methyl Salicylate + Menthol"),
    (re.compile(r"\bPOVIREX\b.*\bPLUS\b", re.I), "Povidone-Iodine + Ornidazole"),
    (re.compile(r"\bPOVIREX\b|\bBETADINE\b|\bPOVIDONE\b", re.I), "Povidone-Iodine"),
    (re.compile(r"\bTELMIBLESS\b.*\bAMH\b|\bTELMA\b.*\bAMH\b", re.I), "Telmisartan 40mg + Amlodipine 5mg + Hydrochlorothiazide 12.5mg"),
    (re.compile(r"\bTELMIBLESS\b.*\bAM\b|\bTELMA\b.*\bAM\b", re.I), "Telmisartan 40mg + Amlodipine 5mg"),
    (re.compile(r"\bTELMIBLESS\b.*\bH\b|\bTELMA\b.*\bH\b", re.I), "Telmisartan 40mg + Hydrochlorothiazide 12.5mg"),
    (re.compile(r"\bTELMIBLESS\b|\bTELMA\b|\bTELMISARTAN\b", re.I), "Telmisartan"),
    (re.compile(r"\bDICLOTAL\b.*\bAQ\b", re.I), "Diclofenac Sodium 75mg/ml (Aqueous)"),
    (re.compile(r"\bDICLOTAL\b|\bVOVERAN\b|\bDICLOFENAC\b", re.I), "Diclofenac Sodium"),
    (re.compile(r"\bMAHANAC\b.*\bMR\b|\bHIFENAC\b.*\bMR\b|\bZERODOL\b.*\bMR\b", re.I), "Aceclofenac 100mg + Paracetamol 325mg + Chlorzoxazone 250mg"),
    (re.compile(r"\bZERODOL\b.*\bSP\b|\bHIFENAC\b.*\bSP\b|\bACECLO.*\bSP\b", re.I), "Aceclofenac 100mg + Paracetamol 325mg + Serratiopeptidase 15mg"),
    (re.compile(r"\bZERODOL\b.*\bP\b|\bHIFENAC\b.*\bP\b|\bACECLO.*\bP\b", re.I), "Aceclofenac 100mg + Paracetamol 325mg"),
    (re.compile(r"\bLIVINAC\b.*\bMR\b", re.I), "Aceclofenac 100mg + Paracetamol 325mg + Chlorzoxazone 250mg"),
    (re.compile(r"\bLIVINAC\b.*\bSP\b", re.I), "Aceclofenac 100mg + Paracetamol 325mg + Serratiopeptidase 15mg"),
    (re.compile(r"\bLIVINAC\b.*\bP\b", re.I), "Aceclofenac 100mg + Paracetamol 325mg"),
    (re.compile(r"\bNIMCETA\b.*\bGOLD\b|\bNIMESULIDE.*\bPARA\b", re.I), "Nimesulide 100mg + Paracetamol 325mg"),
    (re.compile(r"\bCOMBIFLAM\b|\bIBUGESIC\b.*\bPLUS\b", re.I), "Ibuprofen 400mg + Paracetamol 325mg"),
    (re.compile(r"\bMEFTAL\b.*\bSPAS\b", re.I), "Mefenamic Acid 250mg + Dicyclomine 10mg"),
    (re.compile(r"\bMEFTAL\b.*\bP\b|\bMEFTAL\b.*\bFORTE\b", re.I), "Mefenamic Acid + Paracetamol"),
    (re.compile(r"\bDOLO\b|\bCALPOL\b|\bCROCIN\b|\bP-?650\b|\bPARACETAMOL\b", re.I), "Paracetamol"),
    (re.compile(r"\bTRENEXAMIC\b|\bTRANEXAMIC\b|\bPAUSE\b", re.I), "Tranexamic Acid"),
    (re.compile(r"\bPAN\b.*\bD\b|\bPANTOP\b.*\bD\b", re.I), "Pantoprazole 40mg + Domperidone 30mg SR"),
    (re.compile(r"\bPAN\b.*\b40\b|\bPANTOP\b|\bPANTOCID\b|\bPANTOPRAZOLE\b", re.I), "Pantoprazole"),
    (re.compile(r"\bRABEKIND\b.*\bDSR\b|\bRAZO\b.*\bD\b|\bRABLET\b.*\bD\b", re.I), "Rabeprazole 20mg + Domperidone 30mg SR"),
    (re.compile(r"\bOMEE\b|\bOMEZ\b|\bOMEPRAZOLE\b", re.I), "Omeprazole"),
    (re.compile(r"\bRANTAC\b|\bZINETAC\b|\bRANITIDINE\b", re.I), "Ranitidine"),
    (re.compile(r"\bONDEM\b|\bVOMIKIND\b|\bONDANSETRON\b", re.I), "Ondansetron"),
    (re.compile(r"\bL[\s\-]*HIST[\s\-]*MONT\b|\bLEZYNCET[\s\-]*M\b|\bMONTAIR[\s\-]*LC\b|\bMONTEK[\s\-]*LC\b|\bMAHAZIN[\s\-]*M\b", re.I), "Levocetirizine + Montelukast"),
    (re.compile(r"\bZYNCET\b|\bCETIRIZINE\b|\bOKACET\b|\bALERID\b", re.I), "Cetirizine Hydrochloride"),
    (re.compile(r"\bLEVOCETIRIZINE\b|\bXYZAL\b|\bLECOPE\b", re.I), "Levocetirizine"),
    (re.compile(r"\bKOFCLEAR\b.*\bDX\b|\bASCODEX\b.*\bD\b|\bALKOF\b.*\bDX\b|\bTUSSMARK\b.*\bDX\b|\bGRILINCTUS\b.*\bDX\b", re.I), "Dextromethorphan HBr + Chlorpheniramine Maleate + Phenylephrine"),
    (re.compile(r"\bKOFCLEAR\b.*\bLS\b|\bASCORIL\b.*\bLS\b|\bALKOF\b.*\bLS\b", re.I), "Levosalbutamol + Ambroxol + Guaiphenesin"),
    (re.compile(r"\bASCORIL\b.*\bD\b|\bCHERICOF\b", re.I), "Dextromethorphan + Chlorpheniramine + Phenylephrine"),
    (re.compile(r"\bBRUTACROSS\b.*\bCV\b|\bAUGMENTIN\b|\bCLAVAM\b|\bMOXIKIND\b.*\bCV\b", re.I), "Amoxycillin + Clavulanic Acid"),
    (re.compile(r"\bABIXIM\b.*\bO\b|\bTAXIM\b.*\bO\b|\bZIFI\b|\bCEFIXIME\b", re.I), "Cefixime"),
    (re.compile(r"\bAZITHRAL\b|\bAZELTRA\b|\bAZEE\b|\bAZITHROMYCIN\b", re.I), "Azithromycin"),
    (re.compile(r"\bDOXYLAB\b|\bDOXT\b|\bDOXYCYCLINE\b", re.I), "Doxycycline"),
    (re.compile(r"\bOFLOKEM\b.*\bD\b|\bOFLOXACIN\b.*\bD\b", re.I), "Ofloxacin + Dexamethasone"),
    (re.compile(r"\bOFLOXACIN\b|\bOFLOKEM\b|\bZANOCIN\b", re.I), "Ofloxacin"),
    (re.compile(r"\bMONOCEF\b|\bCEFTRIAXONE\b", re.I), "Ceftriaxone"),
    (re.compile(r"\bMONTAIR\b|\bMONTELUKAST\b", re.I), "Montelukast"),
    (re.compile(r"\bKETOKEM\b|\bKETOCONAZOLE\b|\bNIZRAL\b", re.I), "Ketoconazole"),
    (re.compile(r"\bCANDIPRAZ\b|\bCANDID\b|\bCLOTRIMAZOLE\b", re.I), "Clotrimazole"),
    (re.compile(r"\bPANERM\b.*\bPLUS\b|\bPANDERM\b", re.I), "Clobetasol + Neomycin + Miconazole"),
    (re.compile(r"\bCHLORVUE\b|\bCHLORAMPHENICOL\b", re.I), "Chloramphenicol"),
    (re.compile(r"\bABD\b.*\bPLUS\b|\bALBENDAZOLE\b.*\bIVER\b", re.I), "Albendazole + Ivermectin"),
    (re.compile(r"\bALBENDAZOLE\b|\bZENTEL\b|\bBENDY\b", re.I), "Albendazole"),
    (re.compile(r"\bNEUROLAB\b|\bNEUROBION\b", re.I), "Mecobalamin + Pyridoxine + Nicotinamide (Vitamin B-Complex)"),
    (re.compile(r"\bVPLEX\b|\bBECOSULES\b|\bB[\s\-]*COMPLEX\b", re.I), "Vitamin B-Complex + Vitamin C"),
    (re.compile(r"\bVITAMIN[\s\-]*E\b|\bEVION\b", re.I), "Tocopheryl Acetate (Vitamin E)"),
    (re.compile(r"\bLIMCEE\b|\bCELIN\b|\bVITAMIN[\s\-]*C\b", re.I), "Ascorbic Acid (Vitamin C)"),
    (re.compile(r"\bSHELCAL\b|\bCALCIUM\b", re.I), "Calcium Carbonate + Vitamin D3"),
    (re.compile(r"\bASTOZYME\b|\bARISTOZYME\b|\bDIGENE\b", re.I), "Diastase + Pepsin (Digestive Enzymes)"),
    (re.compile(r"\bSHILAJEET\b", re.I), "Shilajit (Asphaltum Punjabinum) Extract"),
    (re.compile(r"\bLIV[\s\.\-]*52\b", re.I), "Himsra + Kasani + Kakamachi (Herbal Hepatoprotective)"),
    (re.compile(r"\bGLIMEPIRIDE\b|\bAMARYL\b", re.I), "Glimepiride"),
    (re.compile(r"\bMETFORMIN\b|\bGLYCOMET\b", re.I), "Metformin Hydrochloride"),
    (re.compile(r"\bATORVASTATIN\b|\bATORVA\b|\bTONACT\b", re.I), "Atorvastatin"),
    (re.compile(r"\bROSUVASTATIN\b|\bROSUVAS\b", re.I), "Rosuvastatin"),
    (re.compile(r"\bAMLODIPINE\b|\bAMLOKIND\b|\bAMLOPRES\b", re.I), "Amlodipine"),
    (re.compile(r"\bFLUCONAZOLE\b|\bFORCAN\b|\bZOCON\b", re.I), "Fluconazole"),
    (re.compile(r"\bITRACONAZOLE\b|\bCANDITRAL\b|\bITMAC\b", re.I), "Itraconazole"),
    (re.compile(r"\bTERBINAFINE\b|\bTYZA\b", re.I), "Terbinafine"),
    (re.compile(r"\bPREGABALIN\b|\bPREGALIN\b", re.I), "Pregabalin"),
    (re.compile(r"\bMETHYLCOBALAMIN\b|\bMECOBALAMIN\b", re.I), "Mecobalamin (Vitamin B12)"),
    (re.compile(r"\bCIPROFLOXACIN\b|\bCIPLOX\b", re.I), "Ciprofloxacin"),
    (re.compile(r"\bAMOXICILLIN\b|\bAMOXYCILLIN\b|\bMOX\b", re.I), "Amoxycillin"),
    (re.compile(r"\bCEFPODOXIME\b|\bCEPODEM\b", re.I), "Cefpodoxime Proxetil"),
    (re.compile(r"\bLINEZOLID\b|\bLIZOLID\b", re.I), "Linezolid"),
    (re.compile(r"\bLACTULOSE\b|\bDUPHALAC\b|\bLOOZ\b", re.I), "Lactulose"),
    (re.compile(r"\bORS\b|\bELECTRAL\b", re.I), "Sodium Chloride + Potassium Chloride + Sodium Citrate + Dextrose"),
]

_STRENGTH_RE = re.compile(r"\b(\d+(?:\.\d+)?\s*(?:MG|MCG|GM|G|ML|%))\b", re.I)


def infer_composition_from_name(product_name: str, therapeutic_category: str = "") -> str:
    """Infer pharmaceutical salt/composition from product name and optional therapeutic category."""
    pname = str(product_name or "").strip()
    if not pname:
        return ""
    for pat, comp in _COMPOSITION_RULES:
        if pat.search(pname):
            # Append strength if not already present in the composition string
            m = _STRENGTH_RE.search(pname)
            if m and not _STRENGTH_RE.search(comp):
                return f"{comp} {m.group(1).upper().replace(' ', '')}"
            return comp
    # Fallback: if therapeutic_category looks like a salt/molecule name (not generic 'Tablets'/'Syrup')
    tc = str(therapeutic_category or "").strip()
    if tc and tc.lower() not in {"tablets", "tablet", "capsules", "capsule", "syrup", "injection", "ointment", "cream", "drops", "general", "other", "misc"}:
        return tc
    return ""


def lookup_composition_online(product_name: str, timeout: float = 4.0) -> str:
    """Best-effort online lookup via OpenFDA / RxNorm for generic/active ingredients."""
    cleaned = re.sub(
        r"\b(TAB|TABLET|TABLETS|CAP|CAPSULE|CAPSULES|SYP|SYRUP|INJ|INJECTION|OINT|OINTMENT|CRM|CREAM|GEL|DROP|DROPS|SUSP|SUSPENSION|SR|MR|DS|PLUS|FORTE|MAX|\d+(?:MG|ML|GM|MCG|'S))\b",
        " ",
        str(product_name or "").upper(),
    )
    stem = re.sub(r"[^A-Z0-9 ]+", " ", cleaned).strip()
    stem = re.sub(r"\s+", " ", stem)
    if len(stem) < 3:
        return ""
    brand_word = stem.split()[0]

    # 1. Try OpenFDA NDC brand_name search
    try:
        q = urllib.parse.quote(f'brand_name:"{brand_word}"')
        url = f"https://api.fda.gov/drug/ndc.json?search={q}&limit=1"
        req = urllib.request.Request(url, headers={"User-Agent": "AaradhyaBI/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
            results = data.get("results") or []
            if results:
                r0 = results[0]
                if r0.get("generic_name"):
                    return str(r0["generic_name"]).strip().title()
                ings = r0.get("active_ingredients") or []
                if ings:
                    parts = [
                        f"{i.get('name', '').strip().title()} {i.get('strength', '').strip()}".strip()
                        for i in ings
                        if i.get("name")
                    ]
                    if parts:
                        return " + ".join(parts)
    except Exception:
        pass

    # 2. Try RxNorm drugs lookup
    try:
        url = f"https://rxnav.nlm.nih.gov/REST/drugs.json?name={urllib.parse.quote(brand_word)}"
        req = urllib.request.Request(url, headers={"User-Agent": "AaradhyaBI/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
            groups = (data.get("drugGroup") or {}).get("conceptGroup") or []
            for g in groups:
                props = g.get("conceptProperties") or []
                if props and props[0].get("name"):
                    return str(props[0]["name"]).strip()
    except Exception:
        pass

    return ""


def save_product_composition(
    con: sqlite3.Connection,
    *,
    snapshot_key: str,
    product_code: str,
    composition: str,
    acting_user_id: int | None = None,
) -> None:
    """Persist composition for a single product in product_catalog_overrides and products."""
    require_permission(con, acting_user_id, "manage_field_visits")
    now = datetime.now().isoformat(timespec="seconds")
    comp = str(composition or "").strip()
    con.execute(
        """INSERT INTO product_catalog_overrides (product_code, composition, updated_at)
           VALUES (?, ?, ?)
           ON CONFLICT(product_code) DO UPDATE SET
               composition = excluded.composition,
               updated_at = excluded.updated_at""",
        (product_code, comp, now),
    )
    con.execute(
        "UPDATE products SET composition = ? WHERE snapshot_key = ? AND code = ?",
        (comp, snapshot_key, product_code),
    )
    con.commit()


def auto_populate_compositions(
    con: sqlite3.Connection,
    snapshot_key: str,
    *,
    use_online: bool = False,
    max_online: int = 40,
    overwrite: bool = False,
    acting_user_id: int | None = None,
) -> dict[str, int]:
    """Resolve and store compositions for all products in the snapshot."""
    require_permission(con, acting_user_id, "manage_field_visits")
    prods = load_product_master(con, snapshot_key)
    if prods.empty:
        return {"total_products": 0, "already_had": 0, "newly_populated": 0, "still_missing": 0}

    now = datetime.now().isoformat(timespec="seconds")
    already_had = 0
    newly_populated = 0
    still_missing = 0
    online_calls = 0

    for _, row in prods.iterrows():
        pcode = str(row["code"]).strip()
        pname = str(row.get("product_name") or "").strip()
        tcat = str(row.get("therapeutic_category") or "").strip()
        existing = str(row.get("composition") or "").strip()
        if existing and not overwrite:
            already_had += 1
            continue

        comp = infer_composition_from_name(pname, therapeutic_category=tcat)
        if not comp and use_online and online_calls < max_online:
            online_calls += 1
            comp = lookup_composition_online(pname)

        if comp:
            con.execute(
                """INSERT INTO product_catalog_overrides (product_code, composition, updated_at)
                   VALUES (?, ?, ?)
                   ON CONFLICT(product_code) DO UPDATE SET
                       composition = excluded.composition,
                       updated_at = excluded.updated_at""",
                (pcode, comp, now),
            )
            con.execute(
                "UPDATE products SET composition = ? WHERE snapshot_key = ? AND code = ?",
                (comp, snapshot_key, pcode),
            )
            newly_populated += 1
        else:
            still_missing += 1

    con.commit()
    return {
        "total_products": int(len(prods)),
        "already_had": already_had,
        "newly_populated": newly_populated,
        "still_missing": still_missing,
    }


def export_compositions_excel(products_df: pd.DataFrame) -> bytes:
    """Export all products and their stored compositions to Excel for review/bulk editing."""
    cols = [c for c in ["code", "product_name", "manufacturer", "category", "therapeutic_category", "composition"] if c in products_df.columns]
    out = products_df[cols].copy()
    rename_map = {
        "code": "Product Code",
        "product_name": "Product Name",
        "manufacturer": "Manufacturer",
        "category": "Category",
        "therapeutic_category": "Therapeutic Category",
        "composition": "Composition",
    }
    out = out.rename(columns=rename_map)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        out.to_excel(writer, sheet_name="Product_Compositions", index=False)
    return buf.getvalue()


def import_compositions_file(
    con: sqlite3.Connection,
    file_bytes: bytes,
    filename: str,
    *,
    snapshot_key: str,
    acting_user_id: int | None = None,
) -> dict[str, int]:
    """Bulk import compositions from an uploaded Excel or CSV file (matching by Product Code or Product Name)."""
    import difflib

    require_permission(con, acting_user_id, "manage_field_visits")
    ext = Path(filename).suffix.lower()
    if ext in (".xlsx", ".xls"):
        df = pd.read_excel(io.BytesIO(file_bytes), dtype=str)
    else:
        df = pd.read_csv(io.BytesIO(file_bytes), dtype=str)

    if df.empty:
        return {"updated": 0, "skipped": 0, "unmatched": 0}

    cols_l = {str(c).strip().lower(): c for c in df.columns}
    code_col = next((cols_l[k] for k in ("product code", "product_code", "item code", "item_code", "code") if k in cols_l), None)
    name_col = next(
        (
            cols_l[k]
            for k in (
                "product name", "product_name", "item name", "item_name", "items", "item", "product", "name", "medicine"
            )
            if k in cols_l
        ),
        None,
    )
    comp_col = next((cols_l[k] for k in ("composition", "salt", "formula", "generic", "ingredients") if k in cols_l), None)
    if (not code_col and not name_col) or not comp_col:
        raise ValueError("Uploaded file must contain 'Composition' and either 'Product Code' or 'Product Name' columns.")

    def _norm_name(val: str) -> str:
        return re.sub(r"[^A-Z0-9]+", " ", str(val or "").upper()).strip()

    pm = load_product_master(con, snapshot_key)
    name_to_codes: dict[str, list[str]] = {}
    if not pm.empty:
        for pc, pn in zip(pm["code"].astype(str), pm["product_name"].astype(str)):
            nk = _norm_name(pn)
            if nk:
                name_to_codes.setdefault(nk, []).append(pc.strip())
    all_norm_names = list(name_to_codes.keys())

    now = datetime.now().isoformat(timespec="seconds")
    updated = 0
    skipped = 0
    unmatched = 0
    for _, r in df.iterrows():
        pcode = str(r.get(code_col) or "").strip() if code_col else ""
        pname = str(r.get(name_col) or "").strip() if name_col else ""
        comp = str(r.get(comp_col) or "").strip()
        if pcode.lower() == "nan":
            pcode = ""
        if pname.lower() == "nan":
            pname = ""
        if not comp or comp.lower() == "nan" or (not pcode and not pname):
            skipped += 1
            continue

        target_codes: list[str] = []
        if pcode:
            target_codes = [pcode]
        elif pname:
            nk = _norm_name(pname)
            if nk in name_to_codes:
                target_codes = name_to_codes[nk]
            elif all_norm_names:
                close = difflib.get_close_matches(nk, all_norm_names, n=1, cutoff=0.82)
                if close:
                    target_codes = name_to_codes[close[0]]

        if not target_codes:
            unmatched += 1
            continue

        for tc in target_codes:
            con.execute(
                """INSERT INTO product_catalog_overrides (product_code, composition, updated_at)
                   VALUES (?, ?, ?)
                   ON CONFLICT(product_code) DO UPDATE SET
                       composition = excluded.composition,
                       updated_at = excluded.updated_at""",
                (tc, comp, now),
            )
            con.execute(
                "UPDATE products SET composition = ? WHERE snapshot_key = ? AND code = ?",
                (comp, snapshot_key, tc),
            )
            updated += 1

    con.commit()
    return {"updated": updated, "skipped": skipped, "unmatched": unmatched}


def load_composition_wise_item_list(
    con: sqlite3.Connection,
    snapshot_key: str,
    *,
    archive_dir: Path | None = None,
) -> pd.DataFrame:
    """Return composition-wise item list with Company, Pack, MRP, PTR/Sale Rate, Purchase Rate (PRATE), and Stock Qty."""
    from core.sales_calculations import load_product_company_map

    pm = load_product_master(con, snapshot_key)
    if pm.empty:
        return pd.DataFrame(
            columns=[
                "Composition", "Product Code", "Product Name", "Company",
                "Pack", "MRP (INR)", "PTR / Sale Rate (INR)", "Purchase Rate (INR)", "Stock Qty",
            ]
        )

    cat_df = pd.DataFrame()
    try:
        cat_df = pd.read_sql_query(
            """SELECT product_code, packing, mrp, rate_ptr, prate, balance_qty
               FROM product_commercial_catalog
               WHERE snapshot_key = ?""",
            con,
            params=(snapshot_key,),
        )
    except Exception:
        pass

    inv_df = pd.DataFrame()
    try:
        inv_df = pd.read_sql_query(
            """SELECT product_code, closing_qty
               FROM inventory_products
               WHERE snapshot_key = ?""",
            con,
            params=(snapshot_key,),
        )
    except Exception:
        pass

    df = pm[["code", "product_name", "composition", "manufacturer", "pack_size"]].copy()
    df["product_code"] = df["code"].astype(str).str.strip()

    if not cat_df.empty:
        cat_df["product_code"] = cat_df["product_code"].astype(str).str.strip()
        df = df.merge(cat_df.drop_duplicates(subset=["product_code"]), on="product_code", how="left")
    else:
        df["packing"] = ""
        df["mrp"] = 0.0
        df["rate_ptr"] = 0.0
        df["prate"] = 0.0
        df["balance_qty"] = float("nan")

    if not inv_df.empty:
        inv_df["product_code"] = inv_df["product_code"].astype(str).str.strip()
        df = df.merge(inv_df.drop_duplicates(subset=["product_code"]), on="product_code", how="left")
    else:
        df["closing_qty"] = 0.0

    comp_map = load_product_company_map(con, archive_dir=archive_dir)
    companies: list[str] = []
    for pc, mfr in zip(df["product_code"], df["manufacturer"].fillna("").astype(str)):
        c_pair = comp_map.get(pc.upper())
        if c_pair and c_pair[1]:
            companies.append(str(c_pair[1]).strip())
        elif mfr.strip():
            companies.append(mfr.strip())
        else:
            companies.append("Unassigned")

    pack_s = df["packing"].fillna("").astype(str).str.strip()
    pack_fb = df["pack_size"].fillna("").astype(str).str.strip()
    eff_pack = pack_s.where(pack_s != "", pack_fb)

    stock_s = pd.to_numeric(df["balance_qty"], errors="coerce")
    closing_s = pd.to_numeric(df["closing_qty"], errors="coerce").fillna(0.0)
    eff_stock = stock_s.where(stock_s.notna(), closing_s).round(2)

    out = pd.DataFrame(
        {
            "Composition": df["composition"].fillna("").astype(str).str.strip(),
            "Product Code": df["product_code"],
            "Product Name": df["product_name"].fillna("").astype(str).str.strip(),
            "Company": companies,
            "Pack": eff_pack,
            "MRP (INR)": pd.to_numeric(df["mrp"], errors="coerce").fillna(0.0).round(2),
            "PTR / Sale Rate (INR)": pd.to_numeric(df["rate_ptr"], errors="coerce").fillna(0.0).round(2),
            "Purchase Rate (INR)": pd.to_numeric(df["prate"], errors="coerce").fillna(0.0).round(2),
            "Stock Qty": eff_stock,
        }
    )
    out["_has_comp"] = out["Composition"].ne("").astype(int)
    out = out.sort_values(
        ["_has_comp", "Composition", "PTR / Sale Rate (INR)", "Product Name"],
        ascending=[False, True, True, True],
    ).drop(columns=["_has_comp"]).reset_index(drop=True)
    return out


def export_composition_items_excel(df: pd.DataFrame, *, title_label: str = "All Compositions") -> bytes:
    """Export composition-wise item list (with MRP, Company, and Rates) to Excel."""
    from exports.customer_profile_export import build_customer_profile_excel

    bundle = {
        "header_title": "AARADHYA PHARMACEUTICALS - COMPOSITION-WISE ITEM LIST",
        "title": f"Composition-wise Item List ({title_label})",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "summary_metrics": {
            "Total Items": str(len(df)),
            "Distinct Compositions": str(int(df[df["Composition"].astype(str).str.strip() != ""]["Composition"].nunique())) if not df.empty else "0",
            "Distinct Companies": str(int(df["Company"].nunique())) if not df.empty else "0",
        },
        "tables": {"Composition-wise Items": df},
    }
    return build_customer_profile_excel(bundle)


def export_composition_items_pdf(df: pd.DataFrame, *, title_label: str = "All Compositions") -> bytes:
    """Export composition-wise item list (with MRP, Company, and Rates) to PDF."""
    from exports.customer_profile_export import build_customer_profile_pdf

    bundle = {
        "header_title": "AARADHYA PHARMACEUTICALS - COMPOSITION-WISE ITEM LIST",
        "title": f"Composition-wise Item List ({title_label})",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "summary_metrics": {
            "Total Items": str(len(df)),
            "Distinct Compositions": str(int(df[df["Composition"].astype(str).str.strip() != ""]["Composition"].nunique())) if not df.empty else "0",
            "Distinct Companies": str(int(df["Company"].nunique())) if not df.empty else "0",
        },
        "tables": {"Composition-wise Items": df},
    }
    return build_customer_profile_pdf(bundle)


def _fmt_inr_cell(val: Any) -> str:
    try:
        v = float(val)
        return f"₹{v:,.2f}" if v > 0 else "—"
    except Exception:
        return "—"


_PACK_SUFFIX_RE = re.compile(
    r"\(\s*\d+\s*(?:['’]?\s*S|TABS?|TABLETS?|CAPS?|CAPSULES?|ML|GM|G)\s*\)|\b\d+\s*['’]?\s*S\b",
    re.I,
)
_STRENGTH_UNIT_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:MG|MCG|UG|GM|G|ML|L|%|IU|MIU|BILLION|MILLION|LAKH|W/W|W/V|V/V)(?:\s*/\s*\d*\s*(?:ML|GM|G|TAB|CAP))?\b",
    re.I,
)
_NOISE_WORDS_RE = re.compile(
    r"\b(?:IP|BP|USP|SR|ER|CR|DR|MR|XR|HCL|HYDROCHLORIDE|DIHYDROCHLORIDE|HYDROBROMIDE|HBR|"
    r"MALEATE|SULPHATE|SULFATE|TARTRATE|FUMARATE|SUCCINATE|BESYLATE|MESYLATE|"
    r"SODIUM|POTASSIUM|CARBONATE|ELEMENTAL|AQUEOUS|EQ\s*TO)\b",
    re.I,
)

_ING_SYNONYMS: dict[str, str] = {
    "CHOLECALCIFEROL": "Vitamin D3",
    "CALCITRIOL": "Vitamin D3",
    "VITAMIN D3": "Vitamin D3",
    "NICOTINAMIDE": "Niacinamide",
    "NIACINAMIDE": "Niacinamide",
    "MECOBALAMIN": "Methylcobalamin",
    "METHYLCOBALAMIN": "Methylcobalamin",
    "L METHYL FOLATE": "L-Methylfolate",
    "L METHYLFOLATE": "L-Methylfolate",
    "LMETHYLFOLATE": "L-Methylfolate",
    "D PANTHENOL": "D-Panthenol",
    "DPANTHENOL": "D-Panthenol",
    "VITAMIN K2 7": "Vitamin K2-7",
    "VITAMIN K27": "Vitamin K2-7",
    "AMOXYCILLIN": "Amoxicillin",
}


def canonical_composition_key(composition: str) -> str:
    """Normalize a composition string into an order-independent, salt/strength/pack-normalized canonical key."""
    raw = str(composition or "").strip()
    if not raw:
        return ""
    # Strip trailing/embedded pack notations like (10S), (10'S), (2ML), (10TAB)
    cleaned = _PACK_SUFFIX_RE.sub(" ", raw)
    parts = re.split(r"\s*(?:\+|/|&|,|\band\b)\s*", cleaned, flags=re.I)
    ing_set: set[str] = set()
    for part in parts:
        p = _STRENGTH_UNIT_RE.sub(" ", part)
        p = _NOISE_WORDS_RE.sub(" ", p)
        p = re.sub(r"[()\[\]{}]", " ", p)
        p = re.sub(r"[^A-Za-z0-9\s\-]", " ", p)
        p = re.sub(r"\s+", " ", p).strip()
        if not p:
            continue
        p_lookup = re.sub(r"[-]+", " ", p).upper().strip()
        p_lookup = re.sub(r"\s+", " ", p_lookup)
        canon_ing = _ING_SYNONYMS.get(p_lookup, p.title())
        ing_set.add(canon_ing)
    if not ing_set:
        return raw.strip()
    return " + ".join(sorted(ing_set))


def build_composition_brand_comparison_table(
    comp_items_df: pd.DataFrame,
    *,
    max_brands: int = 4,
    rate_col: str = "PTR / Sale Rate (INR)",
) -> pd.DataFrame:
    """Pivot composition-wise items into 1 row per canonical composition with Brand 1..N (Brand, MRP, Rate) and Best Price."""
    cols = ["S.No.", "Composition & Strength"]
    for i in range(1, max_brands + 1):
        cols.extend([f"Brand {i}", f"Brand {i} MRP", f"Brand {i} Rate"])
    cols.append("Best Price / Lowest Rate")

    if comp_items_df is None or comp_items_df.empty:
        return pd.DataFrame(columns=cols)

    df = comp_items_df[comp_items_df["Composition"].fillna("").astype(str).str.strip() != ""].copy()
    if df.empty:
        return pd.DataFrame(columns=cols)

    df["_canon_comp"] = df["Composition"].map(canonical_composition_key)
    df = df[df["_canon_comp"] != ""].copy()
    if df.empty:
        return pd.DataFrame(columns=cols)

    rows: list[dict[str, Any]] = []
    sno = 1
    for canon_comp, grp in df.groupby("_canon_comp", sort=True):
        g = grp.copy()
        g["_rate_num"] = pd.to_numeric(g[rate_col], errors="coerce").fillna(0.0)
        g["_mrp_num"] = pd.to_numeric(g["MRP (INR)"], errors="coerce").fillna(0.0)
        g["_pos_rate"] = (g["_rate_num"] > 0).astype(int)
        # Put items with valid positive rate first (sorted by lowest rate), or alphabetical
        g = g.sort_values(["_pos_rate", "_rate_num", "Product Name"], ascending=[False, True, True]).reset_index(drop=True)

        packs = [str(p).strip() for p in g["Pack"].dropna().tolist() if str(p).strip()]
        pack_note = f"\n({packs[0]})" if packs else ""

        row_dict: dict[str, Any] = {
            "S.No.": sno,
            "Composition & Strength": f"{canon_comp}{pack_note}",
        }
        best_rate = None
        best_brand = ""

        for i in range(1, max_brands + 1):
            if i - 1 < len(g):
                item = g.iloc[i - 1]
                pname = str(item["Product Name"]).strip()
                cname = str(item["Company"]).strip()
                brand_label = f"{pname}\n({cname})" if cname and cname != "Unassigned" else pname
                mrp_val = float(item["_mrp_num"])
                rate_val = float(item["_rate_num"])
                row_dict[f"Brand {i}"] = brand_label
                row_dict[f"Brand {i} MRP"] = _fmt_inr_cell(mrp_val)
                row_dict[f"Brand {i} Rate"] = _fmt_inr_cell(rate_val)
                if rate_val > 0 and (best_rate is None or rate_val < best_rate):
                    best_rate = rate_val
                    best_brand = pname
            else:
                row_dict[f"Brand {i}"] = "—"
                row_dict[f"Brand {i} MRP"] = "—"
                row_dict[f"Brand {i} Rate"] = "—"

        row_dict["Best Price / Lowest Rate"] = (
            f"₹{best_rate:,.2f}\n({best_brand})" if best_rate is not None else "—"
        )
        rows.append(row_dict)
        sno += 1

    return pd.DataFrame(rows, columns=cols)


def export_composition_brand_comparison_excel(
    pivoted_df: pd.DataFrame,
    *,
    max_brands: int = 4,
    rate_label: str = "Trade Rate (PTR)",
) -> bytes:
    """Export the 2-tier grouped Composition-wise Brand Comparison Table to styled Excel."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Brand Comparison"

    total_cols = 2 + max_brands * 3 + 1
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=total_cols)
    ws.cell(1, 1, f"COMPOSITION-WISE BRAND COMPARISON TABLE ({rate_label})").font = Font(bold=True, size=14, color="FFFFFF")
    ws.cell(1, 1).fill = PatternFill("solid", fgColor="1E3A8A")
    ws.cell(1, 1).alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 28

    thin = Side(style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    group_colors = ["1E3A8A", "0F766E", "475569", "64748B", "3B82F6", "0D9488"]
    # Row 2: Top grouped headers, Row 3: Sub-headers
    ws.cell(2, 1, "S.No.")
    ws.cell(3, 1, "—")
    ws.cell(2, 2, "Composition & Strength")
    ws.cell(3, 2, "Active Ingredient (Pack Size)")

    for idx in range(2):
        for r_i in (2, 3):
            c = ws.cell(r_i, idx + 1)
            c.font = Font(bold=True, color="FFFFFF", size=10)
            c.fill = PatternFill("solid", fgColor="1E3A8A")
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            c.border = border

    col_ptr = 3
    for b_idx in range(1, max_brands + 1):
        fg = group_colors[(b_idx - 1) % len(group_colors)]
        lbl = f"BRAND {b_idx} ({'Primary' if b_idx == 1 else 'Alternative'})"
        ws.merge_cells(start_row=2, start_column=col_ptr, end_row=2, end_column=col_ptr + 2)
        top_c = ws.cell(2, col_ptr, lbl)
        top_c.font = Font(bold=True, color="FFFFFF", size=10)
        top_c.fill = PatternFill("solid", fgColor=fg)
        top_c.alignment = Alignment(horizontal="center", vertical="center")
        for offset, sub_lbl in enumerate(("Brand", "MRP", "Rate")):
            sc = ws.cell(3, col_ptr + offset, sub_lbl)
            sc.font = Font(bold=True, color="FFFFFF", size=9)
            sc.fill = PatternFill("solid", fgColor=fg)
            sc.alignment = Alignment(horizontal="center", vertical="center")
            sc.border = border
            ws.cell(2, col_ptr + offset).border = border
        col_ptr += 3

    # Best Price column
    bc2 = ws.cell(2, col_ptr, "Best Price / Lowest Rate")
    bc3 = ws.cell(3, col_ptr, "Lowest Rate (Brand)")
    for bc in (bc2, bc3):
        bc.font = Font(bold=True, color="FFFFFF", size=10)
        bc.fill = PatternFill("solid", fgColor="0F766E")
        bc.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        bc.border = border

    ws.row_dimensions[2].height = 24
    ws.row_dimensions[3].height = 22

    # Data rows
    for r_offset, (_, row) in enumerate(pivoted_df.iterrows(), start=4):
        ws.row_dimensions[r_offset].height = 34
        for c_idx, col_name in enumerate(pivoted_df.columns, start=1):
            val = str(row[col_name])
            cell = ws.cell(r_offset, c_idx, val)
            cell.border = border
            cell.alignment = Alignment(
                horizontal="center" if (c_idx == 1 or "MRP" in col_name or "Rate" in col_name or "Best" in col_name) else "left",
                vertical="center",
                wrap_text=True,
            )
            if c_idx == total_cols:
                cell.fill = PatternFill("solid", fgColor="DCFCE7")
                cell.font = Font(bold=True, color="14532D", size=10)
            elif r_offset % 2 == 1:
                cell.fill = PatternFill("solid", fgColor="F8FAFC")

    ws.column_dimensions["A"].width = 7
    ws.column_dimensions["B"].width = 30
    col_ptr = 3
    for _ in range(max_brands):
        ws.column_dimensions[get_column_letter(col_ptr)].width = 22
        ws.column_dimensions[get_column_letter(col_ptr + 1)].width = 11
        ws.column_dimensions[get_column_letter(col_ptr + 2)].width = 11
        col_ptr += 3
    ws.column_dimensions[get_column_letter(col_ptr)].width = 22

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_composition_brand_comparison_pdf(
    pivoted_df: pd.DataFrame,
    *,
    max_brands: int = 4,
    rate_label: str = "Trade Rate (PTR)",
) -> bytes:
    """Export the 2-tier grouped Composition-wise Brand Comparison Table to Landscape A4 PDF."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        leftMargin=18,
        rightMargin=18,
        topMargin=18,
        bottomMargin=18,
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "CompTitle",
        parent=styles["Heading1"],
        fontSize=13,
        leading=16,
        textColor=colors.HexColor("#1E3A8A"),
        alignment=1,
    )
    sub_style = ParagraphStyle(
        "CompSub",
        parent=styles["Normal"],
        fontSize=8.5,
        leading=11,
        textColor=colors.HexColor("#475569"),
        alignment=1,
    )
    cell_style = ParagraphStyle("CompCell", parent=styles["Normal"], fontSize=7, leading=8.5)
    hdr_style = ParagraphStyle("CompHdr", parent=styles["Normal"], fontSize=7.2, leading=9, textColor=colors.white, alignment=1)

    elements: list[Any] = [
        Paragraph("COMPOSITION-WISE BRAND COMPARISON TABLE", title_style),
        Paragraph(f"Side-by-Side Brand Comparison per Composition in a Single Row (MRP vs {rate_label})", sub_style),
        Spacer(1, 8),
    ]

    row1 = [Paragraph("<b>S.No.</b>", hdr_style), Paragraph("<b>Composition &amp; Strength</b>", hdr_style)]
    row2 = [Paragraph("—", hdr_style), Paragraph("Active Ingredient (Pack)", hdr_style)]
    for b_idx in range(1, max_brands + 1):
        lbl = f"<b>BRAND {b_idx}</b><br/>({'Primary' if b_idx == 1 else 'Alternative'})"
        row1.extend([Paragraph(lbl, hdr_style), "", ""])
        row2.extend([
            Paragraph("<b>Brand</b>", hdr_style),
            Paragraph("<b>MRP</b>", hdr_style),
            Paragraph("<b>Rate</b>", hdr_style),
        ])
    row1.append(Paragraph("<b>Best Price /<br/>Lowest Rate</b>", hdr_style))
    row2.append(Paragraph("Lowest Rate<br/>(Brand)", hdr_style))

    table_data = [row1, row2]
    for _, r in pivoted_df.iterrows():
        trow = [
            Paragraph(f"<b>{r['S.No.']}</b>", cell_style),
            Paragraph(str(r["Composition & Strength"]).replace("&", "&amp;").replace("\n", "<br/>"), cell_style),
        ]
        for b_idx in range(1, max_brands + 1):
            b_txt = str(r[f"Brand {b_idx}"]).replace("&", "&amp;").replace("\n", "<br/>")
            m_txt = str(r[f"Brand {b_idx} MRP"]).replace("₹", "Rs.")
            r_txt = str(r[f"Brand {b_idx} Rate"]).replace("₹", "Rs.")
            trow.extend([
                Paragraph(b_txt, cell_style),
                Paragraph(m_txt, cell_style),
                Paragraph(f"<b>{r_txt}</b>", cell_style),
            ])
        best_txt = str(r["Best Price / Lowest Rate"]).replace("&", "&amp;").replace("₹", "Rs.").replace("\n", "<br/>")
        trow.append(Paragraph(f"<b>{best_txt}</b>", cell_style))
        table_data.append(trow)

    # Fit within ~805pt landscape A4 width
    col_widths = [24, 118]
    brand_w = (805 - 24 - 118 - 82) / max_brands
    for _ in range(max_brands):
        col_widths.extend([brand_w * 0.50, brand_w * 0.25, brand_w * 0.25])
    col_widths.append(82)

    tbl = Table(table_data, colWidths=col_widths, repeatRows=2)
    style_cmds: list[Any] = [
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("BACKGROUND", (0, 0), (1, 1), colors.HexColor("#1E3A8A")),
        ("BACKGROUND", (-1, 0), (-1, 1), colors.HexColor("#0F766E")),
        ("BACKGROUND", (-1, 2), (-1, -1), colors.HexColor("#DCFCE7")),
        ("ROWBACKGROUNDS", (0, 2), (-2, -1), [colors.white, colors.HexColor("#F8FAFC")]),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
    ]
    group_hex = ["#1D4ED8", "#0F766E", "#475569", "#64748B"]
    c_ptr = 2
    for b_idx in range(max_brands):
        style_cmds.append(("SPAN", (c_ptr, 0), (c_ptr + 2, 0)))
        style_cmds.append(("BACKGROUND", (c_ptr, 0), (c_ptr + 2, 1), colors.HexColor(group_hex[b_idx % len(group_hex)])))
        c_ptr += 3

    tbl.setStyle(TableStyle(style_cmds))
    elements.append(tbl)
    doc.build(elements)
    return buf.getvalue()
