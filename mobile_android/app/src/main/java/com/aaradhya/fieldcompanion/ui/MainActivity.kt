package com.aaradhya.fieldcompanion.ui

import android.annotation.SuppressLint
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.text.InputType
import android.view.View
import android.webkit.GeolocationPermissions
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.EditText
import android.widget.LinearLayout
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.fragment.app.Fragment
import com.aaradhya.fieldcompanion.R
import com.aaradhya.fieldcompanion.databinding.ActivityMainBinding
import com.aaradhya.fieldcompanion.sync.NetworkMonitor
import com.aaradhya.fieldcompanion.sync.SyncRepository
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.snackbar.Snackbar

class MainActivity : AppCompatActivity() {
    lateinit var repo: SyncRepository
        private set
    private lateinit var binding: ActivityMainBinding
    private lateinit var netMonitor: NetworkMonitor
    @Volatile
    private var online: Boolean = false
    private var pwaLoadedUrl: String? = null

    private val repoListener: () -> Unit = { updateChrome() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        repo = SyncRepository(applicationContext)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)

        // Apply Android 14/15 system bar & display cutout insets so header/bottom nav never overlap or clip
        ViewCompat.setOnApplyWindowInsetsListener(binding.appBar) { v, insets ->
            val topBars = insets.getInsets(
                WindowInsetsCompat.Type.statusBars() or WindowInsetsCompat.Type.displayCutout()
            )
            v.setPadding(topBars.left, topBars.top, topBars.right, 0)
            insets
        }
        ViewCompat.setOnApplyWindowInsetsListener(binding.bottomNav) { v, insets ->
            val navBars = insets.getInsets(WindowInsetsCompat.Type.navigationBars())
            v.setPadding(navBars.left, 0, navBars.right, navBars.bottom)
            insets
        }

        binding.etServerUrl.setText(repo.prefs.serverUrl)
        setupPwaWebView()
        binding.btnFindServer.setOnClickListener { findServerOnWifi() }
        binding.btnLogin.setOnClickListener { attemptLogin() }
        binding.btnForgotPassword.setOnClickListener { showForgotPasswordDialog() }
        binding.chipOutboxCount.setOnClickListener {
            binding.bottomNav.selectedItemId = R.id.nav_sync
        }
        binding.btnExitImpersonation.setOnClickListener {
            binding.btnExitImpersonation.isEnabled = false
            binding.btnExitImpersonation.text = "Exiting..."
            repo.stopImpersonation { ok, err ->
                binding.btnExitImpersonation.isEnabled = true
                binding.btnExitImpersonation.text = "Exit"
                updateChrome()
                val msg = if (ok) "Returned to Administrator session." else (err ?: "Could not exit impersonation.")
                Snackbar.make(binding.root, msg, Snackbar.LENGTH_SHORT).show()
            }
        }

        binding.bottomNav.setOnItemSelectedListener { item ->
            val frag: Fragment = when (item.itemId) {
                R.id.nav_chemists -> ChemistsFragment()
                R.id.nav_ledger -> LedgerFragment()
                R.id.nav_visit -> VisitFragment()
                R.id.nav_followups -> FollowupsFragment()
                R.id.nav_sync -> SyncKpiFragment()
                else -> ChemistsFragment()
            }
            supportFragmentManager.beginTransaction()
                .replace(R.id.fragment_container, frag)
                .commit()
            true
        }

        netMonitor = NetworkMonitor(this) { nowOnline ->
            val wasOffline = !online
            online = nowOnline
            runOnUiThread {
                updateChrome()
                if (wasOffline && nowOnline && repo.isSignedIn()) {
                    repo.syncNow()
                }
            }
        }
        online = netMonitor.isOnline()
        netMonitor.register()
        repo.addListener(repoListener)

        if (savedInstanceState == null && repo.isSignedIn()) {
            binding.bottomNav.selectedItemId = R.id.nav_visit
            if (online) repo.syncNow()
        } else if (savedInstanceState == null && online && !repo.isSignedIn()) {
            // Silently resolve live BI Server LAN IP when opening login screen
            repo.autoDiscoverServer(binding.etServerUrl.text?.toString() ?: "") { found ->
                if (!found.isNullOrBlank()) {
                    binding.etServerUrl.setText(found)
                }
            }
        }
        updateChrome()
    }

    override fun onDestroy() {
        repo.removeListener(repoListener)
        netMonitor.unregister()
        super.onDestroy()
    }

    fun isDeviceOnline(): Boolean = online

    fun jumpToChemistAction(chemistCode: String, navItemId: Int) {
        repo.preselectedChemistCode = chemistCode
        binding.bottomNav.selectedItemId = navItemId
    }

    fun performSignOut() {
        repo.signOut {
            updateChrome()
        }
    }

    private fun showForgotPasswordDialog() {
        val url = binding.etServerUrl.text?.toString()?.trim() ?: ""
        val prefillUser = binding.etUsername.text?.toString()?.trim() ?: ""
        val pad = (16 * resources.displayMetrics.density).toInt()
        val container = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad / 2, pad, 0)
        }
        val etUser = EditText(this).apply {
            hint = "Username"
            setText(prefillUser)
            inputType = InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
        }
        val etNote = EditText(this).apply {
            hint = "Note for Administrator (optional)"
        }
        container.addView(etUser)
        container.addView(etNote)

        MaterialAlertDialogBuilder(this)
            .setTitle("Forgot Password")
            .setMessage("Step 1: Request a reset code from your Administrator, or tap 'Have Code' to redeem an 8-char reset code.")
            .setView(container)
            .setPositiveButton("Request Reset") { _, _ ->
                val uname = etUser.text?.toString()?.trim() ?: ""
                if (url.isEmpty() || uname.isEmpty()) {
                    Snackbar.make(binding.root, "Server URL and username are required.", Snackbar.LENGTH_SHORT).show()
                    return@setPositiveButton
                }
                repo.requestPasswordReset(url, uname, etNote.text?.toString() ?: "") { _, msg ->
                    Snackbar.make(binding.root, msg, Snackbar.LENGTH_LONG).show()
                }
            }
            .setNeutralButton("Have Code") { _, _ ->
                showRedeemResetCodeDialog(url, etUser.text?.toString()?.trim() ?: prefillUser)
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun showRedeemResetCodeDialog(url: String, prefillUser: String) {
        val pad = (16 * resources.displayMetrics.density).toInt()
        val container = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad / 2, pad, 0)
        }
        val etUser = EditText(this).apply {
            hint = "Username"
            setText(prefillUser)
            inputType = InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
        }
        val etCode = EditText(this).apply {
            hint = "8-Char Reset Code"
            inputType = InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS
        }
        val etPw = EditText(this).apply {
            hint = "New Password (min 8 chars)"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
        }
        val etPw2 = EditText(this).apply {
            hint = "Confirm New Password"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
        }
        container.addView(etUser)
        container.addView(etCode)
        container.addView(etPw)
        container.addView(etPw2)

        MaterialAlertDialogBuilder(this)
            .setTitle("Redeem Reset Code")
            .setView(container)
            .setPositiveButton("Reset Password") { _, _ ->
                val uname = etUser.text?.toString()?.trim() ?: ""
                val code = etCode.text?.toString()?.trim() ?: ""
                val pw = etPw.text?.toString() ?: ""
                val pw2 = etPw2.text?.toString() ?: ""
                if (url.isEmpty() || uname.isEmpty() || code.isEmpty() || pw.isEmpty()) {
                    Snackbar.make(binding.root, "All fields are required.", Snackbar.LENGTH_SHORT).show()
                    return@setPositiveButton
                }
                repo.redeemPasswordReset(url, uname, code, pw, pw2) { ok, msg ->
                    if (ok) {
                        binding.etUsername.setText(uname)
                        binding.etPassword.setText("")
                    }
                    Snackbar.make(binding.root, msg, Snackbar.LENGTH_LONG).show()
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun findServerOnWifi() {
        val cur = binding.etServerUrl.text?.toString()?.trim() ?: ""
        binding.btnFindServer.isEnabled = false
        binding.btnFindServer.text = "Searching Wi-Fi..."
        binding.tvLoginError.visibility = View.GONE
        repo.autoDiscoverServer(cur) { found ->
            binding.btnFindServer.isEnabled = true
            binding.btnFindServer.text = "Auto-Find BI Server on Wi-Fi"
            if (!found.isNullOrBlank()) {
                binding.etServerUrl.setText(found)
                Snackbar.make(binding.root, "Connected to BI Server at $found", Snackbar.LENGTH_SHORT).show()
            } else {
                binding.tvLoginError.text = "No BI Server found on Wi-Fi. Ensure PC and phone share Wi-Fi and port 8501 is open."
                binding.tvLoginError.visibility = View.VISIBLE
            }
        }
    }

    private fun attemptLogin() {
        val url = binding.etServerUrl.text?.toString()?.trim() ?: ""
        val user = binding.etUsername.text?.toString()?.trim() ?: ""
        val pass = binding.etPassword.text?.toString() ?: ""
        if (url.isEmpty() || user.isEmpty() || pass.isEmpty()) {
            binding.tvLoginError.text = "Server URL, username, and password are required."
            binding.tvLoginError.visibility = View.VISIBLE
            return
        }
        binding.tvLoginError.visibility = View.GONE
        binding.loginProgress.visibility = View.VISIBLE
        binding.btnLogin.isEnabled = false

        repo.login(url, user, pass) { ok, err ->
            binding.loginProgress.visibility = View.GONE
            binding.btnLogin.isEnabled = true
            binding.etServerUrl.setText(repo.prefs.serverUrl)
            if (ok) {
                binding.etPassword.setText("")
                binding.bottomNav.selectedItemId = R.id.nav_visit
                updateChrome()
            } else {
                binding.tvLoginError.text = err ?: "Sign in failed."
                binding.tvLoginError.visibility = View.VISIBLE
            }
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun setupPwaWebView() {
        val wv = binding.pwaWebView
        wv.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            databaseEnabled = true
            setGeolocationEnabled(true)
            cacheMode = if (online) WebSettings.LOAD_DEFAULT else WebSettings.LOAD_CACHE_ELSE_NETWORK
        }
        wv.webChromeClient = object : WebChromeClient() {
            override fun onGeolocationPermissionsShowPrompt(
                origin: String?,
                callback: GeolocationPermissions.Callback?
            ) {
                callback?.invoke(origin, true, false)
            }
        }
        wv.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(
                view: WebView?,
                request: WebResourceRequest?
            ): Boolean {
                val uri = request?.url ?: return false
                val scheme = (uri.scheme ?: "").lowercase()
                val host = (uri.host ?: "").lowercase()
                if (scheme == "tel" || scheme == "mailto" || host.contains("wa.me") || host.contains("whatsapp.com")) {
                    try {
                        startActivity(Intent(Intent.ACTION_VIEW, uri))
                    } catch (_: Exception) {}
                    return true
                }
                return false
            }
        }
    }

    private fun updateChrome() {
        val signedIn = repo.isSignedIn()
        binding.loginContainer.visibility = if (signedIn) View.GONE else View.VISIBLE
        binding.pwaWebView.visibility = if (signedIn) View.VISIBLE else View.GONE
        binding.fragmentContainer.visibility = View.GONE
        binding.bottomNav.visibility = View.GONE
        binding.statusBarStrip.visibility = View.GONE

        if (!signedIn) {
            pwaLoadedUrl = null
            binding.toolbar.subtitle = "Offline-first Pharm BI Companion"
            binding.impersonationBanner.visibility = View.GONE
            return
        }

        val targetUrl = repo.prefs.serverUrl.trimEnd('/') + "/mobile/"
        if (pwaLoadedUrl != targetUrl) {
            pwaLoadedUrl = targetUrl
            binding.pwaWebView.loadUrl(targetUrl)
        }

        val u = repo.getCurrentUser()
        val impBy = u?.impersonatedByUsername
        if (!impBy.isNullOrBlank()) {
            binding.impersonationBanner.visibility = View.VISIBLE
            binding.tvImpersonationInfo.text =
                "Impersonating ${u.displayName} (${u.role}) • Admin: $impBy"
        } else {
            binding.impersonationBanner.visibility = View.GONE
        }
        binding.toolbar.subtitle = "${u?.displayName ?: ""} (${u?.role ?: ""})"
        val outCount = repo.getOutbox().size
        binding.tvNetStatus.text = if (online) "Online • LAN/Tailscale" else "Offline • Local SQLite"
        binding.chipOutboxCount.text = "$outCount queued"

        fun setTabBadge(itemId: Int, count: Int) {
            if (count > 0) {
                binding.bottomNav.getOrCreateBadge(itemId).apply {
                    isVisible = true
                    number = count
                }
            } else {
                binding.bottomNav.removeBadge(itemId)
            }
        }
        val pack = repo.cachedPack
        setTabBadge(R.id.nav_visit, pack?.visitTickets?.size ?: 0)
        setTabBadge(R.id.nav_followups, (pack?.openFollowups?.size ?: 0) + (pack?.assignedActions?.size ?: 0))
        setTabBadge(R.id.nav_sync, outCount)
    }
}
