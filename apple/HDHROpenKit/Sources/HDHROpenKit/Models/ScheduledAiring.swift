import Foundation

/// One upcoming airing the built-in DVR will record, is recording, or was told to skip.
public struct ScheduledAiring: Identifiable, Codable, Sendable, Hashable {
    public let id: String
    public let ruleId: String?
    public let title: String
    public let episodeTitle: String?
    public let seasonNumber: Int?
    public let episodeNumber: Int?
    public let channelNumber: String
    public let start: TimeInterval
    public let status: String
    public let ruleTitle: String?
    public let ruleSource: String?

    enum CodingKeys: String, CodingKey {
        case id
        case ruleId = "rule_id"
        case title
        case episodeTitle = "episode_title"
        case seasonNumber = "season_number"
        case episodeNumber = "episode_number"
        case channelNumber = "channel_number"
        case start
        case status
        case ruleTitle = "rule_title"
        case ruleSource = "rule_source"
    }

    public init(
        id: String,
        ruleId: String? = nil,
        title: String,
        episodeTitle: String? = nil,
        seasonNumber: Int? = nil,
        episodeNumber: Int? = nil,
        channelNumber: String,
        start: TimeInterval,
        status: String,
        ruleTitle: String? = nil,
        ruleSource: String? = nil
    ) {
        self.id = id
        self.ruleId = ruleId
        self.title = title
        self.episodeTitle = episodeTitle
        self.seasonNumber = seasonNumber
        self.episodeNumber = episodeNumber
        self.channelNumber = channelNumber
        self.start = start
        self.status = status
        self.ruleTitle = ruleTitle
        self.ruleSource = ruleSource
    }

    public var isInProgress: Bool {
        status == "in_progress"
    }

    public var isSkipped: Bool {
        status == "cancelled"
    }

    /// The episode's number and title, whichever are known.
    public var episodeDescription: String? {
        var parts: [String] = []
        if let episodeNumber {
            parts.append(seasonNumber.map { "S\($0):E\(episodeNumber)" } ?? "Ep \(episodeNumber)")
        }
        if let episodeTitle, !episodeTitle.isEmpty {
            parts.append(episodeTitle)
        }
        return parts.isEmpty ? nil : parts.joined(separator: " • ")
    }

    public var formattedStart: String {
        "\(TimeFormatting.formatDayDate(start)), \(TimeFormatting.formatTime(start)) • Ch \(channelNumber)"
    }
}

public struct RecordingProtection: Codable, Sendable {
    public let recordingIds: [String]
    public let isProtected: Bool

    enum CodingKeys: String, CodingKey {
        case recordingIds = "recording_ids"
        case isProtected = "protected"
    }
}
