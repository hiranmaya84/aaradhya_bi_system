"""Marg ERP9 ZIP extraction, structural validation, and import validation report."""

from __future__ import annotations

import hashlib
import io
import tempfile
import zipfile
from pathlib import Path

import pandas as pd

from core.formatting import format_inr
from core.marg_parser import EXCLUDED, REQUIRED


def validate_zip_bytes(file_bytes: bytes) -> tuple[bool, str, list[str]]:
    """Verify ZIP integrity and return (is_valid, sha256, present_csv_names)."""
    digest = hashlib.sha256(file_bytes).hexdigest()
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            bad_member = zf.testzip()
            if bad_member is not None:
                raise ValueError(f"Corrupt archive entry detected: {bad_member}")
            present = [Path(n).name.lower() for n in zf.namelist() if n.lower().endswith(".csv")]
            return True, digest, present
    except zipfile.BadZipFile as exc:
        raise ValueError(f"Invalid ZIP archive: {exc}") from exc


def extract_required_csvs_to_tempdir(
    file_bytes: bytes, required_files: list[str] | None = None
) -> tuple[dict[str, pd.DataFrame], list[str], list[str]]:
    """
    Extract required CSV files into a temporary directory and read them as DataFrames.
    Returns (tables_dict, present_csv_names, missing_csv_names).
    """
    targets = required_files or REQUIRED
    tables: dict[str, pd.DataFrame] = {}

    with tempfile.TemporaryDirectory(prefix="aaradhya_import_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            all_names = zf.namelist()
            present = [Path(n).name.lower() for n in all_names if n.lower().endswith(".csv")]
            missing = [req for req in targets if req not in present]
            if missing:
                raise ValueError("Missing required CSV tables: " + ", ".join(missing))

            for req in targets:
                matches = [
                    n
                    for n in all_names
                    if n.lower().endswith("/" + req.lower()) or n.lower() == req.lower()
                ]
                if not matches:
                    raise ValueError(f"Missing required CSV table: {req}")
                raw = zf.read(matches[0])
                extracted_path = tmp_root / req
                extracted_path.write_bytes(raw)
                df = None
                for enc in ("utf-8-sig", "cp1252", "latin1"):
                    try:
                        df = pd.read_csv(
                            extracted_path, encoding=enc, low_memory=False, dtype=str
                        )
                        break
                    except UnicodeDecodeError:
                        continue
                if df is None:
                    df = pd.read_csv(
                        extracted_path, encoding="latin1", low_memory=False, dtype=str
                    )
                df.columns = [str(c).strip().upper() for c in df.columns]
                tables[req] = df

    return tables, present, []


def build_validation_report(
    *,
    zip_valid: bool,
    present_tables: list[str],
    missing_tables: list[str],
    sales_invoice_count: int,
    duplicate_invoice_keys: int,
    invalid_dates: int,
    unmatched_customers: int,
    unmatched_products: int,
    missing_customer_names: int,
    missing_product_names: int,
    sales_amount: float,
    excluded_akyk_records: int,
) -> list[dict[str, str]]:
    """Build the standardized Module 1B import validation report rows."""
    req_status = (
        f"Present ({len(REQUIRED)}/{len(REQUIRED)}; {len(present_tables)} CSVs in ZIP)"
        if not missing_tables
        else "Missing: " + ", ".join(missing_tables)
    )
    excluded_label = ", ".join(sorted(EXCLUDED))
    return [
        {"Validation": "ZIP integrity", "Result": "Pass" if zip_valid else "Fail"},
        {"Validation": "Required CSV files", "Result": req_status},
        {"Validation": "Sales invoice count", "Result": f"{sales_invoice_count:,}"},
        {"Validation": "Duplicate invoice keys", "Result": f"{duplicate_invoice_keys:,}"},
        {"Validation": "Invalid dates", "Result": f"{invalid_dates:,}"},
        {"Validation": "Unmatched customers", "Result": f"{unmatched_customers:,}"},
        {"Validation": "Unmatched products", "Result": f"{unmatched_products:,}"},
        {"Validation": "Missing customer names", "Result": f"{missing_customer_names:,}"},
        {"Validation": "Missing product names", "Result": f"{missing_product_names:,}"},
        {"Validation": "Sales amount", "Result": format_inr(sales_amount)},
        {
            "Validation": f"Excluded customer {excluded_label}",
            "Result": f"Confirmed excluded ({excluded_akyk_records:,} TYPE S rows removed)",
        },
    ]
