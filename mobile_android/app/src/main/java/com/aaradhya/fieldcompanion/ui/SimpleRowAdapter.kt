package com.aaradhya.fieldcompanion.ui

import android.view.LayoutInflater
import android.view.ViewGroup
import androidx.recyclerview.widget.DiffUtil
import androidx.recyclerview.widget.ListAdapter
import androidx.recyclerview.widget.RecyclerView
import com.aaradhya.fieldcompanion.databinding.ItemSimpleRowBinding
import com.aaradhya.fieldcompanion.model.SimpleRowItem

class SimpleRowAdapter :
    ListAdapter<SimpleRowItem, SimpleRowAdapter.VH>(DIFF) {

    class VH(val b: ItemSimpleRowBinding) : RecyclerView.ViewHolder(b.root)

    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH {
        val b = ItemSimpleRowBinding.inflate(LayoutInflater.from(parent.context), parent, false)
        return VH(b)
    }

    override fun onBindViewHolder(holder: VH, position: Int) {
        val item = getItem(position)
        holder.b.tvRowTitle.text = item.title
        holder.b.tvRowSub.text = item.subtitle
    }

    companion object {
        private val DIFF = object : DiffUtil.ItemCallback<SimpleRowItem>() {
            override fun areItemsTheSame(a: SimpleRowItem, b: SimpleRowItem) = a.id == b.id
            override fun areContentsTheSame(a: SimpleRowItem, b: SimpleRowItem) = a == b
        }
    }
}
