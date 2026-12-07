package com.scena.app

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.ActivityInfo
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.WindowManager
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import com.getcapacitor.JSObject
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin

@CapacitorPlugin(name = "ScenaBridge")
class ScenaBridgePlugin : Plugin() {

    private fun ensureServiceStarted() {
        if (ScenaBackendService.isRunning || ScenaBackendService.isReady) return
        val intent = Intent(context, ScenaBackendService::class.java)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            context.startForegroundService(intent)
        } else {
            context.startService(intent)
        }
    }

    override fun load() {
        super.load()
        ensureServiceStarted()
    }

    @PluginMethod
    fun getBackendInfo(call: PluginCall) {
        if (!ScenaBackendService.isRunning && !ScenaBackendService.isReady && ScenaBackendService.lastError == null) {
            ensureServiceStarted()
        }
        val ret = JSObject()
        val port = ScenaBackendService.backendPort
        ret.put("ok", ScenaBackendService.isReady && port > 0)
        ret.put("baseUrl", if (port > 0) "http://127.0.0.1:$port" else "")
        ret.put("port", port)
        ret.put("token", ScenaBackendService.backendToken)
        ret.put("python", "chaquopy-${ScenaBackendService.pythonVersion}")
        ret.put("platform", "android")
        ret.put("ready", ScenaBackendService.isReady)
        ret.put("error", ScenaBackendService.lastError ?: "")
        call.resolve(ret)
    }

    @PluginMethod
    fun restartBackend(call: PluginCall) {
        ScenaBackendService.lastError = null
        ensureServiceStarted()
        val ret = JSObject()
        ret.put("ok", true)
        call.resolve(ret)
    }

    @PluginMethod
    fun openExternal(call: PluginCall) {
        val url = call.getString("url")?.trim() ?: ""
        if (!url.startsWith("http://") && !url.startsWith("https://")) {
            val ret = JSObject()
            ret.put("ok", false)
            call.resolve(ret)
            return
        }
        try {
            // Apre nel browser di sistema / Chrome Custom Tab (MAI nella WebView incorporata per evitare Google disallowed_useragent)
            val uri = Uri.parse(url)
            val act = activity
            val customTabExtras = Bundle().apply {
                putBinder("android.support.customtabs.extra.SESSION", null)
            }
            val intent = Intent(Intent.ACTION_VIEW, uri).apply {
                putExtras(customTabExtras)
                if (act == null) {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
            }
            if (act != null) {
                act.startActivity(intent)
            } else {
                context.startActivity(intent)
            }
            val ret = JSObject()
            ret.put("ok", true)
            ret.put("mode", "custom_tab_or_system_browser")
            call.resolve(ret)
        } catch (e: Exception) {
            val ret = JSObject()
            ret.put("ok", false)
            ret.put("error", e.message ?: "openExternal failed")
            call.resolve(ret)
        }
    }

    @PluginMethod
    fun copyText(call: PluginCall) {
        val text = call.getString("text") ?: ""
        val act = activity
        if (act == null) {
            val ret = JSObject()
            ret.put("ok", false)
            call.resolve(ret)
            return
        }
        act.runOnUiThread {
            try {
                val cm = act.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                cm.setPrimaryClip(ClipData.newPlainText("SCENA", text))
                val ret = JSObject()
                ret.put("ok", true)
                call.resolve(ret)
            } catch (e: Exception) {
                val ret = JSObject()
                ret.put("ok", false)
                ret.put("error", e.message ?: "copyText failed")
                call.resolve(ret)
            }
        }
    }

    @PluginMethod
    fun setFullscreen(call: PluginCall) {
        val fullscreen = call.getBoolean("fullscreen") ?: false
        val landscape = call.getBoolean("landscape") ?: fullscreen
        val act = activity
        if (act == null) {
            call.resolve(JSObject().put("ok", false))
            return
        }
        act.runOnUiThread {
            try {
                val window = act.window
                val controller = WindowCompat.getInsetsController(window, window.decorView)
                if (fullscreen) {
                    controller.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                    controller.hide(WindowInsetsCompat.Type.systemBars())
                    if (landscape) {
                        act.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
                    }
                    window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                } else {
                    controller.show(WindowInsetsCompat.Type.systemBars())
                    act.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
                }
                call.resolve(JSObject().put("ok", true).put("fullscreen", fullscreen))
            } catch (e: Exception) {
                call.resolve(JSObject().put("ok", false).put("error", e.message ?: "setFullscreen failed"))
            }
        }
    }

    @PluginMethod
    fun setKeepScreenOn(call: PluginCall) {
        val enabled = call.getBoolean("enabled") ?: false
        val act = activity
        if (act == null) {
            call.resolve(JSObject().put("ok", false))
            return
        }
        act.runOnUiThread {
            try {
                if (enabled) {
                    act.window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                } else {
                    act.window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                }
                call.resolve(JSObject().put("ok", true).put("enabled", enabled))
            } catch (e: Exception) {
                call.resolve(JSObject().put("ok", false))
            }
        }
    }
}
