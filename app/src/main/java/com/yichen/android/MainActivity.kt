package com.yichen.android

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import android.content.res.Configuration
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.AnimatedImageDrawable
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.InsetDrawable
import android.graphics.drawable.RippleDrawable
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.Build
import android.os.SystemClock
import android.net.Uri
import android.provider.OpenableColumns
import android.text.InputType
import android.text.InputFilter
import android.text.Editable
import android.text.TextWatcher
import android.text.TextUtils
import android.text.SpannableString
import android.text.Spanned
import android.text.style.AbsoluteSizeSpan
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.CheckBox
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.PopupMenu
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import android.widget.Toast
import android.widget.Switch
import android.window.OnBackInvokedCallback
import android.window.OnBackInvokedDispatcher
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONArray
import org.json.JSONObject
import com.yichen.android.workspace.ConversationDirectory
import com.yichen.android.workspace.WorkspaceClientOwner
import com.yichen.android.workspace.WorkspaceIdentityPort
import com.yichen.android.workspace.WorkspaceAppearancePort
import com.yichen.android.workspace.WorkspaceTransport
import com.yichen.android.workspace.WorkspaceRuntimePort
import com.yichen.android.workspace.WorkspaceException
import com.yichen.android.workspace.WorkspaceUi
import com.yichen.android.workspace.WorkspaceAuth
import com.yichen.android.workspace.WorkspaceProtocol
import com.yichen.android.workspace.WorkspacePreparedMedia
import com.yichen.android.workspace.server.ServerMemberClient
import com.yichen.android.workspace.server.ServerMemberNativePort
import com.yichen.android.workspace.server.ServerNativeOperation
import com.yichen.android.workspace.server.ServerMemberOwner
import com.yichen.android.workspace.server.ServerMemberScheduler
import com.yichen.android.workspace.server.ServerMemberIntentLane
import com.yichen.android.workspace.server.ServerIntentFile
import com.yichen.android.workspace.server.ServerMemberSelectionStore
import com.yichen.android.workspace.server.ServerMemberUi
import java.net.URI
import java.io.File
import java.util.TimeZone
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.atomic.AtomicReference
import java.util.concurrent.CompletableFuture
import java.util.concurrent.TimeUnit
import java.lang.ref.WeakReference
import java.time.LocalDate

class MainActivity : Activity() {
    private lateinit var owner: HubOwner
    internal val journalSourcePicker = JournalSourcePicker()
    private var workspaceUi: WorkspaceUi? = null
    private var serverMemberUi: ServerMemberUi? = null
    private var remoteConversationDocuments: RemoteConversationDocuments? = null
    private var workspaceObservation: (() -> Unit)? = null
    private var workspaceRenderedPeer: String? = null
    private var workspaceProjectionInitialized = false
    private var drawerSearchArea: View? = null
    private var drawerWorkspaceButton: Button? = null
    private lateinit var displayProfile: UiDisplayProfile
    private var rebuildingDisplay = false
    private lateinit var root: FrameLayout
    private lateinit var contentHost: FrameLayout
    private lateinit var chatPage: LinearLayout
    private lateinit var statusView: TextView
    private lateinit var conversationTitle: TextView
    private lateinit var workModeSelector: TextView
    private var workModeTitles = emptyMap<String, String>()
    private var workModeModelSession: String? = null
    private var workModeModelTitle: String? = null
    private var workModeRefreshKey: String? = null
    private var workModeReadSession: String? = null
    private var workModeChooserRequested = false
    private var workModeScope: MobileBridgeScopeFence.Scope? = null
    private var workModeReadPending = false
    private var workModeReadGeneration = 0L
    private val workModeReadFence = MobileBridgeScopeFence()
    private lateinit var activeTask: TextView
    private lateinit var workbenchRecovery: Button
    private lateinit var input: EditText
    private var replyComposer: ReplyComposer? = null
    private lateinit var send: ImageButton
    private var composerState: HubUiState? = null
    private var attachmentButton: ImageButton? = null
    private var stickerButton: ImageButton? = null
    private var attachmentStrip: LinearLayout? = null
    private var attachmentScroll: ScrollView? = null
    private var attachmentSignature = ""
    private lateinit var messages: LinearLayout
    private lateinit var streamingRow: LinearLayout
    private var displayedPreview: NativeChatPreview? = null
    private var replyHost: LocalReplyHost? = null
    private var replyScope: String? = null
    private lateinit var conversationScroll: LocalChatScrollView
    private lateinit var historyLoadButton: Button
    private lateinit var emptyConversation: LinearLayout
    private lateinit var emptyStatus: TextView
    private lateinit var emptyModelShortcut: Button
    private lateinit var confirmationControls: LinearLayout
    private lateinit var frontendFormButton: View
    private var frontendFormTarget: List<String>? = null
    private lateinit var approve: Button
    private lateinit var reject: Button
    private var drawer: FrameLayout? = null
    private var drawerScroll: ScrollView? = null
    private var drawerConversations: LinearLayout? = null
    private var drawerSearchTitle: TextView? = null
    private var drawerPersonalRow: View? = null
    private var drawerDirectorySource: String? = null
    private var drawerNewConversation: View? = null
    private var drawerPlanning: ComponentWebSurface? = null
    private var authoredComponentsHost: LinearLayout? = null
    private var homeComponentsHost: LinearLayout? = null
    private val pendingAuthoredLists = mutableSetOf<LinearLayout>()
    private val authoredComponentTitles = mutableMapOf<String, String>()
    private var drawerPlan: LinearLayout? = null
    private var drawerPlanningHeading: View? = null
    private var drawerPlanningToggle: ImageView? = null
    private var drawerPersonalIcon: View? = null
    private var drawerPersonalLabels: LinearLayout? = null
    private var drawerPersonalAccount: TextView? = null
    private var drawerPersonalName: TextView? = null
    private var drawerPersonalDetails: View? = null
    private var drawerDateWeather: TextView? = null
    private var drawerWeatherRefresh: Button? = null
    private var drawerAvatar: ImageView? = null
    private var drawerAvatarBitmap: android.graphics.Bitmap? = null
    private var drawerAvatarValue: String? = null
    private val personalNameViews = mutableListOf<TextView>()
    private val personalAvatarViews = mutableListOf<ImageView>()
    private var planningCreateButton: ImageButton? = null
    private var planningHeaderTitle: TextView? = null
    private var drawerPlanningShortcut: View? = null
    private var drawerPlanningExpanded = false
    private var drawerProjectionCompact = false
    private var drawerProjectionContentHeight = 0
    private var drawerImeVisible = false
    private var drawerSearchInput: EditText? = null
    private val handoffCleanupNotice = XingshiHandoffCleanupNotice()
    private val drawerSearchHandler = Handler(Looper.getMainLooper())
    private var drawerSearchTask: Runnable? = null
    private var drawerSearchQuery = ""
    private var drawerSearchGeneration = 0L
    private var drawerSearchOffset = 0L
    private var drawerSearchPage: ConversationSearchPage? = null
    private var drawerSearchPending = false
    private var drawerSearchFailed = false
    private var renderedConversationRevision = -1L
    private var drawerOpen = false
    private var drawerScrollPosition = 0
    private var settingsFromDrawer = false
    private val navigation = mutableListOf(CHAT)
    private val pages = linkedMapOf<String, ManagedPage>()
    private val pageScrollPositions = linkedMapOf<String, Int>()
    private var modelForm: ModelForm? = null
    private var sharedChannelsPage: SharedChannelsPage? = null
    private var emptyPet: MobilePetView? = null
    private var avatarPet: MobilePetView? = null
    private var emptyBrand: ImageView? = null
    private val petReplyConsumer = MobilePetReplyConsumer()
    private var petProjectionScope = ""
    private var petProjectionSession = ""
    private lateinit var deviceAccess: DeviceAccess
    private var modelDraft: ModelDraft? = null
    private var modelStatus: TextView? = null
    private var modelAvailability: TextView? = null
    private var modelConnectionValue: TextView? = null
    private var identitySettingSummary: TextView? = null
    private var appearanceValue: TextView? = null
    private var backgroundSummary: TextView? = null
    private var activeDialog: AlertDialog? = null
    private var microphoneSettingsPrompt: Pair<AlertDialog, () -> Boolean>? = null
    private var chatScrollPosition = 0
    private var chatFollowBottom = true
    private var backCallbackRegistered = false
    private var renderedMessageCount = 0
    private var renderedMessageOffset = 0L
    private var renderedPresentation = emptyList<ChatMessage>()
    private var renderedSessionId: String? = null
    private var renderedDraft: String? = null
    private var chatAssistantName: String? = null
    private val chatIdentityPresentation = ChatIdentityPresentation()
    private var chatAssistantAvatar: String? = null
    private var chatAssistantAvatarScope: MobileBridgeScopeFence.Scope? = null
    private var chatAvatarReadScope: MobileBridgeScopeFence.Scope? = null
    private var chatAvatarReadRevision: String? = null
    private var chatAvatarReadGeneration = 0L
    private var renderedIdentityScope: String? = null
    private var identityGate: LinearLayout? = null
    private var identityGateKey = ""
    private val identityModeSelection = IdentityGateSelection()
    private val identityMode: String get() = identityModeSelection.mode
    private var identityNotice: TextView? = null
    private val identityCommands = mutableListOf<Button>()
    private val identityInputs = mutableListOf<View>()
    private val identityUnavailableInputs = mutableSetOf<View>()
    private var selectedIdentityAccount = ""
    private var identityImportPicking = false
    private var selectedIdentityImportName = ""
    private val identityPageCommands = mutableListOf<Button>()
    private var identityPageStatus: TextView? = null
    private var identityDiagnosticsToggle: Button? = null
    private var identityDiagnosticsDetails: TextView? = null
    private var identityDiagnosticsExpanded = false
    private val secretInputs = mutableListOf<EditText>()
    private var pendingIdentityBackup: JSONObject? = null
    private var selectedIdentityImport: Uri? = null
    private var identityImportLabel: TextView? = null
    private var rememberLoginSelected = false
    private var rememberLoginDays = 3
    private var coreState: TextView? = null
    private var coreRevision: TextView? = null
    private var coreTarget: Switch? = null
    private var coreApply: Button? = null
    private var coreRenderedRevision = -1L
    private var inspirationPrompt: EditText? = null
    private var inspirationStatus: TextView? = null
    private var inspirationReference: TextView? = null
    private var inspirationResults: LinearLayout? = null
    private var inspirationGenerate: Button? = null
    private var inspirationStop: Button? = null
    private var inspirationRefresh: Button? = null
    private var renderedInspiration = ""
    private var workbenchPage: WorkbenchPage? = null
    private var skillPage: SkillPage? = null
    private var personaPage: PersonaPage? = null
    private var memeLibraryPage: MemeLibraryPage? = null
    private var memeLibrary: MobileMemeLibrary? = null
    private var frameworkStickerPage: FrameworkStickerLibraryPage? = null
    private var frameworkStickerImages: MobileMemeLibrary? = null
    private var frameworkStickerPanel: FrameworkStickerPanel? = null
    private val memeChatImages = mutableListOf<MemeChatImageView>()
    private val frameworkStickerChatImages = mutableListOf<FrameworkStickerChatImageView>()
    private var personaAvatarPicker: MobilePersonaAvatarPicker? = null
    private var personalProfile: MobilePersonalProfile? = null
    private var personaDisplayInfo: MobilePersonaDisplayInfo? = null
    private var personalProfilePage: PersonalProfilePage? = null
    private var personalWeather: MobileWeather? = null
    @Volatile private var personalContextScope: MobileBridgeScopeFence.Scope? = null
    private var wakeAudioPicker: MobileWakeAudioPicker? = null
    private var ttsVoicePicker: MobileTtsVoicePicker? = null
    private var chatBackground: MobileChatBackground? = null
    private var chatAppearance: MobileChatAppearance? = null
    private var chatAppearanceValues = ChatAppearanceValues()
    private var petController: MobilePetController? = null
    private var pixelAppearance: MobilePixelAppearanceController? = null
    private var lastTopPageRoute: String? = null
    private var storageDetailsPage: StorageDetailsPage? = null
    private var runtimePolicyPage: RuntimePolicyPage? = null
    private var beichenTokenUsagePage: BeichenTokenUsagePage? = null
    private var beichenTokenUsagePeriod = BeichenTokenUsagePage.Period.TODAY
    private var notebookPage: NotebookPage? = null
    private var speechSettingsPage: SpeechSettingsPage? = null
    private var automaticTasksPage: AutomaticTasksPage? = null
    private var backgroundExactStatus: TextView? = null
    private var backgroundNotificationStatus: TextView? = null
    private var formalMemoryPage: FormalMemoryPage? = null
    private var formalHintScope: String? = null
    private var formalHintBlocked: Boolean? = null
    private var formalHintState: String? = null
    private var formalAutomaticSettingsPage: FormalAutomaticSettingsPage? = null
    private var memoryBrowserPage: MemoryBrowserPage? = null
    private var memoryBrowserDataset: String? = null
    private var socialDirectoryPage: MemoryBrowserPage? = null
    private var socialGovernancePage: SocialGovernancePage? = null
    private var memoryMaintenancePage: MemoryMaintenancePage? = null
    private var maintenanceCanonicalId: String? = null
    private var maintenanceScope: String? = null
    private var formalCheckpoint: JSONObject? = null
    private var activityForeground = false
    private var allFilesAccess: MobileAllFilesAccess? = null
    private var microphoneButton: ImageButton? = null
    private var microphoneStatusView: TextView? = null
    private val microphoneUiHandler = Handler(Looper.getMainLooper())
    private val microphoneUiTick = object : Runnable {
        override fun run() { updateMicrophonePresentation() }
    }
    private var exitReasonsOutput: TextView? = null
    private var exitReasonsRefresh: ImageButton? = null
    private var exitReasonsBusy = false
    private var pendingCognitionExport: JSONObject? = null
    private var pendingCognitionImport: JSONObject? = null
    private var cognitionBackupStatus: TextView? = null
    private var cognitionBackupSource: TextView? = null
    private var cognitionBackupPreview: LinearLayout? = null
    private var cognitionBackupSummary: TextView? = null
    private var cognitionBackupDetails: TextView? = null
    private var cognitionBackupDetailsExpanded = false
    private val cognitionBackupCommands = mutableListOf<Button>()
    private val observer: (HubUiState) -> Unit = { render(it) }
    private val backCallback = OnBackInvokedCallback { handleBack() }
    private val rootBackConfirmation = RootBackConfirmation()
    private var rootBackHint: android.widget.Toast? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.setDecorFitsSystemWindows(false)
        owner = HubOwner.get(applicationContext)
        workspaceObservation = owner.workspaceClient().observe {
            runOnUiThread { if (::root.isInitialized && !isDestroyed) renderWorkspaceProjection() }
        }
        deviceAccess = DeviceAccess(this, { displayProfile }, {
            owner.currentIdentity().let { it.optBoolean("authenticated") && it.optBoolean("formal_ready") &&
                !it.optBoolean("native_identity_unknown") }
        }, { owner.currentIdentity().optString("auth_session_id") })
        owner.bindComponentActivity(this)
        owner.bindDeviceAccess(deviceAccess)
        owner.bindPhoneAlarmActivity(this)
        displayProfile = owner.currentDisplayProfile()
        personalProfile = MobilePersonalProfile(this, { owner.chatBackgroundBinding() }) {
            personalProfilePage?.project(); updatePersonalSummary()
            window.decorView.findViewWithTag<TextView>("unlockedIdentityNickname")?.text =
                identityNickname(owner.currentIdentity())
        }
        personaDisplayInfo = MobilePersonaDisplayInfo(this) { owner.chatBackgroundBinding() }
        personalContextScope = workModeIdentityScope(owner.snapshot())
        personalWeather = MobileWeather(this, { owner.chatBackgroundBinding() }) {
            updatePersonalSummary(); personalProfilePage?.project()
            owner.updatePlanningWeather()
        }
        chatBackground = MobileChatBackground(this, { owner.chatBackgroundBinding() },
            { navigation.lastOrNull() == "appearance" })
        chatAppearance = MobileChatAppearance(this, { owner.chatBackgroundBinding() },
            { navigation.lastOrNull() == "appearance" }, { applyChatAppearance(it) })
        petController = MobilePetController(this, { owner.petBinding() },
            { navigation.lastOrNull() == "avatar" }, { legacyPetEnabled() },
            { owner.petPresentation().refresh(); updatePetVisibility() }, runtime = owner.petPresentation())
        pixelAppearance = MobilePixelAppearanceController(this, owner.pixelAppearance(),
            { navigation.lastOrNull() == "avatar" }, { owner.workspaceClient().appearanceChanged() })
        renderedIdentityScope = authenticatedUiScope(owner.snapshot())
        restoreUiState(savedInstanceState)
        val selected = owner.snapshot()
        if (savedInstanceState != null && renderedIdentityScope != null &&
            savedInstanceState.getString("ui:identityScope") == renderedIdentityScope &&
            savedInstanceState.getString("ui:sessionId") == selected.selectedConversation.sessionId) {
            chatScrollPosition = savedInstanceState.getInt("ui:chatScroll")
            chatFollowBottom = savedInstanceState.getBoolean("ui:chatFollowBottom", true)
        } else {
            chatScrollPosition = selected.scrollY
            chatFollowBottom = selected.followBottom
        }
        buildContent(selected.draft)
        conversationScroll.bindConversation(selected.selectedConversation.sessionId, chatScrollPosition, chatFollowBottom)
        // PhoneWindow needs an installed decor before exposing its insets controller.
        window.insetsController?.setSystemBarsAppearance(
            WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS or WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS,
            WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS or WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS,
        )
        owner.attach(observer)
        if (owner.handleUserShareIntent(intent)) {
            owner.workspaceClient().selectLocal()
            showChatWorkspace()
        } else owner.handleCompletionLaunch(intent)
    }

    override fun onStart() {
        super.onStart()
        MobileDiagnosticLog.record("activity.foreground", "page=${navigation.last()}")
        activityForeground = true
        render(owner.snapshot())
        updatePetVisibility()
        formalMemoryPage?.setForeground(navigation.last() == "memory")
        formalAutomaticSettingsPage?.setForeground(navigation.last() == "experimental_auto")
        memoryBrowserPage?.setForeground(navigation.last() == "memory_browser")
        socialDirectoryPage?.setForeground(navigation.last() == "social_directory")
        memoryMaintenancePage?.setForeground(navigation.last() == "memory_maintenance")
        runtimePolicyPage?.setForeground(navigation.last() == "runtime_policy")
        notebookPage?.setForeground(navigation.last() == "notebook")
        speechSettingsPage?.setForeground(navigation.last() in setOf("voice", "device_voice"))
        automaticTasksPage?.setForeground(navigation.last() == "automation")
        workbenchPage?.setForeground(navigation.last() == "workbench")
        storageDetailsPage?.setForeground(navigation.last() == "storage")
        memeLibraryPage?.setForeground(navigation.last() == "memes")
        frameworkStickerPage?.setForeground(navigation.last() == "framework_stickers")
        updateMemeChatVisibility()
        serverMemberUi?.setVisible(navigation.last() == "server_member")
        owner.setForeground(observer, true)
        updateBeichenTokenUsagePage()
        if (navigation.last() == "about") refreshExitReasons()
    }

    override fun onResume() {
        super.onResume()
        if (::deviceAccess.isInitialized) deviceAccess.refresh()
        allFilesAccess?.refresh()
        personalWeather?.setForeground(true)
        refreshBackgroundStatus()
    }

    override fun onPause() {
        replyComposer?.dismissTransientUi()
        ReplyApplicationDialog.close(this)
        resetRootBackConfirmation()
        personalWeather?.setForeground(false)
        super.onPause()
    }

    override fun onPostResume() {
        super.onPostResume()
        journalSourcePicker.resume()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        MobileDiagnosticLog.record("activity.focus", "focused=$hasFocus page=${navigation.last()}")
        if (!hasFocus) resetRootBackConfirmation()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        if (AndroidShareIngress.isShare(intent)) captureViewState()
        if (owner.handleUserShareIntent(intent)) {
            owner.workspaceClient().selectLocal()
            showChatWorkspace()
        } else if (owner.handleCompletionLaunch(intent)) {
            drawerOpen = false
            navigation.clear(); navigation.add(CHAT)
            showTopPage()
        }
    }

    internal fun displaySharedDraft(sessionId: String, value: String) {
        if (owner.snapshot().selectedConversation.sessionId != sessionId || !::input.isInitialized) return
        input.setText(value)
        input.setSelection(input.text.length)
        renderedDraft = value
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        owner.voiceWakePermissionResult(this, requestCode, permissions, grantResults)
        if (requestCode == DeviceAccess.IMAGE_PERMISSION_REQUEST) deviceAccess.permissionResult()
        owner.completionPermissionResult(requestCode, permissions, grantResults)
        personalWeather?.permissionResult(requestCode, permissions, grantResults)
    }

    override fun onStop() {
        expandJournalReader(false)
        MobileDiagnosticLog.record("activity.background", "page=${navigation.last()}")
        microphoneUiHandler.removeCallbacks(microphoneUiTick)
        activityForeground = false
        personalWeather?.stopped()
        microphoneSettingsPrompt?.first?.dismiss()
        updatePetVisibility()
        formalCheckpoint = formalMemoryPage?.checkpoint() ?: formalCheckpoint
        formalMemoryPage?.setForeground(false)
        formalAutomaticSettingsPage?.setForeground(false)
        memoryBrowserPage?.setForeground(false)
        socialDirectoryPage?.setForeground(false)
        memoryMaintenancePage?.setForeground(false)
        runtimePolicyPage?.setForeground(false)
        beichenTokenUsagePage?.release()
        notebookPage?.setForeground(false)
        speechSettingsPage?.setForeground(false)
        automaticTasksPage?.setForeground(false)
        workbenchPage?.setForeground(false)
        storageDetailsPage?.setForeground(false)
        memeLibraryPage?.setForeground(false)
        frameworkStickerPage?.setForeground(false)
        frameworkStickerPanel?.release(); frameworkStickerPanel = null
        memeChatImages.forEach { it.setPresentationVisible(false) }
        frameworkStickerChatImages.forEach { it.setPresentationVisible(false) }
        updateMemeChatVisibility()
        serverMemberUi?.setVisible(false)
        personaPage?.clearSecrets()
        socialGovernancePage?.clearSecrets()
        clearIdentitySecrets()
        captureViewState()
        conversationScroll.setViewportActive(false)
        owner.setForeground(observer, false)
        super.onStop()
    }

    override fun onDestroy() {
        replyComposer?.close()
        replyHost?.close()
        ReplyApplicationDialog.close(this)
        journalSourcePicker.close()
        resetRootBackConfirmation()
        remoteConversationDocuments?.close(); remoteConversationDocuments = null
        workspaceObservation?.invoke(); workspaceObservation = null
        workspaceUi?.release(); workspaceUi = null
        serverMemberUi?.release(); serverMemberUi = null
        drawerPlanning?.setSidebarHeightListener(null)
        capturePageDrafts()
        sharedChannelsPage?.release()
        workbenchPage?.release()
        personaPage?.release()
        memeLibraryPage?.release(); memeLibraryPage = null
        memeLibrary?.release(); memeLibrary = null
        frameworkStickerPage?.release(); frameworkStickerPage = null
        frameworkStickerImages?.release(); frameworkStickerImages = null
        frameworkStickerPanel?.release(); frameworkStickerPanel = null
        memeChatImages.forEach { it.release() }; memeChatImages.clear()
        frameworkStickerChatImages.forEach { it.release() }; frameworkStickerChatImages.clear()
        personaAvatarPicker?.release(); personaAvatarPicker = null
        chatAvatarReadGeneration++; chatIdentityPresentation.release()
        personalProfilePage?.release(); personalProfilePage = null
        personalProfile?.release(); personalProfile = null
        personaDisplayInfo?.release(); personaDisplayInfo = null
        personalWeather?.release(); personalWeather = null
        drawerAvatar?.setImageBitmap(null); drawerAvatarBitmap?.recycle(); drawerAvatarBitmap = null
        wakeAudioPicker?.release(); wakeAudioPicker = null
        ttsVoicePicker?.release(); ttsVoicePicker = null
        chatBackground?.release(); chatBackground = null
        chatAppearance?.release(); chatAppearance = null
        petController?.release(); petController = null
        pixelAppearance?.release(); pixelAppearance = null
        storageDetailsPage?.release()
        runtimePolicyPage?.release()
        beichenTokenUsagePage?.release(); beichenTokenUsagePage = null
        notebookPage?.release()
        speechSettingsPage?.release()
        automaticTasksPage?.release()
        formalMemoryPage?.release()
        formalAutomaticSettingsPage?.release()
        memoryBrowserPage?.release()
        socialDirectoryPage?.release()
        socialGovernancePage?.release()
        memoryMaintenancePage?.release()
        owner.unbindDeviceAccess(deviceAccess)
        owner.unbindPhoneAlarmActivity(this)
        deviceAccess.close()
        invalidateDrawerSearch()
        if (backCallbackRegistered) onBackInvokedDispatcher.unregisterOnBackInvokedCallback(backCallback)
        modelForm?.clearSecret()
        sharedChannelsPage?.clearSecrets()
        clearIdentitySecrets()
        if (!isChangingConfigurations && (pendingIdentityBackup != null || identityImportPicking)) owner.finishIdentityDocumentOperation()
        if (!isChangingConfigurations) {
            pendingCognitionExport?.let { owner.cancelCognitionSelection(it) }
            pendingCognitionImport?.let { owner.cancelCognitionSelection(it) }
        }
        activeDialog?.dismiss()
        owner.detach(observer)
        owner.unbindComponentActivity(this)
        super.onDestroy()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        captureViewState()
        outState.putStringArrayList("ui:navigation", ArrayList(navigation))
        outState.putBoolean("ui:drawer", drawerOpen)
        outState.putBoolean("ui:drawerPlanning", drawerPlanningExpanded)
        outState.putBoolean("ui:settingsFromDrawer", settingsFromDrawer)
        outState.putString("ui:chatDraft", input.text.toString())
        outState.putString("ui:sessionId", owner.snapshot().selectedConversation.sessionId)
        outState.putString("ui:identityScope", authenticatedUiScope(owner.snapshot()))
        memoryBrowserDataset?.let { outState.putString("ui:memoryBrowserDataset", it) }
        outState.putString("ui:beichenTokenUsagePeriod", beichenTokenUsagePeriod.name)
        outState.putInt("ui:chatScroll", chatScrollPosition)
        outState.putBoolean("ui:chatFollowBottom", chatFollowBottom)
        outState.putInt("ui:drawerScroll", drawerScrollPosition)
        val scrolls = Bundle()
        pageScrollPositions.forEach { (page, position) -> scrolls.putInt(page, position) }
        outState.putBundle("ui:pageScrolls", scrolls)
        modelDraft?.let {
            outState.putString("ui:modelBaseUrl", it.baseUrl)
            outState.putString("ui:modelId", it.modelId)
            outState.putBoolean("ui:modelNonlocal", it.allowNonlocal)
        }
        pendingIdentityBackup?.let { outState.putString("ui:identityBackup", it.toString()) }
        (formalMemoryPage?.checkpoint() ?: formalCheckpoint)?.let { outState.putString("ui:formalCheckpoint", it.toString()) }
        maintenanceCanonicalId?.let { outState.putString("ui:maintenanceId", it) }
        maintenanceScope?.let { outState.putString("ui:maintenanceScope", it) }
        identityModeSelection.savedMode?.let { outState.putString("ui:identityMode", it) }
        outState.putBoolean("ui:identityImportPicking", identityImportPicking)
        outState.putString("ui:identityAccount", selectedIdentityAccount)
        selectedIdentityImport?.let { outState.putString("ui:identityImportSource", it.toString()) }
        outState.putString("ui:identityImportName", selectedIdentityImportName)
        pendingCognitionExport?.let { outState.putString("ui:cognitionExport", it.toString()) }
        pendingCognitionImport?.let { outState.putString("ui:cognitionImport", it.toString()) }
        super.onSaveInstanceState(outState)
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        captureViewState()
        val draft = input.text.toString()
        modelForm?.clearSecret()
        buildContent(draft)
        render(owner.snapshot())
    }

    private fun restoreUiState(state: Bundle?) {
        if (state == null) return
        identityModeSelection.restore(state.getString("ui:identityMode"))
        identityImportPicking = state.getBoolean("ui:identityImportPicking", false)
        selectedIdentityAccount = state.getString("ui:identityAccount").orEmpty()
        selectedIdentityImport = state.getString("ui:identityImportSource")?.let { value ->
            runCatching { Uri.parse(value).takeIf { it.scheme == "content" } }.getOrNull()
        }
        selectedIdentityImportName = state.getString("ui:identityImportName").orEmpty().take(256)
        val source = authenticatedUiScope(owner.snapshot())
        if (source == null || state.getString("ui:identityScope") != source) return
        memoryBrowserDataset = state.getString("ui:memoryBrowserDataset")
            ?.takeIf { it in MemoryBrowserPage.subjectiveDatasets }
        beichenTokenUsagePeriod = BeichenTokenUsagePage.Period.entries.firstOrNull {
            it.name == state.getString("ui:beichenTokenUsagePeriod")
        } ?: BeichenTokenUsagePage.Period.TODAY
        pendingCognitionExport = state.getString("ui:cognitionExport")?.let { runCatching { JSONObject(it) }.getOrNull() }
            ?.takeIf { owner.cognitionSelectionCurrent(it) }
        pendingCognitionImport = state.getString("ui:cognitionImport")?.let { runCatching { JSONObject(it) }.getOrNull() }
            ?.takeIf { owner.cognitionSelectionCurrent(it) }
        maintenanceScope = state.getString("ui:maintenanceScope")
        maintenanceCanonicalId = state.getString("ui:maintenanceId")?.takeIf {
            it.length in 1..512 && maintenanceScope == memoryScope(owner.snapshot())
        }
        formalCheckpoint = state.getString("ui:formalCheckpoint")?.let { runCatching { JSONObject(it) }.getOrNull() }
        val restoredNavigation = state.getStringArrayList("ui:navigation")
        if (!restoredNavigation.isNullOrEmpty() && restoredNavigation.first() == CHAT &&
            restoredNavigation.all { it in PAGE_KEYS || isAuthoredComponentRoute(it) }) {
            navigation.clear()
            restoredNavigation.map(::canonicalRoute).forEach { route ->
                if (navigation.lastOrNull() != route) navigation.add(route)
            }
            if (maintenanceCanonicalId == null) navigation.removeAll { it == "memory_maintenance" }
        }
        drawerOpen = state.getBoolean("ui:drawer") && navigation.last() in setOf(CHAT, "server_member")
        drawerPlanningExpanded = state.getBoolean("ui:drawerPlanning")
        settingsFromDrawer = state.getBoolean("ui:settingsFromDrawer")
        drawerScrollPosition = state.getInt("ui:drawerScroll")
        state.getBundle("ui:pageScrolls")?.let { scrolls ->
            scrolls.keySet().filter { it in PAGE_KEYS }.forEach { page ->
                pageScrollPositions[canonicalRoute(page)] = scrolls.getInt(page)
            }
        }
        if (state.containsKey("ui:modelBaseUrl")) {
            modelDraft = ModelDraft(state.getString("ui:modelBaseUrl").orEmpty(),
                state.getString("ui:modelId").orEmpty(), state.getBoolean("ui:modelNonlocal"))
        }
        state.getString("ui:identityBackup")?.let {
            pendingIdentityBackup = runCatching { JSONObject(it) }.getOrNull()
        }
        if (!owner.currentIdentity().optBoolean("authenticated")) {
            navigation.clear()
            navigation.add(CHAT)
            drawerOpen = false
        }
    }

    private fun captureViewState() {
        if (navigation.last() == CHAT && !remoteWorkspaceSelected()) rememberChatViewport()
        pages.forEach { (page, container) -> container.scroll?.let { pageScrollPositions[page] = it.scrollY } }
        drawerScrollPosition = drawerScroll?.scrollY ?: drawerScrollPosition
        modelForm?.let { modelDraft = it.draft() }
        capturePageDrafts()
        owner.saveViewport(input.text.toString(), chatScrollPosition, chatFollowBottom)
    }

    private fun capturePageDrafts() {
        val scope = memoryScope(owner.snapshot())
        personaPage?.let { owner.rememberFormDraft("persona", scope, it.checkpoint()) }
        memeLibraryPage?.let { owner.rememberFormDraft("memes", memeScope(owner.snapshot()), it.checkpoint()) }
        frameworkStickerPage?.let { owner.rememberFormDraft("framework_stickers", frameworkStickerScope(owner.snapshot()), it.checkpoint()) }
        personalProfilePage?.let { owner.rememberFormDraft("personal", scope, it.checkpoint()) }
        notebookPage?.let { owner.rememberFormDraft("notebook", scope, it.checkpoint()) }
        runtimePolicyPage?.let { owner.rememberFormDraft("runtime_policy", scope, it.checkpoint()) }
        sharedChannelsPage?.let { owner.rememberFormDraft(MobileChannelOwner.BEICHEN.draftKey, scope, it.captureDraft()) }
        speechSettingsPage?.let { owner.rememberFormDraft("speech", scope, it.captureDraft()) }
        workbenchPage?.let { owner.rememberFormDraft("workbench", scope, it.captureDraft()) }
        automaticTasksPage?.let { owner.rememberFormDraft("automation", scope, it.checkpoint()) }
        if (memoryBrowserDataset == null) memoryBrowserPage?.let {
            owner.rememberFormDraft("memory_browser", scope, it.captureDraft())
        }
    }

    private fun rememberChatViewport() {
        val viewport = conversationScroll.viewport()
        chatScrollPosition = viewport.scrollY
        chatFollowBottom = viewport.followBottom
    }

    private fun buildContent(draft: String) {
        allFilesAccess = null
        workspaceUi?.release(); workspaceUi = null
        serverMemberUi?.release(); serverMemberUi = null
        owner.resetHistoryWindow()
        resetRootBackConfirmation()
        capturePageDrafts()
        invalidateDrawerSearch()
        modelForm?.clearSecret()
        sharedChannelsPage?.release()
        sharedChannelsPage = null
        emptyPet?.setPresentationEnabled(false)
        avatarPet?.setPresentationEnabled(false)
        emptyPet = null
        avatarPet = null
        emptyBrand = null
        clearIdentitySecrets()
        secretInputs.clear()
        identityGate = null
        identityGateKey = ""
        identityNotice = null
        identityCommands.clear()
        identityInputs.clear()
        identityUnavailableInputs.clear()
        identityPageCommands.clear()
        identitySettingSummary = null
        cognitionBackupStatus = null
        cognitionBackupSource = null
        cognitionBackupPreview = null
        cognitionBackupSummary = null
        cognitionBackupDetails = null
        cognitionBackupDetailsExpanded = false
        cognitionBackupCommands.clear()
        coreState = null
        coreRevision = null
        coreTarget = null
        coreApply = null
        coreRenderedRevision = -1L
        inspirationPrompt = null
        inspirationStatus = null
        inspirationReference = null
        inspirationResults = null
        inspirationGenerate = null
        inspirationStop = null
        inspirationRefresh = null
        renderedInspiration = ""
        authoredComponentsHost = null
        homeComponentsHost = null
        pendingAuthoredLists.clear()
        authoredComponentTitles.clear()
        workbenchPage?.release()
        workbenchPage = null
        skillPage?.release()
        skillPage = null
        personaPage?.release()
        personaPage = null
        memeLibraryPage?.release(); memeLibraryPage = null
        frameworkStickerPage?.release(); frameworkStickerPage = null
        frameworkStickerPanel?.release(); frameworkStickerPanel = null
        memeChatImages.forEach { it.release() }; memeChatImages.clear()
        frameworkStickerChatImages.forEach { it.release() }; frameworkStickerChatImages.clear()
        personalProfilePage?.release(); personalProfilePage = null
        storageDetailsPage?.release()
        storageDetailsPage = null
        runtimePolicyPage?.release()
        runtimePolicyPage = null
        beichenTokenUsagePage?.release(); beichenTokenUsagePage = null
        notebookPage?.release()
        notebookPage = null
        speechSettingsPage?.release()
        speechSettingsPage = null
        wakeAudioPicker?.release(); wakeAudioPicker = null
        ttsVoicePicker?.release(); ttsVoicePicker = null
        automaticTasksPage?.release()
        automaticTasksPage = null
        formalCheckpoint = formalMemoryPage?.checkpoint() ?: formalCheckpoint
        formalMemoryPage?.release()
        formalMemoryPage = null
        formalAutomaticSettingsPage?.release()
        formalAutomaticSettingsPage = null
        memoryBrowserPage?.release()
        memoryBrowserPage = null
        socialDirectoryPage?.release()
        socialDirectoryPage = null
        socialGovernancePage?.release()
        socialGovernancePage = null
        memoryMaintenancePage?.release()
        memoryMaintenancePage = null
        renderedMessageCount = 0
        renderedMessageOffset = 0L
        renderedSessionId = null
        replyScope = null
        displayedPreview = null
        renderedDraft = null
        modelForm = null
        modelStatus = null
        modelAvailability = null
        modelConnectionValue = null
        appearanceValue = null
        backgroundSummary = null
        backgroundExactStatus = null
        backgroundNotificationStatus = null
        pages.clear()
        drawerPlanning?.setSidebarHeightListener(null)
        drawerPlanning = null
        drawerPlan = null
        drawerPlanningHeading = null; drawerPlanningToggle = null
        drawerPersonalIcon = null
        drawerPersonalLabels = null
        drawerPersonalAccount = null
        drawerPersonalName = null; drawerDateWeather = null; drawerWeatherRefresh = null
        drawerPersonalDetails = null
        drawerAvatar?.setImageBitmap(null); drawerAvatar = null
        drawerAvatarBitmap?.recycle(); drawerAvatarBitmap = null; drawerAvatarValue = null
        personalNameViews.clear(); personalAvatarViews.clear()
        planningCreateButton = null; planningHeaderTitle = null
        drawerPlanningShortcut = null
        drawerProjectionCompact = false
        drawerProjectionContentHeight = dp(displayProfile.drawerProjectionHeight)
        drawer = null
        drawerScroll = null
        drawerConversations = null
        drawerSearchTitle = null
        drawerPersonalRow = null
        drawerDirectorySource = null
        drawerNewConversation = null
        drawerSearchInput = null
        drawerSearchArea = null
        drawerWorkspaceButton = null
        renderedConversationRevision = -1L
        root = FrameLayout(this).apply {
            setBackgroundColor(Palette.background)
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
            setOnApplyWindowInsetsListener { view, insets ->
                val safe = insets.getInsets(WindowInsets.Type.systemBars() or
                    WindowInsets.Type.displayCutout() or WindowInsets.Type.ime())
                view.setPadding(safe.left, safe.top, safe.right, safe.bottom)
                drawerImeVisible = insets.isVisible(WindowInsets.Type.ime())
                if (drawerImeVisible) resetRootBackConfirmation()
                drawerScroll?.post { updateDrawerPresentation() }
                insets
            }
        }
        contentHost = FrameLayout(this).apply { visibility = View.GONE }
        root.addView(contentHost, FrameLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        chatPage = buildChatPage()
        input.setText(draft)
        contentHost.addView(chatPage, FrameLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        workspaceUi = WorkspaceUi(this, owner.workspaceClient(), displayProfile,
            { openDrawer() }, ::showChatWorkspace, openHome = { navigate("home") }, openServer = {
                showServerMember(join = false)
            }, loadMedia = owner.workspaceClient()::loadMedia,
            openStickers = ::openRemoteFrameworkStickerPanel,
            pickFiles = { current, selected -> remoteDocuments().pick(current, selected) },
            pickImages = { current, selected -> remoteDocuments().pickImages(current, selected) },
            saveMedia = { message, part, name, mime, size, current, complete ->
                remoteDocuments().save(name, mime, size, current, { reply -> owner.workspaceClient().loadMedia(message, part, reply) }, complete)
            },
            serverSelected = { navigation.lastOrNull() == "server_member" },
            serverWorkspaces = owner::serverMemberClient,
            joinServer = { showServerMember(join = true) }).also {
            it.applyAppearance(chatAppearanceValues)
            contentHost.addView(it.chatView, FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        }
        navigation.drop(1).forEach { ensurePage(it) }
        // Install the current identity surface before the first decor can be drawn.
        renderIdentityGate(owner.snapshot())
        setContentView(root)
        showTopPage()
        if (drawerOpen && identityGate == null) showDrawer()
        root.requestApplyInsets()
    }

    private fun remoteWorkspaceSelected() = owner.workspaceClient().snapshot().selectedPeerId != null

    private fun showServerMember(join: Boolean) {
        if (navigation.lastOrNull() == "server_member") {
            if (drawerOpen) closeDrawer()
        } else navigate("server_member")
        if (navigation.lastOrNull() != "server_member") return
        if (join) serverMemberUi?.showJoinForm() else serverMemberUi?.showWorkspace()
    }

    private fun showChatWorkspace() {
        closeDrawer()
        navigation.clear(); navigation.add(CHAT)
        showTopPage()
        renderWorkspaceProjection()
    }

    private fun openLocalChat() {
        if (!owner.currentIdentity().optBoolean("authenticated")) return
        if (navigation.lastOrNull() == CHAT && !remoteWorkspaceSelected()) {
            closeDrawer()
            return
        }
        // Change only the visible source. Do not retire the connection or its accepted tasks.
        owner.workspaceClient().selectLocal()
        showChatWorkspace()
    }

    private fun applyWorkspaceVisibility() {
        val chatting = navigation.lastOrNull() == CHAT
        val remote = remoteWorkspaceSelected()
        chatPage.visibility = if (chatting && !remote) View.VISIBLE else View.GONE
        conversationScroll.setViewportActive(activityForeground && chatting && !remote && contentHost.visibility == View.VISIBLE)
        workspaceUi?.chatView?.visibility = if (chatting && remote) View.VISIBLE else View.GONE
        drawerSearchArea?.visibility = if (remote || navigation.lastOrNull() == "server_member") View.GONE else View.VISIBLE
    }

    private fun renderWorkspaceProjection() {
        val snapshot = owner.workspaceClient().snapshot()
        val selected = snapshot.selectedPeerId
        renderWorkspaceLabel()
        if (snapshot.identity == null) {
            applyWorkspaceVisibility()
            updatePetVisibility()
            return
        }
        val changed = workspaceProjectionInitialized && selected != workspaceRenderedPeer
        if (changed && navigation.lastOrNull() == CHAT) {
            if (workspaceRenderedPeer == null) {
                rememberChatViewport()
                captureViewState()
            }
            drawerSearchQuery = ""
            drawerSearchInput?.setText("")
            invalidateDrawerSearch()
            navigation.clear(); navigation.add(CHAT)
            closeDrawer()
            renderedConversationRevision = -1L
            showTopPage()
            renderConversationList(owner.snapshot(), force = true)
        }
        workspaceRenderedPeer = selected
        workspaceProjectionInitialized = true
        applyWorkspaceVisibility()
        updatePetVisibility()
    }

    private fun renderWorkspaceLabel() {
        frameworkStickerPanel?.refresh()
        updateWorkspacePicker()
    }

    private fun updateWorkspacePicker() {
        val button = drawerWorkspaceButton ?: return
        val snapshot = owner.workspaceClient().snapshot()
        val title = when {
            navigation.lastOrNull() == "server_member" -> owner.serverWorkspaceLabel()?.let { "服务器 · $it" } ?: "服务器"
            snapshot.selectedPeerId != null -> snapshot.peers.find { it.id == snapshot.selectedPeerId }
                ?.let { "个人设备 · ${it.label}" } ?: "个人设备"
            else -> "切换工作区"
        }
        if (button.text != title) {
            button.text = title
            button.contentDescription = if (title == "切换工作区") title else "$title，切换工作区"
        }
    }

    private fun buildChatPage(): LinearLayout {
        val page = vertical().apply { tag = "page:chat" }
        val header = ChatChrome.toolbar(this, displayProfile)
        header.addView(iconButton(R.drawable.ic_ui_menu, R.string.ui_open_drawer).apply {
            tag = "nav:drawer"
            setOnClickListener { openDrawer() }
        }, squareParams())
        val headings = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        headings.setPadding(gap(8), 0, gap(8), 0)
        conversationTitle = label(R.string.hub_title, 20f, true).apply {
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
        }
        val titleRow = LinearLayout(this).apply { gravity = Gravity.CENTER_VERTICAL }
        titleRow.addView(conversationTitle, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        workModeSelector = label(R.string.ui_work_mode_auto, 12f).apply {
            tag = "chat:work-mode"
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
            maxWidth = dp(112)
            minimumHeight = dp(displayProfile.touchTarget)
            gravity = Gravity.CENTER_VERTICAL
            setPadding(gap(6), 0, gap(6), 0)
            setTextColor(Palette.muted)
            background = touchBackground(Color.TRANSPARENT)
            setCompoundDrawablesRelative(null, null, sizedIcon(this@MainActivity,
                R.drawable.ic_ui_chevron_down, dp(14)), null)
            compoundDrawablePadding = gap(3)
            isFocusable = true
            setOnClickListener { selectWorkMode() }
        }
        titleRow.addView(workModeSelector)
        titleRow.addView(iconButton(R.drawable.ic_ui_smile, R.string.ui_pet_summon).apply {
            tag = "chat:pet-summon"
            setOnClickListener {
                if (navigation.lastOrNull() == CHAT && !drawerOpen && !remoteWorkspaceSelected())
                    petController?.summon()
            }
        }, squareParams())
        headings.addView(titleRow)
        statusView = label(R.string.status_disconnected, 13f).apply {
            tag = "chat:status"
            setTextColor(Palette.muted)
            maxLines = 2
            ellipsize = TextUtils.TruncateAt.END
            setPadding(0, gap(3), 0, 0)
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        headings.addView(statusView)
        header.addView(headings, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        header.addView(iconButton(R.drawable.ic_ui_home, R.string.ui_open_home).apply {
            tag = "nav:home"
            setOnClickListener { navigate("home") }
        }, squareParams())
        page.addView(header)
        addDivider(page)
        activeTask = TextView(this).apply {
            tag = "chat:active-task"
            textSize = displayProfile.font(13)
            setTextColor(Palette.accent)
            minHeight = dp(displayProfile.touchTarget)
            gravity = Gravity.CENTER_VERTICAL
            setPadding(contentInset(), gap(8), contentInset(), gap(8))
            background = touchBackground(Palette.accentSoft)
            visibility = View.GONE
            isFocusable = true
            setCompoundDrawablesRelative(sizedIcon(this@MainActivity, R.drawable.ic_ui_clock,
                dp(displayProfile.toolbarGlyph)), null, sizedIcon(this@MainActivity,
                R.drawable.ic_ui_chevron_right, dp(displayProfile.chevron)), null)
            compoundDrawableTintList = ColorStateList.valueOf(Palette.accent)
            compoundDrawablePadding = gap(8)
            setOnClickListener {
                captureViewState()
                owner.openActiveConversation()
                closeDrawer()
            }
        }
        page.addView(activeTask, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        workbenchRecovery = commandButton(R.string.ui_workbench_resume, R.drawable.ic_ui_network, false).apply {
            tag = "workbench:resume"; visibility = View.GONE
            setOnClickListener { owner.resumeWorkbenchFeedback() }
        }
        page.addView(workbenchRecovery, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
            marginStart = contentInset(); marginEnd = contentInset(); topMargin = gap(6); bottomMargin = gap(6)
        })
        val readingArea = FrameLayout(this)
        readingArea.addView(ImageView(this).apply {
            tag = "chat:background"
            chatBackground?.attach(this)
        }, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        val insets = localChatMediaInsets()
        val inset = dp(insets.outer)
        val endInset = inset - dp(insets.hubExtra)
        messages = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPaddingRelative(inset, gap(18), endInset, 0)
            tag = "chat:messages"
        }
        streamingRow = vertical().apply {
            setPaddingRelative(inset, 0, endInset, 0)
            tag = "chat:stream"
            visibility = View.GONE
        }
        if (replyHost == null) replyHost = LocalReplyHost(this, owner::currentLocalChatMediaScope,
            ::localReplyVisible, owner::replyReady, owner::verifyReply, ::insertReplyFollowUp,
            owner::allocateRemoteDocumentCode, { work, failed -> owner.remoteDocumentTask(true, work, failed) })
        conversationScroll = LocalChatScrollView(this).apply {
            tag = "chat:scroll"
            isFillViewport = true
            historyLoadButton = commandButton(R.string.ui_history_load, R.drawable.ic_ui_info, false).apply {
                visibility = View.GONE
                setOnClickListener {
                    conversationScroll.preserveForHistoryPrepend { historyHeaderHeight() + messages.height }
                    owner.loadOlderMessages()
                }
            }
            addView(LinearLayout(this@MainActivity).apply {
                orientation = LinearLayout.VERTICAL
                addView(historyLoadButton)
                addView(messages)
                addView(streamingRow)
                setPadding(0, 0, 0, gap(16))
            }, ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        readingArea.addView(conversationScroll, FrameLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        emptyConversation = vertical().apply {
            tag = "chat:empty"
            gravity = Gravity.CENTER
            setPadding(gap(20), gap(24), gap(20), gap(24))
            emptyBrand = ImageView(this@MainActivity).apply {
                setImageResource(R.drawable.yichen_brand)
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
                scaleType = ImageView.ScaleType.FIT_CENTER
                visibility = View.VISIBLE
            }.also { addView(it, LinearLayout.LayoutParams(dp(displayProfile.emptyLogo), dp(displayProfile.emptyLogo))) }
        }
        emptyStatus = label(R.string.status_disconnected, 14f).apply {
            setTextColor(Palette.muted)
            setBackgroundColor(Palette.surface)
            setPadding(0, gap(14), 0, gap(16))
        }
        emptyConversation.addView(emptyStatus, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        emptyModelShortcut = commandButton(R.string.ui_identity, R.drawable.ic_ui_user).apply {
            tag = "chat:model-shortcut"
            setOnClickListener {
                settingsFromDrawer = false
                when (emptyShortcutPage(owner.snapshot())) {
                    "identity" -> listOf("settings", "identity").forEach { navigate(it) }
                    "model" -> listOf("settings", "beichen", "furnace", "model").forEach { navigate(it) }
                }
            }
        }
        emptyConversation.addView(emptyModelShortcut, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        readingArea.addView(emptyConversation, FrameLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER))
        emptyPet = MobilePetView(this).apply {
            setDisplayProfile(displayProfile)
            setDraggable(true)
            setPresentationEnabled(petEnabled())
        }.also {
            readingArea.addView(it, FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            petController?.attachChat(it)
        }
        page.addView(readingArea, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        confirmationControls = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.END
            visibility = View.GONE
            setPadding(contentInset(), gap(4), contentInset(), gap(4))
        }
        reject = commandButton(R.string.reject_interaction, R.drawable.ic_ui_x, false).apply {
            tag = "chat:reject"
            setOnClickListener { owner.interact("", "rejected") }
        }
        approve = commandButton(R.string.approve_interaction, R.drawable.ic_ui_check).apply {
            tag = "chat:approve"
            setOnClickListener { owner.interact("", "accepted") }
        }
        confirmationControls.addView(reject, LinearLayout.LayoutParams(0,
            ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = gap(8) })
        confirmationControls.addView(approve, LinearLayout.LayoutParams(0,
            ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        page.addView(confirmationControls)
        frontendFormButton = commandButton(R.string.frontend_form_open, R.drawable.ic_ui_pencil).apply {
            tag = "chat:input-form"
            visibility = View.GONE
            setOnClickListener { showFrontendForm() }
        }
        page.addView(frontendFormButton, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
            marginStart = contentInset(); marginEnd = contentInset()
        })
        page.addView(buildComposer())
        return page
    }

    private fun showFrontendForm() {
        val state = owner.snapshot()
        val interaction = state.pendingInteraction?.takeIf { it.kind == "input" } ?: return
        val schema = interaction.expectedFormatJson ?: return
        val target = listOf(state.identity.optString("auth_session_id"), state.selectedConversation.sessionId,
            interaction.runId, interaction.interactionId)
        fun current(): Boolean {
            val value = owner.snapshot()
            return value.identity.optBoolean("authenticated") && navigation.last() == CHAT &&
                target == listOf(value.identity.optString("auth_session_id"), value.selectedConversation.sessionId,
                    value.pendingInteraction?.runId.orEmpty(), value.pendingInteraction?.interactionId.orEmpty()) &&
                value.activeRunSessionId == value.selectedConversation.sessionId
        }
        if (!current() || state.busy) return
        val answer = EditText(this).apply {
            hint = getString(R.string.ui_sequence_form_reply)
            textSize = displayProfile.font(16)
            setTextColor(Palette.ink)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
            minLines = 3; maxLines = 8
            isSaveEnabled = false
            filters = arrayOf(android.text.InputFilter.LengthFilter(32768))
        }
        activeDialog?.dismiss()
        val dialog = AlertDialog.Builder(this).setTitle(R.string.frontend_form_open)
            .setMessage(interaction.prompt)
            .setView(answer)
            .setNegativeButton(android.R.string.cancel, null)
            .apply {
                if (interaction.sequenceDelegateAvailable) setNeutralButton(R.string.frontend_form_delegate, null)
            }
            .setPositiveButton(R.string.frontend_form_send, null).create()
        frontendFormTarget = target
        activeDialog = dialog
        dialog.setOnDismissListener {
            if (activeDialog === dialog) activeDialog = null
            if (frontendFormTarget == target) frontendFormTarget = null
        }
        dialog.setOnShowListener {
            if (interaction.sequenceDelegateAvailable) {
                dialog.getButton(AlertDialog.BUTTON_NEUTRAL).apply {
                    contentDescription = getString(R.string.frontend_form_delegate_description)
                    setOnClickListener {
                        if (!current()) { dialog.dismiss(); return@setOnClickListener }
                        owner.interact("", "", stillCurrent = ::current, accepted = { dialog.dismiss() },
                            delegateFrontend = true)
                    }
                }
            }
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                if (!current()) { dialog.dismiss(); return@setOnClickListener }
                val reply = answer.text.toString().trim()
                if (reply.isBlank()) {
                    android.widget.Toast.makeText(this, R.string.frontend_form_text_boundary,
                        android.widget.Toast.LENGTH_LONG).show()
                    return@setOnClickListener
                }
                owner.interact(reply, "", stillCurrent = ::current, accepted = { dialog.dismiss() })
            }
        }
        dialog.show()
    }

    private fun selectWorkMode() {
        refreshWorkModes(showChooser = true)
    }

    private fun workModeIdentityScope(state: HubUiState) = workModeIdentityScope(state.identity)

    private fun workModeIdentityScope(identity: JSONObject): MobileBridgeScopeFence.Scope? =
        authenticatedIdentityScope(identity)?.let { MobileBridgeScopeFence.Scope(it, identity.optLong("generation")) }

    private fun authenticatedIdentityScope(identity: JSONObject) = identity.takeIf { it.optBoolean("authenticated") }
        ?.optString("auth_session_id")?.takeIf { it.isNotBlank() && it != "null" }

    private fun refreshWorkModes(showChooser: Boolean) {
        val state = owner.snapshot()
        val sessionId = state.selectedConversation.sessionId
        val scope = workModeIdentityScope(state) ?: return
        if (workModeReadPending && workModeScope == scope && workModeReadSession == sessionId) {
            if (showChooser) workModeChooserRequested = true
            return
        }
        workModeReadFence.bind(scope)
        val authority = workModeReadFence.capture()
        val ticket = ++workModeReadGeneration
        workModeScope = scope
        workModeReadPending = true
        workModeReadSession = sessionId
        workModeChooserRequested = showChooser
        owner.requestModule("work_modes", "snapshot", JSONObject().put("session_id", sessionId)) { data, error ->
            if (ticket != workModeReadGeneration || !workModeReadFence.accepts(authority)) return@requestModule
            workModeReadPending = false
            val chooserRequested = workModeChooserRequested
            workModeChooserRequested = false
            val current = owner.snapshot()
            if (isDestroyed || isFinishing || workModeIdentityScope(current) != scope ||
                current.selectedConversation.sessionId != sessionId) return@requestModule
            if (data == null || error != null || data.has("_host_error")) {
                if (chooserRequested) android.widget.Toast.makeText(this, R.string.ui_work_mode_unavailable, android.widget.Toast.LENGTH_SHORT).show()
                return@requestModule
            }
            val modes = data.optJSONArray("work_modes") ?: return@requestModule
            val titles = linkedMapOf<String, String>()
            for (index in 0 until modes.length()) {
                val mode = modes.getJSONObject(index)
                titles[mode.optString("mode_id_text", mode.get("mode_id").toString())] = mode.getString("title")
            }
            workModeTitles = titles
            workModeModelSession = sessionId
            workModeModelTitle = data.optString("model_mode_title").takeIf { it.isNotBlank() }
            workModeScope = scope
            updateChatAssistantName(data.opt("ai_name") as? String, data.opt("basic_persona_revision")?.toString())
            render(current)
            if (!chooserRequested) return@requestModule
            val selected = owner.currentWorkModeOverride()
            val choices = listOf<Pair<String?, String>>(null to getString(R.string.ui_work_mode_auto)) + titles.toList()
            val popup = PopupMenu(this, workModeSelector)
            popup.menu.setGroupCheckable(0, true, true)
            choices.forEachIndexed { index, (id, title) ->
                popup.menu.add(0, index, index, title).apply { isCheckable = true; isChecked = id == selected }
            }
            popup.setOnMenuItemClickListener { item ->
                val latest = owner.snapshot()
                if (ticket == workModeReadGeneration && workModeIdentityScope(latest) == scope &&
                    latest.selectedConversation.sessionId == sessionId) owner.selectWorkMode(choices[item.itemId].first)
                true
            }
            popup.show()
        }
    }

    private fun updateMicrophonePresentation() {
        microphoneUiHandler.removeCallbacks(microphoneUiTick)
        val recording = owner.microphoneRecording
        val seconds = if (recording) ((SystemClock.elapsedRealtime() - owner.microphoneStartedAt) / 1000).coerceAtLeast(0) else 0
        val label = when {
            recording -> getString(R.string.ui_microphone_elapsed, String.format(java.util.Locale.ROOT, "%02d:%02d", seconds / 60, seconds % 60))
            owner.microphonePreparing -> getString(R.string.ui_microphone_preparing)
            owner.microphoneBusy -> getString(R.string.ui_microphone_sending)
            else -> ""
        }
        microphoneStatusView?.apply {
            visibility = if (label.isEmpty()) View.GONE else View.VISIBLE
            if (text.toString() != label) text = label
        }
        microphoneButton?.apply {
            setImageResource(if (recording) R.drawable.ic_ui_square else android.R.drawable.ic_btn_speak_now)
            imageTintList = ColorStateList.valueOf(if (recording) Palette.error else Palette.accent)
            contentDescription = getString(if (recording) R.string.ui_microphone_complete else R.string.ui_microphone_start)
            stateDescription = label.takeIf { it.isNotEmpty() }
        }
        if (recording && activityForeground && navigation.last() == CHAT)
            microphoneUiHandler.postDelayed(microphoneUiTick, 1000L)
    }

    private fun buildComposer(): View {
        composerState = null
        val container = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        attachmentStrip = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(contentInset(), 0, contentInset(), 0)
        }
        attachmentScroll = ScrollView(this).apply {
            tag = "chat:attachments"
            visibility = View.GONE
            addView(attachmentStrip)
        }.also { container.addView(it, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(displayProfile.touchTarget * 2))) }
        attachmentSignature = ""
        microphoneStatusView = TextView(this).apply {
            tag = "chat:recording-status"
            textSize = displayProfile.font(13)
            setTextColor(Palette.error)
            setPadding(contentInset(), gap(4), contentInset(), 0)
            visibility = View.GONE
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_NONE
        }.also { container.addView(it) }
        attachmentButton = iconButton(android.R.drawable.ic_input_add, R.string.ui_attachment_add).apply {
            tag = "chat:attachment_add"
            setOnClickListener { owner.pickUserAttachments(this@MainActivity) }
        }
        stickerButton = iconButton(R.drawable.ic_ui_smile, R.string.ui_sticker_panel).apply {
            tag = "chat:stickers"
            setOnClickListener { openLocalFrameworkStickerPanel() }
        }
        replyComposer?.close()
        input = ReplyComposerEditText(this).apply {
            tag = "chat:input"
            setHint(R.string.message_hint)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE or
                InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            ChatChrome.editor(this, displayProfile)
            isSaveEnabled = false
            filters = arrayOf(InputFilter.LengthFilter(ConversationStore.MAX_DRAFT_CHARS))
        }
        replyComposer = ReplyComposer(input, displayProfile, ConversationStore.MAX_DRAFT_CHARS)
        microphoneButton = iconButton(android.R.drawable.ic_btn_speak_now, R.string.ui_speech_microphone).apply {
            tag = "chat:microphone"
            fun startFromUi() {
                if (checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) != android.content.pm.PackageManager.PERMISSION_GRANTED) {
                    requestPermissions(arrayOf(android.Manifest.permission.RECORD_AUDIO), 809)
                } else owner.startMicrophone()
            }
            setOnClickListener {
                if (isEnabled) {
                    if (owner.microphoneRecording) owner.finishMicrophone() else startFromUi()
                }
            }
        }
        send = iconButton(R.drawable.ic_ui_arrow_up, R.string.send_message).apply {
            tag = "chat:send"
            isEnabled = false
            setOnClickListener {
                val current = owner.snapshot()
                val action = composerActionState(current)
                if (!action.enabled) return@setOnClickListener
                if (action.action == ComposerPrimaryAction.CANCEL) {
                    owner.cancelActive()
                    return@setOnClickListener
                }
                val tapped = android.os.SystemClock.elapsedRealtime()
                val submittedDraft = input.text.toString()
                val text = submittedDraft
                val attachments = owner.userAttachments()
                if (text.isNotBlank() || attachments.isNotEmpty()) {
                    val submittedSession = current.selectedConversation.sessionId
                    val submittedAuthSession = current.identity.optString("auth_session_id")
                    val submittedGeneration = current.identity.optLong("generation")
                    val accepted = { clearAcceptedComposerDraft(submittedSession, submittedAuthSession,
                        submittedGeneration, submittedDraft) }
                    rememberChatViewport()
                    owner.saveViewport(submittedDraft, chatScrollPosition, chatFollowBottom)
                    if (current.pendingInteraction?.kind == "input" &&
                        current.activeRunSessionId == submittedSession) {
                        owner.interact(text, "", accepted = accepted, attachmentTokens = attachments.map { it.token })
                    } else {
                        owner.submit(text, accepted = accepted, attachmentTokens = attachments.map { it.token })
                    }
                }
                MobileDiagnosticLog.record("ui.send", "dispatch_ms=${android.os.SystemClock.elapsedRealtime() - tapped}")
            }
        }
        // Typing reuses the last render instead of reading the owner's storage-backed snapshot.
        input.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(value: CharSequence?, start: Int, count: Int, after: Int) = Unit
            override fun onTextChanged(value: CharSequence?, start: Int, before: Int, count: Int) = Unit
            override fun afterTextChanged(value: Editable?) { composerState?.let(::renderComposerAction) }
        })
        container.addView(ChatChrome.composer(this, displayProfile, input,
            leading = listOfNotNull(attachmentButton, microphoneButton, replyComposer?.formatButton),
            trailing = listOfNotNull(stickerButton, send)))
        return container
    }

    private fun composerInputAllowed(state: HubUiState): Boolean {
        val manualInputAllowed = manualConversationInputAllowed(state.activeRunId, state.activeRunSessionId,
            state.selectedConversation.sessionId, state.pendingInteraction?.kind)
        return memoryScope(state) != null && !state.busy && !owner.microphoneBusy && !owner.voiceWakeInputBusy &&
            !owner.userAttachmentBusy && !state.interactionProjectionPending && manualInputAllowed
    }

    private fun composerActionState(state: HubUiState) = composerPrimaryAction(input.text,
        hasAttachments = owner.userAttachments().isNotEmpty(),
        hasActiveTask = state.activeRunId != null || owner.hasPendingExecution(),
        canSend = composerInputAllowed(state),
        canCancel = owner.hasPendingExecution() || (state.activeRunId != null && !state.busy))

    private fun renderComposerAction(state: HubUiState) {
        val action = composerActionState(state)
        val cancelling = action.action == ComposerPrimaryAction.CANCEL
        send.setImageResource(if (cancelling) R.drawable.ic_ui_square else R.drawable.ic_ui_arrow_up)
        send.contentDescription = getString(if (cancelling) R.string.cancel_run else R.string.send_message)
        send.tooltipText = send.contentDescription
        send.isEnabled = action.enabled
        UiSemantics.icon(send, if (cancelling) UiSemantics.CommandRole.DANGER else UiSemantics.CommandRole.PRIMARY)
        send.alpha = if (send.isEnabled) 1f else 0.35f
    }

    private fun clearAcceptedComposerDraft(sessionId: String, authSessionId: String,
        generation: Long, submittedDraft: String) {
        val current = owner.snapshot()
        if (!current.identity.optBoolean("authenticated") ||
            current.identity.optString("auth_session_id") != authSessionId ||
            current.identity.optLong("generation") != generation ||
            current.selectedConversation.sessionId != sessionId || !current.draft.isEmpty() ||
            input.text.toString() != submittedDraft) return
        // The store has accepted this exact draft; no intermediate render is required.
        input.text.clear()
        renderedDraft = current.draft
    }

    private fun renderUserAttachments() {
        val prepared = owner.userAttachments()
        val signature = prepared.joinToString("|") { it.token }
        attachmentScroll?.visibility = if (prepared.isEmpty()) View.GONE else View.VISIBLE
        if (signature == attachmentSignature) return
        attachmentSignature = signature
        attachmentStrip?.removeAllViews()
        prepared.forEach { file ->
            val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
            row.addView(TextView(this).apply {
                text = if (file.isLocalReference) "${file.filename} · 本地引用" else
                    getString(R.string.ui_attachment_selected, file.filename, (file.size + 1023) / 1024)
                textSize = displayProfile.font(13)
                setTextColor(Palette.ink)
                maxLines = 1
                ellipsize = TextUtils.TruncateAt.END
            }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            row.addView(iconButton(R.drawable.ic_ui_x, R.string.ui_attachment_remove).apply {
                tag = "chat:attachment_remove:${file.token}"
                contentDescription = getString(R.string.ui_attachment_remove_named, file.filename)
                setOnClickListener { owner.removeUserAttachment(file.token) }
            }, squareParams())
            attachmentStrip?.addView(row)
        }
    }

    private fun openMemoryBrowser(dataset: String? = null) {
        if (!owner.currentIdentity().optBoolean("authenticated")) return
        if (owner.snapshot().formalLibraryReadBlocked) return
        require(dataset == null || dataset in MemoryBrowserPage.subjectiveDatasets)
        if (memoryBrowserDataset != dataset) {
            captureViewState()
            memoryBrowserPage?.release(); memoryBrowserPage = null
            pages.remove("memory_browser")?.let { contentHost.removeView(it.view) }
            pageScrollPositions.remove("memory_browser")
            memoryBrowserDataset = dataset
        }
        if (navigation.last() == "memory_browser") {
            ensurePage("memory_browser")
            showTopPage()
            render(owner.snapshot())
        } else navigate("memory_browser")
    }

    private fun navigate(page: String) {
        if (!owner.currentIdentity().optBoolean("authenticated")) return
        val route = canonicalRoute(page)
        if (ManualLibraryAccess.blocksRoute(route, owner.snapshot().formalLibraryReadBlocked)) return
        if (route !in PAGE_KEYS && !isAuthoredComponentRoute(route)) return
        if (route == "workspaces") { workspaceUi?.showWorkspaceDialog(); return }
        if (navigation.last() == route) {
            if (page == "workbench_model") workbenchPage?.selectModels()
            return
        }
        resetRootBackConfirmation()
        owner.cancelMicrophone()
        captureViewState()
        clearIdentitySecrets()
        if (navigation.last() == "model") { modelForm?.clearSecret(); sharedChannelsPage?.clearSecrets() }
        hideKeyboard()
        closeDrawer()
        navigation.add(route)
        ensurePage(route)
        if (page == "workbench_model") workbenchPage?.selectModels()
        showTopPage()
        render(owner.snapshot())
        if (route == "experimental_core") owner.refreshGovernance()
        if (route == "workbench") owner.refreshWorkbench()
        if (route == "about") refreshExitReasons()
    }

    private fun updateBeichenTokenUsagePage() {
        val page = beichenTokenUsagePage ?: return
        val visible = activityForeground && !isFinishing && !drawerOpen && navigation.lastOrNull() == BEICHEN_TOKEN_USAGE
        page.project(visible, if (visible) owner.beichenTokenUsageTicket() else null)
    }

    private fun refreshExitReasons() {
        val output = exitReasonsOutput ?: return
        if (exitReasonsBusy || !activityForeground || navigation.last() != "about") return
        exitReasonsBusy = true
        exitReasonsRefresh?.isEnabled = false
        output.setText(R.string.ui_exit_reasons_loading)
        val appContext = applicationContext
        Thread({
            val result = runCatching { MobileExitReasons.read(appContext) }
            runOnUiThread {
                exitReasonsBusy = false
                if (!isDestroyed && !isFinishing && exitReasonsOutput === output) {
                    exitReasonsRefresh?.isEnabled = true
                    output.text = result.fold(onSuccess = { records ->
                        if (records.isEmpty()) getString(R.string.ui_exit_reasons_empty)
                        else {
                            val format = java.text.DateFormat.getDateTimeInstance()
                            records.joinToString("\n\n") {
                                "${format.format(java.util.Date(it.timestamp))}\n${it.reason}\n${it.processName}"
                            }
                        }
                    }, onFailure = { getString(R.string.ui_exit_reasons_unavailable) })
                }
            }
        }, "yichen-exit-projection").start()
    }

    private fun canonicalRoute(page: String) = when (page) {
        "device_voice" -> "voice"
        "workbench_model" -> "workbench"
        "tools" -> "skill"
        "framework_catalog", "components" -> "module_preview"
        else -> page
    }

    private fun openSettings(fromDrawer: Boolean) {
        settingsFromDrawer = fromDrawer
        navigate("settings")
    }

    private fun showTopPage() {
        if (navigation.lastOrNull() != "component:user.journal") expandJournalReader(false)
        resetRootBackConfirmation()
        val current = navigation.last()
        val route = canonicalRoute(current)
        if (lastTopPageRoute == "voice" && route != "voice") {
            speechSettingsPage?.cancelWakeAudioImport()
            speechSettingsPage?.cancelTtsVoiceImport()
            wakeAudioPicker?.cancelPending()
            ttsVoicePicker?.release(); ttsVoicePicker = null
        }
        if (lastTopPageRoute == "avatar" && route != "avatar") {
            petController?.cancelPending()
            pixelAppearance?.cancelPending()
        }
        lastTopPageRoute = route
        applyWorkspaceVisibility()
        pages.forEach { (key, page) -> page.view.visibility = if (key == current) View.VISIBLE else View.GONE }
        owner.refreshComponentVisibility()
        updatePetVisibility()
        chatBackground?.refresh()
        petController?.refresh()
        pixelAppearance?.refresh()
        formalMemoryPage?.setForeground(activityForeground && current == "memory")
        formalAutomaticSettingsPage?.setForeground(activityForeground && current == "experimental_auto")
        memoryBrowserPage?.setForeground(activityForeground && current == "memory_browser")
        socialDirectoryPage?.setForeground(activityForeground && current == "social_directory")
        memoryMaintenancePage?.setForeground(activityForeground && current == "memory_maintenance")
        runtimePolicyPage?.setForeground(activityForeground && current == "runtime_policy")
        updateBeichenTokenUsagePage()
        notebookPage?.setForeground(activityForeground && current == "notebook")
        speechSettingsPage?.setForeground(activityForeground && current in setOf("voice", "device_voice"))
        if (activityForeground && current == "model") sharedChannelsPage?.refresh()
        workbenchPage?.setForeground(activityForeground && current == "workbench")
        serverMemberUi?.setVisible(activityForeground && current == "server_member")
        automaticTasksPage?.setForeground(activityForeground && current == "automation")
        storageDetailsPage?.setForeground(activityForeground && current == "storage")
        memeLibraryPage?.setForeground(activityForeground && current == "memes")
        frameworkStickerPage?.setForeground(activityForeground && current == "framework_stickers")
        frameworkStickerPanel?.refresh()
        updateMemeChatVisibility()
        if (activityForeground && current in setOf("home", "module_preview")) refreshAuthoredComponents()
        if (current != CHAT || remoteWorkspaceSelected()) {
            pages[current]?.let { page ->
                page.scroll?.let { scroll -> scroll.post { scroll.scrollTo(0, pageScrollPositions[current] ?: 0) } }
            }
        }
        updateBackCallback()
    }

    private fun handleBack(): Boolean {
        if (frameworkStickerPanel?.handleBack() == true) return true
        if (root.rootWindowInsets?.isVisible(WindowInsets.Type.ime()) == true) {
            resetRootBackConfirmation()
            hideKeyboard()
            return true
        }
        activeDialog?.takeIf { it.isShowing }?.let {
            resetRootBackConfirmation()
            it.cancel()
            return true
        }
        if (drawerOpen) {
            resetRootBackConfirmation()
            closeDrawer()
            return true
        }
        if (navigation.last() == CHAT && remoteWorkspaceSelected() && workspaceUi?.handleBack() == true) return true
        if (navigation.size == 1 && navigation.last() == CHAT) return handleRootBack()
        resetRootBackConfirmation()
        if (!owner.currentIdentity().optBoolean("authenticated")) {
            render(owner.snapshot())
            return true
        }
        if (navigation.last() == "model" && sharedChannelsPage?.goBack() == true) return true
        if (navigation.last() == "workbench" && workbenchPage?.handleBack() == true) return true
        if (navigation.last() == "server_member" && serverMemberUi?.handleBack() == true) return true
        if (navigation.last() == "automation" && automaticTasksPage?.handleBack() == true) return true
        if (navigation.last() == "memory_browser" && memoryBrowserPage?.handleBack() == true) return true
        if (navigation.last() == "memes" && memeLibraryPage?.handleBack() == true) return true
        if (navigation.last() == "framework_stickers" && frameworkStickerPage?.handleBack() == true) return true
        if (navigation.last() == "social_directory" && socialDirectoryPage?.handleBack() == true) return true
        if (navigation.last() == "personal") {
            val source = authenticatedUiScope(owner.snapshot())
            if (personalProfilePage?.confirmLeave {
                    if (!isDestroyed && navigation.last() == "personal" && source == authenticatedUiScope(owner.snapshot())) popTopPage()
                } == true) return true
        }
        val current = navigation.last()
        if (current in setOf("planning", "inspiration", "component:user.journal")) {
            val source = authenticatedUiScope(owner.snapshot())
            val page = pages[current]?.view
            val route = navigation.toList()
            if (owner.handleComponentBack(current.removePrefix("component:")) { handled ->
                if (!handled && !isDestroyed && !isFinishing && navigation == route &&
                    pages[current]?.view === page && source != null && authenticatedUiScope(owner.snapshot()) == source) {
                    popTopPage()
                }
            }) return true
        }
        return popTopPage()
    }

    private fun handleRootBack(): Boolean {
        rootBackHint?.cancel()
        rootBackHint = null
        if (rootBackConfirmation.request(android.os.SystemClock.elapsedRealtime())) {
            moveTaskToBack(true)
        } else {
            rootBackHint = android.widget.Toast.makeText(this, R.string.ui_back_again_background,
                android.widget.Toast.LENGTH_SHORT).also { it.show() }
        }
        return true
    }

    private fun resetRootBackConfirmation() {
        rootBackConfirmation.reset()
        rootBackHint?.cancel()
        rootBackHint = null
    }

    private fun popTopPage(): Boolean {
        if (navigation.size <= 1) return false
        resetRootBackConfirmation()
        captureViewState()
        if (navigation.last() == "cognition_backup") owner.cancelCognitionPreview()
        if (navigation.last() == "model") { modelForm?.clearSecret(); sharedChannelsPage?.clearSecrets() }
        navigation.removeAt(navigation.lastIndex)
        showTopPage()
        if (navigation.last() == CHAT && settingsFromDrawer) {
            settingsFromDrawer = false
            openDrawer()
        }
        return true
    }

    private fun updateBackCallback() {
        if (!backCallbackRegistered) {
            onBackInvokedDispatcher.registerOnBackInvokedCallback(
                OnBackInvokedDispatcher.PRIORITY_DEFAULT, backCallback)
            backCallbackRegistered = true
        }
    }

    private fun hideKeyboard() {
        currentFocus?.clearFocus()
        window.insetsController?.hide(WindowInsets.Type.ime())
    }

    private fun openDrawer() {
        resetRootBackConfirmation()
        hideKeyboard()
        if (!remoteWorkspaceSelected()) rememberChatViewport()
        drawerOpen = true
        updatePetVisibility()
        showDrawer()
        updateBackCallback()
    }

    private fun closeDrawer() {
        owner.cancelPlanningSidebarNavigation()
        drawerScrollPosition = drawerScroll?.scrollY ?: drawerScrollPosition
        drawer?.visibility = View.GONE
        contentHost.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_AUTO
        drawerOpen = false
        personalWeather?.sync()
        owner.refreshComponentVisibility()
        updatePetVisibility()
        updateBackCallback()
    }

    private fun showDrawer() {
        // Preserve the outgoing draft before drawer search can hold the store lock.
        captureViewState()
        val overlay = drawer ?: buildDrawer().also {
            drawer = it
            root.addView(it, FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        }
        overlay.visibility = View.VISIBLE
        contentHost.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
        overlay.bringToFront()
        updateWorkspacePicker()
        renderConversationList(owner.snapshot())
        if (navigation.lastOrNull() == "server_member") serverMemberUi?.onDrawerOpened()
        else if (remoteWorkspaceSelected()) workspaceUi?.onDrawerOpened()
        owner.refreshComponentVisibility()
        if (drawerPlanningExpanded) drawerPlanning?.refresh()
        personalWeather?.sync()
        updatePersonalSummary()
        drawerScroll?.post {
            updateDrawerPresentation()
            drawerScroll?.scrollTo(0, if (drawerProjectionCompact) 0 else drawerScrollPosition)
        }
    }

    private fun buildDrawer(): FrameLayout {
        val overlay = FrameLayout(this).apply {
            tag = "page:drawer"
            accessibilityPaneTitle = getString(R.string.ui_conversations)
        }
        overlay.addView(View(this).apply {
            tag = "drawer:scrim"
            contentDescription = getString(R.string.ui_close_drawer)
            setBackgroundColor(Palette.scrim)
            isFocusable = true
            setOnClickListener { closeDrawer() }
        }, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        val contents = vertical().apply {
            setPadding(gap(12), gap(4), gap(12), gap(8))
            setBackgroundColor(Palette.surface)
            isClickable = true
        }
        val upper = vertical().apply { setPadding(gap(12), gap(4), gap(12), 0) }
        val personal = userSummary(true).apply {
            tag = "drawer:personal"
            setPaddingRelative(gap(10), 0, 0, 0)
        }
        drawerPersonalRow = personal
        upper.addView(personal,
            LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        val directory = ConversationDirectory(this, displayProfile)
        upper.addView(horizontal().apply {
            gravity = Gravity.CENTER_VERTICAL
            addView(directory.home(::openLocalChat).apply { tag = "drawer:local" },
                LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            addView(iconButton(R.drawable.ic_ui_message_plus, R.string.ui_new_conversation).apply {
                tag = "drawer:new-conversation"
                drawerNewConversation = this
                setOnClickListener {
                    if (navigation.lastOrNull() != CHAT || remoteWorkspaceSelected()) return@setOnClickListener
                    captureViewState()
                    if (owner.newConversation()) closeDrawer()
                }
            }, squareParams())
        })
        upper.addView(Button(this).apply {
            drawerWorkspaceButton = this
            tag = "drawer:workspaces"
            tooltipText = "切换工作区"
            textSize = displayProfile.font(16)
            gravity = Gravity.START or Gravity.CENTER_VERTICAL
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
            isAllCaps = false
            minWidth = 0
            minHeight = 0
            minimumWidth = dp(displayProfile.touchTarget)
            minimumHeight = dp(displayProfile.touchTarget)
            setPadding(gap(10) + (dp(displayProfile.conversationIconBox) - dp(displayProfile.toolbarGlyph)) / 2, 0, gap(10), 0)
            setTextColor(Palette.ink)
            background = touchBackground(Color.TRANSPARENT)
            setCompoundDrawablesRelative(sizedIcon(this@MainActivity, R.drawable.ic_category_workspace, dp(displayProfile.toolbarGlyph)), null,
                sizedIcon(this@MainActivity, R.drawable.ic_ui_chevron_down, dp(displayProfile.chevron)), null)
            compoundDrawableTintList = ColorStateList.valueOf(NavigationCategory.WORKSPACE.ink)
            compoundDrawablePadding = gap(10)
            setOnClickListener { workspaceUi?.showWorkspaceDialog() }
        }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        updateWorkspacePicker()
        val planningHeading = horizontal().apply {
            tag = "drawer:planning-toggle"
            visibility = if (drawerPlanningExpanded) View.VISIBLE else View.GONE
            gravity = Gravity.CENTER_VERTICAL; minimumHeight = dp(displayProfile.touchTarget)
            isFocusable = true; background = touchBackground(Color.TRANSPARENT)
            addView(ImageView(this@MainActivity).apply {
                setImageResource(R.drawable.ic_category_plan)
                imageTintList = ColorStateList.valueOf(NavigationCategory.ORGANIZATION.ink)
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            }, LinearLayout.LayoutParams(dp(displayProfile.toolbarGlyph), dp(displayProfile.toolbarGlyph)).apply { marginEnd = gap(10) })
            addView(label(R.string.ui_planning, 16f), LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            addView(ImageView(this@MainActivity).apply {
                setImageResource(R.drawable.ic_ui_chevron_down); setColorFilter(Palette.muted)
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
                drawerPlanningToggle = this
            }, LinearLayout.LayoutParams(dp(displayProfile.toolbarGlyph), dp(displayProfile.toolbarGlyph)))
            setOnClickListener { toggleDrawerPlanning() }
        }
        drawerPlanningHeading = planningHeading
        val plan = vertical().apply {
            tag = "drawer:plan"
            visibility = if (drawerPlanningExpanded) View.VISIBLE else View.INVISIBLE
        }
        drawerPlan = plan
        drawerPersonalDetails?.let { plan.addView(it) }
        val planning = owner.componentSurface("planning", displayProfile.percent, this, sidebar = true)
        drawerPlanning = planning
        (planning.view.parent as? ViewGroup)?.removeView(planning.view)
        plan.addView(planning.view, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, drawerProjectionContentHeight))
        planning.setSidebarHeightListener { height ->
            if (!isDestroyed && drawerPlanning === planning && height != drawerProjectionContentHeight) {
                drawerProjectionContentHeight = height
                planning.view.layoutParams = planning.view.layoutParams.apply { this.height = height }
                updateDrawerPresentation()
            }
        }
        val conversations = vertical().apply { tag = "drawer:conversations" }
        drawerConversations = conversations
        contents.addView(planningHeading, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        contents.addView(plan, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
            if (drawerPlanningExpanded) ViewGroup.LayoutParams.WRAP_CONTENT else 0))
        contents.addView(directory.section(getString(R.string.ui_search_results)).apply {
            tag = "drawer:directory-title"
            drawerSearchTitle = this
        })
        contents.addView(conversations)
        val searchArea = vertical().apply {
            setPadding(gap(20), gap(4), gap(20), gap(12))
            setBackgroundColor(Palette.surface)
        }
        drawerSearchArea = searchArea
        searchArea.visibility = if (remoteWorkspaceSelected() || navigation.lastOrNull() == "server_member") View.GONE else View.VISIBLE
        val search = EditText(this).apply {
            tag = "drawer:search"
            hint = getString(R.string.ui_search_conversations)
            contentDescription = hint
            textSize = displayProfile.font(14)
            setTextColor(Palette.ink)
            setHintTextColor(Palette.muted)
            inputType = InputType.TYPE_CLASS_TEXT
            setSingleLine(true)
            isSaveEnabled = false
            filters = arrayOf(InputFilter.LengthFilter(ConversationStore.MAX_SEARCH_CHARS))
            minimumHeight = dp(displayProfile.touchTarget)
            setText(drawerSearchQuery)
            addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
                    drawerSearchQuery = s?.toString()?.takeUnless { it.isBlank() }.orEmpty()
                    drawerSearchOffset = 0L
                    requestDrawerSearch()
                }
                override fun afterTextChanged(s: Editable?) {}
            })
        }
        drawerSearchInput = search
        search.setOnFocusChangeListener { _, _ -> updateDrawerPresentation() }
        searchArea.addView(horizontal().apply {
            gravity = Gravity.CENTER_VERTICAL
            addView(search, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            addView(iconButton(R.drawable.ic_ui_x, R.string.ui_search_clear).apply {
                tag = "drawer:search-clear"
                setOnClickListener { search.setText("") }
            }, squareParams())
        })
        val scroll = ScrollView(this).apply {
            isFillViewport = true
            setBackgroundColor(Palette.surface)
            addView(contents)
        }
        drawerScroll = scroll
        renderConversationList(owner.snapshot())
        // In a short landscape window a stacked header and search can consume every chat row.
        val configuration = resources.configuration
        val split = configuration.screenWidthDp >= 520 && configuration.screenHeightDp < 480
        val panel = if (split) horizontal().apply {
            isBaselineAligned = false
            val rail = vertical().apply {
                addView(upper)
                addView(View(this@MainActivity), LinearLayout.LayoutParams(1, 0, 1f))
                addView(searchArea)
            }
            addView(ScrollView(this@MainActivity).apply {
                isFillViewport = true
                addView(rail)
            }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 0.46f))
            addView(directory.divider(), LinearLayout.LayoutParams(dp(1), ViewGroup.LayoutParams.MATCH_PARENT))
            addView(scroll, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 0.54f))
        } else vertical().apply {
            addView(upper, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            addDivider(this)
            addView(scroll, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
            addView(searchArea, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        panel.setBackgroundColor(Palette.surface)
        panel.isClickable = true
        fun panelWidth(available: Int) = if (split) (available * 0.90f).toInt().coerceAtMost(dp(660))
            else (available * 0.82f).toInt().coerceAtMost(dp(360))
        overlay.addView(panel, FrameLayout.LayoutParams(panelWidth(resources.displayMetrics.widthPixels),
            ViewGroup.LayoutParams.MATCH_PARENT, Gravity.START))
        updateDrawerPresentation()
        overlay.addOnLayoutChangeListener { _, left, top, right, bottom, _, _, _, _ ->
            val width = panelWidth(right - left)
            if (panel.layoutParams.width != width) {
                panel.layoutParams = (panel.layoutParams as FrameLayout.LayoutParams).apply { this.width = width }
            }
        }
        scroll.addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ ->
            scroll.post { if (drawerScroll === scroll) updateDrawerPresentation() }
        }
        return overlay
    }

    private fun updateDrawerPresentation(resetResults: Boolean = false) {
        val scroll = drawerScroll ?: return
        val plan = drawerPlan ?: return
        val local = navigation.lastOrNull() != "server_member" && !remoteWorkspaceSelected()
        val compact = displayProfile.drawerUsesSearchPresentation(
            local && drawerSearchQuery.isNotEmpty(), local && drawerImeVisible && drawerSearchInput?.hasFocus() == true)
        val changed = compact != drawerProjectionCompact
        val editing = compact && drawerImeVisible
        drawerPersonalRow?.visibility = if (editing) View.GONE else View.VISIBLE
        drawerWorkspaceButton?.visibility = if (editing) View.GONE else View.VISIBLE
        if (changed) {
            drawerProjectionCompact = compact
            drawerPersonalIcon?.visibility = if (compact) View.GONE else View.VISIBLE
            drawerPersonalAccount?.visibility = if (compact) View.GONE else View.VISIBLE
            drawerPersonalLabels?.setPadding(if (compact) 0 else gap(10), 0, gap(4), 0)
        }
        drawerPlanningShortcut?.visibility = View.VISIBLE
        drawerPlanningShortcut?.isSelected = drawerPlanningExpanded
        drawerPlanningHeading?.visibility = if (compact || !drawerPlanningExpanded) View.GONE else View.VISIBLE
        drawerPlanningHeading?.contentDescription = if (drawerPlanningExpanded) "收起规划" else "展开规划"
        drawerPlanningToggle?.rotation = if (drawerPlanningExpanded) 180f else 0f
        val showPlanning = drawerPlanningExpanded && !compact
        // Keep the same WebView measured while its optional projection is collapsed.
        plan.visibility = if (showPlanning) View.VISIBLE else View.INVISIBLE
        plan.importantForAccessibility = if (showPlanning) View.IMPORTANT_FOR_ACCESSIBILITY_AUTO
            else View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
        val height = if (showPlanning) ViewGroup.LayoutParams.WRAP_CONTENT else 0
        val margin = if (showPlanning) gap(8) else 0
        val params = plan.layoutParams as LinearLayout.LayoutParams
        if (params.height != height || params.topMargin != margin || params.bottomMargin != margin) {
            plan.layoutParams = params.apply { this.height = height; topMargin = margin; bottomMargin = margin }
        }
        if (changed || resetResults) scroll.post { scroll.scrollTo(0, 0) }
    }

    private fun toggleDrawerPlanning() {
        drawerPlanningExpanded = !drawerPlanningExpanded
        updateDrawerPresentation()
        owner.refreshComponentVisibility()
        if (drawerPlanningExpanded) {
            drawerPlanning?.refresh()
            drawerScroll?.post { drawerScroll?.smoothScrollTo(0, 0) }
        }
    }

    private fun showDrawerPlanningMenu(anchor: View) {
        PopupMenu(this, anchor).apply {
            menu.add(0, 0, 0, if (drawerPlanningExpanded) "收起规划概览" else "展开规划概览")
            menu.add(0, 1, 0, R.string.ui_calendar)
            menu.add(0, 2, 1, R.string.ui_tasks)
            menu.add(0, 3, 2, R.string.ui_budget)
            setOnMenuItemClickListener { item ->
                if (item.itemId == 0) {
                    toggleDrawerPlanning()
                    return@setOnMenuItemClickListener true
                }
                val view = when (item.itemId) { 1 -> "calendar"; 2 -> "tasks"; 3 -> "finance"; else -> return@setOnMenuItemClickListener false }
                navigate("planning")
                owner.componentSurface("planning", displayProfile.percent, this@MainActivity).openPlanningView(view)
                true
            }
        }.show()
    }

    private fun renderConversationList(state: HubUiState, force: Boolean = false) {
        val container = drawerConversations ?: return
        val server = navigation.lastOrNull() == "server_member"
        val remote = !server && remoteWorkspaceSelected()
        if (drawerOpen) {
            val source = when {
                server -> "server:${owner.serverMemberClient().snapshot().scopeEpoch}"
                remote -> "personal:${owner.workspaceClient().snapshot().selectedPeerId}"
                else -> "local"
            }
            if (drawerDirectorySource != null && drawerDirectorySource != source) {
                drawerScrollPosition = 0
                drawerScroll?.scrollTo(0, 0)
            }
            drawerDirectorySource = source
        }
        drawerSearchTitle?.visibility = if (!server && !remote && drawerSearchQuery.isNotEmpty()) View.VISIBLE else View.GONE
        drawerNewConversation?.visibility = if (server || remote) View.GONE else View.VISIBLE
        drawerSearchArea?.visibility = if (server || remote) View.GONE else View.VISIBLE
        if (server || remote) {
            val contacts = if (server) serverMemberUi?.directoryView else workspaceUi?.contactListView
            if (contacts == null) { container.removeAllViews(); renderedConversationRevision = -1L; return }
            if (contacts.parent !== container) {
                (contacts.parent as? ViewGroup)?.removeView(contacts)
                container.removeAllViews()
                container.addView(contacts)
            }
            renderedConversationRevision = -1L
            return
        }
        if (!force && renderedConversationRevision == state.conversationRevision) return
        renderedConversationRevision = state.conversationRevision
        if (!force && drawerSearchQuery.isNotEmpty()) {
            requestDrawerSearch()
            return
        }
        container.removeAllViews()
        val visibleRows = if (drawerSearchQuery.isEmpty()) state.conversations else drawerSearchPage?.items.orEmpty()
        val repeated = visibleRows.groupingBy { it.label }.eachCount()
        visibleRows.forEach { conversation ->
            val selected = conversation.sessionId == state.selectedConversation.sessionId
            val number = conversation.sequence.takeIf { (repeated[conversation.label] ?: 0) > 1 }
            val spokenName = if (number == null) conversation.label else "${conversation.label}，序号 $number"
            val row = horizontal().apply {
                tag = "conversation:${conversation.sessionId}"
                isSelected = selected
                gravity = Gravity.CENTER_VERTICAL
                minimumHeight = dp(displayProfile.touchTarget)
                setPadding(gap(10), 0, 0, 0)
                background = touchBackground(if (selected) Palette.userSurface else Color.TRANSPARENT)
                contentDescription = spokenName
                isFocusable = true
                setOnClickListener {
                    if (owner.selectConversation(conversation.sessionId)) closeDrawer()
                }
            }
            row.addView(moduleIcon(R.drawable.ic_category_chat,
                if (selected) Palette.accentSoft else Palette.neutralSoft,
                if (selected) Palette.accent else Palette.muted, displayProfile.conversationGlyph),
                LinearLayout.LayoutParams(dp(displayProfile.conversationIconBox), dp(displayProfile.conversationIconBox)))
            row.addView(TextView(this).apply {
                text = conversation.label
                textSize = displayProfile.font(17)
                setTextColor(Palette.ink)
                if (selected) setTypeface(typeface, Typeface.BOLD)
                maxLines = 1
                ellipsize = TextUtils.TruncateAt.END
                tooltipText = spokenName
                setPadding(gap(10), 0, gap(4), 0)
            }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            if (number != null) row.addView(TextView(this).apply {
                text = "#$number"
                textSize = displayProfile.font(14)
                setTextColor(Palette.muted)
                maxWidth = dp(64)
                maxLines = 1
                ellipsize = TextUtils.TruncateAt.START
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            })
            row.addView(iconButton(R.drawable.ic_ui_more_vertical, R.string.ui_conversation_actions).apply {
                tag = "conversation:menu:${conversation.sessionId}"
                contentDescription = getString(R.string.ui_conversation_actions_named, spokenName)
                setOnClickListener { showConversationMenu(this, conversation) }
            }, squareParams())
            container.addView(row)
        }
        val searchPage = drawerSearchPage
        val previous = if (drawerSearchQuery.isEmpty()) state.previousConversations else searchPage != null && searchPage.offset > 0
        val more = if (drawerSearchQuery.isEmpty()) state.moreConversations else searchPage != null && searchPage.offset + 100 < searchPage.count
        if (previous || more) container.addView(horizontal().apply {
            gravity = Gravity.CENTER_VERTICAL
            addView(iconButton(R.drawable.ic_ui_arrow_left, R.string.ui_previous_conversations).apply {
                tag = "drawer:previous-conversations"
                isEnabled = previous
                alpha = if (isEnabled) 1f else 0.35f
                setOnClickListener {
                    if (drawerSearchQuery.isEmpty()) owner.loadPreviousConversations()
                    else { drawerSearchOffset = (drawerSearchOffset - 100).coerceAtLeast(0); requestDrawerSearch() }
                }
            }, squareParams())
            addView(TextView(this@MainActivity).apply {
                tag = "drawer:conversation-page"
                text = if (drawerSearchQuery.isEmpty()) getString(R.string.ui_conversation_page, state.conversationPage, state.conversationPages)
                    else getString(R.string.ui_conversation_page, (searchPage?.offset ?: 0) / 100 + 1,
                        ((searchPage?.count ?: 0) - 1).coerceAtLeast(0) / 100 + 1)
                textSize = displayProfile.font(12)
                setTextColor(Palette.muted)
                gravity = Gravity.CENTER
            }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            addView(iconButton(R.drawable.ic_ui_chevron_right, R.string.ui_more_conversations).apply {
                tag = "drawer:more-conversations"
                isEnabled = more
                alpha = if (isEnabled) 1f else 0.35f
                setOnClickListener {
                    if (drawerSearchQuery.isEmpty()) owner.loadMoreConversations()
                    else { drawerSearchOffset += 100; requestDrawerSearch() }
                }
            }, squareParams())
        })
        if (drawerSearchQuery.isNotEmpty() && (drawerSearchPending || drawerSearchFailed || visibleRows.isEmpty()))
            container.addView(label(when {
                drawerSearchPending -> R.string.ui_search_loading
                drawerSearchFailed -> R.string.ui_search_failed
                else -> R.string.ui_search_empty
            }, 13f).apply {
            setTextColor(Palette.muted)
            tag = "drawer:search-status"
            setPadding(gap(10), gap(10), gap(10), gap(10))
        })
    }

    private fun invalidateDrawerSearch() {
        drawerSearchGeneration += 1
        drawerSearchTask?.let { drawerSearchHandler.removeCallbacks(it) }
        drawerSearchTask = null
    }

    private fun requestDrawerSearch() {
        invalidateDrawerSearch()
        val generation = drawerSearchGeneration
        drawerSearchPage = null
        drawerSearchFailed = false
        drawerSearchPending = drawerSearchQuery.isNotEmpty()
        renderConversationList(owner.snapshot(), force = true)
        updateDrawerPresentation(resetResults = true)
        if (!drawerSearchPending) return
        val query = drawerSearchQuery
        val offset = drawerSearchOffset
        drawerSearchTask = Runnable {
            drawerSearchTask = null
            owner.searchConversations(query, offset) { page ->
                if (generation != drawerSearchGeneration || isDestroyed) return@searchConversations
                drawerSearchPending = false
                drawerSearchFailed = page == null
                drawerSearchPage = page
                if (page != null) drawerSearchOffset = page.offset
                renderConversationList(owner.snapshot(), force = true)
            }
        }.also { drawerSearchHandler.postDelayed(it, 250L) }
    }

    private fun showConversationMenu(anchor: View, conversation: ConversationMetadata) {
        PopupMenu(this, anchor).apply {
            menu.add(0, 1, 0, R.string.ui_rename_conversation).apply {
                title = menuLabel(R.string.ui_rename_conversation)
                icon = sizedIcon(this@MainActivity, R.drawable.ic_ui_pencil, dp(displayProfile.toolbarGlyph))
            }
            menu.add(0, 2, 1, R.string.ui_delete_conversation).apply {
                title = menuLabel(R.string.ui_delete_conversation)
                icon = sizedIcon(this@MainActivity, R.drawable.ic_ui_trash, dp(displayProfile.toolbarGlyph))
            }
            setForceShowIcon(true)
            setOnMenuItemClickListener { item ->
                when (item.itemId) {
                    1 -> renameConversation(conversation)
                    2 -> confirmDeleteConversation(conversation)
                }
                true
            }
            show()
        }
    }

    private fun menuLabel(resource: Int): CharSequence = SpannableString(getString(resource)).apply {
        val pixels = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP, displayProfile.font(16), resources.displayMetrics).toInt()
        setSpan(AbsoluteSizeSpan(pixels), 0, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
    }

    private fun renameConversation(conversation: ConversationMetadata) {
        val field = EditText(this).apply {
            tag = "dialog:conversation-name"
            setText(conversation.label)
            setSelection(text.length)
            isSingleLine = true
            isSaveEnabled = false
            filters = arrayOf(InputFilter.LengthFilter(ConversationStore.MAX_LABEL_CHARS))
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            textSize = displayProfile.font(16)
            minimumHeight = dp(displayProfile.touchTarget)
        }
        val panel = FrameLayout(this).apply {
            tag = "dialog:rename-conversation"
            setPadding(gap(24), gap(4), gap(24), 0)
            addView(field)
        }
        val dialog = AlertDialog.Builder(this).setTitle(R.string.ui_rename_conversation).setView(panel)
            .setNegativeButton(R.string.ui_cancel, null).setPositiveButton(R.string.ui_save, null).create()
        dialog.setOnShowListener {
            styleDialog(dialog)
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                val label = field.text.toString().trim()
                if (label.isEmpty()) field.error = getString(R.string.ui_conversation_name_required)
                else if (owner.renameConversation(conversation.sessionId, label)) dialog.dismiss()
            }
        }
        manageDialog(dialog)
        dialog.show()
    }

    private fun confirmDeleteConversation(conversation: ConversationMetadata) {
        val dialog = AlertDialog.Builder(this).setTitle(R.string.ui_delete_conversation_confirm)
            .setMessage(getString(R.string.ui_delete_conversation_warning, conversation.label))
            .setNegativeButton(R.string.ui_cancel, null)
            .setPositiveButton(R.string.ui_delete) { _, _ ->
                captureViewState()
                if (owner.hideConversation(conversation.sessionId)) closeDrawer()
            }.create()
        dialog.setOnShowListener {
            dialog.window?.decorView?.tag = "dialog:delete-conversation"
            styleDialog(dialog, UiSemantics.CommandRole.DANGER)
        }
        manageDialog(dialog)
        dialog.show()
    }

    private fun manageDialog(dialog: AlertDialog) {
        activeDialog?.dismiss()
        activeDialog = dialog
        dialog.setOnDismissListener { if (activeDialog === dialog) activeDialog = null }
    }

    internal fun showMicrophoneSettingsGuidance(message: String, stillCurrent: () -> Boolean) {
        val source = navigation.toList()
        val current = {
            !isDestroyed && !isFinishing && activityForeground && !drawerOpen && navigation == source &&
                navigation.last() == CHAT && stillCurrent()
        }
        if (!current() || activeDialog != null) return
        val dialog = AlertDialog.Builder(this).setTitle(R.string.ui_voice_models).setMessage(message)
            .setNegativeButton(R.string.ui_cancel, null)
            .setPositiveButton("语音设置") { _, _ -> if (current()) navigate("voice") }.create()
        manageDialog(dialog)
        microphoneSettingsPrompt = dialog to current
        dialog.setOnDismissListener {
            if (activeDialog === dialog) activeDialog = null
            if (microphoneSettingsPrompt?.first === dialog) microphoneSettingsPrompt = null
        }
        dialog.setOnShowListener { styleDialog(dialog) }
        dialog.show()
    }

    private fun styleDialog(dialog: AlertDialog, positiveRole: UiSemantics.CommandRole = UiSemantics.CommandRole.PRIMARY) {
        val titleId = resources.getIdentifier("alertTitle", "id", "android")
        fun apply(view: View) {
            when (view) {
                is EditText -> {
                    view.textSize = displayProfile.font(16)
                    view.minimumHeight = dp(displayProfile.touchTarget)
                    view.setPadding(gap(12), gap(10), gap(12), gap(10))
                }
                is Button -> {
                    view.textSize = displayProfile.font(15)
                    view.minHeight = dp(displayProfile.touchTarget)
                    view.minimumHeight = dp(displayProfile.touchTarget)
                    view.minimumWidth = dp(displayProfile.touchTarget)
                    view.setPadding(gap(16), gap(10), gap(16), gap(10))
                }
                is TextView -> view.textSize = displayProfile.font(if (view.id == titleId) 20 else 14)
            }
            if (view is ViewGroup) repeat(view.childCount) { apply(view.getChildAt(it)) }
        }
        dialog.window?.decorView?.let { apply(it) }
        listOf(AlertDialog.BUTTON_POSITIVE, AlertDialog.BUTTON_NEGATIVE, AlertDialog.BUTTON_NEUTRAL).forEach { which ->
            dialog.getButton(which)?.let { UiSemantics.command(it, displayProfile,
                if (which == AlertDialog.BUTTON_POSITIVE) positiveRole else UiSemantics.CommandRole.SECONDARY) }
        }
    }

    private fun ensurePage(key: String): ManagedPage {
        if (key == "server_member") return pages.getOrPut(key) {
            val ui = ServerMemberUi(this, owner.serverMemberClient(), displayProfile, { handleBack() },
                openHome = { navigate("home") }, changed = { renderWorkspaceLabel() }, openWorkspaces = { workspaceUi?.showWorkspaceDialog() },
                loadMedia = owner.serverMemberClient()::loadMedia, openStickers = ::openRemoteFrameworkStickerPanel,
                pickFiles = { current, selected -> remoteDocuments().pick(current, selected) },
                pickImages = { current, selected -> remoteDocuments().pickImages(current, selected) },
                saveMedia = { message, part, name, mime, size, current, complete ->
                    remoteDocuments().save(name, mime, size, current, { reply -> owner.serverMemberClient().loadMedia(message, part, reply) }, complete)
                }, openDrawer = { openDrawer() }, closeDrawer = { closeDrawer() },
                openLocal = ::openLocalChat)
            serverMemberUi = ui
            ui.applyAppearance(chatAppearanceValues)
            contentHost.addView(ui.view, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
            ManagedPage(ui.view, null)
        }
        if (key in setOf("planning", "inspiration") && owner.componentClosed(key)) {
            pages.remove(key)?.let { contentHost.removeView(it.view) }
        }
        return pages.getOrPut(key) {
        val authoredId = key.takeIf(::isAuthoredComponentRoute)?.removePrefix("component:")
        val frameworkSettings = key == "framework"
        val page = vertical().apply {
            tag = "page:$key"
            setBackgroundColor(if (frameworkSettings) Palette.background else Palette.surface)
        }
        val header = horizontal().apply {
            gravity = Gravity.CENTER_VERTICAL
            setPadding(gap(8), 0, gap(8), 0)
            accessibilityPaneTitle = getString(pageTitle(key))
            if (frameworkSettings) setBackgroundColor(Palette.surface)
            if (authoredId == "user.journal") tag = "journal:header"
        }
        header.addView(iconButton(R.drawable.ic_ui_arrow_left, R.string.ui_back).apply {
            tag = "nav:back"
            setOnClickListener { handleBack() }
        }, squareParams())
        val title = horizontal().apply { gravity = Gravity.CENTER_VERTICAL }
        if (key == "home") title.addView(ImageView(this).apply {
            setImageResource(R.drawable.yichen_brand)
            scaleType = ImageView.ScaleType.FIT_CENTER
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        }, LinearLayout.LayoutParams(dp(displayProfile.headingIcon), dp(displayProfile.headingIcon)).apply { marginEnd = gap(10) })
        val titleLabel = when (key) {
            "settings", "framework", "beichen", "furnace", "experiments", "memory", BEICHEN_TOKEN_USAGE ->
                SettingsLayout.navigationLabel(this, pageTitle(key), displayProfile.settingsNavigation.pageTitleSp, heading = true)
            else -> label(pageTitle(key), if (key == "planning") 18f else 20f, true)
        }
        title.addView(titleLabel.apply {
            if (key == "inspiration") tag = "inspiration:title"
            if (key == "planning") { text = "计划"; planningHeaderTitle = this }
            if (authoredId != null) text = authoredComponentTitles[authoredId] ?: getString(R.string.ui_components)
            maxLines = when (key) { "planning" -> 1; "framework_stickers", BEICHEN_TOKEN_USAGE -> Int.MAX_VALUE; else -> 2 }
            ellipsize = if (key == "framework_stickers" || key == BEICHEN_TOKEN_USAGE) null else TextUtils.TruncateAt.END
        }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        if (key == "inspiration") {
            title.addView(HorizontalScrollView(this).apply {
                tag = "inspiration:navigation"; visibility = View.GONE
                isHorizontalScrollBarEnabled = false
                addView(horizontal().apply {
                    listOf("setup" to "模板设置", "results" to "中间结果", "combine" to "组合").forEach { (stage, title) ->
                        addView(Button(this@MainActivity).apply {
                            tag = "inspiration:stage:$stage"; text = title; isAllCaps = false
                            textSize = displayProfile.font(14); setTextColor(Palette.muted)
                            minHeight = dp(displayProfile.touchTarget); minimumHeight = dp(displayProfile.touchTarget)
                            minWidth = dp(displayProfile.touchTarget); minimumWidth = dp(displayProfile.touchTarget)
                            setPadding(gap(10), 0, gap(10), 0); setBackgroundColor(Color.TRANSPARENT)
                            setOnClickListener { owner.componentSurface("inspiration", displayProfile.percent, this@MainActivity).openInspirationStage(stage) }
                        }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
                    }
                })
            }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        }
        header.addView(title, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        if (key == "home") header.addView(iconButton(R.drawable.ic_ui_settings, R.string.ui_open_settings).apply {
            tag = "nav:settings"
            setOnClickListener { openSettings(false) }
        }, squareParams()) else if (key == "planning") {
            header.addView(iconButton(R.drawable.ic_ui_folder, R.string.ui_planning_archive).apply {
                tag = "planning:archive"; contentDescription = "归档"; tooltipText = contentDescription
                setOnClickListener { owner.componentSurface("planning", displayProfile.percent, this@MainActivity).openPlanningView("archive") }
            }, squareParams())
            header.addView(iconButton(R.drawable.ic_ui_plus, R.string.ui_new).apply {
                tag = "planning:create"; contentDescription = "新建日程"; tooltipText = contentDescription
                planningCreateButton = this
                setOnClickListener { owner.componentSurface("planning", displayProfile.percent, this@MainActivity).createPlanningItem() }
            }, squareParams())
        }
        page.addView(header)
        addDivider(page)
        if (authoredId != null) {
            val status = label(R.string.ui_component_page_loading, 14f).apply {
                setPadding(gap(16), gap(16), gap(16), gap(16))
                if (authoredId == "user.journal") tag = "journal:opening-status"
                accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            }
            page.addView(status)
            owner.authoredComponentSurface(authoredId, displayProfile.percent, this) { surface, error ->
                page.post {
                    if (isDestroyed || pages[key]?.view !== page) return@post
                    if (authoredId == "user.journal" && error == "component.page.journal_publication_not_approved") {
                        status.setText(R.string.ui_journal_publication_recovery)
                        page.addView(commandButton(R.string.ui_journal_open_component_preview, R.drawable.ic_ui_layers, false).apply {
                            tag = "journal:open-recovery"
                            setOnClickListener {
                                if (navigation.lastOrNull() == key && popTopPage()) navigate("module_preview")
                            }
                        }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                            marginStart = gap(16); marginEnd = gap(16)
                        })
                    } else if (surface == null) {
                        status.text = getString(R.string.ui_component_page_unavailable)
                        status.contentDescription = "${status.text} ${error.orEmpty()}"
                    } else {
                        page.removeView(status)
                        (surface.view.parent as? ViewGroup)?.removeView(surface.view)
                        page.addView(surface.view, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
                        surface.visibilityChanged()
                    }
                }
            }
            contentHost.addView(page, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
            return@getOrPut ManagedPage(page, null)
        }
        if (key == "inspiration" || key == "planning") {
            if (owner.componentRecoveryBlocked(key)) {
                page.addView(TextView(this).apply {
                    text = "页面运行已中断。任务状态尚未确认，请先处理工作台中的任务，再重新打开页面。"
                    setPadding(gap(20), gap(24), gap(20), gap(24))
                    textSize = displayProfile.font(14)
                })
                contentHost.addView(page, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
                return@getOrPut ManagedPage(page, null)
            }
            val surface = owner.componentSurface(key, displayProfile.percent, this)
            (surface.view.parent as? ViewGroup)?.removeView(surface.view)
            page.addView(surface.view, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
            contentHost.addView(page, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
            return@getOrPut ManagedPage(page, null)
        }
        val contents = vertical().apply {
            setPadding(contentInset(), gap(if (key == "home") 22 else 8), contentInset(), gap(32))
            tag = "content:$key"
        }
        when (key) {
            "home" -> buildHome(contents)
            "settings" -> {
                identitySettingSummary = addSetting(contents, R.string.ui_identity, R.drawable.ic_ui_user,
                    identityStatusResource(owner.snapshot()), "identity")
                addSetting(contents, R.string.ui_framework, R.drawable.ic_ui_layers,
                    R.string.ui_framework_summary, "framework")
                addSetting(contents, R.string.hub_title, R.drawable.ic_ui_sparkles,
                    R.string.ui_beichen_summary, "beichen")
                contents.addView(label(R.string.ui_distribution_notice, 13f).apply {
                    setTextColor(Palette.muted); setPadding(0, gap(20), 0, gap(4))
                })
                contents.addView(label(R.string.ui_feedback_contact, 12f).apply {
                    setTextColor(Palette.muted); setTextIsSelectable(true)
                })
            }
            "framework" -> buildFrameworkSettings(contents)
            "module_preview" -> buildModulePreview(contents)
            "diagnostics" -> buildDiagnosticsSettings(contents)
            "appearance" -> buildAppearance(contents)
            "personal" -> {
                val model = checkNotNull(personalProfile)
                personalProfilePage = PersonalProfilePage(this, displayProfile, model,
                    identity = { owner.currentIdentity() },
                    selectAvatar = { reply ->
                        val picker = personaAvatarPicker ?: MobilePersonaAvatarPicker(this, { displayProfile }) {
                            sequenceScope(owner.snapshot())?.takeIf { navigation.lastOrNull() in setOf("personal", "persona") }
                                ?.let { "$it|${navigation.last()}" }
                        }.also { personaAvatarPicker = it }
                        picker.select(reply)
                    }, weather = checkNotNull(personalWeather),
                    initialDraft = owner.formDraft("personal", sequenceScope(owner.snapshot()))).also { contents.addView(it) }
            }
            "device" -> {
                deviceAccess.build(contents)
                buildPhoneAlarmGuidance(contents)
                contents.addView(Button(this).apply {
                    text = owner.completionPermissionLabel()
                    textSize = displayProfile.font(14)
                    tag = "device:completion-notifications"
                    setOnClickListener {
                        owner.requestCompletionPermission(this@MainActivity) {
                            text = owner.completionPermissionLabel()
                        }
                    }
                })
            }
            "about" -> {
                contents.addView(label(R.string.app_name, 20f, true))
                val info = packageManager.getPackageInfo(packageName, android.content.pm.PackageManager.PackageInfoFlags.of(0))
                contents.addView(label(R.string.app_name, 14f).apply {
                    text = info.versionName.orEmpty(); setPadding(0, gap(12), 0, gap(12))
                })
                contents.addView(label(R.string.app_name, 13f).apply { text = "Android ${Build.VERSION.RELEASE}"; setTextColor(Palette.muted) })
                val exitHeader = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
                exitHeader.addView(sectionHeading(R.string.ui_exit_reasons_title),
                    LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
                exitReasonsRefresh = iconButton(android.R.drawable.ic_popup_sync, R.string.ui_exit_reasons_refresh).apply {
                    tag = "about:exit-refresh"
                    setOnClickListener { refreshExitReasons() }
                    exitHeader.addView(this, squareParams())
                }
                contents.addView(exitHeader)
                exitReasonsOutput = label(R.string.ui_exit_reasons_loading, 13f).apply {
                    tag = "about:exit-reasons"
                    contents.addView(this)
                }
            }
            "avatar" -> buildPetPage(contents)
            "beichen" -> {
                addSetting(contents, R.string.ui_policy_title, R.drawable.ic_ui_sliders,
                    R.string.ui_policy_summary, "runtime_policy")
                addSetting(contents, R.string.ui_beichen_usage_title, R.drawable.ic_ui_file_text,
                    R.string.ui_beichen_usage_summary, BEICHEN_TOKEN_USAGE)
                addSetting(contents, R.string.ui_furnace, R.drawable.ic_ui_sparkles,
                    R.string.ui_furnace_summary, "furnace")
                addSetting(contents, R.string.ui_memory, R.drawable.ic_ui_layers, R.string.ui_formal_settings_summary, "memory")
                addSetting(contents, R.string.ui_sequence_title, R.drawable.ic_ui_layers, R.string.ui_tools, "skill")
                addSetting(contents, R.string.ui_automation, R.drawable.ic_ui_clock, R.string.ui_automation_settings_summary, "automation")
                addSetting(contents, R.string.ui_experiments, R.drawable.ic_ui_shield,
                    R.string.ui_experiments_summary, "experiments")
            }
            BEICHEN_TOKEN_USAGE -> {
                beichenTokenUsagePage = BeichenTokenUsagePage(this, displayProfile, beichenTokenUsagePeriod,
                    { beichenTokenUsagePeriod = it }, owner::readBeichenTokenUsage).also { contents.addView(it) }
            }
            "experiments" -> {
                contents.addView(label(R.string.ui_experiments_notice, 14f).apply { setTextColor(Palette.muted) })
                addSetting(contents, R.string.ui_auto_organize, R.drawable.ic_ui_clock,
                    R.string.ui_formal_auto_settings_summary, "experimental_auto")
                addSetting(contents, R.string.ui_core_eligibility, R.drawable.ic_ui_shield,
                    R.string.ui_core_password_authorization, "experimental_core")
                allFilesAccess = MobileAllFilesAccess(this, displayProfile).also { it.build(contents) }
            }
            "experimental_core" -> buildCoreSettings(contents)
            "persona" -> {
                personaPage = PersonaPage(this, displayProfile,
                    invoke = { operation, payload, reply ->
                        val source = workModeIdentityScope(owner.snapshot())
                        owner.requestModule("persona", operation, payload) { data, error ->
                            reply(data, error)
                            if (source != null && workModeIdentityScope(owner.snapshot()) == source && error == null &&
                                data?.optString("state") == "applied" && !data.has("_host_error") &&
                                operation in setOf("vote", "apply")) refreshWorkModes(showChooser = false)
                        }
                    },
                    currentScope = { sequenceScope(owner.snapshot()) },
                    currentPersonId = { owner.currentGovernance()?.optString("person_id") },
                    selectAvatar = { reply ->
                        val picker = personaAvatarPicker ?: MobilePersonaAvatarPicker(this, { displayProfile }) {
                            sequenceScope(owner.snapshot())?.takeIf { navigation.lastOrNull() in setOf("personal", "persona") }
                                ?.let { "$it|${navigation.last()}" }
                        }.also { personaAvatarPicker = it }
                        picker.select(reply)
                    }, displayInvoke = { operation, payload, reply ->
                        val store = personaDisplayInfo
                        if (store == null) reply(null, "mobile.persona_display.unavailable")
                        else store.request(operation, payload, reply)
                    }).also {
                        val scope = sequenceScope(owner.snapshot())
                        it.project(scope, owner.formDraft("persona", scope))
                        contents.addView(it)
                    }
            }
            "memes" -> {
                memeLibraryPage = MemeLibraryPage(this, displayProfile,
                    invoke = owner::requestMeme,
                    importImage = { image, name, category, tags, revision, reply ->
                        owner.requestMemeImport(image, name, category, tags, revision, reply)
                    }, selectImage = { reply ->
                        val source = memeScope(owner.snapshot())
                        memeLibraryController().select { image, error ->
                            if (source == memeScope(owner.snapshot()) && navigation.lastOrNull() == "memes") reply(image, error)
                        }
                    }, decodeImage = { data, mime, source, reply -> memeLibraryController().decode(data, mime, source, reply) },
                    decodeSelected = { image, source, reply -> memeLibraryController().decodeSelected(image, source, reply) },
                    decodeThumbnail = { data, mime, source, edge, reply -> memeLibraryController().decodeThumbnail(data, mime, source, edge, reply) },
                    currentScope = { memeScope(owner.snapshot()) }).also {
                        contents.addView(it); it.setForeground(activityForeground && navigation.last() == "memes")
                        val scope = memeScope(owner.snapshot())
                        it.project(scope, owner.formDraft("memes", scope))
                    }
            }
            "framework_stickers" -> {
                frameworkStickerPage = FrameworkStickerLibraryPage(this, displayProfile,
                    invoke = owner::requestFrameworkSticker,
                    importImage = owner::requestFrameworkStickerImport,
                    selectImage = { reply ->
                        val source = frameworkStickerScope(owner.snapshot())
                        frameworkStickerController().select { image, error ->
                            if (source == frameworkStickerScope(owner.snapshot()) && navigation.lastOrNull() == "framework_stickers") reply(image, error)
                        }
                    }, decode = { data, mime, source, reply -> frameworkStickerController().decode(data, mime, source, reply) },
                    decodeSelected = { image, source, reply -> frameworkStickerController().decodeSelected(image, source, reply) },
                    decodeThumbnail = { data, mime, source, edge, reply -> frameworkStickerController().decodeThumbnail(data, mime, source, edge, reply) },
                    currentScope = { frameworkStickerScope(owner.snapshot()) }).also {
                        contents.addView(it); it.setForeground(activityForeground && navigation.last() == "framework_stickers")
                        val source = frameworkStickerScope(owner.snapshot())
                        it.project(source, owner.formDraft("framework_stickers", source))
                    }
            }
            "storage" -> {
                storageDetailsPage = StorageDetailsPage(this, displayProfile,
                    currentIdentity = { owner.currentIdentity() },
                    invoke = { operation, payload, reply -> owner.requestModule("storage", operation, payload, reply) }).also {
                        it.project(owner.currentIdentity())
                        it.setForeground(activityForeground && navigation.last() == "storage")
                        contents.addView(it)
                    }
            }
            "runtime_policy" -> {
                runtimePolicyPage = RuntimePolicyPage(this, displayProfile,
                    invoke = { operation, payload, reply -> owner.requestModule("runtime_policy", operation, payload, reply) },
                    currentScope = { sequenceScope(owner.snapshot()) }).also {
                        val scope = sequenceScope(owner.snapshot())
                        it.project(scope, owner.formDraft("runtime_policy", scope))
                        it.setForeground(activityForeground && navigation.last() == "runtime_policy")
                        contents.addView(it)
                    }
            }
            "notebook" -> {
                notebookPage = NotebookPage(this, displayProfile,
                    invoke = { operation, payload, reply -> owner.requestModule("notebook", operation, payload, reply) },
                    currentScope = { sequenceScope(owner.snapshot()) }).also {
                        val scope = sequenceScope(owner.snapshot())
                        it.setReadBlocked(owner.snapshot().formalLibraryReadBlocked)
                        it.project(scope, owner.formDraft("notebook", scope))
                        it.setForeground(activityForeground && navigation.last() == "notebook")
                        contents.addView(it)
                    }
            }
            "identity" -> buildIdentityPage(contents)
            "workbench" -> buildWorkbench(contents)
            "skill" -> {
                skillPage = SkillPage(this, displayProfile,
                    invoke = { operation, payload, reply -> owner.requestModule("skill", operation, payload, reply) },
                    currentScope = { sequenceScope(owner.snapshot()) }).also { contents.addView(it) }
            }
            "memory" -> {
                contents.addView(label(R.string.ui_memory_subjective_notice, 14f).apply {
                    tag = "memory:subjective-notice"
                    setTextColor(Palette.muted)
                })
                addSetting(contents, R.string.ui_memory_library, R.drawable.ic_ui_layers,
                    R.string.ui_memory_library_summary, "memory_browser", onOpen = { openMemoryBrowser() })
                addSetting(contents, R.string.ui_social_directory_title, R.drawable.ic_ui_user,
                    R.string.ui_social_directory_summary, "social_directory")
                addSetting(contents, R.string.ui_social_title, R.drawable.ic_ui_shield,
                    R.string.ui_social_summary, "social_governance")
                addSetting(contents, R.string.ui_notebook_read_title, R.drawable.ic_ui_layers,
                    R.string.ui_notebook_read_field, "notebook")
                for ((dataset, title) in listOf(
                    "event_records" to R.string.ui_memory_events,
                    "cognition_records" to R.string.ui_memory_cognition_read_only,
                    "temporary_knowledge" to R.string.ui_memory_knowledge_read_only,
                    "weekly_journals" to R.string.ui_memory_weekly_read_only,
                    "monthly_journals" to R.string.ui_memory_monthly_read_only,
                    "yearly_journals" to R.string.ui_memory_yearly_read_only,
                )) {
                    addSetting(contents, title, R.drawable.ic_ui_layers, R.string.ui_memory_read_only_summary,
                        "memory_browser", onOpen = { openMemoryBrowser(dataset) }, rowKey = "memory_browser:$dataset")
                }
                addSetting(contents, R.string.ui_cognition_backup_title, R.drawable.ic_ui_layers,
                    R.string.ui_cognition_backup_summary, "cognition_backup")
                formalMemoryPage = FormalMemoryPage(this, displayProfile,
                    invoke = { operation, payload, reply -> owner.requestModule("formal_memory", operation, payload, reply) },
                    currentScope = { sequenceScope(owner.snapshot()) },
                    onAutomaticSettings = { navigate("experimental_auto") },
                    organizingBlocked = { owner.snapshot().formalLibraryReadBlocked }).also {
                        it.project(sequenceScope(owner.snapshot()))
                        it.restore(formalCheckpoint)
                        contents.addView(it)
                        it.setForeground(activityForeground && navigation.last() == "memory")
                    }
            }
            "memory_browser" -> {
                memoryBrowserPage = MemoryBrowserPage(this, displayProfile,
                    invoke = { operation, payload, reply -> owner.requestModule("memory_browser", operation, payload, reply) },
                    currentScope = { memoryScope(owner.snapshot()) },
                    onMaintain = { canonicalId ->
                        val scope = memoryScope(owner.snapshot())
                        if (scope != null) {
                            memoryMaintenancePage?.release(); memoryMaintenancePage = null
                            pages.remove("memory_maintenance")?.let { contentHost.removeView(it.view) }
                            maintenanceCanonicalId = canonicalId; maintenanceScope = scope
                            navigate("memory_maintenance")
                        }
                    }, readOnlyDataset = memoryBrowserDataset).also {
                        it.setReadBlocked(owner.snapshot().formalLibraryReadBlocked)
                        it.project(memoryScope(owner.snapshot()))
                        if (memoryBrowserDataset == null) owner.formDraft("memory_browser", memoryScope(owner.snapshot()))?.let(it::restoreDraft)
                        contents.addView(it)
                        it.setForeground(activityForeground && navigation.last() == "memory_browser")
                    }
            }
            "social_directory" -> {
                contents.addView(label(R.string.ui_social_natural_language_notice, 14f).apply {
                    tag = "social:directory-notice"
                    setTextColor(Palette.muted)
                })
                socialDirectoryPage = MemoryBrowserPage(this, displayProfile,
                    invoke = { operation, payload, reply -> owner.requestModule("memory_browser", operation, payload, reply) },
                    currentScope = { memoryScope(owner.snapshot()) }, socialOnly = true).also {
                        it.setReadBlocked(owner.snapshot().formalLibraryReadBlocked)
                        it.project(memoryScope(owner.snapshot()))
                        contents.addView(it)
                        it.setForeground(activityForeground && navigation.last() == "social_directory")
                    }
            }
            "social_governance" -> {
                contents.addView(label(R.string.ui_social_natural_language_notice, 14f).apply {
                    tag = "social:governance-notice"
                    setTextColor(Palette.muted)
                })
                socialGovernancePage = SocialGovernancePage(this, displayProfile,
                    invoke = { operation, payload, reply -> owner.requestModule("social", operation, payload, reply) },
                    currentScope = { memoryScope(owner.snapshot()) }).also {
                        it.setReadBlocked(owner.snapshot().formalLibraryReadBlocked)
                        it.project(memoryScope(owner.snapshot()))
                        contents.addView(it)
                    }
            }
            "memory_maintenance" -> {
                val id = maintenanceCanonicalId
                if (id != null && maintenanceScope == memoryScope(owner.snapshot())) {
                    memoryMaintenancePage = MemoryMaintenancePage(this, displayProfile, id,
                        invoke = { operation, payload, reply -> owner.requestModule("memory_maintenance", operation, payload, reply) },
                        currentScope = { memoryScope(owner.snapshot()).takeIf { it == maintenanceScope } }).also {
                            contents.addView(it)
                            it.project(maintenanceScope)
                            it.setForeground(activityForeground && navigation.last() == "memory_maintenance")
                        }
                }
            }
            "cognition_backup" -> buildCognitionBackupPage(contents)
            "experimental_auto" -> {
                formalAutomaticSettingsPage = FormalAutomaticSettingsPage(this, displayProfile,
                    invoke = { operation, payload, reply -> owner.requestModule("formal_memory", operation, payload, reply) },
                    currentScope = { memoryScope(owner.snapshot()) },
                    organizingBlocked = { owner.snapshot().formalLibraryReadBlocked }).also {
                        contents.addView(it)
                        it.setForeground(activityForeground && navigation.last() == "experimental_auto")
                    }
            }
            "furnace" -> {
                contents.addView(settingsSectionHeading(R.string.ui_models, first = true))
                modelConnectionValue = addSetting(contents, R.string.ui_beichen_channels, R.drawable.ic_ui_network,
                    R.string.ui_channel_catalog_summary, "model")
                contents.addView(settingsSectionHeading(R.string.ui_persona_voice))
                addSetting(contents, R.string.ui_persona, R.drawable.ic_ui_user, R.string.ui_persona_governed_summary, "persona")
                addSetting(contents, R.string.ui_meme_library, R.drawable.ic_ui_smile, R.string.ui_meme_categories, "memes").apply {
                    text = listOf(R.string.ui_meme_categories, R.string.ui_meme_tags, R.string.ui_meme_commands)
                        .joinToString(" · ") { getString(it) }
                }
                addSetting(contents, R.string.ui_avatar, R.drawable.ic_ui_user, R.string.ui_pet_name, "avatar")
                addSetting(contents, R.string.ui_voice_models, R.drawable.ic_ui_volume, R.string.ui_speech_preferences_summary, "voice")
            }
            "model" -> {
                sharedChannelsPage = SharedChannelsPage(this, displayProfile,
                    invoke = { operation, payload, reply -> owner.requestModule("beichen_channels", operation, payload, reply) },
                    connected = { owner.snapshot().runtimeConnected },
                    channelOwner = MobileChannelOwner.BEICHEN).also {
                        (owner.formDraft(MobileChannelOwner.BEICHEN.draftKey, memoryScope(owner.snapshot()))
                            ?: owner.formDraft("channels", memoryScope(owner.snapshot())))?.let(it::restoreDraft)
                    }
                    .also { contents.addView(it) }
            }
            "voice", "device_voice" -> {
                speechSettingsPage = SpeechSettingsPage(this, displayProfile,
                    invoke = { operation, payload, reply -> owner.requestModule("speech", operation, payload, reply) },
                    currentScope = { memoryScope(owner.snapshot()) },
                    openModels = { navigate("model") }, wakeState = { owner.voiceWakeState() },
                    wakeWord = { owner.voiceWakeWord() },
                    changeWake = { enabled, word, reply -> owner.setVoiceWake(this, enabled, word, reply) },
                    invokeChannels = { operation, payload, reply -> owner.requestModule("beichen_channels", operation, payload, reply) },
                    wakeAudioBinding = { owner.wakeAudioBinding() },
                    chooseWakeAudio = { reply ->
                        val picker = wakeAudioPicker ?: MobileWakeAudioPicker(this) {
                            owner.wakeAudioBinding()
                        }.also { wakeAudioPicker = it }
                        picker.select(reply)
                    },
                    invokeTtsVoices = { operation, payload, reply -> owner.requestTtsVoices(operation, payload, reply) },
                    chooseTtsVoicePackage = { revision, reply ->
                        val picker = ttsVoicePicker ?: MobileTtsVoicePicker(this,
                            currentBinding = { owner.ttsVoiceBinding() }).also { ttsVoicePicker = it }
                        picker.select(revision, reply)
                    }).also {
                        owner.formDraft("speech", memoryScope(owner.snapshot()))?.let(it::restoreDraft)
                        it.project(memoryScope(owner.snapshot()))
                        it.setForeground(activityForeground && navigation.last() in setOf("voice", "device_voice"))
                        contents.addView(it)
                    }
            }
            "automation" -> {
                automaticTasksPage = AutomaticTasksPage(this, displayProfile,
                    invoke = { operation, payload, reply -> owner.requestModule("automation", operation, payload, reply) },
                    currentScope = { memoryScope(owner.snapshot()) }).also {
                        it.project(memoryScope(owner.snapshot()), owner.snapshot().busy,
                            owner.formDraft("automation", memoryScope(owner.snapshot())))
                        it.setForeground(activityForeground && navigation.last() == "automation")
                        contents.addView(it)
                    }
            }
            "background" -> {
                contents.addView(label(R.string.ui_schedule_exact_title, 16f, true))
                backgroundExactStatus = label(if (owner.automaticExactAccessGranted()) R.string.ui_schedule_exact_granted else R.string.ui_schedule_exact_required, 13f)
                    .also { contents.addView(it) }
                contents.addView(commandButton(R.string.ui_schedule_exact_open, R.drawable.ic_ui_clock, false).apply {
                    tag = "automatic_tasks:exact-permission"
                    setOnClickListener { if (!owner.automaticExactAccessGranted()) owner.requestAutomaticExactAccess(this@MainActivity) }
                })
                backgroundNotificationStatus = label(R.string.ui_completion_setting_state, 13f).also { contents.addView(it) }
                contents.addView(commandButton(R.string.ui_schedule_notification_open, R.drawable.ic_ui_shield, false).apply {
                    tag = "automatic_tasks:notification-permission"
                    setOnClickListener { owner.requestCompletionPermission(this@MainActivity) { refreshBackgroundStatus() } }
                })
                refreshBackgroundStatus()
            }
            "workspaces" -> contents.addView(commandButton(R.string.ui_workspaces, R.drawable.ic_ui_network, false).apply {
                setOnClickListener { workspaceUi?.showWorkspaceDialog() }
            })
            else -> buildUnavailable(contents, key)
        }
        (0 until contents.childCount).map(contents::getChildAt)
            .filterIsInstance<SettingsPageHeaderProvider>().firstOrNull()?.let {
                SettingsPageHeader.merge(header, title, it, displayProfile)
            }
        val scroll = ScrollView(this).apply {
            tag = "scroll:$key"
            addView(contents, ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        page.addView(scroll, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        contentHost.addView(page, FrameLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        ManagedPage(page, scroll)
    }
    }

    private fun clearIdentitySecrets() {
        secretInputs.forEach { it.text?.clear() }
    }

    private fun identityField(parent: LinearLayout, title: Int, key: String, secret: Boolean = false, value: String = ""): EditText {
        val fieldId = View.generateViewId()
        parent.addView(label(title, 13f).apply {
            labelFor = fieldId
            setPadding(0, gap(14), 0, gap(6)); setTextColor(Palette.muted)
        })
        return EditText(this).apply {
            id = fieldId
            tag = key
            isSaveEnabled = false
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
            setText(value)
            textSize = displayProfile.font(16)
            setTextColor(Palette.ink)
            setSingleLine(true)
            minimumHeight = dp(displayProfile.touchTarget)
            setPadding(gap(12), gap(10), gap(12), gap(10))
            background = roundedBackground(Palette.surface, Palette.divider)
            inputType = if (secret) InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
                else InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
            filters = arrayOf(InputFilter.LengthFilter(if (secret) 4096 else if (key == "identity:account") 64 else 128))
            imeOptions = EditorInfo.IME_ACTION_NEXT
            if (secret) secretInputs.add(this)
            identityInputs.add(this)
            parent.addView(this, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
    }

    private fun identityModeControls(options: List<Pair<String, Int>>, selected: String, key: String,
        select: (String) -> Unit): RadioGroup = RadioGroup(this).apply {
        orientation = RadioGroup.HORIZONTAL
        tag = key
        setPadding(0, gap(18), 0, gap(4))
        options.forEach { (mode, title) ->
            addView(RadioButton(this@MainActivity).apply {
                id = View.generateViewId(); text = getString(title); tag = "identity:mode:$mode"
                textSize = displayProfile.font(14); setTextColor(Palette.ink); isSaveEnabled = false
                minimumHeight = dp(displayProfile.touchTarget); isChecked = mode == selected
                buttonTintList = ColorStateList.valueOf(Palette.accent)
                identityInputs.add(this)
            }, RadioGroup.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        }
        setOnCheckedChangeListener { group, checked ->
            val mode = (group.findViewById<RadioButton>(checked)?.tag as? String)?.substringAfterLast(':')
            if (mode != null && !owner.snapshot().identityBusy && !identityImportPicking) select(mode)
        }
    }

    private fun addIdentityAccountSelector(parent: LinearLayout, local: JSONArray) {
        val identities = (0 until local.length()).mapNotNull { local.optJSONObject(it) }
        if (identities.none { it.optString("account_name") == selectedIdentityAccount })
            selectedIdentityAccount = identities.firstOrNull()?.optString("account_name").orEmpty()
        val selector = Spinner(this).apply {
            id = View.generateViewId(); tag = "identity:account"; isSaveEnabled = false
            minimumHeight = dp(displayProfile.touchTarget)
            adapter = object : ArrayAdapter<String>(this@MainActivity, android.R.layout.simple_spinner_dropdown_item,
                identities.map { getString(R.string.ui_identity_account_option, it.optString("account_name"), it.optString("display_name")) }) {
                override fun getView(position: Int, convertView: View?, parent: ViewGroup): View =
                    super.getView(position, convertView, parent).apply {
                        (this as? TextView)?.apply { textSize = displayProfile.font(16); setTextColor(Palette.ink); setSingleLine(false); maxLines = 2 }
                        minimumHeight = dp(displayProfile.touchTarget)
                    }
                override fun getDropDownView(position: Int, convertView: View?, parent: ViewGroup): View =
                    super.getDropDownView(position, convertView, parent).apply {
                        (this as? TextView)?.apply { textSize = displayProfile.font(16); setSingleLine(false); maxLines = Int.MAX_VALUE }
                        minimumHeight = dp(displayProfile.touchTarget)
                    }
            }
            setSelection(identities.indexOfFirst { it.optString("account_name") == selectedIdentityAccount }.coerceAtLeast(0), false)
            onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
                override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) {
                    val account = identities.getOrNull(position)?.optString("account_name").orEmpty()
                    if (account != selectedIdentityAccount) clearIdentitySecrets()
                    selectedIdentityAccount = account
                }
                override fun onNothingSelected(parent: AdapterView<*>?) = Unit
            }
        }
        parent.addView(label(R.string.ui_identity_account, 13f).apply {
            labelFor = selector.id; setPadding(0, gap(14), 0, gap(6)); setTextColor(Palette.muted)
        })
        identityInputs.add(selector)
        parent.addView(selector, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
    }

    @Suppress("DEPRECATION")
    private fun launchIdentityImport() {
        if (identityImportPicking || identityMode != "import" || !owner.beginIdentityDocumentOperation()) return
        identityImportPicking = true
        renderIdentityGate(owner.snapshot())
        try {
            startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                addCategory(Intent.CATEGORY_OPENABLE); type = "*/*"; addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }, IDENTITY_IMPORT_REQUEST)
        } catch (_: Exception) {
            identityImportPicking = false
            owner.finishIdentityDocumentOperation()
            owner.identityDocumentFailure()
        }
    }

    private fun renderIdentityGate(state: HubUiState) {
        val identity = state.identity
        val kind = identity.optString("state", "initializing")
        val catalog = identity.optJSONArray("local_identities")
        identityModeSelection.observe(kind, catalog?.length())
        owner.takeRegisteredIdentityRecovery()?.let {
            identityModeSelection.select("unlock")
            selectedIdentityAccount = it
            selectedIdentityImport = null
            selectedIdentityImportName = ""
        }
        val businessReady = identity.optBoolean("authenticated") && identity.optBoolean("formal_ready") &&
            !identity.optBoolean("native_identity_unknown")
        contentHost.visibility = if (businessReady) View.VISIBLE else View.GONE
        conversationScroll.setViewportActive(activityForeground && businessReady && chatPage.visibility == View.VISIBLE)
        drawer?.visibility = if (businessReady && drawerOpen) View.VISIBLE else View.GONE
        if (businessReady) {
            identityGate?.let { root.removeView(it) }
            identityGate = null
            identityGateKey = ""
            identityNotice = null
            identityCommands.clear()
            identityInputs.clear()
            identityUnavailableInputs.clear()
            return
        }
        val local = catalog ?: JSONArray()
        val unknown = identity.optBoolean("native_identity_unknown")
        val checking = kind == "initializing" && !unknown
        val formalPending = identity.optBoolean("authenticated") && !identity.optBoolean("formal_ready")
        val restoreCompleted = identity.optBoolean("formal_restore_completed") ||
            state.cognitionBackup?.let { it.optString("ui_stage") == "reconciled" && it.optBoolean("restart_required") } == true
        val localKey = (0 until local.length()).joinToString("|") { local.optJSONObject(it)?.optString("account_name").orEmpty() }
        val key = "$kind:${identity.optLong("generation")}:$identityMode:$localKey:${displayProfile.percent}:$unknown:$formalPending:${identity.optBoolean("formal_restart_required")}:$restoreCompleted"
        if (key != identityGateKey) {
            clearIdentitySecrets()
            secretInputs.clear()
            identityGate?.let { root.removeView(it) }
            identityCommands.clear()
            identityInputs.clear()
            identityUnavailableInputs.clear()
            identityImportLabel = null
            val page = vertical().apply {
                setBackgroundColor(Palette.background)
                isClickable = true
                tag = "identity:gate"
            }
            val header = horizontal().apply { gravity = Gravity.CENTER_VERTICAL; setPadding(contentInset(), gap(18), contentInset(), gap(18)) }
            header.addView(ImageView(this).apply { setImageResource(R.drawable.yichen_brand); scaleType = ImageView.ScaleType.FIT_CENTER },
                LinearLayout.LayoutParams(dp(displayProfile.headingIcon), dp(displayProfile.headingIcon)))
            header.addView(label(if (checking) R.string.app_name else R.string.ui_identity, 20f, true).apply {
                setPadding(gap(12), 0, 0, 0)
            })
            page.addView(header)
            addDivider(page)
            val contents = vertical().apply { setPadding(contentInset(), gap(12), contentInset(), gap(28)) }
            val guidance = IdentityGuidance(this, displayProfile, ::commandButton)
            identityNotice = label(if (checking) R.string.ui_identity_checking else R.string.ui_identity_wait, 14f).apply {
                tag = "identity:status"; accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            }.also { contents.addView(it) }
            if (unknown || formalPending || restoreCompleted) {
                contents.addView(label(when {
                    restoreCompleted -> R.string.ui_cognition_backup_restored
                    unknown -> R.string.ui_identity_state_unavailable
                    else -> R.string.ui_identity_formal_pending
                },
                    20f, true).apply { setPadding(0, gap(24), 0, gap(12)) })
                if (formalPending) {
                    contents.addView(label(R.string.ui_identity_name, 14f).apply { text = identity.optString("display_name") })
                    contents.addView(label(R.string.ui_identity_account, 14f).apply { text = identity.optString("account_name") })
                }
                identityCommands.add(commandButton(R.string.ui_identity_read_status, R.drawable.ic_ui_shield, false).apply {
                    tag = "identity:refresh"; setOnClickListener { owner.rereadIdentityState() }
                    contents.addView(this, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = gap(20) })
                })
                identityCommands.add(commandButton(R.string.ui_identity_lock, R.drawable.ic_ui_shield, false).apply {
                    tag = "identity:lock"; setOnClickListener { owner.lockIdentity() }
                    contents.addView(this, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = gap(12) })
                })
                if (identity.optBoolean("formal_restart_required") || restoreCompleted) {
                    contents.addView(label(if (restoreCompleted) R.string.ui_cognition_backup_restore_restart
                        else R.string.ui_identity_process_restart_required, 14f).apply {
                        setTextColor(Palette.muted); setPadding(0, gap(16), 0, gap(8))
                    })
                    identityCommands.add(commandButton(R.string.ui_identity_app_info, R.drawable.ic_ui_settings, false).apply {
                        tag = "identity:app-info"
                        setOnClickListener {
                            try { startActivity(Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                                Uri.parse("package:$packageName"))) }
                            catch (_: Exception) { android.widget.Toast.makeText(this@MainActivity,
                                R.string.ui_identity_app_info_unavailable, android.widget.Toast.LENGTH_LONG).show() }
                        }
                        contents.addView(this)
                    })
                }
            } else if (kind == "backup_confirmation_required") {
                contents.addView(label(R.string.ui_identity_backup, 20f, true).apply { setPadding(0, gap(24), 0, gap(12)) })
                contents.addView(label(R.string.ui_identity, 14f).apply { text = identity.optString("display_name") })
                identityCommands.add(commandButton(R.string.ui_identity_export, R.drawable.ic_ui_check).apply {
                    tag = "identity:backup"; setOnClickListener { launchIdentityBackup() }
                    contents.addView(this, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = gap(20) })
                })
                contents.addView(guidance.backup().view, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = gap(8) })
                identityCommands.add(commandButton(R.string.ui_identity_lock, R.drawable.ic_ui_shield, false).apply {
                    tag = "identity:lock"; setOnClickListener { owner.lockIdentity() }
                    contents.addView(this, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = gap(12) })
                })
            } else if (kind != "initializing") {
                fun selectMode(mode: String) {
                    if (owner.snapshot().identityBusy || identityImportPicking || !identityModeSelection.select(mode)) return
                    selectedIdentityImport = null
                    selectedIdentityImportName = ""
                    identityGateKey = ""
                    renderIdentityGate(owner.snapshot())
                }
                if (local.length() > 0) {
                    contents.addView(identityModeControls(listOf("unlock" to R.string.ui_identity_login,
                        "register" to R.string.ui_identity_registration),
                        if (identityMode == "unlock") "unlock" else "register", "identity:modes") {
                        selectMode(if (it == "register") "create" else it)
                    })
                } else contents.addView(label(R.string.ui_identity_registration, 20f, true).apply {
                    setPadding(0, gap(24), 0, gap(8))
                })
                if (identityMode != "unlock") {
                    contents.addView(identityModeControls(listOf("create" to R.string.ui_identity_new_user,
                        "import" to R.string.ui_identity_existing), identityMode, "identity:registration-modes", ::selectMode))
                }
                val deviceGuide = guidance.crossDevice(identityMode == "unlock")
                contents.addView(deviceGuide.view, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = gap(8) })
                if (identityMode == "import") {
                    identityImportLabel = label(R.string.ui_identity_file_none, 13f).also { contents.addView(it) }
                    identityCommands.add(commandButton(R.string.ui_identity_select_file, R.drawable.ic_ui_layers, false).apply {
                        tag = "identity:import-file"
                        setOnClickListener { launchIdentityImport() }
                        contents.addView(this)
                    })
                }
                val account = if (identityMode != "unlock") identityField(contents, R.string.ui_identity_account, "identity:account") else null
                if (identityMode == "unlock") addIdentityAccountSelector(contents, local)
                val display = if (identityMode == "create") identityField(contents, R.string.ui_identity_name, "identity:name") else null
                val device = if (identityMode != "unlock") identityField(contents, R.string.ui_identity_device, "identity:device", value = Build.MODEL) else null
                val password = identityField(contents, R.string.ui_identity_password, "identity:password", true)
                val confirmation = if (identityMode == "create") identityField(contents, R.string.ui_identity_password_confirm, "identity:password-confirm", true) else null
                if (identityMode == "unlock") {
                    val available = identity.optJSONObject("remembered_login")?.optString("state") != "unavailable"
                    if (!available) rememberLoginSelected = false
                    val remember = CheckBox(this).apply {
                        tag = "identity:remember"
                        text = getString(R.string.ui_remember_login)
                        textSize = displayProfile.font(14)
                        setTextColor(Palette.ink)
                        minimumHeight = dp(displayProfile.touchTarget)
                        isChecked = rememberLoginSelected && available
                        isEnabled = available
                    }
                    identityInputs.add(remember)
                    if (!available) identityUnavailableInputs.add(remember)
                    contents.addView(remember)
                    val durations = RadioGroup(this).apply {
                        orientation = RadioGroup.HORIZONTAL
                        tag = "identity:remember-days"
                        visibility = if (remember.isChecked) View.VISIBLE else View.GONE
                    }
                    for (days in listOf(3, 7, 30)) durations.addView(RadioButton(this).apply {
                        id = View.generateViewId(); tag = "identity:remember:$days"
                        text = getString(R.string.ui_remember_days, days)
                        textSize = displayProfile.font(14)
                        minimumHeight = dp(displayProfile.touchTarget)
                        isChecked = days == rememberLoginDays
                        setOnCheckedChangeListener { _, checked -> if (checked) rememberLoginDays = days }
                        identityInputs.add(this)
                    }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
                    remember.setOnCheckedChangeListener { _, checked ->
                        rememberLoginSelected = checked
                        durations.visibility = if (checked) View.VISIBLE else View.GONE
                    }
                    contents.addView(durations)
                    contents.addView(label(if (available) R.string.ui_remember_note else R.string.ui_remember_unavailable, 12f).apply {
                        setTextColor(Palette.muted)
                    })
                }
                fun submitIdentity(confirmedCreation: Boolean) {
                    val current = owner.snapshot()
                    val mode = identityMode
                    if (identityGate !== page || identityGateKey != key || current.identityBusy || identityImportPicking ||
                        current.identity.optBoolean("native_identity_unknown") ||
                        current.identity.optString("state") != kind ||
                        current.identity.optLong("generation") != identity.optLong("generation") ||
                        confirmedCreation && mode != "create") return
                    val accountName = account?.text?.toString()?.trim() ?: selectedIdentityAccount
                    val missing = when {
                        accountName.isBlank() -> account
                        display != null && display.text.isBlank() -> display
                        device != null && device.text.isBlank() -> device
                        password.text.isEmpty() -> password
                        else -> null
                    }
                    if (missing != null || accountName.isBlank()) {
                        (missing ?: password).apply { error = getString(R.string.ui_identity_fields_required); requestFocus() }
                        return
                    }
                    if (confirmation != null && !android.text.TextUtils.equals(confirmation.text, password.text)) {
                        confirmation.error = getString(R.string.ui_identity_password_mismatch); confirmation.requestFocus()
                        return
                    }
                    if (mode == "import" && selectedIdentityImport == null) {
                        identityImportLabel?.text = getString(R.string.ui_identity_file_none)
                        return
                    }
                    if (mode == "create" && !confirmedCreation) {
                        deviceGuide.collapse()
                        hideKeyboard()
                        guidance.confirmCreation(page, onExisting = { selectMode("import") },
                            onCreate = { submitIdentity(confirmedCreation = true) })
                        return
                    }
                    val secret = password.text.toString()
                    clearIdentitySecrets()
                    hideKeyboard()
                    when (mode) {
                        "unlock" -> owner.unlockIdentity(accountName, secret,
                            if (rememberLoginSelected) rememberLoginDays else 0)
                        "import" -> selectedIdentityImport?.let { owner.importIdentity(it, accountName, secret, device!!.text.toString().trim()) }
                        "create" -> owner.createIdentity(accountName, display!!.text.toString().trim(), secret, device!!.text.toString().trim())
                    }
                }
                val command = when (identityMode) { "unlock" -> R.string.ui_identity_login; "import" -> R.string.ui_identity_existing; else -> R.string.ui_identity_register }
                val submit = commandButton(command, R.drawable.ic_ui_check).apply {
                    tag = "identity:submit"
                    setOnClickListener { submitIdentity(confirmedCreation = false) }
                    contents.addView(this, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = gap(24) })
                }
                identityCommands.add(submit)
                (confirmation ?: password).apply {
                    imeOptions = EditorInfo.IME_ACTION_DONE
                    setOnEditorActionListener { _, action, _ ->
                        if (action != EditorInfo.IME_ACTION_DONE || !submit.isEnabled) false else { submit.performClick(); true }
                    }
                }
            }
            contents.addView(commandButton(R.string.ui_startup_diagnostics_export, R.drawable.ic_ui_file_text, false).apply {
                tag = "identity:startup-diagnostic-export"
                setOnClickListener { launchDiagnosticExport(startup = true) }
            }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = gap(16) })
            page.addView(ScrollView(this).apply { addView(contents) }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
            root.addView(page, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
            identityGate = page
            identityGateKey = key
        }
        identityNotice?.text = if (state.hasError) state.status else getString(when {
            checking -> R.string.ui_identity_checking
            state.identityBusy || kind == "initializing" -> R.string.ui_identity_wait
            restoreCompleted -> R.string.ui_cognition_backup_restored
            formalPending -> R.string.ui_identity_formal_pending
            kind == "backup_confirmation_required" -> R.string.ui_identity_backup_pending
            else -> R.string.ui_identity_locked
        })
        identityNotice?.setTextColor(if (state.hasError) Palette.error else Palette.muted)
        identityInputs.forEach { it.isEnabled = !state.identityBusy && !identityImportPicking && !unknown && it !in identityUnavailableInputs }
        identityCommands.forEach {
            val recovery = it.tag in setOf("identity:refresh", "identity:lock", "identity:app-info")
            it.isEnabled = !state.identityBusy && !identityImportPicking && (recovery || (kind != "initializing" && !unknown))
        }
        identityImportLabel?.text = selectedIdentityImport?.let {
            selectedIdentityImportName.ifBlank { getString(R.string.ui_identity_file_selected) }
        } ?: getString(R.string.ui_identity_file_none)
        identityGate?.bringToFront()
    }

    private fun buildIdentityPage(contents: LinearLayout) {
        val identity = owner.currentIdentity()
        identityPageStatus = label(R.string.ui_identity_ready, 14f).apply {
            tag = "identity:page-status"
            setTextColor(Palette.muted)
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }.also { contents.addView(it) }
        contents.addView(label(R.string.ui_identity_name, 20f, true).apply {
            tag = "unlockedIdentityNickname"
            text = identityNickname(identity)
            setPadding(0, gap(18), 0, gap(8))
        })
        contents.addView(label(R.string.ui_identity_account, 14f).apply { text = identity.optString("account_name") })
        val remembered = identity.optJSONObject("remembered_login")
        contents.addView(label(R.string.ui_remember_disabled, 13f).apply {
            setTextColor(Palette.muted)
            text = if (remembered?.optBoolean("enabled") == true)
                getString(R.string.ui_remember_active, remembered.optInt("duration_days"))
                else getString(R.string.ui_remember_disabled)
        })
        contents.addView(commandButton(R.string.ui_identity_export, R.drawable.ic_ui_layers, false).apply {
            tag = "identity:export"; setOnClickListener { launchIdentityBackup() }
            identityPageCommands.add(this)
        }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = gap(24) })
        contents.addView(IdentityGuidance(this, displayProfile, ::commandButton).backup().view,
            LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                .apply { topMargin = gap(8) })
        contents.addView(commandButton(R.string.ui_identity_lock, R.drawable.ic_ui_shield, false).apply {
            tag = "identity:lock"; setOnClickListener { owner.lockIdentity() }
            identityPageCommands.add(this)
        }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = gap(12) })
        identityDiagnosticsExpanded = false
        identityDiagnosticsToggle = commandButton(R.string.ui_runtime_diagnostics, R.drawable.ic_ui_info, false).apply {
            tag = "identity:diagnostics"
            setOnClickListener {
                identityDiagnosticsExpanded = !identityDiagnosticsExpanded
                if (identityDiagnosticsExpanded) owner.refreshAvailabilityDiagnostics()
                renderIdentityPage(owner.snapshot())
            }
        }.also { contents.addView(it) }
        identityDiagnosticsDetails = label(R.string.ui_runtime_diagnostics_wait, 12f).apply {
            tag = "identity:diagnostics-details"
            setTextIsSelectable(true)
            setPadding(0, gap(8), 0, gap(8))
        }.also { contents.addView(it) }
        renderIdentityPage(owner.snapshot())
    }

    private fun renderIdentityPage(state: HubUiState) {
        val unknown = state.identity.optBoolean("native_identity_unknown")
        identityPageStatus?.let {
            UiSemantics.status(it, displayProfile, getString(identityStatusResource(state)), when {
                unknown -> UiSemantics.Tone.ERROR
                state.identityBusy -> UiSemantics.Tone.INFO
                memoryScope(state) != null -> UiSemantics.Tone.SUCCESS
                else -> UiSemantics.Tone.ATTENTION
            })
        }
        identitySettingSummary?.setText(identityStatusResource(state))
        identitySettingSummary?.setTextColor(if (unknown) Palette.error else Palette.muted)
        identityPageCommands.forEach {
            it.isEnabled = memoryScope(state) != null && !state.busy && state.activeRunId == null &&
                !state.inspirationBusy && !state.inspirationActive && !state.workbenchFeedbackPending
        }
        val diagnostics = owner.currentAvailabilityDiagnostics()
        identityDiagnosticsToggle?.visibility = View.VISIBLE
        identityDiagnosticsDetails?.visibility = if (identityDiagnosticsExpanded) View.VISIBLE else View.GONE
        if (!identityDiagnosticsExpanded) return
        identityDiagnosticsDetails?.text = if (!diagnostics.optBoolean("available"))
            getString(R.string.ui_runtime_diagnostics_wait) else {
            val native = diagnostics.getJSONObject("identity")
            val ui = diagnostics.getJSONObject("ui")
            val runtime = diagnostics.getJSONObject("runtime")
            val rows = mutableListOf(getString(R.string.ui_runtime_identity_diagnostic_format,
                native.opt("authenticated"), native.optString("state"), native.opt("generation")),
                getString(R.string.ui_runtime_projection_diagnostic_format,
                    ui.opt("native_identity_unknown"), ui.opt("identity_busy"), ui.opt("identity_check_pending"),
                    ui.opt("generation"), ui.opt("foreground"), ui.opt("closing")),
                getString(R.string.ui_runtime_owner_diagnostic_format,
                    runtime.opt("present"), runtime.opt("local_only"), runtime.opt("lifecycle"),
                    runtime.opt("cleanup_unknown"), runtime.opt("close_failed")))
            runtime.optJSONObject("first_start_failure")?.let { failure ->
                rows.add(getString(R.string.ui_runtime_start_diagnostic_format,
                    failure.opt("event"), failure.opt("component_name"), failure.opt("exception_type"),
                    failure.opt("code"), failure.opt("lifecycle_before"), failure.opt("lifecycle_after")))
                val causes = failure.optJSONArray("causes") ?: JSONArray()
                for (index in 0 until causes.length()) {
                    val cause = causes.getJSONObject(index)
                    rows.add(getString(R.string.ui_runtime_cause_diagnostic_format,
                        index + 1, cause.opt("exception_type"), cause.opt("code")))
                    val frames = cause.optJSONArray("frames") ?: JSONArray()
                    for (frameIndex in 0 until frames.length()) {
                        val frame = frames.getJSONObject(frameIndex)
                        rows.add("${frame.optString("file")}:${frame.optInt("line")} ${frame.optString("function")}")
                    }
                }
            }
            runtime.optJSONObject("first_cleanup_failure")?.let { failure ->
                rows.add(getString(R.string.ui_runtime_cleanup_diagnostic_format,
                    failure.opt("event"), failure.opt("component_name"), failure.opt("exception_type"),
                    failure.opt("code"), failure.opt("lifecycle_before"), failure.opt("lifecycle_after")))
            }
            rows.joinToString("\n")
        }
    }

    @Suppress("DEPRECATION")
    private fun launchIdentityBackup() {
        if (pendingIdentityBackup != null || owner.snapshot().busy) return
        val identity = owner.currentIdentity()
        if (identity.optString("package_path").isBlank() || identity.isNull("package_path")) return
        if (!owner.beginIdentityDocumentOperation()) return
        pendingIdentityBackup = identity
        try {
            startActivityForResult(Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
                addCategory(Intent.CATEGORY_OPENABLE); type = "application/octet-stream"
                putExtra(Intent.EXTRA_TITLE, "yichen-${identity.optString("formal_person_id").take(12)}.yid")
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
            }, IDENTITY_BACKUP_REQUEST)
        } catch (_: Exception) {
            pendingIdentityBackup = null
            owner.finishIdentityDocumentOperation()
            owner.identityDocumentFailure()
        }
    }

    @Deprecated("Android activity result compatibility")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (replyHost?.result(requestCode, resultCode, data) == true) return
        if (requestCode == JournalSourcePicker.REQUEST) {
            journalSourcePicker.result(data.takeIf { resultCode == RESULT_OK })
            return
        }
        if (remoteConversationDocuments?.result(requestCode, resultCode, data) == true) return
        if (requestCode == MobilePetController.REQUEST_CODE) {
            petController?.result(resultCode, data)
            return
        }
        if (requestCode == MobilePixelAppearanceController.REQUEST_CODE) {
            pixelAppearance?.result(resultCode, data)
            return
        }
        if (requestCode == MobileChatBackground.REQUEST_CODE) {
            chatBackground?.result(resultCode, data)
            return
        }
        if (requestCode == DIAGNOSTIC_EXPORT_REQUEST || requestCode == STARTUP_DIAGNOSTIC_EXPORT_REQUEST) {
            val uri = data?.data
            if (resultCode == RESULT_OK && uri != null) {
                val startup = if (requestCode == STARTUP_DIAGNOSTIC_EXPORT_REQUEST)
                    MobileStartupDiagnostic.capture(owner.currentIdentity()) else null
                Thread({
                    val result = runCatching {
                        if (startup != null) startup.export(applicationContext, uri)
                        else MobileDiagnosticLog.export(applicationContext, uri)
                    }
                    runOnUiThread { android.widget.Toast.makeText(this,
                        if (result.isSuccess) R.string.ui_logs_exported else R.string.ui_logs_export_failed,
                        android.widget.Toast.LENGTH_LONG).show() }
                }, "yichen-log-export").start()
            }
            return
        }
        if (requestCode == MobilePersonaAvatarPicker.REQUEST_CODE) {
            personaAvatarPicker?.result(resultCode, data)
            return
        }
        if (requestCode == MobileMemeLibrary.REQUEST_CODE) {
            memeLibrary?.result(resultCode, data)
            return
        }
        if (requestCode == MobileMemeLibrary.FRAMEWORK_STICKER_REQUEST_CODE) {
            frameworkStickerImages?.result(resultCode, data)
            return
        }
        if (requestCode == MobileWakeAudioPicker.REQUEST_CODE) {
            wakeAudioPicker?.result(resultCode, data)
            return
        }
        if (requestCode == MobileTtsVoicePicker.REQUEST_CODE) {
            ttsVoicePicker?.result(resultCode, data)
            return
        }
        if (requestCode == MobileUserAttachmentPort.REQUEST_CODE) {
            owner.userAttachmentResult(this, requestCode, resultCode, data)
            return
        }
        if (requestCode == DeviceAccess.DIRECTORY_REQUEST) {
            deviceAccess.directoryResult(if (resultCode == RESULT_OK) data else null)
            return
        }
        if (requestCode == COMPONENT_DOCUMENT_REQUEST) {
            owner.completeComponentDocument(if (resultCode == RESULT_OK) data else null)
            return
        }
        if (ResponseAttachmentRequestCodes.isPickerRequest(requestCode)) {
            owner.completeResponseAttachmentSave(requestCode, if (resultCode == RESULT_OK) data else null)
            return
        }
        if (requestCode == COGNITION_EXPORT_REQUEST) {
            val selection = pendingCognitionExport
            pendingCognitionExport = null
            val uri = data?.data
            if (selection != null && owner.cognitionSelectionCurrent(selection)) {
                if (resultCode == RESULT_OK && uri?.scheme == "content" && owner.cognitionDocumentSelected(selection, uri))
                    confirmCognitionPassword(selection, uri, importing = false)
                else owner.cancelCognitionSelection(selection, failed = resultCode == RESULT_OK)
            }
            return
        }
        if (requestCode == COGNITION_IMPORT_REQUEST) {
            val selection = pendingCognitionImport
            pendingCognitionImport = null
            val uri = data?.data
            if (selection != null && owner.cognitionSelectionCurrent(selection)) {
                if (resultCode == RESULT_OK && uri?.scheme == "content" && owner.cognitionDocumentSelected(selection, uri))
                    confirmCognitionPassword(selection, uri, importing = true)
                else owner.cancelCognitionSelection(selection, failed = resultCode == RESULT_OK)
            }
            return
        }
        if (requestCode == IDENTITY_BACKUP_REQUEST) {
            val snapshot = pendingIdentityBackup
            pendingIdentityBackup = null
            if (resultCode == RESULT_OK && data?.data != null && snapshot != null) owner.backupIdentity(data.data!!, snapshot)
            owner.finishIdentityDocumentOperation()
        } else if (requestCode == IDENTITY_IMPORT_REQUEST) {
            identityImportPicking = false
            owner.finishIdentityDocumentOperation()
            val uri = data?.data
            if (resultCode == RESULT_OK && uri != null) {
                if (uri.scheme != "content" || identityMode != "import") {
                    owner.identityDocumentFailure()
                } else {
                    selectedIdentityImport = uri
                    selectedIdentityImportName = getString(R.string.ui_identity_file_selected)
                    owner.readIdentityImportName(uri) { name ->
                        if (selectedIdentityImport == uri) {
                            selectedIdentityImportName = name ?: getString(R.string.ui_identity_file_selected)
                            renderIdentityGate(owner.snapshot())
                        }
                    }
                }
            }
            renderIdentityGate(owner.snapshot())
        }
    }

    private fun buildCognitionBackupPage(contents: LinearLayout) {
        cognitionBackupStatus = label(R.string.ui_cognition_backup_notice, 14f).apply {
            tag = "cognition:status"
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }.also { contents.addView(it) }
        cognitionBackupSource = label(R.string.ui_identity_file_none, 13f).apply {
            tag = "cognition:source"
            setTextColor(Palette.muted)
            setPadding(0, gap(12), 0, 0)
        }.also { contents.addView(it) }
        cognitionBackupCommands.add(commandButton(R.string.ui_cognition_backup_export, R.drawable.ic_ui_layers).apply {
            tag = "cognition:export"; setOnClickListener { launchCognitionExport() }
            contents.addView(this, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = gap(24) })
        })
        cognitionBackupCommands.add(commandButton(R.string.ui_cognition_backup_import, R.drawable.ic_ui_layers, false).apply {
            tag = "cognition:import"; setOnClickListener { launchCognitionImport() }
            contents.addView(this, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = gap(12) })
        })
        cognitionBackupPreview = vertical().apply {
            tag = "cognition:preview"
            val header = horizontal().apply { gravity = Gravity.CENTER_VERTICAL; setPadding(0, gap(24), 0, gap(8)) }
            header.addView(label(R.string.ui_cognition_backup_preview, 17f, true),
                LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            header.addView(iconButton(R.drawable.ic_ui_info, R.string.ui_cognition_backup_details).apply {
                tag = "cognition:details"
                setOnClickListener {
                    cognitionBackupDetailsExpanded = !cognitionBackupDetailsExpanded
                    renderCognitionBackupPage(owner.snapshot())
                }
            }, squareParams())
            addView(header)
            cognitionBackupSummary = label(R.string.ui_cognition_backup_preview, 14f).also { addView(it) }
            cognitionBackupDetails = label(R.string.ui_cognition_backup_details, 12f).apply {
                tag = "cognition:technical-details"
                setTextColor(Palette.muted)
                setTextIsSelectable(true)
                setPadding(0, gap(12), 0, gap(12))
            }.also { addView(it) }
            cognitionBackupCommands.add(commandButton(R.string.ui_cognition_backup_replace, R.drawable.ic_ui_check).apply {
                tag = "cognition:replace"; setOnClickListener { confirmCognitionReplacement() }
                addView(this, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = gap(20) })
            })
            cognitionBackupCommands.add(commandButton(R.string.ui_cognition_backup_cancel, R.drawable.ic_ui_x, false).apply {
                tag = "cognition:cancel"; setOnClickListener { owner.cancelCognitionPreview() }
                addView(this, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = gap(12) })
            })
        }.also { contents.addView(it) }
        renderCognitionBackupPage(owner.snapshot())
    }

    private fun cognitionPreviewSummary(value: JSONObject): String {
        val exported = value.optLong("exported_at_unix_ms")
        val time = if (exported > 0L) java.text.DateFormat.getDateTimeInstance().format(java.util.Date(exported))
            else getString(R.string.ui_cognition_backup_value_unknown)
        val rows = value.optJSONObject("table_rows") ?: JSONObject()
        fun count(table: String) = if (rows.has(table)) rows.optLong(table).toString()
            else getString(R.string.ui_cognition_backup_value_unknown)
        val device = value.optString("source_device_id").let { if (it.length > 24) it.take(12) + "..." + it.takeLast(8) else it }
        return getString(R.string.ui_cognition_backup_preview_summary, device, time,
            count("formal.formal_memory_records"), count("formal.cognition_records"),
            count("formal.relationship_records"), count("notebook.active_note_fields"))
    }

    private fun renderCognitionBackupPage(state: HubUiState) {
        if (cognitionBackupStatus == null) return
        val backup = state.cognitionBackup ?: JSONObject()
        val stage = backup.optString("ui_stage", "idle")
        cognitionBackupStatus?.text = if (state.formalLibraryReadBlocked &&
            stage !in setOf("exporting", "validating", "replacing", "cancelling")) getString(R.string.ui_memory_organizing)
            else backup.optString("ui_message").takeIf { it.isNotBlank() } ?: getString(R.string.ui_cognition_backup_notice)
        cognitionBackupStatus?.setTextColor(if (backup.optBoolean("ui_error")) Palette.error else Palette.ink)
        val filename = backup.optString("ui_filename").takeIf { it.isNotBlank() }
        cognitionBackupSource?.text = filename ?: getString(R.string.ui_identity_file_none)
        cognitionBackupSource?.visibility = if (filename != null) View.VISIBLE else View.GONE
        val validated = backup.optBoolean("requires_confirmation") && backup.optString("candidate_ref").isNotBlank() &&
            stage in setOf("validated", "replacing", "cancelling")
        cognitionBackupPreview?.visibility = if (validated) View.VISIBLE else View.GONE
        if (validated) {
            cognitionBackupSummary?.text = cognitionPreviewSummary(backup)
            val rows = backup.optJSONObject("table_rows") ?: JSONObject()
            val tableDetails = rows.keys().asSequence().sorted().joinToString("\n") { "$it: ${rows.optLong(it)}" }
            cognitionBackupDetails?.text = getString(R.string.ui_cognition_backup_technical,
                backup.optString("source_device_id"), backup.optString("source_workspace_id"),
                backup.optString("target_workspace_id"), backup.optString("sha256")) + "\n\n" + tableDetails
        }
        cognitionBackupDetails?.visibility = if (validated && cognitionBackupDetailsExpanded) View.VISIBLE else View.GONE
        cognitionBackupCommands.forEach { command ->
            command.isEnabled = when (command.tag) {
                "cognition:replace" -> stage == "validated" && owner.cognitionReplacementAvailable() && memoryScope(state) != null
                "cognition:cancel" -> stage == "validated" && memoryScope(state) != null
                else -> owner.cognitionArchiveSelectionAvailable()
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun launchCognitionExport() = launchCognitionArchiveSelection(importing = false)

    @Suppress("DEPRECATION")
    private fun launchCognitionImport() = launchCognitionArchiveSelection(importing = true)

    @Suppress("DEPRECATION")
    private fun launchCognitionArchiveSelection(importing: Boolean) {
        val selection = owner.beginCognitionArchiveSelection(importing)
        if (selection == null) {
            AlertDialog.Builder(this).setMessage(R.string.ui_cognition_backup_busy)
                .setPositiveButton(android.R.string.ok, null).show()
            return
        }
        if (importing) pendingCognitionImport = selection else pendingCognitionExport = selection
        try {
            startActivityForResult(if (importing) CognitionArchiveDocuments.selectArchive() else CognitionArchiveDocuments.createArchive(),
                if (importing) COGNITION_IMPORT_REQUEST else COGNITION_EXPORT_REQUEST)
        }
        catch (_: Exception) {
            if (importing) pendingCognitionImport = null else pendingCognitionExport = null
            owner.cancelCognitionSelection(selection, failed = true)
        }
    }

    private fun confirmCognitionPassword(selection: JSONObject, uri: Uri, importing: Boolean) {
        if (!owner.cognitionSelectionCurrent(selection)) return
        val body = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(gap(20), gap(12), gap(20), 0)
        }
        val candidate = selection.optString("candidate_ref")
        val replacing = candidate.isNotBlank()
        body.addView(label(if (replacing) R.string.ui_cognition_backup_replace_confirmation
            else if (importing) R.string.ui_cognition_backup_read_notice else R.string.ui_cognition_backup_notice, 13f))
        val password = identityField(body, R.string.ui_identity_password, "cognition:password", true)
        val reason = identityField(body, R.string.ui_cognition_backup_reason, "cognition:reason")
        password.filters = arrayOf(InputFilter.LengthFilter(4097))
        reason.filters = arrayOf(InputFilter.LengthFilter(4097))
        val title = if (replacing) R.string.ui_cognition_backup_replace else if (importing)
            R.string.ui_cognition_backup_read else R.string.ui_cognition_backup_export
        val scroll = ScrollView(this).apply { addView(body) }
        val dialog = AlertDialog.Builder(this).setTitle(title)
            .setView(scroll).setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(title, null).create()
        var submitted = false
        dialog.setOnShowListener {
            styleDialog(dialog)
            dialog.window?.setSoftInputMode(android.view.WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
            val submit = dialog.getButton(AlertDialog.BUTTON_POSITIVE)
            submit.setOnClickListener {
                if (!owner.cognitionSelectionCurrent(selection)) { dialog.dismiss(); return@setOnClickListener }
                val missing = if (password.text.isEmpty()) password else if (reason.text.isBlank()) reason else null
                if (missing != null) {
                    missing.error = getString(R.string.ui_identity_fields_required)
                    missing.requestFocus()
                    return@setOnClickListener
                }
                val excessive = if (password.text.length > 4096) password
                    else if (reason.text.toString().toByteArray(Charsets.UTF_8).size > 4096) reason else null
                if (excessive != null) {
                    excessive.error = getString(R.string.ui_cognition_backup_input_limit)
                    excessive.requestFocus()
                    return@setOnClickListener
                }
                val secret = password.text.toString()
                val explanation = reason.text.toString().trim()
                password.text.clear()
                submitted = true
                submit.isEnabled = false
                hideKeyboard()
                when {
                    replacing -> owner.replaceCognition(selection, secret, explanation)
                    importing -> owner.previewCognition(uri, selection, secret, explanation)
                    else -> owner.exportCognition(uri, selection, secret, explanation)
                }
                dialog.dismiss()
            }
            reason.imeOptions = EditorInfo.IME_ACTION_DONE
            reason.setOnEditorActionListener { _, action, _ ->
                if (action != EditorInfo.IME_ACTION_DONE || !submit.isEnabled) false else { submit.performClick(); true }
            }
        }
        dialog.setOnDismissListener {
            password.text.clear()
            if (activeDialog === dialog) activeDialog = null
            if (!submitted) {
                if (replacing) owner.cancelCognitionPreview() else owner.cancelCognitionSelection(selection)
            }
        }
        activeDialog?.dismiss()
        activeDialog = dialog
        dialog.show()
    }

    private fun confirmCognitionReplacement() {
        val preview = owner.currentCognitionBackup()
        if (preview.optString("ui_stage") != "validated" || !owner.cognitionSelectionCurrent(preview)) return
        var continued = false
        val dialog = AlertDialog.Builder(this).setTitle(R.string.ui_cognition_backup_replace)
            .setMessage(cognitionPreviewSummary(preview) + "\n\n" + getString(R.string.ui_cognition_backup_replace_confirmation))
            .setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(R.string.ui_cognition_backup_replace_continue) { _, _ ->
                continued = true
                activeDialog = null
                confirmCognitionPassword(preview, Uri.EMPTY, importing = true)
            }.create()
        dialog.setOnShowListener { styleDialog(dialog, UiSemantics.CommandRole.DANGER) }
        dialog.setOnDismissListener {
            if (activeDialog === dialog) activeDialog = null
            if (!continued) owner.cancelCognitionPreview()
        }
        activeDialog?.dismiss()
        activeDialog = dialog
        dialog.show()
    }

    @Suppress("DEPRECATION")
    internal fun launchComponentDocument(operation: String, payload: JSONObject) {
        val intent = if (operation == "file_picker.select_images") ComponentDocuments.selectImages()
            else ComponentDocuments.createText(payload.optString("suggested_name"))
        startActivityForResult(intent, COMPONENT_DOCUMENT_REQUEST)
    }

    @Suppress("DEPRECATION")
    internal fun launchResponseAttachmentSave(selection: ResponseAttachmentPicker.Pending) {
        startActivityForResult(ResponseAttachmentDocuments.create(selection.attachment), selection.requestCode)
    }

    internal fun launchUserAttachmentSave(attachment: UserAttachmentProjection, requestCode: Int) {
        startActivityForResult(ResponseAttachmentDocuments.create(attachment.filename, attachment.mimeType), requestCode)
    }

    internal fun openPlanningModule(target: JSONObject) {
        navigate("planning")
        owner.componentSurface("planning", displayProfile.percent, this).openPlanningTarget(target)
    }

    internal fun planningSidebarNavigationVisible() = activityForeground && drawerOpen &&
        drawerPlanningExpanded && !isFinishing && !isDestroyed && drawerPlanning?.view?.isShown == true

    private fun buildPhoneAlarmGuidance(contents: LinearLayout) {
        contents.addView(sectionHeading(R.string.ui_phone_alarm_title))
        val notice = label(R.string.ui_phone_alarm_permission_hint, 13f).apply {
            setTextColor(Palette.muted)
        }
        contents.addView(notice)
        fun guide(settings: Boolean) {
            val result = owner.openPhoneAlarmGuidance(settings)
            if (result.optString("status") == "succeeded") return
            if (result.optString("error_code") == "clock_list_unavailable") {
                notice.setText(R.string.ui_phone_alarm_list_unavailable)
                return
            }
            notice.setText(when (result.optString("guidance_code")) {
                "clock_application_settings" -> R.string.ui_phone_alarm_clock_settings_hint
                "install_or_enable_clock" -> R.string.ui_phone_alarm_clock_missing
                "reinstall_alarm_permission" -> R.string.ui_phone_alarm_reinstall
                "bring_yichen_foreground" -> R.string.ui_phone_alarm_foreground
                "check_clock_app" -> R.string.ui_phone_alarm_check_clock
                else -> R.string.ui_phone_alarm_guidance_unavailable
            })
        }
        contents.addView(commandButton(R.string.ui_phone_alarm_open_clock, R.drawable.ic_ui_clock).apply {
            tag = "device:phone-alarm-clock"; setOnClickListener { guide(false) }
        })
        contents.addView(commandButton(R.string.ui_phone_alarm_clock_settings, R.drawable.ic_ui_sliders, false).apply {
            tag = "device:phone-alarm-settings"; setOnClickListener { guide(true) }
        })
        contents.addView(commandButton(R.string.ui_core_eligibility, R.drawable.ic_ui_shield, false).apply {
            tag = "device:phone-alarm-authority"; setOnClickListener { navigate("experimental_core") }
        })
    }

    private fun buildCoreSettings(contents: LinearLayout) {
        coreState = label(R.string.status_disconnected, 15f).also { contents.addView(it) }
        coreRevision = label(R.string.ui_core_revision, 13f).apply { setTextColor(Palette.muted); setPadding(0, gap(6), 0, gap(16)) }.also { contents.addView(it) }
        coreTarget = Switch(this).apply {
            tag = "governance:target"; text = getString(R.string.ui_core_target); textSize = displayProfile.font(16)
            isSaveEnabled = false; minimumHeight = dp(displayProfile.touchTarget); setTextColor(Palette.ink)
            setOnClickListener {
                if (isChecked && !MobileAllFilesAccess.isGranted()) {
                    isChecked = false
                    AlertDialog.Builder(this@MainActivity).setTitle(R.string.ui_core_eligibility)
                        .setMessage(R.string.ui_core_files_required)
                        .setNegativeButton(R.string.ui_cancel, null)
                        .setPositiveButton(R.string.ui_core_files_grant) { _, _ -> MobileAllFilesAccess.request(this@MainActivity) }
                        .show()
                }
            }
        }.also { contents.addView(it) }
        val password = identityField(contents, R.string.ui_identity_password, "governance:password", true)
        val reason = identityField(contents, R.string.ui_core_reason, "governance:reason")
        coreApply = commandButton(R.string.ui_save, R.drawable.ic_ui_check).apply {
            tag = "governance:apply"
            setOnClickListener {
                val current = owner.currentGovernance() ?: return@setOnClickListener
                if (password.text.isEmpty() || reason.text.isBlank()) { password.error = getString(R.string.ui_identity_fields_required); return@setOnClickListener }
                val secret = password.text.toString()
                password.text.clear()
                hideKeyboard()
                owner.setCoreEligibility(coreTarget!!.isChecked, secret, reason.text.toString().trim(), current.getLong("governance_revision"))
            }
        }.also { contents.addView(it, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = gap(20) }) }
        contents.addView(label(R.string.ui_core_eligibility_risk, 13f).apply { setTextColor(Palette.muted); setPadding(0, gap(20), 0, 0) })
    }

    private fun renderCoreSettings(state: HubUiState) {
        val governance = state.governance
        val platformGranted = MobileAllFilesAccess.isGranted()
        coreState?.let { view ->
            if (governance == null) { view.text = state.status; view.setTextColor(Palette.muted) }
            else UiSemantics.status(view, displayProfile,
                getString(if (governance.optBoolean("beichen_core_enabled")) R.string.ui_core_enabled else R.string.ui_core_disabled),
                if (governance.optBoolean("beichen_core_enabled")) UiSemantics.Tone.INFO else UiSemantics.Tone.NEUTRAL)
        }
        coreRevision?.text = getString(R.string.ui_core_revision, governance?.optLong("governance_revision")?.toString() ?: "-")
        coreApply?.isEnabled = governance != null && state.identity.optBoolean("authenticated") &&
            state.identity.optBoolean("formal_ready") && !state.busy
        coreTarget?.isEnabled = coreApply?.isEnabled == true
        if (!platformGranted) {
            coreTarget?.isChecked = false
            coreRenderedRevision = -1L
            if (governance?.optBoolean("beichen_core_enabled") == true) coreState?.setText(R.string.ui_core_files_paused)
        } else if (governance != null && coreRenderedRevision != governance.optLong("governance_revision")) {
            coreTarget?.isChecked = governance.optBoolean("beichen_core_enabled")
            coreRenderedRevision = governance.optLong("governance_revision")
        }
    }

    private fun buildInspiration(contents: LinearLayout) {
        contents.addView(label(R.string.ui_inspiration_template, 17f, true))
        contents.addView(label(R.string.ui_inspiration_culture, 14f).apply {
            setTextColor(Palette.muted); setPadding(0, gap(6), 0, gap(18))
        })
        inspirationStatus = label(R.string.status_disconnected, 14f).apply {
            tag = "inspiration:status"; accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }.also { contents.addView(it) }
        inspirationReference = label(R.string.ui_inspiration_round, 12f).apply {
            tag = "inspiration:reference"; setTextColor(Palette.muted); setTextIsSelectable(true)
            setPadding(0, gap(8), 0, 0)
        }.also { contents.addView(it) }
        contents.addView(label(R.string.ui_inspiration_prompt, 13f).apply {
            setTextColor(Palette.muted); setPadding(0, gap(22), 0, gap(8))
        })
        inspirationPrompt = EditText(this).apply {
            tag = "inspiration:prompt"; isSaveEnabled = false
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
            gravity = Gravity.TOP or Gravity.START; minLines = 3; maxLines = 7
            textSize = displayProfile.font(16); setTextColor(Palette.ink)
            setPadding(gap(12), gap(12), gap(12), gap(12))
            background = roundedBackground(Palette.surface, Palette.divider)
            filters = arrayOf(InputFilter.LengthFilter(4096))
            setText(owner.currentInspirationPrompt())
            addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(value: CharSequence?, start: Int, count: Int, after: Int) {}
                override fun onTextChanged(value: CharSequence?, start: Int, before: Int, count: Int) {}
                override fun afterTextChanged(value: Editable?) { owner.setInspirationPrompt(value?.toString().orEmpty()) }
            })
        }.also { contents.addView(it, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)) }
        val commands = horizontal().apply { setPadding(0, gap(16), 0, gap(8)) }
        inspirationGenerate = commandButton(R.string.ui_inspiration_generate, R.drawable.ic_ui_lightbulb).apply {
            tag = "inspiration:generate"
            setOnClickListener { hideKeyboard(); owner.startInspiration() }
        }.also { commands.addView(it, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)) }
        inspirationStop = commandButton(R.string.ui_inspiration_stop, R.drawable.ic_ui_square, false).apply {
            tag = "inspiration:stop"; setOnClickListener { owner.cancelInspiration() }
        }.also { commands.addView(it, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { marginStart = gap(10) }) }
        contents.addView(commands)
        inspirationRefresh = commandButton(R.string.ui_refresh_status, R.drawable.ic_ui_network, false).apply {
            tag = "inspiration:refresh"; setOnClickListener { owner.refreshInspiration() }
        }.also { contents.addView(it, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = gap(6) }) }
        inspirationResults = vertical().apply { tag = "inspiration:results"; setPadding(0, gap(24), 0, 0) }
            .also { contents.addView(it) }
    }

    private fun renderInspiration(state: HubUiState) {
        val notice = inspirationStatus ?: return
        val round = state.inspirationRound
        notice.text = state.inspirationError ?: getString(when {
            state.inspirationBusy && round == null -> R.string.status_submitting
            state.inspirationAdmissionUnknown -> R.string.ui_inspiration_admission_unknown
            round == null && !state.ready -> R.string.status_disconnected
            round == null -> R.string.ui_inspiration_idle
            round.optString("status") == "running" -> R.string.status_running
            round.optString("status") == "cancelling" -> R.string.status_cancelling
            round.optString("status") == "succeeded" && !round.optBoolean("acknowledged") -> R.string.ui_inspiration_ack_pending
            round.optString("status") == "succeeded" -> R.string.status_complete
            round.optString("status") == "validation_failed" -> R.string.ui_inspiration_validation_failed
            round.optString("status") == "rejected" -> R.string.ui_inspiration_rejected
            round.optString("status") == "admission_unknown" -> R.string.ui_inspiration_admission_unknown
            round.optString("status") == "stopped" -> R.string.status_cancelled
            else -> R.string.status_failed
        })
        notice.setTextColor(if (state.inspirationError != null || round?.optString("status") in setOf("failed", "validation_failed", "rejected", "admission_unknown")) Palette.error else Palette.muted)
        inspirationReference?.visibility = if (round == null) View.GONE else View.VISIBLE
        inspirationReference?.text = round?.let {
            val execution = it.optString("execution_ref").takeIf { value -> value.isNotBlank() && value != "null" }
            getString(R.string.ui_inspiration_round, it.optString("round_id")) + (execution?.let { value -> "\n$value" } ?: "")
        }.orEmpty()
        inspirationPrompt?.isEnabled = !state.inspirationActive && !state.inspirationBusy
        inspirationGenerate?.isEnabled = memoryScope(state) != null && !state.inspirationActive &&
            !state.inspirationAdmissionUnknown && !state.inspirationBusy
        inspirationStop?.isEnabled = memoryScope(state) != null && !state.inspirationBusy && round?.optString("status") == "running"
        inspirationRefresh?.isEnabled = memoryScope(state) != null && !state.inspirationBusy && round != null
        val resultKey = round?.toString().orEmpty()
        if (resultKey == renderedInspiration) return
        renderedInspiration = resultKey
        val results = inspirationResults ?: return
        results.removeAllViews()
        val rows = round?.optJSONObject("result")?.optJSONArray("rows") ?: return
        for (index in 0 until rows.length()) {
            val values = rows.optJSONObject(index)?.optJSONObject("values") ?: continue
            if (index > 0) addDivider(results, 18)
            listOf("character_name" to R.string.ui_inspiration_character, "core_desire" to R.string.ui_inspiration_desire,
                "inner_conflict" to R.string.ui_inspiration_conflict).forEach { (field, title) ->
                results.addView(label(title, 13f).apply { setTextColor(Palette.muted); setPadding(0, gap(12), 0, gap(6)) })
                results.addView(label(title, if (field == "character_name") 20f else 16f, field == "character_name").apply {
                    tag = "inspiration:result:$index:$field"; text = values.optString(field); setTextIsSelectable(true)
                }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            }
        }
    }

    private fun buildWorkbench(contents: LinearLayout) {
        workbenchPage = WorkbenchPage(this, displayProfile,
            invoke = { operation, payload, reply ->
                val module = if (operation == "search.snapshot" || operation == "search.apply") "workbench_channels" else "workbench"
                owner.requestModule(module, operation, payload, reply)
            },
            currentScope = { memoryScope(owner.snapshot()) },
            localAvailable = { memoryScope(owner.snapshot()) != null },
            refreshHost = { owner.refreshWorkbench() },
            resumeFeedback = { owner.resumeWorkbenchFeedback() }).also {
                owner.formDraft("workbench", memoryScope(owner.snapshot()))?.let(it::restoreDraft)
                contents.addView(it, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
                it.setForeground(activityForeground && navigation.last() == "workbench")
            }
    }

    private fun renderWorkbench(state: HubUiState) {
        val scope = memoryScope(state)
        workbenchPage?.project(scope, scope != null, state.workbenchBusy, state.workbench,
            state.workbenchError, state.workbenchFeedbackPaused, state.workbenchFeedbackError)
        workbenchPage?.setForeground(activityForeground && navigation.last() == "workbench")
    }

    private fun buildHome(contents: LinearLayout) {
        contents.addView(userSummary(false).apply { tag = "home:user" })
        addDivider(contents, 28)
        val plans = vertical().apply { tag = "home:plans" }
        plans.addView(sectionHeading(R.string.ui_planning))
        plans.addView(moduleGrid(listOf(
            ModuleTile(R.string.ui_calendar, R.drawable.ic_ui_calendar, "planning", "calendar"),
            ModuleTile(R.string.ui_budget, R.drawable.ic_ui_layers, "planning", "finance"),
            ModuleTile(R.string.ui_tasks, R.drawable.ic_ui_check, "planning", "tasks"))))
        contents.addView(plans)
        addDivider(contents, 28)
        val systemModules = vertical().apply { tag = "home:system-modules" }
        systemModules.addView(sectionHeading(R.string.ui_system_modules))
        systemModules.addView(moduleGrid(listOf(
            ModuleTile(R.string.ui_workbench, R.drawable.ic_ui_network, "workbench"))))
        contents.addView(systemModules)
        addDivider(contents, 28)
        val components = vertical().apply { tag = "home:components" }
        components.addView(sectionHeading(R.string.ui_components))
        homeComponentsHost = vertical().also {
            it.addView(moduleGrid(listOf(ModuleTile(R.string.ui_inspiration, R.drawable.ic_ui_lightbulb, "inspiration", manifestTitle = "灵感生成（测试用）"))))
            components.addView(it)
        }
        contents.addView(components)
    }

    private fun refreshAuthoredComponents() {
        val preview = navigation.last() == "module_preview"
        val target = (if (preview) authoredComponentsHost else homeComponentsHost) ?: return
        val scope = authenticatedUiScope(owner.snapshot())
        if (!pendingAuthoredLists.add(target)) return
        owner.requestModule("component_pages", "list", JSONObject()) { result, _ ->
            pendingAuthoredLists.remove(target)
            if (isDestroyed || navigation.lastOrNull() != (if (preview) "module_preview" else "home") ||
                (if (preview) authoredComponentsHost else homeComponentsHost) !== target || result == null) return@requestModule
            val items = result.optJSONArray("components") ?: return@requestModule
            target.removeAllViews()
            authoredComponentTitles.clear()
            val tiles = mutableListOf(ModuleTile(R.string.ui_inspiration, R.drawable.ic_ui_lightbulb, "inspiration", manifestTitle = "灵感生成（测试用）"))
            for (index in 0 until items.length()) {
                val item = items.optJSONObject(index) ?: continue
                val manifest = item.optJSONObject("published_manifest") ?: continue
                val id = item.optString("component_id")
                if (!isAuthoredComponentRoute("component:$id")) continue
                val name = manifest.optString("title")
                authoredComponentTitles[id] = name
                val icon = authoredComponentIcon(manifest)
                if (preview) {
                    target.addView(horizontal().apply {
                        gravity = Gravity.CENTER_VERTICAL
                        setPadding(0, gap(12), 0, gap(12))
                        tag = "component:preview:$id"
                        addView(ImageView(this@MainActivity).apply {
                            setImageResource(icon); imageTintList = ColorStateList.valueOf(Palette.accent)
                            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
                        }, LinearLayout.LayoutParams(dp(displayProfile.headingIcon), dp(displayProfile.headingIcon)).apply { marginEnd = gap(12) })
                        addView(label(R.string.ui_components, 16f, true).apply { text = name },
                            LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
                    })
                    addDivider(target)
                } else tiles.add(ModuleTile(R.string.ui_components, icon, "component:$id", manifestTitle = name))
                if (id == "user.journal" && preview) {
                    target.addView(commandButton(R.string.ui_components, R.drawable.ic_ui_refresh, false).apply {
                        text = "升级日志文件存储"
                        tag = "component:upgrade-journal"
                        setOnClickListener {
                            if (scope == null || scope != authenticatedUiScope(owner.snapshot()) ||
                                navigation.lastOrNull() != "module_preview" || authoredComponentsHost !== target) return@setOnClickListener
                            AlertDialog.Builder(this@MainActivity).setTitle("升级日志文件存储？")
                                .setMessage("将启用此版本的日志页面并关闭旧日志现场，未保存的页面编辑将丢失。原定制草稿、旧发布材料和旧缓存均保留，不会跨页面来源迁移缓存。新正文保存在 AI 文件夹 / beichendata / 日志。")
                                .setNegativeButton("取消", null).setPositiveButton("确认升级") { _, _ ->
                                    if (isDestroyed || scope != authenticatedUiScope(owner.snapshot()) ||
                                        navigation.lastOrNull() != "module_preview" || authoredComponentsHost !== target) return@setPositiveButton
                                    isEnabled = false
                                    owner.upgradeJournalComponent(item.optLong("revision")) { _, error ->
                                        isEnabled = true
                                        if (error == null && !isDestroyed) {
                                            // The owner has disposed the old origin. Do not reuse its cached native page.
                                            pages.remove("component:user.journal")?.let { contentHost.removeView(it.view) }
                                        }
                                        if (!isDestroyed) AlertDialog.Builder(this@MainActivity)
                                            .setMessage(if (error == null) "日志页面已升级。请从主页打开日志，并确认原 AI 文件夹。旧缓存没有自动迁移。"
                                                else "日志升级未确认（$error）。请刷新组件列表检查，不要重复提交。")
                                            .setPositiveButton("确定", null).show()
                                        refreshAuthoredComponents()
                                    }
                                }.show()
                        }
                    })
                }
            }
            if (!preview) target.addView(moduleGrid(tiles))
        }
    }

    private fun isAuthoredComponentRoute(route: String) =
        Regex("component:user\\.[a-z][a-z0-9_]{0,47}(?:\\.[a-z][a-z0-9_]{0,47}){0,3}").matches(route)

    private fun authoredComponentIcon(manifest: JSONObject): Int = when (manifest.optString("icon", "file")) {
        "notebook" -> R.drawable.ic_ui_notebook
        "lightbulb" -> R.drawable.ic_ui_lightbulb
        "calendar" -> R.drawable.ic_ui_calendar
        "check" -> R.drawable.ic_ui_check
        "layers" -> R.drawable.ic_ui_layers
        else -> R.drawable.ic_ui_file_text
    }

    private fun buildFrameworkSettings(parent: LinearLayout) {
        fun group(title: Int, first: Boolean = false, rows: (LinearLayout) -> Unit) {
            parent.addView(settingsSectionHeading(title, first))
            parent.addView(SettingsLayout.NavigationGroup(this, displayProfile).also(rows))
        }
        group(R.string.ui_presentation_device, first = true) { contents ->
            addSetting(contents, R.string.ui_quick_add_tile, R.drawable.ic_category_chat,
                R.string.ui_quick_add_tile, "quick-conversation", onOpen = {
                    QuickConversationTile.requestAdd(this@MainActivity)
                }).also { (it.parent?.parent as? View)?.tag = "settings:quick-conversation" }
            addSetting(contents, R.string.ui_quick_appearance, R.drawable.ic_ui_sliders,
                R.string.ui_quick_appearance, "quick-appearance", onOpen = {
                    QuickConversationAppearance.showSettings(this@MainActivity, displayProfile)
                }).also { (it.parent?.parent as? View)?.tag = "settings:quick-appearance" }
            appearanceValue = addSetting(contents, R.string.ui_appearance, R.drawable.ic_ui_sliders,
                R.string.ui_display_size, "appearance").apply {
                text = getString(R.string.ui_display_size_summary, displayProfile.percent)
            }
            addSetting(contents, R.string.ui_device_permissions, R.drawable.ic_ui_shield, R.string.ui_device_permissions_summary, "device")
            backgroundSummary = addSetting(contents, R.string.ui_background, R.drawable.ic_ui_clock,
                R.string.ui_background_permission_summary, "background")
        }
        refreshBackgroundStatus()
        group(R.string.ui_modules_components) { contents ->
            addSetting(contents, R.string.ui_workbench, R.drawable.ic_ui_network, R.string.ui_workbench_runtime, "workbench")
            addSetting(contents, R.string.ui_workspaces, R.drawable.ic_ui_network, R.string.ui_workspaces_summary, "workspaces")
            addSetting(contents, R.string.ui_module_preview, R.drawable.ic_ui_layers,
                R.string.ui_module_preview_summary, "module_preview")
        }
        group(R.string.ui_application) { contents ->
            addSetting(contents, R.string.ui_sticker_library_title, R.drawable.ic_ui_layers,
                R.string.ui_sticker_library_summary, "framework_stickers")
            addSetting(contents, R.string.ui_storage, R.drawable.ic_ui_layers, R.string.ui_storage_summary, "storage")
            addSetting(contents, R.string.ui_errors_diagnostics, R.drawable.ic_ui_info,
                R.string.ui_logs_retention, "diagnostics").apply { tag = "settings:diagnostics" }
            addSetting(contents, R.string.ui_about, R.drawable.ic_ui_info, R.string.app_name, "about")
        }
    }

    private fun buildModulePreview(contents: LinearLayout) {
        fun item(title: Int, summary: Int, icon: Int, tint: Int) {
            val row = horizontal().apply {
                gravity = Gravity.TOP
                setPadding(0, gap(12), 0, gap(12))
                isClickable = false
            }
            row.addView(ImageView(this).apply {
                setImageResource(icon)
                imageTintList = ColorStateList.valueOf(tint)
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            }, LinearLayout.LayoutParams(dp(displayProfile.headingIcon), dp(displayProfile.headingIcon)).apply {
                marginEnd = gap(12)
            })
            row.addView(vertical().apply {
                addView(label(title, 16f, true))
                addView(label(summary, 14f).apply {
                    setTextColor(Palette.muted)
                    setPadding(0, gap(4), 0, 0)
                })
            }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            contents.addView(row)
            addDivider(contents)
        }
        contents.addView(sectionHeading(R.string.ui_module_preview_modules))
        item(R.string.ui_workbench, R.string.ui_module_preview_workbench, R.drawable.ic_ui_network, 0xff2f608c.toInt())
        item(R.string.ui_planning, R.string.ui_module_preview_planning, R.drawable.ic_ui_calendar, Palette.accent)
        contents.addView(sectionHeading(R.string.ui_components))
        item(R.string.ui_inspiration, R.string.ui_module_preview_inspiration, R.drawable.ic_ui_lightbulb, 0xff8a570d.toInt())
        authoredComponentsHost = vertical().also { contents.addView(it) }
    }

    @Suppress("DEPRECATION")
    private fun launchDiagnosticExport(startup: Boolean = false) {
        try {
            startActivityForResult(Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
                addCategory(Intent.CATEGORY_OPENABLE); type = "application/zip"
                val prefix = if (startup) "yichen-startup" else "yichen-debug"
                putExtra(Intent.EXTRA_TITLE, "$prefix-${java.time.LocalDate.now()}.zip")
            }, if (startup) STARTUP_DIAGNOSTIC_EXPORT_REQUEST else DIAGNOSTIC_EXPORT_REQUEST)
        } catch (_: Exception) {
            android.widget.Toast.makeText(this, R.string.ui_logs_export_failed, android.widget.Toast.LENGTH_LONG).show()
        }
    }

    private fun buildDiagnosticsSettings(contents: LinearLayout) {
        contents.addView(Switch(this).apply {
            tag = "diagnostics:xingshi-cloud-detail-debug"
            isSaveEnabled = false
            text = getString(R.string.ui_xingshi_detail_debug)
            SettingsLayout.text(this, displayProfile, 14)
            minimumHeight = dp(displayProfile.touchTarget)
            setPadding(gap(8), gap(8), gap(8), gap(8))
            isChecked = MobileDiagnosticLog.isXingshiDetailDebugEnabled()
            setOnCheckedChangeListener { _, enabled -> MobileDiagnosticLog.setXingshiDetailDebugEnabled(enabled) }
        }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        contents.addView(sectionHeading(R.string.ui_logs_export))
        contents.addView(commandButton(R.string.ui_logs_export, R.drawable.ic_ui_info, false).apply {
            tag = "diagnostics:export"
            setOnClickListener { launchDiagnosticExport() }
        })
    }

    private fun buildAppearance(contents: LinearLayout) {
        contents.addView(label(R.string.ui_display_size, 17f, true))
        contents.addView(label(R.string.ui_display_size_summary, 13f).apply {
            tag = "display:summary"
            text = getString(R.string.ui_display_size_summary, displayProfile.percent)
            setTextColor(Palette.muted)
            setPadding(0, gap(6), 0, gap(16))
        })
        val choices = RadioGroup(this).apply {
            tag = "display:profiles"
            orientation = RadioGroup.VERTICAL
        }
        UiDisplayProfile.supported.forEach { percent ->
            choices.addView(RadioButton(this).apply {
                id = View.generateViewId()
                tag = "display:profile:$percent"
                text = getString(R.string.ui_display_percent, percent)
                textSize = displayProfile.font(15)
                setTextColor(Palette.ink)
                buttonTintList = ColorStateList.valueOf(Palette.accent)
                minimumHeight = dp(displayProfile.touchTarget)
                setPadding(gap(8), gap(8), gap(12), gap(8))
                isChecked = percent == displayProfile.percent
                isSaveEnabled = false
            }, RadioGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        choices.setOnCheckedChangeListener { group, checkedId ->
            val choice = group.findViewById<RadioButton>(checkedId) ?: return@setOnCheckedChangeListener
            val percent = choice.tag.toString().substringAfterLast(':').toInt()
            if (percent != displayProfile.percent && !owner.setDisplayProfile(percent)) {
                val previous = (0 until group.childCount).map { group.getChildAt(it) }
                    .filterIsInstance<RadioButton>().firstOrNull { it.tag == "display:profile:${displayProfile.percent}" }
                previous?.let { group.check(it.id) }
            }
        }
        contents.addView(choices)
        chatBackground?.addSettings(contents, displayProfile)
        chatAppearance?.addSettings(contents, displayProfile)
        contents.addView(SettingsActionRow(this, displayProfile).apply {
            setPadding(0, gap(12), 0, 0)
            addView(commandButton(R.string.ui_settings_restore_defaults, R.drawable.ic_ui_refresh, false).apply {
                tag = "display:restore"
                setOnClickListener { confirmAppearanceRestore() }
            })
        })
    }

    private fun confirmAppearanceRestore() {
        val source = owner.chatBackgroundBinding() ?: return
        AlertDialog.Builder(this).setTitle(R.string.ui_settings_restore_defaults)
            .setMessage(R.string.ui_appearance_restore_confirm)
            .setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(R.string.ui_settings_restore_defaults) { _, _ ->
                if (isFinishing || isDestroyed || navigation.lastOrNull() != "appearance" ||
                    !source.matches(owner.chatBackgroundBinding())) return@setPositiveButton
                val appearance = chatAppearance?.restoreDefaults(source) == true
                val background = chatBackground?.restoreDefaults(source) == true
                val size = displayProfile.percent == UiDisplayProfile.DEFAULT_PERCENT ||
                    (source.matches(owner.chatBackgroundBinding()) && owner.setDisplayProfile(UiDisplayProfile.DEFAULT_PERCENT))
                android.widget.Toast.makeText(this,
                    if (appearance && background && size) R.string.ui_appearance_restore_done else R.string.ui_appearance_restore_failed,
                    android.widget.Toast.LENGTH_SHORT).show()
            }.show().also { SettingsLayout.dialog(it, displayProfile) }
    }

    private fun legacyPetEnabled() = getSharedPreferences("mobile_pet_presentation", MODE_PRIVATE)
        .getBoolean("enabled", false)

    private fun petEnabled() = petController?.enabled() == true

    private fun buildPetPage(contents: LinearLayout) {
        pixelAppearance?.addSettings(contents, displayProfile)
        contents.addView(label(R.string.ui_pet_appearance, 17f, true))
        avatarPet = MobilePetView(this).apply {
            setDisplayProfile(displayProfile)
            setPresentationEnabled(petEnabled())
        }.also {
            contents.addView(it, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(192)))
            petController?.attachPreview(it)
        }
        petController?.addSettings(contents, displayProfile)
    }

    private fun updatePetVisibility(state: HubUiState? = null) {
        val identity = state?.identity ?: owner.currentIdentity()
        val unlocked = identity.optBoolean("authenticated") && identity.optBoolean("formal_ready")
        petController?.setVisibility(activityForeground,
            unlocked && navigation.last() == CHAT && !drawerOpen && !remoteWorkspaceSelected(),
            unlocked && navigation.last() == "avatar" && !drawerOpen)
        pixelAppearance?.setVisibility(activityForeground,
            unlocked && navigation.last() == "avatar" && !drawerOpen)
    }

    private fun renderPet(state: HubUiState) {
        updatePetVisibility(state)
        val scope = state.identity.optString("auth_session_id").takeIf {
            state.identity.optBoolean("authenticated") && state.identity.optBoolean("formal_ready")
        }.orEmpty()
        val session = state.selectedConversation.sessionId
        if (petProjectionScope != scope || petProjectionSession != session) {
            emptyPet?.clearReply()
            avatarPet?.clearReply()
            petProjectionScope = scope
            petProjectionSession = session
        }
        petReplyConsumer.accept(state.petReply, session, scope,
            petController?.inAppEnabled() == true && activityForeground && navigation.last() == CHAT && !drawerOpen && !remoteWorkspaceSelected(),
            SystemClock.elapsedRealtime())?.let { emptyPet?.showReply(it) }
    }

    private fun sequenceScope(state: HubUiState) = memoryScope(state)

    private fun authenticatedUiScope(state: HubUiState) = authenticatedIdentityScope(state.identity)

    private fun refreshBackgroundStatus() {
        val exact = if (owner.automaticExactAccessGranted()) R.string.ui_schedule_exact_granted else R.string.ui_schedule_exact_required
        backgroundExactStatus?.setText(exact)
        val notification = owner.completionPermissionLabel()
        backgroundNotificationStatus?.text = notification
        backgroundSummary?.text = getString(R.string.ui_background_permission_summary, getString(exact), notification)
    }

    private fun identityNickname(identity: JSONObject): String =
        personalProfile?.values()?.nickname?.takeIf { identity.optBoolean("authenticated") && it.isNotBlank() }
            ?: identity.optString("display_name")

    private fun memoryScope(state: HubUiState) = state.identity.takeIf {
        it.optBoolean("authenticated") && it.optBoolean("formal_ready") && !it.optBoolean("native_identity_unknown")
    }?.optString("auth_session_id")?.takeIf { it.isNotBlank() }

    private fun memeScope(state: HubUiState) = memoryScope(state)?.let { "$it|${state.identity.optLong("generation")}" }

    private fun frameworkStickerScope(state: HubUiState): String? = state.identity.takeIf {
        it.optBoolean("authenticated") && it.optBoolean("formal_ready") && !it.optBoolean("native_identity_unknown")
    }?.optString("auth_session_id")?.takeIf { it.isNotBlank() }?.let { "$it|${state.identity.optLong("generation")}" }

    private fun identityStatusResource(state: HubUiState): Int = when {
        state.identity.optBoolean("native_identity_unknown") ||
            (state.identity.optBoolean("authenticated") && !state.identity.optBoolean("formal_ready")) -> R.string.ui_identity_native_unavailable
        state.identityBusy -> R.string.ui_identity_wait
        memoryScope(state) != null -> R.string.ui_identity_ready
        else -> R.string.ui_identity_locked
    }

    private fun emptyShortcutPage(state: HubUiState): String? = when {
        state.identityBusy -> null
        memoryScope(state) == null -> "identity"
        !state.ready && owner.missingPrimaryModelBinding() -> "model"
        else -> null
    }

    private fun buildUnavailable(contents: LinearLayout, key: String) {
        val icon = when (key) {
            "inspiration" -> R.drawable.ic_ui_lightbulb
            "planning" -> R.drawable.ic_ui_calendar
            "persona", "avatar" -> R.drawable.ic_ui_user
            "voice", "device_voice" -> R.drawable.ic_ui_volume
            "skill" -> R.drawable.ic_ui_sparkles
            "device", "experimental_core" -> R.drawable.ic_ui_shield
            "appearance" -> R.drawable.ic_ui_sliders
            "workspaces", "workbench" -> R.drawable.ic_ui_network
            "background", "automation", "experimental_auto" -> R.drawable.ic_ui_clock
            "about" -> R.drawable.ic_ui_info
            else -> R.drawable.ic_ui_layers
        }
        val summary = horizontal().apply {
            tag = "unavailable:$key"
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, gap(6), 0, gap(12))
        }
        summary.addView(moduleIcon(icon, Palette.neutralSoft, Palette.muted, displayProfile.avatarGlyph),
            LinearLayout.LayoutParams(dp(displayProfile.avatarBox), dp(displayProfile.avatarBox)))
        val text = vertical().apply { setPadding(gap(16), 0, 0, 0) }
        text.addView(label(pageTitle(key), 17f, true))
        text.addView(label(R.string.ui_unavailable, 14f).apply {
            setTextColor(Palette.muted)
            setPadding(0, gap(6), 0, 0)
        })
        summary.addView(text, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        contents.addView(summary)
    }

    private fun userSummary(withSettings: Boolean): LinearLayout {
        val row = horizontal().apply { gravity = Gravity.CENTER_VERTICAL }
        val personal = horizontal().apply {
            tag = if (withSettings) "drawer:profile" else "home:profile"
            gravity = Gravity.CENTER_VERTICAL; minimumHeight = dp(displayProfile.touchTarget)
            contentDescription = getString(R.string.ui_personal_profile); tooltipText = contentDescription
            background = touchBackground(Color.TRANSPARENT); isFocusable = true
            setOnClickListener { navigate("personal") }
        }
        val avatarSize = minOf(displayProfile.avatarBox, 40)
        personal.addView(ImageView(this).apply {
            setImageResource(R.drawable.ic_ui_user)
            setPadding(dp(9), dp(9), dp(9), dp(9))
            scaleType = ImageView.ScaleType.CENTER_CROP
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Palette.neutralSoft) }
            clipToOutline = true
            personalAvatarViews.add(this)
            if (withSettings) { drawerPersonalIcon = this; drawerAvatar = this }
        }, LinearLayout.LayoutParams(dp(avatarSize), dp(avatarSize)))
        val labels = vertical().apply {
            setPadding(gap(10), 0, gap(4), 0)
            if (withSettings) drawerPersonalLabels = this
        }
        labels.addView(label(R.string.ui_user, 16f, true).apply {
            text = personalProfile?.values()?.nickname?.takeIf { it.isNotBlank() }
                ?: owner.currentIdentity().optString("display_name").takeIf { it.isNotBlank() && it != "null" }
                ?: getString(R.string.ui_identity)
            maxLines = 1; ellipsize = TextUtils.TruncateAt.END
            personalNameViews.add(this)
            if (withSettings) drawerPersonalName = this
        })
        labels.addView(label(R.string.ui_profile_unavailable, 13f).apply {
            text = owner.currentIdentity().optString("account_name").takeIf { it.isNotBlank() && it != "null" }
                ?: getString(R.string.ui_identity_locked)
            setTextColor(Palette.muted)
            setPadding(0, gap(3), 0, 0)
            if (withSettings) { drawerPersonalAccount = this; maxLines = 1; ellipsize = TextUtils.TruncateAt.END }
        })
        personal.addView(labels, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        if (!withSettings) {
            row.addView(personal, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            return row
        }
        val planning = iconButton(R.drawable.ic_ui_calendar, R.string.ui_planning_summary).apply {
            tag = "drawer:planning-navigation"
            drawerPlanningShortcut = this
            setOnClickListener { showDrawerPlanningMenu(this) }
        }
        val settings = iconButton(R.drawable.ic_ui_settings, R.string.ui_open_settings).apply {
            tag = "drawer:settings"
            setOnClickListener { openSettings(true) }
        }
        val dateWeather = TextView(this).apply {
            tag = "drawer:date-weather"; drawerDateWeather = this
            textSize = displayProfile.font(13); letterSpacing = 0f; setTextColor(Palette.muted)
            gravity = Gravity.START or Gravity.CENTER_VERTICAL
            setPadding(gap(4), 0, gap(4), 0); minimumHeight = dp(displayProfile.touchTarget)
            maxLines = 3; ellipsize = TextUtils.TruncateAt.END
            contentDescription = "日期与天气"; tooltipText = "天气选项"
            background = touchBackground(Color.TRANSPARENT); isFocusable = true
            setOnClickListener { personalWeather?.configure() }
        }
        val refresh = Button(this).apply {
            tag = "drawer:weather-refresh"; drawerWeatherRefresh = this
            text = "刷新天气"; contentDescription = "刷新天气"; tooltipText = contentDescription
            SettingsLayout.command(this, displayProfile, role = UiSemantics.CommandRole.SECONDARY)
            background = touchBackground(Color.TRANSPARENT)
            setOnClickListener { personalWeather?.refreshExplicit() }
        }
        return DrawerPersonalHeader(this, displayProfile, personal, dateWeather, planning, refresh, settings).also {
            drawerPersonalDetails = it.details
        }
    }

    private fun updatePersonalSummary() {
        if (isDestroyed) return
        val value = personalProfile?.values()
        val name = value?.nickname?.takeIf { it.isNotBlank() }
            ?: owner.currentIdentity().optString("display_name").takeIf { it.isNotBlank() && it != "null" }
            ?: getString(R.string.ui_identity)
        personalNameViews.forEach { if (it.text.toString() != name) it.text = name }
        updateChatIdentityPresentation()
        if (value?.avatar != drawerAvatarValue) {
            personalAvatarViews.forEach { it.setImageBitmap(null) }
            drawerAvatarBitmap?.recycle(); drawerAvatarValue = value?.avatar
            drawerAvatarBitmap = MobilePersonaAvatarPicker.preview(value?.avatar)
        }
        personalAvatarViews.forEach { image ->
            val bitmap = drawerAvatarBitmap
            if (bitmap == null) { image.setPadding(dp(9), dp(9), dp(9), dp(9)); image.setImageResource(R.drawable.ic_ui_user) }
            else { image.setPadding(0, 0, 0, 0); image.setImageBitmap(bitmap) }
        }
        val today = LocalDate.now()
        val date = today.format(java.time.format.DateTimeFormatter.ofPattern("M/d", java.util.Locale.CHINA))
        val weekday = today.format(java.time.format.DateTimeFormatter.ofPattern("EEE", java.util.Locale.CHINA))
        val snapshot = personalWeather?.snapshot()
        val summary = personalWeather?.summary().orEmpty()
        val weather = when {
            snapshot?.optString("status") in setOf("off", "permission_required") -> ""
            snapshot?.optString("refreshStatus") == "loading" -> summary.ifBlank { "正在获取天气" }
            snapshot?.optString("refreshStatus") == "failed" -> summary.ifBlank { "未能获取天气信息" }
            else -> summary
        }
        drawerDateWeather?.apply {
            text = "$date\n$weekday" + if (weather.isBlank()) "" else "\n$weather"
            contentDescription = "$date $weekday" + if (weather.isBlank()) "" else " $weather"
        }
        drawerWeatherRefresh?.isEnabled = personalWeather?.canRefreshExplicit() == true
    }

    internal fun updatePlanningHeader(value: JSONObject) {
        planningCreateButton?.apply {
            contentDescription = value.optString("title").takeIf { it.isNotBlank() } ?: "新建日程"
            tooltipText = contentDescription
        }
    }

    internal fun updateInspirationHeader(value: JSONObject) {
        val page = pages["inspiration"]?.view ?: return
        val navigation = page.findViewWithTag<HorizontalScrollView>("inspiration:navigation") ?: return
        page.findViewWithTag<TextView>("inspiration:title")?.visibility = View.GONE
        navigation.visibility = View.VISIBLE
        val selected = value.optString("selectedStage")
        val stages = value.optJSONArray("stages") ?: return
        var selectedButton: View? = null
        repeat(stages.length()) { index ->
            val stage = stages.getJSONObject(index)
            page.findViewWithTag<Button>("inspiration:stage:${stage.getString("id")}")?.apply {
                isEnabled = stage.getBoolean("enabled")
                isSelected = stage.getString("id") == selected
                setTextColor(if (isSelected) Palette.accent else Palette.muted)
                setTypeface(null, if (isSelected) Typeface.BOLD else Typeface.NORMAL)
                if (isSelected) selectedButton = this
            }
        }
        selectedButton?.let { button -> navigation.post { button.requestRectangleOnScreen(
            android.graphics.Rect(0, 0, button.width, button.height), true) } }
    }

    internal fun planningWeatherSnapshot(from: LocalDate = LocalDate.now(), through: LocalDate = from.plusDays(7)): JSONObject =
        personalWeather?.snapshot(from, through) ?: JSONObject()
    internal fun loadPlanningWeatherRange(from: LocalDate, through: LocalDate) { personalWeather?.loadRange(from, through) }
    internal fun refreshPlanningWeather() { personalWeather?.refreshExplicit() }
    internal fun openCalendarWeather() { personalWeather?.calendarOpened() }
    internal fun personalWeatherSummary(session: String): String? =
        personalWeather?.takeIf { personalContextScope?.session == session }?.summary()
            ?.takeIf { it.isNotBlank() }?.let { "$it (Open-Meteo)" }

    internal fun pickPlanningColor(initial: Int, current: () -> Boolean, reply: (Int?) -> Unit): AlertDialog =
        MobileColorPicker.show(this, displayProfile, "分类颜色", initial, current, reply)

    internal fun openPlanningAnalysisConversation() {
        if (isDestroyed || isFinishing) return
        closeDrawer(); navigation.clear(); navigation.add(CHAT)
        showTopPage(); render(owner.snapshot())
    }

    internal fun planningAnalysisVisible() = activityForeground && !isDestroyed && !isFinishing &&
        !drawerOpen && navigation.lastOrNull() == "planning"

    internal fun journalVisible() = activityForeground && !isDestroyed && !isFinishing &&
        !drawerOpen && navigation.lastOrNull() == "component:user.journal"

    private var journalExpanded = false
    internal fun expandJournalReader(active: Boolean) {
        if (active && !journalVisible() || journalExpanded == active) return
        journalExpanded = active
        val page = pages["component:user.journal"]?.view as? ViewGroup
        page?.findViewWithTag<View>("journal:header")?.visibility = if (active) View.GONE else View.VISIBLE
        window.insetsController?.let {
            if (active) { it.systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                it.hide(WindowInsets.Type.systemBars())
            } else it.show(WindowInsets.Type.systemBars())
        }
    }

    private fun moduleGrid(tiles: List<ModuleTile>): View {
        val grid = vertical()
        val columns = if (resources.configuration.screenWidthDp >= 420) 4 else 3
        tiles.chunked(columns).forEach { chunk ->
            val row = horizontal()
            chunk.forEach { tile ->
                val title = tile.manifestTitle ?: getString(tile.title)
                val componentId = tile.page?.takeIf(::isAuthoredComponentRoute)?.removePrefix("component:")
                val cell = vertical().apply {
                    gravity = Gravity.CENTER_HORIZONTAL
                    minimumHeight = dp(displayProfile.moduleTileMin)
                    setPadding(gap(4), gap(10), gap(4), gap(8))
                    if (tile.page != null) {
                        contentDescription = title
                        if (componentId != null) tag = "component:open:$componentId"
                        background = touchBackground(Color.TRANSPARENT)
                        isFocusable = true
                        setOnClickListener {
                            navigate(tile.page)
                            tile.planningView?.let { owner.componentSurface("planning", displayProfile.percent, this@MainActivity).openPlanningView(it) }
                        }
                    }
                }
                val category = NavigationCategory.forRoute(tile.page)
                cell.addView(moduleIcon(tile.icon, category.surface, category.ink, displayProfile.homeGlyph),
                    LinearLayout.LayoutParams(dp(displayProfile.homeIconBox), dp(displayProfile.homeIconBox)))
                cell.addView(label(tile.title, 14f).apply {
                    text = title
                    gravity = Gravity.CENTER
                    setPadding(0, gap(9), 0, 0)
                }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
                if (tile.page != "planning" && componentId == null) cell.addView(label(R.string.ui_unavailable, 12f).apply {
                    if (tile.page == "inspiration") text = "按列表生成内容"
                    if (tile.page == "workbench") setText(R.string.ui_workbench_entry_summary)
                    if (tile.page == "avatar") setText(R.string.ui_pet_name)
                    gravity = Gravity.CENTER
                    setTextColor(Palette.muted)
                    setPadding(0, gap(4), 0, 0)
                }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
                row.addView(cell, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            }
            repeat(columns - chunk.size) { row.addView(View(this), LinearLayout.LayoutParams(0, 1, 1f)) }
            grid.addView(row)
        }
        return grid
    }

    private fun settingsSectionHeading(resource: Int, first: Boolean = false): TextView =
        SettingsLayout.navigationLabel(this, resource, displayProfile.settingsNavigation.sectionTitleSp, heading = true).apply {
            setPadding(0, gap(if (first) 8 else 12), 0, gap(6))
        }

    private fun addSetting(parent: LinearLayout, title: Int, icon: Int, summary: Int, page: String,
        onOpen: (() -> Unit)? = null, rowKey: String? = null): TextView {
        val row = horizontal().apply {
            tag = "setting:$page"
            if (rowKey != null) tag = "setting:$rowKey"
            gravity = Gravity.CENTER_VERTICAL
            minimumHeight = dp(maxOf(displayProfile.touchTarget, displayProfile.settingsRowMin))
            setPadding(0, gap(6), 0, gap(6))
            background = touchBackground(Color.TRANSPARENT)
            isFocusable = true
            setOnClickListener { if (onOpen != null) onOpen() else navigate(page) }
        }
        val category = NavigationCategory.forRoute(page)
        row.addView(ImageView(this).apply {
            setImageResource(NavigationCategory.iconForRoute(page, icon))
            imageTintList = ColorStateList.valueOf(category.ink)
            scaleType = ImageView.ScaleType.CENTER_INSIDE
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        }, LinearLayout.LayoutParams(dp(displayProfile.headingIcon), dp(displayProfile.headingIcon)))
        val typography = displayProfile.settingsNavigation
        val labels = vertical().apply { setPaddingRelative(gap(12), 0, gap(8), 0) }
        labels.addView(SettingsLayout.navigationLabel(this, title, typography.entrySp))
        val value = SettingsLayout.navigationLabel(this, summary, typography.summarySp).apply {
            setTextColor(Palette.muted)
            setPadding(0, gap(3), 0, 0)
            if (title == summary) visibility = View.GONE
        }
        labels.addView(value)
        row.addView(labels, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        row.addView(ImageView(this).apply {
            setImageResource(R.drawable.ic_ui_chevron_right)
            imageTintList = ColorStateList.valueOf(Palette.muted)
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        }, LinearLayout.LayoutParams(dp(displayProfile.chevron), dp(displayProfile.chevron)))
        if (parent is SettingsLayout.NavigationGroup) parent.addRow(row) else {
            parent.addView(row)
            addDivider(parent)
        }
        return value
    }

    private fun pageTitle(key: String): Int = when (key) {
        "home" -> R.string.ui_home
        "settings" -> R.string.ui_settings
        "framework" -> R.string.ui_framework
        "framework_stickers" -> R.string.ui_sticker_library
        "module_preview" -> R.string.ui_module_preview
        "diagnostics" -> R.string.ui_errors_diagnostics
        "beichen" -> R.string.hub_title
        BEICHEN_TOKEN_USAGE -> R.string.ui_beichen_usage_title
        "furnace" -> R.string.ui_furnace
        "model" -> R.string.ui_beichen_channels
        "memory" -> R.string.ui_memory
        "cognition_backup" -> R.string.ui_cognition_backup_title
        "memory_browser" -> when (memoryBrowserDataset) {
            "event_records" -> R.string.ui_memory_events
            "cognition_records" -> R.string.ui_memory_cognition_read_only
            "temporary_knowledge" -> R.string.ui_memory_knowledge_read_only
            "weekly_journals" -> R.string.ui_memory_weekly_read_only
            "monthly_journals" -> R.string.ui_memory_monthly_read_only
            "yearly_journals" -> R.string.ui_memory_yearly_read_only
            else -> R.string.ui_memory_library
        }
        "memory_maintenance" -> R.string.ui_memory_maintenance_title
        "skill" -> R.string.ui_sequence_title
        "automation" -> R.string.ui_automation
        "experiments" -> R.string.ui_experiments
        "experimental_auto" -> R.string.ui_auto_organize
        "experimental_core" -> R.string.ui_core_eligibility
        "identity" -> R.string.ui_identity
        "personal" -> R.string.ui_personal_profile
        "persona" -> R.string.ui_persona
        "memes" -> R.string.ui_meme_library
        "runtime_policy" -> R.string.ui_policy_title
        "notebook" -> R.string.ui_notebook_read_title
        "voice" -> R.string.ui_voice_models
        "device_voice" -> R.string.ui_device_voice
        "inspiration" -> R.string.ui_inspiration
        "appearance" -> R.string.ui_appearance
        "device" -> R.string.ui_device_permissions
        "background" -> R.string.ui_background
        "planning" -> R.string.ui_planning
        "workspaces" -> R.string.ui_workspaces
        "workbench" -> R.string.ui_workbench
        "avatar" -> R.string.ui_avatar
        "storage" -> R.string.ui_storage
        "social_directory" -> R.string.ui_social_directory_title
        "social_governance" -> R.string.ui_social_title
        else -> if (isAuthoredComponentRoute(key)) R.string.ui_components else R.string.ui_about
    }

    private fun historyHeaderHeight() = if (historyLoadButton.visibility == View.VISIBLE) historyLoadButton.height else 0

    private fun render(state: HubUiState) {
        if (isDestroyed || rebuildingDisplay) return
        personalContextScope = workModeIdentityScope(state)
        val renderStarted = android.os.SystemClock.elapsedRealtime()
        microphoneSettingsPrompt?.let { (dialog, current) -> if (!current()) dialog.dismiss() }
        owner.setConversationDebugVisible(activityForeground && navigation.last() == CHAT && !drawerOpen && !remoteWorkspaceSelected())
        renderPet(state)
        skillPage?.project(sequenceScope(state))
        personaPage?.project(sequenceScope(state))
        memeLibraryPage?.project(memeScope(state))
        memeLibraryPage?.setForeground(activityForeground && navigation.last() == "memes")
        memeLibrary?.refresh()
        frameworkStickerPage?.project(frameworkStickerScope(state))
        frameworkStickerPage?.setForeground(activityForeground && navigation.last() == "framework_stickers")
        frameworkStickerImages?.refresh(); frameworkStickerPanel?.refresh()
        updateMemeChatVisibility()
        storageDetailsPage?.project(state.identity)
        storageDetailsPage?.setForeground(activityForeground && navigation.last() == "storage")
        runtimePolicyPage?.project(sequenceScope(state))
        runtimePolicyPage?.setForeground(activityForeground && navigation.last() == "runtime_policy")
        notebookPage?.setReadBlocked(state.formalLibraryReadBlocked)
        notebookPage?.project(sequenceScope(state))
        notebookPage?.setForeground(activityForeground && navigation.last() == "notebook")
        speechSettingsPage?.project(memoryScope(state))
        speechSettingsPage?.setForeground(activityForeground && navigation.last() in setOf("voice", "device_voice"))
        speechSettingsPage?.refreshNativeWake()
        wakeAudioPicker?.refresh()
        ttsVoicePicker?.refresh()
        chatBackground?.refresh()
        petController?.refresh()
        chatAppearance?.refresh()
        personalProfile?.refresh()
        personalProfilePage?.project()
        personaAvatarPicker?.refresh()
        personalWeather?.sync()
        updatePersonalSummary()
        automaticTasksPage?.project(memoryScope(state), state.busy)
        automaticTasksPage?.setForeground(activityForeground && navigation.last() == "automation")
        formalMemoryPage?.project(sequenceScope(state))
        val currentFormalScope = sequenceScope(state)
        val changedFormalHint = formalHintState != state.formalStateHint
        if (formalHintScope != currentFormalScope || formalHintBlocked != state.formalLibraryReadBlocked || changedFormalHint) {
            formalHintScope = currentFormalScope
            formalHintBlocked = state.formalLibraryReadBlocked
            formalHintState = state.formalStateHint
            // Physical demand changes prompt a read; they are not completion receipts.
            val hint = state.formalStateHint?.split(':').takeIf { changedFormalHint }
            formalMemoryPage?.onFormalStateChanged(currentFormalScope,
                hint?.getOrNull(1), hint?.getOrNull(2)?.toLongOrNull())
        }
        formalAutomaticSettingsPage?.setForeground(activityForeground && navigation.last() == "experimental_auto")
        memoryBrowserPage?.setReadBlocked(state.formalLibraryReadBlocked)
        socialDirectoryPage?.setReadBlocked(state.formalLibraryReadBlocked)
        memoryBrowserPage?.project(memoryScope(state))
        socialDirectoryPage?.project(memoryScope(state))
        val libraryTags = listOf("setting:memory_browser", "setting:cognition_backup", "setting:social_directory",
            "setting:social_governance", "setting:notebook") + MemoryBrowserPage.subjectiveDatasets.map {
            "setting:memory_browser:$it"
        }
        for (tag in libraryTags) pages["memory"]?.view?.findViewWithTag<View>(tag)?.apply {
            isEnabled = !state.formalLibraryReadBlocked
            alpha = if (isEnabled) 1f else 0.45f
        }
        socialGovernancePage?.setReadBlocked(state.formalLibraryReadBlocked)
        socialGovernancePage?.project(memoryScope(state))
        memoryMaintenancePage?.project(memoryScope(state).takeIf { it == maintenanceScope })
        val identityScope = authenticatedUiScope(state)
        if (activityForeground && handoffCleanupNotice.announce(identityScope, state.xingshiHandoffCleanupWarning,
                state.xingshiHandoffCleanup?.optString("operation_id"), state.xingshiHandoffCleanup?.optString("code"))) {
            android.widget.Toast.makeText(this, R.string.ui_xingshi_handoff_cleanup_warning, android.widget.Toast.LENGTH_LONG).show()
        }
        if (identityScope != renderedIdentityScope) {
            drawerSearchQuery = ""
            drawerSearchOffset = 0L
            drawerSearchPage = null
            invalidateDrawerSearch()
            renderedIdentityScope = identityScope
            maintenanceCanonicalId = null; maintenanceScope = null
            memoryBrowserDataset = null
            beichenTokenUsagePeriod = BeichenTokenUsagePage.Period.TODAY
            navigation.clear()
            navigation.add(CHAT)
            drawerOpen = false
            modelDraft = null
            clearIdentitySecrets()
            buildContent(state.draft)
        }
        renderIdentityGate(state)
        updateBeichenTokenUsagePage()
        if (identityGate == null && drawerOpen && drawer?.visibility != View.VISIBLE) showDrawer()
        if (state.identity.optBoolean("authenticated") && state.identity.optBoolean("formal_ready") &&
            !state.identity.optBoolean("native_identity_unknown")) {
            deviceAccess.guideIfNeeded()
        } else deviceAccess.invalidate()
        renderCoreSettings(state)
        renderInspiration(state)
        renderWorkbench(state)
        sharedChannelsPage?.connectionChanged()
        renderIdentityPage(state)
        renderCognitionBackupPage(state)
        workbenchRecovery.visibility = if (state.workbenchFeedbackPaused) View.VISIBLE else View.GONE
        workbenchRecovery.isEnabled = memoryScope(state) != null && !state.workbenchBusy
        if (state.displayPercent != displayProfile.percent) {
            rebuildingDisplay = true
            try {
                captureViewState()
                modelForm?.clearSecret()
                activeDialog?.dismiss()
                activeDialog = null
                displayProfile = owner.currentDisplayProfile()
                buildContent(owner.snapshot().draft)
            } finally {
                rebuildingDisplay = false
            }
            render(owner.snapshot())
            return
        }
        composerState = state
        val selectedSessionId = state.selectedConversation.sessionId
        val scope = owner.currentLocalChatMediaScope(selectedSessionId)
        replyComposer?.bindScope(scope)
        val selectedChanged = renderedSessionId != selectedSessionId || replyScope != scope
        if (selectedChanged) {
            ReplyApplicationDialog.close(this)
            replyScope = scope
            renderedSessionId = selectedSessionId
            messages.removeAllViews()
            renderedMessageCount = 0
            renderedMessageOffset = state.messageOffset
            input.setText(state.draft)
            input.setSelection(input.text.length)
            renderedDraft = state.draft
            chatScrollPosition = state.scrollY
            chatFollowBottom = state.followBottom
            conversationScroll.bindConversation(selectedSessionId, chatScrollPosition, chatFollowBottom)
        } else if (renderedDraft != state.draft) {
            val previousDraft = renderedDraft.orEmpty()
            if (state.draft.isEmpty() && previousDraft.isNotEmpty() &&
                input.text.toString() == previousDraft) input.text.clear()
            else if (previousDraft.isEmpty() && state.draft.isNotEmpty() && input.text.isEmpty()) {
                input.setText(state.draft)
                input.setSelection(input.text.length)
            }
            renderedDraft = state.draft
        }
        conversationTitle.text = state.selectedConversation.label
        val modeScope = workModeIdentityScope(state)
        if (workModeScope != modeScope) {
            workModeScope = modeScope
            workModeTitles = emptyMap()
            updateChatAssistantName(null)
            workModeModelSession = null
            workModeModelTitle = null
            workModeRefreshKey = null
            workModeReadSession = null
            workModeChooserRequested = false
            workModeReadPending = false
            workModeReadGeneration++
        }
        workModeReadFence.bind(modeScope)
        val modeId = owner.currentWorkModeOverride()
        workModeSelector.text = if (modeId == null && workModeModelSession == state.selectedConversation.sessionId &&
            workModeModelTitle != null) getString(R.string.ui_work_mode_default_current, workModeModelTitle)
            else if (modeId == null) getString(R.string.ui_work_mode_auto)
            else workModeTitles[modeId] ?: getString(R.string.ui_work_mode_number, modeId)
        workModeSelector.contentDescription = getString(R.string.ui_work_mode_select, workModeSelector.text)
        workModeSelector.isEnabled = state.identity.optBoolean("authenticated")
        if (!state.ready) workModeRefreshKey = null
        else if (modeScope != null) {
            val refreshKey = state.selectedConversation.sessionId + ":" + state.activeRunId.orEmpty()
            if (workModeRefreshKey != refreshKey) {
                workModeRefreshKey = refreshKey
                refreshWorkModes(showChooser = false)
            }
        }
        appearanceValue?.text = getString(R.string.ui_display_size_summary, displayProfile.percent)
        renderConversationList(state)
        val selectedOwnsRun = state.activeRunSessionId == selectedSessionId
        activeTask.visibility = if (state.activeRunId != null && !selectedOwnsRun) View.VISIBLE else View.GONE
        if (activeTask.visibility == View.VISIBLE) {
            activeTask.text = getString(R.string.ui_other_conversation_task, state.activeConversationLabel, state.status)
            activeTask.contentDescription = getString(R.string.ui_open_active_conversation, state.activeConversationLabel)
        }
        val wakeStatus = when (owner.voiceWakeState().second) {
            "acknowledging", "arming_capture" -> getString(R.string.background_wake_acknowledging)
            "capturing" -> getString(R.string.background_wake_capturing)
            "transcribing" -> getString(R.string.background_wake_transcribing)
            else -> null
        }
        val baseStatus = if (wakeStatus != null) wakeStatus else if (state.formalTaskPending && state.activeRunId == null && !state.busy && !state.hasError)
            getString(R.string.ui_formal_pending_native) else state.status
        val shownStatus = if (state.xingshiHandoffCleanupWarning)
            baseStatus + "\n" + getString(R.string.ui_xingshi_handoff_cleanup_warning) else baseStatus
        statusView.maxLines = if (baseStatus == getString(R.string.status_connecting)) Int.MAX_VALUE else 2
        if (statusView.text.toString() != shownStatus) statusView.text = shownStatus
        statusView.setTextColor(if (state.hasError) Palette.error else Palette.muted)
        val canSend = composerInputAllowed(state)
        microphoneButton?.isEnabled = canSend || owner.microphoneRecording
        updateMicrophonePresentation()
        attachmentButton?.isEnabled = canSend && !owner.hasPendingExecution() &&
            owner.userAttachments().size < MobileUserAttachmentPort.MAX_FILES
        stickerButton?.isEnabled = localFrameworkStickerSource() != null
        renderUserAttachments()
        renderComposerAction(state)
        input.isEnabled = !state.busy || state.canDraftDuringRecovery
        replyComposer?.syncAvailability()
        input.setHint(if (selectedOwnsRun && state.pendingInteraction?.kind == "input") R.string.ui_input_reply else R.string.message_hint)
        modelForm?.setAvailable(!state.busy && state.activeRunId == null, owner.currentConfig() != null)
        modelAvailability?.visibility = if (state.busy || state.activeRunId != null) View.VISIBLE else View.GONE
        modelStatus?.text = state.status
        modelStatus?.setTextColor(if (state.hasError) Palette.error else Palette.muted)
        modelConnectionValue?.setText(R.string.ui_channel_catalog_summary)
        emptyConversation.visibility = if (state.messages.isEmpty()) View.VISIBLE else View.GONE
        emptyStatus.text = state.status
        emptyStatus.setTextColor(if (state.hasError) Palette.error else Palette.muted)
        val shortcut = emptyShortcutPage(state)
        emptyModelShortcut.visibility = if (shortcut != null) View.VISIBLE else View.GONE
        emptyModelShortcut.setText(if (shortcut == "identity") R.string.ui_identity else R.string.ui_setup_model)
        emptyModelShortcut.setCompoundDrawablesRelative(sizedIcon(this,
            if (shortcut == "identity") R.drawable.ic_ui_user else R.drawable.ic_ui_network,
            dp(displayProfile.toolbarGlyph)), null, null, null)
        confirmationControls.visibility = if (selectedOwnsRun && state.pendingInteraction?.kind == "confirmation") View.VISIBLE else View.GONE
        frontendFormButton.visibility = if (selectedOwnsRun && state.pendingInteraction?.kind == "input" &&
            state.pendingInteraction.expectedFormatJson != null) View.VISIBLE else View.GONE
        frontendFormButton.isEnabled = !state.busy && canSend
        frontendFormTarget?.let { target ->
            if (navigation.last() != CHAT || !state.identity.optBoolean("authenticated") ||
                target != listOf(state.identity.optString("auth_session_id"), selectedSessionId,
                    state.pendingInteraction?.runId.orEmpty(), state.pendingInteraction?.interactionId.orEmpty())) {
                activeDialog?.dismiss()
                frontendFormTarget = null
            }
        }
        approve.isEnabled = !state.busy
        reject.isEnabled = !state.busy
        val previousHistoryVisibility = historyLoadButton.visibility
        val previousHeaderHeight = historyHeaderHeight()
        historyLoadButton.visibility = if (owner.hasOlderMessages()) View.VISIBLE else View.GONE
        if (renderedMessageCount == 0) renderedMessageOffset = state.messageOffset
        var removedHeight = 0
        val removed = (state.messageOffset - renderedMessageOffset).coerceAtLeast(0L)
            .coerceAtMost(renderedMessageCount.toLong()).toInt()
        repeat(removed) {
            val first = messages.getChildAt(0)
            if (first is ChatProgressGroupView && first.recordCount > 1) {
                removedHeight += first.removeOldest()
            } else if (first is ChatMediaMessageGroupView && first.recordCount > 1) {
                removedHeight += first.removeOldest()
            } else {
                val margins = first.layoutParams as? ViewGroup.MarginLayoutParams
                removedHeight += first.height + (margins?.topMargin ?: 0) + (margins?.bottomMargin ?: 0)
                messages.removeViewAt(0)
            }
        }
        renderedMessageCount -= removed
        if (state.messageOffset < renderedMessageOffset) {
            messages.removeAllViews(); renderedMessageCount = 0
        }
        renderedMessageOffset = state.messageOffset
        val presentation = owner.conversationDebugMessages(state)
        val retained = renderedMessageCount.coerceAtMost(state.messages.size)
        if (renderedMessageCount > state.messages.size ||
            renderedPresentation.drop(removed).take(retained) != presentation.take(retained)) {
            messages.removeAllViews()
            renderedMessageCount = 0
        }
        val rowsChanged = selectedChanged || removed != 0 || renderedMessageCount != state.messages.size
        while (renderedMessageCount < state.messages.size) {
            addMessage(presentation[renderedMessageCount], selectedSessionId)
            renderedMessageCount += 1
        }
        renderedPresentation = presentation
        replyHost?.sync(messages, rowsChanged)
        showPreview(owner.currentPreview(selectedSessionId), selectedSessionId)
        if (!selectedChanged && (removedHeight > 0 || previousHistoryVisibility != historyLoadButton.visibility))
            conversationScroll.preserveForLeadingChange(removedHeight, previousHeaderHeight, ::historyHeaderHeight)
        val renderDuration = android.os.SystemClock.elapsedRealtime() - renderStarted
        if (renderDuration >= 100) MobileDiagnosticLog.record("ui.render_slow", "duration_ms=$renderDuration rows=${state.messages.size}")
    }

    private fun memeLibraryController(): MobileMemeLibrary = memeLibrary ?: MobileMemeLibrary(this) {
        memeScope(owner.snapshot())
    }.also { memeLibrary = it }

    private fun frameworkStickerController(): MobileMemeLibrary = frameworkStickerImages ?:
        MobileMemeLibrary(this, MobileMemeLibrary.FRAMEWORK_STICKER_REQUEST_CODE) { frameworkStickerScope(owner.snapshot()) }
            .also { frameworkStickerImages = it }

    private fun showFrameworkStickerPanel(currentSource: () -> String?, send: (String, (String?) -> Unit) -> Unit) {
        val local = frameworkStickerScope(owner.snapshot()) ?: return
        val source = currentSource() ?: return
        if (!activityForeground) return
        frameworkStickerPanel?.release()
        val current = {
            if (activityForeground && local == frameworkStickerScope(owner.snapshot()) && source == currentSource()) "$local\u0000$source" else null
        }
        frameworkStickerPanel = FrameworkStickerPanel(this, displayProfile, owner::requestFrameworkSticker,
            decode = { data, mime, reply -> frameworkStickerController().decode(data, mime, local, reply) },
            currentScope = current, send = { id, complete ->
                if (current() == null) complete("mobile.framework_stickers.scope_changed") else send(id, complete)
            }).also { it.show() }
    }

    private fun remoteDocuments(): RemoteConversationDocuments = remoteConversationDocuments ?: RemoteConversationDocuments(
        this, owner::remoteFileRoot, owner::allocateRemoteDocumentCode, owner::remoteDocumentTask,
        owner::mediaPayloadCache).also { remoteConversationDocuments = it }

    private fun openRemoteFrameworkStickerPanel(currentSource: () -> String?, selected: (WorkspacePreparedMedia) -> Unit) {
        val source = currentSource() ?: return
        showFrameworkStickerPanel(currentSource) { id, complete ->
            owner.requestFrameworkSticker("prepare", JSONObject().put("sticker_id", id)) { value, error ->
                if (source != currentSource()) { complete("mobile.framework_stickers.scope_changed"); return@requestFrameworkSticker }
                val failure = value?.optJSONObject("_host_error")?.optString("code")
                val prepared = if (error == null && failure.isNullOrBlank() && value != null)
                    runCatching { WorkspacePreparedMedia.from(value) }.getOrNull() else null
                if (prepared == null) complete(error ?: failure ?: "mobile.framework_stickers.invalid_response")
                else { selected(prepared); complete(null) }
            }
        }
    }

    private fun localFrameworkStickerSource(): String? {
        if (!activityForeground || navigation.lastOrNull() != CHAT || remoteWorkspaceSelected() || drawerOpen) return null
        val state = owner.snapshot()
        val identity = frameworkStickerScope(state) ?: return null
        if (!composerInputAllowed(state) || owner.hasPendingExecution()) return null
        return "$identity\u0000${state.selectedConversation.sessionId}\u0000${state.activeRunId}\u0000${state.pendingInteraction?.interactionId}\u0000${state.interactionWaitRevision}"
    }

    private fun openLocalFrameworkStickerPanel() {
        if (localFrameworkStickerSource() == null) return
        rememberChatViewport()
        owner.saveViewport(input.text.toString(), chatScrollPosition, chatFollowBottom)
        showFrameworkStickerPanel(::localFrameworkStickerSource) { id, complete ->
            val source = localFrameworkStickerSource()
            if (source == null) { complete("mobile.framework_stickers.scope_changed"); return@showFrameworkStickerPanel }
            val before = owner.snapshot()
            val sessionId = before.selectedConversation.sessionId
            val identity = frameworkStickerScope(before)
            owner.registerFrameworkStickerLocal(id, sessionId) { value, error ->
                val token = value?.optString("token")?.takeIf { it.matches(Regex("[0-9a-f]{32}")) }
                if (source != localFrameworkStickerSource()) {
                    token?.let(owner::removeUserAttachment)
                    complete("mobile.framework_stickers.scope_changed"); return@registerFrameworkStickerLocal
                }
                val failure = value?.optJSONObject("_host_error")?.optString("code")
                if (error != null || !failure.isNullOrBlank() || token == null) {
                    complete(error ?: failure ?: "mobile.framework_stickers.invalid_response"); return@registerFrameworkStickerLocal
                }
                val current = {
                    val state = owner.snapshot()
                    activityForeground && navigation.lastOrNull() == CHAT && !remoteWorkspaceSelected() &&
                        frameworkStickerScope(state) == identity && state.selectedConversation.sessionId == sessionId &&
                        state.interactionWaitRevision == before.interactionWaitRevision
                }
                val admitted: (String?, String?) -> Unit = { run, problem -> complete(if (run != null && problem == null) null else problem ?: "mobile.framework_stickers.send_unconfirmed") }
                if (before.pendingInteraction?.kind == "input" && before.activeRunSessionId == sessionId)
                    owner.interact("", "", stillCurrent = current, admitted = admitted, attachmentTokens = listOf(token), preserveComposerDraft = true)
                else owner.submit("", stillCurrent = current, admitted = admitted, attachmentTokens = listOf(token), preserveComposerDraft = true)
            }
        }
    }

    private fun updateMemeChatVisibility() {
        replyHost?.visibilityChanged()
        if (!localReplyVisible() && ::streamingRow.isInitialized) {
            showPreview(null, "")
            replyComposer?.dismissTransientUi()
        }
        val visible = activityForeground && navigation.lastOrNull() == CHAT && !remoteWorkspaceSelected()
        memeChatImages.forEach { it.setPresentationVisible(visible) }
        frameworkStickerChatImages.forEach { it.setPresentationVisible(visible) }
        if (::messages.isInitialized) for (index in 0 until messages.childCount)
            (messages.getChildAt(index) as? ChatMediaMessageGroupView)?.syncVisibility()
    }

    private fun localMediaGroupKey(message: ChatMessage): String? =
        (message.attachment?.responseId ?: message.userAttachment?.batchId ?: message.sticker?.token)?.let { "${message.role}:$it" }

    private fun localReplyVisible() = activityForeground && navigation.lastOrNull() == CHAT && !drawerOpen &&
        !remoteWorkspaceSelected() && !isFinishing && !isDestroyed

    private fun insertReplyFollowUp(prompt: String) {
        if (!localReplyVisible() || !input.isEnabled) return
        val at = input.selectionEnd.takeIf { it >= 0 } ?: input.length()
        val addition = (if (at > 0 && input.text[at - 1] != '\n') "\n" else "") + prompt
        if (input.length() + addition.length > ConversationStore.MAX_DRAFT_CHARS) {
            Toast.makeText(this, R.string.local_reply_draft_full, Toast.LENGTH_SHORT).show()
            return
        }
        input.text.insert(at, addition)
        input.setSelection(at + addition.length)
        input.requestFocus()
    }

    private fun showPreview(frame: NativeChatPreview?, sessionId: String) {
        val before = displayedPreview
        if (frame == before) return
        displayedPreview = frame
        if (frame == null || frame.runId != before?.runId || frame.invocation != before.invocation) {
            streamingRow.removeAllViews()
            streamingRow.visibility = if (frame != null) View.VISIBLE else View.GONE
            if (frame != null) addMessage(ChatMessage(MessageRole.HUB, frame.text), sessionId, streaming = true)
        } else streamingRow.findViewWithTag<LocalReplyBody>("chat:body")?.render(frame.text, false,
            chatAppearanceValues.textColor(), chatAppearanceValues.textSize(displayProfile.font(16)),
            chatAppearanceValues.fontWeight)
    }

    private fun addMessage(message: ChatMessage, sessionId: String, streaming: Boolean = false) {
        if (isConfirmationNotice(message)) {
            messages.addView(ChatSystemNoticeView(this, displayProfile, message), LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                bottomMargin = gap(10)
            })
            return
        }
        if (message.progress != null) {
            val group = (messages.getChildAt(messages.childCount - 1) as? ChatProgressGroupView)
                ?: ChatProgressGroupView(this, displayProfile, Palette.muted, Palette.error).also {
                    messages.addView(it, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT))
                }
            group.append(message)
            return
        }
        val mediaItem = owner.localMediaItem(message, sessionId, saveActivity = this)?.copy(
            openInSystem = owner.localAttachmentOpener(message, sessionId))
        val mediaGroup = localMediaGroupKey(message)
        val chatInsets = localChatMediaInsets()
        val scope: () -> String? = {
            owner.currentLocalChatMediaScope(sessionId)
        }
        val visible = { activityForeground && navigation.lastOrNull() == CHAT && !remoteWorkspaceSelected() }
        if (mediaItem != null && mediaGroup != null) {
            val previous = messages.getChildAt(messages.childCount - 1) as? ChatMediaMessageGroupView
            if (previous != null && previous.role == message.role && previous.groupKey == mediaGroup) {
                previous.append(mediaItem); return
            }
        }
        val row = (if (mediaItem != null && mediaGroup != null)
            ChatMediaMessageGroupView(this, displayProfile, message.role, mediaGroup, scope, visible)
            else LinearLayout(this)).apply {
            orientation = LinearLayout.VERTICAL
            tag = when (message.role) {
                MessageRole.USER -> "chat:bubble:user"
                MessageRole.HUB -> "chat:bubble:hub"
                MessageRole.SYSTEM -> "chat:bubble:system"
            }
            setPadding(dp(chatInsets.bubble), gap(10), dp(chatInsets.bubble), gap(12))
            background = roundedBackground(
                if (message.role == MessageRole.SYSTEM) Palette.surface else
                    chatAppearanceValues.bubbleColor(message.role == MessageRole.USER),
                if (message.isError) Palette.errorBorder else Color.TRANSPARENT)
        }
        if (message.role == MessageRole.SYSTEM) row.addView(TextView(this).apply {
            text = getString(R.string.role_system)
            setTextColor(if (message.isError) Palette.error else Palette.muted)
            textSize = displayProfile.font(12)
        }) else {
            row.addView(ChatIdentityHeader(this, message.role, message.previewTruncated,
                message.inputModality == VOICE_INPUT_MODALITY, message.isError).also(chatIdentityPresentation::attach),
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        if (message.reasoning.isNotEmpty()) row.addView(
            ChatProgressGroupView(this, displayProfile, Palette.muted, Palette.error).apply {
                for (reasoning in message.reasoning) append(ChatMessage(MessageRole.SYSTEM,
                    "", progress = ChatProgress("thinking", "success"), reasoning = listOf(reasoning)))
            }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        if (message.text.isNotEmpty() && mediaItem == null) {
            if (message.role == MessageRole.SYSTEM) row.addView(TextView(this).apply {
                text = message.text
                setTextColor(Palette.ink)
                textSize = displayProfile.font(16)
                setTextIsSelectable(true)
                setPadding(0, gap(5), 0, 0)
                breakStrategy = android.text.Layout.BREAK_STRATEGY_HIGH_QUALITY
            }) else {
                val body = LocalReplyBody(this).apply { tag = "chat:body" }
                val style = chatAppearanceValues
                val size = style.textSize(displayProfile.font(16))
                val final = message.role == MessageRole.HUB && message.finalResponseId != null &&
                    !message.isError && !message.previewTruncated
                if (streaming || final) body.render(message.text, final, style.textColor(), size, style.fontWeight)
                else body.renderShared(message.text, style.textColor(), size, style.fontWeight)
                row.addView(body, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT))
                if (final) replyHost?.attach(body, sessionId, message, displayProfile)
            }
        }
        if (mediaItem != null) (row as ChatMediaMessageGroupView).append(mediaItem)
        message.audioPath?.let { path ->
            row.addView(horizontal().apply {
                addView(iconButton(R.drawable.ic_ui_volume, R.string.ui_speech_play).apply {
                    tag = "speech:play"
                    setOnClickListener { owner.playSpeech(path) }
                }, squareParams())
                addView(iconButton(R.drawable.ic_ui_square, R.string.ui_speech_stop).apply {
                    tag = "speech:stop"
                    setOnClickListener { owner.stopSpeech() }
                }, squareParams())
            })
        }
        (if (streaming) streamingRow else messages).addView(row, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
            bottomMargin = gap(10)
            if (message.role != MessageRole.HUB) marginEnd = dp(chatInsets.hubExtra)
            if (message.role == MessageRole.USER && chatInsets.userStart > 0) marginStart = dp(chatInsets.userStart)
        })
    }

    private fun applyChatAppearance(value: ChatAppearanceValues) {
        chatAppearanceValues = value
        workspaceUi?.applyAppearance(value)
        serverMemberUi?.applyAppearance(value)
        if (!::messages.isInitialized) return
        for (parent in listOf(messages, streamingRow)) for (index in 0 until parent.childCount) {
            val row = parent.getChildAt(index)
            val user = row.tag == "chat:bubble:user"
            if (!user && row.tag != "chat:bubble:hub") continue
            (row.background as? GradientDrawable)?.setColor(value.bubbleColor(user))
            row.findViewWithTag<LocalReplyBody>("chat:body")?.restyle(value.textColor(),
                value.textSize(displayProfile.font(16)), value.fontWeight)
        }
        updateChatIdentityPresentation()
    }

    private fun updateChatAssistantName(value: String?, revision: String? = null) {
        val name = value?.takeIf { it.isNotBlank() }
        chatAssistantName = name
        if (name == null) {
            chatAvatarReadGeneration++; chatAvatarReadScope = null; chatAvatarReadRevision = null
            chatAssistantAvatar = null; chatAssistantAvatarScope = null
        }
        updateChatIdentityPresentation()
        if (name != null && revision != null) refreshChatAssistantAvatar(revision)
    }

    private fun refreshChatAssistantAvatar(revision: String) {
        val scope = workModeIdentityScope(owner.currentIdentity()) ?: return
        if (chatAvatarReadScope == scope && chatAvatarReadRevision == revision) return
        chatAvatarReadScope = scope; chatAvatarReadRevision = revision
        val ticket = ++chatAvatarReadGeneration
        chatAssistantAvatar = null; chatAssistantAvatarScope = null
        updateChatIdentityPresentation()
        // Read the adopted appearance only once per identity/revision, never an editor draft.
        owner.requestModule("persona", "snapshot", JSONObject()) { data, error ->
            if (isDestroyed || isFinishing || ticket != chatAvatarReadGeneration ||
                workModeIdentityScope(owner.currentIdentity()) != scope || chatAvatarReadScope != scope ||
                chatAvatarReadRevision != revision) return@requestModule
            if (data == null || error != null || data.has("_host_error") ||
                data.opt("expected_base_revision")?.toString() != revision) return@requestModule
            val appearance = data.optJSONObject("appearance") ?: return@requestModule
            chatAssistantAvatar = (appearance.opt("avatar_data_url") as? String)?.takeIf { it.isNotBlank() }
            chatAssistantAvatarScope = scope
            updateChatIdentityPresentation()
        }
    }

    private fun updateChatIdentityPresentation() {
        if (!::messages.isInitialized) return
        val identity = owner.currentIdentity()
        val scope = workModeIdentityScope(identity)
        val personal = personalProfile?.values().takeIf { scope != null }
        val userName = personal?.nickname?.takeIf { it.isNotBlank() }
            ?: identity.takeIf { scope != null }?.optString("display_name")
                ?.takeIf { it.isNotBlank() && it != "null" } ?: getString(R.string.role_user)
        val bodySp = chatAppearanceValues.textSize(displayProfile.font(16))
        chatIdentityPresentation.project(this, scope, MessageRole.USER, userName, personal?.avatar,
            bodySp, chatAppearanceValues.fontWeight)
        chatIdentityPresentation.project(this, scope, MessageRole.HUB,
            chatAssistantName?.takeIf { scope != null } ?: getString(R.string.role_hub),
            chatAssistantAvatar.takeIf { scope != null && chatAssistantAvatarScope == scope },
            bodySp, chatAppearanceValues.fontWeight)
    }

    private fun vertical(): LinearLayout = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }

    private fun horizontal(): LinearLayout = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }

    private fun label(resource: Int, size: Float, bold: Boolean = false): TextView = TextView(this).apply {
        setText(resource)
        textSize = displayProfile.font(size.toInt())
        setTextColor(Palette.ink)
        if (bold) setTypeface(typeface, Typeface.BOLD)
        breakStrategy = android.text.Layout.BREAK_STRATEGY_HIGH_QUALITY
    }

    private fun sectionHeading(resource: Int, status: Int? = null): View = horizontal().apply {
        gravity = Gravity.CENTER_VERTICAL
        setPadding(0, gap(16), 0, gap(6))
        addView(label(resource, 16f, true).apply { setAccessibilityHeading(true) },
            LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        status?.let { addView(label(it, 12f).apply { setTextColor(Palette.muted) }) }
    }

    private fun moduleIcon(icon: Int, fill: Int, tint: Int, glyph: Int): FrameLayout = FrameLayout(this).apply {
        background = roundedBackground(fill, Color.TRANSPARENT)
        importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        setPadding(dp(displayProfile.modulePadding), dp(displayProfile.modulePadding),
            dp(displayProfile.modulePadding), dp(displayProfile.modulePadding))
        addView(ImageView(this@MainActivity).apply {
            setImageResource(icon)
            imageTintList = ColorStateList.valueOf(tint)
            scaleType = ImageView.ScaleType.FIT_CENTER
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        }, FrameLayout.LayoutParams(dp(glyph), dp(glyph), Gravity.CENTER))
    }

    private fun commandButton(title: Int, icon: Int, primary: Boolean = true): Button = Button(this).apply {
        setText(title)
        isAllCaps = false
        textSize = displayProfile.font(15)
        minHeight = dp(displayProfile.touchTarget)
        minimumHeight = dp(displayProfile.touchTarget)
        setPadding(gap(16), gap(10), gap(16), gap(10))
        setTextColor(if (primary) Color.WHITE else Palette.ink)
        background = touchBackground(if (primary) Palette.accent else Palette.neutralSoft)
        setCompoundDrawablesRelative(sizedIcon(this@MainActivity, icon, dp(displayProfile.toolbarGlyph)), null, null, null)
        compoundDrawableTintList = ColorStateList.valueOf(if (primary) Color.WHITE else Palette.ink)
        compoundDrawablePadding = gap(8)
    }

    private fun iconButton(icon: Int, description: Int): ImageButton = ImageButton(this).apply {
        setImageResource(icon)
        contentDescription = getString(description)
        tooltipText = getString(description)
        imageTintList = ColorStateList.valueOf(Palette.ink)
        scaleType = ImageView.ScaleType.FIT_CENTER
        background = touchBackground(Color.TRANSPARENT)
        minimumWidth = dp(displayProfile.touchTarget)
        minimumHeight = dp(displayProfile.touchTarget)
        setPadding(dp(displayProfile.toolbarPadding), dp(displayProfile.toolbarPadding),
            dp(displayProfile.toolbarPadding), dp(displayProfile.toolbarPadding))
    }

    private fun roundedBackground(fill: Int, stroke: Int): GradientDrawable = GradientDrawable().apply {
        setColor(fill)
        cornerRadius = dp(displayProfile.corner).toFloat()
        setStroke(dp(1), stroke)
    }

    private fun touchBackground(fill: Int): RippleDrawable = RippleDrawable(
        ColorStateList.valueOf(Palette.ripple), roundedBackground(fill, Color.TRANSPARENT), null)

    private fun squareParams(): LinearLayout.LayoutParams = LinearLayout.LayoutParams(
        dp(displayProfile.touchTarget), dp(displayProfile.touchTarget))

    private fun addDivider(parent: LinearLayout, spacing: Int = 0) {
        parent.addView(View(this).apply { setBackgroundColor(Palette.divider) },
            LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(1)).apply {
                topMargin = gap(spacing)
                bottomMargin = gap(spacing)
            })
    }

    private fun contentInset(): Int = dp(displayProfile.outerInset + ((resources.configuration.screenWidthDp - 840) / 2).coerceAtLeast(0))

    private fun localChatMediaInsets() = LocalChatMediaInsets(displayProfile, resources.configuration.screenWidthDp)

    private fun gap(baseline: Int): Int = dp(displayProfile.spacing(baseline))

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density + 0.5f).toInt()

    private data class ManagedPage(val view: LinearLayout, val scroll: ScrollView?)
    private data class ModuleTile(val title: Int, val icon: Int, val page: String? = null, val planningView: String? = null,
        val manifestTitle: String? = null)

    companion object {
        private const val IDENTITY_BACKUP_REQUEST = 501
        private const val COMPONENT_DOCUMENT_REQUEST = 503
        private const val COGNITION_EXPORT_REQUEST = 504
        private const val COGNITION_IMPORT_REQUEST = 505
        private const val IDENTITY_IMPORT_REQUEST = 502
        private const val DIAGNOSTIC_EXPORT_REQUEST = 822
        private const val STARTUP_DIAGNOSTIC_EXPORT_REQUEST = 823
        private const val CHAT = "chat"
        private const val BEICHEN_TOKEN_USAGE = "beichen_token_usage"
        private val PAGE_KEYS = setOf(CHAT, "home", "settings", "framework", "diagnostics", "beichen", "furnace", "model", "workbench_model",
            "inspiration", "appearance", "device", "device_voice", "planning", "components", "memory", "cognition_backup", "memory_browser", "memory_maintenance", "skill", "tools",
            "persona", "memes", "framework_stickers", "runtime_policy", "notebook", "voice", "automation", "background", "workspaces", "server_member", "workbench", "avatar", "storage", "about",
            "experiments", "experimental_auto", "experimental_core", "identity", "personal", "framework_catalog", "module_preview", "social_directory", "social_governance", BEICHEN_TOKEN_USAGE)
    }
}

private fun sizedIcon(context: Context, resource: Int, size: Int): Drawable =
    requireNotNull(context.getDrawable(resource)).mutate().apply { setBounds(0, 0, size, size) }

private data class ModelDraft(val baseUrl: String, val modelId: String, val allowNonlocal: Boolean)

private class ModelForm(
    private val context: Context,
    private val displayProfile: UiDisplayProfile,
    config: ModelConfig?,
    draft: ModelDraft?,
    private val onApply: (ModelConfig) -> Unit,
) {
    val view = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
    }
    private val baseUrl = field(R.string.base_url, R.string.base_url_hint, false)
    private val modelId = field(R.string.model_id, R.string.model_id, false)
    private val apiKey = field(R.string.api_key, R.string.api_key, true)
    private val allowNonlocal = CheckBox(context).apply {
        setText(R.string.allow_nonlocal)
        setTextColor(Palette.ink)
        textSize = displayProfile.font(14)
        tag = "model:allow_nonlocal"
        isChecked = draft?.allowNonlocal ?: config?.allowNonlocal ?: false
        buttonTintList = ColorStateList.valueOf(Palette.accent)
        minimumHeight = dp(displayProfile.touchTarget)
        setPadding(0, gap(8), 0, gap(8))
        isSaveEnabled = false
    }
    private val error = TextView(context).apply {
        setTextColor(Palette.error)
        textSize = displayProfile.font(13)
        visibility = View.GONE
        accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
    }
    private val apply = Button(context).apply {
        setText(R.string.connect_model)
        tag = "model:connect"
        contentDescription = context.getString(R.string.ui_connect_model)
        isAllCaps = false
        styleCommand(this, true)
        setOnClickListener { validateAndApply() }
    }
    private val disconnect = Button(context).apply {
        setText(R.string.disconnect_model)
        tag = "model:disconnect"
        contentDescription = context.getString(R.string.ui_disconnect_model)
        isAllCaps = false
        styleCommand(this, false)
        setOnClickListener {
            apiKey.text.clear()
            HubOwner.get(context.applicationContext).disconnect()
        }
    }

    init {
        view.addView(TextView(context).apply {
            setText(R.string.provider_title)
            setTextColor(Palette.ink)
            textSize = displayProfile.font(16)
            setTypeface(typeface, Typeface.BOLD)
            setPadding(0, 0, 0, gap(12))
        }, 0)
        baseUrl.setText(draft?.baseUrl ?: config?.baseUrl.orEmpty())
        modelId.setText(draft?.modelId ?: config?.modelId.orEmpty())
        apiKey.setText(if (draft == null) config?.apiKey.orEmpty() else "")
        view.addView(allowNonlocal)
        view.addView(error)
        view.addView(apply, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = gap(12) })
        view.addView(disconnect, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = gap(10) })
    }

    fun draft(): ModelDraft = ModelDraft(baseUrl.text.toString(), modelId.text.toString(), allowNonlocal.isChecked)

    fun clearSecret() {
        apiKey.text.clear()
    }

    fun setAvailable(available: Boolean, connected: Boolean) {
        baseUrl.isEnabled = available
        modelId.isEnabled = available
        apiKey.isEnabled = available
        allowNonlocal.isEnabled = available
        apply.isEnabled = available
        disconnect.isEnabled = available && connected
    }

    private fun field(label: Int, hint: Int, secret: Boolean): EditText {
        view.addView(TextView(context).apply {
            setText(label)
            setTextColor(Palette.muted)
            textSize = displayProfile.font(12)
        })
        return EditText(context).apply {
            tag = when (label) {
                R.string.base_url -> "model:base_url"
                R.string.model_id -> "model:model_id"
                else -> "model:api_key"
            }
            setHint(hint)
            setTextColor(Palette.ink)
            setHintTextColor(Palette.muted)
            textSize = displayProfile.font(16)
            minimumHeight = dp(displayProfile.touchTarget)
            setPadding(gap(12), gap(11), gap(12), gap(11))
            background = GradientDrawable().apply {
                setColor(Palette.background)
                cornerRadius = dp(displayProfile.corner).toFloat()
                setStroke(dp(1), Palette.divider)
            }
            inputType = if (secret) InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
                else InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
            maxLines = 1
            isSingleLine = true
            isSaveEnabled = false
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
            view.addView(this, LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                topMargin = gap(6)
                bottomMargin = gap(12)
            })
        }
    }

    private fun validateAndApply() {
        val url = baseUrl.text.toString().trim().trimEnd('/')
        val model = modelId.text.toString().trim()
        val failure = when {
            !allowNonlocal.isChecked -> R.string.error_nonlocal_permission
            !validBaseUrl(url) -> R.string.error_base_url
            model.isEmpty() -> R.string.error_model_id
            apiKey.text.isNullOrBlank() -> R.string.error_api_key
            else -> null
        }
        if (failure != null) {
            error.setText(failure)
            error.visibility = View.VISIBLE
            return
        }
        error.visibility = View.GONE
        onApply(ModelConfig(url, model, apiKey.text.toString(), true))
    }

    private fun validBaseUrl(value: String): Boolean = try {
        val uri = URI(value)
        uri.scheme == "https" && !uri.host.isNullOrBlank() && uri.rawUserInfo == null &&
            uri.rawQuery == null && uri.rawFragment == null
    } catch (_: Exception) {
        false
    }

    private fun styleCommand(button: Button, primary: Boolean) {
        button.textSize = displayProfile.font(15)
        button.minHeight = dp(displayProfile.touchTarget)
        button.minimumHeight = dp(displayProfile.touchTarget)
        button.setPadding(gap(16), gap(10), gap(16), gap(10))
        button.setTextColor(if (primary) Color.WHITE else Palette.ink)
        val background = GradientDrawable().apply {
            setColor(if (primary) Palette.accent else Palette.neutralSoft)
            cornerRadius = dp(displayProfile.corner).toFloat()
        }
        button.background = RippleDrawable(ColorStateList.valueOf(Palette.ripple), background, null)
        button.setCompoundDrawablesRelative(sizedIcon(context,
            if (primary) R.drawable.ic_ui_check else R.drawable.ic_ui_x,
            dp(displayProfile.toolbarGlyph)), null, null, null)
        button.compoundDrawableTintList = ColorStateList.valueOf(if (primary) Color.WHITE else Palette.ink)
        button.compoundDrawablePadding = gap(8)
    }

    private fun dp(value: Int): Int = (value * context.resources.displayMetrics.density + 0.5f).toInt()
    private fun gap(baseline: Int): Int = dp(displayProfile.spacing(baseline))
}

internal object Palette {
    val background: Int = Color.rgb(248, 249, 249)
    val surface: Int = Color.rgb(255, 255, 255)
    val userSurface: Int = Color.rgb(236, 247, 244)
    val neutralSoft: Int = Color.rgb(241, 243, 245)
    val blueSoft: Int = Color.rgb(234, 241, 247)
    val accentSoft: Int = Color.rgb(228, 244, 237)
    val divider: Int = Color.rgb(230, 233, 234)
    val ink: Int = Color.rgb(30, 36, 41)
    val muted: Int = Color.rgb(99, 108, 117)
    val accent: Int = Color.rgb(20, 123, 103)
    val error: Int = Color.rgb(164, 41, 50)
    val errorBorder: Int = Color.rgb(232, 191, 196)
    val ripple: Int = Color.argb(30, 35, 83, 73)
    val scrim: Int = Color.argb(75, 20, 27, 30)
}

internal enum class MessageRole { USER, HUB, SYSTEM }
internal data class ChatMessage(
    val role: MessageRole,
    val text: String,
    val isError: Boolean = false,
    val previewTruncated: Boolean = false,
    val progress: ChatProgress? = null,
    val audioPath: String? = null,
    val inputModality: String? = null,
    val sourceRunId: String? = null,
    val sourceInboundEventId: String? = null,
    val reasoning: List<ConversationReasoning> = emptyList(),
    val attachment: ResponseAttachmentProjection? = null,
    val sticker: FrameworkStickerProjection? = null,
    val userAttachment: UserAttachmentProjection? = null,
    val finalResponseId: String? = null,
) {
    init {
        require(sticker == null || role == MessageRole.USER && attachment == null)
        require(userAttachment == null || role == MessageRole.USER && attachment == null && sticker == null)
        require(inputModality == null || (inputModality == VOICE_INPUT_MODALITY &&
            role == MessageRole.USER && progress == null && audioPath == null))
    }
}
private data class ModelConfig @JvmOverloads constructor(
    val baseUrl: String,
    val modelId: String,
    val apiKey: String,
    val allowNonlocal: Boolean,
    val useCatalog: Boolean = false,
) {
    fun toJson(): String = if (useCatalog) JSONObject().put("catalog", true).toString() else JSONObject()
        .put("provider", "openai")
        .put("base_url", baseUrl)
        .put("model_id", modelId)
        .put("api_key", apiKey)
        .put("allow_nonlocal", allowNonlocal)
        .toString()
}

private data class HubUiState(
    val status: String,
    val ready: Boolean,
    val busy: Boolean,
    val activeRunId: String?,
    val messages: List<ChatMessage>,
    val hasError: Boolean,
    val pendingInteraction: PendingUiInteraction?,
    val messageOffset: Long,
    val selectedConversation: ConversationMetadata,
    val draft: String,
    val scrollY: Int,
    val followBottom: Boolean,
    val conversations: List<ConversationMetadata>,
    val moreConversations: Boolean,
    val previousConversations: Boolean,
    val conversationPage: Long,
    val conversationPages: Long,
    val conversationRevision: Long,
    val activeRunSessionId: String?,
    val activeConversationLabel: String,
    val displayPercent: Int,
    val identity: JSONObject,
    val identityBusy: Boolean,
    val governance: JSONObject?,
    val inspirationRound: JSONObject?,
    val inspirationBusy: Boolean,
    val inspirationActive: Boolean,
    val inspirationAdmissionUnknown: Boolean,
    val inspirationError: String?,
    val workbench: JSONObject?,
    val workbenchError: String?,
    val runtimeConnected: Boolean,
    val workbenchFeedbackPending: Boolean,
    val workbenchFeedbackPaused: Boolean,
    val workbenchFeedbackError: String?,
    val formalTaskPending: Boolean,
    val petReply: MobilePetReply? = null,
    val workbenchBusy: Boolean = false,
    val cognitionBackup: JSONObject? = null,
    val xingshiHandoffCleanup: JSONObject? = null,
    val xingshiHandoffCleanupWarning: Boolean = false,
    val formalLibraryReadBlocked: Boolean = false,
    val formalStateHint: String? = null,
    val interactionProjectionPending: Boolean,
    val interactionWaitRevision: Long,
    val canDraftDuringRecovery: Boolean,
)

// A View rebuild or an incomplete catalog must not overwrite a chosen credentials page.
internal class IdentityGateSelection {
    var mode = "create"
        private set
    private var defaultPending = true
    val savedMode: String? get() = if (defaultPending) null else mode

    fun observe(phase: String, catalogSize: Int?) {
        if (phase == "authenticated" || phase == "backup_confirmation_required") {
            defaultPending = true
            return
        }
        if (phase != "locked" || catalogSize == null || !defaultPending) return
        select(if (catalogSize > 0) "unlock" else "create")
    }

    fun select(value: String): Boolean {
        if (value != "create" && value != "unlock" && value != "import") return false
        mode = value
        defaultPending = false
        return true
    }

    fun restore(value: String?) {
        if (value != null) select(value)
    }
}

internal class XingshiHandoffCleanupNotice {
    private var currentScope: String? = null
    private var announced: Pair<String, String>? = null

    fun announce(scope: String?, warning: Boolean, operationId: String?, code: String?): Boolean {
        if (currentScope != scope) { currentScope = scope; announced = null }
        if (scope == null || !warning) return false
        val key = operationId.orEmpty() to code.orEmpty()
        if (announced == key) return false
        announced = key
        return true
    }
}

internal fun identityFailureCode(message: String): String? =
    Regex("(?:identity|mobile|governance_credential|xingshi|beichen)\\.[A-Za-z0-9_.-]{1,160}").find(message)?.value

private data class DeliveryLease(val responseId: String, val consumerId: String, val leaseId: String,
    val runId: String, val terminal: Boolean, val reject: Boolean = false)
private data class PendingUiInteraction(val runId: String, val interactionId: String, val kind: String,
    val expectedFormatJson: String? = null, val sequenceDelegateAvailable: Boolean = false, val prompt: String = "",
    val expiresAtUnixMillis: Long? = null, val subject: String = "")

internal fun microphoneSettingsMessage(error: String): String? = when (error) {
    "speech.stt_unconfigured", "SpeechServiceError: speech.stt_unconfigured" ->
        "尚未选择语音识别模型，请在语音设置中选择模型后重试。"
    "speech.stt_disabled", "SpeechServiceError: speech.stt_disabled" ->
        "语音识别已关闭，请在语音设置中检查识别模型后重试。"
    "mobile.speech.local_permission_required", "SpeechServiceError: mobile.speech.local_permission_required",
    "mobile.channels.local_permission_required", "MobileChannelError: mobile.channels.local_permission_required" ->
        "本地模型尚未授权，请在语音设置中确认是否允许使用本地模型。"
    else -> null
}

// The process owns one harness; an Activity only projects it and never owns its worker.
private class HubOwner private constructor(private val context: Context) {
    private val main = Handler(Looper.getMainLooper())
    private val pixelAppearanceOwner = MobilePixelAppearanceOwner(context.applicationContext)
    fun pixelAppearance() = pixelAppearanceOwner
    private val workspaceAppearancePort by lazy { object : WorkspaceAppearancePort {
        override fun selectedSource() = pixelAppearanceOwner.selectedSource()
        override fun prepareRecovery(binding: WorkspaceTransport.AppearanceTransportBinding) =
            appearanceCall("workspace_appearance_recovery", binding)
        override fun decodeRecovery(binding: WorkspaceTransport.AppearanceTransportBinding, preparedHandle: String, response: JSONObject) =
            appearanceCall("workspace_appearance_recovery", binding, preparedHandle, response.toString())
        override fun invoke(binding: WorkspaceTransport.AppearanceTransportBinding, source: MobilePixelSource,
            operation: String, payload: JSONObject) = appearanceCall("workspace_appearance_publication",binding,source,operation,payload.toString())
        override fun transport(binding: WorkspaceTransport.AppearanceTransportBinding, retire: Boolean) =
            appearanceCall("workspace_appearance_transport",binding,retire)
        override fun upload(binding: WorkspaceTransport.AppearanceTransportBinding, source: MobilePixelSource,
            taskHandle: String, assetId: String) = appearanceCall("workspace_appearance_upload",binding,source,taskHandle,assetId)
        override fun closeSession(sessionHandle: String) =
            appearanceCall("workspace_invoke","session_close",JSONObject().put("session_handle",sessionHandle).toString())
    } }

    private fun appearanceCall(method: String, vararg arguments: Any): JSONObject {
        check(Looper.myLooper() != Looper.getMainLooper()) { "workspace.background_required" }
        if (bridge == null) throw WorkspaceException("workspace.identity_unavailable")
        val result = call(method,*arguments,keepFailureReceipt=true)
        MobileAppearanceDiagnostics.observe(result)
        if (result.opt("ok") == false) {
            val code=result.optString("error","workspace.appearance_unavailable")
            throw WorkspaceException(code,code == "transfer.effect_uncertain")
        }
        return result
    }
    private val workspaceIdentityPort by lazy { object : WorkspaceIdentityPort {
        override fun invoke(operation: String, payload: JSONObject) = invokeWorkspace(operation, payload)
    } }
    private val workspaceRuntimePort by lazy { object : WorkspaceRuntimePort {
        override fun invoke(operation: String, payload: JSONObject) = invokeWorkspace(operation, payload)
        override fun prepareLocal() { invokeWorkspace("prepare_local", JSONObject()) }
    } }
    private val workspaces by lazy { WorkspaceClientOwner.get(context).also { client ->
        client.setPayloadCache(::mediaPayloadCache)
        client.setBeforeRemoteIntent { serverMembers?.retire() }
        client.observe { WorkspaceMaintenanceSchedule.reconcile(context, client.snapshot()) }
    } }
    private var serverMembers: ServerMemberOwner? = null
    fun serverWorkspaceLabel(): String? = serverMembers?.snapshot()?.let {
        it.session?.displayName ?: it.prepared?.displayName ?: it.registration?.displayName ?: it.cachedSourceLabel
    }
    fun serverMemberClient(): ServerMemberOwner = serverMembers ?: ServerMemberOwner(
        ServerMemberClient(object : ServerMemberNativePort {
            override fun call(operation: ServerNativeOperation, payload: JSONObject, accountPassword: ByteArray, joinPassword: ByteArray): JSONObject {
                try {
                    check(Looper.myLooper() != Looper.getMainLooper()) { "server_member.background_required" }
                    val module = bridge ?: throw IllegalStateException("server_member.identity_unavailable")
                    // Dedicated native-only entry: only fixed primitive classifications reach diagnostics.
                    val result = JSONObject(module.callAttr("server_member_invoke", operation.wire, payload.toString(), accountPassword, joinPassword).toString())
                    MobileDiagnosticLog.recordServerMember(operation.wire, result.opt("ok") == true, result.opt("error") as? String)
                    return result
                } catch (failure: Exception) {
                    MobileDiagnosticLog.recordServerMember(operation.wire, false, "server_member.native_call_exception")
                    throw failure
                }
            }
        }, locatorValidator = { WorkspaceProtocol.locator(it); Unit }), object : ServerMemberScheduler {
            override fun after(delayMillis: Long, task: () -> Unit): () -> Unit {
                val callback = Runnable { task() }
                main.postDelayed(callback, delayMillis)
                return { main.removeCallbacks(callback) }
            }
            override fun <T> execute(task: () -> T, complete: (Result<T>) -> Unit, rejected: () -> Unit) {
                serverExecute(MobileBridgeLane.SERVER_MEMBER_CONTROL, task, complete, rejected)
            }
            override fun <T> executeAppearance(task: () -> T, complete: (Result<T>) -> Unit, rejected: () -> Unit) {
                serverExecute(MobileBridgeLane.SERVER_MEMBER_APPEARANCE, task, complete, rejected)
            }
            override fun <T> executeMaintenance(task: () -> T, complete: (Result<T>) -> Unit, rejected: () -> Unit) {
                serverExecute(MobileBridgeLane.SERVER_MEMBER_MAINTENANCE, task, complete, rejected)
            }
            override fun <T> executeGuest(task: () -> T, complete: (Result<T>) -> Unit, rejected: () -> Unit) {
                serverExecute(MobileBridgeLane.SERVER_MEMBER_GUEST, task, complete, rejected)
            }
            override fun executeRetirement(task: () -> Unit) {
                serverExecute(MobileBridgeLane.IDENTITY, task, {}, {}, retirement = true)
            }
            private fun <T> serverExecute(lane: MobileBridgeLane, task: () -> T, complete: (Result<T>) -> Unit, rejected: () -> Unit, retirement: Boolean = false) {
                main.post {
                    if (!retirement && (!formalIdentityAvailable() || identityBusy || closing)) { rejected(); return@post }
                    var result: Result<T>? = null
                    enqueue(lane = lane, scopeFenced = !retirement, secrets = emptyList(), onDiscarded = rejected,
                        task = { result = runCatching(task); JSONObject() },
                        success = { result?.let(complete) ?: rejected() }, failure = { rejected() })
                }
            }
        }, ServerMemberIntentLane(ServerIntentFile(context)), ServerMemberSelectionStore(context),
        beforeRemoteIntent = { workspaces.disconnect() },
        historyStore = com.yichen.android.workspace.WorkspaceStore.shared(File(context.noBackupFilesDir.canonicalFile, "workspace_client")),
        payloadCache = ::mediaPayloadCache,
        guestControl = object : com.yichen.android.workspace.server.ServerGuestControl {
            override fun prepare(onReady: () -> Unit, onFailure: (String) -> Unit) =
                ensureExecutionReady(onReady, onFailure)

            override fun call(operation: String, session: com.yichen.android.workspace.server.ServerMemberSession): JSONObject {
                check(Looper.myLooper() != Looper.getMainLooper()) { "server_member.background_required" }
                val module = bridge ?: throw IllegalStateException("server_member.identity_unavailable")
                return JSONObject(module.callAttr("server_guest_control", operation, session.ownerHandle, session.epoch).toString())
            }
        },
        // Mobile server membership is chat-only. Personal device appearance stays on PDI.
        appearance = null).also {
            com.yichen.android.workspace.server.ServerMemberDiagnostics.sink = { event ->
                val fields = JSONObject().put("stage", event.stage).put("error_code", event.code)
                    .put("duration_ms", event.durationMillis).put("correlation", event.correlation).put("ok", event.ok)
                event.context.forEach { (key, value) -> fields.put(key, value) }
                MobileDiagnosticLog.record("server.member.stage", fields.toString(),
                    "server_member", if (event.ok) "info" else "error")
            }
            serverMembers = it
            projectServerMemberIdentity()
        }
    private fun projectServerMemberIdentity() {
        val auth = if (closing || identityBusy) null else WorkspaceAuth.from(identityState)
        serverMembers?.project(auth?.let { "${it.partition}:${it.session}:${it.generation}" }, auth?.partition)
    }
    private val requestQueues = MobileBridgeRequestQueues()
    private val requestScopeFence = MobileBridgeScopeFence()
    private val bridgeInitializationLock = Any()
    @Volatile private var bridge: PyObject? = null
    private var observer: ((HubUiState) -> Unit)? = null
    @Volatile private var quickObserver: ((QuickConversationState) -> Unit)? = null
    @Volatile private var quickVisible: () -> Boolean = { false }
    private var quickMicrophoneRequested = false
    private fun chatPresentationVisible() = foreground || quickVisible()
    private val petReplyEvents = MobilePetReplyEvents()
    private val petRuntime = MobilePetRuntime(context, { petBinding() }, {
        context.getSharedPreferences("mobile_pet_presentation", Context.MODE_PRIVATE).getBoolean("enabled", false)
    })
    @Volatile private var foreground = false
    @Volatile private var conversationDebugVisible = false
    private var nativePreview: NativeChatPreview? = null
    private var pendingNativePreviewPoll: (() -> Boolean)? = null
    private var cancelledPreviewRun: String? = null
    private var conversationDebugRevision = -1L
    private var conversationDebugEnabled = false
    private var conversationDebugEntries = emptyList<ConversationDebugEntry>()
    private var conversationDebugScope: MobileBridgeScopeFence.Scope? = null
    private var conversationDebugSettingsScope: String? = null
    private var conversationDebugSession: String? = null
    private var conversationDebugHistoryKey: String? = null
    @Volatile private var conversationDebugGeneration = 0L
    private var config: ModelConfig? = null
    private var modelBindingMissing: Boolean? = null
    private var ready = false
    private val beichenChannelMutations = mutableSetOf<Long>()
    private var channelMutationSequence = 0L
    private val channelMutationPending: Boolean get() = beichenChannelMutations.isNotEmpty()
    private data class ExecutionDemand(val scope: String, val generation: Long, val voiceWakeInput: Boolean,
        val ready: () -> Unit, val failed: (String) -> Unit)
    private var executionDemand: ExecutionDemand? = null
    private var submittedAttachmentBinding: MobileUserAttachmentPort.Scope? = null
    fun hasPendingExecution() = executionDemand != null
    private var busy = false
    private var cognitionBackupState = JSONObject()
    private var cognitionBackupSequence = 0L
    private var closing = false
    private var suspended = false
    private var recoveryRequired = false
    private var foregroundRecoveryTicket: MobileBridgeScopeFence.Ticket? = null
    private var executionNeedsPoll = false
    private var pollPaused = false
    private var outboxDrainNeeded = false
    private var deliveryPollBudget = 0
    private var pollPending = false
    private var unchangedPolls = 0
    private var lastPollSignature = ""
    private var outstandingCalls = 0
    // Never reuse a picker code, including after process recreation or an identity change.
    private val responseAttachmentRequestPreferences by lazy {
        context.getSharedPreferences("response_attachment_picker_requests", Context.MODE_PRIVATE)
    }
    private val responseAttachmentRequestCodes = ResponseAttachmentRequestCodes(
        readNext = { responseAttachmentRequestPreferences.getInt("next_request_code", ResponseAttachmentRequestCodes.FIRST) },
        commitNext = { next -> responseAttachmentRequestPreferences.edit().putInt("next_request_code", next).commit() },
    )
    private val responseAttachmentPicker = ResponseAttachmentPicker(responseAttachmentRequestCodes::allocate)
    private data class UserAttachmentSave(val attachment: UserAttachmentProjection, val sticker: FrameworkStickerProjection?,
        val sessionId: String, val ticket: MobileBridgeScopeFence.Ticket, val requestCode: Int)
    private var userAttachmentSave: UserAttachmentSave? = null
    fun allocateRemoteDocumentCode() = responseAttachmentRequestCodes.allocate()
    fun remoteFileRoot(): File? = if (formalIdentityAvailable() && !identityBusy && !closing)
        identityState.optString("identity_directory").takeIf { it.isNotBlank() }?.let { File(it, "mobile_runtime/documents/deliveries") } else null

    fun mediaPayloadCache(command: JSONObject): JSONObject {
        val ticket = requestScopeFence.capture() ?: error("mobile.attachments.scope_changed")
        return scopedMediaPayloadCache(command, ticket.scope.session, ticket.scope.generation)
    }

    private fun scopedMediaPayloadCache(command: JSONObject, authSessionId: String, generation: Long): JSONObject {
        check(Looper.myLooper() != Looper.getMainLooper()) { "mobile.attachments.background_required" }
        val ticket = requestScopeFence.capture()
        check(ticket != null && ticket.scope.session == authSessionId && ticket.scope.generation == generation &&
            formalIdentityAvailable() && !closing) { "mobile.attachments.scope_changed" }
        val result = call("media_payload_cache", command.toString(), authSessionId, generation)
        check(requestScopeFence.accepts(ticket)) { "mobile.attachments.scope_changed" }
        return result
    }

    fun remoteDocumentTask(export: Boolean, task: () -> Unit, rejected: () -> Unit) {
        enqueue(lane = if (export) MobileBridgeLane.RESPONSE_ATTACHMENT_EXPORT else MobileBridgeLane.USER_ATTACHMENT_IMPORT,
            onDiscarded = rejected, task = { task(); JSONObject() }, success = {}, failure = { rejected() })
    }
    private var responseAttachmentExporting: Long? = null
    private var responseAttachmentExportSequence = 0L
    private var componentActivity = WeakReference<MainActivity>(null)
    private val componentSurfaces = linkedMapOf<String, ComponentWebSurface>()
    private val formDrafts = linkedMapOf<String, JSONObject>()
    private var planningSidebarSnapshot: JSONObject? = null
    private var planningSidebarScope = ""
    private var planningSidebarRange = ""
    private val planningChanges = PlanningChangeCoordinator(::readPlanningChange, ::publishPlanningChange)
    private var componentBusy = false
    private var componentTasksPending = false
    private val formalRuntimeHold = FormalRuntimeHold()
    private data class ComponentDocument(val operation: String, val payload: JSONObject, val scope: String,
        val reply: (JSONObject?, String?) -> Unit)
    private var componentDocument: ComponentDocument? = null
    private var status = text(R.string.status_disconnected)
    private var identityState = JSONObject().put("state", "initializing").put("authenticated", false)
    private var identityBusy = false
    private var identityInitialized = false
    private var identityCheckPending = false
    private var pendingPlanningSidebarNavigation: ((Boolean) -> Unit)? = null
    private val planningSidebarNavigationTimeout = Runnable { cancelPlanningSidebarNavigation() }
    private var availabilityDiagnostics: JSONObject? = null
    private var availabilityDiagnosticsPending = false
    private var xingshiHandoffCleanup: JSONObject? = null
    private var xingshiHandoffCleanupWarning = false
    private val identityExpiryTask = Runnable { refreshIdentity() }
    private var identityDocumentPending = false
    private var registrationRecoveryAccount: String? = null
    private var governanceState: JSONObject? = null
    private var inspirationDraft = ""
    private var inspirationRound: JSONObject? = null
    private var inspirationBusy = false
    private var inspirationAdmissionUnknown = false
    private var inspirationError: String? = null
    private var inspirationPollPaused = false
    private var workbenchState: JSONObject? = null
    private var workbenchBusy = false
    private var workbenchRuntimeState: JSONObject? = null
    private var workbenchRuntimeUnknown = false
    private var workbenchError: String? = null
    private var workbenchFeedbackPending = false
    private var workbenchFeedbackPaused = false
    private var workbenchFeedbackError: String? = null
    private var workbenchObservationPending = false
    private var hasError = false
    private var activeRunId: String? = null
    private var activeRunSessionId: String? = null
    private var pendingInteraction: PendingUiInteraction? = null
    // The Run may already be waiting while its ordered interaction UI is absent.
    @Volatile private var waitingInteractionRunId: String? = null
    @Volatile private var interactionWaitRevision = 0L
    private val interactionProjectionPending: Boolean
        get() = activeRunId != null && waitingInteractionRunId == activeRunId && pendingInteraction == null
    private var pendingConfirmationNotice: MobileConfirmationFact? = null
    private val submittedInteractions = linkedSetOf<String>()
    private val displayedInteractions = linkedSetOf<String>()
    private var conversationStore = ConversationStore(IdentityPresentationContext(context, File(context.filesDir, "ui-locked")))
    private val conversationTargetPort = MobileConversationTargetPort()
    @Volatile private var deviceReadSession = ""
    @Volatile private var automaticTaskScope: MobileAutomaticTaskAlarm.Scope? = null
    @Volatile private var executionActivityScope: MobileExecutionDemandProjection.Scope? = null
    private var formalStateHint: String? = null
    private var automaticAlarmPending: MobileAutomaticTaskAlarm.Signal? = null
    private var automaticAlarmDispatching = false
    private var automaticRearmPending = false
    private var observedBeichenActivity = false
    private var automaticObservationPending = false
    private var automaticBootstrapScope: String? = null
    @Volatile private var automaticRequestAttempt: MobileAutomaticTaskAlarm.ConnectionAttempt? = null
    @Volatile private var automaticUserDisconnected = false
    private val automaticRecoveryNotifications = MobileAutomaticTaskRecoveryNotifications(context)
    private val automaticTaskPort: MobileAutomaticTaskPort = MobileAutomaticTaskPort(context,
        scope = { automaticTaskScope.takeIf { deviceReadSession.isNotBlank() } },
        executionScope = { executionActivityScope },
        foreground = { foreground },
        onAlarm = { signal ->
            val authority = executionActivityScope
            main.post {
                if (authority != null && authority == executionActivityScope &&
                    automaticTaskScope?.digest() == signal.scopeDigest && automaticTaskPort.hasAlarmSignal(signal)) {
                    automaticBootstrapScope = signal.scopeDigest
                    automaticAlarmPending = signal
                    dispatchAutomaticAlarm()
                } else automaticTaskPort.discardAlarmSignal(signal)
            }
        },
        onInvalidated = {
            val authority = executionActivityScope
            main.post {
                if (authority != null && authority == executionActivityScope) automaticTaskScope?.digest()?.let {
                    automaticBootstrapScope = it
                    automaticRearmPending = true
                    dispatchAutomaticAlarm()
                }
            }
        },
        onStateChanged = { state -> main.post {
            if (state.startsWith("formal.state.changed:")) {
                formalStateHint = state
                publish()
                return@post
            }
            if (state.startsWith("mobile.schedule.")) {
                if (automaticTaskPort.beichenActiveRunCount() > 0) showFailure(state)
                else { workbenchError = state; publish() }
            }
            scheduleWorkbenchMaintenance()
        } }, onActivityChanged = { count -> observeBeichenActivity(count) },
        onWorkbenchActivityChanged = { scheduleWorkbenchMaintenance(); releaseIfIdle() },
        onFormalActivityChanged = { publish() },
        onWorkbenchCompletion = {
            workbenchCompletionDrain.request()
            scheduleWorkbenchMaintenance()
        }, onWorkspaceOutputReady = { sourceWorkspaceId, authSession, generation ->
            workspaces.requestOutboundDrain(sourceWorkspaceId, authSession, generation)
        },
        // The worker only checks for an attached consumer. Actual View visibility is main-thread only.
        hasNativePreviewConsumer = { (foreground && conversationDebugVisible) || quickObserver != null },
        onNativePreviewReady = ::onNativePreviewReady)
    private val workbenchCompletionDrain = WorkbenchCompletionDrain()
    private var workbenchMaintenancePending: Long? = null
    private var workbenchMaintenanceSequence = 0L
    private var workbenchMaintenancePaused = false
    private val workbenchMaintenanceTask = Runnable { maintainWorkbench() }
    private val deviceReadPort = MobileDeviceReadPort(context,
        authenticated = { deviceReadSession.isNotBlank() }, identitySession = { deviceReadSession },
        personalWeatherSnapshot = { session -> componentActivity.get()?.personalWeatherSummary(session) },
        foreground = { foreground })
    private val phoneAlarmPort = MobilePhoneAlarmPort(context,
        authenticated = { deviceReadSession.isNotBlank() }, identitySession = { deviceReadSession },
        foreground = { foreground })
    private val speechPort: MobileSpeechPort = MobileSpeechPort(context,
        authenticated = { deviceReadSession.isNotBlank() }, identitySession = { deviceReadSession },
        foreground = { chatPresentationVisible() }, onNativeResourcesReleased = {
            refreshVoiceWakeProjection()
            voiceWake.resumeWhenIdle()
        })
    private val userAttachmentPort = MobileUserAttachmentPort(context, foreground = { chatPresentationVisible() },
        payloadCache = ::scopedMediaPayloadCache, localFiles = deviceReadPort.localFiles)
    private data class PendingUserShare(val selection: AndroidShareIngress.Selection, val identityRoot: String?,
        val conversation: String?, val expiresAt: Long)
    private var pendingUserShare: PendingUserShare? = null
    private var localReferenceRetirementPending = false
    private val handledShareClaims = linkedSetOf<String>()
    private data class UserAttachmentSelection(val activity: WeakReference<Activity>, val quickKey: String?,
        val windowGeneration: Long)
    private var userAttachmentSelection: UserAttachmentSelection? = null
    private var userAttachmentCopy: MobileUserAttachmentPort.CopyRequest? = null
    private val sequenceExecutionPort = MobileSequenceExecutionPort(context)
    var userAttachmentBusy = false
        private set
    var microphoneBusy = false
        private set
    val microphoneRecording: Boolean get() = microphoneTarget != null
    val microphonePreparing: Boolean get() = microphoneBusy && microphonePressed && microphoneTarget == null
    var microphoneStartedAt = 0L
        private set
    private var microphoneTarget: ManualMicrophoneInputTarget? = null
    private var manualMicrophoneTarget: ManualMicrophoneInputTarget? = null
    private var microphoneScopeTicket: MobileBridgeScopeFence.Ticket? = null
    private var microphoneGeneration = 0L
    private var microphonePressed = false
    private var automaticPlaybackRevoked = false
    private var wakeUserStarted = false
    private var wakeGeneration = 0L
    private var wakeBindingKey = ""
    private var wakePhase = "stopped"
    private var wakeLastError: String? = null
    private var wakeListeningWord: String? = null
    private var wakeStopping = false
    private var wakeRefreshPending = false
    private var wakeAutoPlay = false
    var voiceWakeInputBusy = false
        private set
    private var wakeCaptureTarget: MicrophoneInputTarget? = null
    @Volatile private var wakeSnapshot: MobileVoiceWakeController.Snapshot? = null
    private data class WakeResponse(val session: String, val auth: String, val generation: Long, val run: String)
    @Volatile private var wakeResponse: WakeResponse? = null
    @Volatile private var wakeDelivery: Pair<WakeResponse, String>? = null
    private data class WakeActivation(val session: String, val auth: String, val generation: Long,
        val customWord: String, val configuration: MobileVoiceWakePort.Configuration, val complete: (String?) -> Unit)
    private var wakeActivation: WakeActivation? = null
    private val voiceWake: MobileVoiceWakeController = MobileVoiceWakeController(speechPort, object : MobileVoiceWakeController.Callbacks {
        override fun interactiveMicrophoneVisible() = quickVisible()
        override fun snapshot() = wakeSnapshot
        override fun transcribe(target: MicrophoneInputTarget, captureTicket: String,
            stillCurrent: () -> Boolean, completion: (JSONObject) -> Unit) {
            MobileDiagnosticLog.record("wake.transcription.queued", "foreground=$foreground")
            enqueue(lane = MobileBridgeLane.SPEECH_INPUT, onDiscarded = {
                completion(JSONObject().put("_host_error", JSONObject().put("code", "mobile.wake.capture_scope_changed")))
            }, task = {
                MobileDiagnosticLog.record("wake.transcription.started")
                check(stillCurrent()) { "mobile.wake.capture_scope_changed" }
                call("prepare_speech", File(context.filesDir, "beichen").absolutePath)
                check(stillCurrent()) { "mobile.wake.capture_scope_changed" }
                call("component_invoke", "speech", "transcribe_microphone", JSONObject()
                    .put("capture_ticket", captureTicket).toString()).also {
                    check(stillCurrent()) { "mobile.wake.capture_scope_changed" }
                    if (!it.has("_host_error")) microphoneTranscript(it, captureTicket)
                }
            }, success = { result ->
                MobileDiagnosticLog.record("wake.transcription.completed", "ok=${!result.has("_host_error")}")
                completion(result)
            }, failure = { error ->
                MobileDiagnosticLog.record("wake.transcription.failed", error)
                completion(JSONObject().put("_host_error", JSONObject().put("code", error)))
            })
        }
        override fun submitVoice(target: MicrophoneInputTarget, text: String,
            stillCurrent: () -> Boolean, completion: (MobileVoiceWakeController.Submission) -> Unit) {
            val interaction = pendingInteraction?.takeIf { it.kind == "input" && it.runId == activeRunId }?.interactionId
            if (!stillCurrent() || !target.matches(selectedProjection.metadata.sessionId, deviceReadSession,
                    activeRunId, interaction)) {
                completion(MobileVoiceWakeController.Submission.Rejected("mobile.wake.capture_scope_changed")); return
            }
            val generation = wakeGeneration
            val admitted: (String?, String?) -> Unit = { id, error ->
                if (id == null) completion(MobileVoiceWakeController.Submission.Rejected(error ?: "mobile.wake.submission_failed"))
                else {
                    val bound = WakeResponse(target.sessionId, target.authSessionId, generation, id)
                    wakeResponse = bound
                    completion(MobileVoiceWakeController.Submission.Accepted(id) {
                        wakeResponse == bound && wakeSnapshot?.let {
                            it.enabled && it.sessionId == bound.session && it.authSessionId == bound.auth &&
                                it.generation == bound.generation
                        } == true
                    })
                }
            }
            if (target.runId != null) interact(text, "", VOICE_INPUT_MODALITY,
                stillCurrent = stillCurrent, admitted = admitted)
            else submit(text, VOICE_INPUT_MODALITY, stillCurrent = stillCurrent, admitted = admitted)
        }
        override fun onState(state: String) {
            if (state.startsWith("mobile.")) {
                MobileDiagnosticLog.record("wake.error", state)
                wakeLastError = state
            }
            if (state == "acknowledging") { wakeCaptureTarget = wakeSnapshot?.captureTarget; wakeLastError = null }
            if (state == "listening") wakeLastError = null
            wakePhase = state
            voiceWakeInputBusy = state in setOf("acknowledging", "arming_capture", "capturing", "transcribing")
            if (!voiceWakeInputBusy) wakeCaptureTarget = null
            if (state == "stopped") {
                wakeUserStarted = false
                wakeListeningWord = null
                wakeResponse = null
                wakeDelivery = null
            }
            if (!wakeStopping) publish()
        }
    })
    private val completionNotifications = MobileCompletionNotifications(context, MainActivity::class.java,
        currentAuthenticatedScope = ::notificationScope,
        targetIsVisible = ::notificationTargetVisible,
        openVisibleConversation = { scope, session ->
            notificationTargetVisible(scope, session) && selectConversation(session)
        }, foreground = { foreground })
    private val activityCursors = linkedMapOf<String, Long>().apply { putAll(conversationStore.activityCursors()) }
    private val identityPresentationStores = linkedMapOf<String, ConversationStore>()
    private var displayProfile = UiDisplayProfile.resolve(conversationStore.displayPercent())
    @Volatile private var selectedProjection = conversationStore.projection(conversationStore.selected().sessionId)
    private var historyWindow = 200
    private var conversationPage = 0L
    private var conversations = conversationStore.visible(CONVERSATION_PAGE_SIZE)
    private var conversationPages = (conversationStore.visibleCount() - 1).coerceAtLeast(0) / CONVERSATION_PAGE_SIZE + 1
    private var moreConversations = conversationPages > 1
    private var conversationRevision = 0L
    private val seenResponses = linkedSetOf<String>()
    private val pendingAcks = linkedMapOf<String, DeliveryLease>()
    private val pendingCompletionTargets = linkedMapOf<String, Pair<String, String>>()
    private val activityBacklogRuns = mutableSetOf<String>()
    private val ackInFlight = mutableMapOf<String, BridgeAttempt>()
    private val unverifiedAcks = mutableMapOf<String, DeliveryLease>()
    private val terminalStatuses = setOf("completed", "failed", "cancelled", "timed_out")

    private val pollTask = Runnable {
        if (needsPoll()) poll()
    }
    private val inspirationPollTask = Runnable {
        if (needsInspirationPoll()) refreshInspiration(automatic = true)
    }

    fun attach(listener: (HubUiState) -> Unit) {
        petReplyEvents.clear()
        petRuntime.clearReply()
        observer = listener
        if (ready) recoveryRequired = true
        publish()
        if (!identityInitialized && !identityBusy) initializeIdentity()
    }

    fun detach(listener: (HubUiState) -> Unit) {
        if (observer !== listener) return
        cancelPlanningSidebarNavigation()
        petReplyEvents.clear()
        observer = null
        foreground = false
        synchronizeConfirmationNotice()
        workspaces.foreground(false)
        petRuntime.setAppForeground(false)
        refreshVoiceWakeProjection()
        planningChanges.setForeground(false)
        componentSurfaces.values.forEach { it.setForeground(false) }
        main.removeCallbacks(pollTask)
        main.removeCallbacks(inspirationPollTask)
        schedulePoll()
        releaseIfIdle()
    }

    fun setForeground(listener: (HubUiState) -> Unit, value: Boolean) {
        if (observer !== listener) return
        if (!value) cancelPlanningSidebarNavigation()
        if (!value) petReplyEvents.clear()
        if (!value && !quickVisible()) { cancelMicrophone(); speechPort.onBackground() }
        val changed = foreground != value
        if (!value && changed) automaticTaskPort.onBackground()
        foreground = value
        if (!value) synchronizeConfirmationNotice()
        workspaces.foreground(value)
        if (value && changed) automaticTaskPort.onForeground()
        petRuntime.setAppForeground(value)
        if (changed) {
            conversationDebugGeneration++
            conversationDebugHistoryKey = null
            if (!value) conversationDebugEntries = emptyList()
        }
        if (!value) {
            val activation = wakeActivation
            wakeActivation = null
            activation?.complete?.invoke("mobile.wake.foreground_required")
        }
        refreshVoiceWakeProjection()
        planningChanges.bind(currentPlanningScope())
        planningChanges.setForeground(value)
        componentSurfaces.values.forEach { it.setForeground(value) }
        main.removeCallbacks(pollTask)
        main.removeCallbacks(inspirationPollTask)
        if (!value) foregroundRecoveryTicket = null
        if (value && changed && !identityDocumentPending) {
            if (identityInitialized) refreshIdentity(retryDeviceLocked = true)
            if (!ready && suspended && !closing && !busy && !identityDocumentPending) {
                config?.let { openSession(it) }
            } else if (ready && !closing) {
                foregroundRecoveryTicket = requestScopeFence.capture()
                requestRecovery()
            }
            scheduleInspirationPoll()
        } else {
            schedulePoll()
            releaseIfIdle()
        }
    }

    private fun canDraftDuringRecovery() = ready && recoveryRequired && !pollPaused && !closing &&
        !busy && !identityCheckPending && formalIdentityAvailable() && !userAttachmentBusy && executionDemand == null

    private fun visibleStatus() = if (unverifiedAcks.isNotEmpty() && ready && formalIdentityAvailable() &&
        !hasError && !busy && !recoveryRequired && activeRunId == null) text(R.string.status_receipt_unknown) else status

    // Incidental state reads never build the optional visible-chat reasoning projection.
    fun snapshot() = HubUiState(visibleStatus(), ready && !recoveryRequired, busy || identityBusy || userAttachmentBusy || (recoveryRequired && !pollPaused),
        activeRunId, selectedProjection.messages, hasError, pendingInteraction, selectedProjection.messageOffset,
        selectedProjection.metadata, selectedProjection.draft, selectedProjection.scrollY, selectedProjection.followBottom,
        conversations, moreConversations, conversationPage > 0, conversationPage + 1, conversationPages,
        conversationRevision, activeRunSessionId,
        activeRunSessionId?.let { conversationStore.find(it)?.label }.orEmpty(), displayProfile.percent,
        JSONObject(identityState.toString()), identityBusy || identityCheckPending, governanceState?.let { JSONObject(it.toString()) },
        inspirationRound?.let { JSONObject(it.toString()) }, inspirationBusy, inspirationPending(),
        inspirationAdmissionUnknown, inspirationError, workbenchState?.let { JSONObject(it.toString()) }, workbenchError,
        ready && !closing, workbenchFeedbackPending, workbenchFeedbackPaused, workbenchFeedbackError, formalRuntimeHold.pending,
        petReplyEvents.peek(), workbenchBusy = workbenchBusy, cognitionBackup = JSONObject(cognitionBackupState.toString()),
        xingshiHandoffCleanup = xingshiHandoffCleanup?.let { JSONObject(it.toString()) },
        xingshiHandoffCleanupWarning = xingshiHandoffCleanupWarning,
        formalLibraryReadBlocked = automaticTaskPort.formalActiveJobCount() > 0,
        formalStateHint = formalStateHint, interactionProjectionPending = interactionProjectionPending,
        interactionWaitRevision = interactionWaitRevision, canDraftDuringRecovery = canDraftDuringRecovery())

    fun currentLocalChatMediaScope(sessionId: String): String? {
        if (selectedProjection.metadata.sessionId != sessionId) return null
        val identity = identityState
        if (!identity.optBoolean("authenticated") || !identity.optBoolean("formal_ready") ||
            identity.optBoolean("native_identity_unknown")) return null
        val auth = identity.optString("auth_session_id").takeIf { it.isNotBlank() } ?: return null
        return "$auth|${identity.optLong("generation")}\u0000$sessionId"
    }

    fun currentPreview(sessionId: String): NativeChatPreview? = nativePreview?.takeIf {
        ((foreground && conversationDebugVisible) || quickVisible()) && !closing && !identityBusy && !pollPaused && !hasError &&
            it.runId == activeRunId && activeRunSessionId == sessionId && currentLocalChatMediaScope(sessionId) != null
    }

    private fun onNativePreviewReady(runId: String, sessionId: String, invocationId: String) {
        val ticket = requestScopeFence.capture() ?: return
        fun current() = requestScopeFence.accepts(ticket) && executionNeedsPoll && !closing && !identityBusy &&
            !pollPaused && !hasError && runId != cancelledPreviewRun && activeRunId == runId &&
            activeRunSessionId == sessionId && selectedProjection.metadata.sessionId == sessionId &&
            nativePreview?.invocation != invocationId && ((foreground && conversationDebugVisible) || quickVisible())
        if (!current()) return
        if (pollPending) pendingNativePreviewPoll = ::current
        else schedulePoll(0L)
    }

    private fun takeNativePreviewPollHint(): Boolean {
        val hint = pendingNativePreviewPoll
        pendingNativePreviewPoll = null
        return hint?.invoke() == true
    }

    fun replyReady(responseId: String) = foreground && conversationDebugVisible && !closing &&
        !identityBusy && responseId !in pendingAcks && responseId !in ackInFlight && responseId !in unverifiedAcks

    fun verifyReply(key: ReplyProofTarget, source: String, complete: (JSONObject?) -> Unit) {
        val scope = currentLocalChatMediaScope(key.session)
        val ticket = requestScopeFence.capture()
        if (scope == null || ticket == null || !replyReady(key.response)) return complete(null)
        val generation = conversationDebugGeneration
        enqueue(lane = MobileBridgeLane.LOCAL_METADATA,
            onDiscarded = { complete(null) },
            task = { call("read_reply_projection", key.session, key.run, key.response, key.hash,
                ticket.scope.session, ticket.scope.generation, source) },
            success = { result ->
                complete(result.takeIf { generation == conversationDebugGeneration &&
                    currentLocalChatMediaScope(key.session) == scope && replyReady(key.response) })
            },
            failure = { complete(null) })
    }

    fun localMediaDescriptor(message: ChatMessage): ChatMediaDescriptor? = message.localChatMediaDescriptor()

    fun localMediaItem(message: ChatMessage, sessionId: String, saveActivity: MainActivity? = null,
        current: () -> Boolean = { true }): ChatMediaItem? {
        val descriptor = localMediaDescriptor(message) ?: return null
        fun scopeChanged() = IllegalStateException("mobile.chat_media.scope_changed")
        fun reader(request: ((JSONObject?, String?) -> Unit) -> Unit): ((Result<ChatMediaPayload>) -> Unit) -> Unit = read@{ complete ->
            if (!current()) { complete(Result.failure(scopeChanged())); return@read }
            request { result, error ->
                val failure = error ?: result?.optJSONObject("_host_error")?.optString("code")
                if (!current()) complete(Result.failure(scopeChanged()))
                else if (failure != null || result == null) complete(Result.failure(
                    if (failure == "mobile.chat_media.expired") ChatMediaExpiredException()
                    else IllegalStateException(failure ?: "mobile.chat_media.unavailable")))
                else ChatMediaDecoder.execute({
                    val payload = runCatching {
                        val encoded = result.getString("content_base64")
                        require(encoded.length <= 24 * 1024 * 1024)
                        ChatMediaPayload(result.getString("mime_type"), bytes = android.util.Base64.decode(encoded, android.util.Base64.NO_WRAP))
                    }
                    main.post { complete(if (current()) payload else Result.failure(scopeChanged())) }
                }, { complete(Result.failure(it)) })
            }
        }
        fun available(verifiedMime: (JSONObject) -> String? = { null },
            request: ((JSONObject?, String?) -> Unit) -> Unit): ((Result<ChatMediaAvailability>) -> Unit) -> Unit = check@{ complete ->
            if (!current()) { complete(Result.failure(scopeChanged())); return@check }
            request { result, error ->
                val failure = error ?: result?.optJSONObject("_host_error")?.optString("code")
                when {
                    !current() -> complete(Result.failure(scopeChanged()))
                    failure == "mobile.chat_media.expired" -> complete(Result.success(ChatMediaAvailability(false)))
                    failure != null || result == null -> complete(Result.failure(IllegalStateException(failure ?: "mobile.chat_media.unavailable")))
                    else -> complete(runCatching { ChatMediaAvailability(result.getBoolean("available"), verifiedMime(result)) })
                }
            }
        }
        message.attachment?.let { attachment ->
            return ChatMediaItem(descriptor,
                read = if (attachment.previewable()) reader { requestResponseAttachmentPreview(attachment, it) } else null,
                save = if (saveActivity != null && attachment.exportableHint) ({ mime ->
                    beginResponseAttachmentSave(saveActivity, mime?.let { attachment.copy(mimeType = it) } ?: attachment)
                }) else null,
                availability = available(attachment::verifiedLegacyNoteMime) { requestResponseAttachmentAvailability(attachment, it) })
        }
        message.userAttachment?.let { attachment ->
            return ChatMediaItem(descriptor,
                read = if (attachment.sizeBytes in 1..OwnedUserAttachmentReader.MAX_PREVIEW_BYTES)
                    reader { requestUserAttachmentPreview(attachment, sessionId, it) } else null,
                save = if (saveActivity != null && attachment.sizeBytes in 0..MobileUserAttachmentPort.MAX_FILE_BYTES)
                    ({ beginUserAttachmentSave(saveActivity, attachment, sessionId) }) else null,
                availability = available { requestUserAttachmentAvailability(attachment, sessionId, it) })
        }
        message.sticker?.let { sticker ->
            return ChatMediaItem(descriptor,
                read = reader { requestFrameworkStickerPreview(sticker, sessionId, it) },
                save = if (saveActivity != null) ({ beginFrameworkStickerSave(saveActivity, sticker, sessionId) }) else null,
                availability = available { requestFrameworkStickerAvailability(sticker, sessionId, it) })
        }
        return null
    }

    private fun quickKey() = listOf(selectedProjection.metadata.sessionId, deviceReadSession,
        identityState.optLong("generation").toString()).joinToString(":")

    private fun quickState(): QuickConversationState {
        val usable = formalIdentityAvailable() && ready && !recoveryRequired && !closing
        val canEdit = !busy && !identityBusy && !userAttachmentBusy && !(recoveryRequired && !pollPaused)
        val ownsRun = activeRunSessionId == selectedProjection.metadata.sessionId
        val canSend = formalIdentityAvailable() && canEdit && !closing && !channelMutationPending && executionDemand == null &&
            !microphoneBusy && !voiceWakeInputBusy && !userAttachmentBusy && !interactionProjectionPending &&
            manualConversationInputAllowed(activeRunId, activeRunSessionId,
                selectedProjection.metadata.sessionId, pendingInteraction?.kind)
        val canAddMedia = canSend && userAttachmentPort.snapshot().size < MobileUserAttachmentPort.MAX_FILES
        val live = if (usable && quickVisible()) currentPreview(selectedProjection.metadata.sessionId) else null
        return QuickConversationState(quickKey(), selectedProjection.metadata.label, visibleStatus(), usable, canSend,
            canSend && !recoveryRequired,
            microphoneRecording, microphoneBusy, microphoneStartedAt,
            if (formalIdentityAvailable()) selectedProjection.messages
                .filter { it.role != MessageRole.SYSTEM || it.isError || isConfirmationNotice(it) }.takeLast(16) else emptyList(),
            usable && !busy && ownsRun && pendingInteraction != null && pendingInteraction?.kind != "input",
            microphoneBusy || executionDemand != null || (activeRunId != null && !busy && !closing),
            canEdit = canEdit || canDraftDuringRecovery(),
            attachments = if (formalIdentityAvailable()) userAttachments() else emptyList(),
            canAttach = canAddMedia, canUseStickers = canAddMedia,
            hasActiveTask = microphoneBusy || executionDemand != null || activeRunId != null,
            liveId = live?.let { it.runId + ":" + it.invocation }, liveText = live?.text)
    }

    private fun quickStickerScope(key: String): String? {
        if (!quickVisible() || key != quickKey() || !quickState().canSend) return null
        return "$key\u0000${QuickConversationService.dismissalGeneration()}\u0000$activeRunId\u0000${pendingInteraction?.interactionId}\u0000$interactionWaitRevision"
    }

    fun quickHost(): QuickConversationHost = object : QuickConversationHost {
        @Volatile private var mediaWindowGeneration: Long? = null
        override fun attach(visible: () -> Boolean, listener: (QuickConversationState) -> Unit) {
            quickVisible = visible; quickObserver = listener
            mediaWindowGeneration = QuickConversationService.dismissalGeneration()
            if (!identityInitialized && !identityBusy) initializeIdentity()
            else if (formalIdentityAvailable() && !ready && suspended && !busy && !closing) config?.let { openSession(it) }
            listener(quickState())
        }
        override fun detach() {
            mediaWindowGeneration = null
            quickObserver = null; quickVisible = { false }
            userAttachmentSelection?.takeIf { it.quickKey != null }?.activity?.get()?.let(::detachUserAttachments)
            synchronizeConfirmationNotice()
            if (quickMicrophoneRequested) cancelMicrophone()
            quickMicrophoneRequested = false
            if (!foreground) speechPort.onBackground()
            releaseIfIdle()
        }
        override fun state() = quickState()
        override fun mediaDisplayProfile() = displayProfile
        override fun mediaScope(key: String): String? {
            val generation = mediaWindowGeneration ?: return null
            if (generation != QuickConversationService.dismissalGeneration() || key != quickKey() ||
                !formalIdentityAvailable() || closing) return null
            return currentLocalChatMediaScope(selectedProjection.metadata.sessionId)?.let { "$it\u0000$generation" }
        }
        override fun mediaItem(key: String, message: ChatMessage, visible: () -> Boolean): ChatMediaItem? {
            val scope = mediaScope(key) ?: return null
            if (message !in selectedProjection.messages) return null
            return localMediaItem(message, selectedProjection.metadata.sessionId,
                current = { visible() && mediaScope(key) == scope })?.takeIf { it.descriptor.isImage }
        }
        override fun send(value: String, key: String, restore: () -> Unit, accepted: () -> Unit) {
            if (!quickVisible() || key != quickKey() || !quickState().canSend) return
            val attachmentTokens = userAttachments().map { it.token }
            if (value.isBlank() && attachmentTokens.isEmpty()) return
            val generation = QuickConversationService.dismissalGeneration()
            val current = { quickVisible() && key == quickKey() && generation == QuickConversationService.dismissalGeneration() }
            if (pendingInteraction?.kind == "input" && activeRunSessionId == selectedProjection.metadata.sessionId)
                interact(value, "", accepted = accepted, stillCurrent = current, attachmentTokens = attachmentTokens, quickWindow = true)
            else submit(value, accepted = accepted, stillCurrent = current, attachmentTokens = attachmentTokens,
                quickWindow = true, restoreQuickDraft = restore)
        }
        override fun beginAttachments(activity: Activity, key: String): Boolean {
            if (!quickVisible() || key != quickKey() || !quickState().canAttach) return false
            return beginUserAttachments(activity, key)
        }
        override fun finishAttachments(activity: Activity, key: String, requestCode: Int, resultCode: Int, data: Intent?) {
            val selection = userAttachmentSelection ?: return
            if (selection.activity.get() !== activity || selection.quickKey != key) return
            if (!quickVisible() || key != quickKey() || selection.windowGeneration != QuickConversationService.dismissalGeneration()) {
                detachUserAttachments(activity); return
            }
            userAttachmentResult(activity, requestCode, resultCode, data)
        }
        override fun detachAttachments(activity: Activity) = detachUserAttachments(activity)
        override fun removeAttachment(token: String, key: String) {
            if (!quickVisible() || key != quickKey() || !quickState().canSend) return
            removeUserAttachment(token)
        }
        override fun stickerScope(key: String) = quickStickerScope(key)
        override fun requestSticker(key: String, operation: String, args: JSONObject, done: (JSONObject?, String?) -> Unit) {
            val scope = quickStickerScope(key)
            if (scope == null) { done(null, "mobile.framework_stickers.scope_changed"); return }
            requestFrameworkSticker(operation, args) { value, error ->
                if (scope != quickStickerScope(key)) done(null, "mobile.framework_stickers.scope_changed")
                else done(value, error)
            }
        }
        override fun decodeSticker(key: String, ticket: String, mime: String, done: (Drawable?, String?) -> Unit) {
            val scope = quickStickerScope(key)
            if (scope == null) { done(null, "mobile.framework_stickers.scope_changed"); return }
            ChatMediaDecoder.execute({
                val result = runCatching { MobileMemeLibrary.decodePreview(ticket, mime) }
                main.post {
                    if (scope != quickStickerScope(key)) {
                        (result.getOrNull() as? AnimatedImageDrawable)?.stop()
                        done(null, "mobile.framework_stickers.scope_changed")
                    } else done(result.getOrNull(), if (result.isFailure) "mobile.memes.preview_invalid" else null)
                }
            }, { done(null, "mobile.memes.preview_invalid") })
        }
        override fun sendSticker(key: String, id: String, done: (String?) -> Unit) {
            val scope = quickStickerScope(key)
            if (scope == null || !quickState().canUseStickers) { done("mobile.framework_stickers.scope_changed"); return }
            val sessionId = selectedProjection.metadata.sessionId
            val awaitingInput = pendingInteraction?.kind == "input" && activeRunSessionId == sessionId
            val generation = QuickConversationService.dismissalGeneration()
            val waitRevision = interactionWaitRevision
            registerFrameworkStickerLocal(id, sessionId) { value, error ->
                val token = value?.optString("token")?.takeIf { it.matches(Regex("[0-9a-f]{32}")) }
                if (scope != quickStickerScope(key)) {
                    token?.let { userAttachmentPort.remove(it) }
                    done("mobile.framework_stickers.scope_changed"); return@registerFrameworkStickerLocal
                }
                val failure = value?.optJSONObject("_host_error")?.optString("code")
                if (error != null || !failure.isNullOrBlank() || token == null) {
                    done(error ?: failure ?: "mobile.framework_stickers.invalid_response"); return@registerFrameworkStickerLocal
                }
                val current = { quickVisible() && key == quickKey() && generation == QuickConversationService.dismissalGeneration() &&
                    interactionWaitRevision == waitRevision }
                val admitted: (String?, String?) -> Unit = { run, problem ->
                    done(if (run != null && problem == null) null else problem ?: "mobile.framework_stickers.send_unconfirmed")
                }
                if (awaitingInput)
                    interact("", "", stillCurrent = current, admitted = admitted, attachmentTokens = listOf(token), preserveComposerDraft = true)
                else submit("", stillCurrent = current, admitted = admitted, attachmentTokens = listOf(token), preserveComposerDraft = true)
            }
        }
        override fun reply(decision: String, key: String) {
            if (!quickVisible() || key != quickKey() || !quickState().confirmation) return
            interact("", decision, stillCurrent = { quickVisible() && key == quickKey() })
        }
        override fun microphone() {
            if (!quickVisible()) return
            if (microphoneRecording) finishMicrophone()
            else if (quickState().canRecord) startMicrophone(fromQuick = true)
        }
        override fun cancel() { if (quickVisible()) cancelActive() }
    }
    fun currentConfig(): ModelConfig? = config
    fun missingPrimaryModelBinding(): Boolean = modelBindingMissing == true
    fun currentDisplayProfile(): UiDisplayProfile = displayProfile
    fun currentIdentity(): JSONObject = JSONObject(identityState.toString())

    fun configureCatalog() = configure(ModelConfig("", "", "", false, useCatalog = true))

    fun channelConfigurationSaved(owner: MobileChannelOwner = MobileChannelOwner.BEICHEN) {
        if (owner == MobileChannelOwner.BEICHEN) {
            modelBindingMissing = null
            config = ModelConfig("", "", "", false, useCatalog = true)
            suspended = false
        }
        publish()
    }

    private fun formalIdentityAvailable(): Boolean = identityState.optBoolean("authenticated") &&
        identityState.optBoolean("formal_ready") && !identityState.optBoolean("native_identity_unknown") && !identityBusy

    fun beichenTokenUsageTicket(): MobileBridgeScopeFence.Ticket? =
        if (foreground && !identityCheckPending && formalIdentityAvailable()) requestScopeFence.capture() else null

    fun readBeichenTokenUsage(ticket: MobileBridgeScopeFence.Ticket, complete: (BeichenTokenUsageSnapshot?) -> Unit) {
        if (beichenTokenUsageTicket() != ticket) { complete(null); return }
        enqueue(lane = MobileBridgeLane.LOCAL_METADATA, secrets = emptyList(), onDiscarded = { complete(null) },
            task = { call("beichen_token_usage", ticket.scope.session, ticket.scope.generation) },
            success = { result ->
                complete(if (beichenTokenUsageTicket() == ticket) runCatching { BeichenTokenUsageSnapshot.parse(result) }.getOrNull() else null)
            }, failure = { complete(null) })
    }

    private fun runtimeChangeBlocked(allowVoiceWakeInput: Boolean = false): Boolean = channelMutationPending || executionDemand != null || busy || identityBusy ||
        activeRunId != null || closing || (recoveryRequired && !pollPaused) || formalRuntimeHold.pending ||
        (identityDocumentPending && !cognitionCopyPending()) || microphoneBusy || (voiceWakeInputBusy && !allowVoiceWakeInput) ||
        userAttachmentBusy || automaticAlarmPending != null || automaticRearmPending || automaticAlarmDispatching ||
        executionNeedsPoll || pollPending || outboxDrainNeeded || pendingAcks.isNotEmpty() || ackInFlight.isNotEmpty() ||
        automaticTaskPort.beichenActiveRunCount() > 0

    private fun ensureExecutionReady(onReady: () -> Unit, onFailure: (String) -> Unit, voiceWakeInput: Boolean = false) {
        if (!formalIdentityAvailable()) {
            onFailure("component.identity_unavailable"); return
        }
        if (ready && !recoveryRequired && !closing) { onReady(); return }
        if (ready && recoveryRequired && !pollPaused && !closing && executionDemand == null &&
            !busy && activeRunId == null && !channelMutationPending && !identityBusy && !microphoneBusy) {
            executionDemand = ExecutionDemand(identityState.optString("auth_session_id"),
                identityState.optLong("generation"), voiceWakeInput, onReady, onFailure)
            MobileDiagnosticLog.record("execution.await_startup_poll")
            schedulePoll(0L)
            return
        }
        if (runtimeChangeBlocked(allowVoiceWakeInput = voiceWakeInput)) {
            MobileDiagnosticLog.record("execution.blocked", "ready=$ready busy=$busy recovery=$recoveryRequired poll=$pollPending active=${activeRunId != null} outbox=$outboxDrainNeeded acks=${pendingAcks.size} native=${automaticTaskPort.beichenActiveRunCount()}")
            onFailure("mobile.channels.runtime_busy"); return
        }
        executionDemand = ExecutionDemand(identityState.optString("auth_session_id"),
            identityState.optLong("generation"), voiceWakeInput, onReady, onFailure)
        automaticUserDisconnected = false
        clearAutomaticRequest()
        openSession(config ?: ModelConfig("", "", "", false, useCatalog = true))
    }

    private fun failExecutionDemand(error: String): Boolean {
        val demand = executionDemand ?: return false
        executionDemand = null
        demand.failed(error)
        return true
    }

    private fun completeExecutionDemand() {
        val demand = executionDemand ?: return
        if (!formalIdentityAvailable() || demand.scope != identityState.optString("auth_session_id") ||
            demand.generation != identityState.optLong("generation")) {
            executionDemand = null; demand.failed("component.scope_changed")
        } else {
            executionDemand = null
            if (runtimeChangeBlocked(allowVoiceWakeInput = demand.voiceWakeInput)) {
                // A successful open still drains receipts asynchronously. Keep the
                // original request rather than forcing the user to send it twice.
                executionDemand = demand
                MobileDiagnosticLog.record("execution.await_reconciliation")
            } else {
                MobileDiagnosticLog.record("execution.reconciled")
                demand.ready()
            }
        }
    }

    fun requestExecutionModule(module: String, operation: String, payload: JSONObject, reply: (JSONObject?, String?) -> Unit) {
        if (module == "workbench") { requestModule(module, operation, payload, reply); return }
        val scope = identityState.optString("auth_session_id")
        val generation = identityState.optLong("generation")
        val originalPayload = JSONObject(payload.toString())
        ensureExecutionReady(onReady = {
            if (!identityState.optBoolean("authenticated") || scope != identityState.optString("auth_session_id") ||
                generation != identityState.optLong("generation")) reply(null, "component.scope_changed")
            else requestModule(module, operation, originalPayload, reply)
        }, onFailure = { error -> reply(null, error) })
    }

    fun workspaceClient(): WorkspaceClientOwner = workspaces

    // This port is native-only. No component/WebView module can request proofs or ingress.
    private fun invokeWorkspace(operation: String, payload: JSONObject): JSONObject {
        check(Looper.myLooper() != Looper.getMainLooper()) { "workspace.background_required" }
        val result = CompletableFuture<JSONObject>()
        val request = JSONObject(payload.toString())
        fun fail(code: String) { result.completeExceptionally(WorkspaceException(code)) }
        main.post {
            if (!formalIdentityAvailable() || closing || identityBusy) {
                fail("workspace.identity_unavailable"); return@post
            }
            val ticket = requestScopeFence.capture()
            val identity = JSONObject(identityState.toString())
            fun admitted() {
                if (result.isDone) return
                if (!requestScopeFence.accepts(ticket) || closing) {
                    fail("workspace.scope_changed"); return
                }
                enqueue(lane = if (operation == "receive_events") MobileBridgeLane.BEICHEN else MobileBridgeLane.LOCAL_METADATA,
                    secrets = emptyList(), onDiscarded = { fail("workspace.scope_changed") },
                    task = {
                        check(!result.isDone) { "workspace.host_timeout" }
                        if (operation == "prepare_local") call("prepare_local", File(context.filesDir, "beichen").absolutePath)
                        else if (operation == "human_profile") WorkspaceHumanProfile.read(context, identity,
                            call("workspace_invoke", "public_credential", "{}"), WorkspaceHumanProfile.clientVersion(request))
                        else if (operation == "appearance_manifest_validate")
                            call("workspace_appearance_invoke", operation, request.toString())
                        else call("workspace_invoke", operation, request.toString(),
                            keepFailureReceipt = operation == "activation_prepare_v3")
                    }, success = { response ->
                        if (operation == "receive_events" && response.optBoolean("execution_pending")) {
                            executionNeedsPoll = true
                            schedulePoll()
                        }
                        MobileDiagnosticLog.captureWorkspace(operation, response)
                        if (operation == "activation_prepare_v3" && response.opt("ok") == false) {
                            val code = response.opt("error") as? String
                            fail(code?.takeIf { it.matches(Regex("(?:workspace|mobile|identity|xingshi)\\.[A-Za-z0-9_.-]{1,160}")) }
                                ?: "workspace.host_unavailable")
                        } else result.complete(response)
                    }, failure = { message ->
                        fail(Regex("(?:workspace|mobile|identity|xingshi)\\.[A-Za-z0-9_.-]+")
                            .find(message)?.value ?: "workspace.host_unavailable")
                    })
            }
            if (operation == "local_profile") {
                // Explicit native receiving consent may prepare the normal owner before its first profile exists.
                enqueue(lane = MobileBridgeLane.LOCAL_METADATA, secrets = emptyList(),
                    onDiscarded = { fail("workspace.scope_changed") },
                    task = { call("workspace_invoke", "receive_settings", "{}") },
                    success = { permission ->
                        if (!requestScopeFence.accepts(ticket) || closing) fail("workspace.scope_changed")
                        else if (permission.opt("join_connected_servers") == true)
                            ensureExecutionReady(onReady = { admitted() }, onFailure = { fail(it) })
                        else admitted()
                    }, failure = { message -> fail(Regex("(?:workspace|mobile|identity|xingshi)\\.[A-Za-z0-9_.-]+")
                        .find(message)?.value ?: "workspace.receive_authorization_failed") })
            } else if (operation == "receive_events") {
                // Check native-owned receive permission before preparing a model owner.
                enqueue(lane = MobileBridgeLane.LOCAL_METADATA, secrets = emptyList(),
                    onDiscarded = { fail("workspace.scope_changed") },
                    task = { call("workspace_invoke", "receive_authorization",
                        JSONObject().put("session_handle", request.getString("session_handle")).toString()) },
                    success = { permission ->
                        if (!requestScopeFence.accepts(ticket) || closing) fail("workspace.scope_changed")
                        else if (permission.opt("join_connected_servers") != true) fail("workspace.receive_disabled")
                        else ensureExecutionReady(onReady = { admitted() }, onFailure = { fail(it) })
                    }, failure = { message -> fail(Regex("(?:workspace|mobile|identity|xingshi)\\.[A-Za-z0-9_.-]+")
                        .find(message)?.value ?: "workspace.receive_authorization_failed") })
            } else admitted()
        }
        return try { result.get(45, TimeUnit.SECONDS) }
        catch (failure: Exception) {
            result.completeExceptionally(failure)
            throw (failure.cause as? WorkspaceException ?: WorkspaceException("workspace.host_timeout",
                operation in setOf("receive_events", "settle_outbound")))
        }
    }

    fun requestFrameworkSticker(operation: String, payload: JSONObject, reply: (JSONObject?, String?) -> Unit) {
        if (operation !in setOf("status", "choose", "catalog", "query", "manage", "preview", "prepare")) {
            reply(null, "mobile.framework_stickers.operation_not_allowed"); return
        }
        val ticket = requestScopeFence.capture()
        if (ticket == null || !formalIdentityAvailable() || closing) { reply(null, "mobile.framework_stickers.scope_changed"); return }
        val arguments = payload.toString()
        enqueue(lane = MobileBridgeLane.LOCAL_METADATA, secrets = emptyList(),
            onDiscarded = { reply(null, "mobile.framework_stickers.scope_changed") }, task = {
                check(requestScopeFence.accepts(ticket)) { "mobile.framework_stickers.scope_changed" }
                call("framework_sticker_call", operation, arguments, ticket.scope.session, ticket.scope.generation, keepFailureReceipt = true)
            }, success = { result -> settleFrameworkStickerResult(ticket, result, reply) }, failure = { code -> reply(null, code) })
    }

    fun requestFrameworkStickerImport(image: MobileMemeLibrary.Selected, tags: List<String>, revision: Long,
        reply: (JSONObject?, String?) -> Unit) {
        val ticket = requestScopeFence.capture()
        if (ticket == null || !formalIdentityAvailable() || closing || image.bytes.size !in 1..MobileMemeDocuments.MAX_IMAGE_BYTES) {
            reply(null, "mobile.framework_stickers.scope_changed"); return
        }
        enqueue(lane = MobileBridgeLane.USER_ATTACHMENT_IMPORT, secrets = emptyList(),
            onDiscarded = { reply(null, "mobile.framework_stickers.scope_changed") }, task = {
                check(requestScopeFence.accepts(ticket)) { "mobile.framework_stickers.scope_changed" }
                call("framework_sticker_import", image.bytes, image.mime, JSONArray(tags).toString(), revision,
                    ticket.scope.session, ticket.scope.generation, keepFailureReceipt = true)
            }, success = { result -> settleFrameworkStickerResult(ticket, result, reply) }, failure = { code -> reply(null, code) })
    }

    fun registerFrameworkStickerLocal(stickerId: String, sessionId: String, reply: (JSONObject?, String?) -> Unit) {
        val ticket = requestScopeFence.capture()
        if (ticket == null || !formalIdentityAvailable() || closing || selectedProjection.metadata.sessionId != sessionId) {
            reply(null, "mobile.framework_stickers.scope_changed"); return
        }
        enqueue(lane = MobileBridgeLane.USER_ATTACHMENT_IMPORT, secrets = emptyList(),
            onDiscarded = { reply(null, "mobile.framework_stickers.scope_changed") }, task = {
                check(requestScopeFence.accepts(ticket) && selectedProjection.metadata.sessionId == sessionId) { "mobile.framework_stickers.scope_changed" }
                call("framework_sticker_register_local", stickerId, sessionId, ticket.scope.session, ticket.scope.generation, keepFailureReceipt = true)
            }, success = { result ->
                if (selectedProjection.metadata.sessionId != sessionId) reply(null, "mobile.framework_stickers.scope_changed")
                else settleFrameworkStickerResult(ticket, result, reply)
            }, failure = { code -> reply(null, code) })
    }

    fun requestFrameworkStickerPreview(sticker: FrameworkStickerProjection, sessionId: String, reply: (JSONObject?, String?) -> Unit) {
        val ticket = requestScopeFence.capture()
        if (ticket == null || !formalIdentityAvailable() || closing || selectedProjection.metadata.sessionId != sessionId ||
            !conversationStore.ownsSticker(sessionId, sticker)) {
            reply(null, "mobile.framework_stickers.scope_changed"); return
        }
        enqueue(lane = MobileBridgeLane.RESPONSE_ATTACHMENT_EXPORT, secrets = emptyList(),
            onDiscarded = { reply(null, "mobile.framework_stickers.scope_changed") }, task = {
                check(requestScopeFence.accepts(ticket) && selectedProjection.metadata.sessionId == sessionId &&
                    conversationStore.ownsSticker(sessionId, sticker)) { "mobile.framework_stickers.scope_changed" }
                JSONObject(userAttachmentPort.readStickerPreviewJson(sticker.readRequest().toString(), sessionId, ticket.scope.session, ticket.scope.generation))
            }, success = { result ->
                if (selectedProjection.metadata.sessionId != sessionId) reply(null, "mobile.framework_stickers.scope_changed")
                else settleFrameworkStickerResult(ticket, result, reply)
            }, failure = { code -> reply(null, code) })
    }

    private fun settleFrameworkStickerResult(ticket: MobileBridgeScopeFence.Ticket, result: JSONObject, reply: (JSONObject?, String?) -> Unit) {
        if (!requestScopeFence.accepts(ticket) || !formalIdentityAvailable() || closing) { reply(null, "mobile.framework_stickers.scope_changed"); return }
        if (result.opt("ok") == true && result.optJSONObject("data") != null) reply(result.getJSONObject("data"), null)
        else if (result.opt("ok") == false) reply(JSONObject().put("_host_error", JSONObject()
            .put("code", result.optString("error_code").takeIf { it.isNotBlank() } ?: "mobile.framework_stickers.operation_unconfirmed")
            .put("outcome_unknown", result.optBoolean("outcome_unknown"))), null)
        else reply(null, "mobile.framework_stickers.invalid_response")
    }

    fun requestMeme(operation: String, payload: JSONObject, reply: (JSONObject?, String?) -> Unit) {
        if (operation !in setOf("status", "choose", "catalog", "query", "manage", "preview")) {
            reply(null, "mobile.memes.operation_not_allowed"); return
        }
        val ticket = requestScopeFence.capture()
        if (ticket == null || !formalIdentityAvailable() || closing) { reply(null, "mobile.memes.scope_changed"); return }
        val arguments = payload.toString()
        enqueue(lane = MobileBridgeLane.LOCAL_METADATA, secrets = emptyList(),
            onDiscarded = { reply(null, "mobile.memes.scope_changed") }, task = {
                check(requestScopeFence.accepts(ticket)) { "mobile.memes.scope_changed" }
                call("meme_call", operation, arguments, ticket.scope.session, ticket.scope.generation, keepFailureReceipt = true)
            }, success = { result -> settleMemeResult(ticket, result, reply) }, failure = { code -> reply(null, code) })
    }

    fun requestMemeImport(image: MobileMemeLibrary.Selected, name: String, categoryId: String?, tags: List<String>,
        revision: Long, reply: (JSONObject?, String?) -> Unit) {
        val ticket = requestScopeFence.capture()
        if (ticket == null || !formalIdentityAvailable() || closing || categoryId.isNullOrBlank() ||
            image.bytes.size !in 1..MobileMemeDocuments.MAX_IMAGE_BYTES) { reply(null, "mobile.memes.scope_changed"); return }
        enqueue(lane = MobileBridgeLane.USER_ATTACHMENT_IMPORT, secrets = emptyList(),
            onDiscarded = { reply(null, "mobile.memes.scope_changed") }, task = {
                check(requestScopeFence.accepts(ticket)) { "mobile.memes.scope_changed" }
                call("meme_import", image.bytes, image.mime, name, categoryId, JSONArray(tags).toString(), revision,
                    ticket.scope.session, ticket.scope.generation, keepFailureReceipt = true)
            }, success = { result -> settleMemeResult(ticket, result, reply) }, failure = { code -> reply(null, code) })
    }

    fun requestResponseAttachmentPreview(attachment: ResponseAttachmentProjection, reply: (JSONObject?, String?) -> Unit) {
        val ticket = requestScopeFence.capture()
        if (ticket == null || !attachment.previewable() || !formalIdentityAvailable() || closing) {
            reply(null, "mobile.response_attachment.scope_changed"); return
        }
        enqueue(lane = MobileBridgeLane.RESPONSE_ATTACHMENT_EXPORT, secrets = emptyList(),
            onDiscarded = { reply(null, "mobile.response_attachment.scope_changed") }, task = {
                check(requestScopeFence.accepts(ticket)) { "mobile.response_attachment.scope_changed" }
                call("response_attachment_preview", attachment.responseId, attachment.attachmentId,
                    ticket.scope.session, ticket.scope.generation, keepFailureReceipt = true)
            }, success = { result -> settleMemeResult(ticket, result, reply) }, failure = { code -> reply(null, code) })
    }

    fun requestResponseAttachmentAvailability(attachment: ResponseAttachmentProjection, reply: (JSONObject?, String?) -> Unit) {
        val ticket = requestScopeFence.capture()
        if (ticket == null || !formalIdentityAvailable() || closing) { reply(null, "mobile.response_attachment.scope_changed"); return }
        enqueue(lane = MobileBridgeLane.RESPONSE_ATTACHMENT_EXPORT, secrets = emptyList(),
            onDiscarded = { reply(null, "mobile.response_attachment.scope_changed") }, task = {
                check(requestScopeFence.accepts(ticket)) { "mobile.response_attachment.scope_changed" }
                call("response_attachment_available", attachment.responseId, attachment.attachmentId,
                    ticket.scope.session, ticket.scope.generation, keepFailureReceipt = true)
            }, success = { settleMemeResult(ticket, it, reply) }, failure = { reply(null, it) })
    }

    fun requestUserAttachmentAvailability(attachment: UserAttachmentProjection, sessionId: String, reply: (JSONObject?, String?) -> Unit) {
        if (!attachment.localReference) {
            requestLocalPayloadAvailability(attachment.basename, sessionId,
                { conversationStore.ownsUserAttachment(sessionId, attachment) }, reply)
            return
        }
        val ticket = requestScopeFence.capture()
        fun current() = selectedProjection.metadata.sessionId == sessionId && conversationStore.ownsUserAttachment(sessionId, attachment)
        if (ticket == null || !formalIdentityAvailable() || closing || !current()) { reply(null, "mobile.attachments.scope_changed"); return }
        enqueue(lane = MobileBridgeLane.RESPONSE_ATTACHMENT_EXPORT, secrets = emptyList(),
            onDiscarded = { reply(null, "mobile.attachments.scope_changed") }, task = {
                check(requestScopeFence.accepts(ticket) && current()) { "mobile.attachments.scope_changed" }
                JSONObject(userAttachmentPort.referenceAvailabilityJson(attachment, sessionId, ticket.scope.session, ticket.scope.generation))
            }, success = { result ->
                if (!current()) reply(null, "mobile.attachments.scope_changed") else settleMemeResult(ticket, result, reply)
            }, failure = { reply(null, it) })
    }

    fun requestFrameworkStickerAvailability(sticker: FrameworkStickerProjection, sessionId: String, reply: (JSONObject?, String?) -> Unit) {
        val extension = mapOf("image/png" to "png", "image/jpeg" to "jpg", "image/gif" to "gif", "image/webp" to "webp").getValue(sticker.mimeType)
        requestLocalPayloadAvailability("${sticker.token}.$extension", sessionId, { conversationStore.ownsSticker(sessionId, sticker) }, reply)
    }

    private fun requestLocalPayloadAvailability(basename: String, sessionId: String, owns: () -> Boolean, reply: (JSONObject?, String?) -> Unit) {
        val ticket = requestScopeFence.capture()
        fun current() = selectedProjection.metadata.sessionId == sessionId && owns()
        if (ticket == null || !formalIdentityAvailable() || closing || !current()) { reply(null, "mobile.attachments.scope_changed"); return }
        enqueue(lane = MobileBridgeLane.RESPONSE_ATTACHMENT_EXPORT, secrets = emptyList(),
            onDiscarded = { reply(null, "mobile.attachments.scope_changed") }, task = {
                check(requestScopeFence.accepts(ticket) && current()) { "mobile.attachments.scope_changed" }
                JSONObject(userAttachmentPort.payloadAvailabilityJson(basename, sessionId, ticket.scope.session, ticket.scope.generation))
            }, success = { result ->
                if (!current()) reply(null, "mobile.attachments.scope_changed") else settleMemeResult(ticket, result, reply)
            }, failure = { reply(null, it) })
    }

    fun requestUserAttachmentPreview(attachment: UserAttachmentProjection, sessionId: String,
        reply: (JSONObject?, String?) -> Unit) {
        val ticket = requestScopeFence.capture()
        fun owns() = selectedProjection.metadata.sessionId == sessionId && conversationStore.ownsUserAttachment(sessionId, attachment)
        if (ticket == null || !formalIdentityAvailable() || closing || !owns()) {
            reply(null, "mobile.attachments.scope_changed"); return
        }
        enqueue(lane = MobileBridgeLane.RESPONSE_ATTACHMENT_EXPORT, secrets = emptyList(),
            onDiscarded = { reply(null, "mobile.attachments.scope_changed") }, task = {
                check(requestScopeFence.accepts(ticket) && owns()) { "mobile.attachments.scope_changed" }
                JSONObject(userAttachmentPort.readAttachmentPreviewJson(attachment, sessionId, ticket.scope.session, ticket.scope.generation))
            }, success = { result ->
                if (!owns()) reply(null, "mobile.attachments.scope_changed") else settleMemeResult(ticket, result, reply)
            }, failure = { code -> reply(null, code) })
    }

    fun requestMemeAttachmentPreview(attachment: ResponseAttachmentProjection, reply: (JSONObject?, String?) -> Unit) {
        val ticket = requestScopeFence.capture()
        if (ticket == null || !attachment.memeImageHint || !formalIdentityAvailable() || closing) {
            reply(null, "mobile.memes.scope_changed"); return
        }
        enqueue(lane = MobileBridgeLane.RESPONSE_ATTACHMENT_EXPORT, secrets = emptyList(),
            onDiscarded = { reply(null, "mobile.memes.scope_changed") }, task = {
                check(requestScopeFence.accepts(ticket)) { "mobile.memes.scope_changed" }
                call("meme_attachment_preview", attachment.responseId, attachment.attachmentId,
                    ticket.scope.session, ticket.scope.generation, keepFailureReceipt = true)
            }, success = { result -> settleMemeResult(ticket, result, reply) }, failure = { code -> reply(null, code) })
    }

    private fun settleMemeResult(ticket: MobileBridgeScopeFence.Ticket, result: JSONObject,
        reply: (JSONObject?, String?) -> Unit) {
        if (!requestScopeFence.accepts(ticket) || !formalIdentityAvailable() || closing) {
            reply(null, "mobile.memes.scope_changed"); return
        }
        if (result.opt("ok") == true && result.optJSONObject("data") != null) reply(result.getJSONObject("data"), null)
        else if (result.opt("ok") == false) reply(JSONObject().put("_host_error", JSONObject()
            .put("code", result.optString("error_code").takeIf { it.isNotBlank() } ?: "mobile.memes.operation_unconfirmed")
            .put("outcome_unknown", result.optBoolean("outcome_unknown"))), null)
        else reply(null, "mobile.memes.invalid_response")
    }

    fun requestModule(module: String, operation: String, payload: JSONObject, reply: (JSONObject?, String?) -> Unit) {
        require(module in setOf("component_pages", "channels", "beichen_channels", "workbench_channels", "workbench", "skill", "sequence", "work_modes", "formal_memory", "memory_browser", "memory_maintenance", "persona", "runtime_policy", "notebook", "speech", "social", "storage", "automation"))
        if (ManualLibraryAccess.blocksRequest(module, automaticTaskPort.formalActiveJobCount() > 0)) {
            payload.remove("password")
            reply(null, ManualLibraryAccess.deferredCode); return
        }
        val channelOwner = ChannelConfigurationPublication.mutationOwner(module, operation)
        val channelTicket = if (channelOwner != null) requestScopeFence.capture() else null
        if (module == "persona" && operation == "apply") invalidateVoiceWake()
        if (module == "speech" && operation == "set_preferences" && !payload.optBoolean("auto_play_replies")) {
            automaticPlaybackRevoked = true
            stopSpeech()
        }
        componentRequest(module, operation, payload) { result, error ->
            if (channelOwner != null && error == null && result != null && !result.has("_host_error")) {
                if (!formalIdentityAvailable() || closing) { reply(null, "component.scope_changed"); return@componentRequest }
                val receipt = try {
                    ChannelConfigurationPublication.currentReceipt(channelOwner, result, requestScopeFence, channelTicket)
                } catch (_: Exception) { reply(null, "mobile.channels.invalid_response"); return@componentRequest }
                if (receipt == null) { reply(null, "component.scope_changed"); return@componentRequest }
                // Cache invalidation belongs to the admitted receipt, not a visible page.
                channelConfigurationSaved(receipt.owner)
            }
            if (module in setOf("channels", "beichen_channels") && operation == "catalog.snapshot" && error == null &&
                result != null && !result.has("_host_error")) {
                val roles = result.optJSONObject("bindings")?.optJSONObject("beichen")
                if (roles?.has("primary_chat") == true && (roles.isNull("primary_chat") || roles.opt("primary_chat") is JSONObject))
                    modelBindingMissing = roles.isNull("primary_chat")
            }
            if (module == "workbench" && operation == "runtime.snapshot") {
                if (error == null && result != null && !result.has("_host_error")) {
                    try {
                        val runtime = WorkbenchRuntimeUiContract.validate(result)
                        if (runtime.getLong("revision") >= (workbenchRuntimeState?.optLong("revision") ?: -1L)) {
                            workbenchRuntimeState = runtime
                            workbenchRuntimeUnknown = false
                        }
                    } catch (_: Exception) { workbenchRuntimeUnknown = true }
                } else workbenchRuntimeUnknown = true
                publish()
            }
            if (module == "runtime_policy" && operation in setOf("snapshot", "update") && error == null &&
                result?.optJSONObject("_host_error") == null) {
                val settings = if (operation == "update") result?.optJSONObject("settings") else result
                val enabled = settings?.optJSONObject("conversation_debug")?.opt("cot_enabled")
                val revision = settings?.opt("revision")
                if (enabled is Boolean && (revision is Int || revision is Long)) {
                    updateConversationDebugSettings((revision as Number).toLong(), enabled)
                    publish()
                }
            }
            if (module == "speech" && operation in setOf("status", "set_preferences") && error == null &&
                result?.optJSONObject("_host_error") == null) {
                result?.optJSONObject("preferences")?.let {
                    automaticPlaybackRevoked = !it.optBoolean("auto_play_replies")
                    wakeAutoPlay = it.optBoolean("auto_play_replies")
                    refreshVoiceWakeProjection()
                }
            }
            reply(result, error)
        }
    }

    fun bindComponentActivity(activity: MainActivity) {
        componentActivity = WeakReference(activity)
    }

    fun setConversationDebugVisible(value: Boolean) {
        if (conversationDebugVisible != value) {
            conversationDebugVisible = value
            if (!value) nativePreview = null
            conversationDebugGeneration++
            conversationDebugHistoryKey = null
            if (!value) conversationDebugEntries = emptyList()
        }
        loadConversationDebugHistory()
    }

    private fun updateConversationDebugSettings(revision: Long, enabled: Boolean): Boolean {
        val scope = identityState.optString("auth_session_id")
        if (conversationDebugSettingsScope != scope) {
            conversationDebugSettingsScope = scope
            conversationDebugRevision = -1L
            conversationDebugEnabled = false
            conversationDebugEntries = emptyList()
            conversationDebugHistoryKey = null
            conversationDebugGeneration++
        }
        if (revision < conversationDebugRevision || revision < 0) return false
        if (revision != conversationDebugRevision || enabled != conversationDebugEnabled) {
            conversationDebugRevision = revision
            conversationDebugEnabled = enabled
            conversationDebugEntries = emptyList()
            conversationDebugHistoryKey = null
            conversationDebugGeneration++
        }
        if (!enabled) conversationDebugEntries = emptyList()
        return true
    }

    private fun acceptConversationDebug(value: JSONObject?) {
        if (value == null) return
        try {
            val projection = ConversationDebugProjection.from(value)
            if (!updateConversationDebugSettings(projection.revision, projection.enabled)) return
            if (!foreground || !conversationDebugVisible || !projection.enabled ||
                projection.sessionId != selectedProjection.metadata.sessionId || !identityState.optBoolean("authenticated")) return
            val scope = MobileBridgeScopeFence.Scope(identityState.optString("auth_session_id"), identityState.optLong("generation"))
            val prior = if (conversationDebugScope == scope && conversationDebugSession == projection.sessionId)
                conversationDebugEntries.filter { it.runId !in projection.runIds } else emptyList()
            var remaining = 256 * 1024
            conversationDebugEntries = (projection.items + prior).filter { entry ->
                val size = entry.reasoning.text.toByteArray(Charsets.UTF_8).size +
                    entry.publicText.sumOf { it.toByteArray(Charsets.UTF_8).size } + 512
                if (size > remaining) false else { remaining -= size; true }
            }
            conversationDebugScope = scope
            conversationDebugSession = projection.sessionId
        } catch (_: Exception) {
            conversationDebugEntries = emptyList()
        }
    }

    private fun loadConversationDebugHistory() {
        if (!foreground || !conversationDebugVisible || !conversationDebugEnabled || !ready || closing ||
            !identityState.optBoolean("authenticated") || identityBusy) return
        val session = selectedProjection.metadata.sessionId
        val scope = identityState.optString("auth_session_id")
        val identityGeneration = identityState.optLong("generation")
        val ticket = conversationDebugGeneration
        val key = "$scope:$identityGeneration:$session:$conversationDebugRevision:$ticket"
        if (conversationDebugHistoryKey == key) return
        conversationDebugHistoryKey = key
        val runIds = try { conversationStore.conversationDebugRunIds(session) } catch (_: Exception) { return }
        if (runIds.isEmpty()) return
        val payload = JSONObject().put("session_id", session).put("run_ids", JSONArray(runIds))
        componentRequest("runtime_policy", "conversation_debug", payload) { result, error ->
            if (ticket != conversationDebugGeneration || scope != identityState.optString("auth_session_id") ||
                identityGeneration != identityState.optLong("generation") || !foreground || !conversationDebugVisible ||
                session != selectedProjection.metadata.sessionId) return@componentRequest
            if (error == null && result?.optJSONObject("_host_error") == null) acceptConversationDebug(result)
            else conversationDebugEntries = emptyList()
            publish()
        }
    }

    fun conversationDebugMessages(state: HubUiState): List<ChatMessage> {
        val messages = state.messages
        if (!foreground || !conversationDebugVisible || !conversationDebugEnabled || conversationDebugEntries.isEmpty()) return messages
        val scope = conversationDebugScope ?: return messages
        if (!identityState.optBoolean("authenticated") || !state.identity.optBoolean("authenticated") ||
            scope.session != identityState.optString("auth_session_id") || scope.generation != identityState.optLong("generation") ||
            scope.session != state.identity.optString("auth_session_id") || scope.generation != state.identity.optLong("generation") ||
            conversationDebugSession != selectedProjection.metadata.sessionId ||
            conversationDebugSession != state.selectedConversation.sessionId || messages !== selectedProjection.messages) return messages
        return try {
            decorateConversationReasoning(messages, conversationDebugEntries, scrubReasoningText = { scrub(it) }) {
                preparedMessage(MessageRole.HUB, it)?.text.orEmpty()
            }
        } catch (_: Exception) { messages }
    }

    fun voiceWakeState(): Pair<Boolean, String> = wakeUserStarted to (wakeLastError ?: wakePhase)
    fun voiceWakeWord(): String? = wakeListeningWord

    fun wakeAudioBinding(): MobileWakeAudioBinding? {
        if (!formalIdentityAvailable() || deviceReadSession.isBlank()) return null
        val auth = deviceReadSession
        val generation = identityState.optLong("generation", -1)
        if (generation < 0 || auth != identityState.optString("auth_session_id")) return null
        return try {
            MobileWakeAudioBinding(speechPort.wakePromptRoot(auth), auth, generation).takeIf {
                formalIdentityAvailable() && deviceReadSession == auth &&
                    identityState.optLong("generation", -1) == generation
            }
        } catch (_: IllegalStateException) { null }
    }

    fun ttsVoiceBinding(): MobileTtsVoiceBinding? {
        if (!formalIdentityAvailable() || deviceReadSession.isBlank()) return null
        val ticket = requestScopeFence.capture() ?: return null
        if (ticket.scope.session != deviceReadSession) return null
        return MobileTtsVoiceBinding(ticket.scope.session, ticket.scope.generation, speechPort) {
            requestScopeFence.accepts(ticket) && deviceReadSession == ticket.scope.session
        }
    }

    fun chatBackgroundBinding(): ChatBackgroundBinding? {
        val wake = wakeAudioBinding() ?: return null
        val scope = ttsVoiceBinding() ?: return null
        if (wake.authSessionId != scope.authSessionId || wake.generation != scope.generation) return null
        return ChatBackgroundBinding(wake.root, scope.authSessionId, scope.generation, scope.current)
    }

    fun petBinding(): MobilePetBinding? {
        val scope = chatBackgroundBinding() ?: return null
        return MobilePetBinding(scope.root, scope.session, scope.generation, scope.current)
    }

    fun petPresentation() = petRuntime

    fun requestTtsVoices(operation: String, payload: JSONObject, reply: (JSONObject?, String?) -> Unit) {
        val binding = ttsVoiceBinding()
        if (!foreground || binding == null) { reply(null, "mobile.speech.identity_changed"); return }
        val keys = payload.keys().asSequence().toSet()
        val expectedKeys = when (operation) {
            "status" -> emptySet()
            "select" -> setOf("expected_revision", "model_id", "speaker_id")
            "remove" -> setOf("expected_revision", "model_id")
            else -> { reply(null, "mobile.speech.voice_request_invalid"); return }
        }
        val revision = payload.opt("expected_revision")
        val speaker = payload.opt("speaker_id")
        if (keys != expectedKeys || operation != "status" &&
            (revision !is Int && revision !is Long || (revision as Number).toLong() < 0 ||
                payload.opt("model_id") !is String) || operation == "select" && speaker !is Int) {
            reply(null, "mobile.speech.voice_request_invalid"); return
        }
        val request = JSONObject(payload.toString())
        enqueue(onDiscarded = { reply(null, "component.scope_changed") }, task = {
            check(binding.current()) { "component.scope_changed" }
            JSONObject(when (operation) {
                "status" -> speechPort.ttsVoiceStatusJson(binding.authSessionId)
                "select" -> speechPort.selectTtsVoiceJson(binding.authSessionId,
                    request.getLong("expected_revision"), request.getString("model_id"), request.getInt("speaker_id"))
                else -> speechPort.removeTtsVoiceJson(binding.authSessionId,
                    request.getLong("expected_revision"), request.getString("model_id"))
            })
        }, success = { result ->
            if (result.optBoolean("ok")) reply(result.optJSONObject("data"), null)
            else reply(null, result.optString("error_code", "mobile.speech.voice_request_failed"))
        }, failure = { error -> reply(null, error) })
    }

    private fun invalidateVoiceWake(reason: String = "owner_reset") {
        if (wakeUserStarted || voiceWake.isResident()) MobileDiagnosticLog.record("wake.invalidated", reason)
        wakeStopping = true
        wakeGeneration++
        wakeUserStarted = false
        wakeListeningWord = null
        voiceWakeInputBusy = false
        wakeCaptureTarget = null
        wakeResponse = null
        wakeDelivery = null
        val activation = wakeActivation
        wakeActivation = null
        voiceWake.stop()
        wakePhase = "stopped"
        wakeLastError = null
        wakeStopping = false
        activation?.complete?.invoke("mobile.wake.capture_scope_changed")
    }

    private fun refreshVoiceWakeProjection() {
        check(Looper.myLooper() == Looper.getMainLooper())
        val session = selectedProjection.metadata.sessionId
        val key = "$deviceReadSession:$session"
        if (wakeBindingKey != key) {
            val identityChanged = wakeSnapshot?.authSessionId != deviceReadSession
            wakeBindingKey = key
            invalidateVoiceWake(if (identityChanged) "identity_changed" else "conversation_changed")
        }
        val currentInput = pendingInteraction?.takeIf {
            it.kind == "input" && it.runId == activeRunId && activeRunSessionId == session
        }?.interactionId
        val inputAllowed = activeRunId == null || currentInput != null
        val target = if (inputAllowed && deviceReadSession.isNotBlank() && session.isNotBlank())
            MicrophoneInputTarget(session, deviceReadSession, activeRunId, currentInput) else null
        val retained = wakeCaptureTarget?.takeIf { it.matches(session, deviceReadSession, activeRunId, currentInput) }
        val next = if (deviceReadSession.isNotBlank() && session.isNotBlank()) MobileVoiceWakeController.Snapshot(
            session, deviceReadSession, wakeGeneration, foreground, wakeUserStarted, retained ?: target,
            wakeUserStarted && formalIdentityAvailable() && !busy && !recoveryRequired && !closing &&
                !microphoneBusy && !voiceWakeInputBusy && !userAttachmentBusy && !componentBusy && !componentTasksPending &&
                !formalRuntimeHold.pending && !pollPaused && automaticTaskPort.beichenActiveRunCount() == 0 && inputAllowed,
            wakeAutoPlay && !automaticPlaybackRevoked) else null
        if (wakeSnapshot == next) return
        wakeSnapshot = next
        // A service state callback can precede its worker assignment. Never reenter it.
        if (!wakeRefreshPending) {
            wakeRefreshPending = true
            main.post { wakeRefreshPending = false; voiceWake.refresh() }
        }
    }

    private fun wakeActivationCurrent(value: WakeActivation, activity: MainActivity): Boolean =
        foreground && formalIdentityAvailable() && !recoveryRequired && !closing &&
            componentActivity.get() === activity && !activity.isFinishing && !activity.isDestroyed &&
            value.generation == wakeGeneration && value.auth == deviceReadSession &&
            value.session == selectedProjection.metadata.sessionId

    private fun wakeSettingRequest(operation: String, payload: JSONObject, generation: Long, auth: String,
        reply: (JSONObject?, String?) -> Unit) {
        enqueue(task = {
            check(wakeSnapshot?.let { it.authSessionId == auth && it.generation == generation } == true) {
                "mobile.wake.capture_scope_changed"
            }
            call("prepare_local", File(context.filesDir, "beichen").absolutePath)
            check(wakeSnapshot?.let { it.authSessionId == auth && it.generation == generation } == true) {
                "mobile.wake.capture_scope_changed"
            }
            call("component_invoke", "speech", operation, payload.toString())
        }, success = { result ->
            if (generation != wakeGeneration || auth != deviceReadSession) reply(null, "mobile.wake.capture_scope_changed")
            else reply(result, null)
        }, failure = { reply(null, it) })
    }

    fun setVoiceWake(activity: MainActivity, enabled: Boolean, word: String, reply: (String?) -> Unit) {
        if (!foreground || componentActivity.get() !== activity || !formalIdentityAvailable() || deviceReadSession.isBlank()) {
            reply("mobile.wake.foreground_required"); return
        }
        invalidateVoiceWake(if (enabled) "user_reconfigure" else "user_disabled")
        refreshVoiceWakeProjection()
        val generation = wakeGeneration
        val session = selectedProjection.metadata.sessionId
        val auth = deviceReadSession
        var completed = false
        val complete: (String?) -> Unit = { error -> if (!completed) { completed = true; reply(error) } }
        wakeSettingRequest("wake.set_preferences", JSONObject().put("enabled", false).put("custom_word", word), generation, auth) { saved, error ->
            val failure = error ?: saved?.optJSONObject("_host_error")?.optString("code")
            if (failure != null) { complete(failure); return@wakeSettingRequest }
            if (!enabled) { complete(null); publish(); return@wakeSettingRequest }
            if (generation != wakeGeneration || auth != deviceReadSession || session != selectedProjection.metadata.sessionId ||
                !formalIdentityAvailable() || recoveryRequired || !foreground) {
                complete("mobile.wake.owner_unavailable"); return@wakeSettingRequest
            }
            wakeSettingRequest("wake.prepare", JSONObject(), generation, auth) prepared@ { result, prepareError ->
                val prepareFailure = prepareError ?: result?.optJSONObject("_host_error")?.optString("code")
                val configuration = try {
                    val data = requireNotNull(result?.optJSONObject("configuration"))
                    require(data.getBoolean("pronunciation_review_required") && !data.getBoolean("network_fallback"))
                    val tokens = data.getJSONArray("tokens")
                    MobileVoiceWakePort.Configuration(data.getString("word"), (0 until tokens.length()).map { tokens.getString(it) })
                } catch (_: Exception) { null }
                if (prepareFailure != null || configuration == null) {
                    complete(prepareFailure ?: "mobile.wake.keyword_invalid"); return@prepared
                }
                val activation = WakeActivation(session, auth, generation, word, configuration, complete)
                if (!wakeActivationCurrent(activation, activity)) {
                    complete("mobile.wake.foreground_required"); return@prepared
                }
                wakeActivation = activation
                android.app.AlertDialog.Builder(activity).setTitle(R.string.ui_wake_review_title)
                    .setMessage(context.getString(R.string.ui_wake_review_word, configuration.word, configuration.tokens.joinToString(" ")))
                    .setPositiveButton(R.string.ui_wake_enable) { _, _ -> requestVoiceWakePermissions(activity, activation) }
                    .setNegativeButton(android.R.string.cancel) { _, _ ->
                        if (wakeActivation === activation) wakeActivation = null
                        complete("mobile.wake.user_cancelled")
                    }.setOnCancelListener {
                        if (wakeActivation === activation) wakeActivation = null
                        complete("mobile.wake.user_cancelled")
                    }.show()
            }
        }
    }

    private fun requestVoiceWakePermissions(activity: MainActivity, activation: WakeActivation) {
        if (wakeActivation !== activation || !wakeActivationCurrent(activation, activity)) {
            activation.complete("mobile.wake.foreground_required"); return
        }
        val permissions = mutableListOf(android.Manifest.permission.RECORD_AUDIO)
        if (android.os.Build.VERSION.SDK_INT >= 33) permissions.add(android.Manifest.permission.POST_NOTIFICATIONS)
        val missing = permissions.filter { activity.checkSelfPermission(it) != android.content.pm.PackageManager.PERMISSION_GRANTED }
        if (missing.isNotEmpty()) activity.requestPermissions(missing.toTypedArray(), VOICE_WAKE_PERMISSION_REQUEST)
        else startVoiceWakeActivation(activity, activation)
    }

    fun voiceWakePermissionResult(activity: MainActivity, code: Int, permissions: Array<out String>, grants: IntArray) {
        if (code != VOICE_WAKE_PERMISSION_REQUEST) return
        val activation = wakeActivation ?: return
        if (permissions.isEmpty() || permissions.size != grants.size || grants.any { it != android.content.pm.PackageManager.PERMISSION_GRANTED }) {
            wakeActivation = null
            activation.complete("mobile.wake.permission_required"); return
        }
        startVoiceWakeActivation(activity, activation)
    }

    private fun startVoiceWakeActivation(activity: MainActivity, activation: WakeActivation) {
        if (wakeActivation !== activation || !wakeActivationCurrent(activation, activity)) {
            activation.complete("mobile.wake.foreground_required"); return
        }
        wakeActivation = null
        wakeUserStarted = true
        wakeListeningWord = activation.configuration.word
        refreshVoiceWakeProjection()
        val result = voiceWake.startFromVisibleActivity(activity, activation.configuration)
        if (result != "starting") {
            invalidateVoiceWake(); refreshVoiceWakeProjection(); activation.complete(result); return
        }
        wakeSettingRequest("wake.set_preferences", JSONObject().put("enabled", true)
            .put("custom_word", activation.customWord), activation.generation, activation.auth) { data, error ->
            val failure = error ?: data?.optJSONObject("_host_error")?.optString("code")
            if (failure != null && activation.generation == wakeGeneration) invalidateVoiceWake()
            activation.complete(failure)
            publish()
        }
    }

    fun bindDeviceAccess(access: DeviceAccess) = deviceReadPort.bind(access)
    fun unbindDeviceAccess(access: DeviceAccess) = deviceReadPort.unbind(access)
    fun bindPhoneAlarmActivity(value: Activity) = phoneAlarmPort.bind(value)
    fun unbindPhoneAlarmActivity(value: Activity) = phoneAlarmPort.unbind(value)
    fun openPhoneAlarmGuidance(settings: Boolean): JSONObject = JSONObject(
        if (settings) phoneAlarmPort.showClockSettingsJson(deviceReadSession)
        else phoneAlarmPort.showClockUiJson(deviceReadSession))

    fun userAttachments(): List<MobileUserAttachmentPort.Prepared> =
        if (submittedAttachmentBinding?.sessionId?.let { it != selectedProjection.metadata.sessionId } == true)
            emptyList() else userAttachmentPort.snapshot().filterNot { it.isSticker }

    fun handleUserShareIntent(intent: Intent): Boolean {
        if (!AndroidShareIngress.isShare(intent)) return false
        try {
            val known = intent.getStringExtra("com.yichen.android.LOCAL_SHARE_CLAIM")
            if (known != null && known in handledShareClaims) return true
            val claim = java.util.UUID.randomUUID().toString()
            intent.putExtra("com.yichen.android.LOCAL_SHARE_CLAIM", claim)
            handledShareClaims.add(claim)
            while (handledShareClaims.size > 32) handledShareClaims.remove(handledShareClaims.first())
            check(!closing && pendingUserShare == null) { "mobile.attachments.share_busy" }
            val selection = AndroidShareIngress.parse(intent)
            val authenticated = identityState.optBoolean("authenticated")
            pendingUserShare = PendingUserShare(selection,
                identityState.optString("identity_directory").takeIf { authenticated && it.isNotBlank() },
                selectedProjection.metadata.sessionId.takeIf { formalIdentityAvailable() },
                android.os.SystemClock.elapsedRealtime() + 30 * 60 * 1000L)
            status = "分享已接收，等待本地会话草稿"
            publish()
        } catch (_: Exception) {
            android.widget.Toast.makeText(context, "无法接收这次分享，请检查文件数量和读取权限", android.widget.Toast.LENGTH_LONG).show()
        }
        return true
    }

    private fun importPendingUserShare() {
        val pending = pendingUserShare ?: return
        if (!foreground || !formalIdentityAvailable() || busy || closing || identityBusy || userAttachmentBusy ||
            executionDemand != null || channelMutationPending || microphoneBusy || voiceWakeInputBusy ||
            userAttachmentSelection != null || userAttachmentCopy != null || submittedAttachmentBinding != null) return
        if (android.os.SystemClock.elapsedRealtime() >= pending.expiresAt || pending.identityRoot != null &&
            pending.identityRoot != identityState.optString("identity_directory")) {
            pendingUserShare = null
            android.widget.Toast.makeText(context, "分享已失效，请重新选择文件", android.widget.Toast.LENGTH_LONG).show()
            return
        }
        // A busy share cannot silently retarget itself when the user changes conversation.
        if (pending.conversation != null && pending.conversation != selectedProjection.metadata.sessionId) return
        val session = selectedProjection.metadata.sessionId
        val merged = listOf(selectedProjection.draft, pending.selection.text).filter { it.isNotBlank() }.joinToString("\n")
        if (merged.length > 32_768) {
            pendingUserShare = null
            android.widget.Toast.makeText(context, "草稿过长，未加入分享内容", android.widget.Toast.LENGTH_LONG).show()
            return
        }
        pendingUserShare = null
        try {
            val request = if (pending.selection.uris.isNotEmpty()) userAttachmentPort.beginShared(pending.selection) else null
            if (merged != selectedProjection.draft) {
                saveViewport(merged, selectedProjection.scrollY, selectedProjection.followBottom)
                componentActivity.get()?.displaySharedDraft(session, merged)
            }
            if (request != null) importUserAttachmentRequest(request)
            else { status = "已加入本地会话草稿，尚未发送"; publish() }
        } catch (_: Exception) {
            status = text(R.string.ui_attachment_failed)
            android.widget.Toast.makeText(context, status, android.widget.Toast.LENGTH_LONG).show()
            publish()
        }
    }

    fun removeUserAttachment(token: String) {
        if (busy || userAttachmentBusy || closing || submittedAttachmentBinding != null) return
        userAttachmentPort.remove(token)
        publish()
    }

    fun pickUserAttachments(activity: MainActivity) {
        if (!foreground || !formalIdentityAvailable() ||
            busy || closing || executionDemand != null || channelMutationPending || microphoneBusy || voiceWakeInputBusy ||
            userAttachmentBusy || componentActivity.get() !== activity || interactionProjectionPending) return
        if (!manualConversationInputAllowed(activeRunId, activeRunSessionId,
                selectedProjection.metadata.sessionId, pendingInteraction?.kind)) return
        if (!beginUserAttachments(activity, null)) {
            android.widget.Toast.makeText(activity, R.string.ui_attachment_unavailable, android.widget.Toast.LENGTH_SHORT).show(); return
        }
    }

    private fun beginUserAttachments(activity: Activity, key: String?): Boolean {
        if (userAttachmentBusy || userAttachmentSelection != null || userAttachmentCopy != null ||
            !userAttachmentPort.beginPicker(activity)) return false
        userAttachmentSelection = UserAttachmentSelection(WeakReference(activity), key,
            QuickConversationService.dismissalGeneration())
        userAttachmentBusy = true
        status = text(R.string.ui_attachment_selecting)
        publish()
        return true
    }

    private fun detachUserAttachments(activity: Activity) {
        userAttachmentPort.detach(activity)
        if (userAttachmentSelection?.activity?.get() !== activity) return
        userAttachmentSelection = null
        userAttachmentBusy = userAttachmentCopy != null
        status = text(if (ready) R.string.status_ready else R.string.ui_identity_ready)
        publish()
    }

    fun userAttachmentResult(activity: Activity, code: Int, resultCode: Int, data: Intent?) {
        if (code != MobileUserAttachmentPort.REQUEST_CODE || userAttachmentSelection?.activity?.get() !== activity) return
        userAttachmentSelection = null
        val request = try { userAttachmentPort.pickerResult(activity, code, resultCode, data) }
        catch (_: Exception) {
            userAttachmentBusy = false
            status = text(R.string.ui_attachment_failed)
            publish(); return
        }
        if (request == null) {
            userAttachmentBusy = false
            status = text(if (ready) R.string.status_ready else R.string.ui_identity_ready)
            publish(); return
        }
        importUserAttachmentRequest(request)
    }

    private fun importUserAttachmentRequest(request: MobileUserAttachmentPort.CopyRequest) {
        userAttachmentCopy = request
        userAttachmentBusy = true
        status = text(R.string.ui_attachment_copying)
        publish()
        enqueue(lane = MobileBridgeLane.USER_ATTACHMENT_IMPORT,
            onDiscarded = { finishUserAttachmentCopy(request, if (ready) R.string.status_ready else R.string.ui_identity_ready) }, task = {
            val copied = userAttachmentPort.copyPicked(request)
            JSONObject().put("count", copied.size)
        }, success = {
            finishUserAttachmentCopy(request, R.string.ui_attachment_added)
        }, failure = {
            finishUserAttachmentCopy(request,
                if (it.contains("file_limit") || it.contains("count_limit")) R.string.ui_attachment_limit else R.string.ui_attachment_failed,
                notify = true)
        })
    }

    private fun finishUserAttachmentCopy(request: MobileUserAttachmentPort.CopyRequest, message: Int, notify: Boolean = false) {
        if (userAttachmentCopy !== request) return
        userAttachmentCopy = null
        userAttachmentBusy = false
        status = text(message)
        if (notify) android.widget.Toast.makeText(context, status, android.widget.Toast.LENGTH_LONG).show()
        publish()
    }

    private fun appendAttachmentPreview(sessionId: String, attachments: List<MobileUserAttachmentPort.Prepared>) {
        val batch = java.util.UUID.randomUUID().toString().replace("-", "")
        val messages = attachments.mapNotNull { preparedUserAttachment(it, batch) }
        if (messages.isNotEmpty()) { conversationStore.append(sessionId, messages); refreshSelectedProjection(sessionId) }
    }

    private fun preparedUserAttachment(attachment: MobileUserAttachmentPort.Prepared, batchId: String = attachment.token): ChatMessage? {
        val message = preparedMessage(MessageRole.USER, context.getString(R.string.attachment_label, attachment.filename)) ?: return null
        if (!attachment.isSticker) return message.copy(userAttachment = UserAttachmentProjection(attachment.token,
            attachment.ownedFile?.name.orEmpty(), attachment.filename, attachment.mimeType, attachment.mediaType, attachment.size,
            attachment.sha256, batchId, attachment.isLocalReference))
        val descriptor = requireNotNull(attachment.stickerDescriptorJson())
        return message.copy(sticker = FrameworkStickerProjection.fromOwned(attachment.token, attachment.mimeType,
            attachment.size, attachment.sha256, JSONObject(descriptor)))
    }

    private fun notificationScope(): String? {
        if (!formalIdentityAvailable()) return null
        val session = identityState.optString("auth_session_id")
        val generation = identityState.optLong("generation", -1L)
        return if (session.isNotBlank() && generation >= 0L) "$session:$generation" else null
    }

    private fun notificationTargetVisible(scope: String, session: String) =
        notificationScope() == scope && conversationStore.find(session)?.hidden == false

    fun handleCompletionLaunch(intent: Intent) =
        completionNotifications.handleLaunch(intent) == MobileCompletionLaunchResult.OPENED

    fun completionPermissionLabel(): String {
        val label = when (completionNotifications.permissionState()) {
            MobileCompletionPermissionResult.GRANTED -> R.string.ui_completion_allowed
            MobileCompletionPermissionResult.REQUIRED -> R.string.ui_completion_needs_permission
            MobileCompletionPermissionResult.APP_BLOCKED, MobileCompletionPermissionResult.CHANNEL_BLOCKED -> R.string.ui_completion_system_blocked
            else -> R.string.ui_completion_unavailable
        }
        return context.getString(R.string.ui_completion_setting_state, text(label))
    }
    fun requestCompletionPermission(activity: MainActivity, after: () -> Unit = {}) =
        completionNotifications.requestPermission(activity) { after() }
    fun completionPermissionResult(code: Int, permissions: Array<out String>, grants: IntArray) =
        completionNotifications.onRequestPermissionsResult(code, permissions, grants)

    fun unbindComponentActivity(activity: MainActivity) {
        if (componentActivity.get() !== activity) return
        detachUserAttachments(activity)
        componentActivity.clear()
        componentSurfaces.values.forEach { it.detach() }
    }

    fun componentSurface(module: String, percent: Int, activity: MainActivity, sidebar: Boolean = false): ComponentWebSurface {
        require(module in setOf("inspiration", "planning"))
        check(identityState.optBoolean("authenticated"))
        if (module == "planning") planningChanges.bind(currentPlanningScope())
        val key = "$module:$sidebar"
        if (componentSurfaces[key]?.isClosed == true && !componentRecoveryBlocked(module)) {
            componentSurfaces.remove(key)?.dispose()
        }
        val surface = componentSurfaces.getOrPut(key) {
            ComponentWebSurface(context, module, percent,
                invoke = { operation, payload, reply -> componentRequest(module, operation, payload, reply) },
                onFailure = { code ->
                    if (module == "inspiration" && componentBusy) componentTasksPending = true
                    componentBusy = false
                    hasError = true; status = code; publish()
                },
                mode = if (sidebar) "sidebar" else "page",
                currentScope = ::currentPlanningScope,
                onPlanningActive = { planningChanges.refresh() })
        }
        surface.attach(activity)
        surface.setDisplayPercent(percent)
        if (module == "planning") {
            planningChanges.current()?.let { surface.planningChanged(it) }
        }
        surface.setForeground(foreground)
        return surface
    }

    fun authoredComponentSurface(componentId: String, percent: Int, activity: MainActivity,
                                 reply: (ComponentWebSurface?, String?) -> Unit) {
        val key = "$componentId:false"
        componentSurfaces[key]?.let { existing ->
            if (!existing.isClosed) {
                existing.attach(activity)
                existing.setDisplayPercent(percent)
                existing.setForeground(foreground)
                reply(existing, null)
                return
            }
            reply(null, "component.renderer.closed")
            return
        }
        val scope = currentPlanningScope()
        if (scope == null) { reply(null, "component.scope_changed"); return }
        requestModule("component_pages", "load", JSONObject().put("component_id", componentId)) { result, error ->
            if (result == null || error != null || currentPlanningScope() != scope) {
                reply(null, error ?: "component.scope_changed")
                return@requestModule
            }
            ComponentPageSource.loadError(result)?.let { code ->
                reply(null, code)
                return@requestModule
            }
            val source = runCatching { ComponentPageSource.fromJson(result, scope) }.getOrNull()
            if (source == null || source.componentId != componentId) {
                reply(null, "component.page.source_invalid")
                return@requestModule
            }
            val surface = componentSurfaces.getOrPut(key) {
                ComponentWebSurface(context, componentId, percent,
                    invoke = { operation, payload, completed ->
                        val envelope = JSONObject().put("component_id", componentId)
                            .put("publication_ref", source.publicationRef).put("operation", operation)
                            .put("request", payload)
                        if (source.journalReader && operation in JournalSurfaceActions.operations) {
                            val grantRequest = JSONObject().put("component_id", componentId)
                                .put("publication_ref", source.publicationRef).put("operation", operation)
                            requestModule("component_pages", "authorize_journal_surface", grantRequest) { checked, denied ->
                                if (denied != null || checked?.optString("publication_ref") != source.publicationRef ||
                                    checked.optString("operation") != operation || currentPlanningScope() != scope) {
                                    completed(null, denied ?: "component.scope_changed")
                                } else handleJournalSurface(source, operation, payload, completed)
                            }
                        } else if (operation == "workbench.task.submit") {
                            withWorkbenchAdmission(onReady = {
                                componentRequest("component_pages", "call", envelope, completed)
                            }, onFailure = { completed(null, it) })
                        } else componentRequest("component_pages", "call", envelope, completed)
                    },
                    onFailure = { code -> hasError = true; status = code; publish() },
                    currentScope = ::currentPlanningScope, authoredPage = source)
            }
            surface.attach(activity)
            surface.setForeground(foreground)
            reply(surface, null)
        }
    }

    private fun handleJournalSurface(source: ComponentPageSource, operation: String, p: JSONObject,
                                     reply: (JSONObject?, String?) -> Unit) {
        val activity = componentActivity.get()
        val session = deviceReadSession
        val generation = identityState.optLong("generation")
        val surface = componentSurfaces["user.journal:false"]
        val current = { session.isNotBlank() && deviceReadSession == session &&
            identityState.optLong("generation") == generation && currentPlanningScope() == source.scopeKey &&
            surface != null && componentSurfaces["user.journal:false"] === surface && !surface.isClosed &&
            foreground && componentActivity.get() === activity && activity?.journalVisible() == true }
        val fail: (String) -> Unit = { reply(null, it) }
        if (activity == null || !current()) { fail("component.scope_changed"); return }
        val binding = p.optString("binding_id")
        if (binding.isBlank()) { fail("mobile.journal.binding_changed"); return }
        try {
            when (operation) {
                "journal.sources.pick" -> {
                    require(p.keys().asSequence().toSet() - setOf("binding_id", "samsung_order") == emptySet<String>())
                    val order = p.optString("samsung_order", "ink-top")
                    require(order in setOf("ink-top", "source"))
                    if (!activity.journalSourcePicker.open(activity) { data ->
                        if (!current()) fail("component.scope_changed")
                        else if (data == null) reply(JSONObject().put("cancelled", true), null)
                        else {
                            val uris = runCatching { JournalSurfaceActions.selected(data) }.getOrNull()
                            if (uris == null) fail("mobile.journal.source_selection_invalid")
                            else deviceReadPort.prepareJournalImport(session, generation, binding, uris, data.flags, order) { raw ->
                                main.post { if (!current()) fail("component.scope_changed")
                                    else runCatching { JournalSurfaceActions.unwrap(raw) }.fold({ reply(it, null) },
                                        { fail(it.message?.takeIf { m -> m.startsWith("mobile.journal.") } ?: "mobile.journal.source_unavailable") }) }
                            }
                        }
                    }) fail("mobile.journal.busy")
                }
                "journal.sources.image" -> {
                    val token = p.optString("import_token")
                    val keys = setOf("binding_id", "page_id", "max_edge", "region") +
                        if (token.isEmpty()) setOf("id", "revision", "copy") else setOf("import_token")
                    require(p.keys().asSequence().all { it in keys })
                    val page = p.getString("page_id")
                    val edge = p.optInt("max_edge", 1536); require(edge in 128..2048)
                    val r = p.optJSONObject("region")?.let {
                        require(it.keys().asSequence().toSet() == setOf("left", "top", "right", "bottom"))
                        JournalPageRenderer.Region(it.getDouble("left"), it.getDouble("top"), it.getDouble("right"), it.getDouble("bottom"))
                    }
                    JournalSurfaceActions.io({
                        if (token.isNotEmpty()) deviceReadPort.readJournalImportPage(session, generation, binding, token, page, r, edge)
                        else deviceReadPort.readJournalPage(session, generation, binding, p.getString("id"),
                            p.getString("revision"), page, r, edge, p.optString("copy").takeIf { it.isNotEmpty() })
                    }, { result ->
                        if (!current()) fail("component.scope_changed")
                        else {
                            val image = result.image
                            val url = image?.let { surface?.publishJournalImage(it.bytes, it.mime) }
                            if (image != null && url == null) fail("mobile.journal.image_unavailable")
                            else reply(result.data.apply { if (url != null) put("image_url", url) }, null)
                        }
                    }, fail)
                }
                "journal.entries.organize" -> {
                    require(p.keys().asSequence().all { it in setOf("binding_id", "id", "revision", "page_ids", "format") })
                    val arr = p.getJSONArray("page_ids"); require(arr.length() in 1..256)
                    val ids = (0 until arr.length()).map { arr.getString(it) }
                    require(ids.size == ids.distinct().size)
                    val format = p.optString("format", "docx"); require(format in setOf("docx", "ycnote"))
                    val id = p.getString("id")
                    val revision = p.getString("revision")
                    val ticket = requestScopeFence.capture()
                    if (ticket == null || ticket.scope != MobileBridgeScopeFence.Scope(session, generation)) {
                        fail("component.scope_changed"); return
                    }
                    if (activeRunId != null || busy || identityBusy || !beginJournalPreparation(ticket)) {
                        fail("mobile.journal.busy"); return
                    }
                    val journalScopeCurrent = { requestScopeFence.accepts(ticket) && current() }
                    JournalSurfaceActions.io({ JournalSurfaceActions.unwrap(deviceReadPort.prepareJournalOrganize(
                        session, generation, binding, id, revision, ids)) }, { result ->
                        val ref = result.optString("source_ref")
                        if (ref.isBlank() || journalSubmissionPreparing !== ticket || !journalScopeCurrent()) {
                            finishJournalPreparation(ticket)
                            if (ref.isNotBlank()) deviceReadPort.releaseJournalOrganize(session, generation, ref)
                            fail("component.scope_changed")
                        } else submitJournalConversation(activity, result.optString("title"),
                            JournalSubmission(ref, format, ticket), journalScopeCurrent, reply)
                    }, { finishJournalPreparation(ticket); fail(it) })
                }
                else -> fail("component.page.api_not_declared")
            }
        } catch (_: Exception) { fail("component.invalid_payload") }
    }

    data class JournalSubmission(val ref: String, val format: String, val ticket: MobileBridgeScopeFence.Ticket) {
        val session get() = ticket.scope.session
        val generation get() = ticket.scope.generation
    }
    @Volatile private var journalSubmissionPreparing: MobileBridgeScopeFence.Ticket? = null

    private fun beginJournalPreparation(ticket: MobileBridgeScopeFence.Ticket): Boolean {
        if (!requestScopeFence.accepts(ticket) || requestScopeFence.accepts(journalSubmissionPreparing)) return false
        journalSubmissionPreparing = ticket
        return true
    }

    private fun finishJournalPreparation(ticket: MobileBridgeScopeFence.Ticket): Boolean {
        // Scope equality is not request ownership; capture() issues a new object for each request.
        if (journalSubmissionPreparing !== ticket) return false
        journalSubmissionPreparing = null
        return true
    }

    private fun journalConversationTitle(title: String): String {
        val name = title.trim().ifEmpty { "无标题日志" }
        val budget = ConversationStore.MAX_LABEL_CHARS
        if (name.length <= budget) return name
        val end = budget - 1
        val boundary = if (Character.isSurrogatePair(name[end - 1], name[end])) end - 1 else end
        return name.substring(0, boundary).trimEnd() + "\u2026"
    }

    private fun submitJournalConversation(activity: MainActivity, title: String, source: JournalSubmission,
        current: () -> Boolean, reply: (JSONObject?, String?) -> Unit) {
        val store = conversationStore
        val previous = selectedProjection.metadata.sessionId
        val message = "日志 · AI 整理：请使用官方笔记整理 Skill 整理这本日志。"
        fun abandon() {
            finishJournalPreparation(source.ticket)
            deviceReadPort.releaseJournalOrganize(source.session, source.generation, source.ref)
        }
        if (journalSubmissionPreparing !== source.ticket || !current() || activeRunId != null || pendingInteraction != null || busy || identityBusy ||
            executionDemand != null || userAttachmentBusy || submittedAttachmentBinding != null || !userAttachmentPort.retainDraftForAnalysis()) {
            abandon(); reply(null, "mobile.journal.busy"); return
        }
        val next = try {
            val created = store.create(journalConversationTitle(title), message)
            selectionGeneration++
            selectedProjection = store.projection(created.sessionId)
            historyWindow = 200; conversationPage = 0; refreshConversations(); created.sessionId
        } catch (_: Exception) {
            runCatching { store.select(previous); selectedProjection = store.projection(previous) }
            abandon(); reply(null, "mobile.journal.conversation_unavailable"); return
        }
        publish()
        submit(message, journal = source, stillCurrent = { journalSubmissionPreparing === source.ticket &&
            current() && conversationStore === store && selectedProjection.metadata.sessionId == next },
            admitted = { id, error ->
                val owned = finishJournalPreparation(source.ticket)
                if (id == null || error != null) {
                    deviceReadPort.releaseJournalOrganize(source.session, source.generation, source.ref)
                    if (owned && current() && conversationStore === store && selectedProjection.metadata.sessionId == next)
                        selectConversation(previous)
                    reply(null, error ?: "mobile.journal.admission_unconfirmed")
                } else {
                    reply(JSONObject().put("accepted", true).put("run_id", id), null)
                    if (owned && current() && conversationStore === store && selectedProjection.metadata.sessionId == next)
                        activity.openPlanningAnalysisConversation()
                }
            })
    }

    fun upgradeJournalComponent(expectedRevision: Long, reply: (JSONObject?, String?) -> Unit) {
        requestModule("component_pages", "upgrade_journal", JSONObject().put("expected_revision", expectedRevision)) { result, error ->
            if (result != null && error == null) componentSurfaces.remove("user.journal:false")?.dispose()
            reply(result, error)
        }
    }

    fun componentClosed(module: String): Boolean = componentSurfaces["$module:false"]?.isClosed == true
    fun refreshComponentVisibility() { componentSurfaces.values.forEach { it.visibilityChanged() } }
    fun updatePlanningWeather() {
        componentSurfaces.values.filter { it.module == "planning" }.forEach { it.weatherChanged() }
    }
    fun handleComponentBack(module: String, onResult: (Boolean) -> Unit): Boolean =
        componentSurfaces["$module:false"]?.handleBack(onResult) == true

    fun rememberFormDraft(key: String, scope: String?, draft: JSONObject?) {
        val current = identityState.optString("auth_session_id").takeIf {
            identityState.optBoolean("authenticated") && identityState.optBoolean("formal_ready") && it.isNotBlank()
        }
        if (scope == null || scope != current || draft == null) { formDrafts.remove(key); return }
        formDrafts[key] = JSONObject().put("scope", scope).put("draft", JSONObject(draft.toString()))
    }

    fun formDraft(key: String, scope: String?): JSONObject? = formDrafts[key]?.takeIf {
        scope != null && it.optString("scope") == scope && scope == identityState.optString("auth_session_id") &&
            identityState.optBoolean("authenticated") && identityState.optBoolean("formal_ready")
    }?.getJSONObject("draft")?.let { JSONObject(it.toString()) }
    fun componentRecoveryBlocked(module: String): Boolean = module == "inspiration" && componentClosed(module) && componentTasksPending

    private fun componentRequest(module: String, operation: String, payload: JSONObject, reply: (JSONObject?, String?) -> Unit) {
        if (module == "planning" && operation == "presentation.open") {
            openPlanningSidebarAfterIdentity(payload, reply)
            return
        }
        if (operation in setOf("clipboard.write_text", "notification.publish", "file_picker.select_images", "file_export.save_text", "presentation.open", "presentation.analysis")) {
            val scope = identityState.optString("auth_session_id")
            val analysisSession = if (operation == "presentation.analysis") selectedProjection.metadata.sessionId else null
            val generation = identityState.optLong("generation")
            refreshIdentity { valid ->
                if (!valid || scope != identityState.optString("auth_session_id") ||
                    (analysisSession != null && (analysisSession != selectedProjection.metadata.sessionId ||
                        generation != identityState.optLong("generation")))) reply(null, "component.scope_changed")
                else componentRequestAuthorized(module, operation, payload, reply)
            }
        } else componentRequestAuthorized(module, operation, payload, reply)
    }

    private fun openPlanningSidebarAfterIdentity(payload: JSONObject, reply: (JSONObject?, String?) -> Unit) {
        val ticket = requestScopeFence.capture()
        val activity = componentActivity.get()
        if (ticket == null || identityBusy || closing || !foreground || activity?.planningSidebarNavigationVisible() != true) {
            reply(null, "planning.navigation_unavailable"); return
        }
        cancelPlanningSidebarNavigation()
        pendingPlanningSidebarNavigation = { valid ->
            if (!valid || !requestScopeFence.accepts(ticket) || !foreground ||
                componentActivity.get() !== activity || !activity.planningSidebarNavigationVisible()) {
                reply(null, "planning.navigation_unavailable")
            } else componentRequestAuthorized("planning", "presentation.open", payload, reply)
        }
        main.postDelayed(planningSidebarNavigationTimeout, 10_000L)
        // Join the in-flight identity read instead of treating it as an authorization failure.
        if (!identityCheckPending) refreshIdentity()
    }

    fun cancelPlanningSidebarNavigation() = finishPlanningSidebarNavigation(false)

    private fun finishPlanningSidebarNavigation(valid: Boolean) {
        val complete = pendingPlanningSidebarNavigation ?: return
        pendingPlanningSidebarNavigation = null
        main.removeCallbacks(planningSidebarNavigationTimeout)
        complete(valid)
    }

    private fun withWorkbenchAdmission(onReady: () -> Unit, onFailure: (String) -> Unit) {
        if (!formalIdentityAvailable() || closing) { onFailure("component.identity_unavailable"); return }
        val scope = identityState.optString("auth_session_id")
        val generation = identityState.optLong("generation")
        requestModule("workbench", "runtime.snapshot", JSONObject()) { result, error ->
            if (!formalIdentityAvailable() || closing || scope != identityState.optString("auth_session_id") ||
                generation != identityState.optLong("generation")) onFailure("component.scope_changed")
            else if (error != null || result == null || workbenchRuntimeUnknown) onFailure(error ?: "mobile.workbench.runtime_unknown")
            else if (!WorkbenchRuntimeUiContract.acceptsNew(result)) onFailure(
                result.optString("reason_code").takeIf { it.isNotBlank() && it != "null" }
                    ?: "mobile.workbench.not_accepting")
            else onReady()
        }
    }

    private fun componentRequestAuthorized(module: String, operation: String, payload: JSONObject, reply: (JSONObject?, String?) -> Unit) {
        if (!identityState.optBoolean("authenticated") || identityState.optBoolean("native_identity_unknown") || identityBusy || closing) {
            if (module in setOf("channels", "beichen_channels", "workbench_channels") && operation == "search.apply") payload.remove("api_key")
            reply(null, "component.identity_unavailable"); return
        }
        if (module == "inspiration" && operation == "workbench.task.submit") {
            withWorkbenchAdmission(onReady = { componentRequestAdmitted(module, operation, payload, reply) },
                onFailure = { reply(null, it) })
            return
        }
        componentRequestAdmitted(module, operation, payload, reply)
    }

    private val formalObservationAdmission = FormalObservationAdmission()
    private fun componentRequestAdmitted(module: String, operation: String, payload: JSONObject, reply: (JSONObject?, String?) -> Unit) {
        if (module != "formal_memory" || operation != "status") {
            componentRequestObserved(module, operation, payload, reply); return
        }
        val ticket = formalObservationAdmission.enter()
        if (ticket == null) { reply(null, "mobile.formal.ui.observation_pending"); return }
        try {
            componentRequestObserved(module, operation, payload) { value, error ->
                formalObservationAdmission.settle(ticket)
                reply(value, error)
            }
        } catch (error: Exception) {
            formalObservationAdmission.settle(ticket)
            throw error
        }
    }
    private fun componentRequestObserved(module: String, operation: String, payload: JSONObject, reply: (JSONObject?, String?) -> Unit) {
        val searchMutation = module in setOf("channels", "beichen_channels", "workbench_channels") && operation == "search.apply"
        if (!formalIdentityAvailable() || closing) {
            if (searchMutation) payload.remove("api_key")
            reply(null, "component.identity_unavailable"); return
        }
        if (module == "formal_memory" && operation == "pulse") {
            val runId = payload.opt("run_id") as? String
            if (payload.length() != 1 || runId == null ||
                !Regex("(?:manual_run_|scheduled_run_)[0-9a-f]{32}").matches(runId)) {
                reply(null, "component.invalid_payload"); return
            }
            // Scoped native activity/state cache only; this read never advances a task.
            reply(automaticTaskPort.formalPulse(runId), null)
            return
        }
        val requiresExecution = module == "formal_memory" && operation in setOf("enqueue", "enqueue.current", "advance", "recover")
        if (requiresExecution && (!ready || recoveryRequired)) {
            val scope = identityState.optString("auth_session_id")
            val generation = identityState.optLong("generation")
            val originalPayload = JSONObject(payload.toString())
            ensureExecutionReady(onReady = {
                if (!identityState.optBoolean("authenticated") || scope != identityState.optString("auth_session_id") ||
                    generation != identityState.optLong("generation")) reply(null, "component.scope_changed")
                else componentRequestAuthorized(module, operation, originalPayload, reply)
            }, onFailure = { error -> reply(null, error) })
            return
        }
        val channelMutation = module in setOf("channels", "beichen_channels", "workbench_channels") && operation in setOf(
            "catalog.apply", "model.bind", "model.permissions", "catalog.import_legacy")
        val beichenMutation = channelMutation && module != "workbench_channels"
        if (beichenMutation && (microphoneBusy || voiceWakeInputBusy)) {
            reply(null, if (microphoneBusy) "mobile.channels.microphone_busy" else "mobile.channels.voice_input_busy"); return
        }
        val mutationReservation = if (beichenMutation) (++channelMutationSequence).also { beichenChannelMutations.add(it) } else null
        fun finishMutation() { mutationReservation?.let { beichenChannelMutations.remove(it) } }
        if (module == "planning" && operation == "presentation.sidebar") {
            loadPlanningSidebar(reply); return
        }
        if (module == "planning" && operation == "presentation.change_snapshot") {
            if (payload.length() != 0) { reply(null, "component.invalid_payload"); return }
            planningChanges.bind(currentPlanningScope())
            planningChanges.refresh(reply)
            return
        }
        if (module == "planning" && operation == "presentation.open") {
            val activity = componentActivity.get()
            if (activity == null || activity.isFinishing || !foreground) {
                reply(null, "planning.navigation_unavailable"); return
            }
            val snapshot = planningSidebarSnapshot.takeIf { planningSidebarScope == currentPlanningScope() }
            val target = try { PlanningNavigation.resolve(payload, snapshot) }
                catch (_: Exception) { reply(null, "planning.invalid_navigation"); return }
            try { activity.openPlanningModule(target) }
            catch (_: Exception) { reply(null, "planning.navigation_unavailable"); return }
            reply(JSONObject(), null); return
        }
        if (module == "planning" && operation == "presentation.analysis") {
            val message = try { PlanningNavigation.analysisText(payload) }
                catch (_: Exception) { reply(null, "component.invalid_payload"); return }
            val activity = componentActivity.get()
            if (activity == null || activity.isFinishing || !foreground || !activity.planningAnalysisVisible() || activeRunId != null ||
                pendingInteraction != null || executionDemand != null || busy || identityBusy ||
                channelMutationPending || microphoneBusy || voiceWakeInputBusy || userAttachmentBusy ||
                submittedAttachmentBinding != null) {
                reply(JSONObject().put("accepted", false), null); return
            }
            val scope = currentPlanningScope()
            val sourceProjection = selectedProjection
            val sourceSessionId = selectedProjection.metadata.sessionId
            val analysisStore = conversationStore
            if (scope == null || !userAttachmentPort.retainDraftForAnalysis()) {
                reply(JSONObject().put("accepted", false), null); return
            }
            val sessionId = try {
                selectionGeneration++
                val created = conversationStore.create("收支分析", message)
                selectedProjection = conversationStore.projection(created.sessionId)
                historyWindow = 200; conversationPage = 0; refreshConversations()
                created.sessionId
            } catch (_: Exception) {
                runCatching { conversationStore.select(sourceSessionId) }
                selectedProjection = sourceProjection
                presentationFailure(); reply(JSONObject().put("accepted", false), null); return
            }
            publish()
            val stillCurrent = { scope != null && scope == currentPlanningScope() && foreground &&
                selectedProjection.metadata.sessionId == sessionId && componentActivity.get() === activity &&
                activity.planningAnalysisVisible() && activeRunId == null && pendingInteraction == null }
            // The new draft is durable before normal admission, independent of the source conversation.
            submit(message, stillCurrent = stillCurrent, admitted = { runId, error ->
                if ((runId == null || error != null) && scope == currentPlanningScope() && conversationStore === analysisStore) {
                    runCatching { analysisStore.restoreEmptySubmissionDraft(sessionId, message); refreshSelectedProjection(sessionId) }
                        .onFailure { presentationFailure() }
                }
                if (scope == currentPlanningScope() && selectedProjection.metadata.sessionId == sessionId &&
                    componentActivity.get() === activity && !activity.isFinishing) {
                    if (runId != null && error == null) activity.openPlanningAnalysisConversation()
                    else selectConversation(sourceSessionId)
                }
                reply(JSONObject().put("accepted", runId != null && error == null), null)
            })
            return
        }
        if (module == "inspiration") when (operation) {
            "presentation.busy" -> {
                if (payload.opt("busy") !is Boolean) { reply(null, "component.invalid_payload"); return }
                componentBusy = payload.getBoolean("busy")
                reply(JSONObject(), null)
                return
            }
            "notification.publish" -> {
                val message = payload.optString("message").take(1000)
                if (componentActivity.get() != null && message.isNotBlank())
                    android.widget.Toast.makeText(context, message, android.widget.Toast.LENGTH_LONG).show()
                reply(JSONObject(), null); return
            }
            "clipboard.write_text" -> {
                val text = payload.optString("text")
                if (text.length > 4 * 1024 * 1024 || componentActivity.get() == null || !foreground) {
                    reply(null, "component.clipboard.unavailable"); return
                }
                (context.getSystemService(Context.CLIPBOARD_SERVICE) as android.content.ClipboardManager)
                    .setPrimaryClip(android.content.ClipData.newPlainText("易辰", text))
                reply(JSONObject(), null); return
            }
            "file_picker.select_images", "file_export.save_text" -> {
                val activity = componentActivity.get()
                if (activity == null || activity.isFinishing || !foreground || componentDocument != null) {
                    reply(null, "component.document.busy"); return
                }
                if (operation == "file_export.save_text" &&
                    (payload.opt("text") !is String || payload.getString("text").isEmpty() ||
                    payload.getString("text").toByteArray(Charsets.UTF_8).size > ComponentDocuments.MAX_TEXT_BYTES)) {
                    reply(null, "component.export.invalid_size"); return
                }
                componentDocument = ComponentDocument(operation, JSONObject(payload.toString()), identityState.getString("auth_session_id"), reply)
                try { activity.launchComponentDocument(operation, payload) }
                catch (_: Exception) { componentDocument = null; reply(null, "component.document.unavailable") }
                return
            }
        }
        val scope = identityState.optString("auth_session_id")
        val planningFence = PlanningRequestFence(currentPlanningScope())
        val skillModule = module == "skill" || module == "sequence"
        val skillLifecycle = skillModule && operation in setOf("management.set_enabled", "management.remove")
        // A hidden view may clear its password reference without cancelling an admitted command.
        val commandPayload = JSONObject(payload.toString())
        fun clearSearchKey() {
            if (searchMutation) { commandPayload.remove("api_key"); payload.remove("api_key") }
        }
        val observesExecution = module in setOf("inspiration", "formal_memory", "planning", "automation")
        fun executionProjection() = if (observesExecution) call("component_execution_status") else JSONObject()
        enqueue(lane = MobileBridgeRequestQueues.laneFor(module, operation, payload.optString("operation")),
            secrets = listOf(config?.apiKey.orEmpty(), payload.optJSONObject("mutation")?.optString("credential_value").orEmpty(),
                if (searchMutation) commandPayload.optString("api_key") else "",
                if (skillLifecycle) commandPayload.optString("password") else ""),
            onDiscarded = {
                clearSearchKey()
                if (skillLifecycle) { commandPayload.remove("password"); payload.remove("password") }
                finishMutation(); reply(null, "component.scope_changed")
            }, task = {
            try {
                if (((channelMutation || searchMutation) && (scope != identityState.optString("auth_session_id") ||
                    !identityState.optBoolean("authenticated") || !identityState.optBoolean("formal_ready"))) ||
                    ((skillModule || module in setOf("component_pages", "persona", "memory_maintenance", "runtime_policy", "notebook", "social")) && (scope != identityState.optString("auth_session_id") ||
                    !identityState.optBoolean("authenticated") || (module == "social" && !identityState.optBoolean("formal_ready")) ||
                    closing)) ||
                    (module == "planning" && !planningFence.permits(currentPlanningScope(),
                        identityState.optBoolean("authenticated") && !identityBusy, closing))) {
                    payload.remove("password")
                    commandPayload.remove("password")
                    return@enqueue JSONObject().put("component_error", "component.scope_changed")
                        .put("execution", executionProjection())
                }
                if (ManualLibraryAccess.blocksRequest(module, automaticTaskPort.formalActiveJobCount() > 0)) {
                    payload.remove("password")
                    commandPayload.remove("password")
                    return@enqueue JSONObject().put("component_error", ManualLibraryAccess.deferredCode)
                        .put("execution", executionProjection())
                }
                if (skillModule || module in setOf("persona", "runtime_policy", "notebook", "formal_memory", "automation", "speech") ||
                    (module == "storage" && operation in setOf("cleanup_list", "cleanup_preview", "cleanup_confirm"))) {
                    call("prepare_local", File(context.filesDir, "beichen").absolutePath)
                }
                val value = call("component_invoke", module, operation, commandPayload.toString(), keepFailureReceipt = channelMutation)
                JSONObject().put("value", value).put("execution", executionProjection())
            } catch (error: Exception) {
                val code = Regex("(?:inspiration|component|planning|mobile|llm|xingshi|beichen)\\.[A-Za-z0-9_.-]+").find(error.message.orEmpty())?.value
                    ?: "component.operation_failed"
                JSONObject().put("component_error", code).put("execution", executionProjection())
            } finally {
                clearSearchKey()
                if (module in setOf("persona", "memory_maintenance", "notebook", "social") || skillLifecycle) {
                    commandPayload.remove("password")
                    payload.remove("password")
                }
                if (channelMutation) {
                    commandPayload.optJSONObject("mutation")?.remove("credential_value")
                    payload.optJSONObject("mutation")?.remove("credential_value")
                }
            }
        }, success = { result ->
            finishMutation()
            if (scope != identityState.optString("auth_session_id") || (module == "planning" &&
                !planningFence.permits(currentPlanningScope(), identityState.optBoolean("authenticated"), closing)))
                reply(null, "component.scope_changed")
            else {
                if (result.getJSONObject("execution").has("pending"))
                    componentTasksPending = result.getJSONObject("execution").optBoolean("pending")
                planningChanges.accept(result.getJSONObject("execution").optJSONObject("planning_change"))
                if (module == "formal_memory") {
                    formalRuntimeHold.observe(operation, payload, result.optJSONObject("value"), result.has("component_error"),
                        result.optString("component_error"))
                    publish()
                }
                if (result.has("component_error")) {
                    reply(null, result.getString("component_error"))
                    refreshIdentity()
                }
                else reply(result.getJSONObject("value"), null)
            }
        }, failure = { message ->
            finishMutation()
            clearSearchKey()
            if (module in setOf("notebook", "social") || skillLifecycle) { commandPayload.remove("password"); payload.remove("password") }
            if (scope != identityState.optString("auth_session_id") || (module == "planning" &&
                !planningFence.permits(currentPlanningScope(), identityState.optBoolean("authenticated"), closing))) {
                reply(null, "component.scope_changed"); return@enqueue
            }
            if (operation == "workbench.task.submit") componentTasksPending = true
            if (module == "formal_memory") {
                formalRuntimeHold.observe(operation, payload, null, true)
                publish()
            }
            val code = Regex("(?:inspiration|component|planning|mobile|llm|xingshi|beichen)\\.[A-Za-z0-9_.-]+").find(message)?.value
                ?: "component.operation_failed"
            reply(null, code)
            refreshIdentity()
        })
    }

    private fun currentPlanningScope(): String? {
        if (!formalIdentityAvailable() || closing) return null
        val session = identityState.optString("auth_session_id")
        val generation = identityState.optLong("generation", -1L)
        return if (session.isNotBlank() && generation >= 0L) "$session:$generation" else null
    }

    private fun publishPlanningChange(change: PlanningChange) {
        if (change.scopeKey != currentPlanningScope() || !foreground) return
        planningSidebarSnapshot = null
        planningSidebarScope = ""
        planningSidebarRange = ""
        componentSurfaces.values.filter { it.module == "planning" }.forEach { it.planningChanged(change) }
    }

    private fun readPlanningChange(reply: (JSONObject?, String?) -> Unit) {
        val fence = PlanningRequestFence(currentPlanningScope())
        enqueue(lane = MobileBridgeLane.LOCAL_METADATA, onDiscarded = { reply(null, "component.scope_changed") }, task = {
            check(fence.permits(currentPlanningScope(), identityState.optBoolean("authenticated") && !identityBusy, closing) && foreground) {
                "component.scope_changed"
            }
            call("planning_change_snapshot")
        }, success = {
            if (fence.permits(currentPlanningScope(), identityState.optBoolean("authenticated"), closing) && foreground) reply(it, null)
            else reply(null, "component.scope_changed")
        }, failure = { reply(null, "planning.unavailable") })
    }

    fun completeComponentDocument(data: Intent?) {
        val request = componentDocument ?: return
        componentDocument = null
        if (data == null) {
            request.reply(if (request.operation == "file_picker.select_images") JSONObject().put("attachments", JSONArray())
                else JSONObject().put("saved", false), null)
            releaseIfIdle(); return
        }
        enqueue(lane = MobileBridgeLane.WORKBENCH_EXECUTION, task = {
            val current = call("identity_status")
            check(current.optBoolean("authenticated") && current.optString("auth_session_id") == request.scope) { "component.scope_changed" }
            if (request.operation == "file_export.save_text") {
                val uri = data.data ?: error("component.export.invalid_uri")
                val name = ComponentDocuments.saveNewText(context, uri, request.payload.getString("text"))
                JSONObject().put("saved", true).put("display_name", name)
            } else {
                val directory = File(call("component_image_directory").getString("path"))
                val attachments = JSONArray()
                for (uri in ComponentDocuments.selections(data)) {
                    val image = ComponentDocuments.copyImage(context, uri, directory)
                    val binding = call("component_register_image", image.file.path, image.displayName, image.mime)
                    val preview = image.preview?.let { android.util.Base64.encodeToString(it, android.util.Base64.NO_WRAP) }
                    attachments.put(JSONObject().put("binding", binding).put("preview_base64", preview ?: JSONObject.NULL)
                        .put("preview_mime_type", "image/jpeg"))
                }
                JSONObject().put("attachments", attachments)
            }
        }, success = { result -> request.reply(result, null) },
            failure = { request.reply(null, "component.document.failed") })
    }

    fun loadPlanningSidebar(reply: (JSONObject?, String?) -> Unit) {
        if (!formalIdentityAvailable() || closing || !foreground) {
            reply(null, "component.identity_unavailable"); return
        }
        val fence = PlanningRequestFence(currentPlanningScope())
        val today = LocalDate.now().toString()
        val zone = TimeZone.getDefault().id
        val range = "$today:$zone"
        val cached = planningSidebarSnapshot?.takeIf { planningSidebarScope == fence.scopeKey && planningSidebarRange == range &&
            it.optLong("change_cursor", -1L) == planningChanges.current()?.changeCursor }
        if (cached != null) { reply(JSONObject(cached.toString()), null); return }
        enqueue(lane = MobileBridgeLane.LOCAL_METADATA, onDiscarded = { reply(null, "component.scope_changed") }, task = {
            check(fence.permits(currentPlanningScope(), identityState.optBoolean("authenticated") && !identityBusy, closing) && foreground) {
                "component.scope_changed"
            }
            call("planning_sidebar", today, zone)
        },
            success = {
                if (!fence.permits(currentPlanningScope(), identityState.optBoolean("authenticated"), closing) || !foreground)
                    reply(null, "component.scope_changed")
                else {
                    if (it.optLong("change_cursor", -1L) >= (planningChanges.current()?.changeCursor ?: 0L)) {
                        planningSidebarSnapshot = JSONObject(it.toString())
                        planningSidebarScope = fence.scopeKey.orEmpty()
                        planningSidebarRange = range
                    }
                    reply(it, null)
                }
            }, failure = { reply(null, "planning.unavailable") })
    }
    fun currentGovernance(): JSONObject? = governanceState?.let { JSONObject(it.toString()) }
    fun currentInspirationPrompt(): String = inspirationDraft
    fun setInspirationPrompt(value: String) { if (identityState.optBoolean("authenticated")) inspirationDraft = value }

    fun beginIdentityDocumentOperation(): Boolean {
        if (busy || identityBusy || identityCheckPending || inspirationBusy || inspirationPending() || workbenchFeedbackPending || closing || activeRunId != null || identityDocumentPending ||
            componentBusy || componentTasksPending || formalRuntimeHold.pending || componentDocument != null) return false
        identityDocumentPending = true
        return true
    }

    fun finishIdentityDocumentOperation() {
        identityDocumentPending = false
        releaseIfIdle()
    }

    fun beginResponseAttachmentSave(activity: MainActivity, attachment: ResponseAttachmentProjection) {
        val ticket = requestScopeFence.capture()
        if (!attachment.exportableHint || !formalIdentityAvailable() || closing || ticket == null) {
            attachmentNotice(R.string.ui_response_attachment_unavailable)
            return
        }
        if (responseAttachmentExporting != null || userAttachmentSave != null) {
            attachmentNotice(R.string.ui_response_attachment_busy)
            return
        }
        try {
            val selection = responseAttachmentPicker.begin(attachment, ticket)
            if (selection == null) {
                attachmentNotice(R.string.ui_response_attachment_busy)
                return
            }
            activity.launchResponseAttachmentSave(selection)
        }
        catch (_: Exception) {
            responseAttachmentPicker.clear()
            attachmentNotice(R.string.ui_response_attachment_unavailable)
        }
    }

    fun completeResponseAttachmentSave(requestCode: Int, data: Intent?) {
        if (userAttachmentSave?.requestCode == requestCode) { completeUserAttachmentSave(requestCode, data); return }
        val selection = responseAttachmentPicker.take(requestCode, data?.data != null, requestScopeFence) ?: return
        val destination = data?.data ?: return
        if (!formalIdentityAvailable() || closing || destination.scheme != "content") {
            attachmentNotice(R.string.ui_response_attachment_unavailable)
            return
        }
        val request = ++responseAttachmentExportSequence
        responseAttachmentExporting = request
        val sink = ResponseAttachmentSink(context, destination) { requestScopeFence.accepts(selection.ticket) }
        fun finish() { if (responseAttachmentExporting == request) responseAttachmentExporting = null }
        enqueue(lane = MobileBridgeLane.RESPONSE_ATTACHMENT_EXPORT, secrets = emptyList(),
            onDiscarded = {
                finish()
                if (sink.mayHavePartialContent() || sink.completed()) attachmentNotice(R.string.ui_response_attachment_partial)
            }, task = {
                try {
                    call("response_attachment_export", selection.attachment.exportRequest(selection.ticket).toString(), sink,
                        keepFailureReceipt = true)
                } finally { sink.abort() }
            }, success = { result ->
                finish()
                val accepted = result.optBoolean("ok") && sink.completed() &&
                    result.optString("response_id") == selection.attachment.responseId &&
                    result.optString("attachment_id") == selection.attachment.attachmentId &&
                    result.optLong("size_bytes", -1L) == sink.completedSize()
                val hostError = result.optJSONObject("_host_error")
                attachmentNotice(when {
                    accepted -> R.string.ui_response_attachment_saved
                    sink.mayHavePartialContent() || sink.completed() || result.optBoolean("partial") ||
                        hostError?.optBoolean("outcome_unknown") == true -> R.string.ui_response_attachment_partial
                    hostError?.optString("code") == "mobile.response_attachment.destination_not_empty_or_unknown" ->
                        R.string.ui_response_attachment_destination_rejected
                    hostError?.optString("code") == "mobile.response_attachment.source_missing" ->
                        R.string.ui_response_attachment_source_missing
                    else -> savedNoteAttachmentProblem(hostError?.optString("code")) ?: R.string.ui_response_attachment_unavailable
                })
            }, failure = { error ->
                finish()
                attachmentNotice(when {
                    sink.mayHavePartialContent() || sink.completed() -> R.string.ui_response_attachment_partial
                    error.contains("destination_not_empty_or_unknown") -> R.string.ui_response_attachment_destination_rejected
                    else -> savedNoteAttachmentProblem(error) ?: R.string.ui_response_attachment_unavailable
                })
            })
    }

    fun beginUserAttachmentSave(activity: MainActivity, attachment: UserAttachmentProjection, sessionId: String) =
        beginOwnedUserAttachmentSave(activity, attachment, sessionId, null)

    fun beginFrameworkStickerSave(activity: MainActivity, sticker: FrameworkStickerProjection, sessionId: String) {
        val source = stickerAttachment(sticker) ?: return
        beginOwnedUserAttachmentSave(activity, source, sessionId, sticker)
    }

    private fun stickerAttachment(sticker: FrameworkStickerProjection): UserAttachmentProjection? {
        val suffix = when (sticker.mimeType) { "image/png" -> "png"; "image/jpeg" -> "jpg"; "image/gif" -> "gif"; "image/webp" -> "webp"; else -> return null }
        return UserAttachmentProjection(sticker.token, "${sticker.token}.$suffix", "sticker.$suffix",
            sticker.mimeType, "image", sticker.sizeBytes, sticker.sha256)
    }

    private fun ownsUserAttachmentSave(value: UserAttachmentSave) =
        selectedProjection.metadata.sessionId == value.sessionId &&
            if (value.sticker != null) conversationStore.ownsSticker(value.sessionId, value.sticker)
            else conversationStore.ownsUserAttachment(value.sessionId, value.attachment)

    private fun beginOwnedUserAttachmentSave(activity: MainActivity, attachment: UserAttachmentProjection,
        sessionId: String, sticker: FrameworkStickerProjection?) {
        val ticket = requestScopeFence.capture()
        if (ticket == null || !formalIdentityAvailable() || closing) { attachmentNotice(R.string.ui_response_attachment_unavailable); return }
        userAttachmentSave?.takeIf { !requestScopeFence.accepts(it.ticket) }?.let { userAttachmentSave = null }
        if (responseAttachmentExporting != null || responseAttachmentPicker.hasPending() || userAttachmentSave != null) {
            attachmentNotice(R.string.ui_response_attachment_busy); return
        }
        try {
            val selection = UserAttachmentSave(attachment, sticker, sessionId, ticket, responseAttachmentRequestCodes.allocate())
            check(ownsUserAttachmentSave(selection)) { "mobile.attachments.source_unavailable" }
            userAttachmentSave = selection
            activity.launchUserAttachmentSave(attachment, selection.requestCode)
        } catch (_: Exception) { userAttachmentSave = null; attachmentNotice(R.string.ui_response_attachment_unavailable) }
    }

    private fun completeUserAttachmentSave(requestCode: Int, data: Intent?) {
        val selection = userAttachmentSave?.takeIf { it.requestCode == requestCode } ?: return
        userAttachmentSave = null
        val destination = data?.data ?: return
        if (!requestScopeFence.accepts(selection.ticket) || !formalIdentityAvailable() || closing ||
            !ownsUserAttachmentSave(selection) || destination.scheme != "content") {
            attachmentNotice(R.string.ui_response_attachment_unavailable); return
        }
        val sink = ResponseAttachmentSink(context, destination, MobileUserAttachmentPort.MAX_FILE_BYTES) {
            requestScopeFence.accepts(selection.ticket) && ownsUserAttachmentSave(selection)
        }
        val request = ++responseAttachmentExportSequence
        responseAttachmentExporting = request
        fun finish() { if (responseAttachmentExporting == request) responseAttachmentExporting = null }
        enqueue(lane = MobileBridgeLane.RESPONSE_ATTACHMENT_EXPORT, secrets = emptyList(),
            onDiscarded = { finish(); if (sink.mayHavePartialContent() || sink.completed()) attachmentNotice(R.string.ui_response_attachment_partial) },
            task = {
                try {
                    check(requestScopeFence.accepts(selection.ticket) && ownsUserAttachmentSave(selection))
                    val size = userAttachmentPort.copyAttachmentToSink(selection.attachment, selection.sessionId,
                        selection.ticket.scope.session, selection.ticket.scope.generation, sink)
                    JSONObject().put("ok", true).put("size_bytes", size)
                } finally { sink.abort() }
            }, success = { result ->
                finish()
                attachmentNotice(if (result.optBoolean("ok") && sink.completed() &&
                    sink.completedSize() == selection.attachment.sizeBytes) R.string.ui_response_attachment_saved
                    else R.string.ui_response_attachment_partial)
            }, failure = {
                finish()
                attachmentNotice(if (sink.mayHavePartialContent() || sink.completed()) R.string.ui_response_attachment_partial
                    else R.string.ui_response_attachment_unavailable)
            })
    }

    private fun attachmentNotice(resource: Int) {
        android.widget.Toast.makeText(context, text(resource), android.widget.Toast.LENGTH_LONG).show()
    }

    fun localAttachmentOpener(message: ChatMessage, sessionId: String): ChatMediaOpenReader? {
        val response = message.attachment?.takeIf { it.exportableHint }
        val sticker = message.sticker
        val upload = message.userAttachment ?: sticker?.let(::stickerAttachment)
        if (response == null && upload == null) return null
        return open@{ pending, complete ->
            val ticket = requestScopeFence.capture()
            fun scopeCurrent() = requestScopeFence.accepts(ticket) && selectedProjection.metadata.sessionId == sessionId
            fun preparing() = pending() && scopeCurrent()
            val scopeChanged = "mobile.chat_media.scope_changed"
            if (ticket == null || !formalIdentityAvailable() || closing || !preparing()) {
                complete(Result.failure(IllegalStateException(scopeChanged)))
                return@open
            }
            var prepared: ChatMediaOpenSource? = null
            fun failed(code: String) {
                prepared?.close(); prepared = null
                complete(Result.failure(IllegalStateException(code)))
            }
            enqueue(lane = MobileBridgeLane.RESPONSE_ATTACHMENT_EXPORT, secrets = emptyList(),
                onDiscarded = { failed(scopeChanged) }, task = {
                    check(preparing()) { scopeChanged }
                    prepared = if (response != null) {
                        check(selectedProjection.messages.any { it.attachment == response }) { scopeChanged }
                        val size = checkNotNull(response.sizeBytes)
                        ChatMediaOpenProvider.stage(context, size, NewDocumentAttachmentStream.MAX_BYTES, ::preparing, ::scopeCurrent) { sink ->
                            val result = call("response_attachment_export", response.exportRequest(ticket).toString(), sink,
                                keepFailureReceipt = true)
                            check(result.optBoolean("ok") && result.optString("response_id") == response.responseId &&
                                result.optString("attachment_id") == response.attachmentId && result.optLong("size_bytes", -1L) == size) {
                                result.optJSONObject("_host_error")?.optString("code") ?: "mobile.chat_media.unavailable"
                            }
                        }
                    } else {
                        val source = checkNotNull(upload)
                        fun owns() = if (sticker != null) conversationStore.ownsSticker(sessionId, sticker)
                            else conversationStore.ownsUserAttachment(sessionId, source)
                        check(owns()) { scopeChanged }
                        if (source.localReference) ChatMediaOpenSource(source.sizeBytes.takeIf { it >= 0 }, ::scopeCurrent,
                            userAttachmentPort.openReferenceForViewing(source, sessionId, ticket.scope.session,
                                ticket.scope.generation, ::scopeCurrent))
                        else ChatMediaOpenProvider.stage(context, source.sizeBytes, MobileUserAttachmentPort.MAX_FILE_BYTES,
                            ::preparing, ::scopeCurrent) { sink ->
                            userAttachmentPort.copyAttachmentToSink(source, sessionId, ticket.scope.session, ticket.scope.generation, sink)
                        }
                    }
                    JSONObject()
                }, success = {
                    if (!preparing()) failed(scopeChanged)
                    else {
                        val source = checkNotNull(prepared)
                        prepared = null
                        complete(Result.success(source))
                    }
                }, failure = ::failed)
        }
    }

    fun identityDocumentFailure() {
        hasError = true
        status = text(R.string.ui_identity_file_failed)
        publish()
    }

    fun readIdentityImportName(uri: Uri, result: (String?) -> Unit) {
        enqueue(lane = MobileBridgeLane.LOCAL_METADATA, scopeFenced = false, secrets = emptyList(), task = {
            val name = context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { cursor ->
                if (cursor.moveToFirst()) cursor.getString(0)?.take(256) else null
            }
            JSONObject().put("display_name", name)
        }, success = { result(it.optString("display_name").takeIf { name -> name.isNotBlank() && name != "null" }) },
            failure = { result(null) })
    }

    fun rereadIdentityState() {
        refreshIdentity()
    }

    fun takeRegisteredIdentityRecovery(): String? {
        val account = registrationRecoveryAccount ?: return null
        if (identityState.optBoolean("native_identity_unknown") || identityState.optString("state") != "locked") return null
        val local = identityState.optJSONArray("local_identities") ?: return null
        registrationRecoveryAccount = null
        return account.takeIf { value -> (0 until local.length()).any { local.optJSONObject(it)?.optString("account_name") == value } }
    }

    private fun identityFailureMessage(message: String): String {
        val code = identityFailureCode(message)
        val reason = when (code) {
            "identity.package.PackageAuthenticationFailed" -> R.string.ui_identity_password_or_package_invalid
            "identity.package.MalformedPackage", "identity.package.UnsupportedVersion", "identity.package.UnsupportedAlgorithm",
            "identity.package.PackageTooLarge", "identity.package.InvalidMetadata" -> R.string.ui_identity_package_invalid
            "identity.package.TargetExists", "identity.registry.AccountConflict", "identity.device.AlreadyRegistered" -> R.string.ui_identity_target_exists
            "identity.device.SecretMissing" -> R.string.ui_identity_device_secret_missing
            "identity.device.IoFailure", "identity.device.SecretStoreUnavailable", "identity.device.SecretStoreResourceExhausted" -> R.string.ui_identity_device_store_unavailable
            "identity.device.IdentityMismatch", "identity.device.SignatureInvalid", "identity.device.SecretInvalid",
            "identity.device.RegistrationMalformed", "identity.device.LicenseMalformed", "identity.device_binding_mismatch" -> R.string.ui_identity_device_invalid
            "identity.registry.IdentityNotFound" -> R.string.ui_identity_registration_required
            "identity.registry.IoFailure", "identity.registry.MalformedRegistry", "identity.registry.UnsupportedVersion",
            "identity.registry.IdentityMismatch", "identity.registry.RecoveryFailed" -> R.string.ui_identity_registry_unavailable
            "identity.profile.IdentityMismatch", "identity.profile.MalformedProfile", "identity.profile.UnsupportedVersion" -> R.string.ui_identity_profile_invalid
            "identity.resume.device_locked" -> R.string.ui_identity_device_locked
            "mobile.upgrade.bridge_020_required" -> R.string.ui_upgrade_bridge_020_required
            else -> R.string.ui_identity_operation_failed
        }
        return context.getString(R.string.ui_identity_failed, text(reason) + if (code == null) "" else " ($code)")
    }

    fun currentCognitionBackup(): JSONObject = JSONObject(cognitionBackupState.toString())

    private fun cognitionCopyPending() = identityDocumentPending && cognitionBackupState.optString("ui_stage") in
        setOf("selecting_export", "selecting_import", "password", "exporting", "validating", "validated", "cancelling")

    fun cognitionArchiveSelectionAvailable() = formalIdentityAvailable() && !closing &&
        !identityDocumentPending && !identityCheckPending && !channelMutationPending &&
        automaticTaskPort.formalActiveJobCount() == 0

    fun cognitionReplacementAvailable() = formalIdentityAvailable() && !busy && !closing &&
        !identityCheckPending && !inspirationBusy && !inspirationPending() &&
        !workbenchFeedbackPending && !componentBusy && !componentTasksPending && !formalRuntimeHold.pending &&
        componentDocument == null && activeRunId == null

    fun beginCognitionArchiveSelection(importing: Boolean): JSONObject? {
        if (!cognitionArchiveSelectionAvailable()) return null
        identityDocumentPending = true
        cognitionBackupState = JSONObject().put("ui_operation", ++cognitionBackupSequence)
            .put("ui_session", deviceReadSession).put("ui_generation", identityState.optLong("generation"))
            .put("ui_stage", if (importing) "selecting_import" else "selecting_export")
            .put("ui_message", text(R.string.ui_cognition_backup_selecting)).put("ui_importing", importing)
        publish()
        return currentCognitionBackup()
    }

    fun cognitionSelectionCurrent(selection: JSONObject): Boolean = identityDocumentPending &&
        cognitionOperationMatches(selection) &&
        selection.optString("ui_session").isNotBlank() &&
        selection.optString("ui_session") == identityState.optString("auth_session_id") &&
        selection.optLong("ui_generation", -1L) == identityState.optLong("generation", -2L) &&
        identityState.optBoolean("authenticated") && !identityBusy

    private fun cognitionOperationMatches(selection: JSONObject) =
        selection.optLong("ui_operation", -1L) == cognitionBackupState.optLong("ui_operation", -2L)

    fun cognitionDocumentSelected(selection: JSONObject, uri: Uri): Boolean {
        if (!cognitionSelectionCurrent(selection) || uri.scheme != "content" ||
            cognitionBackupState.optString("ui_stage") !in setOf("selecting_export", "selecting_import")) return false
        cognitionBackupState.put("ui_stage", "password").put("ui_message", text(R.string.ui_cognition_backup_password_pending))
            .put("ui_filename", text(R.string.ui_identity_file_selected))
        readIdentityImportName(uri) { name ->
            if (cognitionSelectionCurrent(selection) && name != null) {
                cognitionBackupState.put("ui_filename", name)
                publish()
            }
        }
        publish()
        return true
    }

    fun cancelCognitionSelection(selection: JSONObject, failed: Boolean = false) {
        if (!cognitionSelectionCurrent(selection) || cognitionBackupState.optString("ui_stage") !in
            setOf("selecting_export", "selecting_import", "password")) return
        cognitionBackupState.put("ui_stage", if (failed) "error" else "cancelled")
            .put("ui_message", text(if (failed) R.string.ui_cognition_backup_document_failed else R.string.ui_cognition_backup_cancelled))
            .put("ui_error", failed)
        finishIdentityDocumentOperation()
        publish()
    }

    private fun beginCognitionOperation(selection: JSONObject, stage: String, message: Int): Boolean {
        if (stage == "exporting" && cognitionSelectionCurrent(selection) && automaticTaskPort.formalActiveJobCount() > 0) {
            val receipt = JSONObject().put("code", "xingshi.formal.read_deferred_organizing")
            projectCognitionReceipt(selection, receipt, "error", cognitionFailureMessage(receipt, R.string.ui_cognition_backup_busy), true)
            finishIdentityDocumentOperation()
            publish()
            return false
        }
        if (!cognitionSelectionCurrent(selection) || !formalIdentityAvailable() || closing ||
            (stage == "replacing" && !cognitionReplacementAvailable())) {
            android.widget.Toast.makeText(context, R.string.ui_cognition_backup_busy, android.widget.Toast.LENGTH_SHORT).show()
            return false
        }
        cognitionBackupState.put("ui_stage", stage).put("ui_message", text(message)).put("ui_error", false)
        if (stage == "replacing") {
            busy = true
            main.removeCallbacks(pollTask)
        }
        publish()
        return true
    }

    private fun cognitionFailureMessage(receipt: JSONObject, fallback: Int): String {
        val code = identityFailureCode(receipt.optString("code"))
        val reason = when (code) {
            "xingshi.formal.read_deferred_organizing" -> R.string.ui_memory_organizing
            "mobile.xingshi_backup.unfinished_work", "mobile.xingshi_backup.snapshot_busy" -> R.string.ui_cognition_backup_busy
            "mobile.xingshi_backup.authorization_denied" -> R.string.ui_cognition_backup_authorization_denied
            "identity.package.PackageAuthenticationFailed" ->
                R.string.ui_cognition_backup_password_invalid
            "xingshi.migration.identity_mismatch", "xingshi.migration.package_authentication_failed",
            "xingshi.migration.package_header_invalid", "xingshi.migration.package_frame_invalid",
            "xingshi.migration.inventory_invalid", "xingshi.migration.inventory_integrity_failed",
            "xingshi.migration.archive_invalid", "mobile.xingshi_backup.migration_material_incompatible" ->
                R.string.ui_cognition_backup_package_invalid
            "xingshi.migration.package_limit_exceeded", "mobile.xingshi_backup.archive_size_invalid" -> R.string.ui_cognition_backup_limit
            else -> fallback
        }
        return text(reason) + if (code == null) "" else " ($code)"
    }

    private fun projectCognitionReceipt(selection: JSONObject, receipt: JSONObject, stage: String, message: String,
        error: Boolean, projectRuntime: Boolean = false) {
        val filename = cognitionBackupState.optString("ui_filename")
        cognitionBackupState = JSONObject(receipt.toString()).put("ui_stage", stage).put("ui_message", message)
            .put("ui_error", error).put("ui_operation", selection.optLong("ui_operation"))
            .put("ui_session", selection.optString("ui_session")).put("ui_generation", selection.optLong("ui_generation"))
            .put("ui_filename", filename)
        val warning = identityFailureCode(receipt.optString("cleanup_warning"))
        if (warning != null) cognitionBackupState.put("ui_message", message + "\n" +
            context.getString(R.string.ui_cognition_backup_cleanup_warning, warning))
        if (projectRuntime) {
            status = cognitionBackupState.getString("ui_message")
            hasError = error
        }
    }

    private fun projectCognitionStoppedRuntime(receipt: JSONObject) {
        if (receipt.optBoolean("runtime_stopped") || receipt.optBoolean("cleanup_unknown")) {
            ready = false
            suspended = false
            recoveryRequired = false
            executionNeedsPoll = false
            main.removeCallbacks(pollTask)
        }
        // Only explicit replacement projects a stopped execution runtime.
    }

    private fun cognitionCopyReceiptValid(receipt: JSONObject) =
        listOf("runtime_stopped", "restart_required", "cleanup_unknown", "live_changed").all { receipt.opt(it) == false }

    private fun readCognitionRestartState(receipt: JSONObject): JSONObject {
        if (receipt.optBoolean("restart_required") || receipt.optBoolean("live_changed") || receipt.optBoolean("cleanup_unknown")) {
            runCatching { call("identity_status") }.onSuccess { receipt.put("identity_snapshot", it) }
        }
        return receipt
    }

    private fun rereadCognitionRuntimeAfterFailure(selection: JSONObject) {
        if (!cognitionOperationMatches(selection)) return
        val failureMessage = cognitionBackupState.optString("ui_message")
        busy = true
        ready = false
        cognitionBackupState.put("ui_stage", "checking").put("ui_message",
            failureMessage + "\n" + text(R.string.ui_cognition_backup_runtime_check))
        publish()
        enqueue(scopeFenced = false, secrets = emptyList(), task = { call("status") }, success = { result ->
            if (!cognitionOperationMatches(selection)) return@enqueue
            busy = false
            cognitionBackupState.put("ui_stage", "error").put("ui_message", failureMessage)
            when (result.optString("state")) {
                "running" -> ready = !result.optBoolean("local_only")
                "closed", "cleanup_failed", "cleanup_unknown" -> projectCognitionStoppedRuntime(JSONObject().put("runtime_stopped", true))
            }
            publish()
            refreshIdentity()
            schedulePoll()
        }, failure = {
            if (!cognitionOperationMatches(selection)) return@enqueue
            busy = false
            cognitionBackupState.put("ui_stage", "error").put("ui_message",
                failureMessage + "\n" + text(R.string.ui_cognition_backup_runtime_unknown))
            publish()
            refreshIdentity()
        })
    }

    fun exportCognition(uri: Uri, selection: JSONObject, password: String, reason: String) {
        if (cognitionBackupState.optString("ui_stage") != "password" ||
            !beginCognitionOperation(selection, "exporting", R.string.ui_cognition_backup_exporting)) return
        val session = selection.getString("ui_session")
        val sink = CognitionArchiveSink(context, uri, session) { deviceReadSession }
        enqueue(lane = MobileBridgeLane.RESPONSE_ATTACHMENT_EXPORT, scopeFenced = false, secrets = listOf(password), task = {
            check(deviceReadSession == session) { "mobile.xingshi_backup.identity_changed" }
            check(automaticTaskPort.formalActiveJobCount() == 0) { "xingshi.formal.read_deferred_organizing" }
            call("xingshi_backup_export", password, reason, sink, keepFailureReceipt = true)
        }, success = { receipt ->
            if (!cognitionOperationMatches(selection)) return@enqueue
            if (!cognitionSelectionCurrent(selection)) { finishIdentityDocumentOperation(); publish(); return@enqueue }
            val exported = receipt.optBoolean("ok") && cognitionCopyReceiptValid(receipt) && receipt.optString("state") == "exported" &&
                receipt.optInt("format_version") == 3 &&
                receipt.optLong("bytes") in 1..CognitionArchiveDocuments.MAX_ARCHIVE_BYTES &&
                receipt.optString("sha256").matches(Regex("[0-9a-f]{64}"))
            projectCognitionReceipt(selection, receipt, if (exported) "exported" else "error",
                if (exported) text(R.string.ui_cognition_backup_exported) else cognitionFailureMessage(receipt,
                    R.string.ui_cognition_backup_failed), !exported)
            finishIdentityDocumentOperation()
            publish()
            schedulePoll()
        }, failure = { message ->
            if (!cognitionOperationMatches(selection)) return@enqueue
            if (cognitionSelectionCurrent(selection)) {
                projectCognitionReceipt(selection, JSONObject().put("code", identityFailureCode(message)), "error",
                    cognitionFailureMessage(JSONObject().put("code", identityFailureCode(message)), R.string.ui_cognition_backup_failed), true)
                finishIdentityDocumentOperation()
            }
            publish()
            schedulePoll()
        })
    }

    fun previewCognition(uri: Uri, selection: JSONObject, password: String, reason: String) {
        if (cognitionBackupState.optString("ui_stage") != "password" ||
            !beginCognitionOperation(selection, "validating", R.string.ui_cognition_backup_validating)) return
        val session = selection.getString("ui_session")
        val source = CognitionArchiveSource(context, uri, session) { deviceReadSession }
        enqueue(lane = MobileBridgeLane.RESPONSE_ATTACHMENT_EXPORT, scopeFenced = false, secrets = listOf(password), task = {
            check(deviceReadSession == session) { "mobile.xingshi_backup.identity_changed" }
            call("xingshi_backup_preview", password, reason, source, keepFailureReceipt = true)
        }, success = { receipt ->
            if (!cognitionOperationMatches(selection)) { discardCognitionCandidate(receipt.optString("candidate_ref")); return@enqueue }
            if (!cognitionSelectionCurrent(selection)) {
                discardCognitionCandidate(receipt.optString("candidate_ref"))
                finishIdentityDocumentOperation(); publish(); return@enqueue
            }
            val validated = receipt.optBoolean("ok") && cognitionCopyReceiptValid(receipt) && receipt.optString("state") == "validated" &&
                receipt.optBoolean("requires_confirmation") && !receipt.optBoolean("ready_to_replace") &&
                receipt.optString("candidate_ref").matches(Regex("[0-9a-f]{32}")) &&
                receipt.optString("sha256").matches(Regex("[0-9a-f]{64}")) &&
                receipt.optString("source_device_id").isNotBlank() && receipt.optLong("exported_at_unix_ms") > 0L &&
                receipt.optJSONObject("table_rows")?.let { rows ->
                    listOf("formal.formal_memory_records", "formal.cognition_records", "formal.relationship_records", "notebook.active_note_fields")
                        .all { rows.has(it) && (rows.opt(it) is Int || rows.opt(it) is Long) && rows.optLong(it) >= 0L }
                } == true
            projectCognitionReceipt(selection, receipt, if (validated) "validated" else "error",
                if (validated) text(R.string.ui_cognition_backup_preview_ready)
                else cognitionFailureMessage(receipt, R.string.ui_cognition_backup_read_failed), !validated)
            if (!validated) {
                discardCognitionCandidate(receipt.optString("candidate_ref"))
                finishIdentityDocumentOperation()
            }
            publish()
            schedulePoll()
        }, failure = { message ->
            if (!cognitionOperationMatches(selection)) return@enqueue
            if (cognitionSelectionCurrent(selection)) {
                val receipt = JSONObject().put("code", identityFailureCode(message))
                projectCognitionReceipt(selection, receipt, "error", cognitionFailureMessage(receipt, R.string.ui_cognition_backup_read_failed), true)
                finishIdentityDocumentOperation()
            }
            publish()
            schedulePoll()
        })
    }

    private fun discardCognitionCandidate(reference: String) {
        if (reference.isBlank()) return
        enqueue(lane = MobileBridgeLane.RESPONSE_ATTACHMENT_EXPORT, scopeFenced = false, secrets = emptyList(), task = {
            call("xingshi_backup_cancel", reference, keepFailureReceipt = true)
        }, success = { receipt ->
            if (!receipt.optBoolean("ok") || identityFailureCode(receipt.optString("cleanup_warning")) != null)
                android.widget.Toast.makeText(context, R.string.ui_cognition_backup_cancel_failed, android.widget.Toast.LENGTH_LONG).show()
        }, failure = { android.widget.Toast.makeText(context, R.string.ui_cognition_backup_cancel_failed, android.widget.Toast.LENGTH_LONG).show() })
    }

    fun cancelCognitionPreview() {
        val selection = currentCognitionBackup()
        if (selection.optString("ui_stage") != "validated" || !cognitionSelectionCurrent(selection) ||
            !formalIdentityAvailable() || closing) return
        val reference = selection.optString("candidate_ref")
        if (reference.isBlank()) return
        cognitionBackupState.put("ui_stage", "cancelling").put("ui_message", text(R.string.ui_cognition_backup_cancelling))
        publish()
        enqueue(lane = MobileBridgeLane.RESPONSE_ATTACHMENT_EXPORT, scopeFenced = false, secrets = emptyList(), task = { call("xingshi_backup_cancel", reference, keepFailureReceipt = true) },
            success = { receipt ->
                if (!cognitionOperationMatches(selection)) return@enqueue
                if (cognitionSelectionCurrent(selection)) {
                    val cancelled = receipt.optBoolean("ok") && cognitionCopyReceiptValid(receipt) && receipt.optString("state") == "cancelled" && !receipt.optBoolean("candidate_retained")
                    projectCognitionReceipt(selection, receipt, if (cancelled) "cancelled" else "error",
                        text(if (cancelled) R.string.ui_cognition_backup_cancelled else R.string.ui_cognition_backup_cancel_failed), !cancelled)
                    finishIdentityDocumentOperation()
                }
                publish(); schedulePoll()
            }, failure = {
                if (!cognitionOperationMatches(selection)) return@enqueue
                if (cognitionSelectionCurrent(selection)) {
                    projectCognitionReceipt(selection, JSONObject(), "error", text(R.string.ui_cognition_backup_cancel_failed), true)
                    finishIdentityDocumentOperation()
                }
                publish(); schedulePoll()
            })
    }

    fun replaceCognition(selection: JSONObject, password: String, reason: String) {
        if (cognitionBackupState.optString("ui_stage") != "validated" ||
            selection.optString("candidate_ref") != cognitionBackupState.optString("candidate_ref") ||
            !beginCognitionOperation(selection, "replacing", R.string.ui_cognition_backup_replacing)) return
        val session = selection.getString("ui_session")
        enqueue(scopeFenced = false, secrets = listOf(password), task = {
            check(deviceReadSession == session) { "mobile.xingshi_backup.identity_changed" }
            call("prepare_local", File(context.filesDir, "beichen").absolutePath)
            check(deviceReadSession == session) { "mobile.xingshi_backup.identity_changed" }
            readCognitionRestartState(call("xingshi_backup_replace", selection.getString("candidate_ref"), password, reason, true,
                keepFailureReceipt = true))
        }, success = { receipt ->
            if (!cognitionOperationMatches(selection)) { refreshIdentity(); return@enqueue }
            busy = false
            if (!cognitionSelectionCurrent(selection)) { finishIdentityDocumentOperation(); refreshIdentity(); return@enqueue }
            projectCognitionStoppedRuntime(receipt)
            val completed = receipt.optBoolean("ok") && receipt.optString("state") == "reconciled" &&
                receipt.optBoolean("namespace_installed") && receipt.optBoolean("restart_required") &&
                receipt.has("old_tasks_started") && !receipt.optBoolean("old_tasks_started") &&
                receipt.optLong("activation_generation") > 0L && receipt.has("candidate_retained") && !receipt.optBoolean("candidate_retained")
            val uncertain = receipt.optBoolean("live_changed") || receipt.optBoolean("cleanup_unknown") || receipt.optBoolean("restart_required")
            finishIdentityDocumentOperation()
            val native = receipt.optJSONObject("identity_snapshot")
            if (native != null) acceptIdentityState(native, announce = false)
            else if (completed || uncertain) {
                // Keep the last verified native authentication while fencing a confirmed closed business session.
                acceptIdentityState(JSONObject(identityState.toString()).put("formal_ready", false)
                    .put("formal_restart_required", true).put("formal_restore_completed", completed)
                    .put("formal_error_code", "mobile.xingshi_restore.restart_required"), announce = false)
            }
            projectCognitionReceipt(selection, receipt, if (completed) "reconciled" else "error",
                if (completed) text(R.string.ui_cognition_backup_restored) + "\n" + text(R.string.ui_cognition_backup_restore_restart)
                else if (uncertain) text(R.string.ui_cognition_backup_restore_unknown)
                else cognitionFailureMessage(receipt, R.string.ui_cognition_backup_replace_failed), !completed, projectRuntime = true)
            publish()
            if (!completed && !uncertain) schedulePoll()
        }, failure = { message ->
            if (!cognitionOperationMatches(selection)) return@enqueue
            busy = false
            if (cognitionSelectionCurrent(selection)) {
                val receipt = JSONObject().put("code", identityFailureCode(message))
                projectCognitionReceipt(selection, receipt, "error", text(R.string.ui_cognition_backup_restore_unknown), true,
                    projectRuntime = true)
                finishIdentityDocumentOperation()
                rereadCognitionRuntimeAfterFailure(selection)
            }
            publish()
        })
    }

    private fun initializeIdentity() {
        identityMutation(emptyList(), { call("identity_status") }, preserveAutomaticRecovery =
            automaticBootstrapScope?.takeIf { MobileTaskExecutionService.isRecovering(it) })
    }

    private fun refreshIdentity(retryDeviceLocked: Boolean = false, after: ((Boolean) -> Unit)? = null) {
        if (identityBusy || identityCheckPending) { after?.invoke(false); return }
        identityCheckPending = true
        publish()
        enqueue(lane = MobileBridgeLane.IDENTITY, scopeFenced = false, task = {
            val snapshot = call("identity_status")
            val remembered = snapshot.optJSONObject("remembered_login")
            if (retryDeviceLocked && !snapshot.optBoolean("authenticated") &&
                remembered?.optString("state") == "temporarily_unavailable" &&
                remembered.optString("reason_code") == "identity.resume.device_locked") {
                call("identity_initialize", File(context.filesDir, "beichen").absolutePath,
                    MobileIdentitySecretStore(context), TimeZone.getDefault().id,
                    MobileIdentitySecretStore(context, "channels"), conversationTargetPort, deviceReadPort,
                    MobileProcessAdmission, phoneAlarmPort)
            } else snapshot
        }, success = { result ->
            identityCheckPending = false
            val projectionRecovered = identityState.optBoolean("native_identity_unknown")
            acceptIdentityState(result, announce = false)
            if (projectionRecovered) refreshPlanningVisibility()
            if (projectionRecovered && !(result.optBoolean("authenticated") && !result.optBoolean("formal_ready"))) {
                hasError = false
                status = text(if (result.optBoolean("authenticated")) {
                    if (ready && recoveryRequired) R.string.status_recovering
                    else if (ready) R.string.status_ready else R.string.ui_identity_ready
                } else if (result.optBoolean("backup_confirmation_required")) R.string.ui_identity_backup_pending else R.string.ui_identity_locked)
                publish()
            }
            val valid = result.optBoolean("authenticated") && result.optBoolean("formal_ready")
            finishPlanningSidebarNavigation(valid)
            after?.invoke(valid)
        }, failure = { error ->
            // A failed projection is not proof that the native session is locked.
            identityCheckPending = false
            identityState = JSONObject(identityState.toString()).put("native_identity_unknown", true)
            requestScopeFence.invalidate()
            planningChanges.bind(null)
            planningSidebarSnapshot = null
            refreshPlanningVisibility()
            responseAttachmentPicker.clear()
            userAttachmentSave = null
            status = text(if (error.contains("identity.resume.device_locked"))
                R.string.ui_identity_device_locked else R.string.ui_identity_native_unavailable)
            hasError = true
            publish()
            cancelPlanningSidebarNavigation()
            after?.invoke(false)
        })
    }

    private fun refreshPlanningVisibility() {
        componentSurfaces.values.filter { it.module == "planning" }.forEach { it.visibilityChanged() }
    }

    fun currentAvailabilityDiagnostics(): JSONObject = JSONObject(availabilityDiagnostics?.toString() ?: "{}")
        .put("ui", JSONObject().put("native_identity_unknown", identityState.optBoolean("native_identity_unknown"))
            .put("identity_busy", identityBusy).put("identity_check_pending", identityCheckPending)
            .put("generation", identityState.optLong("generation")).put("foreground", foreground).put("closing", closing))

    fun refreshAvailabilityDiagnostics() {
        if (availabilityDiagnosticsPending) return
        availabilityDiagnosticsPending = true
        val generation = identityState.optLong("generation")
        val scope = identityState.optString("auth_session_id")
        fun stillCurrent() = generation == identityState.optLong("generation") && scope == identityState.optString("auth_session_id")
        enqueue(lane = MobileBridgeLane.LOCAL_METADATA, scopeFenced = false, task = { call("status", true) }, success = { result ->
            availabilityDiagnosticsPending = false
            if (stillCurrent()) { availabilityDiagnostics = result; publish() }
        }, failure = {
            availabilityDiagnosticsPending = false
            if (stillCurrent()) { availabilityDiagnostics = JSONObject().put("available", false); publish() }
        })
    }

    private fun scheduleIdentityExpiry() {
        main.removeCallbacks(identityExpiryTask)
        val remembered = identityState.optJSONObject("remembered_login") ?: return
        if (!identityState.optBoolean("authenticated") || !remembered.optBoolean("enabled")) return
        val remaining = remembered.optLong("expires_at_elapsed_ms") - android.os.SystemClock.elapsedRealtime()
        if (remaining > 0) main.postDelayed(identityExpiryTask, remaining)
        else if (identityState.optString("auth_method") == "protected_resume") main.post(identityExpiryTask)
    }

    fun createIdentity(account: String, name: String, password: String, device: String) {
        identityMutation(listOf(password), { call("identity_create", account, name, password, device) },
            resetAutomaticDisconnect = true, registrationAccount = account)
    }

    fun unlockIdentity(account: String, password: String, rememberDays: Int = 0) {
        identityMutation(listOf(password), { call("identity_unlock", account, password, rememberDays) }, resetAutomaticDisconnect = true)
    }

    fun lockIdentity() {
        completionNotifications.clearOwnedNotifications()
        identityMutation(emptyList(), { call("identity_lock") }, allowStopActive = true)
    }

    fun importIdentity(uri: Uri, account: String, password: String, device: String) {
        identityMutation(listOf(password), {
            val bytes = context.contentResolver.openInputStream(uri)?.use { it.readNBytes(1_048_577) }
                ?: throw IllegalStateException(text(R.string.ui_identity_file_failed))
            try {
                require(bytes.isNotEmpty() && bytes.size <= 1_048_576) { text(R.string.ui_identity_file_failed) }
                call("identity_import", android.util.Base64.encodeToString(bytes, android.util.Base64.NO_WRAP), account, password, device)
            } finally { bytes.fill(0) }
        }, resetAutomaticDisconnect = true, registrationAccount = account)
    }

    fun backupIdentity(uri: Uri, expected: JSONObject) {
        // Returning from SAF must enqueue the copy, not silently lose it to a foreground identity refresh.
        // Exporting an existing credential does not invalidate the authenticated runtime.
        if (identityBusy || closing) { identityDocumentFailure(); return }
        identityBusy = true
        hasError = false
        status = text(R.string.ui_identity_wait)
        publish()
        enqueue(lane = MobileBridgeLane.IDENTITY, scopeFenced = false, secrets = emptyList(), task = {
            val current = call("identity_status")
            require(current.optLong("generation") == expected.optLong("generation") && current.optString("formal_person_id") == expected.optString("formal_person_id")) {
                text(R.string.ui_identity_scope_changed)
            }
            val packageFile = File(current.getString("package_path")).canonicalFile
            val identities = File(context.filesDir, "beichen/identity/Identities").canonicalFile
            require(packageFile.path.startsWith(identities.path + File.separator) && packageFile.name == "formal.yid" && packageFile.length() in 1L..1_048_576L) {
                text(R.string.ui_identity_file_failed)
            }
            val bytes = packageFile.readBytes()
            try {
                val output = context.contentResolver.openOutputStream(uri, "wt") ?: throw IllegalStateException(text(R.string.ui_identity_file_failed))
                output.use { it.write(bytes); it.flush() }
                val copied = context.contentResolver.openInputStream(uri)?.use { it.readNBytes(1_048_577) }
                    ?: throw IllegalStateException(text(R.string.ui_identity_file_failed))
                try { require(copied.contentEquals(bytes)) { text(R.string.ui_identity_file_failed) } } finally { copied.fill(0) }
                val afterCopy = call("identity_status")
                require(afterCopy.optLong("generation") == expected.optLong("generation") && afterCopy.optString("formal_person_id") == expected.optString("formal_person_id")) {
                    text(R.string.ui_identity_scope_changed)
                }
                if (afterCopy.optBoolean("backup_confirmation_required")) call("identity_confirm_backup", current.getString("formal_person_id")) else afterCopy
            } finally { bytes.fill(0) }
        }, success = { result ->
            identityBusy = false
            acceptIdentityState(result)
        }, failure = { message ->
            identityBusy = false
            hasError = true
            status = identityFailureMessage(message)
            publish()
        })
    }

    private fun identityMutation(secrets: List<String>, task: () -> JSONObject, allowStopActive: Boolean = false,
        resetAutomaticDisconnect: Boolean = false, preserveAutomaticRecovery: String? = null, registrationAccount: String? = null) {
        if (identityBusy || identityCheckPending || closing || (!allowStopActive && (busy || inspirationBusy || inspirationPending() || workbenchFeedbackPending || activeRunId != null ||
            componentBusy || componentTasksPending || formalRuntimeHold.pending || componentDocument != null))) return
        val previousLocal = identityState.optJSONArray("local_identities") ?: JSONArray()
        val newlyRegistering = registrationAccount?.trim()?.takeIf { account ->
            (0 until previousLocal.length()).none { previousLocal.optJSONObject(it)?.optString("account_name") == account }
        }
        val abandonedCognition = cognitionBackupState.optString("candidate_ref").takeIf {
            cognitionBackupState.optString("ui_stage") == "validated" && it.isNotBlank()
        }
        if (cognitionBackupState.has("ui_operation")) {
            if (cognitionBackupState.optString("ui_stage") in setOf("replacing", "checking")) busy = false
            cognitionBackupState = JSONObject()
            finishIdentityDocumentOperation()
        }
        if (resetAutomaticDisconnect) {
            automaticUserDisconnected = false
            automaticRecoveryNotifications.clear()
        }
        val recoverySignal = MobileTaskExecutionService.recoverySignal(preserveAutomaticRecovery)
        identityBusy = true
        if (identityState.optBoolean("authenticated")) pendingUserShare = null
        requestScopeFence.invalidate()
        responseAttachmentPicker.clear()
        userAttachmentSave = null
        responseAttachmentExporting = null
        executionActivityScope = null
        workbenchMaintenancePending = null
        workbenchCompletionDrain.clear()
        workbenchObservationPending = false
        main.removeCallbacks(workbenchMaintenanceTask)
        invalidateVoiceWake()
        wakeAutoPlay = false
        deviceReadSession = ""
        automaticTaskScope = null
        automaticAlarmPending = null
        automaticRearmPending = false
        automaticAlarmDispatching = false
        observedBeichenActivity = false
        automaticObservationPending = false
        automaticRequestAttempt = null
        automaticTaskPort.bindCurrentScope(preserveAutomaticRecovery)
        deviceReadPort.invalidate()
        phoneAlarmPort.invalidate()
        cancelMicrophone()
        speechPort.invalidate()
        speechPort.bindRoot(null)
        hasError = false
        status = text(R.string.ui_identity_wait)
        publish()
        enqueue(lane = MobileBridgeLane.IDENTITY, scopeFenced = false,
            secrets = secrets + listOf(config?.apiKey.orEmpty()), task = {
                // Private preview cleanup cannot prevent the owner's original logout.
                val cleanup = abandonedCognition?.let { reference ->
                    runCatching { call("xingshi_backup_cancel", reference, keepFailureReceipt = true) }.getOrNull()
                }
                task().also { result ->
                    if (abandonedCognition != null && cleanup?.optBoolean("ok") != true)
                        result.put("cognition_candidate_cleanup_warning", true)
                }
            },
            success = { result ->
                identityBusy = false
                registrationRecoveryAccount = null
                acceptIdentityState(result)
            }, failure = { message ->
                identityBusy = false
                recoverySignal?.let { MobileTaskExecutionService.failCurrentRecovery(it, "mobile.schedule.identity_recovery_failed") }
                hasError = true
                registrationRecoveryAccount = newlyRegistering
                status = identityFailureMessage(message)
                publish()
                refreshIdentity()
            })
    }

    private fun acceptIdentityState(result: JSONObject, announce: Boolean = true) {
                identityInitialized = true
                val oldScope = identityState.optString("auth_session_id")
                val oldGeneration = identityState.optLong("generation")
                val wasAuthenticated = identityState.optBoolean("authenticated")
                if (oldScope != result.optString("auth_session_id") || identityState.optLong("generation") != result.optLong("generation"))
                    availabilityDiagnostics = null
                identityState = result
                requestScopeFence.bind(if (result.optBoolean("authenticated") && result.optBoolean("formal_ready") &&
                    !result.optBoolean("native_identity_unknown") && !identityBusy)
                    MobileBridgeScopeFence.Scope(result.getString("auth_session_id"), result.getLong("generation")) else null)
                val nextDeviceSession = result.optString("auth_session_id").takeIf {
                    result.optBoolean("authenticated") && result.optBoolean("formal_ready") && !identityBusy
                }.orEmpty()
                if (deviceReadSession != nextDeviceSession) {
                    invalidateVoiceWake()
                    wakeAutoPlay = false
                    deviceReadPort.invalidate()
                    phoneAlarmPort.invalidate()
                    speechPort.invalidate()
                }
                deviceReadSession = nextDeviceSession
                val nextExecutionScope = requestScopeFence.capture()?.scope?.let {
                    MobileExecutionDemandProjection.Scope(it.session, it.generation)
                }
                if (executionActivityScope != null && executionActivityScope != nextExecutionScope)
                    clearAutomaticRequest()
                executionActivityScope = nextExecutionScope
                automaticTaskScope = if (nextDeviceSession.isNotBlank() &&
                    result.optString("formal_person_id").isNotBlank() && result.optString("workspace_database_key").isNotBlank())
                    MobileAutomaticTaskAlarm.Scope(result.getString("formal_person_id"), result.getString("workspace_database_key")) else null
                automaticTaskPort.bindCurrentScope()
                speechPort.bindRoot(if (nextDeviceSession.isNotBlank())
                    File(result.getString("identity_directory"), "mobile_runtime") else null)
                deviceReadPort.bindPrivateUploadRoot(if (nextDeviceSession.isNotBlank())
                    File(result.getString("identity_directory"), "mobile_runtime") else null,
                    nextDeviceSession, result.optLong("generation", 0L))
                completionNotifications.synchronizeIdentity()
                planningChanges.bind(currentPlanningScope())
                val changed = wasAuthenticated != result.optBoolean("authenticated") || oldScope != result.optString("auth_session_id") ||
                    oldGeneration != result.optLong("generation")
                if (changed || !result.optBoolean("authenticated") || !result.optBoolean("formal_ready")) {
                    if (!result.optBoolean("formal_ready")) ready = false
                    failExecutionDemand("component.scope_changed")
                    formDrafts.clear()
                    responseAttachmentPicker.clear()
                    userAttachmentSave = null
                    responseAttachmentExporting = null
                    conversationTargetPort.bind(null)
                }
                if (changed) {
                    clearUiWait()
                    foregroundRecoveryTicket = null
                    submittedAttachmentBinding = null
                    xingshiHandoffCleanup = null
                    xingshiHandoffCleanupWarning = false
                    val reference = cognitionBackupState.optString("candidate_ref").takeIf {
                        cognitionBackupState.optString("ui_stage") == "validated" && it.isNotBlank()
                    }
                    cognitionBackupState = JSONObject()
                    finishIdentityDocumentOperation()
                    reference?.let { discardCognitionCandidate(it) }
                    modelBindingMissing = null
                    beichenChannelMutations.clear()
                    busy = false
                    componentSurfaces.values.forEach { it.dispose() }
                    componentSurfaces.clear()
                    planningSidebarSnapshot = null
                    planningSidebarScope = ""
                    planningSidebarRange = ""
                    componentDocument?.reply?.invoke(null, "component.scope_changed")
                    componentDocument = null
                    componentBusy = false
                    componentTasksPending = false
                    formalRuntimeHold.reset()
                    ready = false
                    config = null
                    suspended = false
                    recoveryRequired = false
                    executionNeedsPoll = false
                    observedBeichenActivity = false
                    automaticObservationPending = false
                    pollPaused = false
                    pendingInteraction = null
                    waitingInteractionRunId = null
                    interactionWaitRevision++
                    activeRunId = null
                    activeRunSessionId = null
                    governanceState = null
                    inspirationDraft = ""
                    inspirationRound = null
                    inspirationAdmissionUnknown = false
                    inspirationError = null
                    inspirationPollPaused = false
                    main.removeCallbacks(inspirationPollTask)
                    workbenchState = null
                    workbenchBusy = false
                    workbenchRuntimeState = null
                    workbenchRuntimeUnknown = false
                    workbenchMaintenancePending = null
                    workbenchCompletionDrain.clear()
                    workbenchObservationPending = false
                    workbenchMaintenancePaused = false
                    main.removeCallbacks(workbenchMaintenanceTask)
                    workbenchError = null
                    workbenchFeedbackPending = false
                    workbenchFeedbackPaused = false
                    workbenchFeedbackError = null
                    pendingAcks.clear()
                    ackInFlight.clear()
                    unverifiedAcks.clear()
                    seenResponses.clear()
                    submittedInteractions.clear()
                    displayedInteractions.clear()
                    val scope = if (result.optBoolean("authenticated")) result.getString("identity_directory") else "locked"
                    selectionGeneration++
                    conversationStore = identityPresentationStores.getOrPut(scope) {
                        ConversationStore(IdentityPresentationContext(context, if (scope == "locked") File(context.filesDir, "ui-locked") else File(scope)))
                    }
                    activityCursors.clear(); activityCursors.putAll(conversationStore.activityCursors())
                    activityBacklogRuns.clear()
                    unchangedPolls = 0; lastPollSignature = ""
                    displayProfile = UiDisplayProfile.resolve(conversationStore.displayPercent())
                    selectedProjection = conversationStore.projection(conversationStore.selected().sessionId)
                    conversationPage = 0
                    refreshConversations()
                }
                if (result.optBoolean("authenticated") && result.optBoolean("formal_ready")) {
                    conversationTargetPort.bind(conversationStore)
                }
                if (announce || changed) status = text(if (result.optBoolean("authenticated")) R.string.ui_identity_ready
                    else if (result.optBoolean("backup_confirmation_required")) R.string.ui_identity_backup_pending else R.string.ui_identity_locked)
                if (result.optBoolean("remember_login_warning")) {
                    hasError = true
                    status = text(R.string.ui_remember_warning)
                    android.widget.Toast.makeText(context, status, android.widget.Toast.LENGTH_LONG).show()
                }
                if (result.optBoolean("runtime_cleanup_warning")) {
                    hasError = true
                    status = text(R.string.ui_identity_cleanup_warning)
                    android.widget.Toast.makeText(context, status, android.widget.Toast.LENGTH_LONG).show()
                }
                if (result.optBoolean("authenticated") && !result.optBoolean("formal_ready")) {
                    val restored = result.optBoolean("formal_restore_completed")
                    hasError = !restored
                    status = if (restored) text(R.string.ui_cognition_backup_restored) + "\n" + text(R.string.ui_cognition_backup_restore_restart)
                        else context.getString(R.string.ui_identity_formal_failed,
                            result.optString("formal_error_code").takeIf { it.isNotBlank() && it != "null" }
                                ?: "mobile.identity.formal_not_ready")
                }
                if (result.optBoolean("cognition_candidate_cleanup_warning")) {
                    hasError = true
                    status += "\n" + text(R.string.ui_cognition_backup_cancel_failed)
                }
                scheduleIdentityExpiry()
                val alarm = MobileAutomaticTaskAlarm(context)
                automaticTaskScope?.digest()?.let { alarm.takeRecoveryFailure(it) }?.let {
                    hasError = true
                    status = it
                }
                val pendingScope = automaticBootstrapScope ?: alarm.recoveryScope().takeIf { alarm.needsRearm() }
                if (pendingScope != null) {
                    if (!result.optBoolean("authenticated") || !result.optBoolean("formal_ready")) {
                        alarm.deferUntilLogin(pendingScope)
                        clearAutomaticRequest()
                        reportAutomaticBlock(MobileAutomaticTaskRecoveryNotifications.Reason.LOGIN)
                    } else if (automaticTaskScope?.digest() != pendingScope) {
                        clearAutomaticRequest()
                        automaticRecoveryNotifications.clear()
                    } else if (alarm.needsRearm()) {
                        automaticBootstrapScope = pendingScope
                        automaticRearmPending = true
                    }
                }
                finishDeferredUiOutcome()
                publish()
    }

    fun refreshGovernance() {
        if (!formalIdentityAvailable() || busy || closing) return
        busy = true
        publish()
        enqueueUiWait(onLost = {
            governanceState = null
            hasError = true
            status = text(R.string.status_bridge_error)
        }, task = { call("governance_status") }, success = { result ->
            governanceState = result
            busy = false
            publish()
        }, failure = { message -> busy = false; showFailure(message) })
    }

    fun setCoreEligibility(enabled: Boolean, password: String, reason: String, revision: Long) {
        if (!formalIdentityAvailable() || busy || closing) return
        if (enabled && !MobileAllFilesAccess.isGranted()) {
            hasError = true
            status = text(R.string.ui_core_files_paused)
            publish()
            return
        }
        busy = true
        hasError = false
        publish()
        enqueueUiWait(secrets = listOf(password, config?.apiKey.orEmpty()),
            onLost = { started ->
                hasError = true
                status = text(if (started) R.string.status_governance_unknown else R.string.status_action_not_sent)
                if (started) {
                    governanceState = null
                    refreshGovernance()
                }
            },
            task = {
                check(!enabled || MobileAllFilesAccess.isGranted()) { "mobile.core_files.platform_permission_required" }
                started = true
                call("governance_set_core", enabled, password, reason, revision)
            },
            success = { result -> governanceState = result; busy = false; status = text(if (ready) R.string.status_ready else R.string.ui_identity_ready); publish() },
            failure = { message ->
                busy = false
                if (message.contains("mobile.core_files.platform_permission_required")) {
                    hasError = true
                    status = text(R.string.ui_core_files_paused)
                    publish()
                } else showFailure(message)
            })
    }

    fun refreshWorkbench() {
        if (!formalIdentityAvailable() || workbenchBusy || closing) return
        workbenchBusy = true
        workbenchError = null
        publish()
        enqueue(lane = MobileBridgeLane.WORKBENCH_CONTROL, task = { call("workbench_status") }, success = { result ->
            workbenchState = result
            workbenchBusy = false
            publish()
        }, failure = { message -> workbenchBusy = false; workbenchError = message; publish() })
    }

    private fun acceptWorkbenchFeedback(feedback: JSONObject?) {
        if (feedback == null) return
        workbenchFeedbackPending = feedback.optBoolean("pending")
        val errors = feedback.optJSONArray("errors") ?: JSONArray()
        workbenchFeedbackPaused = feedback.optBoolean("paused") || errors.length() > 0
        workbenchFeedbackError = if (workbenchFeedbackPaused) {
            val codes = (0 until errors.length()).mapNotNull { index ->
                errors.optJSONObject(index)?.optString("code")?.takeIf { it.isNotBlank() }
            }.distinct().take(8)
            text(R.string.ui_workbench_paused) + if (codes.isEmpty()) "" else ": " + codes.joinToString(", ")
        } else null
    }

    fun resumeWorkbenchFeedback() {
        if (!formalIdentityAvailable() || workbenchBusy || closing) return
        workbenchBusy = true
        publish()
        enqueue(lane = MobileBridgeLane.WORKBENCH_EXECUTION, task = { call("workbench_resume") }, success = { result ->
            workbenchBusy = false
            acceptWorkbenchFeedback(result)
            workbenchMaintenancePaused = false
            workbenchCompletionDrain.retry()
            workbenchCompletionDrain.request()
            if (ready && !workbenchFeedbackPaused && !result.optBoolean("busy")) requestRecovery() else publish()
        }, failure = { message ->
            workbenchBusy = false
            workbenchFeedbackPaused = true
            workbenchFeedbackError = message
            publish()
        })
    }

    private fun inspirationPending(): Boolean {
        val round = inspirationRound ?: return false
        return round.optString("status") in setOf("submitting", "running", "cancelling") ||
            (round.optString("status") in setOf("succeeded", "failed", "validation_failed", "stopped") && !round.optBoolean("acknowledged"))
    }

    private fun workbenchLifecyclePending(): Boolean = automaticTaskPort.workbenchActiveRunCount() > 0

    private fun needsWorkbenchMaintenance(): Boolean = formalIdentityAvailable() && !closing &&
        !workbenchMaintenancePaused && (automaticTaskPort.workbenchActiveRunCount() > 0 ||
            (workbenchCompletionDrain.pending && !workbenchCompletionDrain.paused)) &&
        (foreground || MobileTaskExecutionService.isActiveFor(automaticTaskPort))

    private fun scheduleWorkbenchMaintenance() {
        if (!needsWorkbenchMaintenance()) { main.removeCallbacks(workbenchMaintenanceTask); return }
        if (workbenchMaintenancePending == null && !main.hasCallbacks(workbenchMaintenanceTask))
            main.postDelayed(workbenchMaintenanceTask, 1000L)
    }

    private fun maintainWorkbench() {
        if (!needsWorkbenchMaintenance() || workbenchMaintenancePending != null) return
        val request = ++workbenchMaintenanceSequence
        workbenchMaintenancePending = request
        val completion = workbenchCompletionDrain.begin()
        fun finish() {
            if (workbenchMaintenancePending != request) return
            workbenchMaintenancePending = null
            scheduleWorkbenchMaintenance()
        }
        enqueue(lane = MobileBridgeLane.WORKBENCH_MAINTENANCE, onDiscarded = {
            completion?.let { workbenchCompletionDrain.fail(it) }
            finish()
        },
            task = { call("component_invoke", "workbench", "maintenance.run", "{}") },
            success = { result ->
                result.optJSONObject("_host_error")?.optString("code")?.let {
                    workbenchMaintenancePaused = true
                    workbenchError = it
                }
                val replies = result.optJSONArray("feedback") ?: JSONArray()
                val errors = JSONArray()
                var pending = false
                var paused = false
                var delivered = false
                for (index in 0 until replies.length()) {
                    val reply = replies.getJSONObject(index)
                    pending = pending || reply.optBoolean("pending")
                    paused = paused || reply.optBoolean("paused")
                    delivered = delivered || reply.optInt("delivered") > 0
                    val failures = reply.optJSONArray("errors") ?: JSONArray()
                    for (error in 0 until failures.length()) errors.put(failures.getJSONObject(error))
                }
                if (!result.optBoolean("busy") && !result.has("_host_error")) {
                    acceptWorkbenchFeedback(JSONObject().put("pending", pending).put("paused", paused).put("errors", errors))
                    if (ready && delivered) requestRecovery()
                    else if (ready) schedulePoll(0L)
                }
                completion?.let {
                    if (workbenchMaintenancePaused || paused) workbenchCompletionDrain.fail(it)
                    else workbenchCompletionDrain.finish(it, result.optBoolean("busy") || pending)
                }
                if (workbenchCompletionDrain.paused && !workbenchMaintenancePaused && !paused) {
                    workbenchMaintenancePaused = true
                    workbenchFeedbackPaused = true
                    workbenchFeedbackError = text(R.string.ui_workbench_paused)
                }
                finish()
                publish()
            }, failure = { error ->
                workbenchMaintenancePaused = true
                workbenchError = error
                completion?.let { workbenchCompletionDrain.fail(it) }
                finish()
                publish()
            })
    }

    private fun acceptInspiration(result: JSONObject, expectedId: String? = null) {
        val id = result.getString("round_id")
        require(id.isNotBlank() && (expectedId == null || id == expectedId)) { "inspiration.round_scope_mismatch" }
        if (expectedId != null) {
            val previous = inspirationRound?.optString("execution_ref")
            if (!previous.isNullOrBlank() && previous != "null") require(result.optString("execution_ref") == previous) { "inspiration.execution_scope_mismatch" }
        }
        if (result.optString("status") == "succeeded") {
            val rows = result.getJSONObject("result").getJSONArray("rows")
            require(rows.length() > 0) { "inspiration.result_missing" }
            for (index in 0 until rows.length()) {
                val values = rows.getJSONObject(index).getJSONObject("values")
                for (field in listOf("character_name", "core_desire", "inner_conflict")) {
                    require(values.get(field) is String && values.getString(field).isNotBlank()) { "inspiration.result_missing" }
                }
            }
        }
        inspirationRound = JSONObject(result.toString())
        inspirationError = null
    }

    fun startInspiration() {
        if (!formalIdentityAvailable() || inspirationBusy || inspirationPending() ||
            inspirationAdmissionUnknown || closing) return
        withWorkbenchAdmission(onReady = { startInspirationAdmitted() },
            onFailure = { code ->
                inspirationError = WorkbenchModelOptions.errorResource(code)?.let(::text) ?: code
                publish()
            })
    }

    private fun startInspirationAdmitted() {
        if (!formalIdentityAvailable() || inspirationBusy || inspirationPending() || inspirationAdmissionUnknown || closing) return
        val prompt = inspirationDraft.trim()
        if (prompt.isBlank()) { inspirationError = text(R.string.ui_identity_fields_required); publish(); return }
        inspirationBusy = true
        inspirationRound = null
        inspirationError = null
        inspirationPollPaused = false
        publish()
        enqueue(lane = MobileBridgeLane.WORKBENCH_EXECUTION, task = { call("inspiration_start", prompt) }, success = { result ->
            inspirationBusy = false
            try { acceptInspiration(result) }
            catch (error: Exception) {
                inspirationAdmissionUnknown = true
                inspirationError = scrub(error.message ?: error.javaClass.simpleName)
                inspirationPollPaused = true
            }
            publish()
        }, failure = { message ->
            inspirationBusy = false
            inspirationAdmissionUnknown = true
            inspirationError = text(R.string.ui_inspiration_admission_unknown) + ": " + message
            inspirationPollPaused = true
            publish()
        })
    }

    fun refreshInspiration(automatic: Boolean = false) {
        val id = inspirationRound?.optString("round_id")?.takeIf { it.isNotBlank() } ?: return
        if (!formalIdentityAvailable() || inspirationBusy || closing) return
        if (!automatic) inspirationPollPaused = false
        inspirationBusy = true
        publish()
        enqueue(lane = MobileBridgeLane.WORKBENCH_EXECUTION, task = { call("inspiration_get", id) }, success = { result ->
            inspirationBusy = false
            try { acceptInspiration(result, id) }
            catch (error: Exception) {
                inspirationError = scrub(error.message ?: error.javaClass.simpleName)
                inspirationPollPaused = true
            }
            publish()
        }, failure = { message ->
            inspirationBusy = false
            inspirationError = message
            inspirationPollPaused = true
            publish()
        })
    }

    fun cancelInspiration() {
        val round = inspirationRound ?: return
        if (!formalIdentityAvailable() || inspirationBusy || closing || round.optString("status") != "running") return
        val id = round.getString("round_id")
        inspirationBusy = true
        inspirationError = null
        publish()
        enqueue(lane = MobileBridgeLane.WORKBENCH_EXECUTION, task = { call("inspiration_cancel", id) }, success = { result ->
            inspirationBusy = false
            try { acceptInspiration(result, id); inspirationPollPaused = false }
            catch (error: Exception) {
                inspirationError = scrub(error.message ?: error.javaClass.simpleName)
                inspirationPollPaused = true
            }
            publish()
        }, failure = { message ->
            inspirationBusy = false
            inspirationError = message
            inspirationPollPaused = true
            publish()
        })
    }

    private fun needsInspirationPoll(): Boolean = foreground && observer != null && formalIdentityAvailable() &&
        !inspirationBusy && !closing && !inspirationPollPaused && inspirationPending()

    private fun scheduleInspirationPoll() {
        main.removeCallbacks(inspirationPollTask)
        if (needsInspirationPoll()) main.postDelayed(inspirationPollTask, 750L)
    }

    fun setDisplayProfile(percent: Int): Boolean = mutatePresentation {
        require(percent in UiDisplayProfile.supported)
        conversationStore.setDisplayPercent(percent)
        displayProfile = UiDisplayProfile.resolve(percent)
    }

    fun saveViewport(draft: String, scrollY: Int, followBottom: Boolean) {
        if (!identityState.optBoolean("authenticated")) return
        val id = selectedProjection.metadata.sessionId
        if (selectedProjection.draft == draft && selectedProjection.scrollY == scrollY &&
            selectedProjection.followBottom == followBottom) return
        try {
            conversationStore.saveViewport(id, draft, scrollY, followBottom)
            selectedProjection = selectedProjection.copy(draft = draft, scrollY = scrollY, followBottom = followBottom)
        } catch (_: Exception) {
            presentationFailure()
        }
    }

    fun newConversation(): Boolean = mutatePresentation {
        selectionGeneration++
        historyWindow = 200
        selectedProjection = conversationStore.projection(conversationStore.create(text(R.string.ui_new_conversation)).sessionId)
        conversationPage = 0
        refreshConversations()
    }

    @Volatile private var selectionGeneration = 0L

    fun selectConversation(sessionId: String): Boolean {
        if (closing || identityBusy || !identityState.optBoolean("authenticated")) return false
        val store = conversationStore
        val scope = identityState.optString("auth_session_id")
        val generation = ++selectionGeneration
        val result = AtomicReference<ConversationProjection>()
        fun current() = generation == selectionGeneration && store === conversationStore &&
            !identityBusy && identityState.optBoolean("authenticated") && identityState.optString("auth_session_id") == scope
        enqueue(lane = MobileBridgeLane.LOCAL_METADATA, task = {
            synchronized(store) {
                check(generation == selectionGeneration)
                val projection = store.projection(sessionId)
                require(!projection.metadata.hidden)
                store.select(sessionId)
                result.set(projection)
            }
            JSONObject()
        }, success = {
            if (current()) {
                historyWindow = 200
                selectedProjection = result.get()
                conversationRevision++
                publish()
            }
        }, failure = { if (current()) presentationFailure() })
        return true
    }

    fun renameConversation(sessionId: String, label: String): Boolean = mutatePresentation {
        conversationStore.rename(sessionId, label)
        if (sessionId == selectedProjection.metadata.sessionId) selectedProjection = selectedProjection.copy(
            metadata = requireNotNull(conversationStore.find(sessionId)))
        refreshConversations()
    }

    fun hideConversation(sessionId: String): Boolean = mutatePresentation {
        selectionGeneration++
        historyWindow = 200
        val selected = conversationStore.hide(sessionId, text(R.string.ui_new_conversation))
        if (selected.sessionId != selectedProjection.metadata.sessionId) conversationPage = 0
        selectedProjection = conversationStore.projection(selected.sessionId)
        completionNotifications.cancelConversation(sessionId)
        refreshConversations()
    }

    fun openActiveConversation(): Boolean {
        val id = activeRunSessionId ?: return false
        return selectConversation(id)
    }

    fun loadMoreConversations(): Boolean = mutatePresentation {
        if (moreConversations) conversationPage = Math.addExact(conversationPage, 1L)
        refreshConversations()
    }

    fun loadPreviousConversations(): Boolean = mutatePresentation {
        if (conversationPage > 0) conversationPage -= 1
        refreshConversations()
    }

    fun searchConversations(query: String, offset: Long, reply: (ConversationSearchPage?) -> Unit) {
        if (!identityState.optBoolean("authenticated") || query.isBlank() ||
            query.length > ConversationStore.MAX_SEARCH_CHARS || offset < 0) { reply(null); return }
        val store = conversationStore
        val scope = identityState.optString("auth_session_id")
        val result = AtomicReference<ConversationSearchPage?>()
        enqueue(task = {
            val identity = call("identity_status")
            check(identity.optBoolean("authenticated") && identity.optString("auth_session_id") == scope)
            result.set(store.searchVisible(query, CONVERSATION_PAGE_SIZE, offset))
            JSONObject()
        }, success = {
            reply(if (identityState.optBoolean("authenticated") && identityState.optString("auth_session_id") == scope &&
                conversationStore === store) result.get() else null)
        }, failure = { reply(null) })
    }

    private fun refreshConversations() {
        conversationPages = (conversationStore.visibleCount() - 1).coerceAtLeast(0) / CONVERSATION_PAGE_SIZE + 1
        conversationPage = conversationPage.coerceAtMost(conversationPages - 1)
        conversations = conversationStore.visible(CONVERSATION_PAGE_SIZE,
            Math.multiplyExact(conversationPage, CONVERSATION_PAGE_SIZE.toLong()))
        moreConversations = conversationPage + 1 < conversationPages
        conversationRevision += 1
    }

    fun currentWorkModeOverride(): String? = selectedProjection.workModeOverride

    fun selectWorkMode(modeId: String?): Boolean = mutatePresentation {
        conversationStore.setWorkModeOverride(selectedProjection.metadata.sessionId, modeId)
        selectedProjection = selectedProjection.copy(workModeOverride = modeId)
    }

    private fun mutatePresentation(action: () -> Unit): Boolean = try {
        require(identityState.optBoolean("authenticated"))
        action()
        publish()
        true
    } catch (_: Exception) {
        presentationFailure()
        false
    }

    private fun presentationFailure() {
        status = text(R.string.ui_conversation_storage_error)
        hasError = true
        observer?.invoke(snapshot())
    }

    fun configure(value: ModelConfig) {
        if (!formalIdentityAvailable()) return
        if (runtimeChangeBlocked()) return
        automaticUserDisconnected = false
        clearAutomaticRequest()
        automaticRecoveryNotifications.clear()
        openSession(value)
    }

    private fun openSession(value: ModelConfig, automatic: MobileAutomaticTaskAlarm.ConnectionAttempt? = null) {
        val oldSecret = config?.apiKey.orEmpty()
        val capturedScope = identityState.optString("auth_session_id")
        val capturedGeneration = identityState.optLong("generation")
        config = value
        busy = true
        suspended = false
        pollPaused = false
        status = text(R.string.status_connecting)
        hasError = false
        main.removeCallbacks(pollTask)
        publish()
        enqueue(
            secrets = listOf(oldSecret, value.apiKey),
            onDiscarded = {
                if (!closing && capturedScope == identityState.optString("auth_session_id") &&
                    capturedGeneration == identityState.optLong("generation")) {
                    // The native open may or may not have run. Release only this UI wait;
                    // an invalidated receipt cannot reopen a runtime or replay an alarm.
                    ready = false
                    busy = false
                    recoveryRequired = false
                    if (automatic != null && automaticRequestAttempt === automatic)
                        clearAutomaticRequest()
                    if (status == text(R.string.status_connecting)) {
                        status = text(R.string.status_bridge_error)
                        hasError = true
                    }
                    failExecutionDemand("component.scope_changed")
                    publish()
                }
            },
            task = {
                if (automatic != null) {
                    check(currentAutomaticAttempt(automatic) && automatic.enterOnce()) { "mobile.schedule.admission_changed" }
                    val identity = call("identity_status")
                    check(identity.optBoolean("authenticated") && identity.optBoolean("formal_ready") &&
                        identity.optString("auth_session_id") == automatic.authSession &&
                        identity.optLong("generation") == automatic.generation && currentAutomaticAttempt(automatic)) {
                        "mobile.schedule.admission_changed"
                    }
                } else {
                    val identity = call("identity_status")
                    check(identity.optBoolean("authenticated") && identity.optBoolean("formal_ready") &&
                        identity.optString("auth_session_id") == capturedScope &&
                        identity.optLong("generation") == capturedGeneration) { "component.scope_changed" }
                }
                // A local-only prepared owner is real, but is not an execution runtime.
                call("close", true)
                val dataDirectory = java.io.File(context.filesDir, "beichen").absolutePath
                call("open", dataDirectory, value.toJson())
            },
            success = {
                if (automatic != null && !currentAutomaticAttempt(automatic)) {
                    finishStaleAutomaticConnection(automatic, true)
                    return@enqueue
                }
                if (automatic == null && (identityBusy || !identityState.optBoolean("authenticated") ||
                    capturedScope != identityState.optString("auth_session_id") ||
                    capturedGeneration != identityState.optLong("generation"))) {
                    ready = false
                    busy = false
                    failExecutionDemand("component.scope_changed")
                    publish()
                    return@enqueue
                }
                ready = true
                busy = false
                requestModule("speech", "status", JSONObject()) { _, _ -> }
                requestRecovery()
            },
            failure = {
                if (automatic != null && !currentAutomaticAttempt(automatic)) {
                    finishStaleAutomaticConnection(automatic, false)
                    return@enqueue
                }
                ready = false
                busy = false
                recoveryRequired = false
                val demandHandled = automatic == null && failExecutionDemand(it)
                if (automatic == null) {
                    if (!demandHandled) showFailure(it)
                } else {
                    config = null
                    clearAutomaticRequest()
                    reportAutomaticBlock(if (it.contains("mobile.channels."))
                        MobileAutomaticTaskRecoveryNotifications.Reason.CHANNEL else MobileAutomaticTaskRecoveryNotifications.Reason.FAILED)
                }
            },
        )
    }

    private fun dispatchAutomaticAlarm() {
        if ((automaticAlarmPending == null && !automaticRearmPending) || automaticAlarmDispatching || !formalIdentityAvailable() ||
            identityCheckPending || busy || closing || channelMutationPending || automaticTaskScope == null) return
        val source = automaticTaskScope?.digest() ?: return
        if (automaticBootstrapScope != source) { clearAutomaticRequest(); return }
        if (automaticUserDisconnected) {
            clearAutomaticRequest()
            reportAutomaticBlock(MobileAutomaticTaskRecoveryNotifications.Reason.DISCONNECTED)
            return
        }
        if (!ready && (activeRunId != null || formalRuntimeHold.pending || identityDocumentPending)) return
        val attempt = automaticRequestAttempt ?: MobileAutomaticTaskAlarm.ConnectionAttempt(source, deviceReadSession,
            identityState.optLong("generation")).also { automaticRequestAttempt = it }
        if (!currentAutomaticAttempt(attempt)) { clearAutomaticRequest(); return }
        if (!ready) {
            // The original catalog restores only explicitly saved credentials,
            // and rejects missing bindings/authorization rather than falling back.
            openSession(config ?: ModelConfig("", "", "", false, useCatalog = true), attempt)
            return
        }
        if (recoveryRequired) return
        val signal = automaticAlarmPending
        // Claim only the selected event. Its completion does not own later wakeups.
        if (signal != null) automaticAlarmPending = null else automaticRearmPending = false
        automaticAlarmDispatching = true
        enqueue(onDiscarded = {
            if (automaticRequestAttempt === attempt) {
                // The one-use signal's outcome is unknown; observe original work, never submit it again.
                finishAutomaticDispatch(attempt, signal, accepted = false)
                if (signal != null) requestAutomaticObservation()
                dispatchAutomaticAlarm()
            }
        }, task = {
            check(currentAutomaticAttempt(attempt)) { "mobile.schedule.admission_changed" }
            if (signal != null) call("automatic_tasks_signal", signal.nonce) else call("automatic_tasks_rearm")
        }, success = { receipt ->
            if (!currentAutomaticAttempt(attempt)) return@enqueue
            check(signal == null || receipt.optBoolean("accepted")) { "mobile.schedule.admission_required" }
            finishAutomaticDispatch(attempt, signal, accepted = true)
            automaticRecoveryNotifications.clear()
            if (signal != null) requestAutomaticObservation()
            dispatchAutomaticAlarm()
        }, failure = {
            if (!currentAutomaticAttempt(attempt)) return@enqueue
            finishAutomaticDispatch(attempt, signal, accepted = false)
            if (signal != null) requestAutomaticObservation()
            reportAutomaticBlock(MobileAutomaticTaskRecoveryNotifications.Reason.FAILED)
        })
    }

    private fun currentAutomaticAttempt(value: MobileAutomaticTaskAlarm.ConnectionAttempt) = value.isCurrent(
        automaticRequestAttempt, automaticTaskScope?.digest(), deviceReadSession, identityState.optLong("generation"), automaticUserDisconnected)

    private fun finishStaleAutomaticConnection(attempt: MobileAutomaticTaskAlarm.ConnectionAttempt, connected: Boolean) {
        if (automaticRequestAttempt == null && deviceReadSession == attempt.authSession &&
            identityState.optLong("generation") == attempt.generation && !closing) {
            ready = connected
            busy = false
            recoveryRequired = false
            // A late connection result is not permission to resend the expired alarm signal.
            publish()
        }
    }

    private fun finishAutomaticDispatch(attempt: MobileAutomaticTaskAlarm.ConnectionAttempt,
        signal: MobileAutomaticTaskAlarm.Signal?, accepted: Boolean) {
        automaticRequestAttempt = null
        automaticAlarmDispatching = false
        if (automaticAlarmPending == null && !automaticRearmPending) automaticBootstrapScope = null
        if (signal == null) return
        automaticTaskPort.discardAlarmSignal(signal)
        if (MobileTaskExecutionService.recoverySignal(attempt.scopeDigest) == signal)
            automaticTaskPort.finishRecovery(attempt.scopeDigest, signal.takeIf { accepted })
    }

    private fun clearAutomaticRequest() {
        val source = automaticBootstrapScope
        automaticBootstrapScope = null
        automaticRequestAttempt = null
        automaticAlarmPending = null
        automaticRearmPending = false
        automaticAlarmDispatching = false
        automaticTaskPort.clearAlarmSignal()
        source?.let { automaticTaskPort.finishRecovery(it, null) }
    }

    private fun scheduledAlarmRecoveryFailed(signal: MobileAutomaticTaskAlarm.Signal, code: String) {
        if (automaticBootstrapScope != signal.scopeDigest || !MobileAutomaticTaskAlarm.recoveryFailureCurrent(context, signal)) return
        automaticTaskPort.discardAlarmSignal(signal)
        if (automaticAlarmPending == signal) automaticAlarmPending = null
        if (!automaticAlarmDispatching && automaticAlarmPending == null && !automaticRearmPending) {
            automaticBootstrapScope = null
            automaticRequestAttempt = null
        }
        showFailure(code)
    }

    private fun reportAutomaticBlock(reason: MobileAutomaticTaskRecoveryNotifications.Reason) {
        status = text(reason.message)
        hasError = true
        automaticRecoveryNotifications.show(reason)
        publish()
    }

    fun startMicrophone(fromQuick: Boolean = false) {
        if (!formalIdentityAvailable() || recoveryRequired || busy || microphoneBusy || voiceWakeInputBusy ||
            userAttachmentBusy || executionDemand != null || channelMutationPending || !chatPresentationVisible() ||
            closing || interactionProjectionPending) return
        val target = selectedProjection.metadata.sessionId
        if (!manualConversationInputAllowed(activeRunId, activeRunSessionId, target, pendingInteraction?.kind)) return
        quickMicrophoneRequested = fromQuick
        val ticket = requestScopeFence.capture()
        val activity = componentActivity
        microphoneGeneration++
        val generation = microphoneGeneration
        val captured = ManualMicrophoneInputTarget(target, deviceReadSession, activeRunId,
            pendingInteraction?.takeIf { activeRunId != null && it.runId == activeRunId && it.kind == "input" }?.interactionId)
        manualMicrophoneTarget = captured
        microphoneScopeTicket = ticket
        microphonePressed = true
        microphoneBusy = true
        val captureCurrent = {
            microphonePressed && generation == microphoneGeneration && chatPresentationVisible() && formalIdentityAvailable() &&
                !closing && requestScopeFence.accepts(ticket) && manualMicrophoneCurrent(captured)
        }
        enqueue(lane = MobileBridgeLane.SPEECH_INPUT, task = {
            check(captureCurrent()) { "mobile.speech.microphone_cancelled" }
            call("prepare_speech", File(context.filesDir, "beichen").absolutePath)
        }, success = {
            if (!captureCurrent()) {
                if (generation == microphoneGeneration) cancelMicrophone()
                return@enqueue
            }
            if (!voiceWake.pauseForForegroundMicrophone {
                if (!captureCurrent()) {
                    if (generation == microphoneGeneration) cancelMicrophone()
                    return@pauseForForegroundMicrophone
                }
                val result = JSONObject(speechPort.startMicrophoneCaptureJson())
                if (!result.optBoolean("ok")) {
                    microphonePressed = false; microphoneBusy = false
                    voiceWake.resumeAfterForegroundMicrophone()
                    showMicrophoneFailure(result.optString("error_code"), captured, generation, ticket, activity)
                    return@pauseForForegroundMicrophone
                }
                microphoneTarget = captured
                microphoneStartedAt = SystemClock.elapsedRealtime()
                status = text(R.string.ui_speech_recording)
                publish()
            }) {
                microphonePressed = false
                microphoneBusy = false
                showFailure("mobile.speech.microphone_unavailable")
            }
            publish()
        }, failure = { error ->
            if (generation == microphoneGeneration) {
                microphonePressed = false
                microphoneBusy = false
                showMicrophoneFailure(error, captured, generation, ticket, activity)
            }
        })
        publish()
    }

    fun cancelMicrophone() {
        quickMicrophoneRequested = false
        if (!microphoneBusy && manualMicrophoneTarget == null) return
        manualMicrophoneTarget?.invalidate()
        microphoneGeneration++
        manualMicrophoneTarget = null
        microphoneScopeTicket = null
        if (!microphoneBusy) return
        microphonePressed = false
        microphoneTarget = null
        microphoneBusy = false
        speechPort.cancelMicrophoneCapture()
        voiceWake.resumeAfterForegroundMicrophone()
        status = text(if (ready) R.string.status_ready else R.string.ui_identity_ready)
        publish()
    }

    fun finishMicrophone() {
        microphonePressed = false
        val target = microphoneTarget ?: run { cancelMicrophone(); return }
        val generation = microphoneGeneration
        val ticket = microphoneScopeTicket
        val activity = componentActivity
        val stillCurrent = {
            generation == microphoneGeneration && chatPresentationVisible() && formalIdentityAvailable() &&
                !closing && requestScopeFence.accepts(ticket) && manualMicrophoneCurrent(target)
        }
        microphoneTarget = null
        status = text(R.string.status_submitting)
        publish()
        val finalized = java.util.concurrent.atomic.AtomicReference<String>()
        enqueue(lane = MobileBridgeLane.SPEECH_INPUT, onDiscarded = {
            finalized.get()?.let { speechPort.releaseMicrophoneCapture(it) }
        }, task = {
            check(stillCurrent()) { "mobile.speech.microphone_cancelled" }
            val capture = JSONObject(speechPort.finishMicrophoneCaptureJson())
            check(capture.optBoolean("ok")) { capture.optString("error_code", "mobile.speech.capture_failed") }
            finalized.set(capture.getJSONObject("data").getString("capture_ticket"))
            capture
        }, success = {
            val captureTicket = checkNotNull(finalized.get())
            voiceWake.resumeAfterForegroundMicrophone()
            if (generation != microphoneGeneration) {
                speechPort.releaseMicrophoneCapture(captureTicket)
                return@enqueue
            }
            microphoneBusy = false
            if (!stillCurrent()) {
                speechPort.releaseMicrophoneCapture(captureTicket)
                status = text(R.string.ui_speech_input_failed); publish(); return@enqueue
            }
            val release: (String?, String?) -> Unit = { _, _ -> speechPort.releaseMicrophoneCapture(captureTicket) }
            val label = text(R.string.ui_voice_message)
            if (target.interactionId != null) interact(label, "", inputModality = VOICE_INPUT_MODALITY,
                stillCurrent = stillCurrent, admitted = release, voiceTicket = captureTicket)
            else submit(label, inputModality = VOICE_INPUT_MODALITY, stillCurrent = stillCurrent,
                admitted = release, voiceTicket = captureTicket)
        }, failure = {
            voiceWake.resumeAfterForegroundMicrophone()
            if (generation == microphoneGeneration) {
                microphoneBusy = false
                showMicrophoneFailure(it, target, generation, ticket, activity)
            }
        })
    }

    private fun manualMicrophoneCurrent(target: ManualMicrophoneInputTarget): Boolean = target.matches(
        selectedProjection.metadata.sessionId, deviceReadSession, activeRunId, activeRunSessionId,
        pendingInteraction?.interactionId, pendingInteraction?.kind ?:
            "waiting".takeIf { interactionProjectionPending })

    private fun showMicrophoneFailure(error: String, target: ManualMicrophoneInputTarget, generation: Long,
        ticket: MobileBridgeScopeFence.Ticket?, activity: WeakReference<MainActivity>) {
        val current = {
            generation == microphoneGeneration && chatPresentationVisible() && formalIdentityAvailable() && !closing &&
                requestScopeFence.accepts(ticket) && (quickVisible() ||
                    (activity.get() != null && componentActivity.get() === activity.get())) &&
                manualMicrophoneCurrent(target)
        }
        if (!current()) return
        val message = microphoneSettingsMessage(error)
        showFailure(message ?: error, target.sessionId)
        if (message != null && foreground) activity.get()?.showMicrophoneSettingsGuidance(message, current)
    }

    fun playSpeech(path: String) {
        if (!foreground || !formalIdentityAvailable() || deviceReadSession.isBlank()) return
        cancelMicrophone()
        stopSpeech()
        voiceWake.pauseForForegroundMicrophone {
            if (!foreground || deviceReadSession.isBlank()) { voiceWake.resumeAfterForegroundMicrophone(); return@pauseForForegroundMicrophone }
            speechPort.playAudio(path, onDone = { voiceWake.resumeAfterForegroundMicrophone() },
                onError = { voiceWake.resumeAfterForegroundMicrophone(); showFailure(it) })
        }
    }

    fun stopSpeech() {
        wakeResponse?.let { voiceWake.onAnswerClosed(it.run, it.session) }
        speechPort.stopPlayback()
        wakeResponse = null
        wakeDelivery = null
        voiceWake.resumeAfterForegroundMicrophone()
    }

    fun submit(value: String, inputModality: String? = null, accepted: () -> Unit = {},
        stillCurrent: () -> Boolean = { true }, admitted: ((String?, String?) -> Unit)? = null,
        attachmentTokens: List<String> = emptyList(), preserveComposerDraft: Boolean = false,
        journal: JournalSubmission? = null, voiceTicket: String? = null, quickWindow: Boolean = false,
        restoreQuickDraft: (() -> Unit)? = null) {
        MobileDiagnosticLog.record("submit.requested", "ready=$ready recovery=$recoveryRequired voice=${inputModality != null}")
        require(inputModality == null || inputModality == VOICE_INPUT_MODALITY)
        require(attachmentTokens.isEmpty() || inputModality == null)
        require(voiceTicket == null || (inputModality == VOICE_INPUT_MODALITY && journal == null))
        val samePathInsertion = activeRunSessionId == selectedProjection.metadata.sessionId &&
            waitingInteractionRunId != activeRunId && pendingInteraction == null && ready && !recoveryRequired
        if (busy || identityBusy || channelMutationPending || executionDemand != null || microphoneBusy ||
            userAttachmentBusy || (voiceWakeInputBusy && admitted == null) ||
            (activeRunId != null && !samePathInsertion) || closing) {
            admitted?.invoke(null, "mobile.wake.submission_unavailable"); return
        }
        val submittedSessionId = selectedProjection.metadata.sessionId
        val submittedWorkMode = selectedProjection.workModeOverride.orEmpty()
        val scope = identityState.optString("auth_session_id")
        val generation = identityState.optLong("generation")
        val waitRevision = interactionWaitRevision
        val originalScope = { stillCurrent() && formalIdentityAvailable() &&
            scope == identityState.optString("auth_session_id") && generation == identityState.optLong("generation") }
        val inputAttachments = userAttachmentPort.snapshot().filter { it.token in attachmentTokens }
        require(!preserveComposerDraft || value.isEmpty() && inputModality == null && inputAttachments.size == 1 && inputAttachments.single().isSticker)
        val attachmentBinding = if (attachmentTokens.isEmpty()) null else
            MobileUserAttachmentPort.Scope(scope, submittedSessionId, generation)
        if (!originalScope()) { admitted?.invoke(null, "component.scope_changed"); return }
        val previewAccepted = inputModality == null
        if (previewAccepted) {
            try {
                val attachmentBatch = java.util.UUID.randomUUID().toString().replace("-", "")
                val previews = buildList {
                    preparedMessage(MessageRole.USER, value)?.let { add(it) }
                    inputAttachments.forEach { attachment ->
                        preparedUserAttachment(attachment, attachmentBatch)?.let { add(it) }
                    }
                }
                if (preserveComposerDraft || quickWindow) conversationStore.append(submittedSessionId, previews)
                else conversationStore.acceptSubmissionPreview(submittedSessionId, value, previews)
                refreshSelectedProjection(submittedSessionId)
            } catch (_: Exception) {
                admitted?.invoke(null, "mobile.conversation.preview_unavailable")
                presentationFailure()
                return
            }
            status = text(R.string.status_submitting)
            hasError = false
            accepted()
        }
        val restoreDraft = {
            if (previewAccepted && quickWindow && originalScope()) restoreQuickDraft?.invoke()
            if (previewAccepted && !preserveComposerDraft && !quickWindow && originalScope()) try {
                conversationStore.restoreEmptySubmissionDraft(submittedSessionId, value)
                refreshSelectedProjection(submittedSessionId)
            } catch (_: Exception) { presentationFailure() }
            Unit
        }
        val submissionCurrent = { originalScope() && waitRevision == interactionWaitRevision }
        val proceed = { submitPrepared(value, inputModality, accepted, submissionCurrent, admitted,
            attachmentTokens, submittedSessionId, submittedWorkMode, inputAttachments, previewAccepted, restoreDraft,
            journal, voiceTicket, scope, generation) }
        submittedAttachmentBinding = attachmentBinding
        if (previewAccepted) publish()
        if (!ready || recoveryRequired) {
            ensureExecutionReady(onReady = proceed, onFailure = { error ->
                if (submittedAttachmentBinding == attachmentBinding) submittedAttachmentBinding = null
                restoreDraft()
                admitted?.invoke(null, error)
                if (originalScope()) {
                    if (error == "mobile.execution.cancelled_before_admission") {
                        status = text(R.string.status_submission_cancelled)
                        hasError = false
                        publish()
                    } else showFailure(error, submittedSessionId)
                }
            }, voiceWakeInput = inputModality == VOICE_INPUT_MODALITY && admitted != null && voiceTicket == null)
        } else proceed()
    }

    private fun submitPrepared(value: String, inputModality: String?, accepted: () -> Unit,
        stillCurrent: () -> Boolean, admitted: ((String?, String?) -> Unit)?, attachmentTokens: List<String>,
        submittedSessionId: String, submittedWorkMode: String, inputAttachments: List<MobileUserAttachmentPort.Prepared>,
        previewAccepted: Boolean, restoreDraft: () -> Unit, journal: JournalSubmission?, voiceTicket: String?,
        authSessionId: String, authGeneration: Long) {
        val samePathInsertion = activeRunSessionId == submittedSessionId &&
            waitingInteractionRunId != activeRunId && pendingInteraction == null
        if (!stillCurrent() || !ready || recoveryRequired || busy || microphoneBusy ||
            userAttachmentBusy || (voiceWakeInputBusy && admitted == null) ||
            (activeRunId != null && !samePathInsertion) || closing) {
            submittedAttachmentBinding = null
            restoreDraft()
            admitted?.invoke(null, "mobile.wake.submission_unavailable"); return
        }
        busy = true
        status = text(R.string.status_submitting)
        hasError = false
        publish()
        enqueueUiWait(
            ownsWait = { journal == null || journalSubmissionPreparing === journal.ticket },
            onDiscarded = {
                if (voiceTicket != null) admitted?.invoke(null, "component.scope_changed")
                if (journal != null) {
                    finishJournalPreparation(journal.ticket)
                    admitted?.invoke(null, "component.scope_changed")
                }
            },
            onLost = { invoked ->
                if (!invoked && journal == null) restoreDraft()
                showFailure(text(if (invoked) R.string.status_submission_unknown else R.string.status_action_not_sent),
                    submittedSessionId)
            },
            task = {
                check(stillCurrent()) { "mobile.wake.capture_scope_changed" }
                started = true
                if (journal != null) call("submit_journal_organize", journal.ref, submittedSessionId, journal.format, journal.session, journal.generation)
                else if (voiceTicket != null) call("submit_voice_message", voiceTicket, submittedSessionId,
                    submittedWorkMode, authSessionId, authGeneration)
                else if (attachmentTokens.isEmpty()) call("submit", value, submittedSessionId, submittedWorkMode, inputModality.orEmpty())
                else call("submit_with_attachments", value, submittedSessionId, submittedWorkMode, JSONArray(attachmentTokens).toString())
            },
            success = { result ->
                submittedAttachmentBinding = null
                val id = result.optString("run_id")
                if (id.isBlank()) {
                    busy = false
                    restoreDraft()
                    admitted?.invoke(null, "mobile.wake.submission_result_invalid")
                    showFailure("submit response missing run_id", submittedSessionId)
                } else {
                    // A later admission can be queued behind the visible Run.
                    // Stop, live frames and pending interactions still belong to its predecessor.
                    if (activeRunId == null) {
                        activeRunId = id
                        activeRunSessionId = submittedSessionId
                    }
                    val previewSaved = previewAccepted || try {
                        addNonempty(MessageRole.USER, value, sessionId = submittedSessionId,
                            inputModality = inputModality)
                        appendAttachmentPreview(submittedSessionId, inputAttachments)
                        if (inputModality == null) acceptSubmittedDraft(submittedSessionId, value)
                        true
                    } catch (_: Exception) { false }
                    executionNeedsPoll = true
                    pollPaused = false
                    deliveryPollBudget = MAX_DELIVERY_POLLS
                    busy = false
                    status = text(if (previewSaved) R.string.status_running else R.string.ui_conversation_storage_error)
                    MobileDiagnosticLog.record("submit.admitted", "run=$id")
                    hasError = !previewSaved
                    // Run admission is independent of the optional UI preview transaction.
                    admitted?.invoke(id, null)
                    if (previewSaved && !previewAccepted) accepted()
                    publish()
                    schedulePoll(0L)
                }
            },
            failure = {
                submittedAttachmentBinding = null
                busy = false
                restoreDraft()
                admitted?.invoke(null, it)
                showFailure(it, submittedSessionId)
            },
        )
    }

    fun cancelActive() {
        cancelMicrophone()
        if (executionDemand != null && activeRunId == null) {
            failExecutionDemand("mobile.execution.cancelled_before_admission")
            publish()
            return
        }
        val id = activeRunId ?: return
        if (busy || closing) return
        cancelledPreviewRun = id
        nativePreview = null
        pendingNativePreviewPoll = null
        stopSpeech()
        busy = true
        status = text(R.string.status_cancelling)
        publish()
        val session = activeRunSessionId ?: selectedProjection.metadata.sessionId
        enqueueUiWait(
            onLost = { invoked ->
                if (cancelledPreviewRun == id) cancelledPreviewRun = null
                showFailure(text(if (invoked) R.string.status_cancel_unknown else R.string.status_action_not_sent), session)
            },
            task = { started = true; call("cancel", id) },
            success = {
                busy = false
                executionNeedsPoll = true
                pollPaused = false
                status = text(R.string.status_cancel_requested)
                publish()
                schedulePoll(0L)
            },
            failure = {
                busy = false
                showFailure(it)
            },
        )
    }

    fun interact(value: String, decision: String, inputModality: String? = null, accepted: () -> Unit = {},
        stillCurrent: () -> Boolean = { true }, admitted: ((String?, String?) -> Unit)? = null,
        attachmentTokens: List<String> = emptyList(), delegateFrontend: Boolean = false,
        preserveComposerDraft: Boolean = false, voiceTicket: String? = null, quickWindow: Boolean = false) {
        val pending = pendingInteraction
        val interactionSessionId = activeRunSessionId
        if (pending == null || interactionSessionId == null || !stillCurrent()) {
            admitted?.invoke(null, "mobile.wake.interaction_unavailable"); return
        }
        require(inputModality == null || (inputModality == VOICE_INPUT_MODALITY && pending.kind == "input"))
        require(attachmentTokens.isEmpty() || (inputModality == null && pending.kind == "input"))
        require(voiceTicket == null || inputModality == VOICE_INPUT_MODALITY)
        if (delegateFrontend && (pending.kind != "input" || !pending.sequenceDelegateAvailable ||
                value.isNotEmpty() || decision.isNotEmpty() || inputModality != null || attachmentTokens.isNotEmpty())) return
        if (!ready || busy || closing || userAttachmentBusy || (voiceWakeInputBusy && admitted == null) ||
            selectedProjection.metadata.sessionId != interactionSessionId ||
            (pending.kind == "input" && ((!delegateFrontend && value.isBlank() && attachmentTokens.isEmpty()) || decision.isNotEmpty())) ||
            (pending.kind == "confirmation" && (value.isNotEmpty() || decision !in setOf("accepted", "rejected")))) {
            admitted?.invoke(null, "mobile.wake.interaction_unavailable"); return
        }
        busy = true
        status = text(R.string.status_submitting)
        hasError = false
        val inputAttachments = userAttachmentPort.snapshot().filter { it.token in attachmentTokens }
        val authSessionId = identityState.optString("auth_session_id")
        val authGeneration = identityState.optLong("generation")
        require(!preserveComposerDraft || value.isEmpty() && inputModality == null && inputAttachments.size == 1 && inputAttachments.single().isSticker)
        publish()
        enqueueUiWait(
            onDiscarded = { if (voiceTicket != null) admitted?.invoke(null, "component.scope_changed") },
            onLost = { invoked ->
                showFailure(text(if (invoked) R.string.status_interaction_unknown else R.string.status_action_not_sent),
                    interactionSessionId)
            },
            task = {
                check(stillCurrent()) { "mobile.wake.capture_scope_changed" }
                started = true
                if (delegateFrontend) {
                    call("frontend_delegate", pending.runId, pending.interactionId, interactionSessionId)
                } else if (voiceTicket != null) {
                    call("interact", pending.runId, pending.interactionId, pending.kind, "", interactionSessionId,
                        "", VOICE_INPUT_MODALITY, "", voiceTicket, authSessionId, authGeneration)
                } else {
                    call("interact", pending.runId, pending.interactionId, pending.kind, value,
                        interactionSessionId, decision, inputModality.orEmpty(),
                        if (attachmentTokens.isEmpty()) "" else JSONArray(attachmentTokens).toString())
                }
            },
            success = { result ->
                if (result.optString("run_id") != pending.runId) {
                    busy = false; admitted?.invoke(null, "mobile.wake.submission_result_invalid")
                    showFailure("Interaction response missing original run_id", interactionSessionId); return@enqueueUiWait
                }
                submittedInteractions.add(pending.interactionId)
                while (submittedInteractions.size > MAX_INTERACTION_IDS) {
                    submittedInteractions.remove(submittedInteractions.first())
                }
                pendingInteraction = null
                synchronizeConfirmationNotice()
                busy = false
                executionNeedsPoll = true
                pollPaused = false
                deliveryPollBudget = MAX_DELIVERY_POLLS
                val previewSaved = try {
                    if (delegateFrontend) {
                        addNonempty(MessageRole.USER, text(R.string.frontend_form_delegated),
                            sessionId = interactionSessionId)
                    } else if (pending.kind == "input") {
                        addNonempty(MessageRole.USER, value, sessionId = interactionSessionId,
                            inputModality = inputModality)
                        appendAttachmentPreview(interactionSessionId, inputAttachments)
                        if (inputModality == null && !preserveComposerDraft && !quickWindow) acceptSubmittedDraft(interactionSessionId, value)
                    } else addNonempty(MessageRole.USER, text(
                        if (decision == "accepted") R.string.approve_interaction else R.string.reject_interaction),
                        sessionId = interactionSessionId)
                    true
                } catch (_: Exception) { false }
                status = text(if (previewSaved) R.string.status_running else R.string.ui_conversation_storage_error)
                hasError = !previewSaved
                admitted?.invoke(pending.runId, null)
                if (previewSaved) accepted()
                publish()
                schedulePoll(0L)
            },
            failure = {
                busy = false
                admitted?.invoke(null, it)
                showFailure(it, interactionSessionId)
            },
        )
    }

    fun disconnect() {
        if (automaticRequestAttempt != null && !ready && !closing) {
            automaticUserDisconnected = true
            clearAutomaticRequest()
            automaticRecoveryNotifications.clear()
            closeSession(clearConfig = true)
            return
        }
        if (busy || identityBusy || activeRunId != null || closing ||
            formalRuntimeHold.pending || identityDocumentPending || componentDocument != null) return
        automaticUserDisconnected = true
        clearAutomaticRequest()
        automaticRecoveryNotifications.clear()
        closeSession(clearConfig = true)
    }

    private fun poll() {
        foregroundRecoveryTicket = null
        pollPending = true
        val observeAutomatic = automaticObservationPending
        automaticObservationPending = false
        val receiveDeliveries = notificationScope() != null &&
            (chatPresentationVisible() || executionNeedsPoll || observeAutomatic || workbenchFeedbackPending || outboxDrainNeeded || deliveryPollBudget > 0)
        val cursors = JSONObject(activityCursors.toMap()).toString()
        val debugSession = if (foreground && conversationDebugVisible && identityState.optBoolean("authenticated"))
            selectedProjection.metadata.sessionId else ""
        // The overlay requests only live public text, never the main window's debug projection.
        val liveSession = if (quickVisible() && formalIdentityAvailable()) selectedProjection.metadata.sessionId else ""
        val liveGeneration = QuickConversationService.dismissalGeneration()
        val debugTicket = conversationDebugGeneration
        val debugScope = identityState.optString("auth_session_id")
        val pollGeneration = identityState.optLong("generation")
        enqueue(
            onDiscarded = {
                pollPending = false
                if (observeAutomatic && debugScope == identityState.optString("auth_session_id") &&
                    pollGeneration == identityState.optLong("generation")) automaticObservationPending = true
                schedulePoll(if (takeNativePreviewPollHint()) 0L else 750L)
            },
            task = { call("poll", receiveDeliveries, cursors,
                if (foreground && conversationDebugVisible && debugTicket == conversationDebugGeneration &&
                    debugScope == identityState.optString("auth_session_id")) debugSession else "",
                if (liveGeneration == QuickConversationService.dismissalGeneration() &&
                    debugScope == identityState.optString("auth_session_id") && pollGeneration == identityState.optLong("generation"))
                    liveSession else "") },
            success = { result ->
                pollPending = false
                try {
                    applyPoll(result, debugScope, debugTicket)
                    recoveryRequired = false
                    foregroundRecoveryTicket = null
                    if (activeRunId == null && (status == text(R.string.status_connecting) ||
                            status == text(R.string.status_recovering))) {
                        status = text(R.string.status_ready)
                    }
                    if (!executionNeedsPoll && deliveryPollBudget > 0) deliveryPollBudget -= 1
                    val states = result.optJSONArray("runs") ?: JSONArray()
                    val signature = (0 until states.length()).map { states.getJSONObject(it) }
                        .sortedBy { it.optString("run_id") }
                        .joinToString("|") { "${it.optString("run_id")}:${it.optString("revision")}:${it.optString("status")}" }
                    val updated = signature != lastPollSignature || outboxDrainNeeded ||
                        (result.optJSONArray("deliveries")?.length() ?: 0) > 0
                    unchangedPolls = if (updated) 0 else (unchangedPolls + 1).coerceAtMost(10)
                    lastPollSignature = signature
                    completeExecutionDemand()
                    publish()
                    schedulePoll(when {
                        takeNativePreviewPollHint() -> 0L
                        nativePreview != null && chatPresentationVisible() && unchangedPolls < 4 -> 220L
                        else -> ActivityPresentation.pollDelay(unchangedPolls, chatPresentationVisible(), outboxDrainNeeded)
                    })
                } catch (error: Exception) {
                    pausePolling()
                    if (!failExecutionDemand("component.recovery_failed"))
                        showFailure(scrub(error.message ?: error.javaClass.simpleName))
                }
            },
            failure = {
                pollPending = false
                // Stop automatic retries on bridge errors; do not retry a model call or change channels.
                pausePolling()
                if (!failExecutionDemand(it)) showFailure(it)
            },
        )
    }

    private fun applyPoll(result: JSONObject, debugScope: String, debugTicket: Long) {
        planningChanges.accept(result.optJSONObject("planning_change"))
        workbenchObservationPending = result.optBoolean("workbench_observation_more")
        acceptWorkbenchFeedback(result.optJSONObject("workbench_feedback"))
        val runs = result.optJSONArray("runs") ?: JSONArray()
        val states = (0 until runs.length()).map { runs.getJSONObject(it) }
        val workspaceRunIds = states.filter { it.optBoolean("external_workspace") }
            .map { it.getString("run_id") }.toSet()
        states.filter { it.optString("status") in terminalStatuses }.forEach {
            voiceWake.onRunTerminal(it.getString("run_id"))
        }
        val deliveries = result.optJSONArray("deliveries") ?: JSONArray()
        outboxDrainNeeded = deliveries.length() >= DELIVERY_BATCH_SIZE
        val byResponse = (0 until deliveries.length()).associate { index ->
            val delivery = deliveries.getJSONObject(index)
            val response = delivery.getJSONObject("response")
            delivery.optString("response_id").ifBlank { response.getString("response_id") } to delivery
        }
        val rendered = mutableSetOf<String>()
        fun acceptResponse(responseId: String) {
            val delivery = requireNotNull(byResponse[responseId]) { "Activity response has no delivery lease" }
            val response = delivery.getJSONObject("response")
            require(response.optString("run_id") !in workspaceRunIds &&
                response.optJSONObject("reply_target")?.optString("adapter") != "yichen_framework") {
                "workspace.native_projection_forbidden"
            }
            val consumerId = delivery.getString("consumer_id")
            val leaseId = delivery.getString("lease_id")
            require(responseId.isNotBlank() && consumerId.isNotBlank() && leaseId.isNotBlank())
            if (awaitingLeaseChange(responseId, consumerId, leaseId)) {
                rendered.add(responseId)
                return
            }
            require(responseId in pendingAcks || pendingAcks.size < MAX_PENDING_DELIVERIES)
            val rejected = if (responseId !in seenResponses) {
                val accepted = renderResponse(responseId, response, delivery.optJSONObject("speech"))
                if (accepted) seenResponses.add(responseId)
                !accepted
            } else pendingAcks[responseId]?.reject == true
            pendingAcks[responseId] = DeliveryLease(responseId, consumerId, leaseId,
                response.getString("run_id"), response.optString("kind") in setOf("final", "error"), rejected)
            rendered.add(responseId)
        }
        val activity = result.optJSONArray("activity") ?: JSONArray()
        for (index in 0 until activity.length()) {
            val page = activity.getJSONObject(index)
            val runId = page.getString("run_id")
            if (runId in workspaceRunIds) continue
            val sessionId = page.getString("session_id")
            require(sessionId.isNotBlank())
            conversationStore.retainBackendSession(sessionId, text(R.string.ui_recovered_conversation))
            val cursor = page.getLong("cursor")
            val previous = activityCursors[runId] ?: 0L
            val events = page.getJSONArray("items")
            val accepted = mutableListOf<Pair<String, ChatMessage>>()
            var position = previous
            var durablePosition = previous
            fun acceptUntil(next: Long) {
                require(next >= position)
                if (accepted.isEmpty() && next == durablePosition) return
                conversationStore.acceptActivityPage(runId, sessionId, next, accepted.toList())
                activityCursors.remove(runId); activityCursors[runId] = next
                while (activityCursors.size > 256) activityCursors.remove(activityCursors.keys.first())
                if (accepted.isNotEmpty()) refreshSelectedProjection(sessionId)
                accepted.clear()
                position = next
                durablePosition = next
            }
            for (eventIndex in 0 until events.length()) {
                val event = events.getJSONObject(eventIndex)
                if (event.has("response_id")) {
                    acceptUntil(position)
                    val responseId = event.getString("response_id")
                    val response = requireNotNull(byResponse[responseId]).getJSONObject("response")
                    require(response.getString("run_id") == runId &&
                        response.getJSONObject("reply_target").getJSONObject("address").getString("session_id") == sessionId)
                    acceptResponse(responseId)
                    if (event.has("position")) acceptUntil(event.getLong("position"))
                } else {
                    val next = event.getLong("position")
                    require(next > position && next <= cursor)
                    accepted.add(event.getString("event_id") to requireNotNull(preparedProgress(event.getJSONObject("item")))
                        .copy(sourceRunId = runId))
                    position = next
                }
            }
            acceptUntil(cursor)
            if (page.optBoolean("more")) activityBacklogRuns.add(runId) else activityBacklogRuns.remove(runId)
            outboxDrainNeeded = outboxDrainNeeded || page.optBoolean("more") || cursor > previous
        }
        for (responseId in byResponse.keys) if (responseId !in rendered) acceptResponse(responseId)
        if (activeRunId == null) restoreActiveRun(states)
        states.firstOrNull { it.optString("run_id") == activeRunId }?.let { applyRunState(it) }
        if (activeRunId == null && restoreActiveRun(states)) {
            hasError = false
            states.firstOrNull { it.optString("run_id") == activeRunId }?.let { applyRunState(it) }
        }
        trimSeenResponses()
        val sameView = debugScope == identityState.optString("auth_session_id") && debugTicket == conversationDebugGeneration
        val previousPreview = nativePreview
        nativePreview = if (sameView && ((foreground && conversationDebugVisible) || quickVisible()) &&
            activeRunId != cancelledPreviewRun)
            NativeChatPreview.from(states.firstOrNull { it.optString("run_id") == activeRunId }, activeRunId,
                selectedProjection.metadata.sessionId, previousPreview) { scrub(it) }
        else null
        if (nativePreview != previousPreview) unchangedPolls = 0
        if (sameView)
            acceptConversationDebug(result.optJSONObject("conversation_debug"))
        if (states.any { it.optBoolean("internal_automation") || it.optBoolean("external_workspace") }) {
            val internalActive = states.any {
                (it.optBoolean("internal_automation") || it.optBoolean("external_workspace")) &&
                    it.optString("status") in setOf("queued", "running")
            }
            if (activeRunId == null && !busy && !recoveryRequired) executionNeedsPoll = internalActive
            else executionNeedsPoll = executionNeedsPoll || internalActive
        }
        executionNeedsPoll = executionNeedsPoll || result.optInt("speech_pending") > 0
        publishPendingCompletions(states.filterNot { it.optBoolean("external_workspace") })
    }

    private fun publishPendingCompletions(states: List<JSONObject>) {
        val statuses = states.associate { it.getString("run_id") to it.optString("status") }
        val scope = notificationScope()
        for ((runId, target) in pendingCompletionTargets.toMap()) {
            if (foreground || scope != target.first || !notificationTargetVisible(target.first, target.second)) {
                pendingCompletionTargets.remove(runId)
                continue
            }
            val runStatus = statuses[runId] ?: continue
            if (runStatus !in terminalStatuses) continue
            pendingCompletionTargets.remove(runId)
            if (runStatus == "completed") completionNotifications.postCompleted(MobileCompletionFact(
                target.first, target.second, runId, MobileCompletionStatus.COMPLETED, true))
        }
    }

    private fun applyRunState(run: JSONObject) {
        val runSessionId = run.optString("session_id")
        require(runSessionId.isNotBlank()) { "Run session_id is required" }
        if (activeRunSessionId != null) require(activeRunSessionId == runSessionId) { "Run session_id changed" }
        conversationStore.retainBackendSession(runSessionId, text(R.string.ui_recovered_conversation))
        activeRunSessionId = runSessionId
        val previousInteraction = pendingInteraction
        pendingInteraction = null
        when (val runStatus = run.optString("status")) {
            "waiting_for_input", "waiting_for_confirmation" -> {
                val waitingRun = run.optString("run_id")
                if (waitingInteractionRunId != waitingRun) {
                    waitingInteractionRunId = waitingRun
                    interactionWaitRevision++
                }
                status = text(if (runStatus == "waiting_for_input") R.string.status_waiting_input
                    else R.string.status_waiting_confirmation)
                val interaction = run.optJSONObject("pending_interaction")
                val id = interaction?.optString("interaction_id").orEmpty()
                val kind = interaction?.optString("kind").orEmpty()
                // A submitted reply can still be queued when the first snapshot reports waiting.
                executionNeedsPoll = id in submittedInteractions
                val expectedKind = if (runStatus == "waiting_for_input") "input" else "confirmation"
                if (waitingRun !in activityBacklogRuns && id.isNotBlank() &&
                    id !in submittedInteractions && kind == expectedKind) {
                    pendingInteraction = PendingUiInteraction(waitingRun, id, kind,
                        interaction?.optJSONObject("expected_format")?.toString()?.takeIf { it.length <= 65536 },
                        interaction?.optJSONObject("metadata")?.optBoolean("mobile_sequence_delegate_available", false) == true,
                        interaction?.optString("prompt").orEmpty(),
                        interaction?.optString("expires_at")?.takeIf { it.isNotBlank() && it != "null" }?.let {
                            java.time.Instant.parse(it).toEpochMilli()
                        }, interaction?.optString("subject").orEmpty())
                    if (id !in displayedInteractions && !conversationStore.interactionWasPresented(id, runSessionId)) {
                        val prompts = listOfNotNull(if (kind == "confirmation") preparedConfirmation(
                            interaction?.optString("prompt").orEmpty(), interaction?.optString("subject").orEmpty())
                            else preparedMessage(MessageRole.HUB, interaction?.optString("prompt").orEmpty()))
                        conversationStore.appendInteraction(runSessionId, id, prompts)
                        refreshSelectedProjection(runSessionId)
                        rememberDisplayedInteraction(id)
                    }
                }
            }
            "queued", "running" -> {
                waitingInteractionRunId = null
                executionNeedsPoll = true
                if (!hasError) status = text(if (runStatus == "queued") R.string.status_queued
                    else ActivityPresentation.phaseLabel(run.optString("phase")))
            }
            in terminalStatuses -> {
                manualMicrophoneTarget?.onRunTerminal(run.optString("run_id"), runStatus)
                waitingInteractionRunId = null
                activeRunId = null
                activeRunSessionId = null
                executionNeedsPoll = false
                val terminalReason = run.optString("terminal_reason")
                val classifiedFailure = if (runStatus == "failed") when (terminalReason) {
                    "model_invocation_timeout" -> R.string.status_model_invocation_timeout
                    "model_channel_timeout" -> R.string.status_model_channel_timeout
                    "model_channel_failure" -> R.string.status_model_channel_failure
                    "outcome_uncertain" -> R.string.status_outcome_uncertain
                    else -> null
                } else null
                status = text(classifiedFailure ?: when (runStatus) {
                    "completed" -> R.string.status_complete
                    "cancelled" -> R.string.status_cancelled
                    "timed_out" -> when (terminalReason) {
                        "interaction_expired" -> R.string.status_interaction_expired
                        "model_invocation_timeout" -> R.string.status_model_invocation_timeout
                        "budget_limit" -> R.string.status_run_budget_limit
                        "active_time_limit" -> R.string.status_run_active_time_limit
                        "tool_timeout" -> R.string.status_tool_timeout
                        "tool_failure_limit" -> R.string.status_tool_failure_limit
                        "transcript_limit" -> R.string.status_transcript_limit
                        else -> R.string.status_timed_out
                    }
                    "failed" -> if (run.optString("failure_code") == "HUB-AGENT-CONTEXT-LIMIT-EXCEEDED")
                        R.string.status_context_limit_exceeded else R.string.status_failed
                    else -> R.string.status_failed
                })
                hasError = runStatus == "failed" || runStatus == "timed_out"
            }
        }
        if (previousInteraction?.interactionId != pendingInteraction?.interactionId) interactionWaitRevision++
        synchronizeConfirmationNotice()
    }

    private fun synchronizeConfirmationNotice() {
        val pending = pendingInteraction
        val scope = notificationScope()
        val sessionId = activeRunSessionId
        val next = if (pending?.kind == "confirmation" && scope != null && sessionId != null &&
            pending.runId == activeRunId && pending.interactionId !in submittedInteractions &&
            notificationTargetVisible(scope, sessionId))
            MobileConfirmationFact(scope, sessionId, pending.runId, pending.interactionId, pending.expiresAtUnixMillis)
            else null
        val previous = pendingConfirmationNotice
        if (previous != null && previous != next) completionNotifications.cancelConfirmation(
            previous.authenticationScope, previous.conversationSessionId, previous.runId, previous.interactionId)
        pendingConfirmationNotice = next
        if (next != null && !chatPresentationVisible()) completionNotifications.postConfirmation(next)
    }

    private fun restoreActiveRun(states: List<JSONObject>): Boolean {
        val restored = states.filter {
            !it.optBoolean("internal_automation") && !it.optBoolean("external_workspace") &&
                it.optString("status") in setOf("queued", "running", "waiting_for_input", "waiting_for_confirmation")
        }.minWithOrNull(compareBy<JSONObject>(
            { if (it.optString("status") == "queued") 1 else 0 },
            { it.optString("created_at") }, { it.optString("run_id") }
        )) ?: return false
        val runId = restored.optString("run_id").takeIf { it.isNotBlank() } ?: return false
        val runSessionId = restored.optString("session_id")
        require(runSessionId.isNotBlank()) { "Recovered run session_id is required" }
        conversationStore.retainBackendSession(runSessionId, text(R.string.ui_recovered_conversation))
        activeRunId = runId
        activeRunSessionId = runSessionId
        executionNeedsPoll = restored.optString("status") in setOf("queued", "running")
        return true
    }

    private fun renderResponse(responseId: String, response: JSONObject, speech: JSONObject? = null): Boolean {
        val sessionId = response.optJSONObject("reply_target")?.optJSONObject("address")?.optString("session_id").orEmpty()
        require(sessionId.isNotBlank()) { "Delivery target session_id is required" }
        val responseMetadata = response.optJSONObject("metadata")
        val routed = responseMetadata?.has("mobile_outbound_intent_id") == true ||
            responseMetadata?.optJSONObject("mobile_scheduled_origin") != null
        if (routed) {
            if (conversationStore.find(sessionId)?.hidden != false) return false
        } else conversationStore.retainBackendSession(sessionId, text(R.string.ui_recovered_conversation))
        val acceptedMessages = mutableListOf<ChatMessage>()
        val petReplyParts = mutableListOf<String>()
        val interactionIds = mutableListOf<String>()
        fun collect(role: MessageRole, value: String, error: Boolean = false) {
            preparedMessage(role, value, error)?.let { acceptedMessages.add(it) }
        }
        val items = response.getJSONArray("items")
        for (index in 0 until items.length()) {
            val item = items.getJSONObject(index)
            when (val kind = item.optString("kind", item.optString("type"))) {
                "text" -> if (speech?.optBoolean("show_text", true) != false) {
                    val raw = item.optString("text")
                    if (raw.isNotBlank()) {
                        val safe = scrub(raw)
                        val originalFinal = !routed && response.optString("kind") == "final" &&
                            safe.length <= LocalReplyDocument.MAX_LENGTH && safe == raw
                        for (part in LocalReplyDocument.storageParts(safe)) {
                            acceptedMessages.add(ChatMessage(MessageRole.HUB, part,
                                finalResponseId = responseId.takeIf { originalFinal }))
                        }
                        petReplyParts.add(safe)
                    }
                }
                "status" -> {
                    val progress = item.optString("text")
                    preparedProgress(item)?.let { acceptedMessages.add(it) }
                    if (progress.isNotBlank() && sessionId == activeRunSessionId) status = progress
                }
                "error" -> {
                    val code = item.optString("code")
                    val message = if (code == "HUB-INTERACTION-EXPIRED") text(R.string.ui_interaction_expired)
                        else item.optString("message")
                    collect(MessageRole.SYSTEM, listOf(code, message).filter { it.isNotBlank() }.joinToString(": "), true)
                    hasError = true
                }
                "input_request" -> {
                    val id = item.optString("interaction_id")
                    if (!conversationStore.interactionWasPresented(id, sessionId)) collect(MessageRole.HUB, item.optString("prompt"))
                    interactionIds.add(id)
                }
                "confirmation_request" -> {
                    val id = item.optString("interaction_id")
                    if (!conversationStore.interactionWasPresented(id, sessionId)) {
                        preparedConfirmation(item.optString("prompt"), item.optString("subject"))
                            ?.let { acceptedMessages.add(it) }
                    }
                    interactionIds.add(id)
                }
                "attachment" -> {
                    val attachment = item.optJSONObject("attachment")
                    try {
                        val reference = ResponseAttachmentProjection.fromResponse(responseId, requireNotNull(attachment))
                        preparedMessage(MessageRole.HUB, context.getString(R.string.attachment_label, reference.filename))
                            ?.let { acceptedMessages.add(it.copy(attachment = reference)) }
                    } catch (_: Exception) {
                        val oldName = attachment?.let { ResponseAttachmentProjection.displayName(it) }
                        if (oldName != null) collect(MessageRole.HUB, context.getString(R.string.attachment_label, oldName))
                        else collect(MessageRole.HUB, text(R.string.ui_response_attachment_reference_unavailable), true)
                    }
                }
                else -> collect(MessageRole.SYSTEM, context.getString(R.string.unknown_response, kind), true)
            }
        }
        val audio = speech?.optJSONArray("attachments") ?: JSONArray()
        val paths = mutableListOf<String>()
        for (index in 0 until audio.length()) {
            val locators = audio.getJSONObject(index).optJSONArray("locators") ?: JSONArray()
            for (location in 0 until locators.length()) {
                val locator = locators.getJSONObject(location)
                if (locator.optString("kind") == "local_path") {
                    val path = locator.optString("value")
                    if (path.isNotBlank() && path !in paths) paths.add(path)
                }
            }
        }
        paths.forEach { acceptedMessages.add(ChatMessage(MessageRole.HUB, "", audioPath = it)) }
        val sourcedMessages = acceptedMessages.map { it.copy(
            sourceRunId = response.optString("run_id").takeIf { id -> id.isNotBlank() && id != "null" },
            sourceInboundEventId = response.optString("inbound_event_id").takeIf { id -> id.isNotBlank() && id != "null" }) }
        val inserted = if (routed) {
            val result = conversationStore.acceptRoutedDeliveryOutcome(responseId, sessionId, sourcedMessages, interactionIds)
            if (!result.accepted) return false
            result.inserted
        } else conversationStore.acceptDelivery(responseId, sessionId, sourcedMessages, interactionIds)
        interactionIds.forEach { rememberDisplayedInteraction(it) }
        refreshSelectedProjection(sessionId)
        if (inserted) petReplyEvents.offer(responseId, sessionId,
            identityState.optString("auth_session_id").takeIf {
                identityState.optBoolean("authenticated") && identityState.optBoolean("formal_ready")
            }.orEmpty(), petReplyParts, SystemClock.elapsedRealtime(),
            foreground || petRuntime.externalVisible(), observer != null || petRuntime.externalVisible(),
            selectedProjection.metadata.sessionId,
            media = sourcedMessages.asSequence().mapNotNull { it.attachment }.firstOrNull {
                it.previewable() && ChatMediaDecoder.supportsImage(ChatMediaMime.preview(it.documentMime(), it.filename))
            }?.let { petAttachmentMedia(it, sessionId) })
        val bound = wakeResponse
        val wakeOwnsDelivery = if (inserted && bound != null && bound.run == response.getString("run_id") && bound.session == sessionId) {
            val accepted = bound to responseId
            wakeDelivery = accepted
            voiceWake.onDelivery(bound.run, sessionId, responseId,
                paths.firstOrNull()?.takeIf { speech?.optBoolean("auto_play") == true },
                response.optString("kind") in setOf("final", "error") || interactionIds.isNotEmpty()) {
                wakeDelivery == accepted && wakeResponse == bound && wakeSnapshot?.let {
                    it.enabled && it.sessionId == bound.session && it.authSessionId == bound.auth && it.generation == bound.generation
                } == true
            }
        } else false
        if (inserted && !wakeOwnsDelivery && !voiceWake.hasPendingResponse() && foreground && !microphoneBusy &&
            !automaticPlaybackRevoked && speech?.optBoolean("auto_play") == true && paths.isNotEmpty()) playSpeech(paths.first())
        val scheduledCompletion = routed && response.optJSONObject("metadata")
            ?.optJSONObject("mobile_scheduled_origin") != null
        if (inserted && (response.optString("kind") == "final" || scheduledCompletion) && !foreground) {
            notificationScope()?.let { scope ->
                // Original Runner can publish FINAL before its Run becomes completed.
                pendingCompletionTargets.putIfAbsent(response.getString("run_id"), scope to sessionId)
                while (pendingCompletionTargets.size > MAX_PENDING_DELIVERIES)
                    pendingCompletionTargets.remove(pendingCompletionTargets.keys.first())
            }
        }
        return true
    }

    private fun addNonempty(role: MessageRole, value: String, error: Boolean = false,
        sessionId: String = selectedProjection.metadata.sessionId, inputModality: String? = null) {
        val message = preparedMessage(role, value, error)?.copy(inputModality = inputModality) ?: return
        conversationStore.append(sessionId, listOf(message))
        refreshSelectedProjection(sessionId)
    }

    private fun preparedMessage(role: MessageRole, value: String, error: Boolean = false): ChatMessage? {
        if (value.isBlank()) return null
        val safe = scrub(value)
        val limit = if (role == MessageRole.USER) ConversationStore.MAX_DRAFT_CHARS else MAX_VISIBLE_MESSAGE_CHARS
        val truncated = safe.length > limit
        val cut = if (truncated && safe[limit - 1].isHighSurrogate()) limit - 1 else limit
        val preview = if (truncated) safe.take(cut) + "\n…" else safe
        return ChatMessage(role, preview, error, truncated)
    }

    private fun preparedConfirmation(prompt: String, subject: String): ChatMessage? =
        preparedMessage(MessageRole.SYSTEM, listOf(prompt, subject).filter { it.isNotBlank() }
            .distinct().joinToString("\n\n"))?.copy(progress = ChatProgress("confirmation_request", "notice"))

    private fun preparedProgress(item: JSONObject): ChatMessage? {
        val progress = ChatProgress.from(item)
        return preparedMessage(MessageRole.SYSTEM, item.optString("text"), progress.status in setOf("warning", "error"))
            ?.copy(progress = progress)
    }

    private fun refreshSelectedProjection(sessionId: String) {
        if (selectedProjection.metadata.sessionId == sessionId) selectedProjection = conversationStore.projection(sessionId, historyWindow)
        conversationRevision += 1
    }

    fun resetHistoryWindow() {
        historyWindow = 200
        selectedProjection = conversationStore.projection(selectedProjection.metadata.sessionId)
    }

    fun hasOlderMessages(): Boolean = selectedProjection.hasMore

    fun loadOlderMessages() = mutatePresentation {
        historyWindow = Math.addExact(historyWindow, 200)
        refreshSelectedProjection(selectedProjection.metadata.sessionId)
    }

    private fun acceptSubmittedDraft(sessionId: String, submitted: String) {
        conversationStore.clearSubmittedDraft(sessionId, submitted)
        refreshSelectedProjection(sessionId)
    }

    private fun petAttachmentMedia(attachment: ResponseAttachmentProjection, sessionId: String): MobilePetReplyMedia? {
        val ticket = requestScopeFence.capture() ?: return null
        return MobilePetReplyMedia("${attachment.responseId}:${attachment.attachmentId}", attachment.filename) { edge, visible, complete ->
            fun current() = visible() && requestScopeFence.accepts(ticket) && !closing &&
                selectedProjection.metadata.sessionId == sessionId
            if (!current()) complete(Result.failure(IllegalStateException("mobile.chat_media.scope_changed")))
            else requestResponseAttachmentPreview(attachment) { result, error ->
                if (!current()) return@requestResponseAttachmentPreview
                val failure = error ?: result?.optJSONObject("_host_error")?.optString("code")
                if (failure != null || result == null) complete(Result.failure(
                    if (failure == "mobile.chat_media.expired") ChatMediaExpiredException()
                    else IllegalStateException(failure ?: "mobile.chat_media.unavailable")))
                else ChatMediaDecoder.execute({
                    val payload = runCatching {
                        check(current())
                        val encoded = result.getString("content_base64")
                        require(encoded.length <= 24 * 1024 * 1024)
                        val mime = result.getString("mime_type")
                        require(ChatMediaMime.equivalent(mime, attachment.documentMime()))
                        ChatMediaPayload(mime, bytes = android.util.Base64.decode(encoded, android.util.Base64.NO_WRAP))
                    }
                    main.post {
                        if (current()) payload.fold({ ChatMediaDecoder.image(it, edge, ::current, complete) },
                            { complete(Result.failure(it)) })
                    }
                }, { if (current()) complete(Result.failure(it)) })
            }
        }
    }

    private fun petConfirmation(): MobilePetConfirmation? {
        val pending = pendingInteraction?.takeIf { it.kind == "confirmation" } ?: return null
        val ticket = requestScopeFence.capture() ?: return null
        val session = activeRunSessionId ?: return null
        fun current() = requestScopeFence.accepts(ticket) && !closing && formalIdentityAvailable() &&
            pendingInteraction == pending && activeRunId == pending.runId && activeRunSessionId == session &&
            selectedProjection.metadata.sessionId == session && pending.interactionId !in submittedInteractions &&
            (pending.expiresAtUnixMillis == null || System.currentTimeMillis() < pending.expiresAtUnixMillis)
        if (!current() || busy || !ready || identityBusy) return null
        return MobilePetConfirmation("${ticket.scope.session}:${ticket.scope.generation}:${pending.runId}:${pending.interactionId}",
            listOf(pending.prompt, pending.subject).filter { it.isNotBlank() }.distinct().joinToString("\n\n"),
            pending.expiresAtUnixMillis, ::current) { decision ->
            if (current() && !busy) interact("", decision, stillCurrent = ::current)
        }
    }

    private fun publish() {
        pixelAppearanceOwner.bind(if (closing || identityBusy) null else petBinding()?.let {
            MobilePixelBinding(it.root,it.session,it.generation,it.current)
        })
        projectServerMemberIdentity()
        workspaces.project(JSONObject(identityState.toString()), workspaceIdentityPort, workspaceRuntimePort, workspaceAppearancePort)
        manualMicrophoneTarget?.let { manualMicrophoneCurrent(it) }
        petRuntime.setDisplayProfile(displayProfile)
        petRuntime.refresh()
        petRuntime.showConfirmation(petConfirmation())
        MobileDiagnosticLog.monitorUi = foreground || automaticTaskPort.originalActiveRunCount() > 0
        val attachmentScope = if (deviceReadSession.isNotBlank() && !identityBusy && identityState.optBoolean("formal_ready"))
            submittedAttachmentBinding?.takeIf { it.authSessionId == deviceReadSession &&
                it.generation == identityState.optLong("generation") } ?: MobileUserAttachmentPort.Scope(
                deviceReadSession, selectedProjection.metadata.sessionId, identityState.getLong("generation")) else null
        userAttachmentPort.bind(if (attachmentScope != null) File(identityState.getString("identity_directory"), "mobile_runtime") else null,
            attachmentScope)
        if (!localReferenceRetirementPending && userAttachmentPort.hasRetiredReferences()) {
            localReferenceRetirementPending = true
            main.post {
                enqueue(lane = MobileBridgeLane.USER_ATTACHMENT_IMPORT, scopeFenced = false,
                    onDiscarded = { localReferenceRetirementPending = false }, task = {
                        userAttachmentPort.flushRetiredPayloads(); JSONObject()
                    }, success = { localReferenceRetirementPending = false }, failure = { localReferenceRetirementPending = false })
            }
        }
        if (pendingUserShare != null && foreground && formalIdentityAvailable() && !userAttachmentBusy && !busy)
            main.post { importPendingUserShare() }
        refreshVoiceWakeProjection()
        scheduleInspirationPoll()
        scheduleWorkbenchMaintenance()
        if (recoveryRequired || automaticObservationPending || (workbenchFeedbackPending && !workbenchFeedbackPaused))
            schedulePoll()
        val listener = observer
        val projection = if (foreground && listener != null) snapshot() else null
        val petReply = petReplyEvents.peek()
        petReplyEvents.clear()
        petRuntime.showReply(petReply, selectedProjection.metadata.sessionId,
            identityState.optString("auth_session_id").takeIf {
                identityState.optBoolean("authenticated") && identityState.optBoolean("formal_ready")
            }.orEmpty())
        if (projection != null) listener?.invoke(projection)
        quickObserver?.invoke(quickState())
        // Original-target previews are durably accepted, even when a different conversation is visible.
        if (ready && !closing && !pollPaused && !recoveryRequired && !identityCheckPending && formalIdentityAvailable())
            acknowledgeRendered()
        if ((automaticAlarmPending != null || automaticRearmPending) && !busy && !closing && !recoveryRequired && !automaticAlarmDispatching)
            main.post { dispatchAutomaticAlarm() }
    }

    private fun awaitingLeaseChange(responseId: String, consumerId: String, leaseId: String): Boolean {
        val previous = unverifiedAcks[responseId] ?: return false
        if (previous.consumerId == consumerId && previous.leaseId == leaseId) return true
        unverifiedAcks.remove(responseId)
        return false
    }

    private fun acknowledgeRendered() {
        for (lease in pendingAcks.values.toList()) {
            if (lease.terminal && lease.runId in activityBacklogRuns) continue
            if (lease.responseId in ackInFlight) continue
            val attempt = BridgeAttempt()
            ackInFlight[lease.responseId] = attempt
            fun retire(): Boolean {
                if (ackInFlight[lease.responseId] !== attempt) return false
                ackInFlight.remove(lease.responseId)
                return true
            }
            enqueue(
                onDiscarded = {
                    if (!retire()) return@enqueue
                    // Require another offer from the original owner. A call that crossed
                    // the bridge must not be repeated on the same, now uncertain lease.
                    if (pendingAcks[lease.responseId] == lease) {
                        pendingAcks.remove(lease.responseId)
                        if (attempt.started) unverifiedAcks[lease.responseId] = lease
                    }
                    if (ready && !closing && !pollPaused) recoveryRequired = true
                    publish()
                },
                task = {
                    attempt.started = true
                    call(if (lease.reject) "reject_delivery" else "ack",
                        lease.responseId, lease.consumerId, lease.leaseId)
                },
                success = {
                    if (!retire()) return@enqueue
                    if (pendingAcks[lease.responseId] == lease) pendingAcks.remove(lease.responseId)
                    trimSeenResponses()
                    completeExecutionDemand()
                    publish()
                    schedulePoll()
                },
                failure = {
                    if (!retire()) return@enqueue
                    if (pendingAcks[lease.responseId] != lease) { publish(); return@enqueue }
                    pausePolling()
                    if (!failExecutionDemand(it)) {
                        status = text(R.string.status_bridge_error)
                        hasError = true
                    }
                    publish()
                },
            )
        }
    }

    private fun schedulePoll(delay: Long = 750L) {
        if (!needsPoll()) { main.removeCallbacks(pollTask); return }
        // The identity read can outlive the original zero-delay request. Expedite only that return.
        val wait = if (recoveryRequired && requestScopeFence.accepts(foregroundRecoveryTicket)) 0L else delay
        // ACK callbacks must not repeatedly reset an already scheduled adaptive poll.
        if (wait == 0L || !main.hasCallbacks(pollTask)) {
            main.removeCallbacks(pollTask)
            main.postDelayed(pollTask, wait)
        }
    }

    private fun needsPoll(): Boolean = ready && !busy && !closing && !pollPending && !pollPaused &&
        !identityCheckPending && formalIdentityAvailable() &&
        (executionDemand != null || recoveryRequired || executionNeedsPoll || automaticObservationPending ||
            workbenchObservationPending || (workbenchFeedbackPending && !workbenchFeedbackPaused) ||
            (notificationScope() != null && deliveryPollBudget > 0 && (outboxDrainNeeded || pendingAcks.isNotEmpty())))

    private fun observeBeichenActivity(count: Int) {
        refreshVoiceWakeProjection()
        val active = count > 0
        if (active == observedBeichenActivity) return
        observedBeichenActivity = active
        requestAutomaticObservation()
    }

    private fun requestAutomaticObservation() {
        // A scheduler signal is asynchronous. Observe both the first active edge and
        // the terminal edge without turning zero activity into an idle polling loop.
        automaticObservationPending = true
        schedulePoll(0L)
    }

    private fun requestRecovery() {
        recoveryRequired = true
        pollPaused = false
        deliveryPollBudget = MAX_DELIVERY_POLLS
        status = text(R.string.status_recovering)
        hasError = false
        publish()
        schedulePoll(0L)
    }

    private fun pausePolling() {
        foregroundRecoveryTicket = null
        nativePreview = null
        pendingNativePreviewPoll = null
        pollPaused = true
        main.removeCallbacks(pollTask)
    }

    private fun trimSeenResponses() {
        val iterator = seenResponses.iterator()
        while (seenResponses.size > MAX_SEEN_RESPONSES && iterator.hasNext()) {
            val id = iterator.next()
            if (id !in pendingAcks && id !in ackInFlight && id !in unverifiedAcks) iterator.remove()
        }
    }

    private fun rememberDisplayedInteraction(id: String) {
        if (id.isBlank()) return
        displayedInteractions.add(id)
        while (displayedInteractions.size > MAX_INTERACTION_IDS) {
            displayedInteractions.remove(displayedInteractions.first())
        }
    }

    private fun showFailure(message: String, sessionId: String = selectedProjection.metadata.sessionId) {
        status = text(R.string.status_bridge_error)
        hasError = true
        val failure = when (identityFailureCode(message)) {
            "mobile.speech.voice_message_route_unsupported" -> text(R.string.ui_voice_message_unsupported)
            "mobile.speech.voice_message_route_changed" -> text(R.string.ui_voice_message_route_changed)
            "mobile.speech.voice_message_unavailable" -> text(R.string.ui_speech_input_failed)
            "mobile.speech.voice_message_text_required" -> text(R.string.ui_voice_message_text_required)
            else -> scrub(message).take(3000)
        }
        try { addNonempty(MessageRole.SYSTEM, failure, true, sessionId) }
        catch (_: Exception) { status = text(R.string.ui_conversation_storage_error) }
        publish()
    }

    private fun releaseIfIdle() {
        if (!chatPresentationVisible() && !identityDocumentPending && !identityBusy && !inspirationBusy && !inspirationPending() && !workbenchFeedbackPending && !workbenchLifecyclePending() && !needsWorkbenchMaintenance() && workbenchMaintenancePending == null && !workbenchObservationPending && activeRunId == null && !executionNeedsPoll && !busy && !closing && outstandingCalls == 0 &&
            !componentBusy && !componentTasksPending && !formalRuntimeHold.pending && componentDocument == null &&
            (!recoveryRequired || pollPaused) && automaticTaskPort.originalActiveRunCount() == 0 &&
            !automaticTaskPort.hasScheduledDefinition() && automaticAlarmPending == null && !automaticRearmPending &&
            automaticBootstrapScope == null && !voiceWake.isResident() && !wakeUserStarted) {
            if (userAttachmentBusy || userAttachmentPort.hasPendingPicker()) return
            // Activity visibility does not end the process-owned business runtime.
            releaseWorker()
        }
    }

    private fun closeSession(clearConfig: Boolean) {
        if (closing) return
        invalidateVoiceWake()
        closing = true
        busy = true
        ready = false
        recoveryRequired = false
        executionNeedsPoll = false
        status = text(R.string.status_closing)
        main.removeCallbacks(pollTask)
        publish()
        enqueue(
            task = { call("close") },
            success = {
                closing = false
                busy = false
                if (clearConfig) config = null
                suspended = !clearConfig && config != null
                pendingAcks.clear()
                ackInFlight.clear()
                unverifiedAcks.clear()
                status = text(R.string.status_disconnected)
                publish()
                releaseWorker()
                if (foreground && suspended) config?.let { openSession(it) }
            },
            failure = {
                closing = false
                busy = false
                if (clearConfig) config = null
                suspended = false
                pendingAcks.clear()
                ackInFlight.clear()
                unverifiedAcks.clear()
                showFailure(it)
                releaseWorker()
            },
        )
    }

    private fun releaseWorker() {
        if (outstandingCalls != 0) return
        requestQueues.retireIdle()
        // Retiring an executor does not retire the process-owned native port bindings.
    }

    private fun enqueue(
        lane: MobileBridgeLane = MobileBridgeLane.BEICHEN,
        scopeFenced: Boolean = true,
        secrets: List<String> = listOf(config?.apiKey.orEmpty()),
        onDiscarded: () -> Unit = {},
        task: () -> JSONObject,
        success: (JSONObject) -> Unit,
        failure: (String) -> Unit,
    ) {
        val ticket = if (scopeFenced) requestScopeFence.capture() else null
        if (scopeFenced && ticket == null) { failure("component.identity_unavailable"); return }
        outstandingCalls += 1
        try { requestQueues.execute(lane, Runnable {
            try {
                check(!scopeFenced || requestScopeFence.accepts(ticket)) { "component.scope_changed" }
                val result = task()
                main.post {
                    outstandingCalls -= 1
                    try {
                        if (!scopeFenced || requestScopeFence.accepts(ticket)) success(result) else onDiscarded()
                    } catch (error: Exception) {
                        MobileDiagnosticLog.record("ui.callback.failure", scrub(error.stackTraceToString(), secrets))
                        failure(scrub(error.message ?: error.javaClass.simpleName, secrets))
                    } finally { releaseIfIdle() }
                }
            } catch (error: Exception) {
                val message = scrub(error.message ?: error.javaClass.simpleName, secrets)
                MobileDiagnosticLog.record("bridge.failure", scrub(error.stackTraceToString(), secrets))
                main.post {
                    outstandingCalls -= 1
                    val current = !scopeFenced || requestScopeFence.accepts(ticket)
                    if (current) failure(message) else onDiscarded()
                    if (current && !identityCheckPending && !identityBusy && identityState.optBoolean("authenticated") &&
                        (message.contains("identity.authenticated_") || message.contains("xingshi.formal.authenticated_scope_"))) refreshIdentity()
                    releaseIfIdle()
                }
            }
        }) } catch (_: RejectedExecutionException) {
            outstandingCalls -= 1
            failure("component.queue_full")
            releaseIfIdle()
        }
    }

    private class BridgeAttempt {
        @Volatile var started = false
    }

    private var activeUiWait: BridgeAttempt? = null
    private var deferredUiOutcome: (() -> Unit)? = null

    private fun clearUiWait() {
        activeUiWait = null
        deferredUiOutcome = null
    }

    private fun finishDeferredUiOutcome() {
        val outcome = deferredUiOutcome ?: return
        if (identityCheckPending || !formalIdentityAvailable() || closing || requestScopeFence.capture() == null) return
        deferredUiOutcome = null
        outcome()
    }

    // A lost callback retires only its own wait. Never infer admission from invocation,
    // or release a draft/error into a different authenticated presentation store.
    private fun enqueueUiWait(
        secrets: List<String> = listOf(config?.apiKey.orEmpty()),
        ownsWait: () -> Boolean = { true },
        onDiscarded: () -> Unit = {},
        onLost: (Boolean) -> Unit,
        task: BridgeAttempt.() -> JSONObject,
        success: (JSONObject) -> Unit,
        failure: (String) -> Unit,
    ) {
        val attempt = BridgeAttempt()
        val scope = requestScopeFence.capture()?.scope
        activeUiWait = attempt
        enqueue(secrets = secrets, task = { attempt.task() }, onDiscarded = {
            val owned = activeUiWait === attempt && ownsWait() && !closing && scope != null &&
                scope.session == identityState.optString("auth_session_id") && scope.generation == identityState.optLong("generation")
            if (owned) {
                activeUiWait = null
                busy = false
                submittedAttachmentBinding = null
                if (ready && !pollPaused) recoveryRequired = true
                if (status == text(R.string.status_submitting) || status == text(R.string.status_cancelling)) {
                    status = text(R.string.status_bridge_error)
                    hasError = true
                }
                deferredUiOutcome = {
                    if (requestScopeFence.capture()?.scope == scope) onLost(attempt.started)
                }
            }
            onDiscarded()
            if (owned) {
                finishDeferredUiOutcome()
                publish()
            }
        }, success = {
            if (activeUiWait === attempt) activeUiWait = null
            success(it)
        }, failure = {
            if (activeUiWait === attempt) activeUiWait = null
            failure(it)
        })
    }

    private fun call(method: String, vararg arguments: Any, keepFailureReceipt: Boolean = false): JSONObject {
        val started = android.os.SystemClock.elapsedRealtime()
        MobileDiagnosticLog.record("call.start", "method=$method thread=${Thread.currentThread().name}")
        val cleanupTicket = if (method in setOf("open", "prepare_local", "status")) requestScopeFence.capture() else null
        val module = bridge ?: synchronized(bridgeInitializationLock) {
            bridge ?: run {
                if (!Python.isStarted()) Python.start(AndroidPlatform(context))
                Python.getInstance().getModule("android_bridge").also {
                    it.callAttr("set_speech_port", speechPort)
                    it.callAttr("set_user_attachment_port", userAttachmentPort)
                    it.callAttr("set_sequence_execution_port", sequenceExecutionPort)
                    it.callAttr("set_automatic_task_port", automaticTaskPort)
                    val initialized = JSONObject(it.callAttr("identity_initialize", File(context.filesDir, "beichen").absolutePath,
                        MobileIdentitySecretStore(context), TimeZone.getDefault().id,
                        MobileIdentitySecretStore(context, "channels"), conversationTargetPort, deviceReadPort,
                        MobileProcessAdmission, phoneAlarmPort).toString())
                    MobileDiagnosticLog.capturePrivateSqliteStartup(initialized)
                    bridge = it
                }
            }
        }
        val result = JSONObject(module.callAttr(method, *arguments).toString())
        MobileDiagnosticLog.capture(result)
        if (method == "identity_initialize") MobileDiagnosticLog.capturePrivateSqliteStartup(result)
        MobileDiagnosticLog.record("call.end", "method=$method duration_ms=${android.os.SystemClock.elapsedRealtime() - started} ok=${result.optBoolean("ok", true)} error=${result.optString("error")}")
        if (method == "poll") result.optJSONArray("runs")?.let { runs ->
            for (index in 0 until runs.length().coerceAtMost(16)) {
                val run = runs.optJSONObject(index) ?: continue
                val reason = (run.opt("terminal_reason") as? String)?.let { " terminal_reason=$it" }.orEmpty()
                MobileDiagnosticLog.record("run.state", "id=${run.optString("run_id")} status=${run.optString("status")} error=${run.optString("failure_code")}$reason")
            }
        }
        if (!keepFailureReceipt && result.has("ok") && !result.optBoolean("ok")) {
            throw IllegalStateException(result.optString("message", result.optString("error", "$method failed")))
        }
        if (cleanupTicket != null && result.opt("ok") != false && result.opt("xingshi_handoff_cleanup_warning") is Boolean) {
            val cleanup = result.optJSONObject("xingshi_handoff_cleanup")?.let { JSONObject(it.toString()) }
            val warning = result.getBoolean("xingshi_handoff_cleanup_warning")
            main.post {
                if (!requestScopeFence.accepts(cleanupTicket)) return@post
                xingshiHandoffCleanup = cleanup
                xingshiHandoffCleanupWarning = warning
                if (foreground) observer?.invoke(snapshot())
            }
        }
        return result
    }

    fun initializeForScheduledAlarm() {
        check(Looper.myLooper() == Looper.getMainLooper())
        val alarm = MobileAutomaticTaskAlarm(context)
        automaticBootstrapScope = alarm.recoveryScope() ?: return
        if (alarm.needsRearm()) automaticRearmPending = true
        if (!identityInitialized && !identityBusy) initializeIdentity()
        else if (!identityBusy && !identityCheckPending) {
            automaticTaskPort.bindCurrentScope()
            if (!identityState.optBoolean("authenticated") || !identityState.optBoolean("formal_ready")) {
                alarm.deferUntilLogin(automaticBootstrapScope ?: return)
                clearAutomaticRequest()
                reportAutomaticBlock(MobileAutomaticTaskRecoveryNotifications.Reason.LOGIN)
            } else dispatchAutomaticAlarm()
        }
    }

    fun automaticExactAccessGranted(): Boolean = automaticTaskPort.exactAccessGranted()
    fun requestAutomaticExactAccess(activity: Activity) = automaticTaskPort.requestExactAccess(activity)

    private fun scrub(value: String, secrets: List<String> = listOf(config?.apiKey.orEmpty())): String {
        var safe = value
        for (secret in secrets.filter { it.isNotEmpty() }) safe = safe.replace(secret, "[${text(R.string.permission_hidden)}]")
        safe = safe.replace(Regex("(?i)(bearer\\s+)[^\\s]+"), "$1[${text(R.string.permission_hidden)}]")
        return safe
    }

    private fun text(resource: Int): String = context.getString(resource)

    companion object {
        private const val VOICE_WAKE_PERMISSION_REQUEST = 810
        private const val CONVERSATION_PAGE_SIZE = 100
        private const val MAX_VISIBLE_MESSAGE_CHARS = 32 * 1024
        private const val MAX_SEEN_RESPONSES = 2048
        private const val MAX_PENDING_DELIVERIES = 256
        private const val MAX_INTERACTION_IDS = 128
        private const val MAX_DELIVERY_POLLS = 8
        private const val DELIVERY_BATCH_SIZE = 16
        private var instance: HubOwner? = null
        fun get(context: Context): HubOwner = instance ?: HubOwner(context.applicationContext).also { instance = it }
        fun maintainWorkspaceIfRunning(complete: () -> Unit) {
            val active = instance
            if (active == null || !active.formalIdentityAvailable() || active.closing) complete()
            else active.workspaces.pulse(complete)
        }
        fun cancelWorkspaceMaintenanceIfRunning() { instance?.workspaces?.cancelBackgroundBatch() }
        internal fun failExistingScheduledAlarmRecovery(signal: MobileAutomaticTaskAlarm.Signal, code: String) {
            Handler(Looper.getMainLooper()).post { instance?.scheduledAlarmRecoveryFailed(signal, code) }
        }
    }
}

internal fun initializeYichenForScheduledAlarm(context: Context, signal: MobileAutomaticTaskAlarm.Signal, recovering: Boolean) {
    Handler(Looper.getMainLooper()).post {
        val current = if (recovering) MobileTaskExecutionService.isRecovering(signal.scopeDigest) &&
            MobileAutomaticTaskAlarm.recoveryCurrent(context, signal) else MobileAutomaticTaskAlarm.rearmCurrent(context, signal)
        if (current) HubOwner.get(context).initializeForScheduledAlarm()
    }
}

internal fun failYichenScheduledAlarmRecovery(signal: MobileAutomaticTaskAlarm.Signal, code: String) {
    HubOwner.failExistingScheduledAlarmRecovery(signal, code)
}

internal fun quickConversationHost(context: Context): QuickConversationHost = HubOwner.get(context).quickHost()

internal fun maintainYichenWorkspaceIfRunning(complete: () -> Unit) {
    Handler(Looper.getMainLooper()).post { HubOwner.maintainWorkspaceIfRunning(complete) }
}

internal fun cancelYichenWorkspaceMaintenance() {
    Handler(Looper.getMainLooper()).post { HubOwner.cancelWorkspaceMaintenanceIfRunning() }
}

private class IdentityPresentationContext(base: Context, private val directory: File) : ContextWrapper(base) {
    override fun getFilesDir(): File = directory
}
