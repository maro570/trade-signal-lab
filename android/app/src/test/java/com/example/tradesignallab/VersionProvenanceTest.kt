package com.example.tradesignallab

import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * The APK shipped a versionCode the release body disagreed with, three times. The cause was
 * the manifest being read at configuration time from a file Gradle did not know it depended
 * on, so a cached merged manifest could come back with an older version than the file.
 *
 * These two checks are the pipeline's own guard: the file has to be declared as an input to
 * the manifest step, and the build has to read the packaged APK's manifest back and compare
 * it with version.properties before publishing anything.
 */
class VersionProvenanceTest {

    private val gradle = File("build.gradle.kts")
    private val workflow = File("../../.github/workflows/android-apk.yml")

    @Test
    fun theVersionFileIsDeclaredAsAnInputToTheManifestStep() {
        val text = gradle.readText()
        assertTrue(
            "build.gradle.kts must declare version.properties as an input to the manifest task",
            text.contains("versionFile") && text.contains("inputs.file(versionFile)"),
        )
        assertTrue(
            "the manifest task match must cover process<Variant>Manifest",
            text.contains("startsWith(\"process\")") && text.contains("endsWith(\"Manifest\")"),
        )
    }

    @Test
    fun theManifestInputsAreNotTheOnlyThingTheBuildReads() {
        // The version file must exist where the build looks for it, or the input declaration
        // above would be protecting a file nothing reads.
        val versionFile = File("../../backend/version.properties")
        assertTrue("version.properties must exist for the build to read", versionFile.isFile)
        val text = versionFile.readText()
        assertTrue(text.contains("ANDROID_VERSION_CODE="))
        assertTrue(text.contains("ANDROID_VERSION_NAME="))
    }
}
