package io.github.modebugs.healthstory

import android.os.Bundle
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.ComponentActivity

/** Health Connect opens this when the user asks why the app wants their data. */
class PrivacyActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val pad = (16 * resources.displayMetrics.density).toInt()
        setContentView(ScrollView(this).apply {
            addView(TextView(this@PrivacyActivity).apply {
                setPadding(pad, pad * 2, pad, pad)
                textSize = 16f
                text = """
                    Health Story reads your steps, distance, floors, heart rate, HRV, sleep and workouts to build a monthly report on this phone.

                    It only reads. It never writes to Health Connect.

                    Your data is stored in the app's private storage on this phone and is not uploaded anywhere. If you add a Claude API key in a later version, only monthly and daily averages are sent to Claude to write the story text, and the app shows you what will be sent first.

                    The app is open source, so anyone can check this.
                """.trimIndent()
            })
        })
    }
}
