# OMI Firmware

The firmware for the OMI consumer version.

New here? Read [How the Omi pendant works](https://docs.omi.me/doc/hardware/how-the-pendant-works) first. It explains where audio goes, the device states and the main failure modes.

## Install

Use https://docs.omi.me/doc/developer/firmware/Compile_firmware as the reference with these specifications.

Note: Open "firmware" folder in your code editor. Don't open the root omi folder (otherwise West wouldn't recognize the project and won't find your board)

- NCS: 2.9.0
- Application: omi
- Board: omi/nrf5340/cpuapp — you can also use the [CMakePresets.json](CMakePresets.json).

 <img width="463" alt="Screenshot 2025-04-20 at 12 48 04" src="https://github.com/user-attachments/assets/5fc17e99-9cdd-4b2a-a438-fc4c6ffed498" />

 <img width="986" alt="Screenshot 2025-04-20 at 12 48 49" src="https://github.com/user-attachments/assets/ccce238d-fa4b-4cbc-af7c-fc7688569b95" />



## WIP

- Status: running on production, missing some enhancement.

- TODOs:
  - [x] Testing new modules in the omi device (7/9)
    - [x] Mic
    - [x] BLE
    - [x] Buttons
    - [x] LEDs
    - [ ] Wi-Fi (nRF7002 populated; bring-up config enabled in firmware, pending hardware validation/provisioning and end-to-end integration)
    - [x] Motors
    - [x] SPI NOR flash (OTA staging)
    - [ ] IMU
    - [x] Soldered SD NAND (raw-sector audio ring, no filesystem)
  - [x] Add support for MCUBoot
    - [x] Add basic MCUBoot
    - [x] Test with the OMI app (iOS/Android)
    - [x] Test with an on-battery device (without charger)
  - [x] Initialize project, basic main loop with tests and devkit firmware as libs
  - [x] Streaming and transcribing
    - [x] Mic
      - [x] Capturing audio bytes
      - [x] Activating the 2nd mic
    - [x] BLE
    - [x] Encoding (OPUS) and transmitting
    - [x] Fix the audio byte loss issue - currently about 30% https://github.com/BasedHardware/omi/pull/2217#issuecomment-2815077148
      - [x] android, fixed by increasing the BLE connection interval (7ms) - but tbh i don't think this is a good solution since our devkit work fine without tuning the connection interval. 100 rps, 50 bytes each is not a big deal! https://github.com/BasedHardware/omi/pull/2248#issuecomment-2820156590
      - [x] iOS, they doesn't allow increasing the connection interval(CI). the feasible CI on iOS is about 15ms.
  - [x] LEDs
    - [x] Charging
    - [x] BLE connected
    - [x] BLE disconnected
    - [x] Fix the issue: The led during charging + device off ~ green only, does not provide correct feedback. charging still works.
  - [x] Buttons
    - [x] Turn the device on/off(entering the deepsleep mode)
    - [x] Long press (3 s) to power off
    - [x] Test the deepsleep mode's battery draining.
  - [x] SD NAND (2/3)
    - [x] Store audio in a raw-sector ring
    - [x] Transfer via BLE
    - [ ] Transfer via Wi-Fi
  - [x] Haptic
    - [x] Haptic on turning on/off
    - [x] Long press (3 s) to power off
    - [x] Recheck the mass production version, since the current motor is not good https://github.com/BasedHardware/omi/pull/2281#issuecomment-2841105447
  - [x] Battery (1/2)
    - [x] Percentage feedbacks via BLE
    - [ ] Fix in-accurated battery level, especially on charging
  - [x] Charger

### Persistent device name

The settings characteristic `19B10014-E8F2-537E-4F6C-D104768A1214` reads/writes
up to 25 name bytes; an empty write resets the advertised name to the firmware
default. Untouched and reset CV1 pendants advertise `Omi XXXX`, where `XXXX`
is the last four uppercase hex digits of the factory nRF5340 FICR device ID.
The ID survives firmware updates, settings erases and BLE address changes.
Derive the same four digits from the full factory `UNIT_ID` UART line or from
the connected Device Information Service Serial Number characteristic (0x2A25).
Factory labels can use that suffix. The full serial remains available for
unique identification because four-digit suffixes can collide. An unreadable
hardware ID falls back to `Omi`. Recovery mode uses the same hardware-derived
default without loading saved names.

The default scan response uses 14 of the available 31 bytes: four for the DIS
UUID field and ten for the complete eight-byte name field. A saved name
continues to use its original bytes, up to the 25-byte limit. Feature bit 9
advertises support. Writes acknowledge only a successful
NVS save. Invalid or incomplete NVS records leave the current name unchanged.
Advertising uses a worker-local snapshot, so BLE writes cannot modify in-flight
HCI arguments. With one connection, rename takes effect after disconnect and
advertising resume. The complete name moves from the advertising packet to the
scan response, alongside the DIS UUID. An update rejected while advertising is
off remains pending; disconnect schedules another attempt outside Bluetooth RX.
Each write/disconnect allows at most five delayed retries, 100 ms apart, before
logging a warning and retaining the saved name for the next boot.
Run `python3 tests/test_device_name.py` from this directory for
host NVS fault and advertising scheduling regressions.
