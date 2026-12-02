import Foundation

public struct HDHomeRunGuideEntry: Identifiable, Codable, Sendable, Hashable {
    public var id: String {
        if let seriesId, let start {
            return "\(seriesId)_\(start)_\(channelNumber ?? "")"
        }
        return "\(title)_\(start ?? 0)_\(channelNumber ?? "")"
    }

    public let seriesId: String?
    public let title: String
    public let episodeTitle: String?
    public let episodeNumber: String?
    public let seasonNumber: Int?
    public let synopsis: String?
    public let start: TimeInterval?
    public let end: TimeInterval?
    public let originalAirdate: String?
    public let imageUrl: String?
    public let channelNumber: String?
    public let category: String?
    public let isNew: Bool?
    public let hasCC: Bool?
    public let audio: String?
    public let bucket: String?
    public let source: String?
    public let isMovie: Bool?
    /// Set for a game.
    public let matchupTeams: [String]?

    enum CodingKeys: String, CodingKey {
        case seriesId = "series_id"
        case title
        case episodeTitle = "episode_title"
        case episodeNumber = "episode_number"
        case seasonNumber = "season_number"
        case synopsis
        case start
        case end
        case originalAirdate = "original_airdate"
        case imageUrl = "image_url"
        case channelNumber = "channel_number"
        case category
        case isNew = "is_new"
        case hasCC = "has_cc"
        case audio
        case bucket
        case source
        case isMovie = "is_movie"
        case matchupTeams = "matchup_teams"
    }

    public init(
        seriesId: String? = nil,
        title: String,
        episodeTitle: String? = nil,
        episodeNumber: String? = nil,
        seasonNumber: Int? = nil,
        synopsis: String? = nil,
        start: TimeInterval? = nil,
        end: TimeInterval? = nil,
        originalAirdate: String? = nil,
        imageUrl: String? = nil,
        channelNumber: String? = nil,
        category: String? = nil,
        isNew: Bool? = nil,
        hasCC: Bool? = nil,
        audio: String? = nil,
        bucket: String? = nil,
        source: String? = nil,
        isMovie: Bool? = nil,
        matchupTeams: [String]? = nil
    ) {
        self.seriesId = seriesId
        self.title = title
        self.episodeTitle = episodeTitle
        self.episodeNumber = episodeNumber
        self.seasonNumber = seasonNumber
        self.synopsis = synopsis
        self.start = start
        self.end = end
        self.originalAirdate = originalAirdate
        self.imageUrl = imageUrl
        self.channelNumber = channelNumber
        self.category = category
        self.isNew = isNew
        self.hasCC = hasCC
        self.audio = audio
        self.bucket = bucket
        self.source = source
        self.isMovie = isMovie
        self.matchupTeams = matchupTeams
    }

    /// A movie has no series: a rule for one would record its every showing.
    public var canRecordSeries: Bool {
        isMovie != true && (!(seriesId?.isEmpty ?? true) || !title.isEmpty)
    }

    public var isGame: Bool {
        matchupTeams?.isEmpty == false
    }

    public var recordOneLabel: String {
        if isMovie == true {
            return "Record Movie"
        }
        return isGame ? "Record Game" : "Record Episode"
    }

    /// A game's series is its whole league.
    public var recordSeriesLabel: String {
        isGame ? "Record All \(title)" : "Record Series"
    }

    public var recordKeywordSeriesLabel: String {
        isGame ? "Record Matching Games" : "Record Series (with keywords)"
    }

    public var formattedAudio: String? {
        guard let raw = audio?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else { return nil }
        let lower = raw.lowercased()
        if lower == "stereo" {
            return "STEREO"
        }
        if lower.contains("5.1") {
            return "5.1"
        }
        if lower.contains("dolby") || lower.contains("dd") {
            return "DOLBY"
        }
        if lower == "mono" {
            return "MONO"
        }
        return raw.uppercased()
    }

    public var formattedEpisodeDesignation: String? {
        if let season = seasonNumber, let ep = episodeNumber, !ep.isEmpty {
            let cleanEp = ep.contains(".") ? String(ep.split(separator: ".").last ?? "") : ep
            return "S\(season)E\(cleanEp)"
        }
        if let ep = episodeNumber, !ep.isEmpty {
            if ep.contains(".") {
                let parts = ep.split(separator: ".")
                if parts.count >= 2 {
                    return "S\(parts[0])E\(parts[1])"
                }
            }
            return "Ep \(ep)"
        }
        return nil
    }

    public var startDate: Date? {
        guard let start else { return nil }
        return Date(timeIntervalSince1970: start)
    }

    public var endDate: Date? {
        guard let end else { return nil }
        return Date(timeIntervalSince1970: end)
    }

    public var durationSeconds: TimeInterval? {
        guard let start, let end, end > start else { return nil }
        return end - start
    }

    public func isCurrentlyAiring(at timestamp: TimeInterval = Date().timeIntervalSince1970) -> Bool {
        guard let start, let end else { return false }
        return timestamp >= start && timestamp < end
    }

    public var progress: Double {
        guard let start, let end, end > start else { return 0 }
        let now = Date().timeIntervalSince1970
        if now <= start {
            return 0
        }
        if now >= end {
            return 1.0
        }
        return (now - start) / (end - start)
    }
}
