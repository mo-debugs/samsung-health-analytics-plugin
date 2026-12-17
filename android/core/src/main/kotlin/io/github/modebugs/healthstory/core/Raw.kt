package io.github.modebugs.healthstory.core

import java.time.LocalDate
import java.time.LocalDateTime

/**
 * Source-neutral health records, already in local time. The Samsung export reader and the
 * Health Connect reader both produce this; [HealthModel.build] turns it into one row per day.
 *
 * Fields mirror the columns the Python ingest keeps (src/shealth/ingest.py).
 */
data class RawData(
    /** One entry per heart-rate or step sample: the local day it fell on and its UTC offset. */
    val tzSamples: List<TzSample> = emptyList(),
    val heartRate: List<DayValue> = emptyList(),
    val stepsDaily: Map<LocalDate, StepsDay> = emptyMap(),
    /** Steps per local hour (24 values a day). */
    val hourlySteps: Map<LocalDate, IntArray> = emptyMap(),
    val activeMin: Map<LocalDate, Double> = emptyMap(),
    val floors: Map<LocalDate, Double> = emptyMap(),
    val sleepSessions: List<SleepSession> = emptyList(),
    /** Deep sleep stages, already attributed to the day you woke up. */
    val deepSleep: List<DayValue> = emptyList(),
    val vitality: Map<LocalDate, Vitality> = emptyMap(),
    val stress: List<DayValue> = emptyList(),
    val exercise: List<Exercise> = emptyList(),
    /** Source keys that had no data, e.g. "shealth.stress". Shown to the user, never fatal. */
    val missingSources: List<String> = emptyList(),
)

data class TzSample(val day: LocalDate, val offsetMin: Int)

data class DayValue(val day: LocalDate, val value: Double)

data class StepsDay(val steps: Int?, val distanceKm: Double?, val kcal: Double?)

data class SleepSession(
    val startLocal: LocalDateTime,
    val endLocal: LocalDateTime?,
    val sleepMin: Double,
    /** null when the source has no score (Health Connect) or reports 0. */
    val score: Double? = null,
    val efficiency: Double? = null,
    val remMin: Double? = null,
    val lightMin: Double? = null,
)

data class Vitality(val score: Double?, val sleepingHr: Double?, val sleepingHrv: Double?)

data class Exercise(
    val startLocal: LocalDateTime?,
    /** Samsung exercise_type code as text; "1001" is walking. */
    val typeCode: String?,
    val durationMin: Double,
    val distanceKm: Double?,
    val kcal: Double?,
    val meanHr: Double?,
) {
    val day: LocalDate? get() = startLocal?.toLocalDate()

    companion object {
        const val WALKING = "1001"

        val LABELS = mapOf(
            "0" to "Other workout",
            "1001" to "Walking",
            "1002" to "Running",
            "11007" to "Cycling",
            "13001" to "Hiking",
            "14001" to "Swimming",
            "15005" to "Treadmill",
        )
    }
}
