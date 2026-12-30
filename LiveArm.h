#pragma once
#include "AnimationLease.h"
#include "TrialSequence.h"

namespace skeleton::trial {
// All managed objects are reacquired via strong handles, never from a saved
// native key. The only writable managed property is Transform.localRotation.
class LiveArm {
#ifdef ACTIONMOD_OFFLINE
    friend struct AdapterTest;
#endif
    APH_Owner owner_=0;
    APH_RuntimeApi runtime_{};
    APH_LifecycleApi life_{};
    APH_WriteApi writes_{};
    AnimationLease lease_{};
    ik::RestorePair record_{};
    uint32_t (*hold_)(void*,bool)=nullptr;
    void* (*get_)(uint32_t)=nullptr;
    void (*free_)(uint32_t)=nullptr;
    void* (*invoke_)(const void*,void*,void**,void**)=nullptr;
    const void* setter_=nullptr;
    uint64_t identity_=0,epoch_=0,generation_=0;
    std::atomic<DWORD> thread_{0};
    std::atomic<bool> stopping_{false},owned_{false};
    bool retiring_=false;
    // Controller, entity, animator, root, clavicle, upper arm, forearm, hand.
    std::array<uint32_t,8> handles_{};
    Identity id_{};
    ArmSlots instances_{};

    APH_Result Signal(uint32_t op,uint64_t identity=0) const {
        const APH_RuntimeUpdate update{sizeof(update),op,identity,GetCurrentThreadId(),0};
        return runtime_.update(owner_,&update);
    }
    bool SameObjects(const std::array<void*,8>& objects) const {
        for (size_t i=0;i<handles_.size();++i) if (!objects[i] || get_(handles_[i])!=objects[i]) return false;
        return true;
    }
    void DropRoots() {
        for (auto& handle:handles_) {
            if (handle) free_(handle);
            handle=0;
        }
        setter_=nullptr;
        identity_=epoch_=generation_=0;
        id_={}; record_={}; instances_={}; retiring_=false;
        owned_=false;
    }
    bool Open(native::Hierarchy& h,std::array<const void*,4>& bones) const {
        if (!OnThread() || !owned_ || !setter_ || !current() || !get_(handles_[0]) || !get_(handles_[1])) return false;
        const auto a=native::Object(get_(handles_[2]),id_.animatorId);
        const auto root=native::Object(get_(handles_[3]),id_.rootId);
        if (!a || reinterpret_cast<uintptr_t>(a)!=id_.animator || h.Open(root) ||
            reinterpret_cast<uintptr_t>(h.data)!=id_.rig.hierarchy) return false;
        for (size_t i=0;i<4;++i) {
            const auto bone=native::Object(get_(handles_[i+4]),instances_[i]);
            const auto ix=id_.rig.indices[i];
            if (!bone || reinterpret_cast<uintptr_t>(bone)!=id_.rig.keys[i] || !h.Same(bone) ||
                ix<0 || ix>=h.capacity || native::Load<int32_t>(bone,0x40)!=ix ||
                (i && h.parents[ix]!=id_.rig.indices[i-1])) return false;
            bones[i]=bone;
        }
        return h.Same(root);
    }

public:
    bool Bind(const applepie::Client& host,HMODULE assembly) {
        if (owner_) return hold_ && get_ && free_ && invoke_;
        if (!lease_.Bind(host) || host.Service(runtime_)!=APH_OK || host.Service(life_)!=APH_OK ||
            host.Service(writes_)!=APH_OK) return false;
        hold_=reinterpret_cast<decltype(hold_)>(GetProcAddress(assembly,"il2cpp_gchandle_new"));
        get_=reinterpret_cast<decltype(get_)>(GetProcAddress(assembly,"il2cpp_gchandle_get_target"));
        free_=reinterpret_cast<decltype(free_)>(GetProcAddress(assembly,"il2cpp_gchandle_free"));
        invoke_=reinterpret_cast<decltype(invoke_)>(GetProcAddress(assembly,"il2cpp_runtime_invoke"));
        if (!hold_ || !get_ || !free_ || !invoke_) return false;
        owner_=host.owner();
        return true;
    }
    bool Stopping() const { return stopping_; }
    bool OnThread() const { return !stopping_ && GetCurrentThreadId()==thread_.load(); }
    bool Bound() const { return owned_; }
    bool Pending() const { return record_.pending!=0; }
    bool current() const { return writes_.current && (writes_.current(owner_)&APH_ANIMATION); }
    uint64_t Generation() const { return generation_; }
    unsigned Mask() const { return record_.pending<<1; }
    // Called only from a verified GameApp.Update after an opt-in, never
    // from a worker, WindowProc, or a passive F8.
    APH_Result Live() {
        if (!owner_ || stopping_) return APH_E_UNAVAILABLE;
        if (thread_) return OnThread() ? APH_OK : APH_E_THREAD;
        APH_RuntimeSnapshot s{};
        if (runtime_.snapshot(sizeof(s),&s)!=APH_OK || s.state!=APH_RUNTIME_WAITING ||
            (s.source && s.source!=owner_)) return APH_E_CONFLICT;
        const auto claim=runtime_.claim_source(owner_);
        if (claim!=APH_OK) return claim;
        const auto result=Signal(APH_RUNTIME_SET_LIVE);
        if (result==APH_OK) thread_=GetCurrentThreadId();
        return result;
    }
    APH_Result Acquire(uint64_t epoch,const Identity& id,const ArmSlots& instances,const void* setter,
                       const std::array<void*,8>& objects) {
        if (!OnThread() || !epoch || !id.Valid() || !setter || Pending() || retiring_) return APH_E_STALE;
        const uint64_t identity=(uint64_t(id.uid)<<32) | static_cast<uint32_t>(id.animatorId);
        if (Bound()) {
            if (epoch!=epoch_ || identity_!=identity || !(id==id_) || setter!=setter_ ||
                instances!=instances_ || !SameObjects(objects)) return APH_E_STALE;
        } else {
            if (lease_.Refresh()!=APH_OK) return APH_E_BUSY;
            APH_RuntimeSnapshot s{};
            if (runtime_.snapshot(sizeof(s),&s)!=APH_OK || s.source!=owner_ || s.target_ready ||
                s.state!=APH_RUNTIME_LIVE || s.verified_thread!=GetCurrentThreadId()) return APH_E_STALE;
            for (size_t i=0;i<objects.size();++i) {
                if (!objects[i] || !(handles_[i]=hold_(objects[i],false)) || get_(handles_[i])!=objects[i]) {
                    DropRoots(); return APH_E_UNAVAILABLE;
                }
            }
            const auto result=Signal(APH_TARGET_BIND,identity);
            if (result!=APH_OK) { DropRoots(); return result; }
            id_=id; epoch_=epoch; instances_=instances; setter_=setter; identity_=identity; owned_=true;
            if (runtime_.snapshot(sizeof(s),&s)!=APH_OK || !s.target_ready || s.target_identity!=identity ||
                s.source!=owner_) return APH_E_STALE;
            generation_=s.target_generation;
        }
        return lease_.Acquire(epoch,identity,generation_);
    }

    bool Read(ik::Angles& out) const {
        native::Hierarchy h{};
        std::array<const void*,4> bones{};
        if (!Open(h,bones)) return false;
        out={h.locals[id_.rig.indices[1]].rotation,h.locals[id_.rig.indices[2]].rotation};
        return out.upper.Valid() && out.lower.Valid() && h.Same(bones[1]) && h.Same(bones[2]);
    }
    bool Set(unsigned bit,Rotation rotation) const {
        if ((bit!=1 && bit!=2) || !rotation.Valid()) return false;
        native::Hierarchy h{};
        std::array<const void*,4> bones{};
        if (!Open(h,bones)) return false;
        auto* transform=get_(handles_[4+bit]);
        void* args[]{&rotation};
        void* exception=nullptr;
        // This build's managed setter calls the hierarchy dependency helper.
        // Do not enter it with a live dependency. Never touch the raw TRS array.
        if (native::Object(transform,instances_[bit])!=bones[bit] || !h.Same(bones[bit])) return false;
        invoke_(setter_,transform,args,&exception);
        return !exception && h.Same(bones[bit]);
    }
    APH_Result Apply(const ik::Result& goal) {
        if (!OnThread() || !Bound() || retiring_ || Pending()) return APH_E_STALE;
        auto commit=[&]() -> APH_Result {
            return ik::Apply(*this,record_,generation_,goal) ? APH_OK : APH_E_CONFLICT;
        };
        return lease_.InScope(identity_,generation_,commit);
    }
    APH_Result Undo(const APH_Cleanup* cleanup=nullptr) {
        if (!Pending()) return APH_OK;
        if (!OnThread() || !Bound()) return APH_PENDING;
        auto restore=[&]() -> APH_Result {
            return ik::Restore(*this,record_,generation_) ? APH_OK : APH_PENDING;
        };
        return lease_.InScope(identity_,generation_,restore,cleanup);
    }
    // Core closes ordinary writes first. While cleanup is pending all
    // roots remain associated with the old target, never with its successor.
    APH_Result Retire() {
        if (!Bound()) return APH_OK;
        if (!OnThread()) return APH_PENDING;
        retiring_=true;
        const auto result=life_.prepare_target_change(owner_);
        if (result==APH_OK && !Pending() && lease_.Refresh()==APH_OK) {
            DropRoots();
            return APH_OK;
        }
        return result==APH_OK ? APH_PENDING : result;
    }
    void Checkpoint(bool disabling) {
        if (!OnThread()) return;
        if (Bound() && (retiring_ || disabling)) Retire();
        if (disabling) life_.checkpoint(owner_);
    }
    APH_Result Cleanup(const APH_Cleanup* c) {
        if (!c) return APH_E_ARGUMENT;
        if (!Bound()) return APH_OK;
        if (!OnThread()) return APH_PENDING;
        const auto result=Undo(c);
        if (result!=APH_OK) return result;
        if (c->reason==APH_CLEANUP_DISABLE && !retiring_) {
            // The resident observer completes target invalidation after
            // Core drains this lease. Do not re-enter prepare from restore.
            retiring_=true;
        }
        return APH_OK;
    }
    void Quit() {
        if (OnThread()) {
            Retire();
            Signal(APH_RUNTIME_BEGIN_STOP);
        }
        stopping_=true; // ApplicationQuit alone cannot attest VM shutdown.
    }
};
} // namespace skeleton::trial

