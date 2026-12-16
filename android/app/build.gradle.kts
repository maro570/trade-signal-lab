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

val tslVersion = Properties().apply {
    rootProject.file("../backend/version.properties").inputStream().use { load(it) }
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
    kotlinOptions {
        jvmTarget = "17"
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
            all { test ->
                // Robolectric otherwise downloads its Android runtime from Maven in the
                // middle of the test run, and a runner that cannot reach Maven then fails a
                // green branch with an IOException instead of a test result. The jar comes
                // through Gradle like every other dependency and the tests read it locally.
                test.systemProperty("robolectric.offline", "true")
                test.systemProperty(
                    "robolectric.dependency.dir",
                    layout.buildDirectory.dir("robolectric-sdk").get().asFile.absolutePath,
                )
            }
        }
    }
}

// Staged into the directory the offline Robolectric run reads, at configuration time so the
// jar is already on disk before any test starts.
val robolectricSdk: Configuration by configurations.creating

dependencies {
    // One jar per Android level the tests run at: the screenshot tests pin SDK 34, and the
    // rest of the suite follows the module's targetSdk 35.
    robolectricSdk("org.robolectric:android-all-instrumented:14-robolectric-10818077-i7")
    robolectricSdk("org.robolectric:android-all-instrumented:15-robolectric-12650502-i7")
}

val stageRobolectricSdk by tasks.registering(Copy::class) {
    from(robolectricSdk)
    into(layout.buildDirectory.dir("robolectric-sdk"))
    doFirst {
        // Named in the log so a run that stages the wrong set is readable rather than guessed at.
        robolectricSdk.files.forEach { jar -> println("staging Robolectric runtime ${jar.name}") }
    }
}

tasks.withType<Test>().configureEach { dependsOn(stageRobolectricSdk) }
dependencies {
    implementation(platform("androidx.compose:compose-bom:2024.12.01"))
    implementation("androidx.activity:activity-compose:1.10.0")
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.7")
    implementation("androidx.lifecycle:lifecycle-process:2.8.7")
    implementation("androidx.work:work-runtime-ktx:2.10.1")
    implementation("androidx.security:security-crypto:1.1.0-alpha06")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    debugImplementation("androidx.compose.ui:ui-tooling")
    testImplementation("junit:junit:4.13.2")
    testImplementation("com.squareup.okhttp3:mockwebserver:4.12.0")
    testImplementation("org.robolectric:robolectric:4.14.1")
}
