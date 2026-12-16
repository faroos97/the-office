package dev.theoffice.brain

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import java.io.IOException
import java.net.HttpURLConnection
import java.net.Inet4Address
import java.net.Inet6Address
import java.net.InetAddress
import java.net.Proxy
import java.net.URL

/** Nothing has left the phone when this is thrown. The message is shown as it is. */
class NotSent(val why: String) : IOException(why)

/** The only way out of the app: the PC, by its tailnet name, through Tailscale, over HTTPS. */
object Tailnet {
    const val PORT = 8445
    private val label = Regex("[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")

    /** "name.tailnet.ts.net:port" from what was typed or pasted, or null. */
    fun address(raw: String, dev: String = Dev.HOST): String? {
        val text = raw.filterNot { it.isWhitespace() || it.isISOControl() || it.category == CharCategory.FORMAT }
            .lowercase().removePrefix("https://").trimEnd('/')
        val host = text.substringBefore(':')
        val port = if (':' in text) text.substringAfter(':').toIntOrNull() ?: return null else PORT
        if (port !in 1..65535) return null
        val parts = host.split('.')
        val ok = host.endsWith(".ts.net") && parts.size >= 4 && parts.all { label.matches(it) }
        return if (ok || (dev.isNotEmpty() && host == dev)) "$host:$port" else null
    }

    /** 100.64.0.0/10 or fd7a:115c:a1e0::/48, the addresses Tailscale gives. */
    fun isTailnet(a: InetAddress): Boolean {
        val b = a.address.map { it.toInt() and 0xff }
        return when (a) {
            is Inet4Address -> b[0] == 100 && b[1] in 64..127
            is Inet6Address -> b.take(6) == listOf(0xfd, 0x7a, 0x11, 0x5c, 0xa1, 0xe0)
            else -> false
        }
    }

    /**
     * Opens a connection bound to the Tailscale network, name lookup included. Mobile carriers
     * also use 100.64.0.0/10, so with Tailscale off nothing may try another network.
     */
    fun open(context: Context, address: String, path: String): HttpURLConnection {
        val host = address.substringBefore(':')
        if (Dev.HOST.isNotEmpty() && host == Dev.HOST) {
            return URL("http://$address$path").openConnection(Proxy.NO_PROXY) as HttpURLConnection
        }
        val net = vpn(context) ?: throw NotSent("Tailscale est éteint sur ce téléphone.")
        val found = try {
            net.getAllByName(host)
        } catch (e: IOException) {
            throw NotSent("Tailscale ne trouve pas le PC.")
        }
        if (found.isEmpty() || !found.all(::isTailnet)) {
            throw NotSent("Cette adresse ne mène pas à ton réseau Tailscale.")
        }
        return net.openConnection(URL("https://$address$path"), Proxy.NO_PROXY) as HttpURLConnection
    }

    @Suppress("DEPRECATION")        // the callback API cannot answer "which one, now"
    private fun vpn(context: Context): Network? {
        val cm = context.getSystemService(ConnectivityManager::class.java)
        return cm.allNetworks.firstOrNull { n ->
            cm.getNetworkCapabilities(n)?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true &&
                cm.getLinkProperties(n)?.linkAddresses.orEmpty().any { isTailnet(it.address) }
        }
    }
}
