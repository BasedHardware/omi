import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/flags_wire.g.dart' show GeneratedClientFlag;
import 'package:omi/services/auth/auth_token_result.dart' show AuthSessionSnapshot;
import 'package:omi/services/experiments/default_on_flags.dart';
import 'package:omi/services/experiments/experimental_design.dart';

void main() {
  tearDown(DefaultOnFlags.debugReset);

  testWidgets('the first frame is the new design; only an explicit false brings the earlier look back', (tester) async {
    var session = const AuthSessionSnapshot(ownerUid: 'a', generation: 1);
    DefaultOnFlags.debugConfigure(
      session: () => session,
      isCurrent: (s) => s.ownerUid == session.ownerUid && s.generation == session.generation,
      fetch: () async => ApiSuccess([
        if (session.ownerUid == 'a') const GeneratedClientFlag(key: ExperimentalDesign.enabledFlag, enabled: false),
      ]),
    );
    ExperimentalDesign.start();
    await tester.pumpWidget(ExperimentalDesignScope(
      child: Builder(
        builder: (context) => Text(ExperimentalDesign.of(context) ? 'new' : 'old', textDirection: TextDirection.ltr),
      ),
    ));
    expect(find.text('new'), findsOneWidget);

    DefaultOnFlags.refreshIfDue();
    await tester.pump();
    await tester.pump();
    expect(find.text('old'), findsOneWidget);

    // The next account does not inherit the answer.
    session = const AuthSessionSnapshot(ownerUid: 'b', generation: 2);
    DefaultOnFlags.refreshIfDue();
    await tester.pump();
    await tester.pump();
    expect(find.text('new'), findsOneWidget);
  });
}
