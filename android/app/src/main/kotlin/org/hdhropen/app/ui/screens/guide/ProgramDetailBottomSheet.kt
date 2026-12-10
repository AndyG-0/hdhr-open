package org.hdhropen.app.ui.screens.guide

import org.hdhropen.kit.utilities.airDateLabel
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.FiberManualRecord
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Star
import androidx.compose.material.icons.filled.StarOutline
import androidx.compose.material.icons.filled.VideoLibrary
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import org.hdhropen.app.ui.theme.*
import org.hdhropen.kit.models.HDHomeRunChannel
import org.hdhropen.kit.models.HDHomeRunGuideEntry
import org.hdhropen.kit.utilities.TimeFormatting
import org.hdhropen.kit.viewmodels.GuideViewModel

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ProgramDetailBottomSheet(
    channel: HDHomeRunChannel,
    airing: HDHomeRunGuideEntry,
    channels: List<HDHomeRunChannel> = emptyList(),
    officialDvrActive: Boolean = false,
    guideViewModel: GuideViewModel,
    onDismiss: () -> Unit,
    onTune: () -> Unit
) {
    val coroutineScope = rememberCoroutineScope()
    val recordingRules by guideViewModel.recordingRules.collectAsStateWithLifecycle()
    val favoriteChannels by guideViewModel.favoriteChannels.collectAsStateWithLifecycle()
    var showOptionsSheet by remember { mutableStateOf(false) }
    var optionsTeam by remember { mutableStateOf<String?>(null) }

    val isFav = favoriteChannels.contains(channel.channelNumber)
    val existingRule = remember(recordingRules, channel, airing) {
        guideViewModel.findRule(channel.channelNumber, airing)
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
            // Channel Header & Favorite
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        text = channel.channelNumber,
                        style = MaterialTheme.typography.titleMedium.copy(
                            color = BluePrimary,
                            fontWeight = FontWeight.Bold
                        )
                    )
                    Spacer(modifier = Modifier.width(8.dp))
                    Text(
                        text = channel.name,
                        style = MaterialTheme.typography.bodyMedium.copy(color = MaterialTheme.colorScheme.onSurfaceVariant)
                    )
                    if (channel.isHD) {
                        Spacer(modifier = Modifier.width(6.dp))
                        Surface(
                            color = BluePrimary.copy(alpha = 0.85f),
                            shape = RoundedCornerShape(3.dp)
                        ) {
                            Text(
                                text = "HD",
                                style = MaterialTheme.typography.labelSmall.copy(
                                    color = Color.White,
                                    fontSize = 9.sp,
                                    fontWeight = FontWeight.Bold
                                ),
                                modifier = Modifier.padding(horizontal = 4.dp, vertical = 1.dp)
                            )
                        }
                    }
                }

                IconButton(onClick = { guideViewModel.toggleFavorite(channel.channelNumber) }) {
                    Icon(
                        if (isFav) Icons.Default.Star else Icons.Default.StarOutline,
                        contentDescription = "Favorite",
                        tint = if (isFav) YellowAccent else MaterialTheme.extendedColors.textMuted
                    )
                }
            }

            Spacer(modifier = Modifier.height(12.dp))

            // Airing Title
            Text(
                text = airing.title,
                style = MaterialTheme.typography.titleLarge.copy(
                    color = MaterialTheme.colorScheme.onSurface,
                    fontWeight = FontWeight.Bold
                )
            )

            // Episode / Season
            val epDesignation = airing.formattedEpisodeDesignation
            if (!epDesignation.isNullOrEmpty() || !airing.episodeTitle.isNullOrEmpty()) {
                Spacer(modifier = Modifier.height(4.dp))
                val epText = buildString {
                    if (!epDesignation.isNullOrEmpty()) append(epDesignation)
                    if (!epDesignation.isNullOrEmpty() && !airing.episodeTitle.isNullOrEmpty()) append(" • ")
                    airing.episodeTitle?.let { append(it) }
                }
                Text(
                    text = epText,
                    style = MaterialTheme.typography.bodyMedium.copy(color = YellowAccent)
                )
            }

            Spacer(modifier = Modifier.height(8.dp))

            // Badges Row
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                if (channel.isHD) {
                    Surface(
                        color = BluePrimary.copy(alpha = 0.85f),
                        shape = RoundedCornerShape(3.dp)
                    ) {
                        Text(
                            text = "HD",
                            style = MaterialTheme.typography.labelSmall.copy(
                                color = Color.White,
                                fontSize = 9.sp,
                                fontWeight = FontWeight.Bold
                            ),
                            modifier = Modifier.padding(horizontal = 4.dp, vertical = 1.dp)
                        )
                    }
                }
                if (airing.hasCC != false) {
                    Surface(
                        color = MaterialTheme.colorScheme.surfaceVariant,
                        shape = RoundedCornerShape(3.dp)
                    ) {
                        Text(
                            text = "CC",
                            style = MaterialTheme.typography.labelSmall.copy(
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                                fontSize = 9.sp,
                                fontWeight = FontWeight.Bold
                            ),
                            modifier = Modifier.padding(horizontal = 4.dp, vertical = 1.dp)
                        )
                    }
                }
                if (airing.isNew == true) {
                    Surface(
                        color = GreenActive.copy(alpha = 0.2f),
                        shape = RoundedCornerShape(3.dp)
                    ) {
                        Text(
                            text = "NEW",
                            style = MaterialTheme.typography.labelSmall.copy(
                                color = GreenActive,
                                fontSize = 9.sp,
                                fontWeight = FontWeight.Bold
                            ),
                            modifier = Modifier.padding(horizontal = 4.dp, vertical = 1.dp)
                        )
                    }
                }
                val audioStr = airing.formattedAudio
                if (!audioStr.isNullOrEmpty()) {
                    Surface(
                        color = MaterialTheme.colorScheme.surfaceVariant,
                        shape = RoundedCornerShape(3.dp)
                    ) {
                        Text(
                            text = audioStr,
                            style = MaterialTheme.typography.labelSmall.copy(
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                                fontSize = 9.sp,
                                fontWeight = FontWeight.Bold
                            ),
                            modifier = Modifier.padding(horizontal = 4.dp, vertical = 1.dp)
                        )
                    }
                }
                val catStr = airing.category
                if (!catStr.isNullOrEmpty()) {
                    catStr.split(",").map { it.trim() }.filter { it.isNotEmpty() }.take(2).forEach { cat ->
                        Surface(
                            color = MaterialTheme.colorScheme.surfaceVariant,
                            shape = RoundedCornerShape(3.dp)
                        ) {
                            Text(
                                text = cat,
                                style = MaterialTheme.typography.labelSmall.copy(
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    fontSize = 9.sp
                                ),
                                modifier = Modifier.padding(horizontal = 4.dp, vertical = 1.dp)
                            )
                        }
                    }
                }
            }

            Spacer(modifier = Modifier.height(8.dp))

            // Time & Date
            Text(
                text = TimeFormatting.formatTimeRange(airing.start, airing.end),
                style = MaterialTheme.typography.bodySmall.copy(color = MaterialTheme.colorScheme.onSurfaceVariant)
            )

            // Original Air Date
            val origAirDate = airing.airDateLabel()
            if (origAirDate != null) {
                Spacer(modifier = Modifier.height(4.dp))
                Text(
                    text = origAirDate,
                    style = MaterialTheme.typography.bodySmall.copy(color = MaterialTheme.extendedColors.textMuted)
                )
            }

            // Synopsis
            if (!airing.synopsis.isNullOrEmpty()) {
                Spacer(modifier = Modifier.height(16.dp))
                Text(
                    text = airing.synopsis ?: "",
                    style = MaterialTheme.typography.bodyMedium.copy(
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        lineHeight = 20.sp
                    )
                )
            }

            Spacer(modifier = Modifier.height(24.dp))

            // Actions
            Button(
                onClick = {
                    onTune()
                    onDismiss()
                },
                modifier = Modifier.fillMaxWidth().height(48.dp),
                shape = RoundedCornerShape(12.dp),
                colors = ButtonDefaults.buttonColors(containerColor = BluePrimary)
            ) {
                Icon(Icons.Default.PlayArrow, contentDescription = "Tune Channel", tint = MaterialTheme.colorScheme.onSurface)
                Spacer(modifier = Modifier.width(8.dp))
                Text("Tune Channel ${channel.channelNumber}", style = MaterialTheme.typography.titleMedium.copy(color = MaterialTheme.colorScheme.onSurface, fontSize = 15.sp))
            }

            Spacer(modifier = Modifier.height(12.dp))

            if (existingRule != null) {
                OutlinedButton(
                    onClick = {
                        coroutineScope.launch {
                            guideViewModel.cancelRule(existingRule.recordingRuleId)
                        }
                    },
                    modifier = Modifier.fillMaxWidth().height(48.dp),
                    shape = RoundedCornerShape(12.dp),
                    colors = ButtonDefaults.outlinedButtonColors(contentColor = RedLive)
                ) {
                    Icon(Icons.Default.FiberManualRecord, contentDescription = "Cancel", tint = RedLive)
                    Spacer(modifier = Modifier.width(8.dp))
                    Text("Cancel Recording (${if (existingRule.isSeriesRule) "Series" else "Episode"})", color = RedLive)
                }

                Spacer(modifier = Modifier.height(12.dp))

                OutlinedButton(
                    onClick = {
                        optionsTeam = null
                        showOptionsSheet = true
                    },
                    modifier = Modifier.fillMaxWidth().height(44.dp),
                    shape = RoundedCornerShape(12.dp)
                ) {
                    Text("Recording Options…", style = MaterialTheme.typography.labelMedium)
                }
            } else {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    // Record Episode
                    Button(
                        onClick = {
                            coroutineScope.launch {
                                guideViewModel.recordEpisode(
                                    seriesId = airing.seriesId,
                                    channelNumber = channel.channelNumber,
                                    start = airing.start
                                )
                            }
                        },
                        modifier = Modifier.weight(1f).height(48.dp),
                        shape = RoundedCornerShape(12.dp),
                        colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.surfaceVariant)
                    ) {
                        Icon(Icons.Default.FiberManualRecord, contentDescription = airing.recordOneLabel, tint = RedLive)
                        Spacer(modifier = Modifier.width(6.dp))
                        Text(if (airing.recordOneLabel == "Record Episode") "Record Ep" else airing.recordOneLabel, color = MaterialTheme.colorScheme.onSurface, style = MaterialTheme.typography.labelMedium)
                    }

                    if (airing.canRecordSeries) {
                        // Record Series — the ViewModel now defaults an empty/nil
                        // seriesId to "auto" server-side, so this no longer needs
                        // to be gated on the airing having a real seriesId.
                        Button(
                            onClick = {
                                coroutineScope.launch {
                                    guideViewModel.recordSeries(
                                        seriesId = airing.seriesId ?: "",
                                        channelNumber = channel.channelNumber
                                    )
                                }
                            },
                            modifier = Modifier.weight(1f).height(48.dp),
                            shape = RoundedCornerShape(12.dp),
                            colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.surfaceVariant)
                        ) {
                            Icon(Icons.Default.VideoLibrary, contentDescription = airing.recordSeriesLabel, tint = YellowAccent)
                            Spacer(modifier = Modifier.width(6.dp))
                            Text(airing.recordSeriesLabel, color = MaterialTheme.colorScheme.onSurface, style = MaterialTheme.typography.labelMedium)
                        }
                    }
                }

                if (airing.canRecordSeries) {
                    airing.matchupTeams.orEmpty().forEach { team ->
                        Spacer(modifier = Modifier.height(12.dp))
                        OutlinedButton(
                            onClick = {
                                optionsTeam = team
                                showOptionsSheet = true
                            },
                            modifier = Modifier.fillMaxWidth().height(44.dp),
                            shape = RoundedCornerShape(12.dp)
                        ) {
                            Text("Record $team…", style = MaterialTheme.typography.labelMedium)
                        }
                    }
                }

                Spacer(modifier = Modifier.height(12.dp))

                OutlinedButton(
                    onClick = {
                        optionsTeam = null
                        showOptionsSheet = true
                    },
                    modifier = Modifier.fillMaxWidth().height(44.dp),
                    shape = RoundedCornerShape(12.dp)
                ) {
                    Text("Recording Options…", style = MaterialTheme.typography.labelMedium)
                }
            }

            Spacer(modifier = Modifier.height(24.dp))
        }
    }

    if (showOptionsSheet) {
        val paddingDefaults by guideViewModel.paddingDefaults.collectAsStateWithLifecycle()
        LaunchedEffect(Unit) { guideViewModel.loadPaddingDefaults() }
        RecordingOptionsBottomSheet(
            paddingDefaults = paddingDefaults,
            channel = channel,
            airing = airing,
            channels = channels,
            canRecordSeries = airing.canRecordSeries,
            officialDvrActive = officialDvrActive,
            existingRule = existingRule,
            team = optionsTeam,
            onConfirm = { isSeries, options ->
                coroutineScope.launch {
                    if (existingRule != null) {
                        guideViewModel.updateRule(
                            ruleId = existingRule.recordingRuleId,
                            isSeries = isSeries,
                            options = options,
                            seriesId = airing.seriesId,
                            start = airing.start,
                            channelNumber = channel.channelNumber
                        )
                    } else if (isSeries) {
                        guideViewModel.recordSeries(
                            seriesId = airing.seriesId ?: "",
                            channelNumber = channel.channelNumber,
                            options = options
                        )
                    } else {
                        guideViewModel.recordEpisode(
                            seriesId = airing.seriesId,
                            channelNumber = channel.channelNumber,
                            start = airing.start,
                            options = options
                        )
                    }
                }
            },
            onCancelRule = existingRule?.let {
                { coroutineScope.launch { guideViewModel.cancelRule(it.recordingRuleId) } }
            },
            onDismiss = { showOptionsSheet = false }
        )
    }
}
