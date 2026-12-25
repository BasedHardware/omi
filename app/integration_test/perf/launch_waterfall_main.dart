/// Times a real cold start: the production `main()` against a synthetic loopback stack.
///
/// Driven by `tool/perf/launch_waterfall.py`, which owns the simulator, the Firebase Auth emulator and
/// the delayed stub backend. Local-dev builds only; no real account, no production host.
///
/// The driver answers `GET /__mode` before each launch. `seed` signs the synthetic owner in, caches Home
/// rows and exits before the app starts. `run` starts the clock, then `main()` untouched, and prints one
/// `LAUNCH_MARK <name> <ms since main()>` line per milestone. Dart on iOS cannot read the environment.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:flutter/widgets.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/env/dev_env.dart';
import 'package:omi/env/env.dart';
import 'package:omi/firebase_options_local.dart';
import 'package:omi/flavors.dart';
import 'package:omi/main.dart' as app;
import 'package:omi/pages/conversations/widgets/conversation_list_item.dart';
import 'package:omi/pages/home/page.dart';
import 'package:omi/services/auth_service.dart';

import 'heavy_fixture.dart' show heavyConversation;

final _clock = Stopwatch();
void _mark(String name) => stdout.writeln('LAUNCH_MARK $name ${_clock.elapsedMilliseconds}');

Future<void> _seed() async {
  F.configureForStartup();
  Env.init(DevEnv());
  await Firebase.initializeApp(options: DefaultFirebaseOptions.currentPlatform);
  await FirebaseAuth.instance.useAuthEmulator(Env.firebaseAuthEmulatorHost, Env.firebaseAuthEmulatorPort);
  await (await SharedPreferences.getInstance()).clear();
  await SharedPreferencesUtil.init();
  await AuthService.instance.signInWithLocalDevToken(uid: 'launch-bench');
  final prefs = SharedPreferencesUtil();
  prefs.onboardingCompleted = true;
  prefs.aiConsentGiven = true;
  prefs.uid = 'launch-bench';
  // The stub answers GET /v1/conversations with these same rows, as it does for a returning account.
  final rows = [for (var i = 0; i < 50; i++) heavyConversation(i)];
  await http.post(Uri.parse('${Env.apiBaseUrl}__rows'), body: jsonEncode([for (final row in rows) row.toJson()]));
  await prefs.cacheConversations(rows);
  stdout.writeln('LAUNCH_SEEDED');
  await stdout.flush();
  // NSUserDefaults and the keychain write behind; give them a moment before the process goes.
  await Future<void>.delayed(const Duration(seconds: 2));
  exit(0);
}

bool _onScreen<T extends Widget>() {
  final root = WidgetsBinding.instance.rootElement;
  if (root == null) return false;
  var found = false;
  void visit(Element element) {
    if (found) return;
    if (element.widget is T) {
      found = true;
      return;
    }
    element.visitChildElements(visit);
  }

  root.visitChildElements(visit);
  return found;
}

// The stub's address, not Env's: Env is the app's to initialize.
const _stub = String.fromEnvironment('OMI_API_BASE_URL');

Future<void> main() async {
  final mode = (await http.get(Uri.parse('${_stub}__mode'))).body;
  if (mode == 'seed') {
    WidgetsFlutterBinding.ensureInitialized();
    unawaited(_seed());
    return;
  }
  _clock.start();
  app.main();
  final waiting = <String, bool Function()>{
    'first_frame': () => _onScreen<app.MyApp>(),
    'home': () => _onScreen<HomePageWrapper>(),
    'first_row': () => _onScreen<ConversationListItem>(),
  };
  Timer.periodic(const Duration(milliseconds: 5), (timer) {
    waiting.removeWhere((name, seen) {
      if (!seen()) return false;
      _mark(name);
      return true;
    });
    if (waiting.isEmpty) {
      timer.cancel();
      stdout.writeln('LAUNCH_DONE');
    }
  });
}
