package com.example.engine

import com.example.BuildConfig
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit

class GeminiAssistant {

    private val client = OkHttpClient.Builder()
        .connectTimeout(8, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .build()

    suspend fun askLinuxQuestion(prompt: String): String = withContext(Dispatchers.IO) {
        val apiKey = try { BuildConfig.GEMINI_API_KEY } catch (e: Exception) { "" }

        if (apiKey.isNotEmpty() && apiKey != "MY_GEMINI_API_KEY") {
            try {
                val jsonBody = JSONObject().apply {
                    put("contents", JSONArray().apply {
                        put(JSONObject().apply {
                            put("parts", JSONArray().apply {
                                put(JSONObject().apply {
                                    put("text", "You are an expert Linux System Administrator and Shell AI assistant. Provide concise, clear shell commands, bash script, or explanations for this question: $prompt")
                                })
                            })
                        })
                    })
                }

                val request = Request.Builder()
                    .url("https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key=$apiKey")
                    .post(jsonBody.toString().toRequestBody("application/json".toMediaType()))
                    .build()

                val response = client.newCall(request).execute()
                val responseStr = response.body?.string() ?: ""
                if (response.isSuccessful && responseStr.isNotEmpty()) {
                    val root = JSONObject(responseStr)
                    val candidates = root.optJSONArray("candidates")
                    if (candidates != null && candidates.length() > 0) {
                        val content = candidates.getJSONObject(0).optJSONObject("content")
                        val parts = content?.optJSONArray("parts")
                        if (parts != null && parts.length() > 0) {
                            val replyText = parts.getJSONObject(0).optString("text")
                            if (replyText.isNotBlank()) {
                                return@withContext replyText.trim()
                            }
                        }
                    }
                }
            } catch (e: Exception) {
                // Fall back to offline Linux AI system guide if network or key unavailable
            }
        }

        // Knowledge Base fallback for common Linux questions
        val lower = prompt.lowercase()
        when {
            lower.contains("cron") || lower.contains("schedule") -> """
                To create a scheduled cron task in Linux:
                1. Edit crontab: 'crontab -e'
                2. Syntax format: * * * * * command_to_run
                   - Minute (0-59)
                   - Hour (0-23)
                   - Day of Month (1-31)
                   - Month (1-12)
                   - Day of Week (0-6)
                Example (Run script every day at 2:30 AM):
                30 2 * * * /home/user/scripts/sys_info.sh >> /var/log/backup.log
            """.trimIndent()

            lower.contains("permission") || lower.contains("chmod") || lower.contains("chown") -> """
                Linux File Permissions Guide:
                - 'chmod 755 script.sh' -> Read/Write/Execute for owner, Read/Execute for group and others.
                - 'chmod 644 file.txt' -> Read/Write for owner, Read-only for others.
                - 'chmod +x script.sh' -> Make file executable.
                - 'chown user:group file' -> Change file ownership.
            """.trimIndent()

            lower.contains("process") || lower.contains("kill") || lower.contains("ps") -> """
                Linux Process Management:
                1. View all processes: 'ps aux' or 'htop'
                2. Search for process: 'ps aux | grep nginx'
                3. Kill process gracefully: 'kill <PID>'
                4. Force kill process: 'kill -9 <PID>'
            """.trimIndent()

            lower.contains("web") || lower.contains("python") || lower.contains("server") -> """
                Quick Python 3 HTTP Web Server:
                Run this command to serve files in current directory:
                'python3 -m http.server 8080'
                Access via browser or curl: 'curl http://localhost:8080'
            """.trimIndent()

            lower.contains("disk") || lower.contains("space") || lower.contains("du") || lower.contains("df") -> """
                Checking Disk Space in Linux:
                - 'df -h' -> View filesystem disk usage in human readable format (MB/GB).
                - 'du -sh /var/log' -> Check total size of a specific directory.
                - 'du -h --max-depth=1' -> Summarize size of folders in current directory.
            """.trimIndent()

            else -> """
                To accomplish '$prompt' in Linux:
                
                Suggested Command / Workflow:
                1. Check current directory with 'pwd' and list files with 'ls -la'
                2. Use 'grep -rn "$prompt" .' to search files
                3. Run 'python3 /home/user/scripts/python_demo.py' to test Python runner
                4. View live CPU and memory usage with 'htop'
            """.trimIndent()
        }
    }
}
