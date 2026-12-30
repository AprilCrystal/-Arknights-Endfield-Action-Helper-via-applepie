#pragma once
// Exercise the production sample, queue, drain and text formats without any
// game process. The artificial hierarchy and jobs below live only in this test.
namespace skeleton {
struct OfflineTrace {
    static void run() {
        auto& p=stages::probe;
        auto& t=p.Trace();
        LARGE_INTEGER hz{};
        QueryPerformanceFrequency(&hz);
        p.frequency_=hz.QuadPart;
        p.sequence_=p.skinSequence_=0;
        p.preview_.Clear();
        p.previewFrame_=p.previewDone_=-1;
        p.lastPreview_=0;
        p.epoch_=p.capture_=1;
        p.thread_=GetCurrentThreadId();
        p.currentFrame_=500;
        p.endFrame_=620;
        p.generation_=3;
        p.active_=p.nativeReady_=p.armReady_=true;
        p.actor_={123,4,5,77};
        p.Start(1);
        p.Log("begin|1|1|500|%lld\n",p.frequency_);
        p.Log("version|1|0.0.15|6af5ee80|6aec554e|offline-fixture\n");
        for (const auto& s:stages::sites) p.Log("observer|%s|0\n",s.name);
        for (const auto& s:stages::engine) p.Log("observer|%s|0\n",s.name);
        for (const auto& s:stages::loops) p.Log("loop-binding|1|%s|1\n",s.name);
        p.mapRevision_=1;
        p.Log("write-set|1|500|3|1|4|4|0|4|1|0|1|2|3\n");
        Block root,managed,objects[4],points[4],managedBones[4],hierarchy,biped,solvers,limb;
        native::LocalTRS local[5]{};
        int32_t parents[]{-1,0,1,2,3};
        const void* children[]{&objects[0],&objects[1],&objects[2],&objects[3]};
        hierarchy.set(0x10,5); hierarchy.set(0x18,local); hierarchy.set(0x20,parents);
        managed.set(0x10,&root);
        root.set(8,77); root.set(0x38,&hierarchy); root.set(0x70,children); root.set(0x80,1);
        biped.set(0x40,&solvers); solvers.set(0x28,&limb);
        limb.set(0x24,uint8_t(1));
        for (int i=0;i<4;++i) {
            objects[i].set(8,i+90); objects[i].set(0x38,&hierarchy); objects[i].set(0x40,i+1);
            if (i<3) { objects[i].set(0x70,children+i+1); objects[i].set(0x80,1); }
            p.bones_[i]={i+90,std::vector<int32_t>(i+1,0)};
            managedBones[i].set(0x10,&objects[i]); points[i].set(0x10,&managedBones[i]);
            if (i) limb.set(0x78+8*i,&points[i]);
        }
        for (auto& l:local) l.scale={1,1,1};
        local[2].position={.15f,0,0}; local[3].position={.25f,0,0}; local[4].position={.2f,-.13f,0};
        Probe::Target subject{}; subject.root=&managed; subject.actor=p.actor_;
        Block batch,desc,renderer,mesh,data;
        Matrix mats[4]{},bind[4]{};
        const auto key=reinterpret_cast<uintptr_t>(&renderer);
        renderer.set(8,42); renderer.set(0x298,&mesh); mesh.set(0x38,&data);
        data.set(0xf0,bind); data.set(0x100,4);
        const uintptr_t renderers[]{key};
        const void* descriptions[]{&desc};
        int32_t compact[]{-1,1,2,3,4};
        uint32_t palette[]{1,2,3,4};
        desc.set(0x10,&hierarchy); desc.set(0x20,5);
        desc.set(0x38,compact); desc.set(0x40,palette);
        batch.set(0,renderers); batch.set(0x10,descriptions); batch.set(0x18,1);
        batch.set(0x28,0ull); batch.set(0x30,1ull);
        Vector accum{};
        for (int i=0;i<4;++i) {
            for (int j:{0,5,10,15}) mats[i][j]=bind[i][j]=1.f;
            accum=accum+local[1+i].position;
            mats[i][12]=accum.x; mats[i][13]=accum.y;
        }
        t.Start(1);
        auto& target=p.traceTarget_;
        target.animator=14;
        target.slots={0,1,2,3}; target.meshCount=1; target.meshes[0]={key,42,4,target.slots};
        auto sample=[&](const char* name){ p.Sample(subject,name,Tick()); };
        auto store=[&](int bone,bool world){
            auto event=world ? t.EnterWorldRotation(&objects[bone],0xe3a41,&local[bone+1].rotation)
                             : t.EnterStore(objects[bone].bytes+0x38,0xdaa4e,2,&local[bone+1].rotation);
            t.LeaveStore(event,world ? -1 : 0);
        };
        for (int f=500;f<620;++f) {
            const uint64_t id=f;
            p.currentFrame_=f;
            target.stamp={1,id,f,3};
            CHECK(t.Target(target));
            sample("GameApp.Update.after");
            sample("BipedIK.Fix.before");
            if (f%4==0) store(2,false);
            sample("BipedIK.Fix.after");
            auto native=t.EnterNative(14,false,"Animator.Evaluate");
            t.LeaveNative(native);
            sample("SMC.Update.before");
            JobIdentity job{id+700,3};
            p.Log("master|1|%d|3|%llu|update-out|1|%llu|3|1|%lld\n",f,id,job.group,Tick());
            auto pub=t.Publish(target.stamp,job);
            p.Log("fence-publish|1|%d|3|%llu|%llu|3|%lld|%lu\n",f,id,job.group,pub,p.thread_.load());
            sample("SMC.Update.after");
            const auto ticket=t.Enter(job,"Engine.CrossFrameComplete");
            t.Return(ticket,true,Tick());
            limb.set(0x20,f%2 ? .5f : 0.f);
            sample("BipedIK.before");
            p.RightSolver(&biped);
            const auto state=p.Limb(1,&limb);
            const auto start=Tick();
            if (f%2) { store(1,true); store(2,true); }
            p.LimbReturn(1,state,start,Tick());
            sample("BipedIK.after");
            if (f%5==0) {
                store(1,false); // same value, still a later assignment
                p.Drain();      // serialize it before the next sampled boundary
            }
            sample("HG.PipelineUpdate.before");
            SkinBatch slice{&batch,0,0xc8e453,1,Tick()};
            auto skin=t.EnterSkin(key,mats,4,slice.matrixCaller,slice);
            SkinPacked(skin,0x1e1da7,4,mats,0x74000030u);
            t.LeaveSkin(skin);
            sample("SRP.RenderLoop.before");
            t.Submit({1,Tick(),Tick(),GetCurrentThreadId(),0x43eae5,0,240,0,0x6000,0x74000000u});
            sample("SRP.RenderLoop.after");
            sample("Loop.FrameComplete.after");
        }
        p.currentFrame_=620;
        p.CloseCapture("complete");
        const auto deadline=GetTickCount64()+2000;
        while (CaptureLog::Busy() && GetTickCount64()<deadline) Sleep(1); // test log writer only
        CHECK(!CaptureLog::Busy());
        std::puts("PASS simulated 120-frame capture emitted under bin/fixture (not live evidence)");
    }
};
} // namespace skeleton
