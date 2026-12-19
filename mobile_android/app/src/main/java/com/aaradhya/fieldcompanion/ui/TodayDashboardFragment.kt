package com.aaradhya.fieldcompanion.ui

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.platform.ViewCompositionStrategy
import androidx.core.content.FileProvider
import androidx.fragment.app.Fragment
import com.aaradhya.fieldcompanion.R
import com.aaradhya.fieldcompanion.model.CatalogSkuItem
import com.aaradhya.fieldcompanion.network.ApiClient
import com.aaradhya.fieldcompanion.ui.compose.TodayDashboardScreen
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaTheme
import java.io.ByteArrayOutputStream
import java.io.File
import java.util.concurrent.Executors

class TodayDashboardFragment : Fragment() {
    private var tick by mutableIntStateOf(0)
    private val repoListener: () -> Unit = { activity?.runOnUiThread { tick++ } }
    private val ioExec = Executors.newSingleThreadExecutor()

    private val pickImageLauncher = registerForActivityResult(ActivityResultContracts.GetContent()) { uri: Uri? ->
        val ctx = context ?: return@registerForActivityResult
        val sp = ctx.getSharedPreferences("pending_photo_pick", Context.MODE_PRIVATE)
        val code = sp.getString("code", null)
        val name = sp.getString("name", null) ?: code ?: ""
        sp.edit().clear().apply()
        if (uri != null && !code.isNullOrBlank()) {
            uploadSelectedPhoto(uri, code, name)
        }
    }

    private val takePictureLauncher = registerForActivityResult(ActivityResultContracts.TakePicture()) { success: Boolean ->
        val ctx = context ?: return@registerForActivityResult
        val sp = ctx.getSharedPreferences("pending_photo_pick", Context.MODE_PRIVATE)
        val code = sp.getString("code", null)
        val name = sp.getString("name", null) ?: code ?: ""
        val uriStr = sp.getString("cam_uri", null)
        sp.edit().clear().apply()
        if (success && !code.isNullOrBlank() && !uriStr.isNullOrBlank()) {
            uploadSelectedPhoto(Uri.parse(uriStr), code, name)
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
                val role = repo?.getCurrentUser()?.role?.trim() ?: ""
                val canManagePhotos = role.isNotEmpty() && role !in setOf("MR", "Sales Representative", "Read-only")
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
                            requireContext()
                                .getSharedPreferences("pending_photo_pick", Context.MODE_PRIVATE)
                                .edit()
                                .putString("code", sku.productCode)
                                .putString("name", sku.productName)
                                .apply()
                            pickImageLauncher.launch("image/*")
                        },
                        onTakeCameraPhotoForSku = { sku ->
                            val ctx = requireContext()
                            val camDir = File(ctx.cacheDir, "reports").apply { mkdirs() }
                            val camFile = File(camDir, "cam_capture.jpg")
                            val camUri = FileProvider.getUriForFile(ctx, "${ctx.packageName}.fileprovider", camFile)
                            ctx.getSharedPreferences("pending_photo_pick", Context.MODE_PRIVATE)
                                .edit()
                                .putString("code", sku.productCode)
                                .putString("name", sku.productName)
                                .putString("cam_uri", camUri.toString())
                                .apply()
                            takePictureLauncher.launch(camUri)
                        },
                        onUploadPhotoUrlForSku = { sku, imgUrl ->
                            uploadPhotoFromUrl(sku, imgUrl)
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

    private fun uploadPhotoFromUrl(sku: CatalogSkuItem, imageUrl: String) {
        val act = activity as? MainActivity ?: return
        val repo = act.repo
        val url = repo.prefs.serverUrl
        val tok = repo.prefs.token
        if (url.isBlank() || tok.isNullOrBlank()) return

        Toast.makeText(act, "Downloading & saving online photo...", Toast.LENGTH_SHORT).show()
        ioExec.execute {
            val (ok, err) = ApiClient().uploadProductPhotoFromUrl(
                serverUrl = url,
                token = tok,
                productCode = sku.productCode,
                productName = sku.productName,
                imageUrl = imageUrl
            )
            act.runOnUiThread {
                if (ok) {
                    Toast.makeText(act, "Photo saved for ${sku.productName}. Syncing...", Toast.LENGTH_SHORT).show()
                    repo.syncNow()
                } else {
                    Toast.makeText(act, "Online upload failed: ${err ?: "Error"}", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    private fun uploadSelectedPhoto(uri: Uri, productCode: String, productName: String) {
        val act = activity as? MainActivity ?: return
        val repo = act.repo
        val url = repo.prefs.serverUrl
        val tok = repo.prefs.token
        if (url.isBlank() || tok.isNullOrBlank()) return

        Toast.makeText(act, "Uploading photo for $productName...", Toast.LENGTH_SHORT).show()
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
                    Toast.makeText(act, "Could not read selected image.", Toast.LENGTH_LONG).show()
                }
                return@execute
            }
            val (ok, err) = ApiClient().uploadProductPhoto(
                serverUrl = url,
                token = tok,
                productCode = productCode,
                productName = productName,
                mimeType = "image/jpeg",
                imageBytes = bytes
            )
            act.runOnUiThread {
                if (ok) {
                    Toast.makeText(act, "Photo saved for $productName. Syncing...", Toast.LENGTH_SHORT).show()
                    repo.syncNow()
                } else {
                    Toast.makeText(act, "Upload failed: ${err ?: "Error"}", Toast.LENGTH_LONG).show()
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
                    Toast.makeText(act, "Removed photo for ${sku.productName}.", Toast.LENGTH_SHORT).show()
                    repo.syncNow()
                } else {
                    Toast.makeText(act, "Remove failed: ${err ?: "Error"}", Toast.LENGTH_LONG).show()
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
