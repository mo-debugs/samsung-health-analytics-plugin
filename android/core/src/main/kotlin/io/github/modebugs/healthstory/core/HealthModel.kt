package io.github.modebugs.healthstory.core

import java.time.LocalDate
import java.time.temporal.ChronoUnit

/** One calendar day, the Kotlin twin of the `daily` table in src/shealth/ingest.py. */
data class Day(
    val day: LocalDate,
    val tzOffsetMin: Int?,
    val steps: Int?,
    val distanceKm: Double?,
    val stepKcal: Double?,
    val activeMin: Double?,
    val floors: Double?,
    val sleepH: Double?,
    val sleepSegments: Int?,
    val sleepScore: Double?,
    val sleepEfficiency: Double?,
    val remMin: Double?,
    val deepMin: Double?,
    val bedtimeH: Double?,
    val wakeH: Double?,
    val napMin: Double,
    val vitality: Double?,
    val sleepingHr: Double?,
    val sleepingHrv: Double?,
    val stress: Double?,
    val avgHr: Double?,
    val lowHr: Double?,
    val workouts: Int,
    val workoutMin: Double,
    val walkMin: Double,
) {
    /** Value of a metric by its key in [Metrics.ALL]. */
    fun metric(key: String): Double? = when (key) {
        "steps" -> steps?.toDouble()
        "distance_km" -> distanceKm
        "active_min" -> activeMin
        "workout_min" -> workoutMin
        "floors" -> floors
        "sleep_h" -> sleepH
        "sleep_score" -> sleepScore
        "sleep_segments" -> sleepSegments?.toDouble()
        "deep_min" -> deepMin
        "nap_min" -> napMin
        "bedtime_h" -> bedtimeH
        "wake_h" -> wakeH
        "sleeping_hr" -> sleepingHr
        "sleeping_hrv" -> sleepingHrv
        "vitality" -> vitality
        "low_hr" -> lowHr
        "stress" -> stress
        else -> throw IllegalArgumentException("unknown metric $key")
    }
}

data class DayTz(val day: LocalDate, val tzOffsetMin: Int, val samples: Int)

data class DayHome(val day: LocalDate, val tzOffsetMin: Int, val away: Boolean)

/** Everything the analytics read: the day rows plus where you were and when you moved. */
class HealthModel(
    val days: List<Day>,
    val dayTz: List<DayTz>,
    val dayHome: List<DayHome>,
    val hourlySteps: Map<LocalDate, IntArray>,
    val exercise: List<Exercise>,
    val missingSources: List<String> = emptyList(),
) {
    val firstDay: LocalDate? get() = days.firstOrNull()?.day
    val lastDay: LocalDate? get() = days.lastOrNull()?.day

    companion object {
        fun build(raw: RawData): HealthModel {
            val dayTz = raw.tzSamples.groupBy { it.day }.toSortedMap().map { (day, s) ->
                DayTz(day, Stats.mode(s.map { it.offsetMin })!!, s.size)
            }

            // a night is often split into several sessions; merge them by wake day, skip daytime naps
            val night = raw.sleepSessions.filter { it.startLocal.hour >= 19 || it.startLocal.hour < 10 }
                .groupBy { it.startLocal.plusHours(12).toLocalDate() }
            val sleepDaily = night.mapValues { (_, s) ->
                val first = s.minOf { it.startLocal }
                val last = s.mapNotNull { it.endLocal }.maxOrNull()
                SleepDay(
                    sleepMin = s.sumOf { it.sleepMin },
                    segments = s.size,
                    score = Stats.argMax(s.map { it.score to it.sleepMin }),
                    efficiency = Stats.argMax(s.map { it.efficiency to it.sleepMin }),
                    remMin = Stats.sum(s.map { it.remMin }),
                    bedtimeH = first.hour + first.minute / 60.0 + if (first.hour < 12) 24 else 0,
                    wakeH = last?.let { it.hour + it.minute / 60.0 },
                )
            }
            val napDaily = raw.sleepSessions.filter { it.startLocal.hour in 10..18 }
                .groupBy { it.startLocal.toLocalDate() }.mapValues { (_, s) -> s.sumOf { it.sleepMin } }
            val deepDaily = raw.deepSleep.groupBy { it.day }.mapValues { (_, v) -> v.sumOf { it.value } }
            val stressDaily = raw.stress.groupBy { it.day }.mapValues { (_, v) -> v.map { it.value }.average() }
            val hrByDay = raw.heartRate.filter { it.value in 25.0..230.0 }.groupBy { it.day }
            val hrDaily = hrByDay.mapValues { (_, v) -> v.map { it.value }.average() to Stats.quantile(v.map { it.value }, 0.05) }
            val exByDay = raw.exercise.filter { it.day != null }.groupBy { it.day!! }
            val tzByDay = dayTz.associateBy { it.day }

            val bounds = (raw.stepsDaily.keys + hrDaily.keys)
            val days = if (bounds.isEmpty()) emptyList() else {
                val lo = bounds.min()
                val hi = bounds.max()
                generateSequence(lo) { it.plusDays(1) }.takeWhile { !it.isAfter(hi) }.map { d ->
                    val s = raw.stepsDaily[d]
                    val sl = sleepDaily[d]
                    val v = raw.vitality[d]
                    val ex = exByDay[d].orEmpty()
                    Day(
                        day = d,
                        tzOffsetMin = tzByDay[d]?.tzOffsetMin,
                        steps = s?.steps,
                        distanceKm = s?.distanceKm,
                        stepKcal = s?.kcal,
                        activeMin = raw.activeMin[d],
                        floors = raw.floors[d],
                        sleepH = sl?.let { it.sleepMin / 60 },
                        sleepSegments = sl?.segments,
                        sleepScore = sl?.score,
                        sleepEfficiency = sl?.efficiency,
                        remMin = sl?.remMin,
                        deepMin = deepDaily[d],
                        bedtimeH = sl?.bedtimeH,
                        wakeH = sl?.wakeH,
                        napMin = napDaily[d] ?: 0.0,
                        vitality = v?.score,
                        sleepingHr = v?.sleepingHr,
                        sleepingHrv = v?.sleepingHrv,
                        stress = stressDaily[d],
                        avgHr = hrDaily[d]?.first,
                        lowHr = hrDaily[d]?.second,
                        workouts = ex.size,
                        workoutMin = ex.filter { it.typeCode != null && it.typeCode != Exercise.WALKING }.sumOf { it.durationMin },
                        walkMin = ex.filter { it.typeCode == Exercise.WALKING }.sumOf { it.durationMin },
                    )
                }.toList()
            }
            return HealthModel(days, dayTz, dayHome(dayTz), raw.hourlySteps, raw.exercise, raw.missingSources)
        }

        /**
         * Flag travel days without any config: a timezone counts as home for a day when it covers at
         * least [homeShare] of the days within +-[windowDays]. Keeps both DST offsets as home and
         * follows a permanent move, while short trips stand out.
         */
        fun dayHome(rows: List<DayTz>, windowDays: Long = 45, homeShare: Double = 0.35): List<DayHome> {
            val out = ArrayList<DayHome>(rows.size)
            var lo = 0
            var hi = 0
            for (r in rows) {
                while (rows[lo].day.isBefore(r.day.minusDays(windowDays))) lo++
                while (hi < rows.size && !rows[hi].day.isAfter(r.day.plusDays(windowDays))) hi++
                val n = hi - lo
                val counts = rows.subList(lo, hi).groupingBy { it.tzOffsetMin }.eachCount()
                val home = counts.filter { it.value.toDouble() / n >= homeShare }.keys
                out += DayHome(r.day, r.tzOffsetMin, r.tzOffsetMin !in home)
            }
            return out
        }

        internal fun daysBetween(a: LocalDate, b: LocalDate): Long = ChronoUnit.DAYS.between(a, b)
    }

    private data class SleepDay(
        val sleepMin: Double,
        val segments: Int,
        val score: Double?,
        val efficiency: Double?,
        val remMin: Double?,
        val bedtimeH: Double,
        val wakeH: Double?,
    )
}
