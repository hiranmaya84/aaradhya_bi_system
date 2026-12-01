package com.aaradhya.fieldcompanion.sync

import android.content.Context
import android.os.Build
import android.os.Handler
import android.os.Looper
import com.aaradhya.fieldcompanion.data.MobileDbHelper
import com.aaradhya.fieldcompanion.data.PrefsStore
import com.aaradhya.fieldcompanion.model.BootstrapPack
import com.aaradhya.fieldcompanion.model.OutboxItem
import com.aaradhya.fieldcompanion.model.SyncSummary
import com.aaradhya.fieldcompanion.model.UserInfo
import com.aaradhya.fieldcompanion.network.ApiClient
import org.json.JSONObject
import java.time.Instant
import java.util.UUID
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.Executors

class SyncRepository(context: Context) {
    val prefs = PrefsStore(context)
    val db = MobileDbHelper(context)
    private val api = ApiClient()
    private val executor = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    private val listeners = CopyOnWriteArrayList<() -> Unit>()

    @Volatile
    var cachedPack: BootstrapPack? = db.loadBootstrapPack()
        private set

    @Volatile
    var isSyncing: Boolean = false
        private set

    @Volatile
    var lastSyncMessage: String = "Ready"
        private set

    var preselectedChemistCode: String? = null

    fun addListener(cb: () -> Unit) {
        listeners.add(cb)
    }

    fun removeListener(cb: () -> Unit) {
        listeners.remove(cb)
    }

    private fun notifyListeners() {
        main.post {
            listeners.forEach { it.invoke() }
        }
    }

    fun getCurrentUser(): UserInfo? = prefs.user
    fun isSignedIn(): Boolean = !prefs.token.isNullOrBlank() && prefs.user != null
    fun getOutbox(): List<OutboxItem> = db.getOutbox()

    fun login(
        serverUrl: String,
        username: String,
        password: String,
        onComplete: (Boolean, String?) -> Unit
    ) {
        val cleanUrl = serverUrl.trim().trimEnd('/')
        prefs.serverUrl = cleanUrl
        executor.execute {
            val deviceLabel = "${Build.MANUFACTURER} ${Build.MODEL}".trim()
            val (session, err) = api.login(cleanUrl, username.trim(), password, deviceLabel)
            if (session == null) {
                main.post { onComplete(false, err ?: "Login failed") }
                return@execute
            }
            prefs.token = session.first
            prefs.user = session.second
            val bootRes = api.fetchBootstrap(cleanUrl, session.first)
            if (bootRes.statusCode == 200) {
                db.saveBootstrapJson(bootRes.body, Instant.now().toString())
                cachedPack = db.loadBootstrapPack()
                lastSyncMessage = "Signed in & Field Pack synced."
            } else {
                lastSyncMessage = "Signed in; pack refresh deferred."
            }
            notifyListeners()
            main.post { onComplete(true, null) }
        }
    }

    fun signOut(onComplete: () -> Unit) {
        val token = prefs.token
        val url = prefs.serverUrl
        prefs.clearSession()
        cachedPack = null
        lastSyncMessage = "Signed out."
        executor.execute {
            if (!token.isNullOrBlank()) {
                api.logout(url, token)
            }
            main.post {
                notifyListeners()
                onComplete()
            }
        }
    }

    fun startImpersonation(targetUsername: String, onComplete: (Boolean, String?) -> Unit) {
        val token = prefs.token ?: return onComplete(false, "Not signed in")
        val url = prefs.serverUrl
        executor.execute {
            val deviceLabel = "${Build.MANUFACTURER} ${Build.MODEL}".trim()
            val (session, err) = api.impersonate(url, token, targetUsername, deviceLabel)
            if (session == null) {
                main.post { onComplete(false, err ?: "Impersonation failed") }
                return@execute
            }
            prefs.token = session.first
            prefs.user = session.second
            val bootRes = api.fetchBootstrap(url, session.first)
            if (bootRes.statusCode == 200) {
                db.saveBootstrapJson(bootRes.body, Instant.now().toString())
                cachedPack = db.loadBootstrapPack()
            }
            lastSyncMessage = "Impersonating ${session.second.displayName} (${session.second.role})"
            notifyListeners()
            main.post { onComplete(true, null) }
        }
    }

    fun stopImpersonation(onComplete: (Boolean, String?) -> Unit) {
        val token = prefs.token ?: return onComplete(false, "Not signed in")
        val url = prefs.serverUrl
        executor.execute {
            val (session, err) = api.stopImpersonation(url, token)
            if (session == null) {
                main.post { onComplete(false, err ?: "Could not exit impersonation") }
                return@execute
            }
            prefs.token = session.first
            prefs.user = session.second
            val bootRes = api.fetchBootstrap(url, session.first)
            if (bootRes.statusCode == 200) {
                db.saveBootstrapJson(bootRes.body, Instant.now().toString())
                cachedPack = db.loadBootstrapPack()
            }
            lastSyncMessage = "Returned to Administrator (${session.second.username})"
            notifyListeners()
            main.post { onComplete(true, null) }
        }
    }

    fun queueOperation(entityType: String, payload: JSONObject) {
        val item = OutboxItem(
            clientUuid = UUID.randomUUID().toString(),
            entityType = entityType,
            payloadJson = payload.toString(),
            queuedAt = Instant.now().toString()
        )
        db.enqueueOutbox(item)
        if (entityType == "followup_update") {
            val fid = payload.optInt("followup_id", -1)
            if (fid > 0) {
                db.markFollowupRemovedLocally(fid)
                cachedPack = db.loadBootstrapPack()
            }
        }
        notifyListeners()
    }

    fun syncNow(onDone: ((SyncSummary) -> Unit)? = null) {
        val token = prefs.token
        if (token.isNullOrBlank()) {
            onDone?.invoke(SyncSummary(0, 0, 0, "Not signed in"))
            return
        }
        if (isSyncing) return
        isSyncing = true
        notifyListeners()

        executor.execute {
            try {
                val url = prefs.serverUrl
                val outbox = db.getOutbox()
                var applied = 0
                var duplicates = 0
                var rejected = 0
                var syncErr: String? = null

                if (outbox.isNotEmpty()) {
                    val res = api.syncBatch(url, token, cachedPack?.snapshotKey, outbox)
                    if (res.statusCode == 401) {
                        prefs.clearSession()
                        lastSyncMessage = "Session expired or deactivated."
                        main.post {
                            notifyListeners()
                            onDone?.invoke(SyncSummary(0, 0, 0, "Unauthorized (401)"))
                        }
                        return@execute
                    }
                    if (res.statusCode == 200) {
                        val j = JSONObject(res.body)
                        applied = j.optInt("applied", 0)
                        duplicates = j.optInt("duplicates", 0)
                        rejected = j.optInt("rejected", 0)
                        val results = j.optJSONArray("results")
                        val acked = mutableListOf<String>()
                        if (results != null) {
                            for (i in 0 until results.length()) {
                                val r = results.getJSONObject(i)
                                val st = r.optString("status")
                                if (st == "synced" || st == "already_synced") {
                                    acked.add(r.optString("client_uuid"))
                                }
                            }
                        }
                        db.deleteOutboxIds(acked)
                    } else {
                        syncErr = res.error ?: "Sync HTTP ${res.statusCode}"
                    }
                }

                val boot = api.fetchBootstrap(url, token)
                if (boot.statusCode == 200) {
                    db.saveBootstrapJson(boot.body, Instant.now().toString())
                    cachedPack = db.loadBootstrapPack()
                } else if (boot.statusCode == 401) {
                    prefs.clearSession()
                    syncErr = "Session expired or deactivated (401)"
                } else if (syncErr == null && boot.error != null) {
                    syncErr = boot.error
                }

                lastSyncMessage = if (syncErr != null) {
                    "Offline/Deferred: $syncErr"
                } else {
                    "Synced ($applied applied, $duplicates duplicate, $rejected rejected)"
                }
                val summary = SyncSummary(applied, duplicates, rejected, syncErr)
                main.post {
                    notifyListeners()
                    onDone?.invoke(summary)
                }
            } finally {
                isSyncing = false
                notifyListeners()
            }
        }
    }
}
