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
