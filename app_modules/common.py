"""Shared Streamlit helpers for database caching and CSV download buttons."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from core.database import init_db
from exports.csv_export import dataframe_to_csv_bytes


@st.cache_resource
def get_db_connection(db_path: str, data_dir: str, archive_dir: str, backup_dir: str):
    """Return a cached SQLite connection initialized and migrated for the given paths."""
    return init_db(db_path, data_dir, archive_dir, backup_dir)


def csv_download(df: pd.DataFrame, name: str, label: str) -> None:
    """Render a Streamlit CSV download button with UTF-8 BOM encoding."""
    st.download_button(
        label,
        dataframe_to_csv_bytes(df),
        file_name=name,
        mime="text/csv",
    )
