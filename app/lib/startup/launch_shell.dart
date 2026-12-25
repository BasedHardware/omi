// What a signed-in launch shows while the server is asked about the account: that Omi is checking,
// and, once that takes long, that it cannot connect, with Try Again.
//
// It is its own small tree, shown before the app exists. It has no providers, no navigator and no
// links, so nothing in it can open a page, send, sync or record. The account checks are unchanged:
// the app is built only after them, and it replaces this tree whatever they said.
//
// Try Again is there only while a check is running. A step on the phone itself that gets stuck ends
// on the start-up failure screen, whose Try Again runs the start-up again.
import 'dart:async';

import 'package:flutter/material.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// How long the account checks may run before the shell says there is no answer.
const Duration launchAnswerLimit = Duration(seconds: 10);

/// How long a step on the phone itself may take before it counts as failed.
const Duration launchStepLimit = Duration(seconds: 30);

/// Runs launch checks one at a time and can ask the running one again. The latest attempt decides,
/// so an old answer that arrives after Try Again is not taken for the new one.
class LaunchWait {
  VoidCallback? _again;

  /// Which check is running; null between checks, when there is nothing to ask again.
  final ValueNotifier<int?> check = ValueNotifier(null);
  int _checks = 0;

  /// A step that asks nobody: it fails when it takes longer than [launchStepLimit].
  static Future<T> step<T>(Future<T> Function() run) => run().timeout(launchStepLimit);

  Future<T> run<T>(Future<T> Function() question) {
    final done = Completer<T>();
    var attempt = 0;
    void ask() {
      final mine = ++attempt;
      bool decides() => mine == attempt && !done.isCompleted;
      question().then(
        (value) => decides() ? done.complete(value) : null,
        onError: (Object error, StackTrace stack) => decides() ? done.completeError(error, stack) : null,
      );
    }

    _again = ask;
    check.value = ++_checks;
    ask();
    return done.future.whenComplete(() {
      _again = null;
      check.value = null;
    });
  }

  void askAgain() => _again?.call();
}

/// The whole screen before the app exists. [themeMode], [fresh] and [locale] are the reader's own.
class LaunchShell extends StatelessWidget {
  const LaunchShell({super.key, required this.wait, this.themeMode, this.fresh = false, this.locale});

  final LaunchWait wait;
  final ThemeMode? themeMode;
  final bool fresh;
  final Locale? locale;

  @override
  Widget build(BuildContext context) => MaterialApp(
        debugShowCheckedModeBanner: false,
        locale: locale,
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        theme: buildOmiTheme(brightness: Brightness.light, fresh: fresh),
        darkTheme: buildOmiTheme(brightness: Brightness.dark),
        themeMode: themeMode,
        // No home and no routes: without a navigator there is nothing to open a page on.
        builder: (context, _) => ValueListenableBuilder(
          valueListenable: wait.check,
          // The key gives every check its own ten seconds.
          builder: (context, check, _) =>
              check == null ? const _Loading() : LaunchWaiting(key: ValueKey(check), onRetry: wait.askAgain),
        ),
      );
}

/// The page itself, also used by the account gates inside the app while they wait for their answer.
class LaunchWaiting extends StatefulWidget {
  const LaunchWaiting({super.key, required this.onRetry});

  final VoidCallback onRetry;

  @override
  State<LaunchWaiting> createState() => _LaunchWaitingState();
}

class _LaunchWaitingState extends State<LaunchWaiting> {
  Timer? _limit;
  bool _late = false;

  @override
  void initState() {
    super.initState();
    _wait();
  }

  void _wait() => _limit = Timer(launchAnswerLimit, () => setState(() => _late = true));

  void _retry() {
    setState(() => _late = false);
    _limit?.cancel();
    _wait();
    widget.onRetry();
  }

  @override
  void dispose() {
    _limit?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => _late
      ? Scaffold(
          backgroundColor: OmiColors.surface0,
          body: SafeArea(
            child: OmiErrorState(
              key: const Key('launch_no_answer'),
              message: context.l10n.cantConnectRightNow,
              onRetry: _retry,
            ),
          ),
        )
      : const _Loading();
}

class _Loading extends StatelessWidget {
  const _Loading();

  @override
  Widget build(BuildContext context) => Scaffold(
        backgroundColor: OmiColors.surface0,
        body: SafeArea(child: OmiLoadingState(label: context.l10n.loading)),
      );
}
