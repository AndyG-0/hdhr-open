package org.hdhropen.app.ui.screens.recordings

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.LockOpen
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import org.hdhropen.app.ui.theme.*
import org.hdhropen.kit.models.HDHomeRunRecording
import org.hdhropen.kit.networking.APIError
import org.hdhropen.kit.utilities.airDateLabel
import org.hdhropen.kit.utilities.ruleLabel
import org.hdhropen.kit.viewmodels.RecordingsViewModel

@Composable
private fun ProtectButton(recording: HDHomeRunRecording, recordingsViewModel: RecordingsViewModel) {
    val coroutineScope = rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }

    OutlinedButton(
        onClick = {
            busy = true
            error = null
            coroutineScope.launch {
                try {
                    recordingsViewModel.setRecordingProtected(recording, !recording.isProtected)
                } catch (e: APIError) {
                    error = e.message
                } finally {
                    busy = false
                }
            }
        },
        enabled = !busy,
        modifier = Modifier.fillMaxWidth().height(48.dp),
        shape = RoundedCornerShape(12.dp)
    ) {
        Icon(if (recording.isProtected) Icons.Default.LockOpen else Icons.Default.Lock, contentDescription = null)
        Spacer(modifier = Modifier.width(8.dp))
        Text(if (recording.isProtected) "Unprotect" else "Protect")
    }
    Text(
        text = error ?: "Protected recordings are never deleted automatically. You can still delete them yourself.",
        style = MaterialTheme.typography.bodySmall.copy(
            color = if (error != null) RedLive else MaterialTheme.colorScheme.onSurfaceVariant
        ),
        modifier = Modifier.padding(top = 4.dp)
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun RecordingDetailBottomSheet(
    recording: HDHomeRunRecording,
    recordingsViewModel: RecordingsViewModel,
    onDismiss: () -> Unit,
    onPlay: () -> Unit
) {
    val coroutineScope = rememberCoroutineScope()
    var confirmingDelete by remember { mutableStateOf(false) }

    if (confirmingDelete) {
        AlertDialog(
            onDismissRequest = { confirmingDelete = false },
            title = { Text("Delete recording?") },
            text = { Text(recording.deleteConfirmationMessage) },
            confirmButton = {
                TextButton(onClick = {
                    confirmingDelete = false
                    coroutineScope.launch {
                        recordingsViewModel.deleteRecording(recording)
                        onDismiss()
                    }
                }) {
                    Text("Delete", color = RedLive)
                }
            },
            dismissButton = {
                TextButton(onClick = { confirmingDelete = false }) { Text("Keep") }
            }
        )
    }

    ModalBottomSheet(
        onDismissRequest = onDismiss,
        containerColor = MaterialTheme.colorScheme.surface,
        scrimColor = MaterialTheme.colorScheme.background.copy(alpha = 0.6f),
        shape = RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp)
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 24.dp, vertical = 12.dp)
                .verticalScroll(rememberScrollState())
        ) {
            Text(
                text = recording.title,
                style = MaterialTheme.typography.titleLarge.copy(color = MaterialTheme.colorScheme.onSurface, fontWeight = FontWeight.Bold)
            )

            if (!recording.episodeTitle.isNullOrEmpty() || recording.episodeDesignation != null) {
                Spacer(modifier = Modifier.height(4.dp))
                val epStr = buildString {
                    recording.episodeDesignation?.let { append(it) }
                    if (recording.episodeDesignation != null && !recording.episodeTitle.isNullOrEmpty()) append(" • ")
                    recording.episodeTitle?.let { append(it) }
                }
                Text(
                    text = epStr,
                    style = MaterialTheme.typography.bodyMedium.copy(color = YellowAccent)
                )
            }

            recording.airDateLabel()?.let { airDate ->
                Spacer(modifier = Modifier.height(4.dp))
                Text(
                    text = airDate,
                    style = MaterialTheme.typography.bodySmall.copy(color = MaterialTheme.colorScheme.onSurfaceVariant)
                )
            }

            recording.ruleLabel()?.let { ruleLabel ->
                Spacer(modifier = Modifier.height(4.dp))
                Text(
                    text = ruleLabel,
                    style = MaterialTheme.typography.bodySmall.copy(color = MaterialTheme.colorScheme.onSurfaceVariant)
                )
            }

            Spacer(modifier = Modifier.height(8.dp))

            // Badges Row
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                if (recording.formattedDuration.isNotEmpty()) {
                    Text(
                        text = recording.formattedDuration,
                        style = MaterialTheme.typography.bodySmall.copy(color = MaterialTheme.colorScheme.onSurfaceVariant)
                    )
                }
                if (recording.formattedFileSize.isNotEmpty()) {
                    Text(
                        text = "• ${recording.formattedFileSize}",
                        style = MaterialTheme.typography.bodySmall.copy(color = MaterialTheme.colorScheme.onSurfaceVariant)
                    )
                }
                if (!recording.channelName.isNullOrEmpty()) {
                    Text(
                        text = "• ${recording.channelName}",
                        style = MaterialTheme.typography.bodySmall.copy(color = MaterialTheme.colorScheme.onSurfaceVariant)
                    )
                }
            }

            if (!recording.synopsis.isNullOrEmpty()) {
                Spacer(modifier = Modifier.height(16.dp))
                Text(
                    text = recording.synopsis ?: "",
                    style = MaterialTheme.typography.bodyMedium.copy(
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        lineHeight = 20.sp
                    )
                )
            }

            Spacer(modifier = Modifier.height(24.dp))

            // Play Action Button
            Button(
                onClick = {
                    onPlay()
                    onDismiss()
                },
                modifier = Modifier.fillMaxWidth().height(48.dp),
                shape = RoundedCornerShape(12.dp),
                colors = ButtonDefaults.buttonColors(containerColor = BluePrimary)
            ) {
                Icon(Icons.Default.PlayArrow, contentDescription = "Play", tint = MaterialTheme.colorScheme.onSurface)
                Spacer(modifier = Modifier.width(8.dp))
                Text("Play Recording", style = MaterialTheme.typography.titleMedium.copy(color = MaterialTheme.colorScheme.onSurface, fontSize = 15.sp))
            }

            if (recording.canProtect) {
                Spacer(modifier = Modifier.height(12.dp))
                ProtectButton(recording, recordingsViewModel)
            }

            if (!recording.isInProgress) {
                Spacer(modifier = Modifier.height(12.dp))

                // Delete Action Button
                OutlinedButton(
                    onClick = { confirmingDelete = true },
                    modifier = Modifier.fillMaxWidth().height(48.dp),
                    shape = RoundedCornerShape(12.dp),
                    colors = ButtonDefaults.outlinedButtonColors(contentColor = RedLive)
                ) {
                    Icon(Icons.Default.Delete, contentDescription = "Delete", tint = RedLive)
                    Spacer(modifier = Modifier.width(8.dp))
                    Text("Delete Recording", color = RedLive)
                }
            }

            Spacer(modifier = Modifier.height(24.dp))
        }
    }
}
