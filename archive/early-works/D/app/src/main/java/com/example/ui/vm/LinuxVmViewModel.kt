package com.example.ui.vm

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.example.data.local.CustomScriptEntity
import com.example.data.local.InstalledPackageEntity
import com.example.data.local.LinuxVmDatabase
import com.example.data.local.VirtualFileEntity
import com.example.data.local.VmInstanceEntity
import com.example.data.repository.VmRepository
import com.example.engine.LinuxShellEngine
import com.example.ui.terminal.LineType
import com.example.ui.terminal.SystemMetrics
import com.example.ui.terminal.TerminalLine
import com.example.ui.terminal.TerminalTheme
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

class LinuxVmViewModel(application: Application) : AndroidViewModel(application) {

    private val db = LinuxVmDatabase.getDatabase(application)
    private val repository = VmRepository(db.vmDao())
    private val shellEngine = LinuxShellEngine(repository)

    val allVms: StateFlow<List<VmInstanceEntity>> = repository.allVms
        .stateIn(
            scope = viewModelScope,
            started = SharingStarted.WhileSubscribed(5000),
            initialValue = emptyList()
        )

    val customScripts: StateFlow<List<CustomScriptEntity>> = repository.customScripts
        .stateIn(
            scope = viewModelScope,
            started = SharingStarted.WhileSubscribed(5000),
            initialValue = emptyList()
        )

    private val _activeVm = MutableStateFlow<VmInstanceEntity?>(null)
    val activeVm: StateFlow<VmInstanceEntity?> = _activeVm.asStateFlow()

    private val _currentWorkingDir = MutableStateFlow("/home/user")
    val currentWorkingDir: StateFlow<String> = _currentWorkingDir.asStateFlow()

    private val _terminalOutput = MutableStateFlow<List<TerminalLine>>(emptyList())
    val terminalOutput: StateFlow<List<TerminalLine>> = _terminalOutput.asStateFlow()

    private val _terminalTheme = MutableStateFlow(TerminalTheme.UBUNTU)
    val terminalTheme: StateFlow<TerminalTheme> = _terminalTheme.asStateFlow()

    private val _isHtopActive = MutableStateFlow(false)
    val isHtopActive: StateFlow<Boolean> = _isHtopActive.asStateFlow()

    private val _systemMetrics = MutableStateFlow(SystemMetrics())
    val systemMetrics: StateFlow<SystemMetrics> = _systemMetrics.asStateFlow()

    private val _virtualFiles = MutableStateFlow<List<VirtualFileEntity>>(emptyList())
    val virtualFiles: StateFlow<List<VirtualFileEntity>> = _virtualFiles.asStateFlow()

    private val _installedPackages = MutableStateFlow<List<InstalledPackageEntity>>(emptyList())
    val installedPackages: StateFlow<List<InstalledPackageEntity>> = _installedPackages.asStateFlow()

    init {
        viewModelScope.launch {
            repository.seedInitialDataIfNeeded()
            allVms.collect { vms ->
                if (vms.isNotEmpty()) {
                    val running = vms.firstOrNull { it.status == "RUNNING" } ?: vms.first()
                    if (_activeVm.value?.id != running.id) {
                        _activeVm.value = running
                        loadVmState(running.id)
                    }
                }
            }
        }

        // Live system metrics loop simulation
        viewModelScope.launch {
            while (true) {
                delay(2000)
                val currentVm = _activeVm.value
                if (currentVm != null && currentVm.status == "RUNNING") {
                    val cpu = (12..45).random().toFloat() + (0..9).random().toFloat() * 0.1f
                    val ram = (350..580).random()
                    val rx = (10..120).random().toFloat() * 0.8f
                    val tx = (5..40).random().toFloat() * 0.5f
                    _systemMetrics.value = SystemMetrics(
                        cpuUsagePercent = cpu,
                        ramUsedMb = ram,
                        ramTotalMb = currentVm.ramMb,
                        diskUsedGb = 2.4f,
                        diskTotalGb = currentVm.diskGb,
                        networkRxKbps = rx,
                        networkTxKbps = tx,
                        activeProcesses = (20..32).random()
                    )
                }
            }
        }
    }

    private fun loadVmState(vmId: Long) {
        viewModelScope.launch {
            repository.getVirtualFiles(vmId).collect { files ->
                _virtualFiles.value = files
            }
        }
        viewModelScope.launch {
            repository.getInstalledPackages(vmId).collect { pkgs ->
                _installedPackages.value = pkgs
            }
        }

        // Add welcome message in terminal
        val vm = _activeVm.value
        val banner = """
            ================================================================
            Welcome to ${vm?.distroType ?: "Linux"} Virtual Machine [${vm?.hostname ?: "linux-vm"}]
            Linux Kernel ${vm?.kernelVersion ?: "6.6.0-virt"} x86_64 / arm64
            
            Type 'help' for command list, 'neofetch' for system info,
            or 'ai <question>' to ask the Gemini Linux Shell Assistant.
            ================================================================
        """.trimIndent()

        _terminalOutput.value = listOf(
            TerminalLine(
                text = banner,
                type = LineType.SYSTEM,
                timestamp = getTimeString()
            )
        )
    }

    fun executeCommand(commandStr: String) {
        val vm = _activeVm.value ?: return
        val pwd = _currentWorkingDir.value
        val promptText = "user@${vm.hostname}:${shortenDir(pwd)}$ "

        // Append user prompt to terminal buffer
        val lines = _terminalOutput.value.toMutableList()
        lines.add(
            TerminalLine(
                text = "$promptText$commandStr",
                type = LineType.PROMPT,
                timestamp = getTimeString()
            )
        )
        _terminalOutput.value = lines

        viewModelScope.launch {
            val result = shellEngine.executeCommand(vm, commandStr, pwd)

            if (result.shouldClearTerminal) {
                _terminalOutput.value = emptyList()
                _currentWorkingDir.value = result.newWorkingDir
                return@launch
            }

            if (result.isInteractiveHtop) {
                _isHtopActive.value = true
                return@launch
            }

            _currentWorkingDir.value = result.newWorkingDir

            if (result.output.isNotEmpty()) {
                val updatedLines = _terminalOutput.value.toMutableList()
                val lineType = when {
                    result.exitCode != 0 -> LineType.ERROR
                    commandStr.trim().startsWith("ai ") || commandStr.trim().startsWith("gemini ") -> LineType.AI_RESPONSE
                    else -> LineType.OUTPUT
                }
                updatedLines.add(
                    TerminalLine(
                        text = result.output,
                        type = lineType,
                        timestamp = getTimeString()
                    )
                )
                _terminalOutput.value = updatedLines
            }
        }
    }

    fun closeHtop() {
        _isHtopActive.value = false
    }

    fun clearTerminal() {
        _terminalOutput.value = emptyList()
    }

    fun setTerminalTheme(theme: TerminalTheme) {
        _terminalTheme.value = theme
    }

    fun switchActiveVm(vmId: Long) {
        viewModelScope.launch {
            repository.updateVmStatus(vmId, "RUNNING")
            val selected = allVms.value.firstOrNull { it.id == vmId }
            if (selected != null) {
                _activeVm.value = selected
                loadVmState(vmId)
            }
        }
    }

    fun createVm(name: String, distroType: String, cpuCores: Int, ramMb: Int, diskGb: Int) {
        viewModelScope.launch {
            val newId = repository.createVm(
                name = name,
                distroType = distroType,
                cpuCores = cpuCores,
                ramMb = ramMb,
                diskGb = diskGb,
                hostname = name.lowercase().replace("\\s+".toRegex(), "-")
            )
            switchActiveVm(newId)
        }
    }

    fun toggleVmPower(vm: VmInstanceEntity) {
        viewModelScope.launch {
            val newStatus = if (vm.status == "RUNNING") "STOPPED" else "RUNNING"
            repository.updateVmStatus(vm.id, newStatus)
        }
    }

    fun deleteVm(vm: VmInstanceEntity) {
        viewModelScope.launch {
            repository.deleteVm(vm)
        }
    }

    fun saveFile(path: String, content: String, isDir: Boolean = false) {
        val vmId = _activeVm.value?.id ?: return
        viewModelScope.launch {
            repository.saveFile(vmId, path, content, isDir)
        }
    }

    fun deleteFile(path: String, isDir: Boolean) {
        val vmId = _activeVm.value?.id ?: return
        viewModelScope.launch {
            repository.deleteFile(vmId, path, isDir)
        }
    }

    fun installPackage(packageName: String) {
        executeCommand("apt install $packageName")
    }

    fun removePackage(packageName: String) {
        executeCommand("apt remove $packageName")
    }

    fun runScript(script: CustomScriptEntity) {
        executeCommand("echo \"=== Running ${script.title} ===\"")
        val lines = script.code.split("\n")
        lines.forEach { line ->
            if (line.isNotBlank() && !line.startsWith("#")) {
                executeCommand(line)
            }
        }
    }

    fun addCustomScript(title: String, description: String, category: String, code: String) {
        viewModelScope.launch {
            repository.addCustomScript(title, description, category, code)
        }
    }

    private fun shortenDir(dir: String): String {
        return when {
            dir == "/home/user" -> "~"
            dir.startsWith("/home/user/") -> "~/" + dir.removePrefix("/home/user/")
            else -> dir
        }
    }

    private fun getTimeString(): String {
        return SimpleDateFormat("HH:mm:ss", Locale.US).format(Date())
    }
}
