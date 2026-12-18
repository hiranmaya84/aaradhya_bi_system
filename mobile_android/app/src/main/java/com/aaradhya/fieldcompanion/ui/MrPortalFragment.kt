package com.aaradhya.fieldcompanion.ui

import android.content.ContentValues
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.provider.MediaStore
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.platform.ViewCompositionStrategy
import androidx.core.content.FileProvider
import androidx.fragment.app.Fragment
import com.aaradhya.fieldcompanion.network.ApiClient
import com.aaradhya.fieldcompanion.ui.compose.MrPortalScreen
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaTheme
import com.google.android.material.snackbar.Snackbar
import java.io.File
import java.util.concurrent.Executors

class MrPortalFragment : Fragment() {
    private var tick by mutableIntStateOf(0)
    private var isDownloadingExcel by mutableStateOf(false)
    private val repoListener: () -> Unit = { activity?.runOnUiThread { tick++ } }
    private val ioExec = Executors.newSingleThreadExecutor()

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
                AaradhyaTheme {
                    MrPortalScreen(
                        pack = repo?.cachedPack,
                        serverUrl = repo?.prefs?.serverUrl,
                        token = repo?.prefs?.token,
                        isSyncing = repo?.isSyncing == true,
                        isDownloadingExcel = isDownloadingExcel,
                        onSyncNow = { repo?.syncNow() },
                        onDownloadExcel = { month -> downloadAndOpenExcel(month) }
                    )
                }
            }
        }
    }

    private fun downloadAndOpenExcel(month: String) {
        val act = activity as? MainActivity ?: return
        val repo = act.repo
        val token = repo.prefs.token
        val url = repo.prefs.serverUrl
        if (token.isNullOrBlank() || url.isBlank()) {
            Snackbar.make(act.findViewById(android.R.id.content), "Sign in to download Excel report.", Snackbar.LENGTH_SHORT).show()
            return
        }
        isDownloadingExcel = true
        ioExec.execute {
            val (bytes, err) = ApiClient().downloadMrExcelReport(url, token, month)
            act.runOnUiThread {
                isDownloadingExcel = false
                if (bytes == null || bytes.isEmpty()) {
                    Snackbar.make(
                        act.findViewById(android.R.id.content),
                        "Excel download failed: ${err ?: "Empty file"}",
                        Snackbar.LENGTH_LONG
                    ).show()
                    return@runOnUiThread
                }
                val suffix = if (month == "ALL") "all" else month
                val fileName = "mr_stock_report_$suffix.xlsx"
                val mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

                var savedToDownloads = false
                try {
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                        val values = ContentValues().apply {
                            put(MediaStore.Downloads.DISPLAY_NAME, fileName)
                            put(MediaStore.Downloads.MIME_TYPE, mime)
                            put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS)
                        }
                        val resolver = act.contentResolver
                        val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
                        if (uri != null) {
                            resolver.openOutputStream(uri)?.use { it.write(bytes) }
                            savedToDownloads = true
                        }
                    }
                } catch (_: Exception) {
                }

                try {
                    val dir = File(act.cacheDir, "reports").apply { mkdirs() }
                    val outFile = File(dir, fileName)
                    outFile.writeBytes(bytes)
                    val contentUri = FileProvider.getUriForFile(
                        act,
                        "${act.packageName}.fileprovider",
                        outFile
                    )
                    if (savedToDownloads) {
                        Snackbar.make(
                            act.findViewById(android.R.id.content),
                            "Saved $fileName to Downloads (${bytes.size / 1024} KB)",
                            Snackbar.LENGTH_LONG
                        ).show()
                    }
                    val viewIntent = Intent(Intent.ACTION_VIEW).apply {
                        setDataAndType(contentUri, mime)
                        addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                    }
                    if (viewIntent.resolveActivity(act.packageManager) != null) {
                        startActivity(Intent.createChooser(viewIntent, "Open MR Stock Report"))
                    } else {
                        val shareIntent = Intent(Intent.ACTION_SEND).apply {
                            type = mime
                            putExtra(Intent.EXTRA_STREAM, contentUri)
                            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                        }
                        startActivity(Intent.createChooser(shareIntent, "Share / Open MR Stock Report"))
                    }
                } catch (e: Exception) {
                    Snackbar.make(
                        act.findViewById(android.R.id.content),
                        "Saved $fileName (${bytes.size / 1024} KB) to Downloads.",
                        Snackbar.LENGTH_LONG
                    ).show()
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
