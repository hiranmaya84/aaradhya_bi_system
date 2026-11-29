"""Version-controlled Marg ERP9 table/column schema mapping and ZIP discovery."""

from __future__ import annotations

import copy
import io
import zipfile
from typing import Any

import pandas as pd

SCHEMA_MAPPING_VERSION = "1.9.0"

MARG_TABLE_SPECS: dict[str, dict[str, Any]] = {
    "pro": {
        "filename": "pro.csv",
        "module": "Product & Inventory Master",
        "requirement": "required",
        "columns": {
            "product_code": "CODE",
            "product_name": "PRODUCT",
            "packing": "PACKING",
            "unit": "UNIT",
            "pack": "PACK",
            "unit2": "UNIT2",
            "opening_qty": "OPENING",
            "closing_qty": "BALANCE",
            "free_opening": "FREEOPE",
            "free_closing": "FREEBAL",
            "last_purchase_rate": "LPRATE",
            "purchase_rate": "PRATE",
            "rate_a": "RATEA",
            "mrp": "MRP",
            "closing_value": "CLSVAL",
            "opening_value": "OPEVAL",
        },
    },
    "mdis": {
        "filename": "mdis.csv",
        "module": "Invoice / Voucher Header",
        "requirement": "required",
        "columns": {
            "type": "TYPE",
            "invoice_number": "VCN",
            "invoice_date": "DATE",
            "customer_code": "CODEP",
            "voucher": "VOUCHER",
            "validated_amount": "FINAL",
            "mr": "MR",
            "asm": "ASM",
            "rsm": "RSM",
            "dsm": "DSM",
            "route": "ROUT",
            "area": "AREA",
        },
    },
    "dis": {
        "filename": "dis.csv",
        "module": "Invoice Line Detail",
        "requirement": "required",
        "columns": {
            "customer_code": "CODEP",
            "invoice_number": "VCN",
            "invoice_date": "DATE",
            "voucher": "VOUCHER",
            "product_code": "CODE",
            "qty": "QTY",
            "free": "FREE",
            "batch": "BATCH",
            "expiry": "EXP",
            "rate": "RATE",
            "mrp": "MRP",
            "line_amount_unreconciled": "AMMMOUNT",
            "mr": "MR",
            "asm": "ASM",
            "rsm": "RSM",
            "dsm": "DSM",
        },
    },
    "order": {
        "filename": "order.csv",
        "module": "Customer & Account Master",
        "requirement": "required",
        "columns": {
            "account_code": "ORDNO",
            "account_name": "PARNAM",
            "account_group": "SCODE",
            "city": "CITY",
            "area": "AREA",
            "route": "ROUT",
            "opening": "OPNING",
            "debit": "DEBIT",
            "credit": "CREDIT",
            "balance": "BALANCE",
            "credit_limit": "LIMIT",
            "dsm": "DSM",
            "mr": "MR",
            "asm": "ASM",
            "rsm": "RSM",
        },
    },
    "probat": {
        "filename": "probat.csv",
        "module": "Batch Stock & Expiry",
        "requirement": "optional",
        "columns": {
            "product_code": "CODE",
            "product_name": "PRODUCT",
            "unit": "UNIT",
            "unit2": "UNIT2",
            "pack": "PACK",
            "opening_qty": "OPENING",
            "closing_qty": "BALANCE",
            "free_opening": "FREEOPE",
            "free_closing": "FREEBAL",
            "batch_number": "BATCHNO",
            "mfg_date": "MFD",
            "expiry_date": "EXP",
            "supplier_code": "SUPCODE",
            "supplier_date": "SUPDAT",
            "purchase_rate": "PRATE",
            "last_purchase_rate": "LPRATE",
            "mrp": "MRP",
        },
    },
    "acgroup": {
        "filename": "acgroup.csv",
        "module": "Account Group Master",
        "requirement": "optional",
        "columns": {"group_code": "ORDNO", "group_name": "PARNAM", "parent_group": "GROUP"},
    },
    "pendings": {
        "filename": "pendings.csv",
        "module": "Bill-Wise Pending Outstanding",
        "requirement": "optional",
        "columns": {
            "account_code": "ORD",
            "bill_date": "DDATE",
            "invoice_number": "VCN",
            "invtype": "INVTYPE",
            "voucher": "VOUCHER",
            "due_date": "DUEDATE",
            "original_amount": "FINAL",
            "balance": "BALANCE",
        },
    },
    "pend": {
        "filename": "pend.csv",
        "module": "Receipt & Adjustment Reference",
        "requirement": "optional",
        "columns": {
            "account_code": "ORD",
            "bill_date": "DDATE",
            "invoice_number": "VCN",
            "amount": "FINAL",
            "voucher": "VOUCHER",
            "adj_voucher": "ADJVOUCHER",
            "type": "TYPE",
            "advance": "ADVANCE",
        },
    },
    "gledger": {
        "filename": "gledger.csv",
        "module": "General Ledger",
        "requirement": "optional",
        "columns": {
            "account_code": "CODE",
            "voucher": "VOUCHER",
            "date": "DATE",
            "book": "BOOK",
            "type": "TYPE",
            "debit": "DEBIT",
            "credit": "CREDIT",
        },
    },
    "subdis": {
        "filename": "subdis.csv",
        "module": "Detailed Sub-Transaction Log",
        "requirement": "optional",
        "columns": {
            "customer_code": "CODEP",
            "voucher": "VOUCHER",
            "type": "TYPE",
            "book": "BOOK",
            "mr": "MR",
            "dsm": "DSM",
            "area": "AREA",
            "route": "ROUT",
        },
    },
}


def load_schema_mapping(cfg: dict | None = None) -> dict[str, dict[str, Any]]:
    """Return effective Marg schema mapping merged with any config.yaml overrides."""
    mapping = copy.deepcopy(MARG_TABLE_SPECS)
    overrides = (cfg or {}).get("marg_schema", {}).get("tables", {})
    if isinstance(overrides, dict):
        for tbl_key, tbl_override in overrides.items():
            if tbl_key in mapping and isinstance(tbl_override, dict):
                if "columns" in tbl_override and isinstance(tbl_override["columns"], dict):
                    mapping[tbl_key]["columns"].update(tbl_override["columns"])
                if "requirement" in tbl_override:
                    mapping[tbl_key]["requirement"] = tbl_override["requirement"]
    return mapping


def _find_zip_member(names: list[str], filename: str) -> str | None:
    target = filename.lower()
    for n in names:
        base = n.rsplit("/", 1)[-1].lower()
        if base == target:
            return n
    return None


def _read_csv_safe(zf: zipfile.ZipFile, member_name: str) -> pd.DataFrame:
    raw = zf.read(member_name)
    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            return pd.read_csv(io.BytesIO(raw), encoding=enc, low_memory=False)
        except Exception:
            continue
    raise ValueError(f"Unable to decode CSV '{member_name}' cleanly.")


def discover_marg_zip_schema(
    zip_bytes: bytes,
    *,
    cfg: dict | None = None,
) -> dict[str, Any]:
    """
    Inspect a Marg ERP9 export ZIP without modifying it, returning table inventory,
    column validation coverage, transaction TYPE counts, unit inventory, and module readiness.
    """
    mapping = load_schema_mapping(cfg)
    try:
        zf_ctx = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise ValueError("Uploaded file is not a valid Marg export ZIP archive.") from exc

    with zf_ctx as zf:
        bad = zf.testzip()
        if bad is not None:
            raise ValueError(f"Corrupted ZIP archive entry detected: {bad}")

        members = [i.filename for i in zf.infolist() if not i.is_dir()]
        inventory_rows: list[dict[str, Any]] = []
        tables: dict[str, pd.DataFrame] = {}
        missing_required: list[str] = []
        missing_optional: list[str] = []

        for key, spec in mapping.items():
            fname = str(spec["filename"])
            req = str(spec["requirement"])
            matched = _find_zip_member(members, fname)
            if matched is None:
                if req == "required":
                    missing_required.append(fname)
                else:
                    missing_optional.append(fname)
                inventory_rows.append(
                    {
                        "table_key": key,
                        "filename": fname,
                        "module": spec["module"],
                        "requirement": req,
                        "present": False,
                        "row_count": 0,
                        "detected_columns": 0,
                        "expected_mapped_cols": len(spec["columns"]),
                        "missing_mapped_cols": ", ".join(spec["columns"].values()),
                    }
                )
                continue

            df = _read_csv_safe(zf, matched)
            tables[key] = df
            actual_cols = {str(c).strip() for c in df.columns}
            expected_cols = [str(v) for v in spec["columns"].values()]
            missing_cols = [c for c in expected_cols if c not in actual_cols]
            inventory_rows.append(
                {
                    "table_key": key,
                    "filename": fname,
                    "module": spec["module"],
                    "requirement": req,
                    "present": True,
                    "row_count": int(len(df)),
                    "detected_columns": int(len(df.columns)),
                    "expected_mapped_cols": len(expected_cols),
                    "missing_mapped_cols": ", ".join(missing_cols),
                }
            )

    mdis_types: dict[str, int] = {}
    if "mdis" in tables and "TYPE" in tables["mdis"].columns:
        vc = tables["mdis"]["TYPE"].fillna("<BLANK>").astype(str).str.strip().value_counts()
        mdis_types = {str(k): int(v) for k, v in vc.items()}

    pro_units: dict[str, int] = {}
    if "pro" in tables and "UNIT" in tables["pro"].columns:
        vc = tables["pro"]["UNIT"].fillna("<BLANK>").astype(str).str.strip().value_counts()
        pro_units = {str(k): int(v) for k, v in vc.head(20).items()}

    module_readiness = {
        "Sales & Customer BI": "pro" in tables and "dis" in tables and "mdis" in tables and "order" in tables,
        "Inventory & Batch Expiry": "pro" in tables and "probat" in tables and len(tables["probat"]) > 0,
        "Accounting Reconciliation": all(t in tables for t in ("acgroup", "order", "gledger", "pendings")),
        "Salesman Attribution": "mdis" in tables and any(
            c in tables["mdis"].columns for c in ("MR", "ASM", "RSM", "DSM")
        ),
    }

    return {
        "schema_mapping_version": SCHEMA_MAPPING_VERSION,
        "csv_files_in_zip": sorted(
            m.rsplit("/", 1)[-1] for m in members if m.lower().endswith(".csv")
        ),
        "inventory": pd.DataFrame(inventory_rows),
        "tables": tables,
        "missing_required": missing_required,
        "missing_optional": missing_optional,
        "mdis_types": mdis_types,
        "pro_units": pro_units,
        "module_readiness": module_readiness,
    }
