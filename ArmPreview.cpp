// Offline only. Read one complete clip and one continuous 72-frame window
// of original animation, then run the same bounded solver as the plugin.
#define NOMINMAX
#define ACTIONMOD_CAPTURE_DIR L""
#include "TrialSequence.h"
#include <iostream>
#include <iomanip>
using namespace skeleton;

static std::istream& operator>>(std::istream& s,Vector& v) { return s>>v.x>>v.y>>v.z; }
static std::istream& operator>>(std::istream& s,Rotation& q) { return s>>q.x>>q.y>>q.z>>q.w; }
static std::ostream& operator<<(std::ostream& s,Vector v) { return s<<v.x<<' '<<v.y<<' '<<v.z; }

int main(int argc,char**) {
    std::string header;
    if (!std::getline(std::cin,header)) return 2;
    const auto r=trial::ParseRequest(header);
    if (!r.clip.count) return 3;
    std::cout<<std::setprecision(9);
    ik::Bend history;
    int first=0;
    unsigned generation=0;
    for (int t=0;t<72;++t) {
        ArmPose pose{};
        auto& basis=pose[1].parentBasis;
        Basis body;
        int frame=0;
        unsigned gen=0;
        std::cin>>frame>>gen>>basis.x>>basis.y>>basis.z>>body.x>>body.y>>body.z;
        for (auto& j:pose) std::cin>>j.index>>j.parent>>j.local>>j.rotation>>j.world>>j.scale;
        if (!t) { first=frame; generation=gen; }
        if (!std::cin || !gen || gen!=generation || frame!=first+t || !trial::Connected(pose)) return 4;
        const auto key=r.clip.At(t);
        const auto offset=trial::ClipTarget(r.clip,pose,body,key.offset);
        const auto weight=ik::Smooth((t+1)/18.f)*ik::Smooth((72-t)/22.f)*key.gain;
        ik::Result result;
        if (!(r.clip.large ? trial::LargeReach(pose,gen,weight,offset,body,result) :
              trial::Reach(pose,gen,weight,false,history,result,offset,true))) return 5;
        const auto turn=(std::max)(trial::Distance(result.overlay.upper,result.baseline.upper),
                                   trial::Distance(result.overlay.lower,result.baseline.lower));
        const float angle=4.f*std::asin(turn*.5f)*57.2957795f;
        const auto hand=basis.Apply(ik::Forward(pose,result.baseline).hand);
        std::cout<<frame<<' '<<weight<<' '<<angle<<' '<<result.clamped<<' '<<offset<<' '
                 <<result.reachable-hand<<' '<<result.predicted.hand-hand;
        if (argc>1) {
            const auto fk=ik::Forward(pose,result.baseline);
            std::cout<<' '<<result.predicted.elbow-basis.Apply(fk.elbow)<<' '
                     <<trial::Distance(result.overlay.upper,result.baseline.upper)<<' '
                     <<trial::Distance(result.overlay.lower,result.baseline.lower);
        }
        std::cout<<'\n';
    }
    return 0;
}

