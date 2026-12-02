package com.aaradhya.fieldcompanion.ui

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import android.graphics.pdf.PdfDocument
import com.aaradhya.fieldcompanion.data.MobileDbHelper
import com.aaradhya.fieldcompanion.model.PartyLedgerItem
import java.io.File
import java.io.FileOutputStream
import java.text.NumberFormat
import java.util.Locale

object LedgerPdfExporter {
    private const val PAGE_W = 595
    private const val PAGE_H = 842
    private const val MARGIN = 28f
    private val inrPlain = NumberFormat.getNumberInstance(Locale("en", "IN")).apply {
        minimumFractionDigits = 2
        maximumFractionDigits = 2
    }

    private fun fmtRs(v: Double): String = "Rs. ${inrPlain.format(v)}"

    fun generateLedgerPdf(ctx: Context, ledger: PartyLedgerItem): File {
        val dir = File(ctx.cacheDir, "ledgers").apply { mkdirs() }
        val safeCode = ledger.accountCode.replace(Regex("[^A-Za-z0-9_-]"), "_")
        val outFile = File(dir, "Ledger_${safeCode}.pdf")

        val doc = PdfDocument()
        val navy = Color.parseColor("#0F4C81")
        val slate = Color.parseColor("#334155")
        val dark = Color.parseColor("#0F172A")
        val tileBg = Color.parseColor("#F8FAFC")
        val borderClr = Color.parseColor("#CBD5E1")
        val green = Color.parseColor("#15803D")
        val red = Color.parseColor("#B91C1C")
        val altRow = Color.parseColor("#F1F5F9")

        val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
        val strokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 1f
            color = borderClr
        }
        val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            textSize = 15f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        val hdrSubPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#E0F2FE")
            textSize = 9.5f
        }
        val secPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = navy
            textSize = 11.5f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        val lblPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = slate
            textSize = 8.5f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        val valPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = dark
            textSize = 12f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        val bodyPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = dark
            textSize = 9.5f
        }
        val tblHdrPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            textSize = 9f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }

        var pageNum = 1
        var page = doc.startPage(PdfDocument.PageInfo.Builder(PAGE_W, PAGE_H, pageNum).create())
        var c: Canvas = page.canvas
        var y = MARGIN
        val contentW = PAGE_W - MARGIN * 2

        fun nextPage() {
            doc.finishPage(page)
            pageNum++
            page = doc.startPage(PdfDocument.PageInfo.Builder(PAGE_W, PAGE_H, pageNum).create())
            c = page.canvas
            y = MARGIN
        }

        fun ensureSpace(needed: Float) {
            if (y + needed > PAGE_H - MARGIN) nextPage()
        }

        // Top Header Box
        fillPaint.color = navy
        c.drawRoundRect(RectF(MARGIN, y, PAGE_W - MARGIN, y + 66f), 8f, 8f, fillPaint)
        c.drawText("AARADHYA PHARMACEUTICALS — PARTY LEDGER STATEMENT", MARGIN + 14f, y + 23f, titlePaint)
        c.drawText("${ledger.accountName} (${ledger.accountCode})", MARGIN + 14f, y + 41f, hdrSubPaint)
        c.drawText(
            "As of: ${ledger.reportingDate}  |  Status: ${ledger.reconciliationStatus}  |  Rep: ${ledger.assignedRep}",
            MARGIN + 14f,
            y + 55f,
            hdrSubPaint
        )
        y += 78f

        // 2x2 Summary Boxes
        val halfW = (contentW - 10f) / 2f
        val boxH = 44f
        fun drawBox(x: Float, top: Float, w: Float, h: Float, lbl: String, valueText: String, valueColor: Int = dark, extraLine: String? = null) {
            fillPaint.color = tileBg
            val r = RectF(x, top, x + w, top + h)
            c.drawRoundRect(r, 6f, 6f, fillPaint)
            c.drawRoundRect(r, 6f, 6f, strokePaint)
            c.drawText(lbl, x + 10f, top + 14f, lblPaint)
            valPaint.color = valueColor
            c.drawText(valueText, x + 10f, top + 30f, valPaint)
            if (!extraLine.isNullOrBlank()) {
                c.drawText(extraLine, x + 10f, top + 42f, bodyPaint)
            }
        }

        drawBox(MARGIN, y, halfW, boxH, "OPENING BALANCE", fmtRs(ledger.ledgerOpening))
        drawBox(MARGIN + halfW + 10f, y, halfW, boxH, "CLOSING BALANCE", fmtRs(ledger.ledgerClosing), navy)
        y += boxH + 8f
        drawBox(
            MARGIN,
            y,
            halfW,
            boxH,
            "DEBITS / CREDITS",
            "Dr ${fmtRs(ledger.ledgerDebits)}",
            dark,
            "Cr ${fmtRs(ledger.ledgerCredits)}"
        )
        drawBox(
            MARGIN + halfW + 10f,
            y,
            halfW,
            boxH,
            "OPEN BILLS / UNALLOCATED",
            "Bills ${fmtRs(ledger.openBillOutstanding)}",
            dark,
            "Adv/Cr ${fmtRs(ledger.unallocatedAdvances + ledger.unallocatedCredits)}"
        )
        y += boxH + 12f

        // Last Payment & Last Order Boxes
        val actH = 54f
        val lpMain = ledger.lastPayment?.let { fmtRs(it.amount) } ?: "No Payment"
        val lpSub = ledger.lastPayment?.let { "${it.date} (${it.days ?: "-"}d ago) • Bill ${it.billNo}" } ?: "-"
        val loMain = ledger.lastOrder?.let { fmtRs(it.amount) } ?: "No Order"
        val loSub = ledger.lastOrder?.let { "${it.date} (${it.days ?: "-"}d ago) • Bill ${it.billNo}" } ?: "-"
        drawBox(MARGIN, y, halfW, actH, "LAST PAYMENT RECEIVED", lpMain, green, lpSub)
        drawBox(MARGIN + halfW + 10f, y, halfW, actH, "LAST ORDER BILLED", loMain, navy, loSub)
        y += actH + 16f

        // Ageing Breakdown Boxed Table
        c.drawText("AGEING BREAKDOWN", MARGIN, y, secPaint)
        y += 8f
        val buckets = listOf(
            "Not Due" to ledger.bucketNotDue,
            "Current" to ledger.bucketCurrent,
            "1–30 Days" to ledger.bucket1To30,
            "31–60 Days" to ledger.bucket31To60,
            "61–90 Days" to ledger.bucket61To90,
            "90+ Days" to ledger.bucket90Plus
        )
        val totBucket = buckets.sumOf { it.second }.takeIf { it > 0.0 }
        val rowH = 20f
        fillPaint.color = navy
        c.drawRect(MARGIN, y, PAGE_W - MARGIN, y + rowH, fillPaint)
        c.drawRect(MARGIN, y, PAGE_W - MARGIN, y + rowH, strokePaint)
        c.drawText("Ageing Bucket", MARGIN + 10f, y + 13.5f, tblHdrPaint)
        c.drawText("Amount (INR)", MARGIN + 260f, y + 13.5f, tblHdrPaint)
        c.drawText("Share", MARGIN + 440f, y + 13.5f, tblHdrPaint)
        y += rowH

        buckets.forEachIndexed { idx, (lbl, amt) ->
            fillPaint.color = if (idx % 2 == 1) altRow else Color.WHITE
            c.drawRect(MARGIN, y, PAGE_W - MARGIN, y + rowH, fillPaint)
            c.drawRect(MARGIN, y, PAGE_W - MARGIN, y + rowH, strokePaint)
            bodyPaint.color = if (lbl == "90+ Days" && amt > 0.0) red else dark
            val pct = if (totBucket != null) String.format("%.1f%%", (amt * 100.0) / totBucket) else "-"
            c.drawText(lbl, MARGIN + 10f, y + 13.5f, bodyPaint)
            c.drawText(fmtRs(amt), MARGIN + 260f, y + 13.5f, bodyPaint)
            c.drawText(pct, MARGIN + 440f, y + 13.5f, bodyPaint)
            y += rowH
        }
        bodyPaint.color = dark
        y += 18f

        // Pending Open Bills Table
        ensureSpace(48f)
        val hdrTitle = if (ledger.totalOpenBills > ledger.openBills.size) {
            "PENDING OPEN BILLS (${ledger.openBills.size} of ${ledger.totalOpenBills})"
        } else {
            "PENDING OPEN BILLS (${ledger.openBills.size})"
        }
        c.drawText(hdrTitle, MARGIN, y, secPaint)
        y += 8f

        fun drawBillsHeader() {
            fillPaint.color = navy
            c.drawRect(MARGIN, y, PAGE_W - MARGIN, y + rowH, fillPaint)
            c.drawRect(MARGIN, y, PAGE_W - MARGIN, y + rowH, strokePaint)
            c.drawText("Bill / VCN", MARGIN + 8f, y + 13.5f, tblHdrPaint)
            c.drawText("Inv Date", MARGIN + 125f, y + 13.5f, tblHdrPaint)
            c.drawText("Due Date", MARGIN + 205f, y + 13.5f, tblHdrPaint)
            c.drawText("Days", MARGIN + 285f, y + 13.5f, tblHdrPaint)
            c.drawText("Orig (INR)", MARGIN + 335f, y + 13.5f, tblHdrPaint)
            c.drawText("Bal Due (INR)", MARGIN + 435f, y + 13.5f, tblHdrPaint)
            y += rowH
        }

        if (ledger.openBills.isEmpty()) {
            fillPaint.color = tileBg
            c.drawRect(MARGIN, y, PAGE_W - MARGIN, y + 24f, fillPaint)
            c.drawRect(MARGIN, y, PAGE_W - MARGIN, y + 24f, strokePaint)
            c.drawText("No pending open bills recorded for this party.", MARGIN + 10f, y + 15f, bodyPaint)
            y += 30f
        } else {
            drawBillsHeader()
            ledger.openBills.forEachIndexed { idx, bill ->
                if (y + rowH > PAGE_H - MARGIN) {
                    nextPage()
                    drawBillsHeader()
                }
                fillPaint.color = if (idx % 2 == 1) altRow else Color.WHITE
                c.drawRect(MARGIN, y, PAGE_W - MARGIN, y + rowH, fillPaint)
                c.drawRect(MARGIN, y, PAGE_W - MARGIN, y + rowH, strokePaint)
                bodyPaint.color = if (bill.overdueDays >= 90) red else dark
                val ref = bill.vcn.ifBlank { bill.voucher }.take(16)
                c.drawText(ref, MARGIN + 8f, y + 13.5f, bodyPaint)
                c.drawText(bill.invoiceDate.ifBlank { "-" }, MARGIN + 125f, y + 13.5f, bodyPaint)
                c.drawText(bill.dueDate.ifBlank { "-" }, MARGIN + 205f, y + 13.5f, bodyPaint)
                c.drawText("${bill.overdueDays}d", MARGIN + 285f, y + 13.5f, bodyPaint)
                c.drawText(fmtRs(bill.originalAmount), MARGIN + 335f, y + 13.5f, bodyPaint)
                c.drawText(fmtRs(bill.outstandingBalance), MARGIN + 435f, y + 13.5f, bodyPaint)
                y += rowH
            }
            bodyPaint.color = dark
        }

        doc.finishPage(page)
        FileOutputStream(outFile).use { fos -> doc.writeTo(fos) }
        doc.close()
        return outFile
    }
}
