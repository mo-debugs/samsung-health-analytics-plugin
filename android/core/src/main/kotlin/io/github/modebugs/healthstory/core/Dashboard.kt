package io.github.modebugs.healthstory.core

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.double
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlinx.serialization.json.contentOrNull
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.temporal.ChronoUnit

/** Builds the dashboard payload and fills the shared HTML template (src/shealth/templates/dashboard.html). */
object Dashboard {
    /** The personal layer Claude writes; everything else is computed. */
    val STORY_KEYS = listOf("headline", "subtitle", "actions", "callouts", "travel_note", "trip_labels")
    private const val PLACEHOLDER = "/*__PAYLOAD__*/null"

    fun payload(an: Analytics, story: JsonObject? = null, today: LocalDate = LocalDate.now()): JsonObject {
        val cmp = an.comparePeriods()
        val hourly = an.hourlyProfile()
        val monthly = an.monthlyTrends(Metrics.DEFAULT + "workout_min")
        return buildJsonObject {
            put("generated_at", LocalDateTime.now().truncatedTo(ChronoUnit.MINUTES).toString())
            put("span", an.span())
            put("periods", JsonArray(an.periods.map { p -> buildJsonObject { put("name", p.name); put("start", p.start.toString()); put("end", p.end.toString()) } }))
            put("compare", cmp)
            put("monthly", monthly)
            put("hourly", hourly)
            put("weekday", an.weekdayProfile("steps")["by_period"]!!)
            put("sleep_timing", an.sleepTiming())
            put("trips", an.trips())
            put("calendar", an.calendar())
            put("signals", signals(cmp, hourly, monthly, today))
            story?.filterKeys { it in STORY_KEYS }?.forEach { (k, v) -> if (!isEmpty(v)) put(k, v) }
        }
    }

    private fun isEmpty(v: JsonElement) = when (v) {
        is JsonArray -> v.isEmpty()
        is JsonObject -> v.isEmpty()
        else -> v.jsonPrimitive.contentOrNull.isNullOrEmpty() || v.jsonPrimitive.contentOrNull == "false"
    }

    internal fun signals(cmp: JsonObject, hourly: JsonObject, monthly: JsonArray, today: LocalDate): JsonObject = buildJsonObject {
        val peak = buildJsonObject {
            hourly.forEach { (p, v) -> val h = v.jsonArray.map { it.jsonPrimitive.double }; put(p, h.indices.maxBy { h[it] }) }
        }
        fun share(range: IntRange) = buildJsonObject {
            hourly.forEach { (p, v) ->
                val h = v.jsonArray.map { it.jsonPrimitive.double }
                val total = h.sum().takeIf { it != 0.0 } ?: 1.0
                put(p, round(h.slice(range).sum() / total * 100, 1))
            }
        }
        put("peak_hour", peak)
        put("early_morning_share_pct", share(3..6))
        put("evening_share_pct", share(18..22))
        val ranked = cmp["metrics"]!!.jsonArray.map { it.jsonObject }
            .filter { it["effect_size_d"]!!.jsonPrimitive.doubleOrNull != null && it["better"]!!.jsonPrimitive.content != "neutral" }
            .sortedByDescending { kotlin.math.abs(it["effect_size_d"]!!.jsonPrimitive.double) }
        put("biggest_differences", JsonArray(ranked.take(4).map { m ->
            buildJsonObject { listOf("metric", "label", "delta_pct", "verdict").forEach { put(it, m[it]!!) } }
        }))

        // last complete month against the 3 months before it
        val thisMonth = today.toString().substring(0, 7)
        val full = monthly.map { it.jsonObject }.filter { it["month"]!!.jsonPrimitive.content < thisMonth }
        if (full.size >= 4) {
            val last = full.last()
            val prior = full.subList(full.size - 4, full.size - 1)
            put("last_month_vs_3m", buildJsonObject {
                put("month", last["month"]!!)
                put("metrics", buildJsonObject {
                    for (k in Metrics.DEFAULT) {
                        val lv = last[k]?.jsonPrimitive?.doubleOrNull ?: continue
                        val vals = prior.mapNotNull { it[k]?.jsonPrimitive?.doubleOrNull }
                        if (vals.isEmpty()) continue
                        val base = vals.average()
                        put(k, buildJsonObject {
                            put("last", lv); put("baseline_3m", round(base, 2))
                            put("pct", if (base != 0.0) round((lv - base) / base * 100, 1) else null)
                        })
                    }
                })
            })
        }
    }

    /** Fill the template. Keeps "</" inside JSON strings from closing the script tag. */
    fun render(template: String, payload: JsonObject): String {
        val blob = Json.encodeToString(JsonObject.serializer(), payload).replace("</", "<\\/")
        val names = payload["periods"]!!.jsonArray.take(2).map { it.jsonObject["name"]!!.jsonPrimitive.content }
        val title = if (names.size == 2) names.joinToString(" vs ") else "Health Trends"
        return template.replace("__TITLE__", escapeHtml(title)).replace(PLACEHOLDER, blob)
    }

    private fun escapeHtml(s: String) = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\"", "&quot;").replace("'", "&#x27;")
}
