# Mobile tracking plan (generated)

Source: events.json. Presence is not task success. Existing SDK provenance/identity is unchanged.

| API | Wire name | Properties | Status | Consumers |
| --- | --- | --- | --- | --- |
| pendantReconnectNudgeEligible | Pendant Reconnect Nudge Eligible | arm, days_since_connection, tenure_days, paying | active | pendant-reconnect-nudge |
| pendantReconnectNudgeShown | Pendant Reconnect Nudge Shown | arm, days_since_connection, tenure_days, paying | active | pendant-reconnect-nudge |
| pendantReconnectNudgeTapped | Pendant Reconnect Nudge Tapped | arm, days_since_connection, tenure_days, paying | active | pendant-reconnect-nudge |
| pendantReconnectNudgeDismissed | Pendant Reconnect Nudge Dismissed | arm, days_since_connection, tenure_days, paying | active | pendant-reconnect-nudge |
| walSpeechRetentionObserved | WAL Speech Retention Observed | flagged_count, flagged_estimated_bytes, flagged_early_age_removals, transcript_only_early_removals | active | wal-speech-retention |
| onDeviceTranscriptionUsed | On Device Transcription Used | route, audio_ms, segment_count | active | on-device-transcription-usage |
| onDeviceQueueOutcome | On Device Queue Outcome | result | active | on-device-queue-outcomes |
| walWriteReceipt | WAL Write Receipt | result, recovered, withheld | active | wal-write-receipt |
| savedPendantReconnectObserved | Saved Pendant Reconnect | trigger, attempt, result, disconnected_ms | active | saved-pendant-reconnect |
| onboardingCompleted | Onboarding Completed | none | active | mobile-instrumentation-presence |
| recordingProducedNoConversation | Recording Produced No Conversation | source, duration_s, transcript_observed, reason | active | onboarding-activation-funnel |
| onboardingWelcomeShown | Onboarding Welcome Shown | none | active | onboarding-activation-funnel |
| onboardingGetStartedTapped | Onboarding Get Started Tapped | none | active | onboarding-activation-funnel |
| signInStarted | Sign In Started | provider | active | onboarding-activation-funnel |
| signInFailed | Sign In Failed | provider, error_class | active | onboarding-activation-funnel |
| signInFailureDetail | Sign In Failure Detail | provider, error_code | active | onboarding-activation-funnel |
| onboardingNotificationRequest | Onboarding Notification Request | stage | active | onboarding-activation-funnel |
| onboardingPermissionResult | Onboarding Permission Result | permission, granted, permanently_denied, services_disabled | active | onboarding-activation-funnel |
| onboardingWaitingRoom | Onboarding Waiting Room | action | active | onboarding-activation-funnel |
| devicePairingBlocked | Device Pairing Blocked | reason, android_sdk, ios_version | active | onboarding-activation-funnel |
| deviceScanEmpty | Device Scan Empty | after_seconds | active | onboarding-activation-funnel |
| deviceScanEmptyDiagnosis | Device Scan Empty Diagnosis | scan_outcome, peripherals_seen | active | device-scan-empty-diagnosis |
| deviceConnectFailureShown | Device Connect Failure Shown | failure_reason, platform | active | onboarding-activation-funnel |
| devicePairingSettingsOpened | Device Pairing Settings Opened | failure_reason, platform | active | onboarding-activation-funnel |
| deviceConnectFailed | Device Connect Failed | error_class | active | onboarding-activation-funnel |
| phoneMicRecordingStarted | Phone Mic Recording Started | none | active | mobile-instrumentation-presence |
| phoneMicRecordingStopped | Phone Mic Recording Stopped | none | active | mobile-instrumentation-presence |
| transcribeLaterToggled | Transcribe Later Toggled | enabled | active | mobile-instrumentation-presence |
| deviceOnboardingCompleted | Device Onboarding Completed | none | active | mobile-instrumentation-presence |
| transcribeLaterRecordingProcessed | Transcribe Later Recording Processed | none | active | mobile-instrumentation-presence |
| calendarEnabled | Calendar Enabled | none | active | mobile-instrumentation-presence |
| calendarDisabled | Calendar Disabled | none | active | mobile-instrumentation-presence |
| calendarSelected | Calendar Selected | none | active | mobile-instrumentation-presence |
| conversationDisplaySettingsOpened | Conversation Display Settings Opened | none | active | mobile-instrumentation-presence |
| developerModeEnabled | Developer Mode Enabled | none | active | mobile-instrumentation-presence |
| developerModeDisabled | Developer Mode Disabled | none | active | mobile-instrumentation-presence |
| developerSettingsSaved | Developer Settings Saved | has_webhook_memory_created, has_webhook_transcript_received | active | mobile-instrumentation-presence |
| voiceResponseToggled | Voice Response Audio Toggled | enabled | active | mobile-instrumentation-presence |
| showShortConversationsToggled | Show Short Conversations Toggled | show_short | active | mobile-instrumentation-presence |
| deviceOnboardingAbandoned | Device Onboarding Abandoned | step | active | mobile-instrumentation-presence |
| deviceOnboardingDoubleTapConfigured | Device Onboarding Double Tap Configured | action | active | mobile-instrumentation-presence |
| phoneCallEnded | Phone Call Ended | duration_seconds | active | mobile-instrumentation-presence |
| shortConversationThresholdChanged | Short Conversation Threshold Changed | threshold_seconds, threshold_minutes | active | mobile-instrumentation-presence |
| memorySearchCleared | Fact Search Cleared | total_facts_count | active | mobile-instrumentation-presence |
| memoriesAllDeleted | All Facts Deleted | facts_count_before_deletion | active | mobile-instrumentation-presence |
| notificationFrequencyChanged | Notification Frequency Changed | old_frequency, new_frequency | active | mobile-instrumentation-presence |
| changelogDismissed | Changelog Dismissed | changelog_count | active | mobile-instrumentation-presence |
| appsFilterRating | Apps Filter Rating | rating | active | mobile-instrumentation-presence |
| aiAppGeneratorPromptSubmitted | AI App Generator Prompt Submitted | prompt_length | active | mobile-instrumentation-presence |
| voiceResponseModeChanged | Voice Response Mode Changed | mode, mode_int | active | mobile-instrumentation-presence |
| memoriesAllVisibilityChanged | All Facts Visibility Changed | new_visibility, facts_count | active | mobile-instrumentation-presence |
| showDiscardedMemoriesToggled | Show Discarded Memories Toggled | show_discarded | active | mobile-instrumentation-presence |
| showDiscardedConversationsToggled | Show Discarded Conversations Toggled | show_discarded | active | mobile-instrumentation-presence |
| deletedConversationsFilterToggled | Deleted Conversations Filter Toggled | show_deleted | active | mobile-instrumentation-presence |
| appsFilterMyApps | Apps Filter My Apps | enabled | active | mobile-instrumentation-presence |
| appsFilterInstalled | Apps Filter Installed | enabled | active | mobile-instrumentation-presence |
| dailySummaryToggled | Daily Summary Toggled | enabled | active | mobile-instrumentation-presence |
| aiAppGeneratorAppGenerated | AI App Generator App Generated | success | active | mobile-instrumentation-presence |
| actionItemsViewToggled | Action Items View Toggled | grouped_view | active | mobile-instrumentation-presence |
| phoneCallStarted | Phone Call Started | has_contact_name | active | mobile-instrumentation-presence |
| phoneCallPageOpened | Phone Call Page Opened | none | active | mobile-instrumentation-presence |
| phoneCallVerificationStarted | Phone Call Verification Started | none | active | mobile-instrumentation-presence |
| phoneCallVerificationCompleted | Phone Call Verification Completed | none | active | mobile-instrumentation-presence |
| phoneCallConnected | Phone Call Connected | none | active | mobile-instrumentation-presence |
| phoneCallDialpadOpened | Phone Call Dialpad Opened | none | active | mobile-instrumentation-presence |
| phoneCallUpsellUpgradeTapped | Phone Call Upsell Upgrade Tapped | none | active | mobile-instrumentation-presence |
| phoneCallUpsellDismissed | Phone Call Upsell Dismissed | none | active | mobile-instrumentation-presence |
| deviceDisconnected | Device Disconnected | none | deprecated | mobile-instrumentation-presence, connection-balance |
| deviceDisconnectedDetailed | Device Disconnected Detailed | reason, reason_code, app_state | active | mobile-instrumentation-presence, connection-balance |
| diagnosticsSent | Diagnostics Sent | bundle_bytes, disconnect_count, schema_version | active | mobile-instrumentation-presence |
| diagnosticsSendFailed | Diagnostics Send Failed | bundle_bytes, disconnect_count, schema_version, failure_stage, status_code | active | mobile-instrumentation-presence |
| speechProfileCapturePageClicked | Speech Profile Capture Page Clicked | none | active | mobile-instrumentation-presence |
| speechProfileSkipped | Speech Profile Skipped | none | active | mobile-instrumentation-presence |
| speechProfileUploadSucceeded | Speech Profile Upload Succeeded | none | active | mobile-instrumentation-presence |
| speechProfileEmbeddingStored | Speech Profile Embedding Stored | none | active | mobile-instrumentation-presence |
| speechProfileContinued | Onboarding Step Speech Profile Continued | none | active | mobile-instrumentation-presence |
| onboardingSetupRatingPromptShown | Onboarding Setup Rating Prompt Shown | none | active | mobile-instrumentation-presence |
| onboardingSetupRatingPromptAnswered | Onboarding Setup Rating Prompt Answered | answer | active | mobile-instrumentation-presence |
| firstSummaryRatingPromptShown | First Summary Rating Prompt Shown | none | active | mobile-instrumentation-presence |
| firstSummaryRatingPromptAnswered | First Summary Rating Prompt Answered | answer | active | mobile-instrumentation-presence |
| useWithoutDeviceOnboardingWelcome | Use Without Device Onboarding Welcome | none | active | mobile-instrumentation-presence |
| useWithoutDeviceOnboardingFindDevices | Use Without Device Onboarding Find Devices | none | active | mobile-instrumentation-presence |
| memoriesPageEditedMemory | Fact Page Edited Fact | none | active | mobile-instrumentation-presence |
| memoriesPageCreateMemoryBtn | Fact Page Create Fact Button Pressed | none | active | mobile-instrumentation-presence |
| memoriesManagementSheetOpened | Facts Management Sheet Opened | none | active | mobile-instrumentation-presence |
| conversationMergeSelectionModeEntered | Conversation Merge Selection Mode Entered | none | active | mobile-instrumentation-presence |
| conversationMergeSelectionModeExited | Conversation Merge Selection Mode Exited | none | active | mobile-instrumentation-presence |
| addManualConversationClicked | Add Manual Memory Clicked | none | active | mobile-instrumentation-presence |
| userIDCopied | User ID Copied | none | active | mobile-instrumentation-presence |
| exportMemories | Dev Mode Export Memories | none | active | mobile-instrumentation-presence |
| importMemories | Dev Mode Import Memories | none | active | mobile-instrumentation-presence |
| importedMemories | Dev Mode Imported Memories | none | active | mobile-instrumentation-presence |
| supportContacted | Support Contacted | none | active | mobile-instrumentation-presence |
| upgradeSucceeded | Upgrade Succeeded | none | active | mobile-instrumentation-presence, subscription-funnel |
| upgradeCancelled | Upgrade Cancelled | none | active | mobile-instrumentation-presence, subscription-funnel |
| upgradeModalDismissed | Upgrade Modal Dismissed | none | active | mobile-instrumentation-presence, app-update-prompt |
| upgradeModalClicked | Upgrade Modal Clicked | none | active | mobile-instrumentation-presence, app-update-prompt |
| subscriptionCancelFlowStarted | Subscription Cancel Flow Started | none | active | mobile-instrumentation-presence, subscription-funnel |
| connectFriendClicked | Connect Friend Clicked | none | active | mobile-instrumentation-presence |
| disconnectFriendClicked | Disconnect Friend Clicked | none | active | mobile-instrumentation-presence |
| batteryIndicatorClicked | Battery Indicator Clicked | none | active | mobile-instrumentation-presence |
| addedPerson | Added Person | none | active | mobile-instrumentation-presence |
| removedPerson | Removed Person | none | active | mobile-instrumentation-presence |
| tagSheetOpened | Tag Sheet Opened | none | active | mobile-instrumentation-presence |
| untaggedSegment | Untagged Segment | none | active | mobile-instrumentation-presence |
| editSegmentTextStarted | Edit Segment Text Started | none | active | mobile-instrumentation-presence |
| editSegmentTextSaved | Edit Segment Text Saved | none | active | mobile-instrumentation-presence |
| editSegmentTextCancelled | Edit Segment Text Cancelled | none | active | mobile-instrumentation-presence |
| editSummaryStarted | Edit Summary Started | none | active | mobile-instrumentation-presence |
| editSummarySaved | Edit Summary Saved | none | active | mobile-instrumentation-presence |
| editSummaryCancelled | Edit Summary Cancelled | none | active | mobile-instrumentation-presence |
| deleteAccountClicked | Delete Account Clicked | none | active | mobile-instrumentation-presence |
| deleteAccountConfirmed | Delete Account Confirmed | none | active | mobile-instrumentation-presence |
| deleteAccountCancelled | Delete Account Cancelled | none | active | mobile-instrumentation-presence |
| deleteAccountFlowStarted | Delete Account Flow Started | none | active | mobile-instrumentation-presence |
| appsFilterOpened | Apps Filter Opened | none | active | mobile-instrumentation-presence |
| appsFilterApplied | Apps Filter Applied | none | active | mobile-instrumentation-presence |
| appsClearFilters | Apps Clear Filters | none | active | mobile-instrumentation-presence |
| brainMapOpened | Brain Map Opened | none | active | mobile-instrumentation-presence |
| brainMapShareClicked | Brain Map Share Clicked | none | active | mobile-instrumentation-presence |
| actionItemsPageOpened | Action Items Page Opened | none | active | mobile-instrumentation-presence |
| actionItemsDateFilterCleared | Action Items Date Filter Cleared | none | active | mobile-instrumentation-presence |
| trainingDataOptInSubmitted | Training Data Opt-In Submitted | none | active | mobile-instrumentation-presence |
| trainingDataOptInApproved | Training Data Opt-In Approved | none | active | mobile-instrumentation-presence |
| calendarFilterCleared | Calendar Filter Cleared | none | active | mobile-instrumentation-presence |
| searchBarFocused | Search Bar Focused | none | active | mobile-instrumentation-presence |
| searchQueryCleared | Search Query Cleared | none | active | mobile-instrumentation-presence |
| exportTasksBannerClicked | Export Tasks Banner Clicked | none | active | mobile-instrumentation-presence |
| createFolderButtonClicked | Create Folder Button Clicked | none | active | mobile-instrumentation-presence |
| wrappedPageOpened | Wrapped Page Opened | none | active | mobile-instrumentation-presence |
| wrappedBannerClicked | Wrapped Banner Clicked | none | active | mobile-instrumentation-presence |
| wrappedGenerationStarted | Wrapped Generation Started | none | active | mobile-instrumentation-presence |
| dailySummarySettingsOpened | Daily Summary Settings Opened | none | active | mobile-instrumentation-presence |
| permissionsSettingsOpened | Permissions Settings Opened | none | active | mobile-instrumentation-presence |
| permissionsInterstitialShown | Permissions Interstitial Shown | none | active | mobile-instrumentation-presence |
| permissionsInterstitialCompleted | Permissions Interstitial Completed | none | active | mobile-instrumentation-presence |
| permissionsInterstitialSkipped | Permissions Interstitial Skipped | none | active | mobile-instrumentation-presence |
| recapTabOpened | Recap Tab Opened | none | active | mobile-instrumentation-presence |
| whatsNewOpened | Whats New Opened | none | active | mobile-instrumentation-presence |
| dailyScoreHelpTapped | Daily Score Help Tapped | none | active | mobile-instrumentation-presence |
| integrationsPageOpened | Integrations Page Opened | none | active | mobile-instrumentation-presence |
| paymentsPageOpened | Payments Page Opened | none | active | mobile-instrumentation-presence |
| connectDevicePageOpened | Connect Device Page Opened | none | active | mobile-instrumentation-presence |
| getOmiDeviceClicked | Get Omi Device Clicked | source | active | mobile-instrumentation-presence |
| connectionGuideOpened | Connection Guide Opened | none | active | mobile-instrumentation-presence |
| dataPrivacyPageOpened | Data Privacy Page Opened | none | active | mobile-instrumentation-presence |
| aiAppGeneratorPageOpened | AI App Generator Page Opened | none | active | mobile-instrumentation-presence |
| importHistoryPageOpened | Import History Page Opened | none | active | mobile-instrumentation-presence |
| liveTranscriptCardClicked | Live Transcript Card Clicked | has_segments, has_photos, segment_count, photo_count | active | mobile-instrumentation-presence |
| appleRemindersSyncCompleted | Apple Reminders Sync Completed | pending_exported, synced_checked, completions_pulled, completions_pushed, title_due_pulled, title_due_pushed, reminders_unlinked | active | mobile-instrumentation-presence |
| wrappedGenerationCompleted | Wrapped Generation Completed | total_conversations, total_minutes, days_active | active | mobile-instrumentation-presence |
| typeExtensionProbe | Type Extension Probe | enabled, count, mode | active | c8-type-extension |
| appReviewOpportunity | App Review Opportunity | moment, decision | active | mobile-review-presence |
| appReviewRequestAttempted | App Review Request Attempted | moment | active | mobile-review-presence |
| appReviewRequestFinished | App Review Request Finished | moment, result | active | mobile-review-presence |
| productJourneyStarted | Product Journey Started | journey, surface, object_id | active | mobile-product-outcomes |
| productJourneyFirstResult | Product Journey First Result | journey, surface, object_id, duration_ms | active | mobile-product-outcomes |
| productJourneyOutcome | Product Journey Outcome | journey, surface, object_id, outcome, failure, duration_ms, result_count | active | mobile-product-outcomes |
| productValueEvent | Product Value | kind, surface, object_id, home_passage_ms, home_passage_ready_ms | active | mobile-product-outcomes |
| conversationAction | Conversation Action | action, surface, count | active | mobile-conversation-actions |
| conversationAskOpened | Conversation Ask Opened | conversation_state | active | mobile-conversation-ask-state |
| speakerTagPromptsViewed | Speaker Tag Prompts Viewed | prompt_count, first_time | active | speaker-tag-prompts-funnel |
| speakerTagPromptClipPlayed | Speaker Tag Prompt Clip Played | kind, loaded | active | speaker-tag-prompts-funnel |
| speakerTagPromptAnswerSubmitted | Speaker Tag Prompt Answer Submitted | kind, answer, clip_played, first_time, succeeded | active | speaker-tag-prompts-funnel |
| billingSubscriptionStarted | Billing Subscription Started | plan, interval, reason, price_generation, is_trial, billing_measurement, mrr_cents, $insert_id, billing_event_id, occurred_at, billing_source, price_id, currency | active | billing-lifecycle-events |
| billingSubscriptionChurned | Billing Subscription Churned | plan, interval, reason, price_generation, is_trial, billing_measurement, mrr_cents, $insert_id, billing_event_id, occurred_at, billing_source, price_id, currency | active | billing-lifecycle-events |
| billingSubscriptionCancellationScheduled | Billing Subscription Cancellation Scheduled | plan, interval, reason, price_generation, is_trial, billing_measurement, mrr_cents, $insert_id, billing_event_id, occurred_at, billing_source, price_id, currency | active | billing-lifecycle-events |
| billingSubscriptionPlanChanged | Billing Subscription Plan Changed | previous_plan, new_plan, interval, mrr_before_cents, mrr_after_cents, plan, reason, price_generation, is_trial, billing_measurement, mrr_cents, $insert_id, billing_event_id, occurred_at, billing_source, price_id, currency | active | billing-plan-changes |
| speakerTagPromptsClosed | Speaker Tag Prompts Closed | answered_count, prompt_count | active | speaker-tag-prompts-funnel |
| voiceProfileSettingToggled | Voice Profile Setting Toggled | setting, enabled, source, succeeded | active | speaker-tag-prompts-funnel |
| voiceReplyPlayback | Voice Reply Playback | outcome, skip_reason, mode, output_route, chunks_requested, chunks_played, chunks_dropped, fallback_reason, first_audio_latency_ms, interrupt_source | active | mobile-instrumentation-presence |
| pendantVoiceQuestionDropped | Pendant Voice Question Dropped | reason | active | mobile-instrumentation-presence |
| siriIntentPerformed | Siri Intent Performed | intent, platform, outcome, latency_ms, invoked_via | active | siri-intents |
| siriAskOmiPerformed | Siri Ask Omi Performed | platform, outcome, latency_ms, invoked_via | active | siri-intents |
| siriIndexRebuilt | Siri Index Rebuilt | platform, entity_counts, duration_ms, outcome | active | siri-index-health |
| conversationUntitledRendered | Conversation Untitled Rendered | surface, age_bucket, summary_retryable | active | conversation-untitled-rendered |
| chatAppConnectStarted | Chat App Connect Started | channel | active | chat-apps-funnel |
| chatAppConnected | Chat App Connected | channel | active | chat-apps-funnel |
| chatAppDisconnected | Chat App Disconnected | channel | active | chat-apps-funnel |
| chatAppWaitlistJoined | Chat App Waitlist Joined | none | active | chat-apps-funnel |
| paywallOpened | Paywall Opened | source, current_plan, has_omi, omi_recording | active | subscription-funnel |
| freeCapSheetChoice | Free Cap Sheet Choice | choice | active | subscription-funnel |
| upgradePlanSelected | Upgrade Plan Selected | plan, billing_interval, source | active | subscription-funnel |
| checkoutOpened | Checkout Opened | plan, billing_interval, source, provider | active | subscription-funnel |
| allowanceBlockShown | Allowance Block Shown | source, current_plan, reason | active | eligible-allowance-blocks |
| upgradeSucceededAttributed | Upgrade Succeeded Attributed | plan, billing_interval | active | subscription-funnel |
| upgradeBillingProvider | Upgrade Billing Provider | provider, stage, billing_interval | active | subscription-funnel |
| subscriptionPlanChanged | Subscription Plan Changed | previous_plan, new_plan, billing_interval, change_source | active | subscription-funnel |
| subscriptionCancelReasonSelected | Subscription Cancel Reason Selected | reason | active | subscription-funnel |
| subscriptionCancelConfirmed | Subscription Cancel Confirmed | reason, has_details, trial_notice | active | subscription-funnel |
| subscriptionCancelKeptPlan | Subscription Cancel Kept Plan | step, reason, trial_notice | active | subscription-funnel |
| subscriptionCancelAbandoned | Subscription Cancel Abandoned | step, reason, trial_notice | active | subscription-funnel |
| subscriptionYearlySwitchShown | Subscription Yearly Switch Shown | surface | active | subscription-funnel |
| subscriptionYearlySwitchOpened | Subscription Yearly Switch Opened | surface | active | subscription-funnel |
| subscriptionYearlySwitchConfirmed | Subscription Yearly Switch Confirmed | surface | active | subscription-funnel |
| subscriptionYearlySwitchSucceeded | Subscription Yearly Switch Succeeded | surface | active | subscription-funnel |
| subscriptionYearlySwitchFailed | Subscription Yearly Switch Failed | surface, reason | active | subscription-funnel |
| subscriptionYearlySwitchDismissed | Subscription Yearly Switch Dismissed | surface | active | subscription-funnel |
| guidedIntroPayoffShown | Guided Intro Payoff Shown | memories_count, answer_source, latency_ms | deprecated | guided-intro-payoff-presence |
| guidedIntroPayoffContinued | Guided Intro Payoff Continued | none | deprecated | guided-intro-payoff-presence |
| onboardingFirstCaptureShown | Onboarding First Capture Shown | none | active | mobile-instrumentation-presence |
| onboardingFirstCaptureChoiceSelected | Onboarding First Capture Choice Selected | choice | active | mobile-instrumentation-presence |
| onboardingFirstCaptureRecordingStarted | Onboarding First Capture Recording Started | none | active | mobile-instrumentation-presence |
| onboardingFirstCaptureRecordingCompleted | Onboarding First Capture Recording Completed | duration_s, transcript_observed | active | mobile-instrumentation-presence |
| onboardingFirstCaptureConversationShown | Onboarding First Capture Conversation Shown | latency_ms | active | mobile-instrumentation-presence |
| onboardingFirstCaptureEmptyResult | Onboarding First Capture Empty Result | none | active | mobile-instrumentation-presence |
| onboardingFirstCaptureSkipped | Onboarding First Capture Skipped | none | active | mobile-instrumentation-presence |
| onboardingStepCompleted | Onboarding Step Completed | step, index, elapsed_ms, skipped, platform, exit_reason | active | mobile-instrumentation-presence |
| paywallVariantShown | Paywall Variant Shown | variant, source | active | mobile-instrumentation-presence |
| paywallVariantFallback | Paywall Variant Fallback | variant, reason | active | mobile-instrumentation-presence |
| paywallMonthlyFallbackShown | Paywall Monthly Fallback Shown | trial | active | mobile-instrumentation-presence |
| paywallMonthlyFallbackAccepted | Paywall Monthly Fallback Accepted | trial, outcome | active | mobile-instrumentation-presence |
| paywallMonthlyFallbackDismissed | Paywall Monthly Fallback Dismissed | trial | active | mobile-instrumentation-presence |
| superwallPaywallShown | Superwall Paywall Shown | experiment_id, variant_id | active | mobile-instrumentation-presence |
| superwallPaywallAction | Superwall Paywall Action | action, outcome, experiment_id, variant_id | active | mobile-instrumentation-presence |
| superwallPaywallFallback | Superwall Paywall Fallback | reason | active | mobile-instrumentation-presence |
| paywallProofShown | Paywall Proof Shown | quotes | active | mobile-instrumentation-presence |
| onboardingWebviewShown | Onboarding Webview Shown | none | active | mobile-instrumentation-presence |
| onboardingWebviewCompleted | Onboarding Webview Completed | none | active | mobile-instrumentation-presence |
| onboardingWebviewFallback | Onboarding Webview Fallback | reason | active | mobile-instrumentation-presence |
| captureRecoveryObserved | Capture Recovery Observed | kind, trigger | active | capture-recovery |
| pendantFramesDropped | Pendant Frames Dropped | count, reason | active | wal-backlog-health |
| mobileHeldWalBacklog | Mobile Held WAL Backlog | trigger, held_wal_count, oldest_held_age_s, hold_flag_on, hold_state, cohort | active | mobile-held-wal-backlog |
| walLocalFailuresDaily | WAL Local Failures Daily | unsupported_audio_count, retry_exhausted_count, audio_minutes, oldest_age_days, age_0_7_count, age_8_30_count, age_31_45_count, age_46_60_count, age_over_60_count | active | wal-local-failures |
| walRefusalRecoveryDaily | WAL Refusal Recovery Daily | recovered_count, recording_wait_count, wait_under_10m_count, wait_10_60m_count, wait_1_6h_count, wait_6_24h_count, wait_1_3d_count, wait_over_3d_count, longest_wait_minutes, still_waiting_count, oldest_waiting_hours | active | wal-refusal-recovery |
| walCustodyShadowDaily | WAL Custody Shadow Daily | checked_count, mismatch_count, unsafe_release_count, unprojected_rows, top_mismatch_from, top_mismatch_to, legacy_phone_backlog_minutes, phone_backlog_minutes, server_processing_minutes, waiting_server_minutes, needs_user_minutes, phone_only_minutes, pendant_unread_records | active | wal-custody-shadow |
| walReconcilePollSummary | WAL Reconcile Poll Summary | backlog_jobs, polled_jobs, transient_jobs, throttled_jobs, missing_confirmation_jobs, locally_deferred_jobs | active | wal-backlog-health |
| nativeCustodyObserved | Native Custody Observed | outcome | active | native-custody-health |
| livePreviewEngineSelected | Live Preview Engine | engine, reason, platform, os_major, bundled_installed | active | live-preview |
| livePreviewFirstWord | Live Preview First Word | engine, latency_ms | active | live-preview |
| livePreviewSessionEnded | Live Preview Session Ended | engine, preview_words, preview_audio_ms, dropped_audio_ms | active | live-preview |
| livePreviewNotRequested | Live Preview Not Requested | reason, mid_session | active | live-preview |
| livePreviewVerdict | Live Preview Verdict | verdict, platform, verdict_latency_ms, hold_duration_ms, held_frames, hold_timeout_replayed | active | live-preview |
| livePreviewNotes | Live Preview Notes | engine, outcome, latency_ms, bullet_count | active | live-preview |
| walReceiptRecovery | WAL Receipt Recovery | outcome, bytes_avoided | active | wal-receipt-recovery |
| walUploadRefused | WAL Upload Refused | reason, status_code | active | wal-upload-refusals |
| subscriptionPaymentIssueShown | Subscription Payment Issue Shown | trial_charge_declined | active | subscription-payment-recovery |
| subscriptionPaymentIssueUpdateTapped | Subscription Payment Issue Update Tapped | trial_charge_declined | active | subscription-payment-recovery |
| subscriptionPaymentIssuePortalOpened | Subscription Payment Issue Portal Opened | trial_charge_declined | active | subscription-payment-recovery |
| subscriptionPaymentIssueMonthlyShown | Subscription Payment Issue Monthly Shown | none | active | subscription-payment-recovery |
| subscriptionPaymentIssueMonthlyTapped | Subscription Payment Issue Monthly Tapped | none | active | subscription-payment-recovery |
| subscriptionPaymentIssueMonthlySwitched | Subscription Payment Issue Monthly Switched | none | active | subscription-payment-recovery |
| subscriptionPaymentIssueMonthlyFailed | Subscription Payment Issue Monthly Failed | reason | active | subscription-payment-recovery |
| subscriptionQuietRowShown | Subscription Quiet Row Shown | owner_audience | active | subscription-quiet-row |
| subscriptionQuietRowTapped | Subscription Quiet Row Tapped | owner_audience | active | subscription-quiet-row |
| planMinutesWarningShown | Plan Minutes Warning Shown | threshold | active | plan-minutes-warning |
| planMinutesWarningTapped | Plan Minutes Warning Tapped | threshold | active | plan-minutes-warning |
| planMinutesWarningDismissed | Plan Minutes Warning Dismissed | threshold | active | plan-minutes-warning |
| mobileDeviceHealthDailyRingRead | Mobile Device Health Daily | disconnects_during_ring_read, disconnects_with_ring_read_state, ring_read_disconnect_rssi_below_minus90, ring_read_disconnect_rssi_minus90_to_minus80, ring_read_disconnect_rssi_minus80_to_minus60, ring_read_disconnect_rssi_at_least_minus60, ring_read_disconnect_rssi_unknown | active | pendant-ring-read-disconnects, device-link-build-health, device-link-readiness |
| mobileCv1ChargingHealthDaily | Mobile CV1 Charging Health Daily | charging_soc_drop_count, rapid_soc_drop_count, stuck_low_while_charging_count, disconnect_soon_after_undock_count, legacy_wifi_char_present | active | cv1-charging-health |
| walStopDrain | WAL Stop Drain | late_frames_indexed, result | active | wal-stop-drain |
| orphanAudioRecovery | Orphan Audio Recovery | class_working_count, class_working_bytes, class_unparseable_count, class_unparseable_bytes, class_recoverable_count, class_recoverable_bytes, class_expired_count, class_expired_bytes, class_owner_unknown_count, class_owner_unknown_bytes, age_0_7_count, age_0_7_bytes, age_8_14_count, age_8_14_bytes, age_15_28_count, age_15_28_bytes, age_29_45_count, age_29_45_bytes, age_over_45_count, age_over_45_bytes, age_unknown_count, age_unknown_bytes, adopted, changed, referenced, passCap, dailyCap, pressureCap, result, census_complete, expired_since_census, outside_documents | active | orphan-audio-recovery |
| orphanAudioReclaim | Orphan Audio Reclaim | deleted_files, deleted_bytes, working, unknown_capture_time, capture_too_young, mtime_too_young, outside_documents, pass_cap, sources_changed, referenced, file_changed, sidecar_type, duration_ms, result, census_complete | active | orphan-audio-reclaim |
| orphanAudioReceiptless | Orphan Audio Receiptless Custody | phase, receiptless_managed_count, receiptless_managed_bytes, managed_receipt_missing_skip_count, receipt_scan_truncated, census_complete | active | orphan-audio-receiptless |
| offlineSyncCoverage | Offline Sync Coverage | proven_unsent, ambiguous, unknown_owner, sqlite_rows | active | offline-sync-coverage |
| orphanReclaimDryRun | Orphan Reclaim Dry Run | audio_files, logical_bytes, allocated_bytes, unknown_allocation_files, candidate_files, candidate_logical_bytes, candidate_allocated_bytes, wall_ms, cpu_ms, free_bytes, prior_incomplete_passes, reclaim_off, completed, prior_interrupted, server_proof_known, predicate_referenced_files, predicate_referenced_logical_bytes, predicate_referenced_allocated_bytes, predicate_candidate_files, predicate_candidate_logical_bytes, predicate_candidate_allocated_bytes, predicate_managed_receipt_files, predicate_managed_receipt_logical_bytes, predicate_managed_receipt_allocated_bytes, predicate_outside_documents_files, predicate_outside_documents_logical_bytes, predicate_outside_documents_allocated_bytes, predicate_working_files, predicate_working_logical_bytes, predicate_working_allocated_bytes, predicate_unknown_capture_time_files, predicate_unknown_capture_time_logical_bytes, predicate_unknown_capture_time_allocated_bytes, predicate_capture_too_young_files, predicate_capture_too_young_logical_bytes, predicate_capture_too_young_allocated_bytes, predicate_mtime_too_young_files, predicate_mtime_too_young_logical_bytes, predicate_mtime_too_young_allocated_bytes, predicate_pass_cap_files, predicate_pass_cap_logical_bytes, predicate_pass_cap_allocated_bytes, predicate_file_changed_files, predicate_file_changed_logical_bytes, predicate_file_changed_allocated_bytes, predicate_sidecar_type_files, predicate_sidecar_type_logical_bytes, predicate_sidecar_type_allocated_bytes, source_live_receipt_files, source_live_receipt_logical_bytes, source_live_receipt_allocated_bytes, source_limitless_files, source_limitless_logical_bytes, source_limitless_allocated_bytes, source_mobile_batch_files, source_mobile_batch_logical_bytes, source_mobile_batch_allocated_bytes, source_native_batch_files, source_native_batch_logical_bytes, source_native_batch_allocated_bytes, source_framed_recording_files, source_framed_recording_logical_bytes, source_framed_recording_allocated_bytes, source_other_audio_files, source_other_audio_logical_bytes, source_other_audio_allocated_bytes, age_0_7_files, age_0_7_logical_bytes, age_0_7_allocated_bytes, age_8_28_files, age_8_28_logical_bytes, age_8_28_allocated_bytes, age_29_67_files, age_29_67_logical_bytes, age_29_67_allocated_bytes, age_over_67_files, age_over_67_logical_bytes, age_over_67_allocated_bytes, age_unknown_files, age_unknown_logical_bytes, age_unknown_allocated_bytes, proof_outside_orphan_scope_files, proof_outside_orphan_scope_logical_bytes, proof_outside_orphan_scope_allocated_bytes, proof_server_confirmation_unknown_files, proof_server_confirmation_unknown_logical_bytes, proof_server_confirmation_unknown_allocated_bytes, gate_reclaim_off_files, gate_reclaim_off_logical_bytes, gate_reclaim_off_allocated_bytes, gate_journal_unavailable_files, gate_journal_unavailable_logical_bytes, gate_journal_unavailable_allocated_bytes, gate_sources_changed_files, gate_sources_changed_logical_bytes, gate_sources_changed_allocated_bytes, gate_memory_unavailable_files, gate_memory_unavailable_logical_bytes, gate_memory_unavailable_allocated_bytes, evidence_unreadable_metadata, prior_unreadable_metadata, evidence_changed_metadata, prior_changed_metadata, evidence_invalid_rows, prior_invalid_rows, evidence_missing_reference_identity, prior_missing_reference_identity, evidence_missing_file_references, prior_missing_file_references, evidence_stat_errors, prior_stat_errors, evidence_links_skipped, prior_links_skipped, evidence_unreadable_directories, prior_unreadable_directories, evidence_incomplete_preferences, prior_incomplete_preferences, snapshot_gate_open, journal_readable, sources_stable | active | orphan-reclaim-dry-run |
| walIndexMigration | WAL Index Migration | result, before_rows, after_rows | active | wal-index-migration |
| walIndexMix | WAL Index Mix | rows, encoded_bytes, invalid_rows, invalid_bytes, not_disk_rows, not_disk_bytes, playback_copy_rows, playback_copy_bytes, empty_ring_marker_rows, empty_ring_marker_bytes, protected_rows, protected_bytes, pending_rows, pending_bytes, synced_unconfirmed_rows, synced_unconfirmed_bytes, synced_recent_rows, synced_recent_bytes, synced_old_rows, synced_old_bytes, duplicate_groups, duplicate_extra_rows, duplicate_extra_bytes, duplicate_file_missing_rows, same_path_variant_rows, census_complete | active | wal-index-mix |
| walCustodyAudit | WAL Custody Audit | agree_covered, agree_pending, disagree, unknown, released | active | wal-custody-audit |
| appForegroundEnded | App Foreground Ended | foreground_seconds, capturing_seconds | active | app-foreground-time |
| accountCheckErrorShown | Account Check Error Shown | reason | active | account-check-error |
| batteryReadingHidden | Battery Reading Hidden | reason | active | battery-reading-hidden |
| batteryReadingRevealed | Battery Reading Revealed | reason, elapsed_seconds, first_charge, was_charging, firmware_family | active | battery-reading-revealed |
| conversationAudioReady | Conversation Audio Ready | source, local_coverage, load_ms, poll_count, conversation_age_hours | active | conversation-playback-readiness |
| subscriptionCancelHelpTapped | Subscription Cancel Help Tapped | reason | active | subscription-funnel |
| subscriptionCancelOfferShown | Subscription Cancel Offer Shown | arm, offer, reason | active | cancel-flow-offer |
| subscriptionCancelOfferAccepted | Subscription Cancel Offer Accepted | offer, outcome | active | cancel-flow-offer |
| conversationManualEnd | Conversation Manual End | result, response_ms | active | mobile-conversation-manual-end |
| homeRowClockStarted | home_row_clock_started | journey, start_app_state, hold_arm, clock | active | mobile-home-row-latency |
| homeRowFirstVisible | home_row_first_visible | journey, start_app_state, hold_arm, elapsed_ms | active | mobile-home-row-latency |
| homeRowCompletedVisible | home_row_completed_visible | journey, start_app_state, hold_arm, elapsed_ms | active | mobile-home-row-latency |
| pendantStopQuestionShown | Pendant Stop Question Shown | none | active | pendant-stop-question |
| pendantStopQuestionAnswered | Pendant Stop Question Answered | reason, days_without_connection, note_provided, plan | active | pendant-stop-question |
| pendantStopQuestionDismissed | Pendant Stop Question Dismissed | none | active | pendant-stop-question |
| captureStallEpisode | Capture Stall Episode | transition, condition, pending_seconds_bucket, stalled_hours, network_up, device_connected | active | capture-stall-prevalence |
| agentConnectOptionTapped | Agent Connect Option Tapped | surface, option | active | agent-connect |
| agentKeyCreated | Agent Key Created | agent, method | active | agent-connect |
| onboardingAiToolsAnswered | Onboarding AI Tools Answered | chatgpt, claude, coding_agents, personal_agents, other, none | active | agent-connect |
| onboardingAboutYouAnswered | Onboarding About You Answered | work, meetings, memory, tasks, studying | active | onboarding-activation-funnel |
| onboardingOrderShown | Onboarding Order Shown | order | active | onboarding-activation-funnel |
| homeAgentCardShown | Home Agent Card Shown | none | active | agent-connect |
| homeAgentCardTapped | Home Agent Card Tapped | none | active | agent-connect |
| homeAgentCardDismissed | Home Agent Card Dismissed | none | active | agent-connect |
| homeMacCardShown | Home Mac Card Shown | none | active | home-discovery-prompts |
| homeMacCardTapped | Home Mac Card Tapped | none | active | home-discovery-prompts |
| homeMacCardDismissed | Home Mac Card Dismissed | none | active | home-discovery-prompts |
| homeTasksCardShown | Home Tasks Card Shown | count | active | home-discovery-prompts |
| homeTasksCardTapped | Home Tasks Card Tapped | count | active | home-discovery-prompts |
| homeTasksCardDismissed | Home Tasks Card Dismissed | none | active | home-discovery-prompts |
| homeRemoteCardShown | Home Remote Card Shown | card_id | active | home-discovery-prompts |
| homeRemoteCardTapped | Home Remote Card Tapped | card_id | active | home-discovery-prompts |
| homeRemoteCardDismissed | Home Remote Card Dismissed | card_id | active | home-discovery-prompts |
| settingsGetMacTapped | Settings Get Mac Tapped | none | active | home-discovery-prompts |
| homeSampleConversationShown | Home Sample Conversation Shown | none | active | home-sample-conversation |
| homeSampleConversationOpened | Home Sample Conversation Opened | none | active | home-sample-conversation |
| homeSampleConversationDismissed | Home Sample Conversation Dismissed | none | active | home-sample-conversation |
| accessorySetupMigration | Accessory Setup Migration | reason, migrated_count, remaining_count, attempts, picker_started, error, bluetooth_permission, authorized_count | active | ios-accessory-setup |
| connectAccessorySavedDevice | Connect Accessory Saved Device | saved_device_authorized | active | ios-accessory-setup |
| connectAccessoryListedDevice | Connect Accessory Listed Device | outcome | active | ios-accessory-setup |
| paywallDeclineOfferShown | Paywall Decline Offer Shown | arm | active | paywall-decline-offer |
| paywallDeclineOfferAccepted | Paywall Decline Offer Accepted | arm, outcome | active | paywall-decline-offer |
| paywallDeclineOfferDismissed | Paywall Decline Offer Dismissed | arm | active | paywall-decline-offer |
| paywallTrialTermsCheckout | Paywall Trial Terms Checkout | arm, interval, trial, outcome | active | paywall-trial-yearly-only |
| onboardingSecondPaywallShown | Onboarding Second Paywall Shown | none | active | onboarding-trial-paywall-placement |
| onboardingSecondPaywallAnswered | Onboarding Second Paywall Answered | outcome | active | onboarding-trial-paywall-placement |
| lockedUplinkParkInterval | Locked Uplink Park Interval | duration_s, unpark_reason, park_kind, bursts, entry_wait_s, native_attempts, held_dispatches | active | locked-uplink-park |
| onDeviceCapabilityObserved | On Device Capability Observed | capable, monthly_cloud_minutes, engine, blocked_reason, model_state, speech_permission, os_version | active | on-device-capability |
| pausedOmiReminderEnrolled | Paused Omi Reminder Enrolled | arm, hours_paused, notifications_allowed | active | paused-pendant-reminder |
| pausedOmiReminderNotified | Paused Omi Reminder Notified | none | active | paused-pendant-reminder |
| pausedOmiReminderTapped | Paused Omi Reminder Tapped | none | active | paused-pendant-reminder |
| pausedOmiReminderResumed | Paused Omi Reminder Resumed | arm, notified, on_home | active | paused-pendant-reminder |
| pausedOmiReminderRecorded | Paused Omi Reminder Recorded | arm, hours_since_enrolled | active | paused-pendant-reminder |

## App Review Opportunity decisions

`eligible`, `not_ios_or_android`, `storage_error`, `not_familiar`, `migration_cooldown`, `cooldown`, `budget_exhausted`, `version_already_attempted`, `session_already_attempted`, `lifecycle_not_appropriate`, `lifecycle_changed`, `availability_error`, `unavailable`, `request_error`, `recent_bad_experience`

## Backend billing payload fields

`backend_properties` documents the closed Stripe webhook delivery/catalog inventory; these fields are not portable Dart constructor arguments. `$insert_id` is a UUID, `billing_event_id` and `price_id` are bounded to 128 characters, `currency` to 16, `occurred_at` is a nullable ISO 8601 timestamp, and `billing_source` is `stripe_webhook_authoritative_owner`. Portable properties retain the boolean/integer/closed-enum rules.

## Integer sentinel conventions

- `deviceDisconnectedDetailed.reason_code` = `-1`: the disconnect reason is unknown (native sentinel absent).
- `diagnosticsSendFailed.status_code` = `0`: the failure was not an HTTP failure; otherwise the real HTTP status.
