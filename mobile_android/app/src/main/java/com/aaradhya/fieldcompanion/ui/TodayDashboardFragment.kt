package com.aaradhya.fieldcompanion.ui

import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.platform.ViewCompositionStrategy
import androidx.fragment.app.Fragment
import com.aaradhya.fieldcompanion.R
import com.aaradhya.fieldcompanion.ui.compose.TodayDashboardScreen
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaTheme

class TodayDashboardFragment : Fragment() {
    private var tick by mutableIntStateOf(0)
    private val repoListener: () -> Unit = { tick++ }

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        val act = activity as? MainActivity
        return ComposeView(requireContext()).apply {
            setViewCompositionStrategy(ViewCompositionStrategy.DisposeOnViewTreeLifecycleDestroyed)
            setContent {
                @Suppress("UNUSED_VARIABLE")
                val version = tick
                val repo = act?.repo
                AaradhyaTheme {
                    TodayDashboardScreen(
                        pack = repo?.cachedPack,
                        serverUrl = repo?.prefs?.serverUrl,
                        token = repo?.prefs?.token,
                        outboxCount = repo?.getOutbox()?.size ?: 0,
                        isSyncing = repo?.isSyncing == true,
                        onSyncNow = { repo?.syncNow() },
                        onStartVisitForChemist = { code ->
                            if (code.isNotBlank()) {
                                act?.jumpToChemistAction(code, R.id.nav_visit)
                            } else {
                                act?.selectTab(R.id.nav_visit)
                            }
                        },
                        onOpenChemists = { act?.selectTab(R.id.nav_chemists) },
                        onOpenTasks = { act?.openLedgerOrTasks(initialSubTab = 1) },
                        onOpenServerSheet = { act?.openServerSheet() }
                    )
                }
            }
        }
    }

    override fun onStart() {
        super.onStart()
        (activity as? MainActivity)?.repo?.addListener(repoListener)
        tick++
    }

    override fun onStop() {
        (activity as? MainActivity)?.repo?.removeListener(repoListener)
        super.onStop()
    }
}
