#include "applepie_endfield_adapters.h"

#include <atomic>
#include <cstdio>

#include "LiinoPlayback.h"
#include "SkeletonStages.h"

namespace {
using GameUpdate = applepie::endfield::GameAppUpdate<1>;
using PhotoAction = applepie::NativeHook<2, int32_t(*)(void*, int32_t, void*, void*)>;
using NarrativeVoice = applepie::NativeHook<3, uint32_t(*)(void*, void*, uint64_t, void*, void*)>;
constexpr uint32_t gameAssemblyTimestamp = 0x6AF5EE80;
constexpr uint32_t gameAssemblyImageSize = 0x11B39000;
constexpr uintptr_t gameUpdateRva = 0x04745920;
constexpr uintptr_t photoActionRva = 0x083D1764;
constexpr uintptr_t narrativeVoiceRva = 0x05A43DC0;
constexpr ULONGLONG captureTimeoutMs = 60000;
constexpr bool bindLiinoPlaybackToF8 = false;

applepie::Client client;
APH_RuntimeApi runtime{};
APH_WindowApi windows{};
APH_Route keyRoute = 0;
HWND keyWindow = nullptr;
std::atomic<ULONGLONG> keyTick{0};
uint64_t lastRequest=0;
uint64_t lastTrialRequest=0;
bool trialBound=false;
constexpr auto trialPath=ACTIONMOD_CAPTURE_DIR L"/IK.request";
ULONGLONG nextPoll=0;
APH_Result runtimeService = APH_E_UNAVAILABLE;
applepie::Subscription updateSubscription;
applepie::Subscription cleanupSubscription;
liino::Playback playback;
bool playbackBound = false;
std::atomic<bool> cleanupRequested{false};
std::atomic<DWORD> playbackThread{0};
thread_local bool onGameThreadForCleanup = false;
std::atomic<bool> initializing{false};
std::atomic<bool> photoTraceReady{false};
std::atomic<bool> voiceTraceReady{false};
std::atomic<uint64_t> activeEpoch{0};
int32_t (*stringLength)(void*) = nullptr;
const wchar_t* (*stringChars)(void*) = nullptr;

// Capture is armed and consumed on the verified foreground GameApp thread.
struct InputState {
    uint64_t epoch = 0;
    ULONGLONG photoDeadline = 0;
    ULONGLONG voiceDeadline = 0;
    bool photoWasDown = true;
    bool voiceWasDown = true;
    bool f8WasDown = true;
};

thread_local InputState input;

bool CaptureIsArmed(ULONGLONG deadline) {
    return deadline && input.epoch == activeEpoch && GetTickCount64() < deadline;
}

const char* RuntimeState(uint32_t state) {
    switch (state) {
    case APH_RUNTIME_WAITING: return "Waiting";
    case APH_RUNTIME_LIVE: return "Live";
    case APH_RUNTIME_STOPPING: return "Stopping";
    case APH_RUNTIME_DEAD: return "Dead";
    default: return "Unknown";
    }
}

void LogEpoch(const char* event, APH_Owner owner, uint64_t epoch) {
    char line[192];
    std::snprintf(line, sizeof(line), "[ActionMod Probe] %s owner=%llu epoch=%llu\n",
                  event, owner, epoch);
    OutputDebugStringA(line);
}

void LogRuntime(uint64_t epoch) {
    APH_RuntimeSnapshot snapshot{};
    const APH_Result result = runtimeService == APH_OK
        ? runtime.snapshot(sizeof(snapshot), &snapshot)
        : runtimeService;
    char line[384];
    if (result != APH_OK) {
        std::snprintf(line, sizeof(line),
                      "[ActionMod Probe] Runtime unavailable epoch=%llu result=%d (%s)\n",
                      epoch, result, APH_ResultName(result));
    } else {
        std::snprintf(line, sizeof(line),
                      "[ActionMod Probe] Runtime epoch=%llu state=%s runtime_epoch=%llu "
                      "target_generation=%llu target_identity=%llu target_ready=%u "
                      "verified_thread=%u source=%llu\n",
                      epoch, RuntimeState(snapshot.state), snapshot.runtime_epoch,
                      snapshot.target_generation, snapshot.target_identity, snapshot.target_ready,
                      snapshot.verified_thread, snapshot.source);
    }
    OutputDebugStringA(line);
}

bool Pressed(int key, bool foreground, bool& wasDown) {
    const bool down = (GetAsyncKeyState(key) & 0x8000) != 0;
    const bool pressed = foreground && down && !wasDown;
    wasDown = !foreground || down;
    return pressed;
}

// Observe short taps too. Never suppress or post input to the game.
void APH_CALL OnKey(APH_Owner, const APH_WindowEvent* e, void*) {
    if (e->phase == APH_WINDOW_BEFORE && e->message == WM_KEYDOWN && e->wparam == VK_F8 &&
        !(e->lparam & (1LL << 30)) && e->access.activation_epoch == activeEpoch &&
        reinterpret_cast<HWND>(e->window) == GetForegroundWindow()) keyTick = GetTickCount64();
}

APH_Result DetachKeys(APH_Owner owner) {
    if (keyRoute) {
        const auto result = windows.unsubscribe(owner, keyRoute);
        if (result != APH_OK && result != APH_E_STALE) return result == APH_E_BUSY ? APH_PENDING : result;
    }
    keyRoute = 0;
    keyWindow = nullptr;
    keyTick = 0;
    return APH_OK;
}

// An empty F8.request can only start a passive capture. The separate
// IK.request is one-shot and needs a matching receipt from this process.
uint64_t RequestTime(bool trial=false) {
    WIN32_FILE_ATTRIBUTE_DATA info{};
    if (!GetFileAttributesExW(trial ? trialPath : ACTIONMOD_CAPTURE_DIR L"/F8.request", GetFileExInfoStandard, &info) ||
        (trial ? info.nFileSizeLow>=1023 || !info.nFileSizeLow : info.nFileSizeLow!=0) || info.nFileSizeHigh ||
        (info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY|FILE_ATTRIBUTE_REPARSE_POINT))) return 0;
    return (uint64_t(info.ftLastWriteTime.dwHighDateTime)<<32) | info.ftLastWriteTime.dwLowDateTime;
}

template<size_t N> bool CopyIdentifier(void* managedString, char (&id)[N]) {
    if (!managedString || !stringLength || !stringChars) return false;
    const auto length = stringLength(managedString);
    if (length <= 0 || static_cast<size_t>(length) >= N) return false;
    const wchar_t* chars = stringChars(managedString);
    if (!chars) return false;
    for (int32_t i = 0; i < length; ++i) {
        const wchar_t ch = chars[i];
        if (!((ch >= L'a' && ch <= L'z') || (ch >= L'A' && ch <= L'Z') ||
              (ch >= L'0' && ch <= L'9') || ch == L'_' || ch == L'-' || ch == L'.' || ch == L'/')) {
            return false;
        }
        id[i] = static_cast<char>(ch);
    }
    id[length] = '\0';
    return true;
}

int32_t ObservePhotoAction(void* self, int32_t slot, void* action, void* method) {
    char id[160];
    const bool capture = CaptureIsArmed(input.photoDeadline) && CopyIdentifier(action, id);
    if (capture) input.photoDeadline = 0;
    const int32_t result = PhotoAction::Original(self, slot, action, method);
    if (capture) {
        char line[260];
        std::snprintf(line, sizeof(line), "[ActionMod Probe] photo action ID=%s slot=%d result=%d epoch=%llu\n",
                      id, slot, result, input.epoch);
        OutputDebugStringA(line);
    }
    return result;
}

uint32_t ObserveNarrativeVoice(void* self, void* voice, uint64_t audioObject, void* config, void* method) {
    char id[160];
    const bool capture = CaptureIsArmed(input.voiceDeadline) && CopyIdentifier(voice, id);
    if (capture) input.voiceDeadline = 0;
    const uint32_t result = NarrativeVoice::Original(self, voice, audioObject, config, method);
    if (capture) {
        char line[260];
        std::snprintf(line, sizeof(line), "[ActionMod Probe] narrative voice ID=%s handle=%u epoch=%llu\n",
                      id, result, input.epoch);
        OutputDebugStringA(line);
    }
    return result;
}

APH_Result APH_CALL OnGameUpdate(APH_Owner owner, const APH_SharedEvent* event, void*) {
    if (skeleton::stages::probe.Session().Stopping()) return APH_CONTINUE;
    if (event->phase == APH_BEFORE) {
        skeleton::stages::probe.Stage(event->activation_epoch, "GameApp.Update.before");
        return APH_CONTINUE;
    }
    DWORD process = 0;
    const auto window = GetForegroundWindow();
    const DWORD windowThread = GetWindowThreadProcessId(window, &process);
    const bool foreground = process == GetCurrentProcessId() && windowThread == GetCurrentThreadId();
    if (input.epoch != event->activation_epoch) {
        input = {};
        input.epoch = event->activation_epoch;
    }
    if (playbackBound && playbackThread == GetCurrentThreadId() && playback.IsPlaying()) playback.Update(false);
    if (Pressed(VK_F7, foreground, input.photoWasDown)) {
        if (photoTraceReady) input.photoDeadline = GetTickCount64() + captureTimeoutMs;
        LogEpoch(photoTraceReady ? "F7 armed: select one photo action" : "F7 photo observer unavailable",
                 owner, event->activation_epoch);
    }
    if (Pressed(VK_F9, foreground, input.voiceWasDown)) {
        if (voiceTraceReady) input.voiceDeadline = GetTickCount64() + captureTimeoutMs;
        LogEpoch(voiceTraceReady ? "F9 armed: select one archive voice" : "F9 voice observer unavailable",
                 owner, event->activation_epoch);
    }
    if (foreground && windows.subscribe && keyWindow != window && DetachKeys(owner) == APH_OK) {
        keyWindow = window;
        const APH_WindowRequest request{sizeof(request), APH_RECOVERY_READ_ONLY,
            reinterpret_cast<uint64_t>(window), OnKey, nullptr};
        windows.subscribe(owner, &request, &keyRoute);
    }
    const auto tap = keyTick.exchange(0);
    const bool pressedF8 = Pressed(VK_F8, foreground, input.f8WasDown) ||
        (foreground && tap && GetTickCount64() - tap < 350);
    if constexpr (bindLiinoPlaybackToF8) {
        if (pressedF8) {
            if (!playbackBound) {
                LogEpoch("F8 playback unavailable: client exports or cleanup observer missing", owner, event->activation_epoch);
            } else if (!playback.IsPlaying()) {
                playbackThread = GetCurrentThreadId();
                playback.Start();
            } else {
                LogEpoch("F8 ignored: previous playback still active", owner, event->activation_epoch);
            }
        }
    }
    auto& probe = skeleton::stages::probe;
    uint64_t request=0;
    skeleton::trial::Request trial{};
    if (skeleton::stages::bound && !probe.Capturing(event->activation_epoch) && GetTickCount64()>=nextPoll) {
        nextPoll=GetTickCount64()+750;
        const auto time=RequestTime();
        if (time && time>lastRequest && probe.HasPlayer()) request=time;
        const auto armTime=RequestTime(true);
        if (armTime && armTime>lastTrialRequest) {
            lastTrialRequest=armTime;
            if (trialBound && !pressedF8 && !request && foreground && probe.HasPlayer())
                trial=skeleton::trial::ReadRequest(trialPath);
        }
    }
    const bool captureSkeleton = (pressedF8 || request || trial.mode) && !bindLiinoPlaybackToF8;
    const auto previous = probe.CaptureId();
    if (captureSkeleton) probe.Coverage(trialBound && skeleton::stages::Coverage());
    const auto* args=static_cast<const APH_EfVoid*>(event->payload);
    probe.Update(event->activation_epoch, captureSkeleton, skeleton::stages::bound,pressedF8,foreground,
                 trial,args ? args->self : nullptr);
    if (probe.CaptureId() != previous) {
        if (request) lastRequest=request;
        probe.Log("trigger|%llu|%s\n",probe.CaptureId(),pressedF8 ? "F8" : trial.mode ? "local-trial" : "local-read-only");
        skeleton::stages::LogStatus(true);
        APH_RuntimeSnapshot state{};
        const auto result = runtimeService == APH_OK ? runtime.snapshot(sizeof(state), &state) : runtimeService;
        probe.Log("runtime|%llu|%d|%s|%llu|%llu|%llu|%u|%u|%llu\n", probe.CaptureId(), result,
                  RuntimeState(state.state), state.runtime_epoch, state.target_generation, state.target_identity,
                  state.target_ready, state.verified_thread, state.source);
    }
    return APH_CONTINUE;
}

APH_Result APH_CALL OnCleanupUpdate(APH_Owner, const APH_SharedEvent*, void*) {
    auto& session=skeleton::stages::probe.Session();
    if (session.Stopping()) return APH_CONTINUE;
    session.Checkpoint(cleanupRequested);
    if (cleanupRequested && playback.IsPlaying() && playbackThread == GetCurrentThreadId()) {
        onGameThreadForCleanup = true;
        client.Checkpoint();
        onGameThreadForCleanup = false;
    }
    return APH_CONTINUE;
}

APH_NativeProc FindGameFunction(HMODULE assembly, uintptr_t rva) {
    const auto address = reinterpret_cast<uintptr_t>(assembly) + rva;
    const auto target = reinterpret_cast<APH_NativeProc>(address);
    uint32_t timestamp = 0, imageSize = 0;
    MEMORY_BASIC_INFORMATION region{};
    if (!VirtualQuery(reinterpret_cast<const void*>(address), &region, sizeof(region)) ||
        region.AllocationBase != assembly || region.State != MEM_COMMIT ||
        (region.Protect & (PAGE_GUARD | PAGE_NOACCESS)) ||
        !(region.Protect & (PAGE_EXECUTE | PAGE_EXECUTE_READ | PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY)) ||
        !APH_ModuleBuild(target, &timestamp, &imageSize) ||
        timestamp != gameAssemblyTimestamp || imageSize != gameAssemblyImageSize) {
        return nullptr;
    }
    return target;
}

void LogHookStatus(APH_Result result) {
    char line[192];
    std::snprintf(line, sizeof(line), "[ActionMod Probe] GameApp.Update observer result=%d (%s)%s\n",
                  result, APH_ResultName(result), result == APH_OK && !bindLiinoPlaybackToF8 ? " F8 skeleton capture" : "");
    OutputDebugStringA(line);
}

bool AwaitingObserver(APH_Result result) {
    return result == APH_PENDING || result == APH_E_BUSY;
}

APH_Result RequestObservers(HMODULE assembly) {
    const auto target = assembly ? FindGameFunction(assembly, gameUpdateRva) : nullptr;
    if (!target) {
        return assembly ? APH_E_BUILD : APH_E_UNAVAILABLE;
    }
    const APH_Result requested = GameUpdate::Request(client, 1, reinterpret_cast<GameUpdate::Function>(target));
    if (requested < 0) {
        return requested;
    }
    playbackBound = playback.Bind(assembly);
    skeleton::stages::Request(client, assembly, activeEpoch, FindGameFunction);
    if (!stringLength) stringLength = reinterpret_cast<decltype(stringLength)>(GetProcAddress(assembly, "il2cpp_string_length"));
    if (!stringChars) stringChars = reinterpret_cast<decltype(stringChars)>(GetProcAddress(assembly, "il2cpp_string_chars"));
    if (stringLength && stringChars) {
        if (const auto action = FindGameFunction(assembly, photoActionRva)) {
            PhotoAction::Request(client, 2, reinterpret_cast<PhotoAction::Function>(action), ObservePhotoAction,
                                 "i32(self*,i32,Il2CppString*,MethodInfo*)", "ActionMod.SnapshotSystem.PlayAction");
        }
        if (const auto voice = FindGameFunction(assembly, narrativeVoiceRva)) {
            NarrativeVoice::Request(client, 3, reinterpret_cast<NarrativeVoice::Function>(voice), ObserveNarrativeVoice,
                                    "u32(self*,Il2CppString*,u64,NarrativeVoiceConfig*,MethodInfo*)",
                                    "ActionMod.VoiceManager.SpeakNarrative");
        }
    }
    return APH_PENDING;
}

void StartupReport(uint64_t epoch, APH_Result result) {
    const auto file = CreateFileW(ACTIONMOD_CAPTURE_DIR L"/startup.log", FILE_APPEND_DATA, FILE_SHARE_READ,
                                  nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) return;
    char line[240];
    DWORD written = 0;
    const auto append = [&] { WriteFile(file, line, static_cast<DWORD>(std::strlen(line)), &written, nullptr); };
    std::snprintf(line, sizeof(line), "0.0.17|pid=%lu|epoch=%llu|GameApp.Update=%d|bound=%d\n",
                  GetCurrentProcessId(), epoch, result, skeleton::stages::bound);
    append();
    std::snprintf(line,sizeof(line),"trial-support|%d|keyboard=passive\n",trialBound);
    append();
    const auto report = [&](const auto& sites) {
        for (const auto& site : sites) {
            std::snprintf(line, sizeof(line), "observer|%s|%d\n", site.name, site.status);
            append();
        }
    };
    report(skeleton::stages::sites);
    report(skeleton::stages::engine);
    CloseHandle(file);
}

DWORD WINAPI InitializeObserver(void* argument) {
    const auto epoch = static_cast<uint64_t>(reinterpret_cast<uintptr_t>(argument));
    // CoreReady can precede GameAssembly. This worker only waits for module
    // availability and hook registration. It never touches animation jobs.
    const auto moduleDeadline = GetTickCount64() + 8000;
    auto assembly = GetModuleHandleW(L"GameAssembly.dll");
    while (!assembly && activeEpoch == epoch && GetTickCount64() < moduleDeadline) {
        Sleep(25);
        assembly = GetModuleHandleW(L"GameAssembly.dll");
    }
    if (activeEpoch != epoch) { initializing = false; return 0; }
    const ULONGLONG deadline = GetTickCount64() + 8000;
    APH_Result result = RequestObservers(assembly);
    APH_Result photoResult = PhotoAction::handle() ? APH_PENDING : APH_E_UNAVAILABLE;
    APH_Result voiceResult = NarrativeVoice::handle() ? APH_PENDING : APH_E_UNAVAILABLE;
    bool skeletonPending = skeleton::stages::bound;
    while (AwaitingObserver(result) || AwaitingObserver(photoResult) || AwaitingObserver(voiceResult) || skeletonPending) {
        APH_OwnerStatus status{};
        if (client.Status(status) != APH_OK || status.state != APH_OWNER_ENABLING ||
            status.activation_epoch != epoch) {
            initializing = false;
            return 0;
        }
        if (AwaitingObserver(result)) {
            result = GameUpdate::Advance();
            if (result == APH_OK) {
                if (!cleanupSubscription.handle()) {
                    const bool cleanup = GameUpdate::Listen(cleanupSubscription, OnCleanupUpdate, nullptr,
                                                         APH_AFTER, APH_MODULE_OBSERVER) == APH_OK;
                    playbackBound = playbackBound && cleanup;
                }
                result = GameUpdate::Listen(updateSubscription, OnGameUpdate, nullptr, APH_BEFORE | APH_AFTER);
            }
        }
        if (AwaitingObserver(photoResult)) photoResult = PhotoAction::Advance();
        if (AwaitingObserver(voiceResult)) voiceResult = NarrativeVoice::Advance();
        if (skeletonPending) skeletonPending = skeleton::stages::Advance();
        if (GetTickCount64() >= deadline) {
            if (AwaitingObserver(result)) result = APH_E_UNAVAILABLE;
            if (AwaitingObserver(photoResult)) photoResult = APH_E_UNAVAILABLE;
            if (AwaitingObserver(voiceResult)) voiceResult = APH_E_UNAVAILABLE;
            break;
        }
        Sleep(5);
    }
    trialBound=result==APH_OK && cleanupSubscription.handle() && skeleton::stages::ObserveLife(client);
    photoTraceReady = photoResult == APH_OK;
    voiceTraceReady = voiceResult == APH_OK;
    char line[192];
    std::snprintf(line, sizeof(line), "[ActionMod Probe] Resource observers photo=%d voice=%d epoch=%llu\n",
                  photoResult, voiceResult, epoch);
    OutputDebugStringA(line);
    skeleton::stages::LogStatus();
    LogHookStatus(result);
    StartupReport(epoch, result);
    // Runtime snapshots remain useful when the optional input observer is unavailable.
    client.CompleteEnable(epoch, APH_OK);
    initializing = false;
    return 0;
}

void APH_CALL Disabling(APH_Owner owner, uint64_t epoch, void*) {
    activeEpoch = 0;
    cleanupRequested = true;
    LogEpoch("Disabling", owner, epoch);
}

APH_Result APH_CALL Restore(APH_Owner owner, const APH_Cleanup* cleanup, void*) {
    if (initializing) return APH_PENDING;
    const auto undo=skeleton::stages::probe.Session().Cleanup(cleanup);
    if (undo!=APH_OK || cleanup->reason!=APH_CLEANUP_DISABLE) return undo;
    if (playback.IsPlaying() && (!onGameThreadForCleanup || !playback.Update(true))) return APH_PENDING;
    const auto closed = updateSubscription.Close();
    if (closed != APH_OK) return closed == APH_E_BUSY ? APH_PENDING : closed;
    const auto keys = DetachKeys(owner);
    if (keys != APH_OK) return keys;
    const auto skeletonClosed = skeleton::stages::Close();
    if (skeletonClosed != APH_OK) return skeletonClosed;
    cleanupRequested = false;
    LogEpoch("Restore", owner, cleanup->access.activation_epoch);
    return APH_OK;
}
} // namespace

extern "C" __declspec(dllexport) const APH_Manifest APH_PluginManifest{
    sizeof(APH_Manifest), APH_ABI_MAJOR, APH_ABI_MINOR, APH_ARCH_X64,
    APH_PLUGIN_LIFECYCLE | APH_PLUGIN_LATE_LOAD | APH_PLUGIN_MODULE_OBSERVER,
    APH_CAP_CORE, APH_CAP_HOOKS,
    "actionmod.probe", "ActionMod Probe"
};

extern "C" __declspec(dllexport) const APH_PluginInfoData APH_PluginInfo{
    sizeof(APH_PluginInfoData), 1, APH_VERSION(0, 0, 17), 0, 0, {}
};

extern "C" __declspec(dllexport) APH_Result APH_CALL APH_Attach(const APH_AttachArgs* args) {
    const APH_Result attached = client.Attach(args);
    if (attached != APH_OK) return attached;

    const APH_LifecycleDesc lifecycle{sizeof(lifecycle), 20000, Disabling, Restore, nullptr};
    const APH_Result registered = client.RegisterLifecycle(lifecycle);
    if (registered != APH_OK) return registered;

    runtimeService = client.Service(runtime);
    if (client.Service(windows) != APH_OK) windows = {};
    LogEpoch("Attach", client.owner(), 0);
    return APH_OK;
}

extern "C" __declspec(dllexport) APH_Result APH_CALL APH_Enable(APH_Owner owner, uint64_t epoch) {
    if (!owner || owner != client.owner() || !epoch) return APH_E_ARGUMENT;
    activeEpoch = epoch;
    lastRequest=RequestTime();
    lastTrialRequest=RequestTime(true);
    trialBound=false;
    nextPoll=0;
    LogEpoch("Enable", owner, epoch);
    LogRuntime(epoch);
    if (!GetModuleHandleW(L"UnityPlayer.dll") && !GetModuleHandleW(L"Endfield.exe")) return APH_OK;
    initializing = true;
    const HANDLE worker = CreateThread(nullptr, 0, InitializeObserver,
                                       reinterpret_cast<void*>(static_cast<uintptr_t>(epoch)), 0, nullptr);
    if (!worker) {
        initializing = false;
        LogHookStatus(APH_E_UNAVAILABLE);
        return APH_OK;
    }
    CloseHandle(worker);
    return APH_PENDING;
}
