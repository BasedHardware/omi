// Validate downloaded MCU Manager and Nordic DFU containers before releasing Bluetooth.
// This checks archive integrity. The device still authenticates the firmware.
import 'dart:convert';
import 'dart:typed_data';

import 'package:archive/archive.dart';
import 'package:omi/utils/manifest/manifest.dart';

void validateFirmwareArchive(({Uint8List bytes, bool legacy, bool android}) request) {
  final (:bytes, :legacy, :android) = request;
  final decoder = ZipDecoder();
  final archive = decoder.decodeBytes(bytes);
  final directory = decoder.directory;
  // The decoder tolerates a missing or truncated end-of-central-directory record.
  final end = directory.filePosition;
  if (end < 0 ||
      end + 22 > bytes.length ||
      end + 22 + ByteData.sublistView(bytes).getUint16(end + 20, Endian.little) != bytes.length ||
      directory.totalCentralDirectoryEntries != archive.length ||
      directory.fileHeaders.length != archive.length) {
    throw const FormatException('Incomplete firmware archive');
  }

  // archive 4.0.7 does not enforce CRCs with verify set. Check both headers
  // against the decoded content, without extracting anything to disk.
  for (final header in directory.fileHeaders) {
    final file = archive.find(header.filename);
    if (file == null ||
        file.isSymbolicLink ||
        file.name.startsWith('/') ||
        file.name.contains('\\') ||
        file.name.split('/').contains('..')) {
      throw const FormatException('Invalid firmware entry');
    }
    if (file.isDirectory) continue;
    final data = file.content;
    if (data.length != header.uncompressedSize || file.crc32 != header.crc32 || getCrc32(data) != header.crc32) {
      throw const FormatException('Damaged firmware entry');
    }
  }

  Uint8List payload(String name) {
    final entry = archive.find(name);
    if (entry == null || !entry.isFile || entry.size == 0) {
      throw const FormatException('Missing firmware component');
    }
    return entry.content;
  }

  final manifest = jsonDecode(utf8.decode(payload('manifest.json'))) as Map<String, dynamic>;
  if (legacy) {
    final components = manifest['manifest'] as Map<String, dynamic>;
    // iOSDFULibrary 4.15.3 and Android DFU 2.5.0 ignore unknown manifest keys.
    const shared = ['application', 'bootloader', 'softdevice', 'softdevice_bootloader'];
    const androidOnly = ['bootloader_application', 'softdevice_application', 'softdevice_bootloader_application'];
    final images = [
      for (final name in [...shared, if (android) ...androidOnly])
        if (components[name] != null) components[name] as Map<String, dynamic>,
    ];
    if (images.isEmpty) throw const FormatException('Missing Nordic image');
    for (final image in images) {
      payload(image['bin_file'] as String);
      payload(image['dat_file'] as String);
    }
  } else {
    final files = Manifest.fromJson(manifest).files;
    if (files.isEmpty) throw const FormatException('Missing MCU image');
    for (final file in files) {
      final data = payload(file.file);
      if (file.image < 0 || (file.size != null && file.size != data.length)) {
        throw const FormatException('Invalid MCU image');
      }
    }
  }
}
