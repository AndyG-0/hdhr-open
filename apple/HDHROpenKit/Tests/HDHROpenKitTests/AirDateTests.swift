import XCTest
@testable import HDHROpenKit

final class AirDateTests: XCTestCase {
    private let enUS = Locale(identifier: "en_US")

    func testEpochIsReadAsUTCMidnightNotTheDayBefore() {
        XCTAssertEqual(AirDate.format("983664000", isMovie: false, locale: enUS), "Mar 4, 2001")
    }

    func testMovieShowsOnlyTheYear() {
        XCTAssertEqual(AirDate.format("1420070400", isMovie: true, locale: enUS), "2015")
        XCTAssertEqual(AirDate.format("1991", isMovie: true, locale: enUS), "1991")
    }

    func testCalendarDatesAreKeptAsWritten() {
        XCTAssertEqual(AirDate.format("2001-03-04", isMovie: false, locale: enUS), "Mar 4, 2001")
        XCTAssertEqual(AirDate.format("1991", isMovie: false, locale: enUS), "1991")
    }

    func testMissingOrUnreadableValuesGiveNil() {
        XCTAssertNil(AirDate.format(nil, isMovie: false))
        XCTAssertNil(AirDate.format("", isMovie: false))
        XCTAssertNil(AirDate.format("not a date", isMovie: false))
    }

    func testLabelSaysReleasedForMovies() {
        XCTAssertEqual(AirDate.label("1420070400", isMovie: true, locale: enUS), "Released 2015")
        XCTAssertEqual(AirDate.label("983664000", isMovie: false, locale: enUS), "Original Air Date: Mar 4, 2001")
    }

    func testGuideEntryDiscoveryLabelSkipsSameDayPremieres() {
        let rerun = HDHomeRunGuideEntry(title: "Cheers", start: 1_700_000_000, originalAirdate: "983664000")
        XCTAssertEqual(rerun.discoveryAirDateLabel(locale: enUS), "Aired Mar 4, 2001")

        let premiere = HDHomeRunGuideEntry(title: "Cheers", start: 1_699_999_200, originalAirdate: "1699920000")
        XCTAssertNil(premiere.discoveryAirDateLabel(locale: enUS))

        let movie = HDHomeRunGuideEntry(title: "Heist", start: 1_700_000_000, originalAirdate: "1420070400", isMovie: true)
        XCTAssertEqual(movie.discoveryAirDateLabel(locale: enUS), "2015")
    }

    func testRecordingAirDateLabel() {
        let movie = HDHomeRunRecording(title: "The Addams Family", originalAirDate: "662688000", categoryType: "movies")
        XCTAssertEqual(movie.airDateLabel(locale: enUS), "Released 1991")
        XCTAssertNil(HDHomeRunRecording(title: "T").airDateLabel(locale: enUS))
    }
}
