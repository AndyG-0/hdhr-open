package org.hdhropen.app.ui.screens.player

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.FiberManualRecord
import androidx.compose.material.icons.filled.GraphicEq
import androidx.compose.material.icons.filled.Tune
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import kotlinx.coroutines.delay
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import org.hdhropen.app.ui.theme.BluePrimary
import org.hdhropen.app.ui.theme.GreenActive
import org.hdhropen.app.ui.theme.OrangeCommercial
import org.hdhropen.app.ui.theme.RedLive
import org.hdhropen.kit.models.CommercialSegment
import org.hdhropen.kit.models.HDHomeRunChannel
import org.hdhropen.kit.models.HDHomeRunGuideEntry
import org.hdhropen.kit.models.HDHomeRunRecordingAudioInfo
import org.hdhropen.kit.models.HDHomeRunRecordingRule
import org.hdhropen.kit.playback.QualityPreference
import org.hdhropen.kit.playback.ThumbnailCue
import androidx.compose.material.icons.filled.FastForward

@Composable
fun PlayerBottomBar(
    currentTime: Double,
    duration: Double,
    isLive: Boolean,
    isSeekable: Boolean,
    thumbnailCues: List<ThumbnailCue>,
    isWatchSession: Boolean,
    isPromoted: Boolean,
    isPromoting: Boolean,
    existingRule: HDHomeRunRecordingRule?,
    activeAiring: HDHomeRunGuideEntry?,
    availableAudioTracks: List<HDHomeRunRecordingAudioInfo>,
    currentAudioTrack: HDHomeRunRecordingAudioInfo?,
    isSwitchingAudioTrack: Boolean,
    showQualityPicker: Boolean,
    quality: QualityPreference,
    isSwitchingQuality: Boolean,
    commercialSegments: List<CommercialSegment>,
    activeCommercialSegment: CommercialSegment?,
    autoSkipCommercialsEnabled: Boolean,
    autoSkipCommercialPulse: Long,
    onSeek: (Double) -> Unit,
    onScrubbingStateChange: (Boolean) -> Unit,
    onPromoteToRecording: () -> Unit,
    onRecordEpisode: () -> Unit,
    onRecordSeries: () -> Unit,
    onRecordTeam: (String) -> Unit = {},
    onCancelRule: (String) -> Unit,
    onOpenRecordingOptions: () -> Unit,
    onSelectAudioTrack: (HDHomeRunRecordingAudioInfo) -> Unit,
    onSelectQuality: (QualityPreference) -> Unit,
    onSkipCommercial: () -> Unit,
    modifier: Modifier = Modifier
) {
    var showRecordMenu by remember { mutableStateOf(false) }
    var showAudioMenu by remember { mutableStateOf(false) }
    var showQualityMenu by remember { mutableStateOf(false) }
    var showAutoSkipPill by remember { mutableStateOf(false) }

    LaunchedEffect(autoSkipCommercialPulse) {
        if (autoSkipCommercialPulse != 0L) {
            showAutoSkipPill = true
            delay(1500)
            showAutoSkipPill = false
        }
    }

    Column(
        modifier = modifier
            .navigationBarsPadding()
            .padding(horizontal = 20.dp, vertical = 20.dp)
    ) {
        AnimatedVisibility(
            visible = if (autoSkipCommercialsEnabled) showAutoSkipPill else activeCommercialSegment != null,
            enter = fadeIn(),
            exit = fadeOut()
        ) {
            if (autoSkipCommercialsEnabled) {
                Surface(
                    color = OrangeCommercial,
                    shape = RoundedCornerShape(8.dp),
                    modifier = Modifier.padding(bottom = 12.dp)
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.padding(horizontal = 16.dp, vertical = 10.dp)
                    ) {
                        Icon(
                            Icons.Default.FastForward,
                            contentDescription = null,
                            tint = Color.Black,
                            modifier = Modifier.size(16.dp)
                        )
                        Spacer(modifier = Modifier.width(6.dp))
                        Text(
                            text = "Commercial skipped",
                            style = MaterialTheme.typography.labelMedium.copy(color = Color.Black, fontWeight = FontWeight.Bold)
                        )
                    }
                }
            } else {
                Button(
                    onClick = onSkipCommercial,
                    colors = ButtonDefaults.buttonColors(containerColor = OrangeCommercial),
                    shape = RoundedCornerShape(8.dp),
                    modifier = Modifier.padding(bottom = 12.dp)
                ) {
                    Icon(
                        Icons.Default.FastForward,
                        contentDescription = null,
                        tint = Color.Black,
                        modifier = Modifier.size(16.dp)
                    )
                    Spacer(modifier = Modifier.width(6.dp))
                    Text(
                        text = "Skip Commercial",
                        style = MaterialTheme.typography.labelMedium.copy(color = Color.Black, fontWeight = FontWeight.Bold)
                    )
                }
            }
        }

        ScrubBar(
            currentTime = currentTime,
            duration = duration,
            isLive = isLive,
            isSeekable = isSeekable,
            thumbnailCues = thumbnailCues,
            onSeek = onSeek,
            commercialSegments = commercialSegments,
            onScrubbingStateChange = onScrubbingStateChange
        )

        Spacer(modifier = Modifier.height(12.dp))

        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            if (isWatchSession) {
                Box {
                    Button(
                        onClick = { showRecordMenu = !showRecordMenu },
                        colors = ButtonDefaults.buttonColors(containerColor = Color.White.copy(alpha = 0.2f)),
                        shape = RoundedCornerShape(8.dp),
                        enabled = !isPromoting
                    ) {
                        Icon(
                            if (existingRule != null || isPromoted) Icons.Default.CheckCircle else Icons.Default.FiberManualRecord,
                            contentDescription = "Record",
                            tint = if (existingRule != null || isPromoted) GreenActive else RedLive,
                            modifier = Modifier.size(16.dp)
                        )
                        Spacer(modifier = Modifier.width(6.dp))
                        Text(
                            text = when {
                                existingRule != null -> "Recording Scheduled"
                                isPromoted -> "Recording Saved"
                                else -> "Record"
                            },
                            style = MaterialTheme.typography.labelMedium.copy(color = Color.White, fontWeight = FontWeight.Bold)
                        )
                    }

                    DropdownMenu(
                        expanded = showRecordMenu,
                        onDismissRequest = { showRecordMenu = false },
                        modifier = Modifier.background(MaterialTheme.colorScheme.surface)
                    ) {
                        if (existingRule != null) {
                            DropdownMenuItem(
                                text = { Text("Cancel Recording", color = RedLive) },
                                onClick = {
                                    showRecordMenu = false
                                    onCancelRule(existingRule.recordingRuleId)
                                }
                            )
                            DropdownMenuItem(
                                text = { Text("Recording Options…") },
                                onClick = {
                                    showRecordMenu = false
                                    onOpenRecordingOptions()
                                }
                            )
                        } else {
                            DropdownMenuItem(
                                text = { Text(if (isPromoted) "Recording Saved" else "Save Current Recording") },
                                enabled = !isPromoted && !isPromoting,
                                onClick = {
                                    showRecordMenu = false
                                    onPromoteToRecording()
                                }
                            )
                            DropdownMenuItem(
                                text = { Text(activeAiring?.recordOneLabel ?: "Record Episode") },
                                onClick = {
                                    showRecordMenu = false
                                    onRecordEpisode()
                                }
                            )
                            if (activeAiring?.canRecordSeries == true) {
                                activeAiring.matchupTeams.orEmpty().forEach { team ->
                                    DropdownMenuItem(
                                        text = { Text("Record $team…") },
                                        onClick = {
                                            showRecordMenu = false
                                            onRecordTeam(team)
                                        }
                                    )
                                }
                                DropdownMenuItem(
                                    text = { Text(activeAiring.recordSeriesLabel) },
                                    onClick = {
                                        showRecordMenu = false
                                        onRecordSeries()
                                    }
                                )
                            }
                            DropdownMenuItem(
                                text = { Text("Recording Options…") },
                                onClick = {
                                    showRecordMenu = false
                                    onOpenRecordingOptions()
                                }
                            )
                        }
                    }
                }
            } else {
                Spacer(modifier = Modifier.width(1.dp))
            }

            // Audio Track Selector
            if (availableAudioTracks.isNotEmpty()) {
                Box {
                    IconButton(onClick = { showAudioMenu = !showAudioMenu }) {
                        Icon(
                            Icons.Default.GraphicEq,
                            contentDescription = "Audio Tracks",
                            tint = Color.White
                        )
                    }

                    DropdownMenu(
                        expanded = showAudioMenu,
                        onDismissRequest = { showAudioMenu = false },
                        modifier = Modifier.background(MaterialTheme.colorScheme.surface)
                    ) {
                        availableAudioTracks.forEach { track ->
                            DropdownMenuItem(
                                text = {
                                    Text(
                                        text = track.displayLabel,
                                        color = if (track.index == currentAudioTrack?.index) BluePrimary else MaterialTheme.colorScheme.onSurface
                                    )
                                },
                                enabled = !isSwitchingAudioTrack,
                                onClick = {
                                    onSelectAudioTrack(track)
                                    showAudioMenu = false
                                }
                            )
                        }
                    }
                }
            }

            // Quality Selector
            if (showQualityPicker) {
                Box {
                    IconButton(onClick = { showQualityMenu = !showQualityMenu }) {
                        Icon(
                            Icons.Default.Tune,
                            contentDescription = "Video Quality",
                            tint = Color.White
                        )
                    }

                    DropdownMenu(
                        expanded = showQualityMenu,
                        onDismissRequest = { showQualityMenu = false },
                        modifier = Modifier.background(MaterialTheme.colorScheme.surface)
                    ) {
                        QualityPreference.entries.forEach { option ->
                            DropdownMenuItem(
                                text = {
                                    Text(
                                        text = option.name.lowercase().replaceFirstChar { it.uppercase() },
                                        color = if (option == quality) BluePrimary else MaterialTheme.colorScheme.onSurface
                                    )
                                },
                                enabled = !isSwitchingQuality,
                                onClick = {
                                    onSelectQuality(option)
                                    showQualityMenu = false
                                }
                            )
                        }
                    }
                }
            }
        }
    }
}
