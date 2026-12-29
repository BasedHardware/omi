// Retries saved onboarding language choices across auth and app lifecycle
// changes. The listener stays mounted when onboarding replaces a route.
import 'dart:async';

import 'package:flutter/widgets.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/auth/put_off_deletion.dart';

class PrimaryLanguageSync extends StatefulWidget {
  const PrimaryLanguageSync({super.key, required this.child});

  final Widget child;

  @override
  State<PrimaryLanguageSync> createState() => _PrimaryLanguageSyncState();
}

class _PrimaryLanguageSyncState extends State<PrimaryLanguageSync> {
  late final AppLifecycleListener _lifecycle;
  (String, int)? _session;

  @override
  void initState() {
    super.initState();
    _lifecycle = AppLifecycleListener(onResume: () => unawaited(_retry(refreshDeletionStatus: true)));
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final session = _activeSession(context.watch<AuthenticationProvider?>());
    if (session == _session) return;
    _session = session;
    if (session != null) unawaited(_retry());
  }

  (String, int)? _activeSession(AuthenticationProvider? auth) {
    final uid = SharedPreferencesUtil().uid;
    return auth != null && uid.isNotEmpty && auth.isSignedIn() ? (uid, auth.sessionExpirationGeneration) : null;
  }

  Future<void> _retry({bool refreshDeletionStatus = false}) async {
    final prefs = SharedPreferencesUtil();
    if (prefs.pendingPrimaryLanguage.isEmpty) return;

    final auth = context.read<AuthenticationProvider?>();
    if (auth == null) return;
    final session = _activeSession(auth);
    if (session == null) return;

    final deletion = await auth.checkAccountDeletion(refresh: refreshDeletionStatus);
    if (!mounted || session != _activeSession(auth)) return;
    if (deletion is! ApiSuccess<AccountDeletionStatus> || !opensAccount(deletion.data)) return;

    await context.read<HomeProvider>().syncPendingPrimaryLanguage(context.read<UserProvider>());
  }

  @override
  void dispose() {
    _lifecycle.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.child;
}
