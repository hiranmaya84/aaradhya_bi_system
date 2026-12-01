package com.aaradhya.fieldcompanion.network

import com.aaradhya.fieldcompanion.model.OutboxItem
import com.aaradhya.fieldcompanion.model.UserInfo
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URL
import java.util.zip.GZIPInputStream

data class ApiResult(
    val statusCode: Int,
    val body: String,
    val error: String? = null
)

class ApiClient {
    fun login(
        serverUrl: String,
        username: String,
        password: String,
        deviceLabel: String
    ): Pair<Pair<String, UserInfo>?, String?> {
        val payload = JSONObject()
            .put("username", username)
            .put("password", password)
            .put("device_label", deviceLabel)
        val res = request("POST", "$serverUrl/api/mobile/login", payload.toString(), null)
        if (res.error != null) return null to res.error
        if (res.statusCode != 200) {
            val msg = parseErrorMessage(res.body) ?: "Sign in failed (HTTP ${res.statusCode})"
            return null to msg
        }
        val j = JSONObject(res.body)
        val u = j.getJSONObject("user")
        return (j.getString("token") to parseUser(u)) to null
    }

    fun impersonate(
        serverUrl: String,
        token: String,
        targetUsername: String,
        deviceLabel: String
    ): Pair<Pair<String, UserInfo>?, String?> {
        val payload = JSONObject()
            .put("target_username", targetUsername)
            .put("device_label", deviceLabel)
        val res = request("POST", "$serverUrl/api/mobile/impersonate", payload.toString(), token)
        if (res.error != null) return null to res.error
        if (res.statusCode != 200) {
            return null to (parseErrorMessage(res.body) ?: "Impersonation failed (HTTP ${res.statusCode})")
        }
        val j = JSONObject(res.body)
        return (j.getString("token") to parseUser(j.getJSONObject("user"))) to null
    }

    fun stopImpersonation(
        serverUrl: String,
        token: String
    ): Pair<Pair<String, UserInfo>?, String?> {
        val res = request("POST", "$serverUrl/api/mobile/stop_impersonate", "{}", token)
        if (res.error != null) return null to res.error
        if (res.statusCode != 200) {
            return null to (parseErrorMessage(res.body) ?: "Could not exit impersonation (HTTP ${res.statusCode})")
        }
        val j = JSONObject(res.body)
        return (j.getString("token") to parseUser(j.getJSONObject("user"))) to null
    }

    private fun parseUser(u: JSONObject): UserInfo = UserInfo(
        userId = u.getInt("user_id"),
        username = u.getString("username"),
        displayName = u.getString("display_name"),
        role = u.getString("role"),
        impersonatedByUsername = u.optString("impersonated_by_username").takeIf { it.isNotBlank() },
        impersonatedByDisplayName = u.optString("impersonated_by_display_name").takeIf { it.isNotBlank() }
    )

    fun logout(serverUrl: String, token: String) {
        request("POST", "$serverUrl/api/mobile/logout", "{}", token)
    }

    fun fetchBootstrap(serverUrl: String, token: String): ApiResult =
        request("GET", "$serverUrl/api/mobile/bootstrap", null, token)

    fun syncBatch(
        serverUrl: String,
        token: String,
        snapshotKey: String?,
        items: List<OutboxItem>
    ): ApiResult {
        val arr = JSONArray()
        for (it in items) {
            arr.put(
                JSONObject()
                    .put("client_uuid", it.clientUuid)
                    .put("entity_type", it.entityType)
                    .put("payload", JSONObject(it.payloadJson))
            )
        }
        val body = JSONObject().put("items", arr)
        if (!snapshotKey.isNullOrBlank()) body.put("snapshot_key", snapshotKey)
        return request("POST", "$serverUrl/api/mobile/sync", body.toString(), token)
    }

    private fun parseErrorMessage(body: String): String? =
        try {
            JSONObject(body).optString("error").takeIf { it.isNotBlank() }
        } catch (_: Exception) {
            null
        }

    private fun request(
        method: String,
        fullUrl: String,
        jsonBody: String?,
        token: String?
    ): ApiResult {
        var conn: HttpURLConnection? = null
        return try {
            conn = (URL(fullUrl).openConnection() as HttpURLConnection).apply {
                requestMethod = method
                connectTimeout = 6000
                readTimeout = 15000
                setRequestProperty("Accept", "application/json")
                setRequestProperty("Accept-Encoding", "gzip")
                if (!token.isNullOrBlank()) {
                    setRequestProperty("Authorization", "Bearer $token")
                }
                if (jsonBody != null) {
                    doOutput = true
                    setRequestProperty("Content-Type", "application/json; charset=utf-8")
                    OutputStreamWriter(outputStream, Charsets.UTF_8).use { it.write(jsonBody) }
                }
            }
            val code = conn.responseCode
            val rawStream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = if (rawStream == null) "" else {
                val stream = if ("gzip".equals(conn.contentEncoding, ignoreCase = true)) {
                    GZIPInputStream(rawStream)
                } else {
                    rawStream
                }
                BufferedReader(InputStreamReader(stream, Charsets.UTF_8)).use { it.readText() }
            }
            ApiResult(code, text, null)
        } catch (e: Exception) {
            ApiResult(0, "", e.message ?: "Network error")
        } finally {
            conn?.disconnect()
        }
    }
}
