/// Where a mute or unmute of capture came from: the closed `source` of
/// `Recording Mute Toggled`. A caller that names none reports [other], so an
/// unlabelled path shows up in the data instead of going missing.
enum CaptureMuteSource {
  liveBar('live_bar'),
  homeRow('home_row'),
  livePage('live_page'),
  deviceSettings('device_settings'),
  quickAction('quick_action'),
  siri('siri'),
  systemSurface('system_surface'),
  deleteAccount('delete_account'),
  pendantDoubleTap('pendant_double_tap'),

  /// The mute the pendant itself reported on reconnect differed from the phone's.
  pendantState('pendant_state'),
  other('other');

  const CaptureMuteSource(this.wireName);

  final String wireName;
}
