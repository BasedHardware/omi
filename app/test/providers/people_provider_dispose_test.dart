import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:just_audio/just_audio.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/providers/people_provider.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('disposal detaches sample playback and ignores an outstanding people load', () async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    final states = StreamController<PlayerState>.broadcast(sync: true);
    addTearDown(states.close);
    final result = Completer<PeopleListResponse?>();
    final provider = PeopleProvider(samplePlayerStates: states.stream, loadPeople: () => result.future);
    final loading = provider.initialize();
    expect(states.hasListener, isTrue);
    provider.dispose();
    expect(states.hasListener, isFalse);
    states.add(PlayerState(false, ProcessingState.completed));
    result.complete(null);
    await loading;
    expect(provider.loadFailed, isFalse);
  });
}
