package org.hdhropen.kit.models

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

@Serializable
data class HDHomeRunRecordingRule(
    @SerialName("RecordingRuleID")
    val recordingRuleId: String,
    @SerialName("SeriesID")
    val seriesId: String,
    @SerialName("Title")
    val title: String,
    @SerialName("Synopsis")
    val synopsis: String? = null,
    @SerialName("ImageURL")
    val imageUrl: String? = null,
    @SerialName("ChannelOnly")
    val channelOnly: String? = null,
    @SerialName("DateTimeOnly")
    val dateTimeOnly: Double? = null,
    @SerialName("Priority")
    val priority: Int? = null,
    @SerialName("StartPadding")
    val startPadding: Int? = null,
    @SerialName("EndPadding")
    val endPadding: Int? = null,
    @SerialName("RecentOnly")
    val recentOnly: Int? = null,
    @SerialName("MaxEpisodesToKeep")
    val maxEpisodesToKeep: Int? = null,
    @SerialName("TitleMatchMode")
    val titleMatchMode: String? = null,
    @SerialName("KeywordQuery")
    val keywordQuery: String? = null,
    @SerialName("Provider")
    val provider: String? = null,
    // Sports auto-record: the game, where Title doesn't tell, why it isn't
    // scheduled yet, and the team (or "Top 25 · league") it was made for.
    @SerialName("DisplayTitle")
    val displayTitle: String? = null,
    @SerialName("SportsGuideState")
    val sportsGuideState: String? = null,
    @SerialName("SportsTeam")
    val sportsTeam: String? = null
) {
    val id: String get() = recordingRuleId
    val isSeriesRule: Boolean get() = dateTimeOnly == null
    val isEpisodeRule: Boolean get() = dateTimeOnly != null
}

data class RecordingRuleOptions(
    val title: String? = null,
    val titleMatchMode: String? = null,
    val keywordQuery: String? = null,
    // Channel scope override — pipe-delimited for multi-channel rules
    // (e.g. "4.1|5.1"). Null means any channel for a series rule, and the
    // airing's own channel for an episode.
    val channel: String? = null,
    val startPadding: Int? = null,
    val endPadding: Int? = null,
    val recentOnly: Boolean? = null,
    val maxEpisodesToKeep: Int? = null,
    val server: String? = null
)

@Serializable
data class AddRecordingRulePayload(
    @SerialName("series_id")
    val seriesId: String,
    @SerialName("date_time")
    val dateTime: Double? = null,
    val channel: String? = null,
    val title: String? = null,
    @SerialName("title_match_mode")
    val titleMatchMode: String? = null,
    @SerialName("keyword_query")
    val keywordQuery: String? = null,
    @SerialName("recent_only")
    val recentOnly: Boolean? = null,
    @SerialName("start_padding")
    val startPadding: Int? = null,
    @SerialName("end_padding")
    val endPadding: Int? = null,
    @SerialName("max_episodes_to_keep")
    val maxEpisodesToKeep: Int? = null,
    val server: String? = null
)

/** GET /api/dvr/recording-rules/defaults: padding (seconds) a new rule gets when it leaves its own unset. */
@Serializable
data class RecordingRuleDefaults(
    @SerialName("start_padding_seconds")
    val startPaddingSeconds: Int = 0,
    @SerialName("end_padding_seconds")
    val endPaddingSeconds: Int = 0
) {
    /** Footer for a new rule's padding fields: what 0 falls back to. */
    val newRuleHint: String
        get() = "Left at 0, the server default applies: ${formatSeconds(startPaddingSeconds)} early, " +
            "${formatSeconds(endPaddingSeconds)} late."

    companion object {
        /** Compact duration: "0s", "45s", "2 min", "1 min 30s". */
        fun formatSeconds(seconds: Int): String {
            val total = seconds.coerceAtLeast(0)
            val minutes = total / 60
            val rest = total % 60
            return when {
                minutes == 0 -> "${rest}s"
                rest == 0 -> "$minutes min"
                else -> "$minutes min ${rest}s"
            }
        }
    }
}
