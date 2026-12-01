package com.aaradhya.fieldcompanion.ui

import android.content.Context
import android.view.LayoutInflater
import androidx.fragment.app.Fragment
import com.aaradhya.fieldcompanion.R
import com.aaradhya.fieldcompanion.data.MobileDbHelper
import com.aaradhya.fieldcompanion.databinding.BottomsheetPartyLedgerBinding
import com.aaradhya.fieldcompanion.model.PartyLedgerItem
import com.google.android.material.bottomsheet.BottomSheetDialog

object LedgerBottomSheetHelper {
    fun show(fragment: Fragment, ledger: PartyLedgerItem) {
        val ctx: Context = fragment.requireContext()
        val dlg = BottomSheetDialog(ctx)
        val b = BottomsheetPartyLedgerBinding.inflate(LayoutInflater.from(ctx))

        b.plTitle.text = "${ledger.accountName} (${ledger.accountCode})"
        b.plMeta.text =
            "Group: ${ledger.accountGroup.ifBlank { "-" }} • Rep: ${ledger.assignedRep} • " +
            "${ledger.reconciliationStatus} (${ledger.reportingDate})"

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

        b.plAgeing.text = buildString {
            append("Not due: ${MobileDbHelper.formatInr(ledger.bucketNotDue)}  •  Current: ${MobileDbHelper.formatInr(ledger.bucketCurrent)}\n")
            append("1–30d: ${MobileDbHelper.formatInr(ledger.bucket1To30)}  •  31–60d: ${MobileDbHelper.formatInr(ledger.bucket31To60)}\n")
            append("61–90d: ${MobileDbHelper.formatInr(ledger.bucket61To90)}  •  90+d: ${MobileDbHelper.formatInr(ledger.bucket90Plus)}")
        }

        val sb = StringBuilder()
        if (ledger.openBills.isEmpty()) {
            sb.append("No pending open bills recorded for this party.")
        } else {
            sb.append("Pending Bills (${ledger.openBills.size}):\n")
            for (bill in ledger.openBills) {
                val ref = bill.vcn.ifBlank { bill.voucher }
                sb.append(
                    "• $ref (${bill.invoiceDate} -> Due ${bill.dueDate}) • ${bill.overdueDays}d • " +
                    "Bal ${MobileDbHelper.formatInr(bill.outstandingBalance)} / Orig ${MobileDbHelper.formatInr(bill.originalAmount)}\n"
                )
            }
        }
        if (ledger.adjustments.isNotEmpty()) {
            sb.append("\nUnallocated Receipts / Adjustments (${ledger.adjustments.size}):\n")
            for (adj in ledger.adjustments) {
                sb.append(
                    "• Vch ${adj.voucher} (${adj.txDate}, ${adj.bookCode}) • " +
                    "${adj.classification} • Unalloc ${MobileDbHelper.formatInr(adj.unallocatedAmount)}\n"
                )
            }
        }
        b.plBillsBody.text = sb.toString().trim()

        b.plBtnPromise.setOnClickListener {
            dlg.dismiss()
            (fragment.activity as? MainActivity)?.jumpToChemistAction(ledger.accountCode, R.id.nav_followups)
        }
        dlg.setContentView(b.root)
        dlg.show()
    }
}
