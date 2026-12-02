package com.celularnopc

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ActivityInfo
import android.content.pm.ServiceInfo
import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.Image
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.BatteryManager
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.OutputStream
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.URLDecoder
import java.nio.ByteBuffer

/**
 * Captura a tela, envia ao PC por TCP e recebe os comandos do PC.
 *
 * Celular -> PC: [tipo 1 byte][tamanho 4 bytes big-endian][dados]
 *   tipo 1 = quadro JPEG | 3 = lista de apps (JSON) | 4 = ícone (pacote + 0 + PNG) | 5 = status (JSON)
 * PC -> celular (uma linha de texto por comando, coordenadas 0..1):
 *   TAP x y | GES ms x1 y1 x2 y2.. | DN id x y | MV id x y | UP id | UPALL
 *   KEY nome | TXT texto-urlencoded | CFG qualidade fps escala | APPS | LAUNCH pacote | ORI land|port|auto
 */
class ScreenService : Service() {

    companion object {
        const val PORT = 8765
        @Volatile var running = false
        @Volatile var connected = false
    }

    private var projection: MediaProjection? = null
    private var display: VirtualDisplay? = null
    private var reader: ImageReader? = null
    private var server: ServerSocket? = null
    @Volatile private var client: Socket? = null
    @Volatile private var out: OutputStream? = null
    private val lock = Any()
    private var thread: HandlerThread? = null
    private var handler: Handler? = null
    private val ui = Handler(Looper.getMainLooper())
    private var orientView: View? = null
    @Volatile private var oriMode = "auto"
    @Volatile private var lastJpeg: ByteArray? = null

    @Volatile private var quality = 60
    @Volatile private var minInterval = 33L
    @Volatile private var scalePct = 60
    private var last = 0L

    override fun onBind(intent: Intent?): IBinder? = null

    @Suppress("DEPRECATION")
    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == "STOP") {
            stopSelf()
            return START_NOT_STICKY
        }
        if (running) return START_NOT_STICKY

        val code = intent?.getIntExtra("code", 0) ?: 0
        val data: Intent? = if (Build.VERSION.SDK_INT >= 33) {
            intent?.getParcelableExtra("data", Intent::class.java)
        } else {
            intent?.getParcelableExtra<Intent>("data")
        }
        if (data == null) {
            stopSelf()
            return START_NOT_STICKY
        }

        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel("tela", "Transmissão de tela", NotificationManager.IMPORTANCE_LOW)
        )
        val stop = PendingIntent.getService(
            this, 0, Intent(this, ScreenService::class.java).setAction("STOP"),
            PendingIntent.FLAG_IMMUTABLE
        )
        val n = Notification.Builder(this, "tela")
            .setContentTitle("Celular no PC")
            .setContentText("Transmitindo a tela. Toque aqui para parar.")
            .setSmallIcon(android.R.drawable.ic_menu_camera)
            .setContentIntent(stop)
            .setOngoing(true)
            .build()
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(1, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION)
        } else {
            startForeground(1, n)
        }

        val mpm = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        val proj = mpm.getMediaProjection(code, data)
        projection = proj

        val ht = HandlerThread("captura")
        ht.start()
        thread = ht
        val h = Handler(ht.looper)
        handler = h

        // Android 14 exige registrar o callback antes de criar o VirtualDisplay
        proj.registerCallback(object : MediaProjection.Callback() {
            override fun onStop() {
                stopSelf()
            }
        }, h)

        running = true
        h.post { setup() }
        h.postDelayed(statusTick, 20000)
        Thread { serve() }.start()
        return START_NOT_STICKY
    }

    /** (Re)cria a captura no tamanho atual da tela vezes a escala escolhida. */
    private fun setup() {
        val proj = projection ?: return
        val (rw, rh) = Util.realSize(this)
        val w = maxOf(2, rw * scalePct / 100 / 2 * 2)
        val h = maxOf(2, rh * scalePct / 100 / 2 * 2)
        val r = ImageReader.newInstance(w, h, PixelFormat.RGBA_8888, 2)
        r.setOnImageAvailableListener(listener, handler)
        val dpi = resources.displayMetrics.densityDpi
        val vd = display
        if (vd == null) {
            display = proj.createVirtualDisplay(
                "celularnopc", w, h, dpi,
                DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR, r.surface, null, handler
            )
        } else {
            vd.surface = r.surface
            vd.resize(w, h, dpi)
        }
        reader?.close()
        reader = r
    }

    private val listener = ImageReader.OnImageAvailableListener { r ->
        val img = try {
            r.acquireLatestImage()
        } catch (e: Exception) {
            null
        }
        if (img != null) {
            try {
                frame(img)
            } catch (e: Exception) {
            } finally {
                img.close()
            }
        }
    }

    private fun frame(img: Image) {
        val has = out != null
        val now = SystemClock.elapsedRealtime()
        // sem PC conectado, só atualiza o quadro guardado (no máximo 1 por segundo)
        if (now - last < (if (has) minInterval else 1000L)) return
        last = now

        val p = img.planes[0]
        val w = img.width
        val h = img.height
        val pad = (p.rowStride - p.pixelStride * w) / p.pixelStride
        var bmp = Bitmap.createBitmap(w + pad, h, Bitmap.Config.ARGB_8888)
        bmp.copyPixelsFromBuffer(p.buffer)
        if (pad > 0) {
            val c = Bitmap.createBitmap(bmp, 0, 0, w, h)
            bmp.recycle()
            bmp = c
        }
        val bos = ByteArrayOutputStream(80 * 1024)
        bmp.compress(Bitmap.CompressFormat.JPEG, quality, bos)
        bmp.recycle()
        val d = bos.toByteArray()
        lastJpeg = d
        if (has) sendMsg(1, d)
    }

    private fun sendMsg(type: Int, d: ByteArray) {
        synchronized(lock) {
            val o = out ?: return
            try {
                o.write(ByteBuffer.allocate(5).put(type.toByte()).putInt(d.size).array())
                o.write(d)
                o.flush()
            } catch (e: Exception) {
                closeClient()
            }
        }
    }

    private fun closeClient() {
        try {
            client?.close()
        } catch (e: Exception) {
        }
        val was = out != null
        out = null
        connected = false
        if (was) {
            ControlAccessibilityService.instance?.releaseAll()
            setOrientation("auto")
        }
    }

    private fun serve() {
        try {
            val ss = ServerSocket()
            ss.reuseAddress = true
            ss.bind(InetSocketAddress(PORT))
            server = ss
            while (running) {
                val s = ss.accept()
                s.tcpNoDelay = true
                client = s
                out = s.getOutputStream()
                connected = true
                // manda logo o último quadro, mesmo que a tela esteja parada
                lastJpeg?.let { sendMsg(1, it) }
                handler?.post { sendStatus() }
                try {
                    s.getInputStream().bufferedReader(Charsets.UTF_8).forEachLine { cmd(it) }
                } catch (e: Exception) {
                }
                closeClient()
            }
        } catch (e: Exception) {
        }
    }

    private fun cmd(line: String) {
        try {
            val p = line.trim().split(" ")
            val a = ControlAccessibilityService.instance
            when (p[0]) {
                "TAP" -> a?.gesture(listOf(p[1].toFloat() to p[2].toFloat()), 50L)
                "GES" -> {
                    val pts = ArrayList<Pair<Float, Float>>()
                    var i = 2
                    while (i + 1 < p.size) {
                        pts.add(p[i].toFloat() to p[i + 1].toFloat())
                        i += 2
                    }
                    a?.gesture(pts, p[1].toLong())
                }
                "DN" -> a?.touchDown(p[1].toInt(), p[2].toFloat(), p[3].toFloat())
                "MV" -> a?.touchMove(p[1].toInt(), p[2].toFloat(), p[3].toFloat())
                "UP" -> a?.touchUp(p[1].toInt())
                "UPALL" -> a?.releaseAll()
                "KEY" -> a?.key(p[1])
                "TXT" -> a?.typeText(URLDecoder.decode(p[1], "UTF-8"))
                "APPS" -> Thread { sendApps() }.start()
                "LAUNCH" -> if (a == null || !a.launch(p[1])) launchFallback(p[1])
                "ORI" -> setOrientation(p[1])
                "CFG" -> {
                    quality = p[1].toInt().coerceIn(10, 100)
                    minInterval = 1000L / p[2].toInt().coerceIn(1, 60)
                    val s = p[3].toInt().coerceIn(20, 100)
                    if (s != scalePct) {
                        scalePct = s
                        handler?.post { setup() }
                    }
                }
                else -> {}
            }
        } catch (e: Exception) {
        }
    }

    private fun sendApps() {
        val list = Apps.list(this)
        val arr = JSONArray()
        for (t in list) arr.put(JSONObject().put("n", t.first).put("p", t.second))
        sendMsg(3, arr.toString().toByteArray(Charsets.UTF_8))
        for (t in list) {
            if (out == null) return
            val png = try {
                Apps.icon(this, t.third)
            } catch (e: Exception) {
                continue
            }
            sendMsg(4, t.second.toByteArray(Charsets.UTF_8) + byteArrayOf(0) + png)
        }
    }

    private fun launchFallback(pkg: String) {
        ui.post {
            try {
                val i = packageManager.getLaunchIntentForPackage(pkg) ?: return@post
                i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                startActivity(i)
            } catch (e: Exception) {
            }
        }
    }

    private fun sendStatus(err: String? = null) {
        if (out == null) return
        val i = registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED)) ?: return
        val lvl = i.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
        val sc = i.getIntExtra(BatteryManager.EXTRA_SCALE, 100)
        val st = i.getIntExtra(BatteryManager.EXTRA_STATUS, -1)
        val o = JSONObject()
            .put("bat", if (lvl >= 0) lvl * 100 / sc else -1)
            .put("chg", st == BatteryManager.BATTERY_STATUS_CHARGING || st == BatteryManager.BATTERY_STATUS_FULL)
            .put("acc", ControlAccessibilityService.instance != null)
            .put("ori", oriMode)
        if (err != null) o.put("err", err)
        sendMsg(5, o.toString().toByteArray(Charsets.UTF_8))
    }

    private val statusTick = object : Runnable {
        override fun run() {
            if (running) {
                sendStatus()
                handler?.postDelayed(this, 20000)
            }
        }
    }

    /** Força paisagem/retrato com uma janela invisível (precisa da permissão "exibir sobre outros apps"). */
    private fun setOrientation(mode: String) {
        ui.post {
            val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
            orientView?.let {
                try {
                    wm.removeView(it)
                } catch (e: Exception) {
                }
            }
            orientView = null
            oriMode = "auto"
            if (mode == "auto") return@post
            if (!Settings.canDrawOverlays(this)) {
                sendStatus("overlay")
                return@post
            }
            val v = View(this)
            val lp = WindowManager.LayoutParams(
                1, 1, WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                    WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                    WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
                PixelFormat.TRANSLUCENT
            )
            lp.gravity = Gravity.TOP or Gravity.START
            lp.screenOrientation = if (mode == "land") {
                ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE
            } else {
                ActivityInfo.SCREEN_ORIENTATION_PORTRAIT
            }
            try {
                wm.addView(v, lp)
                orientView = v
                oriMode = mode
            } catch (e: Exception) {
            }
            sendStatus()
        }
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        // girou a tela: recria a captura com o novo tamanho
        handler?.postDelayed({ setup() }, 300)
    }

    override fun onDestroy() {
        running = false
        try {
            orientView?.let { (getSystemService(Context.WINDOW_SERVICE) as WindowManager).removeView(it) }
        } catch (e: Exception) {
        }
        closeClient()
        try {
            server?.close()
        } catch (e: Exception) {
        }
        try {
            display?.release()
        } catch (e: Exception) {
        }
        try {
            reader?.close()
        } catch (e: Exception) {
        }
        try {
            projection?.stop()
        } catch (e: Exception) {
        }
        thread?.quitSafely()
        super.onDestroy()
    }
}
