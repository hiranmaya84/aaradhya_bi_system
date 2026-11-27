"""ReportLab PDF management report exporter."""

from __future__ import annotations

import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _ascii_safe(text: object) -> str:
    """Replace ₹ with Rs. for standard Helvetica ReportLab built-in PDF fonts."""
    s = str(text if text is not None else "")
    return s.replace("₹", "Rs. ").replace("—", "-").replace("–", "-")


def build_report_pdf_bytes(bundle: dict, max_rows_per_table: int = 30) -> bytes:
    """Render a report bundle into a formatted A4 PDF byte payload."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=15 * mm, bottomMargin=15 * mm)
    styles = getSampleStyleSheet()
    story = []

    story.append(Paragraph("AARADHYA PHARMACEUTICALS - MANAGEMENT REPORT", styles["Title"]))
    story.append(Paragraph(_ascii_safe(bundle["title"]), styles["Heading2"]))
    story.append(Paragraph(_ascii_safe(f"Generated at: {bundle['generated_at']}"), styles["Normal"]))
    story.append(Spacer(1, 8))

    sum_rows = [["Metric", "Value"]] + [
        [_ascii_safe(k), _ascii_safe(v)] for k, v in bundle["summary_metrics"].items()
    ]
    sum_table = Table(sum_rows, colWidths=[65 * mm, 110 * mm])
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

    for tname, df in bundle.get("tables", {}).items():
        story.append(Paragraph(_ascii_safe(tname), styles["Heading3"]))
        if df is None or df.empty:
            story.append(Paragraph("No records available for this section.", styles["Normal"]))
            story.append(Spacer(1, 6))
            continue

        sub = df.head(max_rows_per_table).iloc[:, :7]
        headers = [_ascii_safe(c)[:22] for c in sub.columns]
        data = [headers]
        for _, r in sub.iterrows():
            data.append([_ascii_safe(v)[:28] for v in r.tolist()])

        col_w = (175 * mm) / max(len(headers), 1)
        tbl = Table(data, colWidths=[col_w] * len(headers))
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
        story.append(Spacer(1, 8))

    story.append(Paragraph("Safeguards & Disclaimers", styles["Heading3"]))
    for note in bundle.get("disclaimers", []):
        story.append(Paragraph(_ascii_safe(f"- {note}"), styles["Normal"]))

    doc.build(story)
    return buf.getvalue()
