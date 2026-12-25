import 'package:flutter_test/flutter_test.dart';
import 'package:omi/models/subscription.dart';

void main() {
  const start = 1700000000;
  const day = 86400;
  final startedAt = DateTime.fromMillisecondsSinceEpoch(start * 1000, isUtc: true);

  Subscription subscription(Map<String, dynamic> fields) => Subscription.fromJson({
        'plan': 'unlimited_v2',
        'status': 'active',
        'current_period_start': start,
        'current_period_end': start + 30 * day,
        ...fields,
      });

  test('guide uses the actual trial dates and the exclusive 72-hour boundary', () {
    final trial = subscription({'trial_start': start, 'trial_end': start + 7 * day});
    final roundTrip = Subscription.fromJson(trial.toJson());
    expect(roundTrip.homeGuideTrialStartedAtOn(startedAt.subtract(const Duration(milliseconds: 1))), isNull);
    expect(roundTrip.homeGuideTrialStartedAtOn(startedAt), startedAt);
    final cutoff = startedAt.add(const Duration(hours: 72));
    expect(roundTrip.homeGuideTrialStartedAtOn(cutoff.subtract(const Duration(milliseconds: 1))), startedAt);
    expect(roundTrip.homeGuideTrialStartedAtOn(cutoff), isNull);

    final short = subscription({'trial_start': start, 'trial_end': start + day});
    expect(short.homeGuideTrialStartedAtOn(startedAt.add(const Duration(days: 1))), isNull);
  });

  test('unconfirmed, inactive, free and prepaid subscriptions hide the guide', () {
    for (final fields in [
      <String, dynamic>{},
      {'trial_eligible': true, 'plan': 'basic'},
      {'trial_start': start},
      {'trial_end': start + day},
      {'trial_start': start, 'trial_end': start + day, 'status': 'inactive'},
      {'trial_start': start, 'trial_end': start + day, 'plan': 'basic'},
      {'trial_start': start, 'trial_end': start + day, 'prepaid': true},
    ]) {
      expect(subscription(fields).homeGuideTrialStartedAtOn(startedAt), isNull, reason: fields.toString());
    }
  });

  test('a trial reminder is promised only when the server sends one', () {
    bool comes(Map<String, dynamic> fields, {int daysLeft = 7}) => subscription({
          'trial_start': start,
          'trial_end': start + daysLeft * day,
          'stripe_subscription_id': 'sub_1',
          ...fields,
        }).trialReminderComes(startedAt);

    expect(comes({}), isTrue);
    expect(comes({'trial_end': null}), isFalse, reason: 'no trial');
    expect(comes({}, daysLeft: 3), isFalse, reason: 'too close to the end');
    expect(comes({'cancel_at_period_end': true}), isFalse, reason: 'nothing will be charged');
    expect(comes({'provider': 'play'}), isFalse, reason: 'Google bills it');
    expect(comes({'stripe_subscription_id': null}), isFalse, reason: 'granted, not bought');
  });
}
