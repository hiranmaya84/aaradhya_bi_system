"""ReportLab PDF management, customer profile, and offer report exporter."""

from __future__ import annotations

import io
from xml.sax.saxutils import escape as _xml_escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _ascii_safe(text: object) -> str:
    """Normalize Unicode punctuation/currency for standard ReportLab built-in Helvetica fonts."""
    s = str(text if text is not None else "")
    replacements = {
        "₹": "Rs. ",
        "—": "-",
        "–": "-",
        "•": "-",
        "→": "->",
        "≥": ">=",
        "≤": "<=",
        "’": "'",
        "‘": "'",
        "“": '"',
        "”": '"',
    }
    for src, dst in replacements.items():
        s = s.replace(src, dst)
    # Strip any remaining non-latin-1 characters (e.g. emojis) so Helvetica never renders black boxes
    return s.encode("latin-1", "ignore").decode("latin-1")


def _p_text(text: object) -> str:
    """Escape text safely for ReportLab Paragraph XML markup."""
    return _xml_escape(_ascii_safe(text))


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


def _compute_col_widths(sub_df, usable_width: float) -> list[float]:
    """Compute proportional column widths based on header and cell content lengths."""
    weights: list[float] = []
    for col in sub_df.columns:
        max_len = len(_ascii_safe(col))
        for val in sub_df[col].head(30).tolist():
            max_len = max(max_len, min(42, len(_ascii_safe(val))))
        weights.append(float(max(10, min(42, max_len + 3))))
    total_w = sum(weights) or 1.0
    return [(w / total_w) * usable_width for w in weights]


def build_report_pdf_bytes(bundle: dict, max_rows_per_table: int = 30) -> bytes:
    """Render a report bundle into a cleanly wrapped A4 PDF byte payload."""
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
    th_style = ParagraphStyle(
        "PdfTblHeader",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=8,
        leading=10,
        textColor=colors.white,
    )
    td_style = ParagraphStyle(
        "PdfTblCell",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8,
        leading=10,
        textColor=colors.HexColor("#0F172A"),
    )
    td_bold_style = ParagraphStyle(
        "PdfTblCellBold",
        parent=td_style,
        fontName="Helvetica-Bold",
    )

    story = []
    header_title = str(bundle.get("header_title") or "AARADHYA PHARMACEUTICALS")
    story.append(Paragraph(_p_text(header_title), styles["Title"]))
    story.append(Paragraph(_p_text(bundle["title"]), styles["Heading2"]))
    story.append(Paragraph(_p_text(f"Generated at: {bundle['generated_at']}"), styles["Normal"]))
    story.append(Spacer(1, 8))

    sum_rows = [[Paragraph("Metric", th_style), Paragraph("Value", th_style)]] + [
        [Paragraph(_p_text(k), td_bold_style), Paragraph(_p_text(v), td_style)]
        for k, v in (bundle.get("summary_metrics") or {}).items()
    ]
    sum_table = Table(sum_rows, colWidths=[58 * mm, usable_width - 58 * mm], repeatRows=1)
    sum_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E78")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(sum_table)
    story.append(Spacer(1, 10))

    highlights = bundle.get("highlights") or []
    if highlights:
        story.append(Paragraph("Key Highlights", styles["Heading3"]))
        for hl in highlights:
            story.append(Paragraph(f"- {_p_text(hl)}", styles["Normal"]))
        story.append(Spacer(1, 8))

    for tname, df in tables.items():
        story.append(Paragraph(_p_text(tname), styles["Heading3"]))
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
                        _p_text(f"{tname} (Columns Part {cidx + 1} of {len(col_chunks)})"),
                        styles["Italic"],
                    )
                )
            headers = [Paragraph(_p_text(c), th_style) for c in sub.columns]
            data = [headers]
            for _, r in sub.iterrows():
                data.append([Paragraph(_p_text(v), td_style) for v in r.tolist()])

            col_widths = _compute_col_widths(sub, usable_width)
            tbl = Table(data, colWidths=col_widths, repeatRows=1)
            tbl.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2F5597")),
                        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
                        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#CBD5E1")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("TOPPADDING", (0, 0), (-1, -1), 4),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                        ("LEFTPADDING", (0, 0), (-1, -1), 5),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                    ]
                )
            )
            story.append(tbl)
            story.append(Spacer(1, 8))
        story.append(Spacer(1, 4))

    disclaimers = bundle.get("disclaimers") or []
    if disclaimers:
        story.append(Paragraph("Safeguards & Disclaimers", styles["Heading3"]))
        for note in disclaimers:
            story.append(Paragraph(f"- {_p_text(note)}", styles["Normal"]))

    doc.build(story)
    return buf.getvalue()
