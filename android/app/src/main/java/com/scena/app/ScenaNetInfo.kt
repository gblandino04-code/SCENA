package com.scena.app

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import org.json.JSONArray
import org.json.JSONObject
import java.net.Inet4Address
import java.net.NetworkInterface

/**
 * Elenco delle interfacce IPv4 attive per il backend Python (nome, IP, prefisso, ruolo).
 * Qui non si sceglie nulla: la scelta dell'IP e' in backend/cast/netutil.py.
 */
object ScenaNetInfo {
    @Volatile var appContext: Context? = null

    @JvmStatic
    fun interfacesJson(): String {
        val roles = HashMap<String, String>()
        try {
            val cm = appContext?.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
            if (cm != null) {
                @Suppress("DEPRECATION")
                for (network in cm.allNetworks) {
                    val caps = cm.getNetworkCapabilities(network) ?: continue
                    val name = cm.getLinkProperties(network)?.interfaceName ?: continue
                    roles[name] = when {
                        caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN) -> "mobile"
                        caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> "wifi"
                        caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) -> "wifi"
                        else -> "mobile"
                    }
                }
            }
        } catch (_: Exception) { }

        val out = JSONArray()
        try {
            val all = NetworkInterface.getNetworkInterfaces() ?: return out.toString()
            for (nif in all) {
                if (!nif.isUp || nif.isLoopback) continue
                for (ia in nif.interfaceAddresses) {
                    val addr = ia.address as? Inet4Address ?: continue
                    out.put(
                        JSONObject()
                            .put("name", nif.name)
                            .put("ip", addr.hostAddress)
                            .put("prefix", ia.networkPrefixLength.toInt())
                            // l'hotspot del telefono non compare fra le reti di ConnectivityManager
                            .put("role", roles[nif.name] ?: "hotspot")
                    )
                }
            }
        } catch (_: Exception) { }
        return out.toString()
    }
}
