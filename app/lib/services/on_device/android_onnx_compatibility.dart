import 'dart:ffi';
import 'dart:io';

/// ORT 1.23.2 selects SME2 kernels on CPUs advertising only SME.
bool supportsBundledOnnx(int hwcap2) => (hwcap2 & (1 << 23)) == 0 || (hwcap2 & (1 << 37)) != 0;

void requireCompatibleOnnx() {
  if (!Platform.isAndroid || Abi.current() != Abi.androidArm64) return;
  final getauxval =
      DynamicLibrary.process().lookupFunction<UnsignedLong Function(UnsignedLong), int Function(int)>('getauxval');
  const atHwcap2 = 26; // Linux auxiliary vector entry AT_HWCAP2.
  if (!supportsBundledOnnx(getauxval(atHwcap2))) {
    throw UnsupportedError('Bundled ONNX Runtime requires SME2 on SME devices');
  }
}
