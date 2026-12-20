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
import com.aaradhya.fieldcompanion.model.*
import com.aaradhya.fieldcompanion.network.ApiClient
import com.aaradhya.fieldcompanion.network.ApiResult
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

    private fun resolveUrlForMessaging(): String {
        var url = prefs.serverUrl
        if (!api.ping(url, 1200)) {
            url = api.resolveReachableServerUrl(url) ?: url
            prefs.serverUrl = url
        }
        return url
    }

    fun loadMessagingOverview(onDone: (MessagingOverview?, String?) -> Unit) {
        val token = prefs.token ?: return onDone(null, "Not signed in")
        executor.execute {
            val res = api.fetchMessagingOverview(resolveUrlForMessaging(), token)
            if (res.statusCode != 200) {
                val msg = res.error ?: api.parseErrorMessage(res.body) ?: "HTTP ${res.statusCode}"
                main.post { onDone(null, msg) }
                return@execute
            }
            try {
                val root = JSONObject(res.body)
                val gwObj = root.optJSONObject("gateway") ?: JSONObject()
                val wsObj = root.optJSONObject("waha_status") ?: JSONObject()
                val meObj = wsObj.optJSONObject("me")
                val repObj = root.optJSONObject("rep_digest")

                fun jsonStrings(arr: JSONArray?): List<String> {
                    if (arr == null) return emptyList()
                    return (0 until arr.length()).mapNotNull { arr.optString(it).takeIf { s -> s.isNotBlank() } }
                }

                val tArr = root.optJSONArray("templates") ?: JSONArray()
                val templates = (0 until tArr.length()).map { i ->
                    val o = tArr.getJSONObject(i)
                    MessagingTemplateFullItem(
                        templateId = o.optInt("template_id"),
                        name = o.optString("name"),
                        campaignType = o.optString("campaign_type"),
                        targetSegment = o.optString("target_segment"),
                        messageBody = o.optString("message_body"),
                        isActive = o.optInt("is_active", 1) == 1
                    )
                }

                val rArr = root.optJSONArray("rules") ?: JSONArray()
                val rules = (0 until rArr.length()).map { i ->
                    val o = rArr.getJSONObject(i)
                    MessagingRuleItem(
                        ruleId = o.optInt("rule_id"),
                        name = o.optString("name"),
                        campaignType = o.optString("campaign_type"),
                        areaFilter = o.optString("area_filter"),
                        segmentFilter = o.optString("segment_filter"),
                        minOverdue = o.optDouble("min_overdue", 0.0),
                        minDaysSince = o.optInt("min_days_since", 0),
                        templateName = o.optString("template_name"),
                        schemeDetails = o.optString("scheme_details"),
                        offerSkus = o.optString("offer_skus"),
                        scheduleType = o.optString("schedule_type", "Daily"),
                        runDay = o.optString("run_day", "ALL"),
                        runTime = o.optString("run_time", "09:30"),
                        deliveryMode = o.optString("delivery_mode", "Queue & Webhook If Enabled"),
                        createFollowupTask = o.optInt("create_followup_task", 1) == 1,
                        isActive = o.optInt("is_active", 1) == 1,
                        lastRunAt = o.optString("last_run_at"),
                        lastRunStatus = o.optString("last_run_status")
                    )
                }

                val lArr = root.optJSONArray("logs") ?: JSONArray()
                val logs = (0 until lArr.length()).map { i ->
                    val o = lArr.getJSONObject(i)
                    MessagingLogItem(
                        msgId = o.optInt("msg_id"),
                        customerCode = o.optString("customer_code"),
                        customerName = o.optString("customer_name"),
                        recipientPhone = o.optString("recipient_phone"),
                        segment = o.optString("segment"),
                        campaignType = o.optString("campaign_type"),
                        templateName = o.optString("template_name"),
                        messageText = o.optString("message_text"),
                        channel = o.optString("channel"),
                        status = o.optString("status"),
                        dispatchedBy = o.optString("dispatched_by"),
                        dispatchedAt = o.optString("dispatched_at"),
                        errorMessage = o.optString("error_message")
                    )
                }

                val overview = MessagingOverview(
                    isRep = root.optBoolean("is_rep", false),
                    snapshotKey = root.optString("snapshot_key"),
                    campaignTypes = jsonStrings(root.optJSONArray("campaign_types")),
                    segmentOptions = jsonStrings(root.optJSONArray("segment_options")),
                    areas = jsonStrings(root.optJSONArray("areas")),
                    segments = jsonStrings(root.optJSONArray("segments")),
                    gateway = MessagingGatewayInfo(
                        gatewayMode = gwObj.optString("gateway_mode", "waha"),
                        webhookEnabled = gwObj.optBoolean("webhook_enabled", false),
                        wahaBaseUrl = gwObj.optString("waha_base_url"),
                        wahaSession = gwObj.optString("waha_session", "default"),
                        hasWahaKey = gwObj.optBoolean("has_waha_key", false),
                        hasAaraKey = gwObj.optBoolean("has_aara_key", false)
                    ),
                    wahaStatus = WahaStatusInfo(
                        ok = wsObj.optBoolean("ok", false),
                        status = wsObj.optString("status", "UNKNOWN"),
                        meId = meObj?.optString("id") ?: "",
                        meName = meObj?.optString("pushName") ?: "",
                        error = wsObj.optString("error").takeIf { it.isNotBlank() }
                    ),
                    templates = templates,
                    rules = rules,
                    logs = logs,
                    repDigestText = repObj?.optString("message_text") ?: "",
                    repTicketsDue = repObj?.optInt("tickets_due_count", 0) ?: 0,
                    repTasksDue = repObj?.optInt("tasks_due_count", 0) ?: 0
                )
                main.post { onDone(overview, null) }
            } catch (e: Exception) {
                main.post { onDone(null, e.message ?: "Parse error") }
            }
        }
    }

    fun buildMessagingAudience(
        campaignType: String,
        segments: List<String>,
        areas: List<String>,
        minOverdue: Double,
        minDaysSince: Int,
        schemeDetails: String,
        offerSkus: String,
        onDone: (MessagingAudienceResult?, String?) -> Unit
    ) {
        val token = prefs.token ?: return onDone(null, "Not signed in")
        executor.execute {
            val payload = JSONObject()
                .put("campaign_type", campaignType)
                .put("segments", JSONArray(segments))
                .put("areas", JSONArray(areas))
                .put("min_overdue", minOverdue)
                .put("min_days_since", minDaysSince)
                .put("scheme_details", schemeDetails)
                .put("offer_skus", offerSkus)
                .toString()
            val res = api.fetchMessagingAudience(resolveUrlForMessaging(), token, payload)
            if (res.statusCode != 200) {
                val msg = res.error ?: api.parseErrorMessage(res.body) ?: "HTTP ${res.statusCode}"
                main.post { onDone(null, msg) }
                return@execute
            }
            try {
                val root = JSONObject(res.body)
                val arr = root.optJSONArray("items") ?: JSONArray()
                val items = (0 until arr.length()).map { i ->
                    val o = arr.getJSONObject(i)
                    MessagingAudienceItem(
                        customerCode = o.optString("customer_code"),
                        customerName = o.optString("customer_name"),
                        area = o.optString("area"),
                        segment = o.optString("segment"),
                        whatsappNumber = o.optString("whatsapp_number"),
                        overdueAmount = o.optDouble("overdue_amount", 0.0),
                        daysSinceOrder = o.optInt("days_since_order", 0),
                        assignedRep = o.optString("assigned_rep"),
                        templateName = o.optString("template_name"),
                        renderedMessage = o.optString("rendered_message")
                    )
                }
                val result = MessagingAudienceResult(
                    snapshotKey = root.optString("snapshot_key"),
                    total = root.optInt("total", items.size),
                    withPhone = root.optInt("with_phone", 0),
                    overdueSum = root.optDouble("overdue_sum", 0.0),
                    items = items
                )
                main.post { onDone(result, null) }
            } catch (e: Exception) {
                main.post { onDone(null, e.message ?: "Parse error") }
            }
        }
    }

    fun dispatchMessagingBatch(
        campaignType: String,
        segments: List<String>,
        areas: List<String>,
        minOverdue: Double,
        minDaysSince: Int,
        schemeDetails: String,
        offerSkus: String,
        customerCodes: List<String> = emptyList(),
        onDone: (Boolean, String) -> Unit
    ) {
        val token = prefs.token ?: return onDone(false, "Not signed in")
        executor.execute {
            val payload = JSONObject()
                .put("campaign_type", campaignType)
                .put("segments", JSONArray(segments))
                .put("areas", JSONArray(areas))
                .put("min_overdue", minOverdue)
                .put("min_days_since", minDaysSince)
                .put("scheme_details", schemeDetails)
                .put("offer_skus", offerSkus)
                .put("customer_codes", JSONArray(customerCodes))
                .toString()
            val res = api.dispatchMessagingBatch(resolveUrlForMessaging(), token, payload)
            if (res.statusCode != 200) {
                val msg = res.error ?: api.parseErrorMessage(res.body) ?: "HTTP ${res.statusCode}"
                main.post { onDone(false, msg) }
                return@execute
            }
            val obj = try { JSONObject(res.body) } catch (_: Exception) { JSONObject() }
            val sent = obj.optInt("sent", 0)
            val failed = obj.optInt("failed", 0)
            val skipped = obj.optInt("skipped_no_phone", 0)
            main.post { onDone(true, "Sent: $sent • Failed: $failed • Skipped (no phone): $skipped") }
        }
    }

    fun saveCustomerWhatsappPhone(customerCode: String, phone: String, onDone: (Boolean, String) -> Unit) {
        val token = prefs.token ?: return onDone(false, "Not signed in")
        executor.execute {
            val res = api.updateCustomerWhatsappPhone(resolveUrlForMessaging(), token, customerCode, phone)
            if (res.statusCode == 200) {
                main.post { onDone(true, "WhatsApp number saved for $customerCode") }
            } else {
                val msg = res.error ?: api.parseErrorMessage(res.body) ?: "HTTP ${res.statusCode}"
                main.post { onDone(false, msg) }
            }
        }
    }

    fun saveMessagingRule(
        name: String,
        campaignType: String,
        segmentFilter: String,
        areaFilter: String,
        minOverdue: Double,
        scheduleType: String,
        runTime: String,
        isActive: Boolean,
        createFollowupTask: Boolean = true,
        onDone: (Boolean, String) -> Unit
    ) {
        val token = prefs.token ?: return onDone(false, "Not signed in")
        executor.execute {
            val payload = JSONObject()
                .put("name", name)
                .put("campaign_type", campaignType)
                .put("segment_filter", segmentFilter)
                .put("area_filter", areaFilter)
                .put("min_overdue", minOverdue)
                .put("schedule_type", scheduleType)
                .put("run_time", runTime)
                .put("is_active", isActive)
                .put("create_followup_task", createFollowupTask)
                .toString()
            val res = api.upsertMessagingRule(resolveUrlForMessaging(), token, payload)
            if (res.statusCode == 200) {
                main.post { onDone(true, "Automation rule '$name' saved") }
            } else {
                val msg = res.error ?: api.parseErrorMessage(res.body) ?: "HTTP ${res.statusCode}"
                main.post { onDone(false, msg) }
            }
        }
    }

    fun runMessagingRuleNow(ruleId: Int, onDone: (Boolean, String) -> Unit) {
        val token = prefs.token ?: return onDone(false, "Not signed in")
        executor.execute {
            val res = api.runMessagingRuleNow(resolveUrlForMessaging(), token, ruleId)
            if (res.statusCode == 200) {
                val obj = try { JSONObject(res.body) } catch (_: Exception) { JSONObject() }
                main.post { onDone(true, obj.optString("summary", "Rule executed")) }
            } else {
                val msg = res.error ?: api.parseErrorMessage(res.body) ?: "HTTP ${res.statusCode}"
                main.post { onDone(false, msg) }
            }
        }
    }

    fun saveMessagingTemplate(
        name: String,
        campaignType: String,
        targetSegment: String,
        messageBody: String,
        isActive: Boolean = true,
        onDone: (Boolean, String) -> Unit
    ) {
        val token = prefs.token ?: return onDone(false, "Not signed in")
        executor.execute {
            val payload = JSONObject()
                .put("name", name)
                .put("campaign_type", campaignType)
                .put("target_segment", targetSegment)
                .put("message_body", messageBody)
                .put("is_active", isActive)
                .toString()
            val res = api.upsertMessagingTemplate(resolveUrlForMessaging(), token, payload)
            if (res.statusCode == 200) {
                main.post { onDone(true, "Template '$name' saved") }
            } else {
                val msg = res.error ?: api.parseErrorMessage(res.body) ?: "HTTP ${res.statusCode}"
                main.post { onDone(false, msg) }
            }
        }
    }

    fun toggleMessagingGateway(enabled: Boolean, onDone: (Boolean, String) -> Unit) {
        val token = prefs.token ?: return onDone(false, "Not signed in")
        executor.execute {
            val res = api.toggleMessagingGateway(resolveUrlForMessaging(), token, enabled = enabled)
            if (res.statusCode == 200) {
                main.post { onDone(true, if (enabled) "WhatsApp automation enabled" else "WhatsApp automation paused") }
            } else {
                val msg = res.error ?: api.parseErrorMessage(res.body) ?: "HTTP ${res.statusCode}"
                main.post { onDone(false, msg) }
            }
        }
    }

    fun checkWahaStatus(onDone: (WahaStatusInfo) -> Unit) {
        val token = prefs.token ?: return onDone(WahaStatusInfo(ok = false, error = "Not signed in"))
        executor.execute {
            val res = api.fetchWahaStatus(resolveUrlForMessaging(), token)
            val info = parseWahaStatusResponse(res)
            main.post { onDone(info) }
        }
    }

    fun requestWahaQr(onDone: (WahaStatusInfo) -> Unit) {
        val token = prefs.token ?: return onDone(WahaStatusInfo(ok = false, error = "Not signed in"))
        executor.execute {
            val res = api.fetchWahaQr(resolveUrlForMessaging(), token)
            val info = parseWahaStatusResponse(res)
            main.post { onDone(info) }
        }
    }

    fun logoutWahaDevice(onDone: (Boolean, String) -> Unit) {
        val token = prefs.token ?: return onDone(false, "Not signed in")
        executor.execute {
            val res = api.logoutWaha(resolveUrlForMessaging(), token)
            if (res.statusCode == 200) {
                val obj = try { JSONObject(res.body) } catch (_: Exception) { JSONObject() }
                val ok = obj.optBoolean("ok", false)
                main.post { onDone(ok, if (ok) "WhatsApp device unlinked" else obj.optString("error", "Logout failed")) }
            } else {
                val msg = res.error ?: api.parseErrorMessage(res.body) ?: "HTTP ${res.statusCode}"
                main.post { onDone(false, msg) }
            }
        }
    }

    private fun parseWahaStatusResponse(res: ApiResult): WahaStatusInfo {
        if (res.statusCode != 200) {
            return WahaStatusInfo(ok = false, error = res.error ?: api.parseErrorMessage(res.body) ?: "HTTP ${res.statusCode}")
        }
        return try {
            val o = JSONObject(res.body)
            val me = o.optJSONObject("me")
            WahaStatusInfo(
                ok = o.optBoolean("ok", false),
                status = o.optString("status", "UNKNOWN"),
                meId = me?.optString("id") ?: "",
                meName = me?.optString("pushName") ?: "",
                qrBase64 = o.optString("qr_base64").takeIf { it.isNotBlank() && it != "null" },
                error = o.optString("error").takeIf { it.isNotBlank() && it != "null" }
            )
        } catch (e: Exception) {
            WahaStatusInfo(ok = false, error = e.message ?: "Parse error")
        }
    }
}
