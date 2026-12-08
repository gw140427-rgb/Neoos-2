package com.neoos.phonebridge

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.graphics.Path
import android.os.Handler
import android.os.Looper
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import org.json.JSONObject

class PhoneAccessibilityService : AccessibilityService() {
    override fun onAccessibilityEvent(event: AccessibilityEvent?) { }
    override fun onInterrupt() { }
    override fun onServiceConnected() { instance = this }
    override fun onDestroy() { if (instance === this) instance = null; super.onDestroy() }

    fun execute(raw: String): String {
        val cmd = JSONObject(raw)
        return when (cmd.optString("action")) {
            "back" -> if (performGlobalAction(GLOBAL_ACTION_BACK)) "ok" else "failed"
            "home" -> if (performGlobalAction(GLOBAL_ACTION_HOME)) "ok" else "failed"
            "notifications" -> if (performGlobalAction(GLOBAL_ACTION_NOTIFICATIONS)) "ok" else "failed"
            "tap" -> gesture(cmd.optDouble("x", -1.0).toFloat(), cmd.optDouble("y", -1.0).toFloat(), cmd.optDouble("x", -1.0).toFloat(), cmd.optDouble("y", -1.0).toFloat(), 80)
            "swipe" -> gesture(cmd.optDouble("x1", -1.0).toFloat(), cmd.optDouble("y1", -1.0).toFloat(), cmd.optDouble("x2", -1.0).toFloat(), cmd.optDouble("y2", -1.0).toFloat(), cmd.optLong("durationMs", 350))
            "type" -> typeIntoFocusedField(cmd.optString("text"))
            else -> "unsupported_action"
        }
    }

    private fun gesture(x1: Float, y1: Float, x2: Float, y2: Float, duration: Long): String {
        if (x1 < 0 || y1 < 0 || x2 < 0 || y2 < 0 || duration !in 1..2000) return "invalid_gesture"
        val path = Path().apply { moveTo(x1, y1); lineTo(x2, y2) }
        val gesture = GestureDescription.Builder().addStroke(GestureDescription.StrokeDescription(path, 0, duration)).build()
        dispatchGesture(gesture, object : GestureResultCallback() {}, Handler(Looper.getMainLooper()))
        return "queued"
    }

    private fun typeIntoFocusedField(text: String): String {
        if (text.length > 500) return "text_too_long"
        val root: AccessibilityNodeInfo = rootInActiveWindow ?: return "no_active_window"
        val focused = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT) ?: return "no_focused_field"
        val args = android.os.Bundle().apply { putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text) }
        val ok = focused.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)
        focused.recycle(); root.recycle()
        return if (ok) "ok" else "set_text_failed"
    }

    companion object { @Volatile var instance: PhoneAccessibilityService? = null }
}
