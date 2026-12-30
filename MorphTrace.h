#pragma once

#include "CaptureLog.h"
#include "PoseRead.h"
#include "BufferTrace.h"
#include <bitset>

namespace skeleton {
struct JobIdentity {
    uint64_t group = 0;
    int32_t type = 0;
    bool operator==(const JobIdentity& rhs) const { return group == rhs.group && type == rhs.type; }
};
static_assert(sizeof(JobIdentity) == 16);

struct Stamp {
    uint64_t capture = 0, run = 0;
    int32_t frame = -1;
    uint32_t generation = 0;
    DWORD tid = 0;
    int64_t tick = 0;
};

struct MeshMap {
    uintptr_t renderer = 0; // only a numeric key, never dereferenced
    int32_t instance = 0;
    uint32_t count = 0;
    ArmSlots slots = emptyArmSlots;
};
struct Rig {
    uintptr_t hierarchy=0;
    ArmSlots indices=emptyArmSlots;
    std::array<uintptr_t,4> keys{};
    bool operator==(const Rig& b) const {
        return hierarchy==b.hierarchy && indices==b.indices && keys==b.keys;
    }
};

// RootMotion.dll in GA 6AF5EE80. Compare the solver's own three managed
// Transform references to the current rig, without reading a pose/getter.
struct SolverState {
    uint32_t mask=0,generation=0;
    int initiated=0;
    float position=0, rotation=0;
};
inline SolverState InspectSolver(const void* self,const Rig& rig) {
    using native::Load;
    if (!self) return {};
    SolverState s{};
    s.initiated=Load<uint8_t>(self,0x24);
    s.position=Load<float>(self,0x20);
    s.rotation=Load<float>(self,0x60);
    for (size_t i=1;i<=3;++i) {
        if (!rig.keys[i]) continue;
        const auto point=Load<const void*>(self,0x78+8*i);
        const auto transform=point ? Load<const void*>(point,0x10) : nullptr;
        if (transform && Load<uintptr_t>(transform,0x10)==rig.keys[i]) s.mask|=1u<<i;
    }
    return s;
}
struct TraceTarget {
    Stamp stamp;
    uint64_t writerRun = 0; // changes at Apply entry, not before previous work is consumed
    uintptr_t animator = 0, binding = 0, buffer = 0;
    ArmSlots slots = emptyArmSlots;
    std::array<MeshMap, 8> meshes{};
    size_t meshCount = 0;
    Rig rig;
};

struct FenceTicket {
    Stamp stamp;
    int64_t published = 0;
    JobIdentity job;
    const char* boundary = nullptr;
    int64_t entered = 0;
    bool cleared = false;
};

struct WriterTicket {
    Stamp stamp;
    uint32_t bone = 0;
    ArmSlots slots = emptyArmSlots;
    uint32_t position = 0, rotation = 0, scale = 0;
    int64_t first = 0, last = 0;
    // Animator buffer path. 'mapped' means membership, 'issued' requires
    // execution of the conversion inside the verified per-slot store branch.
    uint32_t mapped = 0, issued = 0, conversions = 0, eligible = 0, count = 0;
    uint32_t expected = 0, selected = 0;
    bool optimized = false, force = false, valid = false;
    CompactOutput output{};
};

struct NativeEvent {
    Stamp stamp;
    const char* name = nullptr;
    int32_t arg = 0;
    Consumer consumer{};
    StreamAudit audit{};
    std::array<uintptr_t,4> keys{};
    ArmSlots slots=emptyArmSlots;
};
struct StoreEvent {
    Stamp stamp;
    uint32_t caller=0, mask=0, channels=0;
    int changed=-1;
    int64_t returned=0;
    Rotation input{};
    bool world=false;
};
// A batch is borrowed only for the dynamic extent of the engine's worker
// call. Its entry is a *lower* bound for the hierarchy reads in that job.
struct SkinBatch {
    const void* job = nullptr;
    uint32_t index = 0, matrixCaller = 0;
    uint64_t capture = 0;
    int64_t began = 0;
};
struct SkinEvent {
    Stamp stamp;
    int32_t renderer = 0;
    uint32_t mask = 0, caller = 0;
    int64_t began = 0, packed = 0, returned = 0;
    uint32_t destinations = 0, packMask = 0, map = 0;
    ArmSlots slots = emptyArmSlots;
    std::array<Matrix, 4> values{};
    std::array<Matrix, 4> bind{};
    uintptr_t packedStart=0;
    uint32_t packedBytes=0,identical=0;
    int64_t ringTick=0;
};

// Numeric span identity only. Never inspect the mapped graphics buffer.
struct UploadSpan {
    uint64_t capture=0;
    int64_t begin=0,end=0;
    DWORD thread=0;
    uint32_t caller=0,mode=0,bytes=0,offset=0,base=0;
    uintptr_t start=0;
};

// 0xc8dcc0 owns arrays [renderer, flags, descriptor] and a slice per worker.
// The two indirections below are the actual 0xc8e310 palette -> compact
// index and 0xc8e070 compact index -> Transform hierarchy index. Slot zero
// in the compact table is initialized separately and has no local TRS read.
inline bool SkinHierarchy(const SkinBatch& batch, uintptr_t key, size_t count, const Rig& rig,
                          ArmSlots& slots, std::array<Matrix,4>& bind) {
    using native::Load;
    if (!batch.job || batch.matrixCaller!=0xc8e453 || !key || !rig.hierarchy ||
        count==0 || count>4096 || batch.index>65535) return false;
    const auto n=Load<uint32_t>(batch.job,0x18);
    const auto start=Load<size_t>(batch.job,0x28+24ULL*batch.index);
    const auto length=Load<size_t>(batch.job,0x30+24ULL*batch.index);
    const auto renderers=Load<const uintptr_t*>(batch.job,0);
    const auto descriptors=Load<const void* const*>(batch.job,0x10);
    if (!renderers || !descriptors || n>65536 || start>=n || length>n-start) return false;
    const void* desc=nullptr;
    for (size_t i=start; i<start+length; ++i) {
        if (renderers[i]!=key) continue;
        if (desc) return false;
        desc=descriptors[i];
    }
    if (!desc || Load<uintptr_t>(desc,0x10)!=rig.hierarchy) return false;
    const auto size=Load<uint32_t>(desc,0x20);
    const auto bones=Load<const int32_t*>(desc,0x38);
    const auto palette=Load<const uint32_t*>(desc,0x40);
    if (size<2 || size>65536 || !bones || !palette) return false;
    ArmSlots resolved=emptyArmSlots;
    for (size_t i=0; i<count; ++i) {
        const auto index=palette[i];
        if (index>=size) return false;
        if (!index) continue;
        for (size_t j=0; j<resolved.size(); ++j) {
            if (rig.indices[j]<0 || rig.indices[j]!=bones[index]) continue;
            resolved[j]=resolved[j]==-1 ? static_cast<int32_t>(i) : -2;
        }
    }
    if (resolved[1]<0 || resolved[2]<0 || resolved[3]<0) return false;
    // Only on this caller, while the original still owns renderer and mesh:
    // same bindposes and count used just above us by 0xf42b0 / 0x1e3710.
    const auto mesh=Load<const void*>(reinterpret_cast<const void*>(key),0x298);
    const auto data=mesh ? Load<const void*>(mesh,0x38) : nullptr;
    if (!data || Load<uint32_t>(data,0x100)!=count) return false;
    const auto array=Load<const void*>(data,0xf0);
    if (!array) return false;
    for (size_t i=0; i<resolved.size(); ++i)
        if (resolved[i]>=0) bind[i]=Load<Matrix>(array,sizeof(Matrix)*resolved[i]);
    slots=resolved;
    return true;
}

inline void SkinPacked(SkinEvent& e, uint32_t caller, size_t count,
                       const Matrix* input=nullptr,uintptr_t output=0) {
    // The one-matrix calls at 0x1e1d8c/0x1e1dde only write the renderer root.
    const uint32_t destination=caller==0x1e1da7 ? 1 : caller==0x1e1e11 ? 2 : 0;
    if (!destination || !count || !e.stamp.capture) return;
    uint32_t mask=0;
    for (size_t i=0; i<e.slots.size(); ++i)
        if (e.slots[i]>=0 && static_cast<size_t>(e.slots[i])<count) mask|=1u<<i;
    e.destinations|=destination;
    e.packMask|=mask;
    e.packed=Tick();
    if (destination==1 && input && output && count<=4096) {
        if (e.packedBytes) { e.identical=0; return; }
        e.packedStart=output;
        e.packedBytes=static_cast<uint32_t>(48*count);
        e.ringTick=e.packed;
        for (size_t i=0;i<e.slots.size();++i)
            if ((mask&(1u<<i)) && !std::memcmp(&input[e.slots[i]],&e.values[i],sizeof(Matrix))) e.identical|=1u<<i;
    }
}
struct Event {
    enum class Kind { Fence, Write, Native } kind;
    FenceTicket fence;
    WriterTicket write;
    NativeEvent native;
    int64_t returned = 0;
};

// Multiple producers, one game-thread reader. Never block a job or consume
// a half-published record. Reservations survive a capture ending mid-call.
template<class T, size_t N> class Queue {
    struct Cell { std::atomic<bool> ready{false}; T value{}; };
    std::array<Cell, N> cells_{};
    std::atomic<uint64_t> head_{0}, tail_{0};
public:
    bool Push(const T& value) {
        uint64_t seq = head_.load(std::memory_order_relaxed);
        for (int attempt = 0; attempt < 4; ++attempt) {
            if (seq - tail_.load(std::memory_order_acquire) >= N) return false;
            if (head_.compare_exchange_strong(seq, seq + 1, std::memory_order_relaxed)) {
                auto& slot = cells_[seq % N];
                slot.value = value;
                slot.ready.store(true, std::memory_order_release);
                return true;
            }
        }
        return false;
    }
    bool Pop(T& value) {
        const auto seq = tail_.load(std::memory_order_relaxed);
        auto& slot = cells_[seq % N];
        if (!slot.ready.load(std::memory_order_acquire)) return false;
        value = slot.value;
        slot.ready.store(false, std::memory_order_release);
        tail_.store(seq + 1, std::memory_order_release);
        return true;
    }
    uint64_t Pending() const { return head_.load() - tail_.load(); }
};

class MorphTrace {
    SRWLOCK lock_ = SRWLOCK_INIT;
    std::atomic<uint64_t> active_{0};
    std::atomic<bool> mapped_{false};
    std::atomic<int64_t> livePublication_{0};
    std::atomic<uint64_t> liveGroup_{0};
    std::atomic<uintptr_t> rigKey_{0};
    std::atomic<uint32_t> drops_{0}, stale_{0}, direct_{0}, skinCalls_{0};
    std::atomic<uint32_t> inflight_{0};
    TraceTarget target_{};
    FenceTicket fence_{};
    Queue<Event, 1024> events_;
    Queue<SkinEvent, 512> skins_;
    Queue<StoreEvent, 1024> stores_;
    Queue<UploadSpan,128> uploads_;

    bool ReadLock(uint64_t capture) {
        if (!capture || !mapped_) return false;
        if (!TryAcquireSRWLockShared(&lock_)) { ++drops_; return false; }
        if (target_.stamp.capture == capture && active_ == capture && mapped_) return true;
        ReleaseSRWLockShared(&lock_);
        return false;
    }

    static Stamp Here(Stamp s) {
        s.tick = Tick();
        s.tid = GetCurrentThreadId();
        return s;
    }

    void Push(const Event& e, uint64_t capture) {
        if (active_ != capture) ++stale_;
        else if (!events_.Push(e)) ++drops_;
    }

public:
    uint64_t Active() const { return active_.load(std::memory_order_acquire); }
    void Start(uint64_t capture) {
        livePublication_ = 0;
        drops_ = stale_ = direct_ = skinCalls_ = 0;
        active_.store(capture, std::memory_order_release);
    }
    void Stop() { active_.store(0, std::memory_order_release); }
    bool Target(const TraceTarget& value) {
        if (!TryAcquireSRWLockExclusive(&lock_)) { mapped_ = false; ++drops_; return false; }
        if (value.stamp.capture != target_.stamp.capture || value.stamp.generation != target_.stamp.generation) {
            fence_ = {};
            livePublication_ = 0;
        }
        target_ = value;
        rigKey_ = value.rig.hierarchy;
        mapped_ = true;
        ReleaseSRWLockExclusive(&lock_);
        return true;
    }
    int64_t Publish(Stamp stamp, JobIdentity job) {
        livePublication_ = 0;
        if (!job.group || !mapped_) return 0;
        if (!TryAcquireSRWLockExclusive(&lock_)) { ++drops_; return 0; }
        if (stamp.capture != target_.stamp.capture || stamp.generation != target_.stamp.generation ||
            stamp.capture != Active()) { ReleaseSRWLockExclusive(&lock_); ++drops_; return 0; }
        const auto tick = Tick();
        fence_ = {stamp, tick, job};
        liveGroup_ = job.group;
        livePublication_ = tick;
        ReleaseSRWLockExclusive(&lock_);
        return tick;
    }

    FenceTicket Enter(JobIdentity job, const char* boundary) {
        const auto capture = Active();
        if (!capture || !job.group || job.group != liveGroup_ || !livePublication_) return {};
        const auto entered = Tick();
        if (!ReadLock(capture)) return {};
        auto t = fence_;
        ReleaseSRWLockShared(&lock_);
        if (!(t.job == job) || t.stamp.capture != capture || !t.published ||
            t.published != livePublication_ || entered < t.published) return {};
        t.entered = entered;
        t.stamp.tid = GetCurrentThreadId();
        t.boundary = boundary;
        ++inflight_;
        return t;
    }
    void Return(FenceTicket t, bool cleared, int64_t returned) {
        if (!t.entered) return;
        auto key = t.published;
        if (cleared) livePublication_.compare_exchange_strong(key, 0);
        t.cleared = cleared;
        Event e{};
        e.kind = Event::Kind::Fence;
        e.fence = t;
        e.returned = returned;
        Push(e, t.stamp.capture);
        --inflight_;
    }

    WriterTicket EnterWriter(uintptr_t buffer, int32_t index, bool optimized) {
        const auto capture = Active();
        if (!buffer || !ReadLock(capture)) return {};
        WriterTicket ticket{};
        if (target_.buffer == buffer) {
            ticket.slots = target_.slots;
            ticket.optimized = optimized;
            if (!optimized) {
                ++direct_;
                for (size_t i = 0; i < ticket.slots.size(); ++i)
                    if (index >= 0 && ticket.slots[i] == index) ticket.bone |= 1U << i;
            }
            if (optimized || ticket.bone) {
                ticket.stamp = Here(target_.stamp);
                ticket.stamp.run = target_.writerRun;
                ++inflight_;
            }
        }
        ReleaseSRWLockShared(&lock_);
        return ticket;
    }

    void LeaveWriter(const WriterTicket& t) {
        if (!t.stamp.capture) return;
        Event e{};
        e.returned = Tick();
        e.kind = Event::Kind::Write;
        e.write = t;
        Push(e, t.stamp.capture);
        --inflight_;
    }

    NativeEvent EnterNative(uintptr_t key, bool binding, const char* name, int32_t arg = 0) {
        const auto capture = Active();
        if (!key || !ReadLock(capture)) return {};
        NativeEvent e{};
        if ((binding ? target_.binding : target_.animator) == key) {
            e = {Here(target_.stamp), name, arg};
            if (binding) { e.slots=target_.slots; e.keys=target_.rig.keys; }
            ++inflight_;
        }
        ReleaseSRWLockShared(&lock_);
        return e;
    }
    void LeaveNative(const NativeEvent& t) {
        if (!t.stamp.capture) return;
        Event e{};
        e.returned = Tick();
        e.kind = Event::Kind::Native;
        e.native = t;
        Push(e, t.stamp.capture);
        --inflight_;
    }

    SkinEvent EnterSkin(uintptr_t renderer, const Matrix* input, size_t count, uint32_t caller,
                        const SkinBatch& batch={}) {
        const auto capture = Active();
        if (!capture || !input || !count) return {};
        ++skinCalls_;
        if (!ReadLock(capture)) return {};
        SkinEvent e{};
        const auto stamp=Here(target_.stamp);
        const auto rig=target_.rig;
        for (size_t j = 0; j < target_.meshCount; ++j) {
            const auto& mesh = target_.meshes[j];
            if (mesh.renderer != renderer || mesh.count != count) continue;
            e.renderer = mesh.instance;
            e.slots = mesh.slots;
            break;
        }
        ReleaseSRWLockShared(&lock_);
        if (batch.capture==capture && caller==batch.matrixCaller) {
            e.began=batch.began;
            ArmSlots nativeSlots=emptyArmSlots;
            if (SkinHierarchy(batch,renderer,count,rig,nativeSlots,e.bind)) {
                const auto id=native::Load<int32_t>(reinterpret_cast<const void*>(renderer),8);
                e.map=!e.renderer ? 1u : (e.renderer==id && e.slots==nativeSlots ? 2u : 3u);
                e.renderer=id;
                e.slots=nativeSlots;
            }
        }
        if (!e.renderer) return {};
        e.stamp=stamp;
        e.caller=caller;
        ++inflight_;
        for (size_t i = 0; i < e.slots.size(); ++i) {
            if (e.slots[i] < 0 || static_cast<size_t>(e.slots[i]) >= count) continue;
            e.mask |= 1U << i;
            std::memcpy(&e.values[i], &input[e.slots[i]], sizeof(Matrix));
        }
        return e;
    }
    void LeaveSkin(SkinEvent& e) {
        if (!e.stamp.capture) return;
        e.returned=Tick();
        if (e.stamp.capture != Active()) ++stale_;
        else if (!skins_.Push(e)) ++drops_;
        --inflight_;
    }

    bool Pop(Event& event) { return events_.Pop(event); }
    bool Pop(UploadSpan& span) { return uploads_.Pop(span); }
    void Submit(UploadSpan span) {
        if (span.capture && span.capture==Active() && !uploads_.Push(span)) ++drops_;
    }
    // Match the existing store's TransformAccess. Only inspect arguments
    // already owned by the caller, never query the scene on a worker.
    StoreEvent EnterStore(const void* access, uint32_t caller, uint32_t channels, const void* q, bool world=false) {
        const auto capture=Active();
        if (!capture || !access || !q) return {};
        const auto hierarchy=native::Load<uintptr_t>(access,0);
        if (!hierarchy || hierarchy!=rigKey_ || !ReadLock(capture)) return {};
        const auto index=native::Load<int32_t>(access,8);
        StoreEvent e{};
        if (index>=0 && target_.rig.hierarchy==hierarchy) {
            for (size_t i=0; i<target_.rig.indices.size(); ++i) {
                if (index!=target_.rig.indices[i]) continue;
                e.mask|=1u<<i;
                e.caller=caller;
                e.channels=channels;
                e.stamp=Here(target_.stamp);
                e.world=world;
                if (channels&2) e.input=native::Load<Rotation>(q,0);
                else {
                    const auto v=native::Load<Vector>(q,0);
                    e.input={v.x,v.y,v.z,0};
                }
                ++inflight_;
                break;
            }
        }
        ReleaseSRWLockShared(&lock_);
        return e;
    }

    // Transform.set_rotation converts world to local and inlines the
    // hierarchy store at UP+E3BE4 instead of calling the usual local setter.
    StoreEvent EnterWorldRotation(const void* transform, uint32_t caller, const void* input) {
        if (!transform) return {};
        return EnterStore(static_cast<const unsigned char*>(transform)+0x38,caller,2,input,true);
    }

    // The optimized Animator path inlines all TRS stores. In this build it
    // iterates non-null native transforms at [1,count) if table+18h is set.
    StoreEvent EnterBulk(const void* table, uint32_t caller) {
        const auto capture=Active();
        if (!capture || !table || !native::Load<uintptr_t>(table,0x18)) return {};
        const auto count=native::Load<int32_t>(table,0);
        const auto transforms=native::Load<const uintptr_t*>(table,8);
        if (!transforms || count<=1 || count>4096 || !ReadLock(capture)) return {};
        const auto rig=target_.rig;
        const auto stamp=Here(target_.stamp);
        ReleaseSRWLockShared(&lock_);
        if (!rig.hierarchy) return {};
        StoreEvent e{};
        for (int32_t i=1;i<count;++i) {
            const auto key=transforms[i];
            if (!key) continue;
            for (size_t j=0; j<rig.keys.size(); ++j) {
                if (key!=rig.keys[j]) continue;
                const auto p=reinterpret_cast<const void*>(key);
                if (native::Load<uintptr_t>(p,0x38)==rig.hierarchy && native::Load<int32_t>(p,0x40)==rig.indices[j])
                    e.mask|=1u<<j;
            }
        }
        if (e.mask) {
            e.stamp=stamp;
            e.caller=caller;
            e.channels=7;
            ++inflight_;
        }
        return e;
    }

    void LeaveStore(StoreEvent& e, int changed=-1) {
        if (!e.stamp.capture) return;
        e.returned=Tick();
        e.changed=changed;
        if (e.stamp.capture!=Active()) ++stale_;
        else if (!stores_.Push(e)) ++drops_;
        --inflight_;
    }

    bool Pop(StoreEvent& event) { return stores_.Pop(event); }
    bool Pop(SkinEvent& event) { return skins_.Pop(event); }
    uint32_t Drops() const { return drops_; }
    uint32_t Stale() const { return stale_; }
    uint32_t Direct() const { return direct_; }
    uint32_t SkinCalls() const { return skinCalls_; }
    uint64_t Pending() const { return events_.Pending()+skins_.Pending()+stores_.Pending()+inflight_.load(); }
};

// Unboxed ApplyBoneToAnimatorTransJob, for this PE only. The table is
// read only inside the owning Execute call. Slots are input-array indices,
// not indices of the compact output, the traversal tree or HumanBodyBones.
inline void ReadCompactMap(WriterTicket& t, const void* job) {
    if (!t.stamp.capture || !t.optimized) return;
    using native::Load;
    t.output.key=JobBuffer(job);
    t.force = Load<uint8_t>(job, 0) != 0;
    t.count = Load<uint16_t>(job, 0x28);
    const auto indices = Load<const uint16_t*>(job, 0x30);
    const auto base = Load<int32_t>(job, 0x10);
    const auto poses = Load<int32_t>(job, 0x20);
    const auto input = Load<const unsigned char*>(job, 0x18);
    if (!t.count || t.count > 4096 || !indices || !input || base <= 0 || poses <= 0 || poses > 4096 ||
        !Load<uintptr_t>(job, 0x40) || !Load<uintptr_t>(job, 0x48) || !Load<uintptr_t>(job, 0x50) ||
        !Load<uintptr_t>(job, 0x70) || !Load<uintptr_t>(job, 0x78)) return;
    t.valid = true;
    std::bitset<4096> cleared;
    for (uint32_t i = 0; i < t.count; ++i) {
        if (indices[i] >= base || indices[i] >= poses) continue;
        ++t.eligible;
        const bool selected = t.force || (!cleared[indices[i]] && input[40ULL * indices[i] + 36] != 0);
        // 0xBD666BC writes the cleared pose back at the loop ordinal i.
        if (selected) { ++t.expected; cleared[i] = true; }
        for (size_t j = 0; j < t.slots.size(); ++j) {
            if (indices[i] != t.slots[j]) continue;
            if (t.output.ordinal[j]!=-1) t.valid=false;
            t.output.ordinal[j]=static_cast<int32_t>(i);
            t.mapped |= 1U << j;
            if (selected) {
                t.output.conversion[j]=static_cast<int32_t>(t.expected);
                t.selected |= 1U << j;
            }
        }
    }
}

inline void FinishCompact(WriterTicket& t) {
    // The force/dirty prediction alone is insufficient. Corroborate the
    // entire pass with one FromMaya return per executed store branch.
    if (t.valid && t.expected && t.conversions == t.expected) t.issued = t.selected;
}
} // namespace skeleton
