package com.aaradhya.fieldcompanion.ui.compose

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.TrendingUp
import androidx.compose.material.icons.rounded.AddBusiness
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Inventory2
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material.icons.rounded.Payments
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Storefront
import androidx.compose.material.icons.rounded.Sync
import androidx.compose.material.icons.rounded.TrendingUp
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.aaradhya.fieldcompanion.data.MobileDbHelper
import com.aaradhya.fieldcompanion.model.BootstrapPack
import com.aaradhya.fieldcompanion.model.CatalogSkuItem
import com.aaradhya.fieldcompanion.model.ChemistItem
import com.aaradhya.fieldcompanion.model.TodayVisitSummaryItem
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaPalette
import kotlin.math.min

@Composable
fun TodayDashboardScreen(
    pack: BootstrapPack?,
    serverUrl: String? = null,
    token: String? = null,
    canManagePhotos: Boolean = false,
    outboxCount: Int,
    isSyncing: Boolean,
    onSyncNow: () -> Unit,
    onPickPhotoForSku: ((CatalogSkuItem) -> Unit)? = null,
    onTakeCameraPhotoForSku: ((CatalogSkuItem) -> Unit)? = null,
    onUploadPhotoUrlForSku: ((CatalogSkuItem, String) -> Unit)? = null,
    onDeletePhotoForSku: ((CatalogSkuItem) -> Unit)? = null,
    onStartVisitForChemist: (String) -> Unit,
    onOpenChemists: () -> Unit,
    onOpenTasks: () -> Unit,
    onOpenServerSheet: () -> Unit
) {
    var showCatalogDialog by remember { mutableStateOf(false) }
    var activeDrilldown by remember { mutableStateOf<String?>(null) }
    var selectedAreaFilter by remember { mutableStateOf<String?>(null) }
    val summary = pack?.associateSummary
    val ms = summary?.milestones
    val monthlyPct = (ms?.monthlyPct ?: summary?.targetAchievementPct ?: 0.0).toFloat()
    val monthlyTarget = ms?.monthlyTarget ?: summary?.salesTargetAssigned
    val monthlyAchieved = ms?.monthlyAchieved ?: summary?.salesTargetAchieved ?: 0.0
    val todayItems = summary?.todayVisitItems ?: emptyList()
    val expiryCount = pack?.expiryBatches?.count { it.expiryBucket == "0-30 days" } ?: 0
    val openTasks = (pack?.openFollowups?.size ?: 0) + (pack?.assignedActions?.size ?: 0)

    val allCustomers = pack?.customers ?: emptyList()
    val todayStr = summary?.todayDate?.takeIf { it.isNotBlank() } ?: ""
    val visitCodes = remember(todayItems, allCustomers, todayStr) {
        val s = linkedSetOf<String>()
        todayItems.forEach { if (it.customerCode.isNotBlank()) s.add(it.customerCode) }
        allCustomers.forEach { c ->
            if (c.nextVisitDate.isNotBlank() && (todayStr.isBlank() || c.nextVisitDate <= todayStr)) {
                s.add(c.code)
            }
        }
        s
    }
    val areaGroups = remember(allCustomers) {
        allCustomers.groupBy { c ->
            c.area.ifBlank { c.territory.ifBlank { c.city.ifBlank { "General" } } }
        }.toSortedMap()
    }
    val totalDueAll = remember(allCustomers) { allCustomers.sumOf { it.verifiedOverdue ?: 0.0 } }
    val totalDueCount = remember(allCustomers) { allCustomers.count { (it.verifiedOverdue ?: 0.0) > 0.0 } }
    val mustCollect90 = remember(allCustomers) { allCustomers.sumOf { it.bucket90Plus ?: it.creditGuard.d90Plus } }
    val mustCollect90Count = remember(allCustomers) { allCustomers.count { (it.bucket90Plus ?: it.creditGuard.d90Plus) > 0.0 } }

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .background(MaterialTheme.colorScheme.background),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        // Sales Today Command Cards (Area List, Parties to Visit, Total Due, Must Collect >90d)
        item {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(
                    text = "Today's Sales & Collection",
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.Bold,
                    color = MaterialTheme.colorScheme.onBackground
                )
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    KpiTile(
                        title = "Area List",
                        value = "${areaGroups.size} Areas",
                        subtitle = areaGroups.keys.take(2).joinToString(", ").ifBlank { "Tap to view" },
                        icon = Icons.Rounded.LocationOn,
                        accent = AaradhyaPalette.Cobalt,
                        modifier = Modifier.weight(1f),
                        onClick = {
                            selectedAreaFilter = null
                            activeDrilldown = "areas"
                        }
                    )
                    KpiTile(
                        title = "Parties to Visit",
                        value = "${visitCodes.size}",
                        subtitle = "${todayItems.count { it.status.equals("Completed", true) }} visited today",
                        icon = Icons.Rounded.Storefront,
                        accent = AaradhyaPalette.Teal,
                        modifier = Modifier.weight(1f),
                        onClick = { activeDrilldown = "visits" }
                    )
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    KpiTile(
                        title = "Total Due to Collect",
                        value = MobileDbHelper.formatInr(totalDueAll),
                        subtitle = "$totalDueCount parties due",
                        icon = Icons.Rounded.Payments,
                        accent = AaradhyaPalette.Warn,
                        modifier = Modifier.weight(1f),
                        onClick = { activeDrilldown = "total_due" }
                    )
                    KpiTile(
                        title = "Must Collect (>90d)",
                        value = MobileDbHelper.formatInr(mustCollect90),
                        subtitle = "$mustCollect90Count critical >90d",
                        icon = Icons.Rounded.WarningAmber,
                        accent = AaradhyaPalette.Bad,
                        modifier = Modifier.weight(1f),
                        onClick = { activeDrilldown = "due_90" }
                    )
                }
            }
        }

        // Hero Target Card
        item {
            Surface(
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(20.dp),
                color = MaterialTheme.colorScheme.surface,
                border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline)
            ) {
                Column(modifier = Modifier.padding(18.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        TargetProgressRing(
                            pct = monthlyPct,
                            modifier = Modifier.size(84.dp)
                        )
                        Spacer(Modifier.width(16.dp))
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = ms?.monthLabel?.takeIf { it.isNotBlank() } ?: "Monthly Target",
                                style = MaterialTheme.typography.labelMedium,
                                color = MaterialTheme.colorScheme.primary
                            )
                            Spacer(Modifier.height(2.dp))
                            Text(
                                text = MobileDbHelper.formatInr(monthlyAchieved),
                                style = MaterialTheme.typography.headlineSmall,
                                color = MaterialTheme.colorScheme.onSurface
                            )
                            Text(
                                text = "of ${monthlyTarget?.let { MobileDbHelper.formatInr(it) } ?: "Not Set"}",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                    }

                    Spacer(Modifier.height(14.dp))

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        MilestonePill(
                            label = ms?.quarterLabel?.takeIf { it.isNotBlank() } ?: "Quarter",
                            value = MobileDbHelper.formatInr(ms?.quarterlyAchieved ?: 0.0),
                            pct = ms?.quarterlyPct,
                            modifier = Modifier.weight(1f)
                        )
                        MilestonePill(
                            label = ms?.fyLabel ?: "FY2627",
                            value = MobileDbHelper.formatInr(ms?.fyAchieved ?: 0.0),
                            pct = ms?.fyPct,
                            modifier = Modifier.weight(1f)
                        )
                    }
                }
            }
        }

        // 2x2 Actionable KPI Grid
        item {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    KpiTile(
                        title = "Today's Route",
                        value = "${summary?.todayCompleted ?: 0}/${summary?.todayAssignedTotal ?: 0}",
                        subtitle = "${summary?.todayOverdueTickets ?: 0} overdue",
                        icon = Icons.Rounded.Schedule,
                        accent = MaterialTheme.colorScheme.primary,
                        modifier = Modifier.weight(1f),
                        onClick = { onStartVisitForChemist("") }
                    )
                    KpiTile(
                        title = "Productive Visits",
                        value = "${summary?.productiveVisitsCount ?: 0}",
                        subtitle = "${summary?.visitSuccessPct ?: 0.0}% conversion",
                        icon = Icons.AutoMirrored.Rounded.TrendingUp,
                        accent = AaradhyaPalette.Teal,
                        modifier = Modifier.weight(1f),
                        onClick = onOpenChemists
                    )
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    KpiTile(
                        title = "Open Tasks",
                        value = "$openTasks",
                        subtitle = "$expiryCount critical expiry",
                        icon = Icons.Rounded.Inventory2,
                        accent = if (openTasks > 0) AaradhyaPalette.Warn else AaradhyaPalette.Ok,
                        modifier = Modifier.weight(1f),
                        onClick = onOpenTasks
                    )
                    KpiTile(
                        title = "Sync & Outbox",
                        value = "$outboxCount queued",
                        subtitle = if (isSyncing) "Syncing..." else (pack?.cutoffDate?.let { "Cutoff $it" } ?: "Tap to sync"),
                        icon = Icons.Rounded.Sync,
                        accent = if (outboxCount > 0) AaradhyaPalette.Warn else AaradhyaPalette.Ok,
                        modifier = Modifier.weight(1f),
                        onClick = onOpenServerSheet
                    )
                }
            }
        }

        // Quick Action Row
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                Button(
                    onClick = { onStartVisitForChemist("") },
                    modifier = Modifier
                        .weight(1f)
                        .height(48.dp),
                    shape = RoundedCornerShape(12.dp)
                ) {
                    Icon(Icons.Rounded.AddBusiness, contentDescription = null, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(8.dp))
                    Text("Log Visit / Order", maxLines = 1)
                }
                FilledTonalButton(
                    onClick = onSyncNow,
                    enabled = !isSyncing,
                    modifier = Modifier.height(48.dp),
                    shape = RoundedCornerShape(12.dp)
                ) {
                    Icon(Icons.Rounded.Sync, contentDescription = null, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(6.dp))
                    Text(if (isSyncing) "Syncing" else "Sync")
                }
            }
        }

        // Chemist Portfolio Health Donut Chart
        val customers = pack?.customers ?: emptyList()
        if (customers.isNotEmpty()) {
            item {
                val active = customers.count { it.daysSince <= 30 }
                val attention = customers.count { it.daysSince in 31..60 }
                val dormant = customers.count { it.daysSince in 61..90 }
                val inactive = customers.count { it.daysSince > 90 }
                DonutChartCard(
                    title = "Chemist Portfolio Health",
                    centerPrimary = "${customers.size}",
                    centerSecondary = "Chemists",
                    slices = listOf(
                        ChartSlice("Active ≤30d", active.toDouble(), "$active", AaradhyaPalette.Ok),
                        ChartSlice("Attention", attention.toDouble(), "$attention", MaterialTheme.colorScheme.primary),
                        ChartSlice("Dormant", dormant.toDouble(), "$dormant", AaradhyaPalette.Warn),
                        ChartSlice("Critical 90d+", inactive.toDouble(), "$inactive", AaradhyaPalette.Bad)
                    )
                )
            }
        }

        // Today's Route Timeline Header + Completion Progression Bar
        item {
            val doneCount = summary?.todayCompleted ?: todayItems.count { it.status.equals("Completed", ignoreCase = true) }
            val totalCount = maxOf(summary?.todayAssignedTotal ?: 0, todayItems.size)
            val routeFrac = if (totalCount > 0) doneCount.toFloat() / totalCount.toFloat() else 0f
            Column(modifier = Modifier.fillMaxWidth().padding(top = 4.dp)) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "Today's Route ($doneCount/$totalCount)",
                        style = MaterialTheme.typography.titleMedium,
                        color = MaterialTheme.colorScheme.onBackground
                    )
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            text = "Catalog (${pack?.productPhotos?.size ?: 0} photos)",
                            style = MaterialTheme.typography.labelMedium,
                            color = AaradhyaPalette.Teal,
                            fontWeight = FontWeight.SemiBold,
                            modifier = Modifier.clickable { showCatalogDialog = true }
                        )
                        Spacer(Modifier.width(12.dp))
                        Text(
                            text = "Browse All →",
                            style = MaterialTheme.typography.labelMedium,
                            color = MaterialTheme.colorScheme.primary,
                            modifier = Modifier.clickable(onClick = onOpenChemists)
                        )
                    }
                }
                if (totalCount > 0) {
                    Spacer(Modifier.height(6.dp))
                    LinearProgressBar(
                        progress = routeFrac,
                        color = if (routeFrac >= 1f) AaradhyaPalette.Ok else MaterialTheme.colorScheme.primary
                    )
                }
            }
        }

        if (todayItems.isEmpty()) {
            item {
                Surface(
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(16.dp),
                    color = MaterialTheme.colorScheme.surface,
                    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline)
                ) {
                    Column(
                        modifier = Modifier.padding(20.dp),
                        horizontalAlignment = Alignment.CenterHorizontally
                    ) {
                        Text(
                            text = "No scheduled stops for today",
                            style = MaterialTheme.typography.titleSmall,
                            color = MaterialTheme.colorScheme.onSurface
                        )
                        Spacer(Modifier.height(4.dp))
                        Text(
                            text = "Tap Log Visit / Order above or pick a chemist from the Chemists tab.",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                    }
                }
            }
        } else {
            items(todayItems, key = { "${it.kind}_${it.id}_${it.customerCode}" }) { item ->
                RouteStopCard(
                    item = item,
                    onClick = { onStartVisitForChemist(item.customerCode) }
                )
            }
        }
    }

    if (showCatalogDialog && pack != null) {
        CatalogPhotosDialog(
            catalog = pack.catalog,
            productPhotos = pack.productPhotos,
            serverUrl = serverUrl,
            token = token,
            canManagePhotos = canManagePhotos,
            onPickPhotoForSku = onPickPhotoForSku,
            onTakeCameraPhotoForSku = onTakeCameraPhotoForSku,
            onUploadPhotoUrlForSku = onUploadPhotoUrlForSku,
            onDeletePhotoForSku = onDeletePhotoForSku,
            onDismiss = { showCatalogDialog = false }
        )
    }

    if (activeDrilldown != null) {
        TodayDrilldownDialog(
            mode = activeDrilldown!!,
            areaGroups = areaGroups,
            selectedArea = selectedAreaFilter,
            onSelectArea = { selectedAreaFilter = it },
            allCustomers = allCustomers,
            todayItems = todayItems,
            visitCodes = visitCodes,
            onStartVisit = { code ->
                activeDrilldown = null
                onStartVisitForChemist(code)
            },
            onDismiss = { activeDrilldown = null }
        )
    }
}

@Composable
private fun TargetProgressRing(pct: Float, modifier: Modifier = Modifier) {
    val clamped = min(100f, maxOf(0f, pct))
    val trackColor = MaterialTheme.colorScheme.surfaceVariant
    val activeColor = if (clamped >= 80f) AaradhyaPalette.Ok else MaterialTheme.colorScheme.primary
    Box(modifier = modifier, contentAlignment = Alignment.Center) {
        Canvas(modifier = Modifier.fillMaxSize()) {
            val stroke = Stroke(width = 9.dp.toPx(), cap = StrokeCap.Round)
            drawArc(
                color = trackColor,
                startAngle = -90f,
                sweepAngle = 360f,
                useCenter = false,
                style = stroke
            )
            drawArc(
                color = activeColor,
                startAngle = -90f,
                sweepAngle = (clamped / 100f) * 360f,
                useCenter = false,
                style = stroke
            )
        }
        Text(
            text = "${pct.toInt()}%",
            style = MaterialTheme.typography.titleMedium,
            fontWeight = FontWeight.Bold,
            color = MaterialTheme.colorScheme.onSurface
        )
    }
}

@Composable
private fun MilestonePill(
    label: String,
    value: String,
    pct: Double?,
    modifier: Modifier = Modifier
) {
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(12.dp),
        color = MaterialTheme.colorScheme.surfaceVariant
    ) {
        Column(modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp)) {
            Text(
                text = label,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
            Text(
                text = value,
                style = MaterialTheme.typography.bodyMedium,
                fontWeight = FontWeight.Bold,
                color = MaterialTheme.colorScheme.onSurface,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
            if (pct != null) {
                Spacer(Modifier.height(6.dp))
                LinearProgressBar(
                    progress = (pct / 100.0).toFloat(),
                    color = if (pct >= 80.0) AaradhyaPalette.Ok else MaterialTheme.colorScheme.primary
                )
                Spacer(Modifier.height(4.dp))
                Text(
                    text = "$pct% achieved",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.primary
                )
            }
        }
    }
}

@Composable
private fun KpiTile(
    title: String,
    value: String,
    subtitle: String,
    icon: ImageVector,
    accent: Color,
    modifier: Modifier = Modifier,
    onClick: () -> Unit
) {
    Surface(
        modifier = modifier.clickable(onClick = onClick),
        shape = RoundedCornerShape(16.dp),
        color = MaterialTheme.colorScheme.surface,
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline)
    ) {
        Column(modifier = Modifier.padding(14.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = title,
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1
                )
                Icon(
                    imageVector = icon,
                    contentDescription = null,
                    tint = accent,
                    modifier = Modifier.size(18.dp)
                )
            }
            Spacer(Modifier.height(6.dp))
            Text(
                text = value,
                style = MaterialTheme.typography.titleMedium,
                fontWeight = FontWeight.Bold,
                color = MaterialTheme.colorScheme.onSurface,
                maxLines = 1
            )
            Text(
                text = subtitle,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
        }
    }
}

@Composable
private fun RouteStopCard(
    item: TodayVisitSummaryItem,
    onClick: () -> Unit
) {
    val isDone = item.status.equals("Completed", ignoreCase = true)
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(onClick = onClick),
        shape = RoundedCornerShape(14.dp),
        color = MaterialTheme.colorScheme.surface,
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline)
    ) {
        Row(
            modifier = Modifier.padding(14.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Box(
                modifier = Modifier
                    .size(10.dp)
                    .clip(CircleShape)
                    .background(if (isDone) AaradhyaPalette.Ok else MaterialTheme.colorScheme.primary)
            )
            Spacer(Modifier.width(12.dp))
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = item.customerName,
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.SemiBold,
                    color = MaterialTheme.colorScheme.onSurface,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
                Text(
                    text = "${item.customerCode} • ${item.scheduledDate}",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
            Surface(
                shape = RoundedCornerShape(8.dp),
                color = if (isDone) AaradhyaPalette.OkBg else MaterialTheme.colorScheme.primaryContainer
            ) {
                Row(
                    modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    if (isDone) {
                        Icon(
                            Icons.Rounded.CheckCircle,
                            contentDescription = null,
                            tint = AaradhyaPalette.Ok,
                            modifier = Modifier.size(14.dp)
                        )
                        Spacer(Modifier.width(4.dp))
                    }
                    Text(
                        text = if (isDone) "Done" else "Check In",
                        style = MaterialTheme.typography.labelSmall,
                        fontWeight = FontWeight.SemiBold,
                        color = if (isDone) AaradhyaPalette.Ok else MaterialTheme.colorScheme.onPrimaryContainer
                    )
                }
            }
        }
    }
}

@Composable
private fun TodayDrilldownDialog(
    mode: String,
    areaGroups: Map<String, List<ChemistItem>>,
    selectedArea: String?,
    onSelectArea: (String?) -> Unit,
    allCustomers: List<ChemistItem>,
    todayItems: List<TodayVisitSummaryItem>,
    visitCodes: Set<String>,
    onStartVisit: (String) -> Unit,
    onDismiss: () -> Unit
) {
    val title = when (mode) {
        "areas" -> if (selectedArea != null) "Area: $selectedArea" else "Area List (${areaGroups.size})"
        "visits" -> "Parties to Visit (${visitCodes.size})"
        "total_due" -> "Total Due to Collect"
        else -> "Must Collect Due (>90 Days)"
    }
    val custByCode = remember(allCustomers) { allCustomers.associateBy { it.code } }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title, fontWeight = FontWeight.Bold) },
        text = {
            LazyColumn(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(420.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                when (mode) {
                    "areas" -> {
                        if (selectedArea == null) {
                            items(areaGroups.entries.toList(), key = { it.key }) { (areaName, list) ->
                                val dueSum = list.sumOf { it.verifiedOverdue ?: 0.0 }
                                val due90 = list.sumOf { it.bucket90Plus ?: it.creditGuard.d90Plus }
                                val toVisit = list.count { it.code in visitCodes }
                                Surface(
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .clickable { onSelectArea(areaName) },
                                    shape = RoundedCornerShape(12.dp),
                                    color = MaterialTheme.colorScheme.surfaceVariant,
                                    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline)
                                ) {
                                    Column(Modifier.padding(12.dp)) {
                                        Row(
                                            modifier = Modifier.fillMaxWidth(),
                                            horizontalArrangement = Arrangement.SpaceBetween
                                        ) {
                                            Text(areaName, fontWeight = FontWeight.Bold, style = MaterialTheme.typography.titleSmall)
                                            Text("${list.size} parties", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary)
                                        }
                                        Spacer(Modifier.height(4.dp))
                                        Text(
                                            "Visit: $toVisit • Due: ${MobileDbHelper.formatInr(dueSum)} • >90d: ${MobileDbHelper.formatInr(due90)}",
                                            style = MaterialTheme.typography.bodySmall,
                                            color = if (due90 > 0) AaradhyaPalette.Bad else MaterialTheme.colorScheme.onSurfaceVariant
                                        )
                                    }
                                }
                            }
                        } else {
                            item {
                                TextButton(onClick = { onSelectArea(null) }) {
                                    Text("← Back to all areas")
                                }
                            }
                            val areaList = (areaGroups[selectedArea] ?: emptyList())
                                .sortedByDescending { it.verifiedOverdue ?: 0.0 }
                            items(areaList, key = { it.code }) { c ->
                                DrilldownPartyRow(
                                    name = c.customerName,
                                    subtitle = "${c.code} • ${c.segment} • Next: ${c.nextVisitDate.ifBlank { "-" }}",
                                    primaryAmt = MobileDbHelper.formatInr(c.verifiedOverdue ?: 0.0),
                                    secondaryAmt = ">90d: ${MobileDbHelper.formatInr(c.bucket90Plus ?: c.creditGuard.d90Plus)}",
                                    isCritical = (c.bucket90Plus ?: c.creditGuard.d90Plus) > 0.0,
                                    onAction = { onStartVisit(c.code) }
                                )
                            }
                        }
                    }

                    "visits" -> {
                        val rows = visitCodes.mapNotNull { code ->
                            val c = custByCode[code]
                            val t = todayItems.firstOrNull { it.customerCode == code }
                            if (c == null && t == null) null else Triple(code, c, t)
                        }
                        if (rows.isEmpty()) {
                            item { Text("No scheduled visits for today.", style = MaterialTheme.typography.bodyMedium) }
                        } else {
                            items(rows, key = { it.first }) { (code, c, t) ->
                                val name = c?.customerName ?: t?.customerName ?: code
                                val area = c?.area?.ifBlank { c.territory } ?: "-"
                                val due = c?.verifiedOverdue ?: 0.0
                                val st = t?.status ?: "Due"
                                DrilldownPartyRow(
                                    name = name,
                                    subtitle = "$code • $area • Status: $st",
                                    primaryAmt = MobileDbHelper.formatInr(due),
                                    secondaryAmt = c?.nextVisitDate?.takeIf { it.isNotBlank() }?.let { "Beat: $it" } ?: "",
                                    isCritical = (c?.bucket90Plus ?: 0.0) > 0.0,
                                    onAction = { onStartVisit(code) }
                                )
                            }
                        }
                    }

                    "total_due" -> {
                        val dueList = allCustomers
                            .filter { (it.verifiedOverdue ?: 0.0) > 0.0 }
                            .sortedByDescending { it.verifiedOverdue ?: 0.0 }
                        if (dueList.isEmpty()) {
                            item { Text("No overdue parties found.", style = MaterialTheme.typography.bodyMedium) }
                        } else {
                            items(dueList, key = { it.code }) { c ->
                                val d90 = c.bucket90Plus ?: c.creditGuard.d90Plus
                                DrilldownPartyRow(
                                    name = c.customerName,
                                    subtitle = "${c.code} • ${c.area.ifBlank { c.territory.ifBlank { "-" } }} • ${c.assignedRep.ifBlank { "Unassigned" }}",
                                    primaryAmt = MobileDbHelper.formatInr(c.verifiedOverdue ?: 0.0),
                                    secondaryAmt = if (d90 > 0) ">90d: ${MobileDbHelper.formatInr(d90)}" else c.financialRiskBand,
                                    isCritical = d90 > 0.0,
                                    onAction = { onStartVisit(c.code) }
                                )
                            }
                        }
                    }

                    else -> {
                        val d90List = allCustomers
                            .filter { (it.bucket90Plus ?: it.creditGuard.d90Plus) > 0.0 }
                            .sortedByDescending { it.bucket90Plus ?: it.creditGuard.d90Plus }
                        if (d90List.isEmpty()) {
                            item { Text("No >90 days overdue parties.", style = MaterialTheme.typography.bodyMedium) }
                        } else {
                            items(d90List, key = { it.code }) { c ->
                                val d90 = c.bucket90Plus ?: c.creditGuard.d90Plus
                                DrilldownPartyRow(
                                    name = c.customerName,
                                    subtitle = "${c.code} • ${c.area.ifBlank { c.territory.ifBlank { "-" } }} • Total: ${MobileDbHelper.formatInr(c.verifiedOverdue ?: 0.0)}",
                                    primaryAmt = MobileDbHelper.formatInr(d90),
                                    secondaryAmt = "MUST COLLECT (>90d)",
                                    isCritical = true,
                                    onAction = { onStartVisit(c.code) }
                                )
                            }
                        }
                    }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onDismiss) { Text("Close") }
        }
    )
}

@Composable
private fun DrilldownPartyRow(
    name: String,
    subtitle: String,
    primaryAmt: String,
    secondaryAmt: String,
    isCritical: Boolean,
    onAction: () -> Unit
) {
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(onClick = onAction),
        shape = RoundedCornerShape(10.dp),
        color = MaterialTheme.colorScheme.surface,
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline)
    ) {
        Row(
            modifier = Modifier.padding(10.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text(name, fontWeight = FontWeight.SemiBold, style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(subtitle, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2)
            }
            Spacer(Modifier.width(8.dp))
            Column(horizontalAlignment = Alignment.End) {
                Text(
                    primaryAmt,
                    fontWeight = FontWeight.Bold,
                    style = MaterialTheme.typography.labelLarge,
                    color = if (isCritical) AaradhyaPalette.Bad else MaterialTheme.colorScheme.primary
                )
                if (secondaryAmt.isNotBlank()) {
                    Text(
                        secondaryAmt,
                        style = MaterialTheme.typography.labelSmall,
                        color = if (isCritical) AaradhyaPalette.Bad else MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
            }
        }
    }
}
