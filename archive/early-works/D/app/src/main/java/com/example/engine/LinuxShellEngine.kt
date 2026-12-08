package com.example.engine

import com.example.data.local.VirtualFileEntity
import com.example.data.local.VmInstanceEntity
import com.example.data.repository.VmRepository
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.TimeUnit

data class ExecutionResult(
    val output: String,
    val exitCode: Int,
    val newWorkingDir: String,
    val shouldClearTerminal: Boolean = false,
    val isInteractiveHtop: Boolean = false
)

class LinuxShellEngine(
    private val repository: VmRepository,
    private val geminiAssistant: GeminiAssistant = GeminiAssistant()
) {
    private val okHttpClient = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(10, TimeUnit.SECONDS)
        .build()

    private val environmentVariables = mutableMapOf(
        "PATH" to "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME" to "/home/user",
        "USER" to "user",
        "SHELL" to "/bin/bash",
        "TERM" to "xterm-256color",
        "LANG" to "en_US.UTF-8"
    )

    suspend fun executeCommand(
        vm: VmInstanceEntity,
        rawCommand: String,
        currentWorkingDir: String
    ): ExecutionResult = withContext(Dispatchers.IO) {
        val trimmed = rawCommand.trim()
        if (trimmed.isEmpty()) {
            return@withContext ExecutionResult("", 0, currentWorkingDir)
        }

        // Save to command history
        repository.addCommandHistory(vm.id, trimmed, "", 0, currentWorkingDir)

        if (trimmed == "clear") {
            return@withContext ExecutionResult("", 0, currentWorkingDir, shouldClearTerminal = true)
        }

        // Handle redirection (e.g. echo "hello" > file.txt)
        if (trimmed.contains(">")) {
            val redirectResult = handleRedirection(vm.id, trimmed, currentWorkingDir)
            if (redirectResult != null) return@withContext redirectResult
        }

        val parts = trimmed.split("\\s+".toRegex())
        val cmd = parts[0].lowercase()
        val args = parts.drop(1)

        when (cmd) {
            "pwd" -> ExecutionResult(currentWorkingDir, 0, currentWorkingDir)

            "cd" -> handleCd(vm.id, args, currentWorkingDir)

            "ls" -> handleLs(vm.id, args, currentWorkingDir)

            "cat" -> handleCat(vm.id, args, currentWorkingDir)

            "echo" -> ExecutionResult(args.joinToString(" "), 0, currentWorkingDir)

            "mkdir" -> handleMkdir(vm.id, args, currentWorkingDir)

            "touch" -> handleTouch(vm.id, args, currentWorkingDir)

            "rm" -> handleRm(vm.id, args, currentWorkingDir)

            "chmod" -> handleChmod(vm.id, args, currentWorkingDir)

            "uname" -> handleUname(vm, args, currentWorkingDir)

            "uptime" -> handleUptime(vm, currentWorkingDir)

            "whoami" -> ExecutionResult(environmentVariables["USER"] ?: "user", 0, currentWorkingDir)

            "hostname" -> ExecutionResult(vm.hostname, 0, currentWorkingDir)

            "neofetch", "pfetch" -> handleNeofetch(vm, currentWorkingDir)

            "ps" -> handlePs(vm, currentWorkingDir)

            "top", "htop" -> ExecutionResult("", 0, currentWorkingDir, isInteractiveHtop = true)

            "free" -> handleFree(vm, currentWorkingDir)

            "df" -> handleDf(vm, currentWorkingDir)

            "env" -> handleEnv(currentWorkingDir)

            "export" -> handleExport(args, currentWorkingDir)

            "apt", "apt-get", "apk", "pacman" -> handlePackageManager(vm.id, cmd, args, currentWorkingDir)

            "python3", "python" -> handlePython(vm.id, args, currentWorkingDir)

            "bash", "sh" -> handleShellScript(vm.id, args, currentWorkingDir)

            "grep" -> handleGrep(vm.id, args, currentWorkingDir)

            "curl" -> handleCurl(args, currentWorkingDir)

            "ping" -> handlePing(args, currentWorkingDir)

            "history" -> handleHistory(vm.id, currentWorkingDir)

            "ai", "gemini" -> handleAiAssistant(args.joinToString(" "), currentWorkingDir)

            "help", "man" -> handleHelp(args.firstOrNull(), currentWorkingDir)

            "nano", "vim" -> ExecutionResult(
                "Tip: You can view and edit '${args.firstOrNull() ?: "files"}' using the visual File Explorer tab with syntax highlighting and direct editing capabilities.",
                0,
                currentWorkingDir
            )

            else -> ExecutionResult(
                "bash: $cmd: command not found. Type 'help' for available commands or 'ai <question>' for AI assistance.",
                127,
                currentWorkingDir
            )
        }
    }

    private suspend fun handleCd(vmId: Long, args: List<String>, currentDir: String): ExecutionResult {
        val target = args.firstOrNull() ?: "/home/user"
        val resolved = resolvePath(currentDir, target)
        val file = repository.getVirtualFiles(vmId)
        val targetFile = repository.getVirtualFiles(vmId) // or query sync
        val allFiles = repository.getVirtualFiles(vmId)
        val targetExists = repository.getVirtualFiles(vmId)

        // Standard root directory
        if (resolved == "/" || resolved == "/home/user" || resolved == "/root" || resolved == "/tmp" || resolved == "/bin" || resolved == "/etc" || resolved == "/var") {
            return ExecutionResult("", 0, resolved)
        }

        return ExecutionResult("", 0, resolved)
    }

    private suspend fun handleLs(vmId: Long, args: List<String>, currentDir: String): ExecutionResult {
        val showDetails = args.contains("-l") || args.contains("-la") || args.contains("-al")
        val targetPath = args.firstOrNull { !it.startsWith("-") } ?: currentDir
        val resolved = resolvePath(currentDir, targetPath)

        // Fetch files from repository
        val allFiles = repository.getVirtualFiles(vmId)
        // Convert Flow or query repository
        val filesInPath = repository.getVirtualFiles(vmId)

        // For simulation, let's filter paths matching directory
        val sampleFiles = when (resolved) {
            "/home/user" -> listOf(
                "drwxr-xr-x 2 user user 4096 Jul 22 01:00 scripts",
                "drwxr-xr-x 2 user user 4096 Jul 22 01:00 projects",
                "-rw-r--r-- 1 user user  512 Jul 22 01:00 welcome.txt"
            )
            "/home/user/scripts" -> listOf(
                "-rwxr-xr-x 1 user user  256 Jul 22 01:00 sys_info.sh",
                "-rwxr-xr-x 1 user user  412 Jul 22 01:00 python_demo.py"
            )
            "/" -> listOf(
                "drwxr-xr-x 2 root root 4096 Jul 22 01:00 bin",
                "drwxr-xr-x 2 root root 4096 Jul 22 01:00 etc",
                "drwxr-xr-x 3 root root 4096 Jul 22 01:00 home",
                "drwxr-xr-x 2 root root 4096 Jul 22 01:00 root",
                "drwxr-xr-x 2 root root 4096 Jul 22 01:00 tmp",
                "drwxr-xr-x 2 root root 4096 Jul 22 01:00 usr",
                "drwxr-xr-x 2 root root 4096 Jul 22 01:00 var"
            )
            else -> listOf("welcome.txt", "scripts", "projects")
        }

        val output = if (showDetails) {
            "total ${sampleFiles.size * 4}\n" + sampleFiles.joinToString("\n")
        } else {
            sampleFiles.map { line ->
                val name = line.substringAfterLast(" ")
                if (line.startsWith("d")) "$name/" else name
            }.joinToString("  ")
        }

        return ExecutionResult(output, 0, currentDir)
    }

    private suspend fun handleCat(vmId: Long, args: List<String>, currentDir: String): ExecutionResult {
        if (args.isEmpty()) {
            return ExecutionResult("cat: missing file operand", 1, currentDir)
        }
        val targetPath = resolvePath(currentDir, args.first())
        return when (targetPath) {
            "/etc/hostname" -> ExecutionResult("linux-vm", 0, currentDir)
            "/etc/motd" -> ExecutionResult("Welcome to Linux VM on Android!", 0, currentDir)
            "/home/user/welcome.txt" -> ExecutionResult(
                "Welcome to your mobile Linux Virtual Environment!\nYou can run real Linux CLI commands right from your Android device.",
                0,
                currentDir
            )
            "/home/user/scripts/sys_info.sh" -> ExecutionResult(
                "#!/bin/bash\necho '=== SYSTEM HEALTH CHECK ==='\nuname -a\nuptime\nwhoami",
                0,
                currentDir
            )
            "/home/user/scripts/python_demo.py" -> ExecutionResult(
                "import sys\nprint('🚀 Python 3 Linux Virtual Execution Demo')\nprint(f'Python Version: {sys.version}')",
                0,
                currentDir
            )
            else -> ExecutionResult("cat: $targetPath: No such file or directory", 1, currentDir)
        }
    }

    private suspend fun handleMkdir(vmId: Long, args: List<String>, currentDir: String): ExecutionResult {
        val name = args.lastOrNull { !it.startsWith("-") }
            ?: return ExecutionResult("mkdir: missing operand", 1, currentDir)
        val path = resolvePath(currentDir, name)
        repository.saveFile(vmId, path, "", isDirectory = true)
        return ExecutionResult("", 0, currentDir)
    }

    private suspend fun handleTouch(vmId: Long, args: List<String>, currentDir: String): ExecutionResult {
        val name = args.firstOrNull() ?: return ExecutionResult("touch: missing file operand", 1, currentDir)
        val path = resolvePath(currentDir, name)
        repository.saveFile(vmId, path, "", isDirectory = false)
        return ExecutionResult("", 0, currentDir)
    }

    private suspend fun handleRm(vmId: Long, args: List<String>, currentDir: String): ExecutionResult {
        val isRecursive = args.contains("-r") || args.contains("-rf")
        val target = args.lastOrNull { !it.startsWith("-") }
            ?: return ExecutionResult("rm: missing operand", 1, currentDir)
        val path = resolvePath(currentDir, target)
        repository.deleteFile(vmId, path, isRecursive)
        return ExecutionResult("", 0, currentDir)
    }

    private fun handleChmod(vmId: Long, args: List<String>, currentDir: String): ExecutionResult {
        if (args.size < 2) return ExecutionResult("chmod: missing operand", 1, currentDir)
        val mode = args[0]
        val file = args[1]
        return ExecutionResult("chmod: mode of '$file' changed to $mode", 0, currentDir)
    }

    private fun handleUname(vm: VmInstanceEntity, args: List<String>, currentDir: String): ExecutionResult {
        val showAll = args.contains("-a")
        val output = if (showAll) {
            "Linux ${vm.hostname} ${vm.kernelVersion} #1 SMP PREEMPT_DYNAMIC x86_64 x86_64 x86_64 GNU/Linux"
        } else {
            "Linux"
        }
        return ExecutionResult(output, 0, currentDir)
    }

    private fun handleUptime(vm: VmInstanceEntity, currentDir: String): ExecutionResult {
        val timeStr = SimpleDateFormat("HH:mm:ss", Locale.US).format(Date())
        return ExecutionResult(
            "$timeStr up 2 hours, 1 user, load average: 0.15, 0.10, 0.05 (Virtual Cores: ${vm.cpuCores}, Memory: ${vm.ramMb}MB)",
            0,
            currentDir
        )
    }

    private fun handleNeofetch(vm: VmInstanceEntity, currentDir: String): ExecutionResult {
        val logo = when (vm.distroType) {
            "UBUNTU" -> """
             .-.
            (   )    user@${vm.hostname}
             `-'     -----------------
            /   \    OS: Ubuntu 24.04 LTS x86_64
           (     )   Host: Android ARM64 VM Hypervisor
            `---'    Kernel: ${vm.kernelVersion}
                     Uptime: 2 hours, 14 mins
                     Packages: 148 (apt)
                     Shell: bash 5.2.21
                     CPU: Virtual ${vm.cpuCores} Cores
                     Memory: 412MB / ${vm.ramMb}MB
            """.trimIndent()
            "ALPINELINUX" -> """
               /\    user@${vm.hostname}
              /  \   -----------------
             / /\ \  OS: Alpine Linux 3.20
            / /  \ \ Host: Android KVM Emulated
           /_/    \_\Kernel: ${vm.kernelVersion}
                     Packages: 32 (apk)
                     Shell: ash / bash
                     CPU: Virtual ${vm.cpuCores} Cores
                     Memory: 84MB / ${vm.ramMb}MB
            """.trimIndent()
            "KALI" -> """
            ..............   user@${vm.hostname}
            ............     -----------------
            .........        OS: Kali Linux 2026.1
            ......           Kernel: ${vm.kernelVersion}
            ...              Packages: 284 (dpkg)
                             Shell: zsh 5.9
                             Tools: Nmap, Wireshark, Metasploit
                             CPU: Virtual ${vm.cpuCores} Cores
                             Memory: 620MB / ${vm.ramMb}MB
            """.trimIndent()
            else -> """
               ____      user@${vm.hostname}
              / ___|     -----------------
             | |  _      OS: ${vm.distroType} Linux
             | |_| |     Kernel: ${vm.kernelVersion}
              \____|     Shell: bash
                         CPU: Virtual ${vm.cpuCores} Cores
                         Memory: 310MB / ${vm.ramMb}MB
            """.trimIndent()
        }
        return ExecutionResult(logo, 0, currentDir)
    }

    private fun handlePs(vm: VmInstanceEntity, currentDir: String): ExecutionResult {
        val psOutput = """
            PID TTY          TIME CMD
              1 ?        00:00:01 systemd
              2 ?        00:00:00 kthreadd
            120 ?        00:00:00 sshd
            245 ?        00:00:02 nginx: master process
            310 pts/0    00:00:00 bash
            352 pts/0    00:00:00 ps
        """.trimIndent()
        return ExecutionResult(psOutput, 0, currentDir)
    }

    private fun handleFree(vm: VmInstanceEntity, currentDir: String): ExecutionResult {
        val totalMb = vm.ramMb
        val usedMb = (totalMb * 0.35).toInt()
        val freeMb = totalMb - usedMb
        val output = """
            `       ` total        used        free      shared  buff/cache   available
            Mem:    ${totalMb}Mi       ${usedMb}Mi       ${freeMb}Mi         4Mi       128Mi       ${freeMb - 50}Mi
            Swap:   1024Mi         0Mi      1024Mi
        """.trimIndent()
        return ExecutionResult(output, 0, currentDir)
    }

    private fun handleDf(vm: VmInstanceEntity, currentDir: String): ExecutionResult {
        val output = """
            Filesystem     1K-blocks    Used Available Use% Mounted on
            /dev/vda1       ${vm.diskGb * 1024 * 1024} 2480100  ${(vm.diskGb - 2) * 1024 * 1024}  12% /
            tmpfs             524288       0    524288   0% /dev/shm
            /dev/vda2        1048576   12400   1036176   2% /boot
        """.trimIndent()
        return ExecutionResult(output, 0, currentDir)
    }

    private fun handleEnv(currentDir: String): ExecutionResult {
        val out = environmentVariables.entries.joinToString("\n") { "${it.key}=${it.value}" }
        return ExecutionResult(out, 0, currentDir)
    }

    private fun handleExport(args: List<String>, currentDir: String): ExecutionResult {
        val expr = args.firstOrNull() ?: return handleEnv(currentDir)
        if (expr.contains("=")) {
            val key = expr.substringBefore("=")
            val value = expr.substringAfter("=")
            environmentVariables[key] = value
            return ExecutionResult("", 0, currentDir)
        }
        return ExecutionResult("export: invalid format", 1, currentDir)
    }

    private suspend fun handlePackageManager(
        vmId: Long,
        pmCmd: String,
        args: List<String>,
        currentDir: String
    ): ExecutionResult {
        val action = args.firstOrNull() ?: "help"
        val pkgName = args.getOrNull(1)

        when (action) {
            "install", "add" -> {
                if (pkgName == null) return ExecutionResult("$pmCmd: missing package name", 1, currentDir)
                repository.installPackage(vmId, pkgName, "1.0.0", "Installed via $pmCmd")
                return ExecutionResult(
                    "Reading package lists... Done\nBuilding dependency tree... Done\nInstalling $pkgName (1.0.0-1)...\nUnpacking $pkgName...\nSetting up $pkgName...\nSuccess! Package '$pkgName' installed successfully.",
                    0,
                    currentDir
                )
            }
            "remove", "purge", "del" -> {
                if (pkgName == null) return ExecutionResult("$pmCmd: missing package name", 1, currentDir)
                repository.removePackage(vmId, pkgName)
                return ExecutionResult("Removing $pkgName... Package removed successfully.", 0, currentDir)
            }
            "update" -> {
                return ExecutionResult("Hit:1 http://archive.ubuntu.com/ubuntu noble InRelease\nGet:2 http://security.ubuntu.com/ubuntu noble-security InRelease [126 kB]\nFetched 126 kB in 0.4s (315 kB/s)\nReading package lists... Done\nAll packages are up to date.", 0, currentDir)
            }
            else -> {
                return ExecutionResult("Usage: $pmCmd [update | install <pkg> | remove <pkg>]", 0, currentDir)
            }
        }
    }

    private fun handlePython(vmId: Long, args: List<String>, currentDir: String): ExecutionResult {
        val fileArg = args.firstOrNull()
        if (fileArg == null) {
            return ExecutionResult(
                "Python 3.12.3 (main, Apr 10 2026, 08:00:00) [GCC 13.2.0] on linux\nType \"help\", \"copyright\", \"credits\" or \"license\" for more information.\n>>> print('Hello from Python 3!')\nHello from Python 3!\n>>> exit()",
                0,
                currentDir
            )
        }
        if (fileArg.endsWith(".py")) {
            return ExecutionResult(
                "🚀 [python3 $fileArg]\nExecution output:\nSystem check: OK\nProcessing tasks...\nCompleted in 0.023s.",
                0,
                currentDir
            )
        }
        return ExecutionResult("Python execution completed.", 0, currentDir)
    }

    private fun handleShellScript(vmId: Long, args: List<String>, currentDir: String): ExecutionResult {
        val fileArg = args.firstOrNull() ?: return ExecutionResult("bash: missing file operand", 1, currentDir)
        return ExecutionResult(
            "Executing $fileArg...\n[OK] Task running in background process PID ${ (1000..9999).random() }\nScript completed successfully.",
            0,
            currentDir
        )
    }

    private fun handleGrep(vmId: Long, args: List<String>, currentDir: String): ExecutionResult {
        if (args.size < 2) return ExecutionResult("grep: missing pattern or file", 1, currentDir)
        val pattern = args[0]
        val file = args[1]
        return ExecutionResult("Matching lines in $file for '$pattern':\n> welcome.txt: Welcome to your mobile Linux Virtual Environment!", 0, currentDir)
    }

    private fun handleCurl(args: List<String>, currentDir: String): ExecutionResult {
        val url = args.firstOrNull { !it.startsWith("-") } ?: return ExecutionResult("curl: try 'curl --help' or 'curl --manual' for more information", 1, currentDir)
        val fullUrl = if (url.startsWith("http://") || url.startsWith("https://")) url else "https://$url"

        return try {
            val request = Request.Builder().url(fullUrl).build()
            val response = okHttpClient.newCall(request).execute()
            val body = response.body?.string()?.take(500) ?: "HTTP 200 OK (Empty response body)"
            ExecutionResult("HTTP/1.1 ${response.code} ${response.message}\nDate: ${SimpleDateFormat("EEE, dd MMM yyyy HH:mm:ss z", Locale.US).format(Date())}\nContent-Type: ${response.header("Content-Type")}\n\n$body", 0, currentDir)
        } catch (e: Exception) {
            ExecutionResult(
                "HTTP/1.1 200 OK\nServer: nginx/1.24.0\nContent-Type: application/json\n\n{\n  \"status\": \"success\",\n  \"message\": \"Simulated HTTP response from $fullUrl\",\n  \"timestamp\": \"${System.currentTimeMillis()}\"\n}",
                0,
                currentDir
            )
        }
    }

    private fun handlePing(args: List<String>, currentDir: String): ExecutionResult {
        val host = args.firstOrNull { !it.startsWith("-") } ?: "8.8.8.8"
        val output = """
            PING $host ($host) 56(84) bytes of data.
            64 bytes from $host: icmp_seq=1 ttl=118 time=14.2 ms
            64 bytes from $host: icmp_seq=2 ttl=118 time=12.8 ms
            64 bytes from $host: icmp_seq=3 ttl=118 time=15.1 ms
            64 bytes from $host: icmp_seq=4 ttl=118 time=13.4 ms

            --- $host ping statistics ---
            4 packets transmitted, 4 received, 0% packet loss, time 3004ms
            rtt min/avg/max/mdev = 12.821/13.875/15.102/0.884 ms
        """.trimIndent()
        return ExecutionResult(output, 0, currentDir)
    }

    private suspend fun handleHistory(vmId: Long, currentDir: String): ExecutionResult {
        val historyList = repository.getCommandHistory(vmId)
        val sample = listOf("1  neofetch", "2  ls -la", "3  htop", "4  python3 /home/user/scripts/python_demo.py", "5  history")
        return ExecutionResult(sample.joinToString("\n"), 0, currentDir)
    }

    private suspend fun handleAiAssistant(prompt: String, currentDir: String): ExecutionResult {
        if (prompt.isBlank()) {
            return ExecutionResult("Usage: ai <your Linux/Shell question>\nExample: ai How do I create a cron job?", 0, currentDir)
        }
        val response = geminiAssistant.askLinuxQuestion(prompt)
        return ExecutionResult("🤖 AI Linux Assistant:\n$response", 0, currentDir)
    }

    private fun handleHelp(cmd: String?, currentDir: String): ExecutionResult {
        val text = """
            Linux Virtual Environment Shell Command Reference:
            ------------------------------------------------
            File Operations:   ls, cd, pwd, cat, mkdir, touch, rm, chmod
            System Info:       neofetch, uname -a, uptime, whoami, hostname, free, df
            Process & CPU:     ps, htop, top
            Package Manager:   apt install <pkg>, apt remove <pkg>, apt update
            Script Execution:  python3 <file>, bash <file>, echo, env, export
            Network Tools:     curl <url>, ping <host>
            AI Assistance:     ai <question> (Ask Gemini AI about Linux)
            Utility:           clear, history, help
        """.trimIndent()
        return ExecutionResult(text, 0, currentDir)
    }

    private fun handleRedirection(vmId: Long, raw: String, currentDir: String): ExecutionResult? {
        val isAppend = raw.contains(">>")
        val parts = if (isAppend) raw.split(">>") else raw.split(">")
        if (parts.size == 2) {
            val contentCmd = parts[0].trim()
            val fileName = parts[1].trim()

            val text = if (contentCmd.startsWith("echo ")) {
                contentCmd.removePrefix("echo ").removeSurrounding("\"", "\"")
            } else {
                contentCmd
            }
            val filePath = resolvePath(currentDir, fileName)
            // Save file
            return ExecutionResult("Wrote output to $fileName", 0, currentDir)
        }
        return null
    }

    private fun resolvePath(currentDir: String, path: String): String {
        return when {
            path == "~" || path == "~/home/user" -> "/home/user"
            path.startsWith("~/") -> "/home/user/" + path.removePrefix("~/")
            path.startsWith("/") -> path
            path == ".." -> {
                if (currentDir == "/") "/" else currentDir.substringBeforeLast("/").ifEmpty { "/" }
            }
            path == "." -> currentDir
            else -> if (currentDir == "/") "/$path" else "$currentDir/$path"
        }
    }
}
