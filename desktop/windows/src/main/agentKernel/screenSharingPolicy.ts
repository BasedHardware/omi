// "Screen Sharing in Chat" for the tools chat, agents and voice call.
//
// One rule for every tool that can return screen data: when the setting is off the
// tool answers that it is off. Checked at DISPATCH, so a change applies to the next
// call. Same "POLICY_DENIED: <json>" shape macOS emits (ChatToolExecutor's
// policyDeniedMessage), so the model can parse the refusal.
import { getAppSettings } from '../appSettings'
import type { ProductToolExecutor } from './toolRelayBridge'

export const SCREEN_HISTORY_CAPABILITY = 'desktop.context.screen_history'

export function isScreenSharingEnabled(): boolean {
  return getAppSettings().chatScreenshotSharingEnabled
}

export function screenSharingDeniedMessage(
  tool: string,
  capability: string,
  what = 'Screen sharing'
): string {
  // Keys are emitted in sorted order to match Swift's JSONSerialization .sortedKeys.
  return `POLICY_DENIED: ${JSON.stringify({
    capability,
    code: 'disabled_by_user_setting',
    message: `${what} is turned off. The user can enable "Screen Sharing in Chat" in Settings → Privacy to let Omi see the screen.`,
    ok: false,
    tool
  })}`
}

/** Refuse the whole tool while the setting is off. */
export function requireScreenSharing(
  tool: string,
  executor: ProductToolExecutor,
  isSharingEnabled: () => boolean = isScreenSharingEnabled
): ProductToolExecutor {
  return async (input, ctx) =>
    isSharingEnabled()
      ? executor(input, ctx)
      : screenSharingDeniedMessage(tool, SCREEN_HISTORY_CAPABILITY)
}
