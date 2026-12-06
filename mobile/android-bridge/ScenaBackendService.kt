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
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.util.UUID
import kotlin.concurrent.thread

/**
 * Foreground Service (Android 14+ mediaPlayback compliant) che avvia il backend Python di SCENA
 * su 127.0.0.1 e acquisisce WifiManager.MulticastLock per scoperta TV DLNA/SSDP/mDNS.
 */
class ScenaBackendService : Service() {

    companion object {
        const val CHANNEL_ID = "scena_backend_channel"
        const val NOTIF_ID = 2101
        @Volatile var backendPort: Int = pickFreePort()

        private fun pickFreePort(): Int {
            return try {
                java.net.ServerSocket(0, 0, java.net.InetAddress.getByName("127.0.0.1")).use { it.localPort }
            } catch (_: Exception) {
                18765
            }
        }
        @Volatile var backendToken: String = UUID.randomUUID().toString().replace("-", "")
        @Volatile var isRunning: Boolean = false
    }

    private var multicastLock: WifiManager.MulticastLock? = null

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
        if (isRunning) return
        isRunning = true
        thread(name = "scena-python-backend", isDaemon = true) {
            try {
                if (!Python.isStarted()) {
                    Python.start(AndroidPlatform(applicationContext))
                }
                val py = Python.getInstance()
                val osMod = py.getModule("os")
                val env = osMod["environ"]
                env?.callAttr("__setitem__", "SCENA_PORT", backendPort.toString())
                env?.callAttr("__setitem__", "SCENA_TOKEN", backendToken)
                env?.callAttr("__setitem__", "SCENA_DATA_DIR", filesDir.absolutePath)
                env?.callAttr("__setitem__", "SCENA_MOBILE", "android")

                val serverMod = py.getModule("backend.server")
                serverMod.callAttr("main")
            } catch (e: Exception) {
                e.printStackTrace()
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
        try { multicastLock?.release() } catch (_: Exception) { }
        isRunning = false
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null
}
