package io.github.modebugs.healthstory.core

import java.time.LocalDate
import kotlin.test.Test
import kotlin.test.assertEquals

class MergeTest {
    private val d1 = LocalDate.parse("2025-01-01")
    private val d2 = LocalDate.parse("2025-01-02")
    private val d3 = LocalDate.parse("2025-01-03")

    @Test fun exportWinsUpToItsLastDayAndHealthConnectFillsTheRest() {
        val export = RawData(stepsDaily = mapOf(d1 to StepsDay(100, null, null), d2 to StepsDay(200, null, null)), stress = listOf(DayValue(d2, 30.0)))
        val live = RawData(stepsDaily = mapOf(d2 to StepsDay(999, null, null), d3 to StepsDay(300, null, null)))
        val m = Merge.merge(export, live)
        assertEquals(listOf(100, 200, 300), listOf(d1, d2, d3).map { m.stepsDaily[it]!!.steps })
        assertEquals(listOf(DayValue(d2, 30.0)), m.stress)
    }

    @Test fun eitherSourceAlone() {
        val r = RawData(stepsDaily = mapOf(d1 to StepsDay(1, null, null)))
        assertEquals(r, Merge.merge(r, null))
        assertEquals(r, Merge.merge(null, r))
    }

    @Test fun defaultPeriodsAreTheLastTwoFullMonths() {
        val p = Period.lastTwoFullMonths(LocalDate.parse("2026-12-17"), java.util.Locale.ENGLISH)
        assertEquals(listOf("October", "November"), p.map { it.name })
        assertEquals(LocalDate.parse("2026-11-30"), p[1].end)
        val jan = Period.lastTwoFullMonths(LocalDate.parse("2027-01-05"), java.util.Locale.ENGLISH)
        assertEquals(listOf("November 2026", "December 2026"), jan.map { it.name })
    }
}
