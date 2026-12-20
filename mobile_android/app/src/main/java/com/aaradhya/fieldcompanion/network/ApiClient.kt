package com.aaradhya.fieldcompanion.network

import com.aaradhya.fieldcompanion.model.OutboxItem
import com.aaradhya.fieldcompanion.model.UserInfo
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedReader
import java.io.ByteArrayOutputStream
import java.io.InputStreamReader
import java.io.OutputStreamWriter
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.HttpURLConnection
import java.net.Inet4Address
import java.net.InetAddress
import java.net.NetworkInterface
import java.net.URI
import java.net.URLEncoder
import java.net.URL
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference
import java.util.zip.GZIPInputStream

data class ApiResult(
    val statusCode: Int,
    val body: String,
    val error: String? = null,
    val etag: String? = null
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

    fun ping(serverUrl: String, timeoutMs: Int = 1500): Boolean {
        val clean = serverUrl.trim().trimEnd('/')
        var conn: HttpURLConnection? = null
        return try {
            conn = (URL("$clean/api/mobile/ping").openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
                setRequestProperty("Accept", "application/json")
            }
            if (conn.responseCode != 200) return false
            val body = BufferedReader(InputStreamReader(conn.inputStream, Charsets.UTF_8)).use { it.readText() }
            body.contains("aaradhya_bi")
        } catch (_: Exception) {
            false
        } finally {
            conn?.disconnect()
        }
    }

    fun resolveReachableServerUrl(configuredUrl: String): String? {
        val clean = configuredUrl.trim().trimEnd('/')
        val uri = try {
            URI(clean)
        } catch (_: Exception) {
            null
        }
        val scheme = uri?.scheme?.takeIf { it.isNotBlank() } ?: "http"
        val host = uri?.host ?: ""
        val port = if (uri != null && uri.port > 0) uri.port else 8501

        // 1. Resolve .local directly over UDP mDNS multicast (bypasses Android system DNS failures)
        if (host.endsWith(".local", ignoreCase = true)) {
            val mdnsIp = resolveMdnsIpv4(host)
            if (mdnsIp != null) {
                val cand = "$scheme://$mdnsIp:$port"
                if (ping(cand, 1500)) return cand
            }
        } else if (clean.startsWith("http")) {
            // 2. Direct ping on explicit IP / Tailscale / non-.local URL
            if (ping(clean, 1500)) return clean
        }

        // 3. Direct ping on configured URL even if host ended in .local (in case Android system mDNS works)
        if (clean.startsWith("http") && host.endsWith(".local", ignoreCase = true) && ping(clean, 1200)) {
            return clean
        }

        // 4. UDP LAN broadcast discovery on port 8502
        discoverViaUdpBroadcast(defaultPort = port)?.let { return it }

        // 5. Parallel /24 Wi-Fi subnet /api/mobile/ping probe (handles AP/multicast isolation)
        return discoverViaSubnetScan(port = port)
    }

    private fun resolveMdnsIpv4(hostname: String, timeoutMs: Int = 1200): String? {
        val cleanHost = hostname.trim().trimEnd('.').lowercase()
        if (!cleanHost.endsWith(".local")) return null
        val qBytes = buildMdnsQuery(cleanHost)
        val sock = DatagramSocket()
        return try {
            sock.soTimeout = timeoutMs
            val group = InetAddress.getByName("224.0.0.251")
            sock.send(DatagramPacket(qBytes, qBytes.size, group, 5353))
            val buf = ByteArray(1500)
            val deadline = System.currentTimeMillis() + timeoutMs
            while (System.currentTimeMillis() < deadline) {
                val pkt = DatagramPacket(buf, buf.size)
                sock.receive(pkt)
                val ip = parseMdnsIpv4Answer(buf, pkt.length, cleanHost)
                if (ip != null) return ip
            }
            null
        } catch (_: Exception) {
            null
        } finally {
            sock.close()
        }
    }

    private fun buildMdnsQuery(hostname: String): ByteArray {
        val out = ByteArrayOutputStream()
        // Header: ID=0, Flags=0, QDCOUNT=1, ANCOUNT=0, NSCOUNT=0, ARCOUNT=0
        out.write(byteArrayOf(0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0))
        for (label in hostname.split('.')) {
            val bytes = label.toByteArray(Charsets.UTF_8)
            out.write(bytes.size)
            out.write(bytes)
        }
        out.write(0)
        // QTYPE = A (1), QCLASS = IN (1)
        out.write(byteArrayOf(0, 1, 0, 1))
        return out.toByteArray()
    }

    private fun skipDnsName(pkt: ByteArray, len: Int, startPos: Int): Int {
        var pos = startPos
        var jumped = false
        var endPos = startPos
        var steps = 0
        while (pos < len && steps < 64) {
            steps++
            val b = pkt[pos].toInt() and 0xFF
            if (b == 0) {
                if (!jumped) endPos = pos + 1
                return endPos
            }
            if ((b and 0xC0) == 0xC0) {
                if (pos + 1 >= len) return len
                if (!jumped) endPos = pos + 2
                val offset = ((b and 0x3F) shl 8) or (pkt[pos + 1].toInt() and 0xFF)
                pos = offset
                jumped = true
            } else {
                pos += 1 + b
                if (!jumped) endPos = pos
            }
        }
        return if (jumped) endPos else pos
    }

    private fun parseMdnsIpv4Answer(pkt: ByteArray, len: Int, targetHost: String): String? {
        if (len < 12) return null
        val qdCount = ((pkt[4].toInt() and 0xFF) shl 8) or (pkt[5].toInt() and 0xFF)
        val anCount = ((pkt[6].toInt() and 0xFF) shl 8) or (pkt[7].toInt() and 0xFF)
        val nsCount = ((pkt[8].toInt() and 0xFF) shl 8) or (pkt[9].toInt() and 0xFF)
        val arCount = ((pkt[10].toInt() and 0xFF) shl 8) or (pkt[11].toInt() and 0xFF)
        var pos = 12
        repeat(qdCount) {
            pos = skipDnsName(pkt, len, pos) + 4
            if (pos > len) return null
        }
        val totalRr = anCount + nsCount + arCount
        repeat(totalRr) {
            if (pos >= len) return null
            pos = skipDnsName(pkt, len, pos)
            if (pos + 10 > len) return null
            val rType = ((pkt[pos].toInt() and 0xFF) shl 8) or (pkt[pos + 1].toInt() and 0xFF)
            val rdLen = ((pkt[pos + 8].toInt() and 0xFF) shl 8) or (pkt[pos + 9].toInt() and 0xFF)
            pos += 10
            if (pos + rdLen > len) return null
            if (rType == 1 && rdLen == 4) {
                val a = pkt[pos].toInt() and 0xFF
                val b = pkt[pos + 1].toInt() and 0xFF
                val c = pkt[pos + 2].toInt() and 0xFF
                val d = pkt[pos + 3].toInt() and 0xFF
                if (a != 127 && a != 0) return "$a.$b.$c.$d"
            }
            pos += rdLen
        }
        return null
    }

    private fun discoverViaUdpBroadcast(defaultPort: Int = 8501, timeoutMs: Int = 900): String? {
        val sock = DatagramSocket()
        return try {
            sock.broadcast = true
            sock.soTimeout = timeoutMs
            val req = "AARADHYA_BI_DISCOVER".toByteArray(Charsets.UTF_8)
            val targets = linkedSetOf<InetAddress>(InetAddress.getByName("255.255.255.255"))
            val ifaces = NetworkInterface.getNetworkInterfaces()
            while (ifaces != null && ifaces.hasMoreElements()) {
                val iface = ifaces.nextElement()
                if (!iface.isUp || iface.isLoopback) continue
                for (ia in iface.interfaceAddresses) {
                    ia.broadcast?.let { targets.add(it) }
                }
            }
            for (t in targets) {
                try {
                    sock.send(DatagramPacket(req, req.size, t, 8502))
                } catch (_: Exception) {
                }
            }
            val buf = ByteArray(2048)
            val pkt = DatagramPacket(buf, buf.size)
            sock.receive(pkt)
            val raw = String(pkt.data, 0, pkt.length, Charsets.UTF_8)
            val j = JSONObject(raw)
            if (j.optString("service") != "aaradhya_bi") return null
            val port = j.optInt("port", defaultPort)
            val candidates = mutableListOf<String>()
            pkt.address?.hostAddress?.takeIf { !it.isNullOrBlank() }?.let { candidates.add(it) }
            val ips = j.optJSONArray("ips")
            if (ips != null) {
                for (i in 0 until ips.length()) {
                    val ip = ips.optString(i)
                    if (ip.isNotBlank() && ip !in candidates) candidates.add(ip)
                }
            }
            for (ip in candidates) {
                val url = "http://$ip:$port"
                if (ping(url, 1200)) return url
            }
            null
        } catch (_: Exception) {
            null
        } finally {
            sock.close()
        }
    }

    private fun discoverViaSubnetScan(port: Int = 8501): String? {
        val prefixes = linkedSetOf<String>()
        try {
            val ifaces = NetworkInterface.getNetworkInterfaces()
            while (ifaces != null && ifaces.hasMoreElements()) {
                val iface = ifaces.nextElement()
                if (!iface.isUp || iface.isLoopback) continue
                for (ia in iface.interfaceAddresses) {
                    val addr = ia.address
                    if (addr is Inet4Address && !addr.isLoopbackAddress) {
                        val ip = addr.hostAddress ?: continue
                        if (!ip.startsWith("127.") && !ip.startsWith("169.254.")) {
                            val parts = ip.split('.')
                            if (parts.size == 4) {
                                prefixes.add("${parts[0]}.${parts[1]}.${parts[2]}")
                            }
                        }
                    }
                }
            }
        } catch (_: Exception) {
        }
        if (prefixes.isEmpty()) return null

        val found = AtomicReference<String?>(null)
        val pool = Executors.newFixedThreadPool(32)
        val prefix = prefixes.first()
        val latch = CountDownLatch(254)
        for (hostOctet in 1..254) {
            pool.execute {
                try {
                    if (found.get() == null) {
                        val cand = "http://$prefix.$hostOctet:$port"
                        if (ping(cand, 400)) {
                            found.compareAndSet(null, cand)
                        }
                    }
                } finally {
                    latch.countDown()
                }
            }
        }
        try {
            latch.await(3200, TimeUnit.MILLISECONDS)
        } catch (_: InterruptedException) {
        } finally {
            pool.shutdownNow()
        }
        return found.get()
    }

    fun logout(serverUrl: String, token: String): ApiResult =
        request("POST", "$serverUrl/api/mobile/logout", "{}", token)

    fun requestPasswordReset(serverUrl: String, username: String, note: String): Pair<Boolean, String> {
        val payload = JSONObject()
            .put("username", username)
            .put("note", note)
        val res = request("POST", "$serverUrl/api/mobile/forgot_password/request", payload.toString(), null)
        if (res.error != null) return false to res.error
        if (res.statusCode != 200) {
            return false to (parseErrorMessage(res.body) ?: "Reset request failed (HTTP ${res.statusCode})")
        }
        val msg = try {
            JSONObject(res.body).optString("message", "Reset request submitted.")
        } catch (_: Exception) {
            "Reset request submitted."
        }
        return true to msg
    }

    fun redeemPasswordReset(
        serverUrl: String,
        username: String,
        resetCode: String,
        newPassword: String,
        confirmPassword: String
    ): Pair<Boolean, String> {
        val payload = JSONObject()
            .put("username", username)
            .put("reset_code", resetCode)
            .put("new_password", newPassword)
            .put("password_confirmation", confirmPassword)
        val res = request("POST", "$serverUrl/api/mobile/forgot_password/redeem", payload.toString(), null)
        if (res.error != null) return false to res.error
        if (res.statusCode != 200) {
            return false to (parseErrorMessage(res.body) ?: "Password reset failed (HTTP ${res.statusCode})")
        }
        val msg = try {
            JSONObject(res.body).optString("message", "Password updated.")
        } catch (_: Exception) {
            "Password updated."
        }
        return true to msg
    }

    fun fetchBootstrap(serverUrl: String, token: String, ifNoneMatch: String? = null): ApiResult =
        request("GET", "$serverUrl/api/mobile/bootstrap", null, token, ifNoneMatch)

    fun fetchProductPhoto(serverUrl: String, token: String, productCode: String): ByteArray? {
        val enc = URLEncoder.encode(productCode.trim().uppercase(), "UTF-8")
        val fullUrl = "$serverUrl/api/mobile/product-photo/$enc"
        if (!isAllowedEndpointUrl(fullUrl)) return null
        var conn: HttpURLConnection? = null
        return try {
            conn = (URL(fullUrl).openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 10000
                readTimeout = 25000
                setRequestProperty("Authorization", "Bearer $token")
            }
            if (conn.responseCode == 200) {
                conn.inputStream.use { it.readBytes() }
            } else {
                null
            }
        } catch (_: Exception) {
            null
        } finally {
            conn?.disconnect()
        }
    }

    fun uploadProductPhoto(
        serverUrl: String,
        token: String,
        productCode: String,
        productName: String,
        mimeType: String,
        imageBytes: ByteArray
    ): Pair<Boolean, String?> {
        val enc = URLEncoder.encode(productCode.trim().uppercase(), "UTF-8")
        val fullUrl = "$serverUrl/api/mobile/product-photo/$enc"
        if (!isAllowedEndpointUrl(fullUrl)) return false to "HTTPS required."
        var conn: HttpURLConnection? = null
        return try {
            conn = (URL(fullUrl).openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                connectTimeout = 12000
                readTimeout = 45000
                doOutput = true
                setRequestProperty("Authorization", "Bearer $token")
                setRequestProperty("Content-Type", mimeType.ifBlank { "image/jpeg" })
                setRequestProperty("X-Product-Name", productName)
                setRequestProperty("X-Filename", "${productCode.trim().uppercase()}.jpg")
                outputStream.use { it.write(imageBytes) }
            }
            val code = conn.responseCode
            val body = (if (code in 200..299) conn.inputStream else conn.errorStream)
                ?.bufferedReader()?.readText() ?: ""
            if (code in 200..299) {
                true to null
            } else {
                val msg = try { JSONObject(body).optString("error", "HTTP $code") } catch (_: Exception) { "HTTP $code" }
                false to msg
            }
        } catch (e: Exception) {
            false to (e.message ?: "Upload failed")
        } finally {
            conn?.disconnect()
        }
    }

    fun deleteProductPhoto(serverUrl: String, token: String, productCode: String): Pair<Boolean, String?> {
        val enc = URLEncoder.encode(productCode.trim().uppercase(), "UTF-8")
        val fullUrl = "$serverUrl/api/mobile/product-photo/$enc"
        if (!isAllowedEndpointUrl(fullUrl)) return false to "HTTPS required."
        var conn: HttpURLConnection? = null
        return try {
            conn = (URL(fullUrl).openConnection() as HttpURLConnection).apply {
                requestMethod = "DELETE"
                connectTimeout = 12000
                readTimeout = 25000
                setRequestProperty("Authorization", "Bearer $token")
            }
            val code = conn.responseCode
            if (code in 200..299) true to null else false to "HTTP $code"
        } catch (e: Exception) {
            false to (e.message ?: "Delete failed")
        } finally {
            conn?.disconnect()
        }
    }

    fun uploadProductPhotoFromUrl(
        serverUrl: String,
        token: String,
        productCode: String,
        productName: String,
        imageUrl: String
    ): Pair<Boolean, String?> {
        val enc = URLEncoder.encode(productCode.trim().uppercase(), "UTF-8")
        val body = JSONObject()
            .put("product_name", productName)
            .put("image_url", imageUrl.trim())
            .toString()
        val res = request("POST", "$serverUrl/api/mobile/product-photo/$enc", body, token, null)
        return if (res.statusCode in 200..299) true to null else false to (res.error ?: "HTTP ${res.statusCode}")
    }

    fun searchProductImagesOnline(serverUrl: String, token: String, query: String): List<String> {
        val enc = URLEncoder.encode(query.trim(), "UTF-8")
        val res = request("GET", "$serverUrl/api/mobile/search-product-images?q=$enc", null, token, null)
        if (res.statusCode !in 200..299) return emptyList()
        return try {
            val arr = JSONObject(res.body).optJSONArray("urls") ?: return emptyList()
            List(arr.length()) { idx -> arr.optString(idx) }.filter { it.startsWith("http") }
        } catch (_: Exception) {
            emptyList()
        }
    }

    fun fetchPartyLedger(serverUrl: String, token: String, accountCode: String): ApiResult {
        val enc = URLEncoder.encode(accountCode, "UTF-8")
        return request("GET", "$serverUrl/api/mobile/ledger/$enc", null, token, null)
    }

    fun downloadMrExcelReport(serverUrl: String, token: String, month: String? = null): Pair<ByteArray?, String?> {
        val q = if (!month.isNullOrBlank() && month != "ALL") "?month=${URLEncoder.encode(month, "UTF-8")}" else ""
        val fullUrl = "$serverUrl/api/mobile/mr-report.xlsx$q"
        if (!isAllowedEndpointUrl(fullUrl)) {
            return null to "HTTPS is required for public endpoints."
        }
        var conn: HttpURLConnection? = null
        return try {
            conn = (URL(fullUrl).openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 12000
                readTimeout = 60000
                setRequestProperty("Authorization", "Bearer $token")
            }
            val code = conn.responseCode
            if (code in 200..299) {
                conn.inputStream.use { it.readBytes() } to null
            } else {
                val err = try { conn.errorStream?.bufferedReader()?.readText() } catch (_: Exception) { null }
                null to (err ?: "HTTP $code")
            }
        } catch (e: Exception) {
            null to (e.message ?: "Download failed")
        } finally {
            conn?.disconnect()
        }
    }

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

    fun parseErrorMessage(body: String): String? =
        try {
            JSONObject(body).optString("error").takeIf { it.isNotBlank() }
        } catch (_: Exception) {
            null
        }

    private fun isAllowedEndpointUrl(fullUrl: String): Boolean {
        val uri = try {
            URI(fullUrl)
        } catch (_: Exception) {
            return false
        }
        val scheme = uri.scheme?.lowercase() ?: return false
        if (scheme == "https") return true
        if (scheme != "http") return false
        val host = uri.host?.lowercase()?.trimEnd('.') ?: return false
        if (host == "localhost" || host == "127.0.0.1" || host.endsWith(".local")) return true
        val parts = host.split('.')
        if (parts.size != 4) return false
        val o0 = parts[0].toIntOrNull() ?: return false
        val o1 = parts[1].toIntOrNull() ?: return false
        val o2 = parts[2].toIntOrNull() ?: return false
        val o3 = parts[3].toIntOrNull() ?: return false
        if (o0 !in 0..255 || o1 !in 0..255 || o2 !in 0..255 || o3 !in 0..255) return false
        // RFC1918 LAN + Tailscale CGNAT (100.64.0.0/10)
        return o0 == 10 ||
            (o0 == 192 && o1 == 168) ||
            (o0 == 172 && o1 in 16..31) ||
            (o0 == 100 && o1 in 64..127)
    }

    private fun request(
        method: String,
        fullUrl: String,
        jsonBody: String?,
        token: String?,
        ifNoneMatch: String? = null
    ): ApiResult {
        if (!isAllowedEndpointUrl(fullUrl)) {
            return ApiResult(0, "", "HTTPS is required for public endpoints; HTTP is restricted to LAN/Tailscale.")
        }
        var conn: HttpURLConnection? = null
        return try {
            conn = (URL(fullUrl).openConnection() as HttpURLConnection).apply {
                requestMethod = method
                connectTimeout = 12000
                readTimeout = 60000
                setRequestProperty("Accept", "application/json")
                setRequestProperty("Accept-Encoding", "gzip")
                if (!token.isNullOrBlank()) {
                    setRequestProperty("Authorization", "Bearer $token")
                }
                if (!ifNoneMatch.isNullOrBlank()) {
                    setRequestProperty("If-None-Match", ifNoneMatch)
                }
                if (jsonBody != null) {
                    doOutput = true
                    setRequestProperty("Content-Type", "application/json; charset=utf-8")
                    OutputStreamWriter(outputStream, Charsets.UTF_8).use { it.write(jsonBody) }
                }
            }
            val code = conn.responseCode
            val etag = conn.getHeaderField("ETag")
            if (code == 304) {
                return ApiResult(304, "", null, etag)
            }
            val rawStream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = if (rawStream == null) "" else {
                val stream = if ("gzip".equals(conn.contentEncoding, ignoreCase = true)) {
                    GZIPInputStream(rawStream)
                } else {
                    rawStream
                }
                BufferedReader(InputStreamReader(stream, Charsets.UTF_8)).use { it.readText() }
            }
            ApiResult(code, text, null, etag)
        } catch (e: Exception) {
            ApiResult(0, "", e.message ?: "Network error")
        } finally {
            conn?.disconnect()
        }
    }

    fun fetchMessagingOverview(serverUrl: String, token: String): ApiResult =
        request("GET", "$serverUrl/api/mobile/messaging/overview", null, token)

    fun fetchMessagingAudience(serverUrl: String, token: String, payloadJson: String): ApiResult =
        request("POST", "$serverUrl/api/mobile/messaging/audience", payloadJson, token)

    fun dispatchMessagingBatch(serverUrl: String, token: String, payloadJson: String): ApiResult =
        request("POST", "$serverUrl/api/mobile/messaging/dispatch", payloadJson, token)

    fun updateCustomerWhatsappPhone(serverUrl: String, token: String, customerCode: String, phone: String): ApiResult {
        val body = JSONObject()
            .put("customer_code", customerCode)
            .put("whatsapp_number", phone)
            .toString()
        return request("POST", "$serverUrl/api/mobile/messaging/customer-phone", body, token)
    }

    fun upsertMessagingRule(serverUrl: String, token: String, payloadJson: String): ApiResult =
        request("POST", "$serverUrl/api/mobile/messaging/rules/upsert", payloadJson, token)

    fun runMessagingRuleNow(serverUrl: String, token: String, ruleId: Int): ApiResult =
        request("POST", "$serverUrl/api/mobile/messaging/rules/$ruleId/run", "{}", token)

    fun upsertMessagingTemplate(serverUrl: String, token: String, payloadJson: String): ApiResult =
        request("POST", "$serverUrl/api/mobile/messaging/templates/upsert", payloadJson, token)

    fun toggleMessagingGateway(serverUrl: String, token: String, enabled: Boolean? = null, mode: String? = null): ApiResult {
        val obj = JSONObject()
        if (enabled != null) obj.put("webhook_enabled", enabled)
        if (!mode.isNullOrBlank()) obj.put("gateway_mode", mode)
        return request("POST", "$serverUrl/api/mobile/messaging/gateway/toggle", obj.toString(), token)
    }

    fun fetchWahaStatus(serverUrl: String, token: String): ApiResult =
        request("GET", "$serverUrl/api/mobile/messaging/waha/status", null, token)

    fun fetchWahaQr(serverUrl: String, token: String): ApiResult =
        request("POST", "$serverUrl/api/mobile/messaging/waha/qr", "{}", token)

    fun logoutWaha(serverUrl: String, token: String): ApiResult =
        request("POST", "$serverUrl/api/mobile/messaging/waha/logout", "{}", token)
}
