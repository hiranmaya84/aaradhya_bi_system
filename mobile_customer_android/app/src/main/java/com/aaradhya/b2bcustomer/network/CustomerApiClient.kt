package com.aaradhya.b2bcustomer.network

import com.aaradhya.b2bcustomer.model.CatalogProduct
import com.aaradhya.b2bcustomer.model.CustomerKpis
import com.aaradhya.b2bcustomer.model.CustomerLedgerSummary
import com.aaradhya.b2bcustomer.model.CustomerOrder
import com.aaradhya.b2bcustomer.model.CustomerProfile
import com.aaradhya.b2bcustomer.model.OpenBill
import com.aaradhya.b2bcustomer.model.OrderStep
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URL

data class LoginResult(val token: String, val customer: CustomerProfile)
data class DashboardResult(
    val kpis: CustomerKpis,
    val hotScheme: CatalogProduct?,
    val frequentlyOrdered: List<CatalogProduct>
)

object CustomerApiClient {
    private fun request(
        baseUrl: String,
        path: String,
        method: String = "GET",
        token: String = "",
        body: JSONObject? = null
    ): JSONObject {
        val url = URL("${baseUrl.trimEnd('/')}$path")
        val conn = (url.openConnection() as HttpURLConnection).apply {
            requestMethod = method
            connectTimeout = 12000
            readTimeout = 20000
            setRequestProperty("Accept", "application/json")
            if (token.isNotBlank()) {
                setRequestProperty("Authorization", "Bearer $token")
            }
            if (body != null) {
                doOutput = true
                setRequestProperty("Content-Type", "application/json; charset=UTF-8")
            }
        }
        try {
            if (body != null) {
                OutputStreamWriter(conn.outputStream, Charsets.UTF_8).use {
                    it.write(body.toString())
                }
            }
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.let {
                BufferedReader(InputStreamReader(it, Charsets.UTF_8)).use { r -> r.readText() }
            } ?: "{}"
            val json = runCatching { JSONObject(text) }.getOrDefault(JSONObject())
            if (code !in 200..299) {
                throw IllegalStateException(json.optString("error", "Request failed ($code)"))
            }
            return json
        } finally {
            conn.disconnect()
        }
    }

    private fun parseProduct(o: JSONObject): CatalogProduct = CatalogProduct(
        productCode = o.optString("product_code", ""),
        productName = o.optString("product_name", ""),
        company = o.optString("company", "Aaradhya Pharma"),
        category = o.optString("category", "Tablets"),
        composition = o.optString("composition", ""),
        packing = o.optString("packing", "Strip"),
        mrp = o.optDouble("mrp", 0.0),
        ptr = o.optDouble("ptr", 0.0),
        gstPct = o.optDouble("gst_pct", 12.0),
        stockStatus = o.optString("stock_status", "In Stock"),
        schemeBuy = o.optInt("scheme_buy", 0),
        schemeFree = o.optInt("scheme_free", 0),
        schemeLabel = o.optString("scheme_label", "")
    )

    private fun parseOrder(o: JSONObject): CustomerOrder {
        val stepsArr = o.optJSONArray("steps") ?: JSONArray()
        val steps = (0 until stepsArr.length()).map { idx ->
            val s = stepsArr.getJSONObject(idx)
            OrderStep(
                label = s.optString("label", ""),
                time = s.optString("time", ""),
                done = s.optBoolean("done", false)
            )
        }
        return CustomerOrder(
            id = o.optString("id", ""),
            date = o.optString("date", ""),
            itemsCount = o.optInt("items_count", 0),
            amount = o.optDouble("amount", 0.0),
            status = o.optString("status", "Pending"),
            payment = o.optString("payment", "Credit"),
            delivery = o.optString("delivery", "Standard"),
            steps = steps
        )
    }

    suspend fun login(baseUrl: String, identifier: String, passcode: String): LoginResult =
        withContext(Dispatchers.IO) {
            val payload = JSONObject().apply {
                put("identifier", identifier)
                put("passcode", passcode)
            }
            val res = request(baseUrl, "/api/customer/login", method = "POST", body = payload)
            val c = res.getJSONObject("customer")
            LoginResult(
                token = res.getString("token"),
                customer = CustomerProfile(
                    customerCode = c.optString("customer_code", ""),
                    customerName = c.optString("customer_name", ""),
                    area = c.optString("area", "Padampur"),
                    phone = c.optString("phone", ""),
                    creditLimit = c.optDouble("credit_limit", 250000.0)
                )
            )
        }

    suspend fun fetchDashboard(baseUrl: String, token: String): DashboardResult =
        withContext(Dispatchers.IO) {
            val res = request(baseUrl, "/api/customer/dashboard", token = token)
            val k = res.optJSONObject("kpis") ?: JSONObject()
            val hotObj = res.optJSONObject("hot_scheme")
            val freqArr = res.optJSONArray("frequently_ordered") ?: JSONArray()
            val freq = (0 until freqArr.length()).map { parseProduct(freqArr.getJSONObject(it)) }
            DashboardResult(
                kpis = CustomerKpis(
                    outstanding = k.optDouble("outstanding", 0.0),
                    overdue = k.optDouble("overdue", 0.0),
                    activeOrders = k.optInt("active_orders", 0),
                    creditLimit = k.optDouble("credit_limit", 250000.0)
                ),
                hotScheme = hotObj?.let { parseProduct(it) },
                frequentlyOrdered = freq
            )
        }

    suspend fun fetchCatalog(
        baseUrl: String,
        token: String,
        query: String = "",
        category: String = "All"
    ): List<CatalogProduct> = withContext(Dispatchers.IO) {
        val encQ = java.net.URLEncoder.encode(query, "UTF-8")
        val encC = java.net.URLEncoder.encode(category, "UTF-8")
        val res = request(baseUrl, "/api/customer/catalog?q=$encQ&category=$encC&limit=120", token = token)
        val arr = res.optJSONArray("items") ?: JSONArray()
        (0 until arr.length()).map { parseProduct(arr.getJSONObject(it)) }
    }

    suspend fun fetchOrders(baseUrl: String, token: String): List<CustomerOrder> =
        withContext(Dispatchers.IO) {
            val res = request(baseUrl, "/api/customer/orders", token = token)
            val arr = res.optJSONArray("orders") ?: JSONArray()
            (0 until arr.length()).map { parseOrder(arr.getJSONObject(it)) }
        }

    suspend fun placeOrder(
        baseUrl: String,
        token: String,
        deliveryMode: String,
        paymentMode: String,
        items: List<Pair<CatalogProduct, Int>>
    ): CustomerOrder = withContext(Dispatchers.IO) {
        val arr = JSONArray()
        items.forEach { (p, qty) ->
            arr.put(
                JSONObject().apply {
                    put("product_code", p.productCode)
                    put("product_name", p.productName)
                    put("qty", qty)
                    put("free_qty", p.calcFreeQty(qty))
                    put("ptr", p.ptr)
                    put("gst_pct", p.gstPct)
                }
            )
        }
        val body = JSONObject().apply {
            put("delivery_mode", deliveryMode)
            put("payment_mode", paymentMode)
            put("items", arr)
        }
        val res = request(baseUrl, "/api/customer/orders", method = "POST", token = token, body = body)
        parseOrder(res.getJSONObject("order"))
    }

    suspend fun fetchLedger(baseUrl: String, token: String): CustomerLedgerSummary =
        withContext(Dispatchers.IO) {
            val res = request(baseUrl, "/api/customer/ledger", token = token)
            val arr = res.optJSONArray("bills") ?: JSONArray()
            val bills = (0 until arr.length()).map {
                val b = arr.getJSONObject(it)
                OpenBill(
                    id = b.optString("id", ""),
                    date = b.optString("date", ""),
                    due = b.optString("due", ""),
                    amount = b.optDouble("amount", 0.0),
                    status = b.optString("status", "Pending")
                )
            }
            CustomerLedgerSummary(
                totalPayable = res.optDouble("total_payable", 0.0),
                overdueAmount = res.optDouble("overdue_amount", 0.0),
                bills = bills
            )
        }
}
