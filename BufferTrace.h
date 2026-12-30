#pragma once

#include "PoseRead.h"

// Numeric observations of the two sides of AnimationTransformRWBufferHandle.
// Never resolve a managed object in a worker. Keys are compared only. The
// arrays themselves are borrowed for the current native call only.
namespace skeleton {
struct BufferKey {
    uint32_t count=0;
    std::array<uintptr_t,6> storage{};
    bool operator==(const BufferKey& other) const {
        return count==other.count && storage==other.storage;
    }
    bool Valid() const {
        if (!count || count>4096) return false;
        for (const auto p:storage) if (!p) return false;
        return true;
    }
};

inline BufferKey HandleBuffer(const void* handle) {
    using native::Load;
    if (!handle) return {};
    return {Load<uint16_t>(handle,0),{Load<uintptr_t>(handle,8),Load<uintptr_t>(handle,0x18),
            Load<uintptr_t>(handle,0x20),Load<uintptr_t>(handle,0x28),Load<uintptr_t>(handle,0x48),
            Load<uintptr_t>(handle,0x50)}};
}

inline BufferKey JobBuffer(const void* job) {
    return HandleBuffer(static_cast<const unsigned char*>(job)+0x28);
}

// UnityPlayer 002504a0 creates the handle from these six vectors.
// The +40h array belongs to the native consumer only, not the job.
inline BufferKey BindingBuffer(const void* binding) {
    using native::Load;
    return {Load<uint32_t>(binding,0x10),{Load<uintptr_t>(binding,0),Load<uintptr_t>(binding,0x60),
            Load<uintptr_t>(binding,0x80),Load<uintptr_t>(binding,0xa0),Load<uintptr_t>(binding,0x180),
            Load<uintptr_t>(binding,0x1a0)}};
}

struct CompactOutput {
    BufferKey key{};
    ArmSlots ordinal=emptyArmSlots, conversion=emptyArmSlots;
    std::array<Rotation,4> q{};
    uint32_t converted=0, checked=0;
    float weight=0;

    void Record(uint32_t rank,const void* result) {
        if (!result || !rank) return;
        for (size_t i=0; i<conversion.size(); ++i) {
            if (conversion[i]!=static_cast<int32_t>(rank)) continue;
            q[i]=native::Load<Rotation>(result,0);
            converted|=1u<<i;
        }
    }

    void Check(const void* job,uint32_t issued) {
        if (!issued || !key.Valid() || !(key==JobBuffer(job))) return;
        const auto flags=native::Load<const uint8_t*>(job,0x78);
        const auto rotations=native::Load<const void*>(job,0x48);
        const auto weights=native::Load<const void*>(job,0x70);
        weight=native::Load<float>(job,4);
        for (size_t i=0;i<ordinal.size();++i) {
            const auto j=ordinal[i];
            if (!(issued & converted & (1u<<i)) || j<0 || static_cast<uint32_t>(j)>=key.count) continue;
            const auto actual=native::Load<Rotation>(rotations,sizeof(Rotation)*j);
            if (flags[j]==4 && native::Load<float>(weights,sizeof(float)*j)==weight &&
                q[i].Valid() && !std::memcmp(&actual,&q[i],sizeof(Rotation))) checked|=1u<<i;
        }
    }
};

struct BoundBone {
    int32_t source=-1,ordinal=-1,avatar=-1;
    uint32_t list=0,flag=0;
    float weight=0;
    Rotation input{},prior{},output{},feedback{};
    bool priorValid=false, pose=false, feedbackValid=false, sceneMatch=false;
};

struct Consumer {
    BufferKey key{};
    std::array<BoundBone,4> arm{};
    uint32_t mapped=0, duplicates=0, selected=0;

    // At 0119000 and 011ae40, the two lists name compact ordinals.
    // +40h converts one of these to an Avatar bone, never a hierarchy index.
    void Inspect(const void* binding,const ArmSlots& slots) {
        using native::Load;
        key=BindingBuffer(binding);
        if (!key.Valid() || Load<size_t>(binding,0x50)<key.count ||
            Load<size_t>(binding,0x90)<key.count || Load<size_t>(binding,0x190)<key.count ||
            Load<size_t>(binding,0x1b0)<key.count) return;
        const auto indices=Load<const uint16_t*>(binding,0);
        const auto avatar=Load<const uint16_t*>(binding,0x40);
        if (!avatar) return;
        for (uint32_t j=0;j<key.count;++j) {
            for (size_t i=0;i<arm.size();++i) {
                if (indices[j]!=slots[i]) continue;
                if (mapped & (1u<<i)) duplicates|=1u<<i;
                mapped|=1u<<i;
                arm[i]={slots[i],static_cast<int32_t>(j),avatar[j]};
            }
        }
        if (!mapped) return;
        for (size_t offset : {0x200,0x220}) {
            const auto order=Load<const uint16_t*>(binding,offset);
            const auto count=Load<size_t>(binding,offset+0x10);
            if (!order || !count || count>key.count) continue;
            for (size_t j=0;j<count;++j)
                for (auto& b:arm)
                    if (order[j]==b.ordinal) b.list|=offset==0x200 ? 1u : 2u;
        }
        const auto flags=Load<const uint8_t*>(binding,0x1a0);
        const auto rotations=Load<const void*>(binding,0x80);
        const auto weights=Load<const void*>(binding,0x180);
        for (size_t i=0;i<arm.size();++i) {
            auto& b=arm[i];
            if (!b.list || (duplicates & (1u<<i))) continue;
            b.flag=flags[b.ordinal];
            if (b.flag!=4) continue;
            b.weight=Load<float>(weights,sizeof(float)*b.ordinal);
            b.input=Load<Rotation>(rotations,sizeof(Rotation)*b.ordinal);
            if (!b.input.Valid() || !std::isfinite(b.weight)) continue;
            selected|=1u<<i;
        }
    }

    // The stream is already owned by the original call. Its pose has a
    // self-relative TRS vector at +8. No Transform access or job query.
    void Stream(const void* skeleton,const void* pose,bool after) {
        if (!selected || !skeleton || !pose) return;
        const auto count=native::Load<uint32_t>(skeleton,0x18);
        const auto offset=native::Load<int64_t>(pose,8);
        if (!count || count>65536 || !offset || offset>0x800000 || offset< -0x800000) return;
        const auto locals=static_cast<const unsigned char*>(pose)+8+offset;
        for (size_t i=0;i<arm.size();++i) {
            auto& b=arm[i];
            if (!(selected & (1u<<i)) || b.avatar<0 || static_cast<uint32_t>(b.avatar)>=count) continue;
            const auto q=native::Load<Rotation>(locals,48ULL*b.avatar+0x10);
            if (after) { b.output=q; b.pose=b.priorValid && q.Valid(); }
            else { b.prior=q; b.priorValid=q.Valid(); }
        }
    }

    void Scene(const void* skeleton,const void* transforms,const std::array<uintptr_t,4>& keys) {
        if (!selected || !skeleton || !transforms) return;
        const auto count=native::Load<uint32_t>(skeleton,0x18);
        if (!count || count>65536) return;
        for (size_t i=0;i<arm.size();++i) {
            auto& b=arm[i];
            if (!(selected & (1u<<i)) || b.avatar<0 || static_cast<uint32_t>(b.avatar)>=count) continue;
            b.sceneMatch=keys[i] && native::Load<uintptr_t>(transforms,sizeof(uintptr_t)*b.avatar)==keys[i];
        }
    }

    void Feedback(const void* binding) {
        if (!selected || !(key==BindingBuffer(binding))) return;
        const auto rotations=native::Load<const void*>(binding,0x80);
        for (size_t i=0;i<arm.size();++i) {
            auto& b=arm[i];
            if (!(selected & (1u<<i))) continue;
            b.feedback=native::Load<Rotation>(rotations,sizeof(Rotation)*b.ordinal);
            b.feedbackValid=b.feedback.Valid();
        }
    }
};
// Controls use a separate slot set. They never set the right-arm masks.
// Only inspect ordinals in the stream's own two lists. Keep one fixed
// sample and rotate the others in pairs of frames to expose stale values.
struct StreamAudit {
    Consumer sample{};
    std::array<Vector,4> pos{},scale{};
    std::array<uint16_t,8> flags{};
    unsigned listed=0;
    void Begin(const void* binding,const void* skeleton,const void* pose,int frame) {
        using native::Load;
        const auto key=BindingBuffer(binding);
        if (!key.Valid() || key.count>512 || frame<0) return;
        for (const size_t off:{0x50,0x70,0x90,0xb0,0x190,0x1b0})
            if (Load<size_t>(binding,off)<key.count) return;
        const auto tags=Load<const uint8_t*>(binding,0x1a0);
        const auto source=Load<const uint16_t*>(binding,0);
        uint16_t active[512]{};
        uint8_t seen[512]{};
        for (const size_t off:{0x200,0x220}) {
            const auto order=Load<const uint16_t*>(binding,off);
            const auto size=Load<size_t>(binding,off+0x10);
            if ((size && !order) || size>key.count) return;
            for (size_t i=0;i<size;++i) {
                const auto j=order[i];
                if (j>=key.count || seen[j]) return;
                seen[j]=1;
                const auto tag=tags[j];
                if (tag==4) active[flags[4]]=source[j];
                ++flags[tag<7 ? tag : 7];
            }
        }
        for (auto n:flags) listed+=n;
        if (!flags[4]) return;
        ArmSlots slots=emptyArmSlots;
        slots[0]=active[0];
        for (unsigned i=1;i<4 && i<flags[4];++i)
            slots[i]=active[1+(unsigned(frame/2)*3+i-1)%(flags[4]-1)];
        sample.Inspect(binding,slots);
        sample.Stream(skeleton,pose,false);
        for (size_t i=0;i<4;++i) if (sample.selected&(1u<<i)) {
            const auto offset=sizeof(Vector)*sample.arm[i].ordinal;
            pos[i]=Load<Vector>(Load<const void*>(binding,0x60),offset);
            scale[i]=Load<Vector>(Load<const void*>(binding,0xa0),offset);
        }
    }
    void End(const void* binding,const void* skeleton,const void* pose) {
        if (!sample.selected || !(sample.key==BindingBuffer(binding))) { sample.selected=0; return; }
        sample.Stream(skeleton,pose,true);
        sample.Feedback(binding);
    }
};

struct MorphPose {
    Vector position,angles,scale;
    uint8_t dirty;
    uint8_t padding[3];
};
static_assert(sizeof(MorphPose)==40);
} // namespace skeleton
