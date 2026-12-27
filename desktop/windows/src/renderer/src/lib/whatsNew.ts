import { recordingRecoveryEnabled, refreshRecordingRecovery } from './recordingRecovery'

/** Ask main for the pop-up after an update. Its text describes recording recovery, so
 *  it waits for a later start while the kill switch has turned recovery off. Main
 *  shows it once per version, so asking again is harmless. */
export async function requestWhatsNew(): Promise<void> {
  await refreshRecordingRecovery()
  if (recordingRecoveryEnabled()) window.omi?.whatsNewShow?.()
}
