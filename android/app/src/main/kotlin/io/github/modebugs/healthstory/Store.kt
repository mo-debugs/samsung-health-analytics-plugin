package io.github.modebugs.healthstory

import android.content.Context
import android.net.Uri
import io.github.modebugs.healthstory.core.Analytics
import io.github.modebugs.healthstory.core.Dashboard
import io.github.modebugs.healthstory.core.HealthModel
import io.github.modebugs.healthstory.core.Merge
import io.github.modebugs.healthstory.core.Period
import io.github.modebugs.healthstory.core.RawData
import io.github.modebugs.healthstory.core.SamsungExport
import java.io.File
import java.time.LocalDate

/**
 * Where the app keeps things. Everything stays in the app's private storage on the phone:
 * the unpacked Samsung export and the last rendered dashboard. Nothing is uploaded.
 */
class Store(private val context: Context) {
    private val exportRoot = File(context.filesDir, "samsung")
    val dashboardFile = File(context.filesDir, "dashboard.html")

    fun hasExport(): Boolean = File(exportRoot, "export").isDirectory

    /** Copy the zip the user picked, unpack it, and check that it reads. Returns the days it covers. */
    fun importZip(uri: Uri): String {
        val tmp = File(context.cacheDir, "import").apply { deleteRecursively(); mkdirs() }
        val raw = context.contentResolver.openInputStream(uri)!!.use { SamsungExport.readZip(it, tmp) }
        val last = Merge.lastDay(raw) ?: throw IllegalArgumentException("the export has no step or heart-rate data")
        exportRoot.deleteRecursively()
        exportRoot.mkdirs()
        File(tmp, "export").renameTo(File(exportRoot, "export"))
        tmp.deleteRecursively()
        val first = (raw.stepsDaily.keys + raw.heartRate.map { it.day }).min()
        return "$first to $last"
    }

    private fun readExport(): RawData? =
        if (hasExport()) SamsungExport.read(File(exportRoot, "export")) else null

    /**
     * Read every source, compare the last full month with the month before, and render the
     * dashboard. [live] is Health Connect's data, or null when it is not connected.
     */
    fun buildDashboard(live: RawData?, today: LocalDate = LocalDate.now()): Summary {
        val raw = Merge.merge(readExport(), live)
        val model = HealthModel.build(raw)
        require(model.days.isNotEmpty()) { "no data yet: connect Health Connect or import a Samsung export" }
        val periods = Period.lastTwoFullMonths(today)
        val an = Analytics(model, periods)
        val payload = Dashboard.payload(an, story = null, today = today)
        val template = context.assets.open("dashboard.html").bufferedReader().use { it.readText() }
        dashboardFile.writeText(Dashboard.render(template, payload))
        return Summary(periods[0].name, periods[1].name, model.firstDay!!, model.lastDay!!, raw.missingSources)
    }

    data class Summary(val previous: String, val latest: String, val firstDay: LocalDate, val lastDay: LocalDate, val missing: List<String>)
}
