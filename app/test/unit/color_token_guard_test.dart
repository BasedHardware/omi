import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

/// Colour comes from `lib/ui/omi_tokens.dart` (David, 2026-12-01: Omi is monochrome and colour only
/// means state). This guard stops new hard-coded colours: a `Color(0x…)` literal or a Material hue
/// (`Colors.red`, `Colors.orangeAccent`, `Colors.grey.shade500`) outside the token file.
/// `Color.fromARGB` and `Color.fromRGBO` count too. `Colors.white`, `Colors.black` and
/// `Colors.transparent` are allowed.
///
/// [_ceiling] is a ratchet: the files that still hold such colours, with how many. A file may go
/// down but never up, and no new file may appear. The ceiling is exact: when a file drops, its number
/// must drop with it in the same change, so the list never holds spare room for a new colour.
/// Some entries are meant to stay: Wrapped 2025 is a one-off campaign, the onboarding animations
/// draw the pendant, and third-party brand marks (Google, Asana, LinkedIn) keep their own colours.
const Map<String, int> _ceiling = {
  'lib/backend/schema/conversation.dart': 1,
  'lib/backend/schema/folder.dart': 1,
  'lib/backend/schema/person.dart': 8,
  'lib/main.dart': 3,
  'lib/pages/action_items/widgets/action_item_shimmer_widget.dart': 3,
  'lib/pages/action_items/widgets/task_row_parts.dart': 1,
  'lib/pages/announcements/announcement_dialog.dart': 1,
  'lib/pages/announcements/feature_screen.dart': 1,
  'lib/pages/apps/app_detail/widgets/review_avatar.dart': 8,
  'lib/pages/apps/widgets/action_fields_widget.dart': 2,
  'lib/pages/apps/widgets/capabilities_chips_widget.dart': 1,
  'lib/pages/apps/widgets/category_section.dart': 1,
  'lib/pages/apps/widgets/notification_scopes_chips_widget.dart': 1,
  'lib/pages/apps/widgets/popular_apps_section.dart': 1,
  'lib/pages/apps/widgets/prompt_text_field.dart': 5,
  'lib/pages/chat/widgets/chat_composer_parts.dart': 4,
  'lib/pages/chat/widgets/message_action_bar.dart': 2,
  'lib/pages/chat/widgets/typing_indicator.dart': 2,
  'lib/pages/conversation_detail/page.dart': 1,
  'lib/pages/conversation_detail/widgets/name_speaker_sheet.dart': 6,
  'lib/pages/conversation_detail/widgets/summarized_apps_sheet.dart': 6,
  'lib/pages/conversations/wal_item_detail/wal_item_detail_page.dart': 10,
  'lib/pages/conversations/widgets/conversation_list_item.dart': 1,
  'lib/pages/conversations/widgets/create_folder_sheet.dart': 10,
  'lib/pages/conversations/widgets/device_download_meter.dart': 2,
  'lib/pages/conversations/widgets/device_storage_card.dart': 2,
  'lib/pages/conversations/widgets/sync_step_bar.dart': 1,
  'lib/pages/conversations/widgets/synced_conversation_list_item.dart': 1,
  'lib/pages/memories/widgets/memory_graph_page.dart': 6,
  'lib/pages/onboarding/interactive_device_onboarding/steps/double_press_config_step.dart': 3,
  'lib/pages/onboarding/interactive_device_onboarding/steps/power_cycle_step.dart': 8,
  'lib/pages/onboarding/interactive_device_onboarding/steps/single_press_step.dart': 5,
  'lib/pages/onboarding/interactive_device_onboarding/widgets/double_tap_demo_animation.dart': 7,
  'lib/pages/paywall/outline_paywall_page.dart': 10,
  'lib/pages/paywall/trial_paywall_page.dart': 23,
  'lib/pages/settings/apple_health_detail_page.dart': 1,
  'lib/pages/settings/chat_apps/imessage_connect_sheet.dart': 4,
  'lib/pages/settings/daily_summary_detail_page.dart': 3,
  'lib/pages/settings/integrations_page.dart': 3,
  'lib/pages/settings/task_integrations_page.dart': 7,
  'lib/pages/settings/usage_page.dart': 9,
  'lib/pages/settings/widgets/plans/plans_hero.dart': 3,
  'lib/pages/settings/widgets/usage/usage_chart.dart': 4,
  'lib/pages/settings/wrapped_2025_page.dart': 37,
  'lib/pages/settings/wrapped_2025_share_templates.dart': 24,
  'lib/services/account_cutover/account_cutover_blocking_gate.dart': 1,
  'lib/ui/feedback/omi_feedback.dart': 1,
  'lib/ui/omi_theme.dart': 1,
  'lib/utils/logger.dart': 1,
  'lib/utils/responsive/responsive_helper.dart': 16,
  'lib/utils/ui_guidelines.dart': 8,
  'lib/widgets/capture_sources.dart': 1,
  'lib/widgets/conversation_photo_image.dart': 1,
  'lib/widgets/device_widget.dart': 2,
  'lib/widgets/footer_glass.dart': 6,
  'lib/widgets/media_viewer_page.dart': 2,
  'lib/widgets/omi_map_preview.dart': 2,
  'lib/widgets/photos_grid.dart': 1,
  'lib/widgets/shimmer_with_timeout.dart': 2,
  'lib/widgets/waveform_painter.dart': 3,
  'lib/widgets/waveform_section.dart': 1,
};

final _hardCoded = RegExp(
    r'Color\(0x[0-9A-Fa-f]{8}\)|Color\.from(?:ARGB|RGBO)\(|(?<![A-Za-z_])Colors\.(?!white\b|black\b|transparent\b)[a-zA-Z]+');

void main() {
  test('no new hard-coded colours outside the token file', () {
    final found = <String, int>{};
    for (final entity in Directory('lib').listSync(recursive: true)) {
      if (entity is! File) continue;
      final path = entity.path.replaceAll(r'\', '/');
      if (!path.endsWith('.dart') || path.endsWith('.g.dart') || path.endsWith('.gen.dart')) continue;
      if (path == 'lib/ui/omi_tokens.dart') continue;
      var count = 0;
      for (final line in entity.readAsLinesSync()) {
        if (line.trimLeft().startsWith('//')) continue;
        count += _hardCoded.allMatches(line).length;
      }
      if (count > 0) found[path] = count;
    }

    final over = <String>[];
    found.forEach((path, count) {
      final allowed = _ceiling[path] ?? 0;
      if (count > allowed) over.add('$path: $count hard-coded colours (allowed $allowed)');
    });
    _ceiling.forEach((path, allowed) {
      final count = found[path] ?? 0;
      if (count < allowed) over.add('$path: $count hard-coded colours; lower its ceiling to $count');
    });
    expect(over, isEmpty,
        reason: 'Use OmiColors from lib/ui/omi_tokens.dart: a status token for state, '
            'OmiColors.categorical for categories, neutrals for everything else.');
  });
}
