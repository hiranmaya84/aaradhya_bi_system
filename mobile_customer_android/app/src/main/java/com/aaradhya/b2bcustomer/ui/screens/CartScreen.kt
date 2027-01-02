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
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Divider
import androidx.compose.material3.Icon
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.aaradhya.b2bcustomer.model.CatalogProduct
import com.aaradhya.b2bcustomer.model.formatInr
import com.aaradhya.b2bcustomer.ui.theme.LocalBrandColors

@Composable
fun CartScreen(
    cartItems: List<Pair<CatalogProduct, Int>>,
    deliveryMode: String,
    isPlacingOrder: Boolean,
    onDeliveryModeChange: (String) -> Unit,
    onUpdateCart: (CatalogProduct, Int) -> Unit,
    onPlaceOrder: () -> Unit
) {
    val bc = LocalBrandColors.current
    val subtotal = cartItems.sumOf { (p, q) -> p.ptr * q }
    val gstTotal = cartItems.sumOf { (p, q) -> p.ptr * q * (p.gstPct / 100.0) }
    val totalFree = cartItems.sumOf { (p, q) -> p.calcFreeQty(q) }
    val grandTotal = subtotal + gstTotal

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(bc.canvas)
    ) {
        Surface(color = bc.card, shadowElevation = 2.dp) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 16.dp, vertical = 12.dp)
            ) {
                Text("Cart & Checkout", fontSize = 15.sp, fontWeight = FontWeight.ExtraBold, color = bc.textPrimary)
                Text("Free scheme qty applied automatically", fontSize = 11.sp, color = bc.textMuted)
            }
        }

        LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(start = 14.dp, end = 14.dp, top = 12.dp, bottom = 110.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            if (cartItems.isEmpty()) {
                item {
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(vertical = 48.dp),
                        contentAlignment = Alignment.Center
                    ) {
                        Text("Your cart is empty. Add medicines from Catalog.", fontSize = 13.sp, color = bc.textMuted)
                    }
                }
            } else {
                items(cartItems, key = { it.first.productCode }) { (product, qty) ->
                    val freeQty = product.calcFreeQty(qty)
                    Card(
                        shape = RoundedCornerShape(16.dp),
                        colors = CardDefaults.cardColors(containerColor = bc.card),
                        border = BorderStroke(1.dp, bc.hairline)
                    ) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(13.dp),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.Top
                        ) {
                            Column(modifier = Modifier.weight(1f)) {
                                Text(
                                    product.productName,
                                    fontSize = 13.sp,
                                    fontWeight = FontWeight.Bold,
                                    color = bc.textPrimary,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                                Text(
                                    "${product.packing} • PTR ${formatInr(product.ptr)}",
                                    fontSize = 10.sp,
                                    color = bc.textMuted
                                )
                                if (freeQty > 0) {
                                    Spacer(Modifier.height(4.dp))
                                    Surface(shape = RoundedCornerShape(5.dp), color = bc.accentLight) {
                                        Text(
                                            "+$freeQty FREE (${product.schemeLabel})",
                                            color = bc.accent,
                                            fontSize = 9.sp,
                                            fontWeight = FontWeight.Bold,
                                            modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp)
                                        )
                                    }
                                }
                            }
                            Spacer(Modifier.width(8.dp))
                            Column(horizontalAlignment = Alignment.End, verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                Row(
                                    modifier = Modifier
                                        .clip(RoundedCornerShape(8.dp))
                                        .background(bc.canvas)
                                        .padding(2.dp),
                                    verticalAlignment = Alignment.CenterVertically,
                                    horizontalArrangement = Arrangement.spacedBy(6.dp)
                                ) {
                                    Box(
                                        modifier = Modifier
                                            .size(22.dp)
                                            .clip(RoundedCornerShape(6.dp))
                                            .background(bc.card)
                                            .clickable { onUpdateCart(product, -1) },
                                        contentAlignment = Alignment.Center
                                    ) {
                                        Text("-", fontWeight = FontWeight.Bold, color = bc.textPrimary)
                                    }
                                    Text("$qty", fontSize = 11.sp, fontWeight = FontWeight.Bold, color = bc.textPrimary)
                                    Box(
                                        modifier = Modifier
                                            .size(22.dp)
                                            .clip(RoundedCornerShape(6.dp))
                                            .background(bc.primary)
                                            .clickable { onUpdateCart(product, 1) },
                                        contentAlignment = Alignment.Center
                                    ) {
                                        Text("+", fontWeight = FontWeight.Bold, color = Color.White)
                                    }
                                }
                                Text(formatInr(product.ptr * qty), fontSize = 12.sp, fontWeight = FontWeight.ExtraBold, color = bc.textPrimary)
                            }
                        }
                    }
                }
            }

            // Delivery Mode
            item {
                Card(
                    shape = RoundedCornerShape(16.dp),
                    colors = CardDefaults.cardColors(containerColor = bc.card),
                    border = BorderStroke(1.dp, bc.hairline)
                ) {
                    Column(modifier = Modifier.padding(13.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text("DELIVERY MODE", fontSize = 10.sp, fontWeight = FontWeight.Bold, color = bc.textMuted)
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            listOf("Standard" to "Standard (Tomorrow)", "Express" to "Express (4 Hrs)").forEach { (mode, label) ->
                                val active = deliveryMode == mode
                                Surface(
                                    modifier = Modifier
                                        .weight(1f)
                                        .clickable { onDeliveryModeChange(mode) },
                                    shape = RoundedCornerShape(12.dp),
                                    color = if (active) bc.primaryLight else bc.card,
                                    border = BorderStroke(1.dp, if (active) bc.primary else bc.hairline)
                                ) {
                                    Box(modifier = Modifier.padding(vertical = 10.dp), contentAlignment = Alignment.Center) {
                                        Text(
                                            label,
                                            fontSize = 11.sp,
                                            fontWeight = FontWeight.Bold,
                                            color = if (active) bc.primary else bc.textMuted
                                        )
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // Bill Summary
            item {
                Card(
                    shape = RoundedCornerShape(16.dp),
                    colors = CardDefaults.cardColors(containerColor = bc.card),
                    border = BorderStroke(1.dp, bc.hairline)
                ) {
                    Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
                        SummaryRow("Subtotal (${cartItems.size} items)", formatInr(subtotal), bc.textMuted)
                        SummaryRow("Scheme Free Qty", "$totalFree Free", bc.ok)
                        SummaryRow("Est. GST (12%)", formatInr(gstTotal), bc.textMuted)
                        Divider(color = bc.hairline)
                        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                            Text("Total Payable", fontSize = 13.sp, fontWeight = FontWeight.ExtraBold, color = bc.textPrimary)
                            Text(formatInr(grandTotal), fontSize = 13.sp, fontWeight = FontWeight.ExtraBold, color = bc.primary)
                        }
                    }
                }
            }

            // Place Order CTA
            item {
                Button(
                    onClick = onPlaceOrder,
                    enabled = cartItems.isNotEmpty() && !isPlacingOrder,
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(50.dp),
                    shape = RoundedCornerShape(16.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = bc.primary)
                ) {
                    if (isPlacingOrder) {
                        CircularProgressIndicator(color = Color.White, modifier = Modifier.size(20.dp), strokeWidth = 2.dp)
                    } else {
                        Icon(Icons.Default.CheckCircle, contentDescription = null, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(8.dp))
                        Text("Place Order (${formatInr(grandTotal)})", fontWeight = FontWeight.Bold, fontSize = 13.sp)
                    }
                }
            }
        }
    }
}

@Composable
private fun SummaryRow(label: String, value: String, valueColor: Color) {
    val bc = LocalBrandColors.current
    Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
        Text(label, fontSize = 12.sp, color = bc.textMuted)
        Text(value, fontSize = 12.sp, fontWeight = FontWeight.SemiBold, color = valueColor)
    }
}
