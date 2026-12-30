
#pragma once
#include "applepie_endfield_adapters.h"
#include "SkeletonProbe.h"
#include <tuple>
#include <type_traits>

namespace skeleton::stages {
inline Probe probe;
inline const std::atomic<uint64_t>* activeEpoch = nullptr;
inline bool bound = false;
inline HMODULE gameAssembly = nullptr;
inline HMODULE player = nullptr;

struct Site {
    const char* name;
    const char* signature;
    uintptr_t rva;
    uint64_t key;
    APH_Result (*request)(const applepie::Client&, const Site&, APH_NativeProc);
    APH_Result (*advance)();
    APH_Result (*close)() = nullptr;
    APH_Result status = APH_E_UNAVAILABLE;
};

template<unsigned tag, auto entry> Site Native(const char* name, const char* signature, uintptr_t rva) {
    using Hook = applepie::NativeHook<tag, std::decay_t<decltype(entry)>>;
    return {name, signature, rva, tag, [](const applepie::Client& host, const Site& site, APH_NativeProc target) {
        applepie::NativeOptions options{};
        options.module_observer=tag==65;
        return Hook::Request(host, site.key, reinterpret_cast<typename Hook::Function>(target),
                             entry, site.signature, site.name,options);
    }, Hook::Advance};
}

enum class SharedStage { SetMain, Biped, Morph, MorphJob };

template<SharedStage stage, unsigned tag, class Hook> struct Shared {
    inline static applepie::Subscription subscription;
    static APH_Result APH_CALL Callback(APH_Owner, const APH_SharedEvent* event, void*) {
        const bool before = event->phase == APH_BEFORE;
        const auto epoch = event->activation_epoch;
        if constexpr (stage == SharedStage::SetMain) {
            probe.Stage(epoch, before ? "SetMainCharacter.before" : "SetMainCharacter.after");
        } else if constexpr (stage == SharedStage::Biped) {
            const auto* args = static_cast<const APH_EfVoid*>(event->payload);
            probe.Biped(epoch, before ? "BipedIK.before" : "BipedIK.after", args->self,
                        !before && event->original_suppressed != 0);
        } else if constexpr (stage == SharedStage::Morph) {
            const auto* args = static_cast<const APH_EfUpdate*>(event->payload);
            probe.Morph(epoch, args->self, before, false);
        } else {
            const auto* args = static_cast<const APH_EfJob*>(event->payload);
            probe.Schedule(epoch, args->self, "Morph", !before, before ? args->dependency : args->result,
                           static_cast<int32_t>(args->count));
        }
        return APH_CONTINUE;
    }
    static APH_Result Request(const applepie::Client& host, const Site& site, APH_NativeProc target) {
        return Hook::Request(host, site.key, reinterpret_cast<typename Hook::Function>(target));
    }
    static APH_Result Advance() {
        const auto result = Hook::Advance();
        return result == APH_OK ? Hook::Listen(subscription, Callback) : result;
    }
    static APH_Result Close() { return subscription.Close(); }
    static Site Describe(const char* name, uintptr_t rva) { return {name, nullptr, rva, tag, Request, Advance, Close}; }
};

template<unsigned tag, class... Rest> void Managed(void* self, Rest... rest, void* method) {
    using Hook = applepie::NativeHook<tag, void(*)(void*, Rest..., void*)>;
    const auto epoch = activeEpoch->load();
    auto observe = [&](bool before) {
        if constexpr (tag == 13) probe.Stage(epoch, before ? "GameApp.LateUpdate.before" : "GameApp.LateUpdate.after");
        if constexpr (tag == 14) probe.Stage(epoch, before ? "Animator.Update.explicit.before" : "Animator.Update.explicit.after", self, true);
        if constexpr (tag == 15) probe.Stage(epoch, before ? "Animator.AfterUpdateGraph.before" : "Animator.AfterUpdateGraph.after", self, true);
        if constexpr (tag == 16) probe.Morph(epoch, self, before, true);
        if constexpr (tag == 17) probe.Stage(epoch, before ? "SRP.RenderLoop.before" : "SRP.RenderLoop.after");
        if constexpr (tag == 33) probe.Stage(epoch, before ? "Animator.AfterRootMotion.before" : "Animator.AfterRootMotion.after", std::get<0>(std::make_tuple(rest...)), true);
        if constexpr (tag == 59) probe.Biped(epoch, before ? "BipedIK.Fix.before" : "BipedIK.Fix.after", self, false);
    };
    observe(true);
    Hook::Original(self, rest..., method);
    observe(false);
}

inline void LimbUpdate(void* self, void* method) {
    using Hook=applepie::NativeHook<60,decltype(&LimbUpdate)>;
    const auto epoch=activeEpoch->load();
    const auto state=probe.Limb(epoch,self);
    if (!state.mask) return Hook::Original(self,method);
    const auto entered=Tick();
    Hook::Original(self,method);
    probe.LimbReturn(epoch,state,entered,Tick());
}

inline bool Rebind(void* component, void* method) {
    probe.BeforeRebind(activeEpoch->load(),component);
    const bool succeeded = applepie::NativeHook<20, decltype(&Rebind)>::Original(component, method);
    probe.Rebind(activeEpoch->load(), component, succeeded);
    return succeeded;
}

inline applepie::Subscription switchObserver;
inline APH_Result APH_CALL Switching(APH_Owner,const APH_SharedEvent*,void*) {
    probe.Changing();
    return APH_CONTINUE;
}

inline void Quit(void* app,void* method) {
    probe.Session().Quit();
    applepie::NativeHook<65,decltype(&Quit)>::Original(app,method);
}

struct WriteScope { WriterTicket* ticket = nullptr; void* access = nullptr; };
inline thread_local WriteScope writeScope{};

inline void ApplyDirect(void* job, int32_t index, void* access, void* method) {
    using Hook = applepie::NativeHook<21, decltype(&ApplyDirect)>;
    if (!probe.Trace().Active() || !job) return Hook::Original(job, index, access, method);
    auto ticket = probe.Trace().EnterWriter(native::Load<uintptr_t>(job, 0x18), index, false);
    const auto previous = writeScope;
    writeScope = {ticket.bone ? &ticket : nullptr, access};
    __try { Hook::Original(job, index, access, method); }
    __finally { writeScope = previous; }
    probe.Trace().LeaveWriter(ticket);
}

inline void ApplyAnimator(void* job, void* method) {
    using Hook = applepie::NativeHook<22, decltype(&ApplyAnimator)>;
    if (!probe.Trace().Active() || !job) return Hook::Original(job, method);
    auto ticket = probe.Trace().EnterWriter(native::Load<uintptr_t>(job, 0x18), -1, true);
    ReadCompactMap(ticket, job);
    const auto previous = writeScope;
    writeScope = {ticket.stamp.capture ? &ticket : nullptr, nullptr};
    __try { Hook::Original(job, method); }
    __finally { writeScope = previous; }
    FinishCompact(ticket);
    ticket.output.Check(job,ticket.issued);
    probe.Trace().LeaveWriter(ticket);
}

template<unsigned tag> void Setter(void* access, const void* value, void* method) {
    using Hook = applepie::NativeHook<tag, void(*)(void*, const void*, void*)>;
    Hook::Original(access, value, method);
    auto* t = writeScope.ticket;
    if (!t || !t->bone || writeScope.access != access) return;
    t->last = Tick();
    if (!t->first) t->first = t->last;
    if constexpr (tag == 23) t->position |= t->bone;
    if constexpr (tag == 24) t->rotation |= t->bone;
    if constexpr (tag == 25) t->scale |= t->bone;
}

inline void* FromMaya(void* result, const void* euler, void* method) {
    auto* out = applepie::NativeHook<31, decltype(&FromMaya)>::Original(result, euler, method);
    auto* t = writeScope.ticket;
    if (t && t->optimized && out == result &&
        reinterpret_cast<uintptr_t>(APH_NativeCaller()) == reinterpret_cast<uintptr_t>(gameAssembly) + 0x0BD66681) {
        ++t->conversions;
        t->output.Record(t->conversions,result);
        t->last = Tick();
        if (!t->first) t->first = t->last;
    }
    return out;
}

template<unsigned tag> void Fence(void* handle) {
    using Hook = applepie::NativeHook<tag, void(*)(void*)>;
    if (!probe.Trace().Active() || !handle) return Hook::Original(handle);
    const auto t = probe.Trace().Enter(native::Load<JobIdentity>(handle, 0),
        tag == 26 ? "Engine.JobComplete" : "Engine.CrossFrameComplete");
    Hook::Original(handle);
    if (t.entered) {
        const auto tick = Tick();
        probe.Trace().Return(t, native::Load<uint64_t>(handle, 0) == 0, tick);
    }
}

// R8 is a pointer to a 16-byte NativeParallelHashSet<int> on this build,
// not the uint32_t in the SDK's SpecialMorphJobSpec.
inline void* Special(void* result, void* self, const void* set, const void* dependency, void* method) {
    const auto epoch = activeEpoch->load();
    probe.Schedule(epoch, self, "Special", false, dependency);
    auto* out = applepie::NativeHook<29, decltype(&Special)>::Original(result, self, set, dependency, method);
    probe.Schedule(epoch, self, "Special", true, out == result ? result : nullptr);
    return out;
}

inline void* Apply(void* result, void* self, bool force, float weight, const void* dependency, void* method) {
    const auto epoch = activeEpoch->load();
    probe.Schedule(epoch, self, "Apply", false, dependency, force,weight);
    auto* out = applepie::NativeHook<30, decltype(&Apply)>::Original(result, self, force, weight, dependency, method);
    probe.Schedule(epoch, self, "Apply", true, out == result ? result : nullptr, force);
    return out;
}

inline void CrossSchedule(void* arguments, int32_t priority, void* out) {
    const auto epoch = activeEpoch->load();
    const bool record = probe.InMorph(epoch);
    if (record) probe.Schedule(epoch, nullptr, "CrossFrame", false, arguments, priority);
    applepie::NativeHook<32, decltype(&CrossSchedule)>::Original(arguments, priority, out);
    if (record) probe.Schedule(epoch, nullptr, "CrossFrame", true, out, priority);
}

inline void ScheduleTransform(void* args, uintptr_t access, void* out, void* method) {
    const auto epoch = activeEpoch->load();
    const bool record = probe.InMorph(epoch);
    if (record) probe.Schedule(epoch, nullptr, "Transform", false, args);
    applepie::NativeHook<18, decltype(&ScheduleTransform)>::Original(args, access, out, method);
    if (record) probe.Schedule(epoch, nullptr, "Transform", true, out);
}

inline void ScheduleSingle(void* args, void* out, void* method) {
    const auto epoch = activeEpoch->load();
    const bool record = probe.InMorph(epoch);
    if (record) probe.Schedule(epoch, nullptr, "Single", false, args);
    applepie::NativeHook<19, decltype(&ScheduleSingle)>::Original(args, out, method);
    if (record) probe.Schedule(epoch, nullptr, "Single", true, out);
}

// These entries are observation points in the engine's existing dispatch.
// No callback registration on an Animator and no modification of PlayerLoop.
inline void AnimatorStage(void* animator, int32_t stage, void* context) {
    const auto t = probe.Trace().EnterNative(reinterpret_cast<uintptr_t>(animator), false, "Animator.Stage", stage);
    applepie::NativeHook<34, decltype(&AnimatorStage)>::Original(animator, stage, context);
    probe.Trace().LeaveNative(t);
}

inline void AnimatorPass(void* animator, void* context) {
    const auto t = probe.Trace().EnterNative(reinterpret_cast<uintptr_t>(animator), false, "Animator.Evaluate");
    applepie::NativeHook<35, decltype(&AnimatorPass)>::Original(animator, context);
    probe.Trace().LeaveNative(t);
}

inline void StreamMorph(void* binding, void* avatar, void* pose) {
    auto t = probe.Trace().EnterNative(reinterpret_cast<uintptr_t>(binding), true, "Animator.MorphStream");
    if (t.stamp.capture) {
        t.consumer.Inspect(binding,t.slots);
        t.consumer.Stream(avatar,pose,false);
        if (t.slots==emptyArmSlots) t.audit.Begin(binding,avatar,pose,t.stamp.frame);
    }
    applepie::NativeHook<36, decltype(&StreamMorph)>::Original(binding, avatar, pose);
    if (t.stamp.capture) {
        t.consumer.Stream(avatar,pose,true);
        t.consumer.Feedback(binding);
        t.audit.End(binding,avatar,pose);
    }
    probe.Trace().LeaveNative(t);
}

inline void SceneMorph(void* binding, void* avatar, void* transforms) {
    auto t = probe.Trace().EnterNative(reinterpret_cast<uintptr_t>(binding), true, "Animator.MorphScene");
    if (t.stamp.capture) {
        t.consumer.Inspect(binding,t.slots);
        t.consumer.Scene(avatar,transforms,t.keys);
    }
    applepie::NativeHook<37, decltype(&SceneMorph)>::Original(binding,avatar,transforms);
    if (t.stamp.capture) t.consumer.Feedback(binding);
    probe.Trace().LeaveNative(t);
}

inline thread_local SkinBatch skinBatch{};
struct PackScope { SkinEvent* event; const Matrix* input; size_t count; };
inline thread_local PackScope packing{};

template<unsigned tag> void Batch(void* self, const void* job, uint32_t index) {
    using Hook=applepie::NativeHook<tag,void(*)(void*,const void*,uint32_t)>;
    const auto capture=probe.Trace().Active();
    if (!capture) return Hook::Original(self,job,index);
    const auto previous=skinBatch;
    skinBatch={job,index,tag==56 ? 0xc8e453u : 0xc8e66cu,capture,Tick()};
    __try { Hook::Original(self,job,index); }
    __finally { skinBatch=previous; }
}

inline void Skin(void* renderer, const Matrix* input, size_t count) {
    using Hook = applepie::NativeHook<38, decltype(&Skin)>;
    if (!probe.Trace().Active()) return Hook::Original(renderer, input, count);
    const auto caller = reinterpret_cast<uintptr_t>(APH_NativeCaller()) - reinterpret_cast<uintptr_t>(player);
    auto sample = probe.Trace().EnterSkin(reinterpret_cast<uintptr_t>(renderer), input, count,
                                          static_cast<uint32_t>(caller),skinBatch);
    const auto previous=packing;
    packing={sample.stamp.capture ? &sample : nullptr,input,count};
    __try { Hook::Original(renderer,input,count); }
    __finally { packing=previous; }
    probe.Trace().LeaveSkin(sample);
}

inline uint32_t PlayerCaller() {
    const auto rva=reinterpret_cast<uintptr_t>(APH_NativeCaller())-reinterpret_cast<uintptr_t>(player);
    return rva < 0x022BB000 ? static_cast<uint32_t>(rva) : 0;
}

inline void Pack(void* destination, const Matrix* input, size_t count) {
    applepie::NativeHook<58,decltype(&Pack)>::Original(destination,input,count);
    if (packing.event && input==packing.input && count<=packing.count && destination)
        SkinPacked(*packing.event,PlayerCaller(),count,input,reinterpret_cast<uintptr_t>(destination));
}

// 43e9f0 passes a stack descriptor of the current ring and a byte range.
// The second call site is the tail span when the ring wraps. Never follow
// the graphics resource, map anything or invoke a completion operation.
inline void SubmitRange(const void* desc,uint32_t bytes,uint32_t offset,uint32_t base) {
    using Hook=applepie::NativeHook<66,decltype(&SubmitRange)>;
    const auto capture=probe.Trace().Active();
    if (!capture || !desc || !bytes) return Hook::Original(desc,bytes,offset,base);
    const auto caller=PlayerCaller();
    if (caller!=0x43eae5 && caller!=0x43eb29) return Hook::Original(desc,bytes,offset,base);
    const auto source=native::Load<uintptr_t>(desc,0x18);
    UploadSpan span{capture,Tick(),0,GetCurrentThreadId(),caller,native::Load<uint32_t>(desc,0),
                    bytes,offset,base,source ? source+offset : 0};
    Hook::Original(desc,bytes,offset,base);
    span.end=Tick();
    if (span.start) probe.Trace().Submit(span);
}

// These original functions always issue the store before testing the
// "changed" bit. Observing false is still evidence of an assignment.
template<unsigned tag, class... Tail>
bool ObserveStore(void* access, const void* input, Tail... args) {
    using Hook=applepie::NativeHook<tag,bool(*)(void*,const void*,Tail...)>;
    if (!probe.Trace().Active()) return Hook::Original(access,input,args...);
    auto* q=input;
    if constexpr (tag!=51) q=std::get<0>(std::make_tuple(args...));
    auto t=probe.Trace().EnterStore(access,PlayerCaller(),tag==51 ? 2u : tag==52 ? 3u : 7u,q);
    const bool result=Hook::Original(access,input,args...);
    probe.Trace().LeaveStore(t,result);
    return result;
}

inline void BulkTransforms(const void* table, const void* poses, uintptr_t context, uint64_t flags) {
    auto t=probe.Trace().EnterBulk(table,PlayerCaller());
    applepie::NativeHook<55,decltype(&BulkTransforms)>::Original(table,poses,context,flags);
    probe.Trace().LeaveStore(t);
}

inline void WorldRotation(void* transform, const void* input) {
    using Hook=applepie::NativeHook<61,decltype(&WorldRotation)>;
    if (!probe.Trace().Active()) return Hook::Original(transform,input);
    auto t=probe.Trace().EnterWorldRotation(transform,PlayerCaller(),input);
    Hook::Original(transform,input);
    // A void setter does not report whether its input changed the value.
    probe.Trace().LeaveStore(t);
}

template<unsigned tag, class... Tail>
bool VectorStore(void* access, const void* input, Tail... args) {
    using Hook=applepie::NativeHook<tag,bool(*)(void*,const void*,Tail...)>;
    if (!probe.Trace().Active()) return Hook::Original(access,input,args...);
    auto t=probe.Trace().EnterStore(access,PlayerCaller(),tag==64 ? 4u : 1u,input,tag==62);
    const bool changed=Hook::Original(access,input,args...);
    probe.Trace().LeaveStore(t,changed);
    return changed;
}

struct LoopPoint { const char* name; const char* before; const char* after; uintptr_t slot, rva; };
#define ACTIONMOD_LOOP(name,slot,rva) {name, name ".before", name ".after", slot, rva}
inline constexpr LoopPoint loops[]{
    ACTIONMOD_LOOP("Director.AnimationBegin", 0x1ECD918, 0xCD8B20),
    ACTIONMOD_LOOP("Director.AnimationEnd", 0x1ECD928, 0xCD8B40),
    ACTIONMOD_LOOP("HG.PostLateUpdate", 0x1ECD998, 0xDBF670),
    ACTIONMOD_LOOP("HG.PipelineUpdate", 0x1ECD9F0, 0xDBF660),
    ACTIONMOD_LOOP("Loop.UpdateAllRenderers", 0x1ECD9F8, 0xC9C5B0),
    ACTIONMOD_LOOP("Loop.UpdateAllSkinnedMeshes", 0x1ECDA18, 0xC8F1E0),
    ACTIONMOD_LOOP("Loop.FinishFrameRendering", 0x1ECDA68, 0xC9C1E0),
    ACTIONMOD_LOOP("Loop.FrameComplete", 0x1ECDA78, 0xC9C320),
};
#undef ACTIONMOD_LOOP

template<unsigned i> void Loop() {
    const auto epoch = activeEpoch->load();
    probe.Stage(epoch, loops[i].before);
    applepie::NativeHook<40+i, void(*)()>::Original();
    probe.Stage(epoch, loops[i].after);
}

template<unsigned i> Site LoopSite() {
    return Native<40+i, Loop<i>>(loops[i].name, "void() engine player loop", loops[i].rva);
}

inline Site sites[]{
    Shared<SharedStage::SetMain, 10, applepie::endfield::SetMainI32<10>>::Describe("SetMainCharacter", 0x04DCA450),
    Shared<SharedStage::Biped, 11, applepie::endfield::BipedIK<11>>::Describe("BipedIK.UpdateSolver", 0x042FC0A0),
    Shared<SharedStage::Morph, 12, applepie::endfield::SMCUpdate<12>>::Describe("SkeletalMorphCore.Update", 0x044E3190),
    Native<13, Managed<13>>("GameApp.LateUpdate", "void(self*,MethodInfo*)", 0x04F07390),
    Native<14, Managed<14, float>>("Animator.Update", "void(self*,f32,MethodInfo*)", 0x04D5FA10),
    Native<15, Managed<15>>("Animator.Internal_CallAfterUpdateGraph", "void(Animator*,MethodInfo*)", 0x0C3EED34),
    Native<16, Managed<16>>("SkeletalMorphCore.CompleteJob", "void(self*,MethodInfo*)", 0x044E2820),
    Native<17, Managed<17, uintptr_t, void*>>("RenderPipelineManager.DoRenderLoop_Internal",
        "void(RenderPipelineAsset*,IntPtr,List*,MethodInfo*)", 0x04600C10),
    Native<18, ScheduleTransform>("JobsUtility.ScheduleParallelForTransform_Injected",
        "void(JobScheduleParameters*,IntPtr,JobHandle*,MethodInfo*)", 0x04F02AF0),
    Native<19, ScheduleSingle>("JobsUtility.Schedule_Injected",
        "void(JobScheduleParameters*,JobHandle*,MethodInfo*)", 0x047B7B10),
    Native<20, Rebind>("ComplexAnimator.RebindVisualModelAnimator", "bool8(self*,MethodInfo*)", 0x07B42D98),
    Native<21, ApplyDirect>("ApplyBoneToTransJob._ApplyBoneToTrans",
        "void(self*,i32,TransformAccess16*,MethodInfo*)", 0x07FFC468),
    Native<22, ApplyAnimator>("ApplyBoneToAnimatorTransJob.Execute", "void(self*,MethodInfo*)", 0x0BD664B8),
    Native<23, Setter<23>>("TransformAccess.set_localPosition", "void(TransformAccess*,Vector3*,MethodInfo*)", 0x0C432F34),
    Native<24, Setter<24>>("TransformAccess.set_localRotation", "void(TransformAccess*,Quaternion*,MethodInfo*)", 0x0C432F48),
    Native<25, Setter<25>>("TransformAccess.set_localScale", "void(TransformAccess*,Vector3*,MethodInfo*)", 0x0C432F5C),
    Shared<SharedStage::MorphJob, 28, applepie::endfield::MorphJob<28>>::Describe("SMC.DoEvaluateMorphToBoneJob", 0x044E4F70),
    Native<29, Special>("SMC.DoEvaluateSpecialMorphToBoneJob", "ptr(sret16*,self*,set16*,job16*,MethodInfo*)", 0x07FF8E0C),
    Native<30, Apply>("SMC.ApplyBoneToTransJob", "ptr(sret16*,self*,bool8,f32,job16*,MethodInfo*)", 0x04EC6840),
    Native<31, FromMaya>("SkeletalMorphUnsafe.FromMaya", "ptr(sret16*,Vector3*,MethodInfo*)", 0x0BD69A54),
    Native<33, Managed<33, void*>>("SkeletalMorphComponent.AfterRootMotion", "void(self*,Animator*,MethodInfo*)", 0x07B5B5A0),
    Native<59, Managed<59>>("BipedIK.FixTransforms", "void(self*,MethodInfo*)", 0x042FBE90),
    Native<60, LimbUpdate>("IKSolverTrigonometric.OnUpdate", "void(self*,MethodInfo*)", 0x042AEF00),
    Native<65, Quit>("GameApp.OnApplicationQuit", "void(self*,MethodInfo*)", 0x079B3958)
};
inline Site engine[]{
    Native<26, Fence<26>>("Engine.JobComplete", "void(JobHandle*)", 0x00456AF0),
    Native<27, Fence<27>>("Engine.CrossFrameComplete", "void(JobHandle*)", 0x0018BA10),
    Native<32, CrossSchedule>("Engine.CrossFrameSchedule", "void(JobScheduleParameters*,i32,JobHandle*)", 0x00060010),
    Native<34, AnimatorStage>("Animator.StageDispatch", "void(Animator*,i32,context*)", 0x003F09C0),
    Native<35, AnimatorPass>("Animator.Evaluate", "void(Animator*,context*)", 0x000E3FB0),
    Native<36, StreamMorph>("Animator.MorphStream", "void(binding*,skeleton*,pose*)", 0x00118EF0),
    Native<37, SceneMorph>("Animator.MorphScene", "void(binding*,skeleton*,Transform**)", 0x014CB59C),
    Native<38, Skin>("Skin.Matrices", "void(SkinnedMeshRenderer*,Matrix4x4*,size_t)", 0x001E1D10),
    LoopSite<0>(), LoopSite<1>(), LoopSite<2>(), LoopSite<3>(),
    LoopSite<4>(), LoopSite<5>(), LoopSite<6>(), LoopSite<7>(),
    Native<51,ObserveStore<51,uint64_t>>("Scene.R", "bool8(Access16*,Quat*,u64)",0x000E4B90),
    Native<52,ObserveStore<52,const void*,uint64_t>>("Scene.TR","bool8(Access16*,V4*,Quat*,u64)",0x000E4450),
    Native<53,ObserveStore<53,const void*,const void*,uint64_t>>(
        "Scene.TRS","bool8(Access16*,V4*,Quat*,V4*,u64)",0x002539B0),
    Native<54,ObserveStore<54,const void*,const void*,uint64_t,uintptr_t>>(
        "Scene.TRS.Job","bool8(Access16*,V4*,Quat*,V4*,u64,uintptr)",0x0146ED8C),
    Native<55,BulkTransforms>("Scene.TRS.Bulk","void(Table*,Pose*,uintptr,u64)",0x00118C10),
    Native<56,Batch<56>>("Skin.HierarchyBatch","void(self*,Job*,u32)",0x00C8DCC0),
    Native<57,Batch<57>>("Skin.StreamBatch","void(self*,Job*,u32)",0x00C8E560),
    Native<58,Pack>("Skin.Pack","void(out*,Matrix4x4*,size_t)",0x00C8EF50),
    Native<66,SubmitRange>("Skin.SubmitRange","void(desc*,u32,u32,u32)",0x0043EB40),
    Native<61,WorldRotation>("Scene.WorldRotation","void(Transform*,Quat*)",0x000E3A60),
    Native<62,VectorStore<62>>("Scene.WorldPosition","bool8(Access16*,V4*)",0x000DBD70),
    Native<63,VectorStore<63,uint64_t>>("Scene.LocalPosition","bool8(Access16*,V4*,u64)",0x000E4B10),
    Native<64,VectorStore<64,uint64_t>>("Scene.LocalScale","bool8(Access16*,V4*,u64)",0x000E53E0)
};

inline APH_NativeProc EngineFunction(uintptr_t rva) {
    if (!player || rva >= 0x022BB000) return nullptr;
    const auto target = reinterpret_cast<APH_NativeProc>(reinterpret_cast<uintptr_t>(player) + rva);
    uint32_t timestamp = 0, size = 0;
    MEMORY_BASIC_INFORMATION region{};
    if (!VirtualQuery(reinterpret_cast<void*>(target), &region, sizeof(region)) || region.AllocationBase != player ||
        region.Type != MEM_IMAGE || region.State != MEM_COMMIT || (region.Protect & (PAGE_NOACCESS | PAGE_GUARD)) ||
        !(region.Protect & (PAGE_EXECUTE | PAGE_EXECUTE_READ | PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY)) ||
        !APH_ModuleBuild(target, &timestamp, &size) || timestamp != 0x6AEC554E || size != 0x022BB000) return nullptr;
    return target;
}

inline void Request(const applepie::Client& host, HMODULE assembly, const std::atomic<uint64_t>& epoch,
                    APH_NativeProc(*resolve)(HMODULE, uintptr_t)) {
    activeEpoch = &epoch;
    gameAssembly = assembly;
    player = GetModuleHandleW(L"UnityPlayer.dll");
    const bool verified = EngineFunction(0x000E4E90) != nullptr;
    bound = verified && probe.Bind(assembly, verified);
    const auto request = [&](Site& site, APH_NativeProc target) {
        site.status = bound && target ? site.request(host, site, target) : APH_E_UNAVAILABLE;
        if (site.status == APH_OK) site.status = APH_PENDING;
    };
    for (auto& site : sites) request(site, resolve(assembly, site.rva));
    for (auto& site : engine) request(site, EngineFunction(site.rva));
}

inline bool Advance() {
    bool pending = false;
    auto advance = [&](auto& list) {
        for (auto& site : list) {
            if (site.status == APH_PENDING || site.status == APH_E_BUSY) site.status = site.advance();
            pending |= site.status == APH_PENDING || site.status == APH_E_BUSY;
        }
    };
    advance(sites);
    advance(engine);
    return pending;
}

inline bool Coverage() {
    if (!bound || !switchObserver.handle()) return false;
    for (const auto& site:sites) if (site.status!=APH_OK) return false;
    for (const auto& site:engine) if (site.status!=APH_OK) return false;
    for (const auto& loop:loops)
        if (native::Load<uintptr_t>(player,loop.slot)!=reinterpret_cast<uintptr_t>(player)+loop.rva) return false;
    return true;
}

inline bool ObserveLife(const applepie::Client& host) {
    if (!bound || sites[0].status!=APH_OK || !probe.Session().Bind(host,gameAssembly)) return false;
    if (!switchObserver.handle() && applepie::endfield::SetMainI32<10>::Listen(
            switchObserver,Switching,nullptr,APH_BEFORE,APH_MODULE_OBSERVER)!=APH_OK) return false;
    return true;
}

inline void LogStatus(bool capture = false) {
    auto log = [&](const auto& list) {
        for (const auto& site : list) {
            if (capture) probe.Log("observer|%s|%d\n", site.name, site.status);
            else {
                char line[192];
                std::snprintf(line, sizeof(line), "[ActionMod Skeleton] observer|%s|%d\n", site.name, site.status);
                OutputDebugStringA(line);
            }
        }
    };
    log(sites);
    log(engine);
    if (capture && bound) {
        for (const auto& loop : loops) {
            const auto fn = native::Load<uintptr_t>(player, loop.slot);
            probe.Log("loop-binding|%llu|%s|%d\n", probe.CaptureId(), loop.name,
                      fn == reinterpret_cast<uintptr_t>(player) + loop.rva);
        }
    }
}

inline APH_Result Close() {
    probe.EndEpoch();
    if (CaptureLog::Busy()) return APH_PENDING;
    for (auto& site : sites) {
        if (!site.close) continue;
        const auto closed = site.close();
        if (closed != APH_OK) return closed == APH_E_BUSY ? APH_PENDING : closed;
    }
    return APH_OK;
}
} // namespace skeleton::stages

