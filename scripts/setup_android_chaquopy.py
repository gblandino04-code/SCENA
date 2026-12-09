"""Configura automaticamente il progetto Android generato da `npx cap add android`:
- Fissa Gradle 8.11.1 + AGP 8.7.3 + Kotlin 2.0.21 + Java 21 (compatibili con Capacitor 7 e Chaquopy 16.0.0)
- Imposta minSdk 24, compileSdk 36, targetSdk 36 in android/variables.gradle
- Aggiunge Chaquopy (Python 3.12 + arm64-v8a + dipendenze pip)
- Configura AndroidManifest.xml (Android 14+ mediaPlayback, MulticastLock, cleartext 127.0.0.1)
- Copia ScenaBackendService.kt e ScenaBridgePlugin.kt + registra il plugin e gestisce gli insets Android 15 in MainActivity
- Copia backend/ e modules_src/ in android/app/src/main/python/
"""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ANDROID_DIR = ROOT / "android"
APP_DIR = ANDROID_DIR / "app"
JAVA_PKG_DIR = APP_DIR / "src" / "main" / "java" / "com" / "scena" / "app"
PY_SRC_DIR = APP_DIR / "src" / "main" / "python"


def patch_gradle_wrapper() -> None:
    fp = ANDROID_DIR / "gradle" / "wrapper" / "gradle-wrapper.properties"
    if not fp.is_file():
        raise RuntimeError(f"Non trovato: {fp}")
    txt = fp.read_text(encoding="utf-8")
    txt = re.sub(
        r"distributionUrl=.*",
        r"distributionUrl=https\://services.gradle.org/distributions/gradle-8.11.1-all.zip",
        txt,
    )
    fp.write_text(txt, encoding="utf-8")
    print(f"OK {fp} -> Gradle 8.11.1")


def patch_variables_gradle() -> None:
    fp = ANDROID_DIR / "variables.gradle"
    if not fp.is_file():
        return
    txt = fp.read_text(encoding="utf-8")
    txt = re.sub(r"minSdkVersion\s*=\s*\d+", "minSdkVersion = 24", txt)
    txt = re.sub(r"compileSdkVersion\s*=\s*\d+", "compileSdkVersion = 36", txt)
    txt = re.sub(r"targetSdkVersion\s*=\s*\d+", "targetSdkVersion = 36", txt)
    fp.write_text(txt, encoding="utf-8")
    print(f"OK {fp} -> minSdk=24, compileSdk/targetSdk=36")


def patch_root_gradle() -> None:
    fp = ANDROID_DIR / "build.gradle"
    if not fp.is_file():
        raise RuntimeError(f"Non trovato: {fp}. Esegui prima `npx cap add android`.")
    txt = fp.read_text(encoding="utf-8")
    # Prepend Google's official Maven Central mirror to avoid HTTP 429 Too Many Requests on CI runners
    mirror_url = "https://maven-central.storage-download.googleapis.com/maven2/"
    if mirror_url not in txt:
        txt = txt.replace(
            "mavenCentral()",
            f"maven {{ url '{mirror_url}' }}\n        mavenCentral()",
        )
    txt = re.sub(
        r"com\.android\.tools\.build:gradle:[^'\"]+",
        "com.android.tools.build:gradle:8.9.1",
        txt,
    )
    if "org.jetbrains.kotlin:kotlin-gradle-plugin" not in txt:
        txt = txt.replace(
            "dependencies {",
            'dependencies {\n        classpath "org.jetbrains.kotlin:kotlin-gradle-plugin:2.0.21"',
            1,
        )
    if "com.chaquo.python" not in txt:
        txt = txt.replace(
            "dependencies {",
            'dependencies {\n        classpath "com.chaquo.python:gradle:16.1.0"',
            1,
        )
    fp.write_text(txt, encoding="utf-8")
    print(f"OK {fp} -> AGP 8.9.1 + Kotlin 2.0.21 + Chaquopy 16.1.0 + Google Maven Central Mirror")

    gp = ANDROID_DIR / "gradle.properties"
    gp_txt = gp.read_text(encoding="utf-8") if gp.is_file() else ""
    if "org.gradle.internal.repository.max.tentatives" not in gp_txt:
        gp_txt = gp_txt.rstrip() + (
            "\n\n# HTTP retry & timeout resilience against transient Maven 429/5xx\n"
            "systemProp.org.gradle.internal.http.connectionTimeout=120000\n"
            "systemProp.org.gradle.internal.http.socketTimeout=120000\n"
            "systemProp.org.gradle.internal.repository.max.tentatives=6\n"
            "systemProp.org.gradle.internal.repository.initial.backoff=2000\n"
        )
        gp.write_text(gp_txt, encoding="utf-8")
        print(f"OK {gp} -> HTTP retry & timeout properties")


def patch_app_gradle() -> None:
    fp = APP_DIR / "build.gradle"
    txt = fp.read_text(encoding="utf-8")
    if "com.chaquo.python" not in txt:
        txt = txt.replace(
            "apply plugin: 'com.android.application'",
            "apply plugin: 'com.android.application'\napply plugin: 'org.jetbrains.kotlin.android'\napply plugin: 'com.chaquo.python'",
            1,
        )
    if "abiFilters" not in txt:
        txt = txt.replace(
            "defaultConfig {",
            'defaultConfig {\n        ndk { abiFilters "arm64-v8a" }',
            1,
        )
    if "compileOptions" not in txt:
        txt = txt.replace(
            "android {",
            "android {\n    compileOptions {\n        sourceCompatibility JavaVersion.VERSION_21\n        targetCompatibility JavaVersion.VERSION_21\n    }\n    kotlinOptions {\n        jvmTarget = '21'\n    }",
            1,
        )
    if "chaquopy {" not in txt:
        chaquo_block = """
chaquopy {
    defaultConfig {
        version = "3.12"
        pip {
            install "requests>=2.32.0"
            install "urllib3>=2.2.0"
            install "certifi>=2024.0.0"
            install "tzdata>=2024.1"
            install "cryptography>=42.0.0"
        }
    }
}
"""
        txt = txt + "\n" + chaquo_block
    fp.write_text(txt, encoding="utf-8")
    print(f"OK {fp}")


def patch_manifest() -> None:
    fp = APP_DIR / "src" / "main" / "AndroidManifest.xml"
    txt = fp.read_text(encoding="utf-8")
    perms = [
        '<uses-permission android:name="android.permission.INTERNET" />',
        '<uses-permission android:name="android.permission.ACCESS_WIFI_STATE" />',
        '<uses-permission android:name="android.permission.CHANGE_WIFI_MULTICAST_STATE" />',
        '<uses-permission android:name="android.permission.FOREGROUND_SERVICE" />',
        '<uses-permission android:name="android.permission.FOREGROUND_SERVICE_MEDIA_PLAYBACK" />',
        '<uses-permission android:name="android.permission.POST_NOTIFICATIONS" />',
    ]
    for p in perms:
        if p not in txt:
            txt = txt.replace("<application", f"    {p}\n    <application", 1)
    if "usesCleartextTraffic" not in txt:
        txt = txt.replace("<application", '<application android:usesCleartextTraffic="true"', 1)
    if "ScenaBackendService" not in txt:
        svc = (
            '        <service\n'
            '            android:name=".ScenaBackendService"\n'
            '            android:exported="false"\n'
            '            android:foregroundServiceType="mediaPlayback" />\n'
            '    </application>'
        )
        txt = txt.replace("</application>", svc, 1)
    fp.write_text(txt, encoding="utf-8")
    print(f"OK {fp}")


def install_kotlin_bridge() -> None:
    JAVA_PKG_DIR.mkdir(parents=True, exist_ok=True)
    for name in ("ScenaBackendService.kt", "ScenaBridgePlugin.kt"):
        src = ROOT / "mobile" / "android-bridge" / name
        if src.is_file():
            shutil.copy2(src, JAVA_PKG_DIR / name)
            print(f"OK copied {name}")

    ma_java = JAVA_PKG_DIR / "MainActivity.java"
    if ma_java.is_file():
        patched = (
            "package com.scena.app;\n\n"
            "import android.Manifest;\n"
            "import android.content.pm.PackageManager;\n"
            "import android.graphics.Color;\n"
            "import android.os.Build;\n"
            "import android.os.Bundle;\n"
            "import android.view.View;\n"
            "import android.webkit.WebSettings;\n"
            "import android.webkit.WebView;\n"
            "import androidx.activity.OnBackPressedCallback;\n"
            "import androidx.core.app.ActivityCompat;\n"
            "import androidx.core.content.ContextCompat;\n"
            "import androidx.core.graphics.Insets;\n"
            "import androidx.core.view.ViewCompat;\n"
            "import androidx.core.view.WindowCompat;\n"
            "import androidx.core.view.WindowInsetsCompat;\n"
            "import androidx.core.view.WindowInsetsControllerCompat;\n"
            "import com.getcapacitor.BridgeActivity;\n\n"
            "public class MainActivity extends BridgeActivity {\n"
            "    @Override\n"
            "    public void onCreate(Bundle savedInstanceState) {\n"
            "        registerPlugin(ScenaBridgePlugin.class);\n"
            "        super.onCreate(savedInstanceState);\n"
            "        View decor = getWindow().getDecorView();\n"
            "        decor.setBackgroundColor(Color.parseColor(\"#141418\"));\n"
            "        WindowInsetsControllerCompat controller = WindowCompat.getInsetsController(getWindow(), decor);\n"
            "        if (controller != null) {\n"
            "            controller.setAppearanceLightStatusBars(false);\n"
            "            controller.setAppearanceLightNavigationBars(false);\n"
            "        }\n"
            "        View content = findViewById(android.R.id.content);\n"
            "        if (content != null) {\n"
            "            ViewCompat.setOnApplyWindowInsetsListener(content, (v, windowInsets) -> {\n"
            "                boolean barsVisible = windowInsets.isVisible(WindowInsetsCompat.Type.statusBars());\n"
            "                if (!barsVisible) {\n"
            "                    v.setPadding(0, 0, 0, 0);\n"
            "                    return WindowInsetsCompat.CONSUMED;\n"
            "                }\n"
            "                Insets bars = windowInsets.getInsets(\n"
            "                    WindowInsetsCompat.Type.systemBars()\n"
            "                        | WindowInsetsCompat.Type.displayCutout()\n"
            "                        | WindowInsetsCompat.Type.ime()\n"
            "                );\n"
            "                v.setPadding(bars.left, bars.top, bars.right, bars.bottom);\n"
            "                return WindowInsetsCompat.CONSUMED;\n"
            "            });\n"
            "            ViewCompat.requestApplyInsets(content);\n"
            "        }\n"
            "        if (getBridge() != null && getBridge().getWebView() != null) {\n"
            "            WebView wv = getBridge().getWebView();\n"
            "            WebSettings ws = wv.getSettings();\n"
            "            ws.setMediaPlaybackRequiresUserGesture(false);\n"
            "            ws.setMixedContentMode(WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE);\n"
            "        }\n"
            "        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {\n"
            "            @Override\n"
            "            public void handleOnBackPressed() {\n"
            "                WebView wv = (getBridge() != null) ? getBridge().getWebView() : null;\n"
            "                if (wv == null) {\n"
            "                    moveTaskToBack(true);\n"
            "                    return;\n"
            "                }\n"
            "                wv.evaluateJavascript(\n"
            "                    \"(function(){try{return window.__scenaHandleAndroidBack ? String(window.__scenaHandleAndroidBack()) : 'exit';}catch(e){return 'exit';}})()\",\n"
            "                    val -> {\n"
            "                        if (val != null && val.contains(\"handled\")) {\n"
            "                            return;\n"
            "                        }\n"
            "                        moveTaskToBack(true);\n"
            "                    }\n"
            "                );\n"
            "            }\n"
            "        });\n"
            "        if (Build.VERSION.SDK_INT >= 33) {\n"
            "            if (ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {\n"
            "                ActivityCompat.requestPermissions(this, new String[]{Manifest.permission.POST_NOTIFICATIONS}, 1001);\n"
            "            }\n"
            "        }\n"
            "    }\n"
            "}\n"
        )
        ma_java.write_text(patched, encoding="utf-8")
        print(f"OK updated MainActivity.java with ScenaBridgePlugin + WindowInsetsCompat + Back + Autoplay")


def sync_python_sources() -> None:
    PY_SRC_DIR.mkdir(parents=True, exist_ok=True)
    # Rimuove eventuali vecchi modules_src copiati in precedenza: su Android i moduli
    # si scaricano dallo Store in filesDir/modules (evita override stale 1.0.7, errore adapter.py e +80MB di APK).
    stale_mods = PY_SRC_DIR / "modules_src"
    if stale_mods.exists():
        shutil.rmtree(stale_mods)
        print(f"OK removed stale {stale_mods}")

    src = ROOT / "backend"
    dst = PY_SRC_DIR / "backend"
    if src.is_dir():
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.exe", "*.dll"))
        print(f"OK synced backend -> {dst}")


def main() -> int:
    patch_gradle_wrapper()
    patch_variables_gradle()
    patch_root_gradle()
    patch_app_gradle()
    patch_manifest()
    install_kotlin_bridge()
    sync_python_sources()
    print("SCENA Android Chaquopy setup COMPLETATO.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
