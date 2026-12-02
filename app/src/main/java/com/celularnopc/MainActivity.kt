package com.celularnopc

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

class MainActivity : Activity() {

    private lateinit var info: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        if (Build.VERSION.SDK_INT >= 33) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 2)
        }

        val pad = (20 * resources.displayMetrics.density).toInt()
        val root = LinearLayout(this)
        root.orientation = LinearLayout.VERTICAL
        root.setPadding(pad, pad, pad, pad)
        root.setBackgroundColor(Color.parseColor("#12161C"))

        fun label(s: String, size: Float, color: String): TextView {
            val t = TextView(this)
            t.text = s
            t.textSize = size
            t.setTextColor(Color.parseColor(color))
            t.setPadding(0, pad / 2, 0, pad / 2)
            return t
        }

        fun button(s: String, onClick: () -> Unit): Button {
            val b = Button(this)
            b.text = s
            b.isAllCaps = false
            b.setOnClickListener { onClick() }
            return b
        }

        root.addView(label("Celular no PC", 26f, "#FFFFFF"))
        info = label("", 16f, "#B8C4D0")
        root.addView(info)

        root.addView(button("1. Ativar controle (Acessibilidade)") {
            startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
        })
        root.addView(button("2. Iniciar transmissão da tela") { requestCapture() })
        root.addView(button("3. Permitir sobreposição (Modo PC em paisagem)") {
            startActivity(
                Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName"))
            )
        })
        root.addView(button("Parar transmissão") {
            startService(Intent(this, ScreenService::class.java).setAction("STOP"))
            info.postDelayed({ refresh() }, 600)
        })
        root.addView(
            label(
                "Pelo cabo USB, o programa do PC faz os passos 1 a 3 sozinho " +
                    "(ative a Depuração USB em Opções do desenvolvedor). " +
                    "Se o Android bloquear a Acessibilidade (\"configurações restritas\"): " +
                    "Configurações > Apps > Celular no PC > menu ⋮ > Permitir configurações restritas.",
                13f, "#7C8794"
            )
        )

        val sv = ScrollView(this)
        sv.setBackgroundColor(Color.parseColor("#12161C"))
        sv.addView(root)
        setContentView(sv)
        handleIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIntent(intent)
    }

    /** O PC pode abrir o app já pedindo a captura (adb ... --ez autostart true). */
    private fun handleIntent(i: Intent?) {
        if (i?.getBooleanExtra("autostart", false) == true && !ScreenService.running) requestCapture()
    }

    private fun requestCapture() {
        val m = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        startActivityForResult(m.createScreenCaptureIntent(), 1)
    }

    override fun onResume() {
        super.onResume()
        refresh()
    }

    private fun refresh() {
        val acc = if (ControlAccessibilityService.instance != null) "✅ Controle ativo" else "❌ Controle desativado (passo 1)"
        val tr = if (ScreenService.running) "✅ Transmitindo" else "⏹ Transmissão parada (passo 2)"
        val ov = if (Settings.canDrawOverlays(this)) "✅ Sobreposição permitida" else "⚠ Sobreposição não permitida (passo 3, opcional)"
        val ips = Util.localIps().joinToString("\n") { "${it.first}: ${it.second}" }.ifEmpty { "sem rede" }
        info.text = "$acc\n$tr\n$ov\n\nNo PC, conecte em um destes IPs (porta ${ScreenService.PORT}):\n$ips"
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == 1 && resultCode == RESULT_OK && data != null) {
            val i = Intent(this, ScreenService::class.java)
                .putExtra("code", resultCode)
                .putExtra("data", data)
            startForegroundService(i)
            info.postDelayed({ refresh() }, 800)
            // sai da frente para o PC mostrar a tela inicial e não este app
            moveTaskToBack(true)
        }
    }
}
