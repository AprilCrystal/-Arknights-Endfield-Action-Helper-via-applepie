#define NOMINMAX
#define ACTIONMOD_CAPTURE_DIR L"bin/fixture"
#define ACTIONMOD_OFFLINE
#include "applepie_client.h"
#include "../../ApplepieManager/src/hub_core.h"
#include "../SkeletonStages.h"
#include <thread>
#include <cstdio>
#include <limits>
#include <memory>
using namespace skeleton;

static int checks = 0;
#define CHECK(test) do { ++checks; if (!(test)) { std::printf("FAIL %d: %s\n", __LINE__, #test); \
    fflush(stdout); ExitProcess(1); } } while (0)

struct alignas(16) Block {
    unsigned char bytes[1024]{};
    template<class T> void set(size_t offset, T value) { std::memcpy(bytes + offset, &value, sizeof(value)); }
};
static bool CloseFloat(float a, float b) { return std::abs(a-b) < 1e-5f; }

static void hierarchy() {
    Block root, child, managed, data;
    const void* children[]{&child};
    root.set(8, -1); root.set(0x70, children); root.set(0x80, 1); root.set(0x38, &data);
    child.set(8, -2); child.set(0x38, &data); child.set(0x40, 1);
    managed.set(0x10, &root);
    CHECK(native::Object(&managed, -1) == &root);
    CHECK(!native::Object(&managed, -2));
    CHECK(native::Follow(&root, {0}, -2) == &child);
    CHECK(!native::Follow(&root, {1}, -2));
    CHECK(!native::Follow(&root, {0}, -3));
    int32_t parents[]{-1,0};
    native::LocalTRS trs[]{
        {{1,2,3},0,{0,0,.70710678f,.70710678f},{2,1,1},0},
        {{2,0,0},0,{},{1,1,1},0}};
    data.set(0x10, 2); data.set(0x18, trs); data.set(0x20, parents);
    native::Hierarchy h;
    data.set(0, 37ull);
    CHECK(!std::strcmp(h.Open(&root), "hierarchy-busy"));
    CHECK(native::Load<uint64_t>(&data,0) == 37);
    data.set(0, 0ull);
    Pose p;
    CHECK(!h.Open(&root) && !h.Read(&child,p));
    CHECK(CloseFloat(p.world.x,1) && CloseFloat(p.world.y,6) && CloseFloat(p.world.z,3));
    CHECK(CloseFloat(p.parentRotation.z,.70710678f) && CloseFloat(p.worldRotation.w,.70710678f));
    data.set(0, 38ull);
    CHECK(!std::strcmp(h.Read(&child,p), "hierarchy-changed"));
    data.set(0, 0ull);
    parents[1] = 1; CHECK(!std::strcmp(h.Read(&child,p), "bad-parent"));
    parents[1] = -2; CHECK(!std::strcmp(h.Read(&child,p), "bad-parent"));
    parents[1] = 0;
    trs[0].rotation.x = std::numeric_limits<float>::quiet_NaN();
    CHECK(!std::strcmp(h.Read(&child,p), "invalid-parent"));
    child.set(0x40, 2); CHECK(!std::strcmp(h.Read(&child,p), "bone-index"));
    std::vector<Node> nodes{{1,-1,0,"base"}, {2,0,0,"s"}, {3,1,0,"u"}, {4,2,0,"f"}, {5,3,0,"h"}};
    CHECK(ValidArm(nodes, {1,2,3,4}) && ValidArm(nodes, {-1,2,3,4}));
    CHECK(!ValidArm(nodes, {1,3,2,4}) && !ValidArm(nodes, {1,2,2,4}));
    CHECK(UniqueBoneName(nodes, "u") == 2);
    nodes[4].name = "u"; CHECK(UniqueBoneName(nodes, "u") < 0);
    nodes[4].parent = 12; CHECK(!ValidArm(nodes, {1,2,3,4}));
    std::puts("PASS passive TRS, hierarchy gate, reconstruction and mapping");
}

static void trace() {
    auto storage = std::make_unique<MorphTrace>();
    auto& t = *storage;
    t.Start(1);
    TraceTarget a;
    a.stamp = {1, 7, 42, 2};
    a.writerRun = 7;
    a.animator = 123; a.binding = 456;
    a.buffer = 789;
    a.slots = {1,3,6,8};
    a.meshCount = 1; a.meshes[0] = {99, 55, 9, a.slots};
    CHECK(t.Target(a));
    Event e;
    const JobIdentity job{12345, 11};
    const auto first = t.Publish(a.stamp, job);
    CHECK(first != 0 && !t.Enter({12345, 12}, "wrong-type").entered && !t.Enter({77, 11}, "wrong-group").entered);
    const auto old = t.Enter(job, "old");
    CHECK(old.entered && old.published == first);
    ++a.stamp.run; ++a.stamp.frame;
    CHECK(t.Target(a));
    const auto second = t.Publish(a.stamp, job);
    CHECK(second > first);
    t.Return(old, true, Tick());
    CHECK(t.Pop(e) && e.fence.stamp.run == 7 && e.fence.published == first);
    std::thread worker([&] { auto current=t.Enter(job,"test"); t.Return(current,true,Tick()); });
    worker.join();
    CHECK(t.Pop(e) && e.fence.stamp.run == 8 && e.fence.stamp.tid != GetCurrentThreadId());
    CHECK(e.fence.published == second && e.fence.entered >= second && e.returned >= e.fence.entered);
    CHECK(!t.Enter(job,"reused").entered);
    CHECK(t.Publish(a.stamp, job) > second);
    ++a.stamp.generation;
    CHECK(t.Target(a) && !t.Enter(job,"wrong-generation").entered);
    CHECK(!t.EnterWriter(788,3,false).stamp.capture);
    CHECK(!t.EnterWriter(789,2,false).stamp.capture);
    auto w = t.EnterWriter(789,3,false);
    CHECK(w.bone == 2 && w.stamp.run == 7);
    w.rotation = w.bone;
    t.LeaveWriter(w);
    CHECK(t.Pop(e) && e.write.rotation == 2 && t.Direct() == 2);
    Block jobdata;
    uint16_t map[]{1,3,8,19};
    unsigned char poses[9*40]{};
    poses[3*40+36] = 1;
    jobdata.set(0x10,9); jobdata.set(0x18,poses); jobdata.set(0x20,9);
    jobdata.set(0x28,uint16_t(4)); jobdata.set(0x30,map);
    for (size_t offset : {0x40,0x48,0x50,0x70,0x78}) jobdata.set(offset,1ull);
    auto compact = t.EnterWriter(789,-1,true);
    ReadCompactMap(compact,&jobdata); FinishCompact(compact);
    CHECK(compact.valid && compact.eligible==3 && compact.mapped==11 && compact.issued==0);
    CHECK(compact.expected==1 && compact.selected==2);
    compact.conversions = 1; FinishCompact(compact); CHECK(compact.issued==2);
    t.LeaveWriter(compact); CHECK(t.Pop(e) && e.write.issued==2);
    compact=t.EnterWriter(789,-1,true);
    jobdata.set(0,1); ReadCompactMap(compact,&jobdata);
    compact.conversions = 3; FinishCompact(compact);
    CHECK(compact.force && compact.issued==11);
    t.LeaveWriter(compact); CHECK(t.Pop(e));
    Matrix matrices[9]{}; matrices[6][12]=2.5f;
    CHECK(!t.EnterSkin(99,matrices,8,0).stamp.capture);
    auto m = t.EnterSkin(99,matrices,9,123);
    matrices[6][12] = -1;
    t.LeaveSkin(m);
    SkinEvent skin;
    CHECK(t.Pop(skin) && skin.mask == 15 && skin.values[2][12] == 2.5f && skin.renderer == 55);
    Block table, access, tr1, tr2;
    a.rig.hierarchy=0x312;
    a.rig.indices={2,4,5,8};
    a.rig.keys={0,reinterpret_cast<uintptr_t>(&tr1),0,reinterpret_cast<uintptr_t>(&tr2)};
    CHECK(t.Target(a));
    access.set(0,0x312ull); access.set(8,4);
    Rotation q{0,0,0,1};
    auto store=t.EnterStore(&access,0xdaa4e,2,&q);
    q.w=-1;
    t.LeaveStore(store,0);
    StoreEvent saved;
    CHECK(t.Pop(saved) && saved.mask==2 && saved.channels==2 && saved.changed==0 && saved.input.w==1);
    access.set(0,0x321ull);
    CHECK(!t.EnterStore(&access,0xdaa4e,2,&q).mask);
    tr1.set(0x38,0x312ull); tr1.set(0x40,4);
    tr2.set(0x38,0x312ull); tr2.set(0x40,8);
    auto world=t.EnterWorldRotation(&tr1,0xe3a41,&q);
    t.LeaveStore(world);
    CHECK(t.Pop(saved) && saved.world && saved.mask==2 && saved.changed==-1 && saved.input.w==-1);
    CHECK(!t.EnterWorldRotation(nullptr,0xe3a41,&q).mask);
    Vector point{.1f,.2f,.3f};
    auto pos=t.EnterStore(tr2.bytes+0x38,0x429ff4,1,&point);
    t.LeaveStore(pos,0);
    CHECK(t.Pop(saved) && !saved.world && saved.mask==8 && saved.channels==1 && saved.input.z==.3f && saved.input.w==0);
    Block limb,p1,p2,u,h;
    u.set(0x10,&tr1); h.set(0x10,&tr2);
    p1.set(0x10,&u); p2.set(0x10,&h);
    limb.set(0x20,.25f); limb.set(0x24,uint8_t(1)); limb.set(0x60,.6f);
    limb.set(0x80,&p1); limb.set(0x88,&p1); limb.set(0x90,&p2);
    auto state=InspectSolver(&limb,a.rig);
    CHECK(state.mask==10 && state.initiated && state.position==.25f && state.rotation==.6f);
    limb.set(0x80,&p2);
    CHECK(InspectSolver(&limb,a.rig).mask==8 && !InspectSolver(nullptr,a.rig).mask);
    const uintptr_t items[]{0,a.rig.keys[1],0,a.rig.keys[3]};
    table.set(0,4); table.set(8,items); table.set(0x18,4ull);
    auto bulk=t.EnterBulk(&table,0x3f09a4);
    t.LeaveStore(bulk);
    CHECK(t.Pop(saved) && saved.mask==10 && saved.changed==-1);
    tr2.set(0x40,9);
    bulk=t.EnterBulk(&table,0x3f09a4);
    t.LeaveStore(bulk); CHECK(t.Pop(saved) && saved.mask==2);
    table.set(0x18,0ull);
    CHECK(!t.EnterBulk(&table,0x3f09a4).mask);
    CHECK(!t.EnterNative(123,true,"other").stamp.capture);
    auto n=t.EnterNative(456,true,"morph");
    CHECK(t.Pending()==1 && n.stamp.capture == 1);
    t.Stop(); t.LeaveNative(n); CHECK(t.Stale() == 1 && !t.Pop(e) && !t.Pending());
    t.Start(2); CHECK(!t.EnterNative(123,false,"old").stamp.capture);
    Queue<int,2> fifo;
    int data = 0; CHECK(fifo.Push(10) && fifo.Push(11) && !fifo.Push(12));
    CHECK(fifo.Pop(data) && data == 10 && fifo.Push(12) && fifo.Pop(data) && data == 11 && fifo.Pop(data) && data == 12);
    std::puts("PASS publication reuse, cross-thread return, stale actor, masks, dirty slots, skin copies, queue");
}

static void bindingTrace() {
    Block job,binding,skeleton,stream;
    uint16_t indices[]{9,8,5,4,17,1},avatars[]{6,5,3,4,1,2};
    uint16_t first[]{4,2},second[]{1,3,5};
    uint8_t poses[20*40]{},flags[6]{};
    Vector positions[6]{},scales[6]{};
    Rotation rotations[6]{};
    float weights[6]{};
    poses[8*40+36]=poses[5*40+36]=poses[17*40+36]=poses[1*40+36]=1;
    job.set(0x10,20); job.set(0x20,20); job.set(0x18,poses);
    job.set(4,.75f);
    job.set(0x28,uint16_t(6)); job.set(0x30,indices);
    job.set(0x40,positions);job.set(0x48,rotations);job.set(0x50,scales);
    job.set(0x70,weights);job.set(0x78,flags);
    binding.set(0,indices); binding.set(0x40,avatars);
    binding.set(0x60,positions);binding.set(0x80,rotations);binding.set(0xa0,scales);
    binding.set(0x180,weights);binding.set(0x1a0,flags);
    for (size_t off:{0x10,0x50,0x70,0x90,0xb0,0x190,0x1b0}) binding.set(off,6ull);
    binding.set(0x200,first);binding.set(0x210,2ull);binding.set(0x220,second);binding.set(0x230,3ull);
    WriterTicket w;
    w.stamp.capture=1;w.optimized=true;w.slots={1,5,8,4};
    ReadCompactMap(w,&job);
    CHECK(w.output.key.Valid() && w.output.key==BindingBuffer(&binding));
    CHECK(w.valid && w.mapped==15 && w.expected==3 && w.selected==6);
    const ArmSlots expected{5,2,1,3};
    CHECK(w.output.ordinal==expected);
    for (int j:{1,2,4}) {
        rotations[j]=ik::Unit(Rotation{j*.1f,0,0,1});
        w.output.Record(++w.conversions,&rotations[j]);
        flags[j]=4;weights[j]=.75f;
    }
    FinishCompact(w);
    CHECK(w.issued==6);
    flags[2]=0;
    w.output.Check(&job,w.issued);
    CHECK(w.output.checked==4);
    flags[2]=4;
    w.output.Check(&job,w.issued);
    CHECK(w.output.checked==6);
    Consumer c{};
    c.Inspect(&binding,w.slots);
    CHECK(c.key==w.output.key && c.mapped==15 && c.selected==6 && !c.duplicates);
    CHECK(c.arm[1].avatar==3 && c.arm[1].ordinal==2 && c.arm[1].list==1 && c.arm[2].list==2);
    CHECK(c.arm[2].weight==.75f && c.arm[2].input.x==rotations[1].x);
    skeleton.set(0x18,7);
    stream.set(8,8ll);
    const uintptr_t transforms[]{0,100,200,300,400,500,600};
    c.Scene(&skeleton,transforms,{200,300,500,410});
    CHECK(c.arm[1].sceneMatch && c.arm[2].sceneMatch && !c.arm[3].sceneMatch);
    for (size_t i:{1,3,5}) stream.set(32+48*i,Rotation{});
    StreamAudit audit{};
    audit.Begin(&binding,&skeleton,&stream,8);
    CHECK(audit.listed==5 && audit.flags[4]==3 && audit.flags[0]==2 && audit.sample.selected==7);
    CHECK(audit.sample.arm[0].ordinal==4 && audit.sample.arm[0].source==17);
    CHECK(HandleBuffer(job.bytes+0x28)==audit.sample.key);
    first[1]=4;
    StreamAudit repeated{};
    repeated.Begin(&binding,&skeleton,&stream,7);
    CHECK(!repeated.listed && !repeated.sample.selected);
    first[1]=2;
    c.Stream(&skeleton,&stream,false);
    stream.set(32+48*3,rotations[2]);
    rotations[2]={};
    c.Stream(&skeleton,&stream,true); c.Feedback(&binding);
    audit.End(&binding,&skeleton,&stream);
    CHECK(audit.sample.arm[1].pose && audit.sample.arm[1].output.x!=0 &&
          audit.sample.arm[1].feedbackValid && audit.sample.arm[1].feedback.x==0);
    CHECK(c.arm[1].pose && c.arm[1].prior.x==0 && c.arm[1].output.x!=0 && c.arm[1].feedbackValid);
    CHECK(c.arm[1].feedback.x==0 && c.arm[1].input.x!=0);
    Consumer missing{};
    binding.set(0x1b0,5ull);
    missing.Inspect(&binding,w.slots);
    CHECK(!missing.selected);
    binding.set(0x1b0,6ull);
    indices[2]=8;
    Consumer dup{};
    dup.Inspect(&binding,w.slots);
    CHECK(dup.duplicates==4 && dup.selected==0);
    std::puts("PASS Morph output bytes/flags, compact -> Avatar -> native Transform, stream before/after, conflicting slots");
}

static void state(applepie::Client& client, uint32_t wanted) {
    const auto deadline = GetTickCount64() + 3000;
    while (GetTickCount64() < deadline) {
        APH_OwnerStatus s{};
        if (client.Status(s) != APH_OK || APH_OwnerHasFault(s.state)) break;
        if (s.state == wanted) return;
        Sleep(2);
    }
    CHECK(false);
}

static void skinPath() {
    auto storage=std::make_unique<MorphTrace>();
    auto& t=*storage;
    t.Start(9);
    TraceTarget a;
    a.stamp={9,7,42,2};
    a.rig.hierarchy=0x312;
    a.rig.indices={24,3,6,11};
    Block batch,info,mesh;
    alignas(16) unsigned char renderer[0x2a0]{},data[0x108]{};
    const auto key=reinterpret_cast<uintptr_t>(renderer);
    const auto name=-321;
    std::memcpy(renderer+8,&name,sizeof(name));
    const void* meshPtr=&mesh;
    std::memcpy(renderer+0x298,&meshPtr,sizeof(meshPtr));
    mesh.set(0x38,data);
    Matrix mats[6]{},bind[6]{};
    mats[1][3]=11;bind[1][9]=4;
    const void* ptr=bind;
    std::memcpy(data+0xf0,&ptr,sizeof(ptr));
    uint32_t count=6;
    std::memcpy(data+0x100,&count,sizeof(count));
    const uintptr_t renderers[]{0,0,key};
    const void* descriptors[]{nullptr,nullptr,&info};
    int32_t bones[]{-1,24,3,6,11,30};
    uint32_t palette[]{0,4,2,3,5,1};
    info.set(0x10,a.rig.hierarchy); info.set(0x20,6);
    info.set(0x38,bones); info.set(0x40,palette);
    batch.set(0,renderers); batch.set(0x10,descriptors); batch.set(0x18,3);
    batch.set(0x40,2ull); batch.set(0x48,1ull);
    SkinBatch slice{&batch,1,0xc8e453,9,Tick()};
    CHECK(t.Target(a));
    auto sample=t.EnterSkin(key,mats,count,slice.matrixCaller,slice);
    const ArmSlots expected{5,2,3,1};
    CHECK(sample.map==1 && sample.mask==15 && sample.slots==expected && sample.renderer==name);
    CHECK(sample.values[3][3]==11 && sample.bind[3][9]==4 && sample.began==slice.began);
    SkinPacked(sample,0x1e1de3,1); CHECK(!sample.destinations && !sample.packed);
    SkinPacked(sample,0x1e1e11,3);
    CHECK(sample.destinations==2 && sample.packMask==10);
    SkinPacked(sample,0x1e1da7,count);
    CHECK(sample.packMask==15 && sample.destinations==3);
    t.LeaveSkin(sample);
    SkinEvent saved;
    CHECK(t.Pop(saved) && saved.began<=saved.stamp.tick && saved.stamp.tick<=saved.packed && saved.packed<=saved.returned);
    CHECK(!t.EnterSkin(key,mats,count,0xc8e66c,slice).stamp.capture);
    palette[5]=4;
    CHECK(!t.EnterSkin(key,mats,count,slice.matrixCaller,slice).stamp.capture);
    palette[5]=7;
    CHECK(!t.EnterSkin(key,mats,count,slice.matrixCaller,slice).stamp.capture);
    palette[5]=1;
    a.meshCount=1;
    a.meshes[0]={key,name,count,expected};
    CHECK(t.Target(a));
    sample=t.EnterSkin(key,mats,count,slice.matrixCaller,slice);
    CHECK(sample.map==2);
    t.LeaveSkin(sample);
    a.meshes[0].slots[1]=4;
    CHECK(t.Target(a));
    sample=t.EnterSkin(key,mats,count,slice.matrixCaller,slice);
    CHECK(sample.map==3 && sample.slots==expected);
    t.LeaveSkin(sample);
    std::puts("PASS skin worker slice, double indirection, bindpose, conflict, duplicate and actual packing scope");
}
static void lifecycle() {
    CHECK(!GetModuleHandleW(L"GameAssembly.dll"));
    CHECK(hub::initialize() == APH_OK);
    auto dll = LoadLibraryW(L"bin\\ActionModProbe.dll");
    CHECK(dll);
    auto manifest = reinterpret_cast<const APH_Manifest*>(GetProcAddress(dll, "APH_PluginManifest"));
    auto info = reinterpret_cast<const APH_PluginInfoData*>(GetProcAddress(dll, "APH_PluginInfo"));
    auto attach = reinterpret_cast<APH_AttachFn>(GetProcAddress(dll, "APH_Attach"));
    auto enable = reinterpret_cast<APH_EnableFn>(GetProcAddress(dll, "APH_Enable"));
    CHECK(manifest && info && attach && enable && manifest->size == sizeof(*manifest));
    CHECK(!std::strcmp(manifest->id,"actionmod.probe") && info->plugin_version == APH_VERSION(0,0,17));
    MEMORY_BASIC_INFORMATION protection{};
    CHECK(VirtualQuery(info, &protection, sizeof(protection)) && protection.Protect == PAGE_READONLY);
    const auto owner = hub::add_owner(*manifest, dll);
    CHECK(owner && hub::attach(owner, attach) == APH_OK);
    applepie::Client observer;
    const APH_AttachArgs args{sizeof(args),0,owner,hub::api()};
    CHECK(observer.Attach(&args)==APH_OK);
    APH_LifecycleApi life{};
    CHECK(observer.Service(life)==APH_OK);
    uint64_t previous = 0;
    for (int i=0; i<3; ++i) {
        auto epoch = hub::begin_enable(owner);
        CHECK(epoch > previous);
        hub::finish_enable(owner, hub::enable(owner,enable,epoch),epoch);
        state(observer,APH_OWNER_ACTIVE);
        if (previous) CHECK(life.complete_enable(owner,previous, APH_OK)==APH_E_STALE);
        CHECK(life.disable(owner)==APH_PENDING);
        state(observer,APH_OWNER_DISABLED);
        previous=epoch;
    }
    std::printf("PASS Applepie Core + %s v0.0.%llu, no game, 3 enable/disable cycles\n",manifest->id,info->plugin_version);
}
#include "lease.h"
#include "trace.h"
#include "palette.h"
int main() {
    hierarchy(); trace(); bindingTrace(); skinPath(); lifecycle(); lease_test::run();
    OfflineTrace::run();
    palette_test::run();
    std::printf("PASS %d offline checks\n",checks);
    return 0;
}


