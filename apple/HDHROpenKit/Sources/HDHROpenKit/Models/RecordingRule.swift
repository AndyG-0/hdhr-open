import Foundation

public struct HDHomeRunRecordingRule: Identifiable, Codable, Sendable, Hashable {
    public var id: String {
        recordingRuleId
    }

    public let recordingRuleId: String
    public let seriesId: String
    public let title: String
    public let synopsis: String?
    public let imageUrl: String?
    public let channelOnly: String?
    public let dateTimeOnly: TimeInterval?
    public let priority: Int?
    public let startPadding: Int?
    public let endPadding: Int?
    public let recentOnly: Int?
    public let maxEpisodesToKeep: Int?
    public let titleMatchMode: String?
    public let keywordQuery: String?
    public let provider: String?
    /// Sports auto-record: the game, where `title` doesn't tell, why it isn't
    /// scheduled yet, and the team (or "Top 25 · league") it was made for.
    public let displayTitle: String?
    public let sportsGuideState: String?
    public let sportsTeam: String?

    enum CodingKeys: String, CodingKey {
        case recordingRuleId = "RecordingRuleID"
        case seriesId = "SeriesID"
        case title = "Title"
        case synopsis = "Synopsis"
        case imageUrl = "ImageURL"
        case channelOnly = "ChannelOnly"
        case dateTimeOnly = "DateTimeOnly"
        case priority = "Priority"
        case startPadding = "StartPadding"
        case endPadding = "EndPadding"
        case recentOnly = "RecentOnly"
        case maxEpisodesToKeep = "MaxEpisodesToKeep"
        case titleMatchMode = "TitleMatchMode"
        case keywordQuery = "KeywordQuery"
        case provider = "Provider"
        case displayTitle = "DisplayTitle"
        case sportsGuideState = "SportsGuideState"
        case sportsTeam = "SportsTeam"
    }

    public init(
        recordingRuleId: String,
        seriesId: String,
        title: String,
        synopsis: String? = nil,
        imageUrl: String? = nil,
        channelOnly: String? = nil,
        dateTimeOnly: TimeInterval? = nil,
        priority: Int? = nil,
        startPadding: Int? = nil,
        endPadding: Int? = nil,
        recentOnly: Int? = nil,
        maxEpisodesToKeep: Int? = nil,
        titleMatchMode: String? = nil,
        keywordQuery: String? = nil,
        provider: String? = nil,
        displayTitle: String? = nil,
        sportsGuideState: String? = nil,
        sportsTeam: String? = nil
    ) {
        self.recordingRuleId = recordingRuleId
        self.seriesId = seriesId
        self.title = title
        self.synopsis = synopsis
        self.imageUrl = imageUrl
        self.channelOnly = channelOnly
        self.dateTimeOnly = dateTimeOnly
        self.priority = priority
        self.startPadding = startPadding
        self.endPadding = endPadding
        self.recentOnly = recentOnly
        self.maxEpisodesToKeep = maxEpisodesToKeep
        self.titleMatchMode = titleMatchMode
        self.keywordQuery = keywordQuery
        self.provider = provider
        self.displayTitle = displayTitle
        self.sportsGuideState = sportsGuideState
        self.sportsTeam = sportsTeam
    }

    public var isSeriesRule: Bool {
        dateTimeOnly == nil
    }

    public var isEpisodeRule: Bool {
        dateTimeOnly != nil
    }
}

public struct RecordingRuleOptions: Sendable {
    public var title: String?
    public var titleMatchMode: String?
    public var keywordQuery: String?
    /// Channel scope override — pipe-delimited for multi-channel rules
    /// (e.g. "4.1|5.1"). Nil means any channel for a series rule, and the
    /// airing's own channel for an episode.
    public var channel: String?
    public var startPadding: Int?
    public var endPadding: Int?
    public var recentOnly: Bool?
    public var maxEpisodesToKeep: Int?
    public var server: String?

    public init(
        title: String? = nil,
        titleMatchMode: String? = nil,
        keywordQuery: String? = nil,
        channel: String? = nil,
        startPadding: Int? = nil,
        endPadding: Int? = nil,
        recentOnly: Bool? = nil,
        maxEpisodesToKeep: Int? = nil,
        server: String? = nil
    ) {
        self.title = title
        self.titleMatchMode = titleMatchMode
        self.keywordQuery = keywordQuery
        self.channel = channel
        self.startPadding = startPadding
        self.endPadding = endPadding
        self.recentOnly = recentOnly
        self.maxEpisodesToKeep = maxEpisodesToKeep
        self.server = server
    }
}

/// What the recording options should open on; a team opens on a rule for its games.
public struct RecordingOptionsRequest: Identifiable, Sendable {
    public let id = UUID()
    public let team: String?

    public init(team: String? = nil) {
        self.team = team
    }
}

public struct AddRecordingRulePayload: Codable, Sendable {
    public let seriesId: String
    public let dateTime: TimeInterval?
    public let channel: String?
    public let title: String?
    public let titleMatchMode: String?
    public let keywordQuery: String?
    public let recentOnly: Bool?
    public let startPadding: Int?
    public let endPadding: Int?
    public let maxEpisodesToKeep: Int?
    public let server: String?

    enum CodingKeys: String, CodingKey {
        case seriesId = "series_id"
        case dateTime = "date_time"
        case channel
        case title
        case titleMatchMode = "title_match_mode"
        case keywordQuery = "keyword_query"
        case recentOnly = "recent_only"
        case startPadding = "start_padding"
        case endPadding = "end_padding"
        case maxEpisodesToKeep = "max_episodes_to_keep"
        case server
    }

    public init(
        seriesId: String,
        dateTime: TimeInterval? = nil,
        channel: String? = nil,
        title: String? = nil,
        titleMatchMode: String? = nil,
        keywordQuery: String? = nil,
        recentOnly: Bool? = nil,
        startPadding: Int? = nil,
        endPadding: Int? = nil,
        maxEpisodesToKeep: Int? = nil,
        server: String? = nil
    ) {
        self.seriesId = seriesId
        self.dateTime = dateTime
        self.channel = channel
        self.title = title
        self.titleMatchMode = titleMatchMode
        self.keywordQuery = keywordQuery
        self.recentOnly = recentOnly
        self.startPadding = startPadding
        self.endPadding = endPadding
        self.maxEpisodesToKeep = maxEpisodesToKeep
        self.server = server
    }
}

/// GET /api/dvr/recording-rules/defaults: the padding (seconds) a new rule
/// gets when it leaves its own unset.
public struct RecordingRuleDefaults: Codable, Sendable, Hashable {
    public let startPaddingSeconds: Int
    public let endPaddingSeconds: Int

    public init(startPaddingSeconds: Int, endPaddingSeconds: Int) {
        self.startPaddingSeconds = startPaddingSeconds
        self.endPaddingSeconds = endPaddingSeconds
    }

    enum CodingKeys: String, CodingKey {
        case startPaddingSeconds = "start_padding_seconds"
        case endPaddingSeconds = "end_padding_seconds"
    }

    /// Compact duration for a padding hint: "0s", "45s", "2 min", "1 min 30s".
    public static func format(seconds: Int) -> String {
        let total = max(0, seconds)
        let minutes = total / 60
        let rest = total % 60
        if minutes == 0 {
            return "\(rest)s"
        }
        return rest == 0 ? "\(minutes) min" : "\(minutes) min \(rest)s"
    }

    /// Footer for a new rule's padding controls: what 0 falls back to.
    public var newRuleHint: String {
        "Left at 0, the server default applies: \(Self.format(seconds: startPaddingSeconds)) early, "
            + "\(Self.format(seconds: endPaddingSeconds)) late."
    }
}
