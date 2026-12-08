package com.neoos.phonebridge

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast

class MainActivity : Activity() {
    private lateinit var endpoint: EditText
    private lateinit var token: EditText
    private lateinit var status: TextView
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val prefs = getSharedPreferences("bridge", MODE_PRIVATE)
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(28, 24, 28, 24) }
        val scroll = ScrollView(this)
        val title = TextView(this).apply { text = "PhoneBridge"; textSize = 26f }
        val intro = TextView(this).apply {
            text = "Consent-based phone-control prototype. Connect only to a trusted server. A persistent notification stays visible while connected. This app does not connect to ChatGPT by itself."
            textSize = 15f
        }
        endpoint = EditText(this).apply { hint = "Secure WebSocket URL (wss://…)"; setSingleLine(true); setText(prefs.getString("endpoint", "")) }
        token = EditText(this).apply { hint = "Pairing token"; setSingleLine(true); setText(prefs.getString("token", "")); inputType = 129 }
        status = TextView(this).apply { text = "Status: disconnected"; textSize = 15f }
        fun button(label: String, action: () -> Unit) = Button(this).apply { text = label; setOnClickListener { action() } }
        root.addView(title); root.addView(intro)
        root.addView(endpoint, ViewGroup.LayoutParams(-1, -2)); root.addView(token, ViewGroup.LayoutParams(-1, -2))
        root.addView(button("Save connection settings") {
            prefs.edit().putString("endpoint", endpoint.text.toString().trim()).putString("token", token.text.toString()).apply()
            status.text = "Status: settings saved on this phone"
        })
        root.addView(button("Enable phone-control accessibility") {
            startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
            Toast.makeText(this, "Find PhoneBridge and enable it only if you want remote control.", Toast.LENGTH_LONG).show()
        })
        root.addView(button("Connect (show persistent notification)") {
            val url = endpoint.text.toString().trim(); val key = token.text.toString()
            if (!url.startsWith("wss://") || key.length < 16) {
                Toast.makeText(this, "Use a wss:// URL and a token of at least 16 characters.", Toast.LENGTH_LONG).show()
            } else {
                prefs.edit().putString("endpoint", url).putString("token", key).apply()
                if (Build.VERSION.SDK_INT >= 33) requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 7)
                startForegroundService(Intent(this, BridgeService::class.java).setAction(BridgeService.ACTION_CONNECT))
                status.text = "Status: connecting…"
            }
        })
        root.addView(button("Disconnect") {
            startService(Intent(this, BridgeService::class.java).setAction(BridgeService.ACTION_DISCONNECT))
            status.text = "Status: disconnected"
        })
        root.addView(button("Open app settings") { startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName"))) })
        scroll.addView(root); setContentView(scroll)
    }
}
