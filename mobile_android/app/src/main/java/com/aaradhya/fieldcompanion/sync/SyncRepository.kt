package com.aaradhya.fieldcompanion.sync

import android.content.Context
import android.os.Build
import android.os.Handler
import android.os.Looper
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import com.aaradhya.fieldcompanion.data.MobileDbHelper
import com.aaradhya.fieldcompanion.data.PrefsStore
import com.aaradhya.fieldcompanion.data.ServerMode
import com.aaradhya.fieldcompanion.model.BootstrapPack
import com.aaradhya.fieldcompanion.model.OutboxItem
import com.aaradhya.fieldcompanion.model.PartyLedgerItem
import com.aaradhya.fieldcompanion.model.SyncSummary
import com.aaradhya.fieldcompanion.model.UserInfo
import com.aaradhya.fieldcompanion.network.ApiClient
import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.util.UUID
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

class SyncRepository(context: Context) {
    private val appContext = context.applicationContext
    val prefs = PrefsStore(appContext)
    val db = MobileDbHelper(appContext)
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

    fun discardOutboxItem(clientUuid: String) {
        db.deleteOutboxId(clientUuid)
        notifyListeners()
    }

    fun autoDiscoverServer(currentUrl: String, onComplete: (String?) -> Unit) {
        executor.execute {
            val resolved = api.resolveReachableServerUrl(currentUrl)
            if (!resolved.isNullOrBlank()) {
                prefs.localServerUrl = resolved
                notifyListeners()
            }
            main.post { onComplete(resolved) }
        }
    }

    fun testServerConnection(
        mode: ServerMode,
        serverUrl: String,
        onComplete: (Boolean, String, String) -> Unit
    ) {
        val cleanUrl = serverUrl.trim().trimEnd('/')
        executor.execute {
            if (cleanUrl.isEmpty()) {
                main.post { onComplete(false, cleanUrl, "Server URL is required.") }
                return@execute
            }
            if (mode == ServerMode.LIVE && !cleanUrl.startsWith("https://", ignoreCase = true)) {
                main.post { onComplete(false, cleanUrl, "Live server requires an https:// URL.") }
                return@execute
            }
            val effectiveUrl = if (mode == ServerMode.LOCAL) {
                api.resolveReachableServerUrl(cleanUrl) ?: cleanUrl
            } else {
                cleanUrl
            }
            val timeout = if (mode == ServerMode.LIVE) 15000 else 1800
            val ok = api.ping(effectiveUrl, timeout)
            val msg = if (ok) {
                "Connected to ${mode.label} ($effectiveUrl)"
            } else if (mode == ServerMode.LIVE) {
                "Live server unreachable at $effectiveUrl"
            } else {
                "Local server unreachable at $effectiveUrl"
            }
            main.post { onComplete(ok, effectiveUrl, msg) }
        }
    }

    fun switchServer(
        mode: ServerMode,
        serverUrl: String,
        onComplete: (Boolean, String) -> Unit
    ) {
        val cleanUrl = serverUrl.trim().trimEnd('/')
        if (cleanUrl.isEmpty()) {
            onComplete(false, "Server URL is required.")
            return
        }
        if (mode == ServerMode.LIVE && !cleanUrl.startsWith("https://", ignoreCase = true)) {
            onComplete(false, "Live server requires an https:// URL.")
            return
        }
        executor.execute {
            val effectiveUrl = if (mode == ServerMode.LOCAL) {
                api.resolveReachableServerUrl(cleanUrl) ?: cleanUrl
            } else {
                cleanUrl
            }
            val timeout = if (mode == ServerMode.LIVE) 15000 else 1800
            val reachable = api.ping(effectiveUrl, timeout)
            prefs.setServerConfig(mode, effectiveUrl)
            prefs.bootstrapEtag = null
            lastSyncMessage = if (reachable) {
                "Switched to ${mode.label}: $effectiveUrl"
            } else {
                "Saved ${mode.label} ($effectiveUrl) — server currently unreachable."
            }
            notifyListeners()
            if (reachable && isSignedIn()) {
                syncNow()
            }
            main.post { onComplete(reachable, lastSyncMessage) }
        }
    }

    fun login(
        serverUrl: String,
        username: String,
        password: String,
        mode: ServerMode = prefs.serverMode,
        onComplete: (Boolean, String?) -> Unit
    ) {
        val cleanUrl = serverUrl.trim().trimEnd('/')
        if (mode == ServerMode.LIVE && !cleanUrl.startsWith("https://", ignoreCase = true)) {
            onComplete(false, "Live server requires an https:// URL.")
            return
        }
        prefs.setServerConfig(mode, cleanUrl)
        executor.execute {
            val effectiveUrl = if (mode == ServerMode.LOCAL) {
                api.resolveReachableServerUrl(cleanUrl) ?: cleanUrl
            } else {
                cleanUrl
            }
            if (effectiveUrl != cleanUrl) {
                prefs.setServerConfig(mode, effectiveUrl)
            }
            val deviceLabel = "${Build.MANUFACTURER} ${Build.MODEL}".trim()
            val (session, err) = api.login(effectiveUrl, username.trim(), password, deviceLabel)
            if (session == null) {
                val helpfulErr = if (mode == ServerMode.LOCAL && effectiveUrl == cleanUrl && err != null &&
                    (err.contains("Unable to resolve host", ignoreCase = true) ||
                        err.contains("Failed to connect", ignoreCase = true) ||
                        err.contains("timed out", ignoreCase = true))
                ) {
                    "$err\nTip: Ensure phone & PC are on the same Wi-Fi and tap Auto-Find Server."
                } else {
                    err ?: "Login failed"
                }
                main.post { onComplete(false, helpfulErr) }
                return@execute
            }
            val previousUser = prefs.lastUsername
            if (!previousUser.isNullOrBlank() && previousUser != session.second.username.trim().lowercase()) {
                db.clearCacheTables(clearOutbox = true)
            }
            prefs.token = session.first
            prefs.user = session.second
            prefs.lastUsername = session.second.username
            prefs.bootstrapEtag = null
            flushPendingRevocations(effectiveUrl)
            val bootRes = api.fetchBootstrap(effectiveUrl, session.first, null)
            if (bootRes.statusCode == 200) {
                db.saveBootstrapJson(bootRes.body, Instant.now().toString())
                prefs.bootstrapEtag = bootRes.etag
                cachedPack = db.loadBootstrapPack()
                lastSyncMessage = "Signed in & Field Pack synced ($effectiveUrl)."
            } else {
                cachedPack = null
                lastSyncMessage = "Signed in; pack refresh deferred."
            }
            notifyListeners()
            main.post { onComplete(true, null) }
        }
    }

    private fun flushPendingRevocations(url: String) {
        for (tok in prefs.getPendingRevocations()) {
            try {
                api.logout(url, tok)
                prefs.clearPendingRevocation(tok)
            } catch (_: Exception) {
            }
        }
    }

    fun requestPasswordReset(
        serverUrl: String,
        username: String,
        note: String,
        onComplete: (Boolean, String) -> Unit
    ) {
        val cleanUrl = serverUrl.trim().trimEnd('/')
        val mode = prefs.serverMode
        executor.execute {
            val effectiveUrl = if (mode == ServerMode.LOCAL) {
                api.resolveReachableServerUrl(cleanUrl) ?: cleanUrl
            } else {
                cleanUrl
            }
            val (ok, msg) = api.requestPasswordReset(effectiveUrl, username.trim(), note.trim())
            main.post { onComplete(ok, msg) }
        }
    }

    fun redeemPasswordReset(
        serverUrl: String,
        username: String,
        resetCode: String,
        newPassword: String,
        confirmPassword: String,
        onComplete: (Boolean, String) -> Unit
    ) {
        val cleanUrl = serverUrl.trim().trimEnd('/')
        val mode = prefs.serverMode
        executor.execute {
            val effectiveUrl = if (mode == ServerMode.LOCAL) {
                api.resolveReachableServerUrl(cleanUrl) ?: cleanUrl
            } else {
                cleanUrl
            }
            val (ok, msg) = api.redeemPasswordReset(
                effectiveUrl,
                username.trim(),
                resetCode.trim(),
                newPassword,
                confirmPassword
            )
            main.post { onComplete(ok, msg) }
        }
    }

    fun signOut(onComplete: () -> Unit) {
        val token = prefs.token
        val url = prefs.serverUrl
        prefs.clearSession()
        db.clearCacheTables(clearOutbox = true)
        cachedPack = null
        lastSyncMessage = "Signed out."
        executor.execute {
            if (!token.isNullOrBlank()) {
                val res = api.logout(url, token)
                if (res.error != null || res.statusCode >= 500) {
                    prefs.addPendingRevocation(token)
                }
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
            prefs.bootstrapEtag = null
            val bootRes = api.fetchBootstrap(url, session.first, null)
            if (bootRes.statusCode == 200) {
                db.saveBootstrapJson(bootRes.body, Instant.now().toString())
                prefs.bootstrapEtag = bootRes.etag
                cachedPack = db.loadBootstrapPack()
            }
            lastSyncMessage = "Impersonating ${session.second.displayName} (${session.second.role})"
            notifyListeners()
            main.post { onComplete(true, null) }
        }
    }

    fun stopImpersonation(onComplete: (Boolean, String?) -> Unit) {
        val token = prefs.token
        val curUser = prefs.user
        if (token.isNullOrBlank()) {
            prefs.clearSession()
            notifyListeners()
            onComplete(false, "Session not active")
            return
        }
        val url = prefs.serverUrl
        executor.execute {
            val (session, err) = api.stopImpersonation(url, token)
            if (session == null) {
                val msg = err ?: "Could not exit impersonation"
                if (msg.contains("401") || msg.contains("Unauthorized", ignoreCase = true) || msg.contains("not currently impersonating", ignoreCase = true)) {
                    // Recover cleanly when token already reverted or expired
                    val bootCheck = api.fetchBootstrap(url, token)
                    if (bootCheck.statusCode == 200) {
                        val root = JSONObject(bootCheck.body)
                        val u = root.optJSONObject("user")
                        if (u != null && !u.has("impersonated_by_username")) {
                            prefs.user = com.aaradhya.fieldcompanion.model.UserInfo(
                                userId = u.getInt("user_id"),
                                username = u.getString("username"),
                                displayName = u.getString("display_name"),
                                role = u.getString("role")
                            )
                            db.saveBootstrapJson(bootCheck.body, Instant.now().toString())
                            cachedPack = db.loadBootstrapPack()
                            notifyListeners()
                            main.post { onComplete(true, null) }
                            return@execute
                        }
                    } else if (curUser?.impersonatedByUsername != null && bootCheck.statusCode == 401) {
                        prefs.clearSession()
                        cachedPack = null
                        notifyListeners()
                    }
                }
                main.post { onComplete(false, msg) }
                return@execute
            }
            prefs.token = session.first
            prefs.user = session.second
            prefs.bootstrapEtag = null
            lastSyncMessage = "Returned to Administrator (${session.second.username})"
            notifyListeners()
            val bootRes = api.fetchBootstrap(url, session.first, null)
            if (bootRes.statusCode == 200) {
                db.saveBootstrapJson(bootRes.body, Instant.now().toString())
                prefs.bootstrapEtag = bootRes.etag
                cachedPack = db.loadBootstrapPack()
                notifyListeners()
            }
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
                db.updateFollowupLocally(
                    fid,
                    payload.optString("status", "Completed"),
                    payload.optString("followup_date").takeIf { it.isNotBlank() },
                    payload.optString("notes").takeIf { it.isNotBlank() }
                )
                cachedPack = db.loadBootstrapPack()
            }
        } else if (entityType == "commitment_update") {
            val cmid = payload.optInt("commitment_id", -1)
            if (cmid > 0) {
                db.markCommitmentUpdatedLocally(cmid, payload.optString("status", "Fulfilled"))
                cachedPack = db.loadBootstrapPack()
            }
        } else if (entityType == "party_status") {
            val ccode = payload.optString("customer_code")
            val st = payload.optString("status", "Pending")
            val notes = payload.optString("notes", "")
            if (ccode.isNotBlank()) {
                db.updateChemistStatusLocally(ccode, st, notes)
                cachedPack = db.loadBootstrapPack()
            }
        } else if (entityType == "action_update") {
            val aid = payload.optInt("action_id", -1)
            val st = payload.optString("status", "")
            if (aid > 0 && (st == "Completed" || st == "Dismissed")) {
                db.markActionCompletedLocally(aid)
                cachedPack = db.loadBootstrapPack()
            }
        } else if (entityType == "visit_update") {
            val vid = payload.optInt("visit_id", -1)
            if (vid > 0) {
                db.updateScheduledVisitLocally(
                    vid,
                    payload.optString("status", "Completed"),
                    payload.optString("outcome", "Order received"),
                    payload.optDouble("order_value", 0.0),
                    payload.optString("notes", "")
                )
                cachedPack = db.loadBootstrapPack()
            }
        } else if (entityType == "ticket_update") {
            val tid = payload.optInt("ticket_id", -1)
            if (tid > 0) {
                db.updateVisitTicketLocally(
                    tid,
                    payload.optString("status", "Completed"),
                    payload.optString("visit_outcome", "Order received"),
                    payload.optDouble("order_value", 0.0),
                    payload.optString("notes", "")
                )
                cachedPack = db.loadBootstrapPack()
            }
        }
        notifyListeners()
        scheduleBackgroundSync()
    }

    private fun scheduleBackgroundSync() {
        try {
            val constraints = Constraints.Builder()
                .setRequiredNetworkType(NetworkType.CONNECTED)
                .build()
            val req = OneTimeWorkRequestBuilder<MobileSyncWorker>()
                .setConstraints(constraints)
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 15, TimeUnit.SECONDS)
                .build()
            WorkManager.getInstance(appContext).enqueueUniqueWork(
                "aaradhya_outbox_sync",
                ExistingWorkPolicy.REPLACE,
                req
            )
        } catch (_: Exception) {
        }
    }

    fun refreshFullPartyLedger(accountCode: String, onDone: (PartyLedgerItem?) -> Unit) {
        val token = prefs.token ?: return onDone(null)
        executor.execute {
            var url = prefs.serverUrl
            if (!api.ping(url, 900)) {
                url = api.resolveReachableServerUrl(url) ?: url
                prefs.serverUrl = url
            }
            val res = api.fetchPartyLedger(url, token, accountCode)
            if (res.statusCode == 200) {
                try {
                    val obj = JSONObject(res.body)
                    val bills = obj.optJSONArray("open_bills") ?: JSONArray()
                    val tot = obj.optInt("total_open_bills", bills.length())
                    db.saveSingleLedgerBills(accountCode, bills, tot)
                    cachedPack = db.loadBootstrapPack()
                    val refreshed = cachedPack?.partyLedgers?.firstOrNull {
                        it.accountCode.equals(accountCode, ignoreCase = true)
                    }
                    notifyListeners()
                    main.post { onDone(refreshed) }
                    return@execute
                } catch (_: Exception) {
                }
            }
            main.post { onDone(null) }
        }
    }

    fun syncBlocking(): SyncSummary {
        val token = prefs.token ?: return SyncSummary(0, 0, 0, "Not signed in")
        if (isSyncing) return SyncSummary(0, 0, 0, "Sync already in progress")
        isSyncing = true
        notifyListeners()
        return try {
            var url = prefs.serverUrl
            if (!api.ping(url, 1000)) {
                val rediscovered = api.resolveReachableServerUrl(url)
                if (!rediscovered.isNullOrBlank()) {
                    url = rediscovered
                    prefs.serverUrl = rediscovered
                }
            }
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
                    notifyListeners()
                    return SyncSummary(0, 0, 0, "Unauthorized (401)")
                }
                if (res.statusCode == 200) {
                    val j = JSONObject(res.body)
                    applied = j.optInt("applied", 0)
                    duplicates = j.optInt("duplicates", 0)
                    rejected = j.optInt("rejected", 0)
                    val results = j.optJSONArray("results")
                    val acked = mutableListOf<String>()
                    val rejectedErrs = mutableMapOf<String, String>()
                    if (results != null) {
                        for (i in 0 until results.length()) {
                            val r = results.getJSONObject(i)
                            val cid = r.optString("client_uuid")
                            val st = r.optString("status")
                            if (st == "synced" || st == "already_synced") {
                                acked.add(cid)
                            } else if (st == "rejected" && cid.isNotBlank()) {
                                rejectedErrs[cid] = r.optString("error", "Rejected by server")
                            }
                        }
                    }
                    db.deleteOutboxIds(acked)
                    db.updateOutboxErrors(rejectedErrs)
                } else {
                    syncErr = res.error ?: "Sync HTTP ${res.statusCode}"
                }
            }

            val reqEtag = if (cachedPack != null && applied == 0) prefs.bootstrapEtag else null
            val boot = api.fetchBootstrap(url, token, reqEtag)
            if (boot.statusCode == 200) {
                db.saveBootstrapJson(boot.body, Instant.now().toString())
                prefs.bootstrapEtag = boot.etag
                cachedPack = db.loadBootstrapPack()
            } else if (boot.statusCode == 304) {
                if (!boot.etag.isNullOrBlank()) prefs.bootstrapEtag = boot.etag
            } else if (boot.statusCode == 401) {
                prefs.clearSession()
                syncErr = "Session expired or deactivated (401)"
            } else if (syncErr == null && boot.error != null) {
                syncErr = boot.error
            }

            lastSyncMessage = when {
                syncErr != null -> "Offline/Deferred: $syncErr"
                boot.statusCode == 304 && applied == 0 -> "Up to date (unchanged since last sync)"
                else -> "Synced ($applied applied, $duplicates duplicate, $rejected rejected)"
            }
            SyncSummary(applied, duplicates, rejected, syncErr)
        } finally {
            isSyncing = false
            notifyListeners()
        }
    }

    fun syncNow(onDone: ((SyncSummary) -> Unit)? = null) {
        val token = prefs.token
        if (token.isNullOrBlank()) {
            onDone?.invoke(SyncSummary(0, 0, 0, "Not signed in"))
            return
        }
        if (isSyncing) return
        executor.execute {
            val summary = syncBlocking()
            main.post { onDone?.invoke(summary) }
        }
    }
}
