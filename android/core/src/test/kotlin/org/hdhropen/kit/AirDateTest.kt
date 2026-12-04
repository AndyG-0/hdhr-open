package org.hdhropen.kit

import java.util.Locale
import org.hdhropen.kit.models.HDHomeRunGuideEntry
import org.hdhropen.kit.models.HDHomeRunRecording
import org.hdhropen.kit.utilities.AirDate
import org.hdhropen.kit.utilities.airDateLabel
import org.hdhropen.kit.utilities.discoveryAirDateLabel
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class AirDateTest {
    private val us = Locale.US

    @Test
    fun epochIsReadAsUtcMidnightNotTheDayBefore() {
        assertEquals("Mar 4, 2001", AirDate.format("983664000", isMovie = false, locale = us))
    }

    @Test
    fun movieShowsOnlyTheYear() {
        assertEquals("2015", AirDate.format("1420070400", isMovie = true, locale = us))
        assertEquals("1991", AirDate.format("1991", isMovie = true, locale = us))
    }

    @Test
    fun calendarDatesAreKeptAsWritten() {
        assertEquals("Mar 4, 2001", AirDate.format("2001-03-04", isMovie = false, locale = us))
        assertEquals("1991", AirDate.format("1991", isMovie = false, locale = us))
    }

    @Test
    fun missingOrUnreadableValuesGiveNull() {
        assertNull(AirDate.format(null, isMovie = false))
        assertNull(AirDate.format("", isMovie = false))
        assertNull(AirDate.format("not a date", isMovie = false))
    }

    @Test
    fun labelSaysReleasedForMovies() {
        assertEquals("Released 2015", AirDate.label("1420070400", isMovie = true, locale = us))
        assertEquals("Original Air Date: Mar 4, 2001", AirDate.label("983664000", isMovie = false, locale = us))
    }

    @Test
    fun discoveryLabelSkipsSameDayPremieres() {
        val rerun = HDHomeRunGuideEntry(title = "Cheers", start = 1_700_000_000.0, originalAirdate = "983664000")
        assertEquals("Aired Mar 4, 2001", rerun.discoveryAirDateLabel(us))

        val premiere = HDHomeRunGuideEntry(title = "Cheers", start = 1_699_999_200.0, originalAirdate = "1699920000")
        assertNull(premiere.discoveryAirDateLabel(us))

        val movie = HDHomeRunGuideEntry(title = "Heist", start = 1_700_000_000.0, originalAirdate = "1420070400", isMovie = true)
        assertEquals("2015", movie.discoveryAirDateLabel(us))
    }

    @Test
    fun recordingAirDateLabel() {
        val movie = HDHomeRunRecording(title = "The Addams Family", originalAirDate = "662688000", categoryType = "movies")
        assertEquals("Released 1991", movie.airDateLabel(us))
        assertNull(HDHomeRunRecording(title = "T").airDateLabel(us))
    }
}
