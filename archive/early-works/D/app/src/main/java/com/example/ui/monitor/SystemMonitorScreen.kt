package com.example.ui.monitor

import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.DeveloperBoard
import androidx.compose.material.icons.filled.Memory
import androidx.compose.material.icons.filled.NetworkCheck
import androidx.compose.material.icons.filled.Storage
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.example.ui.vm.LinuxVmViewModel

data class ProcessItem(
    val pid: Int,
    val user: String,
    val cpuPercent: Float,
    val memPercent: Float,
    val command: String
)

@Composable
fun SystemMonitorScreen(viewModel: LinuxVmViewModel) {
    val metrics by viewModel.systemMetrics.collectAsState()
    val activeVm by viewModel.activeVm.collectAsState()

    val animatedCpu by animateFloatAsState(targetValue = metrics.cpuUsagePercent / 100f, label = "cpu")
    val animatedRam by animateFloatAsState(
        targetValue = metrics.ramUsedMb.toFloat() / metrics.ramTotalMb,
        label = "ram"
    )

    val sampleProcesses = listOf(
        ProcessItem(1, "root", 0.0f, 0.6f, "systemd"),
        ProcessItem(120, "root", 0.1f, 0.2f, "sshd"),
        ProcessItem(284, "nginx", 0.4f, 1.2f, "nginx: worker process"),
        ProcessItem(310, "user", 0.0f, 0.3f, "bash"),
        ProcessItem(342, "user", 3.2f, 2.4f, "python3 /home/user/script.py"),
        ProcessItem(412, "user", 1.8f, 1.1f, "node server.js")
    )

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .background(MaterialTheme.colorScheme.background)
            .padding(16.dp)
    ) {
        item {
            Text(
                text = "System Performance Monitor",
                style = MaterialTheme.typography.titleLarge,
                fontWeight = FontWeight.Bold
            )
            Text(
                text = "Live hypervisor metrics for ${activeVm?.name ?: "VM"}",
                style = MaterialTheme.typography.bodyMedium,
                color = Color.Gray
            )

            Spacer(modifier = Modifier.height(16.dp))
        }

        // Gauges Row
        item {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(bottom = 12.dp),
                horizontalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                MetricCard(
                    title = "vCPU Usage",
                    value = "${metrics.cpuUsagePercent.toInt()}%",
                    progress = animatedCpu,
                    color = Color(0xFF00FF66),
                    icon = Icons.Default.DeveloperBoard,
                    modifier = Modifier.weight(1f)
                )

                MetricCard(
                    title = "RAM Usage",
                    value = "${metrics.ramUsedMb} / ${metrics.ramTotalMb} MB",
                    progress = animatedRam,
                    color = Color(0xFFFFD54F),
                    icon = Icons.Default.Memory,
                    modifier = Modifier.weight(1f)
                )
            }
        }

        item {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(bottom = 16.dp),
                horizontalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                MetricCard(
                    title = "Disk Space",
                    value = "${metrics.diskUsedGb} / ${metrics.diskTotalGb} GB",
                    progress = metrics.diskUsedGb / metrics.diskTotalGb,
                    color = Color(0xFF64B5F6),
                    icon = Icons.Default.Storage,
                    modifier = Modifier.weight(1f)
                )

                MetricCard(
                    title = "Network Throughput",
                    value = "Rx: ${metrics.networkRxKbps.toInt()} KB/s | Tx: ${metrics.networkTxKbps.toInt()} KB/s",
                    progress = 0.4f,
                    color = Color(0xFFBD93F9),
                    icon = Icons.Default.NetworkCheck,
                    modifier = Modifier.weight(1f)
                )
            }
        }

        item {
            Text(
                text = "Active Process Table (${metrics.activeProcesses} Running)",
                style = MaterialTheme.typography.titleMedium,
                fontWeight = FontWeight.Bold,
                modifier = Modifier.padding(bottom = 8.dp)
            )
        }

        items(sampleProcesses) { proc ->
            ProcessRowItem(proc = proc)
        }
    }
}

@Composable
private fun MetricCard(
    title: String,
    value: String,
    progress: Float,
    color: Color,
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    modifier: Modifier = Modifier
) {
    Card(
        shape = RoundedCornerShape(16.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceVariant),
        modifier = modifier
    ) {
        Column(modifier = Modifier.padding(16.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(imageVector = icon, contentDescription = null, tint = color, modifier = Modifier.size(20.dp))
                Spacer(modifier = Modifier.width(6.dp))
                Text(text = title, style = MaterialTheme.typography.labelMedium, color = Color.Gray)
            }
            Spacer(modifier = Modifier.height(8.dp))
            Text(text = value, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
            Spacer(modifier = Modifier.height(8.dp))
            LinearProgressIndicator(
                progress = { progress.coerceIn(0f, 1f) },
                color = color,
                trackColor = color.copy(alpha = 0.2f),
                modifier = Modifier.fillMaxWidth()
            )
        }
    }
}

@Composable
private fun ProcessRowItem(proc: ProcessItem) {
    Card(
        shape = RoundedCornerShape(12.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceVariant),
        modifier = Modifier
            .fillMaxWidth()
            .padding(bottom = 6.dp)
            .testTag("proc_item_${proc.pid}")
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(12.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Column {
                Text(
                    text = "${proc.command} (PID: ${proc.pid})",
                    style = TextStyle(fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold, fontSize = 13.sp)
                )
                Text(
                    text = "User: ${proc.user} | %CPU: ${proc.cpuPercent}% | %MEM: ${proc.memPercent}%",
                    style = TextStyle(fontFamily = FontFamily.Monospace, fontSize = 11.sp, color = Color.Gray)
                )
            }

            Surface(
                shape = RoundedCornerShape(8.dp),
                color = Color(0xFFFF5252).copy(alpha = 0.15f)
            ) {
                Text(
                    text = "kill -9",
                    color = Color(0xFFFF5252),
                    style = TextStyle(fontFamily = FontFamily.Monospace, fontSize = 10.sp, fontWeight = FontWeight.Bold),
                    modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp)
                )
            }
        }
    }
}
