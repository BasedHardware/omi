/// Lets one start-up run at a time. A second Try Again joins the one already running.
class SingleStart {
  Future<void>? _running;

  Future<void> run(Future<void> Function() start) => _running ??= start().whenComplete(() => _running = null);
}
