import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

val publicEdgeUrl = providers.gradleProperty("TSL_PUBLIC_EDGE_URL").orElse("").get().trim()
require(publicEdgeUrl.isEmpty() || publicEdgeUrl.startsWith("https://", ignoreCase = true)) {
    "TSL_PUBLIC_EDGE_URL must be HTTPS when configured"
}
val publicEdgeBuildConfig = publicEdgeUrl.replace("\\", "\\\\").replace("\"", "\\\"")

val versionFile = rootProject.file("../backend/version.properties")
val tslVersion = Properties().apply {
    versionFile.inputStream().use { load(it) }
}
// The version is read at configuration time, which Gradle does not track by itself: the
// merged manifest does not know it depends on this file, so a cached one could be served
// back with an older versionCode than the file. Declaring the file as an input is what
// makes the cache key move with the version.
tasks.configureEach {
    if (name.startsWith("process") && name.endsWith("Manifest")) {
        inputs.file(versionFile).withPathSensitivity(PathSensitivity.NONE)
    }
}
android {
    namespace = "com.example.tradesignallab"
    compileSdk = 35
    defaultConfig {
        applicationId = "com.example.tradesignallab"
        minSdk = 26
        targetSdk = 35
        versionCode = tslVersion.getProperty("ANDROID_VERSION_CODE").toInt()
        versionName = tslVersion.getProperty("ANDROID_VERSION_NAME")
        buildConfigField("String", "TSL_PUBLIC_EDGE_URL", "\"$publicEdgeBuildConfig\"")
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
    signingConfigs {
        if (System.getenv("ANDROID_KEYSTORE_PATH") != null) {
            create("release") {
                storeFile = file(System.getenv("ANDROID_KEYSTORE_PATH"))
                storePassword = System.getenv("ANDROID_KEYSTORE_PASSWORD")
                keyAlias = System.getenv("ANDROID_KEY_ALIAS")
                keyPassword = System.getenv("ANDROID_KEY_PASSWORD")
            }
        }
    }
    buildTypes {
        getByName("release") {
            isMinifyEnabled = false
            if (System.getenv("ANDROID_KEYSTORE_PATH") != null) signingConfig = signingConfigs.getByName("release")
        }
    }
    testOptions {
        unitTests {
            // The screenshot tests render real Compose layouts through Robolectric, which
            // needs the packaged resources and native graphics available to a unit test.
            isIncludeAndroidResources = true
        }
    }
}

kotlin {
    compilerOptions {
        // Kotlin 2.5 rejects the old kotlinOptions { jvmTarget = "17" } string form.
        jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
    }
}

dependencies {
    implementation(platform("androidx.compose:compose-bom:2024.12.01"))
    implementation("androidx.activity:activity-compose:1.10.0")
    implementation("androidx.core:core-ktx:1.20.0")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.7")
    implementation("androidx.lifecycle:lifecycle-process:2.8.7")
    implementation("androidx.work:work-runtime-ktx:2.12.0")
    implementation("androidx.security:security-crypto:1.1.0")
    implementation("com.squareup.okhttp3:okhttp:4.12.1")
    debugImplementation("androidx.compose.ui:ui-tooling")
    testImplementation("junit:junit:4.13.2")
    testImplementation("com.squareup.okhttp3:mockwebserver:4.12.1")
    testImplementation("org.robolectric:robolectric:4.18.1")
}
