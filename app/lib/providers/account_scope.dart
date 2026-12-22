import 'package:flutter/foundation.dart';

import 'package:provider/single_child_widget.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/providers/mcp_provider.dart';
import 'package:omi/providers/messaging_channels_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';

/// State that belongs to one account. Retiring it disposes the instance, so there is nothing to
/// reset field by field and a late server response can only reach the discarded object.
///
/// Anything written outside the instance (prefs, singletons, another request) must check [retired].
mixin AccountScoped on ChangeNotifier {
  bool _retired = false;
  bool get retired => _retired;

  /// Drops what this instance holds outside itself (timers, reads, singletons).
  @protected
  void onRetire() {}

  void retire() {
    if (_retired) return;
    onRetire();
    dispose();
  }

  @override
  void notifyListeners() {
    if (!_retired) super.notifyListeners();
  }

  @override
  void dispose() {
    if (_retired) return;
    _retired = true;
    super.dispose();
  }
}

/// Ends an account's life for every [AccountScopedProvider]; the next read builds a fresh instance.
class AccountScope extends ChangeNotifier {
  AccountScope([this._uid = '']);

  String _uid;
  final _live = <AccountScoped>{};

  T _adopt<T extends AccountScoped>(T state) {
    _live.add(state);
    return state;
  }

  /// Leaving an account retires it again: sign-out clears state first and signs out last, so a
  /// replacement built in between may hold the outgoing account's data.
  void signedInAs(String? uid) {
    final leaving = _uid.isNotEmpty && _uid != uid;
    _uid = uid ?? '';
    if (leaving) retireAccount();
  }

  void retireAccount() {
    final retiring = _live.toList();
    _live.clear();
    for (final state in retiring) {
      state.retire();
    }
    notifyListeners();
  }
}

/// A lazy provider whose instance lives as long as the signed-in account. [build] must not start
/// work: a replacement can be built during sign-out, while the old account's token is still valid.
class AccountScopedProvider<T extends AccountScoped> extends ChangeNotifierProxyProvider<AccountScope, T> {
  AccountScopedProvider(T Function() build, {super.key})
      : super(
          create: (context) => context.read<AccountScope>()._adopt(build()),
          update: (_, scope, previous) => previous!.retired ? scope._adopt(build()) : previous,
        );

  T read(Locator locate) => locate<T>();
}

/// Every account-scoped provider the app mounts.
List<SingleChildWidget> accountScopedProviders() => [
      ChangeNotifierProvider(create: (_) => AccountScope(SharedPreferencesUtil().uid)),
      AccountScopedProvider(TaskIntegrationProvider.new),
      AccountScopedProvider(MessagingChannelsProvider.new),
      AccountScopedProvider(FolderProvider.new),
      AccountScopedProvider(McpProvider.new),
    ];
