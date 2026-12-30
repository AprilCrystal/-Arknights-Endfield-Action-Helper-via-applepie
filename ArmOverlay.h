#pragma once
#include "PoseDrive.h"

namespace skeleton::ik {
// Call only in the appropriate Animation lease scope. Read returns the two
// current local rotations. Set(bit,q) touches just the upper (1) or lower (2)
// arm. Only the separate trial adapter supplies a managed game setter.
template<class Arm>
bool Restore(Arm& arm, RestorePair& record, uint64_t rig) {
    if (!record.pending) return true;
    if (!rig || rig!=record.generation) return false;
    Angles now{},next{};
    for (unsigned bit:{1u,2u}) {
        if (!(record.pending&bit)) continue;
        if (!arm.Read(now)) return false;
        if (record.Plan(rig,now,next)&bit)
            arm.Set(bit,bit==1 ? next.upper : next.lower);
    }
    if (!arm.Read(now)) return false;
    record.Plan(rig,now,next);
    return !record.pending;
}

template<class Arm>
bool Apply(Arm& arm, RestorePair& record, uint64_t rig, const Result& result) {
    if (record.pending || !rig) return false;
    const auto& base=result.baseline;
    const auto& goal=result.overlay;
    Angles now{};
    if (!arm.Read(now) || !SameRotation(now.upper,base.upper) || !SameRotation(now.lower,base.lower) ||
        !record.Begin(rig,base,goal)) return false;
    if (!record.pending) return true;
    const auto needed=record.pending;
    record.pending=0;
    bool ok=true;
    if (needed&1) {
        record.pending=1;
        ok=arm.Set(1,goal.upper);
    }
    if (ok && (needed&2)) {
        ok=arm.Read(now) && SameRotation(now.upper,goal.upper) && SameRotation(now.lower,base.lower);
        if (ok) {
            record.pending|=2;
            ok=arm.Set(2,goal.lower);
        }
    }
    if (ok && arm.Read(now) && SameRotation(now.upper,goal.upper) && SameRotation(now.lower,goal.lower)) return true;
    // Re-evaluate ownership of each joint even if only one setter failed.
    // Leave unresolved joints pending for the next cleanup checkpoint.
    Restore(arm,record,rig);
    return false;
}
} // namespace skeleton::ik
