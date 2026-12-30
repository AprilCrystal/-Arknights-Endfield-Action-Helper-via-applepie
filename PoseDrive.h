#pragma once
#include "ArmIK.h"

// This controller only consumes and returns numeric pose data. It has no
// handle to the game and never stores the last output as a new baseline.
namespace skeleton::ik {
struct Control {
    Vector axis{};
    float gain=0;
    bool withdraw=false;
};

class Drive {
    uint64_t rig_=0;
    Bend bend_{};
    Weight mix_{};
    Vector aim_{},pole_{};
    float remaining_=0;
    bool relative_=false;
    bool active_=false;
    int64_t previous_=-1;
public:
    float WeightNow() const { return mix_.Value(); }
    bool Active() const { return active_; }
    Vector Target() const { return aim_; }
    Vector Reach(Vector original) const { return relative_ ? original+aim_ : aim_; }
    void Clear() { *this={}; }

    // target.reach is shoulder-relative. In offset mode it is instead
    // added to the hand position from this frame's animation.
    bool Track(uint64_t rig,Request target,float fade=.2f,float lifetime=0,bool offset=false) {
        if (!rig || !target.reach.Finite() || !target.pole.Finite() || !std::isfinite(target.weight)
            || !std::isfinite(fade) || !std::isfinite(lifetime) || lifetime<0) return false;
        if (rig!=rig_) Clear();
        rig_=rig;
        aim_=target.reach;
        pole_=target.pole;
        relative_=offset;
        active_=true;
        remaining_=lifetime;
        mix_.Set(target.weight,fade);
        return true;
    }

    void Withdraw(float seconds=.24f) {
        remaining_=0;
        mix_.Set(0,seconds);
    }

    bool Step(const ArmPose& p,uint64_t rig,int64_t frame,float dt,Control input,Result& result) {
        if (!rig || rig!=rig_) { Clear(); return false; }
        if (frame<=previous_ || !std::isfinite(dt) || dt<0 || !input.axis.Finite() ||
            !std::isfinite(input.gain)) return false;
        previous_=frame;
        if (input.withdraw) Withdraw();
        else if (active_) {
            const auto movement=Length(input.axis)>1 ? Unit(input.axis) : input.axis;
            aim_=aim_+movement*(.32f*(std::min)(dt,.1f));
            if (input.gain!=0) mix_.Set(mix_.to+input.gain*dt,.065f);
        }
        if (remaining_>0) {
            const float stay=(std::min)(dt,remaining_);
            remaining_-=stay;
            dt-=stay;
            mix_.Advance(stay);
            if (remaining_<=0) Withdraw();
        }
        const float w=mix_.Advance(dt);
        auto target=aim_;
        if (relative_) target=target+p[1].parentBasis.Apply(Forward(p,Original(p)).hand);
        if (!Solve(p,rig,{target,pole_,w},bend_,result)) { Clear(); return false; }
        if (mix_.to==0 && w==0) active_=false;
        return true;
    }
};

// A two-joint restoration record. Preserve a later game write independently
// on each joint. Never apply a previous character's baseline to its successor.
inline bool SameRotation(Rotation a,Rotation b) {
    if (!a.Valid() || !b.Valid()) return false;
    const float sign=a.Dot(b)<0 ? -1.f : 1.f;
    const auto d=Rotation{a.x-sign*b.x,a.y-sign*b.y,a.z-sign*b.z,a.w-sign*b.w};
    return d.Dot(d)<1.e-11f;
}

struct RestorePair {
    uint64_t generation=0;
    Angles original{},applied{};
    unsigned pending=0;

    bool Begin(uint64_t rig,Angles base,Angles target) {
        if (!rig || pending || !base.upper.Valid() || !base.lower.Valid() ||
            !target.upper.Valid() || !target.lower.Valid()) return false;
        generation=rig;
        original=base; applied=target;
        pending=(SameRotation(base.upper,target.upper) ? 0u : 1u) |
                (SameRotation(base.lower,target.lower) ? 0u : 2u);
        return true;
    }

    // Test the observed rotation before restoring, then call Plan again with
    // fresh readback. A write attempt alone never discards the record.
    unsigned Plan(uint64_t rig,Angles now,Angles& next) {
        next=now;
        if (generation!=rig || !pending) return 0;
        unsigned undo=0;
        auto joint=[&](unsigned bit,Rotation current,Rotation prior,Rotation expected,Rotation& out) {
            if (!(pending&bit) || !current.Valid()) return;
            if (SameRotation(current,expected)) { undo|=bit; out=prior; }
            else pending&=~bit;
        };
        joint(1,now.upper,original.upper,applied.upper,next.upper);
        joint(2,now.lower,original.lower,applied.lower,next.lower);
        return undo;
    }
};
} // namespace skeleton::ik
