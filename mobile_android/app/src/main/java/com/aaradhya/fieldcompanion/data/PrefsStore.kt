package com.aaradhya.fieldcompanion.data

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import com.aaradhya.fieldcompanion.model.UserInfo
import org.json.JSONObject

class PrefsStore(context: Context) {
    private val prefs = context.getSharedPreferences("aaradhya_field_prefs", Context.MODE_PRIVATE)
    private val securePrefs: SharedPreferences = createSecurePrefs(context)

    init {
        // Migrate legacy plaintext token/user once into EncryptedSharedPreferences
        val legacyToken = prefs.getString("token", null)
        val legacyUser = prefs.getString("user_json", null)
        if (!legacyToken.isNullOrBlank() && securePrefs.getString("token", null).isNullOrBlank()) {
            securePrefs.edit().putString("token", legacyToken).apply()
            prefs.edit().remove("token").apply()
        }
        if (!legacyUser.isNullOrBlank() && securePrefs.getString("user_json", null).isNullOrBlank()) {
            securePrefs.edit().putString("user_json", legacyUser).apply()
            prefs.edit().remove("user_json").apply()
        }
    }

    private fun createSecurePrefs(context: Context): SharedPreferences = try {
        val masterKey = MasterKey.Builder(context.applicationContext)
            .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
            .build()
        EncryptedSharedPreferences.create(
            context.applicationContext,
            "aaradhya_field_secure_prefs",
            masterKey,
            EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
            EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM
        )
    } catch (_: Exception) {
        context.getSharedPreferences("aaradhya_field_secure_prefs_fallback", Context.MODE_PRIVATE)
    }

    var serverUrl: String
        get() = prefs.getString("server_url", "http://aaradhya-pharmaceuticals.local:8501")
            ?: "http://aaradhya-pharmaceuticals.local:8501"
        set(value) {
            prefs.edit().putString("server_url", value.trim().trimEnd('/')).apply()
        }

    var bootstrapEtag: String?
        get() = prefs.getString("bootstrap_etag", null)
        set(value) {
            if (value.isNullOrBlank()) {
                prefs.edit().remove("bootstrap_etag").apply()
            } else {
                prefs.edit().putString("bootstrap_etag", value.trim()).apply()
            }
        }

    var token: String?
        get() = securePrefs.getString("token", null)
        set(value) {
            securePrefs.edit().putString("token", value).apply()
        }

    var user: UserInfo?
        get() {
            val raw = securePrefs.getString("user_json", null) ?: return null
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
                securePrefs.edit().remove("user_json").apply()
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
                securePrefs.edit().putString("user_json", j.toString()).apply()
            }
        }

    var lastUsername: String?
        get() = prefs.getString("last_username", null)
        set(value) {
            if (value.isNullOrBlank()) {
                prefs.edit().remove("last_username").apply()
            } else {
                prefs.edit().putString("last_username", value.trim().lowercase()).apply()
            }
        }

    fun addPendingRevocation(tok: String) {
        val cur = securePrefs.getStringSet("pending_revocations", emptySet())?.toMutableSet() ?: mutableSetOf()
        cur.add(tok)
        securePrefs.edit().putStringSet("pending_revocations", cur).apply()
    }

    fun getPendingRevocations(): Set<String> =
        securePrefs.getStringSet("pending_revocations", emptySet())?.toSet() ?: emptySet()

    fun clearPendingRevocation(tok: String) {
        val cur = securePrefs.getStringSet("pending_revocations", emptySet())?.toMutableSet() ?: return
        if (cur.remove(tok)) {
            securePrefs.edit().putStringSet("pending_revocations", cur).apply()
        }
    }

    fun clearSession() {
        securePrefs.edit().remove("token").remove("user_json").apply()
        prefs.edit().remove("bootstrap_etag").apply()
    }
}
