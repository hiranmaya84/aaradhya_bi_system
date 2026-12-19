package com.aaradhya.fieldcompanion.ui.compose

import android.graphics.Bitmap
import android.graphics.BitmapFactory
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
import androidx.compose.runtime.rememberCoroutineScope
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
import com.aaradhya.fieldcompanion.network.ApiClient
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaPalette
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.net.URL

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
    onTakeCameraPhotoForSku: ((CatalogSkuItem) -> Unit)? = null,
    onUploadPhotoUrlForSku: ((CatalogSkuItem, String) -> Unit)? = null,
    onDeletePhotoForSku: ((CatalogSkuItem) -> Unit)? = null,
    onDismiss: () -> Unit
) {
    var q by remember { mutableStateOf("") }
    var onlyWithPhotos by remember { mutableStateOf(false) }
    var sourceChooserSku by remember { mutableStateOf<CatalogSkuItem?>(null) }
    var onlinePickerSku by remember { mutableStateOf<CatalogSkuItem?>(null) }

    val filtered = remember(catalog, productPhotos, q, onlyWithPhotos) {
        val ql = q.trim().lowercase()
        catalog.filter { sku ->
            val hasPhoto = productPhotos.containsKey(sku.productCode.trim().uppercase())
            (!onlyWithPhotos || hasPhoto) &&
                (ql.isEmpty() ||
                    sku.productName.lowercase().contains(ql) ||
                    sku.productCode.lowercase().contains(ql) ||
                    sku.gcode.lowercase().contains(ql))
        }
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
                                            onClick = { sourceChooserSku = sku },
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

    sourceChooserSku?.let { sku ->
        AlertDialog(
            onDismissRequest = { sourceChooserSku = null },
            title = {
                Column {
                    Text("Add Product Photo", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                    Text(sku.productName.ifBlank { sku.productCode }, style = MaterialTheme.typography.bodySmall)
                }
            },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp), modifier = Modifier.fillMaxWidth()) {
                    Button(
                        onClick = {
                            sourceChooserSku = null
                            onTakeCameraPhotoForSku?.invoke(sku)
                        },
                        modifier = Modifier.fillMaxWidth(),
                        colors = ButtonDefaults.buttonColors(containerColor = AaradhyaPalette.Cobalt)
                    ) {
                        Text("Take Photo (Camera)")
                    }
                    Button(
                        onClick = {
                            sourceChooserSku = null
                            onPickPhotoForSku?.invoke(sku)
                        },
                        modifier = Modifier.fillMaxWidth(),
                        colors = ButtonDefaults.buttonColors(containerColor = AaradhyaPalette.Teal)
                    ) {
                        Text("Choose from Device")
                    }
                    Button(
                        onClick = {
                            sourceChooserSku = null
                            onlinePickerSku = sku
                        },
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Text("Search Online / Image URL")
                    }
                }
            },
            confirmButton = {
                TextButton(onClick = { sourceChooserSku = null }) {
                    Text("Cancel")
                }
            }
        )
    }

    onlinePickerSku?.let { sku ->
        OnlinePhotoSearchDialog(
            sku = sku,
            serverUrl = serverUrl,
            token = token,
            onSelectUrl = { url ->
                onlinePickerSku = null
                onUploadPhotoUrlForSku?.invoke(sku, url)
            },
            onDismiss = { onlinePickerSku = null }
        )
    }
}

@Composable
private fun OnlinePhotoSearchDialog(
    sku: CatalogSkuItem,
    serverUrl: String?,
    token: String?,
    onSelectUrl: (String) -> Unit,
    onDismiss: () -> Unit
) {
    val scope = rememberCoroutineScope()
    var query by remember { mutableStateOf(sku.productName.ifBlank { sku.productCode }) }
    var directUrl by remember { mutableStateOf("") }
    var results by remember { mutableStateOf<List<String>>(emptyList()) }
    var searching by remember { mutableStateOf(false) }

    LaunchedEffect(sku.productCode) {
        if (!serverUrl.isNullOrBlank() && !token.isNullOrBlank()) {
            searching = true
            results = withContext(Dispatchers.IO) {
                ApiClient().searchProductImagesOnline(serverUrl, token, query)
            }
            searching = false
        }
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = {
            Column {
                Text("Online Product Photo", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                Text(sku.productName, style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        },
        text = {
            Column(modifier = Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    OutlinedTextField(
                        value = query,
                        onValueChange = { query = it },
                        modifier = Modifier.weight(1f),
                        singleLine = true,
                        placeholder = { Text("Search product...") }
                    )
                    Spacer(Modifier.width(6.dp))
                    Button(
                        onClick = {
                            if (!serverUrl.isNullOrBlank() && !token.isNullOrBlank()) {
                                searching = true
                                scope.launch {
                                    results = withContext(Dispatchers.IO) {
                                        ApiClient().searchProductImagesOnline(serverUrl, token, query)
                                    }
                                    searching = false
                                }
                            }
                        },
                        enabled = !searching,
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 6.dp)
                    ) {
                        Text(if (searching) "..." else "Go")
                    }
                }
                OutlinedTextField(
                    value = directUrl,
                    onValueChange = { directUrl = it },
                    modifier = Modifier.fillMaxWidth(),
                    singleLine = true,
                    placeholder = { Text("Or paste https://... image URL") }
                )
                if (directUrl.trim().startsWith("http")) {
                    Button(
                        onClick = { onSelectUrl(directUrl.trim()) },
                        modifier = Modifier.fillMaxWidth(),
                        colors = ButtonDefaults.buttonColors(containerColor = AaradhyaPalette.Teal)
                    ) {
                        Text("Use Pasted URL")
                    }
                }
                if (searching) {
                    Text("Searching online images...", style = MaterialTheme.typography.bodySmall)
                } else if (results.isEmpty()) {
                    Text(
                        text = "No matching online product photos found. Try searching the generic composition, paste an image URL above, or use Camera / Device.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                } else {
                    LazyColumn(
                        modifier = Modifier.fillMaxWidth().heightIn(max = 260.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        items(results) { imgUrl ->
                            var thumb by remember(imgUrl) { mutableStateOf<Bitmap?>(null) }
                            LaunchedEffect(imgUrl) {
                                thumb = withContext(Dispatchers.IO) {
                                    try {
                                        val conn = URL(imgUrl).openConnection().apply {
                                            connectTimeout = 6000
                                            readTimeout = 8000
                                        }
                                        conn.getInputStream().use { BitmapFactory.decodeStream(it) }
                                    } catch (_: Exception) {
                                        null
                                    }
                                }
                            }
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .background(MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.45f), RoundedCornerShape(10.dp))
                                    .clickable { onSelectUrl(imgUrl) }
                                    .padding(8.dp),
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                Box(
                                    modifier = Modifier.size(54.dp).clip(RoundedCornerShape(8.dp)).background(AaradhyaPalette.CobaltSoft),
                                    contentAlignment = Alignment.Center
                                ) {
                                    val b = thumb
                                    if (b != null) {
                                        Image(bitmap = b.asImageBitmap(), contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.matchParentSize())
                                    } else {
                                        Text("...", style = MaterialTheme.typography.labelSmall)
                                    }
                                }
                                Spacer(Modifier.width(10.dp))
                                Text(
                                    text = "Tap to select image",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = AaradhyaPalette.Cobalt,
                                    fontWeight = FontWeight.SemiBold
                                )
                            }
                        }
                    }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onDismiss) { Text("Close") }
        }
    )
}
