import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart' show sha256;
import 'package:path_provider/path_provider.dart';

/// Pendant pages the app stopped asking for: page [first] arrived without readable sound ([raw]), or
/// [first] to [last] never arrived at all.
class DamagedPages {
  const DamagedPages(this.first, this.last, {this.raw, this.session});

  final int first;
  final int last;
  final List<int>? raw;
  final int? session;

  int get count => last - first + 1;

  static Future<Directory> _folder(String owner) async {
    final account = sha256.convert(utf8.encode(owner)).toString();
    return Directory('${(await getApplicationSupportDirectory()).path}/limitless_damaged_pages/$account');
  }

  /// Keeps the raw bytes on the phone. Confirming a page erases the Pendant's copy, so this comes first.
  Future<void> save(String owner) async {
    final bytes = raw;
    if (bytes == null) return;
    final folder = await _folder(owner);
    await folder.create(recursive: true);
    await File('${folder.path}/${session ?? 0}_$first.page').writeAsBytes(bytes, flush: true);
  }

  static Future<void> purge(String owner) async {
    if (owner.isEmpty) return;
    final folder = await _folder(owner);
    if (await folder.exists()) await folder.delete(recursive: true);
  }
}

typedef CheckedPages = ({List<Map<String, dynamic>> pages, List<DamagedPages> givenUp, bool askAgain});

/// Holds back the confirmation of a damaged Limitless page. A confirmation covers every page up to its number
/// and the Pendant then erases them; without one the Pendant serves again from its oldest unconfirmed page.
///
/// The Pendant numbers its pages without gaps, so a skipped number is a page lost on the way. Asking again
/// brings it back. A page that arrives whole but without readable sound is probably broken on the Pendant
/// itself. Both are asked for [askAgainLimit] more times and then given up, so one bad page never stops a sync.
class LimitlessPageCheck {
  static const int askAgainLimit = 3;

  /// The page expected next, null until the first one when the Pendant did not say where it starts.
  int? _next;
  int _lastReceived = -1;
  bool _awaitingRestart = false;

  /// How often a page was found damaged, by its number. Kept when the link drops, so the limit still holds.
  final Map<int, int> _found = {};

  String? _pendant;

  void begin(String pendant, int? oldestPage) {
    if (pendant != _pendant) _found.clear();
    _pendant = pendant;
    _next = oldestPage;
    _lastReceived = -1;
    _awaitingRestart = false;
  }

  /// Null while pages of the earlier request still arrive.
  CheckedPages? take(List<Map<String, dynamic>> received) {
    if (_awaitingRestart) {
      // Numbers only go back when the Pendant starts over; until then pages are from the earlier request.
      final restart = received.indexWhere((page) {
        final index = page['index'] as int?;
        if (index == null) return false;
        final restarted = index <= _lastReceived;
        _lastReceived = index;
        return restarted;
      });
      if (restart < 0) return null;
      received = received.sublist(restart);
      _awaitingRestart = false;
    }
    final pages = <Map<String, dynamic>>[];
    final givenUp = <DamagedPages>[];
    var askAgain = false;
    var next = _next;

    void damaged(DamagedPages found) {
      final times = _found.update(found.first, (n) => n + 1, ifAbsent: () => 1);
      if (askAgain) return;
      if (times > askAgainLimit) {
        givenUp.add(found);
        _next = found.last + 1;
      } else {
        askAgain = true;
        _next = found.first;
      }
    }

    for (final page in received) {
      final index = page['index'] as int?;
      if (index == null) {
        if (!askAgain) pages.add(page);
        continue;
      }
      _lastReceived = index;
      if (next != null && index < next) continue;
      if (next != null && index > next) damaged(DamagedPages(next, index - 1));
      final raw = page['unreadable'] as List<int>?;
      if (raw != null) {
        damaged(DamagedPages(index, index, raw: raw, session: page['session'] as int?));
      } else if (!askAgain) {
        pages.add(page);
        _found.remove(index);
        _next = index + 1;
      }
      next = index + 1;
    }
    _awaitingRestart = askAgain;
    return (pages: pages, givenUp: givenUp, askAgain: askAgain);
  }
}
