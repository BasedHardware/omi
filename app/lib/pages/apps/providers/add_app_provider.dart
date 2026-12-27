import 'dart:io';

import 'package:flutter/cupertino.dart';
import 'package:flutter/foundation.dart' hide Category;
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';

import 'package:cached_network_image/cached_network_image.dart';
import 'package:collection/collection.dart';
import 'package:file_picker/file_picker.dart';
import 'package:image_picker/image_picker.dart';

import 'package:omi/backend/http/api/apps.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/app.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/app_globals.dart';
import 'package:omi/utils/alerts/app_snackbar.dart';
import 'package:omi/utils/error_message.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/widgets/extensions/string.dart';

/// The form shows only the first setup step's address, and the server stores the list as sent: keep
/// that step's name and every other step the app already has.
@visibleForTesting
List<Map<String, dynamic>> authStepsToSend(List<AuthStep> loaded, {required String url, required String appName}) => [
      if (url.isNotEmpty) {'url': url, 'name': loaded.isEmpty ? 'Setup $appName' : loaded.first.name},
      for (final step in loaded.skip(1)) {'url': step.url, 'name': step.name},
    ];

class AddAppProvider extends ChangeNotifier {
  final Future<bool> Function(String appId, String keyId) _deleteApiKeyServer;
  final Future<List<AppApiKey>> Function(String appId) _listApiKeysServer;

  AddAppProvider({
    Future<bool> Function(String appId, String keyId)? deleteApiKeyServerFn,
    Future<List<AppApiKey>> Function(String appId)? listApiKeysServerFn,
  })  : _deleteApiKeyServer = deleteApiKeyServerFn ?? deleteApiKeyServer,
        _listApiKeysServer = listApiKeysServerFn ?? listApiKeysServer;
  AppProvider? appProvider;

  GlobalKey<FormState> formKey = GlobalKey<FormState>();
  GlobalKey<FormState> metadataKey = GlobalKey<FormState>();
  GlobalKey<FormState> externalIntegrationKey = GlobalKey<FormState>();
  GlobalKey<FormState> promptKey = GlobalKey<FormState>();
  GlobalKey<FormState> pricingKey = GlobalKey<FormState>();

  TextEditingController appNameController = TextEditingController();
  TextEditingController appDescriptionController = TextEditingController();
  TextEditingController chatPromptController = TextEditingController();
  TextEditingController conversationPromptController = TextEditingController();

  String? appCategory;
  List<Map<String, dynamic>> actions = [];

  // Trigger Event
  String? triggerEvent;
  TextEditingController webhookUrlController = TextEditingController();
  TextEditingController setupCompletedController = TextEditingController();
  TextEditingController instructionsController = TextEditingController();
  TextEditingController authUrlController = TextEditingController();
  TextEditingController appHomeUrlController = TextEditingController();
  TextEditingController chatToolsManifestUrlController = TextEditingController();
  TextEditingController sourceCodeUrlController = TextEditingController();

  // Pricing
  TextEditingController priceController = TextEditingController();
  String? selectePaymentPlan;
  bool isPaid = false;

  List<PaymentPlan> paymentPlans = [];

  bool termsAgreed = false;

  bool makeAppPublic = false;

  List<Category> categories = [];

  File? imageFile;
  String? imageUrl;
  String? updateAppId;

  List<String> thumbnailUrls = [];
  List<String> thumbnailIds = [];
  bool isUploadingThumbnail = false;
  List<AppCapability> selectedCapabilities = [];
  List<NotificationScope> selectedScopes = [];
  List<AppCapability> capabilities = [];

  bool isLoading = false;
  bool isUpdating = false;

  /// What the edit form is built from did not load; the form would drop the app's own settings.
  bool prepareFailed = false;
  bool isSubmitting = false;
  bool isValid = false;
  bool hasChanges = false;
  bool isGenratingDescription = false;

  // Snapshot of the app being edited, used to detect whether the update form is dirty.
  App? _originalApp;
  bool _changeListenersAttached = false;

  bool allowPaidApps = false;

  // API Keys
  List<AppApiKey> apiKeys = [];
  bool isLoadingApiKeys = false;
  bool apiKeysFailed = false;

  void setAppProvider(AppProvider provider) {
    appProvider = provider;
  }

  Future init({bool presetForConversationAnalysis = false, bool presetExternalIntegration = false}) async {
    setIsLoading(true);
    if (categories.isEmpty) {
      await getCategories();
    }
    if (capabilities.isEmpty) {
      await getAppCapabilities();
    }
    if (paymentPlans.isEmpty) {
      await getPaymentPlans();
    }

    // Preset values for conversation analysis template
    if (presetForConversationAnalysis) {
      // Set category to conversation-analysis
      setAppCategory('conversation-analysis');

      // Add memories capability
      final memoriesCapability = capabilities.firstWhereOrNull((cap) => cap.id == 'memories');
      if (memoriesCapability != null && !selectedCapabilities.contains(memoriesCapability)) {
        selectedCapabilities.add(memoriesCapability);
      }

      // Set a helpful default name and description
      appNameController.text = 'My Conversation Analyzer';
      appDescriptionController.text = 'A custom app to analyze and summarize conversations based on my specific needs.';

      checkValidity();
    }

    // Preset external integration capability
    if (presetExternalIntegration) {
      final externalIntegrationCapability = capabilities.firstWhereOrNull((cap) => cap.id == 'external_integration');
      if (externalIntegrationCapability != null && !selectedCapabilities.contains(externalIntegrationCapability)) {
        selectedCapabilities.add(externalIntegrationCapability);
      }
      checkValidity();
    }

    _createBaseline = _createFingerprint();
    setIsLoading(false);
  }

  /// What the create form held once it was set up (presets included), so leaving it asks only
  /// after the reader changed something.
  String? _createBaseline;

  String _createFingerprint() => [
        for (final controller in [
          appNameController,
          appDescriptionController,
          chatPromptController,
          conversationPromptController,
          webhookUrlController,
          setupCompletedController,
          instructionsController,
          authUrlController,
          appHomeUrlController,
          chatToolsManifestUrlController,
          sourceCodeUrlController,
          priceController,
        ])
          controller.text,
        imageFile?.path ?? '',
        appCategory ?? '',
        selectedCapabilities.map((c) => c.id).join(','),
        thumbnailIds.join(','),
        '$isPaid',
      ].join('\u0000');

  /// Whether leaving the create or edit form now would lose what the reader entered
  /// (ux-contract §2): the edit form against the app it opened, the create form against its presets.
  bool get hasUnsavedInput {
    if (isLoading || isSubmitting || isUpdating) return false;
    if (_originalApp != null) return hasChanges;
    final baseline = _createBaseline;
    return baseline != null && _createFingerprint() != baseline;
  }

  void setIsLoading(bool loading) {
    isLoading = loading;
    notifyListeners();
  }

  void setIsPaid(bool paid) {
    if (!paid) {
      priceController.clear();
      selectePaymentPlan = null;
    }
    isPaid = paid;
    checkValidity();
    notifyListeners();
  }

  void setIsUpdating(bool updating) {
    isUpdating = updating;
    notifyListeners();
  }

  void setIsSubmitting(bool submitting) {
    isSubmitting = submitting;
    notifyListeners();
  }

  Future prepareUpdate(App app) async {
    prepareFailed = false;
    setIsLoading(true);
    // Reset all form state first. The provider is reused across the add/update flows,
    // and prepareUpdate only seeds optional fields (integration, scopes, prompts) when
    // present on the app — without this, leftover values would read as false "changes".
    clear();
    if (capabilities.isEmpty) {
      await getAppCapabilities();
    }
    if (categories.isEmpty) {
      await getCategories();
    }
    if (paymentPlans.isEmpty) {
      await getPaymentPlans();
    }
    if (capabilities.isEmpty || categories.isEmpty || (app.paymentPlan != null && paymentPlans.isEmpty)) {
      prepareFailed = true;
      setIsLoading(false);
      return;
    }
    setAppCategory(app.category);
    setPaymentPlan(app.paymentPlan);
    isPaid = app.isPaid;
    termsAgreed = true;
    updateAppId = app.id;
    imageUrl = app.image;
    appNameController.text = app.name.decodeString;
    appDescriptionController.text = app.description.decodeString;
    priceController.text = app.price.toString();
    makeAppPublic = !app.private;
    selectedCapabilities = app.getCapabilitiesFromIds(capabilities);
    if (app.externalIntegration != null) {
      triggerEvent = app.externalIntegration!.triggersOn;
      webhookUrlController.text = app.externalIntegration!.webhookUrl ?? '';
      setupCompletedController.text = app.externalIntegration!.setupCompletedUrl ?? '';
      instructionsController.text = app.externalIntegration!.setupInstructionsFilePath ?? '';
      appHomeUrlController.text = app.externalIntegration!.appHomeUrl ?? '';
      chatToolsManifestUrlController.text = app.externalIntegration!.chatToolsManifestUrl ?? '';
      if (app.externalIntegration!.authSteps.isNotEmpty) {
        authUrlController.text = app.externalIntegration!.authSteps.first.url;
      }

      // Load actions if they exist
      actions = [];
      if (app.externalIntegration!.actions != null) {
        for (var action in app.externalIntegration!.actions!) {
          actions.add({'action': action.action});
        }
      }
    }
    if (app.sourceCodeUrl != null) {
      sourceCodeUrlController.text = app.sourceCodeUrl!;
    }
    if (app.chatPrompt != null) {
      chatPromptController.text = app.chatPrompt!.decodeString;
    }
    if (app.conversationPrompt != null) {
      conversationPromptController.text = app.conversationPrompt!.decodeString;
    }
    if (app.proactiveNotification != null) {
      selectedScopes = app.getNotificationScopesFromIds(
        capabilities.firstWhere((element) => element.id == 'proactive_notification').notificationScopes,
      );
    }

    // Set existing thumbnails. Copy the lists — assigning app's lists directly would
    // alias them, so in-place add/remove would also mutate the _originalApp snapshot
    // and the dirty check would never detect thumbnail changes.
    thumbnailUrls = List.of(app.thumbnailUrls);
    thumbnailIds = List.of(app.thumbnailIds);

    _originalApp = app;
    isValid = false;
    hasChanges = false;
    // Attach after initial values are set so seeding the form doesn't mark it dirty.
    _ensureChangeListeners();
    setIsLoading(false);
    notifyListeners();
  }

  void clear() {
    appNameController.clear();
    appDescriptionController.clear();
    chatPromptController.clear();
    conversationPromptController.clear();
    triggerEvent = null;
    isPaid = false;
    selectePaymentPlan = null;
    webhookUrlController.clear();
    setupCompletedController.clear();
    instructionsController.clear();
    authUrlController.clear();
    appHomeUrlController.clear();
    chatToolsManifestUrlController.clear();
    sourceCodeUrlController.clear();
    priceController.clear();
    selectePaymentPlan = null;
    termsAgreed = false;
    makeAppPublic = false;
    appCategory = null;
    imageFile = null;
    imageUrl = null;
    selectedScopes.clear();
    updateAppId = null;
    selectedCapabilities.clear();
    thumbnailUrls = [];
    thumbnailIds = [];
    actions.clear();
    _originalApp = null;
    _createBaseline = null;
    hasChanges = false;
  }

  // Re-run validity/dirty checks as the user types in any text field. Idempotent.
  void _ensureChangeListeners() {
    if (_changeListenersAttached) return;
    _changeListenersAttached = true;
    for (final controller in [
      appNameController,
      appDescriptionController,
      chatPromptController,
      conversationPromptController,
      webhookUrlController,
      setupCompletedController,
      instructionsController,
      authUrlController,
      appHomeUrlController,
      chatToolsManifestUrlController,
      sourceCodeUrlController,
      priceController,
    ]) {
      controller.addListener(checkValidity);
    }
  }

  void addSpecificAction(String actionTypeId) {
    // Check if this action type already exists
    if (!actions.any((action) => action['action'] == actionTypeId)) {
      actions.add({'action': actionTypeId});
      checkValidity();
      notifyListeners();
    }
  }

  void removeActionByType(String actionTypeId) {
    actions.removeWhere((action) => action['action'] == actionTypeId);
    checkValidity();
    notifyListeners();
  }

  List<CapacityAction> getActionTypes() {
    for (var capability in capabilities) {
      if (capability.id == 'external_integration') {
        if (capability.actions.isNotEmpty) {
          return capability.actions;
        }
      }
    }

    // Return empty list if no actions found in capabilities
    return [];
  }

  CapacityAction? getActionTypeById(String id) {
    final actionTypes = getActionTypes();
    try {
      return actionTypes.firstWhere((element) => element.id == id);
    } catch (e) {
      return null;
    }
  }

  void setPaymentPlan(String? plan) {
    if (plan == null) {
      return;
    }
    selectePaymentPlan = plan;
    checkValidity();
    notifyListeners();
  }

  Future<void> getPaymentPlans() async {
    paymentPlans = await getPaymentPlansServer();
    if (paymentPlans.isNotEmpty) {
      allowPaidApps = true;
    } else {
      allowPaidApps = false;
    }
    notifyListeners();
  }

  Future<void> getCategories() async {
    categories = await getAppCategories();
    appProvider!.categories = categories;
    notifyListeners();
  }

  String mapCategoryIdToName(String? id) {
    if (id == null) {
      return '';
    }
    return categories.firstWhere((element) => element.id == id).title;
  }

  String? mapTriggerEventIdToName(String? id) {
    if (id == null) {
      return null;
    }
    return getTriggerEvents().firstWhere((element) => element.id == id).title;
  }

  String? mapPaymentPlanIdToName(String? id) {
    if (id == null) {
      return null;
    }
    return paymentPlans.firstWhere((element) => element.id == id).title;
  }

  Future<void> getAppCapabilities() async {
    capabilities = await getAppCapabilitiesServer();
    appProvider!.capabilities = capabilities;
    notifyListeners();
  }

  bool hasDataChanged(App app, String category) {
    // A newly picked logo always counts as a change.
    if (imageFile != null) return true;

    // Metadata. app.* strings are stored encoded; compare against the decoded form
    // since that's what the controllers hold.
    if (appNameController.text != app.name.decodeString) return true;
    if (appDescriptionController.text != app.description.decodeString) return true;
    if (makeAppPublic != !app.private) return true;
    if (appCategory != category) return true;

    // Capabilities — app.capabilities is a Set<String> of ids; selectedCapabilities
    // are AppCapability objects. Compare by id, order-insensitive.
    if (!setEquals(selectedCapabilities.map((c) => c.id).toSet(), app.capabilities.toSet())) return true;

    // Pricing — only compare price/plan when the app is (still) paid, otherwise an
    // empty price field on a free app would read as a false change.
    if (isPaid != app.isPaid) return true;
    if (isPaid) {
      if (selectePaymentPlan != app.paymentPlan) return true;
      if ((double.tryParse(priceController.text) ?? 0.0) != (app.price ?? 0.0)) return true;
    }

    // Prompts.
    if (conversationPromptController.text != (app.conversationPrompt ?? '').decodeString) return true;
    if (chatPromptController.text != (app.chatPrompt ?? '').decodeString) return true;

    // Source code URL.
    if (sourceCodeUrlController.text != (app.sourceCodeUrl ?? '')) return true;

    // External integration. Compare null-safe (not gated on ext != null) so adding
    // these fields to an app that previously had no integration is also detected.
    final ext = app.externalIntegration;
    if (triggerEvent != ext?.triggersOn) return true;
    if (webhookUrlController.text != (ext?.webhookUrl ?? '')) return true;
    if (setupCompletedController.text != (ext?.setupCompletedUrl ?? '')) return true;
    if (instructionsController.text != (ext?.setupInstructionsFilePath ?? '')) return true;
    if (appHomeUrlController.text != (ext?.appHomeUrl ?? '')) return true;
    if (chatToolsManifestUrlController.text != (ext?.chatToolsManifestUrl ?? '')) return true;
    final originalAuthUrl = (ext?.authSteps.isNotEmpty ?? false) ? ext!.authSteps.first.url : '';
    if (authUrlController.text != originalAuthUrl) return true;
    final originalActions = (ext?.actions ?? []).map((a) => a.action).toSet();
    if (!setEquals(actions.map((a) => a['action'] as String).toSet(), originalActions)) return true;

    // Proactive notification scopes (null-safe for the same reason as above).
    final originalScopes = (app.proactiveNotification?.scopes ?? const <String>[]).toSet();
    if (!setEquals(selectedScopes.map((s) => s.id).toSet(), originalScopes)) return true;

    // Thumbnails (order-insensitive).
    if (!setEquals(thumbnailIds.toSet(), app.thumbnailIds.toSet())) return true;

    return false;
  }

  void checkValidity() {
    isValid = isFormValid();
    missingBasics = !isValid &&
        !(capabilitySelected() &&
            (imageFile != null || imageUrl != null) &&
            appCategory != null &&
            (metadataKey.currentState?.validate() ?? false));
    hasChanges = _originalApp != null && hasDataChanged(_originalApp!, _originalApp!.category);
    notifyListeners();
  }

  /// True while a base field (capability, image, category, or the metadata form) is missing, so
  /// the disabled Submit can name what it waits for (A2); otherwise a capability or pricing detail is.
  bool missingBasics = true;

  bool isFormValid() {
    if (capabilitySelected() && (imageFile != null || imageUrl != null) && appCategory != null) {
      if (metadataKey.currentState != null && metadataKey.currentState!.validate()) {
        // Every chosen capability must be complete, in whatever order they were chosen.
        bool isValid = true;
        for (var capability in selectedCapabilities) {
          if (capability.id == 'external_integration') {
            if (triggerEvent != null) {
              isValid &= externalIntegrationKey.currentState?.validate() ?? false;
            } else {
              isValid &= !_integrationDoesNothing;
            }
          }
          if (capability.id == 'chat') {
            isValid &= chatPromptController.text.isNotEmpty;
          }
          if (capability.id == 'memories') {
            isValid &= conversationPromptController.text.isNotEmpty;
          }
          if (capability.id == 'proactive_notification') {
            isValid &= selectedScopes.isNotEmpty && selectedCapabilities.length > 1;
          }
        }
        if (isPaid) {
          isValid &= formKey.currentState!.validate() && selectePaymentPlan != null;
        }
        return isValid;
      } else {
        return false;
      }
    } else {
      return false;
    }
  }

  /// No trigger and no action, which the server refuses for a new app. An app that already runs on
  /// its chat tools alone can still be edited.
  bool get _integrationDoesNothing =>
      triggerEvent == null &&
      actions.isEmpty &&
      (_originalApp == null || chatToolsManifestUrlController.text.trim().isEmpty);

  bool validateForm() {
    if (formKey.currentState!.validate()) {
      if (promptKey.currentState != null) {
        if (!promptKey.currentState!.validate()) {
          return false;
        }
      }
      if (metadataKey.currentState != null) {
        if (!metadataKey.currentState!.validate()) {
          return false;
        }
      }
      if (externalIntegrationKey.currentState != null) {
        if (!externalIntegrationKey.currentState!.validate()) {
          return false;
        }
      }
      if (pricingKey.currentState != null) {
        if (!pricingKey.currentState!.validate()) {
          return false;
        }
      }
      if (selectedCapabilities.length == 1 && selectedCapabilities.first.id == 'proactive_notification') {
        if (selectedScopes.isEmpty) {
          AppSnackbar.showSnackbarError(globalNavigatorKey.currentContext!.l10n.addAppSelectCoreCapability);
          return false;
        }
      }
      if (isPaid && (priceController.text.isEmpty || selectePaymentPlan == null)) {
        AppSnackbar.showSnackbarError(globalNavigatorKey.currentContext!.l10n.addAppSelectPaymentPlan);
        return false;
      }
      if (!capabilitySelected()) {
        AppSnackbar.showSnackbarError(globalNavigatorKey.currentContext!.l10n.addAppSelectCapability);
        return false;
      }
      if (imageFile == null && imageUrl == null) {
        AppSnackbar.showSnackbarError(globalNavigatorKey.currentContext!.l10n.addAppSelectLogo);
        return false;
      }
      for (var capability in selectedCapabilities) {
        if (capability.id == 'chat') {
          if (chatPromptController.text.isEmpty) {
            AppSnackbar.showSnackbarError(globalNavigatorKey.currentContext!.l10n.addAppEnterChatPrompt);
            return false;
          }
        }
        if (capability.id == 'memories') {
          if (conversationPromptController.text.isEmpty) {
            AppSnackbar.showSnackbarError(globalNavigatorKey.currentContext!.l10n.addAppEnterConversationPrompt);
            return false;
          }
        }
        if (capability.id == 'external_integration') {
          if (_integrationDoesNothing) {
            AppSnackbar.showSnackbarError(globalNavigatorKey.currentContext!.l10n.addAppSelectTriggerEvent);
            return false;
          }
          if (triggerEvent != null && webhookUrlController.text.isEmpty) {
            AppSnackbar.showSnackbarError(globalNavigatorKey.currentContext!.l10n.addAppEnterWebhookUrl);
            return false;
          }
          // Setup completed URL is optional, so we don't validate it here
        }
      }
      if (appCategory == null) {
        AppSnackbar.showSnackbarError(globalNavigatorKey.currentContext!.l10n.addAppSelectCategory);
        return false;
      }
      // Require source code URL for external integration or proactive notification apps
      bool needsSourceCode = selectedCapabilities.any(
        (cap) => cap.id == 'external_integration' || cap.id == 'proactive_notification',
      );
      if (needsSourceCode && sourceCodeUrlController.text.trim().isEmpty) {
        AppSnackbar.showSnackbarError(globalNavigatorKey.currentContext!.l10n.githubRepositoryUrlRequired);
        return false;
      }
      return true;
    } else {
      AppSnackbar.showSnackbarError(globalNavigatorKey.currentContext!.l10n.addAppFillRequiredFields);
      return false;
    }
  }

  Future<bool> updateApp() async {
    setIsUpdating(true);

    Map<String, dynamic> data = {
      'name': appNameController.text,
      'description': appDescriptionController.text,
      'capabilities': selectedCapabilities.map((e) => e.id).toList(),
      'deleted': false,
      'uid': SharedPreferencesUtil().uid,
      'category': appCategory,
      'private': !makeAppPublic,
      'id': updateAppId,
      'is_paid': isPaid,
      'price': priceController.text.isNotEmpty ? double.parse(priceController.text) : 0.0,
      'payment_plan': selectePaymentPlan,
      'thumbnails': thumbnailIds,
      'source_code_url': sourceCodeUrlController.text.trim().isNotEmpty ? sourceCodeUrlController.text.trim() : null,
    };

    for (var capability in selectedCapabilities) {
      if (capability.id == 'external_integration') {
        data['external_integration'] = {
          'triggers_on': triggerEvent,
          'webhook_url': webhookUrlController.text.trim(),
          'setup_completed_url': setupCompletedController.text.trim(),
          'setup_instructions_file_path': instructionsController.text.trim(),
          'app_home_url': appHomeUrlController.text.trim(),
          'chat_tools_manifest_url': chatToolsManifestUrlController.text.trim(),
          'auth_steps': authStepsToSend(
            _originalApp?.externalIntegration?.authSteps ?? const [],
            url: authUrlController.text,
            appName: appNameController.text,
          ),
        };

        // Add actions if they exist
        if (actions.isNotEmpty) {
          data['external_integration']['actions'] = actions;
        }
      }
      if (capability.id == 'chat') {
        data['chat_prompt'] = chatPromptController.text;
      }
      if (capability.id == 'memories') {
        data['memory_prompt'] = conversationPromptController.text;
      }
      if (capability.id == 'proactive_notification') {
        if (data['proactive_notification'] == null) {
          data['proactive_notification'] = {};
        }
        data['proactive_notification']['scopes'] = selectedScopes.map((e) => e.id).toList();
      }
    }
    final successMsg = globalNavigatorKey.currentContext?.l10n.addAppUpdatedSuccess;
    final failMsg = globalNavigatorKey.currentContext?.l10n.addAppUpdateFailed;
    var success = false;
    var res = await updateAppServer(imageFile, data);
    if (res) {
      await appProvider?.getApps();
      if (updateAppId != null) {
        var app = await getAppDetailsServer(updateAppId!);
        if (app != null) {
          appProvider?.updateLocalApp(App.fromJson(app));
        }
      }
      if (successMsg != null) AppSnackbar.showSnackbarSuccess(successMsg);
      clear();
      success = true;
    } else {
      if (failMsg != null) AppSnackbar.showSnackbarError(failMsg);
      success = false;
    }
    checkValidity();
    setIsUpdating(false);
    return success;
  }

  bool isRefreshingManifest = false;

  void setIsRefreshingManifest(bool value) {
    isRefreshingManifest = value;
    notifyListeners();
  }

  Future<bool> refreshManifest() async {
    final l10n = globalNavigatorKey.currentContext?.l10n;
    if (updateAppId == null) {
      AppSnackbar.showSnackbarError(l10n?.appIdNotFoundError ?? 'App ID not found');
      return false;
    }

    setIsRefreshingManifest(true);
    var success = await refreshAppManifestServer(updateAppId!);
    if (success) {
      var app = await getAppDetailsServer(updateAppId!);
      if (app != null) {
        appProvider!.updateLocalApp(App.fromJson(app));
        AppSnackbar.showSnackbarSuccess(l10n?.manifestRefreshedSuccess ?? 'Manifest refreshed successfully');
      }
    } else {
      AppSnackbar.showSnackbarError(l10n?.manifestRefreshFailed ?? 'Failed to refresh manifest');
    }
    setIsRefreshingManifest(false);
    return success;
  }

  Future<String?> submitApp() async {
    setIsSubmitting(true);

    Map<String, dynamic> data = {
      'name': appNameController.text.trim(),
      'description': appDescriptionController.text.trim(),
      'capabilities': selectedCapabilities.map((e) => e.id).toList(),
      'deleted': false,
      'uid': SharedPreferencesUtil().uid,
      'category': appCategory,
      'private': !makeAppPublic,
      'is_paid': isPaid,
      'price': priceController.text.isNotEmpty ? double.parse(priceController.text) : 0.0,
      'payment_plan': selectePaymentPlan,
      'thumbnails': thumbnailIds,
      'source_code_url': sourceCodeUrlController.text.trim().isNotEmpty ? sourceCodeUrlController.text.trim() : null,
    };

    for (var capability in selectedCapabilities) {
      if (capability.id == 'external_integration') {
        data['external_integration'] = {
          'triggers_on': triggerEvent,
          'webhook_url': webhookUrlController.text.trim(),
          'setup_completed_url': setupCompletedController.text.trim(),
          'setup_instructions_file_path': instructionsController.text.trim(),
          'app_home_url': appHomeUrlController.text.trim(),
          'chat_tools_manifest_url': chatToolsManifestUrlController.text.trim(),
          'auth_steps': authStepsToSend(
            _originalApp?.externalIntegration?.authSteps ?? const [],
            url: authUrlController.text,
            appName: appNameController.text,
          ),
        };

        // Add actions if they exist
        if (actions.isNotEmpty) {
          data['external_integration']['actions'] = actions;
        }
      }
      if (capability.id == 'chat') {
        data['chat_prompt'] = chatPromptController.text.trim();
      }
      if (capability.id == 'memories') {
        data['memory_prompt'] = conversationPromptController.text.trim();
      }
      if (capability.id == 'proactive_notification') {
        if (data['proactive_notification'] == null) {
          data['proactive_notification'] = {};
        }
        data['proactive_notification']['scopes'] = selectedScopes.map((e) => e.id).toList();
      }
    }
    String? appId;
    var res = await submitAppServer(imageFile!, data);
    if (res.$1) {
      AppSnackbar.showSnackbarSuccess(globalNavigatorKey.currentContext!.l10n.addAppSubmittedSuccess);
      await appProvider!.getApps();
      clear();
      appId = res.$3;
    } else {
      AppSnackbar.showSnackbarError(res.$2);
    }
    checkValidity();
    setIsSubmitting(false);
    return appId;
  }

  Future pickImage() async {
    try {
      Logger.debug('🖼️ Attempting to pick image from gallery...');

      if (kIsWeb) {
        Logger.debug('🖼️ Using file_picker for web platform');
        try {
          FilePickerResult? result = await FilePicker.platform.pickFiles(
            type: FileType.custom,
            allowedExtensions: ['jpg', 'jpeg', 'png', 'gif', 'bmp', 'webp'],
            allowMultiple: false,
            dialogTitle: globalNavigatorKey.currentContext!.l10n.selectImageFileTitle,
            withData: false,
            withReadStream: false,
          );

          if (result != null && result.files.isNotEmpty && result.files.single.path != null) {
            Logger.debug('🖼️ Image picked successfully via file_picker: ${result.files.single.path}');
            imageFile = File(result.files.single.path!);
            Logger.debug('🖼️ Image file set, notifying listeners...');
          } else {
            Logger.debug('🖼️ No image selected by user via file_picker');
          }
        } on PlatformException catch (e) {
          Logger.debug('🖼️ FilePicker PlatformException: ${e.code} - ${e.message}');
          AppSnackbar.showSnackbarError(
            globalNavigatorKey.currentContext!.l10n.addAppErrorOpeningFilePicker(e.message ?? e.code),
          );
        } catch (e) {
          Logger.debug('🖼️ FilePicker general error: $e');
          AppSnackbar.showSnackbarError(
            globalNavigatorKey.currentContext!.l10n.addAppErrorSelectingImage(readableError(e)),
          );
        }
      } else {
        Logger.debug('🖼️ Using image_picker for mobile platform');
        ImagePicker imagePicker = ImagePicker();
        var file = await imagePicker.pickImage(source: ImageSource.gallery);
        if (file != null) {
          Logger.debug('🖼️ Image picked successfully via image_picker: ${file.path}');
          imageFile = File(file.path);
          Logger.debug('🖼️ Image file set, notifying listeners...');
        } else {
          Logger.debug('🖼️ No image selected by user via image_picker');
        }
      }

      notifyListeners();
    } on PlatformException catch (e) {
      Logger.debug('🖼️ PlatformException during image picking: ${e.code} - ${e.message}');
      if (e.code == 'photo_access_denied') {
        AppSnackbar.showSnackbarError(globalNavigatorKey.currentContext!.l10n.addAppPhotosPermissionDenied);
      } else {
        AppSnackbar.showSnackbarError(
          globalNavigatorKey.currentContext!.l10n.addAppErrorSelectingImage(e.message ?? e.code),
        );
      }
    } catch (e) {
      Logger.debug('🖼️ General exception during image picking: $e');
      AppSnackbar.showSnackbarError(globalNavigatorKey.currentContext!.l10n.addAppErrorSelectingImageRetry);
    }
    checkValidity();
    notifyListeners();
  }

  Future<void> pickThumbnail() async {
    try {
      Logger.debug('🖼️ Attempting to pick thumbnail from gallery...');

      File? thumbnailFile;

      if (kIsWeb) {
        Logger.debug('🖼️ Using file_picker for web platform (thumbnail)');
        try {
          FilePickerResult? result = await FilePicker.platform.pickFiles(
            type: FileType.custom,
            allowedExtensions: ['jpg', 'jpeg', 'png', 'gif', 'bmp', 'webp'],
            allowMultiple: false,
            dialogTitle: globalNavigatorKey.currentContext!.l10n.selectThumbnailImageTitle,
            withData: false,
            withReadStream: false,
          );

          if (result != null && result.files.isNotEmpty && result.files.single.path != null) {
            Logger.debug('🖼️ Thumbnail picked successfully via file_picker: ${result.files.single.path}');
            thumbnailFile = File(result.files.single.path!);
          } else {
            Logger.debug('🖼️ No thumbnail selected by user via file_picker');
            return;
          }
        } on PlatformException catch (e) {
          Logger.debug('🖼️ FilePicker PlatformException (thumbnail): ${e.code} - ${e.message}');
          AppSnackbar.showSnackbarError(
            globalNavigatorKey.currentContext!.l10n.addAppErrorOpeningFilePicker(e.message ?? e.code),
          );
          return;
        } catch (e) {
          Logger.debug('🖼️ FilePicker general error (thumbnail): $e');
          AppSnackbar.showSnackbarError(
            globalNavigatorKey.currentContext!.l10n.addAppErrorSelectingThumbnail(readableError(e)),
          );
          return;
        }
      } else {
        Logger.debug('🖼️ Using image_picker for mobile platform (thumbnail)');
        ImagePicker imagePicker = ImagePicker();
        var file = await imagePicker.pickImage(source: ImageSource.gallery, imageQuality: 85);
        if (file != null) {
          Logger.debug('🖼️ Thumbnail picked successfully via image_picker: ${file.path}');
          thumbnailFile = File(file.path);
        } else {
          Logger.debug('🖼️ No thumbnail selected by user via image_picker');
          return;
        }
      }

      setIsUploadingThumbnail(true);

      // Upload thumbnail
      Logger.debug('🖼️ Uploading thumbnail...');
      var result = await uploadAppThumbnail(thumbnailFile);
      if (result.isNotEmpty) {
        thumbnailUrls.add(result['thumbnail_url']!);
        thumbnailIds.add(result['thumbnail_id']!);
        checkValidity();
        Logger.debug('🖼️ Thumbnail uploaded successfully');
      } else {
        AppSnackbar.showSnackbarError(globalNavigatorKey.currentContext!.l10n.addAppErrorSelectingThumbnailRetry);
      }
      setIsUploadingThumbnail(false);
    } on PlatformException catch (e) {
      Logger.debug('🖼️ PlatformException during thumbnail picking: ${e.code} - ${e.message}');
      if (e.code == 'photo_access_denied') {
        AppSnackbar.showSnackbarError(globalNavigatorKey.currentContext!.l10n.addAppPhotosPermissionDenied);
      } else {
        AppSnackbar.showSnackbarError(
          globalNavigatorKey.currentContext!.l10n.addAppErrorSelectingThumbnail(e.message ?? e.code),
        );
      }
      setIsUploadingThumbnail(false);
    } catch (e) {
      Logger.debug('🖼️ General exception during thumbnail picking: $e');
      AppSnackbar.showSnackbarError(globalNavigatorKey.currentContext!.l10n.addAppErrorSelectingThumbnailRetry);
      setIsUploadingThumbnail(false);
    }
    checkValidity();
    notifyListeners();
  }

  void setIsUploadingThumbnail(bool uploading) {
    isUploadingThumbnail = uploading;
    notifyListeners();
  }

  void removeThumbnail(int index) {
    thumbnailUrls.removeAt(index);
    thumbnailIds.removeAt(index);
    checkValidity();
    notifyListeners();
  }

  Future updateImage() async {
    try {
      if (kIsWeb) {
        FilePickerResult? result = await FilePicker.platform.pickFiles(
          type: FileType.custom,
          allowedExtensions: ['jpg', 'jpeg', 'png', 'gif', 'bmp', 'webp'],
          allowMultiple: false,
          dialogTitle: globalNavigatorKey.currentContext!.l10n.selectImageFileTitle,
          withData: false,
          withReadStream: false,
        );

        if (result != null && result.files.isNotEmpty && result.files.single.path != null) {
          imageFile = File(result.files.single.path!);
          if (imageUrl != null) {
            await CachedNetworkImage.evictFromCache(imageUrl!, cacheKey: imageUrl);
          }
          imageUrl = null;
        }
      } else {
        ImagePicker imagePicker = ImagePicker();
        var file = await imagePicker.pickImage(source: ImageSource.gallery);
        if (file != null) {
          imageFile = File(file.path);
          if (imageUrl != null) {
            await CachedNetworkImage.evictFromCache(imageUrl!, cacheKey: imageUrl);
          }
          imageUrl = null;
        }
      }

      notifyListeners();
    } on PlatformException catch (e) {
      if (e.code == 'photo_access_denied') {
        AppSnackbar.showSnackbarError(globalNavigatorKey.currentContext!.l10n.addAppPhotosPermissionDenied);
      }
    }
    checkValidity();
    notifyListeners();
  }

  void addOrRemoveCapability(AppCapability capability) {
    if (selectedCapabilities.contains(capability)) {
      selectedCapabilities.remove(capability);
    } else {
      if (selectedCapabilities.length == 1 && selectedCapabilities.first.id == 'persona') {
        AppSnackbar.showSnackbarError(globalNavigatorKey.currentContext!.l10n.addAppCapabilityConflictWithPersona);
      } else if (selectedCapabilities.isNotEmpty && capability.id == 'persona') {
        AppSnackbar.showSnackbarError(globalNavigatorKey.currentContext!.l10n.addAppPersonaConflictWithCapabilities);
      } else {
        selectedCapabilities.add(capability);
      }
    }
    checkValidity();
    notifyListeners();
  }

  bool isCapabilitySelected(AppCapability capability) {
    return selectedCapabilities.contains(capability);
  }

  void addOrRemoveScope(NotificationScope scope) {
    if (selectedScopes.contains(scope)) {
      selectedScopes.remove(scope);
    } else {
      selectedScopes.add(scope);
    }
    checkValidity();
    notifyListeners();
  }

  bool isScopesSelected(NotificationScope scope) {
    return selectedScopes.contains(scope);
  }

  bool isCapabilitySelectedById(String capability) {
    return selectedCapabilities.any((e) => e.id == capability);
  }

  List<TriggerEvent> getTriggerEvents() {
    return selectedCapabilities
        .where((element) => element.id == 'external_integration')
        .map((e) => e.triggerEvents)
        .expand((element) => element)
        .toList();
  }

  List<NotificationScope> getNotificationScopes() {
    return selectedCapabilities
        .where((item) => item.id == 'proactive_notification')
        .map((e) => e.notificationScopes)
        .expand((element) => element)
        .toList();
  }

  bool capabilitySelected() {
    if (selectedCapabilities.length == 1 && selectedCapabilities.first.id == 'proactive_notification') {
      return false;
    } else {
      return selectedCapabilities.isNotEmpty;
    }
  }

  void setTriggerEvent(String? event) {
    // Allow setting to null to clear the selection
    triggerEvent = event;
    checkValidity();
    notifyListeners();
  }

  void setTermsAgreed(bool? agreed) {
    if (agreed == null) {
      return;
    }
    termsAgreed = agreed;
    checkValidity();
    notifyListeners();
  }

  void setIsPrivate(bool? value) {
    if (value == null) {
      return;
    }
    makeAppPublic = value;
    checkValidity();
    notifyListeners();
  }

  void setAppCategory(String? category) {
    if (category == null) {
      return;
    }
    appCategory = category;
    checkValidity();
    notifyListeners();
  }

  Future<void> generateDescription() async {
    setIsGenratingDescription(true);
    var res = await getGenratedDescription(appNameController.text, appDescriptionController.text);
    if (res.isNotEmpty) {
      appDescriptionController.text = res.decodeString;
    }
    checkValidity();
    setIsGenratingDescription(false);
    notifyListeners();
  }

  void setIsGenratingDescription(bool genrating) {
    isGenratingDescription = genrating;
  }

  // API Keys methods
  Future<void> loadApiKeys(String appId) async {
    isLoadingApiKeys = true;
    notifyListeners();

    try {
      apiKeys = await _listApiKeysServer(appId);
      apiKeysFailed = false;
    } catch (e) {
      apiKeysFailed = true;
      Logger.debug('Error loading provider API keys: $e');
    } finally {
      isLoadingApiKeys = false;
      notifyListeners();
    }
  }

  Future<AppApiKey> createApiKey(String appId) async {
    final result = await createApiKeyServer(appId);
    await loadApiKeys(appId);
    return AppApiKey.fromJson(result);
  }

  Future<void> deleteApiKey(String appId, String keyId) async {
    final deleted = await _deleteApiKeyServer(appId, keyId);
    if (!deleted) {
      throw Exception('API key revocation was rejected by the server');
    }
    await loadApiKeys(appId);
  }
}
