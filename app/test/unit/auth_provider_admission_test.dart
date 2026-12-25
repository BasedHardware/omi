// A new account starts nothing until the previous one's transcription choice is erased.
import 'dart:async';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';

const _own = CustomSttConfig(provider: SttProvider.deepgramLive, apiKey: 'first-key');

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late _Store store;
  late _Firebase firebase;

  setUp(() async {
    store = _Store();
    firebase = _Firebase();
    SharedPreferences.resetStatic();
    SharedPreferencesStorePlatform.instance = store;
    await SharedPreferencesUtil.init();
    AuthService.installLocalHarnessTokenGateway(_Gateway(firebase));
    final onDevice = OnDeviceTranscriptionController(manageNativeCustody: false);
    OnDeviceTranscriptionController.instance = onDevice;
    SharedPreferencesUtil().uid = 'first';
    await SharedPreferencesUtil().saveCustomSttConfig(_own);
    await OnDeviceSettingsStore().save(const OnDeviceSettings(enabled: true, saveLiveHours: true));
    onDevice.debugActivate(settings: OnDeviceSettingsStore().load());
  });

  _Provider start({String? signedIn}) {
    firebase.user = signedIn == null ? null : _User(signedIn);
    final provider = _Provider(firebase);
    addTearDown(provider.dispose);
    return provider;
  }

  Future<void> expire() async {
    SharedPreferencesUtil().clearUserDisplayCache();
    await pumpEventQueue();
  }

  test('the next account waits for the erasing, then finds the defaults', () async {
    await expire();
    final provider = start();
    await pumpEventQueue();
    expect(provider.accountGeneration, isNotNull);
    store.hold = Completer<void>();
    firebase.signIn('second');
    await pumpEventQueue();
    expect(provider.accountGeneration, isNull);
    expect(SharedPreferencesUtil().uid, isEmpty);
    store.hold!.complete();
    await pumpEventQueue();
    expect(provider.accountGeneration, isNotNull);
    expect(provider.refused, 0);
    expect(SharedPreferencesUtil().uid, 'second');
    expect(SharedPreferencesUtil().customSttConfig.isEnabled, isFalse);
    expect(OnDeviceTranscriptionController.instance.settings, const OnDeviceSettings());
  });

  test('an account whose predecessor could not be erased is signed out and starts nothing', () async {
    await expire();
    final provider = start();
    await pumpEventQueue();
    store.refuses = true;
    firebase.signIn('second');
    await pumpEventQueue();
    expect(provider.refused, 1);
    expect(provider.user, isNull);
    expect(SharedPreferencesUtil().uid, isEmpty);
    expect(OnDeviceTranscriptionController.instance.settings.saveLiveHours, isTrue, reason: 'nobody took them over');

    firebase.signIn('first');
    await pumpEventQueue();
    expect(provider.refused, 1);
    expect(provider.accountGeneration, isNotNull);
    expect(SharedPreferencesUtil().uid, 'first');
    expect(SharedPreferencesUtil().customSttConfig.apiKey, 'first-key');
  });

  test('signing in ends without the token when the previous choice could not be erased', () async {
    await expire();
    final provider = start();
    await pumpEventQueue();
    firebase
      ..token = 'second-token'
      ..user = _User('second');
    store.refuses = true;
    var signedIn = false;
    await provider.completeSignIn(() => signedIn = true, credential: _Credential(), authProvider: 'google');
    expect(provider.refused, 1);
    expect(provider.authToken, isNull);
    expect(signedIn, isFalse);
    expect(SharedPreferencesUtil().uid, isEmpty);
  });

  test('an account that left while it waited is not saved as the signed-in one', () async {
    await expire();
    final provider = start();
    await pumpEventQueue();
    store.hold = Completer<void>();
    firebase.signIn('second');
    await pumpEventQueue();
    firebase.signIn(null);
    await pumpEventQueue();
    store.hold!.complete();
    await pumpEventQueue();
    expect(provider.user, isNull);
    expect(SharedPreferencesUtil().uid, isEmpty);
  });

  test('the on-device settings leave memory when the erasing ended before the sign-in was announced', () async {
    await expire();
    final provider = start();
    await pumpEventQueue();
    SharedPreferencesUtil().uid = 'second';
    await pumpEventQueue();
    expect(OnDeviceTranscriptionController.instance.settings, isNot(const OnDeviceSettings()));
    firebase.signIn('second');
    await pumpEventQueue();
    expect(provider.accountGeneration, isNotNull);
    expect(OnDeviceTranscriptionController.instance.settings, const OnDeviceSettings());
  });

  test('a restored account that never finished its admission is checked again at launch', () async {
    await expire();
    store.refuses = true;
    SharedPreferencesUtil().uid = 'second';
    await pumpEventQueue();
    store
      ..refuses = false
      ..hold = Completer<void>();
    final provider = start(signedIn: 'second');
    int? announced;
    provider.addListener(() => announced = provider.accountGeneration);
    expect(provider.accountGeneration, isNull);
    store.hold!.complete();
    await pumpEventQueue();
    expect(announced, isNotNull);
    expect(provider.accountGeneration, isNotNull);
    expect(SharedPreferencesUtil().customSttConfig.isEnabled, isFalse);
  });

  test('keys close when Firebase ends the session, and open for the same person', () async {
    final provider = start(signedIn: 'first');
    await pumpEventQueue();
    expect(SharedPreferencesUtil().customSttConfig.apiKey, 'first-key');
    firebase.signIn(null);
    await pumpEventQueue();
    expect(provider.user, isNull);
    expect(SharedPreferencesUtil().uid, 'first');
    expect(SharedPreferencesUtil().customSttConfig.apiKey, isNull);
    firebase.signIn('first');
    await pumpEventQueue();
    expect(provider.accountGeneration, isNotNull);
    expect(SharedPreferencesUtil().customSttConfig.apiKey, 'first-key');
  });

  test('keys stay closed when the app starts with nobody signed in', () async {
    start();
    await pumpEventQueue();
    expect(SharedPreferencesUtil().uid, 'first');
    expect(SharedPreferencesUtil().customSttConfig.apiKey, isNull);
    firebase.signIn('second');
    await pumpEventQueue();
    expect(SharedPreferencesUtil().uid, 'second');
    expect(SharedPreferencesUtil().customSttConfig.isEnabled, isFalse);
  });

  test('settings that cannot be read again stop the next account too', () async {
    await expire();
    OnDeviceTranscriptionController.instance = _Unreadable();
    final provider = start();
    await pumpEventQueue();
    firebase.signIn('second');
    await pumpEventQueue();
    expect(provider.refused, 1);
    expect(provider.user, isNull);
  });

  test('a refused account is not saved while its sign-out is still on the way', () async {
    await expire();
    final provider = start()..signOutIsLate = true;
    await pumpEventQueue();
    store.refuses = true;
    firebase.signIn('second');
    await pumpEventQueue();
    expect(provider.refused, 1);
    expect(SharedPreferencesUtil().uid, isEmpty);
  });

  testWidgets('a refused account reads why once the sign-in screen is back', (tester) async {
    SharedPreferencesUtil().clearUserDisplayCache();
    final provider = start();
    await tester.pumpWidget(ListenableBuilder(
      listenable: provider,
      builder: (context, _) => MaterialApp(
        key: ValueKey(provider.accountGeneration),
        navigatorKey: globalNavigatorKey,
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: const Scaffold(),
      ),
    ));
    await tester.pump();
    store.refuses = true;
    firebase.signIn('second');
    for (var i = 0; i < 4; i++) {
      await tester.pump();
    }
    await tester.pump(const Duration(seconds: 1));
    expect(provider.refused, 1);
    expect(find.text('Authentication failed. Please try again.'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 10));
  });

  test('the same person is let in at once', () async {
    await expire();
    final provider = start();
    await pumpEventQueue();
    store.hold = Completer<void>();
    firebase.signIn('first');
    await pumpEventQueue();
    expect(provider.accountGeneration, isNotNull);
    expect(SharedPreferencesUtil().customSttConfig.apiKey, 'first-key');
    store.hold!.complete();
  });

  test('when even the sign-out fails the account stays closed', () async {
    await expire();
    final provider = start()..signOutFails = true;
    await pumpEventQueue();
    store.refuses = true;
    final errors = <Object>[];
    await runZonedGuarded(() async {
      provider.user = _User('second');
      await pumpEventQueue();
    }, (error, _) => errors.add(error));
    expect(errors, isNotEmpty);
    expect(provider.accountGeneration, isNull);
  });
}

class _Provider extends AuthenticationProvider {
  _Provider(this._firebase);
  final _Firebase _firebase;
  int refused = 0;
  bool signOutFails = false;
  bool signOutIsLate = false;

  @override
  FirebaseAuth get firebaseAuth => _firebase;

  @override
  Future<void> retireUserState(BuildContext context, {Future<bool>? captureRetirement}) async {}

  @override
  Future<void> signOutUnadmitted() async {
    refused++;
    if (signOutFails) throw StateError('sign-out unavailable');
    SharedPreferencesUtil().clearUserDisplayCache();
    if (signOutIsLate) return;
    _firebase.signIn(null);
    await Future<void>.value();
  }
}

class _Unreadable extends OnDeviceTranscriptionController {
  _Unreadable() : super(manageNativeCustody: false);
  @override
  Future<void> reloadSettings() async => throw StateError('settings unavailable');
}

class _Firebase implements FirebaseAuth {
  final _changes = StreamController<User?>.broadcast();
  User? user;
  String? token;

  void signIn(String? uid) => _changes.add(user = uid == null ? null : _User(uid));

  @override
  User? get currentUser => user;
  @override
  Stream<User?> authStateChanges() => _changes.stream;
  @override
  Stream<User?> idTokenChanges() => const Stream.empty();
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _User implements User {
  _User(this.uid);
  @override
  final String uid;
  @override
  String? get email => null;
  @override
  String? get displayName => null;
  @override
  bool get isAnonymous => false;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Credential implements UserCredential {
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Gateway implements AuthTokenGateway {
  _Gateway(this._firebase);
  final _Firebase _firebase;
  @override
  AuthUserSnapshot? get currentUser => _firebase.user == null ? null : AuthUserSnapshot(uid: _firebase.user!.uid);
  @override
  Future<RefreshedAuthToken?> forceRefresh() async => _firebase.token == null
      ? null
      : RefreshedAuthToken(token: _firebase.token, expirationTime: DateTime.now().add(const Duration(hours: 1)));
  @override
  Future<void> signOut() async {}
}

class _Store extends SharedPreferencesStorePlatform {
  final Map<String, Object> data = {};
  bool refuses = false;
  Completer<void>? hold;

  @override
  Future<Map<String, Object>> getAll() async => Map.of(data);
  @override
  Future<bool> setValue(String valueType, String key, Object value) async {
    data[key] = value;
    return true;
  }

  @override
  Future<bool> remove(String key) async {
    if (key == 'flutter.customSttConfig') {
      await hold?.future;
      if (refuses) return false;
    }
    data.remove(key);
    return true;
  }

  @override
  Future<bool> clear() async {
    data.clear();
    return true;
  }
}
