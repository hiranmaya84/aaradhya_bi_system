package com.aaradhya.fieldcompanion.ui

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.platform.ViewCompositionStrategy
import androidx.fragment.app.Fragment
import com.aaradhya.fieldcompanion.R
import com.aaradhya.fieldcompanion.model.CatalogSkuItem
import com.aaradhya.fieldcompanion.network.ApiClient
import com.aaradhya.fieldcompanion.ui.compose.TodayDashboardScreen
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaTheme
import com.google.android.material.snackbar.Snackbar
import java.io.ByteArrayOutputStream
import java.util.concurrent.Executors

class TodayDashboardFragment : Fragment() {
    private var tick by mutableIntStateOf(0)
    private val repoListener: () -> Unit = { activity?.runOnUiThread { tick++ } }
    private var pendingPhotoSku: CatalogSkuItem? = null
    private val ioExec = Executors.newSingleThreadExecutor()

    private val pickImageLauncher = registerForActivityResult(ActivityResultContracts.GetContent()) { uri: Uri? ->
        val sku = pendingPhotoSku
        pendingPhotoSku = null
        if (uri != null && sku != null) {
            uploadSelectedPhoto(uri, sku)
        }
    }

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        val act = activity as? MainActivity
        return ComposeView(requireContext()).apply {
            setViewCompositionStrategy(ViewCompositionStrategy.DisposeOnViewTreeLifecycleDestroyed)
            setContent {
                @Suppress("UNUSED_VARIABLE")
                val version = tick
                val repo = act?.repo
                val role = repo?.getCurrentUser()?.role ?: ""
                val canManagePhotos = role in setOf("Super Admin", "Administrator", "Sales Manager")
                AaradhyaTheme {
                    TodayDashboardScreen(
                        pack = repo?.cachedPack,
                        serverUrl = repo?.prefs?.serverUrl,
                        token = repo?.prefs?.token,
                        canManagePhotos = canManagePhotos,
                        outboxCount = repo?.getOutbox()?.size ?: 0,
                        isSyncing = repo?.isSyncing == true,
                        onSyncNow = { repo?.syncNow() },
                        onPickPhotoForSku = { sku ->
                            pendingPhotoSku = sku
                            pickImageLauncher.launch("image/*")
                        },
                        onDeletePhotoForSku = { sku -> deleteSkuPhoto(sku) },
                        onStartVisitForChemist = { code ->
                            if (code.isNotBlank()) {
                                act?.jumpToChemistAction(code, R.id.nav_visit)
                            } else {
                                act?.selectTab(R.id.nav_visit)
                            }
                        },
                        onOpenChemists = { act?.selectTab(R.id.nav_chemists) },
                        onOpenTasks = { act?.openLedgerOrTasks(initialSubTab = 1) },
                        onOpenServerSheet = { act?.openServerSheet() }
                    )
                }
            }
        }
    }

    private fun uploadSelectedPhoto(uri: Uri, sku: CatalogSkuItem) {
        val act = activity as? MainActivity ?: return
        val repo = act.repo
        val url = repo.prefs.serverUrl
        val tok = repo.prefs.token
        if (url.isBlank() || tok.isNullOrBlank()) return

        Snackbar.make(act.findViewById(android.R.id.content), "Uploading photo for ${sku.productName}...", Snackbar.LENGTH_SHORT).show()
        ioExec.execute {
            val bytes = try {
                act.contentResolver.openInputStream(uri)?.use { stream ->
                    val raw = stream.readBytes()
                    val bmp = BitmapFactory.decodeByteArray(raw, 0, raw.size)
                    if (bmp != null) {
                        val maxSide = maxOf(bmp.width, bmp.height)
                        val scaled = if (maxSide > 1200) {
                            val ratio = 1200f / maxSide.toFloat()
                            Bitmap.createScaledBitmap(bmp, (bmp.width * ratio).toInt(), (bmp.height * ratio).toInt(), true)
                        } else {
                            bmp
                        }
                        val out = ByteArrayOutputStream()
                        scaled.compress(Bitmap.CompressFormat.JPEG, 85, out)
                        out.toByteArray()
                    } else {
                        raw
                    }
                }
            } catch (_: Exception) {
                null
            }
            if (bytes == null || bytes.isEmpty()) {
                act.runOnUiThread {
                    Snackbar.make(act.findViewById(android.R.id.content), "Could not read selected image.", Snackbar.LENGTH_SHORT).show()
                }
                return@execute
            }
            val (ok, err) = ApiClient().uploadProductPhoto(
                serverUrl = url,
                token = tok,
                productCode = sku.productCode,
                productName = sku.productName,
                mimeType = "image/jpeg",
                imageBytes = bytes
            )
            act.runOnUiThread {
                if (ok) {
                    Snackbar.make(act.findViewById(android.R.id.content), "Photo saved for ${sku.productName}. Syncing...", Snackbar.LENGTH_SHORT).show()
                    repo.syncNow()
                } else {
                    Snackbar.make(act.findViewById(android.R.id.content), "Upload failed: ${err ?: "Error"}", Snackbar.LENGTH_LONG).show()
                }
            }
        }
    }

    private fun deleteSkuPhoto(sku: CatalogSkuItem) {
        val act = activity as? MainActivity ?: return
        val repo = act.repo
        val url = repo.prefs.serverUrl
        val tok = repo.prefs.token
        if (url.isBlank() || tok.isNullOrBlank()) return

        ioExec.execute {
            val (ok, err) = ApiClient().deleteProductPhoto(url, tok, sku.productCode)
            act.runOnUiThread {
                if (ok) {
                    Snackbar.make(act.findViewById(android.R.id.content), "Removed photo for ${sku.productName}.", Snackbar.LENGTH_SHORT).show()
                    repo.syncNow()
                } else {
                    Snackbar.make(act.findViewById(android.R.id.content), "Remove failed: ${err ?: "Error"}", Snackbar.LENGTH_LONG).show()
                }
            }
        }
    }

    override fun onStart() {
        super.onStart()
        (activity as? MainActivity)?.repo?.addListener(repoListener)
        tick++
    }

    override fun onStop() {
        (activity as? MainActivity)?.repo?.removeListener(repoListener)
        super.onStop()
    }
}
