package io.github.modebugs.healthstory.core

import java.time.LocalDate

/**
 * Combines a Samsung export (complete, but only as recent as the day it was downloaded) with
 * Health Connect (automatic, but without sleep score, stress or energy score). The export wins up
 * to its last day; Health Connect fills the days after it.
 */
object Merge {
    fun lastDay(raw: RawData): LocalDate? =
        (raw.stepsDaily.keys + raw.heartRate.map { it.day } + raw.tzSamples.map { it.day }).maxOrNull()

    fun merge(export: RawData?, live: RawData?): RawData {
        if (export == null) return live ?: RawData()
        if (live == null) return export
        val cut = lastDay(export) ?: return live
        fun old(d: LocalDate?) = d != null && !d.isAfter(cut)
        fun new(d: LocalDate?) = d != null && d.isAfter(cut)
        fun <V> maps(a: Map<LocalDate, V>, b: Map<LocalDate, V>) = a.filterKeys(::old) + b.filterKeys(::new)
        return RawData(
            tzSamples = export.tzSamples.filter { old(it.day) } + live.tzSamples.filter { new(it.day) },
            heartRate = export.heartRate.filter { old(it.day) } + live.heartRate.filter { new(it.day) },
            stepsDaily = maps(export.stepsDaily, live.stepsDaily),
            hourlySteps = maps(export.hourlySteps, live.hourlySteps),
            activeMin = maps(export.activeMin, live.activeMin),
            floors = maps(export.floors, live.floors),
            // sleep belongs to the night before the day you wake up; split on the start day
            sleepSessions = export.sleepSessions.filter { old(it.startLocal.toLocalDate()) } + live.sleepSessions.filter { new(it.startLocal.toLocalDate()) },
            deepSleep = export.deepSleep.filter { old(it.day) } + live.deepSleep.filter { new(it.day) },
            vitality = maps(export.vitality, live.vitality),
            stress = export.stress.filter { old(it.day) } + live.stress.filter { new(it.day) },
            exercise = export.exercise.filter { old(it.day) } + live.exercise.filter { new(it.day) },
            missingSources = export.missingSources.intersect(live.missingSources.toSet()).toList(),
        )
    }
}
