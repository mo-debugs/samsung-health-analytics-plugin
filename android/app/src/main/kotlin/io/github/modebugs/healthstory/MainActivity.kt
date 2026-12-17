package io.github.modebugs.healthstory

import android.Manifest
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.activity.result.contract.ActivityResultContracts
import androidx.health.connect.client.PermissionController
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** One screen: connect the data sources, build the dashboard, open it. */
class MainActivity : ComponentActivity() {
    private lateinit var status: TextView
    private lateinit var store: Store
    private lateinit var hc: HealthConnectSource

    private val askHealthConnect = registerForActivityResult(PermissionController.createRequestPermissionResultContract()) { granted ->
        say(if (granted.containsAll(HealthConnectSource.PERMISSIONS)) "Health Connect is connected." else "Health Connect was not fully allowed. You can still import a Samsung export.")
    }

    private val pickZip = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri == null) return@registerForActivityResult
        say("Importing the export. A few years of data can take a minute...")
        lifecycleScope.launch {
            val msg = runCatching { withContext(Dispatchers.IO) { store.importZip(uri) } }
                .fold({ "Imported your Samsung export: $it." }, { "Could not import that file: ${it.message}" })
            say(msg)
        }
    }

    private val askNotifications = registerForActivityResult(ActivityResultContracts.RequestPermission()) {}

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        store = Store(this)
        hc = HealthConnectSource(this)

        val pad = (16 * resources.displayMetrics.density).toInt()
        val col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(pad, pad * 2, pad, pad) }
        fun button(text: String, onClick: () -> Unit) = Button(this).apply {
            this.text = text
            setOnClickListener { onClick() }
            col.addView(this, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = pad / 2 })
        }
        col.addView(TextView(this).apply {
            text = "Your health data stays on this phone. Connect Health Connect for automatic monthly updates, " +
                "and import a Samsung Health export for sleep score, stress and energy score."
            textSize = 16f
        })
        button("Connect Health Connect") { connectHealthConnect() }
        button("Import Samsung Health export (.zip)") { pickZip.launch(arrayOf("application/zip", "application/octet-stream")) }
        button("Build my dashboard") { build() }
        button("Open dashboard") { openDashboard() }
        button("How to export from Samsung Health") {
            say("In Samsung Health: Settings > Download personal data > Download. Then pick the zip here with Import.")
        }
        status = TextView(this).apply { textSize = 15f; setPadding(0, pad, 0, 0) }
        col.addView(status)
        setContentView(ScrollView(this).apply { addView(col) })

        if (Build.VERSION.SDK_INT >= 33) askNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)
        MonthlyRecapWorker.schedule(this)
        say(if (store.dashboardFile.exists()) "Your last dashboard is ready to open." else "Start by connecting a data source.")
    }

    private fun connectHealthConnect() {
        if (!hc.isAvailable()) {
            say("Health Connect is not available on this phone. Install or update it from the Play Store, or import a Samsung export instead.")
            return
        }
        askHealthConnect.launch(HealthConnectSource.PERMISSIONS + HealthConnectSource.BACKGROUND)
    }

    private fun build() {
        say("Reading your data and building the dashboard...")
        lifecycleScope.launch {
            val result = runCatching {
                withContext(Dispatchers.IO) {
                    val live = if (hc.isAvailable() && hc.hasAllPermissions()) hc.read() else null
                    store.buildDashboard(live)
                }
            }
            result.onSuccess { s ->
                say("Built ${s.previous} vs ${s.latest}, from data covering ${s.firstDay} to ${s.lastDay}.")
                openDashboard()
            }.onFailure { say("Could not build the dashboard: ${it.message}") }
        }
    }

    private fun openDashboard() {
        if (!store.dashboardFile.exists()) { say("Build the dashboard first."); return }
        startActivity(Intent(this, DashboardActivity::class.java))
    }

    private fun say(s: String) { status.text = s }
}
