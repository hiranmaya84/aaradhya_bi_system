package com.aaradhya.fieldcompanion.ui

import android.content.res.ColorStateList
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.Editable
import android.text.TextWatcher
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.core.content.ContextCompat
import androidx.fragment.app.Fragment
import androidx.recyclerview.widget.DiffUtil
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.ListAdapter
import androidx.recyclerview.widget.RecyclerView
import com.aaradhya.fieldcompanion.R
import com.aaradhya.fieldcompanion.data.MobileDbHelper
import com.aaradhya.fieldcompanion.databinding.FragmentLedgerBinding
import com.aaradhya.fieldcompanion.databinding.ItemChemistBinding
import com.aaradhya.fieldcompanion.model.PartyLedgerItem
import com.aaradhya.fieldcompanion.ui.compose.ChartSlice
import com.aaradhya.fieldcompanion.ui.compose.DonutChartCard
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaPalette
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaTheme
import com.google.android.material.dialog.MaterialAlertDialogBuilder

class LedgerFragment : Fragment() {
    private var _binding: FragmentLedgerBinding? = null
    private val binding get() = _binding!!
    private lateinit var adapter: PartyLedgerAdapter
    private var query: String = ""
    private var filterMode: Int = 0 // 0=All, 1=Balance Due > 0, 2=90+ Days Due
    private val searchHandler = Handler(Looper.getMainLooper())
    private var pendingSearch: Runnable? = null

    private val repoListener: () -> Unit = { renderList() }

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        _binding = FragmentLedgerBinding.inflate(inflater, container, false)
        return binding.root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        adapter = PartyLedgerAdapter(
            onClick = { item -> LedgerBottomSheetHelper.show(this, item) },
            onAction = { item -> showLedgerActionsDialog(item) }
        )
        binding.rvLedgers.layoutManager = LinearLayoutManager(requireContext())
        binding.rvLedgers.adapter = adapter

        binding.etLedgerSearch.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) = Unit
            override fun afterTextChanged(s: Editable?) {
                val nextQ = s?.toString()?.trim()?.lowercase() ?: ""
                pendingSearch?.let { searchHandler.removeCallbacks(it) }
                pendingSearch = Runnable {
                    query = nextQ
                    renderList()
                }.also { searchHandler.postDelayed(it, 200) }
            }
        })

        binding.chipsLedgerFilter.setOnCheckedStateChangeListener { _, checkedIds ->
            filterMode = when (checkedIds.firstOrNull()) {
                R.id.lchip_due -> 1
                R.id.lchip_90plus -> 2
                else -> 0
            }
            renderList()
        }

        binding.swipeLedger.setOnRefreshListener {
            (activity as? MainActivity)?.repo?.syncNow {
                _binding?.swipeLedger?.isRefreshing = false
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
        val ledgers = repo.cachedPack?.partyLedgers ?: emptyList()
        if (ledgers.isEmpty()) {
            b.tvKpiLedCount.text = "0"
            b.tvKpiLedClosing.text = "Pull to sync"
            b.tvKpiLed90.text = "--"
            adapter.submitList(emptyList())
            return
        }

        val totalClosing = ledgers.sumOf { it.ledgerClosing }
        val total90 = ledgers.sumOf { it.bucket90Plus }
        b.tvKpiLedCount.text = "${ledgers.size}"
        b.tvKpiLedClosing.text = MobileDbHelper.formatInr(totalClosing)
        b.tvKpiLed90.text = MobileDbHelper.formatInr(total90)

        val b0_30 = ledgers.sumOf { maxOf(0.0, it.bucketNotDue + it.bucketCurrent + it.bucket1To30) }
        val b31_60 = ledgers.sumOf { maxOf(0.0, it.bucket31To60) }
        val b61_90 = ledgers.sumOf { maxOf(0.0, it.bucket61To90) }
        val b90p = ledgers.sumOf { maxOf(0.0, it.bucket90Plus) }
        b.composeAgingChart.setContent {
            AaradhyaTheme {
                DonutChartCard(
                    title = "Receivables Aging Breakdown",
                    centerPrimary = MobileDbHelper.formatInr(b0_30 + b31_60 + b61_90 + b90p),
                    centerSecondary = "Open Bills",
                    slices = listOf(
                        ChartSlice("0–30d", b0_30, MobileDbHelper.formatInr(b0_30), AaradhyaPalette.Ok),
                        ChartSlice("31–60d", b31_60, MobileDbHelper.formatInr(b31_60), AaradhyaPalette.Cobalt),
                        ChartSlice("61–90d", b61_90, MobileDbHelper.formatInr(b61_90), AaradhyaPalette.Warn),
                        ChartSlice("90+d", b90p, MobileDbHelper.formatInr(b90p), AaradhyaPalette.Bad)
                    )
                )
            }
        }

        val filtered = ledgers.filter { l ->
            val matchQ = query.isEmpty() ||
                l.accountName.lowercase().contains(query) ||
                l.accountCode.lowercase().contains(query) ||
                l.assignedRep.lowercase().contains(query)
            val matchChip = when (filterMode) {
                1 -> l.ledgerClosing > 0.0
                2 -> l.bucket90Plus > 0.0
                else -> true
            }
            matchQ && matchChip
        }
        adapter.submitList(filtered)
    }

    private fun showLedgerActionsDialog(item: PartyLedgerItem) {
        val options = arrayOf(
            "View Full Ledger & Share PDF",
            "Promise Dues / Follow-up",
            "Log Field Visit",
            "Open Party in Chemists"
        )
        MaterialAlertDialogBuilder(requireContext())
            .setTitle("${item.accountName} (${item.accountCode})")
            .setItems(options) { _, which ->
                when (which) {
                    0 -> LedgerBottomSheetHelper.show(this, item)
                    1 -> (activity as? MainActivity)?.jumpToChemistAction(item.accountCode, R.id.nav_ledger_tasks)
                    2 -> (activity as? MainActivity)?.jumpToChemistAction(item.accountCode, R.id.nav_visit)
                    3 -> (activity as? MainActivity)?.jumpToChemistAction(item.accountCode, R.id.nav_chemists)
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private class PartyLedgerAdapter(
        private val onClick: (PartyLedgerItem) -> Unit,
        private val onAction: (PartyLedgerItem) -> Unit
    ) :
        ListAdapter<PartyLedgerItem, PartyLedgerAdapter.VH>(DIFF) {

        class VH(val b: ItemChemistBinding) : RecyclerView.ViewHolder(b.root)

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH =
            VH(ItemChemistBinding.inflate(LayoutInflater.from(parent.context), parent, false))

        override fun onBindViewHolder(holder: VH, position: Int) {
            val l = getItem(position)
            val ctx = holder.b.root.context
            holder.b.tvChemistName.text = l.accountName
            val billCntStr = if (l.totalOpenBills > l.openBills.size) {
                "${l.openBills.size}/${l.totalOpenBills} open bills"
            } else {
                "${l.openBills.size} open bills"
            }
            holder.b.tvChemistMeta.text =
                "${l.accountCode} • Rep: ${l.assignedRep} • $billCntStr (${l.reportingDate})"

            holder.b.tvTile1Lbl.text = "CLOSING BALANCE"
            holder.b.tvTile1Val.text = MobileDbHelper.formatInr(l.ledgerClosing)
            holder.b.tvTile1Val.setTextColor(ContextCompat.getColor(ctx, R.color.brand_primary))

            holder.b.tvTile2Lbl.text = "90+ DAYS DUE"
            holder.b.tvChemistDues.text = MobileDbHelper.formatInr(l.bucket90Plus)
            holder.b.tvChemistDues.setTextColor(
                ContextCompat.getColor(ctx, if (l.bucket90Plus > 0.0) R.color.status_bad else R.color.status_ok)
            )

            holder.b.tvChemistBadge.text = l.reconciliationStatus
            val isRec = l.reconciliationStatus == "Reconciled"
            val (bg, fg) = when {
                !isRec -> R.color.status_warn_bg to R.color.status_warn
                l.bucket90Plus > 0.0 -> R.color.status_bad_bg to R.color.status_bad
                else -> R.color.status_ok_bg to R.color.status_ok
            }
            holder.b.tvChemistBadge.backgroundTintList = ColorStateList.valueOf(ContextCompat.getColor(ctx, bg))
            holder.b.tvChemistBadge.setTextColor(ContextCompat.getColor(ctx, fg))

            val footerLines = mutableListOf<String>()
            l.lastPayment?.let { p ->
                val d = p.days?.let { "${it}d" } ?: "-"
                footerLines.add("Last Pay: ${MobileDbHelper.formatInr(p.amount)} • ${p.date} ($d) • Bill ${p.billNo}")
            }
            l.lastOrder?.let { o ->
                val d = o.days?.let { "${it}d" } ?: "-"
                footerLines.add("Last Ord: ${MobileDbHelper.formatInr(o.amount)} • ${o.date} ($d) • Bill ${o.billNo}")
            }
            if (footerLines.isNotEmpty()) {
                holder.b.tvCardFooter.visibility = View.VISIBLE
                holder.b.tvCardFooter.text = footerLines.joinToString("\n")
            } else {
                holder.b.tvCardFooter.visibility = View.GONE
            }
            holder.b.root.setOnClickListener { onClick(l) }
            holder.b.btnCardQuickOrder.text = "View Ledger"
            holder.b.btnCardQuickOrder.setOnClickListener { onClick(l) }
            holder.b.btnCardActions.setOnClickListener { onAction(l) }
        }

        companion object {
            private val DIFF = object : DiffUtil.ItemCallback<PartyLedgerItem>() {
                override fun areItemsTheSame(a: PartyLedgerItem, b: PartyLedgerItem) = a.accountCode == b.accountCode
                override fun areContentsTheSame(a: PartyLedgerItem, b: PartyLedgerItem) = a == b
            }
        }
    }
}
