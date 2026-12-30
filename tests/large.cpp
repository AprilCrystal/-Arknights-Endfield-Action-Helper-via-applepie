// Standalone numeric AMK2 tests. Input is tests/replay.py's passive FK data.
#define NOMINMAX
#define ACTIONMOD_CAPTURE_DIR L""
#include "../LargeReach.h"
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <limits>
#include <vector>

using namespace skeleton;
using ik::Length;
using trial::LargeReach;

static int checks;
#define CHECK(x) do { ++checks; if (!(x)) { std::printf("FAIL %d %s\n",__LINE__,#x); std::exit(1); } } while (0)
static std::istream& operator>>(std::istream& s,Vector& v) { return s>>v.x>>v.y>>v.z; }
static std::istream& operator>>(std::istream& s,Rotation& q) { return s>>q.x>>q.y>>q.z>>q.w; }
struct Sample { ArmPose arm{}; Basis body{}; };

static float span(const ArmPose& p) {
    const auto fk=ik::Forward(p,ik::Original(p));
    const auto& m=p[1].parentBasis;
    return Length(m.Apply(fk.elbow))+Length(m.Apply(fk.hand-fk.elbow));
}
static float angle(Rotation a,Rotation b) {
    return std::asin(.5f*trial::Distance(a,b))*229.183118f;
}
static Vector wave(int t) {
    // Independently sample actions/hello.json.
    const int at[]{0,18,30,43,56,71};
    const Vector out{.8f,.19f,.28f},in{.42f,.36f,.32f};
    const Vector keys[]{{.62f,.21f,.34f},in,out,in,out,{.58f,.19f,.34f}};
    int i=0;
    while (t>at[i+1]) ++i;
    return keys[i]+(keys[i+1]-keys[i])*ik::Smooth(float(t-at[i])/float(at[i+1]-at[i]));
}

static void limits(const Sample& s,unsigned gen) {
    auto p=s.arm;
    const auto& b=s.body;
    const auto goal=b.Apply(wave(20))*span(p);
    ik::Result o{};
    CHECK(!LargeReach(p,0,1,goal,b,o));
    CHECK(!LargeReach(p,gen,1.01f,goal,b,o));
    CHECK(!LargeReach(p,gen,std::numeric_limits<float>::quiet_NaN(),goal,b,o));
    CHECK(!LargeReach(p,gen,1,{},b,o));
    CHECK(!LargeReach(p,gen,1,b.x*span(p),b,o));
    CHECK(!LargeReach(p,gen,1,b.x*(.31f*span(p)),b,o));
    CHECK(!LargeReach(p,gen,1,b.Apply({.9f,-.58f,.08f})*(.6f*span(p)),b,o));
    CHECK(!LargeReach(p,gen,1,goal,{b.x,b.x,b.z},o));
    p[3].world.x+=.01f;
    CHECK(!LargeReach(p,gen,1,goal,b,o));
    p=s.arm; p[2].parent=p[0].index;
    CHECK(!LargeReach(p,gen,1,goal,b,o));
    for (float ratio:{.93f,1.f,1.07f}) {
        p=s.arm;
        p[2].local=p[2].local*ratio;
        p[3].local=p[3].local*(2.f-ratio);
        const auto base=ik::Forward(p,ik::Original(p));
        p[2].world=p[1].world+p[1].parentBasis.Apply(base.elbow);
        p[3].world=p[1].world+p[1].parentBasis.Apply(base.hand);
        const auto target=b.Apply(wave(29))*span(p);
        CHECK(LargeReach(p,gen,1,target,b,o) && Length(o.predicted.hand-target)<2.e-5f);
        CHECK(LargeReach(p,gen,0,target,b,o));
        CHECK(ik::SameRotation(o.overlay.upper,p[1].rotation) && ik::SameRotation(o.overlay.lower,p[2].rotation));
    }
}

int main(int argc,char** argv) {
    std::ifstream data(argc>1 ? argv[1] : "bin/stream-replay.txt");
    CHECK(data);
    int first,count=0,windows=0,frames=0;
    unsigned gen;
    int64_t freq;
    float upper=0,lower=0,error=0,step=0,peak=0,fold=0,turn=0;
    while (data>>first>>freq>>gen) {
        std::vector<Sample> samples(120);
        for (int i=0;i<120;++i) {
            auto& p=samples[i].arm;
            auto& m=p[1].parentBasis;
            auto& b=samples[i].body;
            int frame=0;
            int64_t tick=0;
            data>>frame>>tick>>m.x>>m.y>>m.z>>b.x>>b.y>>b.z;
            for (auto& j:p) data>>j.index>>j.parent>>j.local>>j.rotation>>j.world>>j.scale;
            CHECK(data && frame==first+i && freq>0 && tick>0);
            limits(samples[i],gen);
        }
        for (int start=16;start<=29;++start) for (float gain:{.25f,.5f,1.f}) {
            Vector previous{};
            Rotation previousUpper{},previousLower{};
            for (int t=0;t<72;++t) {
                const auto& p=samples[start+t].arm;
                const auto& body=samples[start+t].body;
                const auto base=ik::Forward(p,ik::Original(p));
                const auto target=body.Apply(wave(t))*span(p);
                if (t) CHECK(Length(wave(t)-wave(t-1))<=.05501f);
                const float weight=ik::Smooth((t+1)/18.f)*ik::Smooth((72-t)/22.f)*gain;
                ik::Result full{},out{};
                CHECK(LargeReach(p,gen,1,target,body,full));
                CHECK(LargeReach(p,gen,weight,target,body,out));
                CHECK(ik::SameRotation(out.baseline.upper,p[1].rotation) &&
                      ik::SameRotation(out.baseline.lower,p[2].rotation));
                CHECK(std::abs(angle(out.overlay.upper,p[1].rotation)-weight*angle(full.overlay.upper,p[1].rotation))<.001f);
                CHECK(std::abs(angle(out.overlay.lower,p[2].rotation)-weight*angle(full.overlay.lower,p[2].rotation))<.001f);
                const auto fk=ik::Forward(p,out.overlay);
                const auto& m=p[1].parentBasis;
                CHECK(Length(out.predicted.hand-m.Apply(fk.hand))<1.e-6f && !out.clamped);
                CHECK(std::abs(Length(fk.elbow)-Length(base.elbow))<1.e-6f &&
                      std::abs(Length(fk.hand-fk.elbow)-Length(base.hand-base.elbow))<1.e-6f);
                const auto pole=body.Apply({.9f,-.58f,.08f});
                CHECK(ik::Project(full.predicted.elbow,ik::Unit(target)).Dot(pole)>0.f);
                upper=std::max(upper,angle(full.overlay.upper,p[1].rotation));
                lower=std::max(lower,angle(full.overlay.lower,p[2].rotation));
                error=std::max(error,Length(full.predicted.hand-target));
                const auto delta=out.predicted.hand-m.Apply(base.hand);
                const auto du=out.overlay.upper*p[1].rotation.Inverse();
                const auto dl=out.overlay.lower*p[2].rotation.Inverse();
                turn=std::max({turn,angle(du,previousUpper),angle(dl,previousLower)});
                previousUpper=du;
                previousLower=dl;
                peak=std::max(peak,Length(delta));
                step=std::max(step,Length(delta-previous));
                previous=delta;
                const float c=ik::Unit(fk.elbow).Dot(ik::Unit(fk.hand-fk.elbow));
                fold=std::max(fold,57.2957795f*std::acos(std::clamp(c,-1.f,1.f)));
                ++frames;
            }
            step=std::max(step,Length(previous));
            turn=std::max({turn,angle(previousUpper,{}),angle(previousLower,{})});
            ++windows;
        }
        ++count;
    }
    CHECK(data.eof() && count && error<2.e-5f && upper<=170 && lower<=170 && peak>.25f && fold<145.f);
    std::printf("AMK2 PASS %d checks, %d original poses, %d waves, %d blended frames, "
                "full upper/lower %.3f/%.3f deg, FK error %.8g, peak/step %.6f/%.6f, "
                "bend max %.3f deg, local delta step %.3f deg\n",
                checks,120*count,windows,frames,upper,lower,error,peak,step,fold,turn);
}
