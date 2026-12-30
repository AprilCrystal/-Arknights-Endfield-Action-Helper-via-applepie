#pragma once
#include "RenderProof.h"

namespace skeleton::trial {
// AMK2 input is shoulder-relative in world axes, already scaled by this
// frame's two link lengths. The anatomical pole keeps the elbow out and low.
inline bool LargeReach(const ArmPose& p,uint64_t gen,float weight,Vector worldGoal,
                       const Basis& body,ik::Result& out) {
    if (!Connected(p) || !gen || !(weight>=0 && weight<=1) || !worldGoal.Finite() ||
        !(std::abs(std::abs(body.x.Dot(body.y.Cross(body.z)))-1.f)<.001f)) return false;
    const auto& basis=p[1].parentBasis;
    const auto base=ik::Forward(p,ik::Original(p));
    const auto hand=basis.Apply(base.hand);
    const float length=ik::Length(basis.Apply(base.elbow))+ik::Length(basis.Apply(base.hand-base.elbow));
    const auto requested=ik::Length(worldGoal);
    if (!(length>.02f && requested>=.3799f*length && requested<=.9551f*length) ||
        ik::Length(hand-(p[3].world-p[1].world))>6.e-4f) return false;
    const auto pole=body.Apply({.9f,-.58f,.08f});
    if (ik::Length(ik::Project(pole,ik::Unit(worldGoal)))<.1f) return false;

    // A fresh bend plane prevents a previous character or a previous frame's
    // IK result from becoming the source animation.
    ik::Bend history{};
    ik::Result target{};
    if (!ik::Solve(p,gen,{worldGoal,pole,1.f},history,target) || target.clamped ||
        ik::Length(target.predicted.hand-worldGoal)>2.e-5f) return false;
    const auto full=ik::Forward(p,target.overlay);
    const float cosine=ik::Unit(full.elbow).Dot(ik::Unit(full.hand-full.elbow));
    // 20..140 degrees of flexion at full reach. Keep the shortest rotation
    // away from the ambiguous half-turn on both joints (cos(170 / 2)).
    if (!(cosine>=-.766045f && cosine<=.939693f) ||
        std::abs(target.baseline.upper.Dot(target.overlay.upper))<.08715574f ||
        std::abs(target.baseline.lower.Dot(target.overlay.lower))<.08715574f) return false;
    target.overlay.upper=ik::Slerp(target.baseline.upper,target.overlay.upper,weight);
    target.overlay.lower=ik::Slerp(target.baseline.lower,target.overlay.lower,weight);
    const auto fk=ik::Forward(p,target.overlay);
    target.predicted={basis.Apply(fk.elbow),basis.Apply(fk.hand)};
    const float motion=ik::Length(target.predicted.hand-hand);
    if (!(motion<=1.95f*length && motion<1.2f) || !target.predicted.elbow.Finite() ||
        !target.overlay.upper.Valid() || !target.overlay.lower.Valid()) return false;
    out=target;
    return true;
}
} // namespace skeleton::trial
