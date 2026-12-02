package com.celularnopc

import android.content.Context
import android.os.Build
import android.util.DisplayMetrics
import android.view.WindowManager
import java.net.Inet4Address
import java.net.NetworkInterface

object Util {
    /** Tamanho real da tela em pixels (largura, altura), na rotação atual. */
    fun realSize(ctx: Context): Pair<Int, Int> {
        val wm = ctx.getSystemService(Context.WINDOW_SERVICE) as WindowManager
        return if (Build.VERSION.SDK_INT >= 30) {
            val b = wm.maximumWindowMetrics.bounds
            Pair(b.width(), b.height())
        } else {
            val dm = DisplayMetrics()
            @Suppress("DEPRECATION")
            wm.defaultDisplay.getRealMetrics(dm)
            Pair(dm.widthPixels, dm.heightPixels)
        }
    }

    /** Todos os IPv4 do aparelho: (nome da interface, endereço). Wi-Fi costuma ser wlan0, USB tethering rndis0. */
    fun localIps(): List<Pair<String, String>> {
        val res = ArrayList<Pair<String, String>>()
        try {
            for (ni in NetworkInterface.getNetworkInterfaces()) {
                if (!ni.isUp || ni.isLoopback) continue
                for (a in ni.inetAddresses) {
                    if (a is Inet4Address) res.add(Pair(ni.name, a.hostAddress ?: ""))
                }
            }
        } catch (e: Exception) {
        }
        return res
    }
}
