package io.github.modebugs.healthstory.core

import java.time.LocalDate
import java.time.YearMonth
import java.time.format.TextStyle
import java.util.Locale

/** A named date range to compare. With [tzOffsets] set, only days in those timezones count as home. */
data class Period(
    val name: String,
    val start: LocalDate,
    val end: LocalDate,
    val tzOffsets: List<String> = emptyList(),
) {
    val offsetsMin: List<Int> = tzOffsets.map(::parseOffset)

    operator fun contains(day: LocalDate) = !day.isBefore(start) && !day.isAfter(end)

    companion object {
        private val OFFSET = Regex("""([+-])(\d{2}):?(\d{2})""")

        fun parseOffset(s: String): Int {
            val m = OFFSET.matchEntire(s.trim()) ?: throw IllegalArgumentException("bad tz offset '$s', expected like +03:00")
            val (sign, h, mm) = m.destructured
            return (if (sign == "+") 1 else -1) * (h.toInt() * 60 + mm.toInt())
        }

        /** The app's default: the last full month against the month before it, e.g. "November" vs "October". */
        fun lastTwoFullMonths(today: LocalDate, locale: Locale = Locale.getDefault()): List<Period> {
            val last = YearMonth.from(today).minusMonths(1)
            val prev = last.minusMonths(1)
            fun name(m: YearMonth) = m.month.getDisplayName(TextStyle.FULL, locale) +
                if (m.year != today.year) " ${m.year}" else ""
            return listOf(
                Period(name(prev), prev.atDay(1), prev.atEndOfMonth()),
                Period(name(last), last.atDay(1), last.atEndOfMonth()),
            )
        }

        /** The Python plugin's default: the last [n] days of data against the [n] before. */
        fun lastNDays(lastDay: LocalDate, n: Long = 90): List<Period> = listOf(
            Period("Previous $n days", lastDay.minusDays(2 * n - 1), lastDay.minusDays(n)),
            Period("Last $n days", lastDay.minusDays(n - 1), lastDay),
        )
    }
}

/** key -> label, unit, which direction is "better". Same keys as METRICS in analytics.py. */
data class Metric(val key: String, val label: String, val unit: String, val better: String)

object Metrics {
    val ALL: Map<String, Metric> = listOf(
        Metric("steps", "Steps", "steps/day", "higher"),
        Metric("distance_km", "Distance", "km/day", "higher"),
        Metric("active_min", "Active time", "min/day", "higher"),
        Metric("workout_min", "Workouts (excl. walks)", "min/day", "higher"),
        Metric("floors", "Floors climbed", "floors/day", "higher"),
        Metric("sleep_h", "Sleep", "hours", "higher"),
        Metric("sleep_score", "Sleep score", "0-100", "higher"),
        Metric("sleep_segments", "Sleep interruptions", "segments/night", "lower"),
        Metric("deep_min", "Deep sleep", "min", "higher"),
        Metric("nap_min", "Daytime naps", "min/day", "neutral"),
        Metric("bedtime_h", "Bedtime", "clock", "lower"),
        Metric("wake_h", "Wake time", "clock", "neutral"),
        Metric("sleeping_hr", "Sleeping heart rate", "bpm", "lower"),
        Metric("sleeping_hrv", "Sleeping HRV", "ms", "higher"),
        Metric("vitality", "Energy score", "0-100", "higher"),
        Metric("low_hr", "Lowest daily HR (p5)", "bpm", "lower"),
        Metric("stress", "Stress", "0-100", "lower"),
    ).associateBy { it.key }

    val DEFAULT = listOf("steps", "active_min", "sleep_h", "sleep_score", "sleep_segments", "deep_min", "bedtime_h", "sleeping_hr", "sleeping_hrv", "vitality")

    fun keys(metrics: List<String>?): List<String> {
        val keys = metrics ?: DEFAULT
        val bad = keys.filter { it !in ALL }
        require(bad.isEmpty()) { "unknown metrics $bad; choose from ${ALL.keys}" }
        return keys
    }
}
