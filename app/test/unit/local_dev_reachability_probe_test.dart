import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/startup/local_dev_reachability.dart';

/// Real sockets on loopback only (hermetic). Kept apart from the widget tests: the flutter_test
/// binding answers every HTTP request with 400, which would hide what the probe actually decides.
void main() {
  group('probeLocalDevEndpoint (loopback server)', () {
    late HttpServer server;
    var status = 200;

    setUp(() async {
      status = 200;
      server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      server.listen((request) {
        request.response.statusCode = status;
        request.response.close();
      });
    });

    tearDown(() => server.close(force: true));

    LocalDevEndpoint health() =>
        LocalDevEndpoint(uri: Uri.parse('http://127.0.0.1:${server.port}/v1/health'), requireOk: true);
    LocalDevEndpoint emulator() =>
        LocalDevEndpoint(uri: Uri.parse('http://127.0.0.1:${server.port}/'), requireOk: false);

    test('a 200 health answer is reachable', () async {
      expect(await probeLocalDevEndpoint(health()), isTrue);
    });

    test('a backend that answers 503 is not ready yet; the emulator only has to answer', () async {
      status = 503;
      expect(await probeLocalDevEndpoint(health()), isFalse);
      expect(await probeLocalDevEndpoint(emulator()), isTrue);
    });

    test('a refused connection is unreachable, not an error', () async {
      final port = server.port;
      await server.close(force: true);
      final closed = LocalDevEndpoint(uri: Uri.parse('http://127.0.0.1:$port/v1/health'), requireOk: true);
      expect(await probeLocalDevEndpoint(closed), isFalse);
      server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    });
  });
}
