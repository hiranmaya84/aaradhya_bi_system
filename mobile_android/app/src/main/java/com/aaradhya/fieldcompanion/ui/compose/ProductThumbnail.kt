package com.aaradhya.fieldcompanion.ui.compose

import android.graphics.Bitmap
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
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
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.aaradhya.fieldcompanion.data.ProductPhotoCache
import com.aaradhya.fieldcompanion.model.CatalogSkuItem
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaPalette

@Composable
fun ProductThumbnail(
    productCode: String,
    productName: String,
    photoVersion: String?,
    serverUrl: String?,
    token: String?,
    size: Dp = 46.dp
) {
    val context = LocalContext.current
    val normCode = productCode.trim().uppercase()
    var bmp by remember(normCode, photoVersion) { mutableStateOf<Bitmap?>(null) }
    var showZoom by remember { mutableStateOf(false) }

    LaunchedEffect(normCode, photoVersion, serverUrl, token) {
        if (!photoVersion.isNullOrBlank() && normCode.isNotEmpty()) {
            ProductPhotoCache.load(context, serverUrl, token, normCode, photoVersion) { loaded ->
                bmp = loaded
            }
        } else {
            bmp = null
        }
    }

    val initials = remember(productName, normCode) {
        val clean = productName.trim().ifBlank { normCode }
        clean.split(Regex("\\s+")).take(2).mapNotNull { it.firstOrNull()?.uppercaseChar() }.joinToString("")
            .ifBlank { "RX" }
    }

    Box(
        modifier = Modifier
            .size(size)
            .clip(RoundedCornerShape(10.dp))
            .background(AaradhyaPalette.CobaltSoft)
            .clickable(enabled = bmp != null) { showZoom = true },
        contentAlignment = Alignment.Center
    ) {
        val curBmp = bmp
        if (curBmp != null) {
            Image(
                bitmap = curBmp.asImageBitmap(),
                contentDescription = productName,
                contentScale = ContentScale.Crop,
                modifier = Modifier.matchParentSize()
            )
        } else {
            Text(
                text = initials,
                style = MaterialTheme.typography.labelMedium,
                fontWeight = FontWeight.Bold,
                color = AaradhyaPalette.CobaltDark
            )
        }
    }

    if (showZoom && bmp != null) {
        AlertDialog(
            onDismissRequest = { showZoom = false },
            title = {
                Column {
                    Text(
                        text = productName.ifBlank { normCode },
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.Bold
                    )
                    Text(
                        text = "Code: $normCode",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
            },
            text = {
                Image(
                    bitmap = bmp!!.asImageBitmap(),
                    contentDescription = productName,
                    contentScale = ContentScale.Fit,
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(max = 340.dp)
                        .clip(RoundedCornerShape(12.dp))
                )
            },
            confirmButton = {
                TextButton(onClick = { showZoom = false }) {
                    Text("Close")
                }
            }
        )
    }
}

@Composable
fun CatalogPhotosDialog(
    catalog: List<CatalogSkuItem>,
    productPhotos: Map<String, String>,
    serverUrl: String?,
    token: String?,
    canManagePhotos: Boolean = false,
    onPickPhotoForSku: ((CatalogSkuItem) -> Unit)? = null,
    onDeletePhotoForSku: ((CatalogSkuItem) -> Unit)? = null,
    onDismiss: () -> Unit
) {
    var q by remember { mutableStateOf("") }
    var onlyWithPhotos by remember { mutableStateOf(false) }

    val filtered = remember(catalog, productPhotos, q, onlyWithPhotos) {
        val ql = q.trim().lowercase()
        catalog.filter { sku ->
            val hasPhoto = productPhotos.containsKey(sku.productCode.trim().uppercase())
            (!onlyWithPhotos || hasPhoto) &&
                (ql.isEmpty() ||
                    sku.productName.lowercase().contains(ql) ||
                    sku.productCode.lowercase().contains(ql) ||
                    sku.gcode.lowercase().contains(ql))
        }.take(120)
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = {
            Column {
                Text("Product Catalog & Photos", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                Text(
                    text = "${productPhotos.size} photo(s) uploaded · ${catalog.size} SKUs",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
        },
        text = {
            Column(modifier = Modifier.fillMaxWidth()) {
                OutlinedTextField(
                    value = q,
                    onValueChange = { q = it },
                    modifier = Modifier.fillMaxWidth(),
                    singleLine = true,
                    placeholder = { Text("Search product name or code...") },
                    shape = RoundedCornerShape(10.dp)
                )
                Spacer(Modifier.height(6.dp))
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable { onlyWithPhotos = !onlyWithPhotos }
                        .padding(vertical = 4.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = if (onlyWithPhotos) "[✓] Show only products with photos" else "[ ] Show only products with photos",
                        style = MaterialTheme.typography.labelMedium,
                        color = AaradhyaPalette.Cobalt,
                        fontWeight = FontWeight.SemiBold
                    )
                }
                Spacer(Modifier.height(6.dp))
                if (filtered.isEmpty()) {
                    Text("No matching SKUs.", style = MaterialTheme.typography.bodyMedium)
                } else {
                    LazyColumn(
                        modifier = Modifier
                            .fillMaxWidth()
                            .heightIn(max = 360.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        items(filtered) { sku ->
                            val ver = productPhotos[sku.productCode.trim().uppercase()]
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .background(MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.4f), RoundedCornerShape(10.dp))
                                    .padding(8.dp),
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                ProductThumbnail(
                                    productCode = sku.productCode,
                                    productName = sku.productName,
                                    photoVersion = ver,
                                    serverUrl = serverUrl,
                                    token = token,
                                    size = 48.dp
                                )
                                Spacer(Modifier.width(10.dp))
                                Column(modifier = Modifier.weight(1f)) {
                                    Text(
                                        text = sku.productName.ifBlank { sku.productCode },
                                        style = MaterialTheme.typography.bodyMedium,
                                        fontWeight = FontWeight.SemiBold,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis
                                    )
                                    Text(
                                        text = "${sku.productCode} · PTR ₹${sku.ratePtr.toInt()} · Stock ${sku.balanceQty.toInt()}",
                                        style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant
                                    )
                                }
                                if (canManagePhotos && onPickPhotoForSku != null) {
                                    Spacer(Modifier.width(6.dp))
                                    Column(
                                        horizontalAlignment = Alignment.End,
                                        verticalArrangement = Arrangement.spacedBy(4.dp)
                                    ) {
                                        Button(
                                            onClick = { onPickPhotoForSku(sku) },
                                            colors = ButtonDefaults.buttonColors(containerColor = AaradhyaPalette.Cobalt),
                                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp),
                                            modifier = Modifier.height(28.dp)
                                        ) {
                                            Text(
                                                text = if (ver != null) "Edit" else "Add",
                                                style = MaterialTheme.typography.labelSmall
                                            )
                                        }
                                        if (ver != null && onDeletePhotoForSku != null) {
                                            Text(
                                                text = "Remove",
                                                style = MaterialTheme.typography.labelSmall,
                                                color = AaradhyaPalette.Bad,
                                                modifier = Modifier
                                                    .clickable { onDeletePhotoForSku(sku) }
                                                    .padding(horizontal = 4.dp)
                                            )
                                        }
                                    }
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
