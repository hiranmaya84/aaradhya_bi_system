package com.aaradhya.fieldcompanion.ui

import android.app.DatePickerDialog
import android.os.Bundle
import android.text.InputType
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.ArrayAdapter
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.Spinner
import androidx.fragment.app.Fragment
import androidx.recyclerview.widget.DiffUtil
import androidx.recyclerview.widget.ItemTouchHelper
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.ListAdapter
import androidx.recyclerview.widget.RecyclerView
import com.aaradhya.fieldcompanion.data.MobileDbHelper
import com.aaradhya.fieldcompanion.databinding.FragmentFollowupsBinding
import com.aaradhya.fieldcompanion.databinding.ItemFollowupBinding
import com.aaradhya.fieldcompanion.model.AssignedActionItem
import com.aaradhya.fieldcompanion.model.ChemistItem
import com.aaradhya.fieldcompanion.model.CommitmentItem
import com.aaradhya.fieldcompanion.model.FollowupItem
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.snackbar.Snackbar
import org.json.JSONObject
import java.time.LocalDate
import java.util.Calendar

class FollowupsFragment : Fragment() {
    private var _binding: FragmentFollowupsBinding? = null
    private val binding get() = _binding!!
    private lateinit var actionAdapter: ActionAdapter
    private lateinit var fupAdapter: FollowupAdapter
    private lateinit var commAdapter: CommitmentAdapter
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
        actionAdapter = ActionAdapter { item -> completeAction(item) }
        fupAdapter = FollowupAdapter { item -> showUpdateFollowupDialog(item) }
        commAdapter = CommitmentAdapter { item -> showUpdateCommitmentDialog(item) }
        binding.rvActions.layoutManager = LinearLayoutManager(requireContext())
        binding.rvActions.adapter = actionAdapter
        ItemTouchHelper(object : ItemTouchHelper.SimpleCallback(0, ItemTouchHelper.RIGHT) {
            override fun onMove(
                rv: RecyclerView,
                vh: RecyclerView.ViewHolder,
                target: RecyclerView.ViewHolder
            ): Boolean = false

            override fun onSwiped(vh: RecyclerView.ViewHolder, direction: Int) {
                val pos = vh.bindingAdapterPosition
                val item = actionAdapter.currentList.getOrNull(pos) ?: return
                vh.itemView.performHapticFeedback(android.view.HapticFeedbackConstants.CONFIRM)
                completeAction(item)
            }
        }).attachToRecyclerView(binding.rvActions)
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

        val acts = pack?.assignedActions ?: emptyList()
        b.tvNoActions.visibility = if (acts.isEmpty()) View.VISIBLE else View.GONE
        actionAdapter.submitList(acts)

        val fups = pack?.openFollowups ?: emptyList()
        b.tvNoFollowups.visibility = if (fups.isEmpty()) View.VISIBLE else View.GONE
        fupAdapter.submitList(fups)

        commAdapter.submitList(pack?.openCommitments ?: emptyList())
    }

    private fun completeAction(item: AssignedActionItem) {
        val repo = (activity as? MainActivity)?.repo ?: return
        val closureOpts = listOf(
            "Customer Not Available",
            "Order Promise",
            "Order Given",
            "Payment Promise",
            "No business discussion",
            "Missed visit"
        )
        val density = resources.displayMetrics.density
        val pad = (18 * density).toInt()
        val container = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, (10 * density).toInt(), pad, (4 * density).toInt())
        }
        val spClosure = Spinner(requireContext()).apply {
            adapter = ArrayAdapter(requireContext(), android.R.layout.simple_spinner_dropdown_item, closureOpts)
        }
        val nextDueEt = EditText(requireContext()).apply {
            hint = "Promise / Next Due Date (for Payment Promise / Missed visit)"
            isFocusable = false
            setOnClickListener {
                val cal = Calendar.getInstance()
                DatePickerDialog(
                    requireContext(),
                    { _, y, m, d -> setText(String.format("%04d-%02d-%02d", y, m + 1, d)) },
                    cal.get(Calendar.YEAR),
                    cal.get(Calendar.MONTH),
                    cal.get(Calendar.DAY_OF_MONTH)
                ).show()
            }
        }
        val notesEt = EditText(requireContext()).apply {
            hint = "Closure remark"
            setText(item.notes)
        }
        container.addView(spClosure)
        container.addView(nextDueEt)
        container.addView(notesEt)

        MaterialAlertDialogBuilder(requireContext())
            .setTitle("Close Task: ${item.customerName}")
            .setView(container)
            .setNegativeButton("Cancel", null)
            .setPositiveButton("Complete Task") { _, _ ->
                val out = spClosure.selectedItem?.toString() ?: "Order Given"
                val nextDue = nextDueEt.text?.toString()?.trim() ?: ""
                if ((out == "Payment Promise" || out == "Missed visit") && nextDue.isBlank()) {
                    _binding?.root?.let {
                        Snackbar.make(it, "Please pick a Promise / Next Due Date for $out.", Snackbar.LENGTH_LONG).show()
                    }
                    return@setPositiveButton
                }
                val payload = JSONObject()
                    .put("action_id", item.actionId)
                    .put("status", "Completed")
                    .put("outcome", out)
                    .put("notes", notesEt.text?.toString()?.trim()?.ifBlank { out } ?: out)
                if (nextDue.isNotBlank()) {
                    payload.put("next_due_date", nextDue)
                }
                repo.queueOperation("action_update", payload)
                _binding?.root?.let {
                    val msg = if (nextDue.isNotBlank()) {
                        "Task #${item.actionId} closed ($out); Pending follow-up reassigned for $nextDue."
                    } else {
                        "Task #${item.actionId} closed ($out)."
                    }
                    Snackbar.make(it, msg, Snackbar.LENGTH_SHORT).show()
                }
                if ((activity as? MainActivity)?.isDeviceOnline() == true) repo.syncNow()
            }
            .show()
    }

    private fun showUpdateFollowupDialog(item: FollowupItem) {
        val repo = (activity as? MainActivity)?.repo ?: return
        val density = resources.displayMetrics.density
        val pad = (18 * density).toInt()
        val container = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, (10 * density).toInt(), pad, (4 * density).toInt())
        }
        val statusOpts = listOf("Completed", "In Progress", "Pending", "Cancelled")
        val spinner = Spinner(requireContext()).apply {
            adapter = ArrayAdapter(requireContext(), android.R.layout.simple_spinner_dropdown_item, statusOpts)
            val idx = statusOpts.indexOf(item.status)
            if (idx >= 0) setSelection(idx)
        }
        val dateEt = EditText(requireContext()).apply {
            hint = "Follow-up Date (YYYY-MM-DD)"
            setText(item.followupDate)
            isFocusable = false
            isClickable = true
            setOnClickListener {
                val cal = Calendar.getInstance()
                DatePickerDialog(
                    requireContext(),
                    { _, y, m, d -> setText(String.format("%04d-%02d-%02d", y, m + 1, d)) },
                    cal.get(Calendar.YEAR),
                    cal.get(Calendar.MONTH),
                    cal.get(Calendar.DAY_OF_MONTH)
                ).show()
            }
        }
        val notesEt = EditText(requireContext()).apply {
            hint = "Remark / outcome"
            setText(item.notes)
        }
        container.addView(spinner)
        container.addView(dateEt)
        container.addView(notesEt)

        MaterialAlertDialogBuilder(requireContext())
            .setTitle("Follow-up: ${item.customerName}")
            .setView(container)
            .setNegativeButton("Cancel", null)
            .setPositiveButton("Save Update") { _, _ ->
                val newSt = spinner.selectedItem?.toString() ?: "Completed"
                val newDt = dateEt.text?.toString()?.trim()?.ifBlank { item.followupDate } ?: item.followupDate
                val newNotes = notesEt.text?.toString()?.trim() ?: ""
                val payload = JSONObject()
                    .put("followup_id", item.followupId)
                    .put("status", newSt)
                    .put("followup_date", newDt)
                    .put("notes", newNotes)
                repo.queueOperation("followup_update", payload)
                _binding?.root?.let {
                    Snackbar.make(it, "Follow-up #${item.followupId} queued ($newSt).", Snackbar.LENGTH_SHORT).show()
                }
                if ((activity as? MainActivity)?.isDeviceOnline() == true) repo.syncNow()
            }
            .show()
    }

    private fun showUpdateCommitmentDialog(item: CommitmentItem) {
        val repo = (activity as? MainActivity)?.repo ?: return
        val statusOpts = (repo.cachedPack?.commitmentStatusOptions ?: listOf("Fulfilled", "Rescheduled", "Broken", "Cancelled", "Open"))
            .filter { it != "Open" } + listOf("Open")
        val density = resources.displayMetrics.density
        val pad = (18 * density).toInt()
        val container = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, (10 * density).toInt(), pad, (4 * density).toInt())
        }
        val spinner = Spinner(requireContext()).apply {
            adapter = ArrayAdapter(requireContext(), android.R.layout.simple_spinner_dropdown_item, statusOpts)
        }
        val amtEt = EditText(requireContext()).apply {
            hint = "Actual Received INR"
            inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL
            setText(item.promisedAmount.toString())
        }
        val notesEt = EditText(requireContext()).apply {
            hint = "Collection remark / UTR"
            setText(item.notes)
        }
        container.addView(spinner)
        container.addView(amtEt)
        container.addView(notesEt)

        MaterialAlertDialogBuilder(requireContext())
            .setTitle("Commitment: ${item.accountName}")
            .setView(container)
            .setNegativeButton("Cancel", null)
            .setPositiveButton("Update") { _, _ ->
                val newSt = spinner.selectedItem?.toString() ?: "Fulfilled"
                val recAmt = amtEt.text?.toString()?.toDoubleOrNull() ?: 0.0
                val notes = notesEt.text?.toString()?.trim() ?: ""
                val payload = JSONObject()
                    .put("commitment_id", item.commitmentId)
                    .put("status", newSt)
                    .put("actual_received_amount", recAmt)
                    .put("actual_received_date", LocalDate.now().toString())
                    .put("notes", notes)
                repo.queueOperation("commitment_update", payload)
                _binding?.root?.let {
                    Snackbar.make(it, "Commitment #${item.commitmentId} queued as $newSt.", Snackbar.LENGTH_SHORT).show()
                }
                if ((activity as? MainActivity)?.isDeviceOnline() == true) repo.syncNow()
            }
            .show()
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

    private class ActionAdapter(private val onComplete: (AssignedActionItem) -> Unit) :
        ListAdapter<AssignedActionItem, ActionAdapter.VH>(DIFF) {

        class VH(val b: ItemFollowupBinding) : RecyclerView.ViewHolder(b.root)

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH =
            VH(ItemFollowupBinding.inflate(LayoutInflater.from(parent.context), parent, false))

        override fun onBindViewHolder(holder: VH, position: Int) {
            val a = getItem(position)
            holder.b.tvFupChemist.text = "${a.customerName} (${a.customerCode})"
            holder.b.tvFupPrio.text = "${a.priority} • ${a.status}"
            holder.b.tvFupMeta.text = "${a.actionCategory} • Due ${a.dueDate.ifBlank { "-" }}\n${a.suggestedAction}"
            holder.b.btnFupComplete.setOnClickListener { onComplete(a) }
        }

        companion object {
            private val DIFF = object : DiffUtil.ItemCallback<AssignedActionItem>() {
                override fun areItemsTheSame(a: AssignedActionItem, b: AssignedActionItem) = a.actionId == b.actionId
                override fun areContentsTheSame(a: AssignedActionItem, b: AssignedActionItem) = a == b
            }
        }
    }

    private class FollowupAdapter(private val onComplete: (FollowupItem) -> Unit) :
        ListAdapter<FollowupItem, FollowupAdapter.VH>(DIFF) {

        class VH(val b: ItemFollowupBinding) : RecyclerView.ViewHolder(b.root)

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH =
            VH(ItemFollowupBinding.inflate(LayoutInflater.from(parent.context), parent, false))

        override fun onBindViewHolder(holder: VH, position: Int) {
            val f = getItem(position)
            holder.b.tvFupChemist.text = f.customerName
            holder.b.tvFupPrio.text = "${f.priority} • ${f.status}"
            holder.b.tvFupMeta.text = "Due ${f.followupDate} • ${f.assignedTo}\n${f.notes.ifBlank { "No remarks" }}"
            holder.b.btnFupComplete.text = "Update / Close"
            holder.b.btnFupComplete.setOnClickListener { onComplete(f) }
        }

        companion object {
            private val DIFF = object : DiffUtil.ItemCallback<FollowupItem>() {
                override fun areItemsTheSame(a: FollowupItem, b: FollowupItem) = a.followupId == b.followupId
                override fun areContentsTheSame(a: FollowupItem, b: FollowupItem) = a == b
            }
        }
    }

    private class CommitmentAdapter(private val onUpdate: (CommitmentItem) -> Unit) :
        ListAdapter<CommitmentItem, CommitmentAdapter.VH>(DIFF) {

        class VH(val b: ItemFollowupBinding) : RecyclerView.ViewHolder(b.root)

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH =
            VH(ItemFollowupBinding.inflate(LayoutInflater.from(parent.context), parent, false))

        override fun onBindViewHolder(holder: VH, position: Int) {
            val c = getItem(position)
            holder.b.tvFupChemist.text = "${c.accountName} (${c.accountCode})"
            holder.b.tvFupPrio.text = c.status
            holder.b.tvFupMeta.text =
                "Promised ${c.promisedDate} • ${MobileDbHelper.formatInr(c.promisedAmount)}" +
                if (c.notes.isNotBlank()) "\n${c.notes}" else ""
            holder.b.btnFupComplete.text = "Update Status"
            holder.b.btnFupComplete.setOnClickListener { onUpdate(c) }
        }

        companion object {
            private val DIFF = object : DiffUtil.ItemCallback<CommitmentItem>() {
                override fun areItemsTheSame(a: CommitmentItem, b: CommitmentItem) = a.commitmentId == b.commitmentId
                override fun areContentsTheSame(a: CommitmentItem, b: CommitmentItem) = a == b
            }
        }
    }
}
