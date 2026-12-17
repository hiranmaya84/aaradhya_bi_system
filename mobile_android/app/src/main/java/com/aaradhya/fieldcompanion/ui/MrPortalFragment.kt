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
import com.aaradhya.fieldcompanion.ui.compose.MrPortalScreen
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaTheme

class MrPortalFragment : Fragment() {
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
                    MrPortalScreen(
                        pack = repo?.cachedPack,
                        isSyncing = repo?.isSyncing == true,
                        onSyncNow = { repo?.syncNow() }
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
