// Offline AMR2 checks. No publisher or game instance is involved.
#define NOMINMAX
#define ACTIONMOD_CAPTURE_DIR L""
#include "../TrialSequence.h"
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <vector>

using namespace skeleton;
using ik::Length;
using ik::Unit;
using ik::ArmSample;
using trial::PoseStream;
using trial::Frame;

static int checks=0;
#define CHECK(x) do { ++checks; if (!(x)) { std::printf("AMR2 FAIL %d %s\n",__LINE__,#x); std::exit(1); } } while (0)
static std::istream& operator>>(std::istream& s,Vector& v) { return s>>v.x>>v.y>>v.z; }
static std::istream& operator>>(std::istream& s,Rotation& q) { return s>>q.x>>q.y>>q.z>>q.w; }

static ArmSample wave(uint64_t seq,uint64_t stamp,float phase) {
    return {123,seq,stamp,Unit(Vector{.87f,-.22f,.44f}),
            Unit(Vector{.24f+.15f*std::sin(phase),.94f,.24f}),.5f,.5f,.95f};
}

// Equal length links. Two unit vectors symmetric about the requested point
// have that point as their average, including near the safety boundaries.
static ArmSample point(Vector target,uint64_t seq) {
    auto s=wave(seq,1000,0);
    const auto side=Unit(target.Cross({0,1,0}))*std::sqrt(1.f-target.Dot(target));
    s.upper=target+side;
    s.lower=target-side;
    return s;
}

static Frame arm(float yaw=0,float length=.25f) {
    Frame f{};
    f.calibrated=true;
    const float c=std::cos(yaw),s=std::sin(yaw);
    f.body={{c,0,-s},{0,1,0},{s,0,c}};
    auto& p=f.original;
    for (int i=0;i<4;++i) { p[i].index=10+i; p[i].parent=9+i; }
    p[1].parentBasis=f.body;
    p[2].local=p[3].local={length,0,0};
    p[2].world=f.body.x*length;
    p[3].world=p[2].world*2.f;
    return f;
}

static void bounds() {
    PoseStream s{};
    s.session=123; s.now=1000; s.large=true;
    auto f=arm();
    Vector out{};
    CHECK(!s.Target(f,true,.016f,out));
    for (const auto q:{Vector{.22f,.38f,.3f},{.92f,0,.2f},{.45f,-.55f,.3f},{.39f,.75f,.3f},
                       {.55f,.22f,.1f},{.34f,.2f,.75f},{.304f,0,.228f},{.764f,0,.573f}}) {
        CHECK(s.Offer(point(q,s.latest.sequence+1),s.now));
        CHECK(s.Target(f,true,.016f,out) && Length(out-q*.5f)<1.e-6f);
    }
    const auto good=s.filtered;
    for (const auto q:{Vector{.219f,.38f,.3f},{.921f,0,.2f},{.45f,-.551f,.3f},{.39f,.751f,.3f},
                       {.55f,.22f,.099f},{.34f,.2f,.751f},{.30f,0,.225f},{.768f,0,.576f},
                       {.72f,-.46f,.11f}}) {
        CHECK(s.Offer(point(q,s.latest.sequence+1),s.now));
        for (bool initial:{true,false}) CHECK(!s.Target(f,initial,.016f,out) && !Length(s.filtered-good));
    }
    auto bad=wave(s.latest.sequence+1,s.now,0);
    bad.session=999;
    CHECK(!s.Offer(bad,s.now));
    bad.session=123; bad.upper={};
    CHECK(!s.Offer(bad,s.now));
    bad=wave(s.latest.sequence+1,s.now,0); bad.confidence=.599f;
    CHECK(s.Offer(bad,s.now) && !s.Target(f,false,.016f,out) && !Length(s.filtered-good));
    auto valid=wave(s.latest.sequence+1,s.now,0);
    valid.confidence=.6f;
    CHECK(!s.Offer(valid,s.now-1) && !s.Offer(valid,s.now+126));
    CHECK(s.Offer(valid,s.now) && !s.Offer(valid,s.now));
    s.now+=125;
    CHECK(s.Target(f,true,.016f,out));
    const auto prior=s.filtered;
    const auto moved=arm(1.5707963f,.32f);
    CHECK(s.Target(moved,false,0,out) && Length(out-moved.body.Apply(prior)*.64f)<1.e-6f);
    ++s.now;
    CHECK(!s.Target(f,false,.016f,out) && !Length(s.filtered-prior));

    // Even if both endpoints are legal the chord can cross the inner radius.
    s.now=1000;
    CHECK(s.Offer(point({.24f,.35f,.11f},s.latest.sequence+1),s.now) && s.Target(f,true,.02f,out));
    CHECK(s.Offer(point({.24f,-.35f,.11f},s.latest.sequence+1),s.now));
    for (float dt:{.004f,.03f}) {
        const auto prev=s.filtered;
        CHECK(s.Target(f,false,dt,out));
        CHECK(std::abs(Length(prev-s.filtered)-std::min(.045f,2.2f*dt))<1.e-6f);
    }
    const auto held=s.filtered;
    CHECK(!s.Target(f,false,.03f,out) && !Length(s.filtered-held));
}

static void interrupt() {
    const auto req=trial::ParseRequest("3 123 AMR2");
    CHECK(req.stream && req.largeStream && !trial::ParseRequest("2 123 AMR2").mode);
    for (int mode=0;mode<4;++mode) {
        trial::Sequence seq{};
        seq.mode=trial::Steer; seq.covered=true; seq.start=0; seq.consecutive=16;
        seq.previous.gen=seq.current.gen=1;
        seq.stream.session=123; seq.stream.large=true;
        Vector held{};
        float last=1;
        bool released=false;
        for (int t=0;t<72;++t) {
            const float yaw=.025f*t;
            const float length=.23f+t*.0005f;
            const auto src=arm(yaw,length);
            seq.dt=.016f;
            seq.Next(16+t,1);
            seq.frame.Baseline(src.original,t+10);
            seq.frame.dispatch=t+11; seq.frame.body=src.body; seq.frame.calibrated=true;
            seq.stream.now=1000+16*t;
            // A gap, low confidence, an extended arm and manual cancellation
            // must all release once, even when valid samples resume.
            if (!(mode==0 && t>=22 && t<=29)) {
                auto sample=wave(1+t,seq.stream.now,.1f*t);
                if (mode==1 && t==29) sample.confidence=0;
                if (mode==2 && t==29) sample.lower=sample.upper;
                CHECK(seq.stream.Offer(sample,seq.stream.now));
            }
            seq.control.withdraw=mode==3 && t==29;
            ik::Result out{};
            const bool active=seq.Plan(seq.current,16+t,out);
            seq.frame.finished=true;
            CHECK(!seq.stopped && seq.steering.cancelled==(t>=29));
            if (t==28) held=seq.stream.filtered;
            if (t>=29) {
                CHECK(!Length(held-seq.stream.filtered) && seq.weight<=last);
                if (active) CHECK(Length(seq.steering.offset-src.body.Apply(held)*(2*length))<1.e-6f);
                last=seq.weight;
            }
            CHECK(active==(t<40) && !(active && released));
            if (!active) released=true;
        }
        CHECK(released && !seq.weight && !seq.steering.release.Value());
    }
}

struct Sample { ArmPose arm{}; Basis body{}; int64_t tick=0; };

int main(int argc,char** argv) {
    bounds(); interrupt();
    std::ifstream data(argc>1 ? argv[1] : "bin/stream-replay.txt");
    CHECK(data);
    int first,clips=0,windows=0,frames=0;
    int64_t freq;
    unsigned gen;
    float drift=0,error=0,step=0,turn=0;
    while (data>>first>>freq>>gen) {
        std::vector<Sample> take(120);
        for (int i=0;i<120;++i) {
            auto& sample=take[i];
            auto& m=sample.arm[1].parentBasis;
            auto& b=sample.body;
            int frame=0;
            data>>frame>>sample.tick>>m.x>>m.y>>m.z>>b.x>>b.y>>b.z;
            for (auto& j:sample.arm) data>>j.index>>j.parent>>j.local>>j.rotation>>j.world>>j.scale;
            CHECK(data && frame==first+i && freq>0 && gen && sample.tick>0);
        }
        for (int start=16;start<=29;++start) for (int period:{16,33,66}) {
            PoseStream stream{};
            stream.session=123; stream.large=true;
            Vector reference{};
            for (int t=0;t<72;++t) {
                const int i=start+t;
                const auto& r=take[i];
                const auto& p=r.arm;
                const auto& m=p[1].parentBasis;
                Frame f{};
                f.original=p; f.body=r.body; f.calibrated=true;
                const auto ms=uint64_t((r.tick-take[0].tick)*1000/freq);
                const auto stamp=ms/period*period;
                stream.now=1000+ms;
                if (stream.latest.timeMs<1000+stamp)
                    CHECK(stream.Offer(wave(stamp/period+1,stamp+1000,.006f*float(stamp+start*51)),stream.now));
                const float dt=float(r.tick-take[i-1].tick)/float(freq);
                CHECK(dt>0);
                Vector goal{};
                CHECK(stream.Target(f,t==0,dt,goal));
                // Independent link lengths without subtracting world positions.
                const float a=Length(m.Apply(p[1].rotation.Rotate(p[1].scale.Scale(p[2].local))));
                const auto fore=p[2].rotation.Rotate(p[2].scale.Scale(p[3].local));
                const float b=Length(m.Apply(p[1].rotation.Rotate(p[1].scale.Scale(fore))));
                const auto q=(stream.latest.upper*a+stream.latest.lower*b)*(1.f/(a+b));
                if (!t) reference=q;
                else {
                    const float h=std::min(dt,.05f);
                    const auto prev=reference;
                    const auto delta=(q-prev)*(-std::expm1(-h/.045f));
                    const float cap=std::min(.045f,2.2f*h);
                    reference=prev+delta*std::min(1.f,cap/std::max(1.e-9f,Length(delta)));
                    const auto move=Length(stream.filtered-prev);
                    CHECK(move<=cap+1.e-6f);
                    step=std::max(step,move);
                }
                drift=std::max(drift,Length(goal-r.body.Apply(reference)*(a+b)));
                CHECK(drift<1.e-6f && Length(stream.filtered-reference)<1.e-6f);
                ik::Result full{},mixed{};
                const float weight=ik::Smooth((t+1)/18.f)*ik::Smooth((72-t)/22.f);
                CHECK(trial::LargeReach(p,gen,1,goal,r.body,full) && !full.clamped);
                CHECK(trial::LargeReach(p,gen,weight,goal,r.body,mixed));
                CHECK(ik::SameRotation(mixed.baseline.upper,p[1].rotation) &&
                      ik::SameRotation(mixed.baseline.lower,p[2].rotation));
                error=std::max(error,Length(full.predicted.hand-goal));
                const auto change=std::max(trial::Distance(mixed.overlay.upper,p[1].rotation),
                                           trial::Distance(mixed.overlay.lower,p[2].rotation));
                const float angle=229.183118f*std::asin(.5f*change);
                CHECK(angle<=170.f*weight+.002f && change*change>=1.e-11f);
                turn=std::max(turn,angle);
                ++frames;
            }
            ++windows;
        }
        ++clips;
    }
    CHECK(data.eof() && clips && frames==windows*72 && error<=2.e-5f);
    std::printf("AMR2 PASS %d checks, %d poses, %d streams, %d blended frames, FK %.8g, filter %.8g, "
                "step %.6f, angle %.3f deg\n",checks,clips*120,windows,frames,error,drift,step,turn);
}
