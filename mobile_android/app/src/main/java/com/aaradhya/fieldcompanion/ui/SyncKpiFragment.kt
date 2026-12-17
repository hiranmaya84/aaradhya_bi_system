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
import android.widget.ArrayAdapter
import androidx.core.content.ContextCompat
import androidx.fragment.app.Fragment
import androidx.recyclerview.widget.DiffUtil
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.ListAdapter
import androidx.recyclerview.widget.RecyclerView
import com.aaradhya.fieldcompanion.R
import com.aaradhya.fieldcompanion.data.MobileDbHelper
import com.aaradhya.fieldcompanion.data.ServerMode
import com.aaradhya.fieldcompanion.databinding.FragmentSyncKpiBinding
import com.aaradhya.fieldcompanion.databinding.ItemExpiryBinding
import com.aaradhya.fieldcompanion.databinding.ItemSimpleRowBinding
import com.aaradhya.fieldcompanion.model.ExpiryBatchItem
import com.aaradhya.fieldcompanion.model.ImpersonatableUser
import com.aaradhya.fieldcompanion.model.OutboxItem
import com.aaradhya.fieldcompanion.model.SimpleRowItem
import com.aaradhya.fieldcompanion.ui.compose.ChartSlice
import com.aaradhya.fieldcompanion.ui.compose.StackedBreakdownBarCard
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaPalette
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaTheme
import com.google.android.material.snackbar.Snackbar

class SyncKpiFragment : Fragment() {
    private var _binding: FragmentSyncKpiBinding? = null
    private val binding get() = _binding!!
    private lateinit var activityAdapter: SimpleRowAdapter
    private lateinit var outboxAdapter: OutboxAdapter
    private lateinit var expiryAdapter: ExpiryAdapter
    private var expiryQuery: String = ""
    private var expiryBucketFilter: String? = null
    private var impCandidates: List<ImpersonatableUser> = emptyList()
    private var selectedImpUsername: String? = null
    private val searchHandler = Handler(Looper.getMainLooper())
    private var pendingSearch: Runnable? = null

    private val repoListener: () -> Unit = { renderAll() }

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        _binding = FragmentSyncKpiBinding.inflate(inflater, container, false)
        return binding.root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        activityAdapter = SimpleRowAdapter()
        binding.rvRecentActivity.layoutManager = LinearLayoutManager(requireContext())
        binding.rvRecentActivity.adapter = activityAdapter
        outboxAdapter = OutboxAdapter(
            onRetry = { (activity as? MainActivity)?.repo?.syncNow() },
            onDiscard = { item ->
                (activity as? MainActivity)?.repo?.discardOutboxItem(item.clientUuid)
                _binding?.root?.let { root ->
                    Snackbar.make(root, "Discarded queued item.", Snackbar.LENGTH_SHORT).show()
                }
            }
        )
        expiryAdapter = ExpiryAdapter()
        binding.rvOutbox.layoutManager = LinearLayoutManager(requireContext())
        binding.rvOutbox.adapter = outboxAdapter
        binding.rvExpiry.layoutManager = LinearLayoutManager(requireContext())
        binding.rvExpiry.adapter = expiryAdapter

        binding.etExpirySearch.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) = Unit
            override fun afterTextChanged(s: Editable?) {
                val nextQ = s?.toString()?.trim()?.lowercase() ?: ""
                pendingSearch?.let { searchHandler.removeCallbacks(it) }
                pendingSearch = Runnable {
                    expiryQuery = nextQ
                    renderExpiry()
                }.also { searchHandler.postDelayed(it, 200) }
            }
        })

        binding.chipsExpiryFilter.setOnCheckedStateChangeListener { _, checkedIds ->
            expiryBucketFilter = when (checkedIds.firstOrNull()) {
                R.id.echip_30 -> "0-30 days"
                R.id.echip_60 -> "31-60 days"
                R.id.echip_90 -> "61-90 days"
                else -> null
            }
            renderExpiry()
        }

        binding.actvImpUser.setOnItemClickListener { _, _, pos, _ ->
            selectedImpUsername = impCandidates.getOrNull(pos)?.username
        }

        binding.btnStartImpersonate.setOnClickListener {
            val target = selectedImpUsername ?: impCandidates.firstOrNull()?.username
            if (target.isNullOrBlank()) {
                Snackbar.make(binding.root, "Select a target user account first.", Snackbar.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            binding.btnStartImpersonate.isEnabled = false
            (activity as? MainActivity)?.repo?.startImpersonation(target) { ok, err ->
                _binding?.btnStartImpersonate?.isEnabled = true
                _binding?.root?.let { root ->
                    Snackbar.make(root, if (ok) "Switched to $target" else (err ?: "Failed"), Snackbar.LENGTH_SHORT).show()
                }
            }
        }

        binding.btnStopImpersonateCard.setOnClickListener {
            binding.btnStopImpersonateCard.isEnabled = false
            (activity as? MainActivity)?.repo?.stopImpersonation { ok, err ->
                _binding?.btnStopImpersonateCard?.isEnabled = true
                _binding?.root?.let { root ->
                    Snackbar.make(root, if (ok) "Restored Administrator session" else (err ?: "Failed"), Snackbar.LENGTH_SHORT).show()
                }
            }
        }

        binding.btnSyncNow.setOnClickListener {
            (activity as? MainActivity)?.repo?.syncNow()
        }
        binding.btnSignOut.setOnClickListener {
            (activity as? MainActivity)?.performSignOut()
        }

        setupServerSwitcher()

        (activity as? MainActivity)?.repo?.addListener(repoListener)
        renderAll()
    }

    private fun selectedSyncServerMode(): ServerMode =
        if (binding.toggleSyncServerMode.checkedButtonId == R.id.btn_sync_mode_live) ServerMode.LIVE else ServerMode.LOCAL

    private fun setupServerSwitcher() {
        val repo = (activity as? MainActivity)?.repo ?: return
        val mode = repo.prefs.serverMode
        binding.toggleSyncServerMode.check(
            if (mode == ServerMode.LIVE) R.id.btn_sync_mode_live else R.id.btn_sync_mode_local
        )
        binding.etSyncServerUrl.setText(repo.prefs.urlForMode(mode))
        binding.btnSyncFindWifi.visibility = if (mode == ServerMode.LOCAL) View.VISIBLE else View.GONE

        binding.toggleSyncServerMode.addOnButtonCheckedListener { _, checkedId, isChecked ->
            if (!isChecked) return@addOnButtonCheckedListener
            val nextMode = if (checkedId == R.id.btn_sync_mode_live) ServerMode.LIVE else ServerMode.LOCAL
            binding.etSyncServerUrl.setText(repo.prefs.urlForMode(nextMode))
            binding.btnSyncFindWifi.visibility = if (nextMode == ServerMode.LOCAL) View.VISIBLE else View.GONE
            binding.tilSyncServerUrl.hint = if (nextMode == ServerMode.LIVE) {
                "Live BI Server URL (HTTPS)"
            } else {
                "Local BI Server URL (Wi-Fi / LAN)"
            }
        }

        binding.btnSyncFindWifi.setOnClickListener {
            val cur = binding.etSyncServerUrl.text?.toString()?.trim() ?: ""
            binding.btnSyncFindWifi.isEnabled = false
            binding.btnSyncFindWifi.text = "Searching..."
            repo.autoDiscoverServer(cur) { found ->
                _binding?.btnSyncFindWifi?.isEnabled = true
                _binding?.btnSyncFindWifi?.text = "Auto-Find Wi-Fi"
                if (!found.isNullOrBlank()) {
                    _binding?.etSyncServerUrl?.setText(found)
                    _binding?.root?.let { root ->
                        Snackbar.make(root, "Found Local Server at $found", Snackbar.LENGTH_SHORT).show()
                    }
                } else {
                    _binding?.root?.let { root ->
                        Snackbar.make(root, "No Local Server found on Wi-Fi.", Snackbar.LENGTH_SHORT).show()
                    }
                }
            }
        }

        binding.btnApplyServer.setOnClickListener {
            val targetMode = selectedSyncServerMode()
            val url = binding.etSyncServerUrl.text?.toString()?.trim() ?: ""
            binding.btnApplyServer.isEnabled = false
            binding.btnApplyServer.text = "Switching..."
            repo.switchServer(targetMode, url) { ok, msg ->
                _binding?.btnApplyServer?.isEnabled = true
                _binding?.btnApplyServer?.text = "Apply & Sync"
                _binding?.root?.let { root ->
                    Snackbar.make(root, msg, if (ok) Snackbar.LENGTH_SHORT else Snackbar.LENGTH_LONG).show()
                }
            }
        }
    }

    override fun onDestroyView() {
        pendingSearch?.let { searchHandler.removeCallbacks(it) }
        (activity as? MainActivity)?.repo?.removeListener(repoListener)
        _binding = null
        super.onDestroyView()
    }

    private fun renderExpiry() {
        val b = _binding ?: return
        val repo = (activity as? MainActivity)?.repo ?: return
        val batches = repo.cachedPack?.expiryBatches ?: emptyList()

        val filtered = batches.filter { ex ->
            val matchBucket = expiryBucketFilter == null || ex.expiryBucket == expiryBucketFilter
            val matchQ = expiryQuery.isEmpty() ||
                ex.productName.lowercase().contains(expiryQuery) ||
                ex.productCode.lowercase().contains(expiryQuery) ||
                ex.batchNumber.lowercase().contains(expiryQuery)
            matchBucket && matchQ
        }

        b.tvExpiryHeader.text = "Near-Expiry Liquidation Stock (${filtered.size} batches)"
        b.tvNoExpiry.visibility = if (filtered.isEmpty()) View.VISIBLE else View.GONE
        expiryAdapter.submitList(filtered)

        val e30 = batches.count { it.expiryBucket == "0-30 days" }
        val e60 = batches.count { it.expiryBucket == "31-60 days" }
        val e90 = batches.count { it.expiryBucket == "61-90 days" }
        b.composeExpiryBar.setContent {
            AaradhyaTheme {
                StackedBreakdownBarCard(
                    title = "Near-Expiry Urgency Breakdown (${batches.size} batches)",
                    slices = listOf(
                        ChartSlice("0–30d", e30.toDouble(), "$e30", AaradhyaPalette.Bad),
                        ChartSlice("31–60d", e60.toDouble(), "$e60", AaradhyaPalette.Warn),
                        ChartSlice("61–90d", e90.toDouble(), "$e90", AaradhyaPalette.Cobalt)
                    )
                )
            }
        }
    }

    private fun renderAll() {
        val b = _binding ?: return
        val repo = (activity as? MainActivity)?.repo ?: return
        b.syncProgress.visibility = if (repo.isSyncing) View.VISIBLE else View.GONE
        b.btnSyncNow.isEnabled = !repo.isSyncing

        val pack = repo.cachedPack
        val meta = if (pack != null) "Cutoff ${pack.cutoffDate} • " else ""
        b.tvSyncSummary.text = "$meta${repo.lastSyncMessage}"
        b.tvActiveServerInfo.text = "Active: ${repo.prefs.serverMode.label} (${repo.prefs.serverUrl})"

        val user = repo.getCurrentUser()
        val isImp = !user?.impersonatedByUsername.isNullOrBlank()
        val rawCandidates = pack?.impersonatableUsers ?: emptyList()
        impCandidates = rawCandidates.filter { it.username != user?.username }
        val showAdminCard = isImp || (user?.role == "Administrator" && impCandidates.isNotEmpty())
        b.cardAdminImpersonate.visibility = if (showAdminCard) View.VISIBLE else View.GONE
        b.btnStopImpersonateCard.visibility = if (isImp) View.VISIBLE else View.GONE
        if (showAdminCard) {
            val labels = impCandidates.map { "${it.displayName} (${it.username} · ${it.role})" }
            b.actvImpUser.setAdapter(
                ArrayAdapter(requireContext(), android.R.layout.simple_dropdown_item_1line, labels)
            )
            if (selectedImpUsername == null && impCandidates.isNotEmpty()) {
                selectedImpUsername = impCandidates.first().username
                b.actvImpUser.setText(labels.first(), false)
            }
        }

        renderExpiry()

        val actList = pack?.recentActivity ?: emptyList()
        b.tvNoRecentActivity.visibility = if (actList.isEmpty()) View.VISIBLE else View.GONE
        activityAdapter.submitList(actList)

        outboxAdapter.submitList(repo.getOutbox())

        val sum = pack?.associateSummary
        val sc = pack?.scorecardRows ?: emptyList()
        b.tvScorecardBody.text = buildString {
            if (sum != null) {
                val ms = sum.milestones
                val mTgt = (ms.monthlyTarget ?: sum.salesTargetAssigned)?.let { MobileDbHelper.formatInr(it) } ?: "Not Set"
                val mAch = MobileDbHelper.formatInr(ms.monthlyAchieved)
                val mPct = (ms.monthlyPct ?: sum.targetAchievementPct)?.let { "$it%" } ?: "N/A"
                val qTgt = ms.quarterlyTarget?.let { MobileDbHelper.formatInr(it) } ?: "Not Set"
                val qAch = MobileDbHelper.formatInr(ms.quarterlyAchieved)
                val qPct = ms.quarterlyPct?.let { "$it%" } ?: "N/A"
                val fyTgt = ms.fyTarget?.let { MobileDbHelper.formatInr(it) } ?: "Not Set"
                val fyAch = MobileDbHelper.formatInr(ms.fyAchieved)
                val fyPct = ms.fyPct?.let { "$it%" } ?: "N/A"
                append("${sum.associateName} • ${ms.scopeMode} (${sum.todayDate})\n")
                append("Today's Assigned: ${sum.todayAssignedTotal} • Status: ${sum.visitsCompletedTillToday} Done vs ${sum.visitsDueNotCompleted} Due\n")
                append("Visit Success %: ${sum.visitSuccessPct}% (${sum.productiveVisitsCount} orders from visits)\n")
                append("Monthly (${ms.monthLabel}): $mAch / $mTgt ($mPct)\n")
                append("Quarterly (${ms.quarterLabel}): $qAch / $qTgt ($qPct)\n")
                append("FY Milestone (${ms.fyLabel}): $fyAch / $fyTgt ($fyPct)\n\n")
            }
            if (sc.isEmpty() && sum == null) {
                append("No Rep Scorecard row assigned for your user in this snapshot.")
            } else if (sc.isNotEmpty()) {
                append(sc.joinToString("\n\n"))
            }
        }
    }

    private class ExpiryAdapter : ListAdapter<ExpiryBatchItem, ExpiryAdapter.VH>(DIFF) {
        class VH(val b: ItemExpiryBinding) : RecyclerView.ViewHolder(b.root)

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH =
            VH(ItemExpiryBinding.inflate(LayoutInflater.from(parent.context), parent, false))

        override fun onBindViewHolder(holder: VH, position: Int) {
            val ex = getItem(position)
            val ctx = holder.b.root.context
            holder.b.tvExpName.text = ex.productName
            val dTxt = ex.daysToExpiry?.let { "${it}d left" } ?: ex.expiryBucket
            holder.b.tvExpBadge.text = "${ex.expiryBucket} · $dTxt"

            val (bg, fg) = when (ex.expiryBucket) {
                "0-30 days" -> R.color.status_bad_bg to R.color.status_bad
                "31-60 days" -> R.color.status_warn_bg to R.color.status_warn
                else -> R.color.status_ok_bg to R.color.status_ok
            }
            holder.b.tvExpBadge.backgroundTintList = ColorStateList.valueOf(ContextCompat.getColor(ctx, bg))
            holder.b.tvExpBadge.setTextColor(ContextCompat.getColor(ctx, fg))

            val qtyStr = if (ex.quantity % 1.0 == 0.0) ex.quantity.toInt().toString() else ex.quantity.toString()
            holder.b.tvExpQty.text = "$qtyStr ${ex.unit}".trim()
            holder.b.tvExpBatch.text = "${ex.batchNumber} · ${ex.expiryDate}"
        }

        companion object {
            private val DIFF = object : DiffUtil.ItemCallback<ExpiryBatchItem>() {
                override fun areItemsTheSame(a: ExpiryBatchItem, b: ExpiryBatchItem) =
                    a.productCode == b.productCode && a.batchNumber == b.batchNumber && a.expiryDate == b.expiryDate
                override fun areContentsTheSame(a: ExpiryBatchItem, b: ExpiryBatchItem) = a == b
            }
        }
    }

    private class OutboxAdapter(
        private val onRetry: () -> Unit,
        private val onDiscard: (OutboxItem) -> Unit
    ) : ListAdapter<OutboxItem, OutboxAdapter.VH>(DIFF) {

        class VH(val b: ItemSimpleRowBinding) : RecyclerView.ViewHolder(b.root)

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH =
            VH(ItemSimpleRowBinding.inflate(LayoutInflater.from(parent.context), parent, false))

        override fun onBindViewHolder(holder: VH, position: Int) {
            val item = getItem(position)
            val hasErr = item.lastError.isNotBlank()
            holder.b.tvRowTitle.text = "${item.entityType.uppercase()} · ${if (hasErr) "Rejected" else "Queued"}"
            holder.b.tvRowSub.text = "${item.queuedAt}\n${item.payloadJson.take(120)}"
            if (hasErr) {
                holder.b.tvRowErr.text = item.lastError
                holder.b.tvRowErr.visibility = View.VISIBLE
            } else {
                holder.b.tvRowErr.visibility = View.GONE
            }
            holder.b.rowActions.visibility = View.VISIBLE
            holder.b.btnRowRetry.setOnClickListener { onRetry() }
            holder.b.btnRowDiscard.setOnClickListener { onDiscard(item) }
        }

        companion object {
            private val DIFF = object : DiffUtil.ItemCallback<OutboxItem>() {
                override fun areItemsTheSame(a: OutboxItem, b: OutboxItem) = a.clientUuid == b.clientUuid
                override fun areContentsTheSame(a: OutboxItem, b: OutboxItem) = a == b
            }
        }
    }
}
