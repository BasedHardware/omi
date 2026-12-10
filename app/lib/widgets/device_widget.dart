import 'package:flutter/material.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/assets.gen.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/widgets/ambient_motion.dart';

class DeviceAnimationWidget extends StatefulWidget {
  final bool animatedBackground;
  final double sizeMultiplier;
  final bool isConnected;
  final String? deviceName;
  final DeviceType? deviceType;
  final String? modelNumber;

  const DeviceAnimationWidget({
    super.key,
    this.sizeMultiplier = 1.0,
    this.animatedBackground = true,
    this.isConnected = false,
    this.deviceName,
    this.deviceType,
    this.modelNumber,
  });

  @override
  State<DeviceAnimationWidget> createState() => _DeviceAnimationWidgetState();
}

class _DeviceAnimationWidgetState extends State<DeviceAnimationWidget>
    with TickerProviderStateMixin, WidgetsBindingObserver {
  late final AnimationController _controller;
  late final Animation<double> _animation;

  @override
  void initState() {
    super.initState();
    _controller = AnimationController(duration: const Duration(milliseconds: 2000), vsync: this);
    _animation = Tween<double>(begin: 1, end: 0.8).animate(_controller);
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _sync();
  }

  @override
  void didUpdateWidget(DeviceAnimationWidget oldWidget) {
    super.didUpdateWidget(oldWidget);
    _sync();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _sync(lifecycle: state);
  }

  /// The blob is a large image. It scales on vsync only while this screen asked
  /// for it and the app is in front. A still device picture schedules nothing.
  void _sync({AppLifecycleState? lifecycle}) {
    final allow = widget.animatedBackground && ambientMotionAllowed(context, lifecycle: lifecycle);
    if (allow) {
      if (!_controller.isAnimating) _controller.repeat(reverse: true);
      return;
    }
    _controller.stop();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      height: MediaQuery.sizeOf(context).height <= 700 ? 220 * widget.sizeMultiplier : 340 * widget.sizeMultiplier,
      child: Center(
        child: Stack(
          alignment: Alignment.center,
          children: [
            widget.animatedBackground
                ? RepaintBoundary(
                    child: AnimatedBuilder(
                      animation: _animation,
                      builder: (context, child) {
                        return Transform.scale(scale: _animation.value, child: child);
                      },
                      child: Image.asset(
                        Assets.images.blob.path,
                        height: (MediaQuery.sizeOf(context).height <= 700 ? 360 : 390) * widget.sizeMultiplier,
                        width: (MediaQuery.sizeOf(context).height <= 700 ? 360 : 390) * widget.sizeMultiplier,
                        cacheHeight:
                            ((MediaQuery.sizeOf(context).height <= 700 ? 360 : 390) * widget.sizeMultiplier).round(),
                        cacheWidth:
                            ((MediaQuery.sizeOf(context).height <= 700 ? 360 : 390) * widget.sizeMultiplier).round(),
                      ),
                    ),
                  )
                : const SizedBox.shrink(),
            _buildDeviceImage(),
          ],
        ),
      ),
    );
  }

  Widget _buildDeviceImage() {
    final pixelRatio = MediaQuery.of(context).devicePixelRatio;
    final double imageHeight = (MediaQuery.sizeOf(context).height <= 700 ? 130 : 160) * widget.sizeMultiplier;
    final double imageWidth = (MediaQuery.sizeOf(context).height <= 700 ? 130 : 160) * widget.sizeMultiplier;

    // Special handling for Omi device with connection indicator
    if ((widget.deviceType == DeviceType.omi || DeviceUtils.isDefaultOmiName(widget.deviceName)) &&
        !widget.isConnected) {
      return Stack(
        alignment: Alignment.center,
        children: [
          // Base image
          Image.asset(
            Assets.images.omiWithoutRopeTurnedOff.path,
            height: imageHeight,
            width: imageWidth,
            cacheHeight: (imageHeight * pixelRatio).round(),
            cacheWidth: (imageWidth * pixelRatio).round(),
          ),
          // Blue light overlay when connected TODO: improve this or just use the image itself
          AnimatedOpacity(
            opacity: widget.isConnected ? 1.0 : 0.0,
            duration: const Duration(milliseconds: 300),
            child: Container(
              width: imageWidth * 0.06,
              height: imageHeight * 0.06,
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                color: Colors.blue.withValues(alpha: 0.8),
                boxShadow: [BoxShadow(color: Colors.blue.withValues(alpha: 0.5), blurRadius: 8, spreadRadius: 2)],
              ),
            ),
          ),
        ],
      );
    }

    return Image.asset(
      DeviceUtils.getDeviceImagePathWithState(
        deviceType: widget.deviceType,
        modelNumber: widget.modelNumber,
        deviceName: widget.deviceName,
        isConnected: widget.isConnected,
      ),
      height: imageHeight,
      width: imageWidth,
      cacheHeight: (imageHeight * pixelRatio).round(),
      cacheWidth: (imageWidth * pixelRatio).round(),
    );
  }
}
