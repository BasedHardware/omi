# flutter_sound_core (patched)

Android engine of `flutter_sound` 9.30.0, copied from
[canardoux/flutter_sound_core](https://github.com/canardoux/flutter_sound_core) tag `9.30.0`
(`android/src/main`, MPL-2.0, see `LICENSE`). `../build.gradle` substitutes this project for
`com.github.canardoux:flutter_sound_core` from JitPack.

In `FlautoRecorderEngine.java`, each start creates a
`Reader` that reads AudioRecord with blocking reads on a `FlautoRecorderEngine` thread, at most
100 ms per read into one reused buffer, and posts only the audio bytes to the main looper.
Upstream reads on the main looper and re-posts its read loop once per buffer, which kept the main
thread busy and caused ANRs. Stop clears the Reader's flag, stops the AudioRecord, interrupts and
joins the thread for up to 1 s, and drops this engine's undelivered posts; a delivery that runs
after stop is skipped. The Reader releases the AudioRecord and closes the output file when it
exits, so nothing is torn down under a live read even if the wait times out. A read error ends
recording. Codec, sample rate and the byte format of the stream are unchanged.
`app/src/test/kotlin/com/friend/ios/audio/FlautoRecorderEngineTest.kt` covers these paths.

In `FlautoPlayerMedia.java`, stop detaches listeners and stops and resets playback on the
calling thread. Only the detached MediaPlayer goes to a serial worker for release. This keeps
a wait for AudioFlinger in releaseAudioSessionId off the main looper. If both stop and reset
fail, release stays synchronous to avoid reporting a stop while the recording can still play.
`app/src/test/java/xyz/canardoux/TauEngine/FlautoPlayerMediaTest.java` covers delayed
release, replacement and failure cases.

`../build.gradle` fails the build if pub resolves a flutter_sound other than 9.30.0.

To update: copy the new tag's `android/src/main/java` here, reapply both patches, and compare the
upstream `android/build.gradle` dependencies with `build.gradle`.
