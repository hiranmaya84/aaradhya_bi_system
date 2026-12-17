package com.aaradhya.fieldcompanion.ui.compose

import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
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
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.aaradhya.fieldcompanion.model.BootstrapPack
import com.aaradhya.fieldcompanion.model.MrCustomerForecastItem
import com.aaradhya.fieldcompanion.model.MrDemandItem
import com.aaradhya.fieldcompanion.model.MrProfitItem
import com.aaradhya.fieldcompanion.model.MrTraceItem
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaPalette
import java.text.NumberFormat
import java.util.Locale
import kotlin.math.roundToInt

private fun fmtInr(v: Double): String {
    val nf = NumberFormat.getNumberInstance(Locale("en", "IN"))
    nf.maximumFractionDigits = 0
    return "\u20B9${nf.format(v.roundToInt())}"
}

private fun fmtQty(v: Double): String {
    return if (v % 1.0 == 0.0) v.toInt().toString() else String.format(Locale.US, "%.1f", v)
}

@Composable
fun MrPortalScreen(
    pack: BootstrapPack?,
    isSyncing: Boolean,
    onSyncNow: () -> Unit
) {
    val mr = pack?.mrPack
    var selectedTab by rememberSaveable { mutableIntStateOf(0) }
    var searchQuery by rememberSaveable { mutableStateOf("") }
    var selectedCompany by rememberSaveable { mutableStateOf("ALL") }

    val tabs = listOf("Traceability", "Customers", "Demand", "Profit")

    Surface(
        modifier = Modifier.fillMaxSize(),
        color = MaterialTheme.colorScheme.background
    ) {
        if (mr == null) {
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(24.dp),
                contentAlignment = Alignment.Center
            ) {
                Card(
                    shape = RoundedCornerShape(16.dp),
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)
                ) {
                    Column(
                        modifier = Modifier.padding(20.dp),
                        horizontalAlignment = Alignment.CenterHorizontally
                    ) {
                        Text(
                            text = "MR Company Portal",
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.Bold,
                            color = AaradhyaPalette.Cobalt
                        )
                        Spacer(Modifier.height(8.dp))
                        Text(
                            text = if (isSyncing) {
                                "Syncing your company stock, customer forecasts, and demand..."
                            } else {
                                "No MR company data synced yet. Tap Sync Now or ask your Administrator to assign companies to your MR account."
                            },
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                        Spacer(Modifier.height(14.dp))
                        Button(
                            onClick = onSyncNow,
                            enabled = !isSyncing,
                            colors = ButtonDefaults.buttonColors(containerColor = AaradhyaPalette.Cobalt)
                        ) {
                            Text(if (isSyncing) "Syncing..." else "Sync Now")
                        }
                    }
                }
            }
            return@Surface
        }

        val q = searchQuery.trim().lowercase()
        val compFilter = selectedCompany

        val filteredTrace = remember(mr.traceability, q, compFilter) {
            mr.traceability.filter { item ->
                (compFilter == "ALL" || item.company.equals(compFilter, ignoreCase = true)) &&
                    (q.isEmpty() ||
                        item.productName.lowercase().contains(q) ||
                        item.productCode.lowercase().contains(q) ||
                        item.supplierName.lowercase().contains(q) ||
                        item.customerName.lowercase().contains(q) ||
                        item.batchNumber.lowercase().contains(q))
            }
        }
        val filteredCustomers = remember(mr.customerForecasts, q) {
            mr.customerForecasts.filter { item ->
                q.isEmpty() ||
                    item.customerName.lowercase().contains(q) ||
                    item.city.lowercase().contains(q) ||
                    item.area.lowercase().contains(q) ||
                    item.customerPersona.lowercase().contains(q)
            }
        }
        val filteredDemand = remember(mr.demandForecasts, q, compFilter) {
            mr.demandForecasts.filter { item ->
                (compFilter == "ALL" || item.company.equals(compFilter, ignoreCase = true)) &&
                    (q.isEmpty() ||
                        item.productName.lowercase().contains(q) ||
                        item.productCode.lowercase().contains(q) ||
                        item.stockistAction.lowercase().contains(q))
            }
        }
        val filteredProfit = remember(mr.itemProfitability, q, compFilter) {
            mr.itemProfitability.filter { item ->
                (compFilter == "ALL" || item.company.equals(compFilter, ignoreCase = true)) &&
                    (q.isEmpty() ||
                        item.productName.lowercase().contains(q) ||
                        item.productCode.lowercase().contains(q))
            }
        }

        LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(14.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            item {
                Card(
                    shape = RoundedCornerShape(16.dp),
                    colors = CardDefaults.cardColors(containerColor = AaradhyaPalette.Cobalt)
                ) {
                    Column(modifier = Modifier.padding(16.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Column(modifier = Modifier.weight(1f)) {
                                Text(
                                    text = "MR Company Portal",
                                    style = MaterialTheme.typography.titleMedium,
                                    fontWeight = FontWeight.Bold,
                                    color = Color.White
                                )
                                Text(
                                    text = if (mr.assignedCompanies.isEmpty()) {
                                        "No assigned companies"
                                    } else {
                                        "Companies: ${mr.assignedCompanies.joinToString(", ")}"
                                    },
                                    style = MaterialTheme.typography.bodySmall,
                                    color = Color.White.copy(alpha = 0.85f),
                                    maxLines = 2,
                                    overflow = TextOverflow.Ellipsis
                                )
                            }
                            Spacer(Modifier.width(8.dp))
                            Button(
                                onClick = onSyncNow,
                                enabled = !isSyncing,
                                colors = ButtonDefaults.buttonColors(
                                    containerColor = Color.White,
                                    contentColor = AaradhyaPalette.Cobalt
                                ),
                                contentPadding = PaddingValues(horizontal = 12.dp, vertical = 6.dp)
                            ) {
                                Text(if (isSyncing) "Syncing" else "Sync", fontWeight = FontWeight.SemiBold)
                            }
                        }

                        Spacer(Modifier.height(12.dp))
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp)
                        ) {
                            MrKpiTile(
                                label = "Actual Sale",
                                value = fmtInr(mr.summary.totalActualSale),
                                modifier = Modifier.weight(1f)
                            )
                            MrKpiTile(
                                label = "Purchase Val",
                                value = fmtInr(mr.summary.totalPurchaseValue),
                                modifier = Modifier.weight(1f)
                            )
                        }
                        Spacer(Modifier.height(8.dp))
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp)
                        ) {
                            MrKpiTile(
                                label = "Gross Profit (${mr.summary.profitPct}%)",
                                value = fmtInr(mr.summary.totalGrossProfit),
                                modifier = Modifier.weight(1f)
                            )
                            MrKpiTile(
                                label = "Urgent Restocks",
                                value = "${mr.summary.urgentRestockCount} / ${mr.summary.skuCount} SKUs",
                                modifier = Modifier.weight(1f)
                            )
                        }
                    }
                }
            }

            item {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    tabs.forEachIndexed { idx, label ->
                        FilterChip(
                            selected = selectedTab == idx,
                            onClick = { selectedTab = idx },
                            label = {
                                Text(
                                    text = label,
                                    fontWeight = if (selectedTab == idx) FontWeight.Bold else FontWeight.Medium
                                )
                            },
                            colors = FilterChipDefaults.filterChipColors(
                                selectedContainerColor = AaradhyaPalette.Cobalt,
                                selectedLabelColor = Color.White
                            )
                        )
                    }
                }
            }

            if (mr.assignedCompanies.size > 1 && selectedTab != 1) {
                item {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .horizontalScroll(rememberScrollState()),
                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        FilterChip(
                            selected = selectedCompany == "ALL",
                            onClick = { selectedCompany = "ALL" },
                            label = { Text("All Companies") }
                        )
                        mr.assignedCompanies.forEach { comp ->
                            FilterChip(
                                selected = selectedCompany.equals(comp, ignoreCase = true),
                                onClick = { selectedCompany = comp },
                                label = { Text(comp) }
                            )
                        }
                    }
                }
            }

            item {
                OutlinedTextField(
                    value = searchQuery,
                    onValueChange = { searchQuery = it },
                    modifier = Modifier.fillMaxWidth(),
                    singleLine = true,
                    placeholder = {
                        Text(
                            when (selectedTab) {
                                0 -> "Search product, supplier, customer, batch..."
                                1 -> "Search customer, city, persona..."
                                2 -> "Search product or stockist action..."
                                else -> "Search product profitability..."
                            }
                        )
                    },
                    shape = RoundedCornerShape(12.dp)
                )
            }

            when (selectedTab) {
                0 -> {
                    if (filteredTrace.isEmpty()) {
                        item { EmptyStateCard("No stock movements found for this filter.") }
                    } else {
                        items(filteredTrace) { item -> MrTraceCard(item) }
                    }
                }
                1 -> {
                    if (filteredCustomers.isEmpty()) {
                        item { EmptyStateCard("No customer forecasts found.") }
                    } else {
                        items(filteredCustomers) { item -> MrCustomerForecastCard(item) }
                    }
                }
                2 -> {
                    if (filteredDemand.isEmpty()) {
                        item { EmptyStateCard("No monthly demand predictions found.") }
                    } else {
                        items(filteredDemand) { item -> MrDemandCard(item) }
                    }
                }
                else -> {
                    if (filteredProfit.isEmpty()) {
                        item { EmptyStateCard("No profitability records found.") }
                    } else {
                        items(filteredProfit) { item -> MrProfitCard(item) }
                    }
                }
            }
        }
    }
}

@Composable
private fun MrKpiTile(label: String, value: String, modifier: Modifier = Modifier) {
    Box(
        modifier = modifier
            .background(Color.White.copy(alpha = 0.14f), RoundedCornerShape(10.dp))
            .padding(horizontal = 10.dp, vertical = 8.dp)
    ) {
        Column {
            Text(
                text = label,
                style = MaterialTheme.typography.labelSmall,
                color = Color.White.copy(alpha = 0.85f),
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
            Text(
                text = value,
                style = MaterialTheme.typography.titleSmall,
                fontWeight = FontWeight.Bold,
                color = Color.White,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
        }
    }
}

@Composable
private fun EmptyStateCard(message: String) {
    Card(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(12.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)
    ) {
        Text(
            text = message,
            modifier = Modifier.padding(16.dp),
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
    }
}

@Composable
private fun MrTraceCard(item: MrTraceItem) {
    val isSale = item.qtyOut > 0
    Card(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(12.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)
    ) {
        Column(modifier = Modifier.padding(14.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = item.productName.ifBlank { item.productCode },
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.Bold,
                    color = MaterialTheme.colorScheme.onSurface,
                    modifier = Modifier.weight(1f),
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
                Spacer(Modifier.width(8.dp))
                Text(
                    text = if (isSale) "OUT ${fmtQty(item.qtyOut)}" else "IN ${fmtQty(item.qtyIn)}",
                    style = MaterialTheme.typography.labelMedium,
                    fontWeight = FontWeight.Bold,
                    color = if (isSale) AaradhyaPalette.Cobalt else AaradhyaPalette.Ok
                )
            }
            Spacer(Modifier.height(4.dp))
            Text(
                text = "${item.txDate} · ${item.movementType} · ${item.company}" +
                    if (item.batchNumber.isNotBlank()) " · Batch ${item.batchNumber}" else "",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )
            HorizontalDivider(modifier = Modifier.padding(vertical = 8.dp), color = MaterialTheme.colorScheme.outline)
            Text(
                text = "Distributor/Supplier: ${item.supplierName.ifBlank { "—" }}",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurface
            )
            if (item.customerName.isNotBlank()) {
                Text(
                    text = "Sold To Customer: ${item.customerName}",
                    style = MaterialTheme.typography.bodySmall,
                    fontWeight = FontWeight.Medium,
                    color = AaradhyaPalette.Cobalt
                )
            }
            Text(
                text = "Value: ${fmtInr(item.value)}",
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )
        }
    }
}

@Composable
private fun MrCustomerForecastCard(item: MrCustomerForecastItem) {
    val personaColor = when {
        item.customerPersona.contains("At-Risk", ignoreCase = true) -> AaradhyaPalette.Bad
        item.customerPersona.contains("High-Value", ignoreCase = true) -> AaradhyaPalette.Ok
        else -> AaradhyaPalette.Cobalt
    }
    Card(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(12.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)
    ) {
        Column(modifier = Modifier.padding(14.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = item.customerName,
                        style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.Bold,
                        color = MaterialTheme.colorScheme.onSurface,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                    )
                    Text(
                        text = listOf(item.city, item.area).filter { it.isNotBlank() }.joinToString(" · ").ifBlank { item.customerCode },
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
                Spacer(Modifier.width(8.dp))
                Box(
                    modifier = Modifier
                        .background(personaColor.copy(alpha = 0.12f), RoundedCornerShape(8.dp))
                        .padding(horizontal = 8.dp, vertical = 4.dp)
                ) {
                    Text(
                        text = item.customerPersona,
                        style = MaterialTheme.typography.labelSmall,
                        fontWeight = FontWeight.Bold,
                        color = personaColor
                    )
                }
            }
            Spacer(Modifier.height(8.dp))
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Column {
                    Text("Monthly Worth", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(fmtInr(item.avgMonthlyWorth), style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.Bold)
                }
                Column {
                    Text("Yearly Worth", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(fmtInr(item.projectedYearlyWorth), style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.Bold, color = AaradhyaPalette.Cobalt)
                }
                Column(horizontalAlignment = Alignment.End) {
                    Text("Trend", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(
                        text = "${if (item.trendPct >= 0) "+" else ""}${item.trendPct}%",
                        style = MaterialTheme.typography.bodyMedium,
                        fontWeight = FontWeight.Bold,
                        color = if (item.trendPct >= 0) AaradhyaPalette.Ok else AaradhyaPalette.Bad
                    )
                }
            }
            Spacer(Modifier.height(6.dp))
            Text(
                text = "Investment: ${item.investmentPriority} · Last order ${item.daysSinceLastOrder}d ago",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )
        }
    }
}

@Composable
private fun MrDemandCard(item: MrDemandItem) {
    val urgent = item.stockistAction.contains("Urgent", ignoreCase = true)
    val plan = item.stockistAction.contains("Plan Restock", ignoreCase = true)
    val actionColor = when {
        urgent -> AaradhyaPalette.Bad
        plan -> AaradhyaPalette.Warn
        else -> AaradhyaPalette.Ok
    }
    Card(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(12.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)
    ) {
        Column(modifier = Modifier.padding(14.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = item.productName.ifBlank { item.productCode },
                        style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.Bold,
                        color = MaterialTheme.colorScheme.onSurface,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                    )
                    Text(
                        text = "${item.company} · Unit: ${item.unit.ifBlank { "Nos" }}",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
                Spacer(Modifier.width(8.dp))
                Box(
                    modifier = Modifier
                        .background(actionColor.copy(alpha = 0.12f), RoundedCornerShape(8.dp))
                        .padding(horizontal = 8.dp, vertical = 4.dp)
                ) {
                    Text(
                        text = item.stockistAction,
                        style = MaterialTheme.typography.labelSmall,
                        fontWeight = FontWeight.Bold,
                        color = actionColor
                    )
                }
            }
            Spacer(Modifier.height(8.dp))
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Column {
                    Text("Next Month Demand", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(fmtQty(item.predictedNextMonthDemand), style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.Bold)
                }
                Column {
                    Text("Closing Stock", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(
                        text = "${fmtQty(item.currentClosingStock)} (${item.stockCoverageMonths?.let { "${it}m" } ?: "—"})",
                        style = MaterialTheme.typography.bodyMedium,
                        fontWeight = FontWeight.SemiBold
                    )
                }
                Column(horizontalAlignment = Alignment.End) {
                    Text("Order Stockist", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(
                        text = fmtQty(item.recommendedStockistOrderQty),
                        style = MaterialTheme.typography.bodyMedium,
                        fontWeight = FontWeight.Bold,
                        color = actionColor
                    )
                }
            }
        }
    }
}

@Composable
private fun MrProfitCard(item: MrProfitItem) {
    val pos = item.grossProfit >= 0
    Card(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(12.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)
    ) {
        Column(modifier = Modifier.padding(14.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = item.productName.ifBlank { item.productCode },
                        style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.Bold,
                        color = MaterialTheme.colorScheme.onSurface,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                    )
                    Text(
                        text = "${item.company} · Purch ${fmtQty(item.netPurchaseQty)} / Sale ${fmtQty(item.netSaleQty)}",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
                Spacer(Modifier.width(8.dp))
                Text(
                    text = item.profitPct?.let { "${it}%" } ?: "—",
                    style = MaterialTheme.typography.labelMedium,
                    fontWeight = FontWeight.Bold,
                    color = if (pos) AaradhyaPalette.Ok else AaradhyaPalette.Bad
                )
            }
            Spacer(Modifier.height(8.dp))
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Column {
                    Text("Actual Sale", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(fmtInr(item.actualSaleValue), style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.Bold)
                }
                Column {
                    Text("COGS", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(fmtInr(item.cogsValue), style = MaterialTheme.typography.bodyMedium)
                }
                Column(horizontalAlignment = Alignment.End) {
                    Text("Gross Profit", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(
                        text = fmtInr(item.grossProfit),
                        style = MaterialTheme.typography.bodyMedium,
                        fontWeight = FontWeight.Bold,
                        color = if (pos) AaradhyaPalette.Ok else AaradhyaPalette.Bad
                    )
                }
            }
        }
    }
}
