# Referral widget tests

Use the repository-pinned Flutter from `app/`:

```sh
flutter test test/widgets/referral/referral_page_test.dart
```

The Referral Program page records `Referral Program` as opened and hands off to
the affiliate program at `https://affiliate.omi.me/` in the system browser. The
tests cover that page-open event, the browser launch, the Open button and the
retry after a failed launch.
