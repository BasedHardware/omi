import 'package:integration_test/integration_test.dart';

import '../test/pages/private_cloud_sync_page_test.dart' as cloud_sync;

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();
  cloud_sync.main();
}
