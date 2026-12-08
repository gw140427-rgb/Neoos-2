package com.example.ui.files

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Code
import androidx.compose.material.icons.filled.CreateNewFolder
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Description
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.Folder
import androidx.compose.material.icons.filled.FolderZip
import androidx.compose.material.icons.filled.InsertDriveFile
import androidx.compose.material.icons.filled.Save
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.example.data.local.VirtualFileEntity
import com.example.ui.vm.LinuxVmViewModel

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun FileExplorerScreen(viewModel: LinuxVmViewModel) {
    val virtualFiles by viewModel.virtualFiles.collectAsState()
    val activeVm by viewModel.activeVm.collectAsState()

    var currentPath by remember { mutableStateOf("/home/user") }
    var editingFile by remember { mutableStateOf<VirtualFileEntity?>(null) }
    var fileContentEdit by remember { mutableStateOf("") }
    var showCreateFileDialog by remember { mutableStateOf(false) }

    val filesInCurrentDir = virtualFiles.filter { file ->
        val parent = if (file.path.contains("/")) file.path.substringBeforeLast("/").ifEmpty { "/" } else "/"
        parent == currentPath && file.path != currentPath
    }.ifEmpty {
        // Fallback default files preview
        listOf(
            VirtualFileEntity(vmId = activeVm?.id ?: 1, path = "$currentPath/scripts", name = "scripts", isDirectory = true, permissions = "rwxr-xr-x"),
            VirtualFileEntity(vmId = activeVm?.id ?: 1, path = "$currentPath/projects", name = "projects", isDirectory = true, permissions = "rwxr-xr-x"),
            VirtualFileEntity(vmId = activeVm?.id ?: 1, path = "$currentPath/welcome.txt", name = "welcome.txt", isDirectory = false, content = "Welcome to Linux VM on Android!", sizeBytes = 120, permissions = "rw-r--r--"),
            VirtualFileEntity(vmId = activeVm?.id ?: 1, path = "$currentPath/sys_info.sh", name = "sys_info.sh", isDirectory = false, content = "#!/bin/bash\nuname -a\nuptime\nwhoami", sizeBytes = 64, permissions = "rwxr-xr-x")
        )
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(MaterialTheme.colorScheme.background)
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(16.dp)
        ) {
            Text(
                text = "Virtual Filesystem Explorer",
                style = MaterialTheme.typography.titleLarge,
                fontWeight = FontWeight.Bold
            )

            Spacer(modifier = Modifier.height(8.dp))

            // Directory Path Breadcrumb Bar
            Surface(
                shape = RoundedCornerShape(12.dp),
                color = MaterialTheme.colorScheme.surfaceVariant,
                modifier = Modifier.fillMaxWidth()
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 12.dp, vertical = 10.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "Path: ",
                        fontWeight = FontWeight.Bold,
                        color = Color.Gray,
                        style = TextStyle(fontFamily = FontFamily.Monospace)
                    )
                    Text(
                        text = currentPath,
                        color = MaterialTheme.colorScheme.primary,
                        fontWeight = FontWeight.Bold,
                        style = TextStyle(fontFamily = FontFamily.Monospace)
                    )

                    Spacer(modifier = Modifier.weight(1f))

                    if (currentPath != "/") {
                        Surface(
                            shape = RoundedCornerShape(8.dp),
                            color = MaterialTheme.colorScheme.primary,
                            modifier = Modifier.clickable {
                                currentPath = if (currentPath.contains("/")) currentPath.substringBeforeLast("/").ifEmpty { "/" } else "/"
                            }
                        ) {
                            Text(
                                text = ".. (Up)",
                                color = Color.White,
                                fontSize = 12.sp,
                                modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp)
                            )
                        }
                    }
                }
            }

            Spacer(modifier = Modifier.height(16.dp))

            // File List
            LazyColumn(modifier = Modifier.weight(1f)) {
                items(filesInCurrentDir) { file ->
                    FileRowItem(
                        file = file,
                        onClick = {
                            if (file.isDirectory) {
                                currentPath = file.path
                            } else {
                                editingFile = file
                                fileContentEdit = file.content
                            }
                        },
                        onDelete = {
                            viewModel.deleteFile(file.path, file.isDirectory)
                        }
                    )
                }
            }
        }

        FloatingActionButton(
            onClick = { showCreateFileDialog = true },
            containerColor = MaterialTheme.colorScheme.primary,
            contentColor = Color.White,
            modifier = Modifier
                .align(Alignment.BottomEnd)
                .padding(24.dp)
                .testTag("fab_create_file")
        ) {
            Icon(imageVector = Icons.Default.Add, contentDescription = "Create File")
        }

        // Code Editor Modal Sheet
        if (editingFile != null) {
            CodeEditorSheet(
                file = editingFile!!,
                content = fileContentEdit,
                onContentChange = { fileContentEdit = it },
                onSave = {
                    viewModel.saveFile(editingFile!!.path, fileContentEdit, false)
                    editingFile = null
                },
                onDismiss = { editingFile = null }
            )
        }

        // Create File Dialog
        if (showCreateFileDialog) {
            CreateFileDialog(
                currentPath = currentPath,
                onDismiss = { showCreateFileDialog = false },
                onCreate = { name, isDir, content ->
                    val fullPath = if (currentPath == "/") "/$name" else "$currentPath/$name"
                    viewModel.saveFile(fullPath, content, isDir)
                    showCreateFileDialog = false
                }
            )
        }
    }
}

@Composable
private fun FileRowItem(
    file: VirtualFileEntity,
    onClick: () -> Unit,
    onDelete: () -> Unit
) {
    Card(
        shape = RoundedCornerShape(12.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceVariant),
        modifier = Modifier
            .fillMaxWidth()
            .padding(bottom = 8.dp)
            .clickable { onClick() }
            .testTag("file_item_${file.name}")
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(12.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(
                    imageVector = if (file.isDirectory) Icons.Default.Folder else Icons.Default.InsertDriveFile,
                    contentDescription = null,
                    tint = if (file.isDirectory) Color(0xFFFFD54F) else Color(0xFF64B5F6),
                    modifier = Modifier.size(28.dp)
                )
                Spacer(modifier = Modifier.width(12.dp))
                Column {
                    Text(
                        text = file.name,
                        style = TextStyle(fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold, fontSize = 14.sp)
                    )
                    Text(
                        text = "${file.permissions} | ${file.owner}:${file.group} | ${file.sizeBytes} B",
                        style = TextStyle(fontFamily = FontFamily.Monospace, fontSize = 11.sp, color = Color.Gray)
                    )
                }
            }

            IconButton(onClick = onDelete) {
                Icon(imageVector = Icons.Default.Delete, contentDescription = "Delete", tint = Color.Gray)
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun CodeEditorSheet(
    file: VirtualFileEntity,
    content: String,
    onContentChange: (String) -> Unit,
    onSave: () -> Unit,
    onDismiss: () -> Unit
) {
    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = rememberModalBottomSheetState()
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(16.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(imageVector = Icons.Default.Code, contentDescription = null, tint = MaterialTheme.colorScheme.primary)
                    Spacer(modifier = Modifier.width(8.dp))
                    Text(
                        text = file.name,
                        style = TextStyle(fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold, fontSize = 16.sp)
                    )
                }

                Button(
                    onClick = onSave,
                    modifier = Modifier.testTag("btn_save_code_editor")
                ) {
                    Icon(imageVector = Icons.Default.Save, contentDescription = null)
                    Spacer(modifier = Modifier.width(4.dp))
                    Text("Save")
                }
            }

            Spacer(modifier = Modifier.height(12.dp))

            Surface(
                shape = RoundedCornerShape(12.dp),
                color = Color(0xFF1E1E1E),
                modifier = Modifier
                    .fillMaxWidth()
                    .height(300.dp)
            ) {
                BasicTextField(
                    value = content,
                    onValueChange = onContentChange,
                    textStyle = TextStyle(
                        color = Color(0xFF00FF66),
                        fontFamily = FontFamily.Monospace,
                        fontSize = 13.sp,
                        lineHeight = 18.sp
                    ),
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(12.dp)
                        .testTag("code_editor_text_field")
                )
            }

            Spacer(modifier = Modifier.height(24.dp))
        }
    }
}

@Composable
private fun CreateFileDialog(
    currentPath: String,
    onDismiss: () -> Unit,
    onCreate: (String, Boolean, String) -> Unit
) {
    var fileName by remember { mutableStateOf("") }
    var isDirectory by remember { mutableStateOf(false) }
    var fileContent by remember { mutableStateOf("") }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Create File / Directory") },
        text = {
            Column {
                OutlinedTextField(
                    value = fileName,
                    onValueChange = { fileName = it },
                    label = { Text("Name") },
                    placeholder = { Text("e.g. script.sh or my_folder") },
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag("input_create_file_name")
                )

                Spacer(modifier = Modifier.height(8.dp))

                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable { isDirectory = !isDirectory }
                ) {
                    Icon(
                        imageVector = if (isDirectory) Icons.Default.Folder else Icons.Default.InsertDriveFile,
                        contentDescription = null
                    )
                    Spacer(modifier = Modifier.width(8.dp))
                    Text(text = if (isDirectory) "Type: Directory" else "Type: File")
                }

                if (!isDirectory) {
                    Spacer(modifier = Modifier.height(8.dp))
                    OutlinedTextField(
                        value = fileContent,
                        onValueChange = { fileContent = it },
                        label = { Text("Initial Content") },
                        modifier = Modifier.fillMaxWidth()
                    )
                }
            }
        },
        confirmButton = {
            Button(
                onClick = {
                    if (fileName.isNotBlank()) {
                        onCreate(fileName, isDirectory, fileContent)
                    }
                },
                modifier = Modifier.testTag("btn_confirm_create_file")
            ) {
                Text("Create")
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text("Cancel") }
        }
    )
}
