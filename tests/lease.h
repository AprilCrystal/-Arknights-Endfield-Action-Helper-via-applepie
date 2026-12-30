#pragma once
#include "../AnimationLease.h"
#include "../ArmOverlay.h"
#include "adapter.h"
#include "session.h"
#include <fstream>
#include <iomanip>

// Offline only. The numeric rotations below are regular variables in this
// executable. No GameAssembly or UnityPlayer is loaded.
namespace lease_test {
using namespace skeleton;
struct Sim {
    applepie::Client client;
    APH_RuntimeApi runtime{};
    APH_WriteApi writes{};
    APH_LifecycleApi life{};
    AnimationLease lease;
    uint64_t epoch=0,identity=0,gen=0;
    ik::Angles joints{};
    ik::RestorePair record{};
    bool defer=false;
    unsigned lastReason=0;
    std::atomic<bool> closing{false};
    unsigned touched=0;
    bool Read(ik::Angles& out) const {
        if (writes.current(client.owner())!=APH_ANIMATION) return false;
        out=joints;
        return true;
    }
    bool Set(unsigned bit,Rotation q) {
        if (writes.current(client.owner())!=APH_ANIMATION) return false;
        (bit==1 ? joints.upper : joints.lower)=q;
        touched|=bit;
        return true;
    }
};
inline Sim first,second;
inline Sim* attaching=nullptr;
inline APH_Result APH_CALL enable(APH_Owner,uint64_t) { return APH_OK; }
inline void APH_CALL close(APH_Owner,uint64_t,void* p) { static_cast<Sim*>(p)->closing=true; }
inline APH_Result APH_CALL restore(APH_Owner owner,const APH_Cleanup* c,void* p) {
    auto& sim=*static_cast<Sim*>(p);
    if (&sim==&first && trial::AdapterTest::live.Bound()) return trial::AdapterTest::live.Cleanup(c);
    if (!c->domains) return sim.record.pending ? APH_PENDING : APH_OK;
    if (owner!=sim.client.owner()) return APH_E_STALE;
    sim.lastReason=c->reason;
    auto cleanup=[&]() -> APH_Result {
        if (!(sim.writes.current(owner)&APH_ANIMATION)) return APH_E_REVOKED;
        if (sim.defer) return APH_PENDING;
        return ik::Restore(sim,sim.record,sim.gen) ? APH_OK : APH_PENDING;
    };
    return sim.lease.InScope(sim.identity,sim.gen,cleanup,c);
}
inline APH_Result APH_CALL attach(const APH_AttachArgs* args) {
    auto& s=*attaching;
    const APH_LifecycleDesc d{sizeof(d),3000,close,restore,&s};
    if (s.client.Attach(args)!=APH_OK || !s.lease.Bind(s.client) ||
        s.client.Service(s.runtime)!=APH_OK || s.client.Service(s.writes)!=APH_OK ||
        s.client.Service(s.life)!=APH_OK) return APH_E_UNAVAILABLE;
    return s.client.RegisterLifecycle(d);
}
inline APH_Owner setup(Sim& sim,const char* id) {
    APH_Manifest m{sizeof(m),APH_ABI_MAJOR,APH_ABI_MINOR,APH_ARCH_X64,
        APH_PLUGIN_LIFECYCLE|APH_PLUGIN_MODULE_OBSERVER,APH_CAP_CORE,0,{},"ActionMod offline lifecycle"};
    strcpy_s(m.id,id);
    const auto owner=hub::add_owner(m,GetModuleHandleW(nullptr));
    attaching=&sim;
    CHECK(owner && hub::attach(owner,attach)==APH_OK);
    sim.epoch=hub::begin_enable(owner);
    hub::finish_enable(owner,hub::enable(owner,enable,sim.epoch),sim.epoch);
    state(sim.client,APH_OWNER_ACTIVE);
    return owner;
}
inline APH_RuntimeSnapshot snapshot() {
    APH_RuntimeSnapshot s{};
    CHECK(first.runtime.snapshot(sizeof(s),&s)==APH_OK);
    return s;
}
inline std::istream& operator>>(std::istream& s,Vector& v) { return s>>v.x>>v.y>>v.z; }
inline std::istream& operator>>(std::istream& s,Rotation& q) { return s>>q.x>>q.y>>q.z>>q.w; }

template<class Signal,class Acquire> void replay(Sim& s,Signal signal,Acquire acquire,
                                         const char* inputFile,const char* outputFile) {
    using namespace ik;
    std::ifstream file(inputFile);
    std::ofstream output(outputFile);
    output<<std::setprecision(9)<<"rig\tframe\tdt\tweight\tapplied\tbaseElbow\tbaseWrist\ttarget\telbow\twrist\tclamped\n";
    ArmPose p{};
    for (int i=0;i<4;++i) { p[i].index=i+1; p[i].parent=i; }
    auto& b=p[1].parentBasis;
    Drive drive;
    Vector reference;
    uint64_t actor=0,last=0;
    float dt=0,peak=0;
    int frames=0,rigs=0,written=0,withdrawn=0,frame=0,age=0;
    const auto owner=s.client.owner();
    auto retire=[&] {
        CHECK(s.life.prepare_target_change(owner)==APH_OK);
        CHECK(!s.record.pending && s.lease.Refresh()==APH_OK);
    };
    while (file>>actor>>frame>>dt>>p[1].rotation>>p[2].rotation>>p[2].local>>p[3].local>>
           p[1].scale>>p[2].scale>>b.x>>b.y>>b.z>>reference) {
        if (actor!=last) {
            if (last) retire();
            CHECK(signal(APH_TARGET_BIND,actor)==APH_OK && acquire()==APH_OK);
            CHECK(s.identity==actor);
            last=actor; age=0; ++rigs;
        }
        p[1].rotation=Unit(p[1].rotation);
        p[2].rotation=Unit(p[2].rotation);
        const auto baseline=Original(p);
        CHECK(!s.record.pending);
        s.joints=baseline;
        const auto base=Forward(p,baseline);
        const auto wrist=b.Apply(base.hand);
        CHECK(Length(wrist-reference)<.001f);
        if (age==0 || age==68) CHECK(drive.Track(s.gen,{{.025f,.04f,.055f},{},1},.16f,0,true));
        Control input{};
        if (age>=12 && age<19) input.axis={1,0,-1};
        if (age==28 || age==87) input.withdraw=true;
        Result result{};
        CHECK(drive.Step(p,s.gen,frame,dt,input,result));
        CHECK(!std::memcmp(&result.baseline,&baseline,sizeof(baseline)));
        auto write=[&]() -> APH_Result { return Apply(s,s.record,s.gen,result) ? APH_OK : APH_E_CONFLICT; };
        auto undo=[&]() -> APH_Result { return Restore(s,s.record,s.gen) ? APH_OK : APH_PENDING; };
        s.touched=0;
        CHECK(s.lease.InScope(actor,s.gen,write)==APH_OK);
        CHECK(s.record.pending==s.touched && !s.writes.current(owner));
        if (s.touched) ++written;
        if (!drive.WeightNow()) { ++withdrawn; CHECK(!s.touched); }
        const auto fk=Forward(p,s.joints);
        const auto hand=b.Apply(fk.hand);
        CHECK(Length(hand-result.predicted.hand)<.00001f);
        if (drive.WeightNow()==1) peak=(std::max)(peak,Length(hand-result.reachable));
        output<<actor<<'\t'<<frame<<'\t'<<dt<<'\t'<<drive.WeightNow()<<'\t'<<s.touched;
        for (const auto& v:{b.Apply(base.elbow),wrist,drive.Reach(wrist),b.Apply(fk.elbow),hand})
            output<<'\t'<<v.x<<','<<v.y<<','<<v.z;
        output<<'\t'<<int(result.clamped)<<'\n';
        CHECK(s.lease.InScope(actor,s.gen,undo)==APH_OK);
        CHECK(!s.record.pending && !std::memcmp(&s.joints,&baseline,sizeof(baseline)));
        ++frames; ++age;
    }
    CHECK(last && file.eof() && output.good() && written && withdrawn && peak<.00001f);
    retire();
    std::printf("PASS real lease replay: %d frames, %d targets, %d applied and restored, %d at zero, peak reach error %.8g\n",
                frames,rigs,written,withdrawn,peak);
}
inline void run() {
    CHECK(!GetModuleHandleW(L"UnityPlayer.dll") && !GetModuleHandleW(L"GameAssembly.dll"));
    auto& s=first;
    const auto owner=setup(s,"actionmod.test.a");
    const auto other=setup(second,"actionmod.test.b");
    const auto tid=GetCurrentThreadId();
    auto signal=[&](unsigned op,uint64_t id=0) {
        const APH_RuntimeUpdate u{sizeof(u),op,id,tid,0};
        return s.runtime.update(owner,&u);
    };
    auto acquire=[&] {
        const auto target=snapshot();
        s.identity=target.target_identity;
        s.gen=target.target_generation;
        return s.lease.Acquire(s.epoch,s.identity,s.gen);
    };
    const ik::Angles before{ik::Unit(Rotation{.15f,.3f,0,1}),ik::Unit(Rotation{.1f,.2f,.05f,1})};
    const ik::Angles overlay{ik::Unit(Rotation{0,.25f,0,1}),ik::Unit(Rotation{0,0,.3f,1})};
    auto apply=[&]() -> APH_Result {
        if (s.writes.current(owner)!=APH_ANIMATION) return APH_E_REVOKED;
        if (!s.record.Begin(s.gen,s.joints,overlay)) return APH_E_BUSY;
        s.joints=overlay;
        return APH_OK;
    };
    s.joints=before;
    CHECK(s.lease.Acquire(s.epoch,77,1)==APH_E_UNAVAILABLE);
    trial::AdapterTest::setup(s.client);
    CHECK(trial::AdapterTest::live.Live()==APH_OK);
    CHECK(s.runtime.claim_source(owner)==APH_OK);
    CHECK(s.runtime.claim_source(other)==APH_E_CONFLICT);
    CHECK(signal(APH_RUNTIME_SET_LIVE)==APH_E_CONFLICT);
    trial::AdapterTest::exercise(s.epoch);
    OfflineSequence::run(s.epoch);
    replay(s,signal,acquire,"bin/replay.txt","bin/drive.tsv");
    if (std::ifstream("bin/live-poses.txt"))
        replay(s,signal,acquire,"bin/live-poses.txt","bin/live-drive.tsv");
    s.joints=before;
    CHECK(signal(APH_TARGET_BIND,77)==APH_OK);
    CHECK(acquire()==APH_OK);
    const auto lease=s.lease.Id();
    CHECK(lease && acquire()==APH_OK && s.lease.Id()==lease);
    CHECK(second.lease.Acquire(second.epoch,77,s.gen)==APH_E_CONFLICT);
    CHECK(s.lease.InScope(78,s.gen,apply)==APH_E_STALE);
    CHECK(s.lease.InScope(77,s.gen+1,apply)==APH_E_STALE);
    APH_Result outside=APH_OK;
    std::thread worker([&]{outside=s.lease.InScope(77,s.gen,apply);});
    worker.join();
    CHECK(outside==APH_E_THREAD && !s.record.pending);
    CHECK(s.lease.InScope(77,s.gen,apply)==APH_OK && s.record.pending==3);
    CHECK(!s.writes.current(owner));
    CHECK(s.lease.InScope(77,s.gen,apply)==APH_E_BUSY);
    CHECK(!s.writes.current(owner));
    CHECK(s.lease.Release()==APH_PENDING && s.lease.Refresh()==APH_PENDING);
    CHECK(s.lease.InScope(77,s.gen,apply)==APH_E_STALE);
    s.defer=true;
    CHECK(s.life.checkpoint(owner)==APH_PENDING && s.record.pending==3);
    CHECK(s.lastReason==APH_CLEANUP_RELEASE);
    s.defer=false;
    CHECK(s.life.checkpoint(owner)==APH_OK && s.lease.Refresh()==APH_OK && !s.record.pending);
    CHECK(!std::memcmp(&s.joints,&before,sizeof(before)));
    CHECK(acquire()==APH_OK && s.lease.Id()!=lease);
    CHECK(s.lease.InScope(77,s.gen,apply)==APH_OK);
    // Game changed just one joint before SetMain. Do not overwrite that joint.
    const auto changed=ik::Unit(Rotation{.38f,-.2f,.12f,1});
    s.joints.lower=changed;
    const auto oldAccess=s.lease.Access();
    s.defer=true;
    CHECK(s.life.prepare_target_change(owner)==APH_PENDING && !snapshot().target_ready);
    CHECK(s.lastReason==APH_CLEANUP_TARGET_CHANGE && s.record.pending==3);
    CHECK(signal(APH_TARGET_BIND,91)==APH_PENDING);
    CHECK(s.runtime.validate(owner,&oldAccess)==APH_E_STALE);
    CHECK(s.lease.Refresh()==APH_PENDING);
    s.defer=false;
    CHECK(s.life.prepare_target_change(owner)==APH_OK && !s.record.pending);
    CHECK(ik::SameRotation(s.joints.lower,changed) && ik::SameRotation(s.joints.upper,before.upper));
    CHECK(s.lease.Refresh()==APH_OK && !s.lease.Id());
    CHECK(signal(APH_TARGET_BIND,91)==APH_OK && snapshot().target_generation!=s.gen);
    CHECK(acquire()==APH_OK && s.lease.InScope(91,s.gen,apply)==APH_OK);
    CHECK(s.life.disable(owner)==APH_PENDING);
    const auto deadline=GetTickCount64()+2000;
    while (!s.closing && GetTickCount64()<deadline) Sleep(1);
    CHECK(s.closing);
    CHECK(s.life.checkpoint(owner)==APH_OK && s.lastReason==APH_CLEANUP_DISABLE);
    state(s.client,APH_OWNER_DISABLED);
    CHECK(s.lease.Refresh()==APH_OK && !s.record.pending && ik::SameRotation(s.joints.lower,changed));
    CHECK(s.life.prepare_target_change(owner)==APH_OK && !snapshot().target_ready);
    s.closing=false;
    const auto previous=s.epoch;
    s.epoch=hub::begin_enable(owner);
    CHECK(s.epoch>previous);
    hub::finish_enable(owner,hub::enable(owner,enable,s.epoch),s.epoch);
    state(s.client,APH_OWNER_ACTIVE);
    trial::AdapterTest::exercise(s.epoch,&s.closing);
    state(s.client,APH_OWNER_DISABLED);
    CHECK(!snapshot().target_ready);
    CHECK(signal(APH_RUNTIME_BEGIN_STOP)==APH_OK);
    CHECK(signal(APH_RUNTIME_SET_DEAD)==APH_OK && snapshot().state==APH_RUNTIME_DEAD);
    CHECK(second.life.disable(other)==APH_PENDING);
    state(second.client,APH_OWNER_DISABLED);
    std::puts("PASS real Applepie Runtime and Animation lease, conflict, thread, interruption, cleanup, SetMain and shutdown");
}
} // namespace lease_test
