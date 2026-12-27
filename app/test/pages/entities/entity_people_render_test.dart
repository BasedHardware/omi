import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/pages/entities/entity_page.dart';

import '../../helpers/render_shells.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);

  for (final brightness in Brightness.values) {
    testWidgets('a long person name fits its pill in ${brightness.name} mode', (tester) async {
      const person =
          EntityRef(entityId: 'person:a', type: EntityType.person, name: 'Alexandra Winterbourne-Montgomery');
      const page = EntityPageData(
        entityId: 'organization:studio',
        type: EntityType.organization,
        name: 'Willow Studio',
        summary: 'A design studio working on a new exhibition for the city museum.',
        people: [person, EntityRef(entityId: 'person:b', type: EntityType.person, name: 'Jordan Lee')],
      );
      await pumpRenderApp(
        tester,
        EntityPage(entityId: page.entityId, load: (_) async => const ApiSuccess(page)),
        brightness: brightness,
        viewport: const Size(320, 700),
        includeDefaultProviders: false,
      );
      await captureRenderFrame(tester, 'people-${brightness.name}');
      final label = find.text(person.name);
      final pill = find.ancestor(of: label, matching: find.byType(InkWell)).first;
      expect(tester.getRect(label).right, lessThanOrEqualTo(tester.getRect(pill).right));
    });
  }
}
