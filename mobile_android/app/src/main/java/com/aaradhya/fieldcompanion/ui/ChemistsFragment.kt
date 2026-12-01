package com.aaradhya.fieldcompanion.ui

import android.content.res.ColorStateList
import android.os.Bundle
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
import com.aaradhya.fieldcompanion.databinding.BottomsheetChemistDetailBinding
import com.aaradhya.fieldcompanion.databinding.FragmentChemistsBinding
import com.aaradhya.fieldcompanion.databinding.ItemChemistBinding
import com.aaradhya.fieldcompanion.model.ChemistItem
import com.google.android.material.bottomsheet.BottomSheetDialog
import com.google.android.material.snackbar.Snackbar

class ChemistsFragment : Fragment() {
    private var _binding: FragmentChemistsBinding? = null
    private val binding get() = _binding!!
    private lateinit var adapter: ChemistAdapter
    private var searchQuery: String = ""
    private var filterMode: Int = 0 // 0=All, 1=Reconciled Dues, 2=>60d Quiet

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
                searchQuery = s?.toString()?.trim()?.lowercase() ?: ""
                renderList()
            }
        })

        binding.chipsChemistFilter.setOnCheckedStateChangeListener { _, checkedIds ->
            filterMode = when (checkedIds.firstOrNull()) {
                R.id.chip_dues -> 1
                R.id.chip_dormant -> 2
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
                c.area.lowercase().contains(searchQuery)

            val matchesChip = when (filterMode) {
                1 -> c.reconciliationStatus == "Reconciled" && (c.verifiedOverdue ?: 0.0) > 0.0
                2 -> c.daysSince >= 60
                else -> true
            }
            matchesQuery && matchesChip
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
        sb.bsDetails.text = buildString {
            append("City / Area: ${item.city.ifBlank { "-" }} / ${item.area.ifBlank { "-" }}\n")
            append("Assigned Rep: ${item.assignedRep}\n")
            append("Segment: ${item.segment.ifBlank { "-" }} • Days since order: ${item.daysSince}\n")
            append("Total Sales: ${MobileDbHelper.formatInr(item.totalSales)}\n")
            append("Overdue: $ovText\n")
            append("Risk Band: ${item.financialRiskBand}")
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
            holder.b.tvCardFooter.visibility = View.GONE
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
