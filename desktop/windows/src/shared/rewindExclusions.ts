// Built-in Rewind capture exclusions. Always on (not user-editable), matched
// case-insensitively as a substring — the same matcher as user-added exclusions.
// NOTE: Omi's own main window is NOT excluded — it's intentionally captured like
// any other app (see index.ts). Only the transient overlay HUD is hidden, via
// setContentProtection in overlay/window.ts (not this list).

// Apps Rewind should never capture while frontmost — matched against the
// foreground app/process name. Two groups:
//  - screenshot / screen-recording tools (ported from the macOS app's
//    ProactiveAssistantsPlugin, translated from bundle IDs to Windows names)
//  - password managers (so their windows are never stored)
export const BUILT_IN_EXCLUDED_APPS: string[] = [
  // Screenshot / screen recording
  'CleanShot',
  'Loom',
  'Snagit',
  'OBS',
  'Monosnap',
  'Lightshot',
  'ShareX',
  'Greenshot',
  'Snipping Tool',
  'Snip & Sketch',
  'Camtasia',
  // Password managers
  '1Password',
  'Bitwarden',
  'KeePass', // also covers KeePassXC
  'LastPass',
  'Dashlane',
  'NordPass',
  'Proton Pass',
  'Keeper Password',
  'RoboForm',
  'Enpass'
]

// Sensitive WINDOW-TITLE markers — matched against the foreground window title so
// Rewind skips login / password / private-browsing screens even in a normal
// browser (where the app is just "Chrome"). Substring, case-insensitive.
export const SENSITIVE_WINDOW_MARKERS: string[] = [
  // Simplified and Traditional Chinese. Match full phrases, not "privacy" or "verify" alone.
  '登录',
  '登入',
  '密码',
  '密碼',
  '验证码',
  '驗證碼',
  '两步验证',
  '兩步驟驗證',
  '无痕模式',
  '無痕模式',
  '隐私浏览',
  '隱私瀏覽',
  // Private/incognito browsing
  'incognito',
  'inprivate',
  'private browsing',
  // Auth / credential screens
  'log in',
  'login',
  'sign in',
  'sign-in',
  'log into',
  'password',
  'two-factor',
  '2fa',
  'one-time code'
]
