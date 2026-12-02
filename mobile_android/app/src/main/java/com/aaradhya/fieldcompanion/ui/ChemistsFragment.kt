package com.aaradhya.fieldcompanion.ui

import android.content.Intent
import android.content.res.ColorStateList
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.Spinner
import androidx.core.content.ContextCompat
import androidx.fragment.app.Fragment
import androidx.recyclerview.widget.DiffUtil
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.ListAdapter
import androidx.recyclerview.widget.RecyclerView
import com.aaradhya.fieldcompanion.R
import com.aaradhya.fieldcompanion.data.MobileDbHelper
import com.aaradhya.fieldcompanion.databinding.BottomsheetChemistDetailBinding
import com.aaradhya.fieldcompanion.databinding.FragmentChemistsBinding
import com.aaradhya.fieldcompanion.databinding.ItemChemistBinding
import com.aaradhya.fieldcompanion.model.ChemistItem
import com.google.android.material.bottomsheet.BottomSheetDialog
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.snackbar.Snackbar
import org.json.JSONObject
import java.net.URLEncoder
import java.time.LocalDate

class ChemistsFragment : Fragment() {
    private var _binding: FragmentChemistsBinding? = null
    private val binding get() = _binding!!
    private lateinit var adapter: ChemistAdapter
    private var searchQuery: String = ""
    private var filterMode: Int = 0 // 0=All, 1=Reconciled Dues, 2=>60d Quiet, 3=Pending Status, 4=Due Beats
    private var sortMode: Int = 0 // 0=Pending First, 1=High Overdue, 2=Dormant, 3=Area
    private val searchHandler = Handler(Looper.getMainLooper())
    private var pendingSearch: Runnable? = null

    private val repoListener: () -> Unit = { renderList() }

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        _binding = FragmentChemistsBinding.inflate(inflater, container, false)
        return binding.root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        adapter = ChemistAdapter { item -> showChemistSheet(item) }
        binding.rvChemists.layoutManager = LinearLayoutManager(requireContext())
        binding.rvChemists.adapter = adapter
        binding.rvChemists.setHasFixedSize(false)

        binding.etChemistSearch.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) = Unit
            override fun afterTextChanged(s: Editable?) {
                val nextQ = s?.toString()?.trim()?.lowercase() ?: ""
                pendingSearch?.let { searchHandler.removeCallbacks(it) }
                pendingSearch = Runnable {
                    searchQuery = nextQ
                    renderList()
                }.also { searchHandler.postDelayed(it, 200) }
            }
        })

        binding.chipsChemistFilter.setOnCheckedStateChangeListener { _, checkedIds ->
            filterMode = when (checkedIds.firstOrNull()) {
                R.id.chip_beat_due -> 4
                R.id.chip_pending_status -> 3
                R.id.chip_dues -> 1
                R.id.chip_dormant -> 2
                else -> 0
            }
            renderList()
        }

        binding.chipsChemistSort.setOnCheckedStateChangeListener { _, checkedIds ->
            sortMode = when (checkedIds.firstOrNull()) {
                R.id.sort_overdue -> 1
                R.id.sort_dormant -> 2
                R.id.sort_area -> 3
                else -> 0
            }
            renderList()
        }

        binding.swipeChemists.setOnRefreshListener {
            (activity as? MainActivity)?.repo?.syncNow {
                _binding?.swipeChemists?.isRefreshing = false
            }
        }

        (activity as? MainActivity)?.repo?.addListener(repoListener)
        renderList()
    }

    override fun onDestroyView() {
        pendingSearch?.let { searchHandler.removeCallbacks(it) }
        (activity as? MainActivity)?.repo?.removeListener(repoListener)
        _binding = null
        super.onDestroyView()
    }

    private fun renderList() {
        val b = _binding ?: return
        val repo = (activity as? MainActivity)?.repo ?: return
        val pack = repo.cachedPack
        if (pack == null) {
            b.tvKpiChemCount.text = "0"
            b.tvKpiChemDue.text = "Pull to sync"
            b.tvKpiChemQuiet.text = "--"
            adapter.submitList(emptyList())
            return
        }

        val all = pack.customers
        val reconciledSum = all.sumOf { it.verifiedOverdue ?: 0.0 }
        val quietCnt = all.count { it.daysSince >= 60 }
        b.tvKpiChemCount.text = "${all.size}"
        b.tvKpiChemDue.text = MobileDbHelper.formatInr(reconciledSum)
        b.tvKpiChemQuiet.text = "$quietCnt"

        val filtered = all.filter { c ->
            val matchesQuery = searchQuery.isEmpty() ||
                c.customerName.lowercase().contains(searchQuery) ||
                c.code.lowercase().contains(searchQuery) ||
                c.city.lowercase().contains(searchQuery) ||
                c.area.lowercase().contains(searchQuery) ||
                c.assignmentStatus.lowercase().contains(searchQuery)

            val isAssigned = c.assignedRep.isNotBlank() && c.assignedRep != "Unassigned"
            val todayIso = LocalDate.now().toString()
            val matchesChip = when (filterMode) {
                1 -> c.reconciliationStatus == "Reconciled" && (c.verifiedOverdue ?: 0.0) > 0.0
                2 -> c.daysSince >= 60
                3 -> isAssigned && c.assignmentStatus != "Completed"
                4 -> c.nextVisitDate.isNotBlank() && c.nextVisitDate <= todayIso
                else -> true
            }
            matchesQuery && matchesChip
        }.let { list ->
            when (sortMode) {
                1 -> list.sortedByDescending { it.verifiedOverdue ?: -1.0 }
                2 -> list.sortedByDescending { it.daysSince }
                3 -> list.sortedWith(compareBy({ it.area.ifBlank { it.city }.lowercase() }, { it.customerName.lowercase() }))
                else -> list.sortedWith(
                    compareBy<ChemistItem>(
                        { if (it.assignedRep.isNotBlank() && it.assignedRep != "Unassigned" && it.assignmentStatus == "Pending") 0 else 1 },
                        { -(it.verifiedOverdue ?: 0.0) },
                        { -it.daysSince }
                    )
                )
            }
        }
        adapter.submitList(filtered)
    }

    private fun showChemistSheet(item: ChemistItem) {
        val dlg = BottomSheetDialog(requireContext())
        val sb = BottomsheetChemistDetailBinding.inflate(layoutInflater)
        sb.bsName.text = "${item.customerName} (${item.code})"
        val ovText = if (item.reconciliationStatus == "Reconciled") {
            "${MobileDbHelper.formatInr(item.verifiedOverdue)} (90+d: ${MobileDbHelper.formatInr(item.bucket90Plus)})"
        } else {
            "Scoring Disabled (${item.reconciliationStatus})"
        }
        val isAssigned = item.assignedRep.isNotBlank() && item.assignedRep != "Unassigned"
        sb.bsDetails.text = buildString {
            append("City / Area: ${item.city.ifBlank { "-" }} / ${item.area.ifBlank { "-" }}\n")
            append("Assigned Rep: ${item.assignedRep}\n")
            if (isAssigned) {
                append("Party Status: ${item.assignmentStatus}")
                if (item.assignmentNotes.isNotBlank()) append(" (${item.assignmentNotes})")
                append("\n")
            }
            if (item.nextVisitDate.isNotBlank()) {
                val gapTxt = if (item.visitGapDays > 0) " (Every ${item.visitGapDays}d)" else ""
                append("Next Visit: ${item.nextVisitDate}$gapTxt\n")
            }
            if (item.whatsappNumber.isNotBlank()) {
                append("WhatsApp: ${item.whatsappNumber}\n")
            }
            append("Segment: ${item.segment.ifBlank { "-" }} • Days since order: ${item.daysSince}\n")
            append("Total Sales: ${MobileDbHelper.formatInr(item.totalSales)}\n")
            append("Overdue: $ovText\n")
            append("Risk Band: ${item.financialRiskBand}")
        }
        sb.bsBtnStatus.visibility = if (isAssigned) View.VISIBLE else View.GONE
        sb.bsBtnStatus.setOnClickListener {
            dlg.dismiss()
            showUpdateStatusDialog(item)
        }
        sb.bsBtnWhatsapp.setOnClickListener {
            dlg.dismiss()
            showWhatsappCampaignDialog(item)
        }
        sb.bsBtnLedger.setOnClickListener {
            dlg.dismiss()
            val ledgers = (activity as? MainActivity)?.repo?.cachedPack?.partyLedgers ?: emptyList()
            val matched = ledgers.firstOrNull { it.accountCode.equals(item.code, ignoreCase = true) }
            if (matched != null) {
                LedgerBottomSheetHelper.show(this, matched)
            } else {
                Snackbar.make(binding.root, "No ledger details synced for ${item.code}.", Snackbar.LENGTH_SHORT).show()
            }
        }
        sb.bsBtnVisit.setOnClickListener {
            dlg.dismiss()
            (activity as? MainActivity)?.jumpToChemistAction(item.code, R.id.nav_visit)
        }
        sb.bsBtnPromise.setOnClickListener {
            dlg.dismiss()
            (activity as? MainActivity)?.jumpToChemistAction(item.code, R.id.nav_followups)
        }
        dlg.setContentView(sb.root)
        dlg.show()
    }

    private fun showUpdateStatusDialog(item: ChemistItem) {
        val repo = (activity as? MainActivity)?.repo ?: return
        val statusOptions = repo.cachedPack?.partyStatusOptions ?: listOf(
            "Pending",
            "In Progress",
            "Contacted",
            "Order Received",
            "Payment Promised",
            "Completed",
            "Deferred"
        )
        val density = resources.displayMetrics.density
        val pad = (18 * density).toInt()
        val container = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, (10 * density).toInt(), pad, (4 * density).toInt())
        }
        val spinner = Spinner(requireContext()).apply {
            adapter = ArrayAdapter(
                requireContext(),
                android.R.layout.simple_spinner_dropdown_item,
                statusOptions
            )
            val idx = statusOptions.indexOf(item.assignmentStatus)
            if (idx >= 0) setSelection(idx)
        }
        val remarkInput = EditText(requireContext()).apply {
            hint = "Remark / executive outcome"
            setText(item.assignmentNotes)
        }
        container.addView(spinner)
        container.addView(remarkInput)

        MaterialAlertDialogBuilder(requireContext())
            .setTitle("Update Status: ${item.customerName}")
            .setView(container)
            .setNegativeButton("Cancel", null)
            .setPositiveButton("Save Status") { _, _ ->
                val chosenStatus = spinner.selectedItem?.toString() ?: "Pending"
                val remark = remarkInput.text?.toString()?.trim() ?: ""
                val payload = JSONObject()
                    .put("customer_code", item.code)
                    .put("status", chosenStatus)
                    .put("notes", remark)
                repo.queueOperation("party_status", payload)
                _binding?.root?.let {
                    Snackbar.make(
                        it,
                        "Updated ${item.customerName} status to $chosenStatus.",
                        Snackbar.LENGTH_SHORT
                    ).show()
                }
                if ((activity as? MainActivity)?.isDeviceOnline() == true) {
                    repo.syncNow()
                }
            }
            .show()
    }

    private fun showWhatsappCampaignDialog(item: ChemistItem) {
        val repo = (activity as? MainActivity)?.repo ?: return
        val templates = repo.cachedPack?.messageTemplates ?: emptyList()
        val matchedLedger = (repo.cachedPack?.partyLedgers ?: emptyList())
            .firstOrNull { it.accountCode.equals(item.code, ignoreCase = true) }
        val ovStr = if (item.reconciliationStatus == "Reconciled") MobileDbHelper.formatInr(item.verifiedOverdue) else "N/A"
        val cbStr = if (matchedLedger != null) MobileDbHelper.formatInr(matchedLedger.ledgerClosing) else ovStr

        fun renderTpl(body: String): String {
            return body
                .replace("{customer_name}", item.customerName)
                .replace("{customer_code}", item.code)
                .replace("{segment}", item.segment.ifBlank { "Regular" })
                .replace("{closing_balance}", cbStr)
                .replace("{overdue_amount}", ovStr)
                .replace("{last_order_date}", item.lastPurchase.ifBlank { "N/A" })
                .replace("{next_visit_date}", item.nextVisitDate.ifBlank { "upcoming beat" })
                .replace("{rep_name}", item.assignedRep.ifBlank { "our representative" })
                .replace("{top_skus}", item.topSkus.joinToString(", ").ifBlank { "regular items" })
                .replace("{offer_skus}", item.topSkus.take(3).joinToString(", ").ifBlank { "seasonal packs" })
                .replace("{scheme_details}", "10+2 Free Scheme + Cash Discount")
        }

        val tplLabels = if (templates.isNotEmpty()) {
            templates.map { "${it.campaignType} · ${it.name} (${it.targetSegment})" }
        } else {
            listOf("Payment & Offer Reminder")
        }
        val density = resources.displayMetrics.density
        val pad = (18 * density).toInt()
        val container = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, (10 * density).toInt(), pad, (4 * density).toInt())
        }
        val spinner = Spinner(requireContext()).apply {
            adapter = ArrayAdapter(requireContext(), android.R.layout.simple_spinner_dropdown_item, tplLabels)
        }
        val phoneInput = EditText(requireContext()).apply {
            hint = "WhatsApp number (10-digit, optional)"
            inputType = InputType.TYPE_CLASS_PHONE
            setText(item.whatsappNumber)
        }
        val msgInput = EditText(requireContext()).apply {
            hint = "Customized WhatsApp message"
            minLines = 4
            val firstBody = templates.firstOrNull()?.messageBody
                ?: "Namaste {customer_name}, update from Aaradhya Pharma. Balance: {closing_balance}. Next visit: {next_visit_date}."
            setText(renderTpl(firstBody))
        }
        spinner.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) {
                val tpl = templates.getOrNull(position) ?: return
                msgInput.setText(renderTpl(tpl.messageBody))
            }

            override fun onNothingSelected(parent: AdapterView<*>?) = Unit
        }
        container.addView(spinner)
        container.addView(phoneInput)
        container.addView(msgInput)

        MaterialAlertDialogBuilder(requireContext())
            .setTitle("WhatsApp: ${item.customerName}")
            .setView(container)
            .setNegativeButton("Cancel", null)
            .setPositiveButton("Open WhatsApp & Log") { _, _ ->
                val rawDigits = (phoneInput.text?.toString() ?: "").replace(Regex("\\D+"), "")
                val normPhone = if (rawDigits.length == 10) "91$rawDigits" else rawDigits
                val text = msgInput.text?.toString()?.trim() ?: ""
                if (text.isNotEmpty()) {
                    val encoded = URLEncoder.encode(text, "UTF-8")
                    val waUrl = if (normPhone.isNotBlank()) "https://wa.me/$normPhone?text=$encoded" else "https://wa.me/?text=$encoded"
                    try {
                        startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(waUrl)))
                    } catch (_: Exception) {
                        _binding?.root?.let { Snackbar.make(it, "Install WhatsApp to launch message directly; send logged in outbox.", Snackbar.LENGTH_LONG).show() }
                    }
                    val chosenTpl = templates.getOrNull(spinner.selectedItemPosition)
                    repo.queueOperation(
                        "message_log",
                        JSONObject()
                            .put("customer_code", item.code)
                            .put("customer_name", item.customerName)
                            .put("recipient_phone", normPhone)
                            .put("segment", item.segment)
                            .put("campaign_type", chosenTpl?.campaignType ?: "Offer Scheme")
                            .put("template_name", chosenTpl?.name ?: "Mobile Quick Send")
                            .put("message_text", text)
                            .put("channel", "WhatsApp Android")
                            .put("status", "Sent")
                    )
                    if ((activity as? MainActivity)?.isDeviceOnline() == true) {
                        repo.syncNow()
                    }
                }
            }
            .show()
    }

    private class ChemistAdapter(private val onClick: (ChemistItem) -> Unit) :
        ListAdapter<ChemistItem, ChemistAdapter.VH>(DIFF) {

        class VH(val b: ItemChemistBinding) : RecyclerView.ViewHolder(b.root)

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH =
            VH(ItemChemistBinding.inflate(LayoutInflater.from(parent.context), parent, false))

        override fun onBindViewHolder(holder: VH, position: Int) {
            val c = getItem(position)
            val ctx = holder.b.root.context
            holder.b.tvChemistName.text = c.customerName
            holder.b.tvChemistMeta.text =
                "${c.code} • ${c.city.ifBlank { "-" }} / ${c.area.ifBlank { "-" }} • Rep: ${c.assignedRep}"

            holder.b.tvTile1Lbl.text = "LAST ORDER"
            holder.b.tvTile1Val.text = "${c.daysSince}d ago"
            holder.b.tvTile2Lbl.text = "VERIFIED OVERDUE"

            val reconciled = c.reconciliationStatus == "Reconciled"
            if (reconciled) {
                val ov = c.verifiedOverdue ?: 0.0
                holder.b.tvChemistDues.text = MobileDbHelper.formatInr(ov)
                holder.b.tvChemistDues.setTextColor(
                    ContextCompat.getColor(ctx, if (ov > 0.0) R.color.status_bad else R.color.status_ok)
                )
            } else {
                holder.b.tvChemistDues.text = "Disabled"
                holder.b.tvChemistDues.setTextColor(ContextCompat.getColor(ctx, R.color.status_warn))
            }

            holder.b.tvChemistBadge.text = c.segment.ifBlank { c.financialRiskBand }
            val (bg, fg) = when {
                !reconciled -> R.color.status_warn_bg to R.color.status_warn
                (c.verifiedOverdue ?: 0.0) > 0.0 -> R.color.status_bad_bg to R.color.status_bad
                else -> R.color.status_ok_bg to R.color.status_ok
            }
            holder.b.tvChemistBadge.backgroundTintList = ColorStateList.valueOf(ContextCompat.getColor(ctx, bg))
            holder.b.tvChemistBadge.setTextColor(ContextCompat.getColor(ctx, fg))
            val isAssigned = c.assignedRep.isNotBlank() && c.assignedRep != "Unassigned"
            if (isAssigned) {
                val nextTxt = if (c.nextVisitDate.isNotBlank()) " • Next: ${c.nextVisitDate}" else ""
                val noteSuffix = if (c.assignmentNotes.isNotBlank()) " • ${c.assignmentNotes}" else ""
                holder.b.tvCardFooter.text = "Status: ${c.assignmentStatus}$nextTxt$noteSuffix (Tap for actions)"
                holder.b.tvCardFooter.visibility = View.VISIBLE
            } else {
                holder.b.tvCardFooter.visibility = View.GONE
            }
            holder.b.root.setOnClickListener { onClick(c) }
        }

        companion object {
            private val DIFF = object : DiffUtil.ItemCallback<ChemistItem>() {
                override fun areItemsTheSame(a: ChemistItem, b: ChemistItem) = a.code == b.code
                override fun areContentsTheSame(a: ChemistItem, b: ChemistItem) = a == b
            }
        }
    }
}
