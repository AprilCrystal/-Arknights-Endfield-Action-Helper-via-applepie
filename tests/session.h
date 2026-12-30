#pragma once
// Full gate -> lease -> assumed managed method -> trace -> actual math ->
// restoration loop. Runs solely in the offline.exe process using local blocks.
namespace skeleton {
struct OfflineSequence {
    // One non-arm slot. The simulated job copies source 55 to ordinal
    // 3 and the stream reads it as avatar bone 1 on the following frame.
    struct ControlRig {
        Block binding,skeleton,stream;
        MorphPose values[91]{};
        Vector positions[91]{},scales[91]{};
        Rotation q[91]{};
        uint16_t indices[91]{},avatars[91]{},list[1]{3};
        uint8_t flags[91]{};
        float weights[91]{};
        ControlRig() {
            for (uint16_t j=0;j<91;++j) indices[j]=j;
            std::swap(indices[3],indices[55]);
            avatars[3]=1;
            positions[3]={.1f,.2f,-.04f}; scales[3]={1,1,1};
            flags[3]=4; weights[3]=.5f;
            binding.set(0,indices); binding.set(0x40,avatars);
            binding.set(0x60,positions); binding.set(0x80,q); binding.set(0xa0,scales);
            binding.set(0x180,weights); binding.set(0x1a0,flags);
            for (size_t off:{0x10,0x50,0x70,0x90,0xb0,0x190,0x1b0}) binding.set(off,91ull);
            binding.set(0x220,list); binding.set(0x230,1ull);
            skeleton.set(0x18,2); stream.set(8,8ll);
        }
        void evaluate(NativeEvent& event,int age) {
            const Vector d{float(10+age%6),-3,7};
            values[3]={positions[3],d,scales[3],0,{}};
            const auto axis=[](Vector v,float degrees) {
                const auto a=degrees*.00872664626f;
                return Rotation{v.x*std::sin(a),v.y*std::sin(a),v.z*std::sin(a),std::cos(a)};
            };
            q[3]=axis({0,0,1},-d.z)*axis({0,1,0},-d.y)*axis({1,0,0},d.x);
            stream.set(80,Rotation{});
            event.consumer.Inspect(&binding,emptyArmSlots);
            event.audit.Begin(&binding,&skeleton,&stream,age);
            stream.set(80,ik::Slerp({},q[3],.5f));
            q[3]={};
            event.audit.End(&binding,&skeleton,&stream);
            CHECK(event.audit.sample.selected==1 && !event.consumer.selected);
        }
    };
    static void run(uint64_t epoch) {
        using Test=trial::AdapterTest;
        auto& p=stages::probe;
        auto& trace=p.Trace();
        Block wrappers[8],bones[4],root,tree,batch,descriptor,renderer,mesh,data,table;
        struct MockAnimator { Block header; unsigned char extra[2048]{}; } animator{};
        native::LocalTRS local[27]{};
        int32_t parents[27]{-1,0,1,2,3};
        tree.set(0x10,27); tree.set(0x18,local); tree.set(0x20,parents);
        root.set(8,77); root.set(0x38,&tree);
        animator.header.set(8,-110);
        const uintptr_t binding=111;
        std::memcpy(animator.extra+0xb68-sizeof(Block),&binding,sizeof(binding));
        wrappers[2].set(0x10,&animator); wrappers[3].set(0x10,&root);
        const void* children[]{bones,bones+1,bones+2,bones+3};
        root.set(0x70,children); root.set(0x80,1);
        for (int i=0;i<8;++i) Test::objects[i]=wrappers+i;
        Test::hierarchy=&tree; Test::poses=local; Test::trace=&trace;
        ArmSlots ids{};
        for (int i=0;i<4;++i) {
            ids[i]=i+17;
            bones[i].set(8,ids[i]); bones[i].set(0x38,&tree); bones[i].set(0x40,i+1);
            if (i<3) { bones[i].set(0x70,children+i+1); bones[i].set(0x80,1); }
            wrappers[i+4].set(0x10,bones+i);
            p.bones_[i]={ids[i],std::vector<int32_t>(i+1,0)};
        }
        for (auto& x:local) x.scale={1,1,1};
        Block whole[22];
        const void* branches[23]{bones};
        root.set(0x70,branches); root.set(0x80,23);
        for (int i=0;i<22;++i) {
            whole[i].set(8,200+i); whole[i].set(0x38,&tree); whole[i].set(0x40,5+i);
            branches[1+i]=&whole[i];
            p.humanPaths_[i]={200+i,{1+i}};
        }
        for (int i=0;i<4;++i) p.humanPaths_[12+2*i]=p.bones_[i];
        local[5+13].position={-.12f,.02f,0};
        local[5+1].position={-.07f,-.47f,0}; local[5+2].position={.07f,-.47f,0};
        local[5+5].position={-.07f,-.96f,0}; local[5+6].position={.07f,-.96f,0};
        local[5+19].position={-.07f,-.96f,.13f}; local[5+20].position={.07f,-.96f,.13f};
        local[2].position={.12f,.02f,0}; local[3].position={.28f,0,0}; local[4].position={.22f,-.1f,0};
        Matrix mats[4]{},bind[4]{};
        for (auto& m:bind) for (auto i:{0,5,10,15}) m[i]=1;
        const auto key=reinterpret_cast<uintptr_t>(&renderer);
        renderer.set(8,42); renderer.set(0x298,&mesh); mesh.set(0x38,&data);
        data.set(0xf0,bind); data.set(0x100,4);
        const uintptr_t renderers[]{key};
        const void* descriptions[]{&descriptor};
        int32_t compact[]{-1,1,2,3,4};
        uint32_t palette[]{1,2,3,4};
        descriptor.set(0x10,&tree); descriptor.set(0x20,5);
        descriptor.set(0x38,compact); descriptor.set(0x40,palette);
        batch.set(0,renderers); batch.set(0x10,descriptions); batch.set(0x18,1);
        batch.set(0x28,0ull); batch.set(0x30,1ull);
        const void* transforms[]{&root,bones,bones+1,bones+2,bones+3};
        table.set(0,5); table.set(8,transforms); table.set(0x18,1ull);
        LARGE_INTEGER hz{};
        QueryPerformanceFrequency(&hz);
        p.frequency_=hz.QuadPart;
        p.thread_=GetCurrentThreadId(); p.epoch_=epoch;
        p.generation_=3; p.actor_={123,-110,5,77}; p.nativeReady_=p.armReady_=p.humanoidArm_=true;
        p.mappedCount_=p.validCount_=91; p.ancestors_=0;
        Probe::Target player{p.actor_,&wrappers[1],nullptr,&wrappers[2],&wrappers[3]};
        auto& target=p.traceTarget_;
        auto& seq=p.test_;
        auto sample=[&](const char* name){p.Sample(player,name,Tick());};
        const auto action=trial::ParseRequest("3 14\nAMK1 1 3\n0 0 8000 5000 700\n"
                                              "32 3500 19000 6000 1000\n71 -6000 12000 3000 800\n");
        CHECK(action.clip.count==3 && action.clip.body && action.clip.Valid());
        for (const auto text:{"0 7","2 0","3 7 extra","3 7 AMK1 1 13","2 7 AMK1 1 3",
                "3 7 AMK1 1 2 0 12000 0 0 950 71 -12000 0 0 900",
                "3 7 AMK1 0 2 0 5000 0 0 1000 72 5000 0 0 1000",
                "3 7 AMK1 1 2 0 5000 0 0 800 71 50000 0 0 1000"})
            CHECK(!trial::ParseRequest(text).mode);
        CHECK(trial::ParseRequest("2 12345\n").receipt==12345);
        auto axes=trial::Sequence{};
        axes.clip=action.clip;
        axes.frame.calibrated=true;
        CHECK(axes.AcceptBody() && axes.hasBody);
        axes.frame.body.z.z=-1;
        CHECK(!axes.AcceptBody() && axes.stopped);
        CHECK(trial::ParseRequest("3 42\nAMR1\n").stream);
        CHECK(trial::ParseRequest("3 42\nAMR2\n").largeStream);
        CHECK(!trial::ParseRequest("2 42 AMR2").mode && !trial::ParseRequest("3 42 AMR2 extra").mode);
        CHECK(!trial::ParseRequest("2 42 AMR1").mode && !trial::ParseRequest("3 42 AMR1 extra").mode);
        const auto hello=trial::ParseRequest("3 17\nAMK2 1 6\n0 620000 210000 340000 1000\n"
            "18 420000 360000 320000 1000\n30 800000 190000 280000 1000\n"
            "43 420000 360000 320000 1000\n56 800000 190000 280000 1000\n71 580000 190000 340000 1000\n");
        CHECK(hello.mode==3 && hello.clip.large && hello.clip.body && hello.clip.Valid());
        for (auto text:{"3 1 AMK2 0 2 0 620000 210000 340000 1000 71 580000 190000 340000 1000",
                       "3 1 AMK2 1 2 0 220000 0 100000 1000 71 580000 190000 340000 1000",
                       "3 1 AMK2 1 2 0 620000 210000 340000 1000 71 900000 500000 340000 1000",
                       "3 1 AMK2 1 2 0 620000 210000 340000 1000 71 580000 190000 -340000 1000"})
            CHECK(!trial::ParseRequest(text).mode);
        for (unsigned runId=0;runId<=15;++runId) {
            const unsigned mode=(std::min)(3u,runId);
            const uint64_t cap=(runId<=5 ? 80 : 84)+runId;
            const int first=10000+int(runId)*120;
            p.capture_=cap; p.currentFrame_=first; p.endFrame_=first+120;
            p.sequence_=p.skinSequence_=0; p.mapRevision_=1;
            p.active_=true; p.rigPublished_=false; p.manual_=false;
            p.preview_.Clear(); p.previewFrame_=p.previewDone_=-1;
            target={}; target.stamp={cap,0,first,3}; target.animator=reinterpret_cast<uintptr_t>(&animator);
            target.binding=111; target.buffer=112; target.meshCount=1; target.meshes[0]={key,42,4,{0,1,2,3}};
            auto next=seq.offer;
            if (runId==4 || runId==6) next.clip=action.clip;
            if (runId==7 || runId==8) next.stream=true;
            if (runId==11) {
                auto fail=seq;
                auto unearned=next;
                unearned.stream=unearned.largeStream=true;
                fail.Begin(first,unearned,true);
                CHECK(!fail.mode && fail.stopped);
            }
            if ((runId>=9 && runId<=11) || runId==14) {
                next.clip=hello.clip;
                if (runId==10)
                    for (auto& k:next.clip.keys) k.gain=.25f;
            }
            if (runId==12 || runId==13 || runId==15) next.stream=next.largeStream=true;
            if (runId==4) {
                auto fail=seq;
                auto early=seq.offer;
                early.stream=true;
                fail.Begin(first,early,true);
                CHECK(!fail.mode && fail.stopped);
            }
            if (runId==3) {
                auto fail=seq;
                auto early=next;
                early.clip=action.clip;
                fail.Begin(first,early,true);
                CHECK(!fail.mode && fail.stopped);
            }
            seq.Begin(first,next,true);
            CHECK(seq.mode==mode && !seq.stopped);
            p.Start(cap); trace.Start(cap);
            ControlRig control;
            p.controls_={};
            p.Log("begin|%llu|%llu|%d|%lld\n",cap,epoch,first,p.frequency_);
            p.Log("version|%llu|0.0.17|6af5ee80|6aec554e|offline-sequence\n",cap);
            p.Log("trial-begin|%llu|%u|1|1|1|%d\n",cap,mode,mode ? 0 : -3);
            p.LogClip();
            for (const auto& s:stages::sites) p.Log("observer|%s|0\n",s.name);
            for (const auto& s:stages::engine) p.Log("observer|%s|0\n",s.name);
            for (const auto& s:stages::loops) p.Log("loop-binding|%llu|%s|1\n",cap,s.name);
            p.Log("actor|%llu|3|capture-start|123|-110|5|77|test_rig_only\n",cap);
            p.Log("write-set|%llu|%d|3|1|91|91|0|91|1|-1|-1|-1|-1\n",cap,first);
            for (int i=0;i<4;++i) p.Log("map|%llu|3|%s|humanoid|%d|test\n",cap,rightArm[i].role,i);
            for (int f=first;f<first+120;++f) {
                auto& check=seq.frame;
                const auto run=uint64_t(f);
                p.currentFrame_=f;
                target.stamp={cap,run,f,3};
                CHECK(trace.Target(target));
                local[2].rotation=ik::Unit(Rotation{.05f*std::sin(f*.06f),.07f,0,1});
                const auto start=local[2].rotation;
                sample("GameApp.Update.after");
                sample("BipedIK.Fix.before");
                for (int i=1;i<4;++i) {
                    auto e=trace.EnterStore(bones[i].bytes+0x38,0xdaa4e,2,&local[1+i].rotation);
                    trace.LeaveStore(e,1);
                }
                sample("BipedIK.Fix.after");
                sample("Director.AnimationBegin.before");
                auto stage=[&](int i) {
                    auto t=trace.EnterNative(target.animator,false,"Animator.Stage",i);
                    trace.LeaveNative(t);
                    p.Drain();
                };
                if (!mode) stage(0);
                auto eval=trace.EnterNative(target.animator,false,"Animator.Evaluate");
                if (!mode) { p.Drain(); stage(1); stage(2); }
                auto stream=trace.EnterNative(target.binding,true,"Animator.MorphStream");
                if (!mode) {
                    stream.stamp.run=run-1;
                    control.evaluate(stream,f-first);
                } else {
                    stream.consumer.key.count=91;stream.consumer.key.storage.fill(1);
                }
                trace.LeaveNative(stream);
                if (!mode) p.Drain();
                auto bulk=trace.EnterBulk(&table,0x3f09a4);
                trace.LeaveStore(bulk);
                if (!mode) p.Drain(); // keep nested fixture events on distinct QPC ticks
                trace.LeaveNative(eval);
                if (!mode) p.Drain();
                sample("Director.AnimationEnd.after");
                if (!mode) sample("GameApp.LateUpdate.before");
                sample("SMC.Update.before");
                p.Log("anim-flags|%llu|%d|3|%llu|1|0|1|0|1\n",cap,f,run);
                JobIdentity job{run+700,2};
                if (!mode) {
                    p.Log("master|%llu|%d|3|%llu|complete-in|1|%llu|2|1|%lld\n",cap,f,run,job.group-1,Tick());
                    auto ticket=trace.Enter({job.group-1,2},"SMC.CompleteJob");
                    sample("SMC.CompleteJob.before");
                    const auto done=Tick();
                    trace.Return(ticket,true,done);
                    p.CompletedControls(ticket,control.values,91,1);
                    p.Sample(player,"SMC.CompleteJob.after",done);
                    auto sched=[&](const char* type,const char* phase,uint64_t group) {
                        auto when=Tick();
                        p.Log("schedule|%llu|%d|3|%llu|%s|%s|%llu|%d|%lld|0|1|1\n",
                              cap,f,run,type,phase,group,group ? 2 : 0,when);
                        return when;
                    };
                    sched("Morph","enter",0); sched("CrossFrame","enter",0);
                    sched("CrossFrame","return",job.group+400); sched("Morph","return",job.group+400);
                    const auto when=sched("Apply","enter",job.group+400);
                    p.controls_={1,1,run};
                    p.Log("control-apply|%llu|%d|3|%llu|%lld|1|1|0|0.5\n",cap,f,run,when);
                    sched("CrossFrame","enter",job.group+400); sched("CrossFrame","return",job.group);
                    sched("Apply","return",job.group);
                }
                const auto outTick=Tick();
                p.Log("master|%llu|%d|3|%llu|update-out|1|%llu|2|1|%lld\n",cap,f,run,job.group,Tick());
                auto pub=trace.Publish(target.stamp,job);
                p.Log("fence-publish|%llu|%d|3|%llu|%llu|2|%lld|%lu\n",cap,f,run,job.group,pub,p.thread_.load());
                check.publish=check.mapped=true; check.run=run; check.revision=1;
                p.Sample(player,"SMC.Update.after",outTick);
                if (!mode) sample("GameApp.LateUpdate.after");
                sample("BipedIK.before");
                p.Log("solver-state|%llu|%d|3|%u|1|14|1|0|0\n",cap,f,p.sequence_);
                check.solver=1;
                const auto entered=Tick();
                p.LimbReturn(epoch,{14,3,1,0,0},entered,Tick());
                sample("BipedIK.after");
                CHECK(check.calibrated && check.body.z.z>.99f);
                sample("HG.PostLateUpdate.before"); sample("HG.PostLateUpdate.after");
                sample("HG.PipelineUpdate.before"); sample("HG.PipelineUpdate.after");
                // Replace foreground, controller discovery and IL2CPP with the
                // same pre-resolved wrappers used by the mock setter.
                seq.mode=0;
                sample("Loop.UpdateAllRenderers.before");
                seq.mode=mode;
                ik::Result goal{};
                if (mode==3) {
                    const auto age=f-first;
                    seq.dt=1.f/60;
                    seq.control={};
                    if (runId==3) {
                        if (age>=34 && age<41) seq.control.axis={-1.f,1.f,-1.f};
                        if (age>=43 && age<50) seq.control.gain=-1;
                        if (age>=59) seq.control.withdraw=true;
                    } else if (runId==5) {
                        seq.dt=age==69 ? .0297f : .05f;
                        if (age==28) seq.control.axis={0,-1,0};
                        if (age>=29 && age<48) seq.control.gain=-1;
                        if (age>=51 && age<65) seq.control.gain=1;
                        if (age>=66) seq.control.withdraw=true;
                    } else if (seq.stream.large) {
                        auto& input=seq.stream;
                        input.now=1000+16*age;
                        if (!(age%2) && (runId!=13 || age<=50 || age>=80)) {
                            const float x=.24f+.13f*std::sin(age*.12f);
                            ik::ArmSample s{next.receipt,1ull+age/2,input.now,ik::Unit(Vector{.87f,-.22f,.44f}),
                                ik::Unit(Vector{x,.94f,.24f}),.6f,.35f,.97f};
                            if (runId==15 && age==48) s.confidence=.4f;
                            CHECK(input.Offer(s,input.now));
                        }
                    } else if (runId==7 || runId==8) {
                        auto& inputStream=seq.stream;
                        CHECK(inputStream.session==next.receipt);
                        inputStream.now=1000+16*age;
                        if (!(age%2) && (runId==7 || age<=50 || age>=80)) {
                            const float x=std::sin(age*.10f)*.45f;
                            ik::ArmSample s{next.receipt,1ull+age/2,inputStream.now,ik::Unit(Vector{.14f,-.9f,.26f}),
                                ik::Unit(Vector{x,.1f,1}),.32f,.41f,.95f};
                            auto bad=s;
                            bad.session++;
                            CHECK(!inputStream.Offer(bad,inputStream.now));
                            CHECK(!inputStream.Offer(s,inputStream.now-1) && !inputStream.Offer(s,inputStream.now+126));
                            CHECK(inputStream.Offer(s,inputStream.now) && !inputStream.Offer(s,inputStream.now));
                        }
                    }
                }
                if (seq.Plan(p.Identity(seq.current.meshes),f,goal))
                    p.ApplyResolved(player,goal,Test::objects,ids,&Test::live);
                Rotation q{};
                Vector pos{};
                for (int i=0;i<4;++i) {
                    pos=pos+q.Rotate(local[i+1].position);
                    q=q*local[i+1].rotation;
                    Basis b{};
                    b.Prepend(q,{1,1,1});
                    mats[i]={b.x.x,b.x.y,b.x.z,0,b.y.x,b.y.y,b.y.z,0,b.z.x,b.z.y,b.z.z,0,pos.x,pos.y,pos.z,1};
                }
                tree.set(0,9ull);
                sample("Loop.UpdateAllRenderers.after");
                sample("Loop.UpdateAllSkinnedMeshes.before");
                SkinBatch slice{&batch,0,0xc8e453,cap,Tick()};
                auto skin=trace.EnterSkin(key,mats,4,slice.matrixCaller,slice);
                const uintptr_t address=0x70000000u+0x1000u*((f-first)%4u);
                SkinPacked(skin,0x1e1da7,4,mats,address+48);
                CHECK(skin.identical==15 && skin.packedBytes==192);
                auto stale=skin;
                stale.packedBytes=stale.identical=0;
                stale.values[2][0]+=.001f;
                SkinPacked(stale,0x1e1da7,4,mats,address+48);
                CHECK(stale.identical==11 && !trial::Palette(stale,check.expected));
                trace.LeaveSkin(skin);
                sample("Loop.UpdateAllSkinnedMeshes.after");
                sample("Loop.FinishFrameRendering.before");
                sample("SRP.RenderLoop.before");
                const auto offset=static_cast<uint32_t>(address-0x70000000u);
                trace.Submit({cap,Tick(),Tick(),GetCurrentThreadId(),0x43eae5,1,240,offset,0x6000,address});
                tree.set(0,0ull);
                sample("SRP.RenderLoop.after");
                sample("Loop.FinishFrameRendering.after");
                sample("Loop.FrameComplete.before"); sample("Loop.FrameComplete.after");
                if (check.failure || seq.stopped) std::printf("at %d %s / %s\n",f,
                    check.failure ? check.failure : "-",seq.stopped ? seq.stopped : "-");
                CHECK(!check.failure && !seq.stopped && !Test::live.Pending());
                CHECK(ik::SameRotation(start,local[2].rotation) && ik::SameRotation({},local[3].rotation));
            }
            p.currentFrame_=first+120;
            p.CloseCapture("complete");
            const auto deadline=GetTickCount64()+3000;
            while (CaptureLog::Busy() && GetTickCount64()<deadline) Sleep(1);
            CHECK(!CaptureLog::Busy() && seq.offer.receipt && seq.matched==120 && !Test::pinned);
            constexpr unsigned written[]{0,1,72,53,72,46,72,72,52,72,72,72,72,52,72,42};
            CHECK(seq.appliedFrames==written[runId]);
            if (runId>=7) CHECK(seq.steering.cancelled==(runId==8 || runId==13 || runId==15) && !seq.steering.manual);
            if (runId>=9 && !seq.stream.large) CHECK(seq.clip.large && seq.clip.count==6);
            if (runId>=11) CHECK(seq.fullReach);
            if (runId==3) CHECK(seq.steering.manual && seq.steering.cancelled && !seq.steering.release.Value());
            if (runId==4) CHECK(seq.clip.count==3 && !seq.steering.manual && !seq.steering.cancelled);
            std::printf("PASS simulated trial %u: %u verified, %u written and restored\n",runId,seq.matched,seq.restored);
        }
        const auto stale=seq.offer;
        seq.Begin(11000,{stale.mode,stale.receipt+1},true);
        CHECK(!seq.mode && seq.stopped);
        seq.Begin(12000,stale,true);
        CHECK(!seq.mode && seq.stopped);
        // Exercise the live generation changes, using only the synthetic
        // Transform tree and a mock setter in this process.
        p.capture_=86; p.currentFrame_=11000;
        p.Start(86); trace.Start(86);
        target.stamp={86,0,11000,3};
        CHECK(trace.Target(target));
        const auto paths=p.bones_;
        ArmPose before{};
        CHECK(!p.Snapshot(player,before));
        const auto old=p.Identity(1);
        CHECK(old.Valid());
        seq.mode=trial::Steer; seq.stopped=nullptr; seq.offer=stale;
        auto& live=Test::live;
        Test::trace=nullptr;
        ik::Result reach{};
        ik::Bend history{};
        CHECK(trial::Reach(before,old.gen,1,false,history,reach));
        CHECK(live.Acquire(epoch,old,ids,&live,Test::objects)==APH_OK);
        CHECK(live.Apply(reach)==APH_OK && live.Pending());
        const auto calls=Test::calls;
        auto switched=player;
        switched.entity=nullptr;
        ++switched.actor.uid;
        p.ObserveActor(switched);
        CHECK(p.generation_==4 && seq.stopped && !seq.offer.receipt && !live.Bound() && !live.Pending());
        CHECK(!p.rigPublished_ && !p.armReady_ && !target.meshCount && !p.preview_.Active() && !Test::pinned);
        CHECK(Test::calls==calls+2 && ik::SameRotation(local[2].rotation,before[1].rotation) &&
              ik::SameRotation(local[3].rotation,before[2].rotation));
        auto rediscover=[&] {
            p.armReady_=true; p.bones_=paths;
            CHECK(!p.Snapshot(switched,before) && p.rigPublished_);
        };
        rediscover();
        // Native hierarchy moves without changing managed instances.
        Block rebuilt=tree;
        root.set(0x38,&rebuilt);
        for (auto& b:bones) b.set(0x38,&rebuilt);
        CHECK(!std::strcmp(p.Snapshot(switched,before),"hierarchy-moved"));
        CHECK(p.generation_==5 && !p.rigPublished_ && !p.armReady_ && !target.rig.hierarchy);
        rediscover();
        CHECK(target.rig.hierarchy==reinterpret_cast<uintptr_t>(&rebuilt) && !(target.rig==old.rig));
        // A missing hand invalidates the chain, then the player disappears.
        bones[3].set(8,71);
        CHECK(!std::strcmp(p.Snapshot(switched,before),"path-invalid"));
        CHECK(p.generation_==6 && !p.armReady_ && !p.rigPublished_);
        bones[3].set(8,20);
        rediscover();
        p.ObserveActor({});
        CHECK(p.generation_==7 && !p.actor_.uid && !target.animator && !target.rig.hierarchy);
        CHECK(Test::calls==calls+2);
        trace.Stop();
        p.Finish(86,11001,"offline-rebuild");
        const auto saved=GetTickCount64()+2000;
        while (CaptureLog::Busy() && GetTickCount64()<saved) Sleep(1);
        CHECK(!CaptureLog::Busy());
        std::puts("PASS live sampler switch with pending overlay, same-ID rebuild, broken hand path and actor loss");
        p.test_={}; p.traceTarget_={}; p.rigPublished_=false;
        p.humanPaths_={};
        Test::trace=nullptr;
    }
};
} // namespace skeleton

