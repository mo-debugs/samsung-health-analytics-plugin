package io.github.modebugs.healthstory

import android.content.Context
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.permission.HealthPermission
import androidx.health.connect.client.records.DistanceRecord
import androidx.health.connect.client.records.ExerciseSessionRecord
import androidx.health.connect.client.records.FloorsClimbedRecord
import androidx.health.connect.client.records.HeartRateRecord
import androidx.health.connect.client.records.HeartRateVariabilityRmssdRecord
import androidx.health.connect.client.records.Record
import androidx.health.connect.client.records.SleepSessionRecord
import androidx.health.connect.client.records.StepsRecord
import androidx.health.connect.client.request.ReadRecordsRequest
import androidx.health.connect.client.time.TimeRangeFilter
import io.github.modebugs.healthstory.core.DayValue
import io.github.modebugs.healthstory.core.Exercise
import io.github.modebugs.healthstory.core.RawData
import io.github.modebugs.healthstory.core.SleepSession
import io.github.modebugs.healthstory.core.StepsDay
import io.github.modebugs.healthstory.core.TzSample
import io.github.modebugs.healthstory.core.Vitality
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import kotlin.reflect.KClass

/**
 * Reads what Samsung Health syncs to Health Connect and maps it to the engine's [RawData].
 *
 * Health Connect has no sleep score, stress or energy score; those come only from a Samsung export.
 * When Samsung Health wrote a record type, other apps' records of that type are skipped so steps
 * are not counted twice.
 */
class HealthConnectSource(private val context: Context) {

    val client: HealthConnectClient by lazy { HealthConnectClient.getOrCreate(context) }

    fun isAvailable(): Boolean =
        HealthConnectClient.getSdkStatus(context) == HealthConnectClient.SDK_AVAILABLE

    suspend fun hasAllPermissions(): Boolean =
        client.permissionController.getGrantedPermissions().containsAll(PERMISSIONS)

    suspend fun read(days: Long = 400): RawData {
        val end = Instant.now()
        val start = end.minus(Duration.ofDays(days))
        val steps = samsungFirst(readAll(StepsRecord::class, start, end))
        val distance = samsungFirst(readAll(DistanceRecord::class, start, end))
        val floors = samsungFirst(readAll(FloorsClimbedRecord::class, start, end))
        val hr = samsungFirst(readAll(HeartRateRecord::class, start, end))
        val hrv = samsungFirst(readAll(HeartRateVariabilityRmssdRecord::class, start, end))
        val sleep = samsungFirst(readAll(SleepSessionRecord::class, start, end))
        val exercise = samsungFirst(readAll(ExerciseSessionRecord::class, start, end))

        val hourly = HashMap<LocalDate, IntArray>()
        val stepsByDay = HashMap<LocalDate, Long>()
        val tz = ArrayList<TzSample>()
        for (r in steps) {
            val local = local(r.startTime, r.startZoneOffset)
            hourly.getOrPut(local.toLocalDate()) { IntArray(24) }[local.hour] += r.count.toInt()
            stepsByDay[local.toLocalDate()] = (stepsByDay[local.toLocalDate()] ?: 0L) + r.count
            tz += TzSample(local.toLocalDate(), offsetMin(r.startTime, r.startZoneOffset))
        }
        val distByDay = distance.groupBy { local(it.startTime, it.startZoneOffset).toLocalDate() }
            .mapValues { (_, rs) -> rs.sumOf { it.distance.inMeters } / 1000 }
        val heart = hr.flatMap { r ->
            tz += TzSample(local(r.startTime, r.startZoneOffset).toLocalDate(), offsetMin(r.startTime, r.startZoneOffset))
            r.samples.map { s -> DayValue(local(s.time, r.startZoneOffset).toLocalDate(), s.beatsPerMinute.toDouble()) }
        }
        // HRV readings are taken during sleep, so the day they land on is the morning you woke up
        val hrvByDay = hrv.groupBy { local(it.time, it.zoneOffset).plusHours(12).toLocalDate() }
            .mapValues { (_, rs) -> Vitality(score = null, sleepingHr = null, sleepingHrv = rs.map { it.heartRateVariabilityMillis }.average()) }

        val sessions = sleep.map { r ->
            val asleep = r.stages.filter { it.stage in ASLEEP }
            SleepSession(
                startLocal = local(r.startTime, r.startZoneOffset),
                endLocal = local(r.endTime, r.endZoneOffset),
                sleepMin = if (asleep.isEmpty()) minutes(r.startTime, r.endTime) else asleep.sumOf { minutes(it.startTime, it.endTime) },
                remMin = r.stages.filter { it.stage == SleepSessionRecord.STAGE_TYPE_REM }.sumOf { minutes(it.startTime, it.endTime) }.takeIf { r.stages.isNotEmpty() },
                lightMin = r.stages.filter { it.stage == SleepSessionRecord.STAGE_TYPE_LIGHT }.sumOf { minutes(it.startTime, it.endTime) }.takeIf { r.stages.isNotEmpty() },
            )
        }.filter { it.sleepMin > 0 }
        val deep = sleep.flatMap { r ->
            r.stages.filter { it.stage == SleepSessionRecord.STAGE_TYPE_DEEP }.map {
                DayValue(local(it.startTime, r.startZoneOffset).plusHours(12).toLocalDate(), minutes(it.startTime, it.endTime))
            }
        }
        val workouts = exercise.map { r ->
            Exercise(
                startLocal = local(r.startTime, r.startZoneOffset),
                typeCode = SAMSUNG_TYPE[r.exerciseType] ?: "0",
                durationMin = minutes(r.startTime, r.endTime),
                distanceKm = null,
                kcal = null,
                meanHr = null,
            )
        }.filter { it.durationMin > 0 }

        return RawData(
            tzSamples = tz,
            heartRate = heart,
            stepsDaily = stepsByDay.mapValues { (d, n) -> StepsDay(n.toInt(), distByDay[d], null) },
            hourlySteps = hourly,
            floors = floors.groupBy { local(it.startTime, it.startZoneOffset).toLocalDate() }.mapValues { (_, rs) -> rs.sumOf { it.floors } },
            sleepSessions = sessions,
            deepSleep = deep,
            vitality = hrvByDay,
            exercise = workouts,
            missingSources = listOf("shealth.sleep_score", "shealth.stress", "shealth.vitality_score", "shealth.activity.day_summary"),
        )
    }

    private suspend fun <T : Record> readAll(type: KClass<T>, start: Instant, end: Instant): List<T> {
        val out = ArrayList<T>()
        var token: String? = null
        do {
            val page = client.readRecords(ReadRecordsRequest(type, TimeRangeFilter.between(start, end), pageToken = token))
            out += page.records
            token = page.pageToken
        } while (token != null)
        return out
    }

    private fun <T : Record> samsungFirst(records: List<T>): List<T> {
        val samsung = records.filter { it.metadata.dataOrigin.packageName == SAMSUNG_HEALTH }
        return samsung.ifEmpty { records }
    }

    companion object {
        const val SAMSUNG_HEALTH = "com.sec.android.app.shealth"

        val PERMISSIONS = setOf(
            HealthPermission.getReadPermission(StepsRecord::class),
            HealthPermission.getReadPermission(DistanceRecord::class),
            HealthPermission.getReadPermission(FloorsClimbedRecord::class),
            HealthPermission.getReadPermission(HeartRateRecord::class),
            HealthPermission.getReadPermission(HeartRateVariabilityRmssdRecord::class),
            HealthPermission.getReadPermission(SleepSessionRecord::class),
            HealthPermission.getReadPermission(ExerciseSessionRecord::class),
            "android.permission.health.READ_HEALTH_DATA_HISTORY",
        )

        /** Asked for too, but optional: without it the monthly recap uses the last export only. */
        const val BACKGROUND = "android.permission.health.READ_HEALTH_DATA_IN_BACKGROUND"

        private val ASLEEP = setOf(
            SleepSessionRecord.STAGE_TYPE_SLEEPING,
            SleepSessionRecord.STAGE_TYPE_LIGHT,
            SleepSessionRecord.STAGE_TYPE_DEEP,
            SleepSessionRecord.STAGE_TYPE_REM,
        )

        /** Health Connect exercise types mapped to the Samsung codes the engine labels. */
        private val SAMSUNG_TYPE = mapOf(
            ExerciseSessionRecord.EXERCISE_TYPE_WALKING to Exercise.WALKING,
            ExerciseSessionRecord.EXERCISE_TYPE_RUNNING to "1002",
            ExerciseSessionRecord.EXERCISE_TYPE_RUNNING_TREADMILL to "15005",
            ExerciseSessionRecord.EXERCISE_TYPE_BIKING to "11007",
            ExerciseSessionRecord.EXERCISE_TYPE_HIKING to "13001",
            ExerciseSessionRecord.EXERCISE_TYPE_SWIMMING_POOL to "14001",
            ExerciseSessionRecord.EXERCISE_TYPE_SWIMMING_OPEN_WATER to "14001",
        )

        private fun zone(t: Instant, z: ZoneOffset?): ZoneOffset = z ?: ZoneId.systemDefault().rules.getOffset(t)
        private fun local(t: Instant, z: ZoneOffset?): LocalDateTime = LocalDateTime.ofInstant(t, zone(t, z))
        private fun offsetMin(t: Instant, z: ZoneOffset?): Int = zone(t, z).totalSeconds / 60
        private fun minutes(a: Instant, b: Instant): Double = Duration.between(a, b).seconds / 60.0
    }
}
