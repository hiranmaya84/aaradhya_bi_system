package com.aaradhya.fieldcompanion.data

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.os.Handler
import android.os.Looper
import com.aaradhya.fieldcompanion.network.ApiClient
import java.io.File
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors

object ProductPhotoCache {
    private val memCache = ConcurrentHashMap<String, Bitmap>()
    private val inFlight = ConcurrentHashMap<String, Boolean>()
    private val ioExec = Executors.newFixedThreadPool(3)
    private val mainHandler = Handler(Looper.getMainLooper())

    fun load(
        context: Context,
        serverUrl: String?,
        token: String?,
        productCode: String,
        expectedVersion: String?,
        onResult: (Bitmap?) -> Unit
    ) {
        val code = productCode.trim().uppercase()
        if (code.isEmpty() || expectedVersion.isNullOrBlank()) {
            onResult(null)
            return
        }
        val cacheKey = "$code|$expectedVersion"
        memCache[cacheKey]?.let {
            onResult(it)
            return
        }

        val prefs = context.getSharedPreferences("product_photo_versions", Context.MODE_PRIVATE)
        val dir = File(context.cacheDir, "product_photos").apply { mkdirs() }
        val file = File(dir, "${code.replace(Regex("[^A-Z0-9_-]"), "_")}.img")
        val savedVer = prefs.getString(code, null)

        if (savedVer == expectedVersion && file.exists()) {
            ioExec.execute {
                val bmp = try {
                    BitmapFactory.decodeFile(file.absolutePath)
                } catch (_: Exception) {
                    null
                }
                if (bmp != null) {
                    memCache[cacheKey] = bmp
                    mainHandler.post { onResult(bmp) }
                } else {
                    fetchFromServer(serverUrl, token, code, expectedVersion, cacheKey, file, prefs, onResult)
                }
            }
            return
        }

        fetchFromServer(serverUrl, token, code, expectedVersion, cacheKey, file, prefs, onResult)
    }

    private fun fetchFromServer(
        serverUrl: String?,
        token: String?,
        code: String,
        expectedVersion: String,
        cacheKey: String,
        file: File,
        prefs: android.content.SharedPreferences,
        onResult: (Bitmap?) -> Unit
    ) {
        if (serverUrl.isNullOrBlank() || token.isNullOrBlank()) {
            mainHandler.post { onResult(null) }
            return
        }
        if (inFlight.putIfAbsent(cacheKey, true) != null) {
            return
        }
        ioExec.execute {
            try {
                val bytes = ApiClient().fetchProductPhoto(serverUrl, token, code)
                if (bytes != null && bytes.isNotEmpty()) {
                    val bmp = BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
                    if (bmp != null) {
                        try {
                            file.writeBytes(bytes)
                            prefs.edit().putString(code, expectedVersion).apply()
                        } catch (_: Exception) {
                        }
                        memCache[cacheKey] = bmp
                        mainHandler.post { onResult(bmp) }
                        return@execute
                    }
                }
                mainHandler.post { onResult(null) }
            } finally {
                inFlight.remove(cacheKey)
            }
        }
    }
}
