import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/startup/local_dev_reachability.dart';

class _LoopbackHttpOverrides extends HttpOverrides {
  @override
  HttpClient createHttpClient(SecurityContext? context) => super.createHttpClient(context)..findProxy = null;
}

void main() {
  // Exercise the real probe even when the widget binding installs its HTTP-400 fake.
  TestWidgetsFlutterBinding.ensureInitialized();

  group('probeLocalDevEndpoint (loopback server)', () {
    late HttpServer server;
    final requests = <String>[];
    var status = 200;

    setUp(() async {
      requests.clear();
      status = 200;
      server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      server.listen((request) {
        requests.add(request.uri.path);
        request.response.statusCode = status;
        request.response.close();
      });
    });

    tearDown(() => server.close(force: true));

    LocalDevEndpoint health() =>
        LocalDevEndpoint(uri: Uri.parse('http://127.0.0.1:${server.port}/v1/health'), requireOk: true);
    LocalDevEndpoint emulator() =>
        LocalDevEndpoint(uri: Uri.parse('http://127.0.0.1:${server.port}/'), requireOk: false);

    // Keep real HTTP and proxy bypass scoped to the probe calls against this fixture.
    Future<bool> probeLoopback(LocalDevEndpoint endpoint) => HttpOverrides.runWithHttpOverrides(
          () => probeLocalDevEndpoint(endpoint),
          _LoopbackHttpOverrides(),
        );

    test('a 200 health answer is reachable', () async {
      expect(await probeLoopback(health()), isTrue);
      expect(requests, ['/v1/health']);
    });

    test('a backend that answers 503 is not ready yet; the emulator only has to answer', () async {
      status = 503;
      expect(await probeLoopback(health()), isFalse);
      expect(await probeLoopback(emulator()), isTrue);
      expect(requests, ['/v1/health', '/']);
    });

    test('a refused connection is unreachable, not an error', () async {
      final port = server.port;
      await server.close(force: true);
      final closed = LocalDevEndpoint(uri: Uri.parse('http://127.0.0.1:$port/v1/health'), requireOk: true);
      expect(await probeLoopback(closed), isFalse);
      server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    });
  });
}
