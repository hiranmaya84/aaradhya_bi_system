package com.aaradhya.fieldcompanion.ui

import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.widget.TableLayout
import android.widget.TableRow
import android.widget.TextView
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.fragment.app.Fragment
import com.aaradhya.fieldcompanion.R
import com.aaradhya.fieldcompanion.data.MobileDbHelper
import com.aaradhya.fieldcompanion.databinding.BottomsheetPartyLedgerBinding
import com.aaradhya.fieldcompanion.model.PartyLedgerItem
import com.aaradhya.fieldcompanion.ui.compose.ChartSlice
import com.aaradhya.fieldcompanion.ui.compose.StackedBreakdownBarCard
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaPalette
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaTheme
import com.google.android.material.bottomsheet.BottomSheetBehavior
import com.google.android.material.bottomsheet.BottomSheetDialog
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.snackbar.Snackbar
import java.text.NumberFormat
import java.util.Locale
import kotlin.math.roundToInt

object LedgerBottomSheetHelper {
    private fun dp(ctx: Context, v: Int): Int = (v * ctx.resources.displayMetrics.density).roundToInt()

    private fun makeCell(
        ctx: Context,
        text: String,
        bold: Boolean = false,
        alignRight: Boolean = false,
        textColor: Int? = null
    ): TextView {
        return TextView(ctx).apply {
            this.text = text
            textSize = 12.5f
            if (bold) setTypeface(null, Typeface.BOLD)
            gravity = if (alignRight) Gravity.END or Gravity.CENTER_VERTICAL else Gravity.START or Gravity.CENTER_VERTICAL
            setTextColor(textColor ?: ContextCompat.getColor(ctx, R.color.text_primary))
            setPadding(dp(ctx, 10), dp(ctx, 7), dp(ctx, 10), dp(ctx, 7))
        }
    }

    private fun addHeaderRow(ctx: Context, table: TableLayout, headers: List<Pair<String, Boolean>>) {
        val row = TableRow(ctx)
        row.setBackgroundColor(ContextCompat.getColor(ctx, R.color.brand_primary))
        for ((title, alignRight) in headers) {
            row.addView(makeCell(ctx, title, bold = true, alignRight = alignRight, textColor = Color.WHITE))
        }
        table.addView(row)
    }

    private fun addDivider(ctx: Context, table: TableLayout) {
        val line = View(ctx).apply {
            layoutParams = TableLayout.LayoutParams(TableLayout.LayoutParams.MATCH_PARENT, dp(ctx, 1))
            setBackgroundColor(ContextCompat.getColor(ctx, R.color.surface_stroke))
        }
        table.addView(line)
    }

    fun show(fragment: Fragment, ledger: PartyLedgerItem) {
        val ctx: Context = fragment.requireContext()
        val dlg = BottomSheetDialog(ctx)
        val b = BottomsheetPartyLedgerBinding.inflate(LayoutInflater.from(ctx))

        b.plTitle.text = "${ledger.accountName} (${ledger.accountCode})"
        b.plMeta.text =
            "Group: ${ledger.accountGroup.ifBlank { "-" }} • Rep: ${ledger.assignedRep} • " +
            "${ledger.reconciliationStatus} (${ledger.reportingDate})"

        val b0_30 = maxOf(0.0, ledger.bucketNotDue + ledger.bucketCurrent + ledger.bucket1To30)
        val b31_60 = maxOf(0.0, ledger.bucket31To60)
        val b61_90 = maxOf(0.0, ledger.bucket61To90)
        val b90p = maxOf(0.0, ledger.bucket90Plus)
        b.plAgingBar.setContent {
            AaradhyaTheme {
                StackedBreakdownBarCard(
                    title = "Party Aging Breakdown",
                    slices = listOf(
                        ChartSlice("0–30d", b0_30, MobileDbHelper.formatInr(b0_30), AaradhyaPalette.Ok),
                        ChartSlice("31–60d", b31_60, MobileDbHelper.formatInr(b31_60), AaradhyaPalette.Cobalt),
                        ChartSlice("61–90d", b61_90, MobileDbHelper.formatInr(b61_90), AaradhyaPalette.Warn),
                        ChartSlice("90+d", b90p, MobileDbHelper.formatInr(b90p), AaradhyaPalette.Bad)
                    )
                )
            }
        }

        b.plOpeningVal.text = MobileDbHelper.formatInr(ledger.ledgerOpening)
        b.plClosingVal.text = MobileDbHelper.formatInr(ledger.ledgerClosing)
        b.plDrCrVal.text =
            "Dr ${MobileDbHelper.formatInr(ledger.ledgerDebits)}\nCr ${MobileDbHelper.formatInr(ledger.ledgerCredits)}"
        b.plOpenUnallocVal.text =
            "Bills ${MobileDbHelper.formatInr(ledger.openBillOutstanding)}\nAdv/Cr ${MobileDbHelper.formatInr(ledger.unallocatedAdvances + ledger.unallocatedCredits)}"

        b.plLastPaymentVal.text = ledger.lastPayment?.let { p ->
            val d = p.days?.let { "$it days ago" } ?: "-"
            val ref = if (p.voucherNo.isNotBlank() && p.voucherNo != p.billNo) "${p.billNo} (Vch ${p.voucherNo})" else p.billNo
            "${MobileDbHelper.formatInr(p.amount)}\n${p.date} ($d)\nBill: $ref"
        } ?: "No payment recorded"

        b.plLastOrderVal.text = ledger.lastOrder?.let { o ->
            val d = o.days?.let { "$it days ago" } ?: "-"
            "${MobileDbHelper.formatInr(o.amount)}\n${o.date} ($d)\nBill: ${o.billNo}"
        } ?: "No order recorded"

        // Tabular Ageing Breakdown
        b.plAgeingTable.removeAllViews()
        addHeaderRow(ctx, b.plAgeingTable, listOf("Bucket" to false, "Amount (INR)" to true, "Share" to true))
        val buckets = listOf(
            "Not Due" to ledger.bucketNotDue,
            "Current" to ledger.bucketCurrent,
            "1–30 Days" to ledger.bucket1To30,
            "31–60 Days" to ledger.bucket31To60,
            "61–90 Days" to ledger.bucket61To90,
            "90+ Days" to ledger.bucket90Plus
        )
        val totalBucketAmt = buckets.sumOf { it.second }.takeIf { it > 0.0 }
        buckets.forEachIndexed { idx, (label, amt) ->
            addDivider(ctx, b.plAgeingTable)
            val row = TableRow(ctx)
            if (idx % 2 == 1) row.setBackgroundColor(ContextCompat.getColor(ctx, R.color.surface_card))
            val is90Urgent = label == "90+ Days" && amt > 0.0
            val color = if (is90Urgent) ContextCompat.getColor(ctx, R.color.status_bad) else null
            val pct = if (totalBucketAmt != null) String.format("%.1f%%", (amt * 100.0) / totalBucketAmt) else "-"
            row.addView(makeCell(ctx, label, bold = is90Urgent, textColor = color))
            row.addView(makeCell(ctx, MobileDbHelper.formatInr(amt), bold = is90Urgent, alignRight = true, textColor = color))
            row.addView(makeCell(ctx, pct, bold = is90Urgent, alignRight = true, textColor = color))
            b.plAgeingTable.addView(row)
        }

        // Tabular Pending Bills (and on-demand uncapped fetch if >40 bills)
        b.plBillsHeader.text = if (ledger.totalOpenBills > ledger.openBills.size) {
            "Pending Bills (${ledger.openBills.size} of ${ledger.totalOpenBills})"
        } else {
            "Pending Bills (${ledger.openBills.size})"
        }
        b.plBillsTable.removeAllViews()
        if (ledger.totalOpenBills > ledger.openBills.size && (fragment.activity as? MainActivity)?.isDeviceOnline() == true) {
            (fragment.activity as? MainActivity)?.repo?.refreshFullPartyLedger(ledger.accountCode) { full ->
                if (full != null && full.openBills.size > ledger.openBills.size && dlg.isShowing) {
                    dlg.dismiss()
                    show(fragment, full)
                }
            }
        }
        if (ledger.openBills.isEmpty()) {
            b.plNoBills.visibility = View.VISIBLE
            b.plBillsScroll.visibility = View.GONE
        } else {
            b.plNoBills.visibility = View.GONE
            b.plBillsScroll.visibility = View.VISIBLE
            addHeaderRow(
                ctx,
                b.plBillsTable,
                listOf(
                    "Bill / VCN" to false,
                    "Inv Date" to false,
                    "Due Date" to false,
                    "Days" to true,
                    "Orig (INR)" to true,
                    "Bal Due (INR)" to true
                )
            )
            ledger.openBills.forEachIndexed { idx, bill ->
                addDivider(ctx, b.plBillsTable)
                val row = TableRow(ctx)
                if (idx % 2 == 1) row.setBackgroundColor(ContextCompat.getColor(ctx, R.color.surface_card))
                val ref = bill.vcn.ifBlank { bill.voucher }
                val urgent = bill.overdueDays >= 90
                val dayColor = if (urgent) ContextCompat.getColor(ctx, R.color.status_bad) else null
                row.addView(makeCell(ctx, ref, bold = true))
                row.addView(makeCell(ctx, bill.invoiceDate.ifBlank { "-" }))
                row.addView(makeCell(ctx, bill.dueDate.ifBlank { "-" }))
                row.addView(makeCell(ctx, "${bill.overdueDays}d", bold = urgent, alignRight = true, textColor = dayColor))
                row.addView(makeCell(ctx, MobileDbHelper.formatInr(bill.originalAmount), alignRight = true))
                row.addView(makeCell(ctx, MobileDbHelper.formatInr(bill.outstandingBalance), bold = true, alignRight = true, textColor = dayColor))
                b.plBillsTable.addView(row)
            }
        }

        // Tabular Unallocated Receipts & Adjustments
        b.plAdjTable.removeAllViews()
        if (ledger.adjustments.isEmpty()) {
            b.plAdjHeader.visibility = View.GONE
            b.plAdjScroll.visibility = View.GONE
        } else {
            b.plAdjHeader.visibility = View.VISIBLE
            b.plAdjScroll.visibility = View.VISIBLE
            b.plAdjHeader.text = "Unallocated Receipts & Adjustments (${ledger.adjustments.size})"
            addHeaderRow(
                ctx,
                b.plAdjTable,
                listOf("Voucher" to false, "Date" to false, "Book" to false, "Classification" to false, "Unalloc (INR)" to true)
            )
            ledger.adjustments.forEachIndexed { idx, adj ->
                addDivider(ctx, b.plAdjTable)
                val row = TableRow(ctx)
                if (idx % 2 == 1) row.setBackgroundColor(ContextCompat.getColor(ctx, R.color.surface_card))
                row.addView(makeCell(ctx, adj.voucher, bold = true))
                row.addView(makeCell(ctx, adj.txDate))
                row.addView(makeCell(ctx, adj.bookCode))
                row.addView(makeCell(ctx, adj.classification))
                row.addView(makeCell(ctx, MobileDbHelper.formatInr(adj.unallocatedAmount), bold = true, alignRight = true))
                b.plAdjTable.addView(row)
            }
        }

        b.plBtnShare.setOnClickListener {
            val options = arrayOf(
                "Share Boxed PDF Statement (Recommended)",
                "Share Boxed WhatsApp Text"
            )
            MaterialAlertDialogBuilder(ctx)
                .setTitle("Share Party Ledger")
                .setItems(options) { _, which ->
                    if (which == 0) {
                        try {
                            val pdfFile = LedgerPdfExporter.generateLedgerPdf(ctx, ledger)
                            val uri = FileProvider.getUriForFile(
                                ctx,
                                "${ctx.packageName}.fileprovider",
                                pdfFile
                            )
                            val intent = Intent(Intent.ACTION_SEND).apply {
                                type = "application/pdf"
                                putExtra(Intent.EXTRA_SUBJECT, "${ledger.accountName} Ledger Statement")
                                putExtra(
                                    Intent.EXTRA_TEXT,
                                    "*Aaradhya Pharmaceuticals*\nLedger Statement: *${ledger.accountName}* (${ledger.accountCode})\nClosing Balance: ${MobileDbHelper.formatInr(ledger.ledgerClosing)} (As of ${ledger.reportingDate})"
                                )
                                putExtra(Intent.EXTRA_STREAM, uri)
                                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                            }
                            ctx.startActivity(Intent.createChooser(intent, "Share PDF Ledger Statement"))
                        } catch (exc: Exception) {
                            Snackbar.make(b.root, "PDF share failed: ${exc.message}", Snackbar.LENGTH_SHORT).show()
                        }
                    } else {
                        val msg = buildBoxedWhatsAppText(ledger)
                        val intent = Intent(Intent.ACTION_SEND).apply {
                            type = "text/plain"
                            putExtra(Intent.EXTRA_SUBJECT, "${ledger.accountName} Ledger Statement")
                            putExtra(Intent.EXTRA_TEXT, msg)
                        }
                        ctx.startActivity(Intent.createChooser(intent, "Share WhatsApp Ledger"))
                    }
                }
                .show()
        }

        b.plBtnPromise.setOnClickListener {
            dlg.dismiss()
            (fragment.activity as? MainActivity)?.jumpToChemistAction(ledger.accountCode, R.id.nav_ledger_tasks)
        }
        dlg.setContentView(b.root)
        dlg.setOnShowListener { dialog ->
            val sheet = (dialog as BottomSheetDialog).findViewById<View>(com.google.android.material.R.id.design_bottom_sheet)
            if (sheet != null) {
                val beh = BottomSheetBehavior.from(sheet)
                beh.state = BottomSheetBehavior.STATE_EXPANDED
                beh.skipCollapsed = true
            }
        }
        dlg.show()
    }

    private fun buildBoxedWhatsAppText(ledger: PartyLedgerItem): String {
        val nf = NumberFormat.getNumberInstance(Locale("en", "IN")).apply {
            maximumFractionDigits = 0
        }
        fun padR(s: String, w: Int): String = s.take(w).padEnd(w, ' ')
        fun padL(s: String, w: Int): String = if (s.length >= w) s else s.padStart(w, ' ')
        fun rs(v: Double): String = nf.format(kotlin.math.round(v))

        // Exact 34-char width per row inside ```...``` so columns never wrap on mobile WhatsApp
        val sumBox = buildString {
            append("```\n")
            append("┌──────────────┬─────────────────┐\n")
            append("│ ${padR("Opening Bal", 12)} │ ${padL(rs(ledger.ledgerOpening), 15)} │\n")
            append("│ ${padR("Total Debits", 12)} │ ${padL(rs(ledger.ledgerDebits), 15)} │\n")
            append("│ ${padR("Total Credit", 12)} │ ${padL(rs(ledger.ledgerCredits), 15)} │\n")
            append("├──────────────┼─────────────────┤\n")
            append("│ ${padR("CLOSING BAL", 12)} │ ${padL("Rs " + rs(ledger.ledgerClosing), 15)} │\n")
            append("└──────────────┴─────────────────┘\n")
            append("```")
        }

        val actBox = buildString {
            val lp = ledger.lastPayment
            val lo = ledger.lastOrder
            append("```\n")
            append("┌────────────────────────────────┐\n")
            if (lp != null) {
                val lpD = "${lp.date} (${lp.days ?: "-"}d)"
                append("│ ${padR("Last Pay: Rs " + rs(lp.amount), 30)} │\n")
                append("│ ${padR("  " + lpD + " " + lp.billNo, 30)} │\n")
            } else {
                append("│ ${padR("Last Pay: None", 30)} │\n")
            }
            if (lo != null) {
                val loD = "${lo.date} (${lo.days ?: "-"}d)"
                append("│ ${padR("Last Ord: Rs " + rs(lo.amount), 30)} │\n")
                append("│ ${padR("  " + loD + " " + lo.billNo, 30)} │\n")
            } else {
                append("│ ${padR("Last Ord: None", 30)} │\n")
            }
            append("└────────────────────────────────┘\n")
            append("```")
        }

        val ageRows = listOf(
            "Not Due" to ledger.bucketNotDue,
            "Current" to ledger.bucketCurrent,
            "1-30 Days" to ledger.bucket1To30,
            "31-60 Days" to ledger.bucket31To60,
            "61-90 Days" to ledger.bucket61To90,
            "90+ Days" to ledger.bucket90Plus
        )
        val ageBox = buildString {
            append("```\n")
            append("┌──────────────┬─────────────────┐\n")
            append("│ ${padR("Ageing", 12)} │ ${padL("Amount (INR)", 15)} │\n")
            append("├──────────────┼─────────────────┤\n")
            ageRows.forEach { (lbl, amt) ->
                append("│ ${padR(lbl, 12)} │ ${padL(rs(amt), 15)} │\n")
            }
            append("└──────────────┴─────────────────┘\n")
            append("```")
        }

        val bills = ledger.openBills.take(8)
        val billsBox = if (bills.isEmpty()) {
            "_No pending open bills._"
        } else {
            buildString {
                append("```\n")
                append("┌─────────┬──────────┬───────────┐\n")
                append("│ ${padR("Bill No", 7)} │ ${padR("Due  Dy", 8)} │ ${padL("Bal (INR)", 9)} │\n")
                append("├─────────┼──────────┼───────────┤\n")
                bills.forEach { b ->
                    val rawRef = b.vcn.ifBlank { b.voucher }
                    val ref = if (rawRef.length > 7) rawRef.takeLast(7) else rawRef
                    val dueShort = if (b.dueDate.length >= 10) b.dueDate.substring(5, 10).replace('-', '/') else b.dueDate
                    val dueCol = "${dueShort} ${b.overdueDays}".take(8)
                    append("│ ${padR(ref, 7)} │ ${padR(dueCol, 8)} │ ${padL(rs(b.outstandingBalance), 9)} │\n")
                }
                append("└─────────┴──────────┴───────────┘\n")
                append("```")
            }
        }

        val moreBillsNote = if (ledger.totalOpenBills > bills.size) {
            "\n_Showing ${bills.size} of ${ledger.totalOpenBills} pending bills._"
        } else ""

        return buildString {
            append("*AARADHYA PHARMACEUTICALS*\n")
            append("_Party Ledger Statement_\n")
            append("*${ledger.accountName}* (${ledger.accountCode})\n")
            append("As of: ${ledger.reportingDate} • ${ledger.reconciliationStatus}\n\n")
            append("*ACCOUNT SUMMARY (INR)*\n$sumBox\n\n")
            append("*LAST PAYMENT & ORDER*\n$actBox\n\n")
            append("*AGEING BREAKDOWN*\n$ageBox\n\n")
            append("*PENDING BILLS (${ledger.openBills.size})*\n$billsBox$moreBillsNote")
        }
    }
}
