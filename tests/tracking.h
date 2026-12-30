#pragma once
static float compareTracking(const ArmPose& pose,std::ifstream& data,uint64_t actor,int index) {
    char bytes[64]{};
    CHECK(data.read(bytes,64));
    ArmSample s;
    CHECK(!s.Read(bytes,63) && s.Read(bytes,64));
    CHECK(s.session==actor && s.sequence==static_cast<uint64_t>(index) && s.timeMs==s.sequence*17);
    CHECK(s.confidence>.8f && std::abs(s.x-(index%2 ? .64f : .36f))<1.e-5f);
    Basis body;
    CHECK(BodyAxes({0,0,-.4f},{0,.56f,.001f},{1,0,0},body));
    Request goal;
    CHECK(Retarget(pose,body,s.upper,s.lower,goal));
    Bend bend;
    Result out;
    CHECK(Solve(pose,actor,goal,bend,out));
    const auto base=Forward(pose,Original(pose));
    const auto basis=pose[1].parentBasis;
    const auto error=std::max(Length(out.predicted.elbow-basis.Apply(base.elbow)),
                              Length(out.predicted.hand-basis.Apply(base.hand)));
    if (error>=.00015f)
        std::printf("tracking mismatch %d rig %llu, offset=%.9g, reach=%.9g, bend radius=%.9g\n",
                    index,actor,error,Length(base.hand),Length(Project(base.elbow,Unit(base.hand))));
    CHECK(error<.00015f);
    return error;
}

static void trackingTest() {
    BodyPose rig;
    auto set=[&](int i,Vector p) {rig.joints[i].world=p;};
    set(13,{-.12f,.5f,0}); set(14,{.12f,.5f,0});
    for (int i=0;i<2;++i) {
        const float x=i?.08f:-.08f;
        set(1+i,{x,0,0}); set(3+i,{x,-.4f,.06f});
        set(5+i,{x,-.8f,0}); set(19+i,{x,-.925f,0});
    }
    CHECK(rig.Orient() && rig.reference==2 && rig.axes.z.z>.999f);
    set(4,{.08f,-.4f,-.06f});
    CHECK(!rig.Orient() && !rig.reference);
    set(3,{-.08f,-.4f,-.06f});
    CHECK(rig.Orient() && rig.reference==2 && rig.axes.z.z<-.999f);
    set(19,{-.08f,-.8f,.1f}); set(20,{.08f,-.8f,.1f});
    CHECK(!rig.Orient()); // Foot and knee evidence contradict each other.
    set(3,{-.08f,-.4f,0}); set(4,{.08f,-.4f,0});
    CHECK(rig.Orient() && rig.reference==1 && rig.axes.z.z>.999f);
    std::ifstream body("bin/body-replay.txt");
    int f=0,n=0,knees=0;
    while (body>>f) {
        Basis expected;
        body>>expected.x>>expected.y>>expected.z;
        for (auto& j:rig.joints) body>>j.world;
        CHECK(body && rig.Orient());
        CHECK(Length(rig.axes.x-expected.x)<.002f && Length(rig.axes.y-expected.y)<.002f &&
              Length(rig.axes.z-expected.z)<.002f);
        ++n;
        if (rig.reference==2) ++knees;
    }
    if (n) std::printf("PASS %d real torso refits, %d using knee reference\n",n,knees);
    Basis fixed;
    CHECK(!BodyAxes({1,0,0},{1,0,0},{0,0,1},fixed));
    CHECK(!BodyAxes({1,0,0},{0,1,0},{0,1,0},fixed));
    CHECK(BodyAxes({1,0,0},{0,1,0},{0,0,-1},fixed) && fixed.z.z<0);
    CHECK(BodyAxes({1,0,0},{0,1,0},{0,0,1},fixed) && fixed.z.z>0);
    const auto bad=std::numeric_limits<float>::quiet_NaN();
    ArmSample s{17,5,1040,{1,0,0},{0,0,1},.2f,.4f,1};
    TrackedArm tracking;
    tracking.Open(1,17,1000);
    auto p=arm();
    Result out;
    CHECK(!tracking.Step(p,fixed,1,1,1000,out));
    CHECK(!tracking.Offer(s,1030) && !tracking.Offer(s,1300));
    auto invalid=s;
    invalid.session=78; CHECK(!tracking.Offer(invalid,1040));
    invalid=s; invalid.upper.x=bad; CHECK(!tracking.Offer(invalid,1040));
    invalid=s; invalid.lower.z=2; CHECK(!tracking.Offer(invalid,1040));
    invalid=s; invalid.confidence=bad; CHECK(!tracking.Offer(invalid,1040));
    CHECK(tracking.Offer(s,1040) && !tracking.Offer(s,1040));
    CHECK(tracking.Step(p,fixed,1,2,1040,out));
    CHECK(!tracking.Step(p,fixed,1,2,1041,out));
    const auto first=tracking.WeightNow();
    CHECK(first>0 && first<1);
    for (int i=3;i<=14;++i) {
        const uint64_t now=1040+16*(i-2);
        if ((i%3)==0) {
            ++s.sequence; s.timeMs=now;
            CHECK(tracking.Offer(s,now));
        }
        CHECK(tracking.Step(p,fixed,1,i,now,out));
    }
    CHECK(tracking.WeightNow()==1);
    CHECK(Length(out.predicted.elbow-Vector{.21f,0,0})<1.e-5f);
    CHECK(Length(out.predicted.hand-Vector{.21f,0,.23f})<1.e-5f);
    Basis turned{{0,0,-1},{0,1,0},{1,0,0}};
    CHECK(tracking.Step(p,turned,1,15,1248,out));
    CHECK(Length(out.predicted.hand-Vector{.23f,0,-.21f})<1.e-5f);
    CHECK(tracking.Step(p,turned,1,16,1330,out));
    CHECK(tracking.WeightNow()>0 && tracking.WeightNow()<1);
    p[1].rotation=Unit(Rotation{.08f,0,.25f,1});
    CHECK(tracking.Step(p,turned,1,17,1590,out));
    CHECK(tracking.WeightNow()==0 && Same(out.overlay,Original(p)));
    ++s.sequence; s.timeMs=1600;
    CHECK(tracking.Offer(s,1600) && tracking.Step(p,turned,1,18,1610,out));
    ++s.sequence; s.timeMs=1620; s.confidence=0;
    CHECK(tracking.Offer(s,1620) && tracking.Step(p,turned,1,19,1620,out));
    CHECK(tracking.Step(p,turned,1,20,1870,out));
    CHECK(!tracking.WeightNow() && Same(out.overlay,Original(p)));
    ++s.sequence; s.timeMs=1890; s.confidence=1;
    CHECK(tracking.Offer(s,1890) && tracking.Step(p,turned,1,21,1890,out));
    CHECK(tracking.Step(p,turned,1,22,1900,out,1,true));
    ++s.sequence; s.timeMs=1900;
    CHECK(!tracking.Offer(s,1900));
    CHECK(!tracking.Step(p,turned,2,23,1910,out) && tracking.WeightNow()==0);
    tracking.Open(2,17,1940);
    CHECK(!tracking.Offer(s,1950));
    std::puts("PASS stream age, ordering, turn, dropout, explicit loss, manual withdrawal and rebind");
}

