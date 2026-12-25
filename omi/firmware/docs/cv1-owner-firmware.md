# CV1 owner and developer firmware

From 3.0.28 a CV1 pendant belongs to one phone at a time and talks to it over an
encrypted link ([gatt-map.md](gatt-map.md), "One owner"). Building your own
firmware or reading live audio from your own tool still works, and none of it
needs approval from Omi. There are three ways in; use the first one that does the
job.

| You want to | Use |
| --- | --- |
| Talk to every service from your own app or script | Pair your device as the owner |
| Read live audio or button events from a tool that cannot pair | Developer access |
| Change what the pendant does | A custom image |

## Pair your device as the owner

Release the pendant (Unpair in the Omi app, or double tap then hold for 3 seconds),
then connect and pair from your phone or computer. The first device to pair is the
owner and gets every service, firmware update included. The pendant holds one
connection, so close other apps and phones that may reconnect first.

## Developer access

Developer access is a switch the owner turns on. It adds a separate service that
needs no pairing and carries live audio and button events only. Recordings on the
card, settings and firmware updates stay on the owner's encrypted link.

The service is `19b1d000-e8f2-537e-4f6c-d104768a1214`; the characteristics share
its suffix.

| Characteristic | Operation |
| --- | --- |
| `19b1d001` | Owner only, encrypted write. `01` asks to turn it on, `00` turns it off. |
| `19b1d002` | Read the live audio codec identifier while it is on. |
| `19b1d003` | Subscribe to live audio while it is on. |
| `19b1d004` | Subscribe to button events while it is on. |

To turn it on:

1. Connect the owner's phone or computer. On a phone, any Bluetooth tool (nRF
   Connect, for example) uses the bond the phone already has.
2. Write `01` to `19b1d001`.
3. Tap the pendant once within 15 seconds, on the same connection. The LED blinks
   purple while a device is connected and developer access is on.
4. Disconnect the owner's device, then connect your tool and subscribe.

It survives a reboot. Writing `00`, Unpair and the reset gesture each turn it off.

## Run a custom image

1. Build and package it, keeping the version number of the firmware on the
   pendant and adding a tag:

   ```bash
   python3 omi/firmware/scripts/dev_ota.py --tag exp1 --out /tmp/cv1-dev-ota
   ```

   The setup is in [BUILD.md](../omi/BUILD.md). The bootloader refuses an image
   whose `X.Y.Z` is lower than the running one, so raising the number would stop
   you from going back to stock.
2. Install `Omi_CV1_OTA_v<X.Y.Z>+exp1.zip` from the owner's phone: Omi app,
   **Settings → Developer Settings → Firmware → Flash Custom Firmware**. An MCUmgr
   client such as nRF Connect Device Manager works too. The update service needs
   the encrypted link.
3. Read the firmware revision after the restart: `X.Y.Z+exp1`.

Keep the board target, partition layout, settings partition and recording storage
of the stock build. CV1 loaders accept images signed with the upstream MCUboot
sample key, which the build uses. `CONFIG_OMI_REQUIRE_BLE_ENCRYPTION=n` builds an
image that asks for no pairing at all.

## Return to stock

Install the stock OTA ZIP of the same or a higher `X.Y.Z` the same way. The
owner, settings and recordings stay. If you turned developer access on, turn it
off first or use the reset gesture afterwards.

If a custom image crashes at boot, the fourth attempt enters SAFE recovery, which
takes a signed image from any phone without pairing. So does holding the button
for 10 seconds while the pendant powers on on its charger
([safe-mode.md](safe-mode.md)). An image that cannot get far enough to enter SAFE
needs the wired jig. Loader qualification and image identity checks are in
[cv1-release-safety.md](cv1-release-safety.md).
