package com.scena.app

import android.app.Dialog
import android.view.View
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.ActivityInfo
import android.graphics.Color
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import android.view.Gravity
import android.widget.FrameLayout
import android.view.MotionEvent
import android.view.GestureDetector
import android.os.Looper
import android.os.Handler
import android.view.ViewGroup
import android.view.WindowManager
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import java.io.ByteArrayInputStream
import java.io.File
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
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

    // --- Android Keystore AES-256-GCM (sostituisce la deprecata EncryptedSharedPreferences) ---
    private val keystoreAlias = "scena_supabase_aes_gcm_v1"

    private fun getOrCreateKeystoreKey(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val existing = ks.getEntry(keystoreAlias, null) as? KeyStore.SecretKeyEntry
        if (existing != null) return existing.secretKey
        val kg = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        val spec = KeyGenParameterSpec.Builder(
            keystoreAlias,
            KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
        )
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .build()
        kg.init(spec)
        return kg.generateKey()
    }

    private fun secureSessionFile(): File = File(context.filesDir, "scena_keystore_session.gcm")

    @PluginMethod
    fun secureStoreWrite(call: PluginCall) {
        val payload = call.getString("value") ?: ""
        try {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKeystoreKey())
            val iv = cipher.iv
            val ct = cipher.doFinal(payload.toByteArray(Charsets.UTF_8))
            val combined = ByteArray(1 + iv.size + ct.size)
            combined[0] = iv.size.toByte()
            System.arraycopy(iv, 0, combined, 1, iv.size)
            System.arraycopy(ct, 0, combined, 1 + iv.size, ct.size)
            secureSessionFile().writeText(Base64.encodeToString(combined, Base64.NO_WRAP), Charsets.UTF_8)
            call.resolve(JSObject().put("ok", true).put("backend", "AndroidKeyStore/AES-256-GCM"))
        } catch (e: Exception) {
            call.resolve(JSObject().put("ok", false).put("error", e.message ?: "Keystore write failed"))
        }
    }

    @PluginMethod
    fun secureStoreRead(call: PluginCall) {
        try {
            val f = secureSessionFile()
            if (!f.exists()) {
                call.resolve(JSObject().put("ok", true).put("value", ""))
                return
            }
            val combined = Base64.decode(f.readText(Charsets.UTF_8), Base64.NO_WRAP)
            val ivLen = combined[0].toInt() and 0xFF
            val iv = combined.copyOfRange(1, 1 + ivLen)
            val ct = combined.copyOfRange(1 + ivLen, combined.size)
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, getOrCreateKeystoreKey(), GCMParameterSpec(128, iv))
            val pt = String(cipher.doFinal(ct), Charsets.UTF_8)
            call.resolve(JSObject().put("ok", true).put("value", pt))
        } catch (e: Exception) {
            call.resolve(JSObject().put("ok", false).put("value", "").put("error", e.message ?: "Keystore read failed"))
        }
    }

    @PluginMethod
    fun secureStoreClear(call: PluginCall) {
        try {
            val f = secureSessionFile()
            if (f.exists()) f.delete()
            call.resolve(JSObject().put("ok", true))
        } catch (e: Exception) {
            call.resolve(JSObject().put("ok", false))
        }
    }

    @PluginMethod
    fun getNetworkInfo(call: PluginCall) {
        try {
            val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
            val net = cm.activeNetwork
            val caps = if (net != null) cm.getNetworkCapabilities(net) else null
            val isWifi = caps?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true ||
                caps?.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) == true
            val isOnline = caps != null
            call.resolve(JSObject().put("ok", true).put("online", isOnline).put("wifi", isWifi))
        } catch (e: Exception) {
            call.resolve(JSObject().put("ok", true).put("online", true).put("wifi", true))
        }
    }

    // =========================================================================
    // App Manga (Fase 3) — Reader WebView nativo Android con origin allowlist
    // =========================================================================
    private val mangaEventExecutor = java.util.concurrent.Executors.newSingleThreadExecutor()
    @Volatile private var activeMangaPauseFlush: (() -> Unit)? = null

    override fun handleOnPause() {
        super.handleOnPause()
        try {
            activeMangaPauseFlush?.invoke()
        } catch (_: Exception) { }
    }

    private fun postMangaEventToBackendSync(payloadJson: String, reasonTag: String): Boolean {
        val delays = longArrayOf(0L, 300L, 900L)
        for (attempt in delays.indices) {
            if (delays[attempt] > 0L) {
                try { Thread.sleep(delays[attempt]) } catch (_: InterruptedException) { break }
            }
            val port = ScenaBackendService.backendPort
            val token = ScenaBackendService.backendToken
            if (port <= 0) {
                android.util.Log.w("ScenaManga", "POST[$reasonTag] saltato (attempt=${attempt + 1}): backendPort=$port")
                continue
            }
            var conn: java.net.HttpURLConnection? = null
            try {
                val url = java.net.URL("http://127.0.0.1:$port/api/v1/manga/event")
                conn = (url.openConnection() as java.net.HttpURLConnection).apply {
                    requestMethod = "POST"
                    connectTimeout = 4000
                    readTimeout = 6000
                    doOutput = true
                    setRequestProperty("Content-Type", "application/json; charset=utf-8")
                    setRequestProperty("X-Scena-Token", token)
                }
                val bodyBytes = payloadJson.toByteArray(Charsets.UTF_8)
                conn.outputStream.use { it.write(bodyBytes) }
                val code = conn.responseCode
                android.util.Log.d("ScenaManga", "POST[$reasonTag] HTTP $code (attempt=${attempt + 1})")
                if (code in 200..299) {
                    return true
                }
            } catch (e: Exception) {
                android.util.Log.w("ScenaManga", "POST[$reasonTag] errore attempt=${attempt + 1}: ${e.message}")
            } finally {
                try { conn?.disconnect() } catch (_: Exception) { }
            }
        }
        return false
    }

    /** Chiamata diretta al backend locale (stato e tasti del reader). Da usare fuori dal thread UI. */
    private fun mangaHttp(path: String, body: org.json.JSONObject? = null): org.json.JSONObject? {
        val port = ScenaBackendService.backendPort
        if (port <= 0) return null
        var conn: java.net.HttpURLConnection? = null
        return try {
            conn = java.net.URL("http://127.0.0.1:$port/api/v1/manga/$path").openConnection() as java.net.HttpURLConnection
            conn.connectTimeout = 3000
            conn.readTimeout = 5000
            conn.setRequestProperty("X-Scena-Token", ScenaBackendService.backendToken)
            if (body != null) {
                conn.requestMethod = "POST"
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                conn.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            }
            if (conn.responseCode !in 200..299) null
            else org.json.JSONObject(conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() })
        } catch (e: Exception) {
            android.util.Log.w("ScenaManga", "mangaHttp $path: ${e.message}")
            null
        } finally {
            conn?.disconnect()
        }
    }

    @PluginMethod
    fun openMangaReader(call: PluginCall) {
        val startUrl = call.getString("url") ?: ""
        if (!startUrl.startsWith("http://") && !startUrl.startsWith("https://")) {
            call.resolve(JSObject().put("ok", false).put("error", "URL non valido"))
            return
        }
        val trackerScript = call.getString("trackerScript") ?: ""
        val adblockEnabled = call.getBoolean("adblockEnabled", true) ?: true
        val allowedHostsArr = call.getArray("allowedHosts")
        val allowedHosts = mutableSetOf<String>()
        if (allowedHostsArr != null) {
            for (i in 0 until allowedHostsArr.length()) {
                val h = allowedHostsArr.optString(i, "").lowercase().trim()
                if (h.isNotEmpty()) allowedHosts.add(h)
            }
        }
        val adDomains = setOf(
            "doubleclick.net", "googlesyndication.com", "popads.net", "popcash.net",
            "exoclick.com", "juicyads.com", "adsterra.com", "mgid.com", "taboola.com"
        )

        val act = activity
        if (act == null) {
            call.resolve(JSObject().put("ok", false).put("error", "Activity non disponibile"))
            return
        }

        fun stripResumeFromTracker(script: String): String {
            return script
                .replace(Regex("""var\s+RESUME_IMG_INDEX\s*=\s*[^;]+;"""), "var RESUME_IMG_INDEX = 0;")
                .replace(Regex("""var\s+RESUME_PAGE_NUM\s*=\s*[^;]+;"""), "var RESUME_PAGE_NUM = 0;")
                .replace(Regex("""var\s+RESUME_SCROLL_RATIO\s*=\s*[^;]+;"""), "var RESUME_SCROLL_RATIO = 0;")
        }

        fun isUrlAllowed(u: String?): Boolean {
            val host = try { Uri.parse(u ?: "").host?.lowercase() ?: "" } catch (_: Exception) { "" }
            if (host.isBlank()) return false
            return allowedHosts.isEmpty() || allowedHosts.any { host == it || host.endsWith(".$it") }
        }

        fun parseJsReturnToJsonObject(raw: String?): org.json.JSONObject? {
            val s = raw?.trim() ?: return null
            if (s.isEmpty() || s == "null" || s == "\"null\"") return null
            return try {
                if (s.startsWith("{")) {
                    org.json.JSONObject(s)
                } else if (s.startsWith("\"")) {
                    val unwrapped = org.json.JSONTokener(s).nextValue()
                    if (unwrapped is String && unwrapped.trim().startsWith("{")) {
                        org.json.JSONObject(unwrapped)
                    } else null
                } else null
            } catch (_: Exception) {
                null
            }
        }

        act.runOnUiThread {
            try {
                val dialog = Dialog(act, android.R.style.Theme_Black_NoTitleBar_Fullscreen)
                val container = FrameLayout(act).apply {
                    setBackgroundColor(Color.parseColor("#0D0F14"))
                }

                val webView = WebView(act)
                var initialResumeConsumed = false
                val uiHandler = Handler(Looper.getMainLooper())

                val lastPayloadJson = java.util.concurrent.atomic.AtomicReference<String?>(null)
                val lastPayloadUrl = java.util.concurrent.atomic.AtomicReference("")
                val lastKnownUrl = java.util.concurrent.atomic.AtomicReference(startUrl)
                val lastKnownTitle = java.util.concurrent.atomic.AtomicReference("")
                val closeEmitted = java.util.concurrent.atomic.AtomicBoolean(false)
                var closeRequested = false

                fun enqueueMangaEvent(jsonStr: String, reasonTag: String, notifyUiAfter: Boolean = true) {
                    mangaEventExecutor.execute {
                        val ok = postMangaEventToBackendSync(jsonStr, reasonTag)
                        if (ok && notifyUiAfter) {
                            act.runOnUiThread {
                                notifyListeners(
                                    "mangaReaderEvent",
                                    JSObject().put("handledNatively", true).put("reason", reasonTag)
                                )
                            }
                        }
                    }
                }

                fun emitCloseOnce(jsReturn: String?, fallbackUrl: String, fallbackTitle: String) {
                    if (!closeEmitted.compareAndSet(false, true)) return
                    var obj = parseJsReturnToJsonObject(jsReturn)
                    if (obj == null || obj.optString("url", "").isBlank()) {
                        val u = fallbackUrl.ifBlank { lastKnownUrl.get() }.ifBlank { startUrl }
                        val t = fallbackTitle.ifBlank { lastKnownTitle.get() }
                        fun key(x: String) = x.substringBefore('#').trimEnd('/')
                        obj = lastPayloadJson.get()
                            ?.let { try { org.json.JSONObject(it) } catch (_: Exception) { null } }
                            ?.takeIf { key(it.optString("url", "")) == key(u) }
                            ?: org.json.JSONObject().put("url", u).put("title", t)
                    }
                    obj.put("reason", "close")
                    val finalUrl = obj.optString("url", "")
                    val allowed = isUrlAllowed(finalUrl)
                    android.util.Log.d("ScenaManga", "emitCloseOnce url=$finalUrl allowed=$allowed")
                    if (allowed) {
                        enqueueMangaEvent(obj.toString(), "close", notifyUiAfter = true)
                    }
                }

                fun requestCloseReader() {
                    if (closeRequested) return
                    closeRequested = true
                    val curUrl = try { webView.url?.takeIf { it.isNotBlank() } ?: lastKnownUrl.get() } catch (_: Exception) { lastKnownUrl.get() }
                    val curTitle = try { webView.title?.takeIf { it.isNotBlank() } ?: lastKnownTitle.get() } catch (_: Exception) { lastKnownTitle.get() }
                    var settled = false
                    val finishClose = { jsVal: String? ->
                        if (!settled) {
                            settled = true
                            emitCloseOnce(jsVal, curUrl, curTitle)
                            if (dialog.isShowing) {
                                try { dialog.dismiss() } catch (_: Exception) { }
                            }
                        }
                    }
                    val timeoutRunnable = Runnable { finishClose(null) }
                    uiHandler.postDelayed(timeoutRunnable, 900L)
                    try {
                        webView.evaluateJavascript(
                            "(function(){try{return window.__scenaMangaFlush?window.__scenaMangaFlush('close'):null}catch(e){return null}})()"
                        ) { v ->
                            uiHandler.removeCallbacks(timeoutRunnable)
                            finishClose(v)
                        }
                    } catch (_: Exception) {
                        uiHandler.removeCallbacks(timeoutRunnable)
                        finishClose(null)
                    }
                }

                var pageTracked = false
                var pageSaved = false
                var toggleBusy = false

                fun barButton(label: String): Button = Button(act).apply {
                    text = label
                    textSize = 12f
                    isAllCaps = false
                    maxLines = 1
                    minWidth = 0
                    minimumWidth = 0
                    setTextColor(Color.WHITE)
                    setBackgroundColor(Color.TRANSPARENT)
                    setPadding(8, 0, 8, 0)
                }
                val backBtn = barButton("‹ Indietro")
                val trackBtn = barButton("☆ Segui serie")
                val saveBtn = barButton("Salva capitolo")
                val moreBtn = barButton("⋯")
                val closeBtn = barButton("✕ Chiudi")
                val topBar = LinearLayout(act).apply {
                    orientation = LinearLayout.HORIZONTAL
                    background = android.graphics.drawable.GradientDrawable().apply {
                        setColor(Color.parseColor("#EE141821"))
                        cornerRadius = 40f
                    }
                    setPadding(8, 4, 8, 4)
                    val h = (44 * act.resources.displayMetrics.density).toInt()
                    listOf(backBtn to 1.0f, trackBtn to 1.25f, saveBtn to 1.35f, moreBtn to 0.5f, closeBtn to 0.9f)
                        .forEach { (btn, w) -> addView(btn, LinearLayout.LayoutParams(0, h, w)) }
                }
                val hideBarRunnable = Runnable { topBar.visibility = View.GONE }

                fun renderToggles() {
                    val on = Color.parseColor("#7C3AED")
                    trackBtn.text = if (pageTracked) "★ Seguita" else "☆ Segui serie"
                    trackBtn.isSelected = pageTracked
                    trackBtn.setBackgroundColor(if (pageTracked) on else Color.TRANSPARENT)
                    saveBtn.text = if (pageSaved) "✓ Salvato" else "Salva capitolo"
                    saveBtn.isSelected = pageSaved
                    saveBtn.setBackgroundColor(if (pageSaved) on else Color.TRANSPARENT)
                }

                fun refreshPageStatus() {
                    val u = webView.url ?: startUrl
                    val t = webView.title ?: ""
                    mangaEventExecutor.execute {
                        val res = mangaHttp("page-status?url=${Uri.encode(u)}&title=${Uri.encode(t)}") ?: return@execute
                        act.runOnUiThread {
                            if (!toggleBusy && u == (webView.url ?: startUrl)) {
                                pageTracked = res.optBoolean("tracked", false)
                                pageSaved = res.optBoolean("bookmarked", false)
                                renderToggles()
                            }
                        }
                    }
                }

                fun showBar() {
                    uiHandler.removeCallbacks(hideBarRunnable)
                    topBar.visibility = View.VISIBLE
                    uiHandler.postDelayed(hideBarRunnable, 4500L)
                }

                fun togglePage(isTrack: Boolean) {
                    if (toggleBusy) return
                    toggleBusy = true
                    val u = webView.url ?: startUrl
                    val t = webView.title ?: ""
                    val next = if (isTrack) !pageTracked else !pageSaved
                    if (isTrack) pageTracked = next else pageSaved = next
                    renderToggles()
                    showBar()
                    mangaEventExecutor.execute {
                        val body = org.json.JSONObject().put("url", u).put("title", t)
                        val res = if (isTrack) mangaHttp("library", body.put("tracked", next))
                        else mangaHttp(if (next) "bookmark" else "bookmark/delete", body)
                        act.runOnUiThread {
                            toggleBusy = false
                            if (res == null) {
                                if (isTrack) pageTracked = !next else pageSaved = !next
                                renderToggles()
                                Toast.makeText(act, "Operazione non riuscita", Toast.LENGTH_SHORT).show()
                            } else {
                                val data = JSObject().put("url", u).put("title", t).put("handled", true)
                                if (isTrack) notifyListeners("mangaTrackRequest", data.put("tracked", next))
                                else notifyListeners("mangaBookmarkRequest", data.put("bookmarked", next))
                                refreshPageStatus()
                            }
                        }
                    }
                }

                fun openSettingsMenu() {
                    val menuDialog = Dialog(act)
                    val panel = LinearLayout(act).apply {
                        orientation = LinearLayout.VERTICAL
                        setBackgroundColor(Color.parseColor("#141821"))
                        setPadding(32, 28, 32, 28)
                    }
                    val header = TextView(act).apply {
                        text = webView.title?.ifBlank { "Impostazioni Reader" } ?: "Impostazioni Reader"
                        setTextColor(Color.WHITE)
                        textSize = 15f
                        maxLines = 1
                        setPadding(0, 0, 0, 18)
                    }
                    panel.addView(header)

                    fun addAction(title: String, desc: String, onClick: () -> Unit) {
                        val row = LinearLayout(act).apply {
                            orientation = LinearLayout.VERTICAL
                            setBackgroundColor(Color.parseColor("#232938"))
                            setPadding(24, 18, 24, 18)
                            layoutParams = LinearLayout.LayoutParams(
                                ViewGroup.LayoutParams.MATCH_PARENT,
                                ViewGroup.LayoutParams.WRAP_CONTENT
                            ).apply { setMargins(0, 0, 0, 14) }
                            setOnClickListener {
                                menuDialog.dismiss()
                                onClick()
                            }
                        }
                        val tvTitle = TextView(act).apply {
                            text = title
                            setTextColor(Color.WHITE)
                            textSize = 14f
                        }
                        val tvDesc = TextView(act).apply {
                            text = desc
                            setTextColor(Color.parseColor("#B0B8C8"))
                            textSize = 12f
                            setPadding(0, 4, 0, 0)
                        }
                        row.addView(tvTitle)
                        row.addView(tvDesc)
                        panel.addView(row)
                    }

                    addAction(if (pageTracked) "★ Seguita (tocca per smettere)" else "☆ Segui serie", "Tracking automatico dei capitoli letti.") {
                        togglePage(true)
                    }
                    addAction(if (pageSaved) "✓ Salvato (tocca per rimuovere)" else "Salva capitolo", "Capitolo e posizione in «Da iniziare».") {
                        togglePage(false)
                    }
                    addAction("Indietro", "Torna alla pagina o al capitolo precedente nel browser.") {
                        if (webView.canGoBack()) webView.goBack()
                    }
                    addAction("Ricarica", "Ricarica la pagina corrente del sito manga.") {
                        webView.reload()
                    }
                    addAction("Chiudi reader", "Salva il punto di lettura attuale e torna a SCENA.") {
                        requestCloseReader()
                    }

                    menuDialog.setContentView(panel)
                    menuDialog.window?.setLayout(
                        (act.resources.displayMetrics.widthPixels * 0.90).toInt(),
                        ViewGroup.LayoutParams.WRAP_CONTENT
                    )
                    menuDialog.show()
                }

                backBtn.setOnClickListener { if (webView.canGoBack()) webView.goBack(); showBar() }
                trackBtn.setOnClickListener { togglePage(true) }
                saveBtn.setOnClickListener { togglePage(false) }
                moreBtn.setOnClickListener { openSettingsMenu() }
                closeBtn.setOnClickListener { requestCloseReader() }

                val gestureDetector = GestureDetector(act, object : GestureDetector.SimpleOnGestureListener() {
                    override fun onSingleTapConfirmed(e: MotionEvent): Boolean {
                        showBar()
                        refreshPageStatus()
                        return true
                    }
                })
                webView.setOnTouchListener { _, event ->
                    gestureDetector.onTouchEvent(event)
                    false
                }

                webView.settings.apply {
                    javaScriptEnabled = true
                    domStorageEnabled = true
                    setSupportMultipleWindows(false)
                    builtInZoomControls = true
                    displayZoomControls = false
                }
                webView.addJavascriptInterface(object {
                    @JavascriptInterface
                    fun reportProgress(payloadJson: String) {
                        try {
                            val obj = org.json.JSONObject(payloadJson)
                            val payloadUrl = obj.optString("url", "")
                            val reason = obj.optString("reason", "tick").ifBlank { "tick" }
                            val allowed = isUrlAllowed(payloadUrl)
                            android.util.Log.d("ScenaManga", "reportProgress reason=$reason url=$payloadUrl allowed=$allowed")
                            if (!allowed) return
                            if (reason != "nav" && reason != "unload") {
                                lastPayloadJson.set(payloadJson)
                                if (payloadUrl.isNotBlank()) {
                                    lastPayloadUrl.set(payloadUrl)
                                    lastKnownUrl.set(payloadUrl)
                                }
                                val title = obj.optString("title", "")
                                if (title.isNotBlank()) lastKnownTitle.set(title)
                            }
                            if (reason == "close") {
                                if (!closeEmitted.compareAndSet(false, true)) return
                            }
                            enqueueMangaEvent(payloadJson, reason, notifyUiAfter = (reason != "nav" && reason != "tick"))
                        } catch (e: Exception) {
                            android.util.Log.w("ScenaManga", "reportProgress parse error: ${e.message}")
                        }
                    }
                }, "ScenaMangaAndroid")

                webView.webViewClient = object : WebViewClient() {
                    override fun shouldInterceptRequest(view: WebView?, request: WebResourceRequest?): WebResourceResponse? {
                        if (adblockEnabled && request != null) {
                            val h = request.url?.host?.lowercase() ?: ""
                            if (adDomains.any { h == it || h.endsWith(".$it") }) {
                                return WebResourceResponse("text/plain", "utf-8", ByteArrayInputStream(ByteArray(0)))
                            }
                        }
                        return super.shouldInterceptRequest(view, request)
                    }

                    override fun onPageStarted(view: WebView?, url: String?, favicon: android.graphics.Bitmap?) {
                        super.onPageStarted(view, url, favicon)
                        val nextUrl = url ?: return
                        val prevJson = lastPayloadJson.get()
                        val prevUrl = lastPayloadUrl.get()
                        if (!prevJson.isNullOrBlank() && prevUrl.isNotBlank() && prevUrl.substringBefore('#').trimEnd('/') != nextUrl.substringBefore('#').trimEnd('/')) {
                            try {
                                val navObj = org.json.JSONObject(prevJson)
                                navObj.put("reason", "nav")
                                val u = navObj.optString("url", "")
                                if (isUrlAllowed(u)) {
                                    android.util.Log.d("ScenaManga", "onPageStarted synthetic nav prev=$u -> next=$nextUrl")
                                    enqueueMangaEvent(navObj.toString(), "nav", notifyUiAfter = false)
                                }
                            } catch (_: Exception) { }
                            // Il close non deve mai riusare il payload del capitolo lasciato
                            lastPayloadJson.set(null)
                            lastPayloadUrl.set("")
                        }
                        lastKnownUrl.set(nextUrl)
                    }

                    override fun onPageFinished(view: WebView?, url: String?) {
                        super.onPageFinished(view, url)
                        if (!url.isNullOrBlank()) lastKnownUrl.set(url)
                        view?.title?.takeIf { it.isNotBlank() }?.let { lastKnownTitle.set(it) }
                        if (trackerScript.isNotBlank() && view != null) {
                            val isFirstStart = !initialResumeConsumed && (url == null || url.trimEnd('/') == startUrl.trimEnd('/'))
                            initialResumeConsumed = true
                            val scriptToRun = if (isFirstStart) {
                                trackerScript
                            } else {
                                "try{window.scrollTo(0,0);}catch(e){}\n" + stripResumeFromTracker(trackerScript)
                            }
                            view.evaluateJavascript(scriptToRun, null)
                        }
                        uiHandler.postDelayed({ if (dialog.isShowing) refreshPageStatus() }, 500L)
                    }

                    override fun doUpdateVisitedHistory(view: WebView?, url: String?, isReload: Boolean) {
                        super.doUpdateVisitedHistory(view, url, isReload)
                        if (!url.isNullOrBlank()) lastKnownUrl.set(url)
                        if (trackerScript.isNotBlank() && view != null && !url.isNullOrBlank()) {
                            val reinject = "(function(){try{if(window.__scenaMangaTrackerLoaded){" +
                                "window.__scenaMangaSyncUrl&&window.__scenaMangaSyncUrl();}else{" +
                                stripResumeFromTracker(trackerScript) +
                                "}}catch(e){}})();"
                            view.evaluateJavascript(reinject, null)
                            uiHandler.postDelayed({ if (dialog.isShowing) refreshPageStatus() }, 700L)
                        }
                    }
                }

                activeMangaPauseFlush = {
                    act.runOnUiThread {
                        if (dialog.isShowing && !closeEmitted.get()) {
                            val curUrl = try { webView.url?.takeIf { it.isNotBlank() } ?: lastKnownUrl.get() } catch (_: Exception) { lastKnownUrl.get() }
                            val curTitle = try { webView.title?.takeIf { it.isNotBlank() } ?: lastKnownTitle.get() } catch (_: Exception) { lastKnownTitle.get() }
                            try {
                                webView.evaluateJavascript(
                                    "(function(){try{return window.__scenaMangaFlush?window.__scenaMangaFlush('unload'):null}catch(e){return null}})()"
                                ) { v ->
                                    val obj = parseJsReturnToJsonObject(v)
                                        ?: lastPayloadJson.get()?.let { try { org.json.JSONObject(it) } catch (_: Exception) { null } }
                                            ?.takeIf { it.optString("url", "").substringBefore('#').trimEnd('/') == curUrl.substringBefore('#').trimEnd('/') }
                                        ?: org.json.JSONObject().put("url", curUrl).put("title", curTitle)
                                    obj.put("reason", "unload")
                                    if (isUrlAllowed(obj.optString("url", ""))) {
                                        enqueueMangaEvent(obj.toString(), "unload", notifyUiAfter = false)
                                    }
                                }
                            } catch (_: Exception) { }
                        }
                    }
                }

                container.addView(
                    webView,
                    FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
                )
                container.addView(
                    topBar,
                    FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                        gravity = Gravity.TOP
                        setMargins(16, 32, 16, 0)
                    }
                )

                dialog.setContentView(container)
                dialog.setOnKeyListener { _, keyCode, event ->
                    if (keyCode == android.view.KeyEvent.KEYCODE_BACK && event.action == android.view.KeyEvent.ACTION_UP) {
                        requestCloseReader()
                        true
                    } else {
                        false
                    }
                }
                dialog.setOnCancelListener {
                    requestCloseReader()
                }
                dialog.setOnDismissListener {
                    activeMangaPauseFlush = null
                    uiHandler.removeCallbacks(hideBarRunnable)
                    val curUrl = try { webView.url?.takeIf { it.isNotBlank() } ?: lastKnownUrl.get() } catch (_: Exception) { lastKnownUrl.get() }
                    val curTitle = try { webView.title?.takeIf { it.isNotBlank() } ?: lastKnownTitle.get() } catch (_: Exception) { lastKnownTitle.get() }
                    android.util.Log.d("ScenaManga", "onDismiss curUrl=$curUrl closeEmitted=${closeEmitted.get()}")
                    emitCloseOnce(null, curUrl, curTitle)
                    uiHandler.postDelayed({
                        try { webView.destroy() } catch (_: Exception) { }
                    }, 700L)
                    mangaEventExecutor.execute {
                        act.runOnUiThread {
                            notifyListeners("mangaReaderClosed", JSObject().put("ok", true))
                        }
                    }
                }
                dialog.show()
                webView.loadUrl(startUrl)
                showBar()
                call.resolve(JSObject().put("ok", true))
            } catch (e: Exception) {
                call.resolve(JSObject().put("ok", false).put("error", e.message ?: "Errore apertura reader"))
            }
        }
    }

    @PluginMethod
    fun clearMangaSiteData(call: PluginCall) {
        val act = activity
        if (act == null) {
            call.resolve(JSObject().put("ok", true))
            return
        }
        act.runOnUiThread {
            try {
                CookieManager.getInstance().removeAllCookies(null)
                CookieManager.getInstance().flush()
                call.resolve(JSObject().put("ok", true))
            } catch (e: Exception) {
                call.resolve(JSObject().put("ok", false).put("error", e.message ?: "Errore"))
            }
        }
    }

    // =========================================================================
    // Auto-Updater Android via GitHub Releases (.apk + FileProvider)
    // =========================================================================
    @PluginMethod
    fun getAppVersion(call: PluginCall) {
        val act = activity
        if (act == null) {
            call.resolve(JSObject().put("ok", false).put("versionName", ""))
            return
        }
        try {
            val pInfo = act.packageManager.getPackageInfo(act.packageName, 0)
            val vName = pInfo.versionName ?: ""
            val vCode = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) pInfo.longVersionCode else @Suppress("DEPRECATION") pInfo.versionCode.toLong()
            call.resolve(JSObject().put("ok", true).put("versionName", vName).put("versionCode", vCode))
        } catch (e: Exception) {
            call.resolve(JSObject().put("ok", false).put("versionName", "").put("error", e.message ?: ""))
        }
    }

    @PluginMethod
    fun downloadAndInstallApk(call: PluginCall) {
        val apkUrl = (call.getString("url") ?: "").trim()
        if (!apkUrl.startsWith("https://") && !apkUrl.startsWith("http://")) {
            call.resolve(JSObject().put("ok", false).put("message", "URL APK non valido."))
            return
        }
        val act = activity
        if (act == null) {
            call.resolve(JSObject().put("ok", false).put("message", "Activity Android non disponibile."))
            return
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && !act.packageManager.canRequestPackageInstalls()) {
            try {
                val permIntent = Intent(
                    android.provider.Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                    Uri.parse("package:${act.packageName}")
                ).apply { addFlags(Intent.FLAG_ACTIVITY_NEW_TASK) }
                act.startActivity(permIntent)
            } catch (_: Exception) { }
            call.resolve(
                JSObject()
                    .put("ok", false)
                    .put("needsPermission", true)
                    .put("message", "Abilita 'Installa app sconosciute' per SCENA nelle impostazioni Android e ripremi Scarica.")
            )
            return
        }

        Thread {
            try {
                var currentUrl = apkUrl
                var conn: java.net.HttpURLConnection? = null
                var redirects = 0
                while (redirects < 6) {
                    val c = java.net.URL(currentUrl).openConnection() as java.net.HttpURLConnection
                    c.instanceFollowRedirects = true
                    c.connectTimeout = 15000
                    c.readTimeout = 30000
                    c.setRequestProperty("User-Agent", "SCENA-Android-Updater")
                    c.connect()
                    val code = c.responseCode
                    if (code in 301..308) {
                        val loc = c.getHeaderField("Location") ?: break
                        c.disconnect()
                        currentUrl = loc
                        redirects++
                    } else {
                        conn = c
                        break
                    }
                }
                if (conn == null || conn.responseCode != 200) {
                    val sc = conn?.responseCode ?: -1
                    conn?.disconnect()
                    call.resolve(JSObject().put("ok", false).put("message", "Download APK fallito (HTTP $sc)."))
                    return@Thread
                }

                val totalBytes = conn.contentLengthLong
                val outFile = File(act.cacheDir, "scena-update.apk")
                if (outFile.exists()) outFile.delete()

                var downloaded = 0L
                var lastPct = -1
                conn.inputStream.use { input ->
                    java.io.FileOutputStream(outFile).use { output ->
                        val buf = ByteArray(32768)
                        while (true) {
                            val n = input.read(buf)
                            if (n <= 0) break
                            output.write(buf, 0, n)
                            downloaded += n
                            val pct = if (totalBytes > 0L) ((downloaded * 100L) / totalBytes).toInt().coerceIn(0, 100) else -1
                            if (pct != lastPct && (pct == 100 || pct < 0 || pct - lastPct >= 2)) {
                                lastPct = pct
                                notifyListeners(
                                    "apkDownloadProgress",
                                    JSObject()
                                        .put("progress", if (pct >= 0) pct else 0)
                                        .put("downloadedBytes", downloaded)
                                        .put("totalBytes", totalBytes)
                                )
                            }
                        }
                    }
                }
                conn.disconnect()

                // verifica integrita APK scaricato (magic bytes PK, dimensione, firma SHA-256, versionCode)
                if (totalBytes > 0L && downloaded != totalBytes) {
                    outFile.delete()
                    call.resolve(JSObject().put("ok", false).put("message", "Download incompleto ($downloaded / $totalBytes byte). Riprova."))
                    return@Thread
                }
                val head = ByteArray(2)
                val headRead = java.io.FileInputStream(outFile).use { it.read(head) }
                if (headRead < 2 || head[0] != 0x50.toByte() || head[1] != 0x4B.toByte()) {
                    outFile.delete()
                    call.resolve(JSObject().put("ok", false).put("message", "Il file scaricato non ? un APK valido (intestazione non valida)."))
                    return@Thread
                }

                fun extractCertSha256(pInfo: android.content.pm.PackageInfo?): String? {
                    if (pInfo == null) return null
                    val sigs = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                        pInfo.signingInfo?.let { if (it.hasMultipleSigners()) it.apkContentsSigners else it.signingCertificateHistory }
                    } else {
                        @Suppress("DEPRECATION") pInfo.signatures
                    }
                    val certBytes = sigs?.firstOrNull()?.toByteArray() ?: return null
                    val digest = java.security.MessageDigest.getInstance("SHA-256").digest(certBytes)
                    return digest.joinToString("") { "%02x".format(it) }
                }

                val pm = act.packageManager
                val sigFlag = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                    android.content.pm.PackageManager.GET_SIGNING_CERTIFICATES
                } else {
                    @Suppress("DEPRECATION") android.content.pm.PackageManager.GET_SIGNATURES
                }
                val installedInfo = pm.getPackageInfo(act.packageName, sigFlag)
                val archiveInfo = pm.getPackageArchiveInfo(outFile.absolutePath, sigFlag)
                if (archiveInfo == null) {
                    outFile.delete()
                    call.resolve(JSObject().put("ok", false).put("message", "Impossibile leggere il pacchetto APK scaricato."))
                    return@Thread
                }

                val installedSha = extractCertSha256(installedInfo)
                val archiveSha = extractCertSha256(archiveInfo)
                if (installedSha != null && archiveSha != null && installedSha != archiveSha) {
                    outFile.delete()
                    call.resolve(JSObject().put("ok", false).put("message", "Questa versione ? firmata con una chiave diversa: disinstalla SCENA e installala di nuovo"))
                    return@Thread
                }

                val installedVc = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) installedInfo.longVersionCode else @Suppress("DEPRECATION") installedInfo.versionCode.toLong()
                val archiveVc = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) archiveInfo.longVersionCode else @Suppress("DEPRECATION") archiveInfo.versionCode.toLong()
                if (archiveVc < installedVc) {
                    outFile.delete()
                    call.resolve(JSObject().put("ok", false).put("message", "L'APK scaricato ha versionCode ($archiveVc) inferiore a quello installato ($installedVc)."))
                    return@Thread
                }

                val apkUri = androidx.core.content.FileProvider.getUriForFile(
                    act,
                    "${act.packageName}.fileprovider",
                    outFile
                )
                val installIntent = Intent(Intent.ACTION_VIEW).apply {
                    setDataAndType(apkUri, "application/vnd.android.package-archive")
                    addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
                act.runOnUiThread {
                    try {
                        act.startActivity(installIntent)
                        call.resolve(JSObject().put("ok", true).put("message", "Installer Android aperto."))
                    } catch (e: Exception) {
                        call.resolve(JSObject().put("ok", false).put("message", e.message ?: "Impossibile avviare l'installer Android."))
                    }
                }
            } catch (e: Exception) {
                call.resolve(JSObject().put("ok", false).put("message", e.message ?: "Errore download APK."))
            }
        }.start()
    }

}
