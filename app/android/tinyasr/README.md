# Android TinyASR

Gradle builds the arm64 library from [TinyASR ABI 10](https://github.com/dkaraush/tinyasr/tree/c2e03f26442ab2e4b9e14c3919a85eede2f86d84)
for dev and prod, including Shorebird. Ship this change in a native release.
The upstream Apache 2.0 license is packaged under `assets/tinyasr`.
The source fetch excludes weights. The app fetches only its selected
[language pack](https://huggingface.co/TelegramMessenger/TinyASR/tree/0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239/models)
and checks both compressed and raw SHA-256 before publishing the marker.

The CI and Codemagic runners need Git with partial clone support, Bash,
curl, shasum, NDK 28.2.13676358 and network access to GitHub and
static.rust-lang.org. The build uses rustup to install Rust 1.101.0 and
the aarch64-linux-android standard library. If rustup is absent on macOS
or Linux x86_64, the script verifies a pinned installer and keeps the
toolchain under the build directory. Cargo compiles offline with no crate
dependencies. From `app/android`, run `./gradlew :app:mergeDevDebugJniLibFolders`
and check the merged library with NDK `llvm-readelf -lW`. Each LOAD
segment must have alignment 0x4000 or higher.

Omi's existing Silero model exports a fused ONNX LSTM. The small source
patch maps its input, recurrent and bias tensors to TinyASR gate order.
Recheck this mapping whenever the asset or library changes. No ONNX Runtime
is loaded by this engine. The C wrapper limits inference to available
fast cores when Android exposes capacity and restores the caller's affinity.

For a macOS host check, put the verified uncompressed `en-ru-uk.tzf`
in an absolute scratch directory and supply a 16 kHz mono PCM16 English
speech WAV. Run from `app/` after Flutter setup.

```sh
bash android/tinyasr/build.sh "$OUT" host
flutter test --dart-define=TINYASR_DIR="$OUT" --dart-define=TINYASR_WAV="$WAV" tool/tiny_asr_smoke_test.dart
```
