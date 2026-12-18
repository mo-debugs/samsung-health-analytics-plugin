plugins {
    id("com.android.application") version "8.12.0"
    kotlin("android") version "2.1.21"
}

android {
    namespace = "io.github.modebugs.healthstory"
    compileSdk = 36

    defaultConfig {
        applicationId = "io.github.modebugs.healthstory"
        minSdk = 28 // Health Connect runs on Android 9 and later
        targetSdk = 35
        versionCode = 1
        versionName = "0.1.0"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }

    // The dashboard template is shared with the Python plugin, so both render the same report.
    sourceSets["main"].assets.srcDir("../../src/shealth/templates")
}

dependencies {
    implementation(project(":core"))
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.8.1")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")
    implementation("androidx.activity:activity-ktx:1.10.1")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.9.1")
    implementation("androidx.health.connect:connect-client:1.1.0")
    implementation("androidx.work:work-runtime-ktx:2.10.1")
}
