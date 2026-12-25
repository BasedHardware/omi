# Re-recording a voice profile works again on apps before 1.0.553

Apps before 1.0.553 take the questions for a voice profile from the server and connect with `onboarding=enabled`
only. An account that has finished onboarding is refused onboarding provenance, and the redo path was tried only
with the later `speech_profile_redo` hint. Those apps therefore showed a blank question at 0% and never finished.

When the gate refuses a connection without the hint, the runtime now looks for the stored speech profile, the same
proof the hint asks for. The redo stays untagged as onboarding. A finished account with no stored profile is still
refused.

Contract: [`../live-listen.md`](../live-listen.md#speech-profile-onboarding-handshake).
