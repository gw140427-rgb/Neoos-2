package com.example.ui.terminal

import androidx.compose.ui.graphics.Color

enum class TerminalTheme(
    val title: String,
    val background: Color,
    val textColor: Color,
    val promptColor: Color,
    val accentColor: Color,
    val cursorColor: Color
) {
    UBUNTU(
        title = "Ubuntu Dark",
        background = Color(0xFF300A24),
        textColor = Color(0xFFFFFFFF),
        promptColor = Color(0xFF4E9A06),
        accentColor = Color(0xFFE95420),
        cursorColor = Color(0xFFE95420)
    ),
    CYBERPUNK(
        title = "Matrix Cyber",
        background = Color(0xFF0D1117),
        textColor = Color(0xFF00FF66),
        promptColor = Color(0xFF00E5FF),
        accentColor = Color(0xFFFF0055),
        cursorColor = Color(0xFF00FF66)
    ),
    SOLARIZED(
        title = "Solarized Dark",
        background = Color(0xFF002B36),
        textColor = Color(0xFF839496),
        promptColor = Color(0xFFB58900),
        accentColor = Color(0xFF268BD2),
        cursorColor = Color(0xFF2AA198)
    ),
    MONOKAI(
        title = "Monokai Pro",
        background = Color(0xFF272822),
        textColor = Color(0xFFF8F8F2),
        promptColor = Color(0xFFA6E22E),
        accentColor = Color(0xFFF92672),
        cursorColor = Color(0xFF66D9EF)
    ),
    DRACULA(
        title = "Dracula Neon",
        background = Color(0xFF282A36),
        textColor = Color(0xFFF8F8F2),
        promptColor = Color(0xFF50FA7B),
        accentColor = Color(0xFFBD93F9),
        cursorColor = Color(0xFFFF79C6)
    )
}

data class TerminalLine(
    val id: Long = System.currentTimeMillis() + (0..1000).random(),
    val text: String,
    val type: LineType = LineType.OUTPUT,
    val timestamp: String = ""
)

enum class LineType {
    PROMPT,
    OUTPUT,
    ERROR,
    SYSTEM,
    AI_RESPONSE
}

data class SystemMetrics(
    val cpuUsagePercent: Float = 18f,
    val ramUsedMb: Int = 412,
    val ramTotalMb: Int = 2048,
    val diskUsedGb: Float = 2.4f,
    val diskTotalGb: Int = 20,
    val networkRxKbps: Float = 42.5f,
    val networkTxKbps: Float = 12.8f,
    val activeProcesses: Int = 24
)
