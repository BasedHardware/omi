import 'package:flutter_test/flutter_test.dart';

import 'package:omi/pages/conversations/widgets/goals_widget.dart';

void main() {
  test('large goal targets do not create unbounded slider divisions', () {
    expect(goalSliderDivisions(1000000000), isNull);
    expect(goalSliderDivisions(double.infinity), isNull);
  });

  test('a goal emoji comes from whole words, not letters inside them', () {
    for (final (title, keyword) in [
      ('learn spanish', 'earn'),
      ('start painting', 'art'),
      ('carry less stuff', 'arr'),
      ('try a new restaurant', 'rest'),
    ]) {
      expect(goalTitleMentions(title, keyword), isFalse, reason: '$keyword in $title');
    }
    for (final (title, keyword) in [
      ('earn more', 'earn'),
      (r'save $500', r'$'),
      ('go running', 'run'),
      ('read 12 books', 'book'),
      ('meditation every day', 'meditat'),
      ('walk 5km', 'km'),
      ('hit 10k users', '10k'),
    ]) {
      expect(goalTitleMentions(title, keyword), isTrue, reason: '$keyword in $title');
    }
  });

  test('small integral goals retain one-step slider divisions', () {
    expect(goalSliderDivisions(1), 1);
    expect(goalSliderDivisions(20), 20);
    expect(goalSliderDivisions(100), 100);
  });

  test('fractional and invalid targets use a continuous slider', () {
    expect(goalSliderDivisions(2.5), isNull);
    expect(goalSliderDivisions(0), isNull);
    expect(goalSliderDivisions(-1), isNull);
  });
}
