import 'dart:async';
import 'dart:io';
import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/cupertino.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:intl/intl.dart';
import 'package:path_provider/path_provider.dart';
import 'package:provider/provider.dart';
import 'package:share_plus/share_plus.dart';
import 'package:omi/utils/share_sheet.dart';
import 'package:omi/utils/share_links.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/user_usage.dart';
import 'package:omi/pages/held_audio/held_audio_cards.dart';
import 'package:omi/pages/held_audio/held_audio_views.dart';
import 'package:omi/pages/paywall/code_check_page.dart';
import 'package:omi/pages/settings/fair_use_page.dart';
import 'package:omi/pages/settings/payment_webview_page.dart';
import 'package:omi/pages/settings/transcription/cloud_balance.dart';
import 'package:omi/pages/settings/transcription_settings_page.dart';
import 'package:omi/pages/paywall/paywall_router.dart';
import 'package:omi/pages/settings/widgets/plans_sheet.dart';
import 'package:omi/pages/settings/widgets/plans/contextual_plans.dart';
import 'package:omi/pages/settings/widgets/usage/usage_chart.dart';
import 'package:omi/pages/settings/widgets/usage/usage_stat_tile.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/pages/settings/widgets/plans/plan_display_name.dart';
import 'package:omi/services/experiments/stripe_plan_portal_gate.dart';
import 'package:omi/services/wals/sync_rate_limit_reconciliation.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/billing_price.dart';
import 'package:omi/utils/other/temp.dart';

class UsagePage extends StatefulWidget {
  final bool showUpgradeDialog;

  /// Surface id used when [showUpgradeDialog] opens the plans sheet.
  /// The usage-page upgrade button always reports `usage_page`.
  final String paywallSource;
  @visibleForTesting
  final bool debugSkipFetch;
  @visibleForTesting
  final DateTime? debugNow;
  @visibleForTesting
  final int? debugTooltipIndex;

  /// Skip the paywall experiment and open the plans sheet itself: the web variant's fallback
  /// path, so a dead page never loops back into itself.
  final bool forceNativePaywall;
  const UsagePage({
    super.key,
    this.showUpgradeDialog = false,
    this.paywallSource = 'usage_page',
    this.forceNativePaywall = false,
    this.debugSkipFetch = false,
    this.debugNow,
    this.debugTooltipIndex,
  });

  @override
  State<UsagePage> createState() => _UsagePageState();
}

class _UsagePageState extends State<UsagePage> with TickerProviderStateMixin, WidgetsBindingObserver {
  late TabController _tabController;
  final List<GlobalKey> _screenshotKeys = List.generate(4, (_) => GlobalKey());
  final GlobalKey _shareButtonKey = GlobalKey();
  UsageMetric _selectedMetric = UsageMetric.words;
  late AnimationController _waveController;
  late AnimationController _notesController;
  late AnimationController _arrowController;
  late Animation<double> _arrowAnimation;
  String selectedPlan = 'yearly'; // 'yearly' or 'monthly'
  Map<String, dynamic>? _fairUseStatus;

  Future<void> _loadFairUseStatus() async {
    try {
      final result = await getFairUseStatus();
      // Reconcile the rate-limit cooldown regardless of widget mount state.
      reconcileSyncRateLimitWithFairUseStatus(result);
      if (mounted && result != null) {
        setState(() => _fairUseStatus = result);
      }
    } catch (_) {
      // Silently ignore — banner simply won't appear
    }
  }

  Future<void> _loadAvailablePlans() async {
    final provider = context.read<UsageProvider>();
    await provider.loadAvailablePlans();
  }

  Future<void> _shareUsage() async {
    // Capture context-dependent values before async gaps
    final l10n = context.l10n;
    final provider = context.read<UsageProvider>();
    final localeName = l10n.localeName;
    final sharePeriod = _getPeriodForIndex(_tabController.index);

    final captureContext = _screenshotKeys[_tabController.index].currentContext;
    if (captureContext == null || !mounted) return;
    final RenderRepaintBoundary boundary = captureContext.findRenderObject() as RenderRepaintBoundary;
    final ui.Image image = await boundary.toImage(pixelRatio: 3.0);
    if (!mounted) return;

    // Load logo
    final ByteData logoData = await rootBundle.load('assets/images/herologo.png');
    final ui.Codec codec = await ui.instantiateImageCodec(logoData.buffer.asUint8List());
    final ui.FrameInfo fi = await codec.getNextFrame();
    final ui.Image logoImage = fi.image;

    final recorder = ui.PictureRecorder();
    final canvas = Canvas(recorder);

    // Draw the original image
    canvas.drawImage(image, Offset.zero, Paint());

    // Prepare the watermark text
    final textPainter = TextPainter(
      text: TextSpan(
        text: 'omi.me',
        style: TextStyle(
          color: OmiColors.textPrimary.withValues(alpha: 0.8),
          fontSize: 14 * 3.0, // Scale font size with pixelRatio
          fontWeight: FontWeight.w600,
        ),
      ),
      textDirection: ui.TextDirection.ltr,
    );
    textPainter.layout();

    // Define sizes and padding
    const double logoHeight = 20 * 3.0; // Scaled logo height
    final double logoWidth = (logoImage.width / logoImage.height) * logoHeight;
    const double padding = 4 * 3.0;
    final double totalWatermarkWidth = logoWidth + padding + textPainter.width;
    final double totalWatermarkHeight = logoHeight > textPainter.height ? logoHeight : textPainter.height;

    // Position and draw the watermark at the bottom right
    final double xPos = image.width - totalWatermarkWidth - (16 * 3.0);
    final double yPos = image.height - totalWatermarkHeight - (16 * 3.0);

    // Draw logo
    final logoRect = Rect.fromLTWH(xPos, yPos + (totalWatermarkHeight - logoHeight) / 2, logoWidth, logoHeight);
    canvas.drawImageRect(
      logoImage,
      Rect.fromLTWH(0, 0, logoImage.width.toDouble(), logoImage.height.toDouble()),
      logoRect,
      Paint(),
    );

    // Draw text
    textPainter.paint(
      canvas,
      Offset(xPos + logoWidth + padding, yPos + (totalWatermarkHeight - textPainter.height) / 2),
    );

    // Convert the canvas to a new image and then to bytes
    final watermarkedImage = await recorder.endRecording().toImage(image.width, image.height);
    final ByteData? byteData = await watermarkedImage.toByteData(format: ui.ImageByteFormat.png);
    if (byteData == null) {
      if (mounted) OmiFeedback.error(context, l10n.wrappedFailedToShare);
      return;
    }
    final Uint8List pngBytes = byteData.buffer.asUint8List();

    final tempDir = await getTemporaryDirectory();
    final file = await File('${tempDir.path}/omi_usage.png').create();
    await file.writeAsBytes(pngBytes);

    final period = _getPeriodForIndex(_tabController.index);
    UsageStats? stats;
    String periodTitle = l10n.today;
    switch (period) {
      case 'today':
        stats = provider.todayUsage;
        periodTitle = l10n.today;
        break;
      case 'monthly':
        stats = provider.monthlyUsage;
        periodTitle = l10n.thisMonth;
        break;
      case 'yearly':
        stats = provider.yearlyUsage;
        periodTitle = l10n.thisYear;
        break;
      case 'all_time':
        stats = provider.allTimeUsage;
        periodTitle = l10n.allTime;
        break;
    }

    final numberFormatter = NumberFormat.decimalPattern(localeName);

    String shareText;
    final baseText = l10n.shareStatsMessage;

    if (stats != null) {
      final transcriptionMinutes = (stats.transcriptionSeconds / 60).round();
      final List<String> funStats = [];

      if (transcriptionMinutes > 0) {
        funStats.add(l10n.shareStatsListened(numberFormatter.format(transcriptionMinutes)));
      }
      if (stats.wordsTranscribed > 0) {
        funStats.add(l10n.shareStatsWords(numberFormatter.format(stats.wordsTranscribed)));
      }
      if (stats.insightsGained > 0) {
        funStats.add(l10n.shareStatsInsights(numberFormatter.format(stats.insightsGained)));
      }
      if (stats.memoriesCreated > 0) {
        funStats.add(l10n.shareStatsMemories(numberFormatter.format(stats.memoriesCreated)));
      }

      if (funStats.isNotEmpty) {
        String periodText;
        if (periodTitle == l10n.today) {
          periodText = l10n.sharePeriodToday;
        } else if (periodTitle == l10n.thisMonth) {
          periodText = l10n.sharePeriodMonth;
        } else if (periodTitle == l10n.thisYear) {
          periodText = l10n.sharePeriodYear;
        } else if (periodTitle == l10n.allTime) {
          periodText = l10n.sharePeriodAllTime;
        } else {
          periodText = l10n.omiHas;
        }
        shareText = '$baseText\n\n$periodText\n${funStats.join('\n')}';
      } else {
        shareText = baseText;
      }
    } else {
      shareText = baseText;
    }

    final outcome = await SharePlus.instance.share(
      ShareParams(
        files: [XFile(file.path)],
        subject: periodTitle.isEmpty ? null : periodTitle,
        text: shareText.isEmpty ? null : shareText,
        sharePositionOrigin: shareSheetOrigin(_shareButtonKey),
      ),
    );
    final targetApp = outcome.status == ShareResultStatus.success ? shareTargetApp(outcome.raw) : null;
    PlatformManager.instance.analytics.track(
      'Usage Stats Shared',
      properties: {
        'period': sharePeriod,
        'share_status': outcome.status.name,
        if (targetApp != null) 'target_app': targetApp,
      },
    );
  }

  String _getPeriodForIndex(int index) {
    switch (index) {
      case 0:
        return 'today';
      case 1:
        return 'monthly';
      case 2:
        return 'yearly';
      case 3:
        return 'all_time';
      default:
        return 'today';
    }
  }

  void _handleTabSelection() {
    if (mounted) setState(() {});
    if (_tabController.indexIsChanging) {
      return;
    }
    unawaited(_fetchPeriodIfNeeded(_getPeriodForIndex(_tabController.index)));
  }

  Future<void> _fetchPeriodIfNeeded(String period) async {
    final provider = context.read<UsageProvider>();
    await provider.refreshUsageTimeZone();
    if (!mounted) return;
    if (!_hasCachedUsage(provider, period)) {
      await provider.fetchUsageStats(period: period);
    }
  }

  bool _hasCachedUsage(UsageProvider provider, String period) => switch (period) {
        'today' => provider.todayUsage != null,
        'monthly' => provider.monthlyUsage != null,
        'yearly' => provider.yearlyUsage != null,
        'all_time' => provider.allTimeUsage != null,
        _ => false,
      };

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      unawaited(_refreshActivePeriodOnResume());
    }
  }

  Future<void> _refreshActivePeriodOnResume() async {
    final provider = context.read<UsageProvider>();
    final previousZone = provider.usageTimeZone;
    await provider.refreshUsageTimeZone();
    if (!mounted) return;
    final period = _getPeriodForIndex(_tabController.index);
    if (previousZone != provider.usageTimeZone || !_hasCachedUsage(provider, period)) {
      await provider.fetchUsageStats(period: period);
    }
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _tabController = TabController(length: 4, vsync: this);
    _tabController.addListener(_handleTabSelection);
    _waveController = AnimationController(duration: const Duration(milliseconds: 18000), vsync: this)..repeat();
    _notesController = AnimationController(duration: const Duration(milliseconds: 36000), vsync: this)..repeat();

    _arrowController = AnimationController(duration: const Duration(milliseconds: 600), vsync: this)
      ..repeat(reverse: true);

    _arrowAnimation = Tween<double>(
      begin: 0,
      end: 4,
    ).animate(CurvedAnimation(parent: _arrowController, curve: Curves.easeInOut));

    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (widget.debugSkipFetch) return;
      context.read<UsageProvider>().fetchUsageStats(period: 'today');
      context.read<UsageProvider>().fetchSubscription();
      _loadAvailablePlans();
      _loadFairUseStatus();
      if (widget.showUpgradeDialog && context.read<UsageProvider>().showSubscriptionUI) {
        // The opener already emitted Paywall Opened with this source.
        _showPlansSheet(source: widget.paywallSource, trackOpen: false);
      }
    });
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _tabController.removeListener(_handleTabSelection);
    _tabController.dispose();
    _waveController.dispose();
    _notesController.dispose();
    _arrowController.dispose();
    super.dispose();
  }

  Widget _periodSegment(String label) => SizedBox(
        height: 44,
        child: Center(
          child: FittedBox(
            fit: BoxFit.scaleDown,
            child: Text(
              label,
              maxLines: 1,
              style: OmiType.footnote.copyWith(fontWeight: FontWeight.w600),
              textScaler: MediaQuery.textScalerOf(context).clamp(maxScaleFactor: 1.4),
            ),
          ),
        ),
      );

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: OmiPageBar(
        leading: const OmiBackButton(),
        // Matches the "Plan & Usage" row that opens this page.
        title: Text(context.l10n.planAndUsage),
        actions: [
          OmiIconButton(
            key: _shareButtonKey,
            icon: const FaIcon(FontAwesomeIcons.solidShareFromSquare, size: 20),
            label: context.l10n.share,
            onPressed: _shareUsage,
          ),
        ],
        bottom: PreferredSize(
          preferredSize: const Size.fromHeight(60),
          child: Padding(
            padding: const EdgeInsets.fromLTRB(OmiSpacing.md, 2, OmiSpacing.md, 8),
            child: SizedBox(
              width: double.infinity,
              child: CupertinoSlidingSegmentedControl<int>(
                groupValue: _tabController.index,
                backgroundColor: OmiColors.surface1,
                thumbColor: OmiColors.surface3,
                onValueChanged: (index) {
                  if (index != null) _tabController.animateTo(index);
                },
                children: {
                  0: _periodSegment(context.l10n.today),
                  1: _periodSegment(context.l10n.usageMonth),
                  2: _periodSegment(context.l10n.usageYear),
                  3: _periodSegment(context.l10n.usageAll),
                },
              ),
            ),
          ),
        ),
      ),
      body: Consumer<UsageProvider>(
        builder: (context, provider, child) {
          final hasAnyData = provider.todayUsage != null ||
              provider.monthlyUsage != null ||
              provider.yearlyUsage != null ||
              provider.allTimeUsage != null;

          if (!hasAnyData) {
            // Plan management is independent of usage (including its first load and retries).
            return CustomScrollView(
              slivers: [
                SliverPadding(
                  padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.md, OmiSpacing.md, 0),
                  sliver: SliverToBoxAdapter(child: _buildSubscriptionInfo(context, provider)),
                ),
                SliverToBoxAdapter(child: _buildFairUseBanner()),
                SliverFillRemaining(
                  hasScrollBody: false,
                  child: provider.isLoading
                      ? const OmiLoadingState()
                      : provider.error != null
                          ? OmiErrorState(
                              message: provider.error!,
                              onRetry: () => provider.fetchUsageStats(period: _getPeriodForIndex(_tabController.index)),
                            )
                          : _buildEmptyState(),
                ),
              ],
            );
          }

          return TabBarView(
            controller: _tabController,
            children: [
              _buildUsageListView(provider.todayUsage, provider.todayHistory, 'today', _screenshotKeys[0], provider),
              _buildUsageListView(
                provider.monthlyUsage,
                provider.monthlyHistory,
                'monthly',
                _screenshotKeys[1],
                provider,
              ),
              _buildUsageListView(provider.yearlyUsage, provider.yearlyHistory, 'yearly', _screenshotKeys[2], provider),
              _buildUsageListView(
                provider.allTimeUsage,
                provider.allTimeHistory,
                'all_time',
                _screenshotKeys[3],
                provider,
              ),
            ],
          );
        },
      ),
    );
  }

  Widget _buildSubscriptionInfo(BuildContext context, UsageProvider provider) {
    final sub = provider.subscription?.subscription;
    if (sub == null || !provider.showSubscriptionUI) return const SizedBox.shrink();

    final isPaid = sub.plan.isPaid;
    // Billing can outlive paid access. Play setup describes new sales, not who bills this plan.
    final stripe = sub.hasRecurringStripeSubscription && !sub.prepaid && StripePlanPortalGate.enabled;
    // A declined charge reads as Free. Its open invoice is paid in the portal; checkout would refuse a new plan.
    // A Google Play build never asks for a payment outside Play.
    final declined = stripe && !isPaid && !provider.buysThroughPlay ? provider.subscription!.paymentIssue : null;
    final manageLink = stripe && declined == null;
    // The backend's name for the plan ("Plus", "Operator", …); "Free Plan" for the free tier.
    final planLabel = currentPlanDisplayName(context, provider.subscription);

    // Where a free account's audio is transcribed now: the cloud while a new Omi's week is open, then
    // this phone. Nothing to claim on a phone that has no speech engine.
    final where = cloudWindowThroughLine(context, provider.subscription) ??
        (phoneKeptEngineState(OnDeviceTranscriptionController.instance) == PhoneKeptEngineState.unsupported
            ? null
            : context.l10n.onDeviceTranscribedOnPhone);

    final badge = isPaid
        ? Container(
            padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm, vertical: OmiSpacing.xxs),
            decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.pillAll),
            child: Text(planLabel, style: OmiType.footnote.copyWith(fontWeight: FontWeight.w700)),
          )
        : Text(planLabel, style: OmiType.headline);
    final managePlan = Semantics(
      button: true,
      child: InkWell(
        onTap: () => _showPlansSheet(source: 'usage_page', trackOpen: true),
        borderRadius: OmiRadius.smAll,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 44),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Flexible(
                child: Text(
                  stripe ? context.l10n.paywallPlans : context.l10n.managePlan,
                  style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
                ),
              ),
              const SizedBox(width: OmiSpacing.xxs),
              Icon(Icons.chevron_right, color: OmiColors.textSecondary, size: 20),
            ],
          ),
        ),
      ),
    );

    return Container(
      margin: const EdgeInsets.only(bottom: OmiSpacing.sm),
      padding: EdgeInsets.fromLTRB(
        OmiSpacing.md,
        isPaid ? OmiSpacing.xs : OmiSpacing.md,
        OmiSpacing.md,
        isPaid || manageLink ? OmiSpacing.xs : OmiSpacing.md,
      ),
      decoration: BoxDecoration(
        color: OmiColors.surface1,
        borderRadius: OmiRadius.lgAll,
        border: Border.all(color: OmiColors.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          // At the accessibility text sizes the badge and Manage Plan stack, so the plan name is not
          // squeezed to one letter per line.
          if (isPaid && MediaQuery.textScalerOf(context).scale(1) >= 1.6)
            Column(crossAxisAlignment: CrossAxisAlignment.start, children: [badge, managePlan])
          else
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Flexible(child: badge),
                if (isPaid) managePlan,
              ],
            ),
          if (!isPaid) ...[
            if (where != null) ...[
              const SizedBox(height: OmiSpacing.xxs),
              Text(where, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
            ],
          ],
          if (declined != null) ...[
            const SizedBox(height: OmiSpacing.md),
            _buildPaymentDeclined(context, provider, declined),
            const SizedBox(height: OmiSpacing.md),
            OmiButton(
              key: const Key('update_payment_method'),
              label: context.l10n.updatePaymentMethod,
              expand: true,
              maxLines: null,
              onPressed: () => _openStripePlan(
                provider,
                provider.accountSession,
                sub.stripeSubscriptionId!,
                title: context.l10n.managePaymentMethod,
              ),
            ),
          ] else if (!isPaid) ...[
            const SizedBox(height: OmiSpacing.md),
            OmiButton(
              label: context.l10n.upgrade,
              labelStyle: OmiType.callout.copyWith(fontFamily: 'Roboto', fontWeight: FontWeight.w600),
              expand: true,
              onPressed: () => _showPlansSheet(source: 'usage_page', trackOpen: true),
            ),
          ],
          if (manageLink)
            Semantics(
              button: true,
              child: InkWell(
                key: const Key('manage_subscription'),
                onTap: provider.isPaymentLoading
                    ? null
                    : () => _openStripePlan(
                          provider,
                          provider.accountSession,
                          sub.stripeSubscriptionId!,
                          title: context.l10n.playManageSubscription,
                        ),
                borderRadius: OmiRadius.smAll,
                child: ConstrainedBox(
                  constraints: const BoxConstraints(minHeight: 44),
                  child: Center(
                    heightFactor: 1,
                    child: provider.isPaymentLoading
                        ? const OmiSpinner(size: OmiSpinnerSize.small)
                        : Text(
                            context.l10n.playManageSubscription,
                            textAlign: TextAlign.center,
                            style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
                          ),
                  ),
                ),
              ),
            ),
        ],
      ),
    );
  }

  /// The same words as Home's payment row ([PaymentIssueRow]).
  Widget _buildPaymentDeclined(BuildContext context, UsageProvider provider, PaymentIssue issue) {
    final l10n = context.l10n;
    final planName = planDisplayName(issue.plan, provider.subscription!.availablePlans, l10n);
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Icon(Icons.credit_card_off_outlined, size: 20, color: OmiColors.danger),
        const SizedBox(width: OmiSpacing.sm),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(l10n.paymentDeclinedTitle, style: OmiType.subhead.copyWith(fontWeight: FontWeight.w600)),
              const SizedBox(height: OmiSpacing.xxs),
              Text(
                issue.isTrialChargeDeclined ? l10n.trialChargeDeclinedMessage : l10n.paymentDeclinedMessage(planName),
                style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
              ),
            ],
          ),
        ),
      ],
    );
  }

  Future<void> _openStripePlan(
    UsageProvider provider,
    int session,
    String subscriptionId, {
    required String title,
  }) async {
    bool stillCurrent() {
      if (!mounted || context.read<UsageProvider>() != provider || provider.accountSession != session) return false;
      final sub = provider.subscription?.subscription;
      return provider.showSubscriptionUI &&
          StripePlanPortalGate.enabled &&
          sub != null &&
          !sub.billedByPlay &&
          !sub.prepaid &&
          sub.stripeSubscriptionId == subscriptionId;
    }

    if (!stillCurrent()) return;
    // The authenticated endpoint selects the customer. Never pass a customer or subscription ID.
    final url = (await provider.openCustomerPortal())?['url'];
    if (!mounted || !stillCurrent()) return;
    final uri = url == null ? null : Uri.tryParse(url);
    if (uri == null || uri.scheme != 'https' || uri.host != 'billing.stripe.com') {
      OmiFeedback.error(
        context,
        context.l10n.couldNotOpenPaymentSettings,
        actionLabel: context.l10n.tryAgain,
        onAction: () => _openStripePlan(provider, session, subscriptionId, title: title),
      );
      return;
    }
    await routeToPage(
        context,
        PaymentWebViewPage(
          checkoutUrl: url!,
          title: title,
          portalSession: session,
        ));
    if (stillCurrent()) await provider.fetchSubscription(fresh: true);
  }

  Future<void> _showPlansSheet({required String source, required bool trackOpen}) async {
    if (!context.read<UsageProvider>().showSubscriptionUI) {
      return;
    }
    if (!widget.forceNativePaywall && await PaywallRouter.openVariant(context, source: source, trackOpen: trackOpen)) {
      return;
    }
    if (!mounted) return;
    if (context.read<UsageProvider>().codePending && (await CodeCheckPage.holdsOffer(context) || !mounted)) return;
    if (trackOpen) {
      final plan = context.read<UsageProvider>().subscription?.subscription.plan.wireName ?? 'unknown';
      PlatformManager.instance.analytics.paywallOpened(source, currentPlan: plan);
    }
    final title = await plansSheetTitle(context);
    if (!mounted || !context.read<UsageProvider>().showSubscriptionUI) return;
    showOmiSheet(
      context: context,
      title: title,
      padding: EdgeInsets.zero,
      builder: (context) => PlansSheet(
        waveController: _waveController,
        notesController: _notesController,
        arrowController: _arrowController,
        arrowAnimation: _arrowAnimation,
        analyticsSource: source,
      ),
    );
  }

  Widget _buildFairUseBanner() {
    if (_fairUseStatus == null) return const SizedBox.shrink();
    final rawStage = _fairUseStatus!['stage'];
    final stage = rawStage is String ? rawStage : 'none';
    if (stage == 'none') return const SizedBox.shrink();

    Color dotColor;
    String stageLabel;
    switch (stage) {
      case 'warning':
        dotColor = OmiColors.warning;
        stageLabel = context.l10n.fairUseStageWarning;
        break;
      case 'throttle':
        dotColor = Colors.orange.shade400;
        stageLabel = context.l10n.fairUseStageThrottle;
        break;
      case 'restrict':
        dotColor = OmiColors.danger;
        stageLabel = context.l10n.fairUseStageRestrict;
        break;
      default:
        return const SizedBox.shrink();
    }

    return GestureDetector(
      key: const Key('fair_use_banner_tap'),
      onTap: () {
        routeToPage(context, const FairUsePage());
      },
      child: Container(
        margin: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xs, OmiSpacing.md, 0),
        constraints: const BoxConstraints(minHeight: 44),
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        decoration: BoxDecoration(color: dotColor.withValues(alpha: 0.08), borderRadius: OmiRadius.mdAll),
        child: Row(
          children: [
            Container(
              key: const Key('fair_use_dot'),
              width: 8,
              height: 8,
              decoration: BoxDecoration(color: dotColor, shape: BoxShape.circle),
            ),
            const SizedBox(width: 10),
            Expanded(
              child: Text(
                context.l10n.fairUseBannerStatus(stageLabel),
                style: OmiType.footnote.copyWith(color: dotColor, fontWeight: FontWeight.w500),
              ),
            ),
            Icon(Icons.chevron_right, color: dotColor, size: 18),
          ],
        ),
      ),
    );
  }

  Widget _buildEmptyState() {
    return OmiEmptyState(
      icon: Icons.insights_outlined,
      title: context.l10n.noActivityYet,
      message: context.l10n.startConversationToSeeInsights,
    );
  }

  Widget _buildUsageListView(
    UsageStats? stats,
    List<UsageHistoryPoint>? history,
    String period,
    GlobalKey key,
    UsageProvider provider,
  ) {
    Future<void> onRefresh() async {
      await Future.wait([provider.fetchUsageStats(period: period), provider.fetchSubscription(), _loadFairUseStatus()]);
    }

    final l10n = context.l10n;
    final format = NumberFormat.decimalPattern(l10n.localeName);
    final zero = stats == null ||
        (stats.transcriptionSeconds == 0 &&
            stats.wordsTranscribed == 0 &&
            stats.insightsGained == 0 &&
            stats.memoriesCreated == 0);
    return RefreshIndicator(
      onRefresh: onRefresh,
      child: RepaintBoundary(
        key: key,
        child: Container(
          color: OmiColors.surface0,
          child: ListView(
            key: Key('usage_scroll_$period'),
            physics: const AlwaysScrollableScrollPhysics(),
            padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.md, OmiSpacing.md, OmiSpacing.xl),
            children: [
              _buildSubscriptionInfo(context, provider),
              const BudgetUpsellBanner(),
              _buildFairUseBanner(),
              if (stats == null && !provider.isLoading && provider.error != null)
                OmiErrorState(message: provider.error!, onRetry: () => provider.fetchUsageStats(period: period))
              else if (stats == null)
                const OmiLoadingState()
              else if (zero)
                _buildEmptyState()
              else ...[
                const SizedBox(height: OmiSpacing.xs),
                GridView.count(
                  key: const Key('usage_stat_grid'),
                  shrinkWrap: true,
                  physics: const NeverScrollableScrollPhysics(),
                  crossAxisCount: 2,
                  // A share of the width, but never less than the label, the number and their padding need: that
                  // cut them on a small phone and at large text sizes.
                  mainAxisExtent: math.max(
                    (MediaQuery.sizeOf(context).width - 2 * OmiSpacing.md - OmiSpacing.sm) / 2 / 1.7,
                    44 + MediaQuery.textScalerOf(context).scale(54),
                  ),
                  mainAxisSpacing: OmiSpacing.sm,
                  crossAxisSpacing: OmiSpacing.sm,
                  children: [
                    UsageStatTile(
                      label: l10n.usageListened,
                      value: formatUsageDuration(stats.transcriptionSeconds),
                      exactValue: '${format.format((stats.transcriptionSeconds / 60).round())} ${l10n.minutes}',
                      color: Colors.blue.shade300,
                    ),
                    UsageStatTile(
                      label: l10n.usageWordsHeard,
                      value: formatUsageCount(stats.wordsTranscribed, l10n.localeName),
                      exactValue: format.format(stats.wordsTranscribed),
                      color: Colors.green.shade300,
                    ),
                    UsageStatTile(
                      label: l10n.usageTasksNotes,
                      value: formatUsageCount(stats.insightsGained, l10n.localeName),
                      exactValue: format.format(stats.insightsGained),
                      color: Colors.orange.shade300,
                    ),
                    UsageStatTile(
                      label: l10n.memories,
                      value: formatUsageCount(stats.memoriesCreated, l10n.localeName),
                      exactValue: format.format(stats.memoriesCreated),
                      color: _memoriesColor,
                    ),
                  ],
                ),
                if (history != null && history.isNotEmpty) ...[
                  const SizedBox(height: OmiSpacing.sm),
                  UsageChart(
                    history: history,
                    period: period,
                    metric: _selectedMetric,
                    now: widget.debugNow,
                    debugTooltipIndex: widget.debugTooltipIndex,
                    onMetricChanged: (value) => setState(() => _selectedMetric = value),
                  ),
                ],
              ],
              if (stats != null) _buildTranscriptionAllowance(provider.subscription),
              // Audio kept on this phone and audio waiting in the cloud (SCA-6157 C).
              const HeldAudioSection(),
              const SaveLiveHoursRow(),
              if (stats != null && provider.chatQuotaUnit != null && period == 'monthly') ...[
                const SizedBox(height: OmiSpacing.sm),
                _buildChatQuotaLine(context, provider),
              ],
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildTranscriptionAllowance(UserSubscriptionResponse? subscription) {
    if (subscription == null) return const SizedBox.shrink();
    final balance = cloudBalanceOutsidePlan(context, subscription);
    final allowance = subscription.transcriptionAllowance;
    final limit = subscription.transcriptionSecondsLimit;
    final Widget content;
    if (balance != null) {
      content = Text(balance, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary));
    } else if (limit > 0 &&
        subscription.hasMonthlyCloudMinutes &&
        (allowance == null || allowance.remainingSeconds != null)) {
      content = _MinutesMeter(usedSeconds: subscription.transcriptionSecondsUsed, limitSeconds: limit);
    } else {
      return const SizedBox.shrink();
    }
    return Container(
      margin: const EdgeInsets.only(top: OmiSpacing.sm),
      padding: const EdgeInsets.all(OmiSpacing.md),
      decoration: BoxDecoration(
        color: OmiColors.surface1,
        borderRadius: OmiRadius.lgAll,
        border: Border.all(color: OmiColors.border),
      ),
      child: content,
    );
  }

  Widget _buildChatQuotaLine(BuildContext context, UsageProvider provider) {
    final sub = provider.subscription;
    if (sub == null) return const SizedBox.shrink();

    final l10n = context.l10n;
    final numberFormatter = NumberFormat.decimalPattern(l10n.localeName);
    final used = sub.chatQuotaUsed;

    final String value;
    String? usageText;
    String? displayText;
    double percentage = 0.0;

    if (sub.chatQuotaUnit == 'cost_usd' && (provider.playBilledPurchaser || sub.subscription.billedByPlay)) {
      // Google Play readers see the share of their allowance, never a US$ amount.
      final limit = sub.subscription.limits.chatCostUsdPerMonth;
      percentage = limit != null && limit > 0 ? (used / limit).clamp(0.0, 1.0) : 0.0;
      value = NumberFormat.percentPattern(l10n.localeName).format(percentage);
      displayText = value;
    } else if (sub.chatQuotaUnit == 'cost_usd') {
      value = formatBillingPrice((used * 100).round(), 'usd');
      final limit = sub.subscription.limits.chatCostUsdPerMonth;
      if (limit != null && limit > 0) {
        final formattedLimit = formatBillingPrice((limit * 100).round(), 'usd');
        usageText = l10n.chatUsedOfLimitCompute(value, formattedLimit);
        displayText = '$value / $formattedLimit';
        percentage = (used / limit).clamp(0.0, 1.0);
      }
    } else {
      value = '${numberFormatter.format(used.toInt())} ${l10n.chatTitle}';
      final limit = sub.subscription.limits.chatQuestionsPerMonth;
      if (limit != null && limit > 0) {
        usageText = l10n.chatUsedOfLimitMessages(numberFormatter.format(used.toInt()), numberFormatter.format(limit));
        displayText = '${numberFormatter.format(used.toInt())} / ${numberFormatter.format(limit)}';
        percentage = (used / limit).clamp(0.0, 1.0);
      }
    }

    return Semantics(
      label: '${l10n.usageChatThisMonth}, ${usageText ?? value}',
      child: Container(
        padding: const EdgeInsets.all(OmiSpacing.md),
        decoration: BoxDecoration(
          color: OmiColors.surface1,
          borderRadius: OmiRadius.lgAll,
          border: Border.all(color: OmiColors.border),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    l10n.usageChatThisMonth,
                    style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
                  ),
                ),
                Text(displayText ?? value, maxLines: 1, style: OmiType.footnote),
              ],
            ),
            if (usageText != null) ...[
              const SizedBox(height: OmiSpacing.xs),
              LinearProgressIndicator(
                value: percentage,
                backgroundColor: OmiColors.surface3,
                valueColor: AlwaysStoppedAnimation<Color>(Colors.blue.shade300),
                minHeight: 4,
                borderRadius: OmiRadius.pillAll,
              ),
            ],
          ],
        ),
      ),
    );
  }
}

/// Series colour for memories; pink keeps the chart off the brand-banned hues (INV-UI-1).
final Color _memoriesColor = Colors.pink.shade200;

class _MinutesMeter extends StatelessWidget {
  const _MinutesMeter({required this.usedSeconds, required this.limitSeconds});

  final int usedSeconds;
  final int limitSeconds;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final used = (usedSeconds / 60).round();
    final limit = (limitSeconds / 60).round();
    final ratio = (usedSeconds / limitSeconds).clamp(0.0, 1.0);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          l10n.minsUsedThisMonth(NumberFormat.decimalPattern(l10n.localeName).format(used), limit),
          style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
        ),
        const SizedBox(height: OmiSpacing.xs),
        LinearProgressIndicator(
          value: ratio,
          backgroundColor: OmiColors.surface3,
          valueColor: AlwaysStoppedAnimation<Color>(Colors.blue.shade300),
          minHeight: 4,
          borderRadius: OmiRadius.pillAll,
        ),
        if (ratio >= .8) ...[
          const SizedBox(height: OmiSpacing.xs),
          if (ratio >= 1)
            _OnDeviceHint(
              before: '${l10n.premiumMinutesUsed} ',
              link: l10n.setupOnDevice,
              after: ' ${l10n.forUnlimitedFreeTranscription}',
            )
          else
            _OnDeviceHint(
              before: '${l10n.premiumMinsLeft(limit - used)} ',
              link: l10n.onDevice,
              after: ' ${l10n.alwaysAvailable}',
            ),
        ],
      ],
    );
  }
}

/// A sentence with an underlined link to on-device transcription settings.
class _OnDeviceHint extends StatelessWidget {
  const _OnDeviceHint({required this.before, required this.link, required this.after});

  final String before;
  final String link;
  final String after;

  @override
  Widget build(BuildContext context) {
    final style = OmiType.caption.copyWith(color: OmiColors.textTertiary);
    return Semantics(
      link: true,
      child: InkWell(
        onTap: () => routeToPage(context, const TranscriptionSettingsPage()),
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 44),
          child: Align(
            alignment: Alignment.centerLeft,
            child: Text.rich(
              TextSpan(
                children: [
                  TextSpan(text: before, style: style),
                  TextSpan(
                    text: link,
                    style: style.copyWith(color: OmiColors.textSecondary, decoration: TextDecoration.underline),
                  ),
                  TextSpan(text: after, style: style),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
