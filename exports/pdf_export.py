"""ReportLab PDF management report exporter."""

from __future__ import annotations

import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _ascii_safe(text: object) -> str:
    """Replace ₹ with Rs. for standard Helvetica ReportLab built-in PDF fonts."""
    s = str(text if text is not None else "")
    return s.replace("₹", "Rs. ").replace("—", "-").replace("–", "-")


def _paginate_dataframe_columns(df, max_cols_per_chunk: int = 8) -> list:
    """Split wide DataFrames horizontally across sub-tables repeating column 0 so zero columns truncate."""
    cols = list(df.columns)
    if len(cols) <= max_cols_per_chunk:
        return [df]
    chunks = []
    anchor = cols[0]
    step = max(1, max_cols_per_chunk - 1)
    for start in range(1, len(cols), step):
        part_cols = [anchor] + cols[start : start + step]
        chunks.append(df[part_cols])
    return chunks


def build_report_pdf_bytes(bundle: dict, max_rows_per_table: int = 30) -> bytes:
    """Render a report bundle into a formatted A4 PDF byte payload with landscape support for wide tables."""
    tables = bundle.get("tables", {}) or {}
    has_wide_table = any(
        df is not None and not df.empty and len(df.columns) > 7 for df in tables.values()
    )
    pagesize = landscape(A4) if has_wide_table else A4
    usable_width = (267 * mm) if has_wide_table else (180 * mm)
    max_cols = 9 if has_wide_table else 7

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=pagesize,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
    )
    styles = getSampleStyleSheet()
    story = []

    story.append(Paragraph("AARADHYA PHARMACEUTICALS - MANAGEMENT REPORT", styles["Title"]))
    story.append(Paragraph(_ascii_safe(bundle["title"]), styles["Heading2"]))
    story.append(Paragraph(_ascii_safe(f"Generated at: {bundle['generated_at']}"), styles["Normal"]))
    story.append(Spacer(1, 8))

    sum_rows = [["Metric", "Value"]] + [
        [_ascii_safe(k), _ascii_safe(v)] for k, v in bundle["summary_metrics"].items()
    ]
    sum_table = Table(sum_rows, colWidths=[70 * mm, usable_width - 70 * mm], repeatRows=1)
    sum_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E78")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    story.append(sum_table)
    story.append(Spacer(1, 10))

    for tname, df in tables.items():
        story.append(Paragraph(_ascii_safe(tname), styles["Heading3"]))
        if df is None or df.empty:
            story.append(Paragraph("No records available for this section.", styles["Normal"]))
            story.append(Spacer(1, 6))
            continue

        sub_full = df.head(max_rows_per_table)
        col_chunks = _paginate_dataframe_columns(sub_full, max_cols_per_chunk=max_cols)
        for cidx, sub in enumerate(col_chunks):
            if len(col_chunks) > 1:
                story.append(
                    Paragraph(
                        _ascii_safe(f"{tname} (Columns Part {cidx + 1} of {len(col_chunks)})"),
                        styles["Italic"],
                    )
                )
            headers = [_ascii_safe(c)[:22] for c in sub.columns]
            data = [headers]
            for _, r in sub.iterrows():
                data.append([_ascii_safe(v)[:28] for v in r.tolist()])

            col_w = usable_width / max(len(headers), 1)
            tbl = Table(data, colWidths=[col_w] * len(headers), repeatRows=1)
            tbl.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2F5597")),
                        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                        ("FONTSIZE", (0, 0), (-1, -1), 7),
                        ("GRID", (0, 0), (-1, -1), 0.3, colors.lightgrey),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ]
                )
            )
            story.append(tbl)
            story.append(Spacer(1, 6))
        story.append(Spacer(1, 4))

    story.append(Paragraph("Safeguards & Disclaimers", styles["Heading3"]))
    for note in bundle.get("disclaimers", []):
        story.append(Paragraph(_ascii_safe(f"- {note}"), styles["Normal"]))

    doc.build(story)
    return buf.getvalue()
