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

    override fun load() {
        super.load()
        val intent = Intent(context, ScenaBackendService::class.java)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            context.startForegroundService(intent)
        } else {
            context.startService(intent)
        }
    }

    @PluginMethod
    fun getBackendInfo(call: PluginCall) {
        val ret = JSObject()
        ret.put("ok", true)
        ret.put("baseUrl", "http://127.0.0.1:${ScenaBackendService.backendPort}")
        ret.put("token", ScenaBackendService.backendToken)
        ret.put("platform", "android")
        ret.put("ready", ScenaBackendService.isRunning)
        call.resolve(ret)
    }
}
