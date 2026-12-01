package com.aaradhya.fieldcompanion.sync

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities

class NetworkMonitor(
    context: Context,
    private val onStatusChanged: (Boolean) -> Unit
) {
    private val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager

    private val callback = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            onStatusChanged(isOnline())
        }

        override fun onLost(network: Network) {
            onStatusChanged(isOnline())
        }

        override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) {
            onStatusChanged(isOnline())
        }
    }

    fun isOnline(): Boolean {
        val net = cm.activeNetwork ?: return false
        val caps = cm.getNetworkCapabilities(net) ?: return false
        return caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
    }

    fun register() {
        cm.registerDefaultNetworkCallback(callback)
    }

    fun unregister() {
        try {
            cm.unregisterNetworkCallback(callback)
        } catch (_: Exception) {
        }
    }
}
