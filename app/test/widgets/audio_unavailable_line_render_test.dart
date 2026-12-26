// The whole conversation page with the "audio isn't available" line, light, dark and in a long
// language. The page asks for the playback URLs through the app's own request path; a canned HTTP
// client answers with no files. `--dart-define=OMI_RENDER_OUTPUT=<dir>` also writes the pictures.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/http_pool_manager.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/playback/audio_unavailable_line.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/widgets/conversation_bottom_bar.dart';

import '../helpers/home_fixture_env.dart';
import '../helpers/render_shells.dart';

class _NoFiles extends HttpOverrides {
  @override
  HttpClient createHttpClient(SecurityContext? context) => _Client();
}

class _Client implements HttpClient {
  static final asked = <String>[];

  @override
  Future<HttpClientRequest> openUrl(String method, Uri url) async {
    asked.add(url.path);
    return _Request(url.path.endsWith('/urls') ? 200 : 404);
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Headers implements HttpHeaders {
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Request implements HttpClientRequest {
  _Request(this.status);

  final int status;

  @override
  HttpHeaders get headers => _Headers();
  @override
  Future<void> addStream(Stream<List<int>> stream) => stream.drain<void>();
  @override
  Future<HttpClientResponse> close() async => _Response(status);
  @override
  Future<HttpClientResponse> get done => close();
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Response extends Stream<List<int>> implements HttpClientResponse {
  _Response(this.statusCode);

  static final _body = utf8.encode('{"audio_files": []}');

  @override
  final int statusCode;
  @override
  HttpHeaders get headers => _Headers();
  @override
  String get reasonPhrase => '';
  @override
  bool get isRedirect => false;
  @override
  bool get persistentConnection => true;
  @override
  int get contentLength => _body.length;
  @override
  List<RedirectInfo> get redirects => const [];
  @override
  StreamSubscription<List<int>> listen(void Function(List<int>)? onData,
          {Function? onError, void Function()? onDone, bool? cancelOnError}) =>
      Stream.value(_body).listen(onData, onError: onError, onDone: onDone, cancelOnError: cancelOnError);
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _SignedIn implements AuthTokenGateway {
  @override
  AuthUserSnapshot? get currentUser => const AuthUserSnapshot(uid: 'uid', email: 'render@local.test');
  @override
  Future<RefreshedAuthToken?> forceRefresh() async =>
      RefreshedAuthToken(token: 't', expirationTime: DateTime.now().toUtc().add(const Duration(hours: 1)));
  @override
  Future<void> signOut() async {}
}

const _words = [
  (0, 'Thanks for making the time. I want to settle the launch date before Friday.'),
  (1, 'The packaging proof came back this morning, so the ninth still works for us.'),
  (0, 'Good. Then we send the final list to the printer tomorrow.'),
  (1, 'I will do that first thing and copy you.'),
  (0, 'Anything else that could move the date?'),
  (1, 'Only the translations. Two of them are still open.'),
];

ServerConversation _conversation() {
  final start = DateTime.now().toUtc().subtract(const Duration(days: 3));
  return ServerConversation.fromJson({
    'id': 'conv-words',
    'created_at': start.toIso8601String(),
    'started_at': start.toIso8601String(),
    'finished_at': start.add(const Duration(minutes: 6)).toIso8601String(),
    'structured': {
      'title': 'Launch date',
      'overview': 'The launch stays on the ninth.',
      'emoji': '📦',
      'category': 'work'
    },
    'status': 'completed',
    'source': 'omi',
    'language': 'en',
    'transcript_segments': [
      for (final (i, (speaker, text)) in _words.indexed)
        {
          'id': 's$i',
          'text': text,
          'speaker': 'SPEAKER_0$speaker',
          'speaker_id': speaker,
          'is_user': speaker == 0,
          'start': i * 60.0,
          'end': i * 60.0 + 50,
        },
    ],
    'audio_files': <Object>[],
    'private_cloud_sync_enabled': true,
    'capture_coverage': 'mapped',
  });
}

void main() {
  setUpAll(() async {
    await loadFonts();
    Env.init(HomeFixtureEnv());
    HttpOverrides.runWithHttpOverrides(() => HttpPoolManager.instance, _NoFiles());
  });

  setUp(() async {
    PlatformManager.initializeForLocalHarness();
    AuthService.installLocalHarnessTokenGateway(_SignedIn());
    SharedPreferences.setMockInitialValues({'uid': 'uid', 'has_first_conversation': true});
    await SharedPreferencesUtil.init();
    RetentionTuning.resetForTesting();
    AudioUnavailableLine.phoneHoldsNothing = (_) async => true;
    _Client.asked.clear();
  });

  tearDown(() {
    RetentionTuning.resetForTesting();
    AudioUnavailableLine.phoneHoldsNothing = AudioUnavailableLine.ledgerHoldsNothing;
  });

  for (final (name, brightness, language, on) in [
    ('light', Brightness.light, 'en', true),
    ('dark', Brightness.dark, 'en', true),
    ('light-german', Brightness.light, 'de', true),
    ('light-off', Brightness.light, 'en', false),
  ]) {
    testWidgets('the conversation page, $name', (tester) async {
      if (on) RetentionTuning.apply({'audio_unavailable_line': 1});
      final row = _conversation();
      final conversations = ConversationProvider(isSignedIn: () => false)..conversations = [row];
      final detail = ConversationDetailProvider(fetchConversation: (_) async => row);
      final apps = AppProvider();
      final user = UserProvider(privateCloudSyncFetcher: () async => true);
      await user.loadPrivateCloudSyncStatus();
      detail.setProviders(apps, conversations);
      addTearDown(() {
        detail.dispose();
        conversations.dispose();
        apps.dispose();
        user.dispose();
      });
      await pumpRenderApp(
        tester,
        Builder(
          builder: (context) => Localizations.override(
            context: context,
            locale: Locale(language),
            child: ConversationDetailPage(conversation: row, initialTab: ConversationTab.transcript),
          ),
        ),
        brightness: brightness,
        providers: [
          ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
          ChangeNotifierProvider<ConversationDetailProvider>.value(value: detail),
          ChangeNotifierProvider<AppProvider>.value(value: apps),
          ChangeNotifierProvider<UserProvider>.value(value: user),
        ],
      );
      final sentence = lookupAppLocalizations(Locale(language)).recordingAudioUnavailable;
      expect(find.text(sentence), on ? findsOneWidget : findsNothing);
      expect(_Client.asked.where((path) => path.endsWith('conv-words/urls')), hasLength(on ? 1 : 0));
      // Transcript lines name no font: a phone draws them in the system font, the test engine as boxes.
      for (final line in tester.allRenderObjects.whereType<RenderParagraph>().toList()) {
        if (line.text.style?.fontFamily == null) {
          line.text = TextSpan(style: const TextStyle(fontFamily: 'SF Pro Display'), children: [line.text]);
        }
      }
      await tester.pump();
      await captureRenderFrame(tester, 'audio-unavailable-line-$name');
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump(const Duration(minutes: 2));
    });
  }
}
