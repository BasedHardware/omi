// Android on-device transcription: the speech model chooser (Auto by transcription language, or one
// specific sherpa-onnx model) and the labels the settings and setup rows show for that choice.
import 'dart:async';

import 'package:flutter/material.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/on_device/on_device_components.dart';
import 'package:omi/services/on_device/asr_model_catalog.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/on_device/sherpa_on_device_model.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';

/// The languages a model covers, for its choice card.
String asrModelCoverage(AppLocalizations l10n, AsrModelId id) {
  switch (id) {
    case AsrModelId.parakeetV3:
      return l10n.onDeviceModelParakeetBody;
    case AsrModelId.senseVoice:
      return l10n.onDeviceModelSenseVoiceBody;
    case AsrModelId.whisperSmall:
      return l10n.onDeviceModelWhisperSmallBody;
    case AsrModelId.whisperBase:
      return l10n.onDeviceModelWhisperBaseBody;
  }
}

/// "Auto (Parakeet v3)" or the picked model's name, for a settings value.
String asrModelChoiceLabel(AppLocalizations l10n, {required String picked, required AsrChoice? choice}) {
  final name = choice?.spec?.displayName;
  if (name == null) return l10n.onDeviceModelUnsupported;
  return picked == asrModelAuto ? l10n.onDeviceModelAutoValue(name) : name;
}

/// Opens the model chooser when this phone uses a downloadable Android model.
Future<void> openOnDeviceModelChoice(BuildContext context, {OnDeviceTranscriptionController? controller}) =>
    routeToPage(context, OnDeviceModelChoicePage(controller: controller));

/// Android: Auto (by transcription language, recommended) or one specific speech model, each with
/// its languages and download size. Small-memory phones see only the models they can run.
class OnDeviceModelChoicePage extends StatefulWidget {
  const OnDeviceModelChoicePage({super.key, this.controller});

  final OnDeviceTranscriptionController? controller;

  @override
  State<OnDeviceModelChoicePage> createState() => _OnDeviceModelChoicePageState();
}

class _OnDeviceModelChoicePageState extends State<OnDeviceModelChoicePage> {
  OnDeviceTranscriptionController get _controller => widget.controller ?? OnDeviceTranscriptionController.instance;

  @override
  void initState() {
    super.initState();
    unawaited(_controller.model.refresh());
  }

  Future<void> _pick(SherpaOnDeviceModel model, AsrDevice device, String value) async {
    final settings = _controller.settings;
    if (settings.asrModel == value) return;
    final next = chooseAsrModel(language: model.choice?.language ?? '', picked: value, device: device).spec;
    final current = model.choice?.spec;
    if (next != null && current != null && next.id != current.id && model.status.isInstalled) {
      final l10n = context.l10n;
      final confirmed = await showOmiConfirm(
        context,
        title: l10n.onDeviceModelSwitchTitle,
        message: l10n.onDeviceModelSwitchMessage(next.displayName, onDeviceSizeLabel(l10n, next.sizeBytes)),
        confirmLabel: l10n.onDeviceModelSwitch,
      );
      if (!confirmed) return;
    }
    await _controller.updateSettings(settings.copyWith(asrModel: value));
    await model.choiceChanged();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return Scaffold(
      appBar: OmiPageBar(leading: const OmiBackButton(), title: Text(l10n.onDeviceSpeechModel)),
      body: SafeArea(
        top: false,
        child: ListenableBuilder(
          listenable: Listenable.merge([_controller, _controller.model]),
          builder: (context, _) {
            final model = _controller.model;
            final device = model is SherpaOnDeviceModel ? model.device : null;
            if (model is! SherpaOnDeviceModel || device == null) {
              return const Center(child: OmiSpinner());
            }
            final picked = _controller.settings.asrModel;
            final language = model.choice?.language ?? '';
            final auto = chooseAsrModel(language: language, picked: asrModelAuto, device: device).spec;
            Widget card(
                    {required Key key,
                    required String value,
                    required String title,
                    required String body,
                    required AsrModelSpec? spec,
                    String? badge}) =>
                Padding(
                  padding: const EdgeInsets.only(bottom: OmiSpacing.sm),
                  child: OnDeviceChoiceCard(
                    key: key,
                    title: title,
                    badge: badge,
                    body: body,
                    meta:
                        spec == null ? null : l10n.onDeviceModelDownloadSize((spec.sizeBytes / (1024 * 1024)).round()),
                    selected: picked == value,
                    onSelected: () => unawaited(_pick(model, device, value)),
                  ),
                );
            return ListView(
              padding: const EdgeInsets.fromLTRB(OmiSpacing.lg, OmiSpacing.xs, OmiSpacing.lg, OmiSpacing.lg),
              children: [
                Text(l10n.onDeviceModelChoiceBody,
                    style: OmiType.callout.copyWith(color: OmiColors.textSecondary, height: 1.4)),
                const SizedBox(height: OmiSpacing.md),
                if (!device.runsLargeModels) ...[
                  OnDeviceFactRow(icon: Icons.memory, text: l10n.onDeviceModelLowMemory),
                  const SizedBox(height: OmiSpacing.sm),
                ],
                if (auto != null)
                  card(
                    key: const Key('on_device_model_choice_auto'),
                    value: asrModelAuto,
                    title: l10n.onDeviceModelAuto,
                    badge: l10n.paywallRecommended,
                    body: l10n.onDeviceModelAutoBody(auto.displayName),
                    spec: auto,
                  ),
                for (final spec in pickableAsrModels(device))
                  card(
                    key: Key('on_device_model_choice_${spec.id.name}'),
                    value: spec.id.name,
                    title: spec.displayName,
                    body: asrModelCoverage(l10n, spec.id),
                    spec: spec,
                  ),
              ],
            );
          },
        ),
      ),
    );
  }
}
