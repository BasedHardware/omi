import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/structured.dart';

import '../helpers/summary_fixtures.dart';

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  group('displayed summary selection', () {
    test('without a reader pick the displayed selection is the canonical one', () {
      final provider = summaryProvider(
        summaryConversation(
          overview: 'Omi overview of the drive.',
          appResults: [AppResponse('Essay about the drive.', appId: 'pg')],
        ),
        catalog: [summaryApp('pg', 'Paul Graham')],
      );
      addTearDown(provider.dispose);

      expect(provider.getDisplayedSummarySelection().content, 'Essay about the drive.');
    });
  });
}
