package org.hdhropen.kit.models

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** One upcoming airing the built-in DVR will record, is recording, or was told to skip. */
@Serializable
data class ScheduledAiring(
    val id: String,
    @SerialName("rule_id")
    val ruleId: String? = null,
    val title: String,
    @SerialName("episode_title")
    val episodeTitle: String? = null,
    @SerialName("season_number")
    val seasonNumber: Int? = null,
    @SerialName("episode_number")
    val episodeNumber: Int? = null,
    @SerialName("channel_number")
    val channelNumber: String,
    val start: Double,
    val status: String,
    @SerialName("rule_title")
    val ruleTitle: String? = null,
    @SerialName("rule_source")
    val ruleSource: String? = null
) {
    val isInProgress: Boolean get() = status == "in_progress"
    val isSkipped: Boolean get() = status == "cancelled"

    val episodeDesignation: String?
        get() = when {
            episodeNumber == null -> null
            seasonNumber == null -> "Ep $episodeNumber"
            else -> "S$seasonNumber:E$episodeNumber"
        }
}

@Serializable
data class RecordingProtection(
    @SerialName("recording_ids")
    val recordingIds: List<String>,
    @SerialName("protected")
    val isProtected: Boolean
)
