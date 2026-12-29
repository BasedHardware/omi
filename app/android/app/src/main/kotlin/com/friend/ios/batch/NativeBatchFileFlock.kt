/*
 * Owns cross-engine batch journal locking on Android via JNI flock(2).
 * Enforces open-file-description mutual exclusion with Dart FFI and fails closed
 * on Android if the native library cannot load or flock fails (never fcntl).
 */
package com.friend.ios.batch

import java.io.Closeable
import java.io.File
import java.io.IOException
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Semaphore
import java.util.concurrent.atomic.AtomicBoolean

internal object NativeBatchFileFlock {
    private val hostLocks = ConcurrentHashMap<String, Semaphore>()

    private val isAndroidRuntime: Boolean by lazy {
        val vmName = System.getProperty("java.vm.name").orEmpty()
        if (vmName.contains("Dalvik", ignoreCase = true)) {
            true
        } else {
            val fingerprint = try {
                android.os.Build.FINGERPRINT
            } catch (_: Throwable) {
                null
            }
            fingerprint != null && !fingerprint.equals("robolectric", ignoreCase = true)
        }
    }

    @Volatile
    private var nativeLoaded = false

    @Synchronized
    private fun ensureNativeLoaded() {
        if (nativeLoaded) return
        try {
            System.loadLibrary("omifileflock")
            nativeLoaded = true
        } catch (error: Throwable) {
            throw IOException("Failed to load omifileflock native library", error)
        }
    }

    @JvmStatic
    private external fun nativeLock(path: String, blocking: Boolean): Int

    @JvmStatic
    private external fun nativeUnlockAndClose(fd: Int)

    fun lock(file: File): Closeable {
        file.parentFile?.mkdirs()
        if (isAndroidRuntime) {
            ensureNativeLoaded()
            val fd = try {
                nativeLock(file.absolutePath, true)
            } catch (error: Throwable) {
                throw IOException("Native flock(LOCK_EX) failed for ${file.path}", error)
            }
            if (fd < 0) {
                throw IOException("Native flock(LOCK_EX) failed for ${file.path}")
            }
            return NativeHandle(fd)
        }
        ensureHostFile(file)
        val sem = hostSemaphore(file)
        try {
            sem.acquire()
        } catch (error: InterruptedException) {
            Thread.currentThread().interrupt()
            throw IOException("Interrupted waiting for host batch file lock ${file.path}", error)
        }
        return HostHandle(sem)
    }

    fun tryLock(file: File): Closeable? {
        file.parentFile?.mkdirs()
        if (isAndroidRuntime) {
            try {
                ensureNativeLoaded()
                val fd = nativeLock(file.absolutePath, false)
                if (fd < 0) return null
                return NativeHandle(fd)
            } catch (_: Throwable) {
                // Fail closed on Android; never silently degrade to process-scoped fcntl.
                return null
            }
        }
        try {
            ensureHostFile(file)
        } catch (_: IOException) {
            return null
        }
        val sem = hostSemaphore(file)
        if (!sem.tryAcquire()) return null
        return HostHandle(sem)
    }

    private fun ensureHostFile(file: File) {
        if (!file.exists()) {
            file.createNewFile()
        }
    }

    private fun hostSemaphore(file: File): Semaphore {
        val key = try {
            file.canonicalPath
        } catch (_: IOException) {
            file.absolutePath
        }
        return hostLocks.computeIfAbsent(key) { Semaphore(1) }
    }

    private class NativeHandle(private val fd: Int) : Closeable {
        private val closed = AtomicBoolean(false)

        override fun close() {
            if (closed.compareAndSet(false, true)) {
                nativeUnlockAndClose(fd)
            }
        }
    }

    private class HostHandle(private val semaphore: Semaphore) : Closeable {
        private val closed = AtomicBoolean(false)

        override fun close() {
            if (closed.compareAndSet(false, true)) {
                semaphore.release()
            }
        }
    }
}
