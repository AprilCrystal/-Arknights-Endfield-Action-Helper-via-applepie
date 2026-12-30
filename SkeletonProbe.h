#pragma once

#include "ManagedRuntime.h"
#include "MorphTrace.h"
#include "PoseDrive.h"
#include "LiveArm.h"
#include "Torso.h"
#include "PoseChannel.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <cstdio>
#include <string>
#include <vector>

namespace skeleton {
struct BoneDefinition {
    int32_t humanId;
    const char* role;
    const char* fallback;
};

inline constexpr BoneDefinition rightArm[]{
    {12, "RightShoulder", "Bip001_R_Clavicle"},
    {14, "RightUpperArm", "Bip001_R_UpperArm"},
    {16, "RightLowerArm", "Bip001_R_Forearm"},
    {18, "RightHand", "Bip001_R_Hand"},
};

struct Node {
    int32_t id;
    int32_t parent;
    int32_t child;
    std::string name;
    bool operator==(const Node& rhs) const {
        return id == rhs.id && parent == rhs.parent && child == rhs.child && name == rhs.name;
    }
};

inline bool IsAncestor(const std::vector<Node>& nodes, int32_t ancestor, int32_t index) {
    if (ancestor < 0 || index < 0 || ancestor == index ||
        static_cast<size_t>(index) >= nodes.size() || static_cast<size_t>(ancestor) >= nodes.size()) return false;
    while (nodes[index].parent >= 0) {
        if (nodes[index].parent >= index) return false;
        index = nodes[index].parent;
        if (index == ancestor) return true;
    }
    return false;
}

inline bool ValidArm(const std::vector<Node>& nodes, const std::array<int32_t, 4>& slots) {
    return IsAncestor(nodes, slots[1], slots[2]) && IsAncestor(nodes, slots[2], slots[3]) &&
           (slots[0] < 0 || IsAncestor(nodes, slots[0], slots[1]));
}

inline int32_t UniqueBoneName(const std::vector<Node>& nodes, const char* name) {
    int32_t found = -1;
    for (size_t i = 0; i < nodes.size(); ++i) {
        if (nodes[i].name != name) continue;
        if (found >= 0) return -1;
        found = static_cast<int32_t>(i);
    }
    return found;
}

struct MasterJob {
    bool known = false;
    JobIdentity identity{};
};

class Probe : public endfield::ManagedRuntime, public CaptureLog {
#ifdef ACTIONMOD_OFFLINE
    friend struct OfflineTrace;
    friend struct OfflineSequence;
#endif
    struct Actor {
        uint32_t uid = 0;
        int32_t animatorId = 0, avatarId = 0, rootId = 0;
        bool operator==(const Actor& b) const {
            return uid == b.uid && animatorId == b.animatorId && avatarId == b.avatarId && rootId == b.rootId;
        }
    } actor_;

    struct Target {
        Actor actor;
        void* entity = nullptr;
        void* animatorComponent = nullptr;
        void* animator = nullptr;
        void* root = nullptr;
    };

    void* controller_ = nullptr;
    void* entity_ = nullptr;
    void* complexAnimator_ = nullptr;
    void* smc_ = nullptr;
    void* jobHandle_ = nullptr;
    void* component_ = nullptr;
    void* object_ = nullptr;
    void* animator_ = nullptr;
    void* transform_ = nullptr;
    void* time_ = nullptr;
    uint32_t (*arrayHeaderSize_)() = nullptr;
    uint32_t (*arrayLength_)(void*) = nullptr;
    int32_t (*classRank_)(void*) = nullptr;
    void* (*elementClass_)(void*) = nullptr;
    const char* (*className_)(void*) = nullptr;
    std::vector<Node> topology_;
    std::array<BonePath, 4> bones_{};
    BodyPose::Paths humanPaths_{};
    std::atomic<DWORD> thread_{0};
    uint64_t epoch_ = 0, capture_ = 0;
    uint32_t generation_ = 0, sequence_ = 0;
    int32_t endFrame_ = 0, nextScanFrame_ = 0;
    bool active_ = false, armReady_ = false, full_ = false;
    void* skinned_ = nullptr;
    void* mesh_ = nullptr;
    void* (*classType_)(void*) = nullptr;
    void* (*typeObject_)(void*) = nullptr;
    bool nativeReady_ = false;
    TraceTarget traceTarget_{};
    MorphTrace morphTrace_;
    uint64_t nextRun_ = 0;
    MasterJob jobAtUpdateStart_{};
    FenceTicket completeScope_{};
    bool morphScope_ = false, crossFrame_ = false, crossKnown_ = false;
    bool mapAnnounced_ = false;
    int32_t currentFrame_ = -1, lastFrame_ = -1;
    uint32_t lastDrops_ = 0;
    uint32_t lastDirect_ = 0;
    uint32_t skinSequence_ = 0;
    int64_t spanOrigin_=0;
    uint32_t mapRevision_ = 0;
    ik::Drive preview_{};
    ik::Control input_{};
    int32_t previewFrame_=-1, previewDone_=-1;
    bool manual_=false, keyboard_=false;
    int64_t lastPreview_=0, frequency_=0;
    bool rigPublished_=false;
    JobIdentity blocked_{};
    std::vector<BufferKey> buffers_;
    trial::Sequence test_{};
    PoseChannel channel_{};
    trial::LiveArm live_{};
    void* gameInstance_=nullptr;
    bool humanoidArm_=false;
    bool testCovered_=false,foreground_=false;
    size_t mappedCount_=0,validCount_=0;
    int32_t ancestors_=-1;
    uint64_t mapKey_=0;
    struct ControlSample {
        uint32_t key=0,revision=0;
        uint64_t run=0;
        int32_t frame=-1;
        int64_t read=0;
        ArmSlots ordinals=emptyArmSlots;
    } controls_{};

    void ResetBindings(bool keepTree = false) {
        controls_={};
        traceTarget_ = {};
        rigPublished_=false;
        preview_.Clear();
        manual_=false;
        previewFrame_=previewDone_=-1;
        lastPreview_=0;
        traceTarget_.stamp = {capture_, 0, currentFrame_, generation_};
        morphTrace_.Target(traceTarget_);
        completeScope_ = {};
        morphScope_ = false;
        mapAnnounced_ = false;
        humanoidArm_=false;
        mappedCount_=validCount_=mapKey_=0;
        ancestors_=-1;
        crossKnown_ = false;
        if (!keepTree) topology_.clear();
        ancestorIds_.clear();
        armReady_ = false;
        bones_ = {};
        humanPaths_ = {};
        nextScanFrame_ = 0;
        full_ = true;
    }

    bool ResolveClasses() {
        if (!currentThread_ || !currentThread_()) return false;
        if (controller_) return true;
        constexpr auto gameplay = "Gameplay.Beyond.dll";
        constexpr auto unity = "UnityEngine.CoreModule.dll";
        const auto controller = FindClass(gameplay, "Beyond.Gameplay.Core", "PlayerController");
        entity_ = FindClass(gameplay, "Beyond.Gameplay.Core", "Entity");
        complexAnimator_ = FindClass(gameplay, "Beyond.Gameplay.View", "ComplexAnimatorComponent");
        smc_ = FindClass(gameplay, "Beyond.Gameplay.Core", "SkeletalMorphCore");
        jobHandle_ = FindClass(unity, "Unity.Jobs", "JobHandle");
        skinned_ = FindClass(unity, "UnityEngine", "SkinnedMeshRenderer");
        mesh_ = FindClass(unity, "UnityEngine", "Mesh");
        object_ = FindClass(unity, "UnityEngine", "Object");
        transform_ = FindClass(unity, "UnityEngine", "Transform");
        component_ = FindClass(unity, "UnityEngine", "Component");
        time_ = FindClass(unity, "UnityEngine", "Time");
        animator_ = FindClass("UnityEngine.AnimationModule.dll", "UnityEngine", "Animator");
        if (!controller || !entity_ || !complexAnimator_ || !smc_ || !object_ || !transform_ || !component_ || !animator_ || !time_)
            return false;
        controller_ = controller;
        gameInstance_=FindClass(gameplay,"Beyond.Gameplay","GameInstance");
        return true;
    }

    int32_t ObjectId(void* object) const {
        if (!object) return 0;
        void* arguments[]{object};
        bool alive = false;
        int32_t id = 0;
        return Read(Call(object_, 0x06001175, nullptr, arguments), alive) && alive &&
               Read(Call(object_, 0x06001172, object), id) ? id : 0;
    }

    std::string Name(void* str) const {
        if (!str) return {};
        const int32_t length = stringLength_(str);
        if (length < 1 || length > 160) return {};
        const auto chars = stringChars_(str);
        if (!chars) return {};
        char bytes[481];
        const int count = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, chars, length, bytes, sizeof(bytes), nullptr, nullptr);
        if (count <= 0) return {};
        for (int i = 0; i < count; ++i) if (static_cast<unsigned char>(bytes[i]) < 32 || bytes[i] == '|') bytes[i] = '_';
        return {bytes, static_cast<size_t>(count)};
    }

    Target ReadTarget() const {
        Target t;
        t.entity = Call(controller_, 0x060166AB, nullptr).value;
        if (!t.entity || !Read(Call(entity_, 0x06015FB4, t.entity), t.actor.uid) || !t.actor.uid) return t;
        t.animatorComponent = Call(entity_, 0x06016059, t.entity).value;
        if (!t.animatorComponent) return t;
        t.animator = Call(complexAnimator_, 0x0600E5F0, t.animatorComponent).value;
        t.actor.animatorId = ObjectId(t.animator);
        if (!t.actor.animatorId) return t;
        t.actor.avatarId = ObjectId(Call(animator_, 0x0600025A, t.animator).value);
        t.root = Call(animator_, 0x0600023D, t.animator).value;
        t.actor.rootId = ObjectId(t.root);
        if (!t.actor.rootId) {
            t.root = Call(component_, 0x06001071, t.animator).value;
            t.actor.rootId = ObjectId(t.root);
        }
        return t;
    }

    MasterJob ReadMasterJob(void* smc) const {
        MasterJob job;
        if (!jobHandle_) return job;
        const auto boxed = Field(smc_, smc, "m_masterJob");
        if (!boxed || objectClass_(boxed) != jobHandle_) return job;
        // In this PE, CompleteJob/JobHandle.Complete test the first 64-bit
        // jobGroup against zero before entering the engine's completion path.
        // A nonzero value alone says nothing about the actual end of execution.
        static_assert(sizeof(JobIdentity) == 16, "verified x64 JobHandle size");
        job.known = Read({boxed, true}, job.identity);
        return job;
    }

    void LogMasterJob(int32_t frame, const char* boundary, MasterJob job, MasterJob previous) {
        const char* state = !job.known ? "unknown" : job.identity.group ? "nonzero" : "zero";
        const char* change = job.known && previous.known ? (job.identity == previous.identity ? "same" : "changed") : "unknown";
        Log("master-job|%llu|%d|%u|%s|%s|%s\n", capture_, frame, generation_, boundary, state, change);
    }

    void ObserveActor(const Target& target, bool announce = false) {
        if (traceTarget_.stamp.frame != currentFrame_) {
            traceTarget_.stamp.frame = currentFrame_;
            morphTrace_.Target(traceTarget_);
        }
        const bool changed = !(actor_ == target.actor);
        if (!changed && !announce) return;
        const char* reason = !changed ? "capture-start" : !target.actor.uid ? "target-lost" : !actor_.uid ? "target-found" :
            actor_.uid != target.actor.uid ? "character-switch" : "animator-avatar-root-changed";
        if (changed) {
            if (live_.Bound() || test_.mode) Changing();
            actor_ = target.actor;
            ++generation_;
            ResetBindings();
        }
        BindAnimator(target);
        const auto name = target.entity ? Name(Call(entity_, 0x06015FB2, target.entity).value) : std::string{};
        Log("actor|%llu|%u|%s|%u|%d|%d|%d|%s\n", capture_, generation_, reason, actor_.uid,
            actor_.animatorId, actor_.avatarId, actor_.rootId, name.c_str());
    }

    bool ReadTree(void* root, int32_t parent, int32_t child, unsigned depth, std::vector<Node>& nodes) const {
        constexpr size_t limit = 1024;
        const auto id = ObjectId(root);
        if (!id || depth >= 64 || nodes.size() >= limit) return false;
        const auto index = static_cast<int32_t>(nodes.size());
        const auto name = Name(Call(object_, 0x0600117A, root).value);
        nodes.push_back({id, parent, child, name});
        int32_t count = 0;
        if (!Read(Call(transform_, 0x0600137E, root), count) || count < 0 || static_cast<size_t>(count) > limit) return false;
        for (int32_t i = 0; i < count; ++i) {
            void* arguments[]{&i};
            auto branch = Call(transform_, 0x06001392, root, arguments);
            if (!branch.ok || !ReadTree(branch.value, index, i, depth + 1, nodes)) return false;
        }
        return true;
    }

    void ReadMapping(const Target& target) {
        const auto pathFor=[&](int32_t index) {
            BonePath result{topology_[index].id,{}};
            for (; topology_[index].parent>=0; index=topology_[index].parent)
                result.path.push_back(topology_[index].child);
            std::reverse(result.path.begin(),result.path.end());
            return result;
        };
        humanPaths_={};
        bool human = false;
        // GetBoneTransformInternal can initialize an unbound rig at 0x148240A.
        // Only ask for Humanoid IDs when its binding already exists.
        const auto anim = native::Object(target.animator, target.actor.animatorId);
        const bool humanoid = anim && native::Load<uint8_t>(anim, 0x27A) &&
                              Read(Call(animator_, 0x060000E8, target.animator), human) && human;
        const char* source = humanoid ? "humanoid" : "name";
        std::array<int32_t, 4> slots{-1, -1, -1, -1};
        if (humanoid) {
            // Unity's LastBone sentinel follows UpperChest (54) in this build.
            for (int32_t humanBone = 0; humanBone < 55; ++humanBone) {
                void* arguments[]{&humanBone};
                const auto id = ObjectId(Call(animator_, 0x0600023E, target.animator, arguments).value);
                const auto it = std::find_if(topology_.begin(), topology_.end(), [id](const Node& n) { return n.id == id; });
                const auto node = it == topology_.end() ? -1 : static_cast<int32_t>(it - topology_.begin());
                Log("human|%llu|%u|%d|%d|%s\n", capture_, generation_, humanBone, node,
                    node >= 0 ? it->name.c_str() : "");
                for (size_t i = 0; i < slots.size(); ++i) if (humanBone == rightArm[i].humanId) slots[i] = node;
                if (node>=0 && (humanBone<=20 || humanBone==54))
                    humanPaths_[humanBone==54 ? 21 : humanBone]=pathFor(node);
            }
        }
        if (!ValidArm(topology_, slots)) {
            source = "name";
            for (size_t i = 0; i < slots.size(); ++i) slots[i] = UniqueBoneName(topology_, rightArm[i].fallback);
        }
        armReady_ = ValidArm(topology_, slots);
        humanoidArm_=armReady_ && !std::strcmp(source,"humanoid");
        for (size_t i = 0; i < slots.size(); ++i) {
            auto index = slots[i];
            auto& bone = bones_[i];
            bone = {};
            if (!armReady_ || index < 0) {
                Log("map|%llu|%u|%s|unresolved|-1|\n", capture_, generation_, rightArm[i].role);
                continue;
            }
            const auto& node = topology_[index];
            bone = pathFor(index);
            Log("map|%llu|%u|%s|%s|%d|%s\n", capture_, generation_, rightArm[i].role, source, index, node.name.c_str());
        }
    }

    void Scan(const Target& target, int32_t frame) {
        if (!target.actor.rootId || frame < nextScanFrame_ || !nativeReady_) return;
        const auto root = native::Object(target.root, target.actor.rootId);
        if (!root || !native::Clear(native::Load<const void*>(root, 0x38))) {
            Log("scan-delay|%llu|%d|%u|hierarchy-unavailable\n", capture_, frame, generation_);
            return;
        }
        std::vector<Node> nodes;
        nodes.reserve(704);
        const bool complete = ReadTree(target.root, -1, -1, 0, nodes);
        if (!complete) {
            nextScanFrame_ = frame + 15;
            Log("tree-status|%llu|%u|partial|%zu\n", capture_, generation_, nodes.size());
            for (size_t i = 0; i < nodes.size(); ++i) {
                const auto& node = nodes[i];
                Log("bone|%llu|%u|%zu|%d|%d|%s\n", capture_, generation_, i, node.parent, node.id, node.name.c_str());
            }
            armReady_ = false;
            traceTarget_.meshCount = 0;
            traceTarget_.buffer = 0;
            traceTarget_.rig={};
            rigPublished_=false;
            morphTrace_.Target(traceTarget_);
            full_ = true;
            return;
        }
        nextScanFrame_ = frame + 45;
        if (nodes == topology_ && !full_) return;
        if (!topology_.empty() && nodes != topology_) {
            if (live_.Bound() || test_.mode) Changing();
            ++generation_;
            ResetBindings();
            nextScanFrame_ = frame + 45;
            BindAnimator(target);
            Log("actor|%llu|%u|hierarchy-rebuilt|%u|%d|%d|%d|\n", capture_, generation_, actor_.uid,
                actor_.animatorId, actor_.avatarId, actor_.rootId);
        }
        full_ = false;
        topology_ = std::move(nodes);
        Log("tree-status|%llu|%u|complete|%zu\n", capture_, generation_, topology_.size());
        for (size_t i = 0; i < topology_.size(); ++i) {
            const auto& n = topology_[i];
            Log("bone|%llu|%u|%zu|%d|%d|%s\n", capture_, generation_, i, n.parent, n.id, n.name.c_str());
        }
        ReadMapping(target);
        if (armReady_) MapMeshes(target);
    }


    void BindAnimator(const Target& target) {
        if (!nativeReady_) return;
        const auto p = native::Object(target.animator, target.actor.animatorId);
        traceTarget_.animator = reinterpret_cast<uintptr_t>(p);
        traceTarget_.binding = p ? native::Load<uintptr_t>(p, 0xB68) : 0;
        morphTrace_.Target(traceTarget_);
        if (p) Log("anim-flags|%llu|%d|%u|%llu|%u|%u|%d|%d|%d\n",capture_,currentFrame_,generation_,
                   traceTarget_.stamp.run,static_cast<unsigned>(native::Load<uint8_t>(p,0xABC)),
                   static_cast<unsigned>(native::Load<uint8_t>(p,0xAC2)),traceTarget_.binding!=0,
                   native::Load<uintptr_t>(p,0xB60)!=0,native::Load<uint8_t>(p,0x27A)!=0);
    }

    struct Array {
        const unsigned char* data = nullptr;
        size_t size = 0;
        void* At(size_t i) const { return native::Load<void*>(data, i * sizeof(void*)); }
    };

    Array View(void* array, void* elements, size_t limit = 4096) const {
        if (!array || !arrayHeaderSize_ || !arrayLength_ || !elementClass_ || !classRank_) return {};
        auto klass = objectClass_(array);
        if (!klass || classRank_(klass) != 1 || (elements && elementClass_(klass) != elements)) return {};
        const auto header = arrayHeaderSize_();
        const auto count = arrayLength_(array);
        if (header != 32 || !count || count > limit) return {};
        return {static_cast<const unsigned char*>(array) + header, count};
    }

    ArmSlots Slots(Array array, size_t& valid, int32_t& matchingAncestors) const {
        ArmSlots slots = emptyArmSlots;
        valid = 0;
        matchingAncestors = 0;
        // Unity objects may have different managed wrappers. Match live instance IDs.
        for (size_t i = 0; i < array.size; ++i) {
            const auto object = array.At(i);
            if (!object) continue;
            const auto ptr = native::Load<const void*>(object, 0x10);
            if (!ptr) continue;
            const auto id = native::Load<int32_t>(ptr, 8);
            if (!id) continue;
            ++valid;
            for (size_t j = 0; j < slots.size(); ++j) {
                if (bones_[j].id == id)
                    slots[j] = slots[j] == -1 ? static_cast<int32_t>(i) : -2;
            }
            if (std::find(ancestorIds_.begin(), ancestorIds_.end(), id) != ancestorIds_.end()) ++matchingAncestors;
        }
        return slots;
    }
    std::vector<int32_t> ancestorIds_;

    void MatrixLine(const char* kind, int32_t frame, uint32_t gen, uint32_t key,
                    int32_t renderer, size_t bone, const Matrix& m) {
        Log("%s|%llu|%d|%u|%u|%d|%zu|%.9g,%.9g,%.9g,%.9g,%.9g,%.9g,%.9g,%.9g,"
            "%.9g,%.9g,%.9g,%.9g,%.9g,%.9g,%.9g,%.9g\n", kind, capture_, frame, gen, key, renderer, bone,
            m[0], m[1], m[2], m[3], m[4], m[5], m[6], m[7],
            m[8], m[9], m[10], m[11], m[12], m[13], m[14], m[15]);
    }

    void MapMeshes(const Target& target) {
        traceTarget_.meshCount = 0;
        ancestorIds_.clear();
        for (size_t i = 0; i < topology_.size(); ++i) {
            if (topology_[i].id != bones_[1].id) continue;
            for (auto j = topology_[i].parent; j >= 0; j = topology_[j].parent)
                if (topology_[j].id != bones_[0].id) ancestorIds_.push_back(topology_[j].id);
        }
        auto type = skinned_ && classType_ && typeObject_ ? typeObject_(classType_(skinned_)) : nullptr;
        if (!type || !mesh_) {
            Log("mesh-status|%llu|%u|api-unavailable|0|0\n", capture_, generation_);
            return;
        }
        bool inactive = true;
        void* arguments[]{type, &inactive};
        auto nodes = View(Call(component_, 0x0600107f, target.animator, arguments).value, nullptr, 512);
        size_t inspected = 0;
        for (size_t i = 0; i < nodes.size && traceTarget_.meshCount < traceTarget_.meshes.size(); ++i) {
            auto renderer = nodes.At(i);
            if (!renderer || objectClass_(renderer) != skinned_) continue;
            const auto id = ObjectId(renderer);
            const auto key = reinterpret_cast<uintptr_t>(native::Object(renderer, id));
            if (!key) continue;
            ++inspected;
            const auto bones = View(Call(skinned_, 0x06000a09, renderer).value, transform_);
            size_t valid = 0;
            int32_t ancestors = 0;
            const auto slots = Slots(bones, valid, ancestors);
            if (slots[1] < 0 || slots[2] < 0 || slots[3] < 0) continue;
            auto mesh = Call(skinned_, 0x06000a0b, renderer).value;
            const auto meshId = ObjectId(mesh);
            const auto bind = meshId ? View(Call(mesh_, 0x06000aec, mesh).value, nullptr) : Array{};
            Log("mesh-map|%llu|%u|%d|%d|%zu|%zu|%d|%d|%d|%d\n", capture_, generation_, id, meshId,
                bones.size, bind.size, slots[0], slots[1], slots[2], slots[3]);
            if (bind.size != bones.size) continue;
            traceTarget_.meshes[traceTarget_.meshCount++] = {key, id, static_cast<uint32_t>(bones.size), slots};
            for (size_t j = 0; j < slots.size(); ++j) {
                if (slots[j] < 0) continue;
                const auto m = native::Load<Matrix>(bind.data, sizeof(Matrix) * slots[j]);
                MatrixLine("bind", currentFrame_, generation_, 0, id, j, m);
            }
        }
        Log("mesh-status|%llu|%u|%zu|%zu|%zu\n", capture_, generation_, nodes.size, inspected, traceTarget_.meshCount);
        morphTrace_.Target(traceTarget_);
    }

    uint32_t HandleId(void* smc) {
        const auto h=Field(smc_,smc,"m_allBonesTransformRWBufferHandle");
        const auto type=h ? objectClass_(h) : nullptr;
        const auto name=type && className_ ? className_(type) : nullptr;
        if (!name || std::strcmp(name,"AnimationTransformRWBufferHandle")) return 0;
        const auto key=HandleBuffer(unbox_(h));
        return key.count==mappedCount_ ? BufferId(key) : 0;
    }

    // GA 0BD666C1 writes back by compact ordinal, not by source index.
    // Only the original Completed return may supply this borrowed array.
    void CompletedControls(const FenceTicket& fence,const void* poses,size_t count,uint32_t key) {
        const auto& a=controls_;
        if (!poses || !key || !a.run || a.key!=key || a.revision!=mapRevision_ ||
            a.frame!=currentFrame_ || fence.stamp.capture!=capture_ || fence.stamp.generation!=generation_ ||
            fence.stamp.frame!=currentFrame_-1 || fence.stamp.run!=a.run ||
            !fence.published || !(fence.published<a.read && a.read<fence.entered)) return;
        for (auto slot:a.ordinals) {
            if (slot<0 || static_cast<size_t>(slot)>=count) continue;
            const auto b=native::Load<MorphPose>(poses,sizeof(MorphPose)*slot);
            if (!b.position.Finite() || !b.angles.Finite() || !b.scale.Finite() || b.dirty>1) continue;
            const auto p=b.position,q=b.angles,s=b.scale;
            Log("control-pose|%llu|%d|%u|%llu|%u|%lld|%lld|%lld|%d|%u|"
                "%.9g,%.9g,%.9g|%.9g,%.9g,%.9g|%.9g,%.9g,%.9g\n",
                capture_,currentFrame_,generation_,a.run,key,a.read,fence.published,Tick(),slot,
                unsigned(b.dirty),p.x,p.y,p.z,q.x,q.y,q.z,s.x,s.y,s.z);
        }
    }

    void SetWriterMap(void* smc,const FenceTicket* completed=nullptr) {
        if (!armReady_ || !nativeReady_) return;
        const auto arr = View(Field(smc_, smc, "m_allBonesTransforms"), transform_);
        const auto value = Field(smc_, smc, "m_allBonePose");
        struct NativeArray { uintptr_t buffer; int32_t size, allocator; } poses{};
        const auto klass = value ? objectClass_(value) : nullptr;
        const auto name = klass && className_ ? className_(klass) : nullptr;
        const bool ok = arr.size && name && std::strcmp(name, "NativeArray" "\x60" "1") == 0 &&
                        Read({value, true}, poses) && poses.buffer && poses.size == static_cast<int32_t>(arr.size);
        size_t valid = 0;
        int32_t ancestors = 0;
        const auto slots = Slots(arr, valid, ancestors);
        const uintptr_t buffer = ok ? poses.buffer : 0;
        const auto key=reinterpret_cast<uintptr_t>(arr.data);
        const bool changed = !mapAnnounced_ || traceTarget_.buffer != buffer || traceTarget_.slots != slots ||
            key!=mapKey_ || arr.size!=mappedCount_ || valid!=validCount_ || ancestors!=ancestors_;
        mapKey_=key;
        mappedCount_=arr.size;
        validCount_=valid;
        ancestors_=ancestors;
        traceTarget_.slots = slots;
        traceTarget_.buffer = buffer;
        const bool set = morphTrace_.Target(traceTarget_);
        auto& trialFrame=test_.frame;
        const bool disjoint=ok && set && valid==arr.size && ancestors==0 && !ancestorIds_.empty() &&
                            slots==emptyArmSlots && humanoidArm_ && rigPublished_;
        if (!disjoint) trialFrame.Fail("smc-map");
        if (trialFrame.mapped && changed) trialFrame.Fail("smc-remap");
        trialFrame.mapped=disjoint;
        if (completed && completed->entered && disjoint && !changed && crossKnown_ && crossFrame_ &&
            controls_.frame==currentFrame_ && controls_.key && controls_.run==completed->stamp.run)
            CompletedControls(*completed,reinterpret_cast<const void*>(poses.buffer),arr.size,HandleId(smc));
        if (changed || !set) {
            mapAnnounced_ = set;
            ++mapRevision_;
            Log("write-map|%llu|%u|%s|%zu|%d|%d|%d|%d\n", capture_, generation_,
                !set ? "contended" : ok ? "verified-array" : "unavailable", arr.size,
                slots[0], slots[1], slots[2], slots[3]);
            Log("write-set|%llu|%d|%u|%u|%zu|%zu|%d|%d|%d|%d|%d|%d|%d\n",
                capture_, currentFrame_, generation_, mapRevision_, arr.size, valid, ancestors, poses.size,
                ok && set, slots[0], slots[1], slots[2], slots[3]);
        }
    }

    uint32_t BufferId(const BufferKey& key) {
        if (!key.Valid()) return 0;
        const auto it=std::find(buffers_.begin(),buffers_.end(),key);
        if (it!=buffers_.end()) return static_cast<uint32_t>(it-buffers_.begin()+1);
        buffers_.push_back(key);
        return static_cast<uint32_t>(buffers_.size());
    }

    void ProducerLine(const WriterTicket& w,int64_t end) {
        const auto& s=w.stamp;
        const auto& o=w.output;
        const auto& j=o.ordinal;
        Log("buffer-output|%llu|%d|%u|%llu|%lu|%lld|%lld|%u|%u|%u|%.9g|%d,%d,%d,%d|%d,%d,%d,%d\n",
            capture_,s.frame,s.generation,s.run,s.tid,s.tick,end,BufferId(o.key),o.key.count,o.checked,o.weight,
            j[0],j[1],j[2],j[3],w.slots[0],w.slots[1],w.slots[2],w.slots[3]);
        for (size_t i=0;i<o.q.size();++i) {
            if (!(o.checked & (1u<<i))) continue;
            const auto q=o.q[i];
            Log("buffer-target|%llu|%d|%u|%llu|%lu|%lld|%zu|%.9g,%.9g,%.9g,%.9g\n",capture_,s.frame,
                s.generation,s.run,s.tid,s.tick,i,q.x,q.y,q.z,q.w);
        }
    }

    void ConsumerLine(const NativeEvent& n,int64_t end) {
        const auto& s=n.stamp;
        const auto& reader=n.consumer;
        Log("buffer-consumer|%llu|%d|%u|%llu|%lu|%lld|%lld|%u|%u|%u|%u|%u|%s\n",capture_,s.frame,s.generation,
            s.run,s.tid,s.tick,end,BufferId(reader.key),reader.key.count,reader.mapped,reader.duplicates,
            reader.selected,n.name);
        if (n.audit.listed) {
            const auto& a=n.audit;
            const auto& g=a.flags;
            const auto key=BufferId(reader.key);
            Log("control-list|%llu|%d|%u|%lld|%u|%u|%u,%u,%u,%u,%u,%u,%u,%u\n",
                capture_,s.frame,s.generation,s.tick,key,a.listed,unsigned(g[0]),unsigned(g[1]),unsigned(g[2]),
                unsigned(g[3]),unsigned(g[4]),unsigned(g[5]),unsigned(g[6]),unsigned(g[7]));
            controls_.frame=s.frame; controls_.read=s.tick; controls_.ordinals=emptyArmSlots;
            for (size_t i=0;i<4;++i) if (a.sample.selected&(1u<<i)) {
                const auto& b=a.sample.arm[i];
                const auto q=b.input,p=b.prior,r=b.output,h=b.feedback;
                const auto x=a.pos[i],y=a.scale[i];
                controls_.ordinals[i]=b.ordinal;
                Log("control-stream|%llu|%d|%u|%lld|%u|%d|%d|%d|%u|%.9g|%d|%d|"
                    "%.9g,%.9g,%.9g|%.9g,%.9g,%.9g|%.9g,%.9g,%.9g,%.9g|%.9g,%.9g,%.9g,%.9g|"
                    "%.9g,%.9g,%.9g,%.9g|%.9g,%.9g,%.9g,%.9g\n",
                    capture_,s.frame,s.generation,s.tick,key,b.source,b.ordinal,b.avatar,b.list,b.weight,
                    b.pose,b.feedbackValid,x.x,x.y,x.z,y.x,y.y,y.z,q.x,q.y,q.z,q.w,p.x,p.y,p.z,p.w,
                    r.x,r.y,r.z,r.w,h.x,h.y,h.z,h.w);
            }
            if (key!=controls_.key || s.generation!=generation_) controls_.ordinals=emptyArmSlots;
        }
        for (size_t i=0;i<reader.arm.size();++i) {
            if (!(reader.mapped & (1u<<i))) continue;
            const auto& b=reader.arm[i];
            const auto q=b.input,p=b.prior,r=b.output,h=b.feedback;
            Log("buffer-input|%llu|%d|%u|%llu|%lu|%lld|%zu|%d|%d|%d|%u|%u|%.9g|%d|%d|%d|"
                "%.9g,%.9g,%.9g,%.9g|%.9g,%.9g,%.9g,%.9g|%.9g,%.9g,%.9g,%.9g|%.9g,%.9g,%.9g,%.9g\n",
                capture_,s.frame,s.generation,s.run,s.tid,s.tick,i,b.source,b.ordinal,b.avatar,b.list,b.flag,
                b.weight,b.pose,b.feedbackValid,b.sceneMatch,q.x,q.y,q.z,q.w,p.x,p.y,p.z,p.w,r.x,r.y,r.z,r.w,
                h.x,h.y,h.z,h.w);
        }
    }

    void Drain() {
        StoreEvent store{};
        while (morphTrace_.Pop(store)) {
            const auto& s=store.stamp;
            if (s.capture!=capture_) continue;
            test_.frame.Observe(store,thread_.load());
            Log("scene-store|%llu|%d|%u|%llu|%lu|%lld|%lld|%x|%u|%u|%d|%.8g,%.8g,%.8g,%.8g|%d\n",
                capture_,s.frame,s.generation,s.run,s.tid,s.tick,store.returned,store.caller,
                store.mask,store.channels,store.changed,store.input.x,store.input.y,store.input.z,store.input.w,store.world);
        }
        Event event{};
        while (morphTrace_.Pop(event)) {
            test_.frame.Observe(event);
            if (event.kind == Event::Kind::Fence) {
                const auto& f = event.fence;
                const auto& s = f.stamp;
                if (s.capture != capture_) continue;
                Log("fence-done|%llu|%d|%u|%llu|%d|%s|%lu|%lld|%lld|%lld|%llu|%d|%d\n",
                    capture_, currentFrame_, s.generation, s.run, s.frame, f.boundary, s.tid, f.published,
                    f.entered, event.returned, f.job.group, f.job.type, f.cleared);
            } else if (event.kind == Event::Kind::Write) {
                const auto& w = event.write;
                const auto& s = w.stamp;
                if (s.capture != capture_) continue;
                Log("writer|%llu|%d|%u|%llu|%lu|%lld|%lld|%s|%u|%u|%u|%u|%lld|%lld|%u|%u|%u|%u|%u|%d|%d|%u|%u\n",
                    capture_, s.frame, s.generation, s.run, s.tid, s.tick, event.returned,
                    w.optimized ? "buffer" : "direct", w.bone, w.position, w.rotation, w.scale, w.first, w.last,
                    w.count, w.eligible, w.conversions, w.mapped, w.issued, w.valid, w.force, w.expected, w.selected);
                if (w.optimized) ProducerLine(w,event.returned);
            } else {
                const auto& n = event.native;
                const auto& s = n.stamp;
                if (s.capture != capture_) continue;
                Log("native|%llu|%d|%u|%llu|%lu|%lld|%lld|%s|%d\n", capture_, s.frame,
                    s.generation, s.run, s.tid, s.tick, event.returned, n.name, n.arg);
                if (n.consumer.key.count) ConsumerLine(n,event.returned);
            }
        }
        auto relative=[&](uintptr_t ptr) {
            const auto value=static_cast<int64_t>(ptr);
            if (!spanOrigin_) spanOrigin_=value;
            return value-spanOrigin_;
        };
        UploadSpan upload{};
        while (morphTrace_.Pop(upload)) {
            if (upload.capture!=capture_) continue;
            Log("skin-submit|%llu|%lu|%x|%u|%lld|%lld|%lld|%u|%u|%u\n",capture_,upload.thread,
                upload.caller,upload.mode,upload.begin,upload.end,relative(upload.start),
                upload.bytes,upload.offset,upload.base);
        }
        SkinEvent skin{};
        while (morphTrace_.Pop(skin)) {
            const auto& s = skin.stamp;
            if (s.capture != capture_) continue;
            test_.frame.Observe(skin,traceTarget_);
            ++skinSequence_;
            if (skin.packedStart)
                Log("skin-span|%llu|%d|%u|%u|%d|%lld|%lld|%u|%u\n",capture_,s.frame,s.generation,
                    skinSequence_,skin.renderer,skin.ringTick,relative(skin.packedStart),skin.packedBytes,skin.identical);
            Log("skin|%llu|%d|%u|%u|%lu|%lld|%d|%u|%x\n", capture_, s.frame, s.generation,
                skinSequence_, s.tid, s.tick, skin.renderer, skin.mask, skin.caller);
            Log("skin-path|%llu|%d|%u|%u|%d|%lld|%lld|%lld|%u|%u|%u|%d,%d,%d,%d\n",capture_,s.frame,s.generation,
                skinSequence_,skin.renderer,skin.began,skin.packed,skin.returned,skin.destinations,
                skin.packMask,skin.map,skin.slots[0],skin.slots[1],skin.slots[2],skin.slots[3]);
            for (size_t j = 0; j < skin.values.size(); ++j) {
                if (skin.mask & (1U << j)) {
                    MatrixLine("skin-matrix", s.frame, s.generation, skinSequence_, skin.renderer, j, skin.values[j]);
                    if (skin.map) MatrixLine("skin-bind",s.frame,s.generation,skinSequence_,skin.renderer,j,skin.bind[j]);
                }
            }
        }
        const auto drops = morphTrace_.Drops();
        const auto direct = morphTrace_.Direct();
        if (drops != lastDrops_ || direct != lastDirect_) {
            Log("traffic|%llu|%d|%u|%lld|%u|%u\n", capture_, currentFrame_, generation_, Tick(),
                direct - lastDirect_, drops - lastDrops_);
            lastDrops_ = drops;
            lastDirect_ = direct;
        }
    }
    int32_t Frame() const {
        int32_t frame = -1;
        Read(Call(time_, 0x060012D4, nullptr), frame);
        return frame;
    }

    void Marker(int32_t frame, const char* stage, const char* note, int64_t tick) {
        Log("stage|%llu|%d|%u|%u|%lu|%lld|%s|%s\n", capture_, frame, ++sequence_, generation_,
            thread_.load(), tick, stage, note);
    }

    void InvalidateRig(const Target& target,const char* reason) {
        // A new native hierarchy can retain every managed instance ID and
        // name. Do not merge its slot maps or poses with the previous one.
        if (live_.Bound() || test_.mode) Changing();
        ++generation_;
        ResetBindings();
        BindAnimator(target);
        Log("actor|%llu|%u|%s|%u|%d|%d|%d|\n",capture_,generation_,reason,actor_.uid,
            actor_.animatorId,actor_.avatarId,actor_.rootId);
    }

    const char* Snapshot(const Target& target, ArmPose& pose) {
        blocked_={};
        if (!nativeReady_) return "native-build";
        if (!armReady_ || !(target.actor == actor_)) return "unresolved";
        const auto root = native::Object(target.root, actor_.rootId);
        native::Hierarchy hierarchy;
        if (const auto note = hierarchy.Open(root)) {
            // 006a9b6 gates on group, 006a9c5 reads the full dependency.
            // Only record the value. It may differ from the SMC master.
            if (hierarchy.data && !std::strcmp(note,"hierarchy-busy"))
                blocked_=native::Load<JobIdentity>(hierarchy.data,0);
            return note;
        }
        Rig rig{};
        rig.hierarchy=reinterpret_cast<uintptr_t>(hierarchy.data);
        for (size_t i = 0; i < bones_.size(); ++i) {
            const auto& bone = bones_[i];
            if (!bone.id) continue;
            const auto transform = native::Follow(root, bone.path, bone.id);
            if (!transform) {
                InvalidateRig(target,"arm-path-invalid");
                return "path-invalid";
            }
            if (const auto note = hierarchy.Read(transform, pose[i])) return note;
            rig.indices[i]=pose[i].index;
            rig.keys[i]=reinterpret_cast<uintptr_t>(transform);
        }
        if (!hierarchy.Same(root)) return "hierarchy-changed";
        if (!rigPublished_ || !(traceTarget_.rig==rig)) {
            const bool moved=rigPublished_ && !(traceTarget_.rig==rig);
            if (moved) InvalidateRig(target,"native-hierarchy-moved");
            else {
                traceTarget_.rig=rig;
                rigPublished_=morphTrace_.Target(traceTarget_);
            }
            Log("rig-indices|%llu|%d|%u|%d|%d|%d,%d,%d,%d|%lld\n",capture_,currentFrame_,generation_,
                rigPublished_,moved,rig.indices[0],rig.indices[1],rig.indices[2],rig.indices[3],Tick());
            if (moved) return "hierarchy-moved";
        }
        return nullptr;
    }

    void Preview(const ArmPose& pose) {
        const int elapsed=120-(endFrame_-currentFrame_);
        const auto automatic=ik::Smooth((elapsed-10)/24.f)*ik::Smooth((103-elapsed)/24.f);
        const auto now=Tick();
        const auto dt=lastPreview_ && frequency_ ? static_cast<float>(now-lastPreview_)/static_cast<float>(frequency_) : 0.f;
        lastPreview_=now;
        const Vector offset{.025f,.04f,.055f};
        const auto original=ik::Forward(pose,ik::Original(pose));
        const auto base=pose[1].parentBasis.Apply(original.hand);
        if (!manual_) {
            preview_.Track(generation_,{offset,{},automatic},0,0,true);
            if (ik::Length(input_.axis)>0 || input_.gain!=0 || input_.withdraw) {
                manual_=true;
                const float goal=input_.withdraw || input_.gain!=0 ? automatic : 1.f;
                preview_.Track(generation_,{base+offset,{},goal},.2f);
            }
        } else if (!preview_.Active() && !input_.withdraw && (ik::Length(input_.axis)>0 || input_.gain>0)) {
            preview_.Track(generation_,{base+offset,{},1.f},.2f);
        }
        if (manual_ && elapsed>=100) { preview_.Withdraw(.1f); input_={}; }
        if (elapsed>=115) preview_.Track(generation_,{offset,{},0},0,0,true);
        ik::Result r;
        const auto ok=preview_.Step(pose,generation_,currentFrame_,dt,input_,r);
        if (!ok) manual_=false;
        const auto weight=preview_.WeightNow();
        const auto delta=pose[3].world-pose[1].world;
        Log("preview|%llu|%d|%u|%u|%d|%.8g|%d|%.8g|%.8g|%.8g|%.8g,%.8g,%.8g,%.8g|%.8g,%.8g,%.8g,%.8g\n",
            capture_,currentFrame_,sequence_,generation_,ok,weight,r.clamped,ik::Length(delta-base),
            ik::Length(r.predicted.hand-r.reachable),ik::Length(r.predicted.hand-base),
            r.overlay.upper.x,r.overlay.upper.y,r.overlay.upper.z,r.overlay.upper.w,
            r.overlay.lower.x,r.overlay.lower.y,r.overlay.lower.z,r.overlay.lower.w);
        const auto aim=preview_.Reach(base);
        Log("preview-reach|%llu|%d|%u|%u|%d|%.9g,%.9g,%.9g|%.9g,%.9g,%.9g|%.9g,%.9g,%.9g\n",
            capture_,currentFrame_,sequence_,generation_,manual_,aim.x,aim.y,aim.z,
            r.reachable.x,r.reachable.y,r.reachable.z,r.predicted.hand.x,r.predicted.hand.y,r.predicted.hand.z);
    }

    void StartTrial(void* app);
    void LogClip();
    void BodyBaseline(const Target& target,const ArmPose& arm);
    trial::Identity Identity(unsigned meshes) const;
    bool ResolveArm(const Target& target,std::array<void*,8>& refs,ArmSlots& ids) const;
    void Commit(const Target& target);
    void ApplyResolved(const Target& target,const ik::Result& goal,const std::array<void*,8>& refs,
                       const ArmSlots& ids,const void* setter);
    void FinishFrame(const Target& target);
    void InspectStage(const Target& target,const char* stage,const ArmPose& pose,const char* failure,int64_t tick);

    void Sample(const Target& target, const char* stage, int64_t boundary) {
        test_.Next(currentFrame_,generation_);
        ArmPose pose{};
        const auto start = Tick();
        const auto failure = Snapshot(target, pose);
        const auto end = Tick();
        if (!std::strcmp(stage,"BipedIK.after")) previewFrame_=currentFrame_;
        Marker(currentFrame_, stage, failure ? failure : "pose", boundary);
        Log("sample|%llu|%d|%u|%u|%lld|%lld|%llu|%u\n", capture_, currentFrame_, sequence_,
            generation_, start, end, traceTarget_.stamp.run, mapRevision_);
        if (blocked_.group)
            Log("hierarchy-busy|%llu|%d|%u|%u|%llu|%d\n",capture_,currentFrame_,sequence_,
                generation_,blocked_.group,blocked_.type);
        if (!failure) {
            if (previewFrame_==currentFrame_ && previewDone_!=currentFrame_) {
                previewDone_=currentFrame_;
                Preview(pose);
            }
            for (size_t i = 0; i < pose.size(); ++i) {
                const auto& p = pose[i];
                if (p.index < 0) continue;
                Log("pose|%llu|%d|%u|%u|%s|%.8g,%.8g,%.8g|%.8g,%.8g,%.8g,%.8g|%.8g,%.8g,%.8g|%.8g,%.8g,%.8g\n",
                    capture_, currentFrame_, sequence_, generation_, rightArm[i].role,
                    p.local.x, p.local.y, p.local.z, p.rotation.x, p.rotation.y, p.rotation.z, p.rotation.w,
                    p.world.x, p.world.y, p.world.z, p.scale.x, p.scale.y, p.scale.z);
                if (i == 1) {
                    const auto& m=p.parentBasis;
                    Log("basis|%llu|%d|%u|%u|%.9g,%.9g,%.9g,%.9g|%d,%d,%d,%d|%d,%d,%d,%d|"
                        "%.9g,%.9g,%.9g,%.9g,%.9g,%.9g,%.9g,%.9g,%.9g\n",
                        capture_, currentFrame_, sequence_, generation_, p.parentRotation.x, p.parentRotation.y,
                        p.parentRotation.z, p.parentRotation.w, pose[0].index, pose[1].index, pose[2].index, pose[3].index,
                        pose[0].parent, pose[1].parent, pose[2].parent, pose[3].parent,
                        m.x.x,m.x.y,m.x.z,m.y.x,m.y.y,m.y.z,m.z.x,m.z.y,m.z.z);
                }
            }
        } else if (!std::strcmp(failure, "path-invalid")) {
            Log("pose-invalid|%llu|%d|%u|%u|path\n", capture_, currentFrame_, sequence_, generation_);
        }
        Drain();
        InspectStage(target,stage,pose,failure,boundary);
    }

    void CloseCapture(const char* reason) {
        if (!active_) return;
        active_ = false;
        channel_.Close();
        morphTrace_.Stop();
        Drain();
        const bool ended=live_.Retire()==APH_OK;
        test_.Close(ended && !std::strcmp(reason,"complete") && !morphTrace_.Drops() && !morphTrace_.Stale() &&
                    !morphTrace_.Pending() && !test_.frame.failure && !Lost(),static_cast<uint64_t>(Tick()));
        Log("trial-end|%llu|%u|%u|%u|%u|%u|%u|%llu|%s\n",capture_,test_.mode,test_.matched,
            test_.appliedFrames,test_.written,test_.restored,test_.offer.mode,test_.offer.receipt,
            test_.stopped ? test_.stopped : ended ? "done" : "cleanup-pending");
        Log("trace-status|%llu|%u|%u|%llu|%u|%u|%u\n", capture_, morphTrace_.Drops(), morphTrace_.Stale(),
            morphTrace_.Pending(), morphTrace_.Direct(), morphTrace_.SkinCalls(), sequence_);
        buffers_.clear();
        Finish(capture_, currentFrame_, reason);
    }

    bool CurrentFrame() {
        currentFrame_ = Frame();
        if (currentFrame_ < 0 || currentFrame_ < lastFrame_ || currentFrame_ >= endFrame_) {
            CloseCapture(currentFrame_ >= endFrame_ ? "complete" : "invalid-frame");
            return false;
        }
        lastFrame_ = currentFrame_;
        return true;
    }

    bool Active(uint64_t epoch) const {
        return !live_.Stopping() && thread_==GetCurrentThreadId() && active_ && epoch_==epoch;
    }

public:
    bool Bind(HMODULE assembly, bool engineVerified) {
        nativeReady_ = engineVerified;
        if (!ManagedRuntime::Bind(assembly)) return false;
        arrayHeaderSize_ = reinterpret_cast<decltype(arrayHeaderSize_)>(GetProcAddress(assembly, "il2cpp_array_object_header_size"));
        arrayLength_ = reinterpret_cast<decltype(arrayLength_)>(GetProcAddress(assembly, "il2cpp_array_length"));
        classRank_ = reinterpret_cast<decltype(classRank_)>(GetProcAddress(assembly, "il2cpp_class_get_rank"));
        elementClass_ = reinterpret_cast<decltype(elementClass_)>(GetProcAddress(assembly, "il2cpp_class_get_element_class"));
        className_ = reinterpret_cast<decltype(className_)>(GetProcAddress(assembly, "il2cpp_class_get_name"));
        classType_ = reinterpret_cast<decltype(classType_)>(GetProcAddress(assembly, "il2cpp_class_get_type"));
        typeObject_ = reinterpret_cast<decltype(typeObject_)>(GetProcAddress(assembly, "il2cpp_type_get_object"));
        return true;
    }

    MorphTrace& Trace() { return morphTrace_; }
    trial::LiveArm& Session() { return live_; }
    void Coverage(bool ok) { testCovered_=ok; }
    void Changing() {
        if (thread_ && GetCurrentThreadId()==thread_.load()) test_.Stop("target-change");
        if (live_.Bound() && live_.OnThread()) live_.Retire();
    }
    void BeforeRebind(uint64_t epoch,void* component) {
        // A rebind between captures can preserve all instance IDs. Revoke
        // the outstanding receipt even when no test is currently running.
        if (!component || thread_!=GetCurrentThreadId() || epoch_!=epoch || live_.Stopping() ||
            (!test_.offer.receipt && !(active_ && test_.mode) && !live_.Bound())) return;
        if (ReadTarget().animatorComponent==component) Changing();
    }

    bool Capturing(uint64_t epoch) const { return Active(epoch); }
    bool InMorph(uint64_t epoch) const { return Active(epoch) && morphScope_; }
    uint64_t CaptureId() const { return capture_; }
    bool HasPlayer() {
        if (live_.Stopping() || !nativeReady_ || !ResolveClasses()) return false;
        const auto target=ReadTarget();
        return target.actor.uid && target.actor.animatorId && target.actor.rootId;
    }

    void Update(uint64_t epoch, bool start, bool bound, bool keyStart, bool foreground,
                trial::Request request={},void* app=nullptr) {
        if (live_.Stopping()) return;
        foreground_=foreground;
        if (start && !Active(epoch)) {
            if (!bound || !ResolveClasses() || !nativeReady_) {
                Log("status|skeleton runtime or engine build unavailable\n");
                return;
            }
            const auto frame = Frame();
            if (frame < 0 || CaptureLog::Busy()) return;
            LARGE_INTEGER frequency{};
            QueryPerformanceFrequency(&frequency);
            frequency_=frequency.QuadPart;
            keyboard_=keyStart;
            ++capture_;
            epoch_ = epoch;
            thread_ = GetCurrentThreadId();
            currentFrame_ = lastFrame_ = frame;
            endFrame_ = frame + 120;
            sequence_ = lastDrops_ = lastDirect_ = skinSequence_ = mapRevision_ = 0;
            spanOrigin_=0;
            active_ = true;
            Start(capture_);
            ResetBindings(true);
            morphTrace_.Start(capture_);
            Log("begin|%llu|%llu|%d|%lld\n", capture_, epoch_, frame, frequency.QuadPart);
            test_.Begin(frame,keyStart ? trial::Request{} : request,testCovered_ && !live_.Bound());
            Log("version|%llu|0.0.17|6af5ee80|6aec554e|%s\n", capture_,test_.mode ? "bounded-ik" : "passive-trs");
            StartTrial(app);
            OutputDebugStringA(test_.mode ? "[ActionMod Skeleton] begin 0.0.17 bounded IK 120 frames\n" :
                                           "[ActionMod Skeleton] begin F8 0.0.17 read-only 120 frames\n");
        }
        if (!Active(epoch) || !CurrentFrame()) return;
        if (test_.mode && !foreground) test_.Stop("focus");
        if (test_.mode && foreground && (keyStart ||
            ((test_.mode!=trial::Steer || !test_.attempted) && (GetAsyncKeyState(VK_NUMPAD0)&0x8000))))
            test_.Stop("cancelled");
        input_={};
        if ((keyboard_ || test_.mode==trial::Steer) && foreground) {
            // Numeric preview only. No input is posted or suppressed.
            const auto down=[](int vk){ return (GetAsyncKeyState(vk)&0x8000) ? 1.f : 0.f; };
            input_.axis={down(VK_NUMPAD6)-down(VK_NUMPAD4),down(VK_NUMPAD8)-down(VK_NUMPAD2),
                         down(VK_NUMPAD9)-down(VK_NUMPAD7)};
            input_.gain=down(VK_ADD)-down(VK_SUBTRACT);
            input_.withdraw=down(VK_NUMPAD0)!=0;
        } else if (manual_) input_.withdraw=true;
        if (test_.mode==trial::Steer) {
            test_.control=input_;
            input_={};
            if (test_.stream.session && !test_.stopped) {
                auto& feed=test_.stream;
                ik::ArmSample latest{};
                const bool read=channel_.Read(latest);
                feed.now=GetTickCount64();
                if (read) feed.Offer(latest,feed.now);
            }
            const auto now=Tick();
            test_.dt=test_.lastTick ? static_cast<float>(now-test_.lastTick)/static_cast<float>(frequency_) : 0.f;
            test_.lastTick=now;
        }
        const auto target = ReadTarget();
        ObserveActor(target, sequence_ == 0);
        Scan(target, currentFrame_);
        Sample(target, "GameApp.Update.after", Tick());
    }

    void Stage(uint64_t epoch, const char* stage, void* subject = nullptr, bool matchAnimator = false) {
        if (!Active(epoch)) return;
        const auto tick = Tick();
        if (!CurrentFrame()) return;
        const auto target = ReadTarget();
        if (matchAnimator && (!target.animator || subject != target.animator)) return;
        ObserveActor(target);
        if (!armReady_ && !morphScope_ && (!std::strcmp(stage, "Director.AnimationEnd.after") ||
            !std::strcmp(stage, "GameApp.LateUpdate.after") || !std::strcmp(stage,"Loop.FrameComplete.after")))
            Scan(target, currentFrame_);
        Sample(target, stage, tick);
    }

    SolverState Limb(uint64_t epoch, const void* self) const {
        if (!Active(epoch) || !rigPublished_) return {};
        auto state=InspectSolver(self,traceTarget_.rig);
        state.generation=generation_;
        return state;
    }

    void LimbReturn(uint64_t epoch, SolverState state, int64_t entered, int64_t returned) {
        if (!Active(epoch) || generation_!=state.generation) return;
        if (trial::Frame::SolverOK(state)) ++test_.frame.limb;
        else test_.frame.Fail("limb");
        Log("limb|%llu|%d|%u|%lu|%lld|%lld|%u|%d|%.8g|%.8g\n",
            capture_,currentFrame_,generation_,thread_.load(),entered,returned,
            state.mask,state.initiated,state.position,state.rotation);
    }

    void RightSolver(const void* self) {
        const auto solvers=native::Load<const void*>(self,0x40);
        const auto right=solvers ? native::Load<const void*>(solvers,0x28) : nullptr;
        const auto s=InspectSolver(right,traceTarget_.rig);
        if (trial::Frame::SolverOK(s)) ++test_.frame.solver;
        else test_.frame.Fail("solver");
        Log("solver-state|%llu|%d|%u|%u|%d|%u|%d|%.8g|%.8g\n",
            capture_,currentFrame_,generation_,sequence_,right!=nullptr,s.mask,s.initiated,s.position,s.rotation);
    }

    void Biped(uint64_t epoch, const char* stage, void* self, bool suppressed) {
        if (!Active(epoch) || !self) return;
        const auto tick = Tick();
        if (!CurrentFrame()) return;
        const auto target = ReadTarget();
        if (!target.actor.rootId) return;
        auto subject = Call(component_, 0x06001071, self).value;
        const auto animatorRoot = Call(component_, 0x06001071, target.animator).value;
        for (int depth = 0; subject && depth < 64; ++depth) {
            if (ObjectId(subject) == target.actor.rootId || subject == animatorRoot) {
                ObserveActor(target);
                Sample(target, suppressed ? "BipedIK.after-suppressed" : stage, tick);
                if (!suppressed && !std::strcmp(stage,"BipedIK.before")) RightSolver(self);
                return;
            }
            subject = Call(transform_, 0x0600134B, subject).value;
        }
    }

    void Morph(uint64_t epoch, void* self, bool before, bool complete) {
        if (!Active(epoch) || !self) return;
        const auto tick = Tick();
        if (!CurrentFrame()) return;
        const auto target = ReadTarget();
        if (!target.animator || Field(smc_, self, "m_animator") != target.animator) return;
        ObserveActor(target);
        const auto job = ReadMasterJob(self);
        const auto frame = currentFrame_;
        const char* edge = complete ? (before ? "complete-in" : "complete-out") : (before ? "update-in" : "update-out");
        if (!complete && before) {
            morphScope_ = true;
            jobAtUpdateStart_ = job;
            traceTarget_.stamp.run = ++nextRun_;
            BindAnimator(target);
            crossKnown_ = Read({Field(smc_, self, "m_enableCrossFrameTick"), true}, crossFrame_);
        }
        const auto run = traceTarget_.stamp.run;
        Log("master|%llu|%d|%u|%llu|%s|%d|%llu|%d|%d|%lld\n", capture_, frame, generation_, run,
            edge, job.known, job.identity.group, job.identity.type, crossKnown_ ? int(crossFrame_) : -1, tick);
        if (complete) {
            if (before) {
                completeScope_ = job.known ? morphTrace_.Enter(job.identity, "SMC.CompleteJob") : FenceTicket{};
            } else {
                const auto completed=completeScope_;
                morphTrace_.Return(completeScope_, job.known && !job.identity.group, tick);
                completeScope_ = {};
                LogMasterJob(frame, "CompleteJob.after", job, jobAtUpdateStart_);
                if (job.known && !job.identity.group) {
                    if (!armReady_) Scan(target,frame);
                    SetWriterMap(self,&completed);
                }
            }
            Sample(target, before ? "SMC.CompleteJob.before" : "SMC.CompleteJob.after", tick);
        } else if (before) {
            if (job.known && !job.identity.group) SetWriterMap(self);
            Sample(target, "SMC.Update.before", tick);
        } else {
            morphScope_ = false;
            const auto published = morphTrace_.Publish(traceTarget_.stamp, job.identity);
            auto& check=test_.frame;
            if (check.publish) check.Fail("duplicate-smc");
            check.publish=crossKnown_ && crossFrame_ && job.known && job.identity.group && published;
            check.run=run;
            check.revision=mapRevision_;
            if (!check.publish || check.streamCount!=mappedCount_) check.Fail("cross-frame");
            LogMasterJob(frame, "Update.after", job, jobAtUpdateStart_);
            if (job.known && job.identity.group && published) {
                Log("fence-publish|%llu|%d|%u|%llu|%llu|%d|%lld|%lu\n", capture_, frame, generation_,
                    run, job.identity.group, job.identity.type, published, thread_.load());
            }
            Sample(target, "SMC.Update.after", tick);
        }
    }

    void Schedule(uint64_t epoch, void* self, const char* name, bool returned, const void* handle,
                  int32_t mode = 0,float weight=0) {
        if (!Active(epoch)) return;
        const auto tick = Tick();
        if (self) {
            const auto target = ReadTarget();
            if (!target.animator || Field(smc_, self, "m_animator") != target.animator) return;
            ObserveActor(target);
            if (!returned && !std::strcmp(name, "Apply")) {
                traceTarget_.writerRun = morphScope_ ? traceTarget_.stamp.run : 0;
                SetWriterMap(self);
                controls_={};
                if (test_.frame.mapped && crossKnown_ && crossFrame_ && traceTarget_.writerRun) {
                    controls_.run=traceTarget_.writerRun;
                    controls_.revision=mapRevision_;
                    controls_.key=HandleId(self);
                    Log("control-apply|%llu|%d|%u|%llu|%lld|%u|%u|%d|%.9g\n",capture_,currentFrame_,
                        generation_,controls_.run,tick,controls_.key,mapRevision_,mode,weight);
                }
            }
        } else if (!morphScope_) return;
        if (!returned && test_.frame.publish) test_.frame.Fail("rescheduled");
        const auto job = handle ? native::Load<JobIdentity>(handle, 0) : JobIdentity{};
        Log("schedule|%llu|%d|%u|%llu|%s|%s|%llu|%d|%lld|%d|%d|%u\n", capture_, currentFrame_,
            generation_, traceTarget_.stamp.run, name, returned ? "return" : "enter",
            job.group, job.type, tick, mode, morphScope_, mapRevision_);
    }

    void Rebind(uint64_t epoch, void* component, bool succeeded) {
        if (!Active(epoch) || !component || !CurrentFrame()) return;
        const auto target = ReadTarget();
        if (target.animatorComponent != component) return;
        const bool wasSame = target.actor == actor_;
        ObserveActor(target);
        if (succeeded && wasSame) {
            Changing();
            ++generation_;
            ResetBindings();
            BindAnimator(target);
            Log("actor|%llu|%u|visual-model-rebind|%u|%d|%d|%d|\n", capture_, generation_, actor_.uid,
                actor_.animatorId, actor_.avatarId, actor_.rootId);
        }
        Marker(currentFrame_, "ComplexAnimator.Rebind.after", succeeded ? "rebind-success" : "rebind-failed", Tick());
    }

    void EndEpoch() {
        CloseCapture("disabled");
        test_.Stop("disabled");
        thread_ = 0;
        morphScope_ = false;
        completeScope_ = {};
    }
};
} // namespace skeleton

#include "ProbeTrial.h"

