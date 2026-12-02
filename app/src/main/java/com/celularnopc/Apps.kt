package com.celularnopc

import android.content.Context
import android.content.Intent
import android.content.pm.ResolveInfo
import android.graphics.Bitmap
import android.graphics.Canvas
import java.io.ByteArrayOutputStream

/** Lista os apps instalados (com ícone de lançador) para o menu do Modo PC. */
object Apps {
    @Suppress("DEPRECATION")
    fun list(ctx: Context): List<Triple<String, String, ResolveInfo>> {
        val pm = ctx.packageManager
        val i = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        return pm.queryIntentActivities(i, 0)
            .map { Triple(it.loadLabel(pm).toString(), it.activityInfo.packageName, it) }
            .distinctBy { it.second }
            .sortedBy { it.first.lowercase() }
    }

    fun icon(ctx: Context, ri: ResolveInfo): ByteArray {
        val d = ri.loadIcon(ctx.packageManager)
        val bmp = Bitmap.createBitmap(72, 72, Bitmap.Config.ARGB_8888)
        val c = Canvas(bmp)
        d.setBounds(0, 0, 72, 72)
        d.draw(c)
        val bos = ByteArrayOutputStream()
        bmp.compress(Bitmap.CompressFormat.PNG, 100, bos)
        bmp.recycle()
        return bos.toByteArray()
    }
}
