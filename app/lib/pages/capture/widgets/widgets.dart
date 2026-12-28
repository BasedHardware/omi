import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/home/firmware_update.dart';
import 'package:omi/pages/home/omiglass_ota_update.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/widgets/conversation_photo_image.dart';
import 'package:omi/widgets/photos_grid.dart';
import 'package:omi/widgets/transcript.dart';

/// A Home prompt row (Teach Omi your voice, Update firmware): the Home row shape with the prompt's
/// icon in the tile, its label, and a chevron; a dot marks a setup step still to do.
class HomePromptCardRow extends StatelessWidget {
  const HomePromptCardRow({
    super.key,
    required this.icon,
    required this.label,
    required this.onTap,
    this.subtitle,
    this.badge = false,
    this.onDismiss,
    this.tile,
  });

  final IconData icon;

  /// Replaces [icon]'s tile, for a prompt about one product that shows that product's own logo.
  final Widget? tile;
  final String label;

  /// One quiet line under the label, for a prompt that needs to say what it is.
  final String? subtitle;
  final VoidCallback onTap;
  final bool badge;
  final VoidCallback? onDismiss;

  @override
  Widget build(BuildContext context) {
    return HomeRowShell(
      tile: tile ?? HomeRowTile(child: Icon(icon, size: 20, color: OmiColors.textPrimary)),
      title: label,
      subtitle: subtitle,
      semanticsLabel: subtitle == null ? label : '$label, $subtitle',
      actionTrailing: onDismiss != null,
      onDismiss: onDismiss,
      // A prompt with a second line says an amount: at the largest text sizes both lines wrap, not cut.
      titleMaxLines: onDismiss == null ? 1 : (subtitle == null ? 2 : 3),
      subtitleMaxLines: 3,
      trailing: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (badge) ...[
            Icon(Icons.fiber_manual_record, color: OmiColors.accent, size: 10),
            const SizedBox(width: OmiSpacing.xs),
          ],
          if (onDismiss == null)
            HomeRowShell.chevron()
          else
            OmiIconButton(
              key: const ValueKey('home-setup-dismiss'),
              label: MaterialLocalizations.of(context).closeButtonTooltip,
              icon: const Icon(Icons.close_rounded, size: 18),
              color: OmiColors.textTertiary,
              onPressed: onDismiss,
            ),
        ],
      ),
      onTap: onTap,
    );
  }
}

/// Whether [device] is an OmiGlass, whose firmware updates over its own OTA page.
bool isOmiGlassDevice(BtDevice? device) =>
    device?.type == DeviceType.openglass || (device?.name.toLowerCase().contains('glass') ?? false);

/// Opens the firmware update for the paired device: OmiGlass's OTA page, or the Omi update page.
void openFirmwareUpdate(BuildContext context, DeviceProvider provider) {
  PlatformManager.instance.analytics.pageOpened('Update Firmware Memories');
  if (isOmiGlassDevice(provider.pairedDevice)) {
    routeToPage(
      context,
      OmiGlassOtaUpdate(device: provider.pairedDevice, latestFirmwareDetails: provider.latestOmiGlassFirmwareDetails),
      fullWindow: true,
    );
  } else {
    routeToPage(context, FirmwareUpdate(device: provider.pairedDevice), fullWindow: true);
  }
}

class PhotosPreviewWidget extends StatelessWidget {
  final List<ConversationPhoto> photos;
  final String? conversationId;
  const PhotosPreviewWidget({super.key, required this.photos, this.conversationId});

  @override
  Widget build(BuildContext context) {
    // Show the last 3 photos, newest first.
    final displayPhotos = photos.length > 3 ? photos.sublist(photos.length - 3) : photos;
    final resolvedConversationId = conversationId ?? context.read<CaptureProvider>().topConversationId;
    return SizedBox(
      height: 80,
      child: Row(
        mainAxisAlignment: MainAxisAlignment.start,
        children: displayPhotos.reversed.map((photo) {
          return Flexible(
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 2.0),
              child: AspectRatio(
                aspectRatio: 800 / 600,
                child: ClipRRect(
                  borderRadius: OmiRadius.smAll,
                  child: ConversationPhotoImage(
                    photo: photo,
                    conversationId: resolvedConversationId,
                    fit: BoxFit.cover,
                  ),
                ),
              ),
            ),
          );
        }).toList(),
      ),
    );
  }
}

getTranscriptWidget(
  bool conversationCreating,
  List<TranscriptSegment> segments,
  List<ConversationPhoto> photos,
  BtDevice? btDevice, {
  bool horizontalMargin = true,
  bool topMargin = true,
  bool canDisplaySeconds = true,
  bool isConversationDetail = false,
  bool unresolvedSpeakers = false,
  double bottomMargin = 100.0,
  Function(String, int)? editSegment,
  List<String> taggingSegmentIds = const [],
  String searchQuery = '',
  int currentResultIndex = -1,
  VoidCallback? onTapWhenSearchEmpty,
  Function(TranscriptSegment)? onSegmentTap,
  Function(int)? onEditSegmentText,
  Key? transcriptKey,
  bool followLatest = false,
  String? conversationId,
  TranscriptScrollState? scrollState,
  double jumpToLatestButtonBottom = 16,
  int contentVersion = 0,
  String layoutIdentity = 'transcript',
  List<Widget> leadingItems = const [],
  List<String> leadingItemIds = const [],
  Widget? trailingItem,
  TranscriptSegmentBuilder? segmentBuilder,
  void Function(TranscriptSegment segment)? onConfirmSpeakerLabel,
  void Function(TranscriptSegment segment)? onRejectSpeakerLabel,
  DateTime? startedAt,
  String? currentSegmentId,
  ValueListenable<String?>? highlightedSegment,
  String? followTargetSegmentId,
  bool followCurrentSegment = false,
  int playbackFollowRequest = 0,
  VoidCallback? onUserScroll,
  ValueChanged<TranscriptSegment>? onTopVisibleSegmentChanged,
  Set<String>? selectedSegmentIds,
  ValueChanged<TranscriptSegment>? onToggleSegmentSelection,
  void Function(TranscriptSegment segment, Offset globalPosition, Rect lineRect)? onSegmentLongPress,
}) {
  if (conversationCreating) {
    return const Padding(
      padding: EdgeInsets.only(top: 80),
      child: Center(child: OmiSpinner()),
    );
  }

  final bool showPhotos = photos.isNotEmpty;
  final bool showTranscript = segments.isNotEmpty || trailingItem != null;

  Widget buildPhotos() {
    return PhotosGridComponent(photos: photos, conversationId: conversationId);
  }

  Widget buildTranscriptSegments() {
    return TranscriptWidget(
      key: transcriptKey,
      segments: segments,
      unresolvedSpeakers: unresolvedSpeakers,
      horizontalMargin: horizontalMargin,
      topMargin: topMargin,
      canDisplaySeconds: canDisplaySeconds,
      isConversationDetail: isConversationDetail,
      bottomMargin: bottomMargin,
      editSegment: editSegment,
      taggingSegmentIds: taggingSegmentIds,
      searchQuery: searchQuery,
      currentResultIndex: currentResultIndex,
      onTapWhenSearchEmpty: onTapWhenSearchEmpty,
      onSegmentTap: onSegmentTap,
      onEditSegmentText: onEditSegmentText,
      followLatest: followLatest,
      scrollState: scrollState,
      jumpToLatestButtonBottom: jumpToLatestButtonBottom,
      contentVersion: contentVersion,
      layoutIdentity: layoutIdentity,
      leadingItems: leadingItems,
      leadingItemIds: leadingItemIds,
      trailingItem: trailingItem,
      segmentBuilder: segmentBuilder,
      onConfirmSpeakerLabel: onConfirmSpeakerLabel,
      onRejectSpeakerLabel: onRejectSpeakerLabel,
      startedAt: startedAt,
      currentSegmentId: currentSegmentId,
      highlightedSegment: highlightedSegment,
      followTargetSegmentId: followTargetSegmentId,
      followCurrentSegment: followCurrentSegment,
      playbackFollowRequest: playbackFollowRequest,
      onUserScroll: onUserScroll,
      onTopVisibleSegmentChanged: onTopVisibleSegmentChanged,
      selectedSegmentIds: selectedSegmentIds,
      onToggleSegmentSelection: onToggleSegmentSelection,
      onSegmentLongPress: onSegmentLongPress,
    );
  }

  if (showPhotos && showTranscript) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        SizedBox(height: 250, child: buildPhotos()),
        Expanded(child: buildTranscriptSegments()),
      ],
    );
  }

  if (showPhotos) {
    return buildPhotos();
  }

  if (showTranscript) {
    return buildTranscriptSegments();
  }
  return const SizedBox.shrink();
}

getLiteTranscriptWidget(List<TranscriptSegment> segments, List<ConversationPhoto> photos, BtDevice? btDevice) {
  return Column(
    children: [
      if (photos.isNotEmpty) PhotosPreviewWidget(photos: photos),
      if (photos.isNotEmpty && segments.isNotEmpty) const SizedBox(height: 8),
      if (segments.isNotEmpty) LiteTranscriptWidget(segments: segments),
    ],
  );
}
