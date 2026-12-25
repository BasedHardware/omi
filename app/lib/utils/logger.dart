import 'package:omi/env/physical_qualification.dart';

import 'package:firebase_crashlytics/firebase_crashlytics.dart';
import 'package:talker_flutter/talker_flutter.dart';

import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/debugging/non_fatal_reporter.dart';

class CrashlyticsTalkerObserver extends TalkerObserver {
  CrashlyticsTalkerObserver();

  @override
  void onError(err) {
    if (PhysicalQualification.enabled) return;
    FirebaseCrashlytics.instance.recordError(crashDiagnostic(err.error), err.stackTrace);
  }

  @override
  void onException(err) {
    if (PhysicalQualification.enabled) return;
    FirebaseCrashlytics.instance.recordError(crashDiagnostic(err.exception), err.stackTrace);
  }
}

class Logger {
  final crashlyticsTalkerObserver = CrashlyticsTalkerObserver();
  late final talker = TalkerFlutter.init(observer: crashlyticsTalkerObserver);

  Logger._();

  static final Logger _instance = Logger._();

  static Logger get instance => _instance;

  static void log(dynamic message) {
    instance.talker.log(message);
  }

  static void error(dynamic message) {
    instance.talker.error(message);
    DebugLogManager.logError(message);
  }

  static void warning(dynamic message) {
    instance.talker.warning(message);
    DebugLogManager.logWarning(message.toString());
  }

  static void info(dynamic message) {
    instance.talker.info(message);
  }

  static void debug(dynamic message) {
    instance.talker.debug(message);
  }

  static void handle(dynamic exception, StackTrace? stackTrace, {String? message}) {
    instance.talker.handle(exception, stackTrace, message ?? 'An error occurred. Please try again later.');
    DebugLogManager.logError(exception, stackTrace, message);
  }
}
