package com.aaradhya.fieldcompanion.ui.compose

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CalendarToday
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material.icons.rounded.ShoppingCart
import androidx.compose.material.icons.rounded.Storefront
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.ExposedDropdownMenuDefaults
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.MenuAnchorType
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.aaradhya.fieldcompanion.data.MobileDbHelper
import com.aaradhya.fieldcompanion.model.BootstrapPack
import com.aaradhya.fieldcompanion.model.ChemistItem
import com.aaradhya.fieldcompanion.model.ScheduledVisitItem
import com.aaradhya.fieldcompanion.model.VisitTicketItem
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaPalette

@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
fun VisitAndOrderScreen(
    pack: BootstrapPack?,
    selectedChemistCode: String?,
    onSelectChemist: (String) -> Unit,
    onOpenOrderCart: (ChemistItem) -> Unit,
    onPickFollowupDate: ((String) -> Unit) -> Unit,
    onSaveVisit: (
        chemist: ChemistItem,
        purpose: String,
        outcome: String,
        orderValue: Double,
        nextFollowup: String?,
        notes: String
    ) -> Unit,
    onClickTicket: (VisitTicketItem) -> Unit,
    onClickScheduledVisit: (ScheduledVisitItem) -> Unit
) {
    val haptics = LocalHapticFeedback.current
    val chemists = pack?.customers ?: emptyList()
    val tickets = pack?.visitTickets ?: emptyList()
    val scheduled = pack?.scheduledVisits ?: emptyList()
    val recentVisits = pack?.recentVisits ?: emptyList()
    val fastMoving = pack?.fastMovingItems ?: emptyList()

    var subTab by remember { mutableIntStateOf(0) } // 0=Log Visit & Order, 1=Tickets & Beat, 2=Fast-Moving SKUs
    val subTabs = listOf("Log Visit", "Tickets (${tickets.size})", "Fast SKUs")

    val selectedChemist = remember(chemists, selectedChemistCode) {
        chemists.firstOrNull { it.code == selectedChemistCode } ?: chemists.firstOrNull()
    }

    var chemistDropdownOpen by remember { mutableStateOf(false) }
    var chemistFilterText by remember(selectedChemist?.code) {
        mutableStateOf(selectedChemist?.let { "${it.customerName} (${it.code})" } ?: "")
    }

    val purposes = listOf("Order collection", "Payment follow-up", "Product pitch", "Stock check")
    val outcomes = listOf("Order received", "Payment promised", "Follow-up required", "Owner unavailable", "No order")
    var selectedPurpose by remember { mutableStateOf(purposes.first()) }
    var selectedOutcome by remember { mutableStateOf(outcomes.first()) }
    var orderValueStr by remember { mutableStateOf("0") }
    var nextFollowup by remember { mutableStateOf("") }
    var visitNotes by remember { mutableStateOf("") }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(MaterialTheme.colorScheme.background)
    ) {
        Surface(color = MaterialTheme.colorScheme.surface) {
            SingleChoiceSegmentedButtonRow(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 12.dp, vertical = 8.dp)
            ) {
                subTabs.forEachIndexed { idx, label ->
                    SegmentedButton(
                        selected = subTab == idx,
                        onClick = { subTab = idx },
                        shape = SegmentedButtonDefaults.itemShape(index = idx, count = subTabs.size)
                    ) {
                        Text(label, maxLines = 1)
                    }
                }
            }
        }

        when (subTab) {
            0 -> {
                LazyColumn(
                    modifier = Modifier.fillMaxSize(),
                    contentPadding = PaddingValues(14.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    // Chemist Selection & Context Card
                    item {
                        Surface(
                            modifier = Modifier.fillMaxWidth(),
                            shape = RoundedCornerShape(18.dp),
                            color = MaterialTheme.colorScheme.surface,
                            border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline)
                        ) {
                            Column(modifier = Modifier.padding(16.dp)) {
                                Text(
                                    text = "Select Chemist",
                                    style = MaterialTheme.typography.titleSmall,
                                    fontWeight = FontWeight.Bold
                                )
                                Spacer(Modifier.height(8.dp))

                                ExposedDropdownMenuBox(
                                    expanded = chemistDropdownOpen,
                                    onExpandedChange = { chemistDropdownOpen = it }
                                ) {
                                    OutlinedTextField(
                                        value = chemistFilterText,
                                        onValueChange = {
                                            chemistFilterText = it
                                            chemistDropdownOpen = true
                                        },
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .menuAnchor(MenuAnchorType.PrimaryEditable, true),
                                        singleLine = true,
                                        shape = RoundedCornerShape(12.dp),
                                        leadingIcon = { Icon(Icons.Rounded.Storefront, contentDescription = null) },
                                        trailingIcon = {
                                            ExposedDropdownMenuDefaults.TrailingIcon(expanded = chemistDropdownOpen)
                                        },
                                        placeholder = { Text("Search chemist name or code") }
                                    )

                                    val matching = chemists.filter {
                                        val q = chemistFilterText.trim().lowercase()
                                        q.isBlank() ||
                                            "${it.customerName} (${it.code})".lowercase().contains(q) ||
                                            it.area.lowercase().contains(q)
                                    }.take(25)

                                    ExposedDropdownMenu(
                                        expanded = chemistDropdownOpen && matching.isNotEmpty(),
                                        onDismissRequest = { chemistDropdownOpen = false }
                                    ) {
                                        matching.forEach { c ->
                                            DropdownMenuItem(
                                                text = {
                                                    Column {
                                                        Text(
                                                            "${c.customerName} (${c.code})",
                                                            fontWeight = FontWeight.Medium,
                                                            maxLines = 1,
                                                            overflow = TextOverflow.Ellipsis
                                                        )
                                                        Text(
                                                            "${c.area.ifBlank { c.city }} • ${c.daysSince}d ago",
                                                            style = MaterialTheme.typography.bodySmall,
                                                            color = MaterialTheme.colorScheme.onSurfaceVariant
                                                        )
                                                    }
                                                },
                                                onClick = {
                                                    chemistFilterText = "${c.customerName} (${c.code})"
                                                    chemistDropdownOpen = false
                                                    onSelectChemist(c.code)
                                                }
                                            )
                                        }
                                    }
                                }

                                if (selectedChemist != null) {
                                    Spacer(Modifier.height(10.dp))
                                    val dueTxt = if (selectedChemist.reconciliationStatus == "Reconciled") {
                                        MobileDbHelper.formatInr(selectedChemist.verifiedOverdue)
                                    } else {
                                        "Unreconciled"
                                    }
                                    Surface(
                                        modifier = Modifier.fillMaxWidth(),
                                        shape = RoundedCornerShape(12.dp),
                                        color = MaterialTheme.colorScheme.surfaceVariant
                                    ) {
                                        Column(
                                            modifier = Modifier.padding(12.dp),
                                            verticalArrangement = Arrangement.spacedBy(4.dp)
                                        ) {
                                            Row(
                                                modifier = Modifier.fillMaxWidth(),
                                                horizontalArrangement = Arrangement.SpaceBetween,
                                                verticalAlignment = Alignment.CenterVertically
                                            ) {
                                                Text(
                                                    text = "${selectedChemist.area.ifBlank { selectedChemist.city.ifBlank { "Beat" } }} • ${selectedChemist.daysSince}d since order",
                                                    style = MaterialTheme.typography.labelMedium,
                                                    color = MaterialTheme.colorScheme.onSurface
                                                )
                                                Row(verticalAlignment = Alignment.CenterVertically) {
                                                    Icon(
                                                        Icons.Rounded.LocationOn,
                                                        contentDescription = null,
                                                        tint = if (selectedChemist.storeLat != null) AaradhyaPalette.Ok else MaterialTheme.colorScheme.onSurfaceVariant,
                                                        modifier = Modifier.size(14.dp)
                                                    )
                                                    Spacer(Modifier.width(2.dp))
                                                    Text(
                                                        text = if (selectedChemist.storeLat != null) "GPS Pinned" else "Auto GPS",
                                                        style = MaterialTheme.typography.labelSmall,
                                                        color = if (selectedChemist.storeLat != null) AaradhyaPalette.Ok else MaterialTheme.colorScheme.onSurfaceVariant
                                                    )
                                                }
                                            }
                                            Text(
                                                text = "Verified Dues: $dueTxt • Status: ${selectedChemist.assignmentStatus}",
                                                style = MaterialTheme.typography.bodySmall,
                                                color = MaterialTheme.colorScheme.onSurfaceVariant
                                            )
                                            if (selectedChemist.topSkus.isNotEmpty()) {
                                                Text(
                                                    text = "Top SKUs: ${selectedChemist.topSkus.take(3).joinToString(", ")}",
                                                    style = MaterialTheme.typography.bodySmall,
                                                    color = MaterialTheme.colorScheme.primary
                                                )
                                            }
                                        }
                                    }

                                    Spacer(Modifier.height(10.dp))

                                    FilledTonalButton(
                                        onClick = { onOpenOrderCart(selectedChemist) },
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .height(46.dp),
                                        shape = RoundedCornerShape(12.dp)
                                    ) {
                                        Icon(Icons.Rounded.ShoppingCart, contentDescription = null, modifier = Modifier.size(18.dp))
                                        Spacer(Modifier.width(8.dp))
                                        Text("Take SKU Order (Quick-Order Cart)")
                                    }
                                }
                            }
                        }
                    }

                    // Visit Outcome & Log Card
                    item {
                        Surface(
                            modifier = Modifier.fillMaxWidth(),
                            shape = RoundedCornerShape(18.dp),
                            color = MaterialTheme.colorScheme.surface,
                            border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline)
                        ) {
                            Column(modifier = Modifier.padding(16.dp)) {
                                Text(
                                    text = "Log Field Visit",
                                    style = MaterialTheme.typography.titleSmall,
                                    fontWeight = FontWeight.Bold
                                )
                                Spacer(Modifier.height(8.dp))

                                Text(
                                    text = "Purpose",
                                    style = MaterialTheme.typography.labelMedium,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant
                                )
                                FlowRow(
                                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                                    verticalArrangement = Arrangement.spacedBy(4.dp)
                                ) {
                                    purposes.forEach { p ->
                                        FilterChip(
                                            selected = selectedPurpose == p,
                                            onClick = { selectedPurpose = p },
                                            label = { Text(p) }
                                        )
                                    }
                                }

                                Spacer(Modifier.height(8.dp))

                                Text(
                                    text = "Outcome",
                                    style = MaterialTheme.typography.labelMedium,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant
                                )
                                FlowRow(
                                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                                    verticalArrangement = Arrangement.spacedBy(4.dp)
                                ) {
                                    outcomes.forEach { o ->
                                        FilterChip(
                                            selected = selectedOutcome == o,
                                            onClick = { selectedOutcome = o },
                                            label = { Text(o) }
                                        )
                                    }
                                }

                                Spacer(Modifier.height(10.dp))

                                Row(
                                    modifier = Modifier.fillMaxWidth(),
                                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                                ) {
                                    OutlinedTextField(
                                        value = orderValueStr,
                                        onValueChange = { orderValueStr = it },
                                        modifier = Modifier.weight(1f),
                                        singleLine = true,
                                        shape = RoundedCornerShape(12.dp),
                                        label = { Text("Order Value (₹)") },
                                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal)
                                    )
                                    OutlinedTextField(
                                        value = nextFollowup,
                                        onValueChange = {},
                                        readOnly = true,
                                        modifier = Modifier
                                            .weight(1f)
                                            .clickable { onPickFollowupDate { nextFollowup = it } },
                                        singleLine = true,
                                        shape = RoundedCornerShape(12.dp),
                                        label = { Text("Next Follow-up") },
                                        trailingIcon = {
                                            IconButton(onClick = { onPickFollowupDate { nextFollowup = it } }) {
                                                Icon(Icons.Rounded.CalendarToday, contentDescription = "Pick date", modifier = Modifier.size(18.dp))
                                            }
                                        }
                                    )
                                }

                                Spacer(Modifier.height(10.dp))

                                OutlinedTextField(
                                    value = visitNotes,
                                    onValueChange = { visitNotes = it },
                                    modifier = Modifier.fillMaxWidth(),
                                    minLines = 2,
                                    maxLines = 4,
                                    shape = RoundedCornerShape(12.dp),
                                    label = { Text("Visit Notes / Stock Feedback") }
                                )

                                Spacer(Modifier.height(14.dp))

                                Button(
                                    onClick = {
                                        val c = selectedChemist ?: return@Button
                                        haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                                        onSaveVisit(
                                            c,
                                            selectedPurpose,
                                            selectedOutcome,
                                            orderValueStr.toDoubleOrNull() ?: 0.0,
                                            nextFollowup.trim().takeIf { it.isNotEmpty() },
                                            visitNotes.trim()
                                        )
                                        orderValueStr = "0"
                                        nextFollowup = ""
                                        visitNotes = ""
                                    },
                                    enabled = selectedChemist != null,
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .height(50.dp),
                                    shape = RoundedCornerShape(12.dp)
                                ) {
                                    Icon(Icons.Rounded.CheckCircle, contentDescription = null, modifier = Modifier.size(18.dp))
                                    Spacer(Modifier.width(8.dp))
                                    Text("Save Visit (Queues Offline)", fontWeight = FontWeight.SemiBold)
                                }
                            }
                        }
                    }
                }
            }

            1 -> {
                LazyColumn(
                    modifier = Modifier.fillMaxSize(),
                    contentPadding = PaddingValues(14.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    item {
                        Text(
                            text = "Assigned Visit Tickets (${tickets.size})",
                            style = MaterialTheme.typography.titleMedium
                        )
                    }
                    if (tickets.isEmpty()) {
                        item {
                            EmptyStateCard("No open recurring visit tickets.")
                        }
                    } else {
                        items(tickets, key = { it.ticketId }) { t ->
                            Surface(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .clickable { onClickTicket(t) },
                                shape = RoundedCornerShape(14.dp),
                                color = MaterialTheme.colorScheme.surface,
                                border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline)
                            ) {
                                Row(
                                    modifier = Modifier.padding(14.dp),
                                    verticalAlignment = Alignment.CenterVertically
                                ) {
                                    Column(modifier = Modifier.weight(1f)) {
                                        Text(
                                            text = t.customerName,
                                            style = MaterialTheme.typography.titleSmall,
                                            fontWeight = FontWeight.SemiBold
                                        )
                                        Text(
                                            text = "Due ${t.scheduledDate} • Every ${t.gapDays}d • ${t.territory}",
                                            style = MaterialTheme.typography.bodySmall,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant
                                        )
                                    }
                                    Surface(
                                        shape = RoundedCornerShape(8.dp),
                                        color = MaterialTheme.colorScheme.primaryContainer
                                    ) {
                                        Text(
                                            text = t.status,
                                            modifier = Modifier.padding(horizontal = 10.dp, vertical = 4.dp),
                                            style = MaterialTheme.typography.labelSmall,
                                            color = MaterialTheme.colorScheme.onPrimaryContainer
                                        )
                                    }
                                }
                            }
                        }
                    }

                    item {
                        Spacer(Modifier.height(4.dp))
                        Text(
                            text = "Scheduled Visits (${scheduled.size})",
                            style = MaterialTheme.typography.titleMedium
                        )
                    }
                    if (scheduled.isEmpty()) {
                        item { EmptyStateCard("No scheduled visits synced.") }
                    } else {
                        items(scheduled, key = { it.visitId }) { sv ->
                            Surface(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .clickable { onClickScheduledVisit(sv) },
                                shape = RoundedCornerShape(14.dp),
                                color = MaterialTheme.colorScheme.surface,
                                border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline)
                            ) {
                                Column(modifier = Modifier.padding(14.dp)) {
                                    Text(
                                        text = "${sv.customerName} • ${sv.visitDate}",
                                        style = MaterialTheme.typography.titleSmall,
                                        fontWeight = FontWeight.SemiBold
                                    )
                                    Text(
                                        text = "${sv.purpose} • ${sv.status} (${sv.outcome})",
                                        style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant
                                    )
                                }
                            }
                        }
                    }

                    if (recentVisits.isNotEmpty()) {
                        item {
                            Spacer(Modifier.height(4.dp))
                            Text(
                                text = "Recent Visit Log (${recentVisits.size})",
                                style = MaterialTheme.typography.titleMedium
                            )
                        }
                        items(recentVisits.take(15), key = { it.id }) { rv ->
                            Surface(
                                modifier = Modifier.fillMaxWidth(),
                                shape = RoundedCornerShape(12.dp),
                                color = MaterialTheme.colorScheme.surface,
                                border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline)
                            ) {
                                Column(modifier = Modifier.padding(12.dp)) {
                                    Text(rv.title, style = MaterialTheme.typography.titleSmall)
                                    Text(
                                        rv.subtitle,
                                        style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant
                                    )
                                }
                            }
                        }
                    }
                }
            }

            else -> {
                LazyColumn(
                    modifier = Modifier.fillMaxSize(),
                    contentPadding = PaddingValues(14.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    item {
                        Text(
                            text = "Fast-Moving SKUs (${fastMoving.size})",
                            style = MaterialTheme.typography.titleMedium
                        )
                    }
                    if (fastMoving.isEmpty()) {
                        item {
                            EmptyStateCard("No fast-moving SKUs synced yet.")
                        }
                    } else {
                        items(fastMoving, key = { it.productCode }) { fm ->
                            val covDays = fm.stockCoverageDays
                            val covFrac = ((covDays ?: 0.0) / 30.0).toFloat().coerceIn(0f, 1f)
                            val covColor = when {
                                covDays == null -> MaterialTheme.colorScheme.primary
                                covDays < 7.0 -> AaradhyaPalette.Bad
                                covDays < 15.0 -> AaradhyaPalette.Warn
                                else -> AaradhyaPalette.Ok
                            }
                            Surface(
                                modifier = Modifier.fillMaxWidth(),
                                shape = RoundedCornerShape(14.dp),
                                color = MaterialTheme.colorScheme.surface,
                                border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline)
                            ) {
                                Column(modifier = Modifier.padding(14.dp)) {
                                    Row(
                                        modifier = Modifier.fillMaxWidth(),
                                        horizontalArrangement = Arrangement.SpaceBetween
                                    ) {
                                        Text(
                                            text = fm.productName,
                                            style = MaterialTheme.typography.titleSmall,
                                            fontWeight = FontWeight.SemiBold,
                                            modifier = Modifier.weight(1f),
                                            maxLines = 1,
                                            overflow = TextOverflow.Ellipsis
                                        )
                                        Spacer(Modifier.width(8.dp))
                                        Text(
                                            text = "${fm.salesDays90d}d active",
                                            style = MaterialTheme.typography.labelSmall,
                                            color = MaterialTheme.colorScheme.primary
                                        )
                                    }
                                    Spacer(Modifier.height(4.dp))
                                    Text(
                                        text = "90d Sold: ${fm.salesQty90d.toInt()} ${fm.unit} • Closing Stock: ${fm.closingQty.toInt()}" +
                                            (covDays?.let { " • Coverage: ${it.toInt()}d" } ?: ""),
                                        style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant
                                    )
                                    if (covDays != null) {
                                        Spacer(Modifier.height(8.dp))
                                        LinearProgressBar(progress = covFrac, color = covColor)
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun EmptyStateCard(message: String) {
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(14.dp),
        color = MaterialTheme.colorScheme.surface,
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline)
    ) {
        Text(
            text = message,
            modifier = Modifier.padding(18.dp),
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
    }
}
