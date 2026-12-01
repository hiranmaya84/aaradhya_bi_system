package com.aaradhya.fieldcompanion.data

import android.content.Context
import com.aaradhya.fieldcompanion.model.UserInfo
import org.json.JSONObject

class PrefsStore(context: Context) {
    private val prefs = context.getSharedPreferences("aaradhya_field_prefs", Context.MODE_PRIVATE)

    var serverUrl: String
        get() = prefs.getString("server_url", "http://192.168.1.3:8501") ?: "http://192.168.1.3:8501"
        set(value) {
            prefs.edit().putString("server_url", value.trim().trimEnd('/')).apply()
        }

    var token: String?
        get() = prefs.getString("token", null)
        set(value) {
            prefs.edit().putString("token", value).apply()
        }

    var user: UserInfo?
        get() {
            val raw = prefs.getString("user_json", null) ?: return null
            return try {
                val j = JSONObject(raw)
                UserInfo(
                    userId = j.optInt("user_id"),
                    username = j.optString("username"),
                    displayName = j.optString("display_name"),
                    role = j.optString("role"),
                    impersonatedByUsername = j.optString("impersonated_by_username").takeIf { it.isNotBlank() },
                    impersonatedByDisplayName = j.optString("impersonated_by_display_name").takeIf { it.isNotBlank() }
                )
            } catch (_: Exception) {
                null
            }
        }
        set(value) {
            if (value == null) {
                prefs.edit().remove("user_json").apply()
            } else {
                val j = JSONObject()
                    .put("user_id", value.userId)
                    .put("username", value.username)
                    .put("display_name", value.displayName)
                    .put("role", value.role)
                if (!value.impersonatedByUsername.isNullOrBlank()) {
                    j.put("impersonated_by_username", value.impersonatedByUsername)
                }
                if (!value.impersonatedByDisplayName.isNullOrBlank()) {
                    j.put("impersonated_by_display_name", value.impersonatedByDisplayName)
                }
                prefs.edit().putString("user_json", j.toString()).apply()
            }
        }

    fun clearSession() {
        prefs.edit().remove("token").remove("user_json").apply()
    }
}
