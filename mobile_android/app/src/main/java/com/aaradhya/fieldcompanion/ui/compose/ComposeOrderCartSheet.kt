package com.aaradhya.fieldcompanion.ui.compose

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Remove
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.ShoppingCartCheckout
import androidx.compose.material3.Button
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedIconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.aaradhya.fieldcompanion.data.MobileDbHelper
import com.aaradhya.fieldcompanion.model.CatalogSkuItem
import com.aaradhya.fieldcompanion.model.ChemistItem
import com.aaradhya.fieldcompanion.model.FieldOpsCalculator
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaPalette

@Composable
fun ComposeOrderCartSheet(
    chemist: ChemistItem,
    catalog: List<CatalogSkuItem>,
    onClose: () -> Unit,
    onSubmit: (cart: Map<String, Pair<CatalogSkuItem, Double>>, notes: String, shareWhatsapp: Boolean) -> Unit
) {
    val haptics = LocalHapticFeedback.current
    var query by remember { mutableStateOf("") }
    var filterMode by remember { mutableStateOf(0) } // 0=All, 1=Scheme Deals, 2=Near Expiry
    var notes by remember { mutableStateOf("") }
    val cartQty = remember { mutableStateMapOf<String, Double>() }
    val skuMap = remember(catalog) { catalog.associateBy { it.productCode } }

    val filtered = remember(catalog, query, filterMode) {
        val lq = query.trim().lowercase()
        catalog.filter { s ->
            val matchQ = lq.isBlank() ||
                s.productName.lowercase().contains(lq) ||
                s.productCode.lowercase().contains(lq) ||
                s.gcode.lowercase().contains(lq)
            val matchFilter = when (filterMode) {
                1 -> s.dealQty > 0.0 && s.freeQty > 0.0
                2 -> s.recommendedDiscountPct > 0.0 || s.nearExpiryFlag.isNotBlank()
                else -> true
            }
            matchQ && matchFilter
        }.take(80)
    }

    var totalNet = 0.0
    var totalFree = 0.0
    var activeSkuCount = 0
    cartQty.forEach { (code, qty) ->
        if (qty > 0.0) {
            val s = skuMap[code] ?: return@forEach
            activeSkuCount++
            totalFree += FieldOpsCalculator.calcSchemeFreeQty(qty, s.dealQty, s.freeQty, s.halfScheme == 1)
            totalNet += qty * s.ratePtr * (1.0 - s.recommendedDiscountPct / 100.0)
        }
    }

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(MaterialTheme.colorScheme.surface)
            .padding(horizontal = 16.dp, vertical = 14.dp)
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = "Quick Order • ${chemist.customerName}",
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.Bold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
                Text(
                    text = "${chemist.code} • ${catalog.size} active SKUs",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
            IconButton(onClick = onClose) {
                Icon(Icons.Rounded.Close, contentDescription = "Close")
            }
        }

        val cg = chemist.creditGuard
        if (cg.status != "none" && cg.status != "OK" && cg.warningMessage.isNotBlank()) {
            Spacer(Modifier.height(6.dp))
            Surface(
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(10.dp),
                color = AaradhyaPalette.WarnBg
            ) {
                Text(
                    text = "Credit Guard: ${cg.warningMessage}",
                    modifier = Modifier.padding(10.dp),
                    style = MaterialTheme.typography.bodySmall,
                    color = AaradhyaPalette.Warn,
                    fontWeight = FontWeight.Medium
                )
            }
        }

        Spacer(Modifier.height(8.dp))

        OutlinedTextField(
            value = query,
            onValueChange = { query = it },
            modifier = Modifier.fillMaxWidth(),
            singleLine = true,
            shape = RoundedCornerShape(12.dp),
            leadingIcon = { Icon(Icons.Rounded.Search, contentDescription = null) },
            placeholder = { Text("Search product, SKU code, or molecule") }
        )

        Spacer(Modifier.height(6.dp))

        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            FilterChip(
                selected = filterMode == 0,
                onClick = { filterMode = 0 },
                label = { Text("All SKUs") }
            )
            FilterChip(
                selected = filterMode == 1,
                onClick = { filterMode = 1 },
                label = { Text("Scheme Deals") }
            )
            FilterChip(
                selected = filterMode == 2,
                onClick = { filterMode = 2 },
                label = { Text("Near Expiry") }
            )
        }

        Spacer(Modifier.height(6.dp))

        LazyColumn(
            modifier = Modifier
                .fillMaxWidth()
                .heightIn(min = 180.dp, max = 330.dp),
            contentPadding = PaddingValues(vertical = 4.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            items(filtered, key = { it.productCode }) { sku ->
                val qty = cartQty[sku.productCode] ?: 0.0
                val free = FieldOpsCalculator.calcSchemeFreeQty(qty, sku.dealQty, sku.freeQty, sku.halfScheme == 1)
                Surface(
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(12.dp),
                    color = if (qty > 0.0) MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.25f)
                    else MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.45f),
                    border = BorderStroke(
                        1.dp,
                        if (qty > 0.0) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.outline
                    )
                ) {
                    Row(
                        modifier = Modifier.padding(12.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = sku.productName,
                                style = MaterialTheme.typography.titleSmall,
                                fontWeight = FontWeight.SemiBold,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis
                            )
                            Text(
                                text = "${sku.productCode} • PTR ${MobileDbHelper.formatInr(sku.ratePtr)} • Stock ${sku.balanceQty.toInt()}",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                            Row(
                                modifier = Modifier.padding(top = 4.dp),
                                horizontalArrangement = Arrangement.spacedBy(6.dp)
                            ) {
                                if (sku.dealQty > 0.0 && sku.freeQty > 0.0) {
                                    Surface(
                                        shape = RoundedCornerShape(6.dp),
                                        color = AaradhyaPalette.TealSoft
                                    ) {
                                        Text(
                                            text = "Deal ${sku.dealQty.toInt()}+${sku.freeQty.toInt()}" +
                                                if (free > 0) " (+$free Free)" else "",
                                            modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp),
                                            style = MaterialTheme.typography.labelSmall,
                                            color = AaradhyaPalette.Teal,
                                            fontWeight = FontWeight.SemiBold
                                        )
                                    }
                                }
                                if (sku.recommendedDiscountPct > 0.0) {
                                    Surface(
                                        shape = RoundedCornerShape(6.dp),
                                        color = AaradhyaPalette.WarnBg
                                    ) {
                                        Text(
                                            text = "${sku.recommendedDiscountPct.toInt()}% OFF",
                                            modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp),
                                            style = MaterialTheme.typography.labelSmall,
                                            color = AaradhyaPalette.Warn,
                                            fontWeight = FontWeight.SemiBold
                                        )
                                    }
                                }
                            }
                        }

                        Spacer(Modifier.width(8.dp))

                        Row(verticalAlignment = Alignment.CenterVertically) {
                            OutlinedIconButton(
                                onClick = {
                                    val next = maxOf(0.0, qty - 1.0)
                                    if (next == 0.0) cartQty.remove(sku.productCode) else cartQty[sku.productCode] = next
                                    haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                                },
                                enabled = qty > 0.0,
                                modifier = Modifier.size(34.dp)
                            ) {
                                Icon(Icons.Rounded.Remove, contentDescription = "Decrease", modifier = Modifier.size(16.dp))
                            }
                            Text(
                                text = "${qty.toInt()}",
                                modifier = Modifier.padding(horizontal = 10.dp),
                                style = MaterialTheme.typography.titleSmall,
                                fontWeight = FontWeight.Bold
                            )
                            OutlinedIconButton(
                                onClick = {
                                    cartQty[sku.productCode] = qty + 1.0
                                    haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                                },
                                modifier = Modifier.size(34.dp)
                            ) {
                                Icon(Icons.Rounded.Add, contentDescription = "Increase", modifier = Modifier.size(16.dp))
                            }
                        }
                    }
                }
            }
        }

        Spacer(Modifier.height(8.dp))

        OutlinedTextField(
            value = notes,
            onValueChange = { notes = it },
            modifier = Modifier.fillMaxWidth(),
            singleLine = true,
            shape = RoundedCornerShape(10.dp),
            label = { Text("Order Notes (optional)") }
        )

        Spacer(Modifier.height(10.dp))

        // Sticky Cart Summary Bar
        Surface(
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(14.dp),
            color = MaterialTheme.colorScheme.surfaceVariant
        ) {
            Column(modifier = Modifier.padding(12.dp)) {
                val freeTxt = if (totalFree > 0) " (+$totalFree Free)" else ""
                Text(
                    text = "$activeSkuCount SKUs$freeTxt • Net ${MobileDbHelper.formatInr(totalNet)}",
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.Bold,
                    color = MaterialTheme.colorScheme.onSurface
                )
                Spacer(Modifier.height(8.dp))
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    Button(
                        onClick = {
                            val built = cartQty.mapNotNull { (code, q) ->
                                val s = skuMap[code]
                                if (s != null && q > 0.0) code to (s to q) else null
                            }.toMap()
                            if (built.isNotEmpty()) {
                                haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                                onSubmit(built, notes.trim(), false)
                            }
                        },
                        enabled = activeSkuCount > 0,
                        modifier = Modifier.weight(1f),
                        shape = RoundedCornerShape(10.dp)
                    ) {
                        Icon(Icons.Rounded.ShoppingCartCheckout, contentDescription = null, modifier = Modifier.size(16.dp))
                        Spacer(Modifier.width(6.dp))
                        Text("Save Order")
                    }
                    FilledTonalButton(
                        onClick = {
                            val built = cartQty.mapNotNull { (code, q) ->
                                val s = skuMap[code]
                                if (s != null && q > 0.0) code to (s to q) else null
                            }.toMap()
                            if (built.isNotEmpty()) {
                                haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                                onSubmit(built, notes.trim(), true)
                            }
                        },
                        enabled = activeSkuCount > 0,
                        shape = RoundedCornerShape(10.dp)
                    ) {
                        Text("Save & WhatsApp")
                    }
                }
            }
        }
    }
}
