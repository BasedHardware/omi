import 'dart:io';

import 'package:integration_test/integration_test_driver.dart';

/// Retrieves integration reportData, including reports from failed tests.
///
/// The seeded perf_main.dart is a host/debug harness; its synthetic auth trust
/// and host filesystem assumptions are not profile-safe.
Future<void> main() => integrationDriver(
      timeout: const Duration(minutes: 40),
      writeResponseOnFailure: true,
      responseDataCallback: (data) => writeResponseData(
        data,
        destinationDirectory: Platform.environment['OMI_PERF_DEVICE_OUTPUT_DIR'],
      ),
    );
