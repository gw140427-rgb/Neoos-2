package com.example.ui.terminal

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.filled.AutoAwesome
import androidx.compose.material.icons.filled.ClearAll
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Code
import androidx.compose.material.icons.filled.ContentCopy
import androidx.compose.material.icons.filled.Memory
import androidx.compose.material.icons.filled.Palette
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Terminal
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.example.ui.vm.LinuxVmViewModel
import kotlinx.coroutines.launch

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TerminalScreen(viewModel: LinuxVmViewModel) {
    val activeVm by viewModel.activeVm.collectAsState()
    val pwd by viewModel.currentWorkingDir.collectAsState()
    val terminalOutput by viewModel.terminalOutput.collectAsState()
    val theme by viewModel.terminalTheme.collectAsState()
    val isHtopActive by viewModel.isHtopActive.collectAsState()
    val metrics by viewModel.systemMetrics.collectAsState()

    var inputCommand by remember { mutableStateOf("") }
    var showThemeDialog by remember { mutableStateOf(false) }
    var showAiSheet by remember { mutableStateOf(false) }
    var aiPromptInput by remember { mutableStateOf("") }

    val listState = rememberLazyListState()
    val clipboardManager = LocalClipboardManager.current
    val coroutineScope = rememberCoroutineScope()

    // Auto-scroll to bottom on new output
    LaunchedEffect(terminalOutput.size) {
        if (terminalOutput.isNotEmpty()) {
            listState.animateScrollToItem(terminalOutput.size - 1)
        }
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(theme.background)
    ) {
        Column(modifier = Modifier.fillMaxSize()) {
            // Terminal Top Bar
            Surface(
                color = Color(0xFF1E1E1E),
                tonalElevation = 4.dp,
                modifier = Modifier.fillMaxWidth()
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 12.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        // Mac/Linux Window Controls
                        Box(
                            modifier = Modifier
                                .size(12.dp)
                                .clip(CircleShape)
                                .background(Color(0xFFFF5F56))
                        )
                        Spacer(modifier = Modifier.width(6.dp))
                        Box(
                            modifier = Modifier
                                .size(12.dp)
                                .clip(CircleShape)
                                .background(Color(0xFFFFBD2E))
                        )
                        Spacer(modifier = Modifier.width(6.dp))
                        Box(
                            modifier = Modifier
                                .size(12.dp)
                                .clip(CircleShape)
                                .background(Color(0xFF27C93F))
                        )
                        Spacer(modifier = Modifier.width(12.dp))

                        Icon(
                            imageVector = Icons.Default.Terminal,
                            contentDescription = null,
                            tint = theme.accentColor,
                            modifier = Modifier.size(18.dp)
                        )
                        Spacer(modifier = Modifier.width(6.dp))
                        Text(
                            text = "${activeVm?.name ?: "Linux VM"} - Shell",
                            color = Color.White,
                            style = TextStyle(
                                fontFamily = FontFamily.Monospace,
                                fontSize = 13.sp,
                                fontWeight = FontWeight.Bold
                            )
                        )
                    }

                    Row(verticalAlignment = Alignment.CenterVertically) {
                        IconButton(
                            onClick = { showAiSheet = true },
                            modifier = Modifier
                                .size(32.dp)
                                .testTag("btn_ai_helper")
                        ) {
                            Icon(
                                imageVector = Icons.Default.AutoAwesome,
                                contentDescription = "AI Assistant",
                                tint = Color(0xFF00E5FF),
                                modifier = Modifier.size(18.dp)
                            )
                        }

                        IconButton(
                            onClick = { showThemeDialog = true },
                            modifier = Modifier
                                .size(32.dp)
                                .testTag("btn_theme_select")
                        ) {
                            Icon(
                                imageVector = Icons.Default.Palette,
                                contentDescription = "Terminal Color Theme",
                                tint = theme.accentColor,
                                modifier = Modifier.size(18.dp)
                            )
                        }

                        IconButton(
                            onClick = { viewModel.clearTerminal() },
                            modifier = Modifier
                                .size(32.dp)
                                .testTag("btn_clear_terminal")
                        ) {
                            Icon(
                                imageVector = Icons.Default.ClearAll,
                                contentDescription = "Clear Console",
                                tint = Color.Gray,
                                modifier = Modifier.size(18.dp)
                            )
                        }
                    }
                }
            }

            // Quick AI Prompt Pill Bar
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(Color(0xFF161B22))
                    .padding(horizontal = 12.dp, vertical = 6.dp)
                    .horizontalScroll(rememberScrollState()),
                verticalAlignment = Alignment.CenterVertically
            ) {
                val quickCmds = listOf(
                    "neofetch",
                    "ls -la",
                    "htop",
                    "python3 /home/user/scripts/python_demo.py",
                    "bash /home/user/scripts/sys_info.sh",
                    "apt update",
                    "ai How do I create a web server?"
                )
                quickCmds.forEach { cmd ->
                    Surface(
                        shape = RoundedCornerShape(12.dp),
                        color = Color(0xFF21262D),
                        modifier = Modifier
                            .padding(end = 6.dp)
                            .clickable {
                                viewModel.executeCommand(cmd)
                            }
                    ) {
                        Text(
                            text = cmd,
                            color = theme.accentColor,
                            style = TextStyle(fontFamily = FontFamily.Monospace, fontSize = 11.sp),
                            modifier = Modifier.padding(horizontal = 10.dp, vertical = 4.dp)
                        )
                    }
                }
            }

            // Console Buffer Output List
            LazyColumn(
                state = listState,
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth()
                    .padding(horizontal = 12.dp, vertical = 8.dp)
            ) {
                items(terminalOutput, key = { it.id }) { line ->
                    val color = when (line.type) {
                        LineType.PROMPT -> theme.promptColor
                        LineType.ERROR -> Color(0xFFFF5252)
                        LineType.SYSTEM -> Color(0xFF64B5F6)
                        LineType.AI_RESPONSE -> Color(0xFF00E5FF)
                        LineType.OUTPUT -> theme.textColor
                    }

                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(vertical = 2.dp)
                    ) {
                        Text(
                            text = line.text,
                            color = color,
                            style = TextStyle(
                                fontFamily = FontFamily.Monospace,
                                fontSize = 13.sp,
                                lineHeight = 18.sp
                            )
                        )
                    }
                }
            }

            // On-Screen Linux Virtual Keyboard Bar
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(Color(0xFF161B22))
                    .padding(horizontal = 8.dp, vertical = 4.dp)
                    .horizontalScroll(rememberScrollState()),
                verticalAlignment = Alignment.CenterVertically
            ) {
                val softKeys = listOf(
                    "Tab" to { inputCommand += "  " },
                    "Ctrl+C" to { viewModel.executeCommand("^C") },
                    "Ctrl+L" to { viewModel.clearTerminal() },
                    "|" to { inputCommand += "|" },
                    "/" to { inputCommand += "/" },
                    "~" to { inputCommand += "~" },
                    "-" to { inputCommand += "-" },
                    ">" to { inputCommand += ">" },
                    "$" to { inputCommand += "$" },
                    "&" to { inputCommand += "&" }
                )

                softKeys.forEach { (label, action) ->
                    Surface(
                        shape = RoundedCornerShape(6.dp),
                        color = Color(0xFF2D333B),
                        modifier = Modifier
                            .padding(end = 4.dp)
                            .clickable { action() }
                    ) {
                        Text(
                            text = label,
                            color = Color.White,
                            style = TextStyle(
                                fontFamily = FontFamily.Monospace,
                                fontSize = 11.sp,
                                fontWeight = FontWeight.Bold
                            ),
                            modifier = Modifier.padding(horizontal = 8.dp, vertical = 6.dp)
                        )
                    }
                }
            }

            // Terminal Input Prompt Box
            Surface(
                color = Color(0xFF1E1E1E),
                modifier = Modifier.fillMaxWidth()
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 12.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "user@${activeVm?.hostname ?: "vm"}:${shortenDir(pwd)}$ ",
                        color = theme.promptColor,
                        style = TextStyle(
                            fontFamily = FontFamily.Monospace,
                            fontSize = 13.sp,
                            fontWeight = FontWeight.Bold
                        )
                    )

                    BasicTextField(
                        value = inputCommand,
                        onValueChange = { inputCommand = it },
                        textStyle = TextStyle(
                            color = theme.textColor,
                            fontFamily = FontFamily.Monospace,
                            fontSize = 13.sp
                        ),
                        cursorBrush = SolidColor(theme.cursorColor),
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(autoCorrectEnabled = false),
                        keyboardActions = KeyboardActions(
                            onDone = {
                                if (inputCommand.isNotBlank()) {
                                    viewModel.executeCommand(inputCommand)
                                    inputCommand = ""
                                }
                            }
                        ),
                        modifier = Modifier
                            .weight(1f)
                            .testTag("terminal_input_field")
                    )

                    IconButton(
                        onClick = {
                            if (inputCommand.isNotBlank()) {
                                viewModel.executeCommand(inputCommand)
                                inputCommand = ""
                            }
                        },
                        modifier = Modifier
                            .size(36.dp)
                            .testTag("btn_send_cmd")
                    ) {
                        Icon(
                            imageVector = Icons.AutoMirrored.Filled.Send,
                            contentDescription = "Run Command",
                            tint = theme.accentColor
                        )
                    }
                }
            }
        }

        // Htop Overlay View
        if (isHtopActive) {
            HtopOverlayView(
                metrics = metrics,
                onClose = { viewModel.closeHtop() }
            )
        }

        // Color Theme Modal Sheet
        if (showThemeDialog) {
            ThemeSelectorSheet(
                currentTheme = theme,
                onSelectTheme = { selected ->
                    viewModel.setTerminalTheme(selected)
                    showThemeDialog = false
                },
                onDismiss = { showThemeDialog = false }
            )
        }

        // AI Assistant Sheet
        if (showAiSheet) {
            AiAssistantSheet(
                onSendQuestion = { question ->
                    viewModel.executeCommand("ai $question")
                    showAiSheet = false
                },
                onDismiss = { showAiSheet = false }
            )
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ThemeSelectorSheet(
    currentTheme: TerminalTheme,
    onSelectTheme: (TerminalTheme) -> Unit,
    onDismiss: () -> Unit
) {
    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = rememberModalBottomSheetState()
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(20.dp)
        ) {
            Text(
                text = "Terminal Color Theme",
                style = MaterialTheme.typography.titleLarge,
                fontWeight = FontWeight.Bold,
                color = MaterialTheme.colorScheme.onSurface
            )
            Spacer(modifier = Modifier.height(16.dp))

            TerminalTheme.entries.forEach { t ->
                val isSelected = t == currentTheme
                Surface(
                    shape = RoundedCornerShape(12.dp),
                    color = t.background,
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(vertical = 4.dp)
                        .clickable { onSelectTheme(t) }
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(16.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Box(
                                modifier = Modifier
                                    .size(20.dp)
                                    .clip(CircleShape)
                                    .background(t.promptColor)
                            )
                            Spacer(modifier = Modifier.width(12.dp))
                            Text(
                                text = t.title,
                                color = t.textColor,
                                style = TextStyle(fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold)
                            )
                        }
                        if (isSelected) {
                            Surface(
                                shape = RoundedCornerShape(8.dp),
                                color = t.accentColor
                            ) {
                                Text(
                                    text = "Active",
                                    color = Color.White,
                                    fontSize = 11.sp,
                                    modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp)
                                )
                            }
                        }
                    }
                }
            }
            Spacer(modifier = Modifier.height(24.dp))
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun AiAssistantSheet(
    onSendQuestion: (String) -> Unit,
    onDismiss: () -> Unit
) {
    var promptText by remember { mutableStateOf("") }

    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = rememberModalBottomSheetState()
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(20.dp)
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(
                    imageVector = Icons.Default.AutoAwesome,
                    contentDescription = null,
                    tint = Color(0xFF00E5FF)
                )
                Spacer(modifier = Modifier.width(8.dp))
                Text(
                    text = "Gemini Linux Shell Assistant",
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.Bold
                )
            }
            Text(
                text = "Ask questions, generate bash scripts, or troubleshoot shell errors.",
                style = MaterialTheme.typography.bodySmall,
                color = Color.Gray,
                modifier = Modifier.padding(top = 4.dp)
            )

            Spacer(modifier = Modifier.height(16.dp))

            OutlinedTextField(
                value = promptText,
                onValueChange = { promptText = it },
                placeholder = { Text("e.g. How do I setup an Nginx reverse proxy?") },
                modifier = Modifier.fillMaxWidth(),
                colors = OutlinedTextFieldDefaults.colors()
            )

            Spacer(modifier = Modifier.height(16.dp))

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.End
            ) {
                TextButton(onClick = onDismiss) {
                    Text("Cancel")
                }
                Spacer(modifier = Modifier.width(8.dp))
                Surface(
                    shape = RoundedCornerShape(12.dp),
                    color = Color(0xFF00E5FF),
                    modifier = Modifier.clickable {
                        if (promptText.isNotBlank()) {
                            onSendQuestion(promptText)
                        }
                    }
                ) {
                    Text(
                        text = "Ask AI",
                        color = Color.Black,
                        fontWeight = FontWeight.Bold,
                        modifier = Modifier.padding(horizontal = 20.dp, vertical = 10.dp)
                    )
                }
            }
            Spacer(modifier = Modifier.height(24.dp))
        }
    }
}

@Composable
private fun HtopOverlayView(
    metrics: com.example.ui.terminal.SystemMetrics,
    onClose: () -> Unit
) {
    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color(0xFF0D1117))
            .padding(12.dp)
    ) {
        Column(modifier = Modifier.fillMaxSize()) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "htop - Interactive System Monitor",
                    color = Color(0xFF00FF66),
                    style = TextStyle(fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold)
                )
                IconButton(onClick = onClose) {
                    Icon(imageVector = Icons.Default.Close, contentDescription = "Close", tint = Color.White)
                }
            }

            Spacer(modifier = Modifier.height(8.dp))

            // CPU Cores meters
            Text(
                text = "CPU [||||||||||||||||||||||||||||| ${metrics.cpuUsagePercent.toInt()}%]",
                color = Color(0xFF00E5FF),
                style = TextStyle(fontFamily = FontFamily.Monospace, fontSize = 12.sp)
            )
            LinearProgressIndicator(
                progress = { metrics.cpuUsagePercent / 100f },
                color = Color(0xFF00FF66),
                trackColor = Color(0xFF21262D),
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(vertical = 4.dp)
            )

            Text(
                text = "Mem [||||||||||||||| ${metrics.ramUsedMb}/${metrics.ramTotalMb}MB]",
                color = Color(0xFFFFD54F),
                style = TextStyle(fontFamily = FontFamily.Monospace, fontSize = 12.sp)
            )
            LinearProgressIndicator(
                progress = { metrics.ramUsedMb.toFloat() / metrics.ramTotalMb },
                color = Color(0xFFFFD54F),
                trackColor = Color(0xFF21262D),
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(vertical = 4.dp)
            )

            Spacer(modifier = Modifier.height(16.dp))

            Text(
                text = "  PID USER      PRI  NI  VIRT   RES   SHR S %CPU %MEM     TIME+ Command",
                color = Color.Black,
                modifier = Modifier
                    .fillMaxWidth()
                    .background(Color(0xFF00FF66))
                    .padding(4.dp),
                style = TextStyle(fontFamily = FontFamily.Monospace, fontSize = 11.sp, fontWeight = FontWeight.Bold)
            )

            val procList = listOf(
                "    1 root       20   0  168M  12M  8.4M S  0.0  0.6  0:02.14 systemd",
                "  142 root       20   0 15.4M 3.8M  3.1M S  0.0  0.2  0:00.08 sshd",
                "  284 nginx      20   0  112M  18M   10M S  0.3  0.9  0:01.45 nginx: worker process",
                "  310 user       20   0 12.8M 4.2M  3.4M S  0.0  0.2  0:00.32 bash",
                "  342 user       20   0 248M  48M   22M S  2.4  2.3  0:04.12 python3 /home/user/script.py",
                "  380 user       20   0  14.2M 5.1M  3.8M R  4.2  0.3  0:00.84 htop"
            )

            LazyColumn(modifier = Modifier.weight(1f)) {
                items(procList) { proc ->
                    Text(
                        text = proc,
                        color = Color.White,
                        style = TextStyle(fontFamily = FontFamily.Monospace, fontSize = 11.sp),
                        modifier = Modifier.padding(vertical = 2.dp)
                    )
                }
            }

            Surface(
                color = Color(0xFF161B22),
                modifier = Modifier.fillMaxWidth()
            ) {
                Text(
                    text = "F1 Help  F2 Setup  F3 Search  F5 Tree  F9 Kill  F10 Quit",
                    color = Color.Gray,
                    style = TextStyle(fontFamily = FontFamily.Monospace, fontSize = 11.sp),
                    modifier = Modifier.padding(8.dp)
                )
            }
        }
    }
}

private fun shortenDir(dir: String): String {
    return when {
        dir == "/home/user" -> "~"
        dir.startsWith("/home/user/") -> "~/" + dir.removePrefix("/home/user/")
        else -> dir
    }
}
