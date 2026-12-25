// What a signed-in launch shows while the server is asked about the account: that Omi is checking,
// and, once that takes long, that it cannot connect, with Try Again. Under that it lists the
// conversations this phone saved for the account, to read and not to open.
//
// It is its own small tree, shown before the app exists. It has no providers, no navigator and no
// links, so nothing in it can open a page, send, sync or record. The account checks are unchanged:
// the app is built only after them, and it replaces this tree whatever they said.
import 'dart:async';

import 'package:flutter/material.dart';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/startup/saved_conversations.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// How long the account checks may run before the shell says there is no answer.
const Duration launchAnswerLimit = Duration(seconds: 10);

/// Runs launch checks one at a time and can ask the running one again. The latest attempt decides,
/// so an old answer that arrives after Try Again is not taken for the new one.
class LaunchWait {
  VoidCallback? _again;

  Future<T> run<T>(Future<T> Function() check) {
    final done = Completer<T>();
    var attempt = 0;
    void ask() {
      final mine = ++attempt;
      bool decides() => mine == attempt && !done.isCompleted;
      check().then(
        (value) => decides() ? done.complete(value) : null,
        onError: (Object error, StackTrace stack) => decides() ? done.completeError(error, stack) : null,
      );
    }

    _again = ask;
    ask();
    return done.future.whenComplete(() => _again = null);
  }

  void askAgain() => _again?.call();
}

/// The whole screen before the app exists. [themeMode], [fresh] and [locale] are the reader's own.
class LaunchShell extends StatelessWidget {
  const LaunchShell(
      {super.key, required this.onRetry, this.savedOwner, this.themeMode, this.fresh = false, this.locale});

  final VoidCallback onRetry;

  /// See [LaunchWaiting.savedOwner].
  final String? savedOwner;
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
        builder: (context, _) => LaunchWaiting(onRetry: onRetry, savedOwner: savedOwner),
      );
}

/// The page itself, also used by the account gates inside the app while they wait for their answer.
class LaunchWaiting extends StatefulWidget {
  const LaunchWaiting({super.key, required this.onRetry, this.savedOwner});

  final VoidCallback onRetry;

  /// The account whose saved conversations are listed while waiting. Null lists none.
  final String? savedOwner;

  @override
  State<LaunchWaiting> createState() => _LaunchWaitingState();
}

class _LaunchWaitingState extends State<LaunchWaiting> {
  Timer? _limit;
  bool _late = false;

  /// Null while they are being read.
  List<ServerConversation>? _saved;

  @override
  void initState() {
    super.initState();
    unawaited(_readSaved());
    _wait();
  }

  @override
  void didUpdateWidget(LaunchWaiting oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.savedOwner == widget.savedOwner) return;
    _saved = null;
    unawaited(_readSaved());
  }

  Future<void> _readSaved() async {
    final owner = widget.savedOwner;
    final rows = owner == null ? const <ServerConversation>[] : await readSavedConversations(owner);
    if (mounted && owner == widget.savedOwner) setState(() => _saved = rows);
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
  Widget build(BuildContext context) {
    final saved = _saved;
    final l10n = context.l10n;
    return Scaffold(
      backgroundColor: OmiColors.surface0,
      body: SafeArea(
        child: saved != null && saved.isEmpty
            ? _late
                ? OmiErrorState(key: const Key('launch_no_answer'), message: l10n.cantConnectRightNow, onRetry: _retry)
                : OmiLoadingState(label: l10n.loading)
            : Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  _late
                      ? OmiPartialNotice(
                          key: const Key('launch_no_answer'), message: l10n.cantConnectRightNow, onRetry: _retry)
                      : Padding(
                          padding: const EdgeInsets.all(OmiSpacing.md),
                          child: Row(children: [
                            const OmiSpinner(size: OmiSpinnerSize.small),
                            const SizedBox(width: OmiSpacing.sm),
                            Text(l10n.loading, style: OmiType.footnote.copyWith(color: OmiColors.textTertiary)),
                          ]),
                        ),
                  if (saved != null) Expanded(child: SavedConversations(rows: saved)),
                ],
              ),
      ),
    );
  }
}
