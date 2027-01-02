package com.aaradhya.b2bcustomer.ui.screens

import androidx.compose.foundation.BorderStroke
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
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.AddCircle
import androidx.compose.material.icons.filled.AutoAwesome
import androidx.compose.material.icons.filled.Description
import androidx.compose.material.icons.filled.LocalShipping
import androidx.compose.material.icons.filled.Notifications
import androidx.compose.material.icons.filled.Palette
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Wallet
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.aaradhya.b2bcustomer.model.CatalogProduct
import com.aaradhya.b2bcustomer.model.CustomerKpis
import com.aaradhya.b2bcustomer.model.CustomerProfile
import com.aaradhya.b2bcustomer.model.CustomerTab
import com.aaradhya.b2bcustomer.model.formatInr
import com.aaradhya.b2bcustomer.ui.theme.LocalBrandColors

@Composable
fun HomeScreen(
    customer: CustomerProfile,
    kpis: CustomerKpis,
    hotScheme: CatalogProduct?,
    frequentlyOrdered: List<CatalogProduct>,
    cart: Map<String, Int>,
    onNavigate: (CustomerTab) -> Unit,
    onAddToCart: (CatalogProduct, Int) -> Unit,
    onOpenSettings: () -> Unit,
    onShowToast: (String) -> Unit
) {
    val bc = LocalBrandColors.current

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .background(bc.canvas),
        contentPadding = PaddingValues(bottom = 120.dp)
    ) {
        item {
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(bottomStart = 24.dp, bottomEnd = 24.dp))
                    .background(bc.primary)
                    .padding(start = 16.dp, end = 16.dp, top = 14.dp, bottom = 34.dp)
            ) {
                Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(10.dp)
                        ) {
                            Box(
                                modifier = Modifier
                                    .size(36.dp)
                                    .clip(RoundedCornerShape(11.dp))
                                    .background(bc.accent),
                                contentAlignment = Alignment.Center
                            ) {
                                Text("AP", color = Color.White, fontWeight = FontWeight.ExtraBold, fontSize = 13.sp)
                            }
                            Column {
                                Text(
                                    "AARADHYA PHARMA • ${customer.area.uppercase()}",
                                    color = Color.White.copy(alpha = 0.78f),
                                    fontSize = 9.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    letterSpacing = 0.5.sp
                                )
                                Text(
                                    "Hi, ${customer.customerName}",
                                    color = Color.White,
                                    fontSize = 14.sp,
                                    fontWeight = FontWeight.ExtraBold
                                )
                            }
                        }

                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Box(
                                modifier = Modifier
                                    .size(34.dp)
                                    .clip(RoundedCornerShape(10.dp))
                                    .background(Color.White.copy(alpha = 0.15f))
                                    .clickable { onShowToast("All caught up!") },
                                contentAlignment = Alignment.Center
                            ) {
                                Icon(Icons.Default.Notifications, contentDescription = "Alerts", tint = Color.White, modifier = Modifier.size(18.dp))
                                Box(
                                    modifier = Modifier
                                        .align(Alignment.TopEnd)
                                        .padding(6.dp)
                                        .size(6.dp)
                                        .clip(CircleShape)
                                        .background(bc.accent)
                                )
                            }
                            Box(
                                modifier = Modifier
                                    .size(34.dp)
                                    .clip(RoundedCornerShape(10.dp))
                                    .background(Color.White.copy(alpha = 0.15f))
                                    .clickable(onClick = onOpenSettings),
                                contentAlignment = Alignment.Center
                            ) {
                                Icon(Icons.Default.Palette, contentDescription = "Theme & Profile", tint = Color.White, modifier = Modifier.size(18.dp))
                            }
                        }
                    }

                    // Search bar pill
                    Surface(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable { onNavigate(CustomerTab.CATALOG) },
                        shape = RoundedCornerShape(12.dp),
                        color = bc.card,
                        shadowElevation = 2.dp
                    ) {
                        Row(
                            modifier = Modifier.padding(horizontal = 14.dp, vertical = 11.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp)
                        ) {
                            Icon(Icons.Default.Search, contentDescription = null, tint = bc.primary, modifier = Modifier.size(16.dp))
                            Text("Search medicine, composition...", color = bc.textMuted, fontSize = 12.sp, fontWeight = FontWeight.Medium)
                        }
                    }
                }
            }
        }

        // Overlapping 3-column KPI strip
        item {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .offset(y = (-18).dp)
                    .padding(horizontal = 14.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                KpiMiniCard(
                    label = "Outstanding",
                    value = formatInr(kpis.outstanding),
                    valueColor = bc.bad,
                    modifier = Modifier.weight(1f),
                    onClick = { onNavigate(CustomerTab.LEDGER) }
                )
                KpiMiniCard(
                    label = "Orders",
                    value = "${kpis.activeOrders} Active",
                    valueColor = bc.primary,
                    modifier = Modifier.weight(1f),
                    onClick = { onNavigate(CustomerTab.ORDERS) }
                )
                KpiMiniCard(
                    label = "Credit Limit",
                    value = formatInr(kpis.creditLimit),
                    valueColor = bc.textPrimary,
                    modifier = Modifier.weight(1f),
                    onClick = { onNavigate(CustomerTab.LEDGER) }
                )
            }
        }

        // Quick Actions 3x2 grid
        item {
            Column(modifier = Modifier.padding(horizontal = 14.dp)) {
                Text("Quick Actions", fontSize = 12.sp, fontWeight = FontWeight.Bold, color = bc.textPrimary)
                Spacer(Modifier.height(8.dp))
                val actions = listOf(
                    Triple("New Order", Icons.Default.AddCircle, bc.primary to bc.primaryLight) to CustomerTab.CATALOG,
                    Triple("Reorder", Icons.Default.Refresh, bc.accent to bc.accentLight) to CustomerTab.ORDERS,
                    Triple("Bills", Icons.Default.Description, bc.bad to bc.badBg) to CustomerTab.LEDGER,
                    Triple("Schemes", Icons.Default.AutoAwesome, bc.warn to bc.warnBg) to CustomerTab.CATALOG,
                    Triple("Track Van", Icons.Default.LocalShipping, Color(0xFF2563EB) to Color(0xFFEFF6FF)) to CustomerTab.ORDERS,
                    Triple("Ledger", Icons.Default.Wallet, bc.ok to bc.okBg) to CustomerTab.LEDGER
                )
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    for (rowIdx in 0..1) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp)
                        ) {
                            for (colIdx in 0..2) {
                                val (meta, targetTab) = actions[rowIdx * 3 + colIdx]
                                val (label, icon, colors) = meta
                                QuickActionTile(
                                    label = label,
                                    icon = icon,
                                    iconTint = colors.first,
                                    iconBg = colors.second,
                                    modifier = Modifier.weight(1f),
                                    onClick = { onNavigate(targetTab) }
                                )
                            }
                        }
                    }
                }
            }
        }

        // Hot Scheme Gradient Banner
        item {
            Spacer(Modifier.height(16.dp))
            val schemeTitle = hotScheme?.let {
                "${it.schemeLabel} Free on ${it.productName}"
            } ?: "10 + 2 Free on Calpol 650+"
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 14.dp)
                    .clip(RoundedCornerShape(18.dp))
                    .background(
                        Brush.horizontalGradient(
                            colors = listOf(bc.primary, bc.primaryDark)
                        )
                    )
                    .clickable { onNavigate(CustomerTab.CATALOG) }
                    .padding(16.dp)
            ) {
                Column {
                    Surface(
                        shape = RoundedCornerShape(50),
                        color = bc.accent
                    ) {
                        Text(
                            "HOT SCHEME",
                            color = Color.White,
                            fontSize = 9.sp,
                            fontWeight = FontWeight.ExtraBold,
                            modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp)
                        )
                    }
                    Spacer(Modifier.height(8.dp))
                    Text(schemeTitle, color = Color.White, fontSize = 14.sp, fontWeight = FontWeight.ExtraBold)
                    Spacer(Modifier.height(2.dp))
                    Text(
                        "Valid for Padampur & Bargarh route dispatches today.",
                        color = Color.White.copy(alpha = 0.8f),
                        fontSize = 11.sp
                    )
                }
            }
        }

        // Frequently Ordered
        item {
            Spacer(Modifier.height(18.dp))
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 14.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text("Frequently Ordered", fontSize = 12.sp, fontWeight = FontWeight.Bold, color = bc.textPrimary)
                Text(
                    "View All",
                    fontSize = 11.sp,
                    fontWeight = FontWeight.Bold,
                    color = bc.primary,
                    modifier = Modifier.clickable { onNavigate(CustomerTab.CATALOG) }
                )
            }
            Spacer(Modifier.height(8.dp))

            val pairs = frequentlyOrdered.take(4).chunked(2)
            Column(
                modifier = Modifier.padding(horizontal = 14.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                pairs.forEach { rowItems ->
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        rowItems.forEach { prod ->
                            val qty = cart[prod.productCode] ?: 0
                            FrequentProductCard(
                                product = prod,
                                qty = qty,
                                modifier = Modifier.weight(1f),
                                onAdd = { onAddToCart(prod, 1) }
                            )
                        }
                        if (rowItems.size == 1) {
                            Spacer(Modifier.weight(1f))
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun KpiMiniCard(
    label: String,
    value: String,
    valueColor: Color,
    modifier: Modifier = Modifier,
    onClick: () -> Unit
) {
    val bc = LocalBrandColors.current
    Card(
        modifier = modifier.clickable(onClick = onClick),
        shape = RoundedCornerShape(14.dp),
        colors = CardDefaults.cardColors(containerColor = bc.card),
        border = BorderStroke(1.dp, bc.hairline),
        elevation = CardDefaults.cardElevation(defaultElevation = 2.dp)
    ) {
        Column(modifier = Modifier.padding(10.dp)) {
            Text(label, fontSize = 10.sp, color = bc.textMuted, fontWeight = FontWeight.Medium)
            Spacer(Modifier.height(2.dp))
            Text(
                value,
                fontSize = 12.sp,
                fontWeight = FontWeight.ExtraBold,
                color = valueColor,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
        }
    }
}

@Composable
private fun QuickActionTile(
    label: String,
    icon: ImageVector,
    iconTint: Color,
    iconBg: Color,
    modifier: Modifier = Modifier,
    onClick: () -> Unit
) {
    val bc = LocalBrandColors.current
    Card(
        modifier = modifier.clickable(onClick = onClick),
        shape = RoundedCornerShape(14.dp),
        colors = CardDefaults.cardColors(containerColor = bc.card),
        border = BorderStroke(1.dp, bc.hairline),
        elevation = CardDefaults.cardElevation(defaultElevation = 1.dp)
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(vertical = 12.dp, horizontal = 6.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(6.dp)
        ) {
            Box(
                modifier = Modifier
                    .size(34.dp)
                    .clip(RoundedCornerShape(10.dp))
                    .background(iconBg),
                contentAlignment = Alignment.Center
            ) {
                Icon(icon, contentDescription = label, tint = iconTint, modifier = Modifier.size(18.dp))
            }
            Text(label, fontSize = 10.sp, fontWeight = FontWeight.Bold, color = bc.textPrimary)
        }
    }
}

@Composable
private fun FrequentProductCard(
    product: CatalogProduct,
    qty: Int,
    modifier: Modifier = Modifier,
    onAdd: () -> Unit
) {
    val bc = LocalBrandColors.current
    Card(
        modifier = modifier,
        shape = RoundedCornerShape(14.dp),
        colors = CardDefaults.cardColors(containerColor = bc.card),
        border = BorderStroke(1.dp, bc.hairline)
    ) {
        Column(modifier = Modifier.padding(11.dp)) {
            Surface(
                shape = RoundedCornerShape(6.dp),
                color = bc.accentLight
            ) {
                Text(
                    if (product.schemeLabel.isNotBlank()) "${product.schemeLabel} Free" else "Best Seller",
                    color = bc.accent,
                    fontSize = 9.sp,
                    fontWeight = FontWeight.Bold,
                    modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp)
                )
            }
            Spacer(Modifier.height(6.dp))
            Text(
                product.productName,
                fontSize = 12.sp,
                fontWeight = FontWeight.Bold,
                color = bc.textPrimary,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
            Spacer(Modifier.height(8.dp))
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(formatInr(product.ptr), fontSize = 12.sp, fontWeight = FontWeight.ExtraBold, color = bc.primary)
                Surface(
                    modifier = Modifier.clickable(onClick = onAdd),
                    shape = RoundedCornerShape(8.dp),
                    color = bc.primaryLight
                ) {
                    Text(
                        if (qty > 0) "+ Add ($qty)" else "+ Add",
                        color = bc.primary,
                        fontSize = 10.sp,
                        fontWeight = FontWeight.Bold,
                        modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp)
                    )
                }
            }
        }
    }
}
