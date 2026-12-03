# CV1 owner firmware

On a CV1 running 3.0.26, use a bonded connection for firmware updates. Open mode is optional. An owner can install a compatible application over encrypted SMP independently of the Omi update catalog.

## Image compatibility and return to stock

Use the CV1 board target and the partition layout for the installed loader. Preserve the application-core primary and secondary slot geometry, external flash allocation, settings partition and recording storage. Use a signed application image compatible with that loader. CV1 loaders use the upstream MCUboot sample-key signature. Keep the matching stock application and its signed header information available before installing a custom build.

Check the signed header version of the running application, custom image and intended stock return image. For a round trip, the installed header must be less than or equal to the custom header, and the custom header must be less than or equal to the return header under the loader's downgrade comparison. Reusing the running stock header version permits return to that same stock version. Some earlier images report a zero header version. Read the actual header before choosing one. The Bluetooth firmware revision is a separate string.

Use a compatible encrypted SMP client on the bonded connection and select the signed application image. After restart, read the running application identity. Charger-hold SAFE can stage a compatible application using a session-only bond when persistent settings are unavailable. An image that cannot boot far enough to enter SAFE requires wired service. See the [CV1 release safety guide](cv1-release-safety.md) for loader qualification and image identity checks.

## Developer service

The service UUID is `19b1d000-e8f2-537e-4f6c-d104768a1214`. The characteristics below share its suffix. With the owner phone bonded and connected over an encrypted link, write the single byte 1 to D001 and then tap the pendant within 15 seconds. Keep that connection open until the tap completes. A connected pendant blinks purple while open mode is enabled.

| Characteristic prefix | Operation |
| --- | --- |
| 19b1d001 | Encrypted owner write. Request enable with 1 or immediately disable with 0. |
| 19b1d002 | Read the live audio codec identifier while enabled. |
| 19b1d003 | Subscribe to live audio while enabled. |
| 19b1d004 | Subscribe to button events while enabled. |

The setting survives reboot. The ownership reset also disables it. Open mode exports live data only. Stored recordings, device control and SMP keep their normal encrypted permissions. Adding a device still needs a bonded link or a triple tap, and ownership changes still need the reset gesture.
