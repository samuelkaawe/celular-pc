package com.celularnopc

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.Context
import android.content.Intent
import android.graphics.Path
import android.media.AudioManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo

/**
 * Executa no celular o que o PC mandar: toques em tempo real (vários dedos), deslizes,
 * botões do Android, digitação e abertura de apps.
 */
class ControlAccessibilityService : AccessibilityService() {

    companion object {
        @Volatile var instance: ControlAccessibilityService? = null
        private const val TICK = 30L
    }

    private val main = Handler(Looper.getMainLooper())

    override fun onServiceConnected() {
        instance = this
    }

    override fun onUnbind(intent: Intent?): Boolean {
        instance = null
        return super.onUnbind(intent)
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {}

    override fun onInterrupt() {}

    // ------------------------------------------------------------------
    // Toque em tempo real: cada "dedo" (id) é um traço contínuo que vai sendo
    // prolongado a cada ~30 ms enquanto o PC manda DN / MV / UP.
    // ------------------------------------------------------------------
    private class Ptr(var x: Float, var y: Float) {
        val x0 = x
        val y0 = y
        var lx = 0f
        var ly = 0f
        var stroke: GestureDescription.StrokeDescription? = null
        var ending = false
        var dirty = true
    }

    private val ptrs = LinkedHashMap<Int, Ptr>()
    private var busy = false
    private var busySince = 0L

    fun touchDown(id: Int, x: Float, y: Float) {
        main.post {
            val old = ptrs[id]
            if (old == null) {
                ptrs[id] = Ptr(x, y)
            } else if (!old.ending) {
                old.x = x
                old.y = y
                old.dirty = true
            }
            pump()
        }
    }

    fun touchMove(id: Int, x: Float, y: Float) {
        main.post {
            val p = ptrs[id]
            if (p != null && !p.ending) {
                p.x = x
                p.y = y
                p.dirty = true
                pump()
            }
        }
    }

    fun touchUp(id: Int) {
        main.post {
            val p = ptrs[id]
            if (p != null) {
                p.ending = true
                p.dirty = true
                pump()
            }
        }
    }

    fun releaseAll() {
        main.post {
            for (p in ptrs.values) {
                p.ending = true
                p.dirty = true
            }
            pump()
        }
    }

    private fun pump() {
        if (busy && SystemClock.elapsedRealtime() - busySince > 1500) busy = false
        if (busy) return
        if (ptrs.values.none { it.dirty }) return
        dispatchTouches()
    }

    private fun dispatchTouches() {
        val (w, h) = Util.realSize(this)
        val b = GestureDescription.Builder()
        val ended = ArrayList<Int>()
        var n = 0
        for ((id, p) in ptrs) {
            if (n >= 9) break
            val px = p.x.coerceIn(0f, 1f) * (w - 1)
            val py = p.y.coerceIn(0f, 1f) * (h - 1)
            val path = Path()
            val prev = p.stroke
            val st: GestureDescription.StrokeDescription
            if (prev == null) {
                val x0 = p.x0.coerceIn(0f, 1f) * (w - 1)
                val y0 = p.y0.coerceIn(0f, 1f) * (h - 1)
                path.moveTo(x0, y0)
                if (px != x0 || py != y0) path.lineTo(px, py)
                st = GestureDescription.StrokeDescription(path, 0L, if (p.ending) 60L else TICK, !p.ending)
            } else {
                path.moveTo(p.lx, p.ly)
                if (px != p.lx || py != p.ly) path.lineTo(px, py)
                st = prev.continueStroke(path, 0L, TICK, !p.ending)
            }
            b.addStroke(st)
            p.stroke = st
            p.lx = px
            p.ly = py
            p.dirty = false
            if (p.ending) ended.add(id)
            n++
        }
        if (n == 0) return
        busy = true
        busySince = SystemClock.elapsedRealtime()
        val ok = try {
            dispatchGesture(b.build(), object : AccessibilityService.GestureResultCallback() {
                override fun onCompleted(gestureDescription: GestureDescription?) {
                    main.post {
                        for (id in ended) ptrs.remove(id)
                        busy = false
                        pump()
                    }
                }

                override fun onCancelled(gestureDescription: GestureDescription?) {
                    main.post {
                        ptrs.clear()
                        busy = false
                    }
                }
            }, null)
        } catch (e: Exception) {
            false
        }
        if (!ok) {
            ptrs.clear()
            busy = false
        }
    }

    // ------------------------------------------------------------------
    // Gestos de uma vez só (toque, toque longo, deslize, rolagem)
    // ------------------------------------------------------------------
    fun gesture(pts: List<Pair<Float, Float>>, dur: Long) {
        if (pts.isEmpty()) return
        main.post {
            val (w, h) = Util.realSize(this)
            val path = Path()
            pts.forEachIndexed { i, pt ->
                val x = pt.first.coerceIn(0f, 1f) * (w - 1)
                val y = pt.second.coerceIn(0f, 1f) * (h - 1)
                if (i == 0) path.moveTo(x, y) else path.lineTo(x, y)
            }
            val d = dur.coerceIn(1L, 10000L)
            val g = GestureDescription.Builder()
                .addStroke(GestureDescription.StrokeDescription(path, 0L, d))
                .build()
            dispatchGesture(g, null, null)
        }
    }

    // ------------------------------------------------------------------
    // Botões do Android, digitação e apps
    // ------------------------------------------------------------------
    fun key(name: String) {
        main.post {
            when (name) {
                "back" -> performGlobalAction(GLOBAL_ACTION_BACK)
                "home" -> performGlobalAction(GLOBAL_ACTION_HOME)
                "recents" -> performGlobalAction(GLOBAL_ACTION_RECENTS)
                "notifications" -> performGlobalAction(GLOBAL_ACTION_NOTIFICATIONS)
                "lock" -> performGlobalAction(GLOBAL_ACTION_LOCK_SCREEN)
                "screenshot" -> performGlobalAction(GLOBAL_ACTION_TAKE_SCREENSHOT)
                "volup" -> volume(AudioManager.ADJUST_RAISE)
                "voldown" -> volume(AudioManager.ADJUST_LOWER)
                "enter" -> {
                    val n = input()
                    if (n != null && Build.VERSION.SDK_INT >= 30) {
                        n.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.id)
                    }
                }
                "backspace" -> {
                    val n = input()
                    if (n != null) {
                        val t = current(n)
                        if (t.isNotEmpty()) setText(n, t.dropLast(1))
                    }
                }
                else -> {}
            }
        }
    }

    /** Acrescenta texto no campo que estiver com o cursor. */
    fun typeText(t: String) {
        main.post {
            val n = input()
            if (n != null) setText(n, current(n) + t)
        }
    }

    /** Abre um app pelo nome do pacote. Devolve false se não conseguiu. */
    fun launch(pkg: String): Boolean {
        val i = packageManager.getLaunchIntentForPackage(pkg) ?: return false
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED)
        main.post {
            try {
                startActivity(i)
            } catch (e: Exception) {
            }
        }
        return true
    }

    private fun volume(dir: Int) {
        val am = getSystemService(Context.AUDIO_SERVICE) as AudioManager
        am.adjustStreamVolume(AudioManager.STREAM_MUSIC, dir, AudioManager.FLAG_SHOW_UI)
    }

    private fun input(): AccessibilityNodeInfo? {
        val root = rootInActiveWindow ?: return null
        return root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
    }

    private fun current(n: AccessibilityNodeInfo): String {
        n.refresh()
        return if (n.isShowingHintText) "" else (n.text?.toString() ?: "")
    }

    private fun setText(n: AccessibilityNodeInfo, s: String) {
        val b = Bundle()
        b.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, s)
        n.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, b)
        val sel = Bundle()
        sel.putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_START_INT, s.length)
        sel.putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_END_INT, s.length)
        n.performAction(AccessibilityNodeInfo.ACTION_SET_SELECTION, sel)
    }
}
