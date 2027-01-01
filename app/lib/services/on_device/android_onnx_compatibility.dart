import 'dart:ffi';

/// ORT 1.23.2 selects SME2 kernels on CPUs advertising only SME.
bool supportsBundledOnnx(int hwcap2) => (hwcap2 & (1 << 23)) == 0 || (hwcap2 & (1 << 37)) != 0;

int _readHwcap2() {
  final getauxval =
      DynamicLibrary.process().lookupFunction<UnsignedLong Function(UnsignedLong), int Function(int)>('getauxval');
  const atHwcap2 = 26; // Linux auxiliary vector entry AT_HWCAP2.
  return getauxval(atHwcap2);
}

/// This process is arm64 and its CPU can run the bundled ONNX Runtime.
bool runsBundledOnnx({Abi? abi, int Function() readHwcap2 = _readHwcap2}) =>
    (abi ?? Abi.current()) == Abi.androidArm64 && supportsBundledOnnx(readHwcap2());

void requireCompatibleOnnx({Abi? abi, int Function() readHwcap2 = _readHwcap2}) {
  if ((abi ?? Abi.current()) == Abi.androidArm64 && !runsBundledOnnx(abi: abi, readHwcap2: readHwcap2)) {
    throw UnsupportedError('Bundled ONNX Runtime requires SME2 on SME devices');
  }
}
