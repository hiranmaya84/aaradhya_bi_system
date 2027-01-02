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
import androidx.compose.material.icons.filled.Download
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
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
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.aaradhya.b2bcustomer.model.CustomerLedgerSummary
import com.aaradhya.b2bcustomer.model.OpenBill
import com.aaradhya.b2bcustomer.model.formatInr
import com.aaradhya.b2bcustomer.ui.theme.LocalBrandColors

@Composable
fun LedgerScreen(
    ledger: CustomerLedgerSummary,
    onDownloadPdf: (OpenBill) -> Unit,
    onPayNow: (OpenBill) -> Unit
) {
    val bc = LocalBrandColors.current

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .background(bc.canvas),
        contentPadding = PaddingValues(bottom = 110.dp)
    ) {
        item {
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(bottomStart = 24.dp, bottomEnd = 24.dp))
                    .background(bc.primary)
                    .padding(16.dp)
            ) {
                Column {
                    Text("Party Ledger & Bills", color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.ExtraBold)
                    Text("Aaradhya Pharmaceuticals • Live Sync", color = Color.White.copy(alpha = 0.78f), fontSize = 11.sp)
                    Spacer(Modifier.height(14.dp))
                    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Box(
                            modifier = Modifier
                                .weight(1f)
                                .clip(RoundedCornerShape(14.dp))
                                .background(Color.White.copy(alpha = 0.12f))
                                .padding(12.dp)
                        ) {
                            Column {
                                Text("Total Payable", color = Color.White.copy(alpha = 0.8f), fontSize = 10.sp)
                                Spacer(Modifier.height(2.dp))
                                Text(formatInr(ledger.totalPayable), color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.ExtraBold)
                            }
                        }
                        Box(
                            modifier = Modifier
                                .weight(1f)
                                .clip(RoundedCornerShape(14.dp))
                                .background(Color(0xFFF43F5E).copy(alpha = 0.25f))
                                .padding(12.dp)
                        ) {
                            Column {
                                Text("Overdue Amount", color = Color(0xFFFFE4E6), fontSize = 10.sp)
                                Spacer(Modifier.height(2.dp))
                                Text(formatInr(ledger.overdueAmount), color = Color(0xFFFFE4E6), fontSize = 15.sp, fontWeight = FontWeight.ExtraBold)
                            }
                        }
                    }
                }
            }
        }

        item {
            Text(
                "Open Invoices (${ledger.bills.size})",
                fontSize = 12.sp,
                fontWeight = FontWeight.Bold,
                color = bc.textPrimary,
                modifier = Modifier.padding(start = 14.dp, end = 14.dp, top = 16.dp, bottom = 8.dp)
            )
        }

        if (ledger.bills.isEmpty()) {
            item {
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(vertical = 32.dp),
                    contentAlignment = Alignment.Center
                ) {
                    Text("No pending invoices.", fontSize = 13.sp, color = bc.textMuted)
                }
            }
        } else {
            items(ledger.bills, key = { it.id }) { bill ->
                val isOverdue = bill.status.equals("Overdue", ignoreCase = true)
                Card(
                    modifier = Modifier.padding(horizontal = 14.dp, vertical = 5.dp),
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
                                    Text(bill.id, fontSize = 12.sp, fontWeight = FontWeight.ExtraBold, color = bc.textPrimary)
                                    Surface(
                                        shape = RoundedCornerShape(50),
                                        color = if (isOverdue) bc.badBg else bc.warnBg
                                    ) {
                                        Text(
                                            bill.status,
                                            color = if (isOverdue) bc.bad else bc.warn,
                                            fontSize = 9.sp,
                                            fontWeight = FontWeight.Bold,
                                            modifier = Modifier.padding(horizontal = 7.dp, vertical = 2.dp)
                                        )
                                    }
                                }
                                Spacer(Modifier.height(2.dp))
                                Text("Date: ${bill.date} • Due: ${bill.due}", fontSize = 10.sp, color = bc.textMuted)
                            }
                            Text(formatInr(bill.amount), fontSize = 13.sp, fontWeight = FontWeight.ExtraBold, color = bc.textPrimary)
                        }

                        Divider(color = bc.hairline)

                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Surface(
                                modifier = Modifier
                                    .weight(1f)
                                    .clickable { onDownloadPdf(bill) },
                                shape = RoundedCornerShape(10.dp),
                                color = bc.card,
                                border = BorderStroke(1.dp, bc.hairline)
                            ) {
                                Row(
                                    modifier = Modifier.padding(vertical = 8.dp),
                                    horizontalArrangement = Arrangement.Center,
                                    verticalAlignment = Alignment.CenterVertically
                                ) {
                                    Icon(Icons.Default.Download, contentDescription = null, tint = bc.textPrimary, modifier = Modifier.size(14.dp))
                                    Spacer(Modifier.width(4.dp))
                                    Text("PDF", fontSize = 11.sp, fontWeight = FontWeight.Bold, color = bc.textPrimary)
                                }
                            }
                            Surface(
                                modifier = Modifier
                                    .weight(1f)
                                    .clickable { onPayNow(bill) },
                                shape = RoundedCornerShape(10.dp),
                                color = bc.primary
                            ) {
                                Box(modifier = Modifier.padding(vertical = 8.dp), contentAlignment = Alignment.Center) {
                                    Text("Pay Now", fontSize = 11.sp, fontWeight = FontWeight.Bold, color = Color.White)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
