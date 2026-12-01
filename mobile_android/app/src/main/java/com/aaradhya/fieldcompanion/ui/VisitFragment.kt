package com.aaradhya.fieldcompanion.ui

import android.app.DatePickerDialog
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.ArrayAdapter
import androidx.fragment.app.Fragment
import androidx.recyclerview.widget.LinearLayoutManager
import com.aaradhya.fieldcompanion.databinding.FragmentVisitBinding
import com.aaradhya.fieldcompanion.model.ChemistItem
import com.google.android.material.chip.Chip
import com.google.android.material.snackbar.Snackbar
import org.json.JSONObject
import java.time.LocalDate
import java.util.Calendar

class VisitFragment : Fragment() {
    private var _binding: FragmentVisitBinding? = null
    private val binding get() = _binding!!
    private lateinit var visitsAdapter: SimpleRowAdapter
    private var chemists: List<ChemistItem> = emptyList()
    private var selectedChemistCode: String? = null

    private val repoListener: () -> Unit = { populateData() }

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        _binding = FragmentVisitBinding.inflate(inflater, container, false)
        return binding.root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        visitsAdapter = SimpleRowAdapter()
        binding.rvRecentVisits.layoutManager = LinearLayoutManager(requireContext())
        binding.rvRecentVisits.adapter = visitsAdapter

        binding.etNextFollowup.setOnClickListener {
            val cal = Calendar.getInstance()
            DatePickerDialog(
                requireContext(),
                { _, y, m, d ->
                    binding.etNextFollowup.setText(String.format("%04d-%02d-%02d", y, m + 1, d))
                },
                cal.get(Calendar.YEAR),
                cal.get(Calendar.MONTH),
                cal.get(Calendar.DAY_OF_MONTH)
            ).show()
        }

        binding.actvVisitChemist.setOnItemClickListener { _, _, position, _ ->
            val label = binding.actvVisitChemist.adapter.getItem(position)?.toString() ?: ""
            selectedChemistCode = chemists.firstOrNull { "${it.customerName} (${it.code})" == label }?.code
        }

        binding.btnSaveVisit.setOnClickListener { saveVisit() }

        (activity as? MainActivity)?.repo?.addListener(repoListener)
        populateData()
    }

    override fun onDestroyView() {
        (activity as? MainActivity)?.repo?.removeListener(repoListener)
        _binding = null
        super.onDestroyView()
    }

    private fun populateData() {
        val b = _binding ?: return
        val repo = (activity as? MainActivity)?.repo ?: return
        chemists = repo.cachedPack?.customers ?: emptyList()

        val labels = chemists.map { "${it.customerName} (${it.code})" }
        b.actvVisitChemist.setAdapter(
            ArrayAdapter(requireContext(), android.R.layout.simple_dropdown_item_1line, labels)
        )

        val targetCode = repo.preselectedChemistCode ?: selectedChemistCode ?: chemists.firstOrNull()?.code
        repo.preselectedChemistCode = null
        val match = chemists.firstOrNull { it.code == targetCode }
        if (match != null) {
            selectedChemistCode = match.code
            b.actvVisitChemist.setText("${match.customerName} (${match.code})", false)
        }

        visitsAdapter.submitList(repo.cachedPack?.recentVisits ?: emptyList())
    }

    private fun selectedChipText(group: com.google.android.material.chip.ChipGroup, fallback: String): String {
        val id = group.checkedChipId
        val chip = group.findViewById<Chip>(id)
        return chip?.text?.toString() ?: fallback
    }

    private fun saveVisit() {
        val b = _binding ?: return
        val repo = (activity as? MainActivity)?.repo ?: return
        val typedText = b.actvVisitChemist.text?.toString()?.trim() ?: ""
        val chosen = chemists.firstOrNull {
            it.code == selectedChemistCode || "${it.customerName} (${it.code})" == typedText
        }
        if (chosen == null) {
            Snackbar.make(b.root, "Select a valid chemist first.", Snackbar.LENGTH_SHORT).show()
            return
        }

        val purpose = selectedChipText(b.chipsPurpose, "Order collection")
        val outcome = selectedChipText(b.chipsOutcome, "Order received")
        val orderVal = b.etOrderValue.text?.toString()?.toDoubleOrNull() ?: 0.0
        val nextFup = b.etNextFollowup.text?.toString()?.trim()?.takeIf { it.isNotEmpty() }
        val notes = b.etVisitNotes.text?.toString()?.trim() ?: ""

        val payload = JSONObject()
            .put("visit_date", LocalDate.now().toString())
            .put("customer_code", chosen.code)
            .put("customer_name", chosen.customerName)
            .put("purpose", purpose)
            .put("status", "Completed")
            .put("outcome", outcome)
            .put("order_value", orderVal)
            .put("priority", "Medium")
            .put("notes", notes)
            .put("territory", chosen.territory)
        if (nextFup != null) payload.put("next_followup", nextFup)

        repo.queueOperation("visit", payload)
        b.etVisitNotes.setText("")
        b.etOrderValue.setText("0")
        b.etNextFollowup.setText("")
        Snackbar.make(b.root, "Visit queued in local outbox.", Snackbar.LENGTH_SHORT).show()

        if ((activity as? MainActivity)?.isDeviceOnline() == true) {
            repo.syncNow()
        }
    }
}
