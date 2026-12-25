import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/schema/phone_call.dart';
import 'package:omi/pages/phone_calls/active_call_page.dart';
import 'package:omi/providers/phone_call_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/pages/phone_calls/call_duration_format.dart';

/// Slim bar shown at the top of non-home tabs when a call is active.
/// Tapping it navigates to the full [ActiveCallPage].
class ActiveCallTopBar extends StatelessWidget {
  const ActiveCallTopBar({super.key});

  @override
  Widget build(BuildContext context) {
    return Consumer<PhoneCallProvider>(
      builder: (context, provider, _) {
        bool isCallInProgress = provider.callState == PhoneCallState.active ||
            provider.callState == PhoneCallState.connecting ||
            provider.callState == PhoneCallState.ringing;

        if (!isCallInProgress) return const SizedBox.shrink();

        String timeStr = formatPhoneCallDuration(provider.callDuration);

        String displayName = provider.contactName ?? provider.remoteNumber ?? '';

        return GestureDetector(
          onTap: () {
            PlatformManager.instance.analytics.track('Phone Call Top Bar Tapped');
            routeToPage(context, const ActiveCallPage());
          },
          child: Container(
            width: double.infinity,
            padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: 10),
            // The in-call green is state (a call is live), as in the system call bar. Black on it
            // keeps text legible (white on this green is under 2:1).
            color: OmiColors.success,
            child: Row(
              children: [
                ExcludeSemantics(child: Icon(Icons.phone_in_talk, color: OmiColors.onAccent, size: 16)),
                const SizedBox(width: OmiSpacing.xs),
                Expanded(
                  child: Text(
                    displayName,
                    style: OmiType.subhead.copyWith(color: OmiColors.onAccent, fontWeight: FontWeight.w600),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
                Text(
                  timeStr,
                  style: OmiType.subhead.copyWith(color: OmiColors.onAccent, fontWeight: FontWeight.w500),
                ),
                const SizedBox(width: 6),
                ExcludeSemantics(child: Icon(Icons.keyboard_arrow_up, color: OmiColors.onAccent, size: 18)),
              ],
            ),
          ),
        );
      },
    );
  }
}
