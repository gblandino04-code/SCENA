package com.scena.app

import android.content.Intent
import android.os.Build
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
}
