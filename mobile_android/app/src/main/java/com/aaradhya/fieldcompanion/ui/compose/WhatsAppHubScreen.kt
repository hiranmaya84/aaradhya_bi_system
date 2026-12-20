package com.aaradhya.fieldcompanion.ui.compose

import android.content.Intent
import android.graphics.BitmapFactory
import android.net.Uri
import android.util.Base64
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.QrCode2
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Send
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.aaradhya.fieldcompanion.model.MessagingAudienceItem
import com.aaradhya.fieldcompanion.model.MessagingAudienceResult
import com.aaradhya.fieldcompanion.model.MessagingOverview
import com.aaradhya.fieldcompanion.model.MessagingRuleItem
import com.aaradhya.fieldcompanion.model.MessagingTemplateFullItem
import com.aaradhya.fieldcompanion.model.WahaStatusInfo
import com.aaradhya.fieldcompanion.sync.SyncRepository
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaPalette
import java.net.URLEncoder
import java.text.NumberFormat
import java.util.Locale

private fun formatInrCompact(amount: Double): String {
    val fmt = NumberFormat.getNumberInstance(Locale("en", "IN"))
    fmt.maximumFractionDigits = 0
    return "₹${fmt.format(amount)}"
}

@Composable
fun WhatsAppHubScreen(
    repo: SyncRepository,
    onDismiss: () -> Unit
) {
    val context = LocalContext.current
    var loading by remember { mutableStateOf(true) }
    var busyMsg by remember { mutableStateOf<String?>(null) }
    var bannerMsg by remember { mutableStateOf<String?>(null) }
    var bannerIsError by remember { mutableStateOf(false) }
    var overview by remember { mutableStateOf<MessagingOverview?>(null) }
    var selectedTab by remember { mutableIntStateOf(0) }

    // Campaign builder state
    var selectedCampaignType by remember { mutableStateOf("Payment Recovery") }
    var selectedSegment by remember { mutableStateOf("ALL") }
    var schemeDetails by remember { mutableStateOf("") }
    var offerSkus by remember { mutableStateOf("") }
    var minOverdueText by remember { mutableStateOf("0") }
    var audienceResult by remember { mutableStateOf<MessagingAudienceResult?>(null) }
    var filterOnlyMissingPhone by remember { mutableStateOf(false) }
    var showBatchConfirm by remember { mutableStateOf(false) }
    var previewStore by remember { mutableStateOf<MessagingAudienceItem?>(null) }

    // Gateway & QR state
    var qrBase64 by remember { mutableStateOf<String?>(null) }
    var wahaStatusOverride by remember { mutableStateOf<WahaStatusInfo?>(null) }
    var logFilter by remember { mutableStateOf("All") }

    // Rule & Template editors
    var editingRule by remember { mutableStateOf<MessagingRuleItem?>(null) }
    var showNewRuleDialog by remember { mutableStateOf(false) }
    var editingTemplate by remember { mutableStateOf<MessagingTemplateFullItem?>(null) }
    var showNewTemplateDialog by remember { mutableStateOf(false) }

    fun refreshAudience(campType: String = selectedCampaignType, seg: String = selectedSegment) {
        val segs = if (seg == "ALL") emptyList() else listOf(seg)
        val minOv = minOverdueText.toDoubleOrNull() ?: 0.0
        repo.buildMessagingAudience(
            campaignType = campType,
            segments = segs,
            areas = emptyList(),
            minOverdue = minOv,
            minDaysSince = 0,
            schemeDetails = schemeDetails,
            offerSkus = offerSkus
        ) { res, err ->
            if (res != null) {
                audienceResult = res
            } else if (err != null) {
                bannerMsg = err
                bannerIsError = true
            }
        }
    }

    fun reloadOverview(alsoAudience: Boolean = true) {
        loading = true
        repo.loadMessagingOverview { ov, err ->
            loading = false
            if (ov != null) {
                overview = ov
                wahaStatusOverride = ov.wahaStatus
                if (alsoAudience) refreshAudience()
            } else {
                bannerMsg = err ?: "Could not load WhatsApp Hub"
                bannerIsError = true
            }
        }
    }

    LaunchedEffect(Unit) {
        reloadOverview(alsoAudience = true)
    }

    val curOverview = overview
    val isRep = curOverview?.isRep == true
    val curWaha = wahaStatusOverride ?: curOverview?.wahaStatus ?: WahaStatusInfo()
    val tabs = if (isRep) listOf("My Queue", "Logs") else listOf("Campaigns", "Auto-Rules", "Templates", "Gateway & Log")
    if (selectedTab >= tabs.size) selectedTab = 0

    Surface(
        modifier = Modifier.fillMaxSize(),
        color = MaterialTheme.colorScheme.background
    ) {
        Scaffold(
            topBar = {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(AaradhyaPalette.CobaltDark)
                        .statusBarsPadding()
                        .padding(horizontal = 14.dp, vertical = 10.dp)
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                "WhatsApp Messaging Hub",
                                style = MaterialTheme.typography.titleMedium,
                                fontWeight = FontWeight.Bold,
                                color = Color.White
                            )
                            val stLabel = when (curWaha.status) {
                                "WORKING" -> "WAHA Connected ${curWaha.meName}".trim()
                                "SCAN_QR_CODE" -> "WAHA Needs QR Scan"
                                else -> "Gateway: ${curWaha.status}"
                            }
                            Text(
                                stLabel,
                                style = MaterialTheme.typography.bodySmall,
                                color = Color.White.copy(alpha = 0.85f)
                            )
                        }
                        val pillBg = when (curWaha.status) {
                            "WORKING" -> AaradhyaPalette.OkBg
                            "SCAN_QR_CODE" -> AaradhyaPalette.WarnBg
                            else -> AaradhyaPalette.BadBg
                        }
                        val pillFg = when (curWaha.status) {
                            "WORKING" -> AaradhyaPalette.Ok
                            "SCAN_QR_CODE" -> AaradhyaPalette.Warn
                            else -> AaradhyaPalette.Bad
                        }
                        Surface(
                            color = pillBg,
                            shape = RoundedCornerShape(999.dp),
                            modifier = Modifier.clickable {
                                if (!isRep) selectedTab = 3
                            }
                        ) {
                            Text(
                                curWaha.status,
                                color = pillFg,
                                style = MaterialTheme.typography.labelSmall,
                                fontWeight = FontWeight.Bold,
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 4.dp)
                            )
                        }
                        IconButton(onClick = { reloadOverview(alsoAudience = true) }) {
                            Icon(Icons.Rounded.Refresh, contentDescription = "Refresh", tint = Color.White)
                        }
                        IconButton(onClick = onDismiss) {
                            Icon(Icons.Rounded.Close, contentDescription = "Close", tint = Color.White)
                        }
                    }

                    Spacer(Modifier.height(8.dp))
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .horizontalScroll(rememberScrollState()),
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        tabs.forEachIndexed { idx, title ->
                            val active = selectedTab == idx
                            Surface(
                                color = if (active) Color.White else Color.White.copy(alpha = 0.16f),
                                shape = RoundedCornerShape(999.dp),
                                modifier = Modifier.clickable { selectedTab = idx }
                            ) {
                                Text(
                                    title,
                                    color = if (active) AaradhyaPalette.CobaltDark else Color.White,
                                    style = MaterialTheme.typography.labelMedium,
                                    fontWeight = FontWeight.SemiBold,
                                    modifier = Modifier.padding(horizontal = 14.dp, vertical = 7.dp)
                                )
                            }
                        }
                    }
                }
            },
            floatingActionButton = {
                if (!isRep && selectedTab == 1) {
                    FloatingActionButton(
                        onClick = { showNewRuleDialog = true },
                        containerColor = AaradhyaPalette.Cobalt,
                        contentColor = Color.White
                    ) {
                        Icon(Icons.Rounded.Add, contentDescription = "New Rule")
                    }
                } else if (!isRep && selectedTab == 2) {
                    FloatingActionButton(
                        onClick = { showNewTemplateDialog = true },
                        containerColor = AaradhyaPalette.Cobalt,
                        contentColor = Color.White
                    ) {
                        Icon(Icons.Rounded.Add, contentDescription = "New Template")
                    }
                }
            }
        ) { innerPad ->
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(innerPad)
            ) {
                if (!bannerMsg.isNullOrBlank()) {
                    Surface(
                        color = if (bannerIsError) AaradhyaPalette.BadBg else AaradhyaPalette.OkBg,
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 12.dp, vertical = 6.dp),
                        shape = RoundedCornerShape(10.dp)
                    ) {
                        Row(
                            modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.SpaceBetween
                        ) {
                            Text(
                                bannerMsg ?: "",
                                color = if (bannerIsError) AaradhyaPalette.Bad else AaradhyaPalette.Ok,
                                style = MaterialTheme.typography.bodySmall,
                                modifier = Modifier.weight(1f)
                            )
                            TextButton(onClick = { bannerMsg = null }) {
                                Text("OK")
                            }
                        }
                    }
                }

                if (busyMsg != null) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 14.dp, vertical = 6.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        CircularProgressIndicator(modifier = Modifier.size(16.dp), strokeWidth = 2.dp)
                        Spacer(Modifier.width(8.dp))
                        Text(busyMsg ?: "", style = MaterialTheme.typography.bodySmall)
                    }
                }

                if (loading && curOverview == null) {
                    Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                        CircularProgressIndicator()
                    }
                } else {
                    val activeTabName = tabs[selectedTab]
                    when (activeTabName) {
                        "Campaigns", "My Queue" -> {
                            val campaignTypes = curOverview?.campaignTypes?.ifEmpty {
                                listOf("Payment Recovery", "Offer Scheme", "Near-Expiry / Stock Push", "Beat Visit Reminder", "Win-Back / Quiet Store")
                            } ?: emptyList()
                            val segOpts = listOf("ALL") + (curOverview?.segments ?: emptyList())
                            val aud = audienceResult
                            val shownItems = (aud?.items ?: emptyList()).filter {
                                !filterOnlyMissingPhone || it.whatsappNumber.isBlank()
                            }

                            LazyColumn(
                                modifier = Modifier
                                    .fillMaxSize()
                                    .padding(horizontal = 12.dp),
                                verticalArrangement = Arrangement.spacedBy(8.dp)
                            ) {
                                if (isRep && !curOverview?.repDigestText.isNullOrBlank()) {
                                    item {
                                        Card(
                                            colors = CardDefaults.cardColors(containerColor = AaradhyaPalette.CobaltSoft),
                                            modifier = Modifier.fillMaxWidth().padding(top = 8.dp)
                                        ) {
                                            Column(Modifier.padding(12.dp)) {
                                                Text(
                                                    "Morning Beat Digest (${curOverview?.repTicketsDue ?: 0} visits • ${curOverview?.repTasksDue ?: 0} tasks)",
                                                    fontWeight = FontWeight.Bold,
                                                    style = MaterialTheme.typography.titleSmall
                                                )
                                                Spacer(Modifier.height(4.dp))
                                                Text(curOverview?.repDigestText ?: "", style = MaterialTheme.typography.bodySmall)
                                            }
                                        }
                                    }
                                }

                                item {
                                    Spacer(Modifier.height(4.dp))
                                    Text("Campaign Type", style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.SemiBold)
                                    Row(
                                        modifier = Modifier.horizontalScroll(rememberScrollState()),
                                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                                    ) {
                                        campaignTypes.forEach { ct ->
                                            FilterChip(
                                                selected = selectedCampaignType == ct,
                                                onClick = {
                                                    selectedCampaignType = ct
                                                    refreshAudience(campType = ct)
                                                },
                                                label = { Text(ct, maxLines = 1) }
                                            )
                                        }
                                    }
                                    Text("Segment", style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.SemiBold)
                                    Row(
                                        modifier = Modifier.horizontalScroll(rememberScrollState()),
                                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                                    ) {
                                        segOpts.forEach { sg ->
                                            FilterChip(
                                                selected = selectedSegment == sg,
                                                onClick = {
                                                    selectedSegment = sg
                                                    refreshAudience(seg = sg)
                                                },
                                                label = { Text(sg, maxLines = 1) }
                                            )
                                        }
                                    }
                                }

                                if (selectedCampaignType.contains("Offer", true) || selectedCampaignType.contains("Stock", true)) {
                                    item {
                                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                            OutlinedTextField(
                                                value = schemeDetails,
                                                onValueChange = { schemeDetails = it },
                                                label = { Text("Scheme details") },
                                                modifier = Modifier.weight(1f),
                                                singleLine = true
                                            )
                                            OutlinedTextField(
                                                value = offerSkus,
                                                onValueChange = { offerSkus = it },
                                                label = { Text("Offer SKUs") },
                                                modifier = Modifier.weight(1f),
                                                singleLine = true
                                            )
                                        }
                                        Spacer(Modifier.height(4.dp))
                                        OutlinedButton(
                                            onClick = { refreshAudience() },
                                            modifier = Modifier.fillMaxWidth()
                                        ) {
                                            Text("Apply Offer / Refresh Preview")
                                        }
                                    }
                                }

                                item {
                                    Row(
                                        modifier = Modifier.fillMaxWidth(),
                                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                                    ) {
                                        KpiMiniCard("Target Stores", "${aud?.total ?: 0}", Modifier.weight(1f))
                                        KpiMiniCard(
                                            if (filterOnlyMissingPhone) "Missing Phone" else "Phone Ready",
                                            "${aud?.withPhone ?: 0}",
                                            Modifier.weight(1f).clickable { filterOnlyMissingPhone = !filterOnlyMissingPhone }
                                        )
                                        KpiMiniCard("Overdue", formatInrCompact(aud?.overdueSum ?: 0.0), Modifier.weight(1f))
                                    }
                                }

                                if (!isRep && (aud?.withPhone ?: 0) > 0) {
                                    item {
                                        Button(
                                            onClick = { showBatchConfirm = true },
                                            modifier = Modifier.fillMaxWidth(),
                                            colors = ButtonDefaults.buttonColors(containerColor = AaradhyaPalette.Teal)
                                        ) {
                                            Icon(Icons.Rounded.Send, contentDescription = null, modifier = Modifier.size(18.dp))
                                            Spacer(Modifier.width(8.dp))
                                            Text("Dispatch Batch via WAHA (${minOf(aud?.withPhone ?: 0, 100)} stores)")
                                        }
                                    }
                                }

                                items(shownItems, key = { it.customerCode }) { st ->
                                    Card(
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .clickable { previewStore = st },
                                        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)
                                    ) {
                                        Column(Modifier.padding(12.dp)) {
                                            Row(
                                                modifier = Modifier.fillMaxWidth(),
                                                horizontalArrangement = Arrangement.SpaceBetween,
                                                verticalAlignment = Alignment.CenterVertically
                                            ) {
                                                Text(
                                                    st.customerName,
                                                    fontWeight = FontWeight.Bold,
                                                    style = MaterialTheme.typography.titleSmall,
                                                    modifier = Modifier.weight(1f),
                                                    maxLines = 1,
                                                    overflow = TextOverflow.Ellipsis
                                                )
                                                Text(
                                                    formatInrCompact(st.overdueAmount),
                                                    color = if (st.overdueAmount > 0) AaradhyaPalette.Bad else AaradhyaPalette.Ok,
                                                    fontWeight = FontWeight.Bold,
                                                    style = MaterialTheme.typography.labelLarge
                                                )
                                            }
                                            Spacer(Modifier.height(2.dp))
                                            Text(
                                                "${st.area.ifBlank { "-" }} • ${st.segment} • ${if (st.whatsappNumber.isBlank()) "No WhatsApp #" else st.whatsappNumber}",
                                                style = MaterialTheme.typography.bodySmall,
                                                color = if (st.whatsappNumber.isBlank()) AaradhyaPalette.Warn else MaterialTheme.colorScheme.onSurfaceVariant
                                            )
                                            Spacer(Modifier.height(4.dp))
                                            Text(
                                                st.renderedMessage,
                                                style = MaterialTheme.typography.bodySmall,
                                                maxLines = 2,
                                                overflow = TextOverflow.Ellipsis
                                            )
                                        }
                                    }
                                }
                                item { Spacer(Modifier.height(80.dp)) }
                            }
                        }

                        "Auto-Rules" -> {
                            val rules = curOverview?.rules ?: emptyList()
                            LazyColumn(
                                modifier = Modifier
                                    .fillMaxSize()
                                    .padding(horizontal = 12.dp, vertical = 8.dp),
                                verticalArrangement = Arrangement.spacedBy(8.dp)
                            ) {
                                items(rules, key = { it.ruleId }) { r ->
                                    Card(modifier = Modifier.fillMaxWidth()) {
                                        Column(Modifier.padding(12.dp)) {
                                            Row(
                                                modifier = Modifier.fillMaxWidth(),
                                                verticalAlignment = Alignment.CenterVertically,
                                                horizontalArrangement = Arrangement.SpaceBetween
                                            ) {
                                                Column(Modifier.weight(1f)) {
                                                    Text(r.name, fontWeight = FontWeight.Bold, style = MaterialTheme.typography.titleSmall)
                                                    Text(
                                                        "${r.campaignType} • ${r.scheduleType} @ ${r.runTime}",
                                                        style = MaterialTheme.typography.bodySmall,
                                                        color = MaterialTheme.colorScheme.onSurfaceVariant
                                                    )
                                                }
                                                Switch(
                                                    checked = r.isActive,
                                                    onCheckedChange = { newActive ->
                                                        busyMsg = "Updating rule..."
                                                        repo.saveMessagingRule(
                                                            name = r.name,
                                                            campaignType = r.campaignType,
                                                            segmentFilter = r.segmentFilter,
                                                            areaFilter = r.areaFilter,
                                                            minOverdue = r.minOverdue,
                                                            scheduleType = r.scheduleType,
                                                            runTime = r.runTime,
                                                            isActive = newActive,
                                                            createFollowupTask = r.createFollowupTask
                                                        ) { ok, msg ->
                                                            busyMsg = null
                                                            bannerMsg = msg
                                                            bannerIsError = !ok
                                                            reloadOverview(alsoAudience = false)
                                                        }
                                                    }
                                                )
                                            }
                                            if (r.lastRunStatus.isNotBlank()) {
                                                Spacer(Modifier.height(4.dp))
                                                Text(
                                                    "Last run (${r.lastRunAt}): ${r.lastRunStatus}",
                                                    style = MaterialTheme.typography.labelSmall,
                                                    color = AaradhyaPalette.Cobalt
                                                )
                                            }
                                            Spacer(Modifier.height(8.dp))
                                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                                OutlinedButton(
                                                    onClick = {
                                                        busyMsg = "Running '${r.name}'..."
                                                        repo.runMessagingRuleNow(r.ruleId) { ok, msg ->
                                                            busyMsg = null
                                                            bannerMsg = msg
                                                            bannerIsError = !ok
                                                            reloadOverview(alsoAudience = false)
                                                        }
                                                    },
                                                    modifier = Modifier.weight(1f)
                                                ) {
                                                    Icon(Icons.Rounded.PlayArrow, contentDescription = null, modifier = Modifier.size(16.dp))
                                                    Spacer(Modifier.width(4.dp))
                                                    Text("Run Now")
                                                }
                                                OutlinedButton(
                                                    onClick = { editingRule = r },
                                                    modifier = Modifier.weight(1f)
                                                ) {
                                                    Text("Edit")
                                                }
                                            }
                                        }
                                    }
                                }
                                item { Spacer(Modifier.height(80.dp)) }
                            }
                        }

                        "Templates" -> {
                            val tpls = curOverview?.templates ?: emptyList()
                            LazyColumn(
                                modifier = Modifier
                                    .fillMaxSize()
                                    .padding(horizontal = 12.dp, vertical = 8.dp),
                                verticalArrangement = Arrangement.spacedBy(8.dp)
                            ) {
                                items(tpls, key = { it.templateId }) { t ->
                                    Card(
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .clickable { editingTemplate = t }
                                    ) {
                                        Column(Modifier.padding(12.dp)) {
                                            Row(
                                                modifier = Modifier.fillMaxWidth(),
                                                horizontalArrangement = Arrangement.SpaceBetween
                                            ) {
                                                Text(t.name, fontWeight = FontWeight.Bold, style = MaterialTheme.typography.titleSmall)
                                                Text(
                                                    t.targetSegment,
                                                    style = MaterialTheme.typography.labelSmall,
                                                    color = AaradhyaPalette.Cobalt
                                                )
                                            }
                                            Text(
                                                t.campaignType,
                                                style = MaterialTheme.typography.labelSmall,
                                                color = MaterialTheme.colorScheme.onSurfaceVariant
                                            )
                                            Spacer(Modifier.height(4.dp))
                                            Text(t.messageBody, style = MaterialTheme.typography.bodySmall, maxLines = 3, overflow = TextOverflow.Ellipsis)
                                        }
                                    }
                                }
                                item { Spacer(Modifier.height(80.dp)) }
                            }
                        }

                        else -> {
                            // Gateway & Log
                            val logs = (curOverview?.logs ?: emptyList()).filter {
                                logFilter == "All" || it.status.equals(logFilter, ignoreCase = true)
                            }
                            LazyColumn(
                                modifier = Modifier
                                    .fillMaxSize()
                                    .padding(horizontal = 12.dp, vertical = 8.dp),
                                verticalArrangement = Arrangement.spacedBy(8.dp)
                            ) {
                                if (!isRep) {
                                    item {
                                        Card(modifier = Modifier.fillMaxWidth()) {
                                            Column(Modifier.padding(14.dp)) {
                                                Row(
                                                    modifier = Modifier.fillMaxWidth(),
                                                    verticalAlignment = Alignment.CenterVertically,
                                                    horizontalArrangement = Arrangement.SpaceBetween
                                                ) {
                                                    Column(Modifier.weight(1f)) {
                                                        Text("Self-Hosted WAHA Gateway", fontWeight = FontWeight.Bold, style = MaterialTheme.typography.titleSmall)
                                                        Text(
                                                            "Session: ${curOverview?.gateway?.wahaSession ?: "default"} • Status: ${curWaha.status}",
                                                            style = MaterialTheme.typography.bodySmall
                                                        )
                                                    }
                                                    Switch(
                                                        checked = curOverview?.gateway?.webhookEnabled == true,
                                                        onCheckedChange = { en ->
                                                            busyMsg = "Updating gateway..."
                                                            repo.toggleMessagingGateway(en) { ok, msg ->
                                                                busyMsg = null
                                                                bannerMsg = msg
                                                                bannerIsError = !ok
                                                                reloadOverview(alsoAudience = false)
                                                            }
                                                        }
                                                    )
                                                }
                                                Spacer(Modifier.height(8.dp))
                                                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                                    Button(
                                                        onClick = {
                                                            busyMsg = "Requesting QR code..."
                                                            repo.requestWahaQr { st ->
                                                                busyMsg = null
                                                                wahaStatusOverride = st
                                                                qrBase64 = st.qrBase64
                                                                if (!st.ok && !st.error.isNullOrBlank()) {
                                                                    bannerMsg = st.error
                                                                    bannerIsError = true
                                                                } else if (st.status == "WORKING") {
                                                                    bannerMsg = "WhatsApp is linked and WORKING!"
                                                                    bannerIsError = false
                                                                }
                                                            }
                                                        },
                                                        modifier = Modifier.weight(1f)
                                                    ) {
                                                        Icon(Icons.Rounded.QrCode2, contentDescription = null, modifier = Modifier.size(18.dp))
                                                        Spacer(Modifier.width(6.dp))
                                                        Text("Show QR")
                                                    }
                                                    OutlinedButton(
                                                        onClick = {
                                                            busyMsg = "Checking WAHA..."
                                                            repo.checkWahaStatus { st ->
                                                                busyMsg = null
                                                                wahaStatusOverride = st
                                                                if (st.status == "WORKING") qrBase64 = null
                                                            }
                                                        }
                                                    ) {
                                                        Text("Status")
                                                    }
                                                    OutlinedButton(
                                                        onClick = {
                                                            busyMsg = "Unlinking..."
                                                            repo.logoutWahaDevice { ok, msg ->
                                                                busyMsg = null
                                                                qrBase64 = null
                                                                bannerMsg = msg
                                                                bannerIsError = !ok
                                                                reloadOverview(alsoAudience = false)
                                                            }
                                                        }
                                                    ) {
                                                        Text("Unlink")
                                                    }
                                                }

                                                val decodedQr = remember(qrBase64) {
                                                    qrBase64?.let { b64 ->
                                                        try {
                                                            val bytes = Base64.decode(b64, Base64.DEFAULT)
                                                            BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap()
                                                        } catch (_: Exception) {
                                                            null
                                                        }
                                                    }
                                                }
                                                if (decodedQr != null) {
                                                    Spacer(Modifier.height(10.dp))
                                                    Surface(
                                                        color = Color.White,
                                                        shape = RoundedCornerShape(12.dp),
                                                        modifier = Modifier.align(Alignment.CenterHorizontally)
                                                    ) {
                                                        Column(
                                                            horizontalAlignment = Alignment.CenterHorizontally,
                                                            modifier = Modifier.padding(12.dp)
                                                        ) {
                                                            Image(
                                                                bitmap = decodedQr,
                                                                contentDescription = "WhatsApp QR Code",
                                                                modifier = Modifier.size(220.dp)
                                                            )
                                                            Spacer(Modifier.height(6.dp))
                                                            Text(
                                                                "WhatsApp → Linked Devices → Link a Device",
                                                                color = Color.Black,
                                                                style = MaterialTheme.typography.labelSmall
                                                            )
                                                        }
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }

                                item {
                                    Text("Dispatch Audit Log", fontWeight = FontWeight.Bold, style = MaterialTheme.typography.titleSmall)
                                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                        listOf("All", "Sent", "Queued", "Failed").forEach { f ->
                                            FilterChip(
                                                selected = logFilter == f,
                                                onClick = { logFilter = f },
                                                label = { Text(f) }
                                            )
                                        }
                                    }
                                }

                                items(logs, key = { it.msgId }) { log ->
                                    Card(modifier = Modifier.fillMaxWidth()) {
                                        Column(Modifier.padding(10.dp)) {
                                            Row(
                                                modifier = Modifier.fillMaxWidth(),
                                                horizontalArrangement = Arrangement.SpaceBetween
                                            ) {
                                                Text(log.customerName.ifBlank { log.customerCode }, fontWeight = FontWeight.SemiBold, style = MaterialTheme.typography.bodyMedium)
                                                val stColor = when (log.status) {
                                                    "Sent" -> AaradhyaPalette.Ok
                                                    "Failed" -> AaradhyaPalette.Bad
                                                    else -> AaradhyaPalette.Warn
                                                }
                                                Text(log.status, color = stColor, fontWeight = FontWeight.Bold, style = MaterialTheme.typography.labelMedium)
                                            }
                                            Text(
                                                "${log.recipientPhone} • ${log.campaignType} • ${log.channel} • ${log.dispatchedAt}",
                                                style = MaterialTheme.typography.labelSmall,
                                                color = MaterialTheme.colorScheme.onSurfaceVariant
                                            )
                                            if (log.errorMessage.isNotBlank()) {
                                                Text(log.errorMessage, color = AaradhyaPalette.Bad, style = MaterialTheme.typography.labelSmall)
                                            }
                                        }
                                    }
                                }
                                item { Spacer(Modifier.height(40.dp)) }
                            }
                        }
                    }
                }
            }
        }
    }

    // Batch Confirmation Dialog
    if (showBatchConfirm) {
        val aud = audienceResult
        val sample = aud?.items?.firstOrNull()?.renderedMessage ?: ""
        AlertDialog(
            onDismissRequest = { showBatchConfirm = false },
            title = { Text("Confirm WhatsApp Batch") },
            text = {
                Column {
                    Text("Send '$selectedCampaignType' via WAHA to up to ${minOf(aud?.withPhone ?: 0, 100)} stores with WhatsApp numbers?")
                    if (sample.isNotBlank()) {
                        Spacer(Modifier.height(8.dp))
                        Text("Sample message:", fontWeight = FontWeight.SemiBold, style = MaterialTheme.typography.labelMedium)
                        Text(sample, style = MaterialTheme.typography.bodySmall)
                    }
                }
            },
            confirmButton = {
                Button(
                    onClick = {
                        showBatchConfirm = false
                        busyMsg = "Dispatching WhatsApp batch..."
                        val segs = if (selectedSegment == "ALL") emptyList() else listOf(selectedSegment)
                        repo.dispatchMessagingBatch(
                            campaignType = selectedCampaignType,
                            segments = segs,
                            areas = emptyList(),
                            minOverdue = minOverdueText.toDoubleOrNull() ?: 0.0,
                            minDaysSince = 0,
                            schemeDetails = schemeDetails,
                            offerSkus = offerSkus
                        ) { ok, msg ->
                            busyMsg = null
                            bannerMsg = msg
                            bannerIsError = !ok
                            reloadOverview(alsoAudience = false)
                        }
                    }
                ) { Text("Send Now") }
            },
            dismissButton = {
                TextButton(onClick = { showBatchConfirm = false }) { Text("Cancel") }
            }
        )
    }

    // Single Store Preview + Inline Phone Edit Dialog
    previewStore?.let { st ->
        var phoneDraft by remember(st.customerCode) { mutableStateOf(st.whatsappNumber) }
        AlertDialog(
            onDismissRequest = { previewStore = null },
            title = { Text(st.customerName) },
            text = {
                Column(modifier = Modifier.verticalScroll(rememberScrollState())) {
                    Text(
                        "${st.area} • ${st.segment} • Overdue ${formatInrCompact(st.overdueAmount)}",
                        style = MaterialTheme.typography.labelMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                    Spacer(Modifier.height(8.dp))
                    OutlinedTextField(
                        value = phoneDraft,
                        onValueChange = { phoneDraft = it },
                        label = { Text("WhatsApp Number") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth()
                    )
                    Spacer(Modifier.height(8.dp))
                    HorizontalDivider()
                    Spacer(Modifier.height(8.dp))
                    Text(st.renderedMessage, style = MaterialTheme.typography.bodySmall)
                }
            },
            confirmButton = {
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    if (phoneDraft.isNotBlank() && phoneDraft != st.whatsappNumber) {
                        TextButton(
                            onClick = {
                                repo.saveCustomerWhatsappPhone(st.customerCode, phoneDraft) { ok, msg ->
                                    bannerMsg = msg
                                    bannerIsError = !ok
                                    previewStore = null
                                    refreshAudience()
                                }
                            }
                        ) { Text("Save #") }
                    }
                    TextButton(
                        onClick = {
                            val clean = phoneDraft.filter { it.isDigit() }
                            val cc = if (clean.length == 10) "91$clean" else clean
                            val enc = URLEncoder.encode(st.renderedMessage, "UTF-8")
                            val url = "https://wa.me/$cc?text=$enc"
                            try {
                                context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
                            } catch (_: Exception) {}
                        }
                    ) { Text("WhatsApp App") }
                    if (!isRep && st.whatsappNumber.isNotBlank()) {
                        Button(
                            onClick = {
                                val ccode = st.customerCode
                                previewStore = null
                                busyMsg = "Sending to ${st.customerName}..."
                                repo.dispatchMessagingBatch(
                                    campaignType = selectedCampaignType,
                                    segments = emptyList(),
                                    areas = emptyList(),
                                    minOverdue = 0.0,
                                    minDaysSince = 0,
                                    schemeDetails = schemeDetails,
                                    offerSkus = offerSkus,
                                    customerCodes = listOf(ccode)
                                ) { ok, msg ->
                                    busyMsg = null
                                    bannerMsg = msg
                                    bannerIsError = !ok
                                    reloadOverview(alsoAudience = false)
                                }
                            }
                        ) { Text("Send WAHA") }
                    }
                }
            },
            dismissButton = {
                TextButton(onClick = { previewStore = null }) { Text("Close") }
            }
        )
    }

    // Rule Editor Dialog
    val activeRuleEdit = editingRule ?: if (showNewRuleDialog) {
        MessagingRuleItem(0, "", "Payment Recovery")
    } else null
    if (activeRuleEdit != null) {
        var rName by remember(activeRuleEdit) { mutableStateOf(activeRuleEdit.name) }
        var rType by remember(activeRuleEdit) { mutableStateOf(activeRuleEdit.campaignType) }
        var rSeg by remember(activeRuleEdit) { mutableStateOf(activeRuleEdit.segmentFilter) }
        var rMinOv by remember(activeRuleEdit) { mutableStateOf(activeRuleEdit.minOverdue.toInt().toString()) }
        var rTime by remember(activeRuleEdit) { mutableStateOf(activeRuleEdit.runTime.ifBlank { "09:30" }) }
        AlertDialog(
            onDismissRequest = {
                editingRule = null
                showNewRuleDialog = false
            },
            title = { Text(if (activeRuleEdit.ruleId > 0) "Edit Automation Rule" else "New Automation Rule") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(value = rName, onValueChange = { rName = it }, label = { Text("Rule Name") }, singleLine = true)
                    OutlinedTextField(value = rType, onValueChange = { rType = it }, label = { Text("Campaign Type") }, singleLine = true)
                    OutlinedTextField(value = rSeg, onValueChange = { rSeg = it }, label = { Text("Segments (comma-separated, blank=all)") }, singleLine = true)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedTextField(value = rMinOv, onValueChange = { rMinOv = it }, label = { Text("Min Overdue ₹") }, singleLine = true, modifier = Modifier.weight(1f))
                        OutlinedTextField(value = rTime, onValueChange = { rTime = it }, label = { Text("Run Time (HH:MM)") }, singleLine = true, modifier = Modifier.weight(1f))
                    }
                }
            },
            confirmButton = {
                Button(
                    onClick = {
                        editingRule = null
                        showNewRuleDialog = false
                        busyMsg = "Saving rule..."
                        repo.saveMessagingRule(
                            name = rName,
                            campaignType = rType,
                            segmentFilter = rSeg,
                            areaFilter = activeRuleEdit.areaFilter,
                            minOverdue = rMinOv.toDoubleOrNull() ?: 0.0,
                            scheduleType = activeRuleEdit.scheduleType,
                            runTime = rTime,
                            isActive = activeRuleEdit.isActive
                        ) { ok, msg ->
                            busyMsg = null
                            bannerMsg = msg
                            bannerIsError = !ok
                            reloadOverview(alsoAudience = false)
                        }
                    }
                ) { Text("Save") }
            },
            dismissButton = {
                TextButton(onClick = {
                    editingRule = null
                    showNewRuleDialog = false
                }) { Text("Cancel") }
            }
        )
    }

    // Template Editor Dialog
    val activeTplEdit = editingTemplate ?: if (showNewTemplateDialog) {
        MessagingTemplateFullItem(0, "", "Offer Scheme", "ALL", "")
    } else null
    if (activeTplEdit != null) {
        var tName by remember(activeTplEdit) { mutableStateOf(activeTplEdit.name) }
        var tType by remember(activeTplEdit) { mutableStateOf(activeTplEdit.campaignType) }
        var tSeg by remember(activeTplEdit) { mutableStateOf(activeTplEdit.targetSegment) }
        var tBody by remember(activeTplEdit) { mutableStateOf(activeTplEdit.messageBody) }
        val placeholders = listOf("{customer_name}", "{overdue_amount}", "{days_since_order}", "{scheme_details}", "{offer_skus}", "{rep_name}")
        AlertDialog(
            onDismissRequest = {
                editingTemplate = null
                showNewTemplateDialog = false
            },
            title = { Text(if (activeTplEdit.templateId > 0) "Edit Template" else "New Template") },
            text = {
                Column(
                    modifier = Modifier.verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    OutlinedTextField(value = tName, onValueChange = { tName = it }, label = { Text("Template Name") }, singleLine = true)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedTextField(value = tType, onValueChange = { tType = it }, label = { Text("Campaign Type") }, singleLine = true, modifier = Modifier.weight(1f))
                        OutlinedTextField(value = tSeg, onValueChange = { tSeg = it }, label = { Text("Segment") }, singleLine = true, modifier = Modifier.weight(1f))
                    }
                    Row(
                        modifier = Modifier.horizontalScroll(rememberScrollState()),
                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        placeholders.forEach { ph ->
                            FilterChip(
                                selected = false,
                                onClick = { tBody = "$tBody $ph".trimStart() },
                                label = { Text(ph, style = MaterialTheme.typography.labelSmall) }
                            )
                        }
                    }
                    OutlinedTextField(
                        value = tBody,
                        onValueChange = { tBody = it },
                        label = { Text("Message Body") },
                        minLines = 4,
                        maxLines = 8,
                        modifier = Modifier.fillMaxWidth()
                    )
                }
            },
            confirmButton = {
                Button(
                    onClick = {
                        editingTemplate = null
                        showNewTemplateDialog = false
                        busyMsg = "Saving template..."
                        repo.saveMessagingTemplate(
                            name = tName,
                            campaignType = tType,
                            targetSegment = tSeg,
                            messageBody = tBody
                        ) { ok, msg ->
                            busyMsg = null
                            bannerMsg = msg
                            bannerIsError = !ok
                            reloadOverview(alsoAudience = false)
                        }
                    }
                ) { Text("Save") }
            },
            dismissButton = {
                TextButton(onClick = {
                    editingTemplate = null
                    showNewTemplateDialog = false
                }) { Text("Cancel") }
            }
        )
    }
}

@Composable
private fun KpiMiniCard(label: String, value: String, modifier: Modifier = Modifier) {
    Card(
        modifier = modifier,
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)
    ) {
        Column(Modifier.padding(10.dp)) {
            Text(label, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
            Text(value, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold, maxLines = 1)
        }
    }
}
