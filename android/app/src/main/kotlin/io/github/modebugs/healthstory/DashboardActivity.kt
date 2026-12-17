package io.github.modebugs.healthstory

import android.annotation.SuppressLint
import android.os.Bundle
import android.webkit.WebView
import androidx.activity.ComponentActivity

/** Shows the rendered dashboard: the same HTML report the Claude Code plugin publishes. */
class DashboardActivity : ComponentActivity() {
    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val web = WebView(this)
        web.settings.javaScriptEnabled = true // the report draws its charts with inline script
        web.settings.allowFileAccess = false
        val html = Store(this).dashboardFile.readText()
        web.loadDataWithBaseURL(null, html, "text/html", "utf-8", null)
        setContentView(web)
    }
}
