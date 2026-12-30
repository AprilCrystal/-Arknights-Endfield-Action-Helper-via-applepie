#pragma once
#include "../RenderProof.h"

namespace palette_test {
using namespace skeleton;
using namespace lease_test;
struct Recorded {
    int frame=0;
    ArmPose pose{};
    int64_t tick=0;
};

// Vary both the starting phase of the original animation and the input.
// Compare the change in the IK contribution, not the character's own speed.
inline void sweep(const std::vector<Recorded>& clip,int64_t frequency,unsigned gen) {
    if (clip.size()!=120 || !frequency) return;
    const auto begin=clip.front().frame;
    for (int i=0;i<120;++i) if (clip[i].frame!=begin+i) return;
    int windows=0,writes=0;
    float elbowJump=0,handJump=0,maxAngle=0;
    for (int start=16;start<=29;++start) for (unsigned mode=0;mode<4;++mode) {
        trial::Sequence seq{};
        seq.mode=mode ? trial::Steer : trial::Blend;
        seq.covered=true; seq.start=begin; seq.consecutive=start;
        seq.previous.gen=seq.current.gen=gen;
        Vector previousElbow{},previousHand{};
        for (int t=0;t<=72;++t) {
            const auto& r=clip[start+t];
            const auto& p=r.pose;
            const auto dt=float(r.tick-clip[start+t-1].tick)/float(frequency);
            CHECK(dt>0);
            seq.dt=dt;
            seq.frame.Reset(r.frame,gen);
            seq.frame.Baseline(p,r.tick);
            seq.frame.dispatch=r.tick+1;
            seq.control={};
            if (mode>=2) {
                if (t>=12 && t<27) seq.control.axis={-1,1,-1};
                if (t>=31 && t<56) seq.control.axis={1,-1,0};
                if (t>=18 && t<24) seq.control.gain=-1;
                if (t>=38 && t<49) seq.control.gain=1;
                if (mode==3 && t>=43) seq.control.withdraw=true;
            }
            ik::Result out{};
            Vector elbow{},hand{};
            const auto applied=seq.Plan(seq.current,r.frame,out);
            CHECK(!seq.stopped && (applied || (t==72 || (mode==3 && t>=43))));
            if (applied) {
                const auto base=ik::Forward(p,ik::Original(p));
                CHECK(ik::SameRotation(out.baseline.upper,p[1].rotation) &&
                      ik::SameRotation(out.baseline.lower,p[2].rotation));
                const auto turn=(std::max)(trial::Distance(p[1].rotation,out.overlay.upper),
                                           trial::Distance(p[2].rotation,out.overlay.lower));
                CHECK(turn<=.0521f && !(ik::SameRotation(out.baseline.upper,out.overlay.upper) &&
                                        ik::SameRotation(out.baseline.lower,out.overlay.lower)));
                maxAngle=(std::max)(maxAngle,turn);
                elbow=out.predicted.elbow-p[1].parentBasis.Apply(base.elbow);
                hand=out.predicted.hand-p[1].parentBasis.Apply(base.hand);
                ++writes;
            }
            elbowJump=(std::max)(elbowJump,ik::Length(elbow-previousElbow));
            handJump=(std::max)(handJump,ik::Length(hand-previousHand));
            previousElbow=elbow; previousHand=hand;
        }
        CHECK(!seq.weight && (mode!=3 || (seq.steering.cancelled && !seq.steering.release.Value())));
        ++windows;
    }
    std::printf("Replay %d: %d windows, %d overlays, %.5f deg max, elbow/wrist peak step %.6g/%.6g\n",
                begin,windows,writes,4*std::asin(maxAngle*.5f)*57.2957795f,elbowJump,handJump);
}

// Exercise the same planner used between BipedIK and skinning. Replay the
// actual time steps so the end of a release rarely lands on an exact tick.
inline void streamReplay() {
    std::ifstream s("bin/stream-replay.txt");
    if (!s || s.peek()==EOF) return;
    int origin,windows=0,written=0,tinyFrames=0;
    unsigned gen;
    int64_t freq;
    float elbowJump=0,handJump=0,maxTurn=0;
    while (s>>origin>>freq>>gen) {
        std::vector<Recorded> frames(120);
        Basis axes[120];
        for (int i=0;i<120;++i) {
            auto& r=frames[i];
            auto& a=r.pose[1].parentBasis;
            auto& b=axes[i];
            s>>r.frame>>r.tick>>a.x>>a.y>>a.z>>b.x>>b.y>>b.z;
            for (auto& j:r.pose) s>>j.index>>j.parent>>j.local>>j.rotation>>j.world>>j.scale;
            CHECK(s && freq>0 && r.frame==origin+i);
        }
        for (int start=16;start<=29;++start) for (int mode=0;mode<4;++mode) {
            trial::Sequence seq{};
            seq.mode=trial::Steer; seq.stream.session=27; seq.covered=true;
            seq.start=origin; seq.consecutive=start; seq.previous.gen=seq.current.gen=gen;
            Vector prevElbow{},prevHand{};
            const int cut=10+(start-16)*3;
            bool released=false;
            for (int t=0;t<=72;++t) {
                const auto i=start+t;
                const auto& r=frames[i];
                const auto& p=r.pose;
                seq.dt=float(r.tick-frames[i-1].tick)/float(freq);
                CHECK(seq.dt>0);
                seq.Next(r.frame,gen);
                seq.frame.Baseline(p,r.tick);
                seq.frame.dispatch=r.tick+1; seq.frame.calibrated=true; seq.frame.body=axes[i];
                const auto ms=uint64_t((r.tick-frames[0].tick)*1000/freq);
                const auto stamp=ms/33*33;
                seq.stream.now=ms+1000;
                if (seq.stream.latest.timeMs<stamp+1000 && !(mode==1 && t>=cut && t<cut+18)) {
                    const auto h=.4f*std::sin(.0062831853f*float(stamp+start*51));
                    const float score=mode==2 && t>=cut && t<cut+5 ? 0.f : .95f;
                    CHECK(seq.stream.Offer({27,stamp/33+1,stamp+1000,{0,-.8f,.6f},
                                {std::sin(h),0,std::cos(h)},.5f,.45f,score},ms+1000));
                }
                seq.control.withdraw=(mode==3 && t==cut);
                ik::Result out{};
                const bool active=seq.Plan(seq.current,r.frame,out);
                // Only the planner runs here. The palette replay below covers
                // the real post-render observations independently.
                seq.frame.finished=true;
                if (seq.stopped) std::printf("AMR1 %d start %d mode %d: %s\n",r.frame,start,mode,seq.stopped);
                CHECK(!seq.stopped && (!active || !released) && (active || t==72 || (mode && t>=cut)));
                Vector elbow{},hand{};
                if (active) {
                    const auto base=ik::Forward(p,ik::Original(p));
                    const auto turn=(std::max)(trial::Distance(p[1].rotation,out.overlay.upper),
                                                trial::Distance(p[2].rotation,out.overlay.lower));
                    CHECK(turn<=.0521f);
                    if (ik::SameRotation(p[1].rotation,out.overlay.upper) &&
                        ik::SameRotation(p[2].rotation,out.overlay.lower)) {
                        if (tinyFrames++<3) std::printf("Indistinguishable AMR1 frame %d: %.8f weight %.8f\n",
                                                  r.frame,turn,seq.weight);
                    }
                    maxTurn=(std::max)(maxTurn,turn);
                    elbow=out.predicted.elbow-p[1].parentBasis.Apply(base.elbow);
                    hand=out.predicted.hand-p[1].parentBasis.Apply(base.hand);
                    ++written;
                } else released=true;
                elbowJump=(std::max)(elbowJump,ik::Length(elbow-prevElbow));
                handJump=(std::max)(handJump,ik::Length(hand-prevHand));
                prevElbow=elbow; prevHand=hand;
            }
            CHECK(!seq.weight && (!mode || (seq.steering.cancelled && !seq.steering.release.Value())));
            ++windows;
        }
    }
    std::printf("AMR1 replay %d windows, %d writes, %d too small, %.5f deg, peak step %.7f / %.7f\n",
                windows,written,tinyFrames,4*std::asin(maxTurn*.5f)*57.2957795f,elbowJump,handJump);
    CHECK(s.eof() && windows && written && !tinyFrames);
}

inline void run() {
    streamReplay();
    std::ifstream s("bin/live-render.txt");
    if (!s || s.peek()==EOF) return;
    int32_t id;
    unsigned gen;
    DWORD tid;
    int64_t biped,dispatch,exitTick,finish,frequency;
    int begin=0;
    std::vector<Recorded> clip;
    int good=0,frames=0,meshes=0,pulses=0,blends=0;
    float maxTurn=0;
    ik::Bend curve{};
    while (s>>id>>gen>>tid>>biped>>dispatch>>exitTick>>finish>>frequency>>begin) {
        ++frames;
        trial::Frame frame{};
        frame.Reset(id,gen);
        ArmPose p{};
        auto& a=p[1].parentBasis;
        s>>a.x>>a.y>>a.z;
        for (auto& j:p) s>>j.index>>j.parent>>j.local>>j.rotation>>j.world>>j.scale;
        TraceTarget target{};
        target.stamp={1,1,id,gen};
        target.binding=target.buffer=1;
        for (int i=0;i<4;++i) {
            StoreEvent w{};
            w.stamp=target.stamp;
            s>>w.stamp.tid>>w.stamp.tick>>w.returned>>w.caller>>w.mask>>w.channels>>w.changed;
            frame.Observe(w,tid);
        }
        for (int i=0;i<2;++i) {
            Event e{};
            e.kind=Event::Kind::Native;
            int stream=0;
            s>>stream>>e.returned;
            e.native.name=stream ? "Animator.MorphStream" : "Animator.Evaluate";
            e.native.stamp=target.stamp;
            e.native.consumer.key.count=91;
            e.native.consumer.key.storage.fill(1);
            frame.Observe(e);
        }
        frame.Baseline(p,biped);
        frame.run=frame.revision=frame.solver=frame.limb=1;
        frame.mapped=frame.pipe=frame.publish=true;
        s>>target.meshCount;
        CHECK(target.meshCount>0 && target.meshCount<=8 && frame.Ready(p,target,1,dispatch));
        for (size_t i=0;i<target.meshCount;++i) {
            SkinEvent k{};
            k.stamp=target.stamp;
            s>>k.renderer>>k.stamp.tick>>k.began>>k.packed>>k.returned;
            for (auto& v:k.slots) s>>v;
            k.mask=k.packMask=15; k.map=2; k.caller=0xc8e453; k.destinations=1;
            target.meshes[i]={i+1,k.renderer,128,k.slots};
            for (size_t j=0;j<4;++j) {
                for (auto& v:k.values[j]) s>>v;
                for (auto& v:k.bind[j]) s>>v;
            }
            CHECK(s && trial::Palette(k,p));
            frame.Observe(k,target);
            ++meshes;
            auto bad=k;
            bad.values[1][12]+=.002f;
            CHECK(!trial::Palette(bad,p));
            bad=k;
            bad.bind[2].fill(0);
            CHECK(!trial::Palette(bad,p));
        }
        frame.exit=exitTick; frame.started=frame.cameras=1;
        CHECK(frame.Complete(p,finish));
        if (id==begin) clip.clear();
        clip.push_back({id,p,biped});
        if (id==begin+119) sweep(clip,frequency,gen);
        ++good;
        ik::Result targetPose{};
        ik::Bend seed;
        if (trial::Reach(p,gen,1,true,seed,targetPose)) {
            ++pulses;
            maxTurn=(std::max)({maxTurn,trial::Distance(p[1].rotation,targetPose.overlay.upper),
                               trial::Distance(p[2].rotation,targetPose.overlay.lower)});
            CHECK(maxTurn<.0091f);
        }
        if (trial::Reach(p,gen,1,false,curve,targetPose)) ++blends;
    }
    std::printf("PASS numerical palette and timing replay %d/%d frames, %d meshes, pulse %d (max %.5f deg), blend %d\n",
        good,frames,meshes,pulses,4*std::asin(maxTurn*.5f)*57.2957795f,blends);
    CHECK(s.eof() && frames && good==frames && pulses && blends);
}
} // namespace palette_test

