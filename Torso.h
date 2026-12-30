#pragma once
#include "TrackedArm.h"

namespace skeleton {
struct BonePath {
    int32_t id=0;
    std::vector<int32_t> path;
};

// Only the major Humanoid roles. Slot 21 below is Unity's UpperChest (54).
struct BodyPose {
    static constexpr size_t count=22;
    using Paths=std::array<BonePath,count>;
    std::array<Pose,count> joints{};
    Basis axes{};
    bool calibrated=false;
    unsigned reference=0; // 1 feet, 2 knees
    static constexpr size_t Role(size_t i) { return i==21 ? 54 : i; }

    bool Orient() {
        reference=0;
        const auto w=[&](int i){return joints[i].world;};
        const auto right=w(14)-w(13);
        const auto up=(w(13)+w(14)-w(1)-w(2))*.5f;
        const auto hips=w(2)-w(1);
        if (ik::Length(right)<.04f || ik::Length(up)<.04f || ik::Length(hips)<.04f ||
            ik::Unit(hips).Dot(ik::Unit(right))<.65f) return false;
        Basis feet{},knees{};
        const auto a=w(19)-w(5),b=w(20)-w(6);
        const bool standing=ik::Length(a)>.01f && ik::Length(b)>.01f &&
            ik::BodyAxes(right,up,ik::Unit(a)+ik::Unit(b),feet) &&
            ik::Unit(a).Dot(feet.z)>.2f && ik::Unit(b).Dot(feet.z)>.2f;
        // A toe bone may point almost straight down. The two signed
        // knee offsets from the hip-ankle lines give an independent front.
        Vector bend[2]{};
        for (int i=0;i<2;++i) {
            const auto leg=w(5+i)-w(1+i);
            if (ik::Length(leg)>.08f)
                bend[i]=ik::Project(w(3+i)-w(1+i),ik::Unit(leg));
        }
        const bool flexed=ik::BodyAxes(right,up,bend[0]+bend[1],knees) &&
            bend[0].Dot(knees.z)>.008f && bend[1].Dot(knees.z)>.008f;
        if (!standing && !flexed) return false;
        if (standing && flexed && feet.z.Dot(knees.z)<0) return false;
        axes=standing ? feet : knees;
        reference=standing ? 1u : 2u;
        return true;
    }
    bool Read(const void* root,const Paths& paths,uintptr_t hierarchy,const ArmPose& arm) {
        native::Hierarchy h{};
        if (h.Open(root) || reinterpret_cast<uintptr_t>(h.data)!=hierarchy) return false;
        for (size_t i=0;i<count;++i) {
            if (!paths[i].id || !h.Same(root)) return false;
            const auto bone=native::Follow(root,paths[i].path,paths[i].id);
            if (!bone || h.Read(bone,joints[i])) return false;
            for (size_t j=0;j<i;++j) if (joints[i].index==joints[j].index) return false;
        }
        for (size_t i=0;i<4;++i) {
            const auto& p=joints[12+2*i];
            if (p.index!=arm[i].index || !ik::SameRotation(p.rotation,arm[i].rotation) ||
                ik::Length(p.world-arm[i].world)>.0004f) return false;
        }
        calibrated=Orient();
        return h.Same(root);
    }
};
} // namespace skeleton

