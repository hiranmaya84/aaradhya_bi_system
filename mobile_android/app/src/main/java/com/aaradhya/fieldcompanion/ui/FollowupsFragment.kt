package com.aaradhya.fieldcompanion.ui

import android.app.DatePickerDialog
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.ArrayAdapter
import androidx.fragment.app.Fragment
import androidx.recyclerview.widget.DiffUtil
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.ListAdapter
import androidx.recyclerview.widget.RecyclerView
import com.aaradhya.fieldcompanion.data.MobileDbHelper
import com.aaradhya.fieldcompanion.databinding.FragmentFollowupsBinding
import com.aaradhya.fieldcompanion.databinding.ItemFollowupBinding
import com.aaradhya.fieldcompanion.model.ChemistItem
import com.aaradhya.fieldcompanion.model.FollowupItem
import com.aaradhya.fieldcompanion.model.SimpleRowItem
import com.google.android.material.snackbar.Snackbar
import org.json.JSONObject
import java.time.LocalDate
import java.util.Calendar

class FollowupsFragment : Fragment() {
    private var _binding: FragmentFollowupsBinding? = null
    private val binding get() = _binding!!
    private lateinit var fupAdapter: FollowupAdapter
    private lateinit var commAdapter: SimpleRowAdapter
    private var chemists: List<ChemistItem> = emptyList()
    private var selectedCommCode: String? = null

    private val repoListener: () -> Unit = { renderAll() }

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        _binding = FragmentFollowupsBinding.inflate(inflater, container, false)
        return binding.root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        fupAdapter = FollowupAdapter { item -> completeFollowup(item) }
        commAdapter = SimpleRowAdapter()
        binding.rvFollowups.layoutManager = LinearLayoutManager(requireContext())
        binding.rvFollowups.adapter = fupAdapter
        binding.rvCommitments.layoutManager = LinearLayoutManager(requireContext())
        binding.rvCommitments.adapter = commAdapter

        binding.etCommDate.setText(LocalDate.now().toString())
        binding.etCommDate.setOnClickListener {
            val cal = Calendar.getInstance()
            DatePickerDialog(
                requireContext(),
                { _, y, m, d ->
                    binding.etCommDate.setText(String.format("%04d-%02d-%02d", y, m + 1, d))
                },
                cal.get(Calendar.YEAR),
                cal.get(Calendar.MONTH),
                cal.get(Calendar.DAY_OF_MONTH)
            ).show()
        }

        binding.actvCommChemist.setOnItemClickListener { _, _, position, _ ->
            val label = binding.actvCommChemist.adapter.getItem(position)?.toString() ?: ""
            selectedCommCode = chemists.firstOrNull { "${it.customerName} (${it.code})" == label }?.code
        }

        binding.btnSaveComm.setOnClickListener { saveCommitment() }

        (activity as? MainActivity)?.repo?.addListener(repoListener)
        renderAll()
    }

    override fun onDestroyView() {
        (activity as? MainActivity)?.repo?.removeListener(repoListener)
        _binding = null
        super.onDestroyView()
    }

    private fun renderAll() {
        val b = _binding ?: return
        val repo = (activity as? MainActivity)?.repo ?: return
        val pack = repo.cachedPack

        chemists = pack?.customers ?: emptyList()
        val labels = chemists.map { "${it.customerName} (${it.code})" }
        b.actvCommChemist.setAdapter(
            ArrayAdapter(requireContext(), android.R.layout.simple_dropdown_item_1line, labels)
        )
        val targetCode = repo.preselectedChemistCode ?: selectedCommCode ?: chemists.firstOrNull()?.code
        repo.preselectedChemistCode = null
        val match = chemists.firstOrNull { it.code == targetCode }
        if (match != null) {
            selectedCommCode = match.code
            b.actvCommChemist.setText("${match.customerName} (${match.code})", false)
        }

        val fups = pack?.openFollowups ?: emptyList()
        b.tvNoFollowups.visibility = if (fups.isEmpty()) View.VISIBLE else View.GONE
        fupAdapter.submitList(fups)

        val commRows = (pack?.openCommitments ?: emptyList()).map {
            SimpleRowItem(
                id = it.commitmentId.toString(),
                title = "${it.accountName} (${it.accountCode})",
                subtitle = "Promised ${it.promisedDate} • ${MobileDbHelper.formatInr(it.promisedAmount)}"
            )
        }
        commAdapter.submitList(commRows)
    }

    private fun completeFollowup(item: FollowupItem) {
        val repo = (activity as? MainActivity)?.repo ?: return
        val payload = JSONObject()
            .put("followup_id", item.followupId)
            .put("status", "Completed")
            .put("notes", "Completed in Aaradhya Field Android App")
        repo.queueOperation("followup_update", payload)
        _binding?.root?.let {
            Snackbar.make(it, "Follow-up #${item.followupId} queued as Completed.", Snackbar.LENGTH_SHORT).show()
        }
        if ((activity as? MainActivity)?.isDeviceOnline() == true) repo.syncNow()
    }

    private fun saveCommitment() {
        val b = _binding ?: return
        val repo = (activity as? MainActivity)?.repo ?: return
        val typedText = b.actvCommChemist.text?.toString()?.trim() ?: ""
        val chosen = chemists.firstOrNull {
            it.code == selectedCommCode || "${it.customerName} (${it.code})" == typedText
        }
        if (chosen == null) {
            Snackbar.make(b.root, "Select a valid chemist first.", Snackbar.LENGTH_SHORT).show()
            return
        }
        val amt = b.etCommAmount.text?.toString()?.toDoubleOrNull() ?: 0.0
        val pDate = b.etCommDate.text?.toString()?.trim()?.ifEmpty { LocalDate.now().toString() }
            ?: LocalDate.now().toString()
        val notes = b.etCommNotes.text?.toString()?.trim() ?: ""

        val payload = JSONObject()
            .put("account_code", chosen.code)
            .put("account_name", chosen.customerName)
            .put("promised_date", pDate)
            .put("promised_amount", amt)
            .put("notes", notes)

        repo.queueOperation("commitment", payload)
        b.etCommNotes.setText("")
        b.etCommAmount.setText("0")
        Snackbar.make(b.root, "Collection commitment queued.", Snackbar.LENGTH_SHORT).show()
        if ((activity as? MainActivity)?.isDeviceOnline() == true) repo.syncNow()
    }

    private class FollowupAdapter(private val onComplete: (FollowupItem) -> Unit) :
        ListAdapter<FollowupItem, FollowupAdapter.VH>(DIFF) {

        class VH(val b: ItemFollowupBinding) : RecyclerView.ViewHolder(b.root)

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH =
            VH(ItemFollowupBinding.inflate(LayoutInflater.from(parent.context), parent, false))

        override fun onBindViewHolder(holder: VH, position: Int) {
            val f = getItem(position)
            holder.b.tvFupChemist.text = f.customerName
            holder.b.tvFupPrio.text = f.priority
            holder.b.tvFupMeta.text = "Due ${f.followupDate} • ${f.assignedTo}\n${f.notes.ifBlank { "No remarks" }}"
            holder.b.btnFupComplete.setOnClickListener { onComplete(f) }
        }

        companion object {
            private val DIFF = object : DiffUtil.ItemCallback<FollowupItem>() {
                override fun areItemsTheSame(a: FollowupItem, b: FollowupItem) = a.followupId == b.followupId
                override fun areContentsTheSame(a: FollowupItem, b: FollowupItem) = a == b
            }
        }
    }
}
