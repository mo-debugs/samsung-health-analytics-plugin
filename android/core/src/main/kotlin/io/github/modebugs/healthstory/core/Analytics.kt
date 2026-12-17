package io.github.modebugs.healthstory.core

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.time.LocalDate

/**
 * The analytics the dashboard, the video and Claude's tools read. Each function returns the same
 * JSON as its twin in src/shealth/analytics.py; android/core's golden test holds them to that.
 */
class Analytics(private val model: HealthModel, val periods: List<Period>) {

    /** A day with its period name and whether it counts as home (the `pd` CTE in Python). */
    private class PDay(val d: Day, val period: String?, val home: Boolean, val away: Boolean)

    private val awayByDay = model.dayHome.associate { it.day to it.away }

    private fun pd(periods: List<Period> = this.periods): List<PDay> = model.days.map { d ->
        val away = awayByDay[d.day] ?: false
        val p = periods.firstOrNull { d.day in it }
        val home = when {
            p == null -> !away
            p.offsetsMin.isNotEmpty() -> d.tzOffsetMin?.let { it in p.offsetsMin } ?: true
            else -> !away
        }
        PDay(d, p?.name, home, away)
    }

    // ------------------------------------------------------------ overview

    fun span(): JsonObject = buildJsonObject {
        val days = model.days
        put("first_day", model.firstDay?.toString())
        put("last_day", model.lastDay?.toString())
        put("days", days.size)
        put("days_with_steps", days.count { it.steps != null })
        put("nights_with_sleep", days.count { it.sleepH != null })
        put("workouts", if (days.isEmpty()) null else days.sumOf { it.workouts })
    }

    fun overview(): JsonObject = buildJsonObject {
        put("span", span())
        put("days_with_data_per_metric", buildJsonObject {
            Metrics.ALL.keys.forEach { k -> put(k, model.days.count { it.metric(k) != null }) }
        })
        put("metrics", buildJsonObject {
            Metrics.ALL.values.forEach { m -> put(m.key, buildJsonObject { put("label", m.label); put("unit", m.unit); put("better", m.better) }) }
        })
        put("periods", JsonArray(periods.map { p ->
            buildJsonObject {
                put("name", p.name); put("start", p.start.toString()); put("end", p.end.toString())
                put("tz_offsets", JsonArray(p.tzOffsets.map(::JsonPrimitive)))
            }
        }))
    }

    // ------------------------------------------------------------ trends

    fun monthlyTrends(metrics: List<String>? = null, start: LocalDate? = null, end: LocalDate? = null, homeOnly: Boolean = false): JsonArray {
        val keys = Metrics.keys(metrics)
        val rows = pd().filter { (start == null || !it.d.day.isBefore(start)) && (end == null || !it.d.day.isAfter(end)) && (!homeOnly || it.home) }
            .groupBy { it.d.day.toString().substring(0, 7) }.toSortedMap()
        var prev: Map<String, Double?>? = null
        return buildJsonArray {
            for ((month, ds) in rows) {
                val vals = keys.associateWith { k -> clean(Stats.mean(ds.map { it.d.metric(k) })) }
                add(buildJsonObject {
                    put("month", month)
                    put("period", Stats.mode(ds.map { it.period }))
                    put("days", ds.size)
                    put("travel_days", ds.count { !it.home })
                    vals.forEach { (k, v) -> put(k, v) }
                    val p = prev
                    put("mom_pct", buildJsonObject {
                        keys.forEach { k ->
                            val cur = vals[k]
                            val before = p?.get(k)
                            put(k, if (p != null && cur != null && truthy(before)) round((cur - before!!) / before * 100, 1) else null)
                        }
                    })
                })
                prev = vals
            }
        }
    }

    // ------------------------------------------------------------ periods

    fun comparePeriods(periodA: String? = null, periodB: String? = null, metrics: List<String>? = null, homeOnly: Boolean = true, periods: List<Period> = this.periods): JsonObject {
        val names = periods.map { it.name }
        require(names.size >= 2) { "need two periods to compare" }
        val a = periodA ?: names[0]
        val b = periodB ?: names[1]
        listOf(a, b).forEach { require(it in names) { "unknown period '$it'; known: $names" } }
        val keys = Metrics.keys(metrics)
        val rows = pd(periods)
        fun statsOf(name: String, k: String): Map<String, Double?> {
            val v = rows.filter { it.period == name && (!homeOnly || it.home) }.map { it.d.metric(k) }
            return linkedMapOf(
                "mean" to clean(Stats.mean(v)), "median" to clean(Stats.median(v)),
                "sd" to clean(Stats.sdSamp(v)), "n" to Stats.count(v).toDouble(),
            )
        }
        val out = keys.map { k ->
            val m = Metrics.ALL.getValue(k)
            val sa = statsOf(a, k)
            val sb = statsOf(b, k)
            val ma = sa["mean"]
            val mb = sb["mean"]
            val delta = if (ma != null && mb != null) mb - ma else null
            val pooled = if (truthy(sa["sd"]) && truthy(sb["sd"])) kotlin.math.sqrt((sa["sd"]!! * sa["sd"]!! + sb["sd"]!! * sb["sd"]!!) / 2) else null
            val d = if (delta != null && truthy(pooled)) round(delta / pooled!!, 2) else null
            var verdict: String? = null
            if (d != null && m.better != "neutral") {
                val ad = kotlin.math.abs(d)
                val size = when { ad >= 0.8 -> "large"; ad >= 0.5 -> "medium"; ad >= 0.2 -> "small"; else -> "negligible" }
                val good = (delta!! > 0) == (m.better == "higher")
                verdict = if (size != "negligible") "$size ${if (good) "improvement" else "decline"}" else "no real difference"
            }
            buildJsonObject {
                put("metric", k); put("label", m.label); put("unit", m.unit); put("better", m.better)
                put(a, statsJson(sa)); put(b, statsJson(sb))
                put("delta", clean(delta))
                put("delta_pct", if (delta != null && truthy(ma)) round(delta / ma!! * 100, 1) else null)
                put("effect_size_d", d)
                put("verdict", verdict)
                if (k == "bedtime_h" || k == "wake_h") put("clock", buildJsonObject { put(a, fmtClock(ma)); put(b, fmtClock(mb)) })
            }
        }
        val days = listOf(a, b).distinct().mapNotNull { name ->
            val ds = rows.filter { it.period == name }
            if (ds.isEmpty()) null else buildJsonObject {
                put("period", name); put("home_days", ds.count { it.home }); put("travel_days", ds.count { !it.home })
            }
        }
        return buildJsonObject {
            put("a", a); put("b", b); put("home_only", homeOnly)
            put("days", JsonArray(days))
            put("metrics", JsonArray(out))
            put("note", "effect_size_d is Cohen's d (0.2 small, 0.5 medium, 0.8 large). Positive delta means B is higher than A.")
        }
    }

    private fun statsJson(s: Map<String, Double?>) = buildJsonObject {
        put("mean", s["mean"]); put("median", s["median"]); put("sd", s["sd"]); put("n", s["n"]!!.toInt())
    }

    /** Average steps per hour of day, per period. Shows *when* you move. */
    fun hourlyProfile(period: String? = null, homeOnly: Boolean = true): JsonObject {
        val rows = pd().filter { it.period != null && (!homeOnly || it.home) && (period == null || it.period == period) && model.hourlySteps.containsKey(it.d.day) }
        return buildJsonObject {
            rows.groupBy { it.period!! }.toSortedMap().forEach { (p, ds) ->
                val hours = (0 until 24).map { h ->
                    val avg = clean(ds.map { model.hourlySteps.getValue(it.d.day)[h].toDouble() }.average())
                    roundInt(avg ?: 0.0)
                }
                put(p, JsonArray(hours.map(::JsonPrimitive)))
            }
        }
    }

    fun weekdayProfile(metric: String = "steps", homeOnly: Boolean = true): JsonObject {
        Metrics.keys(listOf(metric))
        val rows = pd().filter { it.period != null && (!homeOnly || it.home) }
        return buildJsonObject {
            put("metric", metric)
            put("days", JsonArray(WEEKDAYS.map(::JsonPrimitive)))
            put("by_period", buildJsonObject {
                rows.groupBy { it.period!! }.toSortedMap().forEach { (p, ds) ->
                    val byDow = ds.groupBy { it.d.day.dayOfWeek.value }
                    put(p, JsonArray((1..7).map { dow -> num(byDow[dow]?.let { g -> clean(Stats.mean(g.map { it.d.metric(metric) })) }) }))
                }
            })
        }
    }

    /** Contiguous runs of the same UTC offset: a timeline of where you were. */
    fun detectLocations(minDays: Int = 3): JsonArray {
        val runs = model.dayTz.groupBy { it.tzOffsetMin }.flatMap { (off, ds) ->
            ds.sortedBy { it.day }.withIndex().groupBy { (i, r) -> r.day.minusDays(i.toLong() + 1) }.values.map { g -> Triple(off, g.first().value.day, g.last().value.day) to g.size }
        }.filter { it.second >= minDays }.sortedBy { it.first.second }
        return JsonArray(runs.map { (r, n) ->
            buildJsonObject {
                put("tz_offset_min", r.first); put("start", r.second.toString()); put("end", r.third.toString()); put("days", n)
                put("utc_offset", fmtOffset(r.first))
            }
        })
    }

    /**
     * Trips found from timezone changes, each compared to the 30 home days before it, plus the
     * overall travel effect (all away days against all home days).
     */
    fun trips(minDays: Int = 2): JsonObject {
        val dayByDate = model.days.associateBy { it.day }
        val away = model.dayHome.filter { it.away }.sortedBy { it.day }
        val groups = mutableListOf<MutableList<DayHome>>()
        var prev: DayHome? = null
        for (h in away) {
            val p = prev
            if (p == null || HealthModel.daysBetween(p.day, h.day) > 2 || p.tzOffsetMin != h.tzOffsetMin) groups += mutableListOf(h) else groups.last() += h
            prev = h
        }
        fun avgs(days: List<Day>) = buildJsonObject {
            TRAVEL_METRICS.forEach { k -> put(k, clean(Stats.mean(days.map { it.metric(k) }))) }
        }
        val found = groups.filter { it.size >= minDays }.map { g ->
            val start = g.first().day
            val end = g.last().day
            buildJsonObject {
                put("tz_offset_min", g.first().tzOffsetMin)
                put("start", start.toString()); put("end", end.toString()); put("days", g.size)
                put("utc_offset", fmtOffset(g.first().tzOffsetMin))
                put("during", avgs(model.days.filter { it.day in start..end }))
                put("home_before", avgs(model.dayHome.filter { !it.away && it.day in start.minusDays(30)..start.minusDays(1) }.mapNotNull { dayByDate[it.day] }))
            }
        }
        val joined = model.dayHome.mapNotNull { h -> dayByDate[h.day]?.let { it to h.away } }
        return buildJsonObject {
            put("trips", JsonArray(found))
            put("travel_effect", buildJsonObject {
                TRAVEL_METRICS.forEach { k ->
                    val home = Stats.mean(joined.filter { !it.second }.map { it.first.metric(k) })
                    val aw = Stats.mean(joined.filter { it.second }.map { it.first.metric(k) })
                    put(k, buildJsonObject {
                        put("label", Metrics.ALL.getValue(k).label); put("home", clean(home)); put("away", clean(aw))
                        put("delta_pct", if (truthy(home) && aw != null) round((aw - home!!) / home * 100, 1) else null)
                    })
                }
            })
            put("away_days", model.dayHome.count { it.away })
            put("days", model.dayHome.size)
            put("note", "Away = the day's timezone covers under 35% of the surrounding 90 days. Trips longer than about a month read as a move.")
        }
    }

    fun sleepTiming(homeOnly: Boolean = true): JsonObject {
        val rows = pd().filter { it.period != null && (!homeOnly || it.home) }
        return buildJsonObject {
            rows.groupBy { it.period!! }.toSortedMap().forEach { (p, ds) ->
                val bed = clean(Stats.mean(ds.map { it.d.bedtimeH }))
                val wake = clean(Stats.mean(ds.map { it.d.wakeH }))
                val bedSd = clean(Stats.sdSamp(ds.map { it.d.bedtimeH }))
                put(p, buildJsonObject {
                    put("bed", bed); put("wake", wake); put("bed_sd", bedSd)
                    put("sleep_h", clean(Stats.mean(ds.map { it.d.sleepH })))
                    put("nights", ds.count { it.d.bedtimeH != null })
                    put("segments", clean(Stats.mean(ds.map { it.d.sleepSegments?.toDouble() })))
                    put("pct_split_nights", clean(ds.map { if ((it.d.sleepSegments ?: 0) > 1) 100.0 else 0.0 }.average()))
                    put("nap_min", clean(Stats.mean(ds.filter { it.d.sleepH != null }.map { it.d.napMin })))
                    put("bedtime", fmtClock(bed)); put("wake_time", fmtClock(wake))
                    put("bedtime_consistency_min", if (truthy(bedSd)) roundInt(bedSd!! * 60) else null)
                })
            }
        }
    }

    /** One row per day for the dashboard's calendar strip. */
    fun calendar(): JsonObject {
        val rows = pd()
        return buildJsonObject {
            put("day", JsonArray(rows.map { JsonPrimitive(it.d.day.toString()) }))
            put("steps", JsonArray(rows.map { num(it.d.steps?.toDouble()) }))
            put("sleep_h", JsonArray(rows.map { num(clean(it.d.sleepH)) }))
            put("sleep_score", JsonArray(rows.map { num(clean(it.d.sleepScore)) }))
            put("sleeping_hrv", JsonArray(rows.map { num(clean(it.d.sleepingHrv)) }))
            put("period", JsonArray(rows.map { it.period?.let(::JsonPrimitive) ?: JsonNull }))
            put("home", JsonArray(rows.map { JsonPrimitive(it.home) }))
            put("tz_offset_min", JsonArray(rows.map { it.d.tzOffsetMin?.let(::JsonPrimitive) ?: JsonNull }))
        }
    }

    fun workouts(start: LocalDate? = null, end: LocalDate? = null): JsonArray {
        val periodOf = pd().associate { it.d.day to it.period }
        val rows = model.exercise.filter { e -> e.day != null && (start == null || !e.day!!.isBefore(start)) && (end == null || !e.day!!.isAfter(end)) }
            .groupBy { e -> Triple(e.day.toString().substring(0, 7), periodOf[e.day], Exercise.LABELS[e.typeCode] ?: "Workout ${e.typeCode}") }
        return JsonArray(rows.entries.sortedWith(compareBy<Map.Entry<Triple<String, String?, String>, List<Exercise>>> { it.key.first }.thenByDescending { it.value.size }).map { (k, es) ->
            buildJsonObject {
                put("month", k.first); put("period", k.second); put("type", k.third); put("sessions", es.size)
                put("minutes", clean(es.sumOf { it.durationMin })); put("km", clean(Stats.sum(es.map { it.distanceKm })))
                put("avg_hr", clean(Stats.mean(es.map { it.meanHr })))
            }
        })
    }

    companion object {
        val WEEKDAYS = listOf("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
        val TRAVEL_METRICS = listOf("steps", "sleep_h", "sleep_score", "sleeping_hrv", "sleeping_hr")

        fun fmtClock(h: Double?): String? {
            if (h == null) return null
            val x = ((h % 24) + 24) % 24
            val hh = x.toInt()
            val mm = (roundInt((x % 1) * 60) % 60).toInt()
            return "%02d:%02d".format(hh, mm)
        }

        fun fmtOffset(m: Int): String = "%s%02d:%02d".format(if (m >= 0) "+" else "-", kotlin.math.abs(m) / 60, kotlin.math.abs(m) % 60)

        internal fun num(x: Double?): JsonElement = if (x == null) JsonNull else JsonPrimitive(x)
    }
}
