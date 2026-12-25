import { useEffect, useState } from 'react'
import { Activity, EyeOff, Monitor, ShieldCheck } from 'lucide-react'
import { SettingRow } from '../SettingRow'
import { Toggle } from '../Toggle'
import type { UsageSettings } from '../../../../../shared/types'

const RETENTION_OPTIONS: ReadonlyArray<{ days: number; label: string }> = [
  { days: 30, label: '30 days' },
  { days: 45, label: '45 days (recommended)' },
  { days: 60, label: '60 days' },
  { days: 90, label: '90 days' },
  { days: 180, label: '180 days' }
]

export function PrivacyTab(): React.JSX.Element {
  const [usage, setUsage] = useState<UsageSettings | null>(null)
  useEffect(() => {
    window.omi
      .usageGetSettings()
      .then(setUsage)
      .catch(() => setUsage(null))
  }, [])
  const saveUsage = async (next: UsageSettings): Promise<void> => {
    setUsage(await window.omi.usageSetSettings(next))
  }

  // Bar/HUD screen-share privacy: exclude the top-edge bar from captures
  // (WDA_EXCLUDEFROMCAPTURE). Persisted in main's app settings; applied live.
  const [hudProtected, setHudProtected] = useState<boolean | null>(null)
  useEffect(() => {
    window.omiBar
      .getContentProtection()
      .then(setHudProtected)
      .catch(() => setHudProtected(null))
  }, [])
  const toggleHudProtection = (on: boolean): void => {
    setHudProtected(on)
    void window.omiBar.setContentProtection(on).then(setHudProtected)
  }

  // "Screen Sharing in Chat" (Mac's chatScreenshotSharingEnabled, default ON).
  // The consent gate for the screen in chat, voice and dictation: off → no screen
  // text goes with a message or dictation, and the tools that read the screen or
  // its history are refused.
  const [screenShareInChat, setScreenShareInChat] = useState<boolean | null>(null)
  useEffect(() => {
    window.omi
      .getChatScreenshotSharing()
      .then(setScreenShareInChat)
      .catch(() => setScreenShareInChat(null))
  }, [])
  const toggleScreenShareInChat = (on: boolean): void => {
    setScreenShareInChat(on)
    void window.omi.setChatScreenshotSharing(on).then(setScreenShareInChat)
  }

  return (
    <>
      <SettingRow
        icon={Activity}
        dot={usage?.enabled ? 'on' : 'off'}
        title="App-usage tracking"
        subtitle="Records which apps you use on this PC (names only, not window titles) to improve memories. App names can be sent to Omi when you chat and in the background."
        keywords="usage foreground app tracking privacy"
        control={
          <Toggle
            on={!!usage?.enabled}
            onChange={(on) => usage && void saveUsage({ ...usage, enabled: on })}
            disabled={!usage}
            label="App-usage tracking"
          />
        }
      >
        {usage?.enabled && (
          <label className="flex items-center gap-2 text-sm text-text-secondary">
            <span>Forget apps not used in</span>
            <select
              value={usage.retentionDays}
              onChange={(e) => void saveUsage({ ...usage, retentionDays: Number(e.target.value) })}
              className="rounded-md bg-white/10 px-3 py-1.5 text-sm text-white focus:outline-none"
            >
              {RETENTION_OPTIONS.map((o) => (
                <option key={o.days} value={o.days} className="bg-neutral-900">
                  {o.label}
                </option>
              ))}
            </select>
          </label>
        )}
      </SettingRow>
      <SettingRow
        icon={EyeOff}
        dot={hudProtected ? 'on' : 'off'}
        title="Hide the Omi bar from screen sharing"
        subtitle="Excludes the top-edge bar from screenshots, recordings, and shared screens. Turn off if you want it visible in captures."
        keywords="bar hud screen share capture protection privacy exclude recording"
        control={
          <Toggle
            on={!!hudProtected}
            onChange={toggleHudProtection}
            disabled={hudProtected === null}
            label="Hide the Omi bar from screen sharing"
          />
        }
      />
      <SettingRow
        icon={Monitor}
        dot={screenShareInChat ? 'on' : 'off'}
        title="Screen Sharing in Chat"
        subtitle="Lets Omi use your screen when you chat, talk or dictate. Text from your screen can be sent to help, and Omi can take a screenshot when you ask about your screen. Taking actions in your apps has its own setting."
        keywords="screen sharing chat capture screenshot ask omi see my screen vision"
        control={
          <Toggle
            on={!!screenShareInChat}
            onChange={toggleScreenShareInChat}
            disabled={screenShareInChat === null}
            label="Screen Sharing in Chat"
          />
        }
      />
      <SettingRow
        icon={ShieldCheck}
        title="What Omi sends"
        subtitle="Your screen history is saved on this PC. Depending on your plan and settings, Omi sends screen text or pictures to its servers and AI providers for chat, voice, dictation, focus, tasks and memories. App, file and folder names can be sent too."
        keywords="privacy local data on-device cloud"
      />
    </>
  )
}
