package com.aaradhya.fieldcompanion.ui

import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.unit.dp
import androidx.fragment.app.Fragment
import androidx.fragment.app.FragmentContainerView
import com.aaradhya.fieldcompanion.ui.theme.AaradhyaTheme

class LedgerAndTasksFragment : Fragment() {
    companion object {
        private const val ARG_SUB_TAB = "sub_tab"

        fun newInstance(initialSubTab: Int = 0): LedgerAndTasksFragment =
            LedgerAndTasksFragment().apply {
                arguments = Bundle().apply { putInt(ARG_SUB_TAB, initialSubTab) }
            }
    }

    private var selectedSubTab by mutableIntStateOf(0)
    private val containerId = View.generateViewId()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        selectedSubTab = savedInstanceState?.getInt(ARG_SUB_TAB)
            ?: arguments?.getInt(ARG_SUB_TAB)
            ?: 0
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putInt(ARG_SUB_TAB, selectedSubTab)
    }

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        val root = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        }

        val tabs = listOf("Ledger", "Tasks", "Stock & KPI")
        val header = ComposeView(requireContext()).apply {
            setContent {
                AaradhyaTheme {
                    Surface {
                        SingleChoiceSegmentedButtonRow(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 12.dp, vertical = 8.dp)
                        ) {
                            tabs.forEachIndexed { idx, label ->
                                SegmentedButton(
                                    selected = selectedSubTab == idx,
                                    onClick = {
                                        if (selectedSubTab != idx) {
                                            selectedSubTab = idx
                                            showSubFragment(idx)
                                        }
                                    },
                                    shape = SegmentedButtonDefaults.itemShape(index = idx, count = tabs.size)
                                ) {
                                    Text(label, maxLines = 1)
                                }
                            }
                        }
                    }
                }
            }
        }

        val fragContainer = FragmentContainerView(requireContext()).apply {
            id = containerId
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                0,
                1f
            )
        }

        root.addView(header)
        root.addView(fragContainer)
        return root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        if (childFragmentManager.findFragmentById(containerId) == null) {
            showSubFragment(selectedSubTab)
        }
    }

    private fun showSubFragment(index: Int) {
        val frag: Fragment = when (index) {
            1 -> FollowupsFragment()
            2 -> SyncKpiFragment()
            else -> LedgerFragment()
        }
        childFragmentManager.beginTransaction()
            .replace(containerId, frag)
            .commit()
    }
}
