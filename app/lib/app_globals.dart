import 'package:flutter/material.dart';

import 'package:omi/ui/prompts/prompt_queue.dart';

/// Global navigator key used throughout the app for context access outside the widget tree.
/// Extracted from MyApp to break the transitive dependency on main.dart (and its codegen imports)
/// so that tests can compile without running build_runner.
GlobalKey<NavigatorState> _navigatorKey = GlobalKey<NavigatorState>();
GlobalKey<NavigatorState> get globalNavigatorKey => _navigatorKey;

/// A shared GlobalKey would graft the previous account's routes (including
/// detail pages and sheets holding models) into the new provider tree.
void resetAccountNavigator() {
  _navigatorKey = GlobalKey<NavigatorState>();
  PromptQueue.instance.leaveAccount();
}
