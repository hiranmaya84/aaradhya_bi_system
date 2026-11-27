"""Multi-sheet OpenPyXL Excel report exporter."""

from __future__ import annotations

import io
import re

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill


def _safe_sheet_name(name: str) -> str:
    cleaned = re.sub(r"[\[\]:*?/\\]", " ", name).strip()
    return (cleaned or "Sheet")[:31]


def build_report_excel_bytes(bundle: dict) -> bytes:
    """Export a report bundle (summary KPIs + DataFrame tables + disclaimers) to XLSX bytes."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"

    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")

    ws.append(["Aaradhya Pharmaceuticals — Management Report", bundle["title"]])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append(["Generated at", bundle["generated_at"]])
    ws.append([])
    ws.append(["Metric", "Value"])
    for cell in (ws["A4"], ws["B4"]):
        cell.fill = header_fill
        cell.font = header_font

    for k, v in bundle["summary_metrics"].items():
        ws.append([str(k), str(v)])

    ws.append([])
    ws.append(["Safeguards & Disclaimers"])
    ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
    for note in bundle.get("disclaimers", []):
        ws.append([note])

    ws.column_dimensions["A"].width = 36
    ws.column_dimensions["B"].width = 48

    used_names = {"Summary"}
    for tname, df in bundle.get("tables", {}).items():
        base = _safe_sheet_name(tname)
        sname = base
        idx = 2
        while sname in used_names:
            sname = f"{base[:28]}_{idx}"
            idx += 1
        used_names.add(sname)

        tws = wb.create_sheet(title=sname)
        if df is None or df.empty:
            tws.append(["No records available for this section."])
            continue

        cols = [str(c) for c in df.columns]
        tws.append(cols)
        for col_idx in range(1, len(cols) + 1):
            c = tws.cell(row=1, column=col_idx)
            c.fill = header_fill
            c.font = header_font

        for _, row in df.iterrows():
            vals = []
            for v in row.tolist():
                if pd.isna(v):
                    vals.append("")
                elif isinstance(v, pd.Timestamp):
                    vals.append(v.strftime("%Y-%m-%d"))
                else:
                    vals.append(v)
            tws.append(vals)

        for col_idx, col_name in enumerate(cols, start=1):
            col_letter = tws.cell(row=1, column=col_idx).column_letter
            tws.column_dimensions[col_letter].width = min(max(len(col_name) + 4, 14), 38)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
