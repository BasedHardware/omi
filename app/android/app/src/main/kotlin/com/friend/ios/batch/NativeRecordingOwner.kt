package com.friend.ios.batch

import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream

/**
 * Who was signed in when a native recording began. Stored beside the audio under its final name, so
 * the rename and a killed app keep it. The Dart intake (`legacy_recording_owners.dart`) gives the
 * recording to this account and to no other.
 */
internal object NativeRecordingOwner {
    fun stamp(audio: File) = File(audio.path + ".owner.json")

    /** Null when the recording names no owner. */
    fun read(audio: File): String? =
        runCatching { JSONObject(stamp(audio).readText()).getString("uid") }.getOrNull()?.ifEmpty { null }

    /** Durably names [uid] as the owner of [audio], unless it has one. With nobody signed in, or when
     *  the stamp cannot be written, the audio is still recorded and names no owner. */
    fun write(audio: File, uid: String?) {
        if (uid.isNullOrEmpty() || read(audio) != null) return
        val stamp = stamp(audio)
        runCatching {
            FileOutputStream(stamp).use {
                it.write(JSONObject().put("uid", uid).toString().toByteArray())
                it.fd.sync()
            }
        }.onFailure { stamp.delete() }
    }
}
