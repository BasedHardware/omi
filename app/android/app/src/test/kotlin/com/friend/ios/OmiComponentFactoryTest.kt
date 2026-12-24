package com.friend.ios

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

class OmiComponentFactoryTest {
    @get:Rule val tmp = TemporaryFolder()
    private val abis = arrayOf("arm64-v8a", "armeabi-v7a")

    private fun apk(vararg entries: String): String {
        val file = tmp.newFile()
        ZipOutputStream(file.outputStream()).use { zip ->
            entries.forEach {
                zip.putNextEntry(ZipEntry(it))
                zip.closeEntry()
            }
        }
        return file.path
    }

    @Test fun missingOrWrongArchitectureSplit() {
        val base = apk("AndroidManifest.xml")
        assertTrue(missingFlutterLibrary(listOf(base), abis))
        assertTrue(missingFlutterLibrary(listOf(base, apk("lib/x86_64/libflutter.so")), abis))
        assertTrue(missingFlutterLibrary(listOf(base, apk("lib/arm64-v8a/libapp.so")), abis))
    }

    @Test fun intercomWaitsForTheNativeSplitEvenWhenConfigured() {
        val base = apk("AndroidManifest.xml")
        val missing = missingFlutterLibrary(listOf(base), abis)
        assertFalse(shouldInitializeIntercom("id", "key", missing))

        val arm = apk("lib/arm64-v8a/libflutter.so", "lib/arm64-v8a/libdatastore_shared_counter.so")
        val repaired = missingFlutterLibrary(listOf(base, arm), abis)
        assertTrue(shouldInitializeIntercom("id", "key", repaired))
        assertFalse(shouldInitializeIntercom("", "key", repaired))
        assertFalse(shouldInitializeIntercom("id", "", repaired))
    }

    @Test fun splitAndUniversalApksKeepTheNormalLoader() {
        val flutter = apk("lib/arm64-v8a/libflutter.so")
        assertFalse(missingFlutterLibrary(listOf(apk(), apk(), flutter), abis))
        assertFalse(missingFlutterLibrary(listOf(flutter), abis))
        assertFalse(missingFlutterLibrary(listOf(apk("lib/armeabi-v7a/libflutter.so")), abis))
    }

    @Test fun unknownInventoryKeepsTheNormalLoader() {
        assertFalse(missingFlutterLibrary(emptyList(), abis))
        assertFalse(missingFlutterLibrary(listOf(apk()), emptyArray()))
        assertFalse(missingFlutterLibrary(listOf(tmp.newFile().path), abis))
    }
}
