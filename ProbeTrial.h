#pragma once
// Included after Probe. Only the game-thread sampler reaches this code.
namespace skeleton {

inline trial::Identity Probe::Identity(unsigned meshes) const {
    trial::Identity id{actor_.uid,generation_,actor_.animatorId,actor_.avatarId,actor_.rootId,
        traceTarget_.animator,traceTarget_.binding,traceTarget_.rig,meshes,static_cast<unsigned>(mappedCount_)};
    for (size_t i=0;i<traceTarget_.meshCount;++i)
        if ((1u<<i)&meshes) id.renderers[i]=traceTarget_.meshes[i].instance;
    return id;
}

inline bool TrialWindow() {
    const auto window=GetForegroundWindow();
    DWORD pid=0;
    wchar_t title[48]{};
    return window && GetWindowThreadProcessId(window,&pid)==GetCurrentThreadId() && pid==GetCurrentProcessId() &&
           GetClassNameW(window,title,48) && !std::wcscmp(title,L"UnityWndClass");
}

inline void Probe::StartTrial(void* app) {
    const auto appType=FindClass("Entry.Beyond.dll","Beyond","GameApp");
    const bool game=app && appType && objectClass_(app)==appType && Method(appType,0x0600000e) &&
                    Method(appType,0x06000010) && foreground_ && TrialWindow();
    const bool methods=Method(gameInstance_,0x0600310d) && Method(controller_,0x060166ab) &&
                       Method(transform_,0x06001392) && Method(transform_,0x06001344);
    if (!game || !methods) test_.Stop(game ? "methods" : "game-thread");
    if (test_.stream.session && !test_.stopped && !channel_.Open(GetCurrentProcessId(),test_.stream.session))
        test_.Stop("no-publisher");
    const auto result=test_.mode && !test_.stopped ? live_.Live() : APH_E_UNAVAILABLE;
    if (test_.mode && result!=APH_OK) test_.Stop("runtime");
    Log("trial-begin|%llu|%u|%d|%d|%d|%d\n",capture_,test_.mode,test_.covered,game,methods,result);
    LogClip();
}

inline void Probe::LogClip() {
    if (test_.stream.session) Log("pose-source|%llu|%s\n",capture_,test_.stream.large ? "AMR2" : "AMR1");
    const auto& c=test_.clip;
    if (!c.count) return;
    Log("motion|%llu|%s|%d|%u\n",capture_,c.large ? "AMK2" : "AMK1",c.body,c.count);
    for (unsigned i=0;i<c.count;++i) {
        const auto& k=c.keys[i];
        Log("motion-key|%llu|%d|%.9g,%.9g,%.9g|%.9g\n",capture_,k.frame,
            k.offset.x,k.offset.y,k.offset.z,k.gain);
    }
}

inline bool Probe::ResolveArm(const Target& target,std::array<void*,8>& refs,ArmSlots& ids) const {
    if (!rigPublished_ || !(target.actor==actor_) || !humanoidArm_ || !armReady_ || !target.entity) return false;
    refs[0]=Call(gameInstance_,0x0600310d,nullptr).value;
    refs[1]=target.entity; refs[2]=target.animator; refs[3]=target.root;
    const auto a=native::Object(target.animator,actor_.animatorId);
    if (!refs[0] || Field(controller_,refs[0],"mainCharacter")!=target.entity || !a ||
        reinterpret_cast<uintptr_t>(a)!=traceTarget_.animator || native::Load<uintptr_t>(a,0xB68)!=traceTarget_.binding ||
        ObjectId(target.root)!=actor_.rootId || ObjectId(target.animator)!=actor_.animatorId) return false;
    const auto root=native::Object(target.root,actor_.rootId);
    native::Hierarchy h{};
    if (h.Open(root) || reinterpret_cast<uintptr_t>(h.data)!=traceTarget_.rig.hierarchy) return false;
    // The four bones have already been checked as direct neighbors.
    // Resolve the shared path once and validate every resulting instance.
    auto* current=target.root;
    const auto& path=bones_[3].path;
    size_t slot=0;
    for (size_t i=0;i<path.size();++i) {
        int child=path[i];
        if (child<0 || !h.Same(root)) return false;
        void* args[]{&child};
        current=Call(transform_,0x06001392,current,args).value;
        if (!current) return false;
        if (slot>=4 || bones_[slot].path.size()!=i+1) continue;
        const auto& bone=bones_[slot];
        const auto key=native::Object(current,bone.id);
        if (!key || reinterpret_cast<uintptr_t>(key)!=traceTarget_.rig.keys[slot] ||
            !h.Same(key) || ObjectId(current)!=bone.id ||
            !std::equal(bone.path.begin(),bone.path.end(),path.begin())) return false;
        refs[4+slot]=current; ids[slot]=bone.id;
        ++slot;
    }
    return slot==4 && h.Same(root);
}

inline void Probe::Commit(const Target& target) {
    auto& f=test_.frame;
    ik::Result goal{};
    if (!test_.Plan(Identity(test_.current.meshes),currentFrame_,goal)) return;
    std::array<void*,8> refs{};
    ArmSlots ids{};
    ArmPose fresh{};
    if (!foreground_ || !TrialWindow() || !live_.OnThread() || !ResolveArm(target,refs,ids) ||
        Snapshot(target,fresh) || !trial::SamePose(f.original,fresh) || !TrialWindow()) {
        test_.Stop("live-identity"); return;
    }
    ApplyResolved(target,goal,refs,ids,Method(transform_,0x06001344));
}

inline void Probe::ApplyResolved(const Target& target,const ik::Result& goal,const std::array<void*,8>& refs,
                                 const ArmSlots& ids,const void* setter) {
    auto& f=test_.frame;
    const auto acquire=live_.Acquire(epoch_,test_.current,ids,setter,refs);
    if (acquire!=APH_OK) {
        Log("trial-denied|%llu|%d|%d\n",capture_,currentFrame_,acquire);
        test_.Stop("lease"); return;
    }
    if (!ik::SameRotation(goal.baseline.upper,goal.overlay.upper)) f.needed|=2;
    if (!ik::SameRotation(goal.baseline.lower,goal.overlay.lower)) f.needed|=4;
    if (!f.needed) { test_.Stop("zero-motion"); return; }
    f.applyStart=Tick();
    const auto status=live_.Apply(goal);
    f.applyEnd=Tick();
    const auto& u=goal.overlay.upper;
    const auto& v=goal.overlay.lower;
    const auto& w=goal.predicted.hand;
    Log("ik-apply|%llu|%d|%u|%llu|%lld|%lld|%u|%d|%.9g|%.9g,%.9g,%.9g,%.9g|"
        "%.9g,%.9g,%.9g,%.9g|%.9g,%.9g,%.9g\n",capture_,currentFrame_,generation_,live_.Generation(),
        f.applyStart,f.applyEnd,f.needed,status,test_.weight,u.x,u.y,u.z,u.w,v.x,v.y,v.z,v.w,w.x,w.y,w.z);
    if (status==APH_OK && live_.Mask()==f.needed && !Snapshot(target,f.expected) &&
        ik::SameRotation(f.expected[1].rotation,u) && ik::SameRotation(f.expected[2].rotation,v) &&
        ik::Length(f.expected[3].world-f.expected[1].world-w)<=6.e-4f) {
        ++test_.written;
        Sample(target,"IK.Applied",Tick());
        if (f.applied==f.needed && !f.failure) return;
    }
    f.Fail("commit-check");
    test_.Stop(f.failure);
    if (live_.Pending()) live_.Undo();
}

inline void Probe::FinishFrame(const Target& target) {
    auto& f=test_.frame;
    bool clean=!live_.Pending();
    if (live_.Pending()) {
        f.undoStart=Tick();
        const auto result=live_.Undo();
        f.undoEnd=Tick();
        Log("ik-undo|%llu|%d|%u|%llu|%lld|%lld|%u|%d\n",capture_,currentFrame_,generation_,live_.Generation(),
            f.undoStart,f.undoEnd,live_.Mask(),result);
        if (result==APH_OK && !live_.Pending()) {
            Sample(target,"IK.Restored",Tick());
            clean=f.restored==f.needed && !f.failure;
            if (clean) ++test_.restored;
        }
        if (!clean) { f.Fail("restore"); test_.Stop(f.failure); }
    }
    test_.EndFrame(Identity(f.seen),clean);
    if (test_.mode==trial::Steer) {
        if (test_.stream.session) {
            const auto& x=test_.stream.latest;
            Log("pose-input|%llu|%d|%u|%llu|%llu|%llu|%.9g|%.9g,%.9g,%.9g|%.9g,%.9g,%.9g\n",
                capture_,currentFrame_,generation_,test_.stream.now,x.sequence,x.timeMs,x.confidence,
                x.upper.x,x.upper.y,x.upper.z,x.lower.x,x.lower.y,x.lower.z);
        }
        const auto& control=test_.control;
        const auto& steer=test_.steering;
        Log("ik-control|%llu|%d|%u|%.9g|%.8g,%.8g,%.8g|%.8g|%d|%.9g,%.9g,%.9g|%.9g|%d|%d\n",
            capture_,currentFrame_,generation_,test_.dt,control.axis.x,control.axis.y,control.axis.z,
            control.gain,control.withdraw,steer.offset.x,steer.offset.y,steer.offset.z,steer.gain,
            steer.manual,steer.cancelled);
    }
    Log("trial-frame|%llu|%d|%u|%u|%u|%u|%u|%u|%s\n",capture_,currentFrame_,generation_,f.seen,
        f.needed,f.applied,f.restored,test_.consecutive,f.failure ? f.failure : "ok");
    if (live_.Bound() && (test_.stopped || test_.mode==trial::Pulse || currentFrame_-test_.first>=71))
        if (live_.Retire()!=APH_OK) test_.Stop("retiring");
}

inline void Probe::BodyBaseline(const Target& target,const ArmPose& arm) {
    if (!humanoidArm_ || !humanPaths_[0].id || !rigPublished_) return;
    const auto root=native::Object(target.root,actor_.rootId);
    BodyPose body;
    const auto start=Tick();
    if (!body.Read(root,humanPaths_,traceTarget_.rig.hierarchy,arm)) return;
    const auto end=Tick();
    for (size_t i=0;i<body.count;++i) {
        const auto& p=body.joints[i];
        Log("body-joint|%llu|%d|%u|%u|%zu|%d|%d|%.9g,%.9g,%.9g|%.9g,%.9g,%.9g,%.9g|%.9g,%.9g,%.9g\n",
            capture_,currentFrame_,generation_,sequence_,body.Role(i),p.index,p.parent,p.world.x,p.world.y,p.world.z,
            p.rotation.x,p.rotation.y,p.rotation.z,p.rotation.w,p.local.x,p.local.y,p.local.z);
    }
    auto& f=test_.frame;
    f.calibrated=body.calibrated;
    f.body=body.axes;
    const auto& m=body.axes;
    Log("body-axes|%llu|%d|%u|%u|%d|%lld|%lld|%.9g,%.9g,%.9g,%.9g,%.9g,%.9g,%.9g,%.9g,%.9g|%u\n",
        capture_,currentFrame_,generation_,sequence_,body.calibrated,start,end,
        m.x.x,m.x.y,m.x.z,m.y.x,m.y.y,m.y.z,m.z.x,m.z.y,m.z.z,body.reference);
}

inline void Probe::InspectStage(const Target& target,const char* stage,const ArmPose& pose,
                                const char* failure,int64_t tick) {
    auto& f=test_.frame;
    const auto at=[&](const char* name){return !std::strcmp(stage,name);};
    if (live_.Pending() && (at("Loop.FrameComplete.before") || at("Loop.FrameComplete.after") ||
        at("GameApp.Update.before") || at("GameApp.Update.after"))) {
        test_.Stop("missed-restore");
        const auto result=live_.Retire();
        Log("ik-checkpoint|%llu|%d|%u|%s|%d|%u\n",capture_,currentFrame_,generation_,stage,result,live_.Mask());
    }
    if (f.gen!=generation_ || f.number!=currentFrame_) f.Fail("generation");
    if (morphTrace_.Drops() || morphTrace_.Stale() || Lost()) test_.Stop("trace-loss");
    if (failure && f.biped && (!blocked_.group || std::strcmp(failure,"hierarchy-busy"))) f.Fail("pose");
    if (at("BipedIK.after")) {
        if (failure) f.Fail("baseline");
        else {
            f.Baseline(pose,tick);
            if (!f.failure) BodyBaseline(target,pose);
        }
    } else if (at("HG.PipelineUpdate.after")) {
        f.pipe=!failure && trial::SamePose(f.original,pose);
    } else if (at("Loop.UpdateAllRenderers.before")) {
        if (failure || morphTrace_.Pending() || morphScope_) f.Fail("busy-dispatch");
        if (f.Ready(pose,traceTarget_,mapRevision_,Tick()) && test_.mode) Commit(target);
    } else if (at("IK.Applied")) {
        if (failure || !trial::SamePose(f.expected,pose)) f.Fail("setter-readback");
    } else if (at("SRP.RenderLoop.before")) {
        if (!f.dispatch || f.started!=f.cameras) f.Fail("camera-order");
        ++f.started;
    } else if (at("SRP.RenderLoop.after")) {
        if (failure || !trial::SamePose(f.expected,pose) || f.started!=f.cameras+1) f.Fail("camera-pose");
        if (!f.exit) f.exit=tick;
        ++f.cameras;
    } else if (at("Loop.FinishFrameRendering.after")) {
        if (failure) f.Fail("finish");
        f.Complete(pose,tick);
        FinishFrame(target);
    } else if (at("IK.Restored")) {
        if (failure || !trial::SamePose(f.original,pose)) f.Fail("restore-readback");
    } else if (f.biped && !failure && !trial::SamePose(f.finished ? f.original : f.expected,pose)) {
        f.Fail("intermediate-pose");
    }
    if (f.failure && test_.attempted) test_.Stop(f.failure);
}
} // namespace skeleton

