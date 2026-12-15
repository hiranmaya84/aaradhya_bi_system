package com.aaradhya.fieldcompanion.ui

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.ColorStateList
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.location.Location
import android.location.LocationManager
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.util.Base64
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat
import androidx.fragment.app.Fragment
import androidx.recyclerview.widget.DiffUtil
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.ListAdapter
import androidx.recyclerview.widget.RecyclerView
import com.aaradhya.fieldcompanion.R
import com.aaradhya.fieldcompanion.data.MobileDbHelper
import com.aaradhya.fieldcompanion.databinding.BottomsheetChemistDetailBinding
import com.aaradhya.fieldcompanion.databinding.BottomsheetOrderCartBinding
import com.aaradhya.fieldcompanion.databinding.FragmentChemistsBinding
import com.aaradhya.fieldcompanion.databinding.ItemChemistBinding
import com.aaradhya.fieldcompanion.model.CatalogSkuItem
import com.aaradhya.fieldcompanion.model.ChemistItem
import com.aaradhya.fieldcompanion.model.FieldOpsCalculator
import com.google.android.material.bottomsheet.BottomSheetDialog
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.snackbar.Snackbar
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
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
    private var onImagePickedCallback: ((String) -> Unit)? = null

    private val pickProofLauncher = registerForActivityResult(
        ActivityResultContracts.GetContent()
    ) { uri ->
        if (uri != null) {
            val b64 = encodeResizedJpegB64(uri)
            if (b64.isNotBlank()) onImagePickedCallback?.invoke(b64)
        }
    }

    private fun encodeResizedJpegB64(uri: Uri): String {
        return try {
            val stream = requireContext().contentResolver.openInputStream(uri) ?: return ""
            val bmp = stream.use { BitmapFactory.decodeStream(it) } ?: return ""
            val maxDim = 960
            val w = bmp.width
            val h = bmp.height
            val scaled = if (w > maxDim || h > maxDim) {
                val ratio = minOf(maxDim.toFloat() / w, maxDim.toFloat() / h)
                Bitmap.createScaledBitmap(bmp, (w * ratio).toInt().coerceAtLeast(1), (h * ratio).toInt().coerceAtLeast(1), true)
            } else {
                bmp
            }
            val bos = ByteArrayOutputStream()
            scaled.compress(Bitmap.CompressFormat.JPEG, 72, bos)
            "data:image/jpeg;base64," + Base64.encodeToString(bos.toByteArray(), Base64.NO_WRAP)
        } catch (_: Exception) {
            ""
        }
    }

    private val locationPermLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { _ -> }

    private fun currentBestLocation(): Location? {
        val ctx = context ?: return null
        val hasFine = ContextCompat.checkSelfPermission(ctx, Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED
        val hasCoarse = ContextCompat.checkSelfPermission(ctx, Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED
        if (!hasFine && !hasCoarse) {
            locationPermLauncher.launch(
                arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION)
            )
            return null
        }
        return try {
            val lm = ctx.getSystemService(Context.LOCATION_SERVICE) as? LocationManager ?: return null
            var best: Location? = null
            for (prov in listOf(LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER)) {
                val loc = try { lm.getLastKnownLocation(prov) } catch (_: SecurityException) { null }
                if (loc != null && (best == null || loc.time > best.time)) best = loc
            }
            best
        } catch (_: Exception) {
            null
        }
    }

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
        adapter = ChemistAdapter(
            onClick = { item -> showChemistSheet(item) },
            onQuickOrder = { item -> showOrderCartDialog(item) }
        )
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
            val (rwTier, rwNextAmt) = FieldOpsCalculator.calcRewardStatus(item.totalSales)
            val delivCnt = item.rewardDeliveredTiers.size
            val rwLine = if (rwTier >= 20) {
                "Reward Gifts: 20/20 Unlocked ($delivCnt Delivered • ₹20L Max Tier)"
            } else {
                "Reward Gifts: $rwTier/20 Unlocked ($delivCnt Delivered • ${MobileDbHelper.formatInr(rwNextAmt)} to ₹${rwTier + 1}L Gift)"
            }
            append("$rwLine\n")
            append("Overdue: $ovText\n")
            append("Risk Band: ${item.financialRiskBand}\n")
            if (item.storeLat != null && item.storeLng != null) {
                append("Store GPS: Pinned (${String.format("%.5f, %.5f", item.storeLat, item.storeLng)} · ${item.geofenceRadiusM}m)")
            } else {
                append("Store GPS: Not pinned yet (tap Pin Store GPS at shop)")
            }
        }
        sb.bsBtnPinGps.text = if (item.storeLat != null && item.storeLng != null) "Update Store GPS" else "Pin Store GPS"
        sb.bsBtnOrder.setOnClickListener {
            dlg.dismiss()
            showOrderCartDialog(item)
        }
        sb.bsBtnReceipt.setOnClickListener {
            dlg.dismiss()
            showReceiptCaptureDialog(item)
        }
        sb.bsBtnClaim.setOnClickListener {
            dlg.dismiss()
            showReturnClaimDialog(item)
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
            (activity as? MainActivity)?.jumpToChemistAction(item.code, R.id.nav_ledger_tasks)
        }
        sb.bsBtnPinGps.setOnClickListener {
            val loc = currentBestLocation()
            if (loc == null) {
                Snackbar.make(binding.root, "Location permission needed or GPS fix unavailable. Try again.", Snackbar.LENGTH_LONG).show()
                return@setOnClickListener
            }
            val lat = kotlin.math.round(loc.latitude * 1_000_000.0) / 1_000_000.0
            val lng = kotlin.math.round(loc.longitude * 1_000_000.0) / 1_000_000.0
            val payload = JSONObject()
                .put("customer_code", item.code)
                .put("store_lat", lat)
                .put("store_lng", lng)
                .put("geofence_radius_m", item.geofenceRadiusM)
            (activity as? MainActivity)?.repo?.queueOperation("store_gps", payload)
            dlg.dismiss()
            Snackbar.make(binding.root, "Pinned GPS ($lat, $lng) for ${item.customerName}.", Snackbar.LENGTH_SHORT).show()
        }
        sb.bsBtnNavigate.setOnClickListener {
            dlg.dismiss()
            val uri = if (item.storeLat != null && item.storeLng != null) {
                Uri.parse("geo:${item.storeLat},${item.storeLng}?q=${item.storeLat},${item.storeLng}(${Uri.encode(item.customerName)})")
            } else {
                Uri.parse("geo:0,0?q=${Uri.encode("${item.customerName} ${item.city} ${item.area}".trim())}")
            }
            startActivity(Intent(Intent.ACTION_VIEW, uri))
        }
        val (rwTierBtn, _) = FieldOpsCalculator.calcRewardStatus(item.totalSales)
        val nextUndelivered = (1..rwTierBtn).firstOrNull { !item.rewardDeliveredTiers.contains(it) }
        sb.bsBtnDeliverGift.visibility = if (nextUndelivered != null) View.VISIBLE else View.GONE
        if (nextUndelivered != null) {
            sb.bsBtnDeliverGift.text = "Mark Tier $nextUndelivered (₹${nextUndelivered}L) Gift Delivered"
            sb.bsBtnDeliverGift.setOnClickListener {
                val payload = JSONObject()
                    .put("customer_code", item.code)
                    .put("customer_name", item.customerName)
                    .put("tier_lacs", nextUndelivered)
                    .put("gift_label", "Tier $nextUndelivered (₹${nextUndelivered}L) Gift")
                    .put("notes", "Delivered via Android Companion")
                (activity as? MainActivity)?.repo?.queueOperation("reward_deliver", payload)
                dlg.dismiss()
                Snackbar.make(binding.root, "Marked Tier $nextUndelivered Gift delivered for ${item.customerName}.", Snackbar.LENGTH_SHORT).show()
            }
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
                ?: "Namaste {customer_name}, update from AAradhya Pharmaceuticals. Balance: {closing_balance}. Next visit: {next_visit_date}."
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

    private fun showOrderCartDialog(item: ChemistItem) {
        val repo = (activity as? MainActivity)?.repo ?: return
        val catalog = repo.cachedPack?.catalog ?: emptyList()
        if (catalog.isEmpty()) {
            Snackbar.make(binding.root, "Sync Field Pack with pro.csv catalog first to build SKU orders.", Snackbar.LENGTH_LONG).show()
            return
        }
        val cart = linkedMapOf<String, Pair<CatalogSkuItem, Double>>()
        val dlg = BottomSheetDialog(requireContext())
        val ob = BottomsheetOrderCartBinding.inflate(layoutInflater)
        ob.ocTitle.text = "Order Cart • ${item.customerName}"
        ob.ocSubtitle.text = "${item.code} • ${catalog.size} active Marg SKUs"
        ob.ocBtnClose.setOnClickListener { dlg.dismiss() }

        if (item.creditGuard.status != "none" && item.creditGuard.status != "OK" && item.creditGuard.warningMessage.isNotBlank()) {
            ob.ocCreditBanner.text = "Credit Guard: ${item.creditGuard.warningMessage}"
            ob.ocCreditBanner.visibility = View.VISIBLE
        }

        var filteredSkus: List<CatalogSkuItem> = catalog.take(60)
        fun refreshSpinner(q: String) {
            val lq = q.trim().lowercase()
            val clrOnly = ob.chipCartClearance.isChecked
            filteredSkus = catalog.filter {
                val mQ = lq.isBlank() || it.productName.lowercase().contains(lq) || it.productCode.lowercase().contains(lq)
                val mClr = !clrOnly || it.recommendedDiscountPct > 0.0 || it.nearExpiryFlag.isNotBlank()
                mQ && mClr
            }.take(60)
            val labels = filteredSkus.map { s ->
                val sch = if (s.dealQty > 0) " [${s.dealQty.toInt()}+${s.freeQty.toInt()}]" else ""
                val dsc = if (s.recommendedDiscountPct > 0.0) " • ${s.recommendedDiscountPct.toInt()}% OFF" else ""
                "${s.productName}$sch$dsc • PTR ${MobileDbHelper.formatInr(s.ratePtr)}"
            }
            ob.ocSpSku.adapter = ArrayAdapter(requireContext(), android.R.layout.simple_spinner_dropdown_item, labels)
        }
        refreshSpinner("")
        ob.chipCartClearance.setOnCheckedChangeListener { _, _ ->
            refreshSpinner(ob.ocEtSearch.text?.toString() ?: "")
        }
        ob.ocEtSearch.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, st: Int, c: Int, a: Int) = Unit
            override fun onTextChanged(s: CharSequence?, st: Int, b: Int, c: Int) = Unit
            override fun afterTextChanged(s: Editable?) = refreshSpinner(s?.toString() ?: "")
        })

        fun renderCartLines() {
            ob.ocCartLinesContainer.removeAllViews()
            if (cart.isEmpty()) {
                ob.ocTotalSummary.text = "Cart is empty. Select a SKU above and tap + Add SKU."
                return
            }
            var net = 0.0
            var totFree = 0.0
            val density = resources.displayMetrics.density
            cart.values.toList().forEach { (sku, qty) ->
                val fq = FieldOpsCalculator.calcSchemeFreeQty(qty, sku.dealQty, sku.freeQty, sku.halfScheme == 1)
                val disc = sku.recommendedDiscountPct
                val lineTot = qty * sku.ratePtr * (1.0 - disc / 100.0)
                net += lineTot
                totFree += fq
                val row = LinearLayout(requireContext()).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = android.view.Gravity.CENTER_VERTICAL
                    setPadding(0, (4 * density).toInt(), 0, (4 * density).toInt())
                }
                val infoTv = TextView(requireContext()).apply {
                    layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
                    val fStr = if (fq > 0) " + $fq FREE" else ""
                    val dStr = if (disc > 0.0) " (${disc.toInt()}% OFF)" else ""
                    text = "${sku.productName}$dStr\n${qty.toInt()}$fStr @ ${MobileDbHelper.formatInr(sku.ratePtr)} = ${MobileDbHelper.formatInr(lineTot)}"
                    setTextColor(ContextCompat.getColor(requireContext(), R.color.text_primary))
                    textSize = 12.5f
                }
                val btnMinus = com.google.android.material.button.MaterialButton(
                    requireContext(),
                    null,
                    com.google.android.material.R.attr.materialButtonOutlinedStyle
                ).apply {
                    text = "-"
                    minimumWidth = (36 * density).toInt()
                    setOnClickListener {
                        if (qty <= 1.0) cart.remove(sku.productCode) else cart[sku.productCode] = sku to (qty - 1.0)
                        renderCartLines()
                    }
                }
                val btnPlus = com.google.android.material.button.MaterialButton(
                    requireContext(),
                    null,
                    com.google.android.material.R.attr.materialButtonOutlinedStyle
                ).apply {
                    text = "+"
                    minimumWidth = (36 * density).toInt()
                    setOnClickListener {
                        cart[sku.productCode] = sku to (qty + 1.0)
                        renderCartLines()
                    }
                }
                row.addView(infoTv)
                row.addView(btnMinus)
                row.addView(btnPlus)
                ob.ocCartLinesContainer.addView(row)
            }
            val freeNote = if (totFree > 0) " (+$totFree Free)" else ""
            ob.ocTotalSummary.text = "${cart.size} SKUs$freeNote • Net ${MobileDbHelper.formatInr(net)}"
        }
        renderCartLines()

        ob.ocBtnAddSku.setOnClickListener {
            val sku = filteredSkus.getOrNull(ob.ocSpSku.selectedItemPosition) ?: return@setOnClickListener
            val qty = (ob.ocEtQty.text?.toString()?.toDoubleOrNull() ?: 0.0).coerceAtLeast(1.0)
            val prev = cart[sku.productCode]?.second ?: 0.0
            cart[sku.productCode] = sku to (prev + qty)
            renderCartLines()
        }
        ob.ocBtnSave.setOnClickListener {
            if (cart.isEmpty()) return@setOnClickListener
            submitOrderAndOptionallyShare(repo, item, cart, ob.ocEtNotes.text?.toString()?.trim() ?: "", shareWhatsapp = false)
            dlg.dismiss()
        }
        ob.ocBtnWhatsapp.setOnClickListener {
            if (cart.isEmpty()) return@setOnClickListener
            submitOrderAndOptionallyShare(repo, item, cart, ob.ocEtNotes.text?.toString()?.trim() ?: "", shareWhatsapp = true)
            dlg.dismiss()
        }
        dlg.setContentView(ob.root)
        dlg.show()
    }

    private fun submitOrderAndOptionallyShare(
        repo: com.aaradhya.fieldcompanion.sync.SyncRepository,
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
            linesTxt.append("- ${sku.productName}: ${qty.toInt()}").append(if (fq > 0) " + $fq FREE" else "").append(if (disc > 0.0) " (${disc.toInt()}% OFF)" else "").append(" @ ${MobileDbHelper.formatInr(sku.ratePtr)}\n")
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
        repo.queueOperation(
            "order_create",
            JSONObject()
                .put("order_date", LocalDate.now().toString())
                .put("customer_code", item.code)
                .put("customer_name", item.customerName)
                .put("lines", arr)
                .put("notes", notes)
        )
        _binding?.root?.let {
            Snackbar.make(it, "SKU Order (${MobileDbHelper.formatInr(net)}) saved offline!", Snackbar.LENGTH_SHORT).show()
        }
        if (shareWhatsapp) {
            val slip = "*Order Confirmation - Aaradhya Pharmaceuticals*\nParty: ${item.customerName}\nDate: ${LocalDate.now()}\n$linesTxt*Est. Net Value:* ${MobileDbHelper.formatInr(net)}"
            val norm = item.whatsappNumber.replace(Regex("\\D+"), "").let { if (it.length == 10) "91$it" else it }
            val url = if (norm.isNotBlank()) "https://wa.me/$norm?text=${URLEncoder.encode(slip, "UTF-8")}" else "https://wa.me/?text=${URLEncoder.encode(slip, "UTF-8")}"
            try { startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url))) } catch (_: Exception) {}
        }
        if ((activity as? MainActivity)?.isDeviceOnline() == true) repo.syncNow()
    }

    private fun showReceiptCaptureDialog(item: ChemistItem) {
        val repo = (activity as? MainActivity)?.repo ?: return
        val modes = listOf("UPI", "Cash", "Cheque", "NEFT")
        val density = resources.displayMetrics.density
        val pad = (18 * density).toInt()
        val container = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, (10 * density).toInt(), pad, (4 * density).toInt())
        }
        val spMode = Spinner(requireContext()).apply {
            adapter = ArrayAdapter(requireContext(), android.R.layout.simple_spinner_dropdown_item, modes)
        }
        val etAmt = EditText(requireContext()).apply {
            hint = "Collected Amount (INR)"
            inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL
        }
        val etRef = EditText(requireContext()).apply { hint = "UTR / Cheque Reference No" }
        val openBills = repo.cachedPack?.partyLedgers
            ?.firstOrNull { it.accountCode.equals(item.code, ignoreCase = true) }
            ?.openBills?.take(6) ?: emptyList()
        if (openBills.isNotEmpty()) {
            val lblBills = TextView(requireContext()).apply {
                text = "Select Pending Bills (Auto-Sum):"
                textSize = 12.5f
                setTextColor(ContextCompat.getColor(requireContext(), R.color.brand_primary))
            }
            container.addView(lblBills)
            val selectedBills = linkedMapOf<String, Double>()
            openBills.forEach { b ->
                val ref = b.vcn.ifBlank { b.voucher }
                val cb = android.widget.CheckBox(requireContext()).apply {
                    text = "$ref (${b.overdueDays}d) • ${MobileDbHelper.formatInr(b.outstandingBalance)}"
                    textSize = 12.5f
                    setOnCheckedChangeListener { _, isChecked ->
                        if (isChecked) selectedBills[ref] = b.outstandingBalance else selectedBills.remove(ref)
                        val sumAmt = selectedBills.values.sum()
                        if (sumAmt > 0.0) etAmt.setText(sumAmt.toInt().toString())
                        if (selectedBills.isNotEmpty()) etRef.setText("Bills: ${selectedBills.keys.joinToString(", ")}")
                    }
                }
                container.addView(cb)
            }
        }
        val etNotes = EditText(requireContext()).apply { hint = "Remarks (optional)" }
        var pickedB64 = ""
        val tvPhoto = TextView(requireContext()).apply { text = "No proof photo attached (optional)" }
        val btnPick = com.google.android.material.button.MaterialButton(requireContext()).apply {
            text = "Attach Photo Proof"
            setOnClickListener {
                onImagePickedCallback = { b64 ->
                    pickedB64 = b64
                    tvPhoto.text = "Proof photo ready (compressed JPEG)"
                }
                pickProofLauncher.launch("image/*")
            }
        }
        container.addView(spMode)
        container.addView(etAmt)
        container.addView(etRef)
        container.addView(btnPick)
        container.addView(tvPhoto)
        container.addView(etNotes)

        MaterialAlertDialogBuilder(requireContext())
            .setTitle("Payment Receipt: ${item.customerName}")
            .setView(container)
            .setNegativeButton("Cancel", null)
            .setPositiveButton("Save Receipt (Offline)") { _, _ ->
                val amt = etAmt.text?.toString()?.toDoubleOrNull() ?: 0.0
                if (amt <= 0.0) return@setPositiveButton
                repo.queueOperation(
                    "receipt_capture",
                    JSONObject()
                        .put("customer_code", item.code)
                        .put("customer_name", item.customerName)
                        .put("collected_date", LocalDate.now().toString())
                        .put("payment_mode", spMode.selectedItem?.toString() ?: "UPI")
                        .put("amount", amt)
                        .put("reference_no", etRef.text?.toString()?.trim() ?: "")
                        .put("attachment_b64", pickedB64)
                        .put("notes", etNotes.text?.toString()?.trim() ?: "")
                )
                _binding?.root?.let { Snackbar.make(it, "Receipt ${MobileDbHelper.formatInr(amt)} saved offline.", Snackbar.LENGTH_SHORT).show() }
                if ((activity as? MainActivity)?.isDeviceOnline() == true) repo.syncNow()
            }
            .show()
    }

    private fun showReturnClaimDialog(item: ChemistItem) {
        val repo = (activity as? MainActivity)?.repo ?: return
        val reasons = listOf("Expired", "Near Expiry", "Breakage", "Damaged")
        val density = resources.displayMetrics.density
        val pad = (18 * density).toInt()
        val container = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, (10 * density).toInt(), pad, (4 * density).toInt())
        }
        val etProd = EditText(requireContext()).apply { hint = "Product Code or Name" }
        val etBatch = EditText(requireContext()).apply { hint = "Batch Number" }
        val etExp = EditText(requireContext()).apply { hint = "Expiry (YYYY-MM or YYYY-MM-DD)" }
        val etQty = EditText(requireContext()).apply {
            hint = "Claim Qty"
            inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL
            setText("1")
        }
        val spReason = Spinner(requireContext()).apply {
            adapter = ArrayAdapter(requireContext(), android.R.layout.simple_spinner_dropdown_item, reasons)
        }
        var pickedB64 = ""
        val tvPhoto = TextView(requireContext()).apply { text = "No claim photo attached (optional)" }
        val btnPick = com.google.android.material.button.MaterialButton(requireContext()).apply {
            text = "Attach Expiry/Damage Photo"
            setOnClickListener {
                onImagePickedCallback = { b64 ->
                    pickedB64 = b64
                    tvPhoto.text = "Claim photo ready (compressed JPEG)"
                }
                pickProofLauncher.launch("image/*")
            }
        }
        container.addView(etProd)
        container.addView(etBatch)
        container.addView(etExp)
        container.addView(etQty)
        container.addView(spReason)
        container.addView(btnPick)
        container.addView(tvPhoto)

        MaterialAlertDialogBuilder(requireContext())
            .setTitle("Return / Expiry Claim: ${item.customerName}")
            .setView(container)
            .setNegativeButton("Cancel", null)
            .setPositiveButton("Save Claim (Offline)") { _, _ ->
                val pcode = etProd.text?.toString()?.trim() ?: ""
                val qty = etQty.text?.toString()?.toDoubleOrNull() ?: 0.0
                if (pcode.isBlank() || qty <= 0.0) return@setPositiveButton
                repo.queueOperation(
                    "return_claim",
                    JSONObject()
                        .put("customer_code", item.code)
                        .put("customer_name", item.customerName)
                        .put("claim_date", LocalDate.now().toString())
                        .put("product_code", pcode)
                        .put("product_name", pcode)
                        .put("batch_number", etBatch.text?.toString()?.trim() ?: "")
                        .put("expiry_date", etExp.text?.toString()?.trim() ?: "")
                        .put("qty", qty)
                        .put("reason", spReason.selectedItem?.toString() ?: "Expired")
                        .put("attachment_b64", pickedB64)
                )
                _binding?.root?.let { Snackbar.make(it, "Return claim saved offline.", Snackbar.LENGTH_SHORT).show() }
                if ((activity as? MainActivity)?.isDeviceOnline() == true) repo.syncNow()
            }
            .show()
    }

    private class ChemistAdapter(
        private val onClick: (ChemistItem) -> Unit,
        private val onQuickOrder: (ChemistItem) -> Unit
    ) :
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
            holder.b.btnCardQuickOrder.setOnClickListener { onQuickOrder(c) }
            holder.b.btnCardActions.setOnClickListener { onClick(c) }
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
