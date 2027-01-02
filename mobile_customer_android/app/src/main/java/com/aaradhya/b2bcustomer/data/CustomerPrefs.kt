package com.aaradhya.b2bcustomer.data

import android.content.Context
import com.aaradhya.b2bcustomer.model.CustomerProfile
import com.aaradhya.b2bcustomer.ui.theme.BrandThemeVariant
import org.json.JSONObject

class CustomerPrefs(context: Context) {
    private val prefs = context.getSharedPreferences("aaradhya_customer_prefs", Context.MODE_PRIVATE)

    var serverUrl: String
        get() = prefs.getString("server_url", "https://129.203.100.134.sslip.io") ?: "https://129.203.100.134.sslip.io"
        set(value) = prefs.edit().putString("server_url", value.trim().trimEnd('/')).apply()

    var token: String
        get() = prefs.getString("token", "") ?: ""
        set(value) = prefs.edit().putString("token", value).apply()

    var isDemoMode: Boolean
        get() = prefs.getBoolean("demo_mode", false)
        set(value) = prefs.edit().putBoolean("demo_mode", value).apply()

    var darkMode: Boolean
        get() = prefs.getBoolean("dark_mode", false)
        set(value) = prefs.edit().putBoolean("dark_mode", value).apply()

    var themeVariant: BrandThemeVariant
        get() = runCatching {
            BrandThemeVariant.valueOf(prefs.getString("theme_variant", BrandThemeVariant.TEAL_GOLD.name)!!)
        }.getOrDefault(BrandThemeVariant.TEAL_GOLD)
        set(value) = prefs.edit().putString("theme_variant", value.name).apply()

    fun saveCustomer(c: CustomerProfile) {
        val obj = JSONObject().apply {
            put("customer_code", c.customerCode)
            put("customer_name", c.customerName)
            put("area", c.area)
            put("phone", c.phone)
            put("credit_limit", c.creditLimit)
        }
        prefs.edit().putString("customer_json", obj.toString()).apply()
    }

    fun loadCustomer(): CustomerProfile? {
        val raw = prefs.getString("customer_json", null) ?: return null
        return runCatching {
            val o = JSONObject(raw)
            CustomerProfile(
                customerCode = o.optString("customer_code", ""),
                customerName = o.optString("customer_name", ""),
                area = o.optString("area", "Padampur"),
                phone = o.optString("phone", ""),
                creditLimit = o.optDouble("credit_limit", 250000.0)
            )
        }.getOrNull()
    }

    fun clearSession() {
        prefs.edit()
            .remove("token")
            .remove("customer_json")
            .putBoolean("demo_mode", false)
            .apply()
    }
}
