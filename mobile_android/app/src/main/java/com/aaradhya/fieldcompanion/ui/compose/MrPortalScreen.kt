package com.aaradhya.fieldcompanion.ui.compose

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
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
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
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
import com.aaradhya.fieldcompanion.model.MrMonthlyStatusItem
import com.aaradhya.fieldcompanion.model.MrProfitItem
import com.aaradhya.fieldcompanion.model.MrSaleLedgerItem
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
    serverUrl: String? = null,
    token: String? = null,
    isSyncing: Boolean,
    isDownloadingExcel: Boolean = false,
    onSyncNow: () -> Unit,
    onDownloadExcel: (String) -> Unit = {}
) {
    val mr = pack?.mrPack
    val photoMap = pack?.productPhotos ?: emptyMap()
    var selectedTab by rememberSaveable { mutableIntStateOf(0) }
    var searchQuery by rememberSaveable { mutableStateOf("") }
    var selectedCompany by rememberSaveable { mutableStateOf("ALL") }
    var selectedMonth by rememberSaveable { mutableStateOf("ALL") }
    var drillProduct by remember { mutableStateOf<MrDemandItem?>(null) }
    var drillCustomer by remember { mutableStateOf<MrCustomerForecastItem?>(null) }

    val tabs = listOf("Traceability", "Customers", "Demand", "Profit", "Monthly")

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
        val monthFilter = selectedMonth
        val availableMonths = remember(mr.monthlyStatus) {
            mr.monthlyStatus.map { it.month }.filter { it.isNotBlank() }.distinct()
        }

        val filteredTrace = remember(mr.traceability, q, compFilter, monthFilter) {
            mr.traceability.filter { item ->
                (compFilter == "ALL" || item.company.equals(compFilter, ignoreCase = true)) &&
                    (monthFilter == "ALL" || item.txDate.startsWith(monthFilter)) &&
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
        val filteredMonthly = remember(mr.monthlyStatus, monthFilter) {
            mr.monthlyStatus.filter { item ->
                monthFilter == "ALL" || item.month == monthFilter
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
                                val subtitleText = when {
                                    mr.assignedTraits.isNotEmpty() -> mr.assignedTraits.joinToString(", ")
                                    mr.assignedCompanies.isNotEmpty() -> "Companies: ${mr.assignedCompanies.joinToString(", ")}"
                                    else -> "No assigned companies"
                                }
                                Text(
                                    text = subtitleText,
                                    style = MaterialTheme.typography.bodySmall,
                                    color = Color.White.copy(alpha = 0.85f),
                                    maxLines = 2,
                                    overflow = TextOverflow.Ellipsis
                                )
                            }
                            Spacer(Modifier.width(8.dp))
                            Column(horizontalAlignment = Alignment.End, verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                Button(
                                    onClick = onSyncNow,
                                    enabled = !isSyncing,
                                    colors = ButtonDefaults.buttonColors(
                                        containerColor = Color.White,
                                        contentColor = AaradhyaPalette.Cobalt
                                    ),
                                    contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp)
                                ) {
                                    Text(if (isSyncing) "Syncing" else "Sync", fontWeight = FontWeight.SemiBold)
                                }
                                Button(
                                    onClick = { onDownloadExcel(monthFilter) },
                                    enabled = !isDownloadingExcel,
                                    colors = ButtonDefaults.buttonColors(
                                        containerColor = AaradhyaPalette.Teal,
                                        contentColor = Color.White
                                    ),
                                    contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp)
                                ) {
                                    Text(
                                        text = if (isDownloadingExcel) "Exporting..." else "Excel",
                                        style = MaterialTheme.typography.labelMedium,
                                        fontWeight = FontWeight.Bold,
                                        color = Color.White
                                    )
                                }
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

            if (availableMonths.isNotEmpty()) {
                item {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .horizontalScroll(rememberScrollState()),
                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        FilterChip(
                            selected = monthFilter == "ALL",
                            onClick = { selectedMonth = "ALL" },
                            label = { Text("All Months") }
                        )
                        availableMonths.forEach { m ->
                            FilterChip(
                                selected = monthFilter == m,
                                onClick = { selectedMonth = m },
                                label = { Text(m) }
                            )
                        }
                    }
                }
            }

            if (mr.assignedCompanies.size > 1 && selectedTab !in listOf(1, 4)) {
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

            if (selectedTab != 4) {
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
            }

            when (selectedTab) {
                0 -> {
                    if (filteredTrace.isEmpty()) {
                        item { EmptyStateCard("No stock movements found for this filter.") }
                    } else {
                        items(filteredTrace) { item ->
                            MrTraceCard(
                                item = item,
                                photoVersion = photoMap[item.productCode.trim().uppercase()],
                                serverUrl = serverUrl,
                                token = token
                            )
                        }
                    }
                }
                1 -> {
                    if (filteredCustomers.isEmpty()) {
                        item { EmptyStateCard("No customer forecasts found.") }
                    } else {
                        items(filteredCustomers) { item ->
                            MrCustomerForecastCard(
                                item = item,
                                onClick = { drillCustomer = item }
                            )
                        }
                    }
                }
                2 -> {
                    if (filteredDemand.isEmpty()) {
                        item { EmptyStateCard("No monthly demand predictions found.") }
                    } else {
                        items(filteredDemand) { item ->
                            MrDemandCard(
                                item = item,
                                photoVersion = photoMap[item.productCode.trim().uppercase()],
                                serverUrl = serverUrl,
                                token = token,
                                onClick = { drillProduct = item }
                            )
                        }
                    }
                }
                3 -> {
                    if (filteredProfit.isEmpty()) {
                        item { EmptyStateCard("No profitability records found.") }
                    } else {
                        items(filteredProfit) { item ->
                            MrProfitCard(
                                item = item,
                                photoVersion = photoMap[item.productCode.trim().uppercase()],
                                serverUrl = serverUrl,
                                token = token
                            )
                        }
                    }
                }
                else -> {
                    if (filteredMonthly.isEmpty()) {
                        item { EmptyStateCard("No month-wise summary data available.") }
                    } else {
                        items(filteredMonthly) { item -> MrMonthlyCard(item) }
                    }
                }
            }
        }

        // Drilldown Dialog: Demand Product -> Mapped Customers
        drillProduct?.let { prod ->
            val rows = remember(mr.salesLedger, prod, monthFilter) {
                mr.salesLedger.filter {
                    it.productCode.equals(prod.productCode, ignoreCase = true) &&
                        (monthFilter == "ALL" || it.month == monthFilter)
                }
            }
            MrDrilldownDialog(
                title = prod.productName.ifBlank { prod.productCode },
                subtitle = "Mapped Customers (${rows.size} sales · Total ${fmtInr(rows.sumOf { it.value })})",
                rows = rows,
                isProductDrill = true,
                photoMap = photoMap,
                serverUrl = serverUrl,
                token = token,
                onDismiss = { drillProduct = null }
            )
        }

        // Drilldown Dialog: Customer -> Mapped Products Purchased
        drillCustomer?.let { cust ->
            val rows = remember(mr.salesLedger, cust, monthFilter) {
                mr.salesLedger.filter {
                    (it.customerCode.equals(cust.customerCode, ignoreCase = true) ||
                        it.customerName.equals(cust.customerName, ignoreCase = true)) &&
                        (monthFilter == "ALL" || it.month == monthFilter)
                }
            }
            MrDrilldownDialog(
                title = cust.customerName,
                subtitle = "Purchased Products (${rows.size} sales · Total ${fmtInr(rows.sumOf { it.value })})",
                rows = rows,
                isProductDrill = false,
                photoMap = photoMap,
                serverUrl = serverUrl,
                token = token,
                onDismiss = { drillCustomer = null }
            )
        }
    }
}

@Composable
private fun MrDrilldownDialog(
    title: String,
    subtitle: String,
    rows: List<MrSaleLedgerItem>,
    isProductDrill: Boolean,
    photoMap: Map<String, String>,
    serverUrl: String?,
    token: String?,
    onDismiss: () -> Unit
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = {
            Column {
                Text(title, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                Text(subtitle, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        },
        text = {
            if (rows.isEmpty()) {
                Text("No sales records found for the selected filter.", style = MaterialTheme.typography.bodyMedium)
            } else {
                LazyColumn(
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(max = 360.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    items(rows) { r ->
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .background(MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.45f), RoundedCornerShape(10.dp))
                                .padding(10.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            if (!isProductDrill) {
                                ProductThumbnail(
                                    productCode = r.productCode,
                                    productName = r.productName,
                                    photoVersion = photoMap[r.productCode.trim().uppercase()],
                                    serverUrl = serverUrl,
                                    token = token,
                                    size = 36.dp
                                )
                                Spacer(Modifier.width(8.dp))
                            }
                            Column(modifier = Modifier.weight(1f)) {
                                Text(
                                    text = if (isProductDrill) r.customerName.ifBlank { r.customerCode } else r.productName.ifBlank { r.productCode },
                                    style = MaterialTheme.typography.bodyMedium,
                                    fontWeight = FontWeight.SemiBold,
                                    color = MaterialTheme.colorScheme.onSurface
                                )
                                Spacer(Modifier.height(2.dp))
                                Row(
                                    modifier = Modifier.fillMaxWidth(),
                                    horizontalArrangement = Arrangement.SpaceBetween
                                ) {
                                    Text(r.txDate, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    Text("Qty ${fmtQty(r.qty)}", style = MaterialTheme.typography.bodySmall, fontWeight = FontWeight.Medium)
                                    Text(fmtInr(r.value), style = MaterialTheme.typography.bodySmall, fontWeight = FontWeight.Bold, color = AaradhyaPalette.Cobalt)
                                }
                            }
                        }
                    }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onDismiss) {
                Text("Close")
            }
        }
    )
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
private fun MrTraceCard(
    item: MrTraceItem,
    photoVersion: String?,
    serverUrl: String?,
    token: String?
) {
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
                ProductThumbnail(
                    productCode = item.productCode,
                    productName = item.productName,
                    photoVersion = photoVersion,
                    serverUrl = serverUrl,
                    token = token,
                    size = 44.dp
                )
                Spacer(Modifier.width(10.dp))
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
                text = "Actual Value: ${fmtInr(item.value)}",
                style = MaterialTheme.typography.labelMedium,
                fontWeight = FontWeight.SemiBold,
                color = MaterialTheme.colorScheme.onSurface
            )
        }
    }
}

@Composable
private fun MrCustomerForecastCard(item: MrCustomerForecastItem, onClick: () -> Unit) {
    val personaColor = when {
        item.customerPersona.contains("At-Risk", ignoreCase = true) -> AaradhyaPalette.Bad
        item.customerPersona.contains("High-Value", ignoreCase = true) -> AaradhyaPalette.Ok
        else -> AaradhyaPalette.Cobalt
    }
    Card(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(onClick = onClick),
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
            if (item.suggestedScheme.isNotBlank()) {
                val excluded = item.suggestedScheme.startsWith("No Scheme", ignoreCase = true)
                Text(
                    text = "Offer: ${item.suggestedScheme}" +
                        if (item.eligibleSchemeSkus.isNotBlank()) " (${item.eligibleSchemeSkus})" else "",
                    style = MaterialTheme.typography.bodySmall,
                    fontWeight = FontWeight.Medium,
                    color = if (excluded) MaterialTheme.colorScheme.onSurfaceVariant else AaradhyaPalette.Teal
                )
                Spacer(Modifier.height(4.dp))
            }
            Text(
                text = "Tap to view purchased products · ${item.daysSinceLastOrder}d ago",
                style = MaterialTheme.typography.bodySmall,
                color = AaradhyaPalette.Cobalt
            )
        }
    }
}

@Composable
private fun MrDemandCard(
    item: MrDemandItem,
    photoVersion: String?,
    serverUrl: String?,
    token: String?,
    onClick: () -> Unit
) {
    val urgent = item.stockistAction.contains("Urgent", ignoreCase = true)
    val plan = item.stockistAction.contains("Plan Restock", ignoreCase = true)
    val actionColor = when {
        urgent -> AaradhyaPalette.Bad
        plan -> AaradhyaPalette.Warn
        else -> AaradhyaPalette.Ok
    }
    Card(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(onClick = onClick),
        shape = RoundedCornerShape(12.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)
    ) {
        Column(modifier = Modifier.padding(14.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                ProductThumbnail(
                    productCode = item.productCode,
                    productName = item.productName,
                    photoVersion = photoVersion,
                    serverUrl = serverUrl,
                    token = token,
                    size = 46.dp
                )
                Spacer(Modifier.width(10.dp))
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
            Spacer(Modifier.height(6.dp))
            Text(
                text = "Tap to view mapped customers",
                style = MaterialTheme.typography.bodySmall,
                color = AaradhyaPalette.Cobalt
            )
        }
    }
}

@Composable
private fun MrProfitCard(
    item: MrProfitItem,
    photoVersion: String?,
    serverUrl: String?,
    token: String?
) {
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
                ProductThumbnail(
                    productCode = item.productCode,
                    productName = item.productName,
                    photoVersion = photoVersion,
                    serverUrl = serverUrl,
                    token = token,
                    size = 44.dp
                )
                Spacer(Modifier.width(10.dp))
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

@Composable
private fun MrMonthlyCard(item: MrMonthlyStatusItem) {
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
                Text(
                    text = item.month,
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.Bold,
                    color = AaradhyaPalette.Cobalt
                )
                Text(
                    text = "${item.activeSkus} SKUs · ${item.activeCustomers} Customers",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
            Spacer(Modifier.height(8.dp))
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Column {
                    Text("Purchase (${fmtQty(item.purchaseQty)})", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(fmtInr(item.purchaseValue), style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.SemiBold)
                }
                Column {
                    Text("Actual Sale (${fmtQty(item.saleQty)})", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(fmtInr(item.actualSaleValue), style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.Bold)
                }
                Column(horizontalAlignment = Alignment.End) {
                    Text("Profit (${item.profitPct}%)", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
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
