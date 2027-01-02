// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Spanish Castilian (`es`).
class AppLocalizationsEs extends AppLocalizations {
  AppLocalizationsEs([String locale = 'es']) : super(locale);

  @override
  String get chunkTimelineSharing => 'Compartir informes de fiabilidad de la grabación';

  @override
  String get chunkTimelineSharingDescription =>
      'Envía los horarios de grabación, el estado de las subidas y del dispositivo al soporte de Omi para investigar grabaciones que faltan. Los informes no incluyen audio ni transcripciones.';

  @override
  String get sessionExpiredSignInAgain => 'La sesión ha caducado — vuelve a iniciar sesión.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'Conversación';

  @override
  String get transcriptTab => 'Transcripción';

  @override
  String get actionItemsTab => 'Tareas';

  @override
  String get deleteConversationTitle => '¿Borrar conversación?';

  @override
  String get conversationDeleteCloudWarning =>
      'Las copias en la nube se eliminan de tu cuenta y de todos los dispositivos sincronizados. La eliminación es permanente cuando vence el plazo para deshacerla.';

  @override
  String get deleteConversationMessage =>
      'También se eliminan las tareas, el audio y los recuerdos asociados. Se conservan los recuerdos que escribiste o editaste.';

  @override
  String get confirm => 'Confirmar';

  @override
  String get cancel => 'Cancelar';

  @override
  String get ok => 'Aceptar';

  @override
  String get delete => 'Eliminar';

  @override
  String get add => 'Añadir';

  @override
  String get update => 'Actualizar';

  @override
  String get save => 'Guardar';

  @override
  String get edit => 'Editar';

  @override
  String get close => 'Cerrar';

  @override
  String get clear => 'Limpiar';

  @override
  String get copyTranscript => 'Copiar transcripción';

  @override
  String get copySummary => 'Copiar resumen';

  @override
  String get copyConversationId => 'Copiar ID de conversación';

  @override
  String get conversationIdCopied => 'ID de conversación copiado al portapapeles';

  @override
  String get testPrompt => 'Probar prompt';

  @override
  String get reprocessConversation => 'Reprocesar conversación';

  @override
  String get deleteConversation => 'Eliminar conversación';

  @override
  String get contentCopied => 'Contenido copiado al portapapeles';

  @override
  String get failedToUpdateStarred => 'Error al actualizar estado de favorito.';

  @override
  String get conversationUrlNotShared => 'La URL de la conversación no se compartió.';

  @override
  String get errorProcessingConversation => 'Error al procesar la conversación. Inténtalo de nuevo más tarde.';

  @override
  String get noInternetConnection => 'Sin conexión a Internet';

  @override
  String get unableToDeleteConversation => 'No se pudo borrar la conversación';

  @override
  String get somethingWentWrong => '¡Algo salió mal! Por favor, inténtalo de nuevo más tarde.';

  @override
  String get copyErrorMessage => 'Copiar mensaje de error';

  @override
  String get errorCopied => 'Mensaje de error copiado al portapapeles';

  @override
  String get remaining => 'Restante';

  @override
  String get loading => 'Cargando…';

  @override
  String get loadingDuration => 'Cargando duración…';

  @override
  String secondsCount(int count) {
    return '$count segundos';
  }

  @override
  String get people => 'Personas';

  @override
  String get addNewPerson => 'Añadir nueva persona';

  @override
  String get editPerson => 'Editar persona';

  @override
  String get createPersonHint => '¡Crea una nueva persona y entrena a Omi para reconocer su voz!';

  @override
  String get speechProfile => 'Perfil de voz';

  @override
  String sampleNumber(int number) {
    return 'Muestra $number';
  }

  @override
  String get settings => 'Configuración';

  @override
  String get language => 'Idioma';

  @override
  String get selectLanguage => 'Seleccionar idioma';

  @override
  String get deleting => 'Borrando…';

  @override
  String get pleaseCompleteAuthentication =>
      'Por favor completa la autenticación en tu navegador. Regresa a la app cuando termines.';

  @override
  String get failedToStartAuthentication => 'Error al iniciar autenticación';

  @override
  String get importStarted => '¡Importación iniciada! Se te notificará cuando termine.';

  @override
  String get failedToStartImport => 'No se pudo iniciar la importación. Por favor intenta de nuevo.';

  @override
  String get couldNotAccessFile => 'No se pudo abrir el archivo seleccionado';

  @override
  String get askOmi => 'Pregunta a Omi';

  @override
  String get done => 'Listo';

  @override
  String get disconnected => 'Desconectado';

  @override
  String get searching => 'Buscando';

  @override
  String get connectDevice => 'Conectar dispositivo';

  @override
  String get monthlyLimitReached => 'Llegaste a tu límite mensual.';

  @override
  String get checkUsage => 'Verificar uso';

  @override
  String get syncingRecordings => 'Sincronizando grabaciones';

  @override
  String get recordingsToSync => 'Grabaciones por sincronizar';

  @override
  String get allCaughtUp => 'Todo al día';

  @override
  String get sync => 'Sinc';

  @override
  String get pendantUpToDate => 'Pendant actualizado';

  @override
  String get allRecordingsSynced => 'Todas las grabaciones sincronizadas';

  @override
  String get syncingInProgress => 'Sincronización en curso';

  @override
  String get readyToSync => 'Listo para sincronizar';

  @override
  String get tapSyncToStart => 'Toca Sinc para empezar';

  @override
  String get pendantStopQuestionTitle => '¿Por qué dejaste de usar tu Pendant?';

  @override
  String get pendantStopReasonUncomfortable => 'Incómodo de llevar';

  @override
  String get pendantStopReasonHabit => 'Se me olvidaba o nunca me acostumbré';

  @override
  String get pendantStopReasonCharging => 'Cargarlo es una molestia';

  @override
  String get pendantStopReasonValue => 'No es lo suficientemente útil';

  @override
  String get pendantStopReasonDevice => 'Un problema con el dispositivo';

  @override
  String get pendantStopReasonOther => 'Otro';

  @override
  String get pendantStopOptionalNote => 'Agrega una nota (opcional)';

  @override
  String get pendantStopSendNote => 'Enviar nota';

  @override
  String get pendantStopQuestionThanks => 'Gracias por compartir tus comentarios';

  @override
  String get pendantNotConnected => 'Pendant no conectado. Conecta para sincronizar.';

  @override
  String get everythingSynced => 'Todo está sincronizado.';

  @override
  String get recordingsNotSynced => 'Tienes grabaciones sin sincronizar.';

  @override
  String get syncingBackground => 'Seguiremos sincronizando en segundo plano.';

  @override
  String get noConversationsYet => 'Aún no hay conversaciones';

  @override
  String get noStarredConversations => 'No hay conversaciones destacadas';

  @override
  String get starConversationHint =>
      'Para marcar una conversación como favorita, ábrela y toca la estrella en la cabecera.';

  @override
  String get searchConversations => 'Buscar conversaciones';

  @override
  String selectedCount(int count) {
    return '$count seleccionados';
  }

  @override
  String get merge => 'Fusionar';

  @override
  String get mergeConversations => 'Fusionar conversaciones';

  @override
  String mergeConversationsMessage(int count) {
    return 'Esto combinará $count conversaciones en una sola. Las conversaciones originales se eliminarán y no se podrán recuperar.';
  }

  @override
  String get mergingInBackground => 'Fusionando en segundo plano. Esto puede tardar un momento.';

  @override
  String get failedToStartMerge => 'Error al iniciar fusión';

  @override
  String get askAnything => 'Pregunta cualquier cosa';

  @override
  String get noMessagesYet => '¡No hay mensajes!\n¿Por qué no inicias una conversación?';

  @override
  String get deletingMessages => 'Eliminando tus mensajes de la memoria de Omi…';

  @override
  String get messageCopied => '✨ Mensaje copiado al portapapeles';

  @override
  String get cannotReportOwnMessage => 'No puedes reportar tus propios mensajes.';

  @override
  String get reportMessage => 'Reportar mensaje';

  @override
  String get reportMessageConfirm => '¿Denunciar este mensaje?';

  @override
  String get messageReported => 'Mensaje reportado exitosamente.';

  @override
  String get thankYouFeedback => '¡Gracias por tus comentarios!';

  @override
  String get clearChat => 'Borrar chat';

  @override
  String get clearChatConfirm => 'Se borrarán todos los mensajes de este chat. Esta acción no se puede deshacer.';

  @override
  String get maxFilesLimit => 'Solo puedes subir 4 archivos a la vez';

  @override
  String get chatWithOmi => 'Chatea con Omi';

  @override
  String get apps => 'Aplicaciones';

  @override
  String get noAppsFound => 'No se encontraron aplicaciones';

  @override
  String get tryAdjustingSearch => 'Intenta ajustar tu búsqueda o filtros';

  @override
  String get createYourOwnApp => 'Crea tu propia aplicación';

  @override
  String get searchApps => 'Buscar aplicaciones';

  @override
  String get myApps => 'Creado por mí';

  @override
  String get installedApps => 'Aplicaciones instaladas';

  @override
  String get unableToFetchApps => 'No se pudieron cargar las apps :(\n\nRevisa tu conexión a internet.';

  @override
  String get aboutOmi => 'Acerca de Omi';

  @override
  String get privacyPolicy => 'Política de Privacidad';

  @override
  String get visitWebsite => 'Visitar el sitio web';

  @override
  String get helpOrInquiries => '¿Ayuda o consultas?';

  @override
  String get joinCommunity => '¡Únete a la comunidad!';

  @override
  String get deleteAccountTitle => 'Borrar cuenta';

  @override
  String get deleteAccountConfirm => '¿Seguro que quieres borrar tu cuenta?';

  @override
  String get cannotBeUndone => 'Esto no se puede deshacer.';

  @override
  String get allDataErased => 'Se borrarán tus recuerdos y conversaciones.';

  @override
  String get appsDisconnected => 'Se desconectarán tus apps e integraciones.';

  @override
  String get exportBeforeDelete =>
      'Puedes exportar tus datos antes de borrar tu cuenta. Una vez borrados, no se pueden recuperar.';

  @override
  String get deleteAccountCheckbox =>
      'Entiendo que borrar mi cuenta es permanente y que todos los datos, incluyendo recuerdos y conversaciones, se perderán para siempre.';

  @override
  String get areYouSure => '¿Estás seguro?';

  @override
  String get deleteAccountFinal =>
      'Esta acción es irreversible y borrará permanentemente tu cuenta y todos sus datos. ¿Deseas continuar?';

  @override
  String get deleteNow => 'Borrar ahora';

  @override
  String get goBack => 'Volver';

  @override
  String get checkBoxToConfirm =>
      'Marca la casilla para confirmar que entiendes que borrar tu cuenta es permanente e irreversible.';

  @override
  String get profile => 'Perfil';

  @override
  String get name => 'Nombre';

  @override
  String get email => 'Correo electrónico';

  @override
  String get customVocabulary => 'Vocabulario Personalizado';

  @override
  String get identifyingOthers => 'Identificación de Otros';

  @override
  String get paymentMethods => 'Métodos de Pago';

  @override
  String get conversationDisplay => 'Visualización de Conversaciones';

  @override
  String get dataPrivacy => 'Privacidad de Datos';

  @override
  String get userId => 'ID de Usuario';

  @override
  String get notSet => 'No establecido';

  @override
  String get userIdCopied => 'ID de usuario copiado';

  @override
  String get systemDefault => 'Por defecto del sistema';

  @override
  String get planAndUsage => 'Plan y Uso';

  @override
  String get offlineSync => 'Sincronización sin conexión';

  @override
  String get autoSync => 'Sincronización automática';

  @override
  String get autoSyncDescription =>
      'Sincroniza automáticamente las grabaciones sin conexión cuando se conecta tu dispositivo';

  @override
  String get omiButtonActions => 'Acciones del botón de Omi';

  @override
  String get deviceSettings => 'Ajustes del dispositivo';

  @override
  String get integrations => 'Integraciones';

  @override
  String get suggestFeature => 'Sugerir una función';

  @override
  String get helpCenter => 'Centro de ayuda';

  @override
  String get developerSettings => 'Configuración de desarrollador';

  @override
  String get getOmiForMac => 'Obtener Omi para Mac';

  @override
  String get referralProgram => 'Programa de referidos';

  @override
  String get signOut => 'Cerrar Sesión';

  @override
  String get appAndDeviceCopied => 'Detalles de app y dispositivo copiados';

  @override
  String get wrapped2025 => 'Resumen 2025';

  @override
  String get yourPrivacyYourControl => 'Tu privacidad, tu control';

  @override
  String get learnMore => 'Saber más…';

  @override
  String get dataProtectionLevel => 'Nivel de protección de datos';

  @override
  String get appAccess => 'Acceso de apps';

  @override
  String get appAccessDesc =>
      'Las siguientes apps pueden acceder a tus datos. Toca una app para gestionar sus permisos.';

  @override
  String get noAppsExternalAccess => 'Ninguna app instalada tiene acceso externo a tus datos.';

  @override
  String get deviceName => 'Nombre del dispositivo';

  @override
  String get deviceId => 'ID del dispositivo';

  @override
  String get firmware => 'Firmware';

  @override
  String get sdCardSync => 'Sincronización de tarjeta SD';

  @override
  String get hardwareRevision => 'Revisión de hardware';

  @override
  String get modelNumber => 'Número de modelo';

  @override
  String get manufacturer => 'Fabricante';

  @override
  String get doubleTap => 'Doble toque';

  @override
  String get ledBrightness => 'Brillo LED';

  @override
  String get micGain => 'Ganancia de micrófono';

  @override
  String get disconnect => 'Desconectar';

  @override
  String get forgetDevice => 'Olvidar dispositivo';

  @override
  String get chargingIssues => 'Problemas de carga';

  @override
  String get disconnectDevice => 'Desconectar dispositivo';

  @override
  String get unpairDevice => 'Desvincular dispositivo';

  @override
  String get unpairAndForget => 'Desvincular y olvidar dispositivo';

  @override
  String get deviceDisconnectedMessage => 'Tu Omi se desconectó 😔';

  @override
  String get deviceUnpairedMessage =>
      'Dispositivo desvinculado. Ve a Configuración > Bluetooth y olvida el dispositivo para completar la desvinculación.';

  @override
  String get unpairDialogTitle => 'Desvincular dispositivo';

  @override
  String get unpairDialogMessage =>
      'Esto desvinculará el dispositivo para que pueda usarse en otro teléfono. Debes ir a Ajustes > Bluetooth y olvidar el dispositivo para completar el proceso.';

  @override
  String get deviceLastKnownLocation => 'Última ubicación conocida';

  @override
  String get deviceApproximateLocation => 'Última ubicación aproximada';

  @override
  String deviceLastSeenWhen(String when) {
    return 'Visto por última vez $when';
  }

  @override
  String get deviceLastSeenJustNow => 'Visto por última vez justo ahora';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'Ubicación guardada $when, antes de que se desconectara';
  }

  @override
  String get openInMaps => 'Abrir en Mapas';

  @override
  String get deviceSaveLastLocation => 'Guardar última ubicación';

  @override
  String get deviceSaveLastLocationDesc =>
      'Permite el acceso a la ubicación para ver dónde se desconecta tu dispositivo la próxima vez.';

  @override
  String get deviceNotConnected => 'Dispositivo no conectado';

  @override
  String get connectDeviceMessage => 'Conecta tu dispositivo Omi para acceder a los ajustes.';

  @override
  String get deviceInfoSection => 'Información del dispositivo';

  @override
  String get customizationSection => 'Personalización';

  @override
  String get hardwareSection => 'Hardware';

  @override
  String get v2Undetected => 'Sincronización sin conexión no disponible';

  @override
  String get v2UndetectedMessage =>
      'La sincronización sin conexión necesita un dispositivo Omi conectado con almacenamiento en tarjeta SD. Tu dispositivo actual no es compatible.';

  @override
  String get endConversation => 'Terminar conversación';

  @override
  String get pauseResume => 'Pausar/Reanudar';

  @override
  String get starConversation => 'Marcar conversación';

  @override
  String get doubleTapAction => 'Acción de doble toque';

  @override
  String get endAndProcess => 'Terminar y procesar';

  @override
  String get pauseResumeRecording => 'Pausar/Reanudar grabación';

  @override
  String get starOngoing => 'Marcar conversación actual';

  @override
  String get off => 'Desactivado';

  @override
  String get max => 'Máx';

  @override
  String get mute => 'Silencio';

  @override
  String get quiet => 'Bajo';

  @override
  String get normal => 'Normal';

  @override
  String get high => 'Alto';

  @override
  String get micGainDescMuted => 'Micrófono silenciado';

  @override
  String get micGainDescLow => 'Muy bajo - para entornos ruidosos';

  @override
  String get micGainDescModerate => 'Bajo - para ruido moderado';

  @override
  String get micGainDescNeutral => 'Neutral - grabación equilibrada';

  @override
  String get micGainDescSlightlyBoosted => 'Ligeramente aumentado - uso normal';

  @override
  String get micGainDescBoosted => 'Aumentado - para entornos silenciosos';

  @override
  String get micGainDescHigh => 'Alto - para voces distantes o suaves';

  @override
  String get micGainDescVeryHigh => 'Muy alto - fuentes muy silenciosas';

  @override
  String get micGainDescMax => 'Máximo - usar con precaución';

  @override
  String get developerSettingsTitle => 'Ajustes de desarrollador';

  @override
  String get saving => 'Guardando…';

  @override
  String get beta => 'BETA';

  @override
  String get transcription => 'Transcripción';

  @override
  String get conversationTimeout => 'Tiempo de espera de conversación';

  @override
  String get conversationTimeoutConfig => 'Cuánto tiempo espera Omi en silencio antes de terminar una conversación';

  @override
  String get importData => 'Importar datos';

  @override
  String get debugDiagnostics => 'Depuración y Diagnóstico';

  @override
  String get endpointUrl => 'URL del endpoint';

  @override
  String get noApiKeys => 'Sin claves API aún';

  @override
  String get createKeyToStart => 'Crea una clave para empezar';

  @override
  String get createKey => 'Crear Clave';

  @override
  String get docs => 'Documentación';

  @override
  String get yourOmiInsights => 'Tus insights de Omi';

  @override
  String get today => 'Hoy';

  @override
  String get thisMonth => 'Este mes';

  @override
  String get thisYear => 'Este año';

  @override
  String get allTime => 'Todo el tiempo';

  @override
  String get noActivityYet => 'Sin actividad aún';

  @override
  String get startConversationToSeeInsights => 'Inicia una conversación con Omi\npara ver tus insights aquí.';

  @override
  String get listening => 'Escuchando';

  @override
  String get listeningSubtitle => 'Tiempo total que Omi ha escuchado activamente.';

  @override
  String get understanding => 'Entendiendo';

  @override
  String get providing => 'Proveyendo';

  @override
  String get providingSubtitle => 'Tareas y notas, capturadas automáticamente.';

  @override
  String get remembering => 'Recordando';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'Gestionar plan';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'Tu plan termina el $date.';
  }

  @override
  String get basicPlan => 'Plan Gratuito';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used de $limit minutos usados';
  }

  @override
  String get upgrade => 'Mejorar';

  @override
  String get upgradeToUnlimited => 'Actualizar a Omi Pro';

  @override
  String basicPlanDesc(int limit) {
    return 'Tu plan incluye $limit minutos gratis al mes.';
  }

  @override
  String get shareStatsMessage => '¡Compartiendo mis estadísticas de Omi! (omi.me - mi asistente IA siempre activo)';

  @override
  String get sharePeriodToday => 'Hoy Omi:';

  @override
  String get sharePeriodMonth => 'Este mes Omi:';

  @override
  String get sharePeriodYear => 'Este año Omi:';

  @override
  String get sharePeriodAllTime => 'Hasta ahora Omi:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 Escuchó por $minutes minutos';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 Entendió $words palabras';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ Entregó $count insights';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 Guardó $count recuerdos';
  }

  @override
  String get debugLogs => 'Registros de depuración';

  @override
  String get debugLogsAutoDelete => 'Se borran automáticamente tras 3 días.';

  @override
  String get noLogFilesFound => 'No se encontraron archivos de registro.';

  @override
  String get omiDebugLog => 'Registro de depuración Omi';

  @override
  String get logShared => 'Registro compartido';

  @override
  String get selectLogFile => 'Seleccionar archivo de registro';

  @override
  String get shareLogs => 'Compartir registros';

  @override
  String get debugLogCleared => 'Registro de depuración limpiado';

  @override
  String get exportStarted => 'Exportación iniciada. Puede tardar unos segundos…';

  @override
  String get exportAllData => 'Exportar todos los datos';

  @override
  String get exportDataDesc => 'Exportar conversaciones a un archivo JSON';

  @override
  String get exportedConversations => 'Conversaciones exportadas de Omi';

  @override
  String get exportShared => 'Exportación compartida';

  @override
  String get deleteKnowledgeGraphTitle => '¿Borrar Gráfico de Conocimiento?';

  @override
  String get knowledgeGraphDeleted => 'Gráfico de conocimiento eliminado';

  @override
  String deleteGraphFailed(String error) {
    return 'Error al borrar el gráfico: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'Borrar gráfico de conocimiento';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'Servidor MCP';

  @override
  String get mcpServerDesc => 'Conectar asistentes IA con tus datos';

  @override
  String get serverUrl => 'URL del servidor';

  @override
  String get urlCopied => 'URL copiada';

  @override
  String get apiKeyAuth => 'Autenticación API Key';

  @override
  String get header => 'Cabecera';

  @override
  String get authorizationBearer => 'Authorization: Bearer <key>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'Client ID';

  @override
  String get clientSecret => 'Client Secret';

  @override
  String get useMcpApiKey => 'Usa tu clave API MCP';

  @override
  String get webhooks => 'Webhooks';

  @override
  String get conversationEvents => 'Eventos de conversación';

  @override
  String get newConversationCreated => 'Nueva conversación creada';

  @override
  String get realtimeTranscript => 'Transcripción en tiempo real';

  @override
  String get transcriptReceived => 'Transcripción recibida';

  @override
  String get audioBytes => 'Bytes de audio';

  @override
  String get audioDataReceived => 'Datos de audio recibidos';

  @override
  String get intervalSeconds => 'Intervalo (segundos)';

  @override
  String get daySummary => 'Resumen del día';

  @override
  String get summaryGenerated => 'Resumen generado';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'Copiar configuración';

  @override
  String get configCopied => 'Configuración copiada al portapapeles';

  @override
  String get listeningMins => 'Escuchando (Mins)';

  @override
  String get understandingWords => 'Entendiendo (Palabras)';

  @override
  String get insights => 'Información';

  @override
  String get memories => 'Recuerdos';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return '$used de $limit mins usados este mes';
  }

  @override
  String get visibility => 'Visibilidad';

  @override
  String get visibilitySubtitle => 'Controla qué conversaciones aparecen en tu lista';

  @override
  String get showShortConversations => 'Mostrar conversaciones cortas';

  @override
  String get showShortConversationsDesc => 'Mostrar conversaciones más cortas que el umbral';

  @override
  String get showDiscardedConversations => 'Mostrar conversaciones filtradas';

  @override
  String get showDiscardedConversationsDesc => 'Incluir en Inicio las conversaciones filtradas y con ruido de fondo';

  @override
  String get shortConversationThreshold => 'Umbral de conversación corta';

  @override
  String get shortConversationThresholdSubtitle =>
      'Conversaciones más cortas que esto se ocultan si no está activado arriba';

  @override
  String get durationThreshold => 'Umbral de duración';

  @override
  String get durationThresholdDesc => 'Ocultar conversaciones más cortas que esto';

  @override
  String minLabel(int count) {
    return '$count Min';
  }

  @override
  String get customVocabularyTitle => 'Vocabulario personalizado';

  @override
  String get addWords => 'Añadir palabras';

  @override
  String get addWordsDesc => 'Nombres, términos o palabras inusuales';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'Conectar';

  @override
  String get comingSoon => 'Próximamente';

  @override
  String get integrationsFooter => 'Conecta tus apps para ver datos y métricas en el chat.';

  @override
  String get completeAuthInBrowser => 'Por favor completa la autenticación en tu navegador.';

  @override
  String failedToStartAuth(String appName) {
    return 'Error al iniciar autenticación para $appName';
  }

  @override
  String disconnectAppTitle(String appName) {
    return '¿Desconectar $appName?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'Puedes volver a conectar $appName cuando quieras.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'Desconectado de $appName';
  }

  @override
  String get failedToDisconnect => 'Error al desconectar';

  @override
  String connectTo(String appName) {
    return 'Conectar a $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'Debes autorizar a Omi para acceder a tus datos de $appName.';
  }

  @override
  String get continueAction => 'Continuar';

  @override
  String get languageTitle => 'Idioma';

  @override
  String get primaryLanguage => 'Idioma principal';

  @override
  String get automaticTranslation => 'Traducción automática';

  @override
  String get detectLanguages => 'Detectar 10+ idiomas';

  @override
  String get authorizeSavingRecordings => 'Autorizar guardado de grabaciones';

  @override
  String get thanksForAuthorizing => '¡Gracias por autorizar!';

  @override
  String get needYourPermission => 'Necesitamos tu permiso';

  @override
  String get alreadyGavePermission =>
      'Ya nos diste permiso para guardar tus grabaciones. Aquí un recordatorio de por qué lo necesitamos:';

  @override
  String get wouldLikePermission => 'Nos gustaría tu permiso para guardar tus grabaciones de voz. Aquí está la razón:';

  @override
  String get improveSpeechProfile => 'Mejorar tu perfil de voz';

  @override
  String get improveSpeechProfileDesc => 'Usamos grabaciones para entrenar y mejorar tu perfil personal de voz.';

  @override
  String get trainFamilyProfiles => 'Entrenar perfiles de amigos y familia';

  @override
  String get trainFamilyProfilesDesc =>
      'Tus grabaciones ayudan a reconocer y crear perfiles para tus amigos y familiares.';

  @override
  String get enhanceTranscriptAccuracy => 'Mejorar precisión de transcripción';

  @override
  String get legalNotice => 'Aviso legal: La legalidad de grabar puede variar según tu ubicación.';

  @override
  String get alreadyAuthorized => 'Ya autorizado';

  @override
  String get authorize => 'Autorizar';

  @override
  String get revokeAuthorization => 'Revocar autorización';

  @override
  String get authorizationSuccessful => '¡Autorización exitosa!';

  @override
  String get failedToAuthorize => 'Error al autorizar. Inténtalo de nuevo.';

  @override
  String get authorizationRevoked => 'Autorización revocada.';

  @override
  String get recordingsDeleted => 'Grabaciones borradas.';

  @override
  String get failedToRevoke => 'Error al revocar autorización.';

  @override
  String get permissionRevokedTitle => 'Permiso revocado';

  @override
  String get permissionRevokedMessage => '¿Quieres que borremos todas tus grabaciones existentes también?';

  @override
  String get yes => 'Sí';

  @override
  String get editName => 'Editar nombre';

  @override
  String get howShouldOmiCallYou => '¿Cómo debería llamarte Omi?';

  @override
  String get enterYourName => 'Introduce tu nombre';

  @override
  String get nameCannotBeEmpty => 'El nombre no puede estar vacío';

  @override
  String get nameUpdatedSuccessfully => '¡Nombre actualizado con éxito!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'Leer los calendarios seleccionados. Los eventos nuevos usan $calendar.';
  }

  @override
  String get calendarSettings => 'Ajustes de calendario';

  @override
  String get calendarProviders => 'Proveedores de calendario';

  @override
  String get macOsCalendar => 'Calendario macOS';

  @override
  String get connectMacOsCalendar => 'Conecta tu calendario local de macOS';

  @override
  String get googleCalendar => 'Google Calendar';

  @override
  String get syncGoogleAccount => 'Sincronizar con tu cuenta de Google';

  @override
  String get showMeetingsMenuBar => 'Mostrar reuniones en barra de menú';

  @override
  String get showMeetingsMenuBarDesc => 'Mostrar tu próxima reunión y tiempo restante en la barra de menú de macOS';

  @override
  String get showEventsNoParticipants => 'Mostrar eventos sin participantes';

  @override
  String get showEventsNoParticipantsDesc =>
      'Si activado, \'Próximamente\' mostrará eventos sin participantes o enlaces de video.';

  @override
  String get yourMeetings => 'Tus reuniones';

  @override
  String get refresh => 'Actualizar';

  @override
  String get noUpcomingMeetings => 'No hay reuniones próximas';

  @override
  String get checkingNextDays => 'Revisando los próximos 30 días';

  @override
  String get tomorrow => 'Mañana';

  @override
  String get googleCalendarComingSoon => '¡Integración con Google Calendar pronto!';

  @override
  String connectedAsUser(String userId) {
    return 'Conectado como: $userId';
  }

  @override
  String get defaultWorkspace => 'Espacio de trabajo por defecto';

  @override
  String get tasksCreatedInWorkspace => 'Las tareas se crearán en este espacio';

  @override
  String get defaultProjectOptional => 'Proyecto por defecto (Opcional)';

  @override
  String get leaveUnselectedTasks => 'Dejar sin seleccionar para tareas sin proyecto';

  @override
  String get noProjectsInWorkspace => 'No se encontraron proyectos en este espacio';

  @override
  String get conversationTimeoutDesc => 'Elige cuánto tiempo esperar en silencio antes de terminar:';

  @override
  String get timeout2Minutes => '2 minutos';

  @override
  String get timeout2MinutesDesc => 'Terminar tras 2 minutos de silencio';

  @override
  String get timeout5Minutes => '5 minutos';

  @override
  String get timeout5MinutesDesc => 'Terminar tras 5 minutos de silencio';

  @override
  String get timeout10Minutes => '10 minutos';

  @override
  String get timeout10MinutesDesc => 'Terminar tras 10 minutos de silencio';

  @override
  String get timeout30Minutes => '30 minutos';

  @override
  String get timeout30MinutesDesc => 'Terminar tras 30 minutos de silencio';

  @override
  String get timeout4Hours => '4 horas';

  @override
  String get timeout4HoursDesc => 'Terminar tras 4 horas de silencio';

  @override
  String get conversationEndAfterHours => 'Las conversaciones terminan tras 4 horas de silencio';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'Las conversaciones terminan tras $minutes minuto(s) de silencio';
  }

  @override
  String get tellUsPrimaryLanguage => 'Dinos tu idioma principal';

  @override
  String get languageForTranscription => 'Omi usa este idioma para las transcripciones, los resúmenes y los recuerdos.';

  @override
  String get singleLanguageModeInfo => 'Modo de un solo idioma activado.';

  @override
  String get searchLanguageHint => 'Buscar idioma por nombre o código';

  @override
  String get noLanguagesFound => 'No se encontraron idiomas';

  @override
  String get skip => 'Saltar';

  @override
  String languageSetTo(String language) {
    return 'Idioma establecido a $language';
  }

  @override
  String get failedToSetLanguage => 'Error al establecer idioma';

  @override
  String appSettings(String appName) {
    return 'Ajustes de $appName';
  }

  @override
  String disconnectFromApp(String appName) {
    return '¿Desconectar de $appName?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'Esto eliminará tu autenticación de $appName.';
  }

  @override
  String connectedToApp(String appName) {
    return 'Conectado a $appName';
  }

  @override
  String get account => 'Cuenta';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'Tus tareas se sincronizan con tu cuenta de $appName';
  }

  @override
  String get defaultSpace => 'Espacio por defecto';

  @override
  String get selectSpaceInWorkspace => 'Selecciona un espacio';

  @override
  String get noSpacesInWorkspace => 'No hay espacios en este entorno';

  @override
  String get defaultList => 'Lista por defecto';

  @override
  String get tasksAddedToList => 'Las tareas se añadirán a esta lista';

  @override
  String get noListsInSpace => 'No hay listas en este espacio';

  @override
  String failedToLoadRepos(String error) {
    return 'Error al cargar repositorios: $error';
  }

  @override
  String get defaultRepoSaved => 'Repositorio por defecto guardado';

  @override
  String get failedToSaveDefaultRepo => 'Error al guardar repositorio por defecto';

  @override
  String get defaultRepository => 'Repositorio por defecto';

  @override
  String get selectDefaultRepoDesc => 'Elige un repo por defecto para crear issues.';

  @override
  String get noReposFound => 'No se encontraron repositorios';

  @override
  String get private => 'Privado';

  @override
  String updatedDate(String date) {
    return 'Actualizado el $date';
  }

  @override
  String get yesterday => 'Ayer';

  @override
  String daysAgo(int count) {
    return 'hace $count días';
  }

  @override
  String get oneWeekAgo => 'hace 1 semana';

  @override
  String weeksAgo(int count) {
    return 'hace $count semanas';
  }

  @override
  String get oneMonthAgo => 'hace 1 mes';

  @override
  String monthsAgo(int count) {
    return 'hace $count meses';
  }

  @override
  String get issuesCreatedInRepo => 'Los issues se crearán en tu repo por defecto';

  @override
  String get taskIntegrations => 'Integraciones de tareas';

  @override
  String get configureSettings => 'Configurar ajustes';

  @override
  String get completeAuthBrowser =>
      'Por favor completa la autenticación en tu navegador. Al terminar, vuelve a la app.';

  @override
  String failedToStartAppAuth(String appName) {
    return 'Error al iniciar autenticación de $appName';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'Conectar a $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'Necesitas autorizar a Omi para crear tareas en tu cuenta de $appName. Esto abrirá tu navegador para autenticación.';
  }

  @override
  String get continueButton => 'Continuar';

  @override
  String appIntegration(String appName) {
    return 'Integración $appName';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName aún no es compatible.';
  }

  @override
  String get gotIt => 'Entendido';

  @override
  String get tasksExportedOneApp => 'Las tareas solo se pueden exportar a una app a la vez.';

  @override
  String get completeYourUpgrade => 'Completa tu mejora';

  @override
  String get importConfiguration => 'Importar configuración';

  @override
  String get exportConfiguration => 'Exportar configuración';

  @override
  String get bringYourOwn => 'Trae el tuyo';

  @override
  String get payYourSttProvider => 'Gratis en Omi. Pagas directamente a tu proveedor de transcripción.';

  @override
  String get omiUnlimited => 'Omi Ilimitado';

  @override
  String get hostRequired => 'Host es requerido';

  @override
  String get validPortRequired => 'Puerto válido requerido';

  @override
  String get validWebsocketUrlRequired => 'URL WebSocket válida requerida (wss://)';

  @override
  String get apiUrlRequired => 'URL API requerida';

  @override
  String get apiKeyRequired => 'API Key requerida';

  @override
  String get invalidJsonConfig => 'JSON inválido';

  @override
  String errorSaving(String error) {
    return 'Error guardando: $error';
  }

  @override
  String get configCopiedToClipboard => 'Configuración copiada al portapapeles';

  @override
  String get pasteJsonConfig => 'Pega tu configuración JSON abajo:';

  @override
  String get addApiKeyAfterImport => 'Debes añadir tu propia API key tras importar';

  @override
  String get paste => 'Pegar';

  @override
  String get import => 'Importar';

  @override
  String get invalidProviderInConfig => 'Proveedor inválido en configuración';

  @override
  String importedConfig(String providerName) {
    return 'Configuración de $providerName importada';
  }

  @override
  String invalidJson(String error) {
    return 'JSON inválido: $error';
  }

  @override
  String get provider => 'Proveedor';

  @override
  String get live => 'En vivo';

  @override
  String get onDevice => 'En el dispositivo';

  @override
  String get apiUrl => 'URL API';

  @override
  String get enterSttHttpEndpoint => 'Ingresa tu endpoint STT HTTP';

  @override
  String get websocketUrl => 'URL WebSocket';

  @override
  String get enterLiveSttWebsocket => 'Ingresa tu endpoint STT WebSocket';

  @override
  String get apiKey => 'Clave API';

  @override
  String get enterApiKey => 'Ingresa tu API Key';

  @override
  String get storedLocallyNeverShared =>
      'La clave de API se guarda en este teléfono y se envía a tu proveedor de transcripción.';

  @override
  String get host => 'Host';

  @override
  String get port => 'Puerto';

  @override
  String get advanced => 'Avanzado';

  @override
  String get configuration => 'Configuración';

  @override
  String get requestConfiguration => 'Configuración de petición';

  @override
  String get responseSchema => 'Esquema de respuesta';

  @override
  String get modified => 'Modificado';

  @override
  String get resetRequestConfig => 'Restablecer configuración de petición';

  @override
  String get logs => 'Registros';

  @override
  String get logsCopied => 'Registros copiados';

  @override
  String get noLogsYet => 'Aún no hay registros. Graba algo para ver las solicitudes a tu proveedor de transcripción.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device graba en un formato que este proveedor no puede leer ($reason), así que se usará la transcripción de Omi.';
  }

  @override
  String get omiTranscription => 'Transcripción Omi';

  @override
  String get instantSpeakerLabels => 'Etiquetas de hablante instantáneas';

  @override
  String get languageTranslation => 'Traducción en 100+ idiomas';

  @override
  String get autoLanguageDetection => 'Detección automática de idioma';

  @override
  String get saveChanges => 'Guardar cambios';

  @override
  String get resetToDefault => 'Restablecer a predeterminado';

  @override
  String get viewTemplate => 'Ver plantilla';

  @override
  String get trySomethingLike => 'Prueba algo como…';

  @override
  String get tryIt => 'Probar';

  @override
  String get creatingPlan => 'Creando plan';

  @override
  String get developingLogic => 'Desarrollando lógica';

  @override
  String get designingApp => 'Diseñando App';

  @override
  String get generatingIconStep => 'Generando ícono';

  @override
  String get finalTouches => 'Toques finales';

  @override
  String get processing => 'Procesando';

  @override
  String get features => 'Funcionalidades';

  @override
  String get creatingYourApp => 'Creando tu App…';

  @override
  String get generatingIcon => 'Generando ícono…';

  @override
  String get whatShouldWeMake => '¿Qué deberíamos hacer?';

  @override
  String get appName => 'App Name';

  @override
  String get description => 'Descripción';

  @override
  String get publicLabel => 'Público';

  @override
  String get privateLabel => 'Privado';

  @override
  String get free => 'Gratis';

  @override
  String get perMonth => '/ mes';

  @override
  String get tailoredConversationSummaries => 'Resúmenes de conversación a medida';

  @override
  String get customChatbotPersonality => 'Personalidad de chatbot personalizada';

  @override
  String get makePublic => 'Hacer público';

  @override
  String get anyoneCanDiscover => 'Cualquiera puede descubrir tu App';

  @override
  String get onlyYouCanUse => 'Solo tú puedes usar esta App';

  @override
  String get paidApp => 'App de pago';

  @override
  String get usersPayToUse => 'Los usuarios pagan por usar tu App';

  @override
  String get freeForEveryone => 'Gratis para todos';

  @override
  String get perMonthLabel => '/ mes';

  @override
  String get creating => 'Creando…';

  @override
  String get createApp => 'Crear aplicación';

  @override
  String get searchingForDevices => 'Buscando dispositivos';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'dispositivos',
      one: 'dispositivo',
    );
    return '$count $_temp0 cerca';
  }

  @override
  String get pairingSuccessful => '¡Conexión establecida!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Error conectando con Apple Watch: $error';
  }

  @override
  String get dontShowAgain => 'No mostrar de nuevo';

  @override
  String get iUnderstand => 'Entiendo';

  @override
  String get enableBluetooth => 'Activar Bluetooth';

  @override
  String get bluetoothNeeded => 'Omi necesita Bluetooth para conectar tu wearable.';

  @override
  String get contactSupport => '¿Contactar soporte?';

  @override
  String get connectLater => 'Conectar más tarde';

  @override
  String get grantPermissions => 'Conceder permisos';

  @override
  String get backgroundActivity => 'Actividad en segundo plano';

  @override
  String get backgroundActivityDesc => 'Omi puede seguir grabando cuando la pantalla está apagada o usas otra app.';

  @override
  String get locationAccess => 'Acceso a ubicación';

  @override
  String get locationAccessDesc => 'Para que Omi anote dónde tuvieron lugar tus conversaciones.';

  @override
  String get notifications => 'Notificaciones';

  @override
  String get notificationsDesc =>
      'Para que Omi te envíe resúmenes de conversaciones, recordatorios de tareas y respuestas de tus apps.';

  @override
  String get locationServiceDisabled => 'Servicio de ubicación desactivado';

  @override
  String get locationServiceDisabledDesc =>
      'Los servicios de ubicación están desactivados en este dispositivo. Actívalos en Ajustes.';

  @override
  String get backgroundLocationDenied => 'Acceso a ubicación en segundo plano denegado';

  @override
  String get backgroundLocationDeniedDesc => 'Por favor permite \'Siempre\' en los ajustes de ubicación';

  @override
  String get lovingOmi => '¿Te gusta Omi?';

  @override
  String get maybeLater => 'Quizás más tarde';

  @override
  String get speechProfileIntro => 'Omi necesita aprender tus objetivos y tu voz. Podrás modificarlo más tarde.';

  @override
  String get getStarted => 'Empezar';

  @override
  String get allDone => '¡Listo!';

  @override
  String get skipThisQuestion => 'Saltar esta pregunta';

  @override
  String get skipForNow => 'Omitir por ahora';

  @override
  String get connectionError => 'Error de conexión';

  @override
  String get connectionErrorDesc => 'Fallo al conectar con el servidor.';

  @override
  String get invalidRecordingMultipleSpeakers => 'Grabación inválida';

  @override
  String get multipleSpeakersDesc => 'Parece haber múltiples hablantes.';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'No se detectó suficiente habla.';

  @override
  String get invalidRecordingDesc => 'Asegúrate de hablar al menos 5 segundos.';

  @override
  String get areYouThere => '¿Estás ahí?';

  @override
  String get noSpeechDesc => 'No pudimos detectar habla.';

  @override
  String get connectionLost => 'Conexión perdida';

  @override
  String get connectionLostDesc => 'Se perdió la conexión.';

  @override
  String get tryAgain => 'Intentar de nuevo';

  @override
  String get connectOmiOmiGlass => 'Conectar Omi / OmiGlass';

  @override
  String get continueWithoutDevice => 'Continuar sin dispositivo';

  @override
  String get permissionsRequired => 'Permisos requeridos';

  @override
  String get permissionsRequiredDesc => 'Esta app requiere permisos de Bluetooth y Ubicación.';

  @override
  String get openSettings => 'Abrir ajustes';

  @override
  String get whatsYourName => '¿Cómo te llamas?';

  @override
  String get speakTranscribeSummarize => 'Tú hablas. Omi toma notas.';

  @override
  String get signInWithApple => 'Iniciar sesión con Apple';

  @override
  String get signInWithGoogle => 'Iniciar sesión con Google';

  @override
  String get byContinuingAgree => 'Al continuar, aceptas nuestros ';

  @override
  String get termsOfUse => 'Términos de uso';

  @override
  String get omiYourAiCompanion => 'Omi – Tu compañero IA';

  @override
  String get captureEveryMoment => 'Omi graba tus conversaciones y escribe\nel resumen y las tareas por ti.';

  @override
  String get appleWatchSetup => 'Configuración Apple Watch';

  @override
  String get permissionRequestedExclaim => 'Vuelve a tu Apple Watch';

  @override
  String get microphonePermission => 'Permite que Omi te escuche';

  @override
  String get permissionGrantedNow => 'Abre Omi en tu Apple Watch y toca Continuar aquí.';

  @override
  String get needMicrophonePermission =>
      'Omi necesita acceso al micrófono para grabar conversaciones. Toca Continuar y elige si permitir el acceso en tu iPhone. Si Omi se cierra en tu reloj, vuelve a abrirlo.';

  @override
  String get grantPermissionButton => 'Continuar';

  @override
  String get needHelp => '¿Necesitas ayuda?';

  @override
  String get troubleshootingSteps =>
      'Instala y abre Omi en tu reloj. Permite el acceso al micrófono si quieres grabar. Si la app se cierra, vuelve a abrirla. Después, toca Continuar en tu iPhone.';

  @override
  String get recordingStartedSuccessfully => '¡Grabación iniciada con éxito!';

  @override
  String get permissionNotGrantedYet =>
      'Omi todavía necesita acceso al micrófono. Revisa tu configuración y vuelve a abrir Omi en tu reloj.';

  @override
  String get errorRequestingPermission => 'No pudimos solicitar el acceso al micrófono. Inténtalo de nuevo.';

  @override
  String get errorStartingRecording => 'No pudimos comprobar la conexión de tu Apple Watch. Inténtalo de nuevo.';

  @override
  String get selectPrimaryLanguage => 'Selecciona tu idioma principal';

  @override
  String get languageBenefits => 'Omi escribirá lo que digas y creará resúmenes y recuerdos en este idioma.';

  @override
  String get whatsYourPrimaryLanguage => '¿Cuál es tu idioma principal?';

  @override
  String get selectYourLanguage => 'Selecciona tu idioma';

  @override
  String get actionItemsTitle => 'Tareas';

  @override
  String get actionItemsDescription => 'Toca para editar • Mantén para seleccionar • Desliza para acciones';

  @override
  String get tabToDo => 'Pendiente';

  @override
  String get tabDone => 'Hecho';

  @override
  String get tabOld => 'Antiguo';

  @override
  String get emptyTodoMessage => '🎉 ¡Todo hecho!\nNo hay tareas pendientes';

  @override
  String get emptyDoneMessage => 'No hay elementos hechos aún';

  @override
  String get emptyOldMessage => '✅ No hay tareas antiguas';

  @override
  String get noItems => 'Sin elementos';

  @override
  String get actionItemMarkedIncomplete => 'Tarea marcada como incompleta';

  @override
  String get actionItemCompleted => 'Tarea completada';

  @override
  String get deleteActionItemTitle => 'Eliminar tarea';

  @override
  String get deleteActionItemMessage => '¿Borrar esta tarea?';

  @override
  String get deleteSelectedItemsTitle => 'Borrar seleccionados';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return '¿Borrar $count tarea$s de la selección?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'Tarea \"$description\" borrada';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count tarea$s eliminada(s)';
  }

  @override
  String get failedToDeleteItem => 'Error al borrar tarea';

  @override
  String get failedToDeleteItems => 'Error al borrar elementos';

  @override
  String get failedToDeleteSomeItems => 'Error al borrar algunos elementos';

  @override
  String get welcomeActionItemsTitle => 'Listo para tareas';

  @override
  String get welcomeActionItemsDescription =>
      'Tu IA extraerá automáticamente tareas de tus conversaciones. Aparecerán aquí cuando se creen.';

  @override
  String get autoExtractionFeature => 'Extraído automáticamente de conversaciones';

  @override
  String get editSwipeFeature => 'Toca, desliza, gestiona';

  @override
  String itemsSelected(int count) {
    return '$count seleccionados';
  }

  @override
  String get selectAll => 'Seleccionar todo';

  @override
  String get deleteSelected => 'Borrar seleccionados';

  @override
  String get searchMemories => 'Buscar recuerdos';

  @override
  String get memoryDeleted => 'Recuerdo borrado';

  @override
  String get memoryHistoryPartial =>
      'Parte del historial de recuerdos no está disponible. Se muestra el historial recibido hasta ahora.';

  @override
  String get memoryHistory => 'Historial';

  @override
  String get recordingWithYourPhone => 'Grabando con tu teléfono';

  @override
  String get wrapUp => 'Terminar';

  @override
  String get recordingDiscarded => 'Grabación descartada';

  @override
  String get undo => 'Deshacer';

  @override
  String get noMemoriesYet => 'Aún no hay recuerdos';

  @override
  String get noAutoMemories => 'No hay recuerdos automáticos';

  @override
  String get noManualMemories => 'No hay recuerdos manuales';

  @override
  String get noMemoriesInCategories => 'No hay recuerdos en estas categorías';

  @override
  String get noMemoriesFound => 'No se encontraron recuerdos';

  @override
  String get addFirstMemory => 'Añade tu primer recuerdo';

  @override
  String get clearMemoryTitle => '¿Borrar memoria de Omi?';

  @override
  String get clearMemoryMessage => 'Se borrarán todos tus recuerdos. Esta acción no se puede deshacer.';

  @override
  String get clearMemoryButton => 'Borrar memoria';

  @override
  String get memoryClearedSuccess => 'Memoria borrada';

  @override
  String get noMemoriesToDelete => 'No hay recuerdos para eliminar';

  @override
  String get createMemoryTooltip => 'Crear nuevo recuerdo';

  @override
  String get createActionItemTooltip => 'Crear nueva tarea';

  @override
  String get memoryManagement => 'Gestión de memoria';

  @override
  String get filterMemories => 'Filtrar recuerdos';

  @override
  String totalMemoriesCount(int count) {
    return 'Tienes $count recuerdos';
  }

  @override
  String get publicMemories => 'Recuerdos públicos';

  @override
  String get privateMemories => 'Recuerdos privados';

  @override
  String get makeAllPrivate => 'Hacer todo privado';

  @override
  String get makeAllPublic => 'Hacer todo público';

  @override
  String get deleteAllMemories => 'Eliminar todos los recuerdos';

  @override
  String get allMemoriesPrivateResult => 'Todos los recuerdos son ahora privados';

  @override
  String get allMemoriesPublicResult => 'Todos los recuerdos son ahora públicos';

  @override
  String get newMemory => '✨ Nueva memoria';

  @override
  String get editMemory => '✏️ Editar memoria';

  @override
  String get pinAsBaseline => 'Fijar como base';

  @override
  String get unpinAsBaseline => 'Dejar de fijar como base';

  @override
  String get baselineMemory => 'Memoria base';

  @override
  String get memoryContentHint => 'Prefiero las reuniones por la mañana.';

  @override
  String get failedToSaveMemory => 'Error al guardar.';

  @override
  String get saveMemory => 'Guardar recuerdo';

  @override
  String get retry => 'Reintentar';

  @override
  String get createActionItem => 'Crear tarea';

  @override
  String get editActionItem => 'Editar tarea';

  @override
  String get actionItemDescriptionHint => '¿Qué hay que hacer?';

  @override
  String get actionItemDescriptionEmpty => 'La descripción de la tarea no puede estar vacía.';

  @override
  String get actionItemUpdated => 'Tarea actualizada';

  @override
  String get failedToUpdateActionItem => 'Error al actualizar la tarea';

  @override
  String get actionItemCreated => 'Tarea creada';

  @override
  String get failedToCreateActionItem => 'Error al crear la tarea';

  @override
  String get dueDate => 'Fecha de vencimiento';

  @override
  String get time => 'Hora';

  @override
  String get addDueDate => 'Añadir fecha límite';

  @override
  String get pressDoneToSave => 'Pulsa Hecho para guardar';

  @override
  String get pressDoneToCreate => 'Pulsa Hecho para crear';

  @override
  String get filterAll => 'Todos';

  @override
  String get filterSystem => 'Sobre ti';

  @override
  String get filterInteresting => 'Perspectivas';

  @override
  String get filterManual => 'Manual';

  @override
  String get completed => 'Completado';

  @override
  String get markComplete => 'Marcar como completado';

  @override
  String get actionItemDeleted => 'Tarea eliminada';

  @override
  String get failedToDeleteActionItem => 'Error al eliminar la tarea';

  @override
  String get deleteActionItemConfirmTitle => 'Borrar tarea';

  @override
  String get deleteActionItemConfirmMessage => '¿Borrar esta tarea?';

  @override
  String get appLanguage => 'Idioma de la App';

  @override
  String get appInterfaceSectionTitle => 'Interfaz de la aplicación';

  @override
  String get speechTranscriptionSectionTitle => 'Voz y transcripción';

  @override
  String get languageSettingsHelperText =>
      'El idioma de la aplicación cambia los menús y botones. El idioma principal afecta cómo se transcriben tus grabaciones.';

  @override
  String get translationNotice => 'Aviso de traducción';

  @override
  String get translationNoticeMessage =>
      'Omi traduce las conversaciones a tu idioma principal. Actualízalo en cualquier momento en Ajustes → Perfiles.';

  @override
  String get pleaseCheckInternetConnection => 'Por favor, verifica tu conexión a Internet e inténtalo de nuevo';

  @override
  String get pleaseSelectReason => 'Por favor, selecciona un motivo';

  @override
  String get tellUsMoreWhatWentWrong => 'Cuéntanos más sobre qué salió mal…';

  @override
  String get selectText => 'Seleccionar texto';

  @override
  String maximumGoalsAllowed(int count) {
    return 'Máximo $count objetivos permitidos';
  }

  @override
  String get conversationCannotBeMerged =>
      'Esta conversación no se puede fusionar (bloqueada o ya en proceso de fusión)';

  @override
  String get pleaseEnterFolderName => 'Por favor, introduce un nombre de carpeta';

  @override
  String get failedToCreateFolder => 'Error al crear la carpeta';

  @override
  String get failedToUpdateFolder => 'Error al actualizar la carpeta';

  @override
  String get folderName => 'Nombre de carpeta';

  @override
  String get descriptionOptional => 'Descripción (opcional)';

  @override
  String get failedToDeleteFolder => 'Error al eliminar la carpeta';

  @override
  String get editFolder => 'Editar carpeta';

  @override
  String get deleteFolder => 'Eliminar carpeta';

  @override
  String get transcriptCopiedToClipboard => 'Transcripción copiada al portapapeles';

  @override
  String get summaryCopiedToClipboard => 'Resumen copiado al portapapeles';

  @override
  String get conversationUrlCouldNotBeShared => 'No se pudo compartir la URL de la conversación.';

  @override
  String get urlCopiedToClipboard => 'URL copiada al portapapeles';

  @override
  String get exportTranscript => 'Exportar transcripción';

  @override
  String get exportSummary => 'Exportar resumen';

  @override
  String get exportButton => 'Exportar';

  @override
  String get actionItemsCopiedToClipboard => 'Tareas copiadas al portapapeles';

  @override
  String get summarize => 'Resumir';

  @override
  String get generateSummary => 'Generar resumen';

  @override
  String get conversationNotFoundOrDeleted => 'Conversación no encontrada o ha sido eliminada';

  @override
  String get deleteMemory => 'Eliminar memoria';

  @override
  String get thisActionCannotBeUndone => 'Esta acción no se puede deshacer.';

  @override
  String memoriesCount(int count) {
    return '$count memorias';
  }

  @override
  String get noMemoriesInCategory => 'Aún no hay memorias en esta categoría';

  @override
  String get addYourFirstMemory => 'Añade tu primer recuerdo';

  @override
  String get firmwareDisconnectUsb => 'Desconectar USB';

  @override
  String get firmwareUsbWarning => 'La conexión USB durante las actualizaciones puede dañar tu dispositivo.';

  @override
  String get firmwareBatteryRequirement => 'Batería superior al 30%';

  @override
  String get firmwareEnsureBattery => 'Asegúrate de que tu dispositivo tiene un 30% de batería.';

  @override
  String get firmwareStableConnection => 'Conexión estable';

  @override
  String get firmwareConnectWifi => 'Conéctate a WiFi o datos móviles.';

  @override
  String failedToStartUpdate(String error) {
    return 'Error al iniciar la actualización: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'Antes de actualizar, asegúrate:';

  @override
  String get confirmed => '¡Confirmado!';

  @override
  String get release => 'Soltar';

  @override
  String get slideToUpdate => 'Desliza para actualizar';

  @override
  String copiedToClipboard(String title) {
    return '$title copiado al portapapeles';
  }

  @override
  String get batteryLevel => 'Nivel de batería';

  @override
  String get charging => 'Cargando';

  @override
  String get productUpdate => 'Actualización del producto';

  @override
  String get offline => 'Sin conexión';

  @override
  String get available => 'Disponible';

  @override
  String get unpairDeviceDialogTitle => 'Desvincular dispositivo';

  @override
  String get unpairDeviceDialogMessage =>
      'Esto desvinculará el dispositivo para que pueda conectarse a otro teléfono. Deberás ir a Configuración > Bluetooth y olvidar el dispositivo para completar el proceso.';

  @override
  String get unpair => 'Desvincular';

  @override
  String get unpairAndForgetDevice => 'Desvincular y olvidar dispositivo';

  @override
  String get unknownDevice => 'Desconocido';

  @override
  String get unknown => 'Desconocido';

  @override
  String get productName => 'Nombre del producto';

  @override
  String get serialNumber => 'Número de serie';

  @override
  String get connected => 'Conectado';

  @override
  String get privacyPolicyTitle => 'Política de privacidad';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label copiado';
  }

  @override
  String get noApiKeysYet => 'Aún no hay claves API. Crea una para integrar con tu aplicación.';

  @override
  String get createKeyToGetStarted => 'Crea una clave para comenzar';

  @override
  String get setWhenConversationsAutoEnd => 'Cuánto tiempo espera Omi en silencio antes de terminar una conversación';

  @override
  String get importDataFromOtherSources => 'Importar datos de otras fuentes';

  @override
  String get debugAndDiagnostics => 'Depuración y Diagnóstico';

  @override
  String get autoDeletesAfter3Days => 'Se elimina automáticamente después de 3 días';

  @override
  String get helpsDiagnoseIssues => 'Ayuda a diagnosticar problemas';

  @override
  String get exportStartedMessage => 'Exportación iniciada. Esto puede tardar unos segundos…';

  @override
  String get exportConversationsToJson => 'Exportar conversaciones a un archivo JSON';

  @override
  String get knowledgeGraphDeletedSuccess => 'Grafo de conocimiento eliminado exitosamente';

  @override
  String failedToDeleteGraph(String error) {
    return 'Error al eliminar el grafo: $error';
  }

  @override
  String get connectAiAssistantsToData => 'Conecta asistentes de IA a tus datos';

  @override
  String get realTimeTranscript => 'Transcripción en Tiempo Real';

  @override
  String get experimental => 'Experimental';

  @override
  String get transcriptionDiagnostics => 'Diagnóstico de Transcripción';

  @override
  String get detailedDiagnosticMessages => 'Mensajes de diagnóstico detallados';

  @override
  String get followUpQuestions => 'Preguntas de Seguimiento';

  @override
  String get suggestQuestionsAfterConversations => 'Sugerir preguntas después de las conversaciones';

  @override
  String get goalTracker => 'Rastreador de Objetivos';

  @override
  String get trackPersonalGoalsOnHomepage => 'Sigue tus metas personales en la página de inicio';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'La descripción de la tarea no puede estar vacía';

  @override
  String get saved => 'Guardado';

  @override
  String get overdue => 'Atrasado';

  @override
  String get failedToUpdateDueDate => 'Error al actualizar la fecha de vencimiento';

  @override
  String get markIncomplete => 'Marcar como incompleto';

  @override
  String get editDueDate => 'Editar fecha de vencimiento';

  @override
  String get setDueDate => 'Establecer fecha de vencimiento';

  @override
  String get clearDueDate => 'Borrar fecha de vencimiento';

  @override
  String get failedToClearDueDate => 'Error al borrar la fecha de vencimiento';

  @override
  String get mondayAbbr => 'Lun';

  @override
  String get tuesdayAbbr => 'Mar';

  @override
  String get wednesdayAbbr => 'Mié';

  @override
  String get thursdayAbbr => 'Jue';

  @override
  String get fridayAbbr => 'Vie';

  @override
  String get saturdayAbbr => 'Sáb';

  @override
  String get sundayAbbr => 'Dom';

  @override
  String get howDoesItWork => '¿Cómo funciona?';

  @override
  String get sdCardSyncDescription =>
      'La sincronización de la tarjeta SD importará tus recuerdos de la tarjeta SD a la aplicación';

  @override
  String get checksForAudioFiles => 'Comprueba archivos de audio en la tarjeta SD';

  @override
  String get omiSyncsAudioFiles => 'Omi luego sincroniza los archivos de audio con el servidor';

  @override
  String get serverProcessesAudio => 'El servidor procesa los archivos de audio y crea recuerdos';

  @override
  String get youreAllSet => '¡Estás listo!';

  @override
  String get startUsingOmi => 'Comenzar a usar Omi';

  @override
  String get back => 'Atrás';

  @override
  String get keyboardShortcuts => 'Atajos de Teclado';

  @override
  String get toggleControlBar => 'Alternar barra de control';

  @override
  String get pressKeys => 'Presiona teclas…';

  @override
  String get cmdRequired => '⌘ requerido';

  @override
  String get invalidKey => 'Tecla inválida';

  @override
  String get space => 'Espacio';

  @override
  String get search => 'Buscar';

  @override
  String get searchPlaceholder => 'Buscar';

  @override
  String get untitledConversation => 'Conversación sin título';

  @override
  String countRemaining(String count) {
    return '$count restantes';
  }

  @override
  String get addGoal => 'Añadir objetivo';

  @override
  String get editGoal => 'Editar objetivo';

  @override
  String get icon => 'Icono';

  @override
  String get goalTitle => 'Título del objetivo';

  @override
  String get current => 'Actual';

  @override
  String get target => 'Objetivo';

  @override
  String get saveGoal => 'Guardar';

  @override
  String get goals => 'Objetivos';

  @override
  String get tapToAddGoal => 'Toca para añadir un objetivo';

  @override
  String welcomeBack(String name) {
    return 'Bienvenido de nuevo, $name';
  }

  @override
  String get yourConversations => 'Tus conversaciones';

  @override
  String get reviewAndManageConversations => 'Revisa y gestiona tus conversaciones capturadas';

  @override
  String get useMobileAppToCapture => 'Usa tu aplicación móvil para capturar audio';

  @override
  String get showAll => 'Mostrar todo →';

  @override
  String get noTasksForToday => 'No hay tareas para hoy.\nPregúntale a Omi por más tareas o créalas manualmente.';

  @override
  String get dailyScore => 'PUNTUACIÓN DIARIA';

  @override
  String get searchResults => 'Resultados de búsqueda';

  @override
  String get actionItems => 'Tareas';

  @override
  String get tasksToday => 'Hoy';

  @override
  String get tasksTomorrow => 'Mañana';

  @override
  String get tasksNoDeadline => 'Sin plazo';

  @override
  String get tasksLater => 'Más tarde';

  @override
  String get loadingTasks => 'Cargando tareas…';

  @override
  String get tasks => 'Tareas';

  @override
  String get swipeTasksToIndent => 'Desliza tareas para sangrar, arrastra entre categorías';

  @override
  String get create => 'Crear';

  @override
  String get noTasksYet => 'Aún no hay tareas';

  @override
  String get tasksFromConversationsWillAppear =>
      'Las tareas de tus conversaciones aparecerán aquí.\nHaz clic en Crear para añadir una manualmente.';

  @override
  String get monthJan => 'Ene';

  @override
  String get monthFeb => 'Feb';

  @override
  String get monthMar => 'Mar';

  @override
  String get monthApr => 'Abr';

  @override
  String get monthMay => 'Mayo';

  @override
  String get monthJun => 'Jun';

  @override
  String get monthJul => 'Jul';

  @override
  String get monthAug => 'Ago';

  @override
  String get monthSep => 'Sep';

  @override
  String get monthOct => 'Oct';

  @override
  String get monthNov => 'Nov';

  @override
  String get monthDec => 'Dic';

  @override
  String get timePM => 'PM';

  @override
  String get timeAM => 'AM';

  @override
  String get actionItemUpdatedSuccessfully => 'Tarea actualizada correctamente';

  @override
  String get actionItemCreatedSuccessfully => 'Tarea creada correctamente';

  @override
  String get actionItemDeletedSuccessfully => 'Tarea eliminada correctamente';

  @override
  String get deleteActionItem => 'Eliminar tarea';

  @override
  String get deleteActionItemConfirmation => '¿Borrar esta tarea? Esta acción no se puede deshacer.';

  @override
  String get enterActionItemDescription => 'Ingresa la descripción de la tarea';

  @override
  String get markAsCompleted => 'Marcar como completada';

  @override
  String get setDueDateAndTime => 'Establecer fecha y hora de vencimiento';

  @override
  String get reloadingApps => 'Recargando aplicaciones…';

  @override
  String get loadingApps => 'Cargando aplicaciones…';

  @override
  String get browseInstallCreateApps => 'Explora, instala y crea aplicaciones';

  @override
  String get all => 'All';

  @override
  String get open => 'Abrir';

  @override
  String get install => 'Instalar';

  @override
  String get noAppsAvailable => 'No hay aplicaciones disponibles';

  @override
  String get unableToLoadApps => 'No se pueden cargar las aplicaciones';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'Intenta ajustar tus términos de búsqueda o filtros';

  @override
  String get checkBackLaterForNewApps => 'Vuelve más tarde para ver nuevas aplicaciones';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain =>
      'Por favor, verifica tu conexión a Internet e inténtalo de nuevo';

  @override
  String get createNewApp => 'Crear nueva aplicación';

  @override
  String get buildSubmitCustomOmiApp => 'Construye y envía tu aplicación Omi personalizada';

  @override
  String get submittingYourApp => 'Enviando tu aplicación…';

  @override
  String get preparingFormForYou => 'Preparando el formulario para ti…';

  @override
  String get appDetails => 'Detalles de la aplicación';

  @override
  String get paymentDetails => 'Detalles de pago';

  @override
  String get previewAndScreenshots => 'Vista previa y capturas de pantalla';

  @override
  String get appCapabilities => 'Capacidades de la aplicación';

  @override
  String get aiPrompts => 'Indicaciones de IA';

  @override
  String get chatPrompt => 'Indicación de chat';

  @override
  String get chatPromptPlaceholder =>
      'Eres una aplicación increíble, tu trabajo es responder a las consultas de los usuarios y hacerlos sentir bien…';

  @override
  String get conversationPrompt => 'Indicación de conversación';

  @override
  String get conversationPromptPlaceholder =>
      'Eres una aplicación increíble, se te dará una transcripción y resumen de una conversación…';

  @override
  String get notificationScopes => 'Ámbitos de notificación';

  @override
  String get appPrivacyAndTerms => 'Privacidad y términos de la aplicación';

  @override
  String get makeMyAppPublic => 'Hacer pública mi aplicación';

  @override
  String get submitAppTermsAgreement =>
      'Al enviar esta aplicación, acepto los Términos de Servicio y la Política de Privacidad de Omi AI';

  @override
  String get submitApp => 'Enviar aplicación';

  @override
  String get needHelpGettingStarted => '¿Necesitas ayuda para comenzar?';

  @override
  String get clickHereForAppBuildingGuides => 'Haz clic aquí para guías de creación de aplicaciones y documentación';

  @override
  String get submitAppQuestion => '¿Enviar aplicación?';

  @override
  String get submitAppPublicDescription =>
      'Tu aplicación será revisada y publicada. Puedes comenzar a usarla inmediatamente, ¡incluso durante la revisión!';

  @override
  String get submitAppPrivateDescription =>
      'Tu aplicación será revisada y estará disponible para ti de forma privada. Puedes comenzar a usarla inmediatamente, ¡incluso durante la revisión!';

  @override
  String get startEarning => '¡Comienza a ganar! 💰';

  @override
  String get connectStripeOrPayPal => 'Conecta Stripe o PayPal para recibir pagos por tu aplicación.';

  @override
  String get connectNow => 'Conectar ahora';

  @override
  String get installsCount => 'Instalaciones';

  @override
  String get uninstallApp => 'Desinstalar aplicación';

  @override
  String get subscribe => 'Suscribirse';

  @override
  String get dataAccessNotice => 'Aviso de acceso a datos';

  @override
  String get dataAccessWarning =>
      'Esta aplicación accederá a sus datos. Omi AI no es responsable de cómo esta aplicación utiliza, modifica o elimina sus datos';

  @override
  String get installApp => 'Instalar aplicación';

  @override
  String get betaTesterNotice =>
      'Eres un probador beta de esta aplicación. Aún no es pública. Será pública una vez aprobada.';

  @override
  String get appUnderReviewOwner =>
      'Tu aplicación está en revisión y solo visible para ti. Será pública una vez aprobada.';

  @override
  String get appRejectedNotice =>
      'Tu aplicación ha sido rechazada. Por favor actualiza los detalles de la aplicación y vuelve a enviarla para revisión.';

  @override
  String get setupSteps => 'Pasos de configuración';

  @override
  String get setupInstructions => 'Instrucciones de configuración';

  @override
  String get integrationInstructions => 'Instrucciones de integración';

  @override
  String get preview => 'Vista previa';

  @override
  String get aboutTheApp => 'Acerca de la app';

  @override
  String get chatPersonality => 'Personalidad del chat';

  @override
  String get ratingsAndReviews => 'Valoraciones y reseñas';

  @override
  String get noRatings => 'sin calificaciones';

  @override
  String ratingsCount(String count) {
    return '$count+ calificaciones';
  }

  @override
  String get errorActivatingApp => 'Error al activar la aplicación';

  @override
  String get integrationSetupRequired =>
      'Si esta es una aplicación de integración, asegúrese de que la configuración esté completa.';

  @override
  String get installed => 'Instalado';

  @override
  String get appIdLabel => 'ID de la aplicación';

  @override
  String get appNameLabel => 'Nombre de la aplicación';

  @override
  String get appNamePlaceholder => 'Mi aplicación increíble';

  @override
  String get pleaseEnterAppName => 'Por favor, ingrese el nombre de la aplicación';

  @override
  String get categoryLabel => 'Categoría';

  @override
  String get selectCategory => 'Seleccionar categoría';

  @override
  String get descriptionLabel => 'Descripción';

  @override
  String get appDescriptionPlaceholder =>
      'Mi aplicación increíble es una aplicación genial que hace cosas asombrosas. ¡Es la mejor aplicación!';

  @override
  String get pleaseProvideValidDescription => 'Por favor, proporcione una descripción válida';

  @override
  String get appPricingLabel => 'Precio de la aplicación';

  @override
  String get noneSelected => 'Ninguna seleccionada';

  @override
  String get appIdCopiedToClipboard => 'ID de la aplicación copiado al portapapeles';

  @override
  String get appCategoryModalTitle => 'Categoría de la aplicación';

  @override
  String get pricingFree => 'Gratis';

  @override
  String get pricingPaid => 'De pago';

  @override
  String get loadingCapabilities => 'Cargando capacidades…';

  @override
  String get filterInstalled => 'Instaladas';

  @override
  String get filterMyApps => 'Mis aplicaciones';

  @override
  String get clearSelection => 'Borrar selección';

  @override
  String get filterCategory => 'Categoría';

  @override
  String get rating4PlusStars => '4+ estrellas';

  @override
  String get rating3PlusStars => '3+ estrellas';

  @override
  String get rating2PlusStars => '2+ estrellas';

  @override
  String get rating1PlusStars => '1+ estrellas';

  @override
  String get filterRating => 'Valoración';

  @override
  String get filterCapabilities => 'Capacidades';

  @override
  String get noNotificationScopesAvailable => 'No hay ámbitos de notificación disponibles';

  @override
  String get popularApps => 'Aplicaciones populares';

  @override
  String get pleaseProvidePrompt => 'Por favor, proporciona una indicación';

  @override
  String chatWithAppName(String appName) {
    return 'Chat con $appName';
  }

  @override
  String get defaultAiAssistant => 'Asistente de IA predeterminado';

  @override
  String get readyToChat => '✨ ¡Listo para chatear!';

  @override
  String get connectionNeeded => '🌐 Conexión necesaria';

  @override
  String get checkInternetConnection => 'Por favor, verifica tu conexión a Internet';

  @override
  String get wasThisHelpful => '¿Fue esto útil?';

  @override
  String get thankYouForFeedback => '¡Gracias por tus comentarios!';

  @override
  String get maxFilesUploadError => 'Solo puedes subir 4 archivos a la vez';

  @override
  String get attachedFiles => '📎 Archivos adjuntos';

  @override
  String get takePhoto => 'Tomar foto';

  @override
  String get captureWithCamera => 'Capturar con cámara';

  @override
  String get selectImages => 'Seleccionar imágenes';

  @override
  String get chooseFromGallery => 'Elegir de la galería';

  @override
  String get selectFile => 'Seleccionar un archivo';

  @override
  String get chooseAnyFileType => 'Elegir cualquier tipo de archivo';

  @override
  String get cannotReportOwnMessages => 'No puedes reportar tus propios mensajes';

  @override
  String get messageReportedSuccessfully => '✅ Mensaje reportado exitosamente';

  @override
  String get confirmReportMessage => '¿Denunciar este mensaje?';

  @override
  String get selectChatAssistant => 'Seleccionar asistente de chat';

  @override
  String get enableMoreApps => 'Habilitar más aplicaciones';

  @override
  String get chatCleared => 'Chat borrado';

  @override
  String get clearChatTitle => '¿Borrar chat?';

  @override
  String get confirmClearChat => '¿Borrar este chat? Esta acción no se puede deshacer.';

  @override
  String get copy => 'Copiar';

  @override
  String get share => 'Compartir';

  @override
  String get report => 'Reportar';

  @override
  String get microphonePermissionRequired => 'Se requiere permiso de micrófono para la grabación de voz.';

  @override
  String get microphonePermissionDenied =>
      'Permiso de micrófono denegado. Por favor, conceda permiso en Preferencias del Sistema > Privacidad y Seguridad > Micrófono.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'Error al verificar permiso de micrófono: $error';
  }

  @override
  String get failedToTranscribeAudio => 'Error al transcribir audio';

  @override
  String get transcribing => 'Transcribiendo…';

  @override
  String get discardedConversation => 'Conversación descartada';

  @override
  String get at => 'a las';

  @override
  String get from => 'desde';

  @override
  String get copied => 'Copiado';

  @override
  String get copyLink => 'Copiar enlace';

  @override
  String get hideTranscript => 'Ocultar transcripción';

  @override
  String get viewTranscript => 'Ver transcripción';

  @override
  String get conversationDetails => 'Detalles de la conversación';

  @override
  String get transcript => 'Transcripción';

  @override
  String segmentsCount(int count) {
    return '$count segmentos';
  }

  @override
  String get noTranscriptAvailable => 'No hay transcripción disponible';

  @override
  String get noTranscriptMessage => 'Esta conversación no tiene transcripción.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'No se pudo generar la URL de la conversación.';

  @override
  String get failedToGenerateConversationLink => 'Error al generar el enlace de la conversación';

  @override
  String get failedToGenerateShareLink => 'Error al generar el enlace para compartir';

  @override
  String get reloadingConversations => 'Recargando conversaciones…';

  @override
  String get user => 'Usuario';

  @override
  String get starred => 'Destacado';

  @override
  String get date => 'Fecha';

  @override
  String get noResultsFound => 'No se encontraron resultados';

  @override
  String get tryAdjustingSearchTerms => 'Intenta ajustar tus términos de búsqueda';

  @override
  String get starConversationsToFindQuickly => 'Marca conversaciones con estrella para encontrarlas rápidamente aquí';

  @override
  String noConversationsOnDate(String date) {
    return 'No hay conversaciones el $date';
  }

  @override
  String get trySelectingDifferentDate => 'Intenta seleccionar una fecha diferente';

  @override
  String get conversations => 'Conversaciones';

  @override
  String get chat => 'Chat';

  @override
  String get actions => 'Acciones';

  @override
  String get syncAvailable => 'Sincronización disponible';

  @override
  String get referAFriend => 'Recomendar a un amigo';

  @override
  String get help => 'Ayuda';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Actualizar a Omi Pro';

  @override
  String get getOmiDevice => 'Obtener dispositivo Omi';

  @override
  String get loadingMemories => 'Cargando recuerdos…';

  @override
  String get allMemories => 'Todos los recuerdos';

  @override
  String get aboutYou => 'Sobre ti';

  @override
  String get manual => 'Manual';

  @override
  String get loadingYourMemories => 'Cargando tus recuerdos…';

  @override
  String get createYourFirstMemory => 'Crea tu primer recuerdo para comenzar';

  @override
  String get tryAdjustingFilter => 'Intenta ajustar tu búsqueda o filtro';

  @override
  String get whatWouldYouLikeToRemember => '¿Qué te gustaría recordar?';

  @override
  String get category => 'Categoría';

  @override
  String get public => 'Público';

  @override
  String get transcriptEditLimitReached =>
      'Esta transcripción ha alcanzado su límite de ediciones. Tu cambio no se guardó.';

  @override
  String get failedToSaveCheckConnection => 'Error al guardar. Por favor, verifica tu conexión.';

  @override
  String get createMemory => 'Crear memoria';

  @override
  String get deleteMemoryConfirmation => '¿Borrar este recuerdo? Esta acción no se puede deshacer.';

  @override
  String get makePrivate => 'Hacer privado';

  @override
  String get total => 'Total';

  @override
  String get makeAllMemoriesPrivate => 'Hacer todos los recuerdos privados';

  @override
  String get makeAllMemoriesPublic => 'Hacer todos los recuerdos públicos';

  @override
  String get permanentlyRemoveAllMemories => 'Eliminar permanentemente todos los recuerdos de Omi';

  @override
  String get allMemoriesAreNowPrivate => 'Todos los recuerdos son ahora privados';

  @override
  String get allMemoriesAreNowPublic => 'Todos los recuerdos son ahora públicos';

  @override
  String get clearOmisMemory => 'Borrar la memoria de Omi';

  @override
  String clearMemoryConfirmation(int count) {
    return 'Se borrarán los $count recuerdos. Esta acción no se puede deshacer.';
  }

  @override
  String get omisMemoryCleared => 'La memoria de Omi sobre ti ha sido borrada';

  @override
  String get welcomeToOmi => 'Bienvenido a Omi';

  @override
  String get continueWithApple => 'Continuar con Apple';

  @override
  String get continueWithGoogle => 'Continuar con Google';

  @override
  String get byContinuingYouAgree => 'Al continuar, aceptas nuestros ';

  @override
  String get termsOfService => 'Términos de servicio';

  @override
  String get and => ' y ';

  @override
  String get dataAndPrivacy => 'Datos y privacidad';

  @override
  String get secureAuthViaAppleId => 'Autenticación segura vía Apple ID';

  @override
  String get secureAuthViaGoogleAccount => 'Autenticación segura vía cuenta de Google';

  @override
  String get whatWeCollect => 'Qué recopilamos';

  @override
  String get dataCollectionMessage =>
      'Al continuar, tus conversaciones, grabaciones e información personal se almacenarán de forma segura en nuestros servidores para proporcionar información impulsada por IA y habilitar todas las funciones de la aplicación.';

  @override
  String get dataProtection => 'Protección de datos';

  @override
  String get yourDataIsProtected => 'Tus datos están protegidos y regidos por nuestra ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'Por favor, seleccione su idioma principal';

  @override
  String get chooseYourLanguage => 'Elige tu idioma';

  @override
  String get searchLanguages => 'Buscar idiomas';

  @override
  String get selectALanguage => 'Seleccione un idioma';

  @override
  String get tryDifferentSearchTerm => 'Pruebe con un término de búsqueda diferente';

  @override
  String get pleaseEnterYourName => 'Por favor, introduce tu nombre';

  @override
  String get nameMustBeAtLeast2Characters => 'El nombre debe tener al menos 2 caracteres';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'Díganos cómo le gustaría que nos dirigiéramos a usted. Esto ayuda a personalizar su experiencia Omi.';

  @override
  String charactersCount(int count) {
    return '$count caracteres';
  }

  @override
  String get microphoneAccess => 'Acceso al micrófono';

  @override
  String get recordAudioConversations => 'Grabar conversaciones de audio';

  @override
  String get screenRecording => 'Grabación de pantalla';

  @override
  String get captureSystemAudioFromMeetings => 'Capturar audio del sistema de reuniones';

  @override
  String get screenRecordingDescription =>
      'Omi necesita permiso de grabación de pantalla para capturar el audio del sistema de sus reuniones basadas en navegador.';

  @override
  String get accessibility => 'Accesibilidad';

  @override
  String get detectBrowserBasedMeetings => 'Detectar reuniones basadas en navegador';

  @override
  String get accessibilityDescription =>
      'Omi necesita permiso de accesibilidad para detectar cuándo se une a reuniones de Zoom, Meet o Teams en su navegador.';

  @override
  String get pleaseWait => 'Por favor, espere…';

  @override
  String get joinTheCommunity => '¡Únete a la comunidad!';

  @override
  String get loadingProfile => 'Cargando perfil…';

  @override
  String get profileSettings => 'Configuración del perfil';

  @override
  String get noEmailSet => 'Sin correo electrónico configurado';

  @override
  String get userIdCopiedToClipboard => 'ID de usuario copiado';

  @override
  String get yourInformation => 'Tu Información';

  @override
  String get setYourName => 'Establecer tu nombre';

  @override
  String get changeYourName => 'Cambiar tu nombre';

  @override
  String get voiceAndPeople => 'Voz y Personas';

  @override
  String get teachOmiYourVoice => 'Enseña a Omi tu voz';

  @override
  String get tellOmiWhoSaidIt => 'Dile a Omi quién lo dijo 🗣️';

  @override
  String get payment => 'Pago';

  @override
  String get addOrChangeYourPaymentMethod => 'Agregar o cambiar método de pago';

  @override
  String get preferences => 'Preferencias';

  @override
  String get helpImproveOmiBySharing => 'Ayuda a mejorar Omi compartiendo datos de análisis anonimizados';

  @override
  String get deleteAccount => 'Eliminar Cuenta';

  @override
  String get deleteYourAccountAndAllData => 'Elimina tu cuenta y todos los datos';

  @override
  String get clearLogs => 'Borrar registros';

  @override
  String get debugLogsCleared => 'Registros de depuración borrados';

  @override
  String get exportConversations => 'Exportar conversaciones';

  @override
  String get exportAllConversationsToJson => 'Exporte todas sus conversaciones a un archivo JSON.';

  @override
  String get conversationsExportStarted =>
      'Exportación de conversaciones iniciada. Esto puede tardar unos segundos, por favor espere.';

  @override
  String get mcpDescription =>
      'Para conectar Omi con otras aplicaciones para leer, buscar y administrar sus recuerdos y conversaciones. Cree una clave para comenzar.';

  @override
  String get apiKeys => 'Claves API';

  @override
  String errorLabel(String error) {
    return 'Error: $error';
  }

  @override
  String get noApiKeysFound => 'No se encontraron claves API. Cree una para comenzar.';

  @override
  String get advancedSettings => 'Configuración avanzada';

  @override
  String get triggersWhenNewConversationCreated => 'Se activa cuando se crea una nueva conversación.';

  @override
  String get triggersWhenNewTranscriptReceived => 'Se activa cuando se recibe una nueva transcripción.';

  @override
  String get realtimeAudioBytes => 'Bytes de audio en tiempo real';

  @override
  String get triggersWhenAudioBytesReceived => 'Se activa cuando se reciben bytes de audio.';

  @override
  String get everyXSeconds => 'Cada x segundos';

  @override
  String get triggersWhenDaySummaryGenerated => 'Se activa cuando se genera el resumen del día.';

  @override
  String get tryLatestExperimentalFeatures => 'Pruebe las últimas funciones experimentales del equipo de Omi.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'Estado de diagnóstico del servicio de transcripción';

  @override
  String get enableDetailedDiagnosticMessages =>
      'Habilitar mensajes de diagnóstico detallados del servicio de transcripción';

  @override
  String get autoCreateAndTagNewSpeakers => 'Crear y etiquetar automáticamente nuevos hablantes';

  @override
  String get automaticallyCreateNewPerson =>
      'Crear automáticamente una nueva persona cuando se detecta un nombre en la transcripción.';

  @override
  String get pilotFeatures => 'Funciones piloto';

  @override
  String get pilotFeaturesDescription => 'Estas funciones son pruebas y no se garantiza soporte.';

  @override
  String get suggestFollowUpQuestion => 'Sugerir pregunta de seguimiento';

  @override
  String get saveSettings => 'Guardar Configuración';

  @override
  String get syncingDeveloperSettings => 'Sincronizando configuración de desarrollador…';

  @override
  String get summary => 'Resumen';

  @override
  String get auto => 'Automático';

  @override
  String get noSummaryForApp =>
      'No hay resumen disponible para esta aplicación. Prueba otra aplicación para mejores resultados.';

  @override
  String get tryAnotherApp => 'Probar otra aplicación';

  @override
  String generatedBy(String appName) {
    return 'Generado por $appName';
  }

  @override
  String get overview => 'Descripción general';

  @override
  String get otherAppResults => 'Resultados de otras aplicaciones';

  @override
  String get unknownApp => 'Aplicación desconocida';

  @override
  String get noSummaryAvailable => 'No hay resumen disponible';

  @override
  String get conversationNoSummaryYet => 'Esta conversación aún no tiene un resumen.';

  @override
  String get chooseSummarizationApp => 'Elegir aplicación de resumen';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName establecida como aplicación de resumen predeterminada';
  }

  @override
  String get letOmiChooseAutomatically => 'Deja que Omi elija automáticamente la mejor aplicación';

  @override
  String get deleteConversationConfirmation => '¿Borrar esta conversación? Esta acción no se puede deshacer.';

  @override
  String get conversationDeleted => 'Conversación eliminada';

  @override
  String get generatingLink => 'Generando enlace…';

  @override
  String get editConversation => 'Editar conversación';

  @override
  String get conversationLinkCopiedToClipboard => 'Enlace de la conversación copiado al portapapeles';

  @override
  String get conversationTranscriptCopiedToClipboard => 'Transcripción de la conversación copiada al portapapeles';

  @override
  String get editConversationDialogTitle => 'Editar conversación';

  @override
  String get changeTheConversationTitle => 'Cambiar el título de la conversación';

  @override
  String get conversationTitle => 'Título de la conversación';

  @override
  String get enterConversationTitle => 'Introduzca el título de la conversación…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'Título de la conversación actualizado correctamente';

  @override
  String get failedToUpdateConversationTitle => 'Error al actualizar el título de la conversación';

  @override
  String get errorUpdatingConversationTitle => 'Error al actualizar el título de la conversación';

  @override
  String get settingUp => 'Configurando…';

  @override
  String get startYourFirstRecording => 'Comienza tu primera grabación';

  @override
  String get preparingSystemAudioCapture => 'Preparando captura de audio del sistema';

  @override
  String get reconnecting => 'Reconectando…';

  @override
  String get recordingActive => 'Grabación activa';

  @override
  String get startRecording => 'Iniciar grabación';

  @override
  String resumingInCountdown(String countdown) {
    return 'Reanudando en ${countdown}s…';
  }

  @override
  String get tapPlayToResume => 'Toca reproducir para reanudar';

  @override
  String get listeningForAudio => 'Escuchando audio…';

  @override
  String get preparingAudioCapture => 'Preparando captura de audio';

  @override
  String get clickToBeginRecording => 'Haz clic para comenzar la grabación';

  @override
  String get translated => 'traducido';

  @override
  String get liveTranscript => 'Transcripción en vivo';

  @override
  String segmentsSingular(String count) {
    return '$count segmento';
  }

  @override
  String segmentsPlural(String count) {
    return '$count segmentos';
  }

  @override
  String get paused => 'En pausa';

  @override
  String get initializing => 'Inicializando…';

  @override
  String get recording => 'Grabando';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'Micrófono cambiado. Reanudando en ${countdown}s';
  }

  @override
  String get clickPlayToResumeOrStop => 'Haz clic en reproducir para reanudar o detener para finalizar';

  @override
  String get settingUpSystemAudioCapture => 'Configurando captura de audio del sistema';

  @override
  String get clickToBeginRecordingSystemAudio => 'Haz clic para comenzar a grabar audio del sistema';

  @override
  String get you => 'Tú';

  @override
  String speakerWithId(String speakerId) {
    return 'Hablante $speakerId';
  }

  @override
  String get translatedByOmi => 'traducido por Omi';

  @override
  String get backToConversations => 'Volver a conversaciones';

  @override
  String get systemAudio => 'Sistema';

  @override
  String get mic => 'Micrófono';

  @override
  String audioInputSetTo(String deviceName) {
    return 'Entrada de audio configurada en $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'Error al cambiar dispositivo de audio: $error';
  }

  @override
  String get selectAudioInput => 'Seleccionar entrada de audio';

  @override
  String get loadingDevices => 'Cargando dispositivos…';

  @override
  String get settingsHeader => 'CONFIGURACIÓN';

  @override
  String get plansAndBilling => 'Planes y Facturación';

  @override
  String get calendarIntegration => 'Integración de Calendario';

  @override
  String get dailySummary => 'Resumen diario';

  @override
  String get developer => 'Desarrollador';

  @override
  String get about => 'Acerca de';

  @override
  String get selectTime => 'Seleccionar hora';

  @override
  String get accountGroup => 'Cuenta';

  @override
  String get signOutQuestion => '¿Cerrar sesión?';

  @override
  String get signOutConfirmation =>
      'Tendrás que volver a iniciar sesión para ver tus conversaciones. Tu dispositivo vinculado y tus preferencias de la app se quedan en este teléfono.';

  @override
  String get customVocabularyHeader => 'VOCABULARIO PERSONALIZADO';

  @override
  String get addWordsDescription => 'Agrega palabras que Omi debería reconocer durante la transcripción.';

  @override
  String get enterWordsHint => 'Introduce palabras (separadas por comas)';

  @override
  String get dailySummaryHeader => 'RESUMEN DIARIO';

  @override
  String get dailySummaryTitle => 'Resumen Diario';

  @override
  String get dailySummaryDescription =>
      'Recibe un resumen personalizado de las conversaciones del día como notificación.';

  @override
  String get deliveryTime => 'Hora de entrega';

  @override
  String get subscription => 'Suscripción';

  @override
  String get viewPlansAndUsage => 'Ver Planes y Uso';

  @override
  String get viewPlansDescription => 'Administra tu suscripción y consulta estadísticas de uso';

  @override
  String get addOrChangePaymentMethod => 'Agrega o cambia tu método de pago';

  @override
  String get displayOptions => 'Opciones de Visualización';

  @override
  String get showMeetingsInMenuBar => 'Mostrar Reuniones en la Barra de Menú';

  @override
  String get displayUpcomingMeetingsDescription => 'Mostrar las próximas reuniones en la barra de menú';

  @override
  String get showEventsWithoutParticipants => 'Mostrar Eventos sin Participantes';

  @override
  String get includePersonalEventsDescription => 'Incluir eventos personales sin asistentes';

  @override
  String get upcomingMeetings => 'Reuniones próximas';

  @override
  String get checkingNext7Days => 'Verificando los próximos 7 días';

  @override
  String get shortcuts => 'Atajos';

  @override
  String get shortcutChangeInstruction => 'Haz clic en un atajo para cambiarlo. Presiona Escape para cancelar.';

  @override
  String get importDataDescription => 'Importar datos de otras fuentes';

  @override
  String get exportConversationsDescription => 'Exportar conversaciones a JSON';

  @override
  String get exportingConversations => 'Exportando conversaciones…';

  @override
  String get deleteKnowledgeGraphQuestion => '¿Eliminar Gráfico de Conocimiento?';

  @override
  String get connectOmiWithAI => 'Conecta Omi con asistentes de IA';

  @override
  String get noAPIKeys => 'No hay claves API. Crea una para comenzar.';

  @override
  String get autoCreateWhenDetected => 'Crear automáticamente cuando se detecte el nombre';

  @override
  String get trackPersonalGoals => 'Seguir objetivos personales en la página de inicio';

  @override
  String get endpointURL => 'URL del Punto Final';

  @override
  String get links => 'Enlaces';

  @override
  String get discordMemberCount => 'Más de 8000 miembros en Discord';

  @override
  String get userInformation => 'Información del Usuario';

  @override
  String get capabilities => 'Capacidades';

  @override
  String get previewScreenshots => 'Vista previa de capturas';

  @override
  String get holdOnPreparingForm => 'Espera, estamos preparando el formulario para ti';

  @override
  String get bySubmittingYouAgreeToOmi => 'Al enviar, aceptas los ';

  @override
  String get termsAndPrivacyPolicy => 'Términos y Política de Privacidad';

  @override
  String get helpsDiagnoseIssuesAutoDeletes =>
      'Ayuda a diagnosticar problemas. Se elimina automáticamente después de 3 días.';

  @override
  String get manageYourApp => 'Gestiona tu aplicación';

  @override
  String get updatingYourApp => 'Actualizando tu aplicación';

  @override
  String get fetchingYourAppDetails => 'Obteniendo los detalles de tu aplicación';

  @override
  String get updateAppQuestion => '¿Actualizar aplicación?';

  @override
  String get updateAppConfirmation => 'Los cambios se publicarán cuando nuestro equipo los revise.';

  @override
  String get updateApp => 'Actualizar aplicación';

  @override
  String get createAndSubmitNewApp => 'Crear y enviar una nueva aplicación';

  @override
  String appsCount(String count) {
    return 'Aplicaciones ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'Aplicaciones privadas ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'Aplicaciones públicas ($count)';
  }

  @override
  String get no => 'No';

  @override
  String get subscriptionCancelledSuccessfully =>
      'Suscripción cancelada con éxito. Permanecerá activa hasta el final del período de facturación actual.';

  @override
  String get failedToCancelSubscription => 'Error al cancelar la suscripción. Por favor, inténtalo de nuevo.';

  @override
  String get invalidPaymentUrl => 'URL de pago no válida';

  @override
  String get permissionsAndTriggers => 'Permisos y disparadores';

  @override
  String get chatFeatures => 'Funciones de chat';

  @override
  String get uninstall => 'Desinstalar';

  @override
  String get installs => 'INSTALACIONES';

  @override
  String get priceLabel => 'PRECIO';

  @override
  String get updatedLabel => 'ACTUALIZADO';

  @override
  String get createdLabel => 'CREADO';

  @override
  String get featuredLabel => 'DESTACADO';

  @override
  String get cancelSubscriptionQuestion => '¿Cancelar suscripción?';

  @override
  String get cancelSubscriptionConfirmation =>
      'Seguirás teniendo acceso hasta el final de tu período de facturación actual.';

  @override
  String get cancelSubscriptionButton => 'Cancelar suscripción';

  @override
  String get cancelling => 'Cancelando…';

  @override
  String get betaTesterMessage =>
      'Eres un probador beta de esta aplicación. Aún no es pública. Será pública una vez aprobada.';

  @override
  String get appUnderReviewMessage =>
      'Tu aplicación está en revisión y solo es visible para ti. Será pública una vez aprobada.';

  @override
  String get appRejectedMessage =>
      'Tu aplicación ha sido rechazada. Actualiza los detalles y vuelve a enviarla para revisión.';

  @override
  String get invalidIntegrationUrl => 'URL de integración no válida';

  @override
  String get tapToComplete => 'Toca para completar';

  @override
  String get invalidSetupInstructionsUrl => 'URL de instrucciones de configuración no válida';

  @override
  String get pushToTalk => 'Pulsar para hablar';

  @override
  String get summaryPrompt => 'Prompt de resumen';

  @override
  String get pleaseSelectARating => 'Por favor, selecciona una calificación';

  @override
  String get reviewAddedSuccessfully => 'Reseña añadida con éxito 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'Reseña actualizada con éxito 🚀';

  @override
  String get failedToSubmitReview => 'Error al enviar la reseña. Por favor, inténtalo de nuevo.';

  @override
  String get addYourReview => 'Añade tu reseña';

  @override
  String get editYourReview => 'Edita tu reseña';

  @override
  String get writeAReviewOptional => 'Escribe una reseña (opcional)';

  @override
  String get submitReview => 'Enviar reseña';

  @override
  String get updateReview => 'Actualizar reseña';

  @override
  String get yourReview => 'Tu reseña';

  @override
  String get anonymousUser => 'Usuario anónimo';

  @override
  String get issueActivatingApp => 'Hubo un problema al activar esta aplicación. Por favor, inténtalo de nuevo.';

  @override
  String get dataAccessNoticeDescription =>
      'Esta aplicación accederá a tus datos. Omi AI no es responsable de cómo esta aplicación utiliza, modifica o elimina tus datos';

  @override
  String get copyUrl => 'Copiar URL';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'Lun';

  @override
  String get weekdayTue => 'Mar';

  @override
  String get weekdayWed => 'Mié';

  @override
  String get weekdayThu => 'Jue';

  @override
  String get weekdayFri => 'Vie';

  @override
  String get weekdaySat => 'Sáb';

  @override
  String get weekdaySun => 'Dom';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return 'Integración con $serviceName próximamente';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'Ya exportado a $platform';
  }

  @override
  String get anotherPlatform => 'otra plataforma';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'Por favor, autentíquese con $serviceName en Configuración > Integraciones de tareas';
  }

  @override
  String addingToService(String serviceName) {
    return 'Añadiendo a $serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'Añadido a $serviceName';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'Error al añadir a $serviceName';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Permiso denegado para Apple Reminders';

  @override
  String failedToCreateApiKey(String error) {
    return 'Error al crear la clave API del proveedor: $error';
  }

  @override
  String get createAKey => 'Crear una clave';

  @override
  String get apiKeyRevokedSuccessfully => 'Clave API revocada correctamente';

  @override
  String failedToRevokeApiKey(String error) {
    return 'Error al revocar la clave API: $error';
  }

  @override
  String get omiApiKeys => 'Claves API de Omi';

  @override
  String get apiKeysDescription =>
      'Las claves API se utilizan para la autenticación cuando tu aplicación se comunica con el servidor de Omi. Permiten que tu aplicación cree recuerdos y acceda a otros servicios de Omi de forma segura.';

  @override
  String get aboutOmiApiKeys => 'Acerca de las claves API de Omi';

  @override
  String get yourNewKey => 'Tu nueva clave:';

  @override
  String get copyToClipboard => 'Copiar al portapapeles';

  @override
  String get pleaseCopyKeyNow => 'Por favor, cópiala ahora y anótala en un lugar seguro. ';

  @override
  String get willNotSeeAgain => 'No podrás verla de nuevo.';

  @override
  String get revokeKey => 'Revocar clave';

  @override
  String get revokeApiKeyQuestion => '¿Revocar clave API?';

  @override
  String get revokeApiKeyWarning =>
      'Las apps que usen esta clave perderán el acceso a la API. Esta acción no se puede deshacer.';

  @override
  String get revoke => 'Revocar';

  @override
  String get whatWouldYouLikeToCreate => '¿Qué te gustaría crear?';

  @override
  String get createAnApp => 'Crear una aplicación';

  @override
  String get itemApp => 'Aplicación';

  @override
  String keepItemPublic(String item) {
    return 'Mantener $item público';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return '¿Hacer $item público?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return '¿Hacer $item privado?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'Si haces $item público, puede ser usado por todos';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'Si haces $item privado ahora, dejará de funcionar para todos y solo será visible para ti';
  }

  @override
  String get manageApp => 'Administrar aplicación';

  @override
  String deleteItemTitle(String item) {
    return 'Eliminar $item';
  }

  @override
  String deleteItemQuestion(String item) {
    return '¿Eliminar $item?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return '$item se eliminará. Esta acción no se puede deshacer.';
  }

  @override
  String get revokeKeyQuestion => '¿Revocar clave?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'Todo lo que use \"$keyName\" perderá el acceso. Esta acción no se puede deshacer.';
  }

  @override
  String get createNewKey => 'Crear nueva clave';

  @override
  String get keyNameHint => 'p. ej., Claude Desktop';

  @override
  String get pleaseEnterAName => 'Por favor, introduce un nombre.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'Error al crear la clave: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'Error al crear la clave. Por favor, inténtalo de nuevo.';

  @override
  String get keyCreated => 'Clave creada';

  @override
  String get keyCreatedMessage => 'Tu nueva clave ha sido creada. Por favor, cópiala ahora. No podrás verla de nuevo.';

  @override
  String get keyWord => 'Clave';

  @override
  String get externalAppAccess => 'Acceso de aplicaciones externas';

  @override
  String get externalAppAccessDescription =>
      'Las siguientes aplicaciones instaladas tienen integraciones externas y pueden acceder a tus datos, como conversaciones y recuerdos.';

  @override
  String get noExternalAppsHaveAccess => 'Ninguna aplicación externa tiene acceso a tus datos.';

  @override
  String get maximumSecurityE2ee => 'Seguridad máxima (E2EE)';

  @override
  String get importantTradeoffs => 'Compensaciones importantes:';

  @override
  String get e2eeTradeoff1 =>
      '• Algunas funciones como las integraciones de aplicaciones externas pueden estar deshabilitadas.';

  @override
  String get e2eeTradeoff2 => '• Si pierdes tu contraseña, tus datos no se pueden recuperar.';

  @override
  String get featureComingSoon => '¡Esta función estará disponible pronto!';

  @override
  String get migrationInProgressMessage =>
      'Migración en progreso. No puedes cambiar el nivel de protección hasta que se complete.';

  @override
  String get migrationFailed => 'Migración fallida';

  @override
  String migratingFromTo(String source, String target) {
    return 'Migrando de $source a $target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total objetos';
  }

  @override
  String get secureEncryption => 'Cifrado seguro';

  @override
  String get endToEndEncryption => 'Cifrado de extremo a extremo';

  @override
  String get dataAlwaysEncrypted =>
      'Independientemente del nivel, tus datos siempre están cifrados en reposo y en tránsito.';

  @override
  String get readOnlyScope => 'Solo lectura';

  @override
  String get fullAccessScope => 'Acceso completo';

  @override
  String get readScope => 'Lectura';

  @override
  String get writeScope => 'Escritura';

  @override
  String get apiKeyCreated => '¡Clave API creada!';

  @override
  String get saveKeyWarning => '¡Guarda esta clave ahora! No podrás verla de nuevo.';

  @override
  String get yourApiKey => 'TU CLAVE API';

  @override
  String get tapToCopy => 'Toca para copiar';

  @override
  String get copyKey => 'Copiar clave';

  @override
  String get createApiKey => 'Crear clave API';

  @override
  String get accessDataProgrammatically => 'Accede a tus datos programáticamente';

  @override
  String get keyNameLabel => 'NOMBRE DE CLAVE';

  @override
  String get keyNamePlaceholder => 'ej., Mi integración de app';

  @override
  String get permissionsLabel => 'PERMISOS';

  @override
  String get permissionsInfoNote => 'R = Lectura, W = Escritura. Por defecto solo lectura si no se selecciona nada.';

  @override
  String get developerApi => 'API de desarrollador';

  @override
  String get createAKeyToGetStarted => 'Crea una clave para comenzar';

  @override
  String errorWithMessage(String error) {
    return 'Error: $error';
  }

  @override
  String get omiTraining => 'Entrenamiento Omi';

  @override
  String get trainingDataProgram => 'Programa de datos de entrenamiento';

  @override
  String get getOmiUnlimitedFree => 'Obtén Omi Pro gratis contribuyendo tus datos para entrenar modelos de IA.';

  @override
  String get trainingDataBullets =>
      '• Tus datos ayudan a mejorar los modelos de IA\n• Solo se comparten datos no sensibles';

  @override
  String get learnMoreAtOmiTraining => 'Aprende más en omi.me/training';

  @override
  String get agreeToContributeData => 'Entiendo y acepto contribuir mis datos para el entrenamiento de IA';

  @override
  String get submitRequest => 'Enviar solicitud';

  @override
  String get thankYouRequestUnderReview =>
      '¡Gracias! Tu solicitud está en revisión. Te notificaremos cuando sea aprobada.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'Tu plan permanecerá activo hasta $date. Después, perderás acceso a tus funciones ilimitadas.';
  }

  @override
  String get confirmCancellation => 'Confirmar cancelación';

  @override
  String get keepMyPlan => 'Mantener mi plan';

  @override
  String get subscriptionSetToCancel => 'Tu suscripción está configurada para cancelarse al final del período.';

  @override
  String get switchedToOnDevice => 'Cambiado a transcripción en dispositivo';

  @override
  String get couldNotSwitchToFreePlan => 'No se pudo cambiar al plan gratuito. Por favor, inténtalo de nuevo.';

  @override
  String get couldNotLoadPlans => 'No se pudieron cargar los planes disponibles. Por favor, inténtalo de nuevo.';

  @override
  String get selectedPlanNotAvailable => 'El plan seleccionado no está disponible. Por favor, inténtalo de nuevo.';

  @override
  String get upgradeToAnnualPlan => 'Actualizar al plan anual';

  @override
  String get importantBillingInfo => 'Información de facturación importante:';

  @override
  String get monthlyPlanContinues => 'Tu plan mensual actual continuará hasta el final de tu período de facturación';

  @override
  String get paymentMethodCharged =>
      'Tu método de pago existente se cobrará automáticamente cuando termine tu plan mensual';

  @override
  String get annualSubscriptionStarts => 'Tu suscripción anual de 12 meses comenzará automáticamente después del cargo';

  @override
  String get thirteenMonthsCoverage => 'Obtendrás 13 meses de cobertura en total (mes actual + 12 meses anuales)';

  @override
  String get confirmUpgrade => 'Confirmar actualización';

  @override
  String get confirmPlanChange => 'Confirmar cambio de plan';

  @override
  String get confirmAndProceed => 'Confirmar y continuar';

  @override
  String get upgradeScheduled => 'Actualización programada';

  @override
  String get changePlan => 'Cambiar plan';

  @override
  String get upgradeAlreadyScheduled => 'Tu actualización al plan anual ya está programada';

  @override
  String get youAreOnUnlimitedPlan => 'Estás en el plan Ilimitado.';

  @override
  String planEndedOn(String date) {
    return 'Tu plan terminó el $date.\nVuelve a suscribirte ahora - se te cobrará inmediatamente por un nuevo período de facturación.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'Tu plan $plan termina el $date.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'Vuelve a suscribirte ahora para mantener tus beneficios - sin cargo hasta $date.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'Tu plan está configurado para cancelarse el $date.\nVuelve a suscribirte ahora para mantener tus beneficios - sin cargo hasta $date.';
  }

  @override
  String get annualPlanStartsAutomatically => 'Tu plan anual comenzará automáticamente cuando termine tu plan mensual.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'Tu plan $plan se renovará el $date.';
  }

  @override
  String planRenewsOn(String date) {
    return 'Tu plan se renueva el $date.';
  }

  @override
  String get unlimitedConversations => 'Conversaciones ilimitadas';

  @override
  String get askOmiAnything => 'Pregunta a Omi cualquier cosa sobre tu vida';

  @override
  String get unlockOmiInfiniteMemory => 'Recuerdos ilimitados';

  @override
  String get youreOnAnnualPlan => 'Estás en el plan anual';

  @override
  String get alreadyBestValuePlan => 'Ya tienes el plan de mejor valor. No se necesitan cambios.';

  @override
  String get unableToLoadPlans => 'No se pudieron cargar los planes';

  @override
  String get checkConnectionTryAgain => 'Comprueba tu conexión e inténtalo de nuevo.';

  @override
  String get useFreePlan => 'Usar plan gratuito';

  @override
  String get continueText => 'Continuar';

  @override
  String get checkoutExistingSubscription =>
      'Ya tienes una suscripción. Gestiona tu suscripción actual en lugar de iniciar una nueva.';

  @override
  String get resubscribeFirstToChangePlans => 'Vuelve a suscribirte primero para cambiar de plan.';

  @override
  String get resubscribe => 'Volver a suscribirse';

  @override
  String get couldNotOpenPaymentSettings => 'No se pudieron abrir los ajustes de pago. Por favor, inténtalo de nuevo.';

  @override
  String get managePaymentMethod => 'Gestionar método de pago';

  @override
  String get cancelSubscription => 'Cancelar suscripción';

  @override
  String endsOnDate(String date) {
    return 'Termina el $date';
  }

  @override
  String get active => 'Activo';

  @override
  String get freePlan => 'Plan gratuito';

  @override
  String get configure => 'Configurar';

  @override
  String get privacyInformation => 'Información de privacidad';

  @override
  String get yourPrivacyMattersToUs => 'Tu privacidad nos importa';

  @override
  String get whatWeTrack => 'Qué rastreamos';

  @override
  String get anonymityAndPrivacy => 'Anonimato y privacidad';

  @override
  String get optInAndOptOutOptions => 'Opciones de aceptación y rechazo';

  @override
  String get ourCommitment => 'Nuestro compromiso';

  @override
  String get password => 'Contraseña';

  @override
  String get saveCredentials => 'Guardar credenciales';

  @override
  String get clearCredentials => 'Borrar credenciales';

  @override
  String summaryGeneratedForDate(String date) {
    return 'Resumen generado para $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'Error al generar el resumen. Asegúrate de tener conversaciones para ese día.';

  @override
  String get summaryNotFound => 'Resumen no encontrado';

  @override
  String get yourDaysJourney => 'Tu viaje del día';

  @override
  String get highlights => 'Destacados';

  @override
  String get unresolvedQuestions => 'Preguntas sin resolver';

  @override
  String get decisions => 'Decisiones';

  @override
  String get learnings => 'Aprendizajes';

  @override
  String get autoDeletesAfterThreeDays => 'Se elimina automáticamente después de 3 días.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'Grafo de conocimiento eliminado correctamente';

  @override
  String get exportStartedMayTakeFewSeconds => 'Exportación iniciada. Esto puede tardar unos segundos…';

  @override
  String get configureDailySummaryDigest => 'Configura tu resumen diario de tareas';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'Accede a $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'activado por $triggerType';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription y es $triggerDescription.';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return 'Es $triggerDescription.';
  }

  @override
  String get noSpecificDataAccessConfigured => 'No hay acceso a datos específico configurado.';

  @override
  String get minutes => 'minutos';

  @override
  String get omiHas => 'Omi tiene:';

  @override
  String get premiumMinutesUsed => 'Minutos premium utilizados.';

  @override
  String get setupOnDevice => 'Configurar en dispositivo';

  @override
  String get forUnlimitedFreeTranscription => 'para transcripción gratuita ilimitada.';

  @override
  String premiumMinsLeft(int count) {
    return '$count minutos premium restantes.';
  }

  @override
  String get alwaysAvailable => 'siempre disponible.';

  @override
  String get importHistory => 'Historial de importación';

  @override
  String get noImportsYet => 'Sin importaciones aún';

  @override
  String get selectZipFileToImport => '¡Selecciona el archivo .zip para importar!';

  @override
  String get otherDevicesComingSoon => 'Otros dispositivos próximamente';

  @override
  String get deleteAllLimitlessConversations => '¿Eliminar todas las conversaciones de Limitless?';

  @override
  String get deleteAllLimitlessWarning =>
      'Se borrarán todas las conversaciones importadas de Limitless. Esta acción no se puede deshacer.';

  @override
  String deletedLimitlessConversations(int count) {
    return 'Se eliminaron $count conversaciones de Limitless';
  }

  @override
  String get failedToDeleteConversations => 'Error al eliminar conversaciones';

  @override
  String get deleteImportedData => 'Eliminar datos importados';

  @override
  String get statusPending => 'Pendiente';

  @override
  String get statusProcessing => 'Procesando';

  @override
  String get statusCompleted => 'Completado';

  @override
  String get statusFailed => 'Fallido';

  @override
  String nConversations(int count) {
    return '$count conversaciones';
  }

  @override
  String get pleaseEnterName => 'Por favor, ingrese un nombre';

  @override
  String get nameMustBeBetweenCharacters => 'El nombre debe tener entre 2 y 40 caracteres';

  @override
  String get deleteSampleQuestion => '¿Eliminar muestra?';

  @override
  String deleteSampleConfirmation(String name) {
    return 'Se eliminará la muestra de voz de $name. Esta acción no se puede deshacer.';
  }

  @override
  String get confirmDeletion => 'Confirmar eliminación';

  @override
  String deletePersonConfirmation(String name) {
    return 'Esto elimina las muestras de voz de $name y no se puede deshacer. Sus intervenciones en conversaciones anteriores pasan a ser hablantes sin nombre.';
  }

  @override
  String get howItWorksTitle => '¿Cómo funciona?';

  @override
  String get tapToDelete => 'Toca para eliminar';

  @override
  String get newTag => 'NUEVO';

  @override
  String get needHelpChatWithUs => '¿Necesitas ayuda? Chatea con nosotros';

  @override
  String get localStorageEnabled => 'Almacenamiento local habilitado';

  @override
  String get localStorageDisabled => 'Almacenamiento local deshabilitado';

  @override
  String failedToUpdateSettings(String error) {
    return 'Error al actualizar la configuración: $error';
  }

  @override
  String get privacyNotice => 'Aviso de privacidad';

  @override
  String get recordingsMayCaptureOthers =>
      'Las grabaciones pueden capturar las voces de otros. Asegúrese de tener el consentimiento de todos los participantes antes de activar.';

  @override
  String get enable => 'Activar';

  @override
  String get storeAudioOnPhone => 'Guardar audio en el teléfono';

  @override
  String get on => 'On';

  @override
  String get storeAudioDescription =>
      'Las conversaciones recientes se reproducen al instante desde tu teléfono. Omi conserva los últimos 7 días, hasta 2 GB, y siempre guarda el audio que aún no se ha subido. Elige «Siempre» para guardarlo todo.';

  @override
  String get cloudStorageEnabled => 'Almacenamiento en la nube habilitado';

  @override
  String get cloudStorageDisabled => 'Almacenamiento en la nube deshabilitado';

  @override
  String get enableCloudStorage => 'Habilitar almacenamiento en la nube';

  @override
  String get storeAudioOnCloud => 'Almacenar audio en la nube';

  @override
  String get cloudStorageDialogMessage =>
      'Sus grabaciones en tiempo real se almacenarán en almacenamiento privado en la nube mientras habla.';

  @override
  String get storeAudioCloudDescription =>
      'Sube tus grabaciones mientras hablas para que puedas reproducirlas más tarde.';

  @override
  String get downloadingFirmware => 'Descargando firmware';

  @override
  String get installingFirmware => 'Instalando firmware';

  @override
  String get firmwareUpdateWarning =>
      'No cierre la aplicación ni apague el dispositivo. Esto podría dañar su dispositivo.';

  @override
  String get firmwareUpdated => 'Firmware actualizado';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'Por favor, reinicie su $deviceName para completar la actualización.';
  }

  @override
  String get yourDeviceIsUpToDate => 'Su dispositivo está actualizado';

  @override
  String get currentVersion => 'Versión actual';

  @override
  String get latestVersion => 'Última versión';

  @override
  String get whatsNew => 'Novedades';

  @override
  String get installUpdate => 'Instalar actualización';

  @override
  String get updateNow => 'Actualizar ahora';

  @override
  String get updateGuide => 'Guía de actualización';

  @override
  String get checkingForUpdates => 'Buscando actualizaciones';

  @override
  String get checkingFirmwareVersion => 'Comprobando versión del firmware…';

  @override
  String get firmwareUpdate => 'Actualización de firmware';

  @override
  String get payments => 'Pagos';

  @override
  String get connectPaymentMethodInfo =>
      'Conecte un método de pago a continuación para comenzar a recibir pagos por sus aplicaciones.';

  @override
  String get selectedPaymentMethod => 'Método de pago seleccionado';

  @override
  String get availablePaymentMethods => 'Métodos de pago disponibles';

  @override
  String get activeStatus => 'Activo';

  @override
  String get connectedStatus => 'Conectado';

  @override
  String get notConnectedStatus => 'No conectado';

  @override
  String get setActive => 'Establecer como activo';

  @override
  String get getPaidThroughStripe => 'Reciba pagos por las ventas de sus aplicaciones a través de Stripe';

  @override
  String get monthlyPayouts => 'Pagos mensuales';

  @override
  String get monthlyPayoutsDescription =>
      'Reciba pagos mensuales directamente en su cuenta cuando alcance \$10 en ganancias';

  @override
  String get secureAndReliable => 'Seguro y confiable';

  @override
  String get stripeSecureDescription =>
      'Stripe garantiza transferencias seguras y oportunas de los ingresos de su aplicación';

  @override
  String get selectYourCountry => 'Seleccione su país';

  @override
  String get countrySelectionPermanent => 'La selección de país es permanente y no se puede cambiar después.';

  @override
  String get byClickingConnectNow => 'Al hacer clic en \"Conectar ahora\" acepta el';

  @override
  String get stripeConnectedAccountAgreement => 'Acuerdo de cuenta conectada de Stripe';

  @override
  String get errorConnectingToStripe => '¡Error al conectar con Stripe! Por favor, inténtelo de nuevo más tarde.';

  @override
  String get connectingYourStripeAccount => 'Conectando su cuenta de Stripe';

  @override
  String get stripeOnboardingInstructions =>
      'Complete el proceso de incorporación de Stripe en su navegador. Esta página se actualizará automáticamente una vez completado.';

  @override
  String get failedTryAgain => '¿Falló? Intentar de nuevo';

  @override
  String get illDoItLater => 'Lo haré más tarde';

  @override
  String get successfullyConnected => '¡Conectado con éxito!';

  @override
  String get stripeReadyForPayments =>
      'Su cuenta de Stripe está lista para recibir pagos. Puede comenzar a ganar con las ventas de sus aplicaciones de inmediato.';

  @override
  String get updateStripeDetails => 'Actualizar detalles de Stripe';

  @override
  String get errorUpdatingStripeDetails =>
      '¡Error al actualizar los detalles de Stripe! Por favor, inténtelo de nuevo más tarde.';

  @override
  String get updatePayPal => 'Actualizar PayPal';

  @override
  String get setUpPayPal => 'Configurar PayPal';

  @override
  String get updatePayPalAccountDetails => 'Actualice los datos de su cuenta de PayPal';

  @override
  String get connectPayPalToReceivePayments =>
      'Conecte su cuenta de PayPal para comenzar a recibir pagos por sus aplicaciones';

  @override
  String get paypalEmail => 'Correo electrónico de PayPal';

  @override
  String get paypalMeLink => 'Enlace PayPal.me';

  @override
  String get stripeRecommendation =>
      'Si Stripe está disponible en su país, le recomendamos encarecidamente usarlo para pagos más rápidos y fáciles.';

  @override
  String get updatePayPalDetails => 'Actualizar detalles de PayPal';

  @override
  String get savePayPalDetails => 'Guardar detalles de PayPal';

  @override
  String get pleaseEnterPayPalEmail => 'Por favor, introduzca su correo electrónico de PayPal';

  @override
  String get pleaseEnterPayPalMeLink => 'Por favor, introduzca su enlace PayPal.me';

  @override
  String get doNotIncludeHttpInLink => 'No incluya http o https o www en el enlace';

  @override
  String get pleaseEnterValidPayPalMeLink => 'Por favor, introduzca un enlace PayPal.me válido';

  @override
  String get pleaseEnterValidEmail => 'Por favor, introduce una dirección de correo electrónico válida';

  @override
  String get syncingYourRecordings => 'Sincronizando tus grabaciones';

  @override
  String get syncYourRecordings => 'Sincroniza tus grabaciones';

  @override
  String get syncNow => 'Sincronizar ahora';

  @override
  String get error => 'Error';

  @override
  String get speechSamples => 'Muestras de voz';

  @override
  String additionalSampleIndex(String index) {
    return 'Muestra adicional $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'Duración: $seconds segundos';
  }

  @override
  String get additionalSpeechSampleRemoved => 'Muestra de voz adicional eliminada';

  @override
  String get consentDataMessage =>
      'Al continuar, tus conversaciones, grabaciones e información personal se almacenarán de forma segura en nuestros servidores. Tus grabaciones de audio y transcripciones son procesadas por servicios de IA de terceros (incluyendo Deepgram para transcripción y OpenAI para análisis) para proporcionarte información impulsada por IA y habilitar todas las funciones de la aplicación.';

  @override
  String get tasksEmptyStateMessage => 'Inicia una conversación para crear una tarea.';

  @override
  String get clearChatAction => 'Borrar chat';

  @override
  String get enableApps => 'Habilitar apps';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'mostrar más ↓';

  @override
  String get showLess => 'mostrar menos ↑';

  @override
  String get loadingYourRecording => 'Cargando tu grabación…';

  @override
  String get photoDiscardedMessage => 'Esta foto fue descartada porque no era significativa.';

  @override
  String get analyzing => 'Analizando…';

  @override
  String get searchCountries => 'Buscar países...';

  @override
  String get checkingAppleWatch => 'Comprobando Apple Watch…';

  @override
  String get installOmiOnAppleWatch => 'Instala Omi en tu\nApple Watch';

  @override
  String get installOmiOnAppleWatchDescription =>
      'Para usar tu Apple Watch con Omi, primero debes instalar la aplicación Omi en tu reloj.';

  @override
  String get openOmiOnAppleWatch => 'Abre Omi en tu\nApple Watch';

  @override
  String get openOmiOnAppleWatchDescription =>
      'La aplicación Omi está instalada en tu Apple Watch. Ábrela y toca Iniciar para comenzar.';

  @override
  String get openWatchApp => 'Abrir app Watch';

  @override
  String get iveInstalledAndOpenedTheApp => 'He instalado y abierto la app';

  @override
  String get unableToOpenWatchApp => 'Abre la app Watch en tu iPhone. Busca Omi en Apps disponibles y toca Instalar.';

  @override
  String get appleWatchConnectedSuccessfully => '¡Apple Watch conectado correctamente!';

  @override
  String get appleWatchNotReachable =>
      'No pudimos conectarnos a tu Apple Watch. Abre Omi en tu reloj e inténtalo de nuevo.';

  @override
  String errorCheckingConnection(String error) {
    return 'Error al verificar la conexión: $error';
  }

  @override
  String get muted => 'Silenciado';

  @override
  String get processNow => 'Procesar ahora';

  @override
  String get finishedConversation => '¿Conversación terminada?';

  @override
  String get stopRecordingConfirmation => '¿Detener la grabación y resumir la conversación ahora?';

  @override
  String get conversationEndsManually => 'La conversación solo terminará manualmente.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'La conversación se resume después de $minutes minuto$suffix sin hablar.';
  }

  @override
  String get dontAskAgain => 'No volver a preguntar';

  @override
  String get waitingForTranscriptOrPhotos => 'Esperando transcripción o fotos…';

  @override
  String get noSummaryYet => 'Aún no hay resumen';

  @override
  String hints(String text) {
    return 'Consejos: $text';
  }

  @override
  String get testConversationPrompt => 'Probar un prompt de conversación';

  @override
  String get prompt => 'Prompt';

  @override
  String get result => 'Resultado:';

  @override
  String get compareTranscripts => 'Comparar transcripciones';

  @override
  String get notHelpful => 'No fue útil';

  @override
  String get exportTasksWithOneTap => '¡Exporta tareas con un toque!';

  @override
  String get inProgress => 'En progreso';

  @override
  String get photos => 'Fotos';

  @override
  String get rawData => 'Datos sin procesar';

  @override
  String get content => 'Contenido';

  @override
  String get noSummary => 'Sin resumen';

  @override
  String get updateOmiFirmware => 'Actualizar firmware de Omi';

  @override
  String get anErrorOccurredTryAgain => 'Ocurrió un error. Por favor, inténtalo de nuevo.';

  @override
  String get welcomeBackSimple => 'Bienvenido de nuevo';

  @override
  String get addVocabularyDescription => 'Añade palabras que Omi debe reconocer durante la transcripción.';

  @override
  String get enterWordsCommaSeparated => 'Ingresa palabras (separadas por comas)';

  @override
  String get whenToReceiveDailySummary => 'Cuándo recibir tu resumen diario';

  @override
  String get checkingNextSevenDays => 'Revisando los próximos 7 días';

  @override
  String failedToDeleteError(String error) {
    return 'Error al eliminar: $error';
  }

  @override
  String get developerApiKeys => 'Claves API de desarrollador';

  @override
  String get noApiKeysCreateOne => 'No hay claves API. Crea una para empezar.';

  @override
  String get commandRequired => '⌘ requerido';

  @override
  String get spaceKey => 'Espacio';

  @override
  String loadMoreRemaining(String count) {
    return 'Cargar más ($count restantes)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'Top $percentile% Usuario';
  }

  @override
  String get wrappedMinutes => 'minutos';

  @override
  String get wrappedConversations => 'conversaciones';

  @override
  String get wrappedDaysActive => 'días activos';

  @override
  String get wrappedYouTalkedAbout => 'Hablaste sobre';

  @override
  String get wrappedActionItems => 'Tareas';

  @override
  String get wrappedTasksCreated => 'tareas creadas';

  @override
  String get wrappedCompleted => 'completadas';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% tasa de finalización';
  }

  @override
  String get wrappedYourTopDays => 'Tus mejores días';

  @override
  String get wrappedBestMoments => 'Mejores momentos';

  @override
  String get wrappedMyBuddies => 'Mis amigos';

  @override
  String get wrappedCouldntStopTalkingAbout => 'No podía parar de hablar de';

  @override
  String get wrappedShow => 'SERIE';

  @override
  String get wrappedMovie => 'PELÍCULA';

  @override
  String get wrappedBook => 'LIBRO';

  @override
  String get wrappedCelebrity => 'CELEBRIDAD';

  @override
  String get wrappedFood => 'COMIDA';

  @override
  String get wrappedMovieRecs => 'Recomendaciones de películas';

  @override
  String get wrappedBiggest => 'Mayor';

  @override
  String get wrappedStruggle => 'Reto';

  @override
  String get wrappedButYouPushedThrough => 'Pero lo superaste 💪';

  @override
  String get wrappedWin => 'Victoria';

  @override
  String get wrappedYouDidIt => '¡Lo lograste! 🎉';

  @override
  String get wrappedTopPhrases => 'Top 5 frases';

  @override
  String get wrappedMins => 'min';

  @override
  String get wrappedConvos => 'conversaciones';

  @override
  String get wrappedDays => 'días';

  @override
  String get wrappedMyBuddiesLabel => 'MIS AMIGOS';

  @override
  String get wrappedObsessionsLabel => 'OBSESIONES';

  @override
  String get wrappedStruggleLabel => 'RETO';

  @override
  String get wrappedWinLabel => 'VICTORIA';

  @override
  String get wrappedTopPhrasesLabel => 'TOP FRASES';

  @override
  String get wrappedLetsHitRewind => 'Rebobinemos tu';

  @override
  String get wrappedGenerateMyWrapped => 'Generar mi Wrapped';

  @override
  String get wrappedProcessingDefault => 'Procesando…';

  @override
  String get wrappedCreatingYourStory => 'Creando tu\nhistoria de 2025…';

  @override
  String get wrappedSomethingWentWrong => 'Algo salió\nmal';

  @override
  String get wrappedAnErrorOccurred => 'Ocurrió un error';

  @override
  String get wrappedTryAgain => 'Intentar de nuevo';

  @override
  String get wrappedNoDataAvailable => 'No hay datos disponibles';

  @override
  String get wrappedOmiLifeRecap => 'Resumen de vida Omi';

  @override
  String get wrappedSwipeUpToBegin => 'Desliza hacia arriba para comenzar';

  @override
  String get wrappedShareText => 'Mi 2025, recordado por Omi ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'Error al compartir. Por favor, inténtalo de nuevo.';

  @override
  String get wrappedFailedToStartGeneration => 'Error al iniciar la generación. Por favor, inténtalo de nuevo.';

  @override
  String get wrappedStarting => 'Iniciando…';

  @override
  String get wrappedShare => 'Compartir';

  @override
  String get wrappedShareYourWrapped => 'Comparte tu Wrapped';

  @override
  String get wrappedMy2025 => 'Mi 2025';

  @override
  String get wrappedRememberedByOmi => 'recordado por Omi';

  @override
  String get wrappedMostFunDay => 'Más divertido';

  @override
  String get wrappedMostProductiveDay => 'Más productivo';

  @override
  String get wrappedMostIntenseDay => 'Más intenso';

  @override
  String get wrappedFunniestMoment => 'Más gracioso';

  @override
  String get wrappedMostCringeMoment => 'Más vergonzoso';

  @override
  String get wrappedMinutesLabel => 'minutos';

  @override
  String get wrappedConversationsLabel => 'conversaciones';

  @override
  String get wrappedDaysActiveLabel => 'días activos';

  @override
  String get wrappedTasksGenerated => 'tareas generadas';

  @override
  String get wrappedTasksCompleted => 'tareas completadas';

  @override
  String get wrappedTopFivePhrases => 'Top 5 frases';

  @override
  String get wrappedAGreatDay => 'Un gran día';

  @override
  String get wrappedGettingItDone => 'Lograrlo';

  @override
  String get wrappedAChallenge => 'Un desafío';

  @override
  String get wrappedAHilariousMoment => 'Un momento gracioso';

  @override
  String get wrappedThatAwkwardMoment => 'Ese momento incómodo';

  @override
  String get wrappedYouHadFunnyMoments => '¡Tuviste momentos graciosos este año!';

  @override
  String get wrappedWeveAllBeenThere => '¡Todos hemos pasado por eso!';

  @override
  String get wrappedFriend => 'Amigo';

  @override
  String get wrappedYourBuddy => '¡Tu amigo!';

  @override
  String get wrappedNotMentioned => 'No mencionado';

  @override
  String get wrappedTheHardPart => 'La parte difícil';

  @override
  String get wrappedPersonalGrowth => 'Crecimiento personal';

  @override
  String get wrappedFunDay => 'Diversión';

  @override
  String get wrappedProductiveDay => 'Productivo';

  @override
  String get wrappedIntenseDay => 'Intenso';

  @override
  String get wrappedFunnyMomentTitle => 'Momento gracioso';

  @override
  String get wrappedCringeMomentTitle => 'Momento vergonzoso';

  @override
  String get wrappedYouTalkedAboutBadge => 'Hablaste sobre';

  @override
  String get wrappedCompletedLabel => 'Completado';

  @override
  String get wrappedMyBuddiesCard => 'Mis amigos';

  @override
  String get wrappedBuddiesLabel => 'AMIGOS';

  @override
  String get wrappedObsessionsLabelUpper => 'OBSESIONES';

  @override
  String get wrappedStruggleLabelUpper => 'LUCHA';

  @override
  String get wrappedWinLabelUpper => 'VICTORIA';

  @override
  String get wrappedTopPhrasesLabelUpper => 'TOP FRASES';

  @override
  String get wrappedYourHeader => 'Tus';

  @override
  String get wrappedTopDaysHeader => 'Mejores días';

  @override
  String get wrappedYourTopDaysBadge => 'Tus mejores días';

  @override
  String get wrappedBestHeader => 'Mejores';

  @override
  String get wrappedMomentsHeader => 'Momentos';

  @override
  String get wrappedBestMomentsBadge => 'Mejores momentos';

  @override
  String get wrappedBiggestHeader => 'Mayor';

  @override
  String get wrappedStruggleHeader => 'Lucha';

  @override
  String get wrappedWinHeader => 'Victoria';

  @override
  String get wrappedButYouPushedThroughEmoji => 'Pero lo lograste 💪';

  @override
  String get wrappedYouDidItEmoji => '¡Lo hiciste! 🎉';

  @override
  String get wrappedHours => 'horas';

  @override
  String get wrappedActions => 'acciones';

  @override
  String get multipleSpeakersDetected => 'Múltiples hablantes detectados';

  @override
  String get multipleSpeakersDescription =>
      'Parece que hay múltiples hablantes en la grabación. Asegúrate de estar en un lugar tranquilo e inténtalo de nuevo.';

  @override
  String get invalidRecordingDetected => 'Grabación inválida detectada';

  @override
  String get notEnoughSpeechDescription => 'No se detectó suficiente habla. Por favor, habla más e inténtalo de nuevo.';

  @override
  String get speechDurationDescription => 'Asegúrate de hablar al menos 5 segundos y no más de 90.';

  @override
  String get connectionLostDescription =>
      'La conexión se interrumpió. Por favor, verifica tu conexión a internet e inténtalo de nuevo.';

  @override
  String get howToTakeGoodSample => '¿Cómo tomar una buena muestra?';

  @override
  String get goodSampleInstructions =>
      '1. Asegúrate de estar en un lugar tranquilo.\n2. Habla clara y naturalmente.\n3. Asegúrate de que tu dispositivo esté en su posición natural en tu cuello.\n\nUna vez creado, siempre puedes mejorarlo o hacerlo de nuevo.';

  @override
  String get noDeviceConnectedUseMic => 'Ningún dispositivo conectado. Se usará el micrófono del teléfono.';

  @override
  String get doItAgain => 'Hazlo de nuevo';

  @override
  String get listenToSpeechProfile => 'Escuchar mi perfil de voz ➡️';

  @override
  String get recognizingOthers => 'Reconociendo a otros 👀';

  @override
  String get keepGoingGreat => 'Sigue así, lo estás haciendo genial';

  @override
  String get somethingWentWrongTryAgain => '¡Algo salió mal! Por favor, inténtalo de nuevo más tarde.';

  @override
  String get uploadingVoiceProfile => 'Subiendo tu perfil de voz….';

  @override
  String get memorizingYourVoice => 'Memorizando tu voz…';

  @override
  String get personalizingExperience => 'Personalizando tu experiencia…';

  @override
  String get keepSpeakingUntil100 => 'Sigue hablando hasta llegar al 100%.';

  @override
  String get greatJobAlmostThere => 'Buen trabajo, ya casi terminas';

  @override
  String get soCloseJustLittleMore => 'Tan cerca, solo un poco más';

  @override
  String get notificationFrequency => 'Frecuencia de notificaciones';

  @override
  String get controlNotificationFrequency => 'Controla con qué frecuencia Omi te envía notificaciones proactivas.';

  @override
  String get yourScore => 'Tu puntuación';

  @override
  String get dailyScoreBreakdown => 'Desglose de puntuación diaria';

  @override
  String get todaysScore => 'Puntuación de hoy';

  @override
  String get tasksCompleted => 'Tareas completadas';

  @override
  String get completionRate => 'Tasa de completado';

  @override
  String get howItWorks => 'Cómo funciona';

  @override
  String get dailyScoreExplanation =>
      'Tu puntuación diaria se basa en completar tareas. ¡Completa tus tareas para mejorar tu puntuación!';

  @override
  String get notificationFrequencyDescription =>
      'Controla con qué frecuencia Omi te envía notificaciones proactivas y recordatorios.';

  @override
  String get sliderOff => 'Apagado';

  @override
  String get sliderMax => 'Máx.';

  @override
  String summaryGeneratedFor(String date) {
    return 'Resumen generado para $date';
  }

  @override
  String get failedToGenerateSummary => 'Error al generar el resumen. Asegúrate de tener conversaciones para ese día.';

  @override
  String get recap => 'Resumen';

  @override
  String deleteQuoted(String name) {
    return 'Eliminar \"$name\"';
  }

  @override
  String moveConversationsTo(int count) {
    return 'Mover $count conversaciones a:';
  }

  @override
  String get noFolder => 'Sin carpeta';

  @override
  String get removeFromAllFolders => 'Eliminar de todas las carpetas';

  @override
  String get searchAppsPlaceholder => 'Buscar en 1500+ aplicaciones';

  @override
  String get filters => 'Filtros';

  @override
  String get frequencyOff => 'Desactivado';

  @override
  String get frequencyMinimal => 'Mínimo';

  @override
  String get frequencyLow => 'Bajo';

  @override
  String get frequencyBalanced => 'Equilibrado';

  @override
  String get frequencyHigh => 'Alto';

  @override
  String get frequencyMaximum => 'Máximo';

  @override
  String get frequencyDescOff => 'Sin notificaciones proactivas';

  @override
  String get frequencyDescMinimal => 'Solo lo urgente, unas 1–3 al día';

  @override
  String get frequencyDescLow => 'Solo lo importante, unas 3–5 al día';

  @override
  String get frequencyDescBalanced => 'Sugerencias útiles, unas 5–8 al día';

  @override
  String get frequencyDescHigh => 'Más sugerencias, unas 6–9 al día';

  @override
  String get frequencyDescMaximum => 'Cada conexión útil, hasta 9 al día';

  @override
  String get clearChatQuestion => '¿Borrar chat?';

  @override
  String get syncingMessages => 'Sincronizando mensajes con el servidor…';

  @override
  String get chatAppsTitle => 'Apps de chat';

  @override
  String get selectApp => 'Seleccionar app';

  @override
  String get noChatAppsEnabled => 'No hay apps de chat habilitadas.\nToca \"Habilitar apps\" para agregar algunas.';

  @override
  String get disable => 'Deshabilitar';

  @override
  String get photoLibrary => 'Biblioteca de fotos';

  @override
  String get chooseFile => 'Elegir archivo';

  @override
  String get connectAiAssistantsToYourData => 'Conecta asistentes de IA a tus datos';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'Sigue tus objetivos personales en la página principal';

  @override
  String get deleteRecording => 'Eliminar grabación';

  @override
  String get thisCannotBeUndone => 'Esta acción no se puede deshacer.';

  @override
  String get sdCard => 'SD Card';

  @override
  String get fromSd => 'Desde SD';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'Sincronizando';

  @override
  String get failedStatus => 'Fallido';

  @override
  String etaLabel(String time) {
    return 'ETA: $time';
  }

  @override
  String get phone => 'Teléfono';

  @override
  String get cancelSync => 'Cancelar sincronización';

  @override
  String get cancelSyncMessage => 'Los datos ya descargados se guardarán. Puedes reanudar más tarde.';

  @override
  String get syncCancelled => 'Sincronización cancelada';

  @override
  String get deleteProcessedFiles => 'Eliminar archivos procesados';

  @override
  String get processedFilesDeleted => 'Archivos procesados eliminados';

  @override
  String get deviceNotResponding => 'El dispositivo no respondió. Por favor, inténtalo de nuevo.';

  @override
  String get sdCardProcessing => 'Procesando tarjeta SD';

  @override
  String sdCardProcessingMessage(int count) {
    return 'Procesando $count grabación(es). Los archivos se eliminarán de la tarjeta SD después.';
  }

  @override
  String get process => 'Procesar';

  @override
  String get processingFailed => 'Procesamiento fallido';

  @override
  String get downloadingFromSdCard => 'Descargando desde tarjeta SD';

  @override
  String conversationsCreated(int count) {
    return '$count conversaciones creadas';
  }

  @override
  String get internetRequired => 'Se requiere conexión a Internet';

  @override
  String get processAudio => 'Procesar audio';

  @override
  String get start => 'Iniciar';

  @override
  String get noRecordings => 'Sin grabaciones';

  @override
  String get audioFromOmiWillAppearHere => 'El audio de tu dispositivo Omi aparecerá aquí';

  @override
  String get deleteProcessed => 'Eliminar procesados';

  @override
  String get tryDifferentFilter => 'Prueba un filtro diferente';

  @override
  String get recordings => 'Grabaciones';

  @override
  String get enableRemindersAccess =>
      'Por favor, habilite el acceso a Recordatorios en Ajustes para usar los Recordatorios de Apple';

  @override
  String todayAtTime(String time) {
    return 'Hoy a las $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'Ayer a las $time';
  }

  @override
  String get lessThanAMinute => 'Menos de un minuto';

  @override
  String estimatedMinutes(int count) {
    return '~$count minuto(s)';
  }

  @override
  String estimatedHours(int count) {
    return '~$count hora(s)';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'Estimado: $time restante';
  }

  @override
  String get summarizingConversation => 'Resumiendo conversación…\nEsto puede tardar unos segundos';

  @override
  String get resummarizingConversation => 'Re-resumiendo conversación…\nEsto puede tardar unos segundos';

  @override
  String get nothingInterestingRetry => 'No se encontró nada interesante,\n¿quieres intentarlo de nuevo?';

  @override
  String get noSummaryForConversation => 'No hay resumen disponible\npara esta conversación.';

  @override
  String get unknownLocation => 'Ubicación desconocida';

  @override
  String get couldNotLoadMap => 'No se pudo cargar el mapa';

  @override
  String get triggerConversationIntegration => 'Activar integración de creación de conversación';

  @override
  String get webhookUrlNotSet => 'URL de webhook no configurada';

  @override
  String get setWebhookUrlInSettings => 'Por favor, configura la URL del webhook en ajustes de desarrollador.';

  @override
  String get sendWebUrl => 'Enviar URL web';

  @override
  String get sendTranscript => 'Enviar transcripción';

  @override
  String get sendSummary => 'Enviar resumen';

  @override
  String get debugModeDetected => 'Modo de depuración detectado';

  @override
  String get performanceReduced => 'El rendimiento puede verse reducido';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'Cerrando automáticamente en $seconds segundos';
  }

  @override
  String get modelRequired => 'Modelo requerido';

  @override
  String get downloadWhisperModel => 'Descarga un modelo whisper para usar la transcripción en el dispositivo';

  @override
  String get deviceNotCompatible => 'Tu dispositivo no es compatible con la transcripción en el dispositivo';

  @override
  String get deviceRequirements =>
      'Tu dispositivo no cumple con los requisitos para la transcripción en el dispositivo.';

  @override
  String get willLikelyCrash => 'Habilitar esto probablemente causará que la aplicación se bloquee o se congele.';

  @override
  String get transcriptionSlowerLessAccurate => 'La transcripción será significativamente más lenta y menos precisa.';

  @override
  String get proceedAnyway => 'Continuar de todos modos';

  @override
  String get olderDeviceDetected => 'Dispositivo antiguo detectado';

  @override
  String get onDeviceSlower => 'La transcripción en el dispositivo puede ser más lenta en este dispositivo.';

  @override
  String get batteryUsageHigher => 'El uso de batería será mayor que la transcripción en la nube.';

  @override
  String get considerOmiCloud => 'Considera usar Omi Cloud para un mejor rendimiento.';

  @override
  String get highResourceUsage => 'Alto uso de recursos';

  @override
  String get onDeviceIntensive => 'La transcripción en el dispositivo requiere muchos recursos computacionales.';

  @override
  String get batteryDrainIncrease => 'El consumo de batería aumentará significativamente.';

  @override
  String get deviceMayWarmUp => 'El dispositivo puede calentarse durante el uso prolongado.';

  @override
  String get speedAccuracyLower => 'La velocidad y precisión pueden ser menores que los modelos en la nube.';

  @override
  String get cloudProvider => 'Proveedor en la nube';

  @override
  String get viewUsage => 'Ver uso';

  @override
  String get localProcessingInfo =>
      'El audio se procesa localmente. Funciona sin conexión, más privado, pero consume más batería.';

  @override
  String get model => 'Modelo';

  @override
  String get performanceWarning => 'Advertencia de rendimiento';

  @override
  String get largeModelWarning =>
      'Este modelo es grande y puede bloquear la aplicación o funcionar muy lento en dispositivos móviles.\n\nSe recomienda \"small\" o \"base\".';

  @override
  String get usingNativeIosSpeech => 'Usando reconocimiento de voz nativo de iOS';

  @override
  String get noModelDownloadRequired =>
      'Se utilizará el motor de voz nativo de tu dispositivo. No se requiere descarga de modelo.';

  @override
  String get modelReady => 'Modelo listo';

  @override
  String get redownload => 'Volver a descargar';

  @override
  String get doNotCloseApp => 'Por favor, no cierres la aplicación.';

  @override
  String get downloading => 'Descargando…';

  @override
  String get downloadModel => 'Descargar modelo';

  @override
  String estimatedSize(String size) {
    return 'Tamaño estimado: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'Espacio disponible: $space';
  }

  @override
  String get notEnoughSpace => 'Advertencia: ¡No hay suficiente espacio!';

  @override
  String get download => 'Descargar';

  @override
  String downloadError(String error) {
    return 'Error de descarga: $error';
  }

  @override
  String get cancelled => 'Cancelado';

  @override
  String get deviceNotCompatibleTitle => 'Dispositivo no compatible';

  @override
  String get deviceNotMeetRequirements =>
      'Tu dispositivo no cumple los requisitos para la transcripción en el dispositivo.';

  @override
  String get transcriptionSlowerOnDevice =>
      'La transcripción en el dispositivo puede ser más lenta en este dispositivo.';

  @override
  String get computationallyIntensive => 'La transcripción en el dispositivo es computacionalmente intensiva.';

  @override
  String get batteryDrainSignificantly => 'El consumo de batería aumentará significativamente.';

  @override
  String get audioProcessedLocally =>
      'El audio se procesa localmente. Funciona sin conexión, más privado, pero usa más batería.';

  @override
  String get languageLabel => 'Idioma';

  @override
  String get modelLabel => 'Modelo';

  @override
  String get modelTooLargeWarning =>
      'Este modelo es grande y puede causar que la aplicación se bloquee o funcione muy lentamente en dispositivos móviles.\n\nSe recomienda small o base.';

  @override
  String get nativeEngineNoDownload =>
      'Se usará el motor de voz nativo de tu dispositivo. No se requiere descarga de modelo.';

  @override
  String modelReadyWithName(String model) {
    return 'Modelo listo ($model)';
  }

  @override
  String get reDownload => 'Volver a descargar';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'Descargando $model: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return 'Preparando $model…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'Error de descarga: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'Tamaño estimado: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'Espacio disponible: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'La transcripción en vivo de Omi está pensada para conversaciones en tiempo real e indica quién dijo qué.';

  @override
  String get reset => 'Restablecer';

  @override
  String get useTemplateFrom => 'Usar plantilla de';

  @override
  String get selectProviderTemplate => 'Selecciona una plantilla de proveedor…';

  @override
  String get quicklyPopulateResponse => 'Rellenar rápidamente con formato de respuesta de proveedor conocido';

  @override
  String get quicklyPopulateRequest => 'Rellenar rápidamente con formato de solicitud de proveedor conocido';

  @override
  String get invalidJsonError => 'JSON no válido';

  @override
  String downloadModelWithName(String model) {
    return 'Descargar modelo ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'Modelo: $model';
  }

  @override
  String get device => 'Dispositivo';

  @override
  String get chatAssistantsTitle => 'Asistentes de chat';

  @override
  String get permissionReadConversations => 'Leer conversaciones';

  @override
  String get permissionReadMemories => 'Leer recuerdos';

  @override
  String get permissionReadTasks => 'Leer tareas';

  @override
  String get permissionCreateConversations => 'Crear conversaciones';

  @override
  String get permissionCreateMemories => 'Crear recuerdos';

  @override
  String get permissionTypeAccess => 'Acceso';

  @override
  String get permissionTypeCreate => 'Crear';

  @override
  String get permissionTypeTrigger => 'Disparador';

  @override
  String get permissionDescReadConversations => 'Esta app puede acceder a tus conversaciones.';

  @override
  String get permissionDescReadMemories => 'Esta app puede acceder a tus recuerdos.';

  @override
  String get permissionDescReadTasks => 'Esta app puede acceder a tus tareas.';

  @override
  String get permissionDescCreateConversations => 'Esta app puede crear nuevas conversaciones.';

  @override
  String get permissionDescCreateMemories => 'Esta app puede crear nuevos recuerdos.';

  @override
  String get realtimeListening => 'Escucha en tiempo real';

  @override
  String get setupCompleted => 'Completado';

  @override
  String get pleaseSelectRating => 'Por favor selecciona una valoración';

  @override
  String get writeReviewOptional => 'Escribe una reseña (opcional)';

  @override
  String get setupQuestionsIntro => 'Ayúdanos a mejorar Omi respondiendo algunas preguntas. 🫶 💜';

  @override
  String get setupQuestionProfession => '1. ¿A qué te dedicas?';

  @override
  String get setupQuestionUsage => '2. ¿Dónde planeas usar tu Omi?';

  @override
  String get setupQuestionAge => '3. ¿Cuál es tu rango de edad?';

  @override
  String get setupAnswerAllQuestions => '¡Aún no has respondido todas las preguntas! 🥺';

  @override
  String get setupSkipHelp => 'Omitir, no quiero ayudar :C';

  @override
  String get professionEntrepreneur => 'Emprendedor';

  @override
  String get professionSoftwareEngineer => 'Ingeniero de Software';

  @override
  String get professionProductManager => 'Gerente de Producto';

  @override
  String get professionExecutive => 'Ejecutivo';

  @override
  String get professionSales => 'Ventas';

  @override
  String get professionStudent => 'Estudiante';

  @override
  String get usageAtWork => 'En el trabajo';

  @override
  String get usageIrlEvents => 'Eventos presenciales';

  @override
  String get usageOnline => 'En línea';

  @override
  String get usageSocialSettings => 'En entornos sociales';

  @override
  String get usageEverywhere => 'En todas partes';

  @override
  String get customBackendUrlTitle => 'URL del servidor personalizado';

  @override
  String get backendUrlLabel => 'URL del servidor';

  @override
  String get saveUrlButton => 'Guardar URL';

  @override
  String get enterBackendUrlError => 'Por favor, introduce la URL del servidor';

  @override
  String get urlMustEndWithSlashError => 'La URL debe terminar con \"/\"';

  @override
  String get invalidUrlError => 'Por favor, introduce una URL válida';

  @override
  String get backendUrlSavedSuccess => '¡URL del servidor guardada correctamente!';

  @override
  String get signInTitle => 'Iniciar sesión';

  @override
  String get signInButton => 'Iniciar sesión';

  @override
  String get enterEmailError => 'Por favor, introduce tu correo electrónico';

  @override
  String get invalidEmailError => 'Por favor, introduce un correo electrónico válido';

  @override
  String get enterPasswordError => 'Por favor, introduce tu contraseña';

  @override
  String get passwordMinLengthError => 'La contraseña debe tener al menos 8 caracteres';

  @override
  String get signInSuccess => '¡Inicio de sesión exitoso!';

  @override
  String get alreadyHaveAccountLogin => '¿Ya tienes una cuenta? Inicia sesión';

  @override
  String get emailLabel => 'Correo electrónico';

  @override
  String get passwordLabel => 'Contraseña';

  @override
  String get createAccountTitle => 'Crear cuenta';

  @override
  String get nameLabel => 'Nombre';

  @override
  String get repeatPasswordLabel => 'Repetir contraseña';

  @override
  String get signUpButton => 'Registrarse';

  @override
  String get enterNameError => 'Por favor, introduce tu nombre';

  @override
  String get passwordsDoNotMatch => 'Las contraseñas no coinciden';

  @override
  String get signUpSuccess => '¡Registro exitoso!';

  @override
  String get loadingKnowledgeGraph => 'Cargando gráfico de conocimiento…';

  @override
  String get noKnowledgeGraphYet => 'Aún no hay gráfico de conocimiento';

  @override
  String get buildingKnowledgeGraphFromMemories => 'Construyendo gráfico de conocimiento a partir de recuerdos…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'Tu gráfico de conocimiento se construirá automáticamente cuando crees nuevos recuerdos.';

  @override
  String get buildGraphButton => 'Construir gráfico';

  @override
  String get checkOutMyMemoryGraph => '¡Mira mi gráfico de memoria!';

  @override
  String get getButton => 'Obtener';

  @override
  String openingApp(String appName) {
    return 'Abriendo $appName…';
  }

  @override
  String get writeSomething => 'Escribe algo';

  @override
  String get submitReply => 'Enviar respuesta';

  @override
  String get editYourReply => 'Editar tu respuesta';

  @override
  String get replyToReview => 'Responder a la reseña';

  @override
  String get rateAndReviewThisApp => 'Califica y reseña esta aplicación';

  @override
  String get noChangesInReview => 'No hay cambios en la reseña para actualizar.';

  @override
  String get cantRateWithoutInternet => 'No se puede calificar la app sin conexión a Internet.';

  @override
  String get appAnalytics => 'Análisis de la app';

  @override
  String get learnMoreLink => 'más información';

  @override
  String get moneyEarned => 'Dinero ganado';

  @override
  String get writeYourReply => 'Escribe tu respuesta…';

  @override
  String get replySentSuccessfully => 'Respuesta enviada correctamente';

  @override
  String failedToSendReply(String error) {
    return 'Error al enviar respuesta: $error';
  }

  @override
  String get send => 'Enviar';

  @override
  String starFilter(int count) {
    return '$count Estrella';
  }

  @override
  String get noReviewsFound => 'No se encontraron reseñas';

  @override
  String get editReply => 'Editar respuesta';

  @override
  String get reply => 'Responder';

  @override
  String starFilterLabel(int count) {
    return '$count estrella';
  }

  @override
  String get sharePublicLink => 'Compartir enlace público';

  @override
  String get connectedKnowledgeData => 'Datos de conocimiento conectados';

  @override
  String get enterName => 'Ingresa el nombre';

  @override
  String get goal => 'META';

  @override
  String get tapToTrackThisGoal => 'Toca para seguir esta meta';

  @override
  String get tapToSetAGoal => 'Toca para establecer una meta';

  @override
  String get processedConversations => 'Conversaciones procesadas';

  @override
  String get updatedConversations => 'Conversaciones actualizadas';

  @override
  String get newConversations => 'Nuevas conversaciones';

  @override
  String get summaryTemplate => 'Plantilla de resumen';

  @override
  String get suggestedTemplates => 'Plantillas sugeridas';

  @override
  String get otherTemplates => 'Otras plantillas';

  @override
  String get availableTemplates => 'Plantillas disponibles';

  @override
  String get getCreative => 'Sé creativo';

  @override
  String get defaultLabel => 'Predeterminada';

  @override
  String get lastUsedLabel => 'Último uso';

  @override
  String get setDefaultApp => 'Establecer app predeterminada';

  @override
  String setDefaultAppContent(String appName) {
    return '¿Establecer $appName como tu app de resumen predeterminada?\n\nEsta app se usará automáticamente para todos los resúmenes de conversaciones futuras.';
  }

  @override
  String get setDefaultButton => 'Establecer predeterminada';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName establecida como app de resumen predeterminada';
  }

  @override
  String get createCustomTemplate => 'Crear plantilla personalizada';

  @override
  String get allTemplates => 'Todas las plantillas';

  @override
  String failedToInstallApp(String appName) {
    return 'Error al instalar $appName. Por favor, inténtalo de nuevo.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'Error al instalar $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Etiquetar Hablante $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'Ya existe una persona con este nombre.';

  @override
  String get selectYouFromList => 'Para etiquetarte a ti mismo, selecciona \"Tú\" de la lista.';

  @override
  String get enterPersonsName => 'Introduce el nombre de la persona';

  @override
  String get addPerson => 'Añadir persona';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'Etiquetar otros segmentos de este hablante ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'Etiquetar otros segmentos';

  @override
  String get managePeople => 'Gestionar personas';

  @override
  String get shareViaSms => 'Compartir por SMS';

  @override
  String get selectContactsToShareSummary => 'Selecciona contactos para compartir el resumen de tu conversación';

  @override
  String get searchContactsHint => 'Buscar contactos';

  @override
  String contactsSelectedCount(int count) {
    return '$count seleccionados';
  }

  @override
  String get clearAllSelection => 'Borrar todo';

  @override
  String get selectContactsToShare => 'Selecciona contactos para compartir';

  @override
  String shareWithContactCount(int count) {
    return 'Compartir con $count contacto';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'Compartir con $count contactos';
  }

  @override
  String get contactsPermissionRequired => 'Se requiere permiso de contactos';

  @override
  String get contactsPermissionRequiredForSms => 'Se requiere permiso de contactos para compartir por SMS';

  @override
  String get grantContactsPermissionForSms => 'Por favor, concede permiso de contactos para compartir por SMS';

  @override
  String get noContactsWithPhoneNumbers => 'No se encontraron contactos con números de teléfono';

  @override
  String get noContactsMatchSearch => 'Ningún contacto coincide con tu búsqueda';

  @override
  String get failedToLoadContacts => 'Error al cargar los contactos';

  @override
  String get failedToPrepareConversationForSharing =>
      'Error al preparar la conversación para compartir. Por favor, inténtalo de nuevo.';

  @override
  String get couldNotOpenSmsApp => 'No se pudo abrir la aplicación de SMS. Por favor, inténtalo de nuevo.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'Aquí está lo que acabamos de discutir: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item copiado al portapapeles';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'Conectando a $deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'Conectar a $deviceName';
  }

  @override
  String get recordingDetails => 'Detalles de grabación';

  @override
  String get storageLocationSdCard => 'Tarjeta SD';

  @override
  String get storageLocationLimitlessPendant => 'Colgante Limitless';

  @override
  String get storageLocationPhone => 'Teléfono';

  @override
  String get storageLocationPhoneMemory => 'Teléfono (memoria)';

  @override
  String storedOnDevice(String deviceName) {
    return 'Almacenado en $deviceName';
  }

  @override
  String get transferring => 'Transfiriendo…';

  @override
  String get transferRequired => 'Transferencia requerida';

  @override
  String get downloadingAudioFromSdCard => 'Descargando audio de la tarjeta SD de tu dispositivo';

  @override
  String get transferRequiredDescription =>
      'Esta grabación está almacenada en la tarjeta SD de tu dispositivo. Transfiérela a tu teléfono para reproducirla o compartirla.';

  @override
  String get cancelTransfer => 'Cancelar transferencia';

  @override
  String get transferToPhone => 'Transferir al teléfono';

  @override
  String get privateAndSecureOnDevice => 'Guardado en este teléfono';

  @override
  String get recordingInfo => 'Info de grabación';

  @override
  String get transferInProgress => 'Transferencia en progreso…';

  @override
  String get shareRecording => 'Compartir grabación';

  @override
  String get deleteRecordingConfirmation => 'Esta acción no se puede deshacer.';

  @override
  String get recordingIdLabel => 'ID de grabación';

  @override
  String get dateTimeLabel => 'Fecha y hora';

  @override
  String get durationLabel => 'Duración';

  @override
  String get audioFormatLabel => 'Formato de audio';

  @override
  String get storageLocationLabel => 'Ubicación de almacenamiento';

  @override
  String get estimatedSizeLabel => 'Tamaño estimado';

  @override
  String get deviceModelLabel => 'Modelo del dispositivo';

  @override
  String get deviceIdLabel => 'ID del dispositivo';

  @override
  String get statusLabel => 'Estado';

  @override
  String get statusProcessed => 'Procesado';

  @override
  String get statusUnprocessed => 'Sin procesar';

  @override
  String get transferCompleteMessage => '¡Transferencia completada! Ahora puedes reproducir esta grabación.';

  @override
  String transferFailedMessage(String error) {
    return 'Transferencia fallida: $error';
  }

  @override
  String get transferCancelled => 'Transferencia cancelada';

  @override
  String get bluetoothSyncEnabled => 'Sincronización Bluetooth habilitada';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => '~30 KB/s vía BLE';

  @override
  String get bluetoothMethodDescription =>
      'Usa conexión Bluetooth Low Energy estándar. Más lento pero no afecta tu conexión WiFi.';

  @override
  String get selected => 'Seleccionado';

  @override
  String get selectOption => 'Seleccionar';

  @override
  String get lowBatteryAlertTitle => 'Alerta de batería baja';

  @override
  String lowBatteryAlertBody(int level) {
    return 'Tu batería está al $level%. ¡Es hora de recargar! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi está completamente cargado';

  @override
  String get batteryFullyChargedBody => 'Tu dispositivo Omi está completamente cargado. ¡Puedes desenchufarlo!';

  @override
  String get deviceDisconnectedNotificationTitle => 'Tu dispositivo Omi se desconectó';

  @override
  String get deviceDisconnectedNotificationBody => 'Por favor, vuelve a conectar para seguir usando tu Omi.';

  @override
  String get firmwareUpdateAvailable => 'Actualización de firmware disponible';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'Hay una nueva actualización de firmware ($version) disponible para tu dispositivo Omi. ¿Deseas actualizar ahora?';
  }

  @override
  String get later => 'Más tarde';

  @override
  String get appDeletedSuccessfully => 'App eliminada con éxito';

  @override
  String get appDeleteFailed => 'Error al eliminar la app. Por favor, inténtalo de nuevo más tarde.';

  @override
  String get appVisibilityChangedSuccessfully =>
      'La visibilidad de la app se cambió con éxito. Puede tardar unos minutos en reflejarse.';

  @override
  String get errorActivatingAppIntegration =>
      'Error al activar la app. Si es una app de integración, asegúrate de que la configuración esté completa.';

  @override
  String get errorUpdatingAppStatus => 'Ocurrió un error al actualizar el estado de la app.';

  @override
  String get calculatingETA => 'Calculando…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'Quedan aproximadamente $minutes minutos';
  }

  @override
  String get aboutAMinuteRemaining => 'Queda aproximadamente un minuto';

  @override
  String get almostDone => 'Casi listo…';

  @override
  String get omiSays => 'Omi says';

  @override
  String get analyzingYourData => 'Analizando tus datos…';

  @override
  String migratingToProtection(String level) {
    return 'Migrando a protección $level…';
  }

  @override
  String get noDataToMigrateFinalizing => 'No hay datos para migrar. Finalizando…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'Migrando $itemType… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'Todos los objetos migrados. Finalizando…';

  @override
  String get migrationErrorOccurred => 'Ocurrió un error durante la migración. Por favor, inténtalo de nuevo.';

  @override
  String get migrationComplete => '¡Migración completada!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'Tus datos están ahora protegidos con la nueva configuración $level.';
  }

  @override
  String get chatsLowercase => 'chats';

  @override
  String get dataLowercase => 'datos';

  @override
  String get fallNotificationTitle => 'Ay';

  @override
  String get fallNotificationBody => '¿Te caíste?';

  @override
  String get importantConversationTitle => 'Conversación importante';

  @override
  String get importantConversationBody =>
      'Acabas de tener una conversación importante. Toca para compartir el resumen.';

  @override
  String get templateName => 'Nombre de plantilla';

  @override
  String get templateNameHint => 'ej. Extractor de tareas de reunión';

  @override
  String get nameMustBeAtLeast3Characters => 'El nombre debe tener al menos 3 caracteres';

  @override
  String get conversationPromptHint =>
      'ej., Extrae tareas, decisiones tomadas y puntos clave de la conversación proporcionada.';

  @override
  String get pleaseEnterAppPrompt => 'Por favor, introduce una indicación para tu aplicación';

  @override
  String get promptMustBeAtLeast10Characters => 'La indicación debe tener al menos 10 caracteres';

  @override
  String get anyoneCanDiscoverTemplate => 'Cualquiera puede descubrir tu plantilla';

  @override
  String get onlyYouCanUseTemplate => 'Solo tú puedes usar esta plantilla';

  @override
  String get generatingDescription => 'Generando descripción…';

  @override
  String get creatingAppIcon => 'Creando icono de la aplicación…';

  @override
  String get installingApp => 'Instalando aplicación…';

  @override
  String get appCreatedAndInstalled => '¡Aplicación creada e instalada!';

  @override
  String get appCreatedSuccessfully => '¡Aplicación creada con éxito!';

  @override
  String get failedToCreateApp => 'Error al crear la aplicación. Por favor, inténtalo de nuevo.';

  @override
  String get addAppSelectCoreCapability => 'Por favor seleccione una capacidad principal más para su aplicación';

  @override
  String get addAppSelectPaymentPlan => 'Por favor seleccione un plan de pago e ingrese un precio para su aplicación';

  @override
  String get addAppSelectCapability => 'Por favor seleccione al menos una capacidad para su aplicación';

  @override
  String get addAppSelectLogo => 'Por favor seleccione un logo para su aplicación';

  @override
  String get addAppEnterChatPrompt => 'Por favor ingrese un mensaje de chat para su aplicación';

  @override
  String get addAppEnterConversationPrompt => 'Por favor ingrese un mensaje de conversación para su aplicación';

  @override
  String get addAppSelectTriggerEvent => 'Por favor seleccione un evento desencadenante para su aplicación';

  @override
  String get addAppEnterWebhookUrl => 'Por favor ingrese una URL de webhook para su aplicación';

  @override
  String get addAppSelectCategory => 'Por favor seleccione una categoría para su aplicación';

  @override
  String get addAppFillRequiredFields => 'Por favor complete correctamente todos los campos requeridos';

  @override
  String get addAppUpdatedSuccess => 'Aplicación actualizada exitosamente 🚀';

  @override
  String get addAppUpdateFailed => 'Error al actualizar la aplicación. Por favor intente más tarde';

  @override
  String get addAppSubmittedSuccess => 'Aplicación enviada exitosamente 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'Error al abrir el selector de archivos: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'Error al seleccionar imagen: $error';
  }

  @override
  String get addAppPhotosPermissionDenied => 'Permiso de fotos denegado. Por favor permita el acceso a fotos';

  @override
  String get addAppErrorSelectingImageRetry => 'Error al seleccionar imagen. Por favor intente de nuevo.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'Error al seleccionar miniatura: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'Error al seleccionar miniatura. Por favor intente de nuevo.';

  @override
  String get addAppCapabilityConflictWithPersona => 'No se pueden seleccionar otras capacidades con Persona';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Persona no se puede seleccionar con otras capacidades';

  @override
  String get paymentFailedToFetchCountries => 'Error al obtener países compatibles. Por favor intente más tarde.';

  @override
  String get paymentFailedToSetDefault =>
      'Error al establecer método de pago predeterminado. Por favor intente más tarde.';

  @override
  String get paymentFailedToSavePaypal => 'Error al guardar detalles de PayPal. Por favor intente más tarde.';

  @override
  String get paypalEmailHint => 'nik@example.com';

  @override
  String get paypalMeLinkHint => 'paypal.me/nik';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'Activo';

  @override
  String get paymentStatusConnected => 'Conectado';

  @override
  String get paymentStatusNotConnected => 'No conectado';

  @override
  String get paymentAppCost => 'Costo de la aplicación';

  @override
  String get paymentEnterValidAmount => 'Por favor ingrese un monto válido';

  @override
  String get paymentEnterAmountGreaterThanZero => 'Por favor ingrese un monto mayor a 0';

  @override
  String get paymentPlan => 'Plan de pago';

  @override
  String get paymentNoneSelected => 'Ninguno seleccionado';

  @override
  String get aiGenPleaseEnterDescription => 'Por favor, introduce una descripción para tu aplicación';

  @override
  String get aiGenCreatingAppIcon => 'Creando icono de la aplicación…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'Se produjo un error: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => '¡Aplicación creada con éxito!';

  @override
  String get aiGenFailedToCreateApp => 'No se pudo crear la aplicación';

  @override
  String get aiGenErrorWhileCreatingApp => 'Se produjo un error al crear la aplicación';

  @override
  String get aiGenFailedToGenerateApp => 'No se pudo generar la aplicación. Por favor, inténtalo de nuevo.';

  @override
  String get aiGenFailedToRegenerateIcon => 'No se pudo regenerar el icono';

  @override
  String get aiGenPleaseGenerateAppFirst => 'Por favor, genera una aplicación primero';

  @override
  String get nextButton => 'Siguiente';

  @override
  String get connectOmiDevice => 'Conectar dispositivo Omi';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'Estás cambiando tu Plan Ilimitado al $title.';
  }

  @override
  String get planUpgradeScheduledMessage =>
      '¡Actualización programada! Tu plan mensual continúa hasta el final de tu período de facturación, luego cambia automáticamente a anual.';

  @override
  String get couldNotSchedulePlanChange => 'No se pudo programar el cambio de plan. Por favor, inténtalo de nuevo.';

  @override
  String get subscriptionReactivatedDefault =>
      '¡Tu suscripción ha sido reactivada! Sin cargo ahora - se te facturará al final de tu período actual.';

  @override
  String get subscriptionSuccessfulCharged =>
      '¡Suscripción exitosa! Se te ha cobrado por el nuevo período de facturación.';

  @override
  String get couldNotProcessSubscription => 'No se pudo procesar la suscripción. Por favor, inténtalo de nuevo.';

  @override
  String get couldNotLaunchUpgradePage => 'No se pudo abrir la página de actualización. Por favor, inténtalo de nuevo.';

  @override
  String get transcriptionJsonPlaceholder => 'Pega tu configuración JSON aquí…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0.00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'Error al abrir el selector de archivos: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'Error: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'Conversaciones fusionadas con éxito';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count conversaciones se han fusionado con éxito';
  }

  @override
  String get actionItemReminderTitle => 'Recordatorio de Omi';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName desconectado';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'Por favor, vuelve a conectar para continuar usando tu $deviceName.';
  }

  @override
  String get onboardingSignIn => 'Iniciar sesión';

  @override
  String get onboardingYourName => 'Tu nombre';

  @override
  String get onboardingLanguage => 'Idioma';

  @override
  String get onboardingPermissions => 'Permisos';

  @override
  String get onboardingComplete => 'Completo';

  @override
  String get onboardingWelcomeToOmi => 'Bienvenido a Omi';

  @override
  String get onboardingTellUsAboutYourself => 'Cuéntanos sobre ti';

  @override
  String get onboardingYoureAllSet => 'Ya estás listo';

  @override
  String get searchTranscriptOrSummary => 'Buscar en transcripción o resumen';

  @override
  String get appNotAvailable => '¡Vaya! Parece que la aplicación que buscas no está disponible.';

  @override
  String get failedToConnectTodoist => 'Error al conectar con Todoist';

  @override
  String get failedToConnectAsana => 'Error al conectar con Asana';

  @override
  String get failedToConnectGoogleTasks => 'Error al conectar con Google Tasks';

  @override
  String get failedToConnectClickUp => 'Error al conectar con ClickUp';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'Error al conectar con $serviceName: $error';
  }

  @override
  String get successfullyConnectedTodoist => '¡Conectado correctamente a Todoist!';

  @override
  String get failedToConnectTodoistRetry => 'Error al conectar con Todoist. Por favor, inténtalo de nuevo.';

  @override
  String get successfullyConnectedAsana => '¡Conectado correctamente a Asana!';

  @override
  String get failedToConnectAsanaRetry => 'Error al conectar con Asana. Por favor, inténtalo de nuevo.';

  @override
  String get successfullyConnectedGoogleTasks => '¡Conectado correctamente a Google Tasks!';

  @override
  String get failedToConnectGoogleTasksRetry => 'Error al conectar con Google Tasks. Por favor, inténtalo de nuevo.';

  @override
  String get successfullyConnectedClickUp => '¡Conectado correctamente a ClickUp!';

  @override
  String get failedToConnectClickUpRetry => 'Error al conectar con ClickUp. Por favor, inténtalo de nuevo.';

  @override
  String get successfullyConnectedNotion => '¡Conectado correctamente a Notion!';

  @override
  String get failedToRefreshNotionStatus => 'Error al actualizar el estado de conexión de Notion.';

  @override
  String get successfullyConnectedGoogle => '¡Conectado correctamente a Google!';

  @override
  String get failedToRefreshGoogleStatus => 'Error al actualizar el estado de conexión de Google.';

  @override
  String get successfullyConnectedWhoop => '¡Conectado correctamente a Whoop!';

  @override
  String get failedToRefreshWhoopStatus => 'Error al actualizar el estado de conexión de Whoop.';

  @override
  String get successfullyConnectedGitHub => '¡Conectado correctamente a GitHub!';

  @override
  String get failedToRefreshGitHubStatus => 'Error al actualizar el estado de conexión de GitHub.';

  @override
  String get authFailedToSignInWithGoogle => 'Error al iniciar sesión con Google, por favor inténtalo de nuevo.';

  @override
  String get authenticationFailed => 'La autenticación falló. Por favor, inténtalo de nuevo.';

  @override
  String get authFailedToSignInWithApple => 'Error al iniciar sesión con Apple, por favor inténtalo de nuevo.';

  @override
  String get authAppleSignInFailedUseGoogle =>
      'No se pudo iniciar sesión con Apple. Inténtalo de nuevo o continúa con Google.';

  @override
  String get authFailedToRetrieveToken => 'Error al recuperar el token de Firebase, por favor inténtalo de nuevo.';

  @override
  String get authUnexpectedErrorFirebase =>
      'Error inesperado al iniciar sesión, error de Firebase, por favor inténtalo de nuevo.';

  @override
  String get authUnexpectedError => 'Error inesperado al iniciar sesión, por favor inténtalo de nuevo';

  @override
  String get accountSignInMethods => 'Métodos de inicio de sesión';

  @override
  String get accountAddSignInMethod => 'Añadir método de inicio de sesión';

  @override
  String get accountAddSignInMethodDetails =>
      'Añade un método para iniciar sesión en esta cuenta de Omi. Tu plan, tus grabaciones y tus integraciones se conservan en esta cuenta.';

  @override
  String get accountSignInConflictTitle => 'Este método de inicio de sesión está vinculado a otra cuenta';

  @override
  String get accountSignInConflictDetails =>
      'Sigues con la sesión iniciada en esta cuenta. Cada cuenta de Omi conserva su plan, sus grabaciones y sus integraciones.';

  @override
  String get accountSignInMethodAdded => 'Método de inicio de sesión añadido';

  @override
  String get authFailedToLinkGoogle => 'Error al vincular con Google, por favor inténtalo de nuevo.';

  @override
  String get authFailedToLinkApple => 'Error al vincular con Apple, por favor inténtalo de nuevo.';

  @override
  String get onboardingBluetoothRequired => 'Se requiere permiso de Bluetooth para conectarse a su dispositivo.';

  @override
  String get onboardingBluetoothDeniedSystemPrefs =>
      'Permiso de Bluetooth denegado. Por favor, conceda el permiso en Preferencias del Sistema.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Estado del permiso de Bluetooth: $status. Por favor, compruebe Preferencias del Sistema.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Error al comprobar el permiso de Bluetooth: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'Permiso de notificaciones denegado. Por favor, conceda el permiso en Preferencias del Sistema.';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'Permiso de notificaciones denegado. Por favor, conceda el permiso en Preferencias del Sistema > Notificaciones.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'Estado del permiso de notificaciones: $status. Por favor, compruebe Preferencias del Sistema.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'Error al comprobar el permiso de notificaciones: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'Por favor, conceda permiso de ubicación en Ajustes > Privacidad y Seguridad > Servicios de ubicación';

  @override
  String get onboardingMicrophoneRequired => 'Se requiere permiso de micrófono para grabar.';

  @override
  String get onboardingMicrophoneDenied =>
      'Permiso de micrófono denegado. Por favor, conceda el permiso en Preferencias del Sistema > Privacidad y Seguridad > Micrófono.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'Estado del permiso de micrófono: $status. Por favor, compruebe Preferencias del Sistema.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'Error al comprobar el permiso de micrófono: $error';
  }

  @override
  String get onboardingScreenCaptureRequired =>
      'Se requiere permiso de captura de pantalla para grabar audio del sistema.';

  @override
  String get onboardingScreenCaptureDenied =>
      'Permiso de captura de pantalla denegado. Por favor, conceda el permiso en Preferencias del Sistema > Privacidad y Seguridad > Grabación de pantalla.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'Estado del permiso de captura de pantalla: $status. Por favor, compruebe Preferencias del Sistema.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'Error al comprobar el permiso de captura de pantalla: $error';
  }

  @override
  String get onboardingAccessibilityRequired =>
      'Se requiere permiso de accesibilidad para detectar reuniones del navegador.';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'Estado del permiso de accesibilidad: $status. Por favor, compruebe Preferencias del Sistema.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'Error al comprobar el permiso de accesibilidad: $error';
  }

  @override
  String get msgCameraNotAvailable => 'La captura de cámara no está disponible en esta plataforma';

  @override
  String get msgCameraPermissionDenied => 'Permiso de cámara denegado. Por favor, permita el acceso a la cámara';

  @override
  String msgCameraAccessError(String error) {
    return 'Error al acceder a la cámara: $error';
  }

  @override
  String get msgPhotoError => 'Error al tomar la foto. Por favor, inténtelo de nuevo.';

  @override
  String get msgMaxImagesLimit => 'Solo puede seleccionar hasta 4 imágenes';

  @override
  String msgFilePickerError(String error) {
    return 'Error al abrir el selector de archivos: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'Error al seleccionar imágenes: $error';
  }

  @override
  String get msgPhotosPermissionDenied =>
      'Permiso de fotos denegado. Por favor, permita el acceso a las fotos para seleccionar imágenes';

  @override
  String get msgSelectImagesGenericError => 'Error al seleccionar imágenes. Por favor, inténtelo de nuevo.';

  @override
  String get msgMaxFilesLimit => 'Solo puede seleccionar hasta 4 archivos';

  @override
  String msgSelectFilesError(String error) {
    return 'Error al seleccionar archivos: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'Error al seleccionar archivos. Por favor, inténtelo de nuevo.';

  @override
  String get msgUploadFileFailed => 'Error al subir el archivo, por favor inténtelo más tarde';

  @override
  String get msgReadingMemories => 'Leyendo tus recuerdos…';

  @override
  String get msgLearningMemories => 'Aprendiendo de tus recuerdos…';

  @override
  String get msgUploadAttachedFileFailed => 'Error al subir el archivo adjunto.';

  @override
  String captureRecordingError(String error) {
    return 'Ocurrió un error durante la grabación: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'Grabación detenida: $reason. Es posible que necesite reconectar las pantallas externas o reiniciar la grabación.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'Se requiere permiso de micrófono';

  @override
  String get captureMicrophonePermissionInSystemPreferences =>
      'Conceda permiso de micrófono en Preferencias del Sistema';

  @override
  String get captureScreenRecordingPermissionRequired => 'Se requiere permiso de grabación de pantalla';

  @override
  String get captureDisplayDetectionFailed => 'Error en la detección de pantalla. Grabación detenida.';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'URL de webhook de bytes de audio no válida';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'URL de webhook de transcripción en tiempo real no válida';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'URL de webhook de conversación creada no válida';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'URL de webhook de resumen diario no válida';

  @override
  String get devModeSettingsSaved => '¡Configuración guardada!';

  @override
  String get voiceFailedToTranscribe => 'Error al transcribir el audio';

  @override
  String get pdfTranscriptExport => 'Exportar transcripción';

  @override
  String get pdfConversationExport => 'Exportar conversación';

  @override
  String pdfTitleLabel(String title) {
    return 'Título: $title';
  }

  @override
  String get conversationNewIndicator => 'Nuevo';

  @override
  String conversationPhotosCount(int count) {
    return '$count fotos';
  }

  @override
  String get mergingStatus => 'Fusionando…';

  @override
  String timeSecsSingular(int count) {
    return '$count seg';
  }

  @override
  String timeSecsPlural(int count) {
    return '$count segs';
  }

  @override
  String timeMinSingular(int count) {
    return '$count min';
  }

  @override
  String timeMinsPlural(int count) {
    return '$count mins';
  }

  @override
  String timeMinsAndSecs(int mins, int secs) {
    return '$mins mins $secs segs';
  }

  @override
  String timeHourSingular(int count) {
    return '$count hora';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count horas';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours horas $mins mins';
  }

  @override
  String timeDaySingular(int count) {
    return '$count día';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count días';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days días $hours horas';
  }

  @override
  String timeCompactSecs(int count) {
    return '${count}s';
  }

  @override
  String timeCompactMins(int count) {
    return '${count}m';
  }

  @override
  String timeCompactMinsAndSecs(int mins, int secs) {
    return '${mins}m ${secs}s';
  }

  @override
  String timeCompactHours(int count) {
    return '${count}h';
  }

  @override
  String timeCompactHoursAndMins(int hours, int mins) {
    return '${hours}h ${mins}m';
  }

  @override
  String get moveToFolder => 'Mover a carpeta';

  @override
  String get noFoldersAvailable => 'No hay carpetas disponibles';

  @override
  String get newFolder => 'Nueva carpeta';

  @override
  String get color => 'Color';

  @override
  String get waitingForDevice => 'Esperando dispositivo…';

  @override
  String get saySomething => 'Di algo…';

  @override
  String get initialisingSystemAudio => 'Inicializando audio del sistema';

  @override
  String get stopRecording => 'Detener grabación';

  @override
  String get continueRecording => 'Continuar grabación';

  @override
  String get initialisingRecorder => 'Inicializando grabadora';

  @override
  String get pauseRecording => 'Pausar grabación';

  @override
  String get resumeRecording => 'Reanudar grabación';

  @override
  String get noDailyRecapsYet => 'Aún no hay resúmenes diarios';

  @override
  String get dailyRecapsDescription => 'Tus resúmenes diarios aparecerán aquí una vez generados';

  @override
  String largeTimeGapDetected(String gap) {
    return 'Se detectó una brecha de tiempo grande ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'Se detectaron brechas de tiempo grandes ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health no está disponible en este dispositivo';

  @override
  String get downloadAudio => 'Descargar audio';

  @override
  String get audioDownloadSuccess => 'Audio descargado correctamente';

  @override
  String get audioDownloadFailed => 'Error al descargar el audio';

  @override
  String get downloadingAudio => 'Descargando audio…';

  @override
  String get shareAudio => 'Compartir audio';

  @override
  String get preparingAudio => 'Preparando audio';

  @override
  String get gettingAudioFiles => 'Obteniendo archivos de audio…';

  @override
  String get downloadingAudioProgress => 'Descargando audio';

  @override
  String get processingAudio => 'Procesando audio';

  @override
  String get combiningAudioFiles => 'Combinando archivos de audio…';

  @override
  String get audioReady => 'Audio listo';

  @override
  String get openingShareSheet => 'Abriendo hoja de compartir…';

  @override
  String get audioShareFailed => 'Error al compartir';

  @override
  String get dailyRecaps => 'Resúmenes Diarios';

  @override
  String get removeFilter => 'Eliminar Filtro';

  @override
  String get categoryConversationAnalysis => 'Análisis de conversaciones';

  @override
  String get categoryHealth => 'Salud';

  @override
  String get categoryEducation => 'Educación';

  @override
  String get categoryCommunication => 'Comunicación';

  @override
  String get categoryEmotionalSupport => 'Apoyo emocional';

  @override
  String get categoryProductivity => 'Productividad';

  @override
  String get categoryEntertainment => 'Entretenimiento';

  @override
  String get categoryFinancial => 'Finanzas';

  @override
  String get categoryTravel => 'Viajes';

  @override
  String get categorySafety => 'Seguridad';

  @override
  String get categoryShopping => 'Compras';

  @override
  String get categorySocial => 'Social';

  @override
  String get categoryNews => 'Noticias';

  @override
  String get categoryUtilities => 'Utilidades';

  @override
  String get categoryOther => 'Otros';

  @override
  String get capabilityChat => 'Chat';

  @override
  String get capabilityConversations => 'Conversaciones';

  @override
  String get capabilityExternalIntegration => 'Integración externa';

  @override
  String get capabilityNotification => 'Notificación';

  @override
  String get triggerAudioBytes => 'Bytes de audio';

  @override
  String get triggerConversationCreation => 'Creación de conversación';

  @override
  String get triggerTranscriptProcessed => 'Transcripción procesada';

  @override
  String get actionCreateConversations => 'Crear conversaciones';

  @override
  String get actionCreateMemories => 'Crear recuerdos';

  @override
  String get actionReadConversations => 'Leer conversaciones';

  @override
  String get actionReadMemories => 'Leer recuerdos';

  @override
  String get actionReadTasks => 'Leer tareas';

  @override
  String get scopeUserName => 'Nombre de usuario';

  @override
  String get scopeUserFacts => 'Datos del usuario';

  @override
  String get scopeUserConversations => 'Conversaciones del usuario';

  @override
  String get scopeUserChat => 'Chat del usuario';

  @override
  String get capabilitySummary => 'Resumen';

  @override
  String get capabilityFeatured => 'Destacados';

  @override
  String get capabilityTasks => 'Tareas';

  @override
  String get capabilityIntegrations => 'Integraciones';

  @override
  String get categoryProductivityLifestyle => 'Productividad y estilo de vida';

  @override
  String get categorySocialEntertainment => 'Social y entretenimiento';

  @override
  String get categoryProductivityTools => 'Herramientas de productividad';

  @override
  String get categoryPersonalWellness => 'Bienestar personal';

  @override
  String get rating => 'Valoración';

  @override
  String get categories => 'Categorías';

  @override
  String get sortBy => 'Ordenar';

  @override
  String get highestRating => 'Mayor valoración';

  @override
  String get lowestRating => 'Menor valoración';

  @override
  String get resetFilters => 'Restablecer filtros';

  @override
  String get applyFilters => 'Aplicar filtros';

  @override
  String get mostInstalls => 'Más instalaciones';

  @override
  String get couldNotOpenUrl => 'No se pudo abrir la URL. Por favor, inténtalo de nuevo.';

  @override
  String get newTask => 'Nueva tarea';

  @override
  String get viewAll => 'Ver todo';

  @override
  String get expand => 'Expandir';

  @override
  String get addTask => 'Añadir tarea';

  @override
  String get addMcpServer => 'Añadir servidor MCP';

  @override
  String get connectExternalAiTools => 'Conectar herramientas de IA externas';

  @override
  String get mcpServerUrl => 'MCP Server URL';

  @override
  String mcpServerConnected(int count) {
    return '$count herramientas conectadas correctamente';
  }

  @override
  String get mcpSignInNeeded => 'Esta conexión necesita un nuevo inicio de sesión.';

  @override
  String get mcpConnectionFailed => 'Error al conectar con el servidor MCP';

  @override
  String get authorizingMcpServer => 'Autorizando…';

  @override
  String get whereDidYouHearAboutOmi => '¿Cómo nos encontraste?';

  @override
  String get tiktok => 'TikTok';

  @override
  String get youtube => 'YouTube';

  @override
  String get instagram => 'Instagram';

  @override
  String get xTwitter => 'X (Twitter)';

  @override
  String get reddit => 'Reddit';

  @override
  String get friendWordOfMouth => 'Amigo';

  @override
  String get otherSource => 'Otro';

  @override
  String get pleaseSpecify => 'Por favor, especifica';

  @override
  String get event => 'Evento';

  @override
  String get coworker => 'Compañero de trabajo';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google Search';

  @override
  String get audioPlaybackUnavailable => 'El archivo de audio no está disponible para reproducción';

  @override
  String get audioPlaybackFailed => 'No se puede reproducir el audio. El archivo puede estar dañado o no existir.';

  @override
  String get connectionGuide => 'Guía de conexión';

  @override
  String get iveDoneThis => 'Ya lo hice';

  @override
  String get pairNewDevice => 'Emparejar nuevo dispositivo';

  @override
  String get dontSeeYourDevice => '¿No ves tu dispositivo?';

  @override
  String get reportAnIssue => 'Reportar un problema';

  @override
  String get pairingTitleOmi => 'Enciende Omi';

  @override
  String get pairingDescOmi =>
      'Mantén pulsado el botón hasta que Omi vibre. Una luz roja significa que está encendido y listo para emparejarse.';

  @override
  String get pairingTitleOmiDevkit => 'Pon Omi DevKit en modo de emparejamiento';

  @override
  String get pairingDescOmiDevkit =>
      'Presiona el botón una vez para encender. El LED parpadeará en púrpura en modo de emparejamiento.';

  @override
  String get pairingTitleOmiGlass => 'Enciende Omi Glass';

  @override
  String get pairingDescOmiGlass => 'Mantén presionado el botón lateral durante 3 segundos para encender.';

  @override
  String get pairingTitlePlaudNote => 'Pon Plaud Note en modo de emparejamiento';

  @override
  String get pairingDescPlaudNote =>
      'Mantén presionado el botón lateral durante 2 segundos. El LED rojo parpadeará cuando esté listo para emparejar.';

  @override
  String get pairingTitleBee => 'Pon Bee en modo de emparejamiento';

  @override
  String get pairingDescBee => 'Presiona el botón 5 veces seguidas. La luz comenzará a parpadear en azul y verde.';

  @override
  String get pairingTitleLimitless => 'Pon Limitless en modo de emparejamiento';

  @override
  String get pairingDescLimitless =>
      'Cuando cualquier luz sea visible, presiona una vez y luego mantén presionado hasta que el dispositivo muestre una luz rosa, luego suelta.';

  @override
  String get pairingTitleFriendPendant => 'Pon Friend Pendant en modo de emparejamiento';

  @override
  String get pairingDescFriendPendant =>
      'Presiona el botón del colgante para encenderlo. Entrará en modo de emparejamiento automáticamente.';

  @override
  String get pairingTitleFieldy => 'Pon Fieldy en modo de emparejamiento';

  @override
  String get pairingDescFieldy => 'Mantén presionado el dispositivo hasta que aparezca la luz para encenderlo.';

  @override
  String get pairingTitleAppleWatch => 'Conectar Apple Watch';

  @override
  String get pairingDescAppleWatch =>
      'Instala y abre la aplicación Omi en tu Apple Watch, luego toca Conectar en la aplicación.';

  @override
  String get pairingTitleNeoOne => 'Pon Neo One en modo de emparejamiento';

  @override
  String get pairingDescNeoOne =>
      'Mantén presionado el botón de encendido hasta que el LED parpadee. El dispositivo será visible.';

  @override
  String get downloadingFromDevice => 'Descargando del dispositivo';

  @override
  String get reconnectingToInternet => 'Reconectando a internet…';

  @override
  String uploadingToCloud(int current, int total) {
    return 'Subiendo $current de $total';
  }

  @override
  String get processingOnServer => 'Procesando en el servidor…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'Procesando… $current/$total segmentos';
  }

  @override
  String get processedStatus => 'Procesado';

  @override
  String get corruptedStatus => 'Corrupto';

  @override
  String nPending(int count) {
    return '$count pendientes';
  }

  @override
  String nProcessed(int count) {
    return '$count procesados';
  }

  @override
  String get synced => 'Sincronizado';

  @override
  String get noPendingRecordings => 'No hay grabaciones pendientes';

  @override
  String get noProcessedRecordings => 'Aún no hay grabaciones procesadas';

  @override
  String get pending => 'Pendiente';

  @override
  String whatsNewInVersion(String version) {
    return 'Novedades en $version';
  }

  @override
  String get addToYourTaskList => '¿Agregar a tu lista de tareas?';

  @override
  String get failedToCreateShareLink => 'Error al crear el enlace para compartir';

  @override
  String get deleteGoal => 'Eliminar objetivo';

  @override
  String get deviceUpToDate => 'Su dispositivo está actualizado';

  @override
  String get wifiConfiguration => 'Configuración WiFi';

  @override
  String get wifiConfigurationSubtitle =>
      'Ingrese sus credenciales WiFi para permitir que el dispositivo descargue el firmware.';

  @override
  String get networkNameSsid => 'Nombre de red (SSID)';

  @override
  String get enterWifiNetworkName => 'Ingrese el nombre de la red WiFi';

  @override
  String get enterWifiPassword => 'Ingrese la contraseña WiFi';

  @override
  String get appIconLabel => 'App Icon';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'Esto es lo que sé sobre ti';

  @override
  String get onboardingWhatIKnowAboutYouDescription =>
      'Este mapa se actualiza a medida que Omi aprende de tus conversaciones.';

  @override
  String get apiEnvironment => 'Entorno API';

  @override
  String get production => 'Producción';

  @override
  String get staging => 'Pruebas';

  @override
  String get switchRequiresRestart => 'El cambio requiere reiniciar la aplicación';

  @override
  String get switchApiConfirmTitle => 'Cambiar entorno API';

  @override
  String switchApiConfirmBody(String environment) {
    return '¿Cambiar a $environment? Tendrás que cerrar y volver a abrir la aplicación para que los cambios surtan efecto.';
  }

  @override
  String get switchAndRestart => 'Cambiar';

  @override
  String get stagingDisclaimer =>
      'El entorno de pruebas puede ser inestable, tener un rendimiento inconsistente y los datos pueden perderse. Solo para pruebas.';

  @override
  String get apiEnvSavedRestartRequired => 'Guardado. Cierra y vuelve a abrir la aplicación para aplicar los cambios.';

  @override
  String get shared => 'Compartido';

  @override
  String get onlyYouCanSeeConversation => 'Solo tú puedes ver esta conversación';

  @override
  String get anyoneWithLinkCanView => 'Cualquier persona con el enlace puede ver';

  @override
  String get tasksCleanTodayTitle => '¿Limpiar las tareas de hoy?';

  @override
  String get tasksCleanTodayMessage => 'Esto solo eliminará los plazos';

  @override
  String get tasksOverdue => 'Vencidas';

  @override
  String get phoneCallsWithOmi => 'Llamadas con Omi';

  @override
  String get phoneCallsSubtitle => 'Haz llamadas con transcripción en tiempo real';

  @override
  String get phoneSetupStep1Title => 'Verifica tu número de teléfono';

  @override
  String get phoneSetupStep1Subtitle => 'Te llamaremos para confirmar que es tuyo';

  @override
  String get phoneSetupStep2Title => 'Ingresa un código de verificación';

  @override
  String get phoneSetupStep2Subtitle => 'Un código corto que ingresarás en la llamada';

  @override
  String get phoneSetupStep3Title => 'Comienza a llamar a tus contactos';

  @override
  String get phoneSetupStep3Subtitle => 'Con transcripción en vivo integrada';

  @override
  String get phoneGetStarted => 'Comenzar';

  @override
  String get callRecordingConsentDisclaimer =>
      'La grabación de llamadas puede requerir consentimiento en tu jurisdicción';

  @override
  String get enterYourNumber => 'Ingresa tu número';

  @override
  String get phoneNumberCallerIdHint => 'Una vez verificado, este será tu identificador de llamada';

  @override
  String get phoneNumberHint => 'Número de teléfono';

  @override
  String get failedToStartVerification => 'No se pudo iniciar la verificación';

  @override
  String get phoneContinue => 'Continuar';

  @override
  String get verifyYourNumber => 'Verifica tu número';

  @override
  String get answerTheCallFrom => 'Contesta la llamada de';

  @override
  String get onTheCallEnterThisCode => 'En la llamada, ingresa este código';

  @override
  String get followTheVoiceInstructions => 'Sigue las instrucciones de voz';

  @override
  String get statusCalling => 'Llamando…';

  @override
  String get statusCallInProgress => 'Llamada en curso';

  @override
  String get statusVerifiedLabel => 'Verificado';

  @override
  String get statusCallMissed => 'Llamada perdida';

  @override
  String get statusTimedOut => 'Tiempo agotado';

  @override
  String get phoneTryAgain => 'Intentar de nuevo';

  @override
  String get phonePageTitle => 'Teléfono';

  @override
  String get phoneContactsTab => 'Contactos';

  @override
  String get phoneKeypadTab => 'Teclado';

  @override
  String get grantContactsAccess => 'Permite acceso a tus contactos';

  @override
  String get phoneAllow => 'Permitir';

  @override
  String get phoneSearchHint => 'Buscar';

  @override
  String get phoneNoContactsFound => 'No se encontraron contactos';

  @override
  String get phoneEnterNumber => 'Ingresa número';

  @override
  String get failedToStartCall => 'No se pudo iniciar la llamada';

  @override
  String get callStateConnecting => 'Conectando…';

  @override
  String get callStateRinging => 'Sonando…';

  @override
  String get callStateEnded => 'Llamada finalizada';

  @override
  String get callStateFailed => 'Llamada fallida';

  @override
  String get transcriptPlaceholder => 'La transcripción aparecerá aquí…';

  @override
  String get phoneUnmute => 'Activar sonido';

  @override
  String get phoneMute => 'Silenciar';

  @override
  String get phoneSpeaker => 'Altavoz';

  @override
  String get phoneEndCall => 'Finalizar';

  @override
  String get phoneCallSettingsTitle => 'Configuración de llamadas';

  @override
  String get showPhoneCallButtonTitle => 'Mostrar botón de llamada';

  @override
  String get showPhoneCallButtonDesc => 'Mostrar el botón de llamada telefónica en la pantalla de inicio';

  @override
  String get yourVerifiedNumbers => 'Tus números verificados';

  @override
  String get verifiedNumbersDescription => 'Cuando llames a alguien, verán este número en su teléfono';

  @override
  String get noVerifiedNumbers => 'Sin números verificados';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return 'Eliminar $phoneNumber?';
  }

  @override
  String get deletePhoneNumberWarning => 'Tendrás que verificar de nuevo para hacer llamadas';

  @override
  String get phoneDeleteButton => 'Eliminar';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'Verificado hace ${minutes}m';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'Verificado hace ${hours}h';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'Verificado hace ${days}d';
  }

  @override
  String verifiedOnDate(String date) {
    return 'Verificado el $date';
  }

  @override
  String get verifiedFallback => 'Verificado';

  @override
  String get callAlreadyInProgress => 'Ya hay una llamada en curso';

  @override
  String get failedToGetCallToken => 'No se pudo obtener el token. Verifica tu número primero.';

  @override
  String get failedToInitializeCallService => 'No se pudo inicializar el servicio de llamadas';

  @override
  String get speakerLabelYou => 'Tú';

  @override
  String get speakerLabelUnknown => 'Desconocido';

  @override
  String get showDailyScoreOnHomepage => 'Mostrar puntuación diaria en la página de inicio';

  @override
  String get showTasksOnHomepage => 'Mostrar tareas en la página de inicio';

  @override
  String get phoneCallsUnlimitedOnly => 'Llamadas telefónicas vía Omi';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Realiza llamadas a través de Omi y obtén transcripción en tiempo real, resúmenes automáticos y más.';

  @override
  String get phoneCallsUpsellFeature1 => 'Transcripción en tiempo real de cada llamada';

  @override
  String get phoneCallsUpsellFeature2 => 'Resúmenes automáticos de llamadas y tareas';

  @override
  String get phoneCallsUpsellFeature3 => 'Los destinatarios ven tu número real, no uno aleatorio';

  @override
  String get phoneCallsUpgradeButton => 'Actualizar a Ilimitado';

  @override
  String get phoneCallsMaybeLater => 'Quizás más tarde';

  @override
  String get deleteSynced => 'Eliminar sincronizados';

  @override
  String get deletePending => 'Eliminar pendientes';

  @override
  String get deleteAll => 'Eliminar todo';

  @override
  String nFiles(int count) {
    return '$count grabaciones';
  }

  @override
  String get manageStorage => 'Gestionar almacenamiento';

  @override
  String get phoneKeypad => 'Teclado';

  @override
  String get phoneHideKeypad => 'Ocultar teclado';

  @override
  String get fairUsePolicy => 'Uso razonable';

  @override
  String get fairUseLoadError => 'No se pudo cargar el estado de uso razonable. Por favor, inténtelo de nuevo.';

  @override
  String get fairUseStatusNormal => 'Su uso está dentro de los límites normales.';

  @override
  String get fairUseStageNormal => 'Normal';

  @override
  String get fairUseStageWarning => 'Advertencia';

  @override
  String get fairUseStageThrottle => 'Limitado';

  @override
  String get fairUseStageRestrict => 'Restringido';

  @override
  String get fairUseSpeechUsage => 'Uso del habla';

  @override
  String get fairUseToday => 'Hoy';

  @override
  String get fairUse3Day => '3 días continuos';

  @override
  String get fairUseWeekly => 'Semanal continuo';

  @override
  String get fairUseAboutTitle => 'Sobre el uso razonable';

  @override
  String get fairUseAboutBody =>
      'Omi está diseñado para conversaciones personales, reuniones e interacciones en vivo. El uso se mide por el tiempo que hablas, no por el tiempo conectado. Si tu uso supera con creces el uso personal normal, recibirás primero una advertencia. Un uso intensivo continuado puede ralentizar o limitar la transcripción.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef copiado';
  }

  @override
  String get fairUseDailyTranscription => 'Transcripción diaria';

  @override
  String fairUseBudgetUsed(String used, String limit) {
    return '${used}m / ${limit}m';
  }

  @override
  String get fairUseBudgetExhausted => 'Límite diario de transcripción alcanzado';

  @override
  String fairUseBudgetResetsAt(String time) {
    return 'Se reinicia $time';
  }

  @override
  String get transcriptionPaused => 'Grabando, reconectando';

  @override
  String get transcriptionPausedReconnecting => 'Aún grabando — reconectando a la transcripción…';

  @override
  String fairUseBannerStatus(String status) {
    return 'Uso justo: $status';
  }

  @override
  String get improveConnectionTitle => 'Mejorar conexión';

  @override
  String get improveConnectionContent =>
      'Hemos mejorado cómo Omi se mantiene conectado a tu dispositivo. Para activarlo, ve a la página de Información del dispositivo, toca \"Desconectar dispositivo\" y vuelve a vincular tu dispositivo.';

  @override
  String get improveConnectionAction => 'Entendido';

  @override
  String clockSkewWarning(int minutes) {
    return 'El reloj de tu dispositivo está desfasado ~$minutes min. Revisa la configuración de fecha y hora.';
  }

  @override
  String get omisStorage => 'Almacenamiento de Omi';

  @override
  String get phoneStorage => 'Almacenamiento del teléfono';

  @override
  String get cloudStorage => 'Almacenamiento en la nube';

  @override
  String get howSyncingWorks => 'Cómo funciona la sincronización';

  @override
  String get noSyncedRecordings => 'Aún no hay grabaciones sincronizadas';

  @override
  String get recordingsSyncAutomatically => 'Las grabaciones se sincronizan automáticamente — no se requiere acción.';

  @override
  String get filesDownloadedUploadedNextTime => 'Los archivos ya descargados se subirán la próxima vez.';

  @override
  String nConversationsCreated(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count conversaciones creadas',
      one: '1 conversación creada',
    );
    return '$_temp0';
  }

  @override
  String get tapToView => 'Toca para ver';

  @override
  String get syncFailed => 'Error de sincronización';

  @override
  String get keepSyncing => 'Seguir sincronizando';

  @override
  String get cancelSyncQuestion => '¿Cancelar sincronización?';

  @override
  String get phoneStorageDesc =>
      'Cuando Omi se reconecta, las grabaciones se transfieren automáticamente a tu teléfono antes de subirlas.';

  @override
  String get cloudStorageDesc =>
      'Una vez subidas, tus grabaciones se procesan y transcriben. Las conversaciones estarán disponibles en un minuto.';

  @override
  String get tipKeepPhoneNearby => 'Mantén tu teléfono cerca para una sincronización más rápida';

  @override
  String get tipStableInternet => 'Internet estable acelera las subidas a la nube';

  @override
  String get tipAutoSync => 'Las grabaciones se sincronizan automáticamente';

  @override
  String get storageSection => 'Almacenamiento';

  @override
  String get permissions => 'Permisos';

  @override
  String get permissionEnabled => 'Activado';

  @override
  String get permissionEnable => 'Activar';

  @override
  String get permissionsPageDescription =>
      'Omi usa estos permisos para conectarse a tu dispositivo, grabar audio, seguir funcionando en segundo plano, enviar recordatorios y registrar dónde ocurrieron las conversaciones.';

  @override
  String get permissionsRequiredDescription =>
      'Omi necesita algunos permisos para funcionar correctamente. Por favor, concédelos para continuar.';

  @override
  String get permissionsSetupTitle => 'Obtén la mejor experiencia';

  @override
  String get permissionsChangeAnytime => 'Puedes cambiar esto en cualquier momento en Ajustes > Permisos';

  @override
  String get location => 'Ubicación';

  @override
  String get microphone => 'Micrófono';

  @override
  String get whyAreYouCanceling => '¿Por qué cancelas?';

  @override
  String get cancelReasonSubtitle => '¿Puedes decirnos por qué te vas?';

  @override
  String get cancelReasonTooExpensive => 'Demasiado caro';

  @override
  String get cancelReasonNotUsing => 'No lo uso lo suficiente';

  @override
  String get cancelReasonMissingFeatures => 'Funciones faltantes';

  @override
  String get cancelReasonAudioQuality => 'Calidad de audio/transcripción';

  @override
  String get cancelReasonBatteryDrain => 'Preocupaciones por el consumo de batería';

  @override
  String get cancelReasonFoundAlternative => 'Encontré una alternativa';

  @override
  String get cancelReasonOther => 'Otro';

  @override
  String get tellUsMore => 'Cuéntanos más (opcional)';

  @override
  String get cancelReasonDetailHint => 'Agradecemos cualquier comentario…';

  @override
  String get justAMoment => 'Un momento, por favor';

  @override
  String get cancelConsequencesSubtitle =>
      'Recomendamos encarecidamente explorar tus otras opciones en lugar de cancelar.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'Tu plan permanecerá activo hasta el $date. Después, serás trasladado a la versión gratuita con funciones limitadas.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'Tu prueba gratuita dura hasta el $date. No pagas nada antes de esa fecha.';
  }

  @override
  String get keepMyTrial => 'Mantener mi prueba';

  @override
  String get ifYouCancel => 'Si cancelas:';

  @override
  String get cancelConsequenceNoAccess =>
      'La transcripción en la nube se limita a las horas mensuales del plan gratuito.';

  @override
  String get cancelConsequenceBattery =>
      'Después de tus horas gratuitas en la nube, puedes transcribir en un teléfono compatible.';

  @override
  String get cancelConsequenceSpeakers => 'No puede reconocer a otras personas por su voz.';

  @override
  String get confirmAndCancel => 'Confirmar y cancelar';

  @override
  String get cancelConsequencePhoneCalls => 'Sin transcripción de llamadas en tiempo real';

  @override
  String get feedbackTitleTooExpensive => '¿Qué precio funcionaría para ti?';

  @override
  String get feedbackTitleMissingFeatures => '¿Qué funciones echas de menos?';

  @override
  String get feedbackTitleAudioQuality => '¿Qué problemas experimentaste?';

  @override
  String get feedbackTitleBatteryDrain => 'Cuéntanos sobre los problemas de batería';

  @override
  String get feedbackTitleFoundAlternative => '¿A qué estás cambiando?';

  @override
  String get feedbackTitleNotUsing => '¿Qué te haría usar Omi más?';

  @override
  String get feedbackSubtitleTooExpensive => 'Tus comentarios nos ayudan a encontrar el equilibrio correcto.';

  @override
  String get feedbackSubtitleMissingFeatures => 'Siempre estamos construyendo — esto nos ayuda a priorizar.';

  @override
  String get feedbackSubtitleAudioQuality => 'Nos encantaría entender qué salió mal.';

  @override
  String get feedbackSubtitleBatteryDrain => 'Esto ayuda a nuestro equipo de hardware a mejorar.';

  @override
  String get feedbackSubtitleFoundAlternative => 'Nos encantaría saber qué te llamó la atención.';

  @override
  String get feedbackSubtitleNotUsing => 'Queremos hacer Omi más útil para ti.';

  @override
  String get deviceDiagnostics => 'Diagnósticos del dispositivo';

  @override
  String get signalStrength => 'Intensidad de señal';

  @override
  String get connectionUptime => 'Tiempo de actividad';

  @override
  String get reconnections => 'Reconexiones';

  @override
  String get disconnectHistory => 'Historial de desconexiones';

  @override
  String get noDisconnectsRecorded => 'No se registraron desconexiones';

  @override
  String get diagnostics => 'Diagnósticos';

  @override
  String get waitingForData => 'Esperando datos…';

  @override
  String get liveRssiOverTime => 'RSSI en tiempo real';

  @override
  String get noRssiDataYet => 'Aún no hay datos RSSI';

  @override
  String get collectingData => 'Recopilando datos…';

  @override
  String get cleanDisconnect => 'Desconexión limpia';

  @override
  String get connectionTimeout => 'Tiempo de conexión agotado';

  @override
  String get remoteDeviceTerminated => 'El dispositivo remoto terminó la conexión';

  @override
  String get pairedToAnotherPhone => 'Emparejado con otro teléfono';

  @override
  String get linkKeyMismatch => 'Clave de enlace no coincide';

  @override
  String get connectionFailed => 'Conexión fallida';

  @override
  String get appClosed => 'Aplicación cerrada';

  @override
  String get manualDisconnect => 'Desconexión manual';

  @override
  String lastNEvents(int count) {
    return 'Últimos $count eventos';
  }

  @override
  String get signal => 'Señal';

  @override
  String get battery => 'Batería';

  @override
  String get excellent => 'Excelente';

  @override
  String get good => 'Bueno';

  @override
  String get fair => 'Aceptable';

  @override
  String get weak => 'Débil';

  @override
  String gattError(String code) {
    return 'Error GATT ($code)';
  }

  @override
  String get batteryHistory => 'Batería';

  @override
  String get noBatteryDataYet => 'Aún no hay datos de batería';

  @override
  String get day => 'Día';

  @override
  String get week => 'Semana';

  @override
  String get rollbackToStableFirmware => 'Volver al firmware estable';

  @override
  String get rollbackConfirmTitle => '¿Volver al firmware?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'Esto reemplazará tu firmware actual con la última versión estable ($version). Tu dispositivo se reiniciará después de la actualización.';
  }

  @override
  String get stableFirmware => 'Firmware estable';

  @override
  String get fetchingStableFirmware => 'Obteniendo el último firmware estable…';

  @override
  String get noStableFirmwareFound => 'No se pudo encontrar una versión estable del firmware para tu dispositivo.';

  @override
  String get installStableFirmware => 'Instalar firmware estable';

  @override
  String get alreadyOnStableFirmware => 'Ya estás en la última versión estable.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration de audio guardado localmente';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'Subiendo $duration de audio para transcribir…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'Reintentando la subida… $duration de audio guardados en tu teléfono';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'Error al subir — se han guardado $duration de audio en tu teléfono. Toca para reintentar.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'Error al subir — se han guardado $duration de audio en tu teléfono.';
  }

  @override
  String get listeningTranscriptWillAppear => 'Escuchando… aquí aparecerá una transcripción.';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'Grabando sin conexión — la transcripción se pondrá al día cuando vuelvas a estar en línea.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'La transcripción no está disponible — la grabación continúa y tu audio se guarda.';

  @override
  String get captureNoAudioFromPendant => 'Sin audio del colgante';

  @override
  String get capturing => 'Capturando';

  @override
  String get capturingPhotos => 'Capturando fotos';

  @override
  String get willSyncAutomatically => 'se sincronizará automáticamente';

  @override
  String get enableLocationTitle => 'Activar ubicación';

  @override
  String get enableLocationDescription =>
      'Se necesita permiso de ubicación para encontrar dispositivos Bluetooth cercanos.';

  @override
  String get voiceRecordingFound => 'Grabación encontrada';

  @override
  String get transcriptionConnecting => 'Conectando transcripción…';

  @override
  String get transcriptionReconnecting => 'Reconectando transcripción…';

  @override
  String get transcriptionUnavailable => 'Transcripción no disponible';

  @override
  String get audioOutput => 'Salida de audio';

  @override
  String get firmwareWarningTitle => 'Importante: Lea antes de actualizar';

  @override
  String get firmwareFormatWarning =>
      'Este firmware formateará la tarjeta SD. Asegúrese de que todos los datos sin conexión estén sincronizados antes de actualizar.\n\nSi ve una luz roja parpadeante después de instalar esta versión, no se preocupe. Simplemente conecte el dispositivo a la aplicación y debería ponerse azul. La luz roja significa que el reloj del dispositivo aún no se ha sincronizado.';

  @override
  String get continueAnyway => 'Continuar';

  @override
  String get tasksClearCompleted => 'Borrar completadas';

  @override
  String get tasksSelectAll => 'Seleccionar todo';

  @override
  String tasksDeleteSelected(int count) {
    return 'Eliminar $count tarea(s)';
  }

  @override
  String get tasksMarkComplete => 'Marcado como completado';

  @override
  String get appleHealthManageNote =>
      'Omi accede a Apple Health a través del framework HealthKit de Apple. Puedes revocar el acceso en cualquier momento desde los Ajustes de iOS.';

  @override
  String get appleHealthConnectCta => 'Conectar con Apple Health';

  @override
  String get appleHealthDisconnectCta => 'Desconectar Apple Health';

  @override
  String get appleHealthConnectedBadge => 'Conectado';

  @override
  String get appleHealthFeatureChatTitle => 'Conversa sobre tu salud';

  @override
  String get appleHealthFeatureChatDesc =>
      'Pregunta a Omi sobre tus pasos, sueño, frecuencia cardíaca y entrenamientos.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'Acceso solo de lectura';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi nunca escribe en Apple Health ni modifica tus datos.';

  @override
  String get appleHealthFeatureSecureTitle => 'Sincronización segura';

  @override
  String get appleHealthFeatureSecureDesc =>
      'Tus datos de Apple Health se sincronizan de forma privada con tu cuenta de Omi.';

  @override
  String get appleHealthDeniedTitle => 'Acceso a Apple Health denegado';

  @override
  String get appleHealthDeniedBody =>
      'Omi no tiene permiso para leer tus datos de Apple Health. Actívalo en Ajustes de iOS → Privacidad y seguridad → Salud → Omi.';

  @override
  String get deleteFlowReasonTitle => '¿Por qué te vas?';

  @override
  String get deleteFlowReasonSubtitle => 'Tus comentarios nos ayudan a mejorar Omi para todos.';

  @override
  String get deleteReasonPrivacy => 'Preocupaciones de privacidad';

  @override
  String get deleteReasonNotUsing => 'No la uso lo suficiente';

  @override
  String get deleteReasonMissingFeatures => 'Faltan funciones que necesito';

  @override
  String get deleteReasonTechnicalIssues => 'Demasiados problemas técnicos';

  @override
  String get deleteReasonFoundAlternative => 'Estoy usando otra cosa';

  @override
  String get deleteReasonTakingBreak => 'Solo me tomo un descanso';

  @override
  String get deleteReasonOther => 'Otro';

  @override
  String get deletePauseInsteadTitle => '¿Pausar Omi en su lugar?';

  @override
  String get deletePauseInsteadSubtitle => 'Deja de grabar y conserva todo. Vuelve cuando quieras.';

  @override
  String get deletePauseRecordingLine => 'La grabación se detendrá. Mientras no estés, no se grabará nada nuevo.';

  @override
  String get deletePauseKeepLine => 'Tus recuerdos, conversaciones y apps se conservarán tal como están.';

  @override
  String get deletePauseReturnLine =>
      'Seguirás con la sesión iniciada. Puedes reanudar la grabación cuando quieras. Tu suscripción seguirá igual.';

  @override
  String get pauseOmiButton => 'Pausar Omi';

  @override
  String get continueDeletingButton => 'Seguir con la eliminación';

  @override
  String get deleteFlowFeedbackTitle => 'Cuéntanos más';

  @override
  String get deleteFlowFeedbackSubtitle => '¿Qué habría hecho que Omi funcionara para ti?';

  @override
  String get deleteFlowFeedbackHint => 'Opcional: tus ideas nos ayudan a crear un mejor producto.';

  @override
  String get deleteFlowConfirmTitle => '¿Eliminar tu cuenta?';

  @override
  String get deleteFlowConfirmSubtitle => 'No se puede deshacer, ni siquiera desde soporte.';

  @override
  String get deleteConsequenceSubscription => 'Cualquier suscripción activa será cancelada.';

  @override
  String get deleteConsequenceNoRecovery => 'Tu cuenta no podrá restaurarse, ni siquiera por soporte.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Tienes $count grabaciones que todavía se están procesando. Si las eliminas ahora, las perderás.',
      one: 'Tienes 1 grabación que todavía se está procesando. Si la eliminas ahora, la perderás.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Vuelve a iniciar sesión en el plazo de $days días para restaurar tu cuenta.',
      one: 'Vuelve a iniciar sesión en el plazo de 1 día para restaurar tu cuenta.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'Escribe DELETE para confirmar';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'Eliminar cuenta permanentemente';

  @override
  String get keepMyAccount => 'Conservar mi cuenta';

  @override
  String get deleteAccountFailed => 'No se pudo eliminar tu cuenta. Inténtalo de nuevo.';

  @override
  String get planUpdate => 'Actualización del plan';

  @override
  String get upgradeYourPlan => 'Mejora tu plan';

  @override
  String get youAreOnAPaidPlan => 'Estás en un plan de pago.';

  @override
  String get chatTitle => 'Chat';

  @override
  String get chatMessages => 'mensajes';

  @override
  String get unlimitedChatThisMonth => 'Mensajes de chat ilimitados este mes';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used de $limit presupuesto de cómputo usado';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used de $limit mensajes usados este mes';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit usados';
  }

  @override
  String get chatLimitReachedUpgrade => 'Límite de chat alcanzado. Actualiza para más mensajes.';

  @override
  String get chatLimitReachedTitle => 'Límite de chat alcanzado';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'Has usado $used de tu $limitDisplay en el plan $plan.';
  }

  @override
  String resetsInDays(int count) {
    return 'Se restablece en $count días';
  }

  @override
  String resetsInHours(int count) {
    return 'Se restablece en $count horas';
  }

  @override
  String get resetsSoon => 'Se restablece pronto';

  @override
  String get upgradePlan => 'Actualizar plan';

  @override
  String get billingMonthly => 'Mensual';

  @override
  String get billingYearly => 'Anual';

  @override
  String savePercent(int percent) {
    return 'Ahorra ~$percent%';
  }

  @override
  String get popular => 'Popular';

  @override
  String get currentPlan => 'Actual';

  @override
  String neoSubtitle(int count) {
    return '$count preguntas al mes';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count preguntas al mes';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'Chat: $used / $limit usado este mes';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'Chat: $used usado este mes';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'Chat: $used / $limit mensajes este mes';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'Chat: $used mensajes este mes';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'Has alcanzado tu límite mensual. Mejora tu plan para seguir chateando con Omi sin restricciones.';

  @override
  String get voiceResponseAudio => 'Leer la respuesta de Omi en voz alta';

  @override
  String get voiceResponseMode => 'Respuesta de voz';

  @override
  String get voiceResponseModeTitle => 'Cuándo leer las respuestas';

  @override
  String get voiceResponseOff => 'Desactivado';

  @override
  String get voiceResponseHeadphonesOnly => 'Solo auriculares';

  @override
  String get voiceResponseAlways => 'Siempre';

  @override
  String get agreeAndContinue => 'Acepto y continuar';

  @override
  String get startVoiceRecording => 'Iniciar grabación de voz';

  @override
  String get startCallRecording => 'Iniciar grabación de llamada';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'Modo de voz';

  @override
  String get quickActionAskOmi => 'Pregúntale cualquier cosa a Omi';

  @override
  String get record => 'Grabar';

  @override
  String get stop => 'Detener';

  @override
  String get recordWithPhoneMic => 'Grabar con el micrófono del teléfono';

  @override
  String get recordWithPhoneMicSubtitle => 'Graba y transcribe con el micrófono de este teléfono';

  @override
  String get phoneCall => 'Llamada telefónica';

  @override
  String get phoneCallSubtitle => 'Graba una llamada con transcripción en vivo';

  @override
  String get searchActionItems => 'Buscar tareas';

  @override
  String get selectActionItems => 'Seleccionar varios';

  @override
  String chooseExportDestination(int count) {
    return 'Exportar $count elemento(s) a…';
  }

  @override
  String get bulkExportInProgress => 'Exportando…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return 'Se exportaron $count a $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return 'Se exportaron $success de $total a $platform';
  }

  @override
  String get showCompletedTasks => 'Mostrar completadas';

  @override
  String get hideCompletedTasks => 'Ocultar completadas';

  @override
  String get selectAllTasksMenu => 'Seleccionar todo';

  @override
  String get connectTaskAppToExport => 'Conecta una app de tareas en Ajustes para exportar';

  @override
  String get connectAction => 'Conectar';

  @override
  String get deselectAllTasksMenu => 'Deseleccionar todo';

  @override
  String get bulkExportAlreadyExported => 'Todas las tareas seleccionadas ya están exportadas';

  @override
  String get bulkDeleteFailed => 'No se pudieron eliminar las tareas. Inténtalo de nuevo.';

  @override
  String get deleteRecap => 'Eliminar resumen';

  @override
  String get deleteRecapConfirmTitle => '¿Eliminar este resumen?';

  @override
  String get deleteRecapConfirmBody =>
      'Este resumen se eliminará de forma permanente. Las conversaciones originales de ese día no se ven afectadas.';

  @override
  String get deleteRecapAction => 'Eliminar';

  @override
  String get recapDeletedSnackbar => 'Resumen eliminado';

  @override
  String get recapDeleteFailed => 'No se pudo eliminar el resumen. Inténtalo de nuevo más tarde.';

  @override
  String get syncStatusBackedUp => 'Copia de seguridad hecha';

  @override
  String get syncStatusBackingUp => 'Sincronizando…';

  @override
  String get syncStatusWaiting => 'Esperando para sincronizar';

  @override
  String get syncStatusAutoUploadOff => 'Subida automática desactivada';

  @override
  String get autoUploadOffCustomStt =>
      'La subida automática está desactivada porque usas tu propio proveedor de transcripción. «Sinc» envía estas grabaciones a Omi.';

  @override
  String get autoUploadOffAutoSync =>
      'La subida automática está desactivada porque «Sincronización automática» está desactivada. «Sinc» envía estas grabaciones a Omi.';

  @override
  String get syncStatusRetrying => 'No se pudo procesar — reintentando';

  @override
  String get syncStatusFailed => 'Error al subir';

  @override
  String get syncStatusFileUnavailable => 'Archivo no disponible';

  @override
  String get noRecordingsYet => 'Aún no hay grabaciones';

  @override
  String get syncInProgress => 'Sincronización en curso';

  @override
  String get syncStatusUploaded => 'Subido · procesándose en Omi';

  @override
  String get deleteWhileProcessingTitle => 'Aún procesándose';

  @override
  String get deleteWhileProcessingMessage =>
      'Esta grabación ya se subió y Omi la está procesando. Eliminarla aquí borra la copia del teléfono. Si el procesamiento falla, Omi no podrá reintentarlo desde este teléfono.';

  @override
  String get syncCardAllBackedUp => 'Todas las grabaciones sincronizadas';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count grabaciones listas para sincronizar',
      one: '1 grabación lista para sincronizar',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Procesando en Omi…';

  @override
  String get syncCardWaitingInternet => 'Esperando conexión';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count grabaciones necesitan atención',
      one: '1 grabación necesita atención',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'Las grabaciones se transfieren desde tu dispositivo a este teléfono y se almacenan localmente, y luego se suben al servidor de Omi, donde se transcriben y se convierten en conversaciones.';

  @override
  String get syncStepUpload => 'Sincronizar';

  @override
  String get syncStepUploadDesc => 'Tu grabación se envía al servidor de Omi';

  @override
  String get syncStepProcess => 'Transcribir';

  @override
  String get syncStepProcessDesc => 'Omi convierte el audio en una conversación';

  @override
  String get syncStepBackedUp => 'Conversación lista';

  @override
  String get syncStepBackedUpDesc => 'La encontrarás en Conversaciones';

  @override
  String get syncFailureFootnote =>
      'Si el procesamiento falla, la grabación se reintenta automáticamente en la próxima sincronización.';

  @override
  String get syncStatusConversationCreated => 'Conversación creada';

  @override
  String get syncCardUploadingTitle => 'Subiendo a Omi';

  @override
  String get syncCardDownloadingTitle => 'Descargando desde tu dispositivo';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'En tu dispositivo';

  @override
  String get syncStatusDownloadingFromDevice => 'Descargando desde tu dispositivo';

  @override
  String get noSyncedRecordingsYet => 'Aún no hay grabaciones sincronizadas';

  @override
  String get morePaymentMethodsComingSoon => 'Próximamente más métodos de pago';

  @override
  String get syncProcessingBackgroundHint => 'Esto continúa en segundo plano — puedes salir de esta pantalla.';

  @override
  String get syncCardRateLimited => 'Se alcanzó el límite de uso — la sincronización se reanudará automáticamente';

  @override
  String get syncCardThrottlePaused => 'La sincronización se ha pausado brevemente — se reanudará automáticamente';

  @override
  String get syncCardBackendBusy => 'Subidas en pausa por ahora';

  @override
  String get syncCardPausedOnPhone => 'Tu audio está guardado en este teléfono.';

  @override
  String get unableToDetermineFirmwareVersion => 'No se puede determinar la versión actual del firmware';

  @override
  String get applyCodeToCurrentPlan => 'Aplicar al plan actual';

  @override
  String get monthlyProCodeOnly => 'Este código es para el plan mensual de Omi Pro.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'Código aplicado a tu plan actual.',
        'refused': 'No se puede aplicar este código. Comprueba el código y el plan requerido.',
        'conflict': 'El código ya se ha usado o tu plan ya tiene un descuento.',
        'rateLimited': 'Demasiados intentos. Espera y vuelve a intentarlo más tarde.',
        'other': 'No se pudo aplicar el código. Inténtalo de nuevo.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'Código promocional';

  @override
  String get enterPromoCode => 'Ingresa el código promocional';

  @override
  String get invalidPromotionCode => 'Código promocional no válido.';

  @override
  String get backgroundModeTitle => 'Modo en segundo plano';

  @override
  String get backgroundModeDescription => 'Mantén tu Omi grabando incluso cuando la app está completamente cerrada.';

  @override
  String get backgroundModeUnavailable =>
      'El modo en segundo plano no está disponible porque no hay ningún dispositivo compatible conectado. Conecta un dispositivo Omi, OpenGlass o Friend Pendant para usar esta función.';

  @override
  String get regenerateRecap => 'Regenerar resumen';

  @override
  String get recapRegeneratedSnackbar => 'Resumen regenerado';

  @override
  String get recapRegenerateFailed => 'No se pudo regenerar el resumen. Inténtalo de nuevo más tarde.';

  @override
  String get recapRegenerateCooldown => 'Espera unos segundos antes de regenerar de nuevo.';

  @override
  String get recapRegenerateNoConversations => 'No hay conversaciones para resumir en este día.';

  @override
  String get syncCustomSttWarningTitle => 'La sincronización usa la transcripción de Omi';

  @override
  String get syncCustomSttWarningMessage =>
      'Usas tu propio proveedor de transcripción. Sincronizar estas grabaciones las transcribe en los servidores de Omi y cuentan para el límite de transcripción de tu plan.';

  @override
  String get transcribeLaterTitle => 'Transcribir después';

  @override
  String get transcribeLaterDescription =>
      'Graba ahora y transcribe cuando quieras. Hasta entonces, el audio se queda en tu teléfono.';

  @override
  String get transcribeLaterNote =>
      'Funciona con el micrófono del teléfono y con dispositivos Omi y Limitless. El audio permanece en tu teléfono hasta que decidas subirlo.';

  @override
  String get transcribeLaterStorageFull =>
      'Tu teléfono tiene poco espacio, así que la grabación está en pausa. Libera espacio o sube tus grabaciones y se reanudará automáticamente.';

  @override
  String get recordingMode => 'Modo de grabación';

  @override
  String get captureModeLater => 'Después';

  @override
  String get captureModeLiveDescription => 'Transcribe en tiempo real mientras hablas.';

  @override
  String get captureModeLaterDescription => 'Guarda el audio ahora y transcríbelo cuando quieras.';

  @override
  String get unmute => 'Reactivar audio';

  @override
  String get newRecording => 'Nueva grabación';

  @override
  String get transcribeLaterPaused => 'En pausa: no se está grabando audio';

  @override
  String get memoryThisDevice => 'Este dispositivo';

  @override
  String get memoryThisIphone => 'Este iPhone';

  @override
  String get memoryThisPhone => 'Este teléfono';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Cómo usar tu Omi';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Hazle una pregunta a Omi';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'Pulsa el botón una vez, haz tu pregunta y vuelve a pulsarlo al terminar';

  @override
  String get deviceOnboardingProcessingQuestion => 'Pensando…';

  @override
  String get deviceOnboardingListening => 'Escuchando…';

  @override
  String get deviceOnboardingTurnOffTitle => 'Apagar';

  @override
  String get deviceOnboardingTurnOnTitle => 'Encender';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'Mantén pulsado el botón 3 segundos';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'Pulsa el botón para volver a encenderlo';

  @override
  String get deviceOnboardingHoldButtonHint => 'Mantén pulsado el botón con firmeza hasta que la luz se apague';

  @override
  String get deviceOnboardingStatusConnected => 'Conectado';

  @override
  String get deviceOnboardingStatusConnectedDone => '¡Conectado!';

  @override
  String get deviceOnboardingStatusDisconnected => 'Desconectado';

  @override
  String get deviceOnboardingStatusTurningOff => 'Apagando…';

  @override
  String get deviceRecordingAfterSetup => 'Tras la configuración, pulsa dos veces el botón de Omi para grabar.';

  @override
  String get deviceRecordingAutomatic => 'Siempre activo';

  @override
  String get deviceRecordingAutomaticHint => 'Omi graba automáticamente.';

  @override
  String get deviceRecordingChoiceFailed =>
      'No pudimos confirmar si Omi está grabando. Comprueba tu conexión e inténtalo de nuevo.';

  @override
  String get deviceRecordingChoiceTitle => '¿Cuándo debe grabar Omi?';

  @override
  String get deviceRecordingOnDemand => 'Cuando quieras';

  @override
  String get deviceRecordingOnDemandHint =>
      'Con el teléfono conectado, pulsa dos veces el botón de Omi para iniciar o pausar la grabación.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'Personaliza el doble toque';

  @override
  String get deviceOnboardingEndConversation => 'Finalizar conversación';

  @override
  String get deviceOnboardingEndConversationDesc => 'Guarda esta conversación e inicia una nueva';

  @override
  String get deviceOnboardingMuteUnmute => 'Silenciar / Reactivar';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'Activa o desactiva el micrófono';

  @override
  String get deviceOnboardingStarConversation => 'Destacar conversación en curso';

  @override
  String get deviceOnboardingStarConversationDesc => 'Marca la conversación como importante';

  @override
  String get deviceOnboardingSingleTapHint => 'Eso fue un solo toque, ¡intenta tocar dos veces rápido!';

  @override
  String get deviceOnboardingTryDoubleTap => '¡Pruébalo ahora! Toca dos veces tu Omi';

  @override
  String get deviceOnboardingContinue => 'Continuar';

  @override
  String get deviceOnboardingFinish => 'Finalizar';

  @override
  String get deviceOnboardingIntroTitle => 'Conoce tu Omi';

  @override
  String get deviceOnboardingIntroSubtitle => 'Un recorrido práctico y rápido.';

  @override
  String get deviceOnboardingIntroDuration => 'Unos 2 minutos';

  @override
  String quoteJumpToTime(String duration) {
    return 'Ir a $duration';
  }

  @override
  String get quoteShowSources => 'Mostrar fuentes';

  @override
  String get jumpToLatestMessage => 'Ir al mensaje más reciente';

  @override
  String get latest => 'Más reciente';

  @override
  String get flashFirmware => 'Flashear firmware';

  @override
  String get pendantRecordingTitle => 'Grabando en el colgante';

  @override
  String get pendantRecordingNote =>
      'Tu colgante graba por sí solo. Las grabaciones se sincronizan con tu teléfono mientras la app está abierta.';

  @override
  String get pendantSyncingRecordings => 'Sincronizando grabaciones desde tu colgante…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes min almacenados';
  }

  @override
  String get pendantStorageAlmostFull =>
      'El almacenamiento del colgante está casi lleno: mantén la app abierta para sincronizar.';

  @override
  String get connectRayBanMeta => 'Conectar Ray-Ban Meta';

  @override
  String get raybanMetaSetupDescription =>
      'Usa tus gafas Ray-Ban Meta como tu dispositivo de captura de Omi para conversaciones y contexto visual. Omi abrirá la app Meta AI para vincular tus gafas.';

  @override
  String get raybanMetaOpenMetaAI => 'Conectar a través de Meta AI';

  @override
  String get raybanMetaWaitingForMetaAI => 'Termina de conectar en la app Meta AI y luego vuelve aquí.';

  @override
  String get raybanMetaCheckAgain => 'Comprobar de nuevo';

  @override
  String get raybanMetaAllowCamera => 'Permitir la cámara en las gafas';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi usa la cámara de tus gafas para añadir fotos a tus conversaciones. Puedes omitir esto y usar solo audio.';

  @override
  String get raybanMetaSkipForNow => 'Omitir por ahora';

  @override
  String get raybanMetaAudioOnlyTitle => 'Modo solo audio de Ray-Ban Meta';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Esta versión de Omi puede usar el micrófono de tus gafas por Bluetooth. La captura de fotos requiere la versión para desarrolladores de Meta de Omi.';

  @override
  String get raybanMetaMusicPauseNote => 'La música de tu teléfono se pausa mientras se usa el micrófono de las gafas.';

  @override
  String get raybanMetaContinue => 'Continuar';

  @override
  String get raybanMetaCapturePhoto => 'Capturar foto';

  @override
  String get raybanMetaPhotoRequested => 'Foto solicitada: aparecerá en tu conversación.';

  @override
  String get raybanMetaMicrophoneReady => 'Micrófono listo';

  @override
  String get raybanMetaImageCaptureReady => 'Captura de imagen lista';

  @override
  String get raybanMetaImageCaptureUnavailable => 'No disponible en modo solo audio';

  @override
  String get raybanMetaCamera => 'Cámara';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Error al conectar con Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'Almacenamiento del dispositivo';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent% lleno';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$used de $total usado';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free libre';
  }

  @override
  String get deviceStorageNearlyFull => 'El dispositivo está casi lleno: sincroniza para liberar espacio.';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'Sin conexión: se está grabando localmente. Se transcribirá cuando vuelvas a estar en línea.';

  @override
  String get dataEncryptedBanner =>
      'Tus datos están protegidos de forma predeterminada con un cifrado fuerte, y tú controlas cómo se almacenan y se usan.';

  @override
  String get sttModelAccuracy => 'Precisión';

  @override
  String get whisperModelSizeBase => 'Base';

  @override
  String get cloudTranscription => 'Transcripción en la nube';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'Eliminar modelo';

  @override
  String get deleteOnDeviceModelConfirm => '¿Eliminar este modelo?';

  @override
  String get onDeviceModelDownloaded => 'Descargado';

  @override
  String get sttModelFaster => 'Más rápido';

  @override
  String get sttFilterAuto => 'Automático';

  @override
  String get sttModelHigher => 'Mayor';

  @override
  String get whisperModelSizeLarge => 'Grande';

  @override
  String get sttModelLower => 'Menor';

  @override
  String get whisperModelSizeMedium => 'Mediano';

  @override
  String get onDeviceModelDeleted => 'Modelo eliminado';

  @override
  String get onDeviceModelDownloadFailed => 'Error al descargar el modelo';

  @override
  String get onDeviceModelDownloadFailedDesc => 'No se pudo descargar el modelo Whisper. Inténtalo de nuevo.';

  @override
  String get onDeviceModelDownloadSuccess => 'Modelo descargado';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'El modelo Whisper se descargó correctamente';

  @override
  String get onDeviceModelSize => 'Tamaño del modelo';

  @override
  String get sttNone => 'Ninguno';

  @override
  String get onDeviceTranscription => 'Transcripción en el dispositivo';

  @override
  String get onDeviceTranscriptionDesc => 'La transcripción se procesa localmente en tu dispositivo';

  @override
  String get sttModelSlower => 'Más lento';

  @override
  String get whisperModelSizeSmall => 'Pequeño';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'Proveedor de voz a texto';

  @override
  String get speechToTextProviderDesc => 'Selecciona el servicio usado para la transcripción';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'Velocidad';

  @override
  String get whisperModelSizeTiny => 'Diminuto';

  @override
  String get transcriptionLanguage => 'Idioma de transcripción';

  @override
  String get transcriptionLanguageDesc => 'Selecciona el idioma para la transcripción de voz';

  @override
  String get whisperModel => 'Modelo Whisper';

  @override
  String get whisperModelDesc => 'Selecciona el modelo para la transcripción en el dispositivo';

  @override
  String get downgradeToFreemiumTitle => '¿Bajar al plan gratuito?';

  @override
  String get downgradeLimitationsHeading => 'Tendrás estas limitaciones:';

  @override
  String get downgradeLimitBattery => '7 veces más consumo de batería';

  @override
  String get downgradeLimitQuality => '30 % menos de calidad de transcripción';

  @override
  String get downgradeLimitDelay => 'Retraso de 5 a 7 segundos';

  @override
  String get downgradeLimitSpeakers => 'No se pueden identificar los hablantes';

  @override
  String get downgradeAnyway => 'Bajar de plan igualmente';

  @override
  String get googleCalendarNotConnected => 'Google Calendar no conectado';

  @override
  String get googleCalendarConnectPrompt =>
      'Conecta tu Google Calendar para vincular conversaciones con eventos del calendario.';

  @override
  String linkedToEvent(String title) {
    return 'Vinculado a «$title»';
  }

  @override
  String get failedToLinkCalendarEvent => 'No se pudo vincular el evento del calendario';

  @override
  String get thanksForYourFeedback => '¡Gracias por tus comentarios!';

  @override
  String get copyMessage => 'Copiar mensaje';

  @override
  String get searchSettings => 'Buscar en configuración';

  @override
  String get errorLoadingAudio => 'Error al cargar el audio';

  @override
  String get rayBanMetaMicPickerTitle => 'Elige el micrófono de tus Ray-Ban Meta';

  @override
  String get rayBanMetaMicPickerDescription =>
      'Selecciona el micrófono Bluetooth de tus gafas. La música se pausa mientras Omi lo usa.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'No se encontraron micrófonos Bluetooth. Conecta las gafas en los ajustes del iPhone y vuelve a intentarlo.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'No se pudieron cargar los micrófonos Bluetooth. Comprueba que Bluetooth esté activado y vuelve a intentarlo.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'No se pudo conectar con ese micrófono. Asegúrate de que esté conectado en los ajustes del iPhone.';

  @override
  String get syncStatusTooOld => 'Demasiado antigua para sincronizar — Omi no puede aceptarla';

  @override
  String get planSheetChooseYourPlan => 'Elige el plan que mejor se adapte a ti.';

  @override
  String get availableOnMacMobileWeb => 'Disponible en Mac, móvil y web';

  @override
  String get popularBadge => 'POPULAR';

  @override
  String get worksOnDesktop => 'Funciona en escritorio';

  @override
  String get noDesktopAccess => 'No funciona en escritorio';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months meses / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count meses gratis',
      one: '1 mes gratis',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro => 'Omi es gratis, pero la versión gratuita tiene límites que afectan tu experiencia:';

  @override
  String get downgradeLimitDelayNotRealTime => 'Retraso de 5-7 segundos (no en tiempo real)';

  @override
  String get downgradeToFreemiumAction => 'Cambiar a la versión gratuita';

  @override
  String get getFreeUnlimitedAccess => 'Consigue Omi Pro gratis';

  @override
  String get shareDataForTraining => 'Compartir datos para el entrenamiento';

  @override
  String get yourRequestUnderReview => 'Tu solicitud está en revisión';

  @override
  String get accountCutoverUpdateRequiredTitle => 'Actualización requerida';

  @override
  String get accountCutoverUpdateRequiredMessage =>
      'Instala la última app de Omi para continuar después de la migración de la cuenta.';

  @override
  String get accountCutoverMigrationInProgressTitle => 'Migración en curso';

  @override
  String get accountCutoverMigrationInProgressMessage =>
      'Tu cuenta se está migrando. Las funciones del producto están en pausa hasta que termine la migración.';

  @override
  String get accountCutoverMigrationRollbackMessage =>
      'Tu cuenta está en mantenimiento tras una reversión de migración. Algunos datos más recientes pueden quedar retenidos.';

  @override
  String get accountCutoverOpenStore => 'Abrir tienda';

  @override
  String chatScopeAbout(String title) {
    return 'Sobre: $title';
  }

  @override
  String get askAboutThisConversation => 'Preguntar sobre esto';

  @override
  String get sendRawAudioToOmi => 'Enviar audio sin procesar a Omi';

  @override
  String get sendRawAudioToOmiDescription =>
      'Si desactivas esta opción, dejará de enviarse una copia del audio en directo junto con la transcripción de tu proveedor. Las preguntas de voz y otras funciones aún pueden enviar audio a Omi.';

  @override
  String get findDevice => 'Buscar';

  @override
  String get diagnosticsShareFailed => 'No se pudo compartir el diagnóstico. Inténtalo de nuevo.';

  @override
  String get appDisabledTitle => 'Esta app está desactivada y no se puede instalar.';

  @override
  String get appDisabledWebhookFailures =>
      'Su endpoint falló durante 72 horas seguidas, así que se detuvieron los envíos.';

  @override
  String get appDisabledGeneric => 'Fue desactivada por Omi.';

  @override
  String get appDisabledOwnerHint =>
      'Corrige primero el endpoint: al reactivar se vuelve a comprobar cada URL configurada.';

  @override
  String get appReEnable => 'Reactivar';

  @override
  String get appReEnableFailedTitle => 'No se pudo reactivar';

  @override
  String get appReEnableFailedBody => 'No se pudo reactivar esta app. Inténtalo de nuevo.';

  @override
  String appDisabledOn(String date) {
    return 'Desactivada el $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'Último error: $error.';
  }

  @override
  String get prerecordedTranscript => 'Pregrabado';

  @override
  String get pendantRecordingSyncBlocked =>
      'Tu Pendant sigue grabando, por lo que su audio almacenado no se puede transferir. Pulsa el botón del Pendant para detener la grabación y vuelve a sincronizar.';

  @override
  String get pendantFullSyncBlocked =>
      'El almacenamiento de tu Pendant está lleno y sigue en modo de grabación, por lo que su audio almacenado no se puede transferir. Pulsa el botón del Pendant para detener la grabación y vuelve a sincronizar.';

  @override
  String speechProfileOwnerTitle(String name) {
    return 'Perfil de voz de $name';
  }

  @override
  String get play => 'Reproducir';

  @override
  String get redo => 'Volver a grabar';

  @override
  String get answerWithYourVoice => 'Responde con tu voz:';

  @override
  String get speechProfileTopicLocation => '¿Dónde vives?';

  @override
  String get speechProfileTopicWork => '¿A qué te dedicas?';

  @override
  String get speechProfileTopicGoal => '¿Cuál es tu objetivo a largo plazo?';

  @override
  String get transcriptionNoAudio => 'La transcripción no recibe audio';

  @override
  String get tapPlusToStartRecording => 'Toca el botón de grabar para empezar a grabar';

  @override
  String get chatBlockTask => 'Tarea';

  @override
  String get chatBlockGoal => 'Objetivo';

  @override
  String get chatBlockConversation => 'Conversación';

  @override
  String get chatBlockMemory => 'Recuerdo';

  @override
  String get chatBlockPerson => 'Persona';

  @override
  String get chatBlockUndone => 'Deshecho';

  @override
  String get chatBlockUndoFailed => 'No se pudo deshacer este cambio';

  @override
  String get chatBlockQuestion => 'Pregunta';

  @override
  String get chatBlockOpenInGoals => 'Abrir en Objetivos';

  @override
  String get chatBlockOpenConversation => 'Abrir conversación';

  @override
  String get chatBlockOpenInMemories => 'Abrir en Recuerdos';

  @override
  String get chatBlockUnavailable => 'Ya no está disponible';

  @override
  String get chatBlockRecommendedNextSteps => 'Próximos pasos recomendados';

  @override
  String get couldNotLoadMemories => 'No se pudieron cargar los recuerdos';

  @override
  String get couldNotLoadKnowledgeGraph => 'No se pudo cargar el grafo de conocimiento';

  @override
  String get speechToTextUnavailableDesc =>
      'La transcripción de voz no está disponible en este momento. Comprueba tu conexión a Internet y los ajustes de reconocimiento de voz de tu dispositivo e inténtalo de nuevo.';

  @override
  String get speechProfileEnrollmentPrompt =>
      'Para que Omi sepa cuál es tu voz — habla de cualquier cosa durante unos 5 segundos.';

  @override
  String get home => 'Inicio';

  @override
  String get failedToUpdateBaselineStatus => 'No se pudo actualizar este recuerdo. Inténtalo de nuevo.';

  @override
  String get unstarConversation => 'Quitar estrella de la conversación';

  @override
  String get moreOptions => 'Más opciones';

  @override
  String get filterByDate => 'Filtrar por fecha';

  @override
  String get memoryGraph => 'Gráfico de recuerdos';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'Voz lista para el reconocimiento',
        'saved_sample_awaiting_embedding': 'Muestra guardada; falta procesar la voz',
        'not_learned': 'Voz no aprendida',
        'other': 'Estado de voz desconocido',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'Etiquetar también el habla posterior de este hablante';

  @override
  String get updateSummaryWithNewNames => 'Actualizar el resumen con los nombres nuevos';

  @override
  String get syncStatusUnsupportedAudio => 'No se pudo leer el audio — no se puede sincronizar';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': '¿Qué puedes hacer por mí?',
        'goal': 'Ayúdame a fijar una meta',
        'activity': 'Resume mi actividad reciente',
        'improve': '¿Cómo puedo mejorar?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'La próxima semana';

  @override
  String get clearSearch => 'Borrar búsqueda';

  @override
  String get filterBySpeaker => 'Filtrar por hablante';

  @override
  String get notNow => 'Ahora no';

  @override
  String get discard => 'Descartar';

  @override
  String get keepEditing => 'Seguir editando';

  @override
  String get discardChangesTitle => '¿Descartar cambios?';

  @override
  String get discardChangesMessage => 'Se perderán los cambios no guardados.';

  @override
  String get pause => 'Pausar';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '¿Eliminar $count conversaciones?',
      one: '¿Eliminar 1 conversación?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'También se eliminan las tareas, el audio y los recuerdos asociados. Se conservan los recuerdos que escribiste o editaste.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count conversaciones eliminadas',
      one: '1 conversación eliminada',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count conversaciones movidas',
      one: '1 conversación movida',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'No se pudieron mover las conversaciones';

  @override
  String discardedConversationTitle(String duration) {
    return 'Descartada · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'Las conversaciones que grabes aparecen aquí. Toca el botón de grabar en Inicio para grabar la primera.';

  @override
  String get conversationMap => 'Mapa de conversaciones';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count conversaciones',
      one: '1 conversación',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count tareas',
      one: '1 tarea',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => 'Atrás 10 segundos';

  @override
  String get skipForward10Seconds => 'Adelante 10 segundos';

  @override
  String get failedToShareRecap => 'No se pudo compartir el resumen';

  @override
  String get captureOfflineBuffering => 'Sin conexión, almacenando';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'Sin conexión, almacenando · $minutes min';
  }

  @override
  String get memoryDetailsTitle => 'Recuerdo';

  @override
  String get editMemoryTitle => 'Editar recuerdo';

  @override
  String get newMemoryTitle => 'Nuevo recuerdo';

  @override
  String get memoryReadOnlyHint => 'Este recuerdo se conserva como historial y no se puede editar.';

  @override
  String get openConversation => 'Abrir conversación';

  @override
  String get memoryGraphTitle => 'Gráfico de recuerdos';

  @override
  String get memoryReviewTitle => 'Lo que aprendí hoy';

  @override
  String get memoryReviewRight => 'Correcto';

  @override
  String get memoryReviewWrong => 'Incorrecto';

  @override
  String get memoryReviewFix => 'Corregir';

  @override
  String get memoryReviewConfirmed => 'Confirmado.';

  @override
  String get memoryReviewDropped => 'Eliminado de tus recuerdos.';

  @override
  String get memoryReviewUpdated => 'Actualizado.';

  @override
  String get memoryReviewSaveFailed => 'No se pudo guardar, inténtalo de nuevo';

  @override
  String get indentTask => 'Aumentar sangría';

  @override
  String get outdentTask => 'Reducir sangría';

  @override
  String get goalDeleted => 'Objetivo eliminado';

  @override
  String get sharedTasksAcceptFailed =>
      'No se pudieron aceptar estas tareas. Es posible que ya hayas aceptado este envío.';

  @override
  String get pausePlayback => 'Pausar';

  @override
  String get deleteSample => 'Eliminar muestra';

  @override
  String get deletePersonTitle => '¿Eliminar persona?';

  @override
  String get deletePersonLabel => 'Eliminar persona';

  @override
  String get noPeopleYet => 'Aún no hay personas';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '¿Eliminar $count tareas?',
      one: '¿Eliminar 1 tarea?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count tareas',
      one: '1 tarea',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Tienes $count tareas pendientes',
      one: 'Tienes 1 tarea pendiente',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Se añadieron $count tareas a tu lista',
      one: 'Se añadió 1 tarea a tu lista',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Añadir $count tareas',
      one: 'Añadir 1 tarea',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count tareas',
      one: '1 tarea',
    );
    return '$name compartió $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'Exportado a $platform';
  }

  @override
  String taskDueDate(String date) {
    return 'Vence el $date';
  }

  @override
  String get linkEvent => 'Vincular evento';

  @override
  String get noCalendarEventsNearby => 'No se encontraron eventos del calendario cerca de esta hora.';

  @override
  String get suggestedEvent => 'Sugerido';

  @override
  String get openInGoogleCalendar => 'Abrir en Google Calendar';

  @override
  String get shareWithAttendees => 'Compartir con los asistentes';

  @override
  String get unlinkCalendarEvent => 'Desvincular evento del calendario';

  @override
  String meetingNotesSubject(String title) {
    return 'Notas: $title';
  }

  @override
  String get previousResult => 'Resultado anterior';

  @override
  String get nextResult => 'Resultado siguiente';

  @override
  String get playFromHere => 'Reproducir desde aquí';

  @override
  String get shareConversationQuestion => '¿Compartir conversación?';

  @override
  String get conversationTasksEmptyMessage => 'Las tareas de esta conversación aparecerán aquí.';

  @override
  String get noPendingTasks => 'No hay tareas pendientes';

  @override
  String nCompleted(int count) {
    return '$count completadas';
  }

  @override
  String get identifySpeaker => 'Identificar hablante';

  @override
  String get couldNotLoadCheckout => 'No se pudo cargar la página de pago. Comprueba tu conexión e inténtalo de nuevo.';

  @override
  String get phoneFreeCallLimitReached =>
      'Has alcanzado el límite mensual de llamadas gratuitas. Se restablece el próximo mes.';

  @override
  String get couldNotLoadImportHistory => 'No se pudo cargar el historial de importación';

  @override
  String get phoneCallButton => 'Llamar';

  @override
  String get searchContacts => 'Buscar contactos';

  @override
  String get phoneContactsAccessTitle => 'Permitir acceso a contactos';

  @override
  String get phoneSelectCountryTitle => 'Seleccionar país';

  @override
  String get phoneNoVerifiedNumbersTitle => 'No hay números verificados';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Verifica tu número para hacer llamadas con Omi.';

  @override
  String get phoneDeleteNumberFailed => 'No se pudo eliminar este número';

  @override
  String get forgetDeviceConfirmTitle => '¿Olvidar dispositivo?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi dejará de conectarse a este dispositivo.';

  @override
  String get deviceForgottenMessage => 'Dispositivo olvidado';

  @override
  String get unpairDeviceConfirmTitle => '¿Desvincular dispositivo?';

  @override
  String get rollBack => 'Revertir';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'Diagnósticos del dispositivo Omi';

  @override
  String get diagnosticsFailBadge => 'Fallido';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'reconectado en $duration';
  }

  @override
  String timeCompactDays(int count) {
    return '${count}d';
  }

  @override
  String durationAgo(String duration) {
    return 'hace $duration';
  }

  @override
  String get sttLanguageFollowsPrimary => 'Sigue tu idioma principal';

  @override
  String get creatorPayouts => 'Pagos a creadores';

  @override
  String get sttLanguageOverride => 'Cambiar';

  @override
  String get sttUsePrimaryLanguage => 'Usar idioma principal';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'Este proveedor no admite $language, así que usa $fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'RAM detectada: $ram GB. Mínimo recomendado: 4 GB.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'Modelo detectado: $model (anterior al iPhone XS). El reconocimiento en el dispositivo puede ser más lento.';
  }

  @override
  String get copyLogs => 'Copiar registros';

  @override
  String get openProviderDocs => 'Abrir documentación';

  @override
  String get getApiKey => 'Obtener clave de API';

  @override
  String get showApiKey => 'Mostrar clave de API';

  @override
  String get hideApiKey => 'Ocultar clave de API';

  @override
  String removeVocabularyWord(String word) {
    return 'Quitar $word';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count palabras',
      one: '1 palabra',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'Quedan $remaining de $limit llamadas gratuitas este mes';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'Quedan $remaining de $limit llamadas gratuitas este mes · hasta $minutes min cada una';
  }

  @override
  String get appCreators => 'Creadores de apps';

  @override
  String get homeScreen => 'Pantalla de inicio';

  @override
  String get phoneCalls => 'Llamadas';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'Omite el audio en silencio antes de la transcripción para reducir costes.';

  @override
  String get flashCustomFirmware => 'Instalar firmware personalizado';

  @override
  String get flashCustomFirmwareDescription => 'Instala compilaciones de firmware personalizadas';

  @override
  String get selectFirmwareZip => 'Selecciona el archivo ZIP del firmware';

  @override
  String get customFirmwareWarning =>
      'Un firmware personalizado puede inutilizar tu dispositivo. Asegúrate de que es una versión válida del firmware de Omi y no lo desconectes durante la actualización.';

  @override
  String get firmwareFlashed => 'Firmware instalado';

  @override
  String get deviceWillRestart => 'Tu dispositivo se reiniciará.';

  @override
  String get exportFailedTryAgain => 'No se pudo exportar. Inténtalo de nuevo.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'Dispositivo: $deviceName';
  }

  @override
  String get keepSubscription => 'Mantener suscripción';

  @override
  String get couldNotLoadPage => 'No se pudo cargar esta página. Revisa tu conexión e inténtalo de nuevo.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'Paso $current de $total';
  }

  @override
  String get sharedTasksLinkExpired => 'No se encontraron estas tareas compartidas o el enlace ha caducado.';

  @override
  String get sharedTasksUnknownSender => 'Alguien';

  @override
  String get allow => 'Permitir';

  @override
  String get permissionAllowed => 'Permitido';

  @override
  String get permissionBlockedHint => 'Desactivado en Ajustes. Permítelo allí para usar esta función.';

  @override
  String get useDifferentAccount => 'Usar otra cuenta';

  @override
  String onboardingStepOf(int current, int total) {
    return 'Paso $current de $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Deja Omi funcionando un par de días. Tus conversaciones, recuerdos y tareas empezarán a aparecer.';

  @override
  String get cantFindDeviceHint =>
      '¿No encuentras tu dispositivo? Asegúrate de que esté encendido y cerca del teléfono, y vuelve a buscar.';

  @override
  String get scanAgain => 'Buscar de nuevo';

  @override
  String get howToPair => 'Cómo emparejar';

  @override
  String get contactSupportAction => 'Contactar con soporte';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName está desconectado. Pulsa su botón para activarlo y vuelve a intentarlo.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'Batería $level %';
  }

  @override
  String get updateOmiGlassFirmware => 'Actualizar firmware de OmiGlass';

  @override
  String get deviceConnecting => 'Conectando…';

  @override
  String get recordOptionsTip => 'Consejo: toca la flecha del botón de grabar para grabar una llamada.';

  @override
  String get firmwareUpdateFailedTitle => 'Error en la actualización';

  @override
  String get firmwareUpdateFailedMessage =>
      'La actualización no terminó. Tu dispositivo sigue con el firmware actual y es seguro usarlo. Mantenlo cargado y cerca del teléfono, y vuelve a intentarlo.';

  @override
  String get firmwareDownloadFailedMessage =>
      'No se pudo descargar la actualización y tu dispositivo no cambió. Revisa tu conexión a internet y vuelve a intentarlo.';

  @override
  String get firmwareBatteryUnavailable =>
      'El nivel de batería aún no está disponible. Espera un momento y vuelve a conectar el dispositivo si sigue así.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'La batería está al $level %. Carga el dispositivo al menos al 30 % antes de actualizar.';
  }

  @override
  String get startUpdate => 'Iniciar actualización';

  @override
  String get otaNotSupported => 'Este firmware no se puede actualizar por Wi-Fi.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'No se pudo conectar con $deviceName. Mantenlo encendido y cerca, y vuelve a intentarlo.';
  }

  @override
  String get otaUpdateUnavailable => 'Esta actualización no está disponible ahora. Inténtalo más tarde.';

  @override
  String get otaStarting => 'Iniciando la actualización…';

  @override
  String get otaStartFailed =>
      'No se pudo iniciar la actualización. Revisa el nombre y la contraseña de la Wi-Fi, y vuelve a intentarlo.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName se está reiniciando con el firmware nuevo.';
  }

  @override
  String get otaUpdateCancelled => 'Actualización cancelada';

  @override
  String get cancelUpdate => 'Cancelar actualización';

  @override
  String get otaKeepNearby => 'Durante la actualización, mantén el dispositivo encendido y cerca, y no cierres la app.';

  @override
  String get otaWifiConnecting => 'Conectando a la Wi-Fi…';

  @override
  String get otaWifiConnected => 'Conectado a la Wi-Fi';

  @override
  String get otaWifiFailed => 'No se pudo conectar a la Wi-Fi. Revisa el nombre de la red y la contraseña.';

  @override
  String get otaDownloadFailed => 'Falló la descarga del firmware. Revisa la conexión Wi-Fi y vuelve a intentarlo.';

  @override
  String get otaInstallFailed => 'Falló la instalación. Tu dispositivo sigue con el firmware actual.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName está actualizado y se reiniciará solo.';
  }

  @override
  String get showPassword => 'Mostrar contraseña';

  @override
  String get hidePassword => 'Ocultar contraseña';

  @override
  String get appNotFoundOrRemoved => 'Esta aplicación ya no está disponible';

  @override
  String get startupFailedTitle => 'Omi no pudo iniciarse';

  @override
  String get startupFailedMessage =>
      'Ocurrió un error mientras Omi se iniciaba. Comprueba tu conexión y vuelve a intentarlo.';

  @override
  String get startupFailedConfigMessage =>
      'Esta versión de Omi tiene un problema de configuración. No es un problema de tu dispositivo. Ponte en contacto con soporte e incluye los detalles a continuación.';

  @override
  String get discardRecordingTitle => '¿Descartar grabación?';

  @override
  String get discardRecordingMessage => 'Tu muestra de voz aún no se ha guardado. Si sales ahora, se descartará.';

  @override
  String get keepRecording => 'Seguir grabando';

  @override
  String get view => 'Ver';

  @override
  String appDataAccessTitle(String appName) {
    return '¿Permitir el acceso a $appName?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName recibirá tus conversaciones, recuerdos y grabaciones en el servidor de su desarrollador. Omi no se hace responsable de cómo se usan allí esos datos.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName desactivada';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count valoraciones',
      one: '1 valoración',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'Captura $index de $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'Chatear con $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return 'Ajustes de $appName';
  }

  @override
  String get appOptions => 'Opciones de la app';

  @override
  String get cancelSubscriptionKeepAccessMessage =>
      'Mantendrás el acceso hasta el final del periodo de facturación actual.';

  @override
  String get chatSendMessage => 'Enviar mensaje';

  @override
  String get chatAddAttachment => 'Añadir adjunto';

  @override
  String get removeAttachment => 'Quitar adjunto';

  @override
  String get chatRemoveSelectedText => 'Quitar el texto citado';

  @override
  String get chatOfflineHint => 'Estás sin conexión. Vuelve a conectarte para enviar mensajes.';

  @override
  String get chatReplyFailed => 'Omi no ha podido responder. Comprueba tu conexión e inténtalo de nuevo.';

  @override
  String disableAppNamed(String appName) {
    return 'Desactivar $appName';
  }

  @override
  String get whatWentWrong => '¿Qué ha fallado?';

  @override
  String get selectAReason => 'Elige un motivo';

  @override
  String get submit => 'Enviar';

  @override
  String get feedbackReasonTooVerbose => 'Demasiado extenso';

  @override
  String get feedbackReasonIncorrect => 'Incorrecto o inventado';

  @override
  String get feedbackReasonNotHelpful => 'Poco útil o irrelevante';

  @override
  String get feedbackReasonIgnoredInstructions => 'No siguió las instrucciones';

  @override
  String get additionalFeedbackOptional => 'Comentarios adicionales (opcional)';

  @override
  String get helpful => 'Útil';

  @override
  String daySummaryForDate(String date) {
    return 'Resumen del día · $date';
  }

  @override
  String get chatStarterYesterday => '¿Qué hice ayer?';

  @override
  String get chatStarterDoDifferently => '¿Qué podría hacer diferente hoy?';

  @override
  String get chatStarterTeachMe => '¿Puedes enseñarme algo nuevo?';

  @override
  String get thinking => 'Pensando';

  @override
  String get couldNotLoadWhatsNew => 'No se han podido cargar las novedades';

  @override
  String get githubRepositoryUrl => 'URL del repositorio de GitHub';

  @override
  String get githubRepositoryUrlHint => 'Enlace al repositorio del código fuente de tu app';

  @override
  String get triggerEvents => 'Eventos de activación';

  @override
  String get noAppsInCategoryYet => 'Aún no hay apps en esta categoría';

  @override
  String get scopes => 'Permisos';

  @override
  String get aiAppGeneratorBannerTitle => 'Crea una app con IA en un toque';

  @override
  String get refreshManifest => 'Actualizar manifiesto';

  @override
  String versionLabel(String version) {
    return 'Versión $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ usuarios';
  }

  @override
  String get discovery => 'Descubrimiento';

  @override
  String get chatBlockShowMore => 'Mostrar más';

  @override
  String get chatBlockShowLess => 'Mostrar menos';

  @override
  String get triggerEvent => 'Evento desencadenante';

  @override
  String get webhookUrl => 'URL del webhook';

  @override
  String get appHomeUrl => 'URL de inicio de la app';

  @override
  String get authUrl => 'URL de autenticación';

  @override
  String get setupCompletedUrl => 'URL de configuración completada';

  @override
  String get chatToolsManifestUrl => 'URL del manifiesto de herramientas de chat';

  @override
  String get invalidWebhookUrlError => 'Introduce una URL de webhook válida';

  @override
  String get githubRepositoryUrlRequired => 'La URL del repositorio de GitHub es obligatoria';

  @override
  String get removeScreenshot => 'Quitar captura de pantalla';

  @override
  String get addScreenshot => 'Añadir captura de pantalla';

  @override
  String get aiGenRegenerateIcon => 'Volver a generar el icono';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count apps',
      one: '1 app',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'Generar descripción';

  @override
  String get selectImageFileTitle => 'Selecciona un archivo de imagen';

  @override
  String get selectThumbnailImageTitle => 'Selecciona una imagen en miniatura';

  @override
  String get appIdNotFoundError => 'No se encontró el ID de la aplicación';

  @override
  String get manifestRefreshedSuccess => 'Manifiesto actualizado correctamente';

  @override
  String get manifestRefreshFailed => 'No se pudo actualizar el manifiesto';

  @override
  String get captureRecordingsSheetTitle => 'Grabaciones de esta conversación';

  @override
  String get captureRecordingSeparate => 'Separar…';

  @override
  String get captureRecordingSeparateTitle => '¿Separar esta grabación?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording aparecerá como una conversación independiente y no volverá a agruparse con este evento.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'Separar';

  @override
  String get captureRecordingSeparateFailed => 'No se pudo separar. Inténtalo de nuevo.';

  @override
  String get captureRecordingOpenFailed => 'No se pudo abrir esta grabación.';

  @override
  String get captureRecordingViewing => 'Estás viendo esta grabación';

  @override
  String captureRecordedBy(String devices) {
    return 'Grabado por $devices';
  }

  @override
  String get captureSourceDesktop => 'Ordenador';

  @override
  String get renameConversation => 'Cambiar nombre';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count grabaciones',
      one: '1 grabación',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'Colgante';

  @override
  String get conversationDeveloperTools => 'Herramientas de desarrollador en conversaciones';

  @override
  String get conversationDeveloperToolsDescription =>
      'Mostrar Copiar ID de conversación y Probar indicación en el menú de la conversación';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count otros',
      many: '$count otros',
      few: '$count otros',
      one: '1 otro',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'Grabación y transcripción';

  @override
  String get notificationsAndDisplay => 'Notificaciones y visualización';

  @override
  String get helpAndAbout => 'Ayuda e información';

  @override
  String get speakerTagPromptTitle => 'Ayuda a Omi a reconocer voces';

  @override
  String get speakerTagPromptIsThisYou => '¿Eras tú?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return '¿Es $name?';
  }

  @override
  String get speakerTagPromptWhoIsThis => '¿Quién es?';

  @override
  String get speakerTagPromptThatsMe => 'Soy yo';

  @override
  String get speakerTagPromptNotMe => 'No soy yo';

  @override
  String get speakerTagPromptSomeoneNew => 'Alguien nuevo';

  @override
  String get speakerTagPromptDontKnow => 'Alguien que no conozco';

  @override
  String get speakerTagPromptNotSure => 'No estoy seguro';

  @override
  String get speakerTagPromptPlayClip => 'Reproducir clip';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'Recordar las voces de las personas que nombres';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi guarda una breve muestra de voz para reconocerlos la próxima vez. Puedes cambiarlo cuando quieras en Ajustes.';

  @override
  String get speakerTagPromptThanks => '¡Gracias! Omi reconocerá mejor las voces.';

  @override
  String get speakerTagPromptNameHint => 'Su nombre';

  @override
  String get speakerTagPromptClipUnavailable => 'No se pudo reproducir este clip';

  @override
  String get speakerTagPromptAnswerFailed => 'No se pudo guardar. Inténtalo de nuevo.';

  @override
  String get voiceSettingsAskToTag => 'Pedirme que etiquete voces';

  @override
  String get voiceSettingsAskToTagSubtitle =>
      'De vez en cuando, Omi te pregunta quién hablaba en tus conversaciones recientes';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'Cuando nombras a alguien, Omi guarda una breve muestra de voz para reconocerlo la próxima vez';

  @override
  String get leaveBlank => 'Déjalo en blanco';

  @override
  String get mcpOAuthSetup =>
      'En claude.ai, añade un conector personalizado y pega la URL del servidor. Si Claude solicita un Client ID de OAuth avanzado, usa el valor de abajo y deja el secreto en blanco — nunca uses tu clave de API MCP como secreto de OAuth.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'Agregar a ~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'En Claude Desktop → Settings → Connectors, añade un conector personalizado y pega la URL del servidor. Si Claude solicita un Client ID de OAuth avanzado, usa el valor de abajo y deja el secreto en blanco — nunca uses tu clave de API MCP como secreto de OAuth.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'Las transcripciones no están disponibles, la grabación continúa en el dispositivo y se procesará más tarde';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'Transcripciones pendientes $pending/$total';
  }

  @override
  String get captureSourceCall => 'Llamada';

  @override
  String get captureSourcePhoneMic => 'Micrófono del teléfono';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'Reanudar';

  @override
  String get finish => 'Finalizar';

  @override
  String get pendantPausedResumesWhenYouFinish => 'Colgante en pausa · se reanuda al terminar';

  @override
  String get pendantIsListeningTitle => 'Tu colgante está escuchando';

  @override
  String get oneSourceAtATime => 'Omi graba desde una sola fuente a la vez.';

  @override
  String get recordWithPhoneInstead => 'Grabar con el teléfono en su lugar';

  @override
  String get pendantPausesUntilYouFinish => 'El colgante se pausa hasta que termines';

  @override
  String get pendantPausesDuringCall => 'El colgante se pausa durante la llamada';

  @override
  String get keepUsingPendant => 'Seguir usando el colgante';

  @override
  String get recordWith => 'Grabar con';

  @override
  String get moreWaysToRecord => 'Más formas de grabar';

  @override
  String get openCall => 'Abrir llamada';

  @override
  String get captureRecoveryBannerTitle => 'Omi no está enviando audio';

  @override
  String get phoneRecordingBlockedByPendantBatch =>
      'Detén Transcribe Later en tu colgante antes de grabar con el teléfono.';

  @override
  String get captureNotTranscribing => 'Sin transcripción';

  @override
  String get captureAudioSavedTranscribesLater => 'Audio guardado, se transcribirá después';

  @override
  String get captureBannerTryReconnect => 'Intentar reconectar';

  @override
  String get captureBannerRetrySync => 'Reintentar sincronización';

  @override
  String get captureWedgeBleExplanation =>
      'El enlace Bluetooth con tu Omi se ha detenido, por lo que el audio no llega a la aplicación. Omi sigue grabando en el dispositivo y se sincronizará cuando el enlace se recupere. Reintentar vuelve a conectar el enlace; si sigue fallando, revisa tu dispositivo en Ajustes > Dispositivo.';

  @override
  String get captureConnecting => 'Conectando…';

  @override
  String get captureNoAudioDetail => 'El colgante está conectado, pero ningún audio llega a tu teléfono';

  @override
  String get captureIngressNeedsReconnect => 'El audio no llega a la aplicación — vuelve a conectar tu Omi';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'La aplicación ya no puede recibir audio del dispositivo Omi y no pudo restaurar la conexión automáticamente. Desconecta y vuelve a conectar el dispositivo — desde los ajustes del dispositivo o apagándolo y encendiéndolo. El audio guardado en el dispositivo se sincronizará más tarde.';

  @override
  String get captureStillRecording => 'Sigue grabando';

  @override
  String get captureMicInUseElsewhere => 'Otra app está usando el micrófono';

  @override
  String get captureMicInterruptedDetail =>
      'Una llamada u otra app está usando el micrófono, así que Omi no puede escuchar ahora. Omi se reanudará solo cuando el micrófono quede libre. Todo lo grabado antes está a salvo.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'No se puede acceder a tu servicio personalizado de voz a texto. Omi guarda el audio en este teléfono y lo enviará cuando el servicio vuelva. No se pierde nada.';

  @override
  String get captureStarting => 'Iniciando…';

  @override
  String get capturePhoneStorageFull => 'Almacenamiento del teléfono lleno';

  @override
  String get captureStorageAlmostFull => 'Almacenamiento casi lleno';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name y otros';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Escucha las respuestas de Omi';

  @override
  String get deviceOnboardingVoiceReplySample => 'Entendido. Tu próxima reunión empieza en veinte minutos.';

  @override
  String get deviceOnboardingAllSetTitle => 'Todo está listo';

  @override
  String get deviceOnboardingAllSetSubtitle => 'Toca una fila para revisarla o cambiarla.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle =>
      'Cuando preguntas con el botón, Omi puede leer su respuesta en voz alta.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'Escuche su última respuesta';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'Reproduciendo tu última respuesta...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'A través del $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'A través del altavoz del teléfono';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'A través de la salida de audio actual';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'Las respuestas permanecen en la pantalla. No se habla nada.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'Privado. Habla sólo a través del AirPods, Bluetooth o auriculares con cable.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription =>
      'Utiliza el altavoz del teléfono cuando no hay auriculares conectados.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff =>
      'Omi permanecerá en silencio. Las respuestas todavía aparecen en la aplicación.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device conectado. Omi hablará aquí.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'No hay auriculares conectados. Omi permanece en silencio hasta que conectes alguno.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'Reproduce a través del $device.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker =>
      'Se reproduce en voz alta a través del altavoz del teléfono.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'Puedes cambiar esto en cualquier momento en $settings › $voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'Reproduce este recorrido en cualquier momento en $settings › $deviceSettings › $deviceTutorial';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'auriculares';

  @override
  String get usageListened => 'Listened';

  @override
  String get usageWordsHeard => 'Words heard';

  @override
  String get usageTasksNotes => 'Tasks & notes';

  @override
  String get usagePeakHour => 'Peak hour';

  @override
  String get usageBestDay => 'Best day';

  @override
  String get usageBestMonth => 'Best month';

  @override
  String get usageBestYear => 'Best year';

  @override
  String get usageMinutes => 'minutos';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'Tareas';

  @override
  String get usageMonth => 'Este mes';

  @override
  String get usageYear => 'Este año';

  @override
  String get usageAll => 'Todo el tiempo';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'Apariencia';

  @override
  String get appearanceSystem => 'Sistema';

  @override
  String get appearanceLight => 'Claro';

  @override
  String get appearanceDark => 'Oscuro';

  @override
  String get chatDiscardRecording => 'Descartar';

  @override
  String get voiceQuestionNoSpeech => 'No entendí eso — inténtalo de nuevo';

  @override
  String get siriIndexSetting => 'Usar Omi con Siri y Apple Intelligence';

  @override
  String get siriIndexSettingDescription =>
      'Permite que Siri encuentre tus conversaciones, recuerdos y tareas en este dispositivo. Al desactivarlo, se eliminan de la búsqueda de Apple.';

  @override
  String get sendToSupport => 'Enviar a soporte';

  @override
  String get deviceDiagnosticsUploadDescription =>
      'Revisa los datos de diagnóstico JSON que aparecen abajo. Incluyen el identificador del dispositivo, el historial de conexiones, la batería, el firmware y los eventos Bluetooth. No incluyen audio ni transcripciones.';

  @override
  String get deviceDiagnosticsTicket => 'Código del ticket de soporte';

  @override
  String get deviceDiagnosticsUploadFailed => 'No se pudieron enviar los datos de diagnóstico. Inténtalo de nuevo.';

  @override
  String get feedbackGiveFeedback => 'Enviar comentarios';

  @override
  String get feedbackAllGood => 'Todo bien';

  @override
  String get feedbackChatWithUs => '¿Más detalle? Chatea con nosotros';

  @override
  String get feedbackReasonSummaryInaccurate => 'Inexacto';

  @override
  String get feedbackReasonSummaryIncomplete => 'Incompleto';

  @override
  String get feedbackReasonSummaryIrrelevant => 'No es relevante';

  @override
  String get feedbackReasonSummaryWrongContext => 'Contexto equivocado';

  @override
  String get feedbackReasonSummaryOther => 'Otra cosa';

  @override
  String get feedbackReasonRecordingMissingAudio => 'Falta el audio';

  @override
  String get feedbackReasonRecordingPoorTranscription => 'Transcripción deficiente';

  @override
  String get feedbackReasonRecordingWrongSpeaker => 'Orador equivocado';

  @override
  String get feedbackReasonRecordingDelayedOrStuck => 'Con retraso o atascado';

  @override
  String get feedbackReasonRecordingFragmentedOrDuplicated => 'Fragmentado o duplicado';

  @override
  String get feedbackReasonRecordingOther => 'Otra cosa';

  @override
  String get searchPeople => 'Buscar personas';

  @override
  String addQueryAsNewPerson(String query) {
    return 'Añadir \"$query\" como nueva persona';
  }

  @override
  String showAllPeople(int count) {
    return 'Mostrar todas las personas ($count)';
  }

  @override
  String chatGreeting(String name) {
    return 'Hola $name, pregunta lo que quieras';
  }

  @override
  String get activity => 'Actividad';

  @override
  String get places => 'Lugares';

  @override
  String get recaps => 'Resúmenes';

  @override
  String get recent => 'Recientes';

  @override
  String get searchPartialFailure => 'No se pudieron cargar algunos resultados';

  @override
  String get peopleSearchPlaceholder => 'Buscar personas';

  @override
  String get peopleNotHeardYet => 'Aún sin escuchar';

  @override
  String get peopleRecent => 'Recientes';

  @override
  String get deletePeopleMessage =>
      'Esto elimina sus muestras de voz y no se puede deshacer. Sus intervenciones en conversaciones anteriores pasan a ser hablantes sin nombre.';

  @override
  String get personTalkTime => 'Tiempo de habla';

  @override
  String get personLastHeard => 'Última vez';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '¿Eliminar $count personas?',
      one: '¿Eliminar 1 persona?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'Falta la voz';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count personas',
      one: '1 persona',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'No Hay Personas Coincidentes';

  @override
  String get deselectAll => 'Deseleccionar Todo';

  @override
  String get voiceRecognitionSettings => 'Reconocimiento de Voz';

  @override
  String get greetingMorning => 'Buenos días';

  @override
  String get greetingAfternoon => 'Buenas tardes';

  @override
  String get greetingEvening => 'Buenas noches';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => '¿Qué quieres saber?';

  @override
  String get askSuggestDecide => '¿Qué decidí hoy?';

  @override
  String get askSuggestOwe => '¿Qué les debo aún a otros?';

  @override
  String get askSuggestNotice => '¿Qué notó Omi?';

  @override
  String get pastChats => 'Chats anteriores';

  @override
  String get newChat => 'Chat nuevo';

  @override
  String get startFresh => 'Empieza de cero';

  @override
  String get noPastChats => 'Tus chats con Omi aparecen aquí.';

  @override
  String get deleteChatQuestion => '¿Eliminar este chat?';

  @override
  String get deleteChatMessage => 'Desaparecerá de los chats anteriores para siempre.';

  @override
  String get deleteChat => 'Eliminar chat';

  @override
  String get appsAskWith => 'Pregunta a Omi con';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count conversaciones hoy.',
      one: '1 conversación hoy.',
      zero: 'Ninguna conversación hoy.',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'Lo que había en pantalla';

  @override
  String get meetingScreenshotFallbackCaption => 'Captura de pantalla de esta reunión';

  @override
  String get deleteMeetingScreenshotTitle => '¿Eliminar captura de pantalla?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'Esto elimina la captura de pantalla de la nota de esta reunión. No se puede deshacer.';

  @override
  String get conversationSummaryFailed => 'No se pudo crear el resumen';

  @override
  String get reconnectionsRecent => 'Reconexiones (últimos 7 días)';

  @override
  String get failedConnections => 'Conexiones fallidas';

  @override
  String get failedConnectionsRecent => 'Conexiones fallidas (últimos 7 días)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count desde el emparejamiento';
  }

  @override
  String get peopleFilterLowConfidence => 'Baja confianza';

  @override
  String get peopleFilterPinned => 'Fijados';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count fijados',
      one: '1 fijado',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'Confirmada';

  @override
  String get confidenceLikely => 'Probable';

  @override
  String get confidenceUnverified => 'Sin verificar';

  @override
  String confidenceMeterLabel(String level) {
    return 'Confianza: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Lo etiquetaste $count veces',
      one: 'Lo etiquetaste una vez',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Elegido en $count sugerencias',
      one: 'Elegido en 1 sugerencia',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Confirmaste $count etiquetas automáticas',
      one: 'Confirmaste 1 etiqueta automática',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'Etiquetado automáticamente, aún sin confirmar';

  @override
  String get confidenceReasonNeverConfirmed => 'Nunca confirmado';

  @override
  String get confidenceReasonCorrected => 'Corregiste la coincidencia';

  @override
  String get confidenceReasonVoiceReady => 'voz guardada';

  @override
  String get confidenceReasonNeedsVoice => 'aún no hay muestra de voz';

  @override
  String get confidenceReasonNotHeard => 'aún no se ha oído';

  @override
  String get confidenceSheetTitle => 'Confianza';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi reconoce la voz de $name y tú lo has confirmado.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi suele reconocer la voz de $name, pero solo la has confirmado unas pocas veces.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'Aún no has etiquetado ni confirmado a $name, así que Omi no está seguro de conocer su voz.';
  }

  @override
  String get confidenceEvidenceHeader => 'Evidencia';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Etiquetado por ti en $count conversaciones',
      one: 'Etiquetado por ti en 1 conversación',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Sí en $count sugerencias',
      one: 'Sí en 1 sugerencia',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Elegido en $count sugerencias',
      one: 'Elegido en 1 sugerencia',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Confirmaste $count etiquetas automáticas',
      one: 'Confirmaste 1 etiqueta automática',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Cambiaste $count etiquetas automáticas a otra persona',
      one: 'Cambiaste 1 etiqueta automática a otra persona',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count etiquetas automáticas aún sin confirmar',
      one: '1 etiqueta automática aún sin confirmar',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'Muestra de voz lista';

  @override
  String get evidenceNoVoice => 'Aún no hay muestra de voz';

  @override
  String get evidenceNotHeard => 'Aún no se ha oído en ninguna conversación';

  @override
  String get evidenceNothing => 'Aún no lo has etiquetado ni confirmado';

  @override
  String get effectCountsALot => 'Ayuda mucho';

  @override
  String get effectCounts => 'Ayuda';

  @override
  String get effectCountsALittle => 'Ayuda un poco';

  @override
  String get effectBarelyCounts => 'Casi no ayuda';

  @override
  String get effectCountsAgainst => 'Perjudica';

  @override
  String get effectNeeded => 'Necesario para «Confirmada»';

  @override
  String get confidenceToReachConfirmed => 'Para llegar a «Confirmada»';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi también necesita una muestra de voz de $name. Etiquétalo con «Recordar voces» activado.';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name está Confirmada. No tienes que hacer nada más.';
  }

  @override
  String get confidenceFootnote =>
      'Lo que más cuentan son tus etiquetas y confirmaciones. Las etiquetas automáticas cuentan poco hasta que las confirmas.';

  @override
  String get personWhyConfidence => '¿Por qué?';

  @override
  String pinPersonTitle(String name) {
    return 'Fijar a $name';
  }

  @override
  String get pinAction => 'Fijar';

  @override
  String get unpinAction => 'Dejar de fijar';

  @override
  String personPinnedToast(String name) {
    return 'Se ha fijado a $name';
  }

  @override
  String personUnpinnedToast(String name) {
    return 'Se ha dejado de fijar a $name';
  }

  @override
  String whyConfidenceMenu(String level) {
    return '¿Por qué $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return '¿Eliminar a $name?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return '$name está fijado. Se eliminarán sus muestras de voz, Omi dejará de reconocerlo y las transcripciones anteriores lo mostrarán como un hablante sin nombre. Esta acción no se puede deshacer.';
  }

  @override
  String deleteNamedPerson(String name) {
    return 'Eliminar a $name';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count personas de las que Omi no está seguro',
      one: '1 persona de la que Omi no está seguro',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody => 'Sobre todo nombres mal entendidos. Revísalos y elimina los que no sean reales.';

  @override
  String get reviewAction => 'Revisar';

  @override
  String get cleanUpTitle => 'Limpieza';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi no está seguro de estas $count personas. La mayoría son nombres mal entendidos en las transcripciones. Desmarca a quien quieras conservar.',
      one: 'Omi no está seguro de esta persona. Desmárcala para conservarla.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'Las personas fijadas nunca se incluyen en la limpieza.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Eliminar $count personas',
      one: 'Eliminar 1 persona',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count personas eliminadas',
      one: '1 persona eliminada',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'Nada que limpiar';

  @override
  String get cleanUpNothingMessage => 'Omi no tiene dudas sobre nadie ahora mismo.';

  @override
  String get selectAllSkipsPinned =>
      '«Seleccionar todo» omite a las personas fijadas. Elimínalas una por una desde su página.';

  @override
  String get pinnedNotSelectable => 'Fijado, no se puede seleccionar';

  @override
  String get ignoredVoicesTitle => 'Voces ignoradas';

  @override
  String get ignoredVoicesSubtitle => 'TV, pódcasts y otras voces que marcaste como «No es una persona»';

  @override
  String get ignoredVoicesEmpty => 'No hay voces ignoradas';

  @override
  String get restoreAction => 'Restaurar';

  @override
  String get voiceRestoredToast => 'Omi podría volver a preguntar por esta voz';

  @override
  String get speakerTagPromptSomeoneElse => 'Otra persona…';

  @override
  String get speakerTagPromptNotAPerson => 'No es una persona';

  @override
  String get speakerTagPromptNotSureAction => 'No sé';

  @override
  String get speakerTagPromptThatsMeAction => 'Soy yo';

  @override
  String get speakerTagPromptClosestVoices => 'Voces más cercanas';

  @override
  String get speakerTagPromptRecentPeople => 'Personas con las que hablaste hace poco';

  @override
  String get voiceMatchClose => 'Coincidencia cercana';

  @override
  String get voiceMatchPossible => 'Posible coincidencia';

  @override
  String get voiceMatchWeak => 'Coincidencia débil';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'Coincidencia de voz: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'Tu respuesta ayuda a Omi a reconocer esta voz la próxima vez.';

  @override
  String get speakerTagPromptHintOwner => 'Tu respuesta solo etiqueta el fragmento reproducido.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'Guardado como $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'Guardado como tú';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi no volverá a preguntar por esta voz';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'Etiquetado como $name';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'Etiquetado como tú';

  @override
  String get speakerTagPromptNotAPersonToast => 'Voz marcada como no persona';

  @override
  String get speakerTagPromptRejectedToast => 'Etiqueta eliminada';

  @override
  String get whoIsItTitle => '¿Quién es?';

  @override
  String get newPersonEllipsis => 'Nueva persona…';

  @override
  String addNamedPersonAction(String name) {
    return 'Añadir «$name»';
  }

  @override
  String get everyoneHeader => 'Todos';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'Se aplica a todas las líneas de este hablante';

  @override
  String get collapseAction => 'Contraer';

  @override
  String get speakerTagPromptNotMeAction => 'No soy yo';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Etiquétalos en $count conversaciones más.',
      one: 'Etiquétalos en 1 conversación más.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Activa Omi en Atajos → Siri. Di “$askPhrase” o “$questionPhrase” y haz tu pregunta.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' También puedes decir “$searchPhrase for what I did today”.';
  }

  @override
  String get updateOmi => 'Actualizar Omi';

  @override
  String updateVersionReady(String version) {
    return 'La versión $version está lista';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version está listo';
  }

  @override
  String get updateAvailableTitle => 'Actualización disponible';

  @override
  String get updateAvailableMessage => 'Una nueva versión de Omi está lista, con correcciones y mejoras.';

  @override
  String get updateRequiredTitle => 'Actualización necesaria';

  @override
  String get updateRequiredMessage =>
      'Esta versión de Omi ya no es compatible. Actualiza para seguir grabando y sincronizando.';

  @override
  String get exportingAllData =>
      'Exportando tus datos… Mantén Omi abierto; las cuentas grandes pueden tardar varios minutos.';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count participantes',
      one: '1 participante',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'Eliminar copias sincronizadas automáticamente';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'Las copias sincronizadas se eliminan tras $days días';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'Elimina las copias locales $days días después de la sincronización. Las copias en la nube se conservan.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count líneas etiquetadas',
      one: '1 línea etiquetada',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Voz aprendida',
        'pending': 'Aprendiendo la voz…',
        'disabled': 'El guardado de voz está desactivado',
        'other': 'Voz aún no aprendida',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi reconocerá a $name la próxima vez.',
        'pending': 'Esto tarda unos segundos.',
        'disabled': 'Activa el guardado de voces en Ajustes para que Omi pueda reconocer a $name.',
        'other': 'Omi necesita más habla clara de $name y seguirá intentándolo.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Encontrada en $count conversaciones anteriores',
      one: 'Encontrada en 1 conversación anterior',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'Probable',
        'soundsLike': 'Suena como $name',
        'notPerson': 'No es $name',
        'alsoTitle': '¿Es también $name?',
        'alsoBody': 'Omi encontró la misma voz en conversaciones anteriores.',
        'confirmed': 'Confirmaste esta etiqueta',
        'other': 'Revisar',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration de esta voz';
  }

  @override
  String get findDeviceNoneTitle => 'No pudimos encontrar tu Omi';

  @override
  String get findDeviceNoneMessage => 'Enciéndelo y mantenlo cerca de tu teléfono.';

  @override
  String get startupFailedDetails => 'Detalles';

  @override
  String get couldNotLoadApiKeys => 'No se pudieron cargar las claves de API.';

  @override
  String get speakerTagPromptNoAction => 'No…';

  @override
  String get diagnosticsRightNow => 'Ahora mismo';

  @override
  String get diagnosticsLast7Days => 'Últimos 7 días';

  @override
  String get diagnosticsConnectedFor => 'Conectado durante';

  @override
  String get diagnosticsVerdictReconnects => 'Se reconecta solo';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'Cortes breves, vuelve en unos $duration cada vez';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'Sin cortes esta semana';

  @override
  String get diagnosticsVerdictTrouble => 'Tiene problemas para conectarse';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'Conexiones fallidas en las últimas 24 horas: $count';
  }

  @override
  String get diagnosticsDrops => 'Cortes';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'unos $count por hora';
  }

  @override
  String get diagnosticsLongestGap => 'Interrupción más larga';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'Desde el emparejamiento: $drops reconexiones, $failed conexiones fallidas.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return 'Últimos $duration';
  }

  @override
  String get chatReplyOffline => 'No se puede conectar. Comprueba tu conexión e inténtalo de nuevo.';

  @override
  String get chatReplyServerError => 'Algo salió mal de nuestra parte. Inténtalo de nuevo.';

  @override
  String get chatReplyTimeout => 'La respuesta tardó demasiado. Inténtalo de nuevo.';

  @override
  String get chatReplyNotSignedIn => 'No has iniciado sesión. Inicia sesión e inténtalo de nuevo.';

  @override
  String get chatAppsLoadFailed => 'No se pudieron cargar las apps de chat. Inténtalo de nuevo.';

  @override
  String get assistantVoiceSettingsTitle => 'Voz';

  @override
  String get assistantVoice => 'Voz del asistente';

  @override
  String get voiceSharedAcrossDevices => 'Tu elección de voz se comparte entre el móvil y el escritorio.';

  @override
  String get readChatRepliesAloud => 'Leer las respuestas del chat en voz alta';

  @override
  String get readChatRepliesAloudDescription => 'Solo habla cuando la respuesta de voz lo permite.';

  @override
  String get voicePreviewSample => 'Hola, soy Omi. Esta es mi voz.';

  @override
  String get peopleStatsIncomplete => 'Los recuentos pueden estar incompletos.';

  @override
  String get previousDay => 'Día anterior';

  @override
  String get nextDay => 'Día siguiente';

  @override
  String noTasksOnDate(Object date) {
    return 'No hay tareas el $date';
  }

  @override
  String get reprocessingConversationProgress => 'Reprocesando la conversación…';

  @override
  String get conversationReprocessed => 'Conversación actualizada';

  @override
  String get loadingTranscript => 'Cargando la transcripción…';

  @override
  String get transcriptLoadFailed => 'No se pudo cargar la transcripción.';

  @override
  String get processingConversationProgress => 'Procesando la conversación…';

  @override
  String get conversationProcessingFailedMessage => 'No se pudo procesar esta conversación.';

  @override
  String get waitForReprocessing => 'Espera a que termine el reprocesamiento.';

  @override
  String get unnamedSpeakerLabel => 'Hablante';

  @override
  String get unresolvedSpeakersNotice =>
      'Las etiquetas de los hablantes pueden no coincidir entre las grabaciones de esta conversación.';

  @override
  String get unresolvedSpeakersTitle => 'Acerca de las etiquetas de hablante';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi no pudo distinguir las demás voces entre las grabaciones. Toca una etiqueta de hablante para nombrar a quién habla.';

  @override
  String get nameSpeakerTitle => 'Nombrar hablante';

  @override
  String get playbackPreparingAudio => 'Preparando audio…';

  @override
  String get playbackBackToCurrent => 'Volver a lo actual';

  @override
  String get playbackAudioUnavailable => 'Audio no disponible';

  @override
  String get playbackAudioLoadFailed => 'No se pudo cargar el audio';

  @override
  String get playbackAudioNetworkFailed => 'Comprueba la conexión';

  @override
  String get dismiss => 'Descartar';

  @override
  String get showOnLockScreen => 'Mostrar en la pantalla de bloqueo';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'Esta cuenta se está eliminando. Inicia sesión con otra cuenta o espera unos minutos e inténtalo de nuevo.';

  @override
  String get onboardingSetupTitle => 'Configurando tu Omi';

  @override
  String get onboardingSetupSubtitle => 'Dale un momento a Omi para personalizarse';

  @override
  String get onboardingSetupStepWorkspace => 'Preparando tu espacio de trabajo';

  @override
  String get onboardingSetupStepLanguage => 'Ajustando la transcripción a tu idioma';

  @override
  String get onboardingSetupStepMemory => 'Configurando tu memoria';

  @override
  String get onboardingSetupStepDevices => 'Conectando tus dispositivos';

  @override
  String get onboardingSetupStepPersonalize => 'Personalizando tu experiencia';

  @override
  String get onboardingRatingPromptTitle => '¿Te está gustando Omi?';

  @override
  String get onboardingRatingPromptYes => 'Sí';

  @override
  String get onboardingRatingPromptNo => 'No';

  @override
  String get partialRecording => 'Grabación parcial';

  @override
  String get importTranscriptFiles => 'Archivos de transcripción';

  @override
  String get importTranscriptFilesDescription => 'Selecciona transcripciones SRT, VTT o TXT, o un ZIP que las contenga';

  @override
  String get importTooManyAttempts => 'Demasiadas importaciones en este momento. Inténtalo de nuevo más tarde.';

  @override
  String get importFileTooLarge => 'Este archivo es demasiado grande para importarlo.';

  @override
  String get importUnsupportedFileType => 'Este tipo de archivo no se puede importar.';

  @override
  String get reviewTitle => 'Revisión';

  @override
  String get reviewEntryTitle => 'Preguntas para ti';

  @override
  String reviewRemaining(int count) {
    return 'Quedan $count';
  }

  @override
  String get reviewQuestionSpeaker => '¿Quién dijo esto?';

  @override
  String reviewQuestionSamePerson(String name) {
    return '¿Es la misma persona que “$name”?';
  }

  @override
  String get reviewSpellingContext => 'Contexto de la conversación';

  @override
  String get reviewQuestionSpelling => '¿Cómo se escribe esto?';

  @override
  String get reviewPlayClip => 'Reproducir clip';

  @override
  String get reviewStopClip => 'Detener clip';

  @override
  String get reviewOpenDetailsHint => 'Abre los detalles';

  @override
  String get reviewAnswerMe => 'Yo';

  @override
  String get reviewAnswerOther => 'Otro';

  @override
  String get reviewAddTask => 'Añadir tarea';

  @override
  String get reviewAnswerFailed => 'No se pudo guardar tu respuesta. Inténtalo de nuevo.';

  @override
  String reviewAnswersConversations(int count) {
    return 'Esta respuesta etiqueta $count conversaciones';
  }

  @override
  String get reviewUnknownSpeaker => 'Hablante desconocido';

  @override
  String get reviewNewPersonName => 'Su nombre';

  @override
  String get reviewSomeoneElse => 'Otra persona…';

  @override
  String get reviewConfirm => 'Confirmar';

  @override
  String reviewConfirmPerson(String name) {
    return 'Confirmar a $name';
  }

  @override
  String get reviewNotSure => 'No estoy seguro';

  @override
  String get reviewOpenConversation => 'Conversación';

  @override
  String get reviewTaskField => 'Tarea';

  @override
  String get reviewDue => 'Vence';

  @override
  String get reviewNoDate => 'Ninguna';

  @override
  String get reviewProject => 'Proyecto';

  @override
  String get reviewReasonAlreadyDone => 'Ya hecho';

  @override
  String get reviewReasonNotMine => 'No es mía';

  @override
  String get reviewReasonNotUseful => 'No es útil';

  @override
  String get reviewYesMerge => 'Sí, combinar';

  @override
  String reviewConversationCount(int count) {
    return 'Conversaciones: $count';
  }

  @override
  String get reviewSpellingCustom => 'Escríbelo';

  @override
  String get reviewLoadFailed => 'No se pudieron cargar tus preguntas.';

  @override
  String get reviewCaughtUpTitle => 'Nada que responder';

  @override
  String get reviewCaughtUpBody => 'Omi solo preguntará aquí cuando te necesite.';

  @override
  String get reviewRecentChanges => 'Cambios recientes';

  @override
  String get reviewChangeAfter => 'Después';

  @override
  String get reviewChangeBefore => 'Antes';

  @override
  String get reviewChangeRemoved => 'Eliminado de la lista activa';

  @override
  String get reviewChangesIntro =>
      'Lo que Omi cambió por su cuenta en los últimos 30 días. Deshaz lo que te parezca incorrecto.';

  @override
  String get reviewChangeUndone => 'Deshecho. Omi no lo repetirá por su cuenta.';

  @override
  String get reviewChangeFailed => 'No se pudo actualizar este cambio. Inténtalo de nuevo.';

  @override
  String get reviewChangesLoadFailed => 'No se pudieron cargar los cambios recientes.';

  @override
  String get reviewNoChangesTitle => 'Aún no hay cambios';

  @override
  String get reviewNoChangesBody => 'Cuando Omi ordene tus notas, los cambios aparecerán aquí.';

  @override
  String get reviewChangesSectionTerms => 'Nombres y términos';

  @override
  String get reviewChangesSectionTitles => 'Títulos y resúmenes';

  @override
  String get reviewChangesSectionOther => 'Otros cambios';

  @override
  String get reviewChangeUndoAll => 'Deshacer todo';

  @override
  String get reviewChangeViewConversation => 'Ver conversación';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'No se pudieron deshacer $failed de $total. Inténtalo de nuevo.';
  }

  @override
  String get reviewShowMore => 'Mostrar más';

  @override
  String get entityKeptCurrent => 'Mantenido al día por Omi';

  @override
  String get entityNotRight => '¿No es correcto?';

  @override
  String get entityCorrectionTitle => '¿Qué no es correcto?';

  @override
  String get entityCorrectionHint => 'Dile a Omi qué corregir';

  @override
  String get entityCorrectionSaved => 'Gracias. Omi lo corregirá.';

  @override
  String get entityCorrectionFailed => 'No se pudo enviar tu corrección. Inténtalo de nuevo.';

  @override
  String get entityLoadFailed => 'No se pudo cargar esta página.';

  @override
  String get entityProject => 'Proyecto';

  @override
  String get entityProjects => 'Proyectos';

  @override
  String get entityDecisions => 'Decisiones';

  @override
  String get entityOpenTasks => 'Tareas abiertas';

  @override
  String get entityOpenThreads => 'Temas abiertos';

  @override
  String entityWaitingOn(String name) {
    return 'Esperando a $name';
  }

  @override
  String entityDue(String date) {
    return 'Vence $date';
  }

  @override
  String get entityWhatOmiKnows => 'Lo que Omi sabe';

  @override
  String get entityRecentConversations => 'Conversaciones recientes';

  @override
  String get tasksNoProject => 'Sin proyecto';

  @override
  String get tasksGroupByProject => 'Agrupar por proyecto';

  @override
  String get tasksGroupByDate => 'Agrupar por fecha';

  @override
  String get dreamReportTitle => 'Informe de Dream';

  @override
  String get dreamReportLiveBanner => 'Dream aplica estos cambios por sí solo. Deshaz cualquiera en Cambios recientes.';

  @override
  String get dreamReportRunNow => 'Ejecutar ahora';

  @override
  String get dreamReportRunLimit => 'No quedan ejecuciones manuales hoy';

  @override
  String get dreamReportRunInProgress => 'Ya hay una ejecución en curso. Inténtalo de nuevo en un minuto.';

  @override
  String get dreamReportRunFailed => 'No se pudo ejecutar Dream. Inténtalo de nuevo.';

  @override
  String get dreamReportIdle => 'Todavía no hay nada nuevo que revisar.';

  @override
  String get dreamReportLoadFailed => 'No se pudo cargar el informe de Dream.';

  @override
  String get dreamReportEmptyTitle => 'Aún no hay ejecuciones';

  @override
  String get dreamReportEmptyBody =>
      'Dream hace una pasada en segundo plano cuando se acumula actividad nueva, o cada vez que tocas Ejecutar ahora.';

  @override
  String get dreamReportScheduled => 'Programada';

  @override
  String get dreamReportManual => 'Manual';

  @override
  String dreamReportFailed(String error) {
    return 'Error ($error)';
  }

  @override
  String get dreamReportTimedOut => 'Se detuvo al llegar a su límite de tiempo';

  @override
  String get dreamReportNothingFound => 'Nada que corregir';

  @override
  String get dreamReportWouldFix => 'Corregiría';

  @override
  String get dreamReportFixed => 'Corregido';

  @override
  String get dreamReportWouldAsk => 'Te preguntaría';

  @override
  String get dreamReportWouldSuggestTasks => 'Sugeriría tareas';

  @override
  String get dreamReportLearnedWords => 'Palabras que aprendió';

  @override
  String get dreamReportDeletedItem => 'Elemento eliminado';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Quedan $count ejecuciones manuales hoy',
      one: 'Queda 1 ejecución manual hoy',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes correcciones',
      one: '1 corrección',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks sugerencias',
      one: '1 sugerencia',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'Respuesta guardada para este fragmento.';

  @override
  String get pinPersonDescription =>
      'Las personas fijadas se mantienen arriba en tu lista de Personas y Limpieza no las elimina.';

  @override
  String get chatAppsProblemFailed => 'Algo salió mal. Inténtalo de nuevo.';

  @override
  String chatAppsIsConnected(String app) {
    return '$app está conectado';
  }

  @override
  String get chatAppsRefreshFailed => 'No se pudo actualizar. Mostrando lo último que vimos.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'Solo lectura. Responde a Omi en $app.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'Gracias. WhatsApp aparecerá aquí cuando esté listo.';

  @override
  String get chatAppsUseTelegramForNow => 'Usar Telegram por ahora';

  @override
  String chatAppsCouldNotOpen(String app) {
    return 'No se pudo abrir $app. Comprueba que esté instalada e inténtalo de nuevo.';
  }

  @override
  String get chatAppsTryPromise => '¿Qué le prometí a Sam ayer?';

  @override
  String get chatAppsDoesSave => 'Guarda recuerdos y gestiona tus tareas';

  @override
  String get chatAppsOnTheList => 'En la lista';

  @override
  String get chatAppsNoChatsTitle => 'Aún no hay chats';

  @override
  String chatAppsInChannel(String app) {
    return 'En $app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi abrirá Telegram con un enlace privado solo para ti.';

  @override
  String get chatAppsOpenMessages => 'Abrir Mensajes';

  @override
  String chatAppsDisconnectTitle(String app) {
    return '¿Desconectar $app?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'La salud, el dinero y todo lo que marcaste como privado se queda fuera de las apps de chat.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'Envía a Omi un mensaje desde el número que quieres usar. El código que incluye vincula ese número a tu cuenta.';

  @override
  String get chatAppsWhatsAppMessage =>
      'Estamos trabajando para llevar Omi a WhatsApp. Aparecerá aquí cuando esté listo.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'Los chats que tengas con Omi en $app aparecen aquí.';
  }

  @override
  String get chatAppsViewChats => 'Ver chats';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi dejará de responder en $app y eliminará el historial de chat que guarda de ella. Los mensajes que ya estén en $app se quedarán ahí.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'Estos chats son de solo lectura aquí. Responde en $app.';
  }

  @override
  String get chatAppsAddToContacts => 'Añadir a Omi a Contactos';

  @override
  String get chatAppsProPerkContext => 'Omi recuerda el contexto en todas las apps';

  @override
  String get chatAppsWhatsAppMeantime => 'Telegram e iMessage funcionan hoy, con los mismos recuerdos y tareas.';

  @override
  String get chatAppsComingLater => 'Próximamente';

  @override
  String get chatAppsProblemRateLimited => 'Demasiados intentos. Espera un minuto e inténtalo de nuevo.';

  @override
  String get chatAppsMessage => 'Mensaje';

  @override
  String chatAppsOpenApp(String app) {
    return 'Abrir $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'Se configura en dos toques';

  @override
  String get chatAppsLoadFailedTitle => 'No se pudieron cargar las apps de chat';

  @override
  String get chatAppsInsights => 'Ideas de Omi';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'Desactivado: solo los ves en $app.';
  }

  @override
  String get chatAppsProPerkText => 'Escribe a Omi desde Telegram e iMessage';

  @override
  String get chatAppsVoiceNotesSubtitle => 'Envía una nota de voz y Omi la responderá.';

  @override
  String get chatAppsPartOfPro => 'Las apps de chat forman parte de Omi Pro';

  @override
  String get chatAppsMessagesApp => 'Mensajes';

  @override
  String get chatAppsTelegramOtherDevice => '¿Telegram en otro dispositivo?';

  @override
  String get chatAppsHeroMessage =>
      'Pregunta por tu día, guarda recuerdos y gestiona tareas desde Telegram o iMessage. Tus chats se quedan en la app que usas, y Omi recuerda de qué hablaron en todas partes.';

  @override
  String get chatAppsTryRemind => 'Recuérdame llamar a mamá el domingo';

  @override
  String get chatAppsChannelsTitle => 'Apps de chat';

  @override
  String get chatAppsDoesAnswer => 'Responde preguntas sobre tus conversaciones y recuerdos';

  @override
  String chatAppsChannelChats(String app) {
    return 'Chats de $app';
  }

  @override
  String get chatAppsIncludedWithPro => 'INCLUIDO CON OMI PRO';

  @override
  String get chatAppsLink => 'Enlace';

  @override
  String get chatAppsNeverMessagesOthers => 'Nunca escribe a otras personas por ti';

  @override
  String get chatAppsNotConnectedTitle => 'No conectado';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Telegram también guarda tus chats con Omi. Omi solo te responde a ti, nunca a otras personas, y puedes desconectarlo cuando quieras.';

  @override
  String get chatAppsProblemOffline => 'Estás sin conexión. Comprueba tu conexión e inténtalo de nuevo.';

  @override
  String get chatAppsIMessageSubtitle => 'Escribe a Omi desde tu número de teléfono';

  @override
  String get chatAppsPrivateMemories => 'Mantener los recuerdos privados en la app';

  @override
  String get chatAppsConnectTelegramTitle => 'Conectar Telegram';

  @override
  String get chatAppsInsightsSubtitle => 'Deja que Omi te envíe aquí un resumen o una idea.';

  @override
  String get chatAppsTelegramWaiting => 'Esperando a que toques Iniciar en Telegram…';

  @override
  String get chatAppsEntrySubtitle => 'Habla con Omi desde las apps que ya usas a diario.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'Conectado como $handle';
  }

  @override
  String get chatAppsProPerkSave => 'Guarda recuerdos y gestiona tareas directamente desde el chat';

  @override
  String get chatAppsConnectIMessageTitle => 'Escribe a Omi para conectar';

  @override
  String get chatAppsWaitingMessage =>
      'Envía el mensaje desde Mensajes. Esta pantalla se actualiza en cuanto Omi lo recibe.';

  @override
  String get chatAppsShowInApp => 'Mostrar estos chats en la app de Omi';

  @override
  String get chatAppsCodeExpiredMessage => 'Obtén un código nuevo y envíalo desde Mensajes.';

  @override
  String get chatAppsNoMessages => 'Sin mensajes';

  @override
  String get chatAppsHeroTitle => 'Chatea con Omi donde ya chateas';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage y más';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'El código caduca en $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'Esta app de chat se desconectó.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi solo te responde a ti. Nunca escribe primero.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'Al desconectar se elimina el historial que Omi guarda de $app.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'Escribe a Omi en $app cuando quieras.';
  }

  @override
  String get chatAppsTryAsking => 'Prueba a preguntar';

  @override
  String get chatAppsTelegramStepReturn => 'Vuelve aquí. Confirmaremos que funcionó.';

  @override
  String get chatAppsDoesFiles => 'Envía y recibe archivos, fotos y notas de voz';

  @override
  String get chatAppsTryWeek => 'Resume mi semana en tres líneas';

  @override
  String chatAppsChannelFooter(String app) {
    return 'Tus chats de $app se quedan en $app. Omi sigue sabiendo de qué hablaron en la app y en tus otras apps de chat.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp llegará pronto';

  @override
  String get chatAppsCodeExpiredTitle => 'Este código caducó';

  @override
  String get chatAppsProblemUnavailable => 'Las apps de chat aún no están disponibles para tu cuenta.';

  @override
  String get chatAppsWhatOmiDoes => 'Qué hace Omi en las apps de chat';

  @override
  String get chatAppsVoiceNotes => 'Notas de voz';

  @override
  String get chatAppsNotAvailableYet => 'Aún no disponible';

  @override
  String get chatAppsOpenMessagesAgain => 'Abrir Mensajes de nuevo';

  @override
  String chatAppsConnectedOn(String date) {
    return 'Conectado el $date';
  }

  @override
  String get chatAppsWaitingTitle => 'Esperando tu mensaje';

  @override
  String get chatAppsEntryTitle => 'Chatea con Omi';

  @override
  String get chatAppsTelegramStepOpen => 'Toca Abrir Telegram abajo';

  @override
  String get chatAppsShowInAppOn => 'Activado: aparecen en la app de Omi como chats de solo lectura.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return 'Desconectar $app';
  }

  @override
  String get chatAppsTelegramStepStart => 'Toca Iniciar en tu chat con Omi';

  @override
  String get chatAppsLocked => 'Requiere Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'Hola Omi, código de vinculación $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'Chat en $app';
  }

  @override
  String get chatAppsContactsApp => 'Contactos';

  @override
  String get chatAppsCodeNote => 'El código funciona una sola vez y caduca en 10 minutos.';

  @override
  String get chatAppsMoreComing => 'Habrá más apps.';

  @override
  String get chatAppsInTheMeantime => 'Mientras tanto';

  @override
  String get chatAppsGetNewCode => 'Obtener código nuevo';

  @override
  String get chatAppsNotifyMe => 'Avísame';

  @override
  String get chatAppsPrefilled => 'Rellenado';

  @override
  String chatAppsTextThisTo(String address) {
    return '¿No se abrió? Envía esto a $address';
  }

  @override
  String get chatAppsLinkExpired => 'Ese enlace caducó. Toca Abrir Telegram para obtener uno nuevo.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'Para: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return '¿Marcar «$task» como hecha?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return '¿Eliminar la tarea «$task»?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return '¿«$name» es la misma persona que «$other»?';
  }

  @override
  String get reviewProposalMergeMemories => '¿Combinar dos recuerdos duplicados?';

  @override
  String get reviewProposalMemory => '¿Actualizar este recuerdo?';

  @override
  String reviewProposalEntitySummary(String name) {
    return '¿Actualizar el resumen de «$name»?';
  }

  @override
  String get reviewProposalGeneric => '¿Aplicar esta corrección sugerida?';

  @override
  String get reviewProposalApply => 'Aplicar';

  @override
  String get reviewProposalSuggested => 'Sugerido';

  @override
  String get reviewQuestionOutOfDate => 'Esta pregunta está desactualizada, así que no cambió nada.';

  @override
  String get reviewProposalConflict => 'Esto cambió desde que Dream lo sugirió, así que no se aplicó nada.';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count elementos',
      one: '1 elemento',
      zero: 'Sin elementos',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'Recomendado';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'Ver todos los planes';

  @override
  String get paywallComparePlans => 'Ver planes';

  @override
  String get paywallYourPlan => 'Tu plan';

  @override
  String get paywallNotNow => 'Ahora no';

  @override
  String get paywallTryAgain => 'Try again';

  @override
  String get paywallManageBilling => 'Manage billing';

  @override
  String get paywallLoadError => 'Couldn\'t load plans. Check your connection and try again.';

  @override
  String get paywallPlans => 'Plans';

  @override
  String get firstCaptureTitle => 'How will you capture?';

  @override
  String get firstCaptureDescription => 'Choose how you want to capture your first conversation.';

  @override
  String get firstCaptureOmi => 'Tengo un Omi';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'Conecta tu Omi';

  @override
  String get firstCaptureConnectDescription => 'Empareja tu Omi y capturará tus conversaciones sin manos, todo el día.';

  @override
  String get firstCaptureConnect => 'Conectar mi Omi';

  @override
  String get firstCaptureNoDevice => 'Todavía no tengo un Omi';

  @override
  String get firstCaptureSkip => 'Skip for Now';

  @override
  String get firstCapturePrompt =>
      'Tell Omi what you\'re working on today, or what\'s on your mind. Talk for about 30 seconds.';

  @override
  String get firstCaptureKeepGoing => 'Keep going… 30 seconds is ideal.';

  @override
  String get firstCaptureReady => 'You can finish now, or keep talking.';

  @override
  String get firstCaptureStart => 'Start Recording';

  @override
  String get firstCaptureFinish => 'Finish Recording';

  @override
  String get firstCaptureListening => 'Listening… your words will appear here.';

  @override
  String get firstCaptureProcessing => 'Creating your first conversation…';

  @override
  String get firstCaptureResult => 'Your first conversation';

  @override
  String get firstCaptureEmpty => 'I didn\'t catch enough speech, try again with a few sentences';

  @override
  String get watchCaptureTitle => 'Record from your Apple Watch';

  @override
  String get watchCaptureOpen => 'Open Omi on your Apple Watch.';

  @override
  String get watchCaptureRecord => 'Tap Record. Allow microphone access if asked.';

  @override
  String get watchCaptureSync => 'Your recording syncs to Omi on this phone.';

  @override
  String get pairingBluetoothOff => 'Turn on Bluetooth on your phone, then try again.';

  @override
  String get pairingBluetoothPermission => 'Allow Bluetooth access for Omi in Settings, then try again.';

  @override
  String get pairingNearbyPermission => 'Allow Nearby devices access for Omi in Settings, then try again.';

  @override
  String get pairingLocationPermission =>
      'Allow location access for Omi in Settings so this phone can find your device, then try again.';

  @override
  String get pairingNotFoundOrDropped =>
      'Comprueba que tu Omi esté cargado y que su luz sea roja. Mantenlo cerca de tu teléfono e inténtalo de nuevo.';

  @override
  String get pairingBondRecovery => 'Forget Omi in your phone’s Bluetooth settings, then try pairing again.';

  @override
  String get pairingHowTo => 'How to pair';

  @override
  String get firstCaptureWatchInstructions =>
      'Open Omi on your Apple Watch and tap Record. Allow microphone access if asked. Your capture will sync to Omi on this phone.';

  @override
  String get firstCaptureWatchInstall =>
      'In the Watch app on your iPhone, install Omi on your Apple Watch. Then open Omi on your watch and tap Record.';

  @override
  String get firstCaptureWatchPair =>
      'Pair your Apple Watch with this iPhone using the Watch app, then install and open Omi on your watch.';

  @override
  String get firstCaptureUnavailable =>
      'Recording could not start. Check microphone access and your connection, then try again.';

  @override
  String get firstCaptureDelayed =>
      'Your recording is taking longer to process. You can check your conversations on Home or try again.';

  @override
  String get firstCaptureEmptyTitle => 'Let\'s try that again';

  @override
  String get firstCaptureShortTitle => 'Finish This Recording?';

  @override
  String get firstCaptureShortWarning => 'A few more sentences help Omi understand you. About 30 seconds is ideal.';

  @override
  String get firstCaptureCancelTitle => 'Leave This Recording?';

  @override
  String get firstCaptureCancelWarning =>
      'Going back stops this recording. Keep talking to give Omi a few more sentences.';

  @override
  String get firstCaptureSiriTip => 'Tip: Enable Omi in Shortcuts → Siri.';

  @override
  String get paywallOutlineHeadline => 'No te pierdas ni una palabra nunca más.';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/año',
        'other': '/mes',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/año',
        'other': '/mes',
      },
    );
    return '$days días gratis, después $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Graba tus llamadas telefónicas con Omi';

  @override
  String get paywallTrialHeadline => 'Así funciona tu prueba gratuita.';

  @override
  String get paywallTrialSlideSummariesTitle => 'Resúmenes Unlimited, siempre abiertos con Pro';

  @override
  String get paywallTrialSlideSummariesBody =>
      'Cada conversación se convierte en un resumen claro con los próximos pasos, para que nada se te escape.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'Transcipción de primera clase';

  @override
  String get paywallTrialChipDetails => 'Captura más detalles';

  @override
  String get paywallTrialChipSpeakers => 'Distingue a los oradores';

  @override
  String get paywallTrialChipNoise => 'Funciona en entornos ruidosos';

  @override
  String get paywallTrialChipAccents => 'Maneja acentos';

  @override
  String get paywallTrialChipJargon => 'Conoce tu jerga y nombres';

  @override
  String get paywallTrialSlideSpeakersTitle => 'Nombres de oradores, detectados automáticamente';

  @override
  String get paywallTrialSlideAskTitle => '1.000 preguntas al mes, sobre todas tus conversaciones';

  @override
  String get paywallTrialBubbleFollowUp => 'Redacta un correo de seguimiento de esta reunión.';

  @override
  String get paywallTrialBubbleConflicts => '¿Algún conflicto con lo que dijo John el martes?';

  @override
  String get paywallTrialBubbleBlockers => 'Encuentra cualquier cosa que pueda ralentizarnos.';

  @override
  String get paywallTrialSlideAppsTitle => 'Funciona con tus aplicaciones favoritas';

  @override
  String get paywallTrialTodayTitle => 'Hoy';

  @override
  String get paywallTrialTodayBody => 'Todo en Pro está desbloqueado.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days días gratis';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days días de Omi Pro, por nuestra cuenta.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return 'En $days días';
  }

  @override
  String get paywallTrialEndsBody => 'La prueba termina. Se te cobrará a menos que canceles.';

  @override
  String get paywallTrialFeatureModels => 'Los últimos modelos de IA';

  @override
  String get paywallTrialProofLabel => 'Lo que dice la gente';

  @override
  String get paywallTrialFeatureAsk => '1.000 preguntas a Omi al mes';

  @override
  String get paywallTrialBilledMonthly => 'Facturado mensualmente';

  @override
  String get paywallTrialBilledYearly => 'Facturado anualmente';

  @override
  String paywallTrialCta(String price) {
    return 'Empezar por $price';
  }

  @override
  String get paywallTrialCodeHint => '¿Tienes un código de Omi Pro? Agrégalo en la siguiente pantalla.';

  @override
  String get paywallTrialCancelNote => 'Cancela en cualquier momento. Sin cargos ni penalizaciones.';

  @override
  String get paywallMonthlyFallbackTitle => '¿Aún no te decides por un año?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'Empieza con el plan mensual. Los mismos $days días gratis, después $price al mes. Cancela cuando quieras.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'Prueba el mensual gratis';

  @override
  String paywallTrialStarted(int days) {
    return 'Tu prueba gratuita de $days días de Omi Pro ha comenzado.';
  }

  @override
  String get paywallCancelAnytime => 'Cancela cuando quieras.';

  @override
  String get connectAnAgent => 'Conectar un agente';

  @override
  String syncCardSyncingAmount(String amount) {
    return 'Sincronizando $amount de audio';
  }

  @override
  String get syncCardSyncingTitle => 'Sincronizando tus grabaciones';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Descargando desde tu Omi · $done de $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'Subiendo · $done de $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount listos para sincronizar';
  }

  @override
  String get syncDetailsTitle => 'Detalles de sincronización';

  @override
  String get syncDetailsRightNow => 'Ahora mismo';

  @override
  String get syncDetailsYourOmi => 'Tu Omi';

  @override
  String get syncDetailsTransferSpeed => 'Velocidad de transferencia';

  @override
  String get syncDetailsWaitingOnOmi => 'Esperando a tu Omi';

  @override
  String get syncDetailsWaitingOnPhone => 'Esperando a este teléfono';

  @override
  String get syncDetailsTranscribing => 'Transcribiendo';

  @override
  String get syncDetailsAudioFiles => 'Archivos de audio';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'Archivos subidos pendientes de resultados';

  @override
  String get syncDetailsCopy => 'Copiar detalles para soporte';

  @override
  String get chatAppsChannelPlanRequired => 'Disponible en Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app está completo';
  }

  @override
  String get chatAppsJoinWaitlist => 'Unirme a la lista de espera';

  @override
  String get chatAppsOnWaitlist => 'Estás en la lista de espera';

  @override
  String get chatAppsWaitlistJoined => 'Estás en la lista de espera. Te avisaremos cuando haya sitio.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'Todo listo, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'Almuerzo con Sam, que se muda a Lisboa en junio. Quieres enviar la presentación a tu equipo antes del viernes y comprar leche de camino a casa.';

  @override
  String get onboardingActDemoTask1 => 'Enviar la presentación al equipo antes del viernes';

  @override
  String get onboardingActDemoTask2 => 'Comprar leche de camino a casa';

  @override
  String get onboardingActDemoTitle => 'Comida con Sam';

  @override
  String get onboardingActDictateBody => 'Dilo a tu manera. Omi se encarga del resto.';

  @override
  String get onboardingActDictateBodyOmi => 'Solo habla. Tu Omi te escucha.';

  @override
  String get onboardingActDictateExample =>
      '¡Acabo de comer con Sam, se muda a Lisboa en junio! Recuérdame enviar la presentación al equipo antes del viernes y comprar leche de camino a casa.';

  @override
  String get onboardingActDictateHint => 'Toca el check cuando termines';

  @override
  String get onboardingActDictateTitle => 'Cuéntale a Omi tu día';

  @override
  String get onboardingActIntro => 'Probemos Omi.';

  @override
  String get onboardingActJustNow => 'Ahora mismo';

  @override
  String get onboardingActMicAllow => 'Permitir micrófono';

  @override
  String get onboardingActMicBody => 'Para que Omi te escuche cuando le hables.';

  @override
  String get onboardingActMicFallbackBody => 'Tu Omi aún no envía audio. Usa tu teléfono por ahora.';

  @override
  String get onboardingActMicTitle => 'Omi necesita tu micrófono';

  @override
  String get onboardingActNoAudioOmi => 'No se oye tu Omi. Comprueba que esté encendido y cerca.';

  @override
  String get onboardingActNoAudioPhone => 'Aún no te oímos. Prueba a hablar un poco más alto.';

  @override
  String get onboardingActNotesLabel => 'Tu día, resumido';

  @override
  String get onboardingActPhoneMic => 'Micrófono del teléfono';

  @override
  String get onboardingActRateTitle => '¿Te gusta Omi hasta ahora?';

  @override
  String get onboardingActRemembers => 'Omi lo recuerda para que tú no tengas que hacerlo';

  @override
  String get onboardingActSavedToTasks => 'Guardado en tus tareas';

  @override
  String get onboardingActTasksLabel => 'Omi detectó tus pendientes';

  @override
  String get onboardingActWriting => 'Resumiendo…';

  @override
  String get onboardingActYourWords => 'Esto es lo que dijiste';

  @override
  String get onboardingConnectOmi => 'Conecta tu Omi';

  @override
  String get onboardingConnectTapToConnect => 'Toca tu Omi para conectarlo.';

  @override
  String get waitingRoomTitle => 'Para empezar necesitas un Omi';

  @override
  String get waitingRoomBody =>
      'Es un colgante pequeño que llevas puesto. Convierte tus conversaciones en resúmenes y tareas.';

  @override
  String get waitingRoomOrderedTitle => 'Tu Omi está en camino';

  @override
  String get waitingRoomOrderedBody => 'Cuando llegue, vuelve aquí y conéctalo. Tarda más o menos un minuto.';

  @override
  String get waitingRoomArrived => 'Mi Omi ya llegó';

  @override
  String get waitingRoomStepOrdered => 'Pedido hecho';

  @override
  String get waitingRoomTrackOrder => 'Seguir pedido';

  @override
  String get waitingRoomTrackOrderDetail => 'Inicia sesión con el correo que usaste para el pedido';

  @override
  String get onboardingNoOmiYet => '¿Aún no tienes tu Omi?';

  @override
  String get onboardingOmiNotOrdered => 'Aún no lo he pedido';

  @override
  String get onboardingOmiOrdered => 'Ya lo pedí';

  @override
  String get onboardingPermissionTapToFix => 'Toca para solucionarlo';

  @override
  String get onTheWayTitle => 'En camino';

  @override
  String get onTheWayAlmostReady => 'Casi listo';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count grabaciones',
      one: '1 grabación',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'Aún no hay actividad';

  @override
  String get activityNewSemantics => 'Actividad, elementos nuevos';

  @override
  String get activityLoadFailed => 'No se pudo cargar toda tu actividad';

  @override
  String get activityNewItem => 'Nuevo';

  @override
  String get activityNeedsAttention => 'Requiere atención';

  @override
  String get activityRetryAll => 'Reintentar todo';

  @override
  String get activityAttentionStorageUnknownTitle => 'No se puede comprobar el almacenamiento';

  @override
  String get activityAttentionStorageSubtitle => 'Grabaciones en pausa';

  @override
  String get activityAttentionUploadStalledTitle => 'Subida detenida';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count grabaciones en espera',
      one: '1 grabación en espera',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'Volver a generar notas';

  @override
  String get attentionSummaryFailed => 'No se pudo resumir esta conversación';

  @override
  String get activityAttentionSemantics => 'Actividad, requiere atención';

  @override
  String connectAgentLastUsed(String time) {
    return 'Último uso: $time';
  }

  @override
  String get connectAgentDevelopers => 'Claves MCP y API para desarrolladores';

  @override
  String get connectAgentLoadFailed => 'No se pudieron cargar tus conexiones.';

  @override
  String get connectAgentActionFailed => 'Algo salió mal. Inténtalo de nuevo.';

  @override
  String get connectChatGptTitle => 'Conectar ChatGPT';

  @override
  String get connectChatGptStepApprove => 'Toca «Conectar» y luego inicia sesión en Omi';

  @override
  String get connectChatGptStepSend => 'Envía el mensaje que hemos escrito por ti';

  @override
  String get openChatGpt => 'Abrir ChatGPT';

  @override
  String get chatGptConnectedEverywhere => 'Conectado en el teléfono y el ordenador';

  @override
  String get tryAskingChatGpt => 'Prueba a preguntar a ChatGPT';

  @override
  String get tryAskingChatGptFooter => 'Toca una para abrir ChatGPT con la pregunta ya escrita.';

  @override
  String get chatGptExampleMeetings => '¿Qué acordé en las reuniones de ayer?';

  @override
  String get chatGptExampleTasks => 'Convierte mis tareas abiertas de Omi en un plan para esta semana.';

  @override
  String get chatGptExampleGoals => '¿Qué sabe Omi sobre mis objetivos?';

  @override
  String get disconnectChatGpt => 'Desconectar ChatGPT';

  @override
  String get disconnectChatGptQuestion => '¿Desconectar ChatGPT?';

  @override
  String get disconnectChatGptMessage => 'ChatGPT ya no podrá leer tus recuerdos, conversaciones ni tareas de Omi.';

  @override
  String connectAgentNamed(String name) {
    return 'Conectar $name';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'Clave «$name» creada';
  }

  @override
  String get connectAgentPrepareFailed => 'No se pudo crear la clave. Revisa tu conexión e inténtalo de nuevo.';

  @override
  String get copyPrompt => 'Copiar instrucción';

  @override
  String revokeAgentKeyQuestion(String name) {
    return '¿Revocar la clave de $name?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name pierde el acceso a tu memoria de Omi de inmediato.';
  }

  @override
  String get reconnect => 'Volver a conectar';

  @override
  String get chatGptNeedsReconnect => 'Necesita más acceso. Vuelve a conectar para solucionarlo.';

  @override
  String get summaryNotSummarizedYet => 'Aún sin resumir';

  @override
  String get summaryEmptyStateBody =>
      'Omi puede convertir esta conversación en un resumen general, puntos clave y tareas.';

  @override
  String get summaryWithOmi => 'Resumir con Omi';

  @override
  String summaryWithTemplate(String name) {
    return 'Resumir con $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'Usar otra plantilla';

  @override
  String get summaryFromTheTranscript => 'De la transcripción';

  @override
  String get summaryReadFullTranscript => 'Leer transcripción completa';

  @override
  String get summarySheetTitle => 'Resumir con';

  @override
  String get summaryOmiTemplateSubtitle => 'Resumen general, puntos clave y tareas';

  @override
  String get summaryYourTemplates => 'Tus plantillas';

  @override
  String get summarySuggestedTemplates => 'Sugeridas para esta conversación';

  @override
  String get summaryBrowseTemplates => 'Explorar plantillas';

  @override
  String get summaryCreateYourOwn => 'Crear la tuya';

  @override
  String get summaryUseForNewConversations => 'Usar como predeterminado';

  @override
  String get summaryTemplatesLoadFailed => 'No se pudieron cargar tus plantillas. Omi sigue funcionando.';

  @override
  String get summaryNoTemplatesYet => 'Aún no has añadido ninguna plantilla. Explora algunas o crea la tuya.';

  @override
  String summarySummarizingWith(String name) {
    return 'Resumiendo con $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name no pudo terminar';
  }

  @override
  String get summaryTemplateFailedBody => 'La plantilla no devolvió un resumen para esta conversación.';

  @override
  String get summaryWithOmiInstead => 'Resumir con Omi en su lugar';

  @override
  String get summaryBusyTitle => 'Aún en proceso';

  @override
  String get summaryBusyBody =>
      'Omi ya está trabajando en esta conversación. El resumen aparecerá aquí cuando termine.';

  @override
  String get summaryTranscriptionPendingTitle => 'Aún sin transcribir';

  @override
  String get summaryTranscriptionPendingBody => 'El resumen aparecerá cuando la transcripción esté lista.';

  @override
  String get summaryCheckAgain => 'Volver a comprobar';

  @override
  String get summaryLimitTitle => 'Límite de resúmenes alcanzado';

  @override
  String get summaryLimitBody => 'Has regenerado varios resúmenes en la última hora. Inténtalo de nuevo más tarde.';

  @override
  String get summaryFailedTitle => 'No se pudo resumir';

  @override
  String get summaryProviderQuota => 'Recarga tu cuenta con el proveedor de IA o revisa tu cuota.';

  @override
  String get summaryProviderRateLimit =>
      'Tu proveedor de IA está limitando la frecuencia de las solicitudes. Inténtalo más tarde.';

  @override
  String get summaryProviderInvalidKey => 'Actualiza la clave de API de tu proveedor de IA en Ajustes.';

  @override
  String get summaryFailedBody => 'Algo salió mal al resumir esta conversación.';

  @override
  String get noContentToDisplay => 'No hay contenido para mostrar';

  @override
  String get processingTakingLonger => 'Sigue trabajando: esto está tardando más de lo habitual.';

  @override
  String get onDeviceAtCapTitle => 'Has alcanzado el límite de este mes';

  @override
  String get onDeviceAtCapBody => 'Omi sigue grabando. Elige cómo se transcribe el resto del mes.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'Tu uso se restablece el $date.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'Transcribir en este teléfono';

  @override
  String get onDeviceIncluded => 'Incluido';

  @override
  String get onDeviceOptionChargingBody => 'Funciona mientras el teléfono se carga.';

  @override
  String get onDeviceUpgradeBody => 'Mejora a Omi Pro para separar a los hablantes y obtener mayor precisión';

  @override
  String get onDeviceAtCapFooter =>
      'No se pierde nada en ningún caso. Puedes cambiarlo en Configuración › Transcripción.';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'Paso $step de $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi descarga un modelo de voz una sola vez. Después, tus grabaciones se convierten en texto aquí mismo, sin contar para tu uso.';

  @override
  String get onDeviceSpeechModel => 'Modelo de voz';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Descargando por Wi-Fi · $percent %';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'Descargando · $percent %';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'Quedan unos $time';
  }

  @override
  String get onDeviceWaitingForWifi => 'Esperando Wi-Fi';

  @override
  String get onDeviceDownloadFailed => 'La descarga no se completó';

  @override
  String get onDeviceModelNotDownloaded => 'No descargado';

  @override
  String onDeviceModelInstalled(String size) {
    return 'Instalado · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'Aún no disponible en este teléfono';

  @override
  String get onDeviceSetupKeepRecording => 'Sigue grabando mientras se descarga. Nada depende de esto.';

  @override
  String get onDeviceSetupAudioStays => 'El audio se queda en tu teléfono hasta que se transcribe.';

  @override
  String get onDeviceWifiOnly => 'Descargar solo con Wi-Fi';

  @override
  String get onDeviceDownloadModel => 'Descargar modelo de voz';

  @override
  String get onDeviceScheduleTitle => 'Cuándo transcribir';

  @override
  String get onDeviceScheduleHeadline => '¿Cuándo debe transcribir Omi?';

  @override
  String get onDeviceScheduleBody => 'Puedes cambiarlo cuando quieras.';

  @override
  String get onDeviceScheduleCharging => 'Mientras se carga';

  @override
  String get onDeviceScheduleChargingBody =>
      'Las transcripciones aparecen después de conectarlo, normalmente por la noche.';

  @override
  String get onDeviceBatteryAlmostNone => 'Batería: casi nada';

  @override
  String get onDeviceScheduleHours => 'Cada pocas horas';

  @override
  String get onDeviceScheduleHoursBody =>
      'Se pone al día en ráfagas cortas con batería, así que las transcripciones rara vez van más de unas horas atrasadas.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'Batería: aprox. $percent % al día';
  }

  @override
  String get onDeviceScheduleLive => 'Mientras hablas';

  @override
  String get onDeviceScheduleLiveBody => 'Transcribe periódicamente mientras Omi está abierto.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'Batería: aprox. $percent % por hora de conversación';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration pendiente de transcribir';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'Estarán listas cuando conectes el teléfono. La grabación continúa con normalidad.';

  @override
  String get onDeviceQueueHoursBody => 'Omi se pone al día cada pocas horas. La grabación continúa con normalidad.';

  @override
  String get onDeviceQueueLowBatteryBody =>
      'Esperando un cargador porque queda poca batería. La grabación continúa con normalidad.';

  @override
  String get onDeviceTranscribeNow => 'Transcribir ahora';

  @override
  String get onDeviceUsesBattery => 'Usa batería';

  @override
  String get onDeviceTranscribing => 'Transcribiendo…';

  @override
  String get onDeviceWaitingForCharger => 'Esperando cargador';

  @override
  String get onDeviceWaitingToTranscribe => 'Pendiente de transcribir';

  @override
  String get onDeviceWaitingForSetup => 'Guardado, pendiente de configuración';

  @override
  String get onDeviceTranscribedOnIphone => 'Transcrito en este iPhone';

  @override
  String get onDeviceTranscribedOnPhone => 'Transcrito en este teléfono';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'Transcrito y resumido en este iPhone';

  @override
  String get onDeviceSummarizedByCloud => 'Resumido por Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'Por qué se hizo en tu teléfono';

  @override
  String get onDeviceWhyLiveHoursUsed =>
      'Alcanzaste el límite de este mes, así que Omi transcribió esto en tu teléfono.';

  @override
  String get onDeviceWhySavingLiveHours => 'Elegiste transcribir en este teléfono para ahorrar uso.';

  @override
  String get onDeviceWhySummaryOnPhone => 'El resumen también se hizo en este iPhone.';

  @override
  String get onDeviceWhyNoSummary =>
      'No hay resumen porque los resúmenes de las transcripciones hechas en el dispositivo están desactivados.';

  @override
  String get onDeviceWhyCloudTitle => 'Por qué Omi Cloud hizo este resumen';

  @override
  String get onDeviceWhyCloudIphone =>
      'Este iPhone no puede resumir por sí solo (se necesita un iPhone 15 Pro o posterior). La transcripción se hizo en tu teléfono y solo su texto se envió a Omi para resumirlo. No cuenta para tu uso.';

  @override
  String get onDeviceWhyCloudPhone =>
      'Este teléfono no puede resumir por sí solo. La transcripción se hizo en tu teléfono y solo su texto se envió a Omi para resumirlo. No cuenta para tu uso.';

  @override
  String get onDeviceRedoWithCloud => 'Rehacer con Omi Cloud';

  @override
  String get onDeviceRedoHint => 'Mejora a Omi Pro para separar a los hablantes y obtener mayor precisión';

  @override
  String get onDeviceKeepEverything => 'Omitir resúmenes de transcripciones hechas en el dispositivo';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'Las transcripciones hechas en el dispositivo no se resumen automáticamente. Omi puede seguir recibiendo audio de la transcripción en vivo y la sincronización en la nube, y texto cuando chateas, editas o desactivas esta opción.';

  @override
  String get onDeviceAfterLiveHours => 'Cuando alcances tu límite';

  @override
  String get onDeviceWhen => 'Cuándo';

  @override
  String get onDeviceSummaries => 'Resúmenes';

  @override
  String get onDeviceSummariesOnIphone => 'En este iPhone';

  @override
  String get onDeviceSummariesCloud => 'Con Omi Cloud';

  @override
  String get onDeviceSaveLiveHours => 'Transcribir siempre en este teléfono';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'Ahorra tu uso. Sin etiquetas de hablantes.';

  @override
  String get onDeviceOnThisPhone => 'En este teléfono';

  @override
  String get onDeviceAudioWaiting => 'Audio pendiente en el teléfono';

  @override
  String get onDeviceRemoveModel => 'Eliminar modelo de voz';

  @override
  String get onDeviceRemoveModelTitle => '¿Eliminar el modelo de voz?';

  @override
  String get onDeviceRemoveModelMessage =>
      'Las grabaciones esperarán en este teléfono hasta que lo vuelvas a descargar o se restablezca tu uso.';

  @override
  String get onDeviceRemove => 'Eliminar';

  @override
  String get onDeviceFinishSetupTitle => 'Termina la configuración para ver tus transcripciones';

  @override
  String get onDeviceFinishSetupBody =>
      'Has alcanzado el límite de este mes. Omi sigue grabando y guardando audio en tu teléfono. Descarga el modelo de voz y se pondrá al día.';

  @override
  String onDeviceDownloadSize(String size) {
    return 'Descarga de $size';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'Este teléfono aún no puede ejecutar el modelo de voz. El audio permanece guardado hasta que se restablezca tu uso o actualices.';

  @override
  String get onDeviceEntrySubtitle => 'Cuando alcances tu límite, transcribe en este teléfono';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% usado · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% usado · quedan unas $hours horas de grabación · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'Obtén más uso';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'Preparando el habla · $percent %';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'Grabación, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · En espera de transcripción';
  }

  @override
  String get heldAudioLiveTitle => 'Transcripción en la nube en pausa';

  @override
  String get heldAudioLiveBody => 'Has alcanzado el límite de este mes. Omi sigue grabando.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes min grabados desde el límite';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration en espera';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration pendiente de transcribir';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'y $count más',
      one: 'y 1 más',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'Transcribiendo tus grabaciones pendientes';

  @override
  String get processingPaused => 'Procesamiento en pausa. Has alcanzado el límite de este mes.';

  @override
  String get processingStored => 'Tus grabaciones quedan guardadas para más tarde.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, el $percent% del tiempo de este mes.';
  }

  @override
  String get processingNewestFirst =>
      'Procesaremos primero las grabaciones más recientes, hasta donde alcance la cuota. El resto seguirá en espera.';

  @override
  String get processingProgress => 'Procesando tus grabaciones pendientes…';

  @override
  String get waitingForTranscriptionAllowance => 'En espera de cuota de transcripción disponible';

  @override
  String get processingDeferred => 'En espera de procesamiento';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count conversaciones en espera',
      one: '1 conversación en espera',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return 'Se guardaron $saved de $total de audio';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi sigue grabando';

  @override
  String get episodeNow => 'Ahora';

  @override
  String episodeLiveFor(String duration) {
    return 'En directo · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count momentos',
      one: '1 momento',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'Momentos';

  @override
  String get episodeFollowUps => 'Seguimientos';

  @override
  String get episodeOpenTranscript => 'Abrir transcripción';

  @override
  String get episodeSoFar => 'Hasta ahora';

  @override
  String get episodeUpdatedJustNow => 'Actualizado ahora mismo · notas completas al terminar';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return 'Actualizado hace $minutes min · notas completas al terminar';
  }

  @override
  String get episodeNotesUnavailable =>
      'Las notas en directo no se están actualizando. Consulta la transcripción por ahora.';

  @override
  String episodeCaptureFor(String duration) {
    return 'Grabando · $duration';
  }

  @override
  String get episodePrevious => 'Episodio anterior';

  @override
  String captureChunksPending(int pending) {
    return 'Fragmentos pendientes: $pending';
  }

  @override
  String get episodeNotesSoon => 'Las notas aparecen tras los primeros minutos de conversación.';

  @override
  String get episodeWrapUpNow => 'Terminar ahora';

  @override
  String get episodeWrapsUpHint => 'Omi lo termina cuando pasas a otra cosa';

  @override
  String episodeTaskCaptured(String text) {
    return 'Tarea detectada: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'Recordatorio detectado: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'Tarea guardada: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'añadiendo $duration de tu Omi';
  }

  @override
  String get episodeListeningNow => 'Escuchando ahora';

  @override
  String get deviceHeardToday => 'Escuchado hoy';

  @override
  String get deviceToSync => 'por sincronizar';

  @override
  String get deviceRightNow => 'Ahora mismo';

  @override
  String deviceLiveEpisode(String duration) {
    return 'Episodio en directo · $duration';
  }

  @override
  String get deviceCatchingUp => 'Poniéndose al día';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done de $total min';
  }

  @override
  String get deviceControls => 'Controles';

  @override
  String homeBackgroundLine(String items) {
    return 'También: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'Pulsa el botón de tu Omi';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'Una pulsación corta. Luego pregunta lo que quieras.';

  @override
  String get deviceOnboardingAskNowTitle => 'Haz tu pregunta';

  @override
  String get deviceOnboardingAskNowSubtitle => 'Dilo en voz alta. Omi te escucha.';

  @override
  String get deviceOnboardingPressAgainHint => '¿Listo? Pulsa el botón otra vez para enviar.';

  @override
  String trialUpsellTitle(int days) {
    return 'Prueba Omi Pro gratis durante $days días';
  }

  @override
  String get trialUpsellCardNote => 'Añade una tarjeta para empezar. Hoy no pagas nada.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'Después de $days días empieza tu plan de pago al precio de abajo, salvo que canceles antes. Cancela en Configuración > Plan y Uso.';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'Quiero mi prueba de $days días';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'Empieza tu prueba gratis de $days días';
  }

  @override
  String get pairingPowerOnTitle => 'Enciende tu Omi';

  @override
  String get pairingPowerOnSubtitle => 'Pulsa el botón una vez y mantenlo cerca del móvil.';

  @override
  String get walkthroughBackgroundRecordingNote => 'Ya está. Omi seguirá grabando tus conversaciones en segundo plano.';

  @override
  String get noThanks => 'No, gracias';

  @override
  String get recapInTheBackground => 'En segundo plano';

  @override
  String retentionOfferAccept(int percent) {
    return 'Quédate con un $percent% de descuento';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'Quédate y paga $price al mes durante los próximos $months meses.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'Listo. $percent% de descuento los próximos $months meses.';
  }

  @override
  String get othersSpeakerLabel => 'Otros';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'Hecho';

  @override
  String get openLoopAnswerRemind => 'Recuérdamelo más tarde';

  @override
  String get openLoopAnswerDrop => 'Descartar';

  @override
  String get syncRejectionInvalidDate => 'Fecha de grabación no válida';

  @override
  String get syncDeleteKeptUploading => 'Algunas partes aún se están subiendo y se han conservado';

  @override
  String get syncRejectionServer => 'Rechazada por el servidor';

  @override
  String get syncRejectionTooLarge => 'Demasiado grande';

  @override
  String get syncCardUploadsPaused => 'Subidas en pausa un momento. Se reanudarán automáticamente.';

  @override
  String episodeContinues(Object title) {
    return 'Continuación de «$title»';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· desde $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'Las notas comienzan cuando llega la transcripción final.';

  @override
  String livePreviewBehind(Object duration) {
    return 'Transcripción final con unos $duration de retraso';
  }

  @override
  String get livePreviewCatchingUp => 'La transcripción final se está poniendo al día';

  @override
  String get livePreviewNoEngineBody => 'Tus palabras aparecen aquí uno o dos minutos después de decirlas.';

  @override
  String get livePreviewOnPhoneDivider => 'Ahora mismo, en este teléfono';

  @override
  String get livePreviewTurnOnLiveText => 'Activar texto en vivo';

  @override
  String get onTheWayUploadsByItself => 'Se sube solo. Las conversaciones se completan a medida que va llegando.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'Se sube solo cuando vuelvas a tener conexión. Las conversaciones se completan a medida que va llegando.';

  @override
  String get onTheWayDayUploading => 'Subiendo';

  @override
  String get onTheWayDayNext => 'Siguiente';

  @override
  String get onTheWayDayQueued => 'En cola';

  @override
  String get onTheWayNoDate => 'Sin fecha';

  @override
  String get onTheWayFootnote =>
      'Las grabaciones que fallan siguen reintentándose en segundo plano. Todo lo que no podemos transcribir se nos notifica automáticamente.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count grabaciones aún no se han subido. Si las eliminas ahora, las perderás — deja la app abierta para que terminen de subirse.',
      one:
          '1 grabación aún no se ha subido. Si la eliminas ahora, la perderás — deja la app abierta para que termine de subirse.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'Revisa qué ocurrirá con tus datos antes de irte.';

  @override
  String get deletePauseConfirmation => 'Omi está en pausa. Puedes reanudar la grabación cuando quieras.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count grabaciones aún se están procesando. Se conservan en tu cuenta durante ',
      one: '1 grabación aún se está procesando. Se conserva en tu cuenta durante ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days días.',
      one: '1 día.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Tus recuerdos y conversaciones se borrarán después de $days días.',
      one: 'Tus recuerdos y conversaciones se borrarán después de 1 día.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'Tus apps e integraciones se desconectarán de inmediato.';

  @override
  String get deleteSubscriptionImmediately => 'Tu suscripción se cancelará de inmediato.';

  @override
  String get deleteRestoreTitle => 'Tu cuenta está pendiente de eliminación';

  @override
  String get deleteRestoreSubtitle => '¿Has cambiado de opinión? Restaura tu cuenta antes de que se borre.';

  @override
  String get deleteRestoreKeepData => 'Restaura tus recuerdos y conversaciones.';

  @override
  String get deleteRestoreBillingNotice =>
      'Tu suscripción seguirá cancelada. Vuelve a conectar las apps y las integraciones después de restaurar la cuenta.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Te quedan $days días para recuperar tu cuenta.',
      one: 'Te queda 1 día para recuperar tu cuenta.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'Restaurar mi cuenta';

  @override
  String get deleteFinishButton => 'Terminar de eliminar';

  @override
  String get deleteFinishNowButton => 'Borrar mi cuenta ahora';

  @override
  String get deleteFinishNowWarning =>
      'Esto pone fin al plazo de restauración. Tu cuenta y sus grabaciones se borrarán de forma permanente.';

  @override
  String get deleteRestoreLessThanDayRemaining => 'Te queda menos de un día para recuperar tu cuenta.';

  @override
  String get deleteFinishNowTitle => '¿Borrar tu cuenta?';

  @override
  String get syncHealthAlerts => 'Alertas de estado de sincronización';

  @override
  String get syncHealthAlertsDescription => 'Avísame si Omi no ha sincronizado grabaciones durante más de un día';

  @override
  String get syncStallAlertTitle => 'Omi no se está sincronizando';

  @override
  String syncStallAlertBody(int hours) {
    return 'Lleva más de $hours horas sin sincronizarse ninguna grabación de tu Omi. Abre Omi para comprobar la conexión de tu dispositivo.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi no se está sincronizando';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'Ninguna grabación sincronizada durante más de $hours horas';
  }

  @override
  String get yearlySwitchTitle => 'Cambiar a anual';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'Ahorra $amount al año';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'Ahorra $amount al año con el pago anual';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'Anual: $monthly/mes el primer año';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'Facturado anualmente: $price el primer año, después $yearly al año';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'El mismo plan, un solo pago al año';

  @override
  String get yearlySwitchPlanLabel => 'Plan';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price al año';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'Primer año';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/mes, $price al año';
  }

  @override
  String get yearlySwitchDueToday => 'A pagar hoy';

  @override
  String get yearlySwitchRenews => 'Se renueva';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date por $price';
  }

  @override
  String get yearlySwitchCreditNote => 'Incluye crédito por el resto de este mes.';

  @override
  String get yearlySwitchDeclined => 'Pago rechazado. Sigues con el pago mensual.';

  @override
  String get yearlySwitchFailed => 'No se pudo cambiar. Sigues con el pago mensual.';

  @override
  String get yearlySwitchPreviewFailed => 'No se pudo cargar tu precio.';

  @override
  String get yearlySwitchUnavailable => 'El pago anual no está disponible para tu plan ahora mismo.';

  @override
  String get yearlySwitchDoneTitle => 'Ya pagas al año';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'Hoy se cobraron $amount. Se renueva el $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'Envía el mensaje desde $app. Esta pantalla se actualiza en cuanto Omi lo recibe.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'Obtén un código nuevo y envíalo desde $app.';
  }

  @override
  String get episodeWritingNotes => 'Escribiendo notas…';

  @override
  String get homeStepTranscribing => 'Transcribiendo…';

  @override
  String get episodeWritingNotesDetail => 'Primero terminamos la transcripción. Puedes salir de esta página.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'Cubre hasta las $time · notas completas al terminar';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'Transcrito hasta las $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return '$duration guardados';
  }

  @override
  String get liveAudioSavedDetail => 'Los hablantes y la transcripción final aparecerán aquí a medida que se suba.';

  @override
  String get searchNoiseFilter => 'Clips cortos';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count conversaciones',
      one: '1 conversación',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count lugares',
      one: '1 lugar',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'Ver los $count';
  }

  @override
  String get reviewChangeSeeEvidence => 'Ver evidencia';

  @override
  String get reviewChangeViewTask => 'Ver tarea';

  @override
  String get dreamReportShadowBanner =>
      'Modo de vista previa: Dream muestra lo que cambiaría, pero por ahora no se modifica nada en tu cuenta.';

  @override
  String dreamReportStats(int records, int tokens) {
    return 'Se leyeron $records elementos · $tokens tokens';
  }

  @override
  String get dreamReportFeedback => 'Informado al equipo de Omi';

  @override
  String dreamReportPasses(int count, int limit) {
    return '$count de $limit ejecuciones hoy';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count cambios en espera',
      one: '1 cambio en espera',
      zero: 'Sin cambios en espera',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count cambios anteriores omitidos',
      one: '1 cambio anterior omitido',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count informes retenidos por privacidad',
      one: '1 informe retenido por privacidad',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → teléfono';

  @override
  String get syncStepLabelUpload => 'Subida';

  @override
  String get syncStepLabelTranscribe => 'Transcribir';

  @override
  String get syncDetailsForSupport => 'Para soporte';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'Se redactan en tu teléfono mientras hablas. Las notas completas llegan con la transcripción final.';

  @override
  String get episodeOnThisPhone => 'En este teléfono';

  @override
  String get livePreviewNoEngineTitle => 'Grabando de forma segura';

  @override
  String get onTheWayDetailsForSupport => 'Detalles para soporte';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count clips cortos ocultos',
      one: '1 clip corto oculto',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'Mostrar';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ocultar $count clips cortos',
      one: 'Ocultar 1 clip corto',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'Aplicar a toda la grabación';

  @override
  String get speakerSelectionChanged => 'El hablante cambió. Selecciona las líneas de nuevo.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'La grabación es demasiado grande. Selecciona menos líneas de una conversación.',
        'partial': 'Se guardaron algunas líneas. Selecciona las restantes e inténtalo de nuevo.',
        'other': 'Se guardaron algunas líneas. Selecciona las restantes e inténtalo de nuevo.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Se renombraron $count líneas solo en las conversaciones disponibles.',
      one: 'Se renombraron 1 líneas solo en las conversaciones disponibles.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'Otras líneas de esta voz (cobertura de la grabación sin confirmar)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'Terminando…';

  @override
  String get buildAndShareApp => 'Construye y comparte tu propia app';

  @override
  String get membersAndCounting => '8000+ miembros y contando.';

  @override
  String get privacyIntro =>
      'En Omi, nos comprometemos a proteger tu privacidad. Esta página te permite controlar cómo se guardan y usan tus datos.';

  @override
  String get dataProtectionDesc => 'Tus datos están protegidos por encriptación fuerte por defecto.';

  @override
  String get transcriptionConfig => 'Configurar proveedor STT';

  @override
  String get importDataConfig => 'Importar datos de otras fuentes';

  @override
  String get understandingSubtitle => 'Palabras entendidas de tus conversaciones.';

  @override
  String get rememberingSubtitle => 'Hechos y detalles recordados para ti.';

  @override
  String get debugLogsDesc => 'Ayuda a diagnosticar problemas';

  @override
  String get deleteKnowledgeGraphMessage =>
      'Esto borrará todos los datos derivados del gráfico (nodos y conexiones). Tus recuerdos originales se mantienen seguros.';

  @override
  String get deleteKnowledgeGraphDesc => 'Eliminar todos los nodos y conexiones';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'A medida que nuestro modelo mejora, podemos ofrecer mejores transcripciones.';

  @override
  String get bestInClassTranscription => 'Transcripción de primera clase';

  @override
  String get optimizedForConversation => 'Optimizado para conversaciones';

  @override
  String get highAccuracy => 'Alta precisión';

  @override
  String get privacyFirst => 'Privacidad primero';

  @override
  String get keepGoing => 'Sigue así';

  @override
  String get personalGrowthJourney => 'Tu viaje de crecimiento personal con IA que escucha cada palabra tuya.';

  @override
  String get memoryAllowUse => 'Permitir uso';

  @override
  String get memoryDontUse => 'No usar';

  @override
  String get alwaysInContext => 'Siempre en contexto';

  @override
  String get firmwareBatteryAbove15 => 'Batería superior al 15%';

  @override
  String get configureSttProvider => 'Configurar proveedor STT';

  @override
  String get clearAllNodesAndConnections => 'Borrar todos los nodos y conexiones';

  @override
  String get welcomeToOmiDescription =>
      '¡Bienvenido a Omi! Tu compañero de IA está listo para ayudarte con conversaciones, tareas y más.';

  @override
  String get conversationsProcessedAutomatically => 'Las conversaciones se procesan automáticamente';

  @override
  String get getInsightsInstantly => 'Obtén información y resúmenes al instante';

  @override
  String get dailyScoreDescription => 'Una puntuación para ayudarte\na enfocarte mejor en la ejecución.';

  @override
  String get startConversation => 'Comienza una conversación y deja que la magia comience';

  @override
  String get wearableAiCompanion => 'Compañero de IA portátil';

  @override
  String get organizeAndControlMemories => 'Organiza y controla tus recuerdos';

  @override
  String get setAllMemoriesToPrivate => 'Establecer todos los recuerdos como privados';

  @override
  String get setAllMemoriesToPublic => 'Establecer todos los recuerdos como públicos';

  @override
  String get selectPreferredLanguageForBestExperience => 'Seleccione su idioma preferido para la mejor experiencia Omi';

  @override
  String get enableFeaturesForBestExperience => 'Active funciones para la mejor experiencia Omi en su dispositivo.';

  @override
  String get deliveryTimeDescription => 'Cuándo recibir tu resumen diario';

  @override
  String get configureSTTProvider => 'Configurar proveedor de STT';

  @override
  String get setConversationEndDescription => 'Establece cuándo finalizan automáticamente las conversaciones';

  @override
  String get clearNodesDescription => 'Borrar todos los nodos y conexiones';

  @override
  String get deleteKnowledgeGraphWarning =>
      'Esto eliminará todos los datos del gráfico de conocimiento derivados. Tus recuerdos originales permanecen seguros.';

  @override
  String get createAndShareYourApp => 'Crea y comparte tu aplicación';

  @override
  String get e2eeDescription =>
      'El cifrado de extremo a extremo es el estándar de oro para la privacidad. Cuando está habilitado, tus datos se cifran en tu dispositivo antes de enviarse a nuestros servidores. Esto significa que nadie, ni siquiera Omi, puede acceder a tu contenido.';

  @override
  String get secureEncryptionDescription =>
      'Tus datos se cifran con una clave única para ti en nuestros servidores, alojados en Google Cloud. Esto significa que tu contenido sin procesar es inaccesible para cualquier persona, incluido el personal de Omi o Google, directamente desde la base de datos.';

  @override
  String get e2eeCardDescription =>
      'Activa para máxima seguridad donde solo tú puedes acceder a tus datos. Toca para saber más.';

  @override
  String get yourOmiUnleashed => 'Tu Omi, liberado. Hazte ilimitado para posibilidades infinitas.';

  @override
  String get privacyIntroText =>
      'En Omi, nos tomamos tu privacidad muy en serio. Queremos ser transparentes sobre los datos que recopilamos y cómo los usamos para mejorar nuestro producto. Esto es lo que necesitas saber:';

  @override
  String get commitmentText =>
      'Nos comprometemos a usar los datos que recopilamos solo para hacer de Omi un mejor producto para ti. Tu privacidad y confianza son primordiales para nosotros.';

  @override
  String get thankYouText =>
      'Gracias por ser un usuario valioso de Omi. Si tienes alguna pregunta o inquietud, no dudes en contactarnos en team@basedhardware.com.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'Esto eliminará todos los datos derivados del grafo de conocimiento (nodos y conexiones). Tus recuerdos originales permanecerán seguros. El grafo se reconstruirá con el tiempo o en la próxima solicitud.';

  @override
  String get howPeopleWorks =>
      'Una vez creada una persona, puedes ir a la transcripción de una conversación y asignarle sus segmentos correspondientes, ¡así Omi también podrá reconocer su voz!';

  @override
  String get buildAndShareYourCustomApp => 'Crea y comparte tu aplicación personalizada';

  @override
  String get onboardingChooseYourPreference => 'Elige tu preferencia';

  @override
  String get onboardingGrantRequiredAccess => 'Conceder acceso requerido';

  @override
  String get apiEnvironmentDescription => 'Elige a qué servidor conectarte';

  @override
  String get phoneCallsUpsellFeature4 => 'Tus llamadas se mantienen privadas y seguras';

  @override
  String get omisStorageDesc =>
      'Cuando tu Omi no está conectado a tu teléfono, almacena el audio localmente en su memoria integrada. Nunca perderás una grabación.';

  @override
  String get permissionsSetupDescription => 'Activa algunos permisos para que Omi pueda hacer su magia.';

  @override
  String get architectSubtitle => 'IA avanzada — miles de chats + automatizaciones de agente';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current de $total';
  }

  @override
  String get newestFirst => 'Más recientes primero';

  @override
  String get backgroundModeNote => 'Por ahora solo funciona con dispositivos Omi y se mejora continuamente.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'No capturado ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'Una revisión rápida de las voces de los últimos dos días';

  @override
  String transcriptionsPendingCount(int count) {
    return 'Transcripciones pendientes $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi no está enviando audio — toca para volver a conectar';

  @override
  String get capturePendantDisconnectedDetail =>
      'Tu colgante perdió la conexión con este teléfono. Omi se volverá a conectar solo cuando el colgante esté encendido y cerca. Todo lo grabado antes está a salvo.';

  @override
  String get capturePendantDisconnectedShort => 'Omi se volverá a conectar solo';

  @override
  String pinPersonSubtitle(String name) {
    return 'Conserva a $name y cuenta con que aparezca en tus conversaciones';
  }

  @override
  String get pinPersonHonestLine => 'Omi pregunta antes de asociar voces parecidas.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return 'Sí aumenta la confianza en $name.';
  }

  @override
  String get localCopiesSection => 'Copias locales';

  @override
  String get forYou => 'Para ti';

  @override
  String get stopThese => 'Dejar de recibir esto';

  @override
  String get addToTasks => 'Añadir a Tareas';

  @override
  String get showInTranscript => 'Mostrar transcripción';

  @override
  String tentativeTaskDueDate(String date) {
    return 'Vence aproximadamente $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'Vencimiento provisional $date';
  }

  @override
  String get openTask => 'Abrir tarea';

  @override
  String get completeTask => 'Completar tarea';

  @override
  String get reopenTask => 'Reabrir tarea';

  @override
  String get addingToTasks => 'Añadiendo a Tareas';

  @override
  String get taskAddedToTasks => 'Tarea creada';

  @override
  String get completedStatus => 'Completado';

  @override
  String get notCompletedStatus => 'Pendiente';

  @override
  String get referralAffiliate => 'Programa de afiliados';

  @override
  String get referralCampaignTerms =>
      'Tus amigos obtienen un 10% de descuento en dispositivos Omi. Las compras de los primeros 2 amigos distintos desbloquean 2 meses de Pro y las de los siguientes 3 amigos distintos, otros 3. Máximo 5 amigos y 5 meses.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months meses de Pro · $count/$target compras';
  }

  @override
  String get referralClaim => 'Reclamar recompensa';

  @override
  String referralClaimed(int months) {
    return '$months meses de Pro reclamados';
  }

  @override
  String get referralRewardPending => 'Tu recompensa se guarda hasta que termine tu suscripción de pago.';

  @override
  String get referralCampaignTitle => 'Recomienda Omi. Consigue Pro gratis.';

  @override
  String get referralCampaignSubtitle => '10% de descuento en Omi para ellos. Hasta 5 meses de Pro para ti.';

  @override
  String get referralShareInvite => 'Compartir invitación';

  @override
  String get referralYourRewards => 'Tus recompensas';

  @override
  String get referralRewardFirstTitle => '2 meses de Pro';

  @override
  String get referralRewardFirstDetail => 'Cuando 2 amigos compren Omi';

  @override
  String get referralRewardSecondTitle => '3 meses más';

  @override
  String get referralRewardSecondDetail => 'Cuando 3 amigos más compren';

  @override
  String get referralClaimShort => 'Reclamar';

  @override
  String get paymentDeclinedTitle => 'Tu tarjeta fue rechazada';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'Actualízala o recupera $plan por $price al mes';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'Tu pago anual de $yearly no se pudo cobrar. A partir del $date te pasaremos al plan mensual por $monthly al mes. Actualiza tu tarjeta para seguir con el plan anual o cancela en $settings.';
  }

  @override
  String get monthlyMoveTitle => 'Ahora tienes el plan mensual';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return 'El $date se cobraron $price y el plan se renueva cada mes. Cancela en $settings. Para pedir un reembolso, escribe a $email.';
  }

  @override
  String get trialChargeDeclinedMessage => 'Tu plan de Omi no empezó. Actualiza tu tarjeta para activarlo.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'Actualízala para conservar $plan';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'Actualízala para recuperar $plan';
  }

  @override
  String get hasLinkedTasksLabel => 'Tiene tareas vinculadas';

  @override
  String get hasTasksFilter => 'Con tareas';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'La actualización no se instaló. Tu colgante sigue funcionando con el firmware actual ($version). Contacta con soporte en lugar de volver a intentar la actualización.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'Cambiar a mensual';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price al mes';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'Sustituye el cargo anual pendiente de $yearly. Se renueva cada mes. Cancela cuando quieras.';
  }

  @override
  String get monthlySwitchDeclined => 'Pago rechazado. Tu plan no ha cambiado.';

  @override
  String get monthlySwitchUnavailable => 'El cambio no está disponible ahora mismo. Actualiza tu tarjeta.';

  @override
  String get monthlySwitchDoneTitle => 'Ya pagas al mes';

  @override
  String monthlySwitchDoneBody(String price) {
    return '$price pagados hoy. Se renueva cada mes.';
  }

  @override
  String get processingDeleteScopeChanged => 'La lista de procesamiento ha cambiado. Revísala e inténtalo de nuevo.';

  @override
  String get syncTooOldExplanation =>
      'This recording is older than Omi\'s sync window, so Omi can\'t transcribe it. Download the audio to keep it, then delete it here.';

  @override
  String freeMinutesUsedTitle(int used, int limit) {
    final intl.NumberFormat usedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String usedString = usedNumberFormat.format(used);
    final intl.NumberFormat limitNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String limitString = limitNumberFormat.format(limit);

    String _temp0 = intl.Intl.pluralLogic(
      limit,
      locale: localeName,
      other: '$limitString minutos gratis',
      one: '$limitString minuto gratis',
    );
    return '$usedString de $_temp0 usados';
  }

  @override
  String freeMinutesResets(String date) {
    return 'Se renueva el $date';
  }

  @override
  String get freeCapBody => 'Tu transcripción gratuita en la nube está en pausa.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'Transcripción en la nube ilimitada';

  @override
  String get freeCapProAccuracy => 'La mejor precisión';

  @override
  String get freeCapProWaiting => 'Transcribe tus grabaciones en espera';

  @override
  String get planChoiceRowTitle => 'Elige cómo seguir transcribiendo';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro o en este teléfono';

  @override
  String get freeCapPhoneSubtitle => 'Gratis. Se mantiene hasta que vuelvas a cambiar.';

  @override
  String get transcribingOnThisPhone => 'Transcribiendo en este teléfono';

  @override
  String get getPro => 'Obtener Pro';

  @override
  String get unlock => 'Desbloquear';

  @override
  String get transcribeWith => 'Transcribir con';

  @override
  String get omiCloud => 'Nube de Omi';

  @override
  String get thisPhone => 'Este teléfono';

  @override
  String get onDeviceReady => 'Listo';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return 'Quedan $left de $limit min · se renueva el $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return '$minutes minutos en la nube disponibles';
  }

  @override
  String get switchBack => 'Volver';

  @override
  String get setUpThisPhone => 'Configurar este teléfono';

  @override
  String get speechRecognition => 'Reconocimiento de voz';

  @override
  String get audioStaysOnPhone => 'El audio se queda en tu teléfono';

  @override
  String onDeviceModelDownloadSize(int size) {
    return 'Descarga de $size MB';
  }

  @override
  String get downloadNow => 'Descargar ahora';

  @override
  String get onWifiLater => 'Luego con Wi-Fi';

  @override
  String get conversationWritingSummary => 'Escribiendo tu resumen…';

  @override
  String get onTheWayServerWork => 'Trabajo indicado por el servidor';

  @override
  String get finishNothingToProcess => 'Todavía no hay nada que procesar.';

  @override
  String get finishStillProcessing => 'Todavía se está procesando. Aparecerá en Inicio.';

  @override
  String get finishBackToHome => 'Volver a Inicio';

  @override
  String get conversationSummaryWhenItEnds => 'Resumen cuando termine esta conversación';

  @override
  String get deviceUploadsWaitingOnServer => 'Subidas pendientes en el servidor';

  @override
  String get syncSectionUploaded => 'Subidas';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'Tu audio está seguro en tu dispositivo o teléfono';

  @override
  String conversationSummaryThrough(String time) {
    return 'Resumen hasta las $time';
  }

  @override
  String get conversationRecentTranscript => 'Transcripción reciente';

  @override
  String get finishAlreadySaved => 'Ya se guardó. Está en Inicio.';

  @override
  String get finishAudioNotReceived => 'El audio todavía está en camino.';

  @override
  String get finishFailedOffline => 'No se completó. Tu audio está a salvo.';

  @override
  String get finishFailed => 'No se completó. Tu audio está a salvo.';

  @override
  String get micBlockedCannotRecord => 'Permite el acceso al micrófono para grabar.';

  @override
  String get couldNotStartRecording => 'No se pudo iniciar la grabación.';

  @override
  String get restorePurchasesFailed => 'No se pudo verificar tu plan.';

  @override
  String get firmwareCheckFailed => 'No se pudo comprobar si hay actualizaciones.';

  @override
  String get conversationStillPublic => 'Sigue compartida por enlace.';

  @override
  String get goalSaveFailed => 'No se pudo guardar tu objetivo.';

  @override
  String get goalDeleteFailed => 'No se pudo eliminar. El objetivo se restauró.';

  @override
  String get goalsLoadFailed => 'No se pudieron cargar tus objetivos.';

  @override
  String get missingTargetEndedRecording => 'Esa grabación ya terminó.';

  @override
  String get missingTargetMemory => 'Ese recuerdo ya no existe.';

  @override
  String get missingTargetTask => 'Esa tarea ya no existe.';

  @override
  String get missingTargetConversation => 'No se pudo abrir esta conversación.';

  @override
  String get couldNotRefreshConversations => 'No se pudo actualizar.';

  @override
  String get connectDeviceForOfflineSync => 'Conecta tu Omi para sincronizar.';

  @override
  String get useDifferentAccountMessage =>
      'Se cerrará tu sesión y la configuración de Omi de este teléfono se restablecerá.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'No se encontraron las gafas. ¿Están encendidas?';

  @override
  String get couldNotMoveTask => 'No se pudo mover la tarea.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Eliminado. Se conservaron $count tareas bloqueadas.',
      one: 'Eliminado. Se conservó 1 tarea bloqueada.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'No se pudo guardar el cambio.';

  @override
  String get couldNotLoadNotificationSettings => 'No se pudo cargar tu configuración.';

  @override
  String get waitForOmiToFinish => 'Espera a que Omi termine.';

  @override
  String get voiceNoteTooShort => 'Demasiado corto. Mantén pulsado para grabar.';

  @override
  String get submitAppMissingFields =>
      'Agrega un nombre, una descripción, una imagen, una categoría y una capacidad para enviar.';

  @override
  String get appSetupNotFinished => 'La configuración aún no se ha completado.';

  @override
  String get finishNothingKeptTitle => 'Nada que conservar';

  @override
  String get submitAppFinishDetails => 'Completa los detalles de capacidad y precio de arriba para enviar.';

  @override
  String get finishNothingNew => 'Aún no hay nada nuevo.';

  @override
  String get takingLongerThanUsual => 'Está tardando más de lo habitual. Estará en Inicio.';

  @override
  String get couldNotCheckOnIt => 'No se pudo comprobar. Inténtalo de nuevo.';

  @override
  String get upgradeToOpenThisOne => 'Mejora tu plan para abrir esta.';

  @override
  String get missingTargetConversationGone => 'Esa conversación se eliminó.';

  @override
  String get cantConnectRightNow => 'No se puede conectar ahora mismo.';

  @override
  String get loadOlderFailed => 'No se pudieron cargar los anteriores. Toca para reintentar.';

  @override
  String listeningWithDuration(String duration) {
    return 'Escuchando · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'Espera a que termine para cambiarlo.';

  @override
  String get finishedSummaryReady => 'Resumen listo';

  @override
  String get writingSummaryStatus => 'Escribiendo el resumen…';

  @override
  String get stillWorkingOnIt => 'Sigue trabajando en ello.';

  @override
  String get deviceReadyToUse => 'Listo para usar';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'El firmware de tu dispositivo es demasiado antiguo para esta actualización. Contacta con el soporte para que te ayude a actualizar el dispositivo.';

  @override
  String get firmwareUpdateAppRequired =>
      'Esta actualización del firmware necesita una versión más reciente de la app Omi. Actualiza la app desde tu tienda de aplicaciones y vuelve a comprobarlo.';

  @override
  String get quietPayerTitle => 'Sin grabaciones en 5 días';

  @override
  String get quietPayerMessage => 'Revisa tu Omi.';

  @override
  String get quietPayerCheck => 'Revisar';

  @override
  String get playManageSubscription => 'Gestionar suscripción';

  @override
  String get playBilledByGoogle => 'Facturado por Google Play';

  @override
  String get playPurchasePending => 'Tu pago está pendiente. Omi Pro empezará cuando Google Play lo confirme.';

  @override
  String get playRestoreOtherSignIn =>
      'Tu Omi Pro está en otra cuenta. Inicia sesión con la cuenta que usaste para comprarlo o contacta con soporte.';

  @override
  String get playRestoreUnavailable => 'No pudimos verificar tu compra. Inténtalo de nuevo o contacta con soporte.';

  @override
  String get playRestoreSwitch => 'Cambiar de cuenta';

  @override
  String get playRestoreSupport => 'Contactar con soporte';

  @override
  String get playPurchaseOtherAccount => 'Esta compra de Google Play pertenece a otra cuenta de Omi.';

  @override
  String get playPurchaseNotConfirmed =>
      'Aún no pudimos confirmar tu compra. Lo intentaremos de nuevo automáticamente.';

  @override
  String get playRenewalTerms =>
      'Se renueva automáticamente al precio indicado hasta que lo canceles. Gestiónalo o cancélalo cuando quieras en Google Play.';

  @override
  String get playPaidAppUnavailable => 'No disponible en Android';

  @override
  String get pageNotAvailableInApp => 'Esta página no está disponible en la app.';

  @override
  String get shopOrderPlacedCheckEmail => 'Pedido realizado. Revisa tu correo para ver la confirmación.';

  @override
  String get prepaidCodeOnlyEntry => 'Canjear un código de prepago';

  @override
  String get prepaidCodeOnlyDiscountError => 'Aquí solo se pueden canjear códigos pagados por completo por adelantado.';

  @override
  String get prepaidCodeEntry => '¿Tienes un código?';

  @override
  String get prepaidCodeTitle => 'Canjear un código';

  @override
  String get prepaidCodeFieldHint => 'Introduce tu código';

  @override
  String get prepaidCodeRedeem => 'Canjear';

  @override
  String get prepaidCodeRedeemed => 'Código canjeado';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'Este código no es válido. Revísalo e inténtalo de nuevo.',
        'used': 'Este código ya se ha usado.',
        'expired': 'Este código ha caducado.',
        'hasPlan': 'Ya tienes un plan. Tu código no se ha usado. Canjéalo cuando termine tu plan.',
        'notPrepaid': 'Este código no se puede canjear aquí. Úsalo cuando elijas un plan.',
        'notEligible': 'Este código no se puede usar en esta cuenta.',
        'rateLimited': 'Demasiados intentos. Inténtalo más tarde.',
        'other': 'Algo salió mal. Inténtalo de nuevo.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'Se factura a través de omi.me. Cancélalo aquí cuando quieras.';

  @override
  String get playStripeBilledOnWebShort => 'Se factura a través de omi.me.';

  @override
  String playStripePlanPaused(String plan) {
    return 'Tu plan $plan está en pausa.';
  }

  @override
  String get firmwareNewestSupportedForDevice =>
      'Tu dispositivo ya está en la versión de firmware compatible más reciente';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'Sincroniza tus grabaciones primero';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'Algunas grabaciones siguen en tu dispositivo. Deja que terminen de sincronizarse con tu teléfono y luego inicia la actualización.';

  @override
  String get deleteFromServerTitle => '¿Eliminar en todas partes?';

  @override
  String get deleteFromServerMessage =>
      'Esta grabación se subió pero aún no se ha transcrito. Al eliminarla también se borra de forma permanente la copia en los servidores de Omi, así que nunca se transcribirá. Esto no se puede deshacer.';

  @override
  String get deletedRecordingAlreadyTranscribed => 'Ya se transcribió. Elimina su conversación para quitarla.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'Esta grabación se seguirá procesando. Puedes eliminar la conversación cuando aparezca.';

  @override
  String get deleteRecordingKeepsConversation =>
      'Al eliminar aquí, se borra la copia del teléfono. Se conservan las conversaciones de las grabaciones ya transcritas.';

  @override
  String get batteryRestartToRefresh => 'Reinicia Omi para actualizar';

  @override
  String get transcriptHoldLineHint => 'Mantén pulsada una línea para poner nombre a quien habla.';

  @override
  String get experimentalDesign => 'Diseño experimental';

  @override
  String get experimentalDesignDescription => 'Prueba el nuevo diseño antes de su lanzamiento.';

  @override
  String get endConversationShort => 'Finalizar';

  @override
  String get storageUploadedTitle => 'Ya subido';

  @override
  String get storageUploadedSubtitle => 'Transcrito. Si eliminas la copia del teléfono, no perderás nada.';

  @override
  String get storageFreeUpSpace => 'Liberar espacio';

  @override
  String get storageNotUploadedTitle => 'Aún no subido';

  @override
  String get storageNotUploadedWarning => 'Si lo eliminas, este audio se pierde para siempre.';

  @override
  String get storageDeleteEverything => 'Eliminar todo';

  @override
  String storageFreeUpTitle(String duration) {
    return '¿Liberar $duration?';
  }

  @override
  String get storageFreeUpMessage =>
      'Elimina la copia de este teléfono del audio ya transcrito. Tus conversaciones se conservan.';

  @override
  String get storageDeletePendingMessage =>
      'Este audio no se ha subido, así que no se puede recuperar. La sincronización se pausa mientras se elimina.';

  @override
  String storageDeleteAllTitle(String duration) {
    return '¿Eliminar todos los $duration de audio?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'Incluye $duration que no se ha subido y no se puede recuperar. La sincronización se pausa mientras se elimina.';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'Elimina todas las grabaciones guardadas en este teléfono. Tus conversaciones se conservan.';

  @override
  String get storageClearStopping => 'Deteniendo la sincronización…';

  @override
  String storageClearDeleting(String progress) {
    return 'Eliminando… $progress';
  }

  @override
  String get storageClearVerifying => 'Comprobando lo que queda…';

  @override
  String storageClearDone(String duration) {
    return 'Se eliminó $duration';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return 'Se eliminó $deleted. No se pudo eliminar $remaining.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration sigue en tu Omi. Conéctalo e inténtalo de nuevo.';
  }

  @override
  String get storageClearFailed => 'No se pudo eliminar. Inténtalo de nuevo.';

  @override
  String get syncDetailsBeingChecked => 'Copias de seguridad de conversaciones guardadas';

  @override
  String get consentPromisesTitle => 'Tus conversaciones siguen siendo tuyas';

  @override
  String get consentPromiseEncrypted => 'Cifradas durante el envío y el almacenamiento.';

  @override
  String get consentPromiseOpenSource => 'Omi es de código abierto, así que cualquiera puede comprobar qué hace.';

  @override
  String get consentPromiseDeleteAnytime => 'Elimina cualquier conversación o todos tus datos en cualquier momento.';

  @override
  String get consentPromiseNoTraining => 'Nuestros socios de IA no entrenan sus modelos con tus conversaciones.';

  @override
  String get permissionPrimingBlocked => 'Esto está desactivado en Ajustes. Actívalo allí para usarlo.';

  @override
  String get permissionPrimingNotificationsTitle => 'Recibe tus seguimientos en cuanto estén listos';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi envía resúmenes de conversaciones, recordatorios de tareas y respuestas de tus aplicaciones. Puedes cambiarlo en cualquier momento en Ajustes.';

  @override
  String get permissionPrimingNotificationsCta => 'Permitir notificaciones';

  @override
  String get permissionPrimingNotificationsSample => 'Tu chat con Sam: 3 seguimientos por enviar';

  @override
  String get permissionPrimingLocationTitle => 'Recuerda dónde ocurrieron las cosas';

  @override
  String get permissionPrimingLocationBody =>
      'Omi usa tu ubicación para registrar dónde ocurrieron tus conversaciones y para dar respuestas locales en el chat (como el clima y lugares cercanos) mediante IA y búsqueda web. Puedes cambiarlo en cualquier momento en Configuración.';

  @override
  String get permissionPrimingLocationCta => 'Permitir ubicación';

  @override
  String get permissionPrimingLocationSample => 'Café con Sam · Centro';

  @override
  String get permissionPrimingBackgroundTitle => 'Mantén Omi activo en segundo plano';

  @override
  String get pairingHavingTrouble => '¿Tienes problemas?';

  @override
  String get pairingHoldCloseTitle => 'Acerca Omi al teléfono';

  @override
  String get pairingLookingForOmi => 'Buscando Omi…';

  @override
  String get pairingConnecting => 'Conectando…';

  @override
  String get pairingConnected => 'Conectado';

  @override
  String get pairingClosedCheckLight => '¿No hay luz? Pulsa el botón una vez para encenderlo.';

  @override
  String get pairingClosedCheckCharge => '¿Sigue sin luz? Cárgalo unos minutos.';

  @override
  String get pairingClosedCheckNear => 'Acerca tu dispositivo al teléfono y vuelve a intentarlo.';

  @override
  String get pairingPickerClosed => 'No se seleccionó ningún dispositivo.';

  @override
  String get pairingReadyTitle => 'Tu Omi está listo';

  @override
  String get firstMemoryListeningDevice => 'Escuchando a través de tu Omi';

  @override
  String get firstMemoryListeningPhone => 'Escuchando a través del teléfono';

  @override
  String get firstMemoryMicrophoneNeeded => 'Omi necesita el micrófono para oírte.';

  @override
  String get firstMemoryAllowMicrophone => 'Permitir micrófono';

  @override
  String get firstMemoryCouldNotStart => 'Omi no pudo empezar a escuchar. Puedes omitirlo por ahora.';

  @override
  String get firstMemoryFreeTalkTitle => 'Cuéntale a Omi cómo te fue esta semana';

  @override
  String get firstMemoryFreeTalkDevice =>
      'Habla sin más. Tu Omi ya te está escuchando, no hace falta pulsar ningún botón.';

  @override
  String get firstMemoryFreeTalkPhone => 'Habla sin más. Por ahora, Omi te escucha a través del teléfono.';

  @override
  String get firstMemoryFreeTalkHints =>
      'Por ejemplo: en qué trabajas, qué te gusta hacer en tu tiempo libre o a quién verás esta semana.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'Tus palabras aparecerán aquí mientras hablas.';

  @override
  String get pairingAddDevice => 'Añadir dispositivo';

  @override
  String get pairingAddDeviceHint =>
      'Enciende el dispositivo y acércalo al teléfono. Luego, toca «Añadir dispositivo».';

  @override
  String get pairingLookingForDevice => 'Buscando tu dispositivo…';

  @override
  String get pairingConnectFailed =>
      'No se pudo conectar. Comprueba que la luz esté roja y que esté junto al teléfono, o elige otro dispositivo.';

  @override
  String get pairingPickerUnavailable => 'No pudimos iniciar la conexión. Inténtalo de nuevo en un momento.';

  @override
  String get pairingSetupFailed =>
      'No se completó la configuración. Mantén el dispositivo cerca del teléfono y vuelve a intentarlo.';

  @override
  String get deviceOnboardingSkipStep => 'Omitir este paso';

  @override
  String get voiceProfileNotesOnTheWay => 'Tus notas van de camino a Inicio';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi está grabando una conversación ahora mismo. Ábrela arriba en Inicio, toca «Terminar conversación» y luego vuelve para enseñarle tu voz a Omi.';

  @override
  String playbackSkipBack(String seconds) {
    return 'Retroceder $seconds segundos';
  }

  @override
  String playbackSkipForward(String seconds) {
    return 'Avanzar $seconds segundos';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'Tiempo de habla $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'Reproducir clip en $time';
  }

  @override
  String get speakerClipStop => 'Detener clip';

  @override
  String playbackSpeedChange(String speed) {
    return 'Cambiar velocidad a $speed';
  }

  @override
  String get deviceCatchUpFromOmi => 'desde tu Omi';

  @override
  String get deviceNotUploading => 'No se está subiendo';

  @override
  String get deviceSafeOnPhone => 'a salvo en este teléfono';

  @override
  String deviceUploadingQueue(String duration) {
    return 'Subiendo $duration';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'Se está transfiriendo el audio de tu Omi a este teléfono. Las conversaciones aparecerán a medida que lleguen.';

  @override
  String get uploadsNotGoingThrough => 'No se completan las subidas';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count grabaciones están a salvo en este teléfono. Omi sigue intentándolo automáticamente.',
      one: '1 grabación está a salvo en este teléfono. Omi sigue intentándolo automáticamente.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'No se pudo subir';

  @override
  String get localAudioKeepRecent => 'Últimos 7 días';

  @override
  String get localAudioKeepAlways => 'Siempre';

  @override
  String get localAudioKeepRecentSubtitle => 'Las conversaciones recientes se reproducen al instante. Hasta 2 GB.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'Todas las grabaciones permanecen en este teléfono.';

  @override
  String get syncCardNoNewRecordings => 'No hay grabaciones nuevas para sincronizar';

  @override
  String get deviceAlsoCatchingUp => 'también se está transfiriendo desde tu Omi';

  @override
  String localAudioKeepDays(int days) {
    return '$days días';
  }

  @override
  String get localAudioKeepUntilDeleted => 'Hasta que lo elimines';

  @override
  String get localAudioKeepCurrentSubtitle => 'Tu ajuste actual. Elige una opción abajo para cambiarlo.';

  @override
  String get localAudioKeepRecentConfirmTitle => '¿Conservar solo los últimos 7 días?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'El audio de hace más de 7 días se eliminará de este teléfono. Tus conversaciones se conservarán, al igual que el audio que Omi guarde en la nube.';

  @override
  String get localAudioKeepRecentConfirmAction => 'Eliminar el audio antiguo';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count grabaciones en espera',
      one: '1 grabación en espera',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'Guardada de forma segura · desbloquea para leer';

  @override
  String get homeLockedSubtitleNoPlans => 'A salvo · procesamiento en pausa';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count notas anteriores',
      one: '1 nota anterior',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'Más de 30 días · no se eliminó';

  @override
  String get olderNotesTitle => 'De hace más de 30 días';

  @override
  String get olderNotesPlan =>
      'El plan gratuito muestra las notas de los últimos 30 días. Pro vuelve a mostrar las anteriores.';

  @override
  String get freeHistoryNoticeTitle => 'Las notas anteriores necesitarán Pro';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'A partir del $date, el plan gratuito muestra las notas de los últimos $days días. Las notas anteriores se ocultan, no se eliminan. Pro vuelve a mostrarlas todas. Puedes exportarlo todo en cualquier momento en Ajustes, en $page.';
  }

  @override
  String olderNotesSafe(String page) {
    return 'No se eliminó nada. Puedes exportarlo todo en Ajustes, en $page.';
  }

  @override
  String get homeTakingLonger => 'Está tardando más de lo habitual';

  @override
  String get homeFinishingOpensWhenReady => 'Se abre en cuanto esté lista';

  @override
  String get activityOnThisPhone => 'En este teléfono';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'No pudimos determinar con qué cuenta se hicieron $count grabaciones en este teléfono. Se quedan en el teléfono.',
      many:
          'No pudimos determinar con qué cuenta se hicieron $count grabaciones en este teléfono. Se quedan en el teléfono.',
      few:
          'No pudimos determinar con qué cuenta se hicieron $count grabaciones en este teléfono. Se quedan en el teléfono.',
      one: 'No pudimos determinar con qué cuenta se hizo $count grabación en este teléfono. Se queda en el teléfono.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count grabaciones, conservadas solo en este teléfono',
      one: '1 grabación, conservada solo en este teléfono',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'Transcribir todo';

  @override
  String homeRowCouldNotFinish(String title) {
    return 'No se pudo completar “$title”';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'No se pudo completar una conversación';

  @override
  String get homeRecordingCouldNotSend => 'No se pudo enviar una grabación';

  @override
  String get cancelCheckMyOmi => 'Revisar mi Omi';

  @override
  String get firstMemoryKeepTalking => 'Sigue hablando…';

  @override
  String get firstMemoryGotYourVoice => 'Ya reconoce tu voz';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/mes';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'Ahorra $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'Guardado. Nueva conversación iniciada.';

  @override
  String get deviceOnboardingDoubleTapMute => 'Silenciar / Reactivar';

  @override
  String get pairingWakeStepPress => 'Mantén pulsado el botón hasta que Omi vibre.';

  @override
  String get pairingWakeStepLight =>
      'Busca una luz roja, fija o intermitente. El rojo indica que está encendido y listo para emparejarse. ¿Ya está roja? Todo listo.';

  @override
  String get pairingWakeStepClose => 'Déjalo junto al teléfono y toca Continuar.';

  @override
  String get pairingChooseDifferentDevice => 'Elegir otro dispositivo';

  @override
  String get pairingStillConnecting =>
      'Sigue conectando… Comprueba que la luz esté roja y que esté justo al lado del teléfono.';

  @override
  String get pairingSwitchingDevice => 'Finalizando esta conexión…';

  @override
  String get pairingHelpTitle => 'Ayuda para emparejar';

  @override
  String get pairingHelpLightTitle => 'Qué significa la luz';

  @override
  String get pairingHelpLightRed => 'Rojo: encendido y listo para emparejarse';

  @override
  String get pairingHelpLightBlinking => 'Rojo intermitente: encendido y esperando a que el teléfono ajuste su reloj';

  @override
  String get pairingHelpLightBlue => 'Azul: conectado al teléfono';

  @override
  String get pairingHelpLightOff => 'Sin luz: está apagado o la batería está vacía. Cárgalo unos minutos.';

  @override
  String get pairingHelpPowerTitle => 'Cómo encenderlo y apagarlo';

  @override
  String get pairingHelpTurnOn => 'Encender: mantén pulsado el botón hasta que Omi vibre.';

  @override
  String get pairingHelpTurnOff => 'Apagar: mantén pulsado el botón durante 3 segundos.';

  @override
  String get pairingHelpWaitAfterOff => '¿Acabas de apagarlo? Espera unos segundos antes de volver a encenderlo.';

  @override
  String get pairingHelpStillTitle => '¿Sigue sin conectar?';

  @override
  String get pairingHelpKeepClose => 'Mantén Omi justo al lado del teléfono y activa el Bluetooth.';

  @override
  String get pairingHelpRestart => 'Apaga Omi y vuelve a encenderlo; después, inténtalo de nuevo.';

  @override
  String get pairingHelpOtherDevices => '¿Usas otro dispositivo? Ver todos los dispositivos compatibles';

  @override
  String get connectClaudeTitle => 'Conectar Claude';

  @override
  String get connectClaudeStepCopy => 'Copiamos el enlace del servidor de Omi';

  @override
  String get connectClaudeStepAdd => 'Pégalo en un conector personalizado';

  @override
  String get connectClaudeStepApprove => 'Toca Añadir y luego Conectar, e inicia sesión en Omi';

  @override
  String get connectClaudeStepRoutine => 'Ponle el nombre Omi y pega lo que hemos copiado';

  @override
  String get connectClaudeStepApi => 'Toca API y luego Crear';

  @override
  String get connectClaudeStepToken => 'Copia el token, vuelve y pégalo';

  @override
  String get connectClaudePasteEmpty => 'No hay nada que pegar. Cópialo primero en Claude.';

  @override
  String get connectClaudeTokenMissing => 'Eso no es el token. Cópialo en Claude y pégalo aquí.';

  @override
  String get connectClaudeRejected => 'Claude no aceptó ese token. Crea uno nuevo en Claude y pégalo.';

  @override
  String get connectClaudeStepLink => 'Toca Listo, copia el enlace de API, vuelve y pégalo';

  @override
  String get connectClaudeLinkMissing => 'Eso no es el enlace de API. Cópialo en Claude y pégalo aquí.';

  @override
  String get connectClaudeOpen => 'Copiar enlace y abrir Claude';

  @override
  String get disconnectClaude => 'Desconectar Claude';

  @override
  String get disconnectClaudeQuestion => '¿Desconectar Claude?';

  @override
  String get disconnectClaudeMessage => 'Claude ya no podrá leer tus recuerdos, conversaciones ni tareas de Omi.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Si Claude te pide un OAuth Client ID, introduce $clientId y deja el client secret en blanco.';
  }

  @override
  String get connectAiPromptGearHint => 'Conecta ChatGPT, Claude o tus agentes cuando quieras desde Configuración.';

  @override
  String get recapNotifyTitle => 'Tu resumen diario está listo';

  @override
  String get recapNotifyBody =>
      'Omi resume tu día: lo más destacado, las decisiones y las tareas. Activa las notificaciones para recibir cada resumen en cuanto esté listo.';

  @override
  String get recapNotifyAllow => 'Activar notificaciones';

  @override
  String get livePreviewLiveTextReason => 'Mira cómo aparecen tus palabras mientras hablas.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'Si empiezas hoy, primer cobro hacia el $date';
  }

  @override
  String get storageDeleteFromPhone => 'Eliminar de este teléfono';

  @override
  String get storageDeleteFromOmi => 'Eliminar de tu Omi';

  @override
  String storageDeletePhoneTitle(String duration) {
    return '¿Eliminar $duration de este teléfono?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return '¿Eliminar $duration de tu Omi?';
  }

  @override
  String get pairingYourDevices => 'Tus dispositivos';

  @override
  String get pairingYourDevicesHint => 'Toca el dispositivo que quieras conectar.';

  @override
  String get pairingDeviceNearby => 'Cerca';

  @override
  String get pairingDeviceNotNearby => 'No está cerca';

  @override
  String get pairingDeviceChecking => 'Comprobando…';

  @override
  String get pairingDeviceCurrent => 'Dispositivo actual';

  @override
  String get pairingDeviceCouldNotConnect => 'No se pudo conectar';

  @override
  String get pairingDeviceOptions => 'Opciones del dispositivo';

  @override
  String get pairingRemoveDevice => 'Eliminar de Omi';

  @override
  String get pairingRemoveDeviceFailed =>
      'No se pudo eliminar este dispositivo. Inténtalo de nuevo o elimínalo en Configuración > Omi > Accesorios.';

  @override
  String get pairingPairNewDevice => 'Emparejar un dispositivo nuevo';

  @override
  String get pairingNewDeviceHint =>
      '¿Ya lo conectaste antes? Elígelo arriba. Para un dispositivo nuevo, enciéndelo y mantenlo cerca de tu teléfono.';

  @override
  String get voiceSetupTitle => 'Enseña a Omi a reconocer voces';

  @override
  String voiceSetupProgress(int done, int total) {
    return '$done/$total hechos';
  }

  @override
  String get voiceSetupReadyTitle => 'El reconocimiento de voz está activado';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Voces que Omi reconoce: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'Tu voz';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi conoce tu voz';

  @override
  String get voiceSetupOwnVoiceTodo => 'Para que Omi no te confunda con otra persona';

  @override
  String get voiceSetupCloudAudio => 'Audio en la nube';

  @override
  String get voiceSetupCloudAudioDone => 'Las grabaciones se guardan para que Omi pueda aprender de ellas';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi aprende cada voz de las grabaciones guardadas';

  @override
  String get voiceSetupRemember => 'Recordar las voces que nombras';

  @override
  String get voiceSetupRememberDone => 'Omi guarda una muestra breve de cada persona que nombras';

  @override
  String get voiceSetupRememberTodo => 'Omi guarda una muestra breve cuando nombras a alguien';

  @override
  String get voiceSetupTurnOn => 'Activar';

  @override
  String get voiceSetupTeach => 'Enseñar a Omi';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'Actívalo para que Omi pueda reconocer a $name la próxima vez.';
  }

  @override
  String get voiceBlockerCloudTitle => 'El audio en la nube está desactivado';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi aprende las voces de las grabaciones guardadas. Activa el audio en la nube para que pueda reconocer a $name.';
  }

  @override
  String get voiceNotSaved => 'Voz no guardada';

  @override
  String get personVoiceSection => 'Voz';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi reconoce la voz de $name';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi está aprendiendo la voz de $name…';
  }

  @override
  String get personVoiceNoSample => 'Aún no hay una muestra de voz';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'Etiqueta a $name en una conversación y Omi guardará una muestra breve de su voz.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'Unos $seconds s más de habla clara de $name bastarán.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi también necesita una muestra de voz de $name. Completa primero la configuración de voz en Personas.';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi también necesita una muestra de voz de $name. Etiqueta a esa persona en una conversación.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'No se pudo eliminar a todos: $deleted/$total eliminados. Inténtalo de nuevo con el resto.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi está grabando una conversación ahora mismo. Termínala y Omi la guardará como siempre; después escuchará tu voz.';

  @override
  String get voiceProfileEndAndTeach => 'Terminar conversación y enseñar';

  @override
  String get voiceProfileOmiPaused => 'Tu Omi está en pausa. Reanuda la grabación para enseñarle tu voz a Omi.';

  @override
  String get voiceProfileCouldNotResume => 'No se pudo reanudar la grabación. Inténtalo de nuevo.';

  @override
  String get voiceProfileCouldNotEnd => 'No se pudo terminar la conversación. Inténtalo de nuevo.';

  @override
  String get voiceSetupReadyEmpty => 'Di el nombre de alguien en una conversación y Omi aprenderá a reconocer su voz';

  @override
  String get storageOnThisPhone => 'En este teléfono';

  @override
  String get storageOnYourOmi => 'En tu Omi';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'En este teléfono $phone · En tu Omi $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return '¿Eliminar $duration de audio?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration en tu teléfono';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi guardó esto en tu teléfono. Tu teléfono lo transcribe gratis mientras se carga.';

  @override
  String get phoneKeptAudioTranscribing => 'Transcribiendo en este teléfono…';

  @override
  String get phoneKeptAudioSettingUp => 'Preparando la transcripción en el teléfono';

  @override
  String get phoneKeptAudioWaitingForWifi => 'Conéctate a Wi-Fi para configurar la transcripción en el teléfono';

  @override
  String get phoneKeptAudioUnsupported =>
      'Este teléfono no puede transcribir en el dispositivo. Mejora a Omi Pro para transcribir en la nube.';

  @override
  String get processOnPhoneNow => 'Transcribir en este teléfono';

  @override
  String get useThisMonthsMinutes => 'Usar los minutos de este mes';

  @override
  String get phoneKeptUploadStarted => 'Subiendo con los minutos de este mes';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration en espera';
  }

  @override
  String get heldAudioWaitingTitle => 'Pendiente de procesar';

  @override
  String get heldAudioWaitingStatus => 'Pendiente de procesar';

  @override
  String get heldAudioKeptNotice => 'Se guarda en tu teléfono. Nuestros servidores lo conservan 60 días.';

  @override
  String get heldAudioUpgradeToProcess => 'Mejora tu plan para procesarlo ahora';

  @override
  String get cloudHeldAudioBody => 'Procesar ahora usa los minutos de este mes, empezando por lo más reciente.';

  @override
  String get cloudHeldAudioProcessing => 'Procesando';

  @override
  String heldProcessStarted(String duration) {
    return 'Procesando $duration';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return 'Procesando $processed. $left no caben en los minutos de este mes.';
  }

  @override
  String get heldProcessNoMinutes => 'No quedan minutos este mes';

  @override
  String get heldProcessNothingWaiting => 'No hay nada esperando para procesar';

  @override
  String get onDeviceChargingOnly => 'Descargar solo mientras se carga';

  @override
  String get onDeviceModelChoice => 'Modelo';

  @override
  String get onDeviceModelChoiceBody => 'Cada modelo admite distintos idiomas. Solo se descarga el que usas.';

  @override
  String get onDeviceModelAuto => 'Automático';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'Automático ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'Elige el modelo según el idioma de transcripción. El tuyo usa $model.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 idiomas europeos, incluidos inglés, español, francés, alemán, italiano, portugués, polaco, neerlandés, ruso y ucraniano.';

  @override
  String get onDeviceModelSenseVoiceBody => 'Chino, cantonés, japonés, coreano e inglés.';

  @override
  String get onDeviceModelWhisperSmallBody => 'Casi 100 idiomas. Úsalo cuando los demás no admitan el tuyo.';

  @override
  String get onDeviceModelWhisperBaseBody => 'Casi 100 idiomas. Es más pequeño y rápido, pero menos preciso.';

  @override
  String get onDeviceModelLowMemory =>
      'Este teléfono tiene menos de 6 GB de memoria, así que usa Whisper base en lugar de los modelos más grandes.';

  @override
  String get onDeviceModelSwitchTitle => '¿Cambiar el modelo de voz?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'El modelo actual se eliminará de este teléfono y se descargará $model ($size).';
  }

  @override
  String get onDeviceModelSwitch => 'Cambiar';

  @override
  String get firmwareBatteryNeedsCharger =>
      'Coloca Omi en su cargador para actualizarlo. Es posible que la lectura de su batería esté desactualizada.';

  @override
  String get pairingDeviceStillConnecting => 'Aún conectándose · mantenlo cerca de tu teléfono';

  @override
  String get pairingDeviceTapToRetry => 'Toca para intentarlo de nuevo';

  @override
  String get pairingStopConnecting => 'Detener conexión';

  @override
  String pairingNotNearbyCount(int count) {
    return 'No están cerca ($count)';
  }

  @override
  String get recapRecordedTitle => 'Grabado';

  @override
  String get recapRecordedExplainer => 'Voz grabada en las conversaciones de este resumen.';

  @override
  String get recapScreenTimeTitle => 'Tiempo de pantalla';

  @override
  String get recapScreenTimeExplainer => 'De Omi para Mac. Las pausas de más de 5 minutos no se cuentan.';

  @override
  String get recapNoMemories => 'No hay recuerdos nuevos en este resumen.';

  @override
  String get recapNoTasks => 'No hay tareas nuevas en este resumen.';

  @override
  String get newOwnerOfferTitle => 'Antes de que te vayas';

  @override
  String get newOwnerOfferSubtitle =>
      'Consigue tu primer año de Omi Pro a un precio exclusivo para nuevos propietarios, solo esta vez.';

  @override
  String get newOwnerOfferPeriod => 'el primer año';

  @override
  String newOwnerOfferThen(String regular) {
    return 'Después, $regular/año. Cancela cuando quieras.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'La oferta termina el $date';
  }

  @override
  String get newOwnerOfferCta => 'Aprovechar oferta';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'Hoy se cobra $price. Se renueva a $regular/año salvo que canceles en Configuración > Plan y Uso.';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Primer año de Pro por $price hasta el $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'Último día de tu precio de nuevo propietario';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'La oferta de $price por tu primer año de Pro termina el $date';
  }

  @override
  String get connectAgentAdd => 'Añadir un agente';

  @override
  String get connectAgentAddTitle => 'Añadir un agente';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, mi asistente…';

  @override
  String get connectAgentAddNameEmpty => 'Introduce un nombre para el agente.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'Usa $max caracteres o menos.';
  }

  @override
  String get connectAgentAddNameReserved => 'Usa un nombre sin “(Omi app)”.';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'Ya has conectado un agente llamado $name. Ábrelo desde la lista.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'Clave copiada. Pégala solo en la bóveda de secretos de tu agente y después vacía el portapapeles.';

  @override
  String get connectAgentCopyKeyQuestion => '¿Copiar la clave directamente?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'Cualquier persona con esta clave podrá leer tus recuerdos y conversaciones de Omi hasta que la revoques. Pégala solo en la bóveda de secretos de $name, nunca en un chat.';
  }

  @override
  String get connectAgentCopyKey => 'Copiar clave';

  @override
  String get connectAgentKeyWhat => 'Clave';

  @override
  String disconnectAgentQuestion(String name) {
    return '¿Desconectar $name?';
  }

  @override
  String get connectMuseStepPrompt => 'Pega el prompt en Muse';

  @override
  String get connectMuseStepClientId => 'Introduce el ID de cliente de Omi';

  @override
  String get connectMuseStepApprove => 'Abre el enlace e inicia sesión en Omi';

  @override
  String get connectMuseCopyClientId => 'Copiar ID de cliente';

  @override
  String get connectMuseClientIdWhat => 'ID de cliente';

  @override
  String get homeAgentCardTitle => 'Conecta a Omi las herramientas de IA que ya usas';

  @override
  String get onboardingAiToolsTitle => '¿Qué IA usas?';

  @override
  String get onboardingAiToolsOther => 'Otro';

  @override
  String get moreAgents => 'Más agentes';

  @override
  String get moreApps => 'Más aplicaciones';

  @override
  String get connectAgentAgents => 'Agentes';

  @override
  String get connectAgentWaitingToConnect => 'Esperando conexión';

  @override
  String get connectAgentLinkOnce => 'El enlace funciona una sola vez y caduca en 1 hora.';

  @override
  String get connectAgentNewLinkShort => 'Nuevo enlace';

  @override
  String get onboardingAiToolsNone => 'No uso herramientas de IA';

  @override
  String get onboardingAiToolsPick => 'Elige una para conectarla a Omi.';

  @override
  String get deviceLinkNotConnected => 'No conectado';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'No conectado desde $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device no está cerca';
  }

  @override
  String get deviceLinkNotNearbyHint => 'Acércalo o revisa que esté cargado';

  @override
  String get yourDaysTitle => 'Tus días';

  @override
  String get yourDaysPreviousWeek => 'Semana anterior';

  @override
  String get yourDaysNextWeek => 'Semana siguiente';

  @override
  String get yourDaysPreviousMonth => 'Mes anterior';

  @override
  String get yourDaysNextMonth => 'Mes siguiente';

  @override
  String get yourDaysLoadFailed => 'No se pudieron cargar tus días';

  @override
  String get yourDaysCountsPartial => 'Puede que falten algunas conversaciones en estos recuentos';

  @override
  String get yourDaysAskAboutWeek => 'Preguntar sobre esta semana';

  @override
  String get yourDaysTodaySoFar => 'Hoy por ahora';

  @override
  String yourDaysRecapTonight(String time) {
    return 'resumen esta noche a las $time';
  }

  @override
  String get yourDaysNoRecapYet => 'Aún no hay resumen';

  @override
  String get yourDaysWriteRecap => 'Escribir resumen';

  @override
  String get yourDaysWriting => 'Escribiendo…';

  @override
  String get yourDaysNothingRecorded => 'Nada grabado';

  @override
  String get yourDaysLight => 'Poco';

  @override
  String get yourDaysBusy => 'Mucho';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count días',
      one: '1 día',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'Resumir estos días';

  @override
  String get yourDaysAsk => 'Preguntar sobre ellos';

  @override
  String get yourDaysSeeConversations => 'Ver conversaciones';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'Resume mis días ($range): qué pasó, qué decidí y qué sigue pendiente.';
  }

  @override
  String get activityLogTitle => 'Registro de actividad';

  @override
  String get activityLogChangesTitle => 'Cambios que hizo Omi';

  @override
  String get activityLogHistoryTitle => 'Historial de procesamiento';

  @override
  String get activityLogHistoryEmpty => 'Nada que mostrar';

  @override
  String get activityLogAllChanges => 'Todos los cambios';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ordenó $count personas',
      one: 'Ordenó 1 persona',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Actualizó $count recuerdos',
      one: 'Actualizó 1 recuerdo',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Actualizó $count tareas',
      one: 'Actualizó 1 tarea',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Corrigió $count ortografías',
      one: 'Corrigió 1 ortografía',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Actualizó $count conversaciones',
      one: 'Actualizó 1 conversación',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Hizo $count cambios',
      one: 'Hizo 1 cambio',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'Grabación · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream ordenó $count personas',
      one: 'Dream ordenó 1 persona',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream hizo $count cambios',
      one: 'Dream hizo 1 cambio',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count grabaciones solo en este teléfono',
      one: '1 grabación solo en este teléfono',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'Envía antes del $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'Toca para volver a intentarlo';

  @override
  String get phoneOnlyRecordingPaused => 'Grabación en pausa';

  @override
  String get phoneOnlySheetTitle => 'Solo en este teléfono';

  @override
  String get phoneOnlySheetBody => 'Omi puede transcribir audio de hasta 60 días de antigüedad.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count días restantes',
      one: '1 día restante',
      zero: 'Último día',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'Transcribir todo';

  @override
  String get phoneOnlyTranscribeBoth => 'Transcribir ambas';

  @override
  String get phoneOnlyRemindLater => 'Recordarme en 3 días';

  @override
  String get phoneOnlySaveAudio => 'Guardar audio';

  @override
  String get phoneOnlySaveAll => 'Guardar todo';

  @override
  String get phoneOnlySaveFailed => 'No se pudo guardar el audio.';

  @override
  String get phoneOnlyTooOld => 'Demasiado antiguo para transcribir';

  @override
  String get yourDaysAskWeekDraft => 'Resume esta semana';

  @override
  String get yourDaysAskDaysDraft => 'Resume estos días';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+$count más',
      one: '+1 más',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Conecta Omi con tus agentes de IA';

  @override
  String get onboardingAiToolsMemoryTitle => 'Dale memoria a tu IA';

  @override
  String get onboardingAgentExample1 => 'Priya pidió la factura de Halvorsen para el jueves. ¿La preparo?';

  @override
  String get onboardingAgentExample2 => 'Marcus quiere hablar de precios el martes a las 10. ¿Envío una invitación?';

  @override
  String get onboardingAgentExample3 =>
      'Dana: La renovación depende de arreglar el onboarding. ¿Redacto una respuesta?';

  @override
  String get onboardingAgentExample4 => 'Lena dijo que el retiro se mudó a Asheville. ¿Cambio la reserva del hotel?';

  @override
  String get onboardingAgentExample5 =>
      'Joon necesita el formulario de seguridad antes de la llamada con Acme. ¿Empiezo?';

  @override
  String get onboardingAgentExample6 => 'Inés: La junta quiere datos de bajas, no de ingresos. ¿Rehago el informe?';

  @override
  String get onboardingAgentExample7 => 'Tom pasó su reunión a solas al miércoles y pidió antes el borrador del plan.';

  @override
  String get onboardingAgentExample8 =>
      'Kenji quiere dejar 5 candidatos para entrevistar antes del día 14. ¿Los elijo?';

  @override
  String get onboardingAgentExample9 =>
      'Le prometiste a Ben una respuesta tras la llamada sobre el precio del piloto. ¿La redacto?';

  @override
  String get onboardingAgentExample10 =>
      'El equipo de Rosa necesita el plan de migración por escrito antes de la revisión del lunes.';

  @override
  String get onboardingAgentExample11 => 'Mia cumple años el sábado y mencionó una chaqueta azul. ¿La busco?';

  @override
  String get onboardingAgentExample12 => 'Tu abuela cumple 90 en junio. ¿Te recuerdo que la llames esa semana?';

  @override
  String get onboardingAgentExample13 => 'Jonah quiere el kit del robot rojo para su cumpleaños. ¿Lo busco?';

  @override
  String get onboardingAgentExample14 => 'Keiko toca el jueves a las 18:00. ¿Reprogramo tu llamada de esa hora?';

  @override
  String get onboardingAgentExample15 => 'La hermana de Ravi viene el viernes. ¿Quieres ideas para cenar entre cuatro?';

  @override
  String get onboardingAgentExample16 => 'Tu aniversario es el 14 y dijiste que Maren quiere un tocadiscos.';

  @override
  String get onboardingAgentExample17 => 'Hana pidió tu receta de masa madre. ¿Se la envío?';

  @override
  String get onboardingAgentExample18 => 'Tu mamá cumple 60 en abril. ¿Empiezo a planear un viaje a Kioto?';

  @override
  String get onboardingAgentExample19 => 'Le prometiste a Noor las fotos del Eid. ¿Las comparto ahora?';

  @override
  String get onboardingAgentExample20 => 'Dev aterriza el viernes a las 9:40 y vas a recogerlo. ¿Lo agendo?';

  @override
  String get onboardingAgentExample21 => 'El plomero viene el martes de 8 a 12. ¿Reservo esa mañana en tu agenda?';

  @override
  String get onboardingAgentExample22 =>
      'El mecánico dijo que hay que cambiar los frenos antes de marzo. Son \$640. ¿Te aviso?';

  @override
  String get onboardingAgentExample23 =>
      'La Sra. Okafor dijo que el formulario de la excursión vence el lunes. ¿Te lo recuerdo?';

  @override
  String get onboardingAgentExample24 =>
      'Tu casero dijo que el alquiler sube a \$1.850 el 1 de febrero. ¿Reviso la fecha del aviso?';

  @override
  String get onboardingAgentExample25 =>
      'Dijiste que te quedaste sin huevos ni leche de avena. ¿Los agrego a la lista?';

  @override
  String get onboardingAgentExample26 => 'Te dijeron que tu pasaporte vence en mayo. ¿Inicio la renovación?';

  @override
  String get onboardingAgentExample27 =>
      'Piano pasa a los jueves a las 16:15. ¿Ajusto los horarios para recoger a Maya?';

  @override
  String get onboardingAgentExample28 =>
      'El veterinario dijo que a Biscuit le toca la vacuna el 3 de marzo. ¿Pido cita?';

  @override
  String get onboardingAgentExample29 => 'La oficina de permisos cierra los viernes a las 16:00. ¿Vas el jueves?';

  @override
  String get onboardingAgentExample30 => 'Tu contador pidió los recibos para el 31 de enero. ¿Creo una carpeta?';

  @override
  String get onboardingAgentExample31 => 'Dijiste que quieres aprender portugués. ¿Qué tal 10 minutos al día?';

  @override
  String get onboardingAgentExample32 => 'Dijiste que el ramen de la Quinta es el mejor de la ciudad. Lo guardé.';

  @override
  String get onboardingAgentExample33 =>
      'Mencionaste el maratón tres veces esta semana. ¿Quieres un plan de entrenamiento?';

  @override
  String get onboardingAgentExample34 => 'Tres personas recomendaron el mismo libro sobre Kioto. Ya está en tu lista.';

  @override
  String get onboardingAgentExample35 => 'Dijiste que le devolverías la llamada a tu papá. ¿Aparto 20 min el domingo?';

  @override
  String get onboardingAgentExample36 => 'Guardé tu idea de camino a casa: una mini biblioteca para el vestíbulo.';

  @override
  String get onboardingAgentExample37 => 'El jueves quieres preguntarle a Maya por el trabajo. ¿Te preparo unas notas?';

  @override
  String get onboardingAgentExample38 => 'Tengo tres ideas clave de la clase y tu pregunta. ¿Quieres el resumen?';

  @override
  String get onboardingAgentExample39 => 'En la cena dijiste que Lisboa fue en 2019, no en 2018. ¿Lo compruebo?';

  @override
  String get onboardingAgentExample40 => 'En el paseo le prometiste la receta a Jen. ¿Se la envío ahora?';

  @override
  String get onboardingAgentExample41 => 'Tu hija preguntó tres veces por la Luna. ¿Quieres una respuesta para ella?';

  @override
  String get onboardingAgentExample42 => 'Llamaste al contratista «el de la camioneta». ¿Quieres su número?';

  @override
  String get onboardingAgentExample43 => 'En el pasillo dijiste «veamos el presupuesto el jueves». ¿Lo agendo?';

  @override
  String get onboardingAgentExample44 => '¿Sigues con la carrera de 5 km el sábado? ¿Te aviso a las 6:30?';

  @override
  String get onboardingAgentExample45 => 'Le dijiste a Ana que no hay viaje a Berlín. ¿Libero la reserva del hotel?';

  @override
  String get onboardingAgentExample46 => 'Dijiste que el tailandés cierra a las 22:00. Son las 21:40. ¿Llamo antes?';

  @override
  String get onboardingAgentExample47 => 'Dijiste que la albahaca se marchita. ¿Te recuerdo regarla?';

  @override
  String get homeListeningHintMessage => 'Habla como siempre. Un resumen aparece unos minutos después de que termines.';

  @override
  String get homeSampleConversationTitle => 'Tu primer día con Omi';

  @override
  String get homeSampleConversationLabel => 'Ejemplo';

  @override
  String get homeSampleConversationSummary =>
      'La clínica dental tiene que cambiar tu limpieza del jueves. Te ofrecieron el viernes a las 10 y te lo guardan si llamas antes del miércoles.';

  @override
  String get homeSampleConversationTask =>
      'Llamar a la clínica dental antes del miércoles para confirmar el viernes a las 10';

  @override
  String get homeSampleConversationLine1 =>
      'Hola, te llamamos de la clínica dental. Tenemos que cambiar tu limpieza del jueves.';

  @override
  String get homeSampleConversationLine2 => 'El viernes me podría ir bien. Lo miro y les vuelvo a llamar.';

  @override
  String get homeSampleConversationLine3 =>
      'Claro. El viernes a las 10 está libre. Llámanos antes del miércoles y te lo guardamos.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'Preparando $doneString de $totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return 'Se guardaron $savedString de $totalString archivos. No se pudieron leer: $failedString.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'No hay suficiente espacio libre. Guardar este audio requiere unos $gigabytesString GB libres.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count grabaciones no se pueden asociar a tu cuenta',
      one: '1 grabación no se puede asociar a tu cuenta',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Pueden ser de otra cuenta usada en este teléfono.',
      one: 'Puede ser de otra cuenta usada en este teléfono.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'Descargar todo';

  @override
  String get captureCheckSttKey => 'Comprobar clave de API';

  @override
  String get captureSttAudioRefused => 'Parte del audio sin transcribir';

  @override
  String get capturePhoneWarm => 'Teléfono caliente, en pausa';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'Llévate $days días más gratis. Tu prueba ahora dura hasta el $date.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'Obtener $days días más gratis';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'Listo. Tu prueba gratuita ahora dura hasta el $date.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/mes durante tu primer año';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/mes durante tu próximo año';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'Facturación anual: $amount el $date y después $renewal al año. Hoy no se cobra nada.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'Tu plan pasa a ser anual. Facturación anual: $amount el $date y después $renewal al año. Hoy no se cobra nada.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'Quedarme por $price/mes';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'Listo. Se te cobrarán $amount el $date.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount se cobrarán el $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'Son $price/mes durante un año y después $renewal al año. Hoy no se cobra nada.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'Tu plan pasa a ser anual. Son $price/mes durante un año y después $renewal al año. Hoy no se cobra nada.';
  }

  @override
  String get cancelOfferConfirmKeep => 'Mantener mi plan';

  @override
  String get cancelTrialTitle30 => '30 días, gratis';

  @override
  String get cancelTrialTitle45 => '15 días más, gratis';

  @override
  String get cancelTrialSub30 => 'Una semana pasa volando. Te invitamos al mes completo.';

  @override
  String get cancelTrialSub45 => '¿Aún no lo tienes claro? Tómate tu tiempo, invitamos nosotros.';

  @override
  String get cancelTrialBadge => 'Oferta única';

  @override
  String get cancelTrialWas7 => '7 días';

  @override
  String get cancelTrialWas30 => '30 días';

  @override
  String get cancelTrialFree30 => '30 días\ngratis';

  @override
  String get cancelTrialFree45 => '45 días\ngratis';

  @override
  String get cancelTrialUnit => 'de Omi Pro';

  @override
  String get cancelTrialToday => '\$0 hoy';

  @override
  String get cancelTrialTodayBody => 'Todo lo de Pro sigue disponible.';

  @override
  String get cancelTrialReminder => 'Sin sorpresas';

  @override
  String get cancelTrialReminderBody => 'Te avisaremos 3 días antes de que termine.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'Gratis hasta el $date, después $price al año. Cancela cuando quieras antes.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'Gratis hasta el $date, después $price al mes. Cancela cuando quieras antes.';
  }

  @override
  String get cancelTrialAccept30 => 'Obtener 30 días gratis';

  @override
  String get cancelTrialAccept45 => 'Obtener 15 días más gratis';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'Tu próximo mes por $price';
  }

  @override
  String get cancelPaidTitleYear => 'Te regalamos la mitad del próximo año';

  @override
  String get cancelPaidSubtitle => 'Sigue con Omi Pro y conserva todo lo que tienes.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'Quiero un mes por $price';
  }

  @override
  String get cancelPaidAcceptYear => 'Quiero 6 meses gratis';

  @override
  String get cancelPaidFreeYear => '6 meses\ngratis';

  @override
  String get cancelPaidUnitYear => 'en tu próximo año de suscripción';

  @override
  String get cancelPaidUnitMonth => 'por un mes completo de Omi Pro';

  @override
  String cancelPaidTodayYear(String date) {
    return 'Tu suscripción está pagada hasta el $date.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'Tu mes por $price empieza el $date.';
  }

  @override
  String get cancelPaidFact => 'Todo sigue disponible';

  @override
  String get cancelPaidFactBody => 'Conserva todas las funciones de Omi Pro.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price el $date, luego $renewal al mes a partir del $renewalDate. Cancela cuando quieras.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return '$price por todo el año el $date, luego $renewal al año a partir del $renewalDate. Cancela cuando quieras.';
  }

  @override
  String get deviceCalendarTitle => 'Calendario del dispositivo';

  @override
  String get deviceCalendarConnectBody =>
      'Sincroniza los calendarios de este dispositivo para las notas de reuniones y el chat.';

  @override
  String get deviceCalendarAccessOff => 'El acceso al calendario está desactivado. Actívalo en Configuración.';

  @override
  String get deviceCalendarNoCalendars => 'No hay calendarios en este dispositivo.';

  @override
  String get deviceCalendarOnThisDevice => 'En este dispositivo';

  @override
  String get deviceCalendarSynced => 'Calendario sincronizado';

  @override
  String get paywallTrialMonthlyNoTrial => 'Sin prueba gratis';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, se cobra hoy';
  }

  @override
  String get paywallPlanHeadline => 'Esto es lo que obtienes con Omi Pro.';

  @override
  String get syncWaitingAutoRetry =>
      'Tu audio está guardado en este teléfono. Omi seguirá intentando subirlo automáticamente.';

  @override
  String get syncBackupChecking => 'Omi está comprobando si el servidor recibió todo el audio grabado en directo.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'Esto eliminará los $count archivos de audio de esta grabación.';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration en este teléfono sin transcripción confirmada';
  }

  @override
  String get syncReviewRecordings => 'Revisar grabaciones';

  @override
  String syncPhoneReviewBody(String duration) {
    return '¿Enviar $duration de grabaciones de este teléfono a Omi para transcribir? Esto consume minutos de nube.';
  }

  @override
  String get syncSendToCloud => 'Enviar a la nube';

  @override
  String get syncKeepOnPhone => 'Mantener en el teléfono';

  @override
  String get syncPhoneReviewFailed =>
      'Estas grabaciones no están disponibles para transcripción en la nube en este momento. Inténtalo de nuevo más tarde.';

  @override
  String get checkingRecording => 'Comprobando la grabación…';

  @override
  String get noFailedRecordings => 'No hay grabaciones fallidas';

  @override
  String get reprocessShort => 'Reprocesar';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count fuentes',
      one: '1 fuente',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'Proyectos';

  @override
  String get taskProjectUnknown => 'Proyecto no disponible';

  @override
  String get taskProjectNew => 'Nuevo proyecto';

  @override
  String get taskProjectRename => 'Renombrar proyecto';

  @override
  String get taskProjectArchive => 'Archivar proyecto';

  @override
  String get taskProjectRestore => 'Restaurar proyecto';

  @override
  String get taskProjectAnchor => 'Elige una tarea sin asignar para iniciar este proyecto.';

  @override
  String get taskProjectName => 'Nombre del proyecto';

  @override
  String get taskProjectMove => 'Mover a proyecto';

  @override
  String get taskProjectError => 'No se pudo actualizar el proyecto. Inténtalo de nuevo.';

  @override
  String get taskProjectLoadError => 'No se pudieron cargar los proyectos.';

  @override
  String get taskProjectPartial =>
      'Algunas tareas no se pudieron mover. Comprueba que el proyecto y las tareas compartan el mismo objetivo.';

  @override
  String get taskProjectArchived => 'Archivado';

  @override
  String get taskProjectMismatch => 'Elige un proyecto abierto con el mismo objetivo.';

  @override
  String taskProjectAuto(String name) {
    return 'Se ha añadido a $name';
  }

  @override
  String get taskProjectCreateFailed =>
      'No se pudo crear un proyecto nuevo. Es posible que esta tarea ya tenga un proyecto.';

  @override
  String get projectCreateAction => 'Crear proyecto';

  @override
  String get projectFirstTask => 'Primera tarea';

  @override
  String get projectChooseTask => 'Elegir una tarea existente';

  @override
  String get projectNoProjects => 'Aún no hay proyectos';

  @override
  String get projectEmptyHint => 'Agrupa las tareas relacionadas en un proyecto para mantenerlas juntas.';

  @override
  String get projectAlreadyExists => 'Ya existe un proyecto con este nombre.';

  @override
  String get projectArchivedHint => 'Restaura este proyecto antes de añadir tareas.';

  @override
  String get projectSavedTaskRetry => 'Tarea guardada. Inténtalo de nuevo para terminar de crear el proyecto.';

  @override
  String get projectUseTask => 'Usar esta tarea';

  @override
  String get projectChooseTitle => 'Elegir una tarea';

  @override
  String get projectCreatedFeedback => 'Proyecto creado';

  @override
  String get taskProjectPickerTitle => 'Proyecto';

  @override
  String get syncDetailsWaitingToUpload => 'Pendiente de subir';

  @override
  String get syncDetailsOnDeviceOnly => 'Solo en el dispositivo';

  @override
  String get dreamReportExplainer =>
      'Dream ordena tu cuenta en segundo plano. Corrige errores de escritura y nombres mal escuchados en tus conversaciones, fusiona duplicados y convierte lo que comentas en recuerdos y tareas sugeridas.';

  @override
  String get dreamReportPassExplainer =>
      'Cada ejecución es una pasada: una revisión de lo que cambió en tu cuenta desde la anterior. Puedes deshacer cualquier cambio que haga Dream en Cambios recientes.';

  @override
  String get googleTasksDueDateOnly =>
      'Tus tareas se sincronizan con tu cuenta de Google Tasks. Google Tasks conserva la fecha de vencimiento, pero no la hora, así que los recordatorios propios de Omi siguen avisándote a la hora que hayas configurado.';

  @override
  String get phoneRecordingsPickerTitle => 'Grabaciones del dispositivo';

  @override
  String get phoneRecordingsPickerHint =>
      'Elige las grabaciones para transcribir en la nube. No se enviará nada hasta que lo confirmes.';

  @override
  String get phoneRecordingsSearch => 'Buscar por día u hora';

  @override
  String get phoneRecordingFromOmi => 'De Omi';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count grabaciones seleccionadas',
      one: '1 grabación seleccionada',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'Enviar $duration a la nube';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '¿Enviar $count grabaciones a la nube?',
      one: '¿Enviar 1 grabación a la nube?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'Copias de seguridad de conversaciones guardadas';

  @override
  String get storageSavedBackupsSubtitle =>
      'Tus conversaciones ya están guardadas. Eliminar estas copias del teléfono libera espacio, pero los breves fragmentos que la transcripción en el dispositivo omitió no se podrán recuperar.';

  @override
  String get storageDeleteBackups => 'Eliminar copias de seguridad de este teléfono';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return '¿Eliminar $duration de copias de seguridad de conversaciones?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'Tus conversaciones guardadas se conservan. Los breves fragmentos que la transcripción en el dispositivo omitió no se podrán recuperar de estas copias más adelante. La sincronización se pausa mientras se eliminan.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'También elimina $duration de copias de seguridad de conversaciones guardadas. Los breves fragmentos que la transcripción en el dispositivo omitió no se podrán recuperar más adelante.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'Historial de conexión no disponible';

  @override
  String get beeAudioKeyTitle => 'Clave de audio de Bee';

  @override
  String get beeAudioKeyIntro =>
      'El firmware de Bee 0.6.1 y posteriores cifra el audio. Omi lo descifra en este teléfono con la clave de tu pulsera. Una pulsera que ya tiene una clave no acepta una nueva, así que Omi necesita la clave que ya usa. Obtenla con tu inicio de sesión de Bee o pégala si la tienes. La clave solo se obtiene una vez y después se reutiliza.';

  @override
  String get beeAudioKeyStoredNone => 'No hay ninguna clave guardada para esta pulsera';

  @override
  String get beeAudioKeyStoredToken => 'Guardado: token de clave de Bee completo';

  @override
  String get beeAudioKeyStoredBareKey => 'Guardado: clave de audio de 16 bytes';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'Última conexión: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'Obtener la clave con tu inicio de sesión de Bee';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi hace las mismas solicitudes que la app de Bee. Pega tu token de sesión (el encabezado x-bee-token de una solicitud de la app de Bee) y tu frase de recuperación, o los valores x-bee-proof y x-bee-secret de la misma solicitud. Solo se envían a los servidores de Bee y no se guardan. Solo se conserva la clave obtenida, en el almacenamiento seguro de este teléfono.';

  @override
  String get beeAudioKeyConnectFirst => 'Conecta primero la pulsera para que Omi pueda leer su ID de dispositivo.';

  @override
  String get beeAudioKeySessionTokenLabel => 'Token de sesión (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'Frase de recuperación';

  @override
  String get beeAudioKeyOrProofSecret => 'O, en lugar de la frase de recuperación:';

  @override
  String get beeAudioKeyProofLabel => 'Prueba (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'Secreto (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'Obtener clave';

  @override
  String get beeAudioKeyFetching => 'Obteniendo...';

  @override
  String get beeAudioKeyPasteTitle => 'Pega una clave que ya tengas';

  @override
  String get beeAudioKeyPasteBody =>
      'Pega la clave de audio de 16 bytes o el token de clave de Bee completo de 108 bytes, en hex o base64. También sirve un marco de instalación de clave completo: el 18 C0 inicial se quita automáticamente.';

  @override
  String get beeAudioKeyPasteLabel => 'Clave o token de clave';

  @override
  String get beeAudioKeyInvalid =>
      'Se esperaba una clave de 16 bytes o un token de clave de Bee de 108 bytes, en hex o base64.';

  @override
  String get beeAudioKeyWrongBracelet => 'Este token de clave se emitió para otra pulsera.';

  @override
  String get beeAudioKeySave => 'Guardar clave';

  @override
  String get beeAudioKeyReplace => 'Reemplazar clave';

  @override
  String get beeAudioKeyCopy => 'Copiar clave';

  @override
  String get beeAudioKeyRemove => 'Quitar clave';

  @override
  String get beeAudioKeyRemoveTitle => '¿Quitar la clave de audio de Bee?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi no podrá descifrar el audio de esta pulsera hasta que vuelvas a añadir la clave. La clave de la pulsera no cambia. Copia la clave antes si quieres conservarla.';

  @override
  String get beeAudioKeySaved => 'Clave guardada. Desconecta y vuelve a conectar la pulsera para usarla.';

  @override
  String get beeAudioKeyCopied => 'Clave copiada. Guárdala en un lugar privado.';

  @override
  String get beeAudioKeySaveFailed => 'No se pudo guardar la clave.';

  @override
  String get beeAudioKeyFetchFailed => 'No se pudo obtener la clave. Inténtalo de nuevo.';

  @override
  String get beeFetchSessionRejected => 'Bee no aceptó el token de sesión. Copia uno nuevo e inténtalo de nuevo.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee no devolvió una clave de recuperación para esta cuenta.';

  @override
  String get beeFetchWrongPassphrase =>
      'La frase de recuperación no coincide. Revisa las palabras e inténtalo de nuevo.';

  @override
  String get beeFetchCredentialsRejected => 'Bee no aceptó la prueba y el secreto.';

  @override
  String get beeFetchUnreadableResponse => 'La respuesta de Bee no contenía un token de clave para esta pulsera.';

  @override
  String get beeFetchNetwork =>
      'No se pudo conectar con los servidores de Bee. Revisa tu conexión e inténtalo de nuevo.';

  @override
  String get beeFetchServerError => 'El servidor de Bee devolvió un error. Inténtalo más tarde.';

  @override
  String get beeEncryptionReady => 'El audio cifrado funciona.';

  @override
  String get beeEncryptionAwaitingAudio => 'Clave configurada. Esperando audio de la pulsera para confirmarla.';

  @override
  String get beeEncryptionOpus => 'La pulsera envía audio Opus, que Omi todavía no decodifica desde Bee.';

  @override
  String get beeEncryptionNoSecureIds => 'La pulsera no respondió a la solicitud de ID seguro.';

  @override
  String get beeEncryptionSealedNoKey => 'La pulsera ya tiene una clave. Obtenla o pégala aquí y vuelve a conectar.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'La pulsera aún no tiene clave y necesita el token de clave de Bee completo de 108 bytes. Obtenlo con tu inicio de sesión de Bee.';

  @override
  String get beeEncryptionInstallNoReply => 'La pulsera no respondió a la instalación de la clave.';

  @override
  String get beeEncryptionInstallRejected => 'La pulsera rechazó el token de clave.';

  @override
  String get beeEncryptionNoSessionNonce => 'La pulsera no envió un nonce de sesión.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'El audio llega pero no se descifra. Probablemente la clave guardada no es de esta pulsera.';

  @override
  String get beeEncryptionSetupFailed =>
      'Falló la configuración del audio cifrado. Vuelve a conectar para intentarlo de nuevo.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return 'Tu $name usa el firmware v$version, que cifra el audio.\n\nOmi puede decodificarlo cuando tenga la clave de audio de la pulsera: abre Ajustes del dispositivo, toca Clave de audio de Bee, obtén la clave con tu inicio de sesión de Bee o pega una que ya tengas y vuelve a conectar.\n\nHasta que se añada una clave, la captura de audio no funcionará con este firmware.';
  }

  @override
  String get beeAudioKeyCopyTitle => '¿Copiar la clave?';

  @override
  String get beeAudioKeyCopyBody =>
      'Cualquiera con esta clave puede descifrar el audio de tu pulsera, y otras apps pueden leer el portapapeles. Pégala enseguida en un lugar privado. Omi borra el portapapeles después de 1 minuto.';

  @override
  String get restoreNoPlanHint =>
      'No se encontró ningún plan activo. ¿Tu compra incluía Pro? Revisa el correo de tu pedido para encontrar un enlace o código.';

  @override
  String get restoreEnterCode => 'Ingresar código';

  @override
  String get shopifyClaimUsed => 'Esta oferta ya se ha canjeado.';

  @override
  String get shopifyClaimHasPlan => 'Ya tienes un plan activo.';

  @override
  String get shopifyClaimRevoked => 'Esta oferta ya no está disponible.';

  @override
  String get shopifyClaimInvalid =>
      'Este enlace no es válido. Revisa el correo de tu pedido para encontrar el enlace original.';

  @override
  String get shopifyClaimFailed => 'No se pudo canjear Omi Pro. Inténtalo de nuevo.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro está activo hasta el $date.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'Encontramos tu Omi Pro';

  @override
  String get playRestoreUnavailableTitle => 'La restauración no se completó';

  @override
  String get summaryReadingTranscript => 'Leyendo transcripción…';

  @override
  String get summaryGeneratingTitle => 'Generando título…';

  @override
  String get summarySafeToLeave => 'Se ejecuta en segundo plano · es seguro salir';

  @override
  String get summaryStageTranscriptReady => 'Transcripción lista';

  @override
  String get summaryStageTitleAndActionItems => 'Título y tareas pendientes';

  @override
  String get freePlanPhoneOnlyDesc =>
      'Tu plan gratuito transcribe en tu teléfono. Mejora tu plan para transcribir en la nube.';

  @override
  String get cloudHeldAudioBodyFree =>
      'Cada pulsación convierte una grabación en una transcripción, sin resumen, usando los minutos de este mes.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'Este audio pertenece a conversaciones guardadas, así que tu teléfono no puede transcribirlo. Mejora a Omi Pro para transcribir en la nube.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'Tu teléfono transcribe $freeAmount gratis mientras se carga. El otro $linkedAmount pertenece a conversaciones guardadas y necesita Omi Pro.';
  }

  @override
  String get continueOnThisPhone => 'Continuar en este teléfono';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'La transcripción en la nube termina el $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'Transcripción en la nube hasta el $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Conserva las transcripciones instantáneas en la nube con Omi Pro. Si no, Omi cambia a la transcripción gratuita e ilimitada en el dispositivo — automáticamente durante la noche mientras tu teléfono se carga, o cuando quieras (consume batería).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'Este teléfono no puede transcribir en el dispositivo. Mejora a Omi Pro para seguir transcribiendo después del $date.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'Por qué este teléfono no puede transcribir';

  @override
  String get phoneHelpAndroid17Body =>
      'La transcripción sin conexión está en pausa temporalmente en Android 17 para evitar fallos. Tus grabaciones se mantienen a salvo en tu teléfono —o mejora a Omi Pro para una transcripción instantánea en la nube.';

  @override
  String get phoneHelpProcessorBody =>
      'La transcripción en el dispositivo requiere un procesador de teléfono de 64 bits compatible. Tus grabaciones se mantienen a salvo en tu teléfono —o mejora a Omi Pro para una transcripción instantánea en la nube.';

  @override
  String get phoneHelpUnavailableBody =>
      'La transcripción en el dispositivo aún no está disponible para este teléfono o idioma. Tus grabaciones se mantienen a salvo en tu teléfono —o mejora a Omi Pro para una transcripción instantánea en la nube.';

  @override
  String get phoneHelpLinkedTitle => 'Por qué tu teléfono no puede transcribir esto';

  @override
  String get phoneHelpLinkedBody =>
      'Este audio es habla adicional de conversaciones ya guardadas en la nube. Transcribirlo en tu teléfono crearía conversaciones duplicadas. Mejora a Omi Pro para fusionarlo automáticamente con tus conversaciones guardadas.';

  @override
  String get phoneHelpHowTitle => 'Cómo funciona la transcripción en el teléfono';

  @override
  String get phoneHelpChargingTitle => 'Gratis durante la noche mientras se carga';

  @override
  String get phoneHelpChargingBody =>
      'Omi transcribe automáticamente las grabaciones guardadas mientras está enchufado (necesita Wi-Fi una vez para descargar el modelo de voz).';

  @override
  String get phoneHelpOnDemandTitle => 'A petición, en cualquier momento';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'Toca $button para procesarlo de inmediato (consume batería).';
  }

  @override
  String get phoneHelpProTitle => 'Instantáneo con Omi Pro';

  @override
  String get phoneHelpProBody =>
      'Mejora para obtener transcripciones en la nube en tiempo real y etiquetas de hablante, sin esperar al cargador.';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name aún no ha configurado la voz. Copia este prompt y pégaselo a $name para que pueda responder al botón de tu colgante.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'Copiar prompt de configuración de voz';

  @override
  String leadAgentSentTo(String name) {
    return 'Enviado a $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'Enviado a $name · Entregado';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'Enviado a $name · En cola';
  }

  @override
  String get personaSourcesTitle => '¿Dejar que tu persona use datos privados?';

  @override
  String get personaSourcesPublishTitle => '¿Hacer pública tu persona?';

  @override
  String personaSourcesPublicBody(String name) {
    return '«$name» es pública. Las personas que chatean con ella pueden aprender de todo lo que usa.';
  }

  @override
  String get personaSourcesNow => 'Ahora mismo eso puede incluir tus recuerdos privados y conversaciones recientes.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'Cuando «$name» sea pública, las personas que chatean con ella podrán aprender de todo lo que usa. Elige qué será.';
  }

  @override
  String get personaSourcesPublicOnly => 'Usar solo datos públicos';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'Solo los recuerdos marcados como públicos y tus publicaciones de X conectadas. Omi reescribe tu persona y su descripción para que coincidan.';

  @override
  String get personaSourcesAllow => 'Permitir datos privados';

  @override
  String get personaSourcesAllowDetail =>
      'También tus recuerdos privados y conversaciones recientes. Otras personas podrían saber qué contienen.';

  @override
  String get personaSourcesLater =>
      'Nada cambia hasta que elijas. Puedes responder o cambiarlo en Configuración, en Datos y privacidad.';

  @override
  String get personaSourcesChangeLater => 'Puedes cambiarlo más adelante en Configuración, en Datos y privacidad.';

  @override
  String get personaSourcesSavedPublicOnly => 'Guardado. Omi está reescribiendo tu persona.';

  @override
  String get personaSourcesSavedAllowed => 'Guardado. Tu persona puede usar datos privados.';

  @override
  String get personaSourcesSetting => 'Persona pública';

  @override
  String get personaSourcesSettingDetail => 'Qué pueden aprender los demás de tu persona';

  @override
  String get personaSourcesStatePublicOnly => 'Usa solo recuerdos públicos y publicaciones de X';

  @override
  String get personaSourcesStateAllowed => 'Puede usar recuerdos privados y conversaciones';

  @override
  String get personaSourcesStateUnanswered => 'Aún sin elegir. Puede usar conversaciones recientes';

  @override
  String get freshNoOmiGetOne => '¿No tienes un Omi? Consigue uno';

  @override
  String get freshKickerPrivacy => 'Privacidad';

  @override
  String get freshDataEncrypted => 'Cifrado';

  @override
  String get freshDataEncryptedDetail => 'En tránsito y en reposo';

  @override
  String get freshDataOpenSource => 'Código abierto';

  @override
  String get freshDataOpenSourceDetail => 'Cualquiera puede comprobar lo que hace';

  @override
  String get freshDataDelete => 'Borra cuando quieras';

  @override
  String get freshDataDeleteDetail => 'Cualquier conversación o todos tus datos';

  @override
  String get freshKickerImportant => 'Importante';

  @override
  String get freshPermissionsTitle => 'Activa las notificaciones y la ubicación';

  @override
  String get freshPermissionsNoteIphone => 'Tu iPhone te pedirá permiso para cada una.';

  @override
  String get freshPermissionsNotePhone => 'Tu teléfono te pedirá permiso para cada una.';

  @override
  String get freshSampleNotification => 'Charla con Sam: 3 tareas pendientes';

  @override
  String get freshSamplePlace => 'Café con Sam';

  @override
  String get freshSamplePlaceDetail => 'Centro · 10:30';

  @override
  String get freshNotificationsOffTitle => 'Las notificaciones están desactivadas';

  @override
  String get freshNotificationsOffBody => 'No recibirás avisos cuando los resúmenes o las tareas estén listos.';

  @override
  String get freshLocationOffTitle => 'La ubicación está desactivada';

  @override
  String get freshLocationOffBody => 'Tus conversaciones no mostrarán dónde ocurrieron.';

  @override
  String get freshTurnOnInSettings => 'Activar en Ajustes';

  @override
  String get freshContinueWithout => 'Continuar de todos modos';

  @override
  String get freshMoreLanguages => 'Más idiomas';

  @override
  String get freshRedLightReady => 'La luz roja indica que está listo para conectarse.';

  @override
  String get freshKickerTour => 'Recorrido';

  @override
  String get freshTourBody => 'Un recorrido práctico y rápido. Unos 2 minutos.';

  @override
  String get freshKickerAsk => 'Pregunta';

  @override
  String get freshAskTitle => 'Omi puede responder a tus preguntas';

  @override
  String get freshOneShortPress => 'Una pulsación corta';

  @override
  String get freshAskOutLoud => 'Pregunta lo que quieras en voz alta';

  @override
  String get freshPressAgain => 'Pulsa el botón otra vez cuando termines';

  @override
  String get freshVoiceOffDetail => 'Las respuestas se quedan en la pantalla';

  @override
  String get freshVoiceHeadphonesDetail => 'En privado, solo en tus oídos';

  @override
  String get freshVoiceAlwaysDetail => 'Altavoz del teléfono cuando no hay auriculares';

  @override
  String get freshKickerPower => 'Encender y apagar';

  @override
  String get freshTurnOffTitle => 'Apaga tu Omi';

  @override
  String get freshTurnOffDetail => 'La luz se apaga y Omi también';

  @override
  String get freshTurnOnTitle => 'Vuelve a encender tu Omi';

  @override
  String get freshTurnOnPress => 'Pulsa el botón una vez';

  @override
  String get freshTurnOnDetail => 'Omi vibra y vuelve a grabar';

  @override
  String get freshLightBlue => 'Azul';

  @override
  String get freshLightRed => 'Rojo';

  @override
  String get freshLightNone => 'Sin luz';

  @override
  String get freshLightReady => 'Listo para conectarse';

  @override
  String get freshDoubleTapTitle => 'Elige qué hace el doble toque';

  @override
  String get freshMuteDetail => 'Pausa la grabación cuando quieras privacidad';

  @override
  String get freshEndDetail => 'Guárdala y empieza una nueva';

  @override
  String get freshStarDetail => 'Márcala como importante';

  @override
  String get freshAskSummary => 'Pulsa, habla y vuelve a pulsar';

  @override
  String get freshVoiceAnswers => 'Respuestas por voz';

  @override
  String get freshHoldButton => 'Mantén pulsado el botón';

  @override
  String get freshReplay => 'Repite este recorrido cuando quieras en Configuración.';

  @override
  String get freshKickerFirstRecording => 'Primera grabación';

  @override
  String get freshWorkTitle => '¿A qué te dedicas?';

  @override
  String get freshWorkFounder => 'Fundador/a';

  @override
  String get freshWorkManager => 'Gerente';

  @override
  String get freshWorkEngineer => 'Ingeniero/a';

  @override
  String get freshWhyTitle => '¿Por qué Omi?';

  @override
  String get freshChooseAny => 'Elige todas las que quieras';

  @override
  String get freshWhyMeetings => 'Reuniones';

  @override
  String get freshWhyStudying => 'Estudios';

  @override
  String get freshKickerOneQuestion => 'Una pregunta';

  @override
  String get freshKickerAiTools => 'Herramientas de IA';

  @override
  String get freshAiToolsTitle => 'Dale oídos a tu IA';

  @override
  String freshAiToolsConnect(String app) {
    return 'Conectar $app';
  }

  @override
  String get freshKickerAlmostThere => 'Ya casi está';

  @override
  String get freshUseOnMac => 'Usa Omi en tu Mac';

  @override
  String get freshWhileYouWait => 'Mientras esperas';

  @override
  String get freshTrialReminder => 'Te avisaremos antes de que termine tu prueba.';

  @override
  String get doubleTapAskOmi => 'Pregunta a Omi (un solo toque desactivado)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'El resumen cambió, así que tu edición no se guardó. Toca dos veces el resumen para ver tu texto.';

  @override
  String taskAppNotDefault(String appName) {
    return 'Tu elección se ha guardado, pero $appName aún no recibe tus tareas.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName no confirmó que la actualización haya terminado. Espera un momento y vuelve a intentarlo para comprobar su versión.';
  }

  @override
  String get omiStillPaused => 'Omi sigue en pausa';

  @override
  String get phoneCallNumberInvalid =>
      'Este número de teléfono no parece correcto. Compruébalo o añade el prefijo del país.';

  @override
  String get planChangedNowMessage => 'Tu nuevo plan ya está activo.';

  @override
  String get planChangedAfterTrialMessage => 'Tu prueba gratuita continúa. Tu nuevo plan comienza cuando termine.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      '¡Cambio programado! Tu plan anual continúa hasta el final de tu período de facturación y luego cambia automáticamente a mensual.';

  @override
  String get transcriptLineChanged => 'Esta línea cambió mientras la editabas. Ábrela de nuevo para corregirla.';

  @override
  String get aiGenIconFailedSendAgain =>
      'Tu app está lista, pero su icono falló. Envía tu prompt de nuevo para reintentar solo el icono.';

  @override
  String get summaryTranscriptionFailedTitle => 'No se pudo transcribir';

  @override
  String get tasksLoadFailed => 'No se pudieron cargar tus tareas.';

  @override
  String get couldNotLoadTask => 'No se pudo cargar esta tarea';

  @override
  String get homeLockedProcess => 'Toca para procesar';

  @override
  String get processingLimitReached => 'Límite mensual alcanzado';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '¿Procesar $count grabaciones?',
      one: '¿Procesar $count grabación?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Aproximadamente $count minutos',
      one: 'Aproximadamente $count minuto',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Aproximadamente $hours horas',
      one: 'Aproximadamente $hours hora',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'Esperando audio';

  @override
  String get agentHandoffNotDelivered => 'No entregado';

  @override
  String get agentHandoffUnconfirmedTitle => 'Sin confirmar';

  @override
  String agentHandoffUnconfirmed(String name) {
    return 'Puede que $name ya lo tenga. Revisa $name antes de volver a pedirlo.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name alcanzó su límite';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name no está conectado';
  }

  @override
  String get agentHandoffDeclined => 'No enviado. Omi no puede hacerlo por sí mismo.';

  @override
  String get agentHandoffEarlierMessages => 'También se envían los mensajes recientes del chat.';

  @override
  String get agentHandoffIncluded => 'Incluido en una solicitud posterior.';

  @override
  String get agentHandoffAsksOnce =>
      'La próxima vez Omi lo enviará directamente, con mensajes recientes si hace falta.';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name también responderá al botón de tu colgante en lugar de Omi. Puedes cambiarlo en Integraciones.';
  }

  @override
  String get pendantButtonTitle => 'Botón del colgante';

  @override
  String get pendantButtonOmiDetail => 'Responde al botón de tu colgante';

  @override
  String pendantButtonPressOnce(String name) {
    return 'Pulsa una vez para hablar con $name';
  }

  @override
  String get pendantButtonNeedsSetup => 'Necesita configuración de voz';

  @override
  String get pendantButtonSendTest => 'Enviar prueba';

  @override
  String get pendantButtonTestDelivered => 'Entregado';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'Entregado en $latencyMs ms';
  }

  @override
  String get pendantButtonTestNotConfigured => 'Buzón de voz aún no configurado';

  @override
  String get pendantButtonTestNotListening => 'El agente no está escuchando en este momento';

  @override
  String get pendantButtonTestWakeUnavailable => 'El servicio de activación no está disponible — inténtalo de nuevo';

  @override
  String get pendantButtonTestTimeout => 'Se agotó el tiempo de espera del webhook';

  @override
  String get pendantButtonTestUrlRejected => 'URL de webhook rechazada';

  @override
  String pendantButtonTestStatus(String code) {
    return 'El webhook devolvió $code';
  }

  @override
  String get pendantButtonTestRateLimited => 'Demasiadas pruebas. Espera un minuto e inténtalo de nuevo.';

  @override
  String get pendantButtonTestFailed => 'No se pudo enviar la prueba. Inténtalo de nuevo.';

  @override
  String get updatePaymentMethod => 'Actualizar método de pago';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'El audio sin una copia de seguridad confirmada ($duration) puede perderse de forma permanente.';
  }

  @override
  String get exportIncomplete => 'Omi no pudo incluir todos tus datos. No se compartió ningún archivo.';

  @override
  String get exportSaveFailed =>
      'No se pudo guardar la exportación en este dispositivo. Verifica el almacenamiento disponible e inténtalo de nuevo.';

  @override
  String get syncInvalidFile =>
      'Omi no pudo subir un archivo en este formato. Contacta con soporte para obtener ayuda.';

  @override
  String get transcriptReadUnavailable => 'No podemos cargar esta transcripción en este momento.';

  @override
  String get connectDotStepPaste => 'Pega el mensaje copiado en tu Dot';

  @override
  String get connectDotSetUp => 'Configurar en Dot';

  @override
  String homeOfflineUpdated(String time) {
    return 'Sin conexión · Actualizado: $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'No se pudo actualizar · Actualizado: $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'Última actualización: $time';
  }

  @override
  String get trialReminderManageTitle => 'Manage your trial';

  @override
  String get trialReminderLoading => 'Loading your plan…';

  @override
  String get trialReminderLoadFailure =>
      'We couldn’t load your current plan. Refresh to check whether the trial has changed.';

  @override
  String trialReminderHeadline(String dateTime) {
    return 'Your Omi Pro trial ends $dateTime.';
  }

  @override
  String get trialReminderAnnualLabel => 'Annual';

  @override
  String trialReminderAnnualTerms(String firstCharge, String date, String renewalTerms) {
    return 'You pay $firstCharge on $date, then $renewalTerms.';
  }

  @override
  String get trialReminderAnnualTermsUnavailable =>
      'Your annual price couldn’t be confirmed. Refresh to check your trial terms.';

  @override
  String trialReminderMonthlyTerms(String firstCharge, String date, String renewalTerms) {
    return 'You pay $firstCharge on $date, then $renewalTerms.';
  }

  @override
  String trialReminderMonthlyRecurringTerms(String date, String renewalTerms) {
    return 'Your monthly plan starts $date. Future charges are $renewalTerms.';
  }

  @override
  String get trialReminderMonthlyTermsUnavailable =>
      'Your monthly price couldn’t be confirmed. Refresh to check your trial terms.';

  @override
  String trialReminderNoChargeToday(String dateTime) {
    return 'No charge today. Your current Omi Pro trial access continues through $dateTime.';
  }

  @override
  String trialReminderActionFailed(String date) {
    return 'We couldn’t confirm the change. Check your plan status or try again; the next charge may still be scheduled for $date.';
  }

  @override
  String trialReminderSwitched(String dateTime) {
    return 'Your plan will switch to Monthly at the end of your trial. No charge today. Your trial access continues through $dateTime.';
  }

  @override
  String trialReminderCancelled(String dateTime) {
    return 'Your trial is canceled. You won’t be charged when it ends, and your Omi Pro access continues through $dateTime.';
  }

  @override
  String get trialReminderCancelTrial => 'Cancel Trial';

  @override
  String get trialReminderNotificationTitle => 'Trial ends in 3 days';

  @override
  String get batteryAfterFirstCharge => 'La batería se muestra tras la primera carga (~20–30 min)';

  @override
  String get batteryChargingFirstReading => 'Batería en carga · lectura en ~20–30 min';

  @override
  String get batteryFirstChargeFullLabel => 'Carga completa';

  @override
  String get batteryFirstChargeFullValue => 'Unos 45–60 minutos';

  @override
  String get batteryFirstChargeReliableLabel => 'Lectura fiable';

  @override
  String get batteryFirstChargeReliableValue => 'Unos 20–30 minutos en el cargador';

  @override
  String get batteryFirstChargeSheetBody =>
      'El porcentaje de batería de tu Omi se vuelve fiable tras su primera carga. Hasta entonces, lo ocultamos para que no veas una cifra imprecisa.';

  @override
  String get batteryFirstChargeSheetTitle => 'Lectura de batería';

  @override
  String get batteryFirstChargeUnplugTip =>
      'Mientras se carga, la lectura puede permanecer oculta hasta que retires brevemente Omi del cargador.';

  @override
  String get pairingEmptyBlue => '¿Luz azul? Desconecta Omi de tu otro teléfono.';

  @override
  String get pairingEmptyRed => '¿Rojo fijo o parpadeante? Acerca Omi a tu iPhone.';

  @override
  String get pairingEmptyWake => '¿No hay luz? Pulsa una vez el botón de Omi. ¿Sigue apagado? Cárgalo.';

  @override
  String get useLocationInChat => 'Usar ubicación en el chat';

  @override
  String get useLocationInChatDesc =>
      'Comparte tu ubicación con el chat de Omi y la búsqueda web para obtener respuestas locales como el clima y lugares cercanos.';

  @override
  String get pairingTurnBluetoothOn => 'Activar Bluetooth';

  @override
  String get pairingAndroidBluetoothOff => 'El Bluetooth está desactivado. Actívalo para encontrar tu Omi.';

  @override
  String get pairingBluetoothWaiting => 'Omi buscará en cuanto el Bluetooth esté listo.';

  @override
  String get pairingBluetoothUnavailable => 'Revisa la configuración de Bluetooth de tu teléfono e inténtalo de nuevo.';

  @override
  String get pairingNearbyDevices => 'Permitir dispositivos cercanos';

  @override
  String get pairingNearbyReason => 'Omi necesita este permiso para encontrar tu wearable y conectarse a él.';

  @override
  String get pairingLocationReason => 'Esta versión de Android necesita acceso a la ubicación para encontrar tu Omi.';

  @override
  String get pairingNearbySettings => 'En Configuración, toca Permisos y permite Dispositivos cercanos para Omi.';

  @override
  String get pairingLocationSettings =>
      'En Configuración, toca Permisos y permite la ubicación para Omi mientras usas la app.';

  @override
  String get pairingBluetoothOffTitle => 'Activar el Bluetooth';

  @override
  String get pairingBluetoothWaitingTitle => 'Esperando el Bluetooth';

  @override
  String get pairingBluetoothUnavailableTitle => 'Bluetooth no disponible';

  @override
  String get setupGetOmiDevice => 'Consigue un Omi';

  @override
  String get pairingErrorTryAgain => 'No pudimos conectarnos. Inténtalo de nuevo.';
}
