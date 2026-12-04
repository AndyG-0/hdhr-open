package org.hdhropen.kit.utilities

import java.time.Instant
import java.time.LocalDate
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import java.util.Locale
import org.hdhropen.kit.models.HDHomeRunGuideEntry
import org.hdhropen.kit.models.HDHomeRunRecording

/**
 * Original air dates arrive as HDHomeRun epoch seconds at UTC midnight (movies use Jan 1 of the
 * release year), as `YYYY-MM-DD`, or as a bare `YYYY`. Dates are shown as written, never shifted by time zone.
 */
object AirDate {
    private val ymd = Regex("""^(\d{4})-(\d{2})-(\d{2})""")
    private const val DAY_SECONDS = 86_400L

    private sealed interface Parsed {
        data class Year(val year: Int) : Parsed
        data class Day(val date: LocalDate) : Parsed
    }

    private fun parse(value: String?): Parsed? {
        val text = value?.trim().orEmpty()
        if (text.isEmpty()) return null
        if (text.length == 4) text.toIntOrNull()?.let { return Parsed.Year(it) }
        ymd.find(text)?.let { match ->
            val (y, m, d) = match.destructured
            return runCatching { Parsed.Day(LocalDate.of(y.toInt(), m.toInt(), d.toInt())) }.getOrNull()
        }
        val seconds = text.toDoubleOrNull() ?: return null
        return Parsed.Day(Instant.ofEpochSecond(seconds.toLong()).atZone(ZoneOffset.UTC).toLocalDate())
    }

    /** Seconds since 1970 of the air date's day at UTC midnight. */
    fun epoch(value: String?): Long? = when (val parsed = parse(value)) {
        is Parsed.Year -> LocalDate.of(parsed.year, 1, 1).toEpochDay() * DAY_SECONDS
        is Parsed.Day -> parsed.date.toEpochDay() * DAY_SECONDS
        null -> null
    }

    /** The air date as a short date, or just the year for a movie. */
    fun format(value: String?, isMovie: Boolean, locale: Locale = Locale.getDefault()): String? =
        when (val parsed = parse(value)) {
            is Parsed.Year -> parsed.year.toString()
            is Parsed.Day -> if (isMovie) {
                parsed.date.year.toString()
            } else {
                parsed.date.format(DateTimeFormatter.ofLocalizedDate(FormatStyle.MEDIUM).withLocale(locale))
            }
            null -> null
        }

    /** "Released 2015" for a movie, "Original Air Date: Mar 4, 2001" otherwise. */
    fun label(value: String?, isMovie: Boolean, locale: Locale = Locale.getDefault()): String? {
        val text = format(value, isMovie, locale) ?: return null
        return if (isMovie) "Released $text" else "Original Air Date: $text"
    }

    internal fun isRerun(value: String?, start: Double?): Boolean {
        val aired = epoch(value) ?: return false
        return start != null && start - aired >= 2 * DAY_SECONDS
    }
}

val HDHomeRunGuideEntry.isMovieProgram: Boolean
    get() = isMovie == true || bucket == "movies" || seriesId?.startsWith("MV") == true

fun HDHomeRunGuideEntry.airDateLabel(locale: Locale = Locale.getDefault()): String? =
    AirDate.label(originalAirdate, isMovieProgram, locale)

/** A movie shows its year; an episode shows when it first aired, but only for a rerun. */
fun HDHomeRunGuideEntry.discoveryAirDateLabel(locale: Locale = Locale.getDefault()): String? {
    val text = AirDate.format(originalAirdate, isMovieProgram, locale) ?: return null
    if (isMovieProgram) return text
    return if (AirDate.isRerun(originalAirdate, start)) "Aired $text" else null
}

fun HDHomeRunRecording.airDateLabel(locale: Locale = Locale.getDefault()): String? =
    AirDate.label(originalAirDate, categoryType == "movies", locale)
