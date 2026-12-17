package io.github.modebugs.healthstory.core

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.jsonObject
import java.io.File
import java.time.LocalDate
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue
import kotlin.test.fail

/**
 * The Kotlin engine must give the same answers as the Python one on the same export.
 * Golden files come from `uv run python scripts/make_golden.py`.
 */
class GoldenTest {
    private val dir = File(javaClass.getResource("/golden/golden.json")!!.toURI()).parentFile
    private val golden = Json.parseToJsonElement(File(dir, "golden.json").readText()).jsonObject
    private val periods = listOf(
        Period("A", LocalDate.parse("2025-01-01"), LocalDate.parse("2025-01-31"), listOf("+01:00")),
        Period("B", LocalDate.parse("2025-03-01"), LocalDate.parse("2025-03-31")),
    )
    private val raw = SamsungExport.read(File(dir, "export"))
    private val an = Analytics(HealthModel.build(raw), periods)

    @Test fun overview() = check("overview", an.overview())
    @Test fun compareAllMetrics() = check("compare_all_metrics", an.comparePeriods(metrics = Metrics.ALL.keys.toList()))
    @Test fun compareAllDays() = check("compare_all_days", an.comparePeriods(homeOnly = false))
    @Test fun monthly() = check("monthly_all_metrics", an.monthlyTrends(Metrics.ALL.keys.toList()))
    @Test fun locations() = check("detect_locations", an.detectLocations(minDays = 1))
    @Test fun trips() = check("trips", an.trips(minDays = 1))

    @Test fun payload() {
        val p = Dashboard.payload(an).filterKeys { it != "generated_at" && it != "signals" }
        check("payload", JsonObject(p))
    }

    @Test fun missingSourcesReported() {
        assertTrue(raw.missingSources.isEmpty(), "every source is in the synthetic export: ${raw.missingSources}")
    }

    @Test fun renderEscapesScriptTags() {
        val html = Dashboard.render("<title>__TITLE__</title><script>const D = /*__PAYLOAD__*/null;</script>",
            Dashboard.payload(an, Json.parseToJsonElement("""{"headline":"</script> hi","nope":"x"}""").jsonObject))
        assertTrue("<title>A vs B</title>" in html)
        assertTrue("<\\/script> hi" in html)
        assertTrue("nope" !in html)
    }

    private fun check(key: String, actual: JsonElement) {
        val diffs = mutableListOf<String>()
        compare(golden.getValue(key), actual, key, diffs)
        if (diffs.isNotEmpty()) fail("${diffs.size} differences from Python:\n" + diffs.take(40).joinToString("\n"))
    }

    private fun compare(e: JsonElement, a: JsonElement, path: String, out: MutableList<String>) {
        when {
            e is JsonObject && a is JsonObject -> {
                (e.keys + a.keys).forEach { k ->
                    val ev = e[k]; val av = a[k]
                    when {
                        ev == null -> out += "$path.$k: extra in Kotlin = $av"
                        av == null -> out += "$path.$k: missing in Kotlin, Python = $ev"
                        else -> compare(ev, av, "$path.$k", out)
                    }
                }
            }
            e is JsonArray && a is JsonArray -> {
                if (e.size != a.size) out += "$path: Python has ${e.size} items, Kotlin ${a.size}"
                e.zip(a).forEachIndexed { i, (x, y) -> compare(x, y, "$path[$i]", out) }
            }
            e is JsonNull || a is JsonNull -> if (e != a) out += "$path: Python $e, Kotlin $a"
            e is JsonPrimitive && a is JsonPrimitive -> {
                val en = if (e.isString) null else e.doubleOrNull
                val anum = if (a.isString) null else a.doubleOrNull
                val same = when {
                    e.booleanOrNull != null || a.booleanOrNull != null -> e.booleanOrNull == a.booleanOrNull
                    en != null && anum != null -> kotlin.math.abs(en - anum) < 1e-9
                    else -> e.content == a.content && e.isString == a.isString
                }
                if (!same) out += "$path: Python $e, Kotlin $a"
            }
            else -> out += "$path: Python $e, Kotlin $a"
        }
    }

    @Test fun roundingMatchesPython() {
        assertEquals(2.67, round(2.675, 2)) // 2.675 is 2.67499999... in binary
        assertEquals(0.12, round(0.125, 2)) // an exact tie goes to even
        assertEquals(2L, roundInt(2.5))
    }
}
