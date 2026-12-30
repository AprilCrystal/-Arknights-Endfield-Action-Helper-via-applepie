#pragma once
#include "../LiveArm.h"

namespace skeleton::trial {
struct AdapterTest {
    inline static std::array<void*,8> objects{};
    inline static unsigned calls=0;
    inline static uint32_t pinned=0;
    inline static bool stopAfterFirst=false,disableAfterFirst=false;
    inline static Block* hierarchy=nullptr;
    inline static native::LocalTRS* poses=nullptr;
    inline static LiveArm& live=stages::probe.Session();
    inline static MorphTrace* trace=nullptr;
    static uint32_t Hold(void* p,bool pin) {
        CHECK(!pin);
        for (uint32_t i=0;i<8;++i) if (p==objects[i]) {
            CHECK(!(pinned&(1u<<i))); pinned|=1u<<i; return i+1;
        }
        return 0;
    }
    static void* Get(uint32_t v) { return v && v<=8 && (pinned&(1u<<(v-1))) ? objects[v-1] : nullptr; }
    static void Drop(uint32_t v) {
        CHECK(v>0 && v<=8 && (pinned&(1u<<(v-1))));
        pinned&=~(1u<<(v-1));
    }
    static void* Set(const void* method,void* bone,void** args,void** exc) {
        CHECK(method==&live && !*exc && (bone==objects[5] || bone==objects[6]) &&
              live.current() && native::Clear(hierarchy));
        ++calls;
        const auto index=bone==objects[5] ? 2 : 3;
        const auto ptr=native::Load<const unsigned char*>(bone,0x10);
        auto event=trace ? trace->EnterStore(ptr+0x38,0xdaa4e,2,args[0]) : StoreEvent{};
        poses[index].rotation=*static_cast<Rotation*>(args[0]);
        if (trace) trace->LeaveStore(event,1);
        if (disableAfterFirst) {
            disableAfterFirst=false;
            CHECK(live.life_.disable(live.owner_)==APH_PENDING);
            CHECK(live.life_.checkpoint(live.owner_)==APH_PENDING);
            CHECK(live.current() && pinned==255);
        }
        if (stopAfterFirst) { stopAfterFirst=false; hierarchy->set(0,9ull); }
        return nullptr;
    }
    static void setup(const applepie::Client& host) {
        CHECK(live.lease_.Bind(host) && host.Service(live.runtime_)==APH_OK &&
              host.Service(live.life_)==APH_OK && host.Service(live.writes_)==APH_OK);
        live.owner_=host.owner();
        live.hold_=Hold; live.free_=Drop; live.get_=Get; live.invoke_=Set;
    }
    static void exercise(uint64_t epoch,std::atomic<bool>* closing=nullptr) {
        calls=0;
        Block managed[8]{},bones[4]{},root,animator,tree;
        native::LocalTRS local[5]{};
        hierarchy=&tree; poses=local;
        int32_t parents[]{-1,0,1,2,3};
        tree.set(0x10,5); tree.set(0x18,local); tree.set(0x20,parents);
        root.set(8,77);root.set(0x38,&tree);
        animator.set(8,-110);
        managed[2].set(0x10,&animator);managed[3].set(0x10,&root);
        for (int i=0;i<8;++i) objects[i]=managed+i;
        Identity id{18,1,-110,64,77,reinterpret_cast<uintptr_t>(&animator),10,{},3,91};
        id.rig.hierarchy=reinterpret_cast<uintptr_t>(&tree);
        ArmSlots ids{};
        for (int i=0;i<4;++i) {
            bones[i].set(8,i+17); bones[i].set(0x38,&tree); bones[i].set(0x40,i+1);
            managed[4+i].set(0x10,bones+i);ids[i]=17+i;
            id.rig.indices[i]=i+1;
            id.rig.keys[i]=reinterpret_cast<uintptr_t>(bones+i);
        }
        auto start=[&] { return live.Acquire(epoch,id,ids,&live,objects); };
        ik::Angles q{};
        CHECK(start()==APH_OK && pinned==255 && !live.Read(q));
        const auto g=live.Generation();
        auto wrong=id;
        ++wrong.gen;
        CHECK(live.Acquire(epoch,wrong,ids,&live,objects)==APH_E_STALE);
        ik::Result goal{};
        goal.overlay={ik::Unit(Rotation{.004f,0,0,1}),ik::Unit(Rotation{0,.003f,0,1})};
        if (closing) {
            // Enter Disable between the two setters, then make the hierarchy
            // busy. The resident update must retain the old handles and undo
            // the first joint once, even with the business observer gone.
            stopAfterFirst=disableAfterFirst=true;
            CHECK(live.Apply(goal)!=APH_OK && live.Mask()==2 && calls==1 && !live.current());
            const auto deadline=GetTickCount64()+2000;
            while (!*closing && GetTickCount64()<deadline) Sleep(1);
            CHECK(*closing);
            live.Checkpoint(true);
            CHECK(live.Bound() && pinned==255 && live.Mask()==2 && calls==1);
            CHECK(ik::SameRotation(local[2].rotation,goal.overlay.upper) && ik::SameRotation(local[3].rotation,{}));
            tree.set(0,0ull);
            do { live.Checkpoint(true); } while (live.Bound() && GetTickCount64()<deadline);
            CHECK(!live.Bound() && !pinned && !live.Pending() && calls==2);
            CHECK(ik::SameRotation(local[2].rotation,{}) && ik::SameRotation(local[3].rotation,{}));
            std::puts("PASS disable inside upper setter, busy cleanup, resident restore and target release");
            return;
        }
        tree.set(0,1ull);
        CHECK(live.Apply(goal)!=APH_OK && !calls && !live.Pending());
        tree.set(0,0ull); parents[3]=1;
        CHECK(live.Apply(goal)!=APH_OK && !calls);
        parents[3]=2; bones[1].set(8,99);
        CHECK(live.Apply(goal)!=APH_OK && !calls);
        bones[1].set(8,18);
        CHECK(live.Apply(goal)==APH_OK && calls==2 && live.Mask()==6);
        CHECK(live.Undo()==APH_OK && calls==4 && !live.Pending());
        CHECK(ik::SameRotation(local[2].rotation,{}) && ik::SameRotation(local[3].rotation,{}));
        CHECK(start()==APH_OK && live.Apply(goal)==APH_OK && calls==6);
        const auto replacement=ik::Unit(Rotation{0,.25f,0,1});
        local[3].rotation=replacement;
        CHECK(live.Retire()==APH_OK && !pinned && !live.Pending() && calls==7);
        CHECK(ik::SameRotation(local[2].rotation,{}) && ik::SameRotation(local[3].rotation,replacement));
        local[3].rotation={};
        CHECK(start()==APH_OK && live.Generation()!=g);
        stopAfterFirst=true;
        CHECK(live.Apply(goal)!=APH_OK && live.Mask()==2 && calls==8);
        CHECK(live.Retire()==APH_PENDING && pinned==255);
        CHECK(start()==APH_E_STALE && calls==8);
        tree.set(0,0ull);
        // A replacement native pointer is unsafe even if the hierarchy,
        // instance ID, bone index and managed wrapper are identical.
        Block replacementBone=bones[1];
        managed[5].set(0x10,&replacementBone);
        live.Checkpoint(false);
        CHECK(live.Bound() && pinned==255 && live.Mask()==2 && calls==8);
        managed[5].set(0x10,bones+1);
        live.Checkpoint(false);
        CHECK(!live.Bound() && !pinned && !live.Pending() && calls==9 && ik::SameRotation(local[2].rotation,{}));

        // Both joints are overlaid when the unwritten hand disappears.
        // Keep the original lease until the complete old chain is readable.
        goal.baseline={ik::Unit(Rotation{0,0,.031f,1}),ik::Unit(Rotation{-.022f,0,0,1})};
        local[2].rotation=goal.baseline.upper;
        local[3].rotation=goal.baseline.lower;
        CHECK(start()==APH_OK && live.Apply(goal)==APH_OK && live.Mask()==6);
        const auto writes=calls;
        const auto oldGeneration=live.Generation();
        managed[7].set(0x10,static_cast<Block*>(nullptr));
        CHECK(live.Retire()==APH_PENDING && live.Mask()==6 && pinned==255 && calls==writes);
        Block otherHand=bones[3],otherForearm=bones[2];
        managed[7].set(0x10,&otherHand);
        live.Checkpoint(false);
        CHECK(live.Bound() && live.Generation()==oldGeneration && calls==writes && live.Mask()==6);
        managed[7].set(0x10,bones+3);
        managed[6].set(0x10,&otherForearm);
        live.Checkpoint(false);
        CHECK(start()==APH_E_STALE && pinned==255 && live.Mask()==6 && calls==writes);
        CHECK(ik::SameRotation(local[2].rotation,goal.overlay.upper) &&
              ik::SameRotation(local[3].rotation,goal.overlay.lower));
        managed[6].set(0x10,bones+2);
        live.Checkpoint(false);
        CHECK(!live.Bound() && !live.Pending() && !pinned && calls==writes+2);
        CHECK(ik::SameRotation(local[2].rotation,goal.baseline.upper) &&
              ik::SameRotation(local[3].rotation,goal.baseline.lower));
        live.Checkpoint(false);
        CHECK(calls==writes+2);
        std::puts("PASS adapter real lease + mock handles, busy hierarchy, reparent, stale ID, takeover and pending switch");
    }
};
} // namespace skeleton::trial

