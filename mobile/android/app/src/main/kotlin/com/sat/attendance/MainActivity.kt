package com.sat.attendance

import android.content.ActivityNotFoundException
import android.content.Intent
import android.provider.Settings
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "sat/device")
            .setMethodCallHandler { call, result ->
                when (call.method) {
                    // Developer options switched on (they allow fake GPS apps).
                    "developerMode" -> result.success(
                        Settings.Global.getInt(
                            contentResolver, Settings.Global.DEVELOPMENT_SETTINGS_ENABLED, 0
                        ) != 0
                    )
                    // Straight to Developer options, where the switch at the top turns them
                    // off; the main Settings screen if this phone has no direct link.
                    "openDeveloperSettings" -> {
                        val opened = listOf(
                            Settings.ACTION_APPLICATION_DEVELOPMENT_SETTINGS,
                            Settings.ACTION_SETTINGS,
                        ).any { action ->
                            try {
                                startActivity(
                                    Intent(action).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                                )
                                true
                            } catch (e: ActivityNotFoundException) {
                                false
                            }
                        }
                        result.success(opened)
                    }
                    else -> result.notImplemented()
                }
            }
    }
}
