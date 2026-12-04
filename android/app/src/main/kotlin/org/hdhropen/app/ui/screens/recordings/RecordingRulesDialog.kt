package org.hdhropen.app.ui.screens.recordings

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.hdhropen.app.ui.theme.*
import org.hdhropen.kit.models.HDHomeRunRecordingRule
import org.hdhropen.kit.models.ScheduledAiring
import org.hdhropen.kit.networking.APIError
import org.hdhropen.kit.utilities.TimeFormatting
import org.hdhropen.kit.utilities.kindLabel
import org.hdhropen.kit.utilities.ruleLabel
import org.hdhropen.kit.viewmodels.RecordingsViewModel

// The server works out a changed rule's airings in the background.
private const val RULE_EXPANSION_DELAY_MS = 2000L

@Composable
private fun UpcomingAiringRow(airing: ScheduledAiring, recordingsViewModel: RecordingsViewModel) {
    val coroutineScope = rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val secondary = MaterialTheme.typography.labelSmall.copy(color = MaterialTheme.colorScheme.onSurfaceVariant)

    Column(modifier = Modifier.fillMaxWidth()) {
        Text(
            text = airing.title,
            style = MaterialTheme.typography.titleMedium.copy(
                color = MaterialTheme.colorScheme.onSurface,
                fontSize = 14.sp,
                textDecoration = if (airing.isSkipped) TextDecoration.LineThrough else null
            )
        )
        val episode = listOfNotNull(airing.episodeDesignation, airing.episodeTitle).joinToString(" • ")
        if (episode.isNotEmpty()) Text(text = episode, style = secondary)
        Text(
            text = "${TimeFormatting.formatFullDate(airing.start)}, ${TimeFormatting.formatTime(airing.start)}" +
                " • Ch ${airing.channelNumber}",
            style = secondary
        )
        airing.ruleLabel()?.let { Text(it, style = secondary) }
        if (airing.isSkipped) {
            Text("This airing won't be recorded. The rule still records the others.", style = secondary)
        }
        error?.let { Text(it, style = secondary.copy(color = RedLive)) }
        if (airing.isInProgress) {
            Text("Recording", style = secondary.copy(color = RedLive, fontWeight = FontWeight.Bold))
        } else {
            TextButton(
                enabled = !busy,
                onClick = {
                    busy = true
                    error = null
                    coroutineScope.launch {
                        try {
                            recordingsViewModel.setAiringCancelled(airing.id, !airing.isSkipped)
                        } catch (e: APIError) {
                            error = e.message
                        } finally {
                            busy = false
                        }
                    }
                }
            ) {
                Text(if (airing.isSkipped) "Record after all" else "Skip this airing")
            }
        }
    }
}

@Composable
private fun RuleBadgesRow(rule: HDHomeRunRecordingRule) {
    val badges = buildList {
        if (!rule.keywordQuery.isNullOrEmpty()) add("Keyword: ${rule.keywordQuery}")
        if (rule.titleMatchMode == "contains") add("Contains match")
        if (rule.recentOnly == 1) add("New only")
        rule.maxEpisodesToKeep?.let { add("Keep last $it") }
        rule.startPadding?.takeIf { it != 0 }?.let { add("Start +${it / 60}m") }
        rule.endPadding?.takeIf { it != 0 }?.let { add("End +${it / 60}m") }
        rule.provider?.let { add(it) }
    }
    if (badges.isEmpty()) return
    Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        badges.take(4).forEach { badge ->
            Surface(
                color = MaterialTheme.colorScheme.surface,
                shape = RoundedCornerShape(3.dp)
            ) {
                Text(
                    text = badge,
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

@Composable
fun RecordingRulesDialog(
    rules: List<HDHomeRunRecordingRule>,
    recordingsViewModel: RecordingsViewModel,
    onDismiss: () -> Unit
) {
    val coroutineScope = rememberCoroutineScope()
    val airings by recordingsViewModel.scheduledAirings.collectAsStateWithLifecycle()
    val rulesWhenOpened = remember { rules }

    LaunchedEffect(rules) {
        if (rules !== rulesWhenOpened) delay(RULE_EXPANSION_DELAY_MS)
        recordingsViewModel.loadScheduledAirings()
    }

    Dialog(onDismissRequest = onDismiss) {
        Surface(
            shape = RoundedCornerShape(20.dp),
            color = MaterialTheme.colorScheme.surface,
            modifier = Modifier.fillMaxWidth().fillMaxHeight(0.7f).padding(16.dp)
        ) {
            Column(modifier = Modifier.padding(20.dp)) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "Scheduled Rules",
                        style = MaterialTheme.typography.titleMedium.copy(color = MaterialTheme.colorScheme.onSurface, fontWeight = FontWeight.Bold)
                    )
                    IconButton(onClick = onDismiss) {
                        Icon(Icons.Default.Close, contentDescription = "Close", tint = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }

                Spacer(modifier = Modifier.height(12.dp))

                if (rules.isEmpty() && airings.isEmpty()) {
                    Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                        Text("No scheduled rules.", color = MaterialTheme.extendedColors.textMuted)
                    }
                } else {
                    LazyColumn(
                        verticalArrangement = Arrangement.spacedBy(10.dp),
                        modifier = Modifier.fillMaxSize()
                    ) {
                        items(rules, key = { it.recordingRuleId }) { rule ->
                            Card(
                                shape = RoundedCornerShape(10.dp),
                                colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceVariant),
                                modifier = Modifier.fillMaxWidth()
                            ) {
                                Row(
                                    modifier = Modifier.padding(12.dp).fillMaxWidth(),
                                    verticalAlignment = Alignment.CenterVertically,
                                    horizontalArrangement = Arrangement.SpaceBetween
                                ) {
                                    Column(modifier = Modifier.weight(1f)) {
                                        Text(
                                            text = rule.displayTitle ?: rule.title,
                                            style = MaterialTheme.typography.titleMedium.copy(
                                                color = MaterialTheme.colorScheme.onSurface,
                                                fontSize = 14.sp,
                                                fontWeight = FontWeight.Bold
                                            )
                                        )
                                        Spacer(modifier = Modifier.height(2.dp))
                                        val type = rule.kindLabel()
                                        val ch = rule.channelOnly?.let { " • Ch $it" } ?: ""
                                        Text(
                                            text = "$type$ch",
                                            style = MaterialTheme.typography.labelSmall.copy(color = MaterialTheme.colorScheme.onSurfaceVariant)
                                        )
                                        Spacer(modifier = Modifier.height(4.dp))
                                        RuleBadgesRow(rule)
                                    }

                                    IconButton(onClick = {
                                        coroutineScope.launch {
                                            recordingsViewModel.deleteRule(rule.recordingRuleId)
                                            recordingsViewModel.loadRules()
                                        }
                                    }) {
                                        Icon(Icons.Default.Delete, contentDescription = "Delete Rule", tint = RedLive)
                                    }
                                }
                            }
                        }
                        if (airings.isNotEmpty()) {
                            item {
                                Text(
                                    text = "Upcoming airings (${airings.size})",
                                    style = MaterialTheme.typography.titleSmall.copy(color = MaterialTheme.colorScheme.onSurface)
                                )
                            }
                            items(airings, key = { it.id }) { airing ->
                                UpcomingAiringRow(airing, recordingsViewModel)
                            }
                        }
                    }
                }
            }
        }
    }
}
