// Internal first-hour Home integration. Wait for an unobstructed Home
// and the account's own Omi before requesting the first assignment.
import 'dart:async';

import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/home/widgets/first_hour_recap.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/experiments/first_hour.dart';
import 'package:omi/services/experiments/first_hour_audio.dart';
import 'package:omi/services/experiments/first_hour_session.dart';
import 'package:omi/services/experiments/first_hour_surface.dart';
import 'package:omi/ui/ui.dart';

class FirstHourHome extends StatelessWidget {
  const FirstHourHome({super.key, required this.fallback, required this.available});
  final Widget fallback;
  final bool available;

  @override
  Widget build(BuildContext context) {
    final uid = context.select<AuthenticationProvider?, String?>((auth) =>
        auth == null || auth.requiresReauthentication || auth.user?.isAnonymous != false ? null : auth.user?.uid);
    final prefs = SharedPreferencesUtil();
    if (uid == null || uid.isEmpty || prefs.uid != uid || !prefs.onboardingCompleted) return fallback;
    final link = context.select<DeviceProvider?, (String, bool)>((p) {
      final device = p?.connectedDevice ?? p?.pairedDevice;
      if (device?.type != DeviceType.omi) return ('', false);
      return (device!.id, p?.isConnectedForAccount == true);
    });
    if (link.$1.isEmpty) return fallback;
    return FirstHourSlot(
        key: ValueKey((uid, link.$1)),
        uid: uid,
        deviceId: link.$1,
        connected: link.$2,
        available: available,
        fallback: fallback);
  }
}

typedef FirstHourReader = Future<FirstHourMeasurement?> Function(
    {required String uid,
    required String deviceId,
    required DateTime assignedAt,
    required DateTime? startedAt,
    required DateTime now,
    required Iterable<ServerConversation> conversations});

class FirstHourSlot extends StatefulWidget {
  const FirstHourSlot(
      {super.key,
      required this.uid,
      required this.deviceId,
      required this.connected,
      required this.available,
      required this.fallback,
      this.request = FirstHourSession.request,
      this.phone = FirstHourSession.isPhone,
      this.measure = FirstHourAudio.read,
      this.publish = FirstHourSurface.publish});
  final String uid, deviceId;
  final bool connected, available;
  final Widget fallback;
  final Future<bool> Function() phone;
  final Future<FirstHourSession?> Function(String, String, String, {DateTime? returnedAt}) request;
  final FirstHourReader measure;
  final Future<void> Function(int? minutes, bool ready, DateTime? deadline) publish;

  @override
  State<FirstHourSlot> createState() => _FirstHourSlotState();
}

class _FirstHourSlotState extends State<FirstHourSlot> with WidgetsBindingObserver {
  FirstHourSession? _state;
  Duration _progress = Duration.zero;
  Timer? _tick;
  bool _reading = false, _saving = false, _failed = false;
  bool? _phone;
  bool _unavailable = false;
  DateTime? _retryAt;
  (int?, bool)? _published;

  bool get _active =>
      mounted &&
      widget.available &&
      WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed &&
      (ModalRoute.of(context)?.isCurrent ?? true);

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    ModalRoute.isCurrentOf(context);
    _schedule();
  }

  @override
  void didUpdateWidget(FirstHourSlot old) {
    super.didUpdateWidget(old);
    if (old.connected != widget.connected || old.available != widget.available) _schedule();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) => _schedule();

  void _schedule() {
    _tick?.cancel();
    _tick = Timer(const Duration(milliseconds: 500), _refresh);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _tick?.cancel();
    if (_published != null) unawaited(widget.publish(null, false, null));
    super.dispose();
  }

  Future<void> _refresh() async {
    if (!_active || _reading || _saving || _unavailable) return;
    final retry = _retryAt?.difference(clock.now());
    if (retry != null && retry > Duration.zero) {
      _tick = Timer(retry, _refresh);
      return;
    }
    _reading = true;
    try {
      _phone ??= await widget.phone();
      if (!_active || _phone != true) return;
      final current = _state ?? await widget.request(widget.uid, widget.connected ? 'assign' : 'read', widget.deviceId);
      if (!mounted || !_active || current == null || !current.matches(widget.deviceId)) return;
      final now = clock.now().toUtc();
      final age = now.difference(current.assignedAt);
      setState(() => _state = current);
      if (age >= FirstHour.day && _published != null) _surface(null, false, null);
      if (age >= const Duration(days: 7) || current.returned) return;
      if (age < FirstHour.day && current.startedAt == null) return;
      final conversations = context.read<ConversationProvider?>()?.conversations;
      final sample = await widget.measure(
          uid: widget.uid,
          deviceId: widget.deviceId,
          assignedAt: current.assignedAt,
          startedAt: current.startedAt,
          now: now,
          conversations: conversations ?? const []);
      if (!_active || sample == null || !identical(current, _state)) return;
      if (sample.progress > _progress) setState(() => _progress = sample.progress);
      final start = sample.returnedAt;
      if (start != null) {
        final result = await widget.request(widget.uid, 'return', widget.deviceId, returnedAt: start);
        if (mounted && result?.returned == true) setState(() => _state = result);
      }
    } on FirstHourRequestFailure catch (failure) {
      _unavailable = !failure.problem.retryable;
      _retryAt = clock.now().add(failure.problem.retryAfter ?? const Duration(minutes: 1));
      if (_unavailable && mounted) {
        if (_published != null) _surface(null, false, null);
        setState(() => _state = null);
      }
    } on Exception {
      // Retry on the next Home update without discarding confirmed progress.
    } finally {
      _reading = false;
      if (mounted && !_unavailable && _phone != false && _active && _state?.returned != true) {
        _tick?.cancel();
        final age = _state == null ? null : clock.now().difference(_state!.assignedAt);
        if (age == null || age < const Duration(days: 7)) {
          _tick = Timer(
              age != null && age < FirstHour.day ? const Duration(minutes: 1) : const Duration(minutes: 5), _refresh);
        }
      }
    }
  }

  Future<void> _decide(String action) async {
    if (_saving || !_active || _state?.decision != 'pending') return;
    setState(() {
      _saving = true;
      _failed = false;
    });
    try {
      final result = await widget.request(widget.uid, action, widget.deviceId);
      if (!mounted) return;
      if (result != null && result.matches(widget.deviceId) && result.decision != 'pending') {
        _state = result;
        _schedule();
      } else {
        _failed = true;
      }
    } on Exception {
      _failed = true;
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  void _surface(int? minutes, bool ready, DateTime? deadline) {
    if (_published == (minutes, ready)) return;
    _published = (minutes, ready);
    unawaited(widget.publish(minutes, ready, deadline));
  }

  @override
  Widget build(BuildContext context) {
    final state = _state;
    final now = clock.now().toUtc();
    if (state == null || !widget.available || !state.visible(now) || (!widget.connected && state.startedAt == null)) {
      return widget.fallback;
    }
    final recap = FirstHourRecap.watch(context, from: state.startedAt ?? state.firstPairedAt, until: now);
    final highlight = recap.highlight;
    if (state.startedAt == null) {
      final heading = context.dependOnInheritedWidgetOfExactType<HomePromptHeading>()?.heading;
      return Column(children: [
        if (heading != null) heading,
        Container(
            margin: HomeRowShell.homeMargin,
            padding: const EdgeInsets.all(20),
            decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: BorderRadius.circular(OmiRadius.xl)),
            child: Column(children: [
              if (highlight != null) ...[
                Text(
                    // omi-ux-allow: hardcoded-text -- English dev-only pilot
                    'FROM YOUR FIRST RECORDING',
                    style: OmiType.caption),
                HomePromptHeading(
                    heading: null,
                    child: HomeRowShell(
                        title: highlight,
                        titleMaxLines: 3,
                        subtitle: 'Open recording',
                        trailing: HomeRowShell.chevron(),
                        margin: HomeRowShell.listMargin,
                        onTap: () => recap.openSource(context))),
                const SizedBox(height: 16),
              ],
              Text(
                  // omi-ux-allow: hardcoded-text -- English dev-only pilot
                  'Wear Omi for 1 hour.\nGet your first recap.',
                  style: OmiType.title2,
                  textAlign: TextAlign.center),
              const SizedBox(height: 12),
              Text(
                  // omi-ux-allow: hardcoded-text -- English dev-only pilot
                  'Have one real conversation. Omi will pull out what’s worth remembering.',
                  style: OmiType.subhead,
                  textAlign: TextAlign.center),
              if (highlight == null)
                Image.asset('assets/images/omi-without-rope.webp', height: 126, excludeFromSemantics: true),
              const SizedBox(height: 12),
              Text(
                  // omi-ux-allow: hardcoded-text -- English dev-only pilot
                  'Time adds up across sessions.\nYour progress is saved if Omi disconnects.',
                  style: HomeRowShell.subtitleStyle,
                  textAlign: TextAlign.center),
              const SizedBox(height: 16),
              if (_failed)
                Text(
                    // omi-ux-allow: hardcoded-text -- English dev-only pilot
                    'Couldn’t save your choice. Try again.',
                    style: OmiType.footnote),
              OmiButton(
                  label: 'Start my first hour',
                  expand: true,
                  pill: true,
                  isLoading: _saving,
                  onPressed: _saving ? null : () => _decide('start')),
              OmiButton.tertiary(label: 'Not now', onPressed: _saving ? null : () => _decide('decline')),
            ])),
      ]);
    }
    final done = _progress >= FirstHour.goal;
    final ready = done && recap.hasHighlight;
    final minutes = _progress.inMinutes;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && identical(state, _state) && state.visible(clock.now())) {
        _surface(minutes, ready, state.assignedAt.add(FirstHour.day));
      }
    });
    final waiting = done && !ready && recap.processing;
    final note = done && !ready && !waiting;
    return HomeRowShell(
      title: ready
          ? 'Your first recap is ready'
          : waiting
              ? 'Preparing your first recap'
              : note
                  ? 'Tell Omi about tomorrow for 2 minutes'
                  : '$minutes of 60 min with Omi',
      titleMaxLines: 2,
      subtitle: ready
          ? 'Tap to see your recap.'
          : waiting
              ? 'Your recording is processing.'
              : note
                  ? 'A short voice note can help.'
                  : highlight ??
                      (widget.connected ? 'Wear Omi and have a conversation.' : 'Reconnect Omi to continue.'),
      subtitleMaxLines: 2,
      trailing: ready || note || recap.hasHighlight ? HomeRowShell.chevron() : null,
      onTap: ready
          ? () => recap.openRecap(context)
          : note
              ? () => recap.openFallback(context)
              : recap.hasHighlight
                  ? () => recap.openSource(context)
                  : null,
    );
  }
}
