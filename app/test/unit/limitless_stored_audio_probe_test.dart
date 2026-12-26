import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/devices/connectors/limitless_stored_audio_probe.dart';

/// A pendant whose flash fills at [pagesPerMinute], read by the probe once a minute.
class _Pendant {
  _Pendant(this.time, {this.pagesPerMinute = 0}) {
    probe = LimitlessStoredAudioProbe(
      interval: const Duration(minutes: 1),
      now: () => start.add(time.elapsed + frozen),
      isCurrent: () => current,
      readStatus: () async {
        reads++;
        await onRead?.call();
        return answers ? {'newest_flash_page': newestPage.floor()} : null;
      },
      reactivate: () async => reactivations++,
      onAudioMissing: verdicts.add,
    );
  }

  static final start = DateTime.utc(2026, 1, 1);
  final FakeAsync time;
  late final LimitlessStoredAudioProbe probe;
  double pagesPerMinute;
  double newestPage = 1000;
  Duration frozen = Duration.zero;
  bool current = true;
  bool answers = true;
  int reads = 0;
  int reactivations = 0;
  Future<void> Function()? onRead;
  final verdicts = <bool>[];

  void minutes(int count, {bool frames = false}) {
    for (var i = 0; i < count * 60; i++) {
      newestPage += pagesPerMinute / 60;
      if (frames) probe.observeFrame();
      time.elapse(const Duration(seconds: 1));
    }
  }

  /// iOS suspends the app: the pendant keeps running, no timer fires.
  void freeze(Duration length) {
    frozen += length;
    newestPage += pagesPerMinute * length.inSeconds / 60;
  }
}

void main() {
  test('sound that is stored but never arrives is asked for again, then reported', () {
    fakeAsync((time) {
      final pendant = _Pendant(time, pagesPerMinute: 43);
      pendant.minutes(2);
      expect(pendant.reactivations, 1);
      expect(pendant.verdicts, isEmpty, reason: 'the repair gets a minute before anything is claimed');
      pendant.minutes(1);
      expect(pendant.verdicts, [true]);
      expect(pendant.reactivations, 2);

      pendant.probe.observeFrame();
      expect(pendant.verdicts, [true, false], reason: 'the first live frame ends it');
      pendant.probe.close();
    });
  });

  test('a quiet or muted pendant is never reported, however long it lasts', () {
    fakeAsync((time) {
      // Idle firmware still writes about four log pages a minute.
      final pendant = _Pendant(time, pagesPerMinute: 4.3);
      pendant.minutes(8 * 60);
      expect(pendant.reads, greaterThan(400));
      expect(pendant.verdicts, isEmpty);
      expect(pendant.reactivations, 0);
      pendant.probe.close();
    });
  });

  test('log pages collected while iOS had the app suspended are not sound', () {
    fakeAsync((time) {
      final pendant = _Pendant(time, pagesPerMinute: 4.3);
      for (var i = 0; i < 10; i++) {
        pendant.minutes(1);
        pendant.freeze(const Duration(minutes: 30));
      }
      expect(pendant.verdicts, isEmpty);
      expect(pendant.reactivations, 0);
      pendant.probe.close();
    });
  });

  test('sound stored while iOS had the app suspended still counts', () {
    fakeAsync((time) {
      final pendant = _Pendant(time, pagesPerMinute: 43);
      for (var i = 0; i < 4; i++) {
        pendant.minutes(1);
        pendant.freeze(const Duration(minutes: 5));
      }
      expect(pendant.verdicts, [true]);
      pendant.probe.close();
    });
  });

  test('a pendant that streams is neither asked nor reported', () {
    fakeAsync((time) {
      final pendant = _Pendant(time, pagesPerMinute: 43);
      pendant.minutes(30, frames: true);
      expect(pendant.reads, 0);
      expect(pendant.verdicts, isEmpty);
      pendant.probe.close();
    });
  });

  test('a frame that lands while the status is on its way wins', () {
    fakeAsync((time) {
      final pendant = _Pendant(time, pagesPerMinute: 43);
      pendant.minutes(2);
      expect(pendant.reactivations, 1);
      pendant.onRead = () async => pendant.probe.observeFrame();
      pendant.minutes(1);
      expect(pendant.verdicts, isEmpty);
      expect(pendant.reactivations, 1);
      pendant.probe.close();
    });
  });

  test('an unanswered status claims nothing', () {
    fakeAsync((time) {
      final pendant = _Pendant(time, pagesPerMinute: 43)..answers = false;
      pendant.minutes(30);
      expect(pendant.verdicts, isEmpty);
      expect(pendant.reactivations, 0);
      pendant.probe.close();
    });
  });

  test('a page counter that restarts is a new starting point', () {
    fakeAsync((time) {
      final pendant = _Pendant(time);
      pendant.minutes(2);
      pendant.newestPage = 0;
      pendant.minutes(5);
      expect(pendant.verdicts, isEmpty);
      pendant.probe.close();
    });
  });

  test('losing the capture ends the watch and takes the report back', () {
    fakeAsync((time) {
      final pendant = _Pendant(time, pagesPerMinute: 43);
      pendant.minutes(3);
      expect(pendant.verdicts, [true]);
      pendant.current = false;
      pendant.minutes(1);
      expect(pendant.verdicts, [true, false]);
      final reads = pendant.reads;
      pendant.minutes(10);
      expect(pendant.reads, reads);
    });
  });
}
