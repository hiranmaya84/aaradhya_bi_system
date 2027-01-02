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
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Divider
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.aaradhya.b2bcustomer.model.CustomerOrder
import com.aaradhya.b2bcustomer.model.formatInr
import com.aaradhya.b2bcustomer.ui.theme.LocalBrandColors

@Composable
fun OrdersScreen(
    orders: List<CustomerOrder>,
    onReorder: (CustomerOrder) -> Unit
) {
    val bc = LocalBrandColors.current
    var expandedId by remember(orders.firstOrNull()?.id) {
        mutableStateOf(orders.firstOrNull()?.id ?: "")
    }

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
                Text("Orders & Dispatch Tracking", fontSize = 15.sp, fontWeight = FontWeight.ExtraBold, color = bc.textPrimary)
                Text("Live status synced with Padampur Hub ERP", fontSize = 11.sp, color = bc.textMuted)
            }
        }

        LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(start = 14.dp, end = 14.dp, top = 12.dp, bottom = 110.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            items(orders, key = { it.id }) { order ->
                val isExp = expandedId == order.id
                val (badgeBg, badgeText) = when (order.status) {
                    "Delivered" -> bc.okBg to bc.ok
                    "Dispatched" -> Color(0xFFEFF6FF) to Color(0xFF1D4ED8)
                    else -> bc.warnBg to bc.warn
                }

                Card(
                    shape = RoundedCornerShape(16.dp),
                    colors = CardDefaults.cardColors(containerColor = bc.card),
                    border = BorderStroke(1.dp, bc.hairline)
                ) {
                    Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.Top
                        ) {
                            Column {
                                Row(
                                    verticalAlignment = Alignment.CenterVertically,
                                    horizontalArrangement = Arrangement.spacedBy(6.dp)
                                ) {
                                    Text(order.id, fontSize = 13.sp, fontWeight = FontWeight.ExtraBold, color = bc.textPrimary)
                                    Surface(shape = RoundedCornerShape(50), color = badgeBg) {
                                        Text(
                                            order.status,
                                            color = badgeText,
                                            fontSize = 9.sp,
                                            fontWeight = FontWeight.Bold,
                                            modifier = Modifier.padding(horizontal = 7.dp, vertical = 2.dp)
                                        )
                                    }
                                }
                                Spacer(Modifier.height(2.dp))
                                Text("${order.date} • ${order.itemsCount} items", fontSize = 10.sp, color = bc.textMuted)
                            }
                            Text(formatInr(order.amount), fontSize = 13.sp, fontWeight = FontWeight.ExtraBold, color = bc.primary)
                        }

                        if (isExp && order.steps.isNotEmpty()) {
                            Column(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(start = 6.dp),
                                verticalArrangement = Arrangement.spacedBy(8.dp)
                            ) {
                                order.steps.forEach { step ->
                                    Row(
                                        modifier = Modifier.fillMaxWidth(),
                                        horizontalArrangement = Arrangement.SpaceBetween,
                                        verticalAlignment = Alignment.CenterVertically
                                    ) {
                                        Row(
                                            verticalAlignment = Alignment.CenterVertically,
                                            horizontalArrangement = Arrangement.spacedBy(8.dp)
                                        ) {
                                            Box(
                                                modifier = Modifier
                                                    .size(8.dp)
                                                    .clip(CircleShape)
                                                    .background(if (step.done) bc.primary else bc.hairline)
                                            )
                                            Text(
                                                step.label,
                                                fontSize = 11.sp,
                                                fontWeight = if (step.done) FontWeight.Bold else FontWeight.Normal,
                                                color = if (step.done) bc.textPrimary else bc.textMuted
                                            )
                                        }
                                        Text(step.time, fontSize = 10.sp, color = bc.textMuted)
                                    }
                                }
                            }
                        }

                        Divider(color = bc.hairline)

                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Surface(
                                modifier = Modifier
                                    .weight(1f)
                                    .clickable { expandedId = if (isExp) "" else order.id },
                                shape = RoundedCornerShape(10.dp),
                                color = bc.canvas
                            ) {
                                Box(modifier = Modifier.padding(vertical = 8.dp), contentAlignment = Alignment.Center) {
                                    Text(
                                        if (isExp) "Hide Steps" else "Track Live",
                                        fontSize = 11.sp,
                                        fontWeight = FontWeight.Bold,
                                        color = bc.textPrimary
                                    )
                                }
                            }
                            Surface(
                                modifier = Modifier.clickable { onReorder(order) },
                                shape = RoundedCornerShape(10.dp),
                                color = bc.primaryLight
                            ) {
                                Box(modifier = Modifier.padding(horizontal = 14.dp, vertical = 8.dp), contentAlignment = Alignment.Center) {
                                    Text("Reorder", fontSize = 11.sp, fontWeight = FontWeight.Bold, color = bc.primary)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
