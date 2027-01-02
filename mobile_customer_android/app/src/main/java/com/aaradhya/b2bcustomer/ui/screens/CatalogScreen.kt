package com.aaradhya.b2bcustomer.ui.screens

import androidx.compose.foundation.BorderStroke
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
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Divider
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.aaradhya.b2bcustomer.model.CatalogProduct
import com.aaradhya.b2bcustomer.model.formatInr
import com.aaradhya.b2bcustomer.ui.theme.LocalBrandColors

@Composable
fun CatalogScreen(
    products: List<CatalogProduct>,
    searchQuery: String,
    selectedCategory: String,
    cart: Map<String, Int>,
    onSearchChange: (String) -> Unit,
    onCategoryChange: (String) -> Unit,
    onUpdateCart: (CatalogProduct, Int) -> Unit
) {
    val bc = LocalBrandColors.current
    val categories = listOf("All", "Tablets", "Syrups", "Injections", "OTC")
    val q = searchQuery.trim().lowercase()
    val filtered = products.filter { p ->
        val catOk = selectedCategory == "All" || p.category.equals(selectedCategory, ignoreCase = true)
        val qOk = q.isBlank() ||
            p.productName.lowercase().contains(q) ||
            p.composition.lowercase().contains(q) ||
            p.company.lowercase().contains(q)
        catOk && qOk
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(bc.canvas)
    ) {
        Surface(
            color = bc.card,
            shadowElevation = 2.dp
        ) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 14.dp, vertical = 12.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text("Smart Catalog & Schemes", fontSize = 15.sp, fontWeight = FontWeight.ExtraBold, color = bc.textPrimary)
                    Text("${filtered.size} items", fontSize = 11.sp, fontWeight = FontWeight.SemiBold, color = bc.textMuted)
                }

                OutlinedTextField(
                    value = searchQuery,
                    onValueChange = onSearchChange,
                    placeholder = { Text("Search salt, brand, company...", fontSize = 12.sp) },
                    leadingIcon = { Icon(Icons.Default.Search, contentDescription = null, modifier = Modifier.size(18.dp)) },
                    singleLine = true,
                    shape = RoundedCornerShape(14.dp),
                    colors = OutlinedTextFieldDefaults.colors(
                        focusedContainerColor = bc.canvas,
                        unfocusedContainerColor = bc.canvas,
                        focusedBorderColor = bc.primary,
                        unfocusedBorderColor = bc.hairline
                    ),
                    modifier = Modifier.fillMaxWidth()
                )

                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    categories.forEach { cat ->
                        val active = selectedCategory == cat
                        Surface(
                            modifier = Modifier.clickable { onCategoryChange(cat) },
                            shape = RoundedCornerShape(50),
                            color = if (active) bc.primary else bc.canvas,
                            border = BorderStroke(1.dp, if (active) bc.primary else bc.hairline)
                        ) {
                            Text(
                                cat,
                                color = if (active) Color.White else bc.textMuted,
                                fontSize = 11.sp,
                                fontWeight = FontWeight.Bold,
                                modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp)
                            )
                        }
                    }
                }
            }
        }

        LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(start = 14.dp, end = 14.dp, top = 12.dp, bottom = 130.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            items(filtered, key = { it.productCode }) { product ->
                val qty = cart[product.productCode] ?: 0
                val freeQty = product.calcFreeQty(qty)
                CatalogProductCard(
                    product = product,
                    qty = qty,
                    freeQty = freeQty,
                    onUpdateCart = { delta -> onUpdateCart(product, delta) }
                )
            }
        }
    }
}

@Composable
private fun CatalogProductCard(
    product: CatalogProduct,
    qty: Int,
    freeQty: Int,
    onUpdateCart: (Int) -> Unit
) {
    val bc = LocalBrandColors.current
    val inStock = product.stockStatus.equals("In Stock", ignoreCase = true)

    Card(
        shape = RoundedCornerShape(16.dp),
        colors = CardDefaults.cardColors(containerColor = bc.card),
        border = BorderStroke(1.dp, bc.hairline)
    ) {
        Column(modifier = Modifier.padding(13.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.Top
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        Text(product.productName, fontSize = 13.sp, fontWeight = FontWeight.ExtraBold, color = bc.textPrimary)
                        if (product.schemeLabel.isNotBlank()) {
                            Surface(shape = RoundedCornerShape(5.dp), color = bc.accentLight) {
                                Text(
                                    product.schemeLabel,
                                    color = bc.accent,
                                    fontSize = 9.sp,
                                    fontWeight = FontWeight.ExtraBold,
                                    modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp)
                                )
                            }
                        }
                    }
                    Text(
                        "${product.company} • ${product.packing}",
                        fontSize = 10.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = bc.primary
                    )
                    if (product.composition.isNotBlank()) {
                        Text(product.composition, fontSize = 10.sp, color = bc.textMuted)
                    }
                }
                Spacer(Modifier.width(8.dp))
                Surface(
                    shape = RoundedCornerShape(50),
                    color = if (inStock) bc.okBg else bc.warnBg
                ) {
                    Text(
                        product.stockStatus,
                        color = if (inStock) bc.ok else bc.warn,
                        fontSize = 9.sp,
                        fontWeight = FontWeight.Bold,
                        modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp)
                    )
                }
            }

            Divider(color = bc.hairline)

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    Text("PTR ${formatInr(product.ptr)}", fontSize = 13.sp, fontWeight = FontWeight.ExtraBold, color = bc.textPrimary)
                    Text(
                        formatInr(product.mrp),
                        fontSize = 10.sp,
                        color = bc.textMuted,
                        textDecoration = TextDecoration.LineThrough
                    )
                }

                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    if (freeQty > 0) {
                        Text("+$freeQty Free", fontSize = 10.sp, fontWeight = FontWeight.Bold, color = bc.ok)
                    }
                    if (qty == 0) {
                        Surface(
                            modifier = Modifier.clickable { onUpdateCart(1) },
                            shape = RoundedCornerShape(10.dp),
                            color = bc.primary
                        ) {
                            Text(
                                "+ Add",
                                color = Color.White,
                                fontSize = 11.sp,
                                fontWeight = FontWeight.Bold,
                                modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp)
                            )
                        }
                    } else {
                        Row(
                            modifier = Modifier
                                .clip(RoundedCornerShape(10.dp))
                                .background(bc.primaryLight)
                                .padding(3.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(6.dp)
                        ) {
                            Box(
                                modifier = Modifier
                                    .size(24.dp)
                                    .clip(RoundedCornerShape(7.dp))
                                    .background(bc.card)
                                    .clickable { onUpdateCart(-1) },
                                contentAlignment = Alignment.Center
                            ) {
                                Text("-", fontWeight = FontWeight.Bold, color = bc.primary)
                            }
                            Text(
                                "$qty",
                                fontSize = 12.sp,
                                fontWeight = FontWeight.ExtraBold,
                                color = bc.primary,
                                modifier = Modifier.padding(horizontal = 4.dp)
                            )
                            Box(
                                modifier = Modifier
                                    .size(24.dp)
                                    .clip(RoundedCornerShape(7.dp))
                                    .background(bc.primary)
                                    .clickable { onUpdateCart(1) },
                                contentAlignment = Alignment.Center
                            ) {
                                Text("+", fontWeight = FontWeight.Bold, color = Color.White)
                            }
                        }
                    }
                }
            }
        }
    }
}
