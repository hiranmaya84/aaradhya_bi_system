package com.aaradhya.fieldcompanion.ui

import android.Manifest
import android.app.DatePickerDialog
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationManager
import android.net.Uri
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
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.platform.ViewCompositionStrategy
import androidx.core.content.ContextCompat
import androidx.fragment.app.Fragment
import com.aaradhya.fieldcompanion.data.MobileDbHelper
import com.aaradhya.fieldcompanion.model.CatalogSkuItem
import com.aaradhya.fieldcompanion.model.ChemistItem
import com.aaradhya.fieldcompanion.model.FieldOpsCalculator
import com.aaradhya.fieldcompanion.model.ScheduledVisitItem
import com.aaradhya.fieldcompanion.model.VisitTicketItem
import com.aaradhya.fieldcompanion.sync.SyncRepository
import com.aaradhya.fieldcompanion.ui.compose.ComposeOrderCartSheet
import com.aaradhya.fieldcompanion.ui.compose.VisitAndOrderScreen
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaTheme
import com.google.android.material.bottomsheet.BottomSheetDialog
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.snackbar.Snackbar
import org.json.JSONArray
import org.json.JSONObject
import java.net.URLEncoder
import java.time.LocalDate
import java.util.Calendar

class VisitFragment : Fragment() {
    private var tick by mutableIntStateOf(0)
    private var selectedChemistCode by mutableStateOf<String?>(null)

    private val locationPermLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { _ -> }

    private val repoListener: () -> Unit = {
        val repo = (activity as? MainActivity)?.repo
        val pre = repo?.preselectedChemistCode
        if (!pre.isNullOrBlank()) {
            selectedChemistCode = pre
            repo.preselectedChemistCode = null
        }
        tick++
    }

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        val act = activity as? MainActivity
        val repo = act?.repo
        val pre = repo?.preselectedChemistCode
        if (!pre.isNullOrBlank()) {
            selectedChemistCode = pre
            repo.preselectedChemistCode = null
        }

        val ctx = requireContext()
        if (ContextCompat.checkSelfPermission(ctx, Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED &&
            ContextCompat.checkSelfPermission(ctx, Manifest.permission.ACCESS_COARSE_LOCATION) != PackageManager.PERMISSION_GRANTED
        ) {
            locationPermLauncher.launch(
                arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION)
            )
        }

        return ComposeView(ctx).apply {
            setViewCompositionStrategy(ViewCompositionStrategy.DisposeOnViewTreeLifecycleDestroyed)
            setContent {
                @Suppress("UNUSED_VARIABLE")
                val version = tick
                AaradhyaTheme {
                    VisitAndOrderScreen(
                        pack = repo?.cachedPack,
                        selectedChemistCode = selectedChemistCode,
                        onSelectChemist = { code -> selectedChemistCode = code },
                        onOpenOrderCart = { chemist -> openOrderCart(chemist) },
                        onPickFollowupDate = { cb -> showDatePicker(cb) },
                        onSaveVisit = { chemist, purpose, outcome, orderVal, nextFup, notes ->
                            saveVisit(chemist, purpose, outcome, orderVal, nextFup, notes)
                        },
                        onClickTicket = { ticket -> showUpdateTicketDialog(ticket) },
                        onClickScheduledVisit = { sv -> showUpdateOutcomeDialog(sv) }
                    )
                }
            }
        }
    }

    override fun onStart() {
        super.onStart()
        val repo = (activity as? MainActivity)?.repo
        val pre = repo?.preselectedChemistCode
        if (!pre.isNullOrBlank()) {
            selectedChemistCode = pre
            repo.preselectedChemistCode = null
        }
        repo?.addListener(repoListener)
        tick++
    }

    override fun onStop() {
        (activity as? MainActivity)?.repo?.removeListener(repoListener)
        super.onStop()
    }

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

    private fun showDatePicker(onPicked: (String) -> Unit) {
        val cal = Calendar.getInstance()
        DatePickerDialog(
            requireContext(),
            { _, y, m, d -> onPicked(String.format("%04d-%02d-%02d", y, m + 1, d)) },
            cal.get(Calendar.YEAR),
            cal.get(Calendar.MONTH),
            cal.get(Calendar.DAY_OF_MONTH)
        ).show()
    }

    private fun openOrderCart(item: ChemistItem) {
        val repo = (activity as? MainActivity)?.repo ?: return
        val catalog = repo.cachedPack?.catalog ?: emptyList()
        if (catalog.isEmpty()) {
            view?.let {
                Snackbar.make(it, "Sync Field Pack with catalog first to build SKU orders.", Snackbar.LENGTH_LONG).show()
            }
            return
        }
        val dlg = BottomSheetDialog(requireContext())
        val composeCart = ComposeView(requireContext()).apply {
            setContent {
                AaradhyaTheme {
                    ComposeOrderCartSheet(
                        chemist = item,
                        catalog = catalog,
                        onClose = { dlg.dismiss() },
                        onSubmit = { builtCart, orderNotes, shareWa ->
                            submitOrderAndOptionallyShare(repo, item, builtCart, orderNotes, shareWa)
                            dlg.dismiss()
                        }
                    )
                }
            }
        }
        dlg.setContentView(composeCart)
        dlg.show()
    }

    private fun submitOrderAndOptionallyShare(
        repo: SyncRepository,
        item: ChemistItem,
        cart: Map<String, Pair<CatalogSkuItem, Double>>,
        notes: String,
        shareWhatsapp: Boolean
    ) {
        val arr = JSONArray()
        var net = 0.0
        val linesTxt = StringBuilder()
        cart.values.forEach { (sku, qty) ->
            val fq = FieldOpsCalculator.calcSchemeFreeQty(qty, sku.dealQty, sku.freeQty, sku.halfScheme == 1)
            val disc = sku.recommendedDiscountPct
            net += qty * sku.ratePtr * (1.0 - disc / 100.0)
            linesTxt.append("- ${sku.productName}: ${qty.toInt()}")
                .append(if (fq > 0) " + $fq FREE" else "")
                .append(if (disc > 0.0) " (${disc.toInt()}% OFF)" else "")
                .append(" @ ${MobileDbHelper.formatInr(sku.ratePtr)}\n")
            arr.put(
                JSONObject()
                    .put("product_code", sku.productCode)
                    .put("product_name", sku.productName)
                    .put("qty", qty)
                    .put("free_qty", fq)
                    .put("discount_pct", disc)
                    .put("scheme_label", if (sku.dealQty > 0) "${sku.dealQty.toInt()}+${sku.freeQty.toInt()}" else "")
                    .put("rate_ptr", sku.ratePtr)
            )
        }
        val payload = JSONObject()
            .put("customer_code", item.code)
            .put("customer_name", item.customerName)
            .put("order_date", LocalDate.now().toString())
            .put("items", arr)
            .put("notes", notes)
        tryAttachOptionalGps(payload)
        repo.queueOperation("field_order", payload)
        view?.let {
            Snackbar.make(it, "Order queued (${cart.size} SKUs • ${MobileDbHelper.formatInr(net)}).", Snackbar.LENGTH_SHORT).show()
        }
        if ((activity as? MainActivity)?.isDeviceOnline() == true) repo.syncNow()

        if (shareWhatsapp) {
            val waNum = com.aaradhya.fieldcompanion.model.FieldOpsCalculator.normalizeWhatsappPhone(item.whatsappNumber)
            val msg = "Order Summary for ${item.customerName}:\n$linesTxt\nNet Est: ${MobileDbHelper.formatInr(net)}"
            val uri = if (waNum.isNotBlank()) {
                Uri.parse("https://wa.me/$waNum?text=${URLEncoder.encode(msg, "UTF-8")}")
            } else {
                Uri.parse("https://wa.me/?text=${URLEncoder.encode(msg, "UTF-8")}")
            }
            try {
                startActivity(Intent(Intent.ACTION_VIEW, uri))
            } catch (_: Exception) {
            }
        }
    }

    private fun saveVisit(
        chosen: ChemistItem,
        purpose: String,
        outcome: String,
        orderVal: Double,
        nextFup: String?,
        notes: String
    ) {
        val repo = (activity as? MainActivity)?.repo ?: return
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
        view?.let {
            Snackbar.make(it, "Visit queued in local outbox.", Snackbar.LENGTH_SHORT).show()
        }
        if ((activity as? MainActivity)?.isDeviceOnline() == true) {
            repo.syncNow()
        }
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
                view?.let {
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
                view?.let {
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
}
