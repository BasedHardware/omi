# flutter_sound_core (patched)

Android engine of `flutter_sound` 9.30.0, copied from
[canardoux/flutter_sound_core](https://github.com/canardoux/flutter_sound_core) tag `9.30.0`
(`android/src/main`, MPL-2.0, see `LICENSE`). `../build.gradle` substitutes this project for
`com.github.canardoux:flutter_sound_core` from JitPack.

The only change is in `FlautoRecorderEngine.java`, marked `Omi patch`: AudioRecord is read with
blocking reads on a `FlautoRecorderEngine` thread, at most 100 ms per read, and only the audio
bytes are posted to the main looper. Upstream reads on the main looper and re-posts its read loop
once per buffer, which kept the main thread busy and caused ANRs. Codec, sample rate and the
byte format of the stream are unchanged.

To update: copy the new tag's `android/src/main/java` here, reapply the patch, and compare the
upstream `android/build.gradle` dependencies with `build.gradle`.
