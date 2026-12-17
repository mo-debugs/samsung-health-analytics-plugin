package io.github.modebugs.healthstory.core

import java.math.BigDecimal
import java.math.RoundingMode
import kotlin.math.floor

/**
 * Aggregates with the same semantics as the DuckDB functions the Python engine uses:
 * nulls are skipped, an empty input gives null, stddev is the sample one.
 */
internal object Stats {
    fun mean(xs: Iterable<Double?>): Double? {
        var sum = 0.0
        var n = 0
        for (x in xs) if (x != null) { sum += x; n++ }
        return if (n == 0) null else sum / n
    }

    fun sum(xs: Iterable<Double?>): Double? {
        var sum = 0.0
        var any = false
        for (x in xs) if (x != null) { sum += x; any = true }
        return if (any) sum else null
    }

    fun count(xs: Iterable<Any?>): Int = xs.count { it != null }

    fun sdSamp(xs: Iterable<Double?>): Double? {
        val v = xs.filterNotNull()
        if (v.size < 2) return null
        val m = v.average()
        return kotlin.math.sqrt(v.sumOf { (it - m) * (it - m) } / (v.size - 1))
    }

    /** quantile_cont: linear interpolation between the closest ranks. */
    fun quantile(xs: Iterable<Double?>, q: Double): Double? {
        val v = xs.filterNotNull().sorted()
        if (v.isEmpty()) return null
        val pos = (v.size - 1) * q
        val lo = floor(pos).toInt()
        val hi = minOf(lo + 1, v.size - 1)
        return v[lo] + (v[hi] - v[lo]) * (pos - lo)
    }

    fun median(xs: Iterable<Double?>): Double? = quantile(xs, 0.5)

    /** Most frequent non-null value; ties go to the value seen first. */
    fun <T : Any> mode(xs: Iterable<T?>): T? {
        val counts = LinkedHashMap<T, Int>()
        for (x in xs) if (x != null) counts[x] = (counts[x] ?: 0) + 1
        return counts.maxByOrNull { it.value }?.key
    }

    /** arg_max(arg, value): the arg of the row with the largest value, skipping rows where either is null. */
    fun <T : Any> argMax(rows: Iterable<Pair<T?, Double?>>): T? {
        var best: T? = null
        var bestV = Double.NEGATIVE_INFINITY
        var found = false
        for ((a, v) in rows) {
            if (a == null || v == null) continue
            if (!found || v > bestV) { best = a; bestV = v; found = true }
        }
        return best
    }
}

/** Python's round(x, digits): exact decimal value of the double, ties to even. */
internal fun round(x: Double?, digits: Int): Double? {
    if (x == null || x.isNaN()) return null
    if (x.isInfinite()) return x
    return BigDecimal(x).setScale(digits, RoundingMode.HALF_EVEN).toDouble()
}

/** Python's round(x) to an int. */
internal fun roundInt(x: Double): Long = BigDecimal(x).setScale(0, RoundingMode.HALF_EVEN).toLong()

/** The Python engine rounds every float it returns to 2 decimals (analytics._clean). */
internal fun clean(x: Double?): Double? = round(x, 2)

/** Python truthiness of a number: null and 0 are false. */
internal fun truthy(x: Double?): Boolean = x != null && x != 0.0
