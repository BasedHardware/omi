<!-- This file is auto-generated from docs/doc/developer/sdk/ReactNative.mdx. Do not edit manually. -->
## Overview

A React Native SDK for connecting to and interacting with Omi devices via Bluetooth Low Energy (BLE). Build cross-platform mobile apps for iOS and Android.

<CardGroup cols={3}>
  <Card title="Cross-Platform" icon="mobile">
    iOS and Android support
  </Card>
  <Card title="BLE Connection" icon="bluetooth">
    Bluetooth Low Energy
  </Card>
  <Card title="Real-time Audio" icon="microphone">
    Stream and transcribe
  </Card>
</CardGroup>

## Features

- Scan for nearby Omi devices
- Connect to Omi devices
- Get device audio codec information
- Stream audio data from the device
- Monitor battery levels
- Handle connection state changes
- Real-time audio transcription using Deepgram

## Installation

### In Your Project

```bash
npm install @omiai/omi-react-native
# or
yarn add @omiai/omi-react-native
```

This SDK relies on [react-native-ble-plx](https://github.com/Polidea/react-native-ble-plx) for BLE communication:

```bash
npm install react-native-ble-plx
```

<Warning>
For iOS projects, you **must** run `pod install` after installing dependencies:

```bash
cd ios && pod install
```
</Warning>

### Platform-Specific Setup

<Tabs>
  <Tab title="iOS">
    Add to your `Info.plist`:

    ```xml
    <key>NSBluetoothAlwaysUsageDescription</key>
    <string>This app uses Bluetooth to connect to Omi devices</string>
    <key>NSBluetoothPeripheralUsageDescription</key>
    <string>This app uses Bluetooth to connect to Omi devices</string>
    ```
  </Tab>
  <Tab title="Android">
    Add to your `AndroidManifest.xml`:

    ```xml
    <uses-permission android:name="android.permission.BLUETOOTH"/>
    <uses-permission android:name="android.permission.BLUETOOTH_ADMIN"/>
    <uses-permission android:name="android.permission.ACCESS_FINE_LOCATION"/>
    <!-- For Android 12+ -->
    <uses-permission android:name="android.permission.BLUETOOTH_SCAN" />
    <uses-permission android:name="android.permission.BLUETOOTH_CONNECT" />
    ```
  </Tab>
</Tabs>

## Development Setup

<Steps>
  <Step title="Clone and Install">
    ```bash
    git clone https://github.com/BasedHardware/omi.git
    cd sdks/react-native
    npm install
    ```
  </Step>
  <Step title="Set Up Example App">
    ```bash
    cd example
    npm install
    ```
  </Step>
  <Step title="Install iOS Pods">
    ```bash
    cd ios
    pod install
    ```

    <Note>
    Do not skip this step. Without it, the build fails with native module errors.
    </Note>
  </Step>
  <Step title="Run the App">
    <Tabs>
      <Tab title="iOS">
        ```bash
        cd example/ios
        open OmiSDKExample.xcworkspace
        ```

        <Warning>
        Open the `.xcworkspace` file, NOT the `.xcodeproj` file.
        </Warning>

        Select your target device and build. Bluetooth doesn't work in simulators. Use a physical device.
      </Tab>
      <Tab title="Android">
        ```bash
        cd example
        npm run android
        ```

        Make sure USB debugging is enabled on your connected Android device.
      </Tab>
    </Tabs>
  </Step>
</Steps>

## Quick start

```javascript
import { OmiConnection, DeviceConnectionState, BleAudioCodec } from '@omiai/omi-react-native';

// Create an instance of OmiConnection
const omiConnection = new OmiConnection();

// Scan for devices
const stopScan = omiConnection.scanForDevices((device) => {
  console.log('Found device:', device.name, device.id);
}, 10000); // Scan for 10 seconds

// Connect to a device
async function connectToDevice(deviceId) {
  const success = await omiConnection.connect(deviceId, (id, state) => {
    console.log(`Device ${id} connection state changed to: ${state}`);
  });

  if (success) {
    console.log('Connected successfully!');

    // Get the audio codec
    const codec = await omiConnection.getAudioCodec();
    console.log('Device audio codec:', codec);

    // Start listening for audio data
    const subscription = await omiConnection.startAudioBytesListener((bytes) => {
      console.log('Received audio bytes:', bytes.length);
    });

    // Get battery level
    const batteryLevel = await omiConnection.getBatteryLevel();
    console.log('Battery level:', batteryLevel);

    // Later, stop listening for audio
    await omiConnection.stopAudioBytesListener(subscription);

    // Disconnect when done
    await omiConnection.disconnect();
  }
}
```

## API Reference

### OmiConnection Methods

| Method | Description | Returns |
|--------|-------------|---------|
| `scanForDevices(onDeviceFound, timeoutMs)` | Scan for nearby Omi devices | Function to stop scanning |
| `connect(deviceId, onConnectionStateChanged)` | Connect to an Omi device | `Promise<boolean>` |
| `disconnect()` | Disconnect from current device | `Promise<void>` |
| `isConnected()` | Check connection status | `boolean` |
| `getAudioCodec()` | Get device audio codec | `Promise<BleAudioCodec>` |
| `startAudioBytesListener(callback)` | Start receiving audio bytes | `Promise<Subscription>` |
| `stopAudioBytesListener(subscription)` | Stop receiving audio bytes | `Promise<void>` |
| `getBatteryLevel()` | Get battery percentage | `Promise<number>` |

### Types

<Tabs>
  <Tab title="OmiDevice">
    ```typescript
    interface OmiDevice {
      id: string;
      name: string;
      rssi: number;
    }
    ```
  </Tab>
  <Tab title="DeviceConnectionState">
    ```typescript
    enum DeviceConnectionState {
      CONNECTED = 'connected',
      DISCONNECTED = 'disconnected'
    }
    ```
  </Tab>
  <Tab title="BleAudioCodec">
    ```typescript
    enum BleAudioCodec {
      PCM16 = 'pcm16',
      PCM8 = 'pcm8',
      OPUS = 'opus',
      UNKNOWN = 'unknown'
    }
    ```
  </Tab>
</Tabs>

## Stopping Deepgram or Parakeet transcription

`stop()` sends the engine's end-of-audio message once (`CloseStream` for Deepgram,
`finalize` for Parakeet) and stops accepting audio. By default, it closes the socket
immediately, preserving existing teardown behavior.

To receive final transcripts after stopping, set a positive `drainTimeoutMs`
on `createDeepgramTranscriber`, `createParakeetTranscriber` or the shared
`createTranscriber` factory. For example, `drainTimeoutMs: 5000` keeps the socket
open until the server closes it or five seconds elapse. `stop()`
returns immediately; transcript callbacks and the socket's `onclose` can occur
afterward, so keep those handlers available during the drain. Omitting the option
or setting it to `0` closes immediately. Failed terminal sends also close immediately.

## Troubleshooting

<AccordionGroup>
  <Accordion title="Build fails with native module errors on iOS" icon="apple">
    - Ensure you've run `pod install` in the ios directory
    - Try cleaning the build folder: **Product → Clean Build Folder**
    - Make sure you're opening the `.xcworkspace` file, not `.xcodeproj`
  </Accordion>
  <Accordion title="Device not found during scanning" icon="bluetooth">
    - Ensure Bluetooth is enabled on your device
    - Check that you have the necessary permissions
    - Make sure the Omi device is powered on and in range
    - Bluetooth scanning doesn't work in iOS simulators. Use a physical device
  </Accordion>
  <Accordion title="Connection fails" icon="plug">
    - Try restarting the Omi device
    - Ensure the device is not connected to another application
    - Check the battery level of the Omi device
  </Accordion>
  <Accordion title="Audio data not received" icon="microphone">
    - Verify that the device supports the audio service
    - Check that you're properly handling the audio bytes in your callback
  </Accordion>
  <Accordion title="Transcription not working" icon="comment">
    - Ensure you have a valid Deepgram API key
    - Check that the audio listener is started before enabling transcription
    - Verify your internet connection is stable
  </Accordion>
  <Accordion title="Keyboard overlaps input fields" icon="keyboard">
    The example app includes padding at the bottom of the ScrollView to ensure input fields remain visible when the keyboard is open.
  </Accordion>
</AccordionGroup>

## License

MIT License

## Related

<CardGroup cols={2}>
  <Card title="SDK Overview" icon="cube" href="/doc/developer/sdk/sdk">
    Compare all available SDKs
  </Card>
  <Card title="GitHub Source" icon="github" href="https://github.com/BasedHardware/omi/tree/main/sdks/react-native">
    View source code and contribute
  </Card>
</CardGroup>
