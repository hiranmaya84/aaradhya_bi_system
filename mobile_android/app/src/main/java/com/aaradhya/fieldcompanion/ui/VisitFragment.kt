package com.aaradhya.fieldcompanion.ui

import android.Manifest
import android.app.DatePickerDialog
import android.content.Context
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationManager
import android.os.Bundle
import android.text.InputType
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.ArrayAdapter
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.Spinner
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat
import androidx.fragment.app.Fragment
import androidx.recyclerview.widget.DiffUtil
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.ListAdapter
import androidx.recyclerview.widget.RecyclerView
import com.aaradhya.fieldcompanion.R
import com.aaradhya.fieldcompanion.data.MobileDbHelper
import com.aaradhya.fieldcompanion.databinding.FragmentVisitBinding
import com.aaradhya.fieldcompanion.databinding.ItemScheduledVisitBinding
import com.aaradhya.fieldcompanion.model.ChemistItem
import com.aaradhya.fieldcompanion.model.ScheduledVisitItem
import com.aaradhya.fieldcompanion.model.VisitTicketItem
import com.google.android.material.chip.Chip
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.snackbar.Snackbar
import org.json.JSONObject
import java.time.LocalDate
import java.util.Calendar

class VisitFragment : Fragment() {
    private var _binding: FragmentVisitBinding? = null
    private val binding get() = _binding!!
    private lateinit var visitsAdapter: SimpleRowAdapter
    private lateinit var schedAdapter: ScheduledVisitAdapter
    private lateinit var ticketAdapter: VisitTicketAdapter
    private var chemists: List<ChemistItem> = emptyList()
    private var selectedChemistCode: String? = null

    private val locationPermLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { _ -> }

    private fun tryAttachOptionalGps(payload: JSONObject) {
        val ctx = context ?: return
        val hasFine = ContextCompat.checkSelfPermission(ctx, Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED
        val hasCoarse = ContextCompat.checkSelfPermission(ctx, Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED
        if (!hasFine && !hasCoarse) return
        try {
            val lm = ctx.getSystemService(Context.LOCATION_SERVICE) as? LocationManager ?: return
            var best: Location? = null
            for (prov in listOf(LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER)) {
                val loc = try { lm.getLastKnownLocation(prov) } catch (_: SecurityException) { null }
                if (loc != null && (best == null || loc.time > best.time)) {
                    best = loc
                }
            }
            if (best != null) {
                payload.put("checkin_lat", kotlin.math.round(best.latitude * 1_000_000.0) / 1_000_000.0)
                payload.put("checkin_lng", kotlin.math.round(best.longitude * 1_000_000.0) / 1_000_000.0)
                payload.put("checkin_accuracy_m", best.accuracy.toDouble())
            }
        } catch (_: Exception) {
        }
    }

    private val repoListener: () -> Unit = { populateData() }

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        _binding = FragmentVisitBinding.inflate(inflater, container, false)
        return binding.root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        ticketAdapter = VisitTicketAdapter { item -> showUpdateTicketDialog(item) }
        binding.rvVisitTickets.layoutManager = LinearLayoutManager(requireContext())
        binding.rvVisitTickets.adapter = ticketAdapter

        schedAdapter = ScheduledVisitAdapter { item -> showUpdateOutcomeDialog(item) }
        binding.rvScheduledVisits.layoutManager = LinearLayoutManager(requireContext())
        binding.rvScheduledVisits.adapter = schedAdapter

        visitsAdapter = SimpleRowAdapter()
        binding.rvRecentVisits.layoutManager = LinearLayoutManager(requireContext())
        binding.rvRecentVisits.adapter = visitsAdapter

        binding.etNextFollowup.setOnClickListener {
            val cal = Calendar.getInstance()
            DatePickerDialog(
                requireContext(),
                { _, y, m, d ->
                    binding.etNextFollowup.setText(String.format("%04d-%02d-%02d", y, m + 1, d))
                },
                cal.get(Calendar.YEAR),
                cal.get(Calendar.MONTH),
                cal.get(Calendar.DAY_OF_MONTH)
            ).show()
        }

        binding.actvVisitChemist.setOnItemClickListener { _, _, position, _ ->
            val label = binding.actvVisitChemist.adapter.getItem(position)?.toString() ?: ""
            selectedChemistCode = chemists.firstOrNull { "${it.customerName} (${it.code})" == label }?.code
            updateVisitContextBanner()
        }

        binding.btnSaveVisit.setOnClickListener { saveVisit() }

        val ctx = requireContext()
        if (ContextCompat.checkSelfPermission(ctx, Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED &&
            ContextCompat.checkSelfPermission(ctx, Manifest.permission.ACCESS_COARSE_LOCATION) != PackageManager.PERMISSION_GRANTED
        ) {
            locationPermLauncher.launch(
                arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION)
            )
        }

        (activity as? MainActivity)?.repo?.addListener(repoListener)
        populateData()
    }

    override fun onDestroyView() {
        (activity as? MainActivity)?.repo?.removeListener(repoListener)
        _binding = null
        super.onDestroyView()
    }

    private fun populateData() {
        val b = _binding ?: return
        val repo = (activity as? MainActivity)?.repo ?: return
        chemists = repo.cachedPack?.customers ?: emptyList()

        val labels = chemists.map { "${it.customerName} (${it.code})" }
        b.actvVisitChemist.setAdapter(
            ArrayAdapter(requireContext(), android.R.layout.simple_dropdown_item_1line, labels)
        )

        val targetCode = repo.preselectedChemistCode ?: selectedChemistCode ?: chemists.firstOrNull()?.code
        repo.preselectedChemistCode = null
        val match = chemists.firstOrNull { it.code == targetCode }
        if (match != null) {
            selectedChemistCode = match.code
            b.actvVisitChemist.setText("${match.customerName} (${match.code})", false)
        }
        updateVisitContextBanner()

        val sum = repo.cachedPack?.associateSummary
        if (sum != null) {
            val ms = sum.milestones
            b.tvAssocHeader.text = "${sum.associateName.ifBlank { "Associate" }} • ${ms.scopeMode} (${sum.todayDate})"
            b.tvAssocTodayVisits.text =
                "Today's Assigned: ${sum.todayAssignedTotal} • Status: ${sum.visitsCompletedTillToday} Done vs ${sum.visitsDueNotCompleted} Due • Success: ${sum.visitSuccessPct}% (${sum.productiveVisitsCount} orders)"
            val mTgt = (ms.monthlyTarget ?: sum.salesTargetAssigned)?.let { MobileDbHelper.formatInr(it) } ?: "Not Set"
            val mAch = MobileDbHelper.formatInr(ms.monthlyAchieved)
            val mPct = (ms.monthlyPct ?: sum.targetAchievementPct)?.let { "$it%" } ?: "N/A"
            val qTgt = ms.quarterlyTarget?.let { MobileDbHelper.formatInr(it) } ?: "Not Set"
            val qAch = MobileDbHelper.formatInr(ms.quarterlyAchieved)
            val qPct = ms.quarterlyPct?.let { "$it%" } ?: "N/A"
            val fyTgt = ms.fyTarget?.let { MobileDbHelper.formatInr(it) } ?: "Not Set"
            val fyAch = MobileDbHelper.formatInr(ms.fyAchieved)
            val fyPct = ms.fyPct?.let { "$it%" } ?: "N/A"
            b.tvAssocTargetSummary.text =
                "Monthly (${ms.monthLabel}): $mAch / $mTgt ($mPct)\n" +
                "Quarterly Milestone (${ms.quarterLabel}): $qAch / $qTgt ($qPct)\n" +
                "FY Milestone (${ms.fyLabel}): $fyAch / $fyTgt ($fyPct)"
            val prog = (ms.monthlyPct ?: sum.targetAchievementPct ?: 0.0).toInt().coerceIn(0, 100)
            b.pbAssocTarget.progress = prog
            b.pbAssocTarget.visibility = if ((ms.monthlyPct ?: sum.targetAchievementPct) != null) View.VISIBLE else View.GONE
            b.tvAssocTodayList.text = if (sum.todayVisitItems.isEmpty()) {
                "No visits due today (${sum.todayDate})."
            } else {
                sum.todayVisitItems.take(5).joinToString("\n") {
                    "• ${it.customerName} (${it.customerCode}) — ${it.scheduledDate} [${it.status}]"
                }
            }
        } else {
            b.tvAssocHeader.text = "My Day & Target Progress"
            b.tvAssocTodayVisits.text = "Today's Assigned Visits: Sync pack"
            b.tvAssocTargetSummary.text = "Target Assigned vs Achieved: Sync pack"
            b.pbAssocTarget.visibility = View.GONE
            b.tvAssocTodayList.text = "Sync pack to view today's assigned visits and target progress."
        }

        val fmList = repo.cachedPack?.fastMovingItems ?: emptyList()
        b.tvFastMovingList.text = if (fmList.isEmpty()) {
            "No fast-moving SKUs synced yet (sync Inventory Intelligence once)."
        } else {
            fmList.take(12).joinToString("\n") { fm ->
                val cov = fm.stockCoverageDays?.let { " • Cov ${it}d" } ?: ""
                "• ${fm.productName} (${fm.salesDays90d}d active) — Sold ${fm.salesQty90d.toInt()} ${fm.unit} • Stock ${fm.closingQty.toInt()}$cov"
            }
        }

        val ticketList = repo.cachedPack?.visitTickets ?: emptyList()
        b.tvNoVisitTickets.visibility = if (ticketList.isEmpty()) View.VISIBLE else View.GONE
        ticketAdapter.submitList(ticketList)

        val schedList = repo.cachedPack?.scheduledVisits ?: emptyList()
        b.tvNoSchedVisits.visibility = if (schedList.isEmpty()) View.VISIBLE else View.GONE
        schedAdapter.submitList(schedList)
        visitsAdapter.submitList(repo.cachedPack?.recentVisits ?: emptyList())
    }

    private fun showUpdateTicketDialog(item: VisitTicketItem) {
        val repo = (activity as? MainActivity)?.repo ?: return
        val statusOpts = listOf("Completed", "In Progress", "Missed", "Rescheduled")
        val outcomeOpts = listOf(
            "Order received",
            "Payment promised",
            "Follow-up required",
            "Owner unavailable",
            "No order"
        )
        val density = resources.displayMetrics.density
        val pad = (18 * density).toInt()
        val container = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, (10 * density).toInt(), pad, (4 * density).toInt())
        }
        val spStatus = Spinner(requireContext()).apply {
            adapter = ArrayAdapter(requireContext(), android.R.layout.simple_spinner_dropdown_item, statusOpts)
        }
        val spOutcome = Spinner(requireContext()).apply {
            adapter = ArrayAdapter(requireContext(), android.R.layout.simple_spinner_dropdown_item, outcomeOpts)
        }
        val etVal = EditText(requireContext()).apply {
            hint = "Order Value (INR)"
            inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL
            setText(item.orderValue.toString())
        }
        val etNotes = EditText(requireContext()).apply {
            hint = "Ticket outcome notes / order details"
            setText(item.notes)
        }
        container.addView(spStatus)
        container.addView(spOutcome)
        container.addView(etVal)
        container.addView(etNotes)

        MaterialAlertDialogBuilder(requireContext())
            .setTitle("Ticket #${item.ticketId}: ${item.customerName}")
            .setMessage("Visit Date: ${item.scheduledDate} • Gap: ${item.gapDays}d • Associate: ${item.associateName}")
            .setView(container)
            .setNegativeButton("Cancel", null)
            .setPositiveButton("Update Ticket (Offline)") { _, _ ->
                val st = spStatus.selectedItem?.toString() ?: "Completed"
                val out = spOutcome.selectedItem?.toString() ?: "Order received"
                val ordVal = etVal.text?.toString()?.toDoubleOrNull() ?: 0.0
                val notes = etNotes.text?.toString()?.trim() ?: ""
                val payload = JSONObject()
                    .put("ticket_id", item.ticketId)
                    .put("status", st)
                    .put("visit_outcome", out)
                    .put("order_value", ordVal)
                    .put("notes", notes)
                tryAttachOptionalGps(payload)
                repo.queueOperation("ticket_update", payload)
                _binding?.root?.let {
                    Snackbar.make(
                        it,
                        "Ticket #${item.ticketId} saved locally; next ticket spawns on sync.",
                        Snackbar.LENGTH_SHORT
                    ).show()
                }
                if ((activity as? MainActivity)?.isDeviceOnline() == true) {
                    repo.syncNow()
                }
            }
            .show()
    }

    private fun showUpdateOutcomeDialog(item: ScheduledVisitItem) {
        val repo = (activity as? MainActivity)?.repo ?: return
        val statusOpts = listOf("Completed", "Attempted", "Cancelled", "No-show")
        val outcomeOpts = listOf(
            "Order received",
            "Payment promised",
            "Follow-up required",
            "Owner unavailable",
            "No order"
        )
        val density = resources.displayMetrics.density
        val pad = (18 * density).toInt()
        val container = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, (10 * density).toInt(), pad, (4 * density).toInt())
        }
        val spStatus = Spinner(requireContext()).apply {
            adapter = ArrayAdapter(requireContext(), android.R.layout.simple_spinner_dropdown_item, statusOpts)
        }
        val spOutcome = Spinner(requireContext()).apply {
            adapter = ArrayAdapter(requireContext(), android.R.layout.simple_spinner_dropdown_item, outcomeOpts)
        }
        val etVal = EditText(requireContext()).apply {
            hint = "Order Value (INR)"
            inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL
            setText(item.orderValue.toString())
        }
        val etNotes = EditText(requireContext()).apply {
            hint = "Visit outcome notes / order details"
            setText(item.notes)
        }
        container.addView(spStatus)
        container.addView(spOutcome)
        container.addView(etVal)
        container.addView(etNotes)

        MaterialAlertDialogBuilder(requireContext())
            .setTitle("Visit Outcome: ${item.customerName}")
            .setMessage("Scheduled: ${item.visitDate} • ${item.purpose} (${item.scheduleSource})")
            .setView(container)
            .setNegativeButton("Cancel", null)
            .setPositiveButton("Save Outcome (Offline)") { _, _ ->
                val st = spStatus.selectedItem?.toString() ?: "Completed"
                val out = spOutcome.selectedItem?.toString() ?: "Order received"
                val ordVal = etVal.text?.toString()?.toDoubleOrNull() ?: 0.0
                val notes = etNotes.text?.toString()?.trim() ?: ""
                val payload = JSONObject()
                    .put("visit_id", item.visitId)
                    .put("status", st)
                    .put("outcome", out)
                    .put("order_value", ordVal)
                    .put("notes", notes)
                tryAttachOptionalGps(payload)
                repo.queueOperation("visit_update", payload)
                _binding?.root?.let {
                    Snackbar.make(
                        it,
                        "Visit #${item.visitId} outcome ($out) saved offline & queued.",
                        Snackbar.LENGTH_SHORT
                    ).show()
                }
                if ((activity as? MainActivity)?.isDeviceOnline() == true) {
                    repo.syncNow()
                }
            }
            .show()
    }

    private fun updateVisitContextBanner() {
        val b = _binding ?: return
        val repo = (activity as? MainActivity)?.repo ?: return
        val match = chemists.firstOrNull { it.code == selectedChemistCode }
        if (match == null) {
            b.tvVisitContext.visibility = View.GONE
            return
        }
        val dueTxt = if (match.reconciliationStatus == "Reconciled") {
            MobileDbHelper.formatInr(match.verifiedOverdue)
        } else {
            "Disabled (${match.reconciliationStatus})"
        }
        val urgentExp = (repo.cachedPack?.expiryBatches ?: emptyList())
            .filter { it.expiryBucket == "0-30 days" }
            .take(3)
            .joinToString(", ") { "${it.productName} (${it.daysToExpiry ?: "-"}d)" }
        b.tvVisitContext.text = buildString {
            append("${match.area.ifBlank { match.city.ifBlank { "Beat" } }} • Last order: ${match.daysSince}d ago • Verified dues: $dueTxt\n")
            append("Party Status: ${match.assignmentStatus}")
            if (match.topSkus.isNotEmpty()) {
                append("\nTop SKUs bought: ${match.topSkus.take(4).joinToString(", ")}")
            }
            if (urgentExp.isNotBlank()) {
                append("\nUrgent 0–30d Pitch: $urgentExp")
            }
        }
        b.tvVisitContext.visibility = View.VISIBLE
    }

    private fun selectedChipText(group: com.google.android.material.chip.ChipGroup, fallback: String): String {
        val id = group.checkedChipId
        val chip = group.findViewById<Chip>(id)
        return chip?.text?.toString() ?: fallback
    }

    private fun saveVisit() {
        val b = _binding ?: return
        val repo = (activity as? MainActivity)?.repo ?: return
        val typedText = b.actvVisitChemist.text?.toString()?.trim() ?: ""
        val chosen = chemists.firstOrNull {
            it.code == selectedChemistCode || "${it.customerName} (${it.code})" == typedText
        }
        if (chosen == null) {
            Snackbar.make(b.root, "Select a valid chemist first.", Snackbar.LENGTH_SHORT).show()
            return
        }

        val purpose = selectedChipText(b.chipsPurpose, "Order collection")
        val outcome = selectedChipText(b.chipsOutcome, "Order received")
        val orderVal = b.etOrderValue.text?.toString()?.toDoubleOrNull() ?: 0.0
        val nextFup = b.etNextFollowup.text?.toString()?.trim()?.takeIf { it.isNotEmpty() }
        val notes = b.etVisitNotes.text?.toString()?.trim() ?: ""

        val payload = JSONObject()
            .put("visit_date", LocalDate.now().toString())
            .put("customer_code", chosen.code)
            .put("customer_name", chosen.customerName)
            .put("purpose", purpose)
            .put("status", "Completed")
            .put("outcome", outcome)
            .put("order_value", orderVal)
            .put("priority", "Medium")
            .put("notes", notes)
            .put("territory", chosen.territory)
        if (nextFup != null) payload.put("next_followup", nextFup)
        tryAttachOptionalGps(payload)

        repo.queueOperation("visit", payload)
        b.etVisitNotes.setText("")
        b.etOrderValue.setText("0")
        b.etNextFollowup.setText("")
        Snackbar.make(b.root, "Visit queued in local outbox.", Snackbar.LENGTH_SHORT).show()

        if ((activity as? MainActivity)?.isDeviceOnline() == true) {
            repo.syncNow()
        }
    }

    private class ScheduledVisitAdapter(private val onUpdate: (ScheduledVisitItem) -> Unit) :
        ListAdapter<ScheduledVisitItem, ScheduledVisitAdapter.VH>(DIFF) {

        class VH(val b: ItemScheduledVisitBinding) : RecyclerView.ViewHolder(b.root)

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH =
            VH(ItemScheduledVisitBinding.inflate(LayoutInflater.from(parent.context), parent, false))

        override fun onBindViewHolder(holder: VH, position: Int) {
            val v = getItem(position)
            holder.b.tvSvStore.text = "${v.customerName} (${v.customerCode})"
            holder.b.tvSvBadge.text = "${v.visitDate} · ${v.status}"
            holder.b.tvSvMeta.text = "${v.purpose} • ${v.scheduleSource} • Rep: ${v.representative}"
            holder.b.btnSvUpdate.setOnClickListener { onUpdate(v) }
        }

        companion object {
            private val DIFF = object : DiffUtil.ItemCallback<ScheduledVisitItem>() {
                override fun areItemsTheSame(a: ScheduledVisitItem, b: ScheduledVisitItem) = a.visitId == b.visitId
                override fun areContentsTheSame(a: ScheduledVisitItem, b: ScheduledVisitItem) = a == b
            }
        }
    }

    private class VisitTicketAdapter(private val onUpdate: (VisitTicketItem) -> Unit) :
        ListAdapter<VisitTicketItem, VisitTicketAdapter.VH>(DIFF) {

        class VH(val b: ItemScheduledVisitBinding) : RecyclerView.ViewHolder(b.root)

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH =
            VH(ItemScheduledVisitBinding.inflate(LayoutInflater.from(parent.context), parent, false))

        override fun onBindViewHolder(holder: VH, position: Int) {
            val t = getItem(position)
            holder.b.tvSvStore.text = "Ticket #${t.ticketId} · ${t.customerName}"
            holder.b.tvSvBadge.text = "${t.scheduledDate} · Gap ${t.gapDays}d"
            holder.b.tvSvMeta.text = "${t.customerCode} • Associate: ${t.associateName} • ${t.status}"
            holder.b.btnSvUpdate.text = "Update Outcome"
            holder.b.btnSvUpdate.setOnClickListener { onUpdate(t) }
        }

        companion object {
            private val DIFF = object : DiffUtil.ItemCallback<VisitTicketItem>() {
                override fun areItemsTheSame(a: VisitTicketItem, b: VisitTicketItem) = a.ticketId == b.ticketId
                override fun areContentsTheSame(a: VisitTicketItem, b: VisitTicketItem) = a == b
            }
        }
    }
}
