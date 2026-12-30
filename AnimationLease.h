#pragma once
#include "applepie_client.h"

// A caller must independently verify the live actor and stage before each use.
namespace skeleton {
class AnimationLease {
    APH_Owner owner_=0;
    APH_RuntimeApi runtime_{};
    APH_WriteApi writes_{};
    APH_WriteLease id_=0;
    APH_Access access_{};
    uint64_t identity_=0;
public:
    bool Bind(const applepie::Client& client) {
        if (id_) return false;
        owner_=client.owner();
        return owner_ && client.Service(runtime_)==APH_OK && client.Service(writes_)==APH_OK;
    }
    APH_WriteLease Id() const { return id_; }
    const APH_Access& Access() const { return access_; }

    APH_Result Acquire(uint64_t epoch,uint64_t identity,uint64_t generation) {
        APH_RuntimeSnapshot s{};
        if (!owner_ || !runtime_.snapshot || !writes_.request || !epoch || !identity || !generation)
            return APH_E_ARGUMENT;
        const auto status=runtime_.snapshot(sizeof(s),&s);
        if (status!=APH_OK) return status;
        if (!s.target_ready || s.state!=APH_RUNTIME_LIVE) return APH_E_UNAVAILABLE;
        if (s.verified_thread!=GetCurrentThreadId()) return APH_E_THREAD;
        if (s.target_identity!=identity || s.target_generation!=generation) return APH_E_STALE;
        if (id_ && (identity_!=identity || access_.activation_epoch!=epoch ||
                    access_.target_generation!=generation || access_.runtime_epoch!=s.runtime_epoch)) return APH_E_STALE;
        const APH_Access a{sizeof(a),APH_ACCESS_RUNTIME|APH_ACCESS_TARGET|APH_ACCESS_GAME_THREAD,
                           epoch,s.runtime_epoch,generation};
        const APH_WriteRequest request{sizeof(request),APH_ANIMATION,a};
        APH_WriteLease id=0;
        const auto result=writes_.request(owner_,&request,&id);
        if (result!=APH_OK) return result;
        if (!id || (id_ && id!=id_)) return APH_E_STALE;
        id_=id; access_=a; identity_=identity;
        return APH_OK;
    }

    template<class Work>
    APH_Result InScope(uint64_t identity,uint64_t generation,Work& work,const APH_Cleanup* cleanup=nullptr) const {
        if (!id_ || identity!=identity_ || generation!=access_.target_generation) return APH_E_STALE;
        if (cleanup && (!(cleanup->domains&APH_ANIMATION) || !(writes_.current(owner_)&APH_ANIMATION) ||
                        cleanup->access.activation_epoch!=access_.activation_epoch ||
                        cleanup->access.runtime_epoch!=access_.runtime_epoch ||
                        cleanup->access.target_generation!=generation)) return APH_E_STALE;
        APH_WriteCall call{};
        const auto admitted=writes_.enter(owner_,id_,&access_,&call);
        if (admitted!=APH_OK) return admitted;
        APH_Result result=APH_E_UNAVAILABLE,closed=APH_E_UNAVAILABLE;
        __try { result=work(); }
        __finally { closed=writes_.leave(&call); }
        return closed==APH_OK ? result : closed;
    }

    APH_Result Release() const { return id_ ? writes_.release(owner_,id_) : APH_OK; }

    // Core only commits the release after the restore callback returns.
    // A changed lease ID also proves that the old one has drained.
    APH_Result Refresh() {
        if (!id_) return APH_OK;
        APH_WriteStatus status{};
        const auto result=writes_.query(APH_ANIMATION,sizeof(status),&status);
        if (result!=APH_OK) return result;
        if (status.state!=APH_WRITE_FREE && status.owner==owner_ && status.lease==id_)
            return status.state==APH_WRITE_UNCERTAIN ? APH_E_NEEDS_RESTART : APH_PENDING;
        id_=0; access_={}; identity_=0;
        return APH_OK;
    }
};
} // namespace skeleton
