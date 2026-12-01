import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/widgets/extensions/string.dart';

/// The name a summary source goes by: Omi for its own summary ([appId] null), otherwise the
/// template's name.
String summarySourceName(ConversationDetailProvider provider, String? appId, AppLocalizations l10n) {
  if (appId == null) return l10n.omiAppName;
  final selected = provider.selectedAppForReprocessing;
  final app = provider.findAppById(appId) ?? (selected?.id == appId ? selected : null);
  return app?.name.decodeString ?? l10n.unknownApp;
}

/// The saved "Make this my default" template, when it still resolves to an app.
String? resolvedDefaultSummaryTemplateId(ConversationDetailProvider provider) {
  final id = provider.defaultSummaryTemplateAppId;
  if (id == null || provider.findAppById(id) == null) return null;
  return id;
}

/// Starts a summary with [appId]'s template, remembering a template as last used. Null is Omi:
/// the request forces Omi's own notes, so a server preferred template never runs in its place.
Future<void> startSummary(ConversationDetailProvider provider, String? appId) async {
  if (provider.loadingReprocessConversation) return;
  if (appId != null) {
    final app = provider.findAppById(appId);
    if (app != null) provider.setSelectedAppForReprocessing(app);
    provider.trackLastUsedSummarizationApp(appId);
  }
  await provider.reprocessConversation(appId: appId, forceOmi: appId == null);
}

/// The one progress surface while a summary is being written: "Summarizing with <source>…" over
/// a skeleton of the summary it will replace.
class SummaryGeneratingState extends StatelessWidget {
  const SummaryGeneratingState({super.key});

  @override
  Widget build(BuildContext context) {
    final provider = context.watch<ConversationDetailProvider>();
    final label =
        context.l10n.summarySummarizingWith(summarySourceName(provider, provider.reprocessingAppId, context.l10n));
    Widget bar(double widthFactor, {double height = 14}) => FractionallySizedBox(
          widthFactor: widthFactor,
          alignment: Alignment.centerLeft,
          child: Container(
            height: height,
            decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.smAll),
          ),
        );

    return Semantics(
      key: const Key('summary_generating_state'),
      liveRegion: true,
      label: label,
      child: ExcludeSemantics(
        child: Padding(
          padding: const EdgeInsets.only(top: OmiSpacing.xs, bottom: OmiSpacing.xl),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  const OmiSpinner(size: OmiSpinnerSize.small),
                  const SizedBox(width: OmiSpacing.sm),
                  Expanded(
                    child: Text(label, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
                  ),
                ],
              ),
              const SizedBox(height: OmiSpacing.xl),
              bar(0.45, height: 20),
              const SizedBox(height: OmiSpacing.md),
              bar(1),
              const SizedBox(height: OmiSpacing.xs),
              bar(0.92),
              const SizedBox(height: OmiSpacing.xs),
              bar(0.7),
              const SizedBox(height: OmiSpacing.xl),
              bar(0.35, height: 18),
              const SizedBox(height: OmiSpacing.md),
              bar(0.85),
              const SizedBox(height: OmiSpacing.xs),
              bar(0.6),
            ],
          ),
        ),
      ),
    );
  }
}
