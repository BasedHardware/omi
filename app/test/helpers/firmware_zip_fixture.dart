// Small synthetic firmware containers for exercising the downloader without a device.
import 'dart:convert';

import 'package:archive/archive.dart';

List<int> firmwareZipFixture({bool legacy = true, bool omitImage = false, String nordicComponent = 'application'}) {
  final manifest = legacy
      ? {
          'manifest': {
            nordicComponent: {'bin_file': 'app.bin', 'dat_file': 'app.dat'}
          }
        }
      : {
          'format-version': 1,
          'time': 1,
          'files': [
            {'file': 'app.bin', 'size': 3}
          ]
        };
  final archive = Archive()..addFile(ArchiveFile.bytes('manifest.json', utf8.encode(jsonEncode(manifest))));
  if (!omitImage) archive.addFile(ArchiveFile.bytes('app.bin', [1, 2, 3]));
  if (legacy) archive.addFile(ArchiveFile.bytes('app.dat', [4]));
  return ZipEncoder().encode(archive);
}
