import 'dart:async';

import 'package:flutter/material.dart';

import 'package:omi/ui/components/omi_nav_buttons.dart';
import 'package:omi/ui/omi_tokens.dart';

/// Shows a modal bottom sheet in the app's one sheet shell and returns its result.
///
/// The shell: [OmiColors.surface1] with 24pt top corners, the framework drag handle (36x4, which
/// screen readers can activate to dismiss), an optional title row with a trailing
/// [OmiCloseButton], bottom safe-area padding, and padding for the keyboard so text fields stay
/// visible. Content that does not fit scrolls if it is (or contains) a scrollable; wrap a long
/// `Column` in a `SingleChildScrollView`.
///
/// ```dart
/// final folder = await showOmiSheet<Folder>(
///   context: context,
///   title: l10n.moveToFolder,
///   builder: (context) => FolderPicker(...),
/// );
/// ```
///
/// Migrating an existing sheet: delete its hand-drawn handle, title row and close X, and pass its
/// title here. Sheets are dismissed by the X, a swipe down, or a tap on the scrim; set
/// [isDismissible]/[enableDrag] to false only while an irreversible operation runs. With both false
/// the sheet has no drag handle, since nothing would answer a swipe.
Future<T?> showOmiSheet<T>({
  required BuildContext context,
  required WidgetBuilder builder,
  String? title,
  bool showCloseButton = true,
  bool isScrollControlled = true,
  bool useSafeArea = true,
  bool isDismissible = true,
  bool enableDrag = true,
  bool useRootNavigator = false,
  EdgeInsetsGeometry padding = const EdgeInsets.symmetric(horizontal: OmiSpacing.md),
  RouteSettings? routeSettings,
}) {
  return showOmiSurfaceSheet<T>(
    context: context,
    isScrollControlled: isScrollControlled,
    useSafeArea: useSafeArea,
    isDismissible: isDismissible,
    enableDrag: enableDrag,
    showDragHandle: isDismissible || enableDrag,
    useRootNavigator: useRootNavigator,
    routeSettings: routeSettings,
    builder: (sheetContext) => OmiSheetScaffold(
      title: title,
      showCloseButton: showCloseButton,
      padding: padding,
      child: Builder(builder: builder),
    ),
  );
}

/// Shows a modal bottom sheet in the Omi shell (24pt top corners, framework drag handle) whose
/// [surface] follows the active appearance, and returns its result.
///
/// [showOmiSheet] uses this with its title row and close X. Call it directly only for a sheet that
/// draws its own header on a different surface, such as Settings on [OmiColors.surface0].
///
/// `showModalBottomSheet(backgroundColor: ...)` fixes the colour when the sheet opens, so a sheet
/// left open across a Light/Dark switch kept the old surface under content drawn in the new
/// palette. [OmiSheetRoute] reads [surface] again whenever the theme rebuilds the sheet.
///
/// Pass [showDragHandle] false for a sheet that cannot be dismissed (no drag, no scrim tap), where a
/// handle would promise a swipe that does nothing; [showOmiSheet] does this for you.
Future<T?> showOmiSurfaceSheet<T>({
  required BuildContext context,
  required WidgetBuilder builder,
  Color Function() surface = _surface1,
  bool isScrollControlled = true,
  bool useSafeArea = true,
  bool isDismissible = true,
  bool enableDrag = true,
  bool showDragHandle = true,
  bool useRootNavigator = false,
  RouteSettings? routeSettings,
}) {
  final navigator = Navigator.of(context, rootNavigator: useRootNavigator);
  final localizations = MaterialLocalizations.of(context);
  return navigator.push(
    OmiSheetRoute<T>(
      surface: surface,
      builder: builder,
      capturedThemes: InheritedTheme.capture(from: context, to: navigator.context),
      isScrollControlled: isScrollControlled,
      barrierLabel: localizations.scrimLabel,
      barrierOnTapHint: localizations.scrimOnTapHint(localizations.bottomSheetLabel),
      shape: const RoundedRectangleBorder(borderRadius: OmiRadius.sheetTop),
      clipBehavior: Clip.antiAlias,
      isDismissible: isDismissible,
      modalBarrierColor: Theme.of(context).bottomSheetTheme.modalBarrierColor,
      enableDrag: enableDrag,
      // Size (36x4) and colour come from the app theme's bottomSheetTheme (buildOmiTheme).
      showDragHandle: showDragHandle,
      settings: routeSettings,
      useSafeArea: useSafeArea,
    ),
  );
}

Color _surface1() => OmiColors.surface1;

/// A modal bottom sheet route whose background is [surface], read each time the sheet builds.
///
/// The framework route stores `backgroundColor` once; its page re-reads it whenever the theme
/// changes, so resolving the colour here keeps an open sheet on the current palette.
class OmiSheetRoute<T> extends ModalBottomSheetRoute<T> {
  OmiSheetRoute({
    required this.surface,
    required super.builder,
    required super.isScrollControlled,
    super.capturedThemes,
    super.barrierLabel,
    super.barrierOnTapHint,
    super.shape,
    super.clipBehavior,
    super.isDismissible,
    super.modalBarrierColor,
    super.enableDrag,
    super.showDragHandle,
    super.settings,
    super.useSafeArea,
  });

  final Color Function() surface;

  @override
  Color get backgroundColor => surface();

  /// Makes a swipe down respect a [PopScope] in the sheet, as a scrim tap and Back already do.
  ///
  /// The framework answers a closing swipe with `Navigator.pop`, which skips [PopScope]: a sheet
  /// could be swiped away in the middle of a charge, or with unsaved text. A swipe is told apart
  /// from the sheet closing itself by the animation, which the swipe already started backwards.
  @override
  bool didPop(T? result) {
    final swiped = switch (controller?.status) {
      AnimationStatus.reverse || AnimationStatus.dismissed => true,
      _ => false,
    };
    if (!swiped || popDisposition != RoutePopDisposition.doNotPop) return super.didPop(result);
    controller!.forward();
    scheduleMicrotask(() {
      if (isActive) onPopInvokedWithResult(false, result);
    });
    return false;
  }
}

/// The inside of an Omi sheet: optional title row with a trailing close X, the content, and the
/// bottom safe-area and keyboard insets.
///
/// [showOmiSheet] wraps its builder in this already. Use it directly only when a sheet must be
/// presented some other way (a `DraggableScrollableSheet`, a nested navigator) but should look
/// the same.
class OmiSheetScaffold extends StatelessWidget {
  const OmiSheetScaffold({
    super.key,
    required this.child,
    this.title,
    this.showCloseButton = true,
    this.onClose,
    this.padding = const EdgeInsets.symmetric(horizontal: OmiSpacing.md),
  });

  final Widget child;

  /// Sheet title (Title Case). Without a title and without a close button, no header is drawn.
  final String? title;

  final bool showCloseButton;

  /// Close action; defaults to popping the sheet.
  final VoidCallback? onClose;

  /// Padding around [child].
  final EdgeInsetsGeometry padding;

  @override
  Widget build(BuildContext context) {
    final hasHeader = title != null || showCloseButton;
    final largeText = MediaQuery.textScalerOf(context).scale(1) > 1.6;
    final keyboard = MediaQuery.viewInsetsOf(context).bottom;
    return Padding(
      padding: EdgeInsets.only(bottom: keyboard),
      child: SafeArea(
        top: false,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (hasHeader)
              Padding(
                padding: const EdgeInsetsDirectional.only(start: OmiSpacing.md, end: OmiSpacing.xxs),
                child: Row(
                  crossAxisAlignment: largeText ? CrossAxisAlignment.start : CrossAxisAlignment.center,
                  children: [
                    Expanded(
                      child: title == null
                          ? const SizedBox.shrink()
                          : Padding(
                              padding: EdgeInsets.symmetric(vertical: largeText ? OmiSpacing.xs : 0),
                              child: Semantics(
                                header: true,
                                child: Text(
                                  title!,
                                  style: OmiType.headline,
                                  maxLines: largeText ? null : 2,
                                  overflow: largeText ? null : TextOverflow.ellipsis,
                                ),
                              ),
                            ),
                    ),
                    if (showCloseButton) OmiCloseButton(onPressed: onClose, color: OmiColors.textSecondary),
                  ],
                ),
              ),
            Flexible(child: Padding(padding: padding, child: child)),
          ],
        ),
      ),
    );
  }
}
