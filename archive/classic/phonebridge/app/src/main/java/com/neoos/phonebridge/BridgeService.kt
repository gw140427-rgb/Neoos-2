package com.neoos.phonebridge

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.os.Build
import android.os.IBinder
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONObject
import java.util.concurrent.TimeUnit

class BridgeService : Service() {
    private val client = OkHttpClient.Builder().pingInterval(25, TimeUnit.SECONDS).build()
    @Volatile private var socket: WebSocket? = null
    override fun onBind(intent: Intent?): IBinder? = null
    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_DISCONNECT -> { socket?.close(1000, "user disconnected"); socket = null; stopForeground(STOP_FOREGROUND_REMOVE); stopSelf() }
            ACTION_CONNECT -> connect()
        }
        return START_NOT_STICKY
    }

    private fun connect() {
        val notificationManager = getSystemService(NotificationManager::class.java)
        if (Build.VERSION.SDK_INT >= 26) notificationManager.createNotificationChannel(NotificationChannel(CHANNEL, "PhoneBridge connection", NotificationManager.IMPORTANCE_LOW))
        val notification = if (Build.VERSION.SDK_INT >= 26) Notification.Builder(this, CHANNEL) else Notification.Builder(this)
        startForeground(41, notification.setContentTitle("PhoneBridge is connected/connecting")
            .setContentText("Remote control is enabled. Tap Disconnect in PhoneBridge to stop.")
            .setSmallIcon(android.R.drawable.stat_sys_upload_done).setOngoing(true).build())
        val prefs = getSharedPreferences("bridge", MODE_PRIVATE)
        val url = prefs.getString("endpoint", "") ?: ""
        val key = prefs.getString("token", "") ?: ""
        if (!url.startsWith("wss://") || key.length < 16) { stopSelf(); return }
        socket?.cancel()
        val request = Request.Builder().url(url).header("Authorization", "Bearer $key").build()
        socket = client.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) { webSocket.send("{\"type\":\"hello\",\"client\":\"PhoneBridge\",\"protocol\":1}") }
            override fun onMessage(webSocket: WebSocket, text: String) {
                try {
                    val message = JSONObject(text)
                    if (message.optString("type") != "command") return
                    val id = message.optString("id")
                    val payload = message.optJSONObject("payload") ?: JSONObject()
                    val service = PhoneAccessibilityService.instance
                    val result = if (service == null) "accessibility_not_enabled" else try { service.execute(payload.toString()) } catch (_: Exception) { "invalid_command" }
                    webSocket.send(JSONObject().put("type", "result").put("id", id).put("result", result).toString())
                } catch (_: Exception) { webSocket.send("{\"type\":\"error\",\"error\":\"invalid_message\"}") }
            }
            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) { socket = null }
            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) { socket = null }
        })
    }

    override fun onDestroy() { socket?.close(1000, "service stopped"); socket = null; client.dispatcher.cancelAll(); super.onDestroy() }
    companion object { const val ACTION_CONNECT = "com.neoos.phonebridge.CONNECT"; const val ACTION_DISCONNECT = "com.neoos.phonebridge.DISCONNECT"; private const val CHANNEL = "phonebridge_control" }
}
