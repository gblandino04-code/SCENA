package com.scena.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.wifi.WifiManager
import android.os.Build
import android.os.IBinder
import android.util.Log
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.io.File
import java.util.UUID
import kotlin.concurrent.thread

/**
 * Foreground Service (Android 14+ mediaPlayback compliant) che avvia ScenaBackendServer
 * su 127.0.0.1 con porta effimera reale restituita da start(), percorsi scrivibili in filesDir
 * e WifiManager.MulticastLock per scoperta TV DLNA/SSDP/mDNS.
 */
class ScenaBackendService : Service() {

    companion object {
        private const val TAG = "ScenaBackend"
        const val CHANNEL_ID = "scena_backend_channel"
        const val NOTIF_ID = 2101
        @Volatile var backendPort: Int = 0
        @Volatile var backendToken: String = UUID.randomUUID().toString().replace("-", "")
        @Volatile var isRunning: Boolean = false
        @Volatile var isReady: Boolean = false
        @Volatile var lastError: String? = null
        @Volatile var pythonVersion: String = "3.12"
    }

    private var multicastLock: WifiManager.MulticastLock? = null
    private var serverInstance: PyObject? = null

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
        val notif = buildNotification()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK)
        } else {
            startForeground(NOTIF_ID, notif)
        }
        acquireMulticastLock()
        startPythonBackend()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        startPythonBackend()
        return START_STICKY
    }

    private fun acquireMulticastLock() {
        try {
            val wifi = applicationContext.getSystemService(Context.WIFI_SERVICE) as WifiManager
            multicastLock = wifi.createMulticastLock("scena_cast_multicast").apply {
                setReferenceCounted(false)
                acquire()
            }
        } catch (_: Exception) { }
    }

    private fun startPythonBackend() {
        if (isRunning || isReady) return
        isRunning = true
        lastError = null
        thread(name = "scena-python-backend", isDaemon = true) {
            try {
                if (!Python.isStarted()) {
                    Python.start(AndroidPlatform(applicationContext))
                }
                val py = Python.getInstance()

                // Directory scrivibili nella memoria interna dell'app (evita scritture negli asset read-only)
                val dataDir = File(filesDir, "data").apply { mkdirs() }
                val modulesDir = File(filesDir, "modules").apply { mkdirs() }
                val configPath = File(filesDir, "config.local.json")

                val osMod = py.getModule("os")
                val env = osMod["environ"]
                env?.callAttr("__setitem__", "SCENA_BACKEND_TOKEN", backendToken)
                env?.callAttr("__setitem__", "SCENA_DATA_DIR", dataDir.absolutePath)
                env?.callAttr("__setitem__", "SCENA_MODULES_DIR", modulesDir.absolutePath)
                env?.callAttr("__setitem__", "SCENA_CONFIG_PATH", configPath.absolutePath)
                env?.callAttr("__setitem__", "SCENA_CORE_VERSION", "2.3.5")
                env?.callAttr("__setitem__", "SCENA_MOBILE", "android")

                val serverMod = py.getModule("backend.server")
                val srvCls = serverMod["ScenaBackendServer"]
                    ?: throw IllegalStateException("ScenaBackendServer non trovato in backend.server")
                val srv = srvCls.call(backendToken, "127.0.0.1", 0)
                val actualPort = srv.callAttr("start").toInt()
                if (actualPort <= 0) {
                    throw IllegalStateException("Porta backend non valida: $actualPort")
                }

                serverInstance = srv
                backendPort = actualPort
                pythonVersion = try {
                    srv["python_version"]?.toString() ?: "3.12"
                } catch (_: Exception) {
                    "3.12"
                }
                isReady = true
                Log.i(TAG, "SCENA backend avviato su 127.0.0.1:$backendPort (Python $pythonVersion)")
            } catch (e: Throwable) {
                val msg = "${e.javaClass.simpleName}: ${e.message ?: e.toString()}"
                Log.e(TAG, "Errore avvio backend Python", e)
                lastError = msg
                isReady = false
                isRunning = false
            }
        }
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val ch = NotificationChannel(
                CHANNEL_ID,
                "SCENA Streaming & Cast Engine",
                NotificationManager.IMPORTANCE_LOW
            )
            val nm = getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(ch)
        }
    }

    private fun buildNotification(): Notification {
        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(this, CHANNEL_ID)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(this)
        }
        return builder
            .setContentTitle("SCENA attivo")
            .setContentText("Motore streaming e Trasmetti in TV pronti")
            .setSmallIcon(android.R.drawable.ic_media_play)
            .setOngoing(true)
            .build()
    }

    override fun onDestroy() {
        try { serverInstance?.callAttr("shutdown") } catch (_: Exception) { }
        serverInstance = null
        try { multicastLock?.release() } catch (_: Exception) { }
        isReady = false
        isRunning = false
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null
}
