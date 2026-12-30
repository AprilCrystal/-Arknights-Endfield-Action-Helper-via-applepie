#include "../ArmOverlay.h"
#include "../Torso.h"
#include <cstdio>
#include <cmath>
#include <cstdlib>
#include <fstream>
#include <limits>
#include <random>
#include <cstring>

using namespace skeleton;
using namespace skeleton::ik;

static int checks;
#define CHECK(x) do { ++checks; if (!(x)) { std::printf("IK FAIL %d %s\n",__LINE__,#x); std::exit(1); } } while (0)
static bool Same(Rotation a,Rotation b) { return std::abs(a.Dot(b))>0.9999995f; }
static bool Same(Angles a, Angles b) {return Same(a.upper,b.upper)&&Same(a.lower,b.lower);}
static std::istream& operator>>(std::istream& s,Vector& v) { return s>>v.x>>v.y>>v.z; }
static std::istream& operator>>(std::istream& s,Rotation& q) { return s>>q.x>>q.y>>q.z>>q.w; }
static ArmPose arm() {
    ArmPose p{};
    for (int i=0;i<4;++i) { p[i].index=10+i; p[i].parent=9+i; }
    p[2].local={-.21f,0,0};
    p[3].local={-.23f,0,0};
    return p;
}

static void edgecases() {
    auto p=arm();
    Bend memory;
    Result out;
    CHECK(Solve(p,1,{{-1,0,0},{},1},memory,out) && out.clamped);
    CHECK(Length(out.predicted.hand-Vector{-.44f,0,0}) < 1.e-5f);
    CHECK(Solve(p,1,{{1,0,0},{},1},memory,out) && out.clamped);
    CHECK(Length(out.predicted.hand-Vector{.44f,0,0}) < 1.e-5f);
    CHECK(Solve(p,1,{{0,0,0},{},1},memory,out) && out.clamped);
    CHECK(std::abs(Length(out.predicted.hand)-.02f)<1.e-5f);
    p[3].local=p[2].local;
    CHECK(Solve(p,1,{{0,0,0},{},1},memory,out));
    CHECK(Length(out.predicted.hand)<2.e-5f);
    CHECK(Solve(p,1,{{0,.25f,0},{.1f,0,0},1},memory,out));
    auto last=memory.pole;
    CHECK(Solve(p,1,{{0,.25f,0},{-.1f,0,0},1},memory,out));
    CHECK(last.Dot(memory.pole)>.96f);
    CHECK(Solve(p,2,{{0,.25f,0},{-.1f,0,0},1},memory,out));
    CHECK(memory.pole.x<-.99f);
    p[1].parentBasis={ {2,0,0},{.1f,1,0},{0,0,.7f} };
    Request req{{.26f,.15f,-.09f},{.1f,0,.2f},1};
    CHECK(Solve(p,3,req,memory,out));
    CHECK(Length(out.predicted.hand-req.reach)<1.e-5f);
    auto invalid=p;
    invalid[1].scale.x=2; CHECK(!Solve(invalid,1,req,memory,out));
    invalid=p; invalid[2].parent=0; CHECK(!Solve(invalid,1,req,memory,out));
    invalid=p; invalid[2].local={}; CHECK(!Solve(invalid,1,req,memory,out));
    invalid=p; invalid[1].parentBasis.y={}; CHECK(!Solve(invalid,1,req,memory,out));
    invalid=p; invalid[2].rotation.w=0; CHECK(!Solve(invalid,1,req,memory,out));
    req.weight=std::numeric_limits<float>::quiet_NaN();CHECK(!Solve(p,1,req,memory,out));
    CHECK(Same(Slerp({0,0,0,1},{0,0,0,-1},.5f),Rotation{}));
    Weight w{};
    w.Set(1,.2f); CHECK(std::abs(w.Advance(.1f)-.5f)<1.e-6f);
    w.Set(0,.1f); CHECK(std::abs(w.Value()-.5f)<1.e-6f);
    CHECK(w.Advance(.1f)==0);
    w.Set(2,.3f); CHECK(w.Advance(.35f)==1);
    w.Set(-2,.01f); CHECK(w.Advance(.35f)==0);
}

static void randomTest() {
    std::mt19937 gen(21);
    std::uniform_real_distribution<float> value(-1.f,1.f);
    auto vec=[&]{return Vector{value(gen),value(gen),value(gen)};};
    auto rot=[&]{return Unit(Rotation{value(gen),value(gen),value(gen),value(gen)});};
    Bend history;
    Result out;
    float maxError=0;
    for (int i=1;i<=24000;++i) {
        auto p=arm();
        p[1].rotation=rot();p[2].rotation=rot();
        p[1].parentBasis.Prepend(rot(),{1.f,1.2f,.8f});
        p[1].parentBasis.Prepend(rot(),{.9f,.97f,1.f});
        p[2].local=Unit(vec())*(.2f+.06f*value(gen));
        p[3].local=Unit(vec())*(.21f+.05f*value(gen));
        const Request req{vec()*.5f,vec(),1};
        CHECK(Solve(p,i/120+1,req,history,out));
        auto elbow=out.overlay.upper.Rotate(p[2].local);
        auto forearm=(out.overlay.upper*out.overlay.lower).Rotate(p[3].local);
        const auto wrist=p[1].parentBasis.Apply(elbow+forearm);
        float err=Length(wrist-out.reachable);
        CHECK(err<2.e-5f);
        CHECK(std::abs(Length(elbow)-Length(p[2].local))<1.e-6f);
        CHECK(std::abs(Length(forearm)-Length(p[3].local))<1.e-6f);
        maxError=std::max(maxError,err);
    }
    std::printf("PASS synthetic two-bone 24000 cases, max FK error %.8g\n",maxError);
}

static void driveTest() {
    auto p=arm();
    Drive controller;
    Request target{{-.32f,.08f,.03f},{0,0,1},1};
    Result out;
    CHECK(controller.Track(9,target,.2f,.4f));
    CHECK(controller.Step(p,9,15,.1f,{},out));
    CHECK(std::abs(controller.WeightNow()-.5f)<1.e-6f && Same(out.baseline,Original(p)));
    CHECK(!controller.Step(p,9,15,.1f,{},out));
    CHECK(std::abs(controller.WeightNow()-.5f)<1.e-6f);
    CHECK(controller.Step(p,9,16,.1f,{{1,0,0}},out));
    CHECK(controller.WeightNow()==1 && Length(controller.Target()-Vector{-.288f,.08f,.03f})<1.e-6f);
    CHECK(Length(out.predicted.hand-controller.Target())<1.e-6f);
    p[1].rotation=Unit(Rotation{.1f,.03f,.1f,.8f});
    CHECK(controller.Step(p,9,17,.3f,{},out));
    CHECK(controller.WeightNow()<1 && controller.WeightNow()>0);
    CHECK(Same(out.baseline,Original(p)));
    p[2].rotation=Unit(Rotation{.2f,.1f,.1f,.7f});
    CHECK(controller.Step(p,9,18,.2f,{},out));
    const auto current=Original(p);
    CHECK(!controller.Active() && controller.WeightNow()==0 && !std::memcmp(&out.overlay,&current,sizeof(current)));
    CHECK(controller.Track(9,target,0));
    CHECK(controller.Step(p,9,19,.016f,{{},-1.f},out) && controller.WeightNow()<1);
    controller.Withdraw(.2f);
    CHECK(controller.Step(p,9,20,.05f,{},out) && controller.WeightNow()>0);
    controller.Withdraw(0);
    CHECK(controller.WeightNow()==0);
    CHECK(controller.Track(9,target,0));
    CHECK(!controller.Step(p,10,21,.016f,{},out) && !controller.Active());
    CHECK(controller.Track(10,target,.2f));
    CHECK(controller.Step(p,10,22,.2f,{},out));
    CHECK(Length(out.predicted.hand-target.reach)<1.e-6f);
    RestorePair record;
    CHECK(record.Begin(10,out.baseline,out.overlay) && record.pending==3);
    CHECK(!record.Begin(10,out.baseline,out.overlay));
    Angles callback=out.overlay,next{};
    CHECK(record.Plan(9,callback,next)==0 && record.pending==3);
    CHECK(record.Plan(10,callback,next)==3 && record.pending==3 && Same(next,current));
    CHECK(record.Plan(10,next,callback)==0 && !record.pending);
    CHECK(record.Begin(10,current,out.overlay));
    callback=out.overlay;
    callback.upper=Unit(Rotation{-.71f,.8f,-.47f,.2f});
    CHECK(record.Plan(10,callback,next)==2 && record.pending==2);
    CHECK(Same(next.upper,callback.upper) && Same(next.lower,current.lower));
    CHECK(record.Plan(10,next,callback)==0 && !record.pending);
    CHECK(record.Begin(10,current,out.overlay));
    callback=out.overlay;
    callback.lower={0,0,0,0};
    CHECK(record.Plan(10,callback,next)==1 && record.pending==3);
    callback.upper=next.upper;
    callback.lower=out.overlay.lower;
    CHECK(record.Plan(10,callback,next)==2 && record.pending==2);
    CHECK(record.Plan(10,next,callback)==0 && !record.pending);
    std::puts("PASS moving baseline, same-frame dedup, target expiry, input, withdrawal, rebind and per-joint restoration");
}

static void interrupted() {
    struct Arm {
        Angles data{};
        bool hidden=false,takeover=false;
        unsigned allowed=3;
        int writes=0;
        Rotation other{};
        bool Read(Angles& out) { out=data; return !hidden; }
        bool Set(unsigned bit,Rotation value) {
            ++writes;
            if (!(bit&allowed)) return false;
            (bit==1 ? data.upper : data.lower)=value;
            if (takeover && bit==1) data.lower=other;
            return true;
        }
    } a;
    RestorePair r;
    Result pose;
    pose.baseline=a.data;
    pose.overlay={Unit(Rotation{.2f,.3f,0,1}),Unit(Rotation{0,.4f,.1f,1})};
    a.allowed=1;
    CHECK(!Apply(a,r,7,pose));
    CHECK(a.writes==3 && Same(a.data,pose.baseline) && !r.pending);
    a.allowed=3;
    a.takeover=true; a.other=pose.overlay.lower;
    CHECK(!Apply(a,r,7,pose));
    CHECK(a.writes==5 && !r.pending && Same(a.data.upper,pose.baseline.upper) && Same(a.data.lower,a.other));
    CHECK(!Apply(a,r,7,pose) && a.writes==5);
    a.takeover=false; a.data=pose.baseline;
    CHECK(Apply(a,r,7,pose) && r.pending==3);
    CHECK(!Restore(a,r,8) && r.pending==3);
    a.hidden=true;
    CHECK(!Restore(a,r,7) && r.pending==3);
    a.hidden=false; a.allowed=1;
    CHECK(!Restore(a,r,7) && r.pending==2 && Same(a.data.upper,pose.baseline.upper));
    a.allowed=3;
    CHECK(Restore(a,r,7) && !r.pending && Same(a.data,pose.baseline));
    const int before=a.writes;
    pose.overlay=pose.baseline;
    CHECK(Apply(a,r,7,pose) && Restore(a,r,7) && !r.pending && a.writes==before);
    std::puts("PASS interrupted commit, mid-pair takeover, wrong rig, unreadable joint, restore retry and no-op");
}

#include "tracking.h"
static void replay(const char* path) {
    auto p=arm();
    uint64_t actor=0;int frame=0;
    std::ifstream file(path);
    std::string name(path);
    std::ifstream tracked(name.substr(0,name.rfind('.'))+".amr",std::ios::binary);
    float maxTracked=0;
    auto& basis=p[1].parentBasis;
    Vector reference;
    float maxError=0.f, maxBase=0.f, dt=0.f;
    int count=0, actors=0, clamped=0;
    uint64_t prev=0;
    Bend history;
    while (file>>actor>>frame>>dt>>p[1].rotation>>p[2].rotation>>p[2].local>>p[3].local>>
        p[1].scale>>p[2].scale>>basis.x>>basis.y>>basis.z>>reference) {
        if (prev!=actor) { ++actors; prev=actor; }
        ++count;
        p[1].rotation=Unit(p[1].rotation); p[2].rotation=Unit(p[2].rotation);
        const auto original=Original(p);
        maxTracked=std::max(maxTracked,compareTracking(p,tracked,actor,count));
        const auto expected=basis.Apply(Forward(p,original).hand);
        const auto delta=Length(expected-reference);
        maxBase=std::max(maxBase,delta);
        CHECK(delta<.001f);
        Request target{expected+Vector{.025f,.04f,.055f},{},1};
        Result result;
        Bend frozen=history;
        CHECK(Solve(p,actor,target,history,result));
        clamped+=result.clamped;
        const float error=Length(result.predicted.hand-result.reachable);
        maxError=std::max(maxError,error);
        CHECK(error<.00001f);
        const auto full=result.overlay;
        Request half=target;half.weight=.5f;
        CHECK(Solve(p,actor,half,frozen,result));
        CHECK(Same(result.baseline,original));
        CHECK(Same(result.overlay.upper,Slerp(original.upper,full.upper,.5f)));
        CHECK(Same(result.overlay.lower,Slerp(original.lower,full.lower,.5f)));
        Request release=target; release.weight=0;
        CHECK(Solve(p,actor,release,frozen,result));
        CHECK(!std::memcmp(&result.overlay,&original,sizeof(original)));
        CHECK(Length(result.predicted.hand-expected)==0.f);
        CHECK(Same(Original(p),original));
    }
    CHECK(count>0 && file.eof());
    CHECK(tracked.peek()==std::char_traits<char>::eof());
    std::printf("PASS %d poses through synthetic landmarks, max elbow/wrist round trip %.8g\n",count,maxTracked);
    std::printf("PASS replay %d poses in %d rig epochs, %d clamped, original vs fitted %.8g max, IK target %.8g max, exact zero-weight reset\n",
                count,actors,clamped,maxBase,maxError);
}
int main(int argc,char** argv) {
    edgecases(); driveTest(); interrupted(); randomTest(); trackingTest();
    if (argc==1) replay("bin/replay.txt");
    else for (int i=1;i<argc;++i) replay(argv[i]);
    std::printf("PASS %d IK checks\n",checks);
}

