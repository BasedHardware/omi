# sherpa-onnx platform stubs

`sherpa_onnx` (Android on-device transcription, `lib/services/on_device/sherpa_*.dart`) depends on
its iOS, macOS, Linux and Windows implementations unconditionally. The iOS one embeds a 27 MB
dynamic framework in every iPhone build. These overrides (`pubspec.yaml` › `dependency_overrides`)
replace them with empty Dart-only plugins, so only Android ships sherpa-onnx and iOS and macOS
binaries are unchanged. Nothing outside Android calls sherpa-onnx (`OnDeviceModel.forPlatform`).

Android takes `sherpa_onnx_android` 1.12.36 unchanged. Its `libonnxruntime.so` for every ABI is
byte-identical to `com.microsoft.onnxruntime:onnxruntime-android:1.23.2`, which `onnxruntime_v2`
already ships for the batch VAD, so `android/app/build.gradle` picks either copy. Moving
`sherpa_onnx` past 1.12.36 bundles ONNX Runtime 1.24+ under the same file name and breaks that
pairing: bump both together or not at all.
