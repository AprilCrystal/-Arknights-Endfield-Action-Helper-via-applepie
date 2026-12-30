#pragma once
#include "PoseRead.h"
#include <algorithm>

namespace skeleton::ik {

inline float Length(Vector v) { return std::sqrt(v.Dot(v)); }
inline Vector Unit(Vector v, Vector backup = {1,0,0}) {
    const float n=Length(v);
    return n>1.e-7f ? v*(1.f/n) : backup;
}
inline Rotation Unit(Rotation q) {
    const float n=std::sqrt(q.Dot(q));
    return n>1.e-7f ? Rotation{q.x/n,q.y/n,q.z/n,q.w/n} : Rotation{};
}
inline Vector Project(Vector v,Vector axis) { return v-axis*v.Dot(axis); }
inline Vector Perpendicular(Vector v) {
    return Unit(v.Cross(std::abs(v.y)<.8f ? Vector{0,1,0} : Vector{0,0,1}));
}
inline Rotation Align(Vector from,Vector to,Vector hint = {}) {
    const auto a=Unit(from),b=Unit(to);
    const auto cross=a.Cross(b);
    const float sine=Length(cross);
    const float cosine=std::clamp(a.Dot(b),-1.f,1.f);
    if (sine<1.e-6f) {
        if (cosine>=0) return {};
        const auto axis=Unit(Project(hint,a),Perpendicular(a));
        return {axis.x,axis.y,axis.z,0};
    }
    const auto half=.5f*std::atan2(sine,cosine);
    const auto v=cross*(std::sin(half)/sine);
    return {v.x,v.y,v.z,std::cos(half)};
}

inline Rotation Slerp(Rotation a, Rotation b, float weight) {
    if (weight<=0.f) return a;
    if (weight>=1.f) return b;
    a=Unit(a); b=Unit(b);
    float dot=a.Dot(b);
    if (dot<0) { b={-b.x,-b.y,-b.z,-b.w}; dot=-dot; }
    float l=1-weight,r=weight;
    if (dot<.9995f) {
        const float angle=std::acos(dot);
        l=std::sin(l*angle)/std::sin(angle);
        r=std::sin(r*angle)/std::sin(angle);
    }
    return Unit({a.x*l+b.x*r,a.y*l+b.y*r,a.z*l+b.z*r,a.w*l+b.w*r});
}

struct Angles { Rotation upper, lower; };
inline Angles Original(const ArmPose& pose) { return {pose[1].rotation,pose[2].rotation}; }

struct Segment { Vector elbow, hand; };
// From the shoulder in the upper arm's parent frame. Local translations
// and the hand orientation never need to be changed for a reach.
inline Segment Forward(const ArmPose& p, Angles q) {
    const auto first=p[1].scale.Scale(p[2].local);
    const auto second=p[1].scale.Scale(q.lower.Rotate(p[2].scale.Scale(p[3].local)));
    const auto elbow=q.upper.Rotate(first);
    return {elbow,elbow+q.upper.Rotate(second)};
}

struct Request {
    Vector reach; // hand displacement from shoulder in world axes (not an absolute point)
    Vector pole;  // optional elbow direction relative to the shoulder, also world axes
    float weight = 1;
};
struct Result {
    Angles baseline, overlay;
    Segment predicted; // shoulder-relative world axes, at requested weight
    Vector reachable;
    bool clamped=false;
};
struct Bend {
    Vector direction, pole;
    uint64_t generation=0;
    bool valid=false;
};

inline Vector BendDirection(Segment base, Vector axis, Vector pole, const Bend& previous) {
    const auto ref=Unit(base.hand,Unit(base.elbow));
    const auto rest=Project(base.elbow,ref);
    const auto transport=Align(ref,axis,rest);
    const auto fallback=previous.valid ?
        Align(previous.direction,axis,previous.pole).Rotate(previous.pole) : Perpendicular(axis);
    auto candidate=Length(rest)>.005f*Length(base.elbow) ? transport.Rotate(Unit(rest)) : fallback;
    const auto chosen=Project(pole,axis);
    // A measured elbow can be less than a millimetre off the wrist axis.
    // Keep its side when the pole is distinguishable at this limb scale.
    if (Length(chosen)>1.e-5f*Length(base.elbow)) candidate=Unit(chosen);
    // Slew the bend plane at a singularity, including transitions through
    // an almost straight arm. A reversal uses the old plane as the reference.
    if (previous.valid) {
        const auto current=Unit(Project(fallback,axis),Perpendicular(axis));
        const float angle=std::atan2(axis.Dot(current.Cross(candidate)),current.Dot(candidate));
        constexpr float step=.24f;
        if (std::abs(angle)>step) {
            const float a=std::copysign(step,angle);
            candidate=current*std::cos(a)+axis.Cross(current)*std::sin(a);
        }
    }
    return Unit(Project(candidate,axis),Perpendicular(axis));
}

// Pure operation. Each evaluation starts with this frame's original animation.
// Only the bend plane, never a prior output rotation, crosses frame boundaries.
inline bool Solve(const ArmPose& p, uint64_t generation, Request target, Bend& memory, Result& out) {
    if (memory.generation!=generation) memory={};
    if (!generation || !target.reach.Finite() || !target.pole.Finite() || !std::isfinite(target.weight)) return false;
    if (p[1].index<0 || p[2].index<0 || p[3].index<0 || p[2].parent!=p[1].index ||
        p[3].parent!=p[2].index || p[1].index==p[2].index || p[2].index==p[3].index || p[1].index==p[3].index ||
        !p[1].rotation.Valid() || !p[2].rotation.Valid()) return false;
    const auto scale=p[1].scale;
    // Nonuniform upstream scale is handled by the inverse parent basis.
    // An anisotropic *upper arm itself* would change forearm length as it bends.
    if (!scale.Finite() || scale.x<=0 || std::abs(scale.y-scale.x)>scale.x*1.e-4f ||
        std::abs(scale.z-scale.x)>scale.x*1.e-4f) return false;
    out={};
    out.baseline=out.overlay=Original(p);
    const auto base=Forward(p,out.baseline);
    const auto& basis=p[1].parentBasis;
    Vector reach,pole;
    if (!basis.ToLocal(target.reach,reach) || !basis.ToLocal(target.pole,pole)) return false;
    const float l=Length(base.elbow),r=Length(base.hand-base.elbow),distance=Length(reach);
    if (!(l>.001f && r>.001f && l<10 && r<10 && std::isfinite(distance))) return false;
    out.predicted={basis.Apply(base.elbow),basis.Apply(base.hand)};
    if (target.weight<=0.f) { memory={}; out.reachable=out.predicted.hand; return true; }
    const auto axis=Unit(reach,Unit(base.hand,Unit(base.elbow)));
    const float d=std::clamp(distance,(std::max)(std::abs(l-r),1.e-5f),l+r);
    out.clamped=std::abs(d-distance)>1.e-6f;
    const auto hand=axis*d;
    const auto bend=BendDirection(base,axis,pole,memory);
    const auto x=std::clamp((d*d+(l-r)*(l+r))/(2.f*d),-l,l);
    // Retarget supplies both measured links. Near full extension the
    // perpendicular component is much better conditioned than l*l - x*x.
    const bool exactPole=!out.clamped && std::abs(Length(pole)-l)<=1.e-6f*l &&
                          std::abs(Length(hand-pole)-r)<=1.e-6f*r;
    const auto height=exactPole ? Length(Project(pole,axis)) :
        std::sqrt((std::max)(0.f,(l-x)*(l+x)));
    const auto elbow=axis*x+bend*height;
    const auto upper=Unit(Align(base.elbow,elbow,bend)*out.baseline.upper);
    const auto aim=upper.Inverse().Rotate(hand-elbow);
    const auto lower=Unit(Align(out.baseline.lower.Rotate(p[2].scale.Scale(p[3].local)),
                                aim,upper.Inverse().Rotate(bend))*out.baseline.lower);
    out.reachable=basis.Apply(hand);
    out.overlay={Slerp(out.baseline.upper,upper,target.weight),Slerp(out.baseline.lower,lower,target.weight)};
    const auto fk=Forward(p,out.overlay);
    out.predicted={basis.Apply(fk.elbow),basis.Apply(fk.hand)};
    if (!out.overlay.upper.Valid() || !out.overlay.lower.Valid() || !out.predicted.elbow.Finite() ||
        !out.predicted.hand.Finite() || !out.reachable.Finite()) return false;
    memory={axis,bend,generation,true};
    return true;
}

inline float Smooth(float t) {
    t=std::clamp(t,0.f,1.f);
    return t*t*(3.f-2.f*t);
}
struct Weight {
    float from=0, to=0, elapsed=0, duration=0;
    float Value() const { return duration<=0 || elapsed>=duration ? to : from+(to-from)*Smooth(elapsed/duration); }
    void Set(float goal, float seconds) {
        if (!std::isfinite(goal) || !std::isfinite(seconds)) return;
        goal=std::clamp(goal,0.f,1.f);
        if (to==goal && (seconds>0 || Value()==goal)) return;
        from=Value(); to=goal; elapsed=0; duration=(std::max)(seconds,0.f);
    }
    float Advance(float dt) {
        if (std::isfinite(dt) && dt>0) elapsed=(std::min)(duration,elapsed+dt);
        return Value();
    }
};

} // namespace skeleton::ik

