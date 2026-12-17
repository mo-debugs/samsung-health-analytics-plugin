package io.github.modebugs.healthstory.core

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.doubleOrNull
import java.io.File
import java.io.InputStream
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.temporal.ChronoUnit
import java.util.zip.ZipInputStream

/**
 * Reads a Samsung Health export (Settings > Download personal data) into [RawData].
 *
 * Samsung writes one CSV per data type. Line 1 is metadata, line 2 is the header, timestamps are
 * UTC with a separate `time_offset` column (e.g. "UTC+0300"), and some columns carry the full type
 * name as a prefix. Only the needed columns are read, so schema drift between app versions does
 * not break the import. Port of src/shealth/ingest.py.
 */
object SamsungExport {
    private val SOURCES = mapOf(
        "hr" to "shealth.tracker.heart_rate",
        "step_count" to "shealth.tracker.pedometer_step_count",
        "step_trend" to "shealth.step_daily_trend",
        "activity" to "shealth.activity.day_summary",
        "floors" to "shealth.tracker.floors_day_summary",
        "sleep" to "shealth.sleep",
        "stage" to "health.sleep_stage",
        "vitality" to "shealth.vitality_score",
        "stress" to "shealth.stress",
        "exercise" to "shealth.exercise",
    )
    private const val DEEP_STAGE = "40003"

    /** Unpack an export zip into [workDir] (refusing unsafe paths) and read it. */
    fun readZip(zip: InputStream, workDir: File): RawData {
        val target = File(workDir, "export").apply { deleteRecursively(); mkdirs() }
        val root = target.canonicalFile
        ZipInputStream(zip).use { zin ->
            while (true) {
                val e = zin.nextEntry ?: break
                val out = File(target, e.name).canonicalFile
                if (!out.path.startsWith(root.path + File.separator)) throw IllegalArgumentException("unsafe path in zip: ${e.name}")
                if (e.isDirectory) out.mkdirs() else {
                    out.parentFile.mkdirs()
                    out.outputStream().use { zin.copyTo(it) }
                }
            }
        }
        return read(target)
    }

    /** Read an extracted export folder (or any folder above it). */
    fun read(folder: File): RawData {
        val dir = findExportDir(folder)
        val tables = SOURCES.mapValues { (_, key) -> findCsv(dir, key)?.let(::readCsv) }
        val missing = SOURCES.filter { tables[it.key] == null }.map { it.value }
        fun rows(name: String) = tables[name] ?: emptyList()

        val tzSamples = (rows("hr") + rows("step_count")).mapNotNull { r ->
            val day = localTime(r["start_time"], r["time_offset"])?.toLocalDate()
            val off = tzMinutes(r["time_offset"])
            if (day != null && off != null) TzSample(day, off) else null
        }
        val heartRate = rows("hr").mapNotNull { r ->
            val day = localTime(r["start_time"], r["time_offset"])?.toLocalDate() ?: return@mapNotNull null
            r["heart_rate"].dbl()?.let { DayValue(day, it) }
        }

        // source_type -2 is Samsung's merged total across devices; per-device rows are ignored
        val trend = rows("step_trend").filter { it["source_type"] == "-2" }
        val stepsDaily = trend.groupBy { timestamp(it["day_time"])?.toLocalDate() }
            .filterKeys { it != null }
            .map { (day, rs) ->
                day!! to StepsDay(
                    steps = rs.mapNotNull { it["count"].int() }.maxOrNull(),
                    distanceKm = Stats.argMax(rs.map { it["distance"].dbl() to it["count"].int()?.toDouble() })?.div(1000),
                    kcal = Stats.argMax(rs.map { it["calorie"].dbl() to it["count"].int()?.toDouble() }),
                )
            }.toMap()
        val hourly = hourlySteps(trend, dir)

        fun dailyMax(name: String, col: String, scale: Double = 1.0) = rows(name)
            .groupBy { timestamp(it["day_time"])?.toLocalDate() }
            .filterKeys { it != null }
            .mapNotNull { (d, rs) -> rs.mapNotNull { it[col].dbl() }.maxOrNull()?.let { d!! to it / scale } }
            .toMap()

        val sleep = rows("sleep").mapNotNull { r ->
            val minutes = r["sleep_duration"].dbl() ?: return@mapNotNull null
            if (minutes <= 0) return@mapNotNull null
            val start = localTime(r["start_time"], r["time_offset"]) ?: return@mapNotNull null
            SleepSession(
                startLocal = start,
                endLocal = localTime(r["end_time"], r["time_offset"]),
                sleepMin = minutes,
                score = r["sleep_score"].dbl().nonZero(),
                efficiency = r["efficiency"].dbl().nonZero(),
                remMin = r["total_rem_duration"].dbl(),
                lightMin = r["total_light_duration"].dbl(),
            )
        }
        val deep = rows("stage").filter { it["stage"] == DEEP_STAGE }.mapNotNull { r ->
            val day = localTime(r["start_time"], r["time_offset"])?.plusHours(12)?.toLocalDate() ?: return@mapNotNull null
            val s = timestamp(r["start_time"]) ?: return@mapNotNull null
            val e = timestamp(r["end_time"]) ?: return@mapNotNull null
            DayValue(day, ChronoUnit.SECONDS.between(s, e) / 60.0)
        }
        val vitality = rows("vitality").groupBy { timestamp(it["day_time"])?.toLocalDate() }
            .filterKeys { it != null }
            .map { (d, rs) ->
                d!! to Vitality(
                    score = Stats.mean(rs.map { it["total_score"].dbl().nonZero() }),
                    sleepingHr = Stats.mean(rs.map { it["shr_value"].dbl().nonZero() }),
                    sleepingHrv = Stats.mean(rs.map { it["shrv_value"].dbl().nonZero() }),
                )
            }.toMap()
        val stress = rows("stress").mapNotNull { r ->
            val score = r["score"].dbl() ?: return@mapNotNull null
            if (score <= 0) return@mapNotNull null
            localTime(r["start_time"], r["time_offset"])?.let { DayValue(it.toLocalDate(), score) }
        }
        val exercise = rows("exercise").mapNotNull { r ->
            val ms = r["duration"].dbl() ?: return@mapNotNull null
            if (ms <= 0) return@mapNotNull null
            Exercise(
                startLocal = localTime(r["start_time"], r["time_offset"]),
                typeCode = r["exercise_type"],
                durationMin = ms / 60000,
                distanceKm = r["distance"].dbl()?.div(1000),
                kcal = r["calorie"].dbl(),
                meanHr = r["mean_heart_rate"].dbl(),
            )
        }
        return RawData(
            tzSamples = tzSamples,
            heartRate = heartRate,
            stepsDaily = stepsDaily,
            hourlySteps = hourly,
            activeMin = dailyMax("activity", "active_time", 60000.0),
            floors = dailyMax("floors", "floor_count"),
            sleepSessions = sleep,
            deepSleep = deep,
            vitality = vitality,
            stress = stress,
            exercise = exercise,
            missingSources = missing,
        )
    }

    /** Spread each day's binned step trend (usually 144 ten-minute bins) over the 24 local hours. */
    private fun hourlySteps(trend: List<Map<String, String?>>, dir: File): Map<LocalDate, IntArray> {
        val base = File(dir, "jsons/com.samsung.shealth.step_daily_trend")
        val out = sortedMapOf<LocalDate, IntArray>()
        val byDay = trend.filter { it["binning_data"] != null }.groupBy { timestamp(it["day_time"])?.toLocalDate() }
        for ((day, rs) in byDay) {
            if (day == null) continue
            val name = Stats.argMax(rs.map { it["binning_data"] to it["count"].int()?.toDouble() }) ?: continue
            val f = File(File(base, name.take(1)), name)
            if (!f.isFile) continue
            val bins = try {
                Json.parseToJsonElement(f.readText()) as? JsonArray
            } catch (e: Exception) {
                null
            } ?: continue
            if (bins.isEmpty()) continue
            val perHour = IntArray(24)
            val minutes = 1440.0 / bins.size
            bins.forEachIndexed { i, b ->
                val c = (b as? JsonObject)?.get("count")?.jsonPrimitive?.let { it.intOrNull ?: it.doubleOrNull?.toInt() } ?: 0
                perHour[minOf(23, Math.floorDiv((i * minutes).toLong(), 60L).toInt())] += c
            }
            out[day] = perHour
        }
        return out
    }

    internal fun findExportDir(folder: File): File {
        val all = folder.walkTopDown().filter { it.isFile && it.name.startsWith("com.samsung.") && it.name.endsWith(".csv") }.toList()
        val hit = all.filter { it.name.startsWith("com.samsung.shealth.tracker.heart_rate.") }.minByOrNull { it.path }
            ?: all.minByOrNull { it.path }
            ?: throw IllegalArgumentException("no Samsung Health CSVs found in this export")
        return hit.parentFile
    }

    private fun findCsv(dir: File, key: String): File? {
        val prefix = "com.samsung.$key."
        return dir.listFiles().orEmpty().filter { it.name.startsWith(prefix) && it.name.endsWith(".csv") }
            .sortedBy { it.name }
            // guard against prefix matches like shealth.sleep vs shealth.sleep_combined
            .firstOrNull { it.name.substring(prefix.length).substringBefore('.').let { s -> s.isNotEmpty() && s.all(Char::isDigit) } }
    }

    /** Rows keyed by short column name ("com.samsung.health.sleep.start_time" -> "start_time"). Empty cells are null. */
    internal fun readCsv(file: File): List<Map<String, String?>> {
        val records = Csv.parse(file.readText())
        if (records.size < 2) return emptyList()
        val header = records[1].map { if (it.startsWith("com.samsung.")) it.substringAfterLast('.') else it }
        return records.drop(2).map { rec ->
            val m = HashMap<String, String?>(header.size)
            header.forEachIndexed { i, h -> if (h !in m) m[h] = rec.getOrNull(i)?.takeIf { it.isNotEmpty() } }
            m
        }
    }

    // ---- value parsing, with the forgiving semantics of DuckDB's try_cast

    private val TS = Regex("""^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,9}))?)?)?$""")

    internal fun timestamp(s: String?): LocalDateTime? {
        val m = TS.matchEntire(s?.trim() ?: return null) ?: return null
        val g = m.groupValues
        return try {
            LocalDateTime.of(
                g[1].toInt(), g[2].toInt(), g[3].toInt(),
                g[4].ifEmpty { "0" }.toInt(), g[5].ifEmpty { "0" }.toInt(), g[6].ifEmpty { "0" }.toInt(),
                g[7].ifEmpty { "0" }.padEnd(9, '0').toInt(),
            )
        } catch (e: java.time.DateTimeException) {
            null
        }
    }

    /** "UTC+0300" -> 180, "UTC-0430" -> -270. */
    internal fun tzMinutes(s: String?): Int? {
        if (s == null || !s.startsWith("UTC") || s.length < 8) return null
        val sign = if (s[3] == '-') -1 else 1
        val h = s.substring(4, 6).toIntOrNull() ?: return null
        val m = s.substring(6, 8).toIntOrNull() ?: return null
        return sign * (h * 60 + m)
    }

    internal fun localTime(ts: String?, offset: String?): LocalDateTime? =
        timestamp(ts)?.plusMinutes((tzMinutes(offset) ?: 0).toLong())

    private fun String?.dbl(): Double? = this?.trim()?.toDoubleOrNull()?.takeUnless { it.isNaN() }
    private fun String?.int(): Int? = this?.trim()?.toIntOrNull()
    private fun Double?.nonZero(): Double? = this?.takeIf { it != 0.0 }
}

/** Minimal RFC 4180 reader: quoted fields, doubled quotes, newlines inside quotes. */
internal object Csv {
    fun parse(text: String): List<List<String>> {
        val out = ArrayList<List<String>>()
        var row = ArrayList<String>()
        val field = StringBuilder()
        var quoted = false
        var i = 0
        while (i < text.length) {
            val c = text[i]
            if (quoted) {
                if (c == '"') {
                    if (i + 1 < text.length && text[i + 1] == '"') { field.append('"'); i++ } else quoted = false
                } else field.append(c)
            } else when (c) {
                '"' -> quoted = true
                ',' -> { row.add(field.toString()); field.setLength(0) }
                '\r' -> {}
                '\n' -> { row.add(field.toString()); field.setLength(0); out.add(row); row = ArrayList() }
                else -> field.append(c)
            }
            i++
        }
        if (field.isNotEmpty() || row.isNotEmpty()) { row.add(field.toString()); out.add(row) }
        return out
    }
}
