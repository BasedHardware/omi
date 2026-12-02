// Observe exhausted allowance UI after composition. Eligibility comes from the
// existing subscription snapshot, and rows can share a latch per presentation.
import 'package:flutter/widgets.dart';

import 'package:omi/models/subscription.dart';
import 'package:omi/pages/conversations/home/home_row_render_observer.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/platform/platform_manager.dart';

AllowanceBlockShownReason? allowanceExhaustionReason(UserSubscriptionResponse? subscription) {
  return switch (subscription?.transcriptionAllowance?.reason) {
    'plan_allowance_exhausted' => AllowanceBlockShownReason.planAllowanceExhausted,
    'usage_budget_exhausted' => AllowanceBlockShownReason.usageBudgetExhausted,
    _ => null,
  };
}

/// Share this across rows that represent one block when scrolled into view.
class AllowanceBlockPresentation {
  bool _reported = false;
}

class AllowanceBlockObservation extends StatefulWidget {
  const AllowanceBlockObservation({
    super.key,
    required this.subscription,
    required this.source,
    required this.child,
    this.presentation,
    this.isVisible,
  });

  final UserSubscriptionResponse? subscription;
  final AllowanceBlockShownSource source;
  final Widget child;
  final AllowanceBlockPresentation? presentation;
  final bool Function()? isVisible;

  @override
  State<AllowanceBlockObservation> createState() => _AllowanceBlockObservationState();
}

class _AllowanceBlockObservationState extends State<AllowanceBlockObservation> {
  final _presentation = AllowanceBlockPresentation();

  @override
  Widget build(BuildContext context) {
    final subscription = widget.subscription;
    final reason = allowanceExhaustionReason(subscription);
    if (reason == null) {
      return widget.child;
    }
    final currentPlan = subscription!.subscription.plan.wireName;
    final presentation = widget.presentation ?? _presentation;
    final source = widget.source;
    final route = ModalRoute.of(context);
    return HomeRowRenderObserver(
      shouldObserve: () => !presentation._reported && route?.isCurrent != false && (widget.isVisible?.call() ?? true),
      onComposited: () {
        presentation._reported = true;
        WidgetsBinding.instance.addPostFrameCallback((_) {
          PlatformManager.instance.analytics
              .allowanceBlockShown(source: source, currentPlan: currentPlan, reason: reason);
        });
      },
      child: widget.child,
    );
  }
}
