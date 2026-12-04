import Foundation

/// Which recording rule a built-in DVR recording or upcoming airing came from.
public enum RuleSource {
    /// A short line naming the rule, e.g. "Recorded for Arizona Cardinals".
    /// A one-time rule says nothing the title doesn't, so it gets no line.
    public static func label(source: String?, title: String?) -> String? {
        guard let source, let title, !title.isEmpty else { return nil }
        switch source {
        case "sports_team", "sports_top25":
            return "Recorded for \(title)"
        case "series":
            return "Series rule: \(title)"
        case "keyword":
            return "Keyword rule: \(title)"
        default:
            return nil
        }
    }
}

extension HDHomeRunRecording {
    public var ruleLabel: String? {
        RuleSource.label(source: ruleSource, title: ruleTitle)
    }
}

extension ScheduledAiring {
    public var ruleLabel: String? {
        RuleSource.label(source: ruleSource, title: ruleTitle)
    }
}

extension HDHomeRunRecordingRule {
    /// "Game · {team}" for a sports game, otherwise series or single episode.
    public var kindLabel: String {
        if let sportsTeam, !sportsTeam.isEmpty {
            return "Game · \(sportsTeam)"
        }
        return isSeriesRule ? "Series Rule" : "Single Episode"
    }
}
