#pragma once

#include "ManagedRuntime.h"

#include <atomic>
#include <cmath>
#include <cstdio>
#include <cwchar>

namespace liino {
constexpr wchar_t characterId[] = L"chr_0035_liino";
constexpr wchar_t actionId[] = L"item_shot_anim_lino_m_1";
constexpr char actionKey[] = "item_shot_anim_lino_m_1";
constexpr char voiceKey[] = "chr_0035_liino_chrbark_squad_01";
constexpr ULONGLONG stepTimeoutMs = 30000;

struct CycleProgress {
    float last = 0.f;
    bool pastMidpoint = false;

    bool Observe(float progress) {
        if (!std::isfinite(progress) || progress < 0.f) return false;
        const bool complete = progress >= 1.f || (pastMidpoint && last - progress > 0.5f);
        if (progress >= 0.5f) pastMidpoint = true;
        last = progress;
        return complete;
    }
};

using endfield::Result;

class Playback : public endfield::ManagedRuntime {
    void* gameInstance_ = nullptr;
    void* snapshotSystem_ = nullptr;
    void* squadManager_ = nullptr;
    void* entity_ = nullptr;
    void* voiceManager_ = nullptr;
    void* voiceConfig_ = nullptr;

    struct Target {
        void* instance = nullptr;
        void* snapshot = nullptr;
        void* entity = nullptr;
        uint32_t uid = 0;
    };

    std::atomic<bool> playing_{false};
    int32_t slot_ = -1;
    uint32_t uid_ = 0;
    ULONGLONG waitingUntil_ = 0;
    ULONGLONG stopDeadline_ = 0;
    CycleProgress progress_{};
    bool seenPlaying_ = false;
    bool stopRequested_ = false;

    static void Log(const char* message) {
        char line[200];
        std::snprintf(line, sizeof(line), "[ActionMod Probe] F8 %s\n", message);
        OutputDebugStringA(line);
    }

    bool ResolveClasses() {
        if (!currentThread_ || !currentThread_()) return false;
        if (gameInstance_) return true;
        constexpr const char* assembly = "Gameplay.Beyond.dll";
        auto instance = FindClass(assembly, "Beyond.Gameplay", "GameInstance");
        snapshotSystem_ = FindClass(assembly, "Beyond.Gameplay", "SnapshotSystem");
        squadManager_ = FindClass(assembly, "Beyond.Gameplay.Core", "SquadManager");
        entity_ = FindClass(assembly, "Beyond.Gameplay.Core", "Entity");
        voiceManager_ = FindClass(assembly, "Beyond.Gameplay.Audio", "VoiceManager");
        voiceConfig_ = FindClass(assembly, "Beyond.Gameplay.Audio", "NarrativeVoiceConfig");
        if (!instance || !snapshotSystem_ || !squadManager_ || !entity_ || !voiceManager_ || !voiceConfig_) return false;
        gameInstance_ = instance;
        return true;
    }

    enum class TargetStatus { Ready, Gone, Unavailable };

    TargetStatus CurrentTarget(Target& target, int32_t& slot, const char*& reason) {
        reason = "game metadata unavailable";
        if (!ResolveClasses()) return TargetStatus::Unavailable;
        const auto instance = Call(gameInstance_, 0x06003107, nullptr); // get_instance
        const auto player = Call(gameInstance_, 0x06003109, nullptr); // get_player
        reason = "game player unavailable";
        if (!instance.ok || !player.ok) return TargetStatus::Unavailable;
        if (!instance.value || !player.value) return TargetStatus::Gone;
        target.instance = instance.value;
        const auto playerClass = objectClass_(player.value);
        target.snapshot = Field(playerClass, player.value, "snapshotSystem");
        reason = "photo system unavailable";
        if (!target.snapshot || objectClass_(target.snapshot) != snapshotSystem_) return TargetStatus::Unavailable;
        bool inPhotoMode = false;
        if (!Read(Call(snapshotSystem_, 0x060064E2, target.snapshot), inPhotoMode)) return TargetStatus::Unavailable;
        reason = "open photo mode first";
        if (!inPhotoMode) return TargetStatus::Gone;

        reason = "current squad unavailable";
        const auto squad = Field(playerClass, player.value, "squadManager");
        if (!squad || objectClass_(squad) != squadManager_) return TargetStatus::Unavailable;
        int32_t slotCount = 0;
        if (!Read(Call(squadManager_, 0x06010E8D, squad), slotCount) || slotCount < 0 || slotCount > 32) {
            return TargetStatus::Unavailable;
        }
        const int32_t first = slot >= 0 ? slot : 0;
        const int32_t last = slot >= 0 && slot < slotCount ? slot + 1 : slotCount;
        int32_t match = -1;
        for (int32_t index = first; index < last; ++index) {
            void* arguments[]{&index};
            const auto member = Call(squadManager_, 0x06010E94, squad, arguments); // GetSlotInCurSquad(int)
            if (!member.ok) return TargetStatus::Unavailable;
            if (!member.value || !Equals(Field(objectClass_(member.value), member.value, "charId"), characterId)) continue;
            if (match >= 0) {
                reason = "Liino matched multiple squad slots";
                return TargetStatus::Unavailable;
            }
            match = index;
        }
        reason = "Liino is not in the current photo squad slot";
        if (match < 0) return TargetStatus::Gone;
        slot = match;
        void* argv[]{&slot};
        const auto entity = Call(snapshotSystem_, 0x06006542, target.snapshot, argv); // _GetMoveCharEntity
        reason = "Liino squad slot found, photo entity unavailable";
        if (!entity.ok) return TargetStatus::Unavailable;
        if (!entity.value) return TargetStatus::Gone;
        target.entity = entity.value;
        return Read(Call(entity_, 0x06015FB4, target.entity), target.uid) && target.uid != 0
            ? TargetStatus::Ready : TargetStatus::Unavailable;
    }

    void* VoiceManager(const Target& target) const {
        const auto manager = Field(gameInstance_, target.instance, "voiceManager");
        return manager && objectClass_(manager) == voiceManager_ ? manager : nullptr;
    }

    void SpeakOnce(const Target& target) const {
        const auto manager = VoiceManager(target);
        const auto config = Field(voiceConfig_, nullptr, "CHAR_PROFILE_INFO_CONFIG");
        const auto identifier = newString_(voiceKey);
        if (!manager || !config || objectClass_(config) != voiceConfig_ || !identifier) {
            Log("voice context unavailable");
            return;
        }
        void* argv[]{identifier, target.entity, config};
        uint32_t handle = 0;
        const auto result = Call(voiceManager_, 0x0600B7C2, manager, argv); // SpeakNarrative(string, Entity, config)
        Log(Read(result, handle) && handle != 0 ? "voice accepted once" : "voice rejected");
    }

    bool Stop(const Target& target, int32_t slot) {
        void* argv[]{&slot};
        if (!stopRequested_) {
            stopRequested_ = true;
            if (!Call(snapshotSystem_, 0x060064C2, target.snapshot, argv).ok) Log("photo stop call failed");
        }
        bool stillPlaying = true;
        return Read(Call(snapshotSystem_, 0x060064CD, target.snapshot, argv), stillPlaying) && !stillPlaying;
    }

public:
    bool IsPlaying() const { return playing_; }

    void Start() {
        if (playing_) return;
        Target target;
        int32_t slot = -1;
        const char* reason = nullptr;
        if (CurrentTarget(target, slot, reason) != TargetStatus::Ready) {
            Log(reason);
            return;
        }
        bool busy = false;
        void* slotArgument[]{&slot};
        if (!Read(Call(snapshotSystem_, 0x060064CD, target.snapshot, slotArgument), busy) || busy) {
            Log("photo slot is busy or unavailable");
            return;
        }
        const auto id = newString_(actionKey);
        if (!id || !VoiceManager(target) || !Field(voiceConfig_, nullptr, "CHAR_PROFILE_INFO_CONFIG")) {
            Log("action or archive voice context unavailable");
            return;
        }
        void* entryArgs[]{id};
        if (!Call(snapshotSystem_, 0x060064B3, target.snapshot, entryArgs).value) {
            Log("photo action missing from the game catalog");
            return;
        }
        void* playArgs[]{&slot, id};
        if (!Call(snapshotSystem_, 0x060064B4, target.snapshot, playArgs).ok) {
            Log("photo action rejected");
            return;
        }
        slot_ = slot;
        uid_ = target.uid;
        waitingUntil_ = GetTickCount64() + 1500;
        stopDeadline_ = GetTickCount64() + stepTimeoutMs;
        seenPlaying_ = false;
        progress_ = {};
        stopRequested_ = false;
        playing_ = true;
        char line[100];
        std::snprintf(line, sizeof(line), "photo action requested slot=%d uid=%u", slot_, uid_);
        Log(line);
    }

    bool Update(bool cancel) {
        if (!playing_) return true;
        Target target;
        const char* reason = nullptr;
        const auto state = CurrentTarget(target, slot_, reason);
        if (state == TargetStatus::Unavailable) return false;
        if (state == TargetStatus::Gone || target.uid != uid_) {
            playing_ = false;
            Log("photo target left");
            return true;
        }
        void* argv[]{&slot_};
        const auto id = Call(snapshotSystem_, 0x060064CE, target.snapshot, argv); // GetPlayingActionId
        if (!id.ok) return false;
        if (!Equals(id.value, actionId)) {
            if (seenPlaying_ || (id.value && stringLength_(id.value) > 0) || GetTickCount64() >= waitingUntil_) {
                playing_ = false;
                Log("photo action ended or replaced");
                return true;
            }
            return false;
        }
        if (cancel || stopRequested_ || GetTickCount64() >= stopDeadline_) {
            if (!Stop(target, slot_)) return false;
            playing_ = false;
            Log(cancel ? "photo action restored on disable" : "photo action stopped");
            return true;
        }
        if (!seenPlaying_) {
            seenPlaying_ = true;
            SpeakOnce(target);
        }
        float progress = 0.f;
        const bool completed = Read(Call(snapshotSystem_, 0x060064C6, target.snapshot, argv), progress) &&
            progress_.Observe(progress);
        if (!completed || !Stop(target, slot_)) return false;
        playing_ = false;
        Log("first photo cycle complete; action stopped");
        return true;
    }
};
}
