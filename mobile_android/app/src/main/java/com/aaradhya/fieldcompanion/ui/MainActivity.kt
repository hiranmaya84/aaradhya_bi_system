package com.aaradhya.fieldcompanion.ui

import android.annotation.SuppressLint
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.text.InputType
import android.view.MenuItem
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
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricPrompt
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.ViewCompositionStrategy
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.fragment.app.Fragment
import com.aaradhya.fieldcompanion.R
import com.aaradhya.fieldcompanion.data.ServerMode
import com.aaradhya.fieldcompanion.databinding.ActivityMainBinding
import com.aaradhya.fieldcompanion.sync.NetworkMonitor
import com.aaradhya.fieldcompanion.sync.SyncRepository
import com.aaradhya.fieldcompanion.ui.compose.ModernLoginScreen
import com.aaradhya.fieldcompanion.ui.compose.ProfileServerSheet
import com.aaradhya.fieldcompanion.ui.compose.WhatsAppHubScreen
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaTheme
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.snackbar.Snackbar
import java.net.URI

class MainActivity : AppCompatActivity() {
    lateinit var repo: SyncRepository
        private set
    private lateinit var binding: ActivityMainBinding
    private lateinit var netMonitor: NetworkMonitor
    @Volatile
    private var online: Boolean = false
    private var pwaLoadedUrl: String? = null

    private var composeServerMode by mutableStateOf(ServerMode.LOCAL)
    private var composeServerUrl by mutableStateOf("")
    private var composeLoginBusy by mutableStateOf(false)
    private var composeDiscovering by mutableStateOf(false)
    private var composeTesting by mutableStateOf(false)
    private var composeLoginError by mutableStateOf<String?>(null)
    private var composeStatusMsg by mutableStateOf<String?>(null)
    private var showServerSheet by mutableStateOf(false)
    private var showWhatsAppHub by mutableStateOf(false)
    private var composeBiometricEnabled by mutableStateOf(false)
    private var pendingLedgerSubTab: Int? = null

    private val repoListener: () -> Unit = { runOnUiThread { updateChrome() } }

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

        setupServerModeSelector()
        setupComposeViews()
        setupPwaWebView()
        binding.btnFindServer.setOnClickListener { findServerOnWifi() }
        binding.btnTestServer.setOnClickListener { testServerConnection() }
        binding.btnLogin.setOnClickListener { attemptLogin() }
        binding.btnForgotPassword.setOnClickListener { showForgotPasswordDialog() }
        binding.statusBarStrip.setOnClickListener { openServerSheet() }
        binding.chipOutboxCount.setOnClickListener { openServerSheet() }
        binding.toolbar.menu.add(0, 1001, 0, "Settings & Server").apply {
            setIcon(R.drawable.ic_sync)
            setShowAsAction(MenuItem.SHOW_AS_ACTION_ALWAYS)
        }
        binding.toolbar.menu.add(0, 1002, 1, "Logout").apply {
            setIcon(R.drawable.ic_logout)
            setShowAsAction(MenuItem.SHOW_AS_ACTION_ALWAYS)
        }
        binding.toolbar.menu.add(0, 1003, 2, "WhatsApp Hub").apply {
            setShowAsAction(MenuItem.SHOW_AS_ACTION_NEVER)
        }
        binding.toolbar.setOnMenuItemClickListener { item ->
            when {
                item.itemId == 1001 && repo.isSignedIn() -> {
                    openServerSheet()
                    true
                }
                item.itemId == 1002 && repo.isSignedIn() -> {
                    MaterialAlertDialogBuilder(this)
                        .setTitle("Logout")
                        .setMessage("Sign out of your account? Unsynced offline items (if any) will remain queued safely.")
                        .setPositiveButton("Logout") { _, _ -> performSignOut() }
                        .setNegativeButton("Cancel", null)
                        .show()
                    true
                }
                item.itemId == 1003 && repo.isSignedIn() -> {
                    openWhatsAppHub()
                    true
                }
                else -> false
            }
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
                R.id.nav_today -> TodayDashboardFragment()
                R.id.nav_chemists -> ChemistsFragment()
                R.id.nav_visit -> VisitFragment()
                R.id.nav_ledger_tasks -> {
                    val sub = pendingLedgerSubTab ?: 0
                    pendingLedgerSubTab = null
                    LedgerAndTasksFragment.newInstance(sub)
                }
                else -> TodayDashboardFragment()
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
            binding.bottomNav.selectedItemId = R.id.nav_today
            if (online) repo.syncNow()
            if (repo.prefs.biometricLockEnabled) {
                promptBiometricUnlock()
            }
        } else if (savedInstanceState == null && online && !repo.isSignedIn() && repo.prefs.serverMode == ServerMode.LOCAL) {
            // Silently resolve live BI Server LAN IP when opening login screen in Local mode
            repo.autoDiscoverServer(composeServerUrl) { found ->
                if (!found.isNullOrBlank() && composeServerMode == ServerMode.LOCAL) {
                    composeServerUrl = found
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

    fun selectTab(navItemId: Int) {
        binding.bottomNav.selectedItemId = navItemId
    }

    fun openLedgerOrTasks(initialSubTab: Int = 0) {
        pendingLedgerSubTab = initialSubTab
        binding.bottomNav.selectedItemId = R.id.nav_ledger_tasks
    }

    fun openServerSheet() {
        showWhatsAppHub = false
        showServerSheet = true
        binding.composeOverlayView.visibility = View.VISIBLE
    }

    fun openWhatsAppHub() {
        showServerSheet = false
        showWhatsAppHub = true
        binding.composeOverlayView.visibility = View.VISIBLE
    }

    fun jumpToChemistAction(chemistCode: String, navItemId: Int) {
        repo.preselectedChemistCode = chemistCode
        if (navItemId == R.id.nav_ledger_tasks) {
            pendingLedgerSubTab = 1
        }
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

    private fun promptBiometricUnlock() {
        val mgr = BiometricManager.from(this)
        val authenticators = BiometricManager.Authenticators.BIOMETRIC_WEAK or
            BiometricManager.Authenticators.DEVICE_CREDENTIAL
        if (mgr.canAuthenticate(authenticators) != BiometricManager.BIOMETRIC_SUCCESS) return

        binding.fragmentContainer.visibility = View.INVISIBLE
        val prompt = BiometricPrompt(
            this,
            ContextCompat.getMainExecutor(this),
            object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    binding.fragmentContainer.visibility = View.VISIBLE
                }

                override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                    finish()
                }
            }
        )
        val info = BiometricPrompt.PromptInfo.Builder()
            .setTitle("Unlock Aaradhya Field")
            .setSubtitle("Verify your identity to access Field Pack")
            .setAllowedAuthenticators(authenticators)
            .build()
        prompt.authenticate(info)
    }

    private fun setupComposeViews() {
        composeServerMode = repo.prefs.serverMode
        composeServerUrl = repo.prefs.urlForMode(composeServerMode)
        composeBiometricEnabled = repo.prefs.biometricLockEnabled

        binding.composeLoginView.apply {
            setViewCompositionStrategy(ViewCompositionStrategy.DisposeOnViewTreeLifecycleDestroyed)
            setContent {
                AaradhyaTheme {
                    ModernLoginScreen(
                        serverMode = composeServerMode,
                        serverUrl = composeServerUrl,
                        isOnline = online,
                        isBusy = composeLoginBusy,
                        isDiscovering = composeDiscovering,
                        isTesting = composeTesting,
                        errorMessage = composeLoginError,
                        statusMessage = composeStatusMsg,
                        onSelectMode = { nextMode ->
                            val curUrl = composeServerUrl.trim()
                            if (curUrl.isNotEmpty()) {
                                if (composeServerMode == ServerMode.LOCAL) {
                                    repo.prefs.localServerUrl = curUrl
                                } else {
                                    repo.prefs.liveServerUrl = curUrl
                                }
                            }
                            repo.prefs.serverMode = nextMode
                            composeServerMode = nextMode
                            composeServerUrl = repo.prefs.urlForMode(nextMode)
                            composeLoginError = null
                            composeStatusMsg = null
                        },
                        onServerUrlChange = {
                            composeServerUrl = it
                            composeStatusMsg = null
                        },
                        onAutoFindWifi = {
                            composeDiscovering = true
                            composeLoginError = null
                            composeStatusMsg = null
                            repo.autoDiscoverServer(composeServerUrl) { found ->
                                composeDiscovering = false
                                if (!found.isNullOrBlank()) {
                                    composeServerUrl = found
                                    composeStatusMsg = "Found Local Server at $found"
                                } else {
                                    composeLoginError = "No Local BI Server found on Wi-Fi. Ensure PC & phone share Wi-Fi and port 8501 is open."
                                }
                            }
                        },
                        onTestConnection = {
                            composeTesting = true
                            composeLoginError = null
                            composeStatusMsg = null
                            repo.testServerConnection(composeServerMode, composeServerUrl) { ok, resolvedUrl, msg ->
                                composeTesting = false
                                if (ok) {
                                    if (resolvedUrl.isNotBlank()) {
                                        composeServerUrl = resolvedUrl
                                        repo.prefs.setServerConfig(composeServerMode, resolvedUrl)
                                    }
                                    composeStatusMsg = msg
                                } else {
                                    composeLoginError = msg
                                }
                            }
                        },
                        onSignIn = { user, pass ->
                            val url = composeServerUrl.trim()
                            if (url.isEmpty() || user.isEmpty() || pass.isEmpty()) {
                                composeLoginError = "Server URL, username, and password are required."
                                return@ModernLoginScreen
                            }
                            composeLoginError = null
                            composeStatusMsg = null
                            composeLoginBusy = true
                            repo.login(url, user, pass, composeServerMode) { ok, err ->
                                composeLoginBusy = false
                                composeServerUrl = repo.prefs.serverUrl
                                if (ok) {
                                    binding.bottomNav.selectedItemId = R.id.nav_today
                                    updateChrome()
                                } else {
                                    composeLoginError = err ?: "Sign in failed."
                                }
                            }
                        },
                        onForgotPassword = { prefill ->
                            binding.etServerUrl.setText(composeServerUrl)
                            binding.etUsername.setText(prefill)
                            showForgotPasswordDialog()
                        }
                    )
                }
            }
        }

        binding.composeOverlayView.apply {
            setViewCompositionStrategy(ViewCompositionStrategy.DisposeOnViewTreeLifecycleDestroyed)
            setContent {
                AaradhyaTheme {
                    if (showServerSheet) {
                        ProfileServerSheet(
                            user = repo.getCurrentUser(),
                            initialMode = repo.prefs.serverMode,
                            localUrl = repo.prefs.localServerUrl,
                            liveUrl = repo.prefs.liveServerUrl,
                            lastSyncMessage = repo.lastSyncMessage,
                            outboxCount = repo.getOutbox().size,
                            isSyncing = repo.isSyncing,
                            biometricEnabled = composeBiometricEnabled,
                            onToggleBiometric = { enabled ->
                                repo.prefs.biometricLockEnabled = enabled
                                composeBiometricEnabled = enabled
                            },
                            onDismiss = {
                                showServerSheet = false
                                binding.composeOverlayView.visibility = View.GONE
                            },
                            onAutoFindLocal = { cur, cb -> repo.autoDiscoverServer(cur, cb) },
                            onApplyServer = { mode, url ->
                                repo.switchServer(mode, url) { ok, msg ->
                                    updateChrome()
                                    Snackbar.make(binding.root, msg, if (ok) Snackbar.LENGTH_SHORT else Snackbar.LENGTH_LONG).show()
                                }
                            },
                            onSyncNow = { repo.syncNow() },
                            onSignOut = { performSignOut() }
                        )
                    } else if (showWhatsAppHub) {
                        WhatsAppHubScreen(
                            repo = repo,
                            onDismiss = {
                                showWhatsAppHub = false
                                binding.composeOverlayView.visibility = View.GONE
                            }
                        )
                    }
                }
            }
        }
    }

    private fun selectedServerMode(): ServerMode =
        if (binding.toggleServerMode.checkedButtonId == R.id.btn_mode_live) ServerMode.LIVE else ServerMode.LOCAL

    private fun setupServerModeSelector() {
        val initialMode = repo.prefs.serverMode
        binding.toggleServerMode.check(
            if (initialMode == ServerMode.LIVE) R.id.btn_mode_live else R.id.btn_mode_local
        )
        applyServerModeUi(initialMode, loadSavedUrl = true)

        binding.toggleServerMode.addOnButtonCheckedListener { _, checkedId, isChecked ->
            if (!isChecked) return@addOnButtonCheckedListener
            val prevMode = repo.prefs.serverMode
            val currentInput = binding.etServerUrl.text?.toString()?.trim() ?: ""
            if (currentInput.isNotEmpty()) {
                if (prevMode == ServerMode.LOCAL) {
                    repo.prefs.localServerUrl = currentInput
                } else {
                    repo.prefs.liveServerUrl = currentInput
                }
            }
            val nextMode = if (checkedId == R.id.btn_mode_live) ServerMode.LIVE else ServerMode.LOCAL
            repo.prefs.serverMode = nextMode
            applyServerModeUi(nextMode, loadSavedUrl = true)
            binding.tvLoginError.visibility = View.GONE
        }
    }

    private fun applyServerModeUi(mode: ServerMode, loadSavedUrl: Boolean) {
        if (loadSavedUrl) {
            binding.etServerUrl.setText(repo.prefs.urlForMode(mode))
        }
        if (mode == ServerMode.LIVE) {
            binding.tilServerUrl.hint = "Live BI Server URL (HTTPS Cloud)"
            binding.tilServerUrl.helperText = "Cloud deployment URL (HTTPS required, e.g. Render)"
            binding.btnFindServer.visibility = View.GONE
        } else {
            binding.tilServerUrl.hint = "Local BI Server URL (Wi-Fi / LAN / Tailscale)"
            binding.tilServerUrl.helperText = "Automatically finds PC on Wi-Fi even if IP changes"
            binding.btnFindServer.visibility = View.VISIBLE
        }
    }

    private fun testServerConnection() {
        val mode = selectedServerMode()
        val cur = binding.etServerUrl.text?.toString()?.trim() ?: ""
        binding.btnTestServer.isEnabled = false
        binding.btnTestServer.text = "Testing..."
        binding.tvLoginError.visibility = View.GONE
        repo.testServerConnection(mode, cur) { ok, resolvedUrl, msg ->
            binding.btnTestServer.isEnabled = true
            binding.btnTestServer.text = "Test Connection"
            if (ok) {
                if (resolvedUrl.isNotBlank()) {
                    binding.etServerUrl.setText(resolvedUrl)
                    repo.prefs.setServerConfig(mode, resolvedUrl)
                }
                Snackbar.make(binding.root, msg, Snackbar.LENGTH_SHORT).show()
            } else {
                binding.tvLoginError.text = msg
                binding.tvLoginError.visibility = View.VISIBLE
            }
        }
    }

    private fun findServerOnWifi() {
        val cur = binding.etServerUrl.text?.toString()?.trim() ?: ""
        binding.btnFindServer.isEnabled = false
        binding.btnFindServer.text = "Searching..."
        binding.tvLoginError.visibility = View.GONE
        repo.autoDiscoverServer(cur) { found ->
            binding.btnFindServer.isEnabled = true
            binding.btnFindServer.text = "Auto-Find Wi-Fi"
            if (!found.isNullOrBlank()) {
                binding.etServerUrl.setText(found)
                Snackbar.make(binding.root, "Connected to Local BI Server at $found", Snackbar.LENGTH_SHORT).show()
            } else {
                binding.tvLoginError.text = "No Local BI Server found on Wi-Fi. Ensure PC and phone share Wi-Fi and port 8501 is open."
                binding.tvLoginError.visibility = View.VISIBLE
            }
        }
    }

    private fun attemptLogin() {
        val mode = selectedServerMode()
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

        repo.login(url, user, pass, mode) { ok, err ->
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
        val role = repo.getCurrentUser()?.role ?: ""
        binding.toolbar.menu.findItem(1001)?.isVisible = signedIn
        binding.toolbar.menu.findItem(1002)?.isVisible = signedIn
        binding.toolbar.menu.findItem(1003)?.isVisible = signedIn && role != "MR" && role != "Read Only"
        binding.composeLoginView.visibility = if (signedIn) View.GONE else View.VISIBLE
        binding.loginContainer.visibility = View.GONE
        binding.pwaWebView.visibility = View.GONE
        binding.fragmentContainer.visibility = if (signedIn) View.VISIBLE else View.GONE
        binding.bottomNav.visibility = if (signedIn) View.VISIBLE else View.GONE
        binding.statusBarStrip.visibility = if (signedIn) View.VISIBLE else View.GONE

        if (!signedIn) {
            pwaLoadedUrl = null
            showServerSheet = false
            showWhatsAppHub = false
            binding.composeOverlayView.visibility = View.GONE
            binding.toolbar.subtitle = "Offline-first Pharm BI Companion"
            binding.impersonationBanner.visibility = View.GONE
            return
        }

        val u = repo.getCurrentUser()
        val isMr = u?.role == "MR"
        binding.bottomNav.visibility = if (signedIn && !isMr) View.VISIBLE else View.GONE

        val curFrag = supportFragmentManager.findFragmentById(R.id.fragment_container)
        if (isMr) {
            if (curFrag !is MrPortalFragment) {
                supportFragmentManager.beginTransaction()
                    .replace(R.id.fragment_container, MrPortalFragment())
                    .commit()
            }
        } else if (curFrag == null || curFrag is MrPortalFragment) {
            supportFragmentManager.beginTransaction()
                .replace(R.id.fragment_container, TodayDashboardFragment())
                .commit()
        }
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
        val hostLabel = try {
            URI(repo.prefs.serverUrl).host ?: repo.prefs.serverUrl
        } catch (_: Exception) {
            repo.prefs.serverUrl
        }
        val modeLabel = repo.prefs.serverMode.label
        binding.tvNetStatus.text = if (online) {
            "Online • $modeLabel ($hostLabel)"
        } else {
            "Offline • Local SQLite ($modeLabel)"
        }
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
        setTabBadge(R.id.nav_ledger_tasks, (pack?.openFollowups?.size ?: 0) + (pack?.assignedActions?.size ?: 0))
    }
}
