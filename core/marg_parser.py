"""Marg ERP9 ZIP/CSV parsing, field normalization, and date helpers."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pandas as pd

EXCLUDED = {"AKYK"}
METHOD_VERSION = "1.0.0"
REQUIRED = ["mdis.csv", "dis.csv", "order.csv", "pro.csv"]


def read_csv_from_zip(z: zipfile.ZipFile, filename: str) -> pd.DataFrame | None:
    """Read a CSV table from a Marg export ZIP trying common encodings."""
    names = [
        n
        for n in z.namelist()
        if n.lower().endswith("/" + filename.lower()) or n.lower() == filename.lower()
    ]
    if not names:
        return None
    raw = z.read(names[0])
    for enc in ("utf-8-sig", "cp1252", "latin1"):
        try:
            return pd.read_csv(io.BytesIO(raw), encoding=enc, low_memory=False, dtype=str)
        except UnicodeDecodeError:
            continue
    return pd.read_csv(io.BytesIO(raw), encoding="latin1", low_memory=False, dtype=str)


def num(s: pd.Series) -> pd.Series:
    """Coerce currency/comma-formatted string Series to float, filling invalid values with 0."""
    return pd.to_numeric(
        s.fillna("")
        .astype(str)
        .str.replace(",", "", regex=False)
        .str.replace("₹", "", regex=False)
        .str.strip(),
        errors="coerce",
    ).fillna(0)


def norm(s: pd.Series) -> pd.Series:
    """Strip whitespace and normalize null-like string representations to empty string."""
    return (
        s.fillna("")
        .astype(str)
        .str.strip()
        .replace({"nan": "", "None": "", "NaN": "", "<NA>": ""})
    )


def parse_dates(s: pd.Series) -> pd.Series:
    """Parse day-first Marg ERP9 date strings into pandas timestamps."""
    return pd.to_datetime(s, dayfirst=True, errors="coerce")


def complete_month_cutoff(cutoff_str: str) -> str:
    """Return the latest complete YYYY-MM month on or before cutoff_str."""
    cutoff = pd.Timestamp(cutoff_str)
    end_period = (
        (cutoff.to_period("M") - 1)
        if cutoff.day < cutoff.days_in_month
        else cutoff.to_period("M")
    )
    return str(end_period)
