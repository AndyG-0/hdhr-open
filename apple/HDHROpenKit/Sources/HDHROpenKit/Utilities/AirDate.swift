import Foundation

/// Original air dates arrive as HDHomeRun epoch seconds at UTC midnight (movies use Jan 1 of the
/// release year), as `YYYY-MM-DD`, or as a bare `YYYY`. Dates are shown as written, never shifted by time zone.
public enum AirDate {
    struct Parsed {
        let year: Int
        let month: Int?
        let day: Int?
    }

    private static let utc = TimeZone(identifier: "UTC") ?? .current

    static func parse(_ value: String?) -> Parsed? {
        guard let text = value?.trimmingCharacters(in: .whitespaces), !text.isEmpty else { return nil }
        if text.count == 4, let year = Int(text) {
            return Parsed(year: year, month: nil, day: nil)
        }
        let datePart = text.prefix(10).split(separator: "-")
        let parts = datePart.compactMap { Int($0) }
        if datePart.count == 3, datePart[0].count == 4, parts.count == 3 {
            return Parsed(year: parts[0], month: parts[1], day: parts[2])
        }
        if let seconds = Double(text) {
            var calendar = Calendar(identifier: .gregorian)
            calendar.timeZone = utc
            let parts = calendar.dateComponents([.year, .month, .day], from: Date(timeIntervalSince1970: seconds))
            guard let y = parts.year else { return nil }
            return Parsed(year: y, month: parts.month, day: parts.day)
        }
        return nil
    }

    /// Seconds since 1970 of the air date's day at UTC midnight.
    public static func epoch(_ value: String?) -> TimeInterval? {
        guard let parsed = parse(value) else { return nil }
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = utc
        let components = DateComponents(year: parsed.year, month: parsed.month ?? 1, day: parsed.day ?? 1)
        return calendar.date(from: components)?.timeIntervalSince1970
    }

    /// The air date as a short date, or just the year for a movie.
    public static func format(_ value: String?, isMovie: Bool, locale: Locale = .current) -> String? {
        guard let parsed = parse(value) else { return nil }
        guard !isMovie, parsed.month != nil, parsed.day != nil, let seconds = epoch(value) else {
            return String(parsed.year)
        }
        let formatter = DateFormatter()
        formatter.locale = locale
        formatter.timeZone = utc
        formatter.setLocalizedDateFormatFromTemplate("MMMdyyyy")
        return formatter.string(from: Date(timeIntervalSince1970: seconds))
    }

    /// "Released 2015" for a movie, "Original Air Date: Mar 4, 2001" otherwise.
    public static func label(_ value: String?, isMovie: Bool, locale: Locale = .current) -> String? {
        guard let text = format(value, isMovie: isMovie, locale: locale) else { return nil }
        return isMovie ? "Released \(text)" : "Original Air Date: \(text)"
    }
}

extension HDHomeRunGuideEntry {
    public var isMovieProgram: Bool {
        isMovie == true || bucket == "movies" || seriesId?.hasPrefix("MV") == true
    }

    public var airDateLabel: String? {
        AirDate.label(originalAirdate, isMovie: isMovieProgram)
    }

    /// A movie shows its year; an episode shows when it first aired, but only for a rerun.
    public func discoveryAirDateLabel(locale: Locale = .current) -> String? {
        guard let text = AirDate.format(originalAirdate, isMovie: isMovieProgram, locale: locale) else { return nil }
        if isMovieProgram {
            return text
        }
        guard let aired = AirDate.epoch(originalAirdate), let start, start - aired >= 2 * 86400 else { return nil }
        return "Aired \(text)"
    }
}

extension HDHomeRunRecording {
    public func airDateLabel(locale: Locale = .current) -> String? {
        AirDate.label(originalAirDate, isMovie: categoryType == "movies", locale: locale)
    }
}
