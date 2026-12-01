package com.aaradhya.fieldcompanion.ui

import android.os.Bundle
import android.view.View
import androidx.appcompat.app.AppCompatActivity
import androidx.fragment.app.Fragment
import com.aaradhya.fieldcompanion.R
import com.aaradhya.fieldcompanion.databinding.ActivityMainBinding
import com.aaradhya.fieldcompanion.sync.NetworkMonitor
import com.aaradhya.fieldcompanion.sync.SyncRepository

class MainActivity : AppCompatActivity() {
    lateinit var repo: SyncRepository
        private set
    private lateinit var binding: ActivityMainBinding
    private lateinit var netMonitor: NetworkMonitor
    @Volatile
    private var online: Boolean = false

    private val repoListener: () -> Unit = { updateChrome() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        repo = SyncRepository(applicationContext)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)

        binding.etServerUrl.setText(repo.prefs.serverUrl)
        binding.btnLogin.setOnClickListener { attemptLogin() }
        binding.chipOutboxCount.setOnClickListener {
            binding.bottomNav.selectedItemId = R.id.nav_sync
        }
        binding.btnExitImpersonation.setOnClickListener {
            repo.stopImpersonation { _, _ -> updateChrome() }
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
            binding.bottomNav.selectedItemId = R.id.nav_chemists
            if (online) repo.syncNow()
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
            if (ok) {
                binding.etPassword.setText("")
                binding.bottomNav.selectedItemId = R.id.nav_chemists
                updateChrome()
            } else {
                binding.tvLoginError.text = err ?: "Sign in failed."
                binding.tvLoginError.visibility = View.VISIBLE
            }
        }
    }

    private fun updateChrome() {
        val signedIn = repo.isSignedIn()
        binding.loginContainer.visibility = if (signedIn) View.GONE else View.VISIBLE
        binding.fragmentContainer.visibility = if (signedIn) View.VISIBLE else View.GONE
        binding.bottomNav.visibility = if (signedIn) View.VISIBLE else View.GONE
        binding.statusBarStrip.visibility = if (signedIn) View.VISIBLE else View.GONE

        if (!signedIn) {
            binding.toolbar.subtitle = "Offline-first Pharm BI Companion"
            binding.impersonationBanner.visibility = View.GONE
            return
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
    }
}
