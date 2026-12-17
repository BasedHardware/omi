import 'package:flutter/widgets.dart';

import 'package:provider/provider.dart';

import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/quick_actions_service.dart';
import 'package:omi/utils/enums.dart';

/// Home Screen shortcuts depend only on whether a device is connected and
/// whether capture is muted. Capture notifies on metrics and transcript
/// updates; those must not call through to the shortcut publisher.
class HomeShortcutProjection {
  ({bool connected, bool muted})? _last;

  void remember({required bool connected, required bool muted}) {
    _last = (connected: connected, muted: muted);
  }

  /// True when the published shortcut set would change.
  bool changed({required bool connected, required bool muted}) {
    final next = (connected: connected, muted: muted);
    if (next == _last) return false;
    _last = next;
    return true;
  }
}

/// Listens to capture and device state and refreshes shortcuts only when the
/// projection in [HomeShortcutProjection] changes.
class HomeShortcutListener extends StatefulWidget {
  const HomeShortcutListener({super.key, required this.child, this.onUpdate});

  final Widget child;

  /// Test seam. Production calls [QuickActionsService.updateShortcuts].
  final void Function(BuildContext context)? onUpdate;

  @override
  State<HomeShortcutListener> createState() => _HomeShortcutListenerState();
}

class _HomeShortcutListenerState extends State<HomeShortcutListener> {
  final HomeShortcutProjection _projection = HomeShortcutProjection();
  DeviceProvider? _device;
  CaptureProvider? _capture;
  bool _attached = false;

  @override
  void initState() {
    super.initState();
    // HomePage.initialize is scheduled from the parent initState, so it runs
    // before this callback and the first publication is already done.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      _bind();
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (!_attached) return;
    _bind();
  }

  bool _muted(CaptureProvider capture) => capture.recordingState == RecordingState.pause;

  void _bind() {
    final device = context.read<DeviceProvider>();
    final capture = context.read<CaptureProvider>();
    if (_attached && identical(device, _device) && identical(capture, _capture)) {
      return;
    }
    _detachListeners();
    _device = device;
    _capture = capture;
    final connected = device.isConnected;
    final muted = _muted(capture);
    // The first bind matches what initialize() just published. A later provider
    // identity publishes only when that pair actually differs.
    final publish = _attached && _projection.changed(connected: connected, muted: muted);
    if (!_attached) _projection.remember(connected: connected, muted: muted);
    // omi-perf-allow: unselected-provider-listener -- returns immediately when (connected, muted) shortcut key is unchanged
    device.addListener(_onChanged);
    // omi-perf-allow: unselected-provider-listener -- returns immediately when (connected, muted) shortcut key is unchanged
    capture.addListener(_onChanged);
    _attached = true;
    if (!publish || !mounted) return;
    final update = widget.onUpdate ?? QuickActionsService.instance.updateShortcuts;
    update(context);
  }

  void _onChanged() {
    final device = _device;
    final capture = _capture;
    if (!mounted || device == null || capture == null) return;
    if (!_projection.changed(
      connected: device.isConnected,
      muted: _muted(capture),
    )) {
      return;
    }
    final update = widget.onUpdate ?? QuickActionsService.instance.updateShortcuts;
    update(context);
  }

  void _detachListeners() {
    _device?.removeListener(_onChanged);
    _capture?.removeListener(_onChanged);
  }

  void _detach() {
    _detachListeners();
    _device = null;
    _capture = null;
    _attached = false;
  }

  @override
  void dispose() {
    _detach();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.child;
}
