#pragma once
#include "MorphTrace.h"
#include "ArmOverlay.h"

namespace skeleton::trial {
inline bool Connected(const ArmPose& p) {
    for (size_t i=0;i<4;++i) {
        if (p[i].index<0 || (i && p[i].parent!=p[i-1].index) || !p[i].rotation.Valid() ||
            !p[i].local.Finite() || !p[i].world.Finite() || !p[i].scale.Finite()) return false;
        for (size_t j=0;j<i;++j) if (p[i].index==p[j].index) return false;
    }
    return true;
}

inline bool SamePose(const ArmPose& a,const ArmPose& b) {
    if (!Connected(a) || !Connected(b)) return false;
    for (size_t i=0;i<4;++i) {
        if (a[i].index!=b[i].index || a[i].parent!=b[i].parent ||
            !ik::SameRotation(a[i].rotation,b[i].rotation) ||
            ik::Length(a[i].local-b[i].local)>2.e-5f || ik::Length(a[i].scale-b[i].scale)>2.e-5f ||
            ik::Length(a[i].world-b[i].world)>4.e-4f) return false;
    }
    return true;
}

// Compare child and parent in the same renderer space. Unbind the two
// palette matrices independently. No assumptions about world origin or
// uniform scales, no engine Transform access in this numerical check.
struct Affine {
    Basis linear;
    Vector translation;
    static Vector Column(const Matrix& m,size_t i) { return {m[4*i],m[4*i+1],m[4*i+2]}; }
    static bool Load(const Matrix& m,Affine& a) {
        for (float n:m) if (!std::isfinite(n)) return false;
        if (std::abs(m[3])+std::abs(m[7])+std::abs(m[11])+std::abs(1-m[15])>1.e-5f) return false;
        a={{Column(m,0),Column(m,1),Column(m,2)},Column(m,3)};
        return std::abs(a.linear.x.Dot(a.linear.y.Cross(a.linear.z)))>1.e-7f;
    }
    bool Unbind(const Matrix& input,const Matrix& bind) {
        Affine s,b;
        if (!Load(input,s) || !Load(bind,b)) return false;
        auto unbind=[&](Vector& column){
            Vector unit;
            if (!b.linear.ToLocal(column,unit)) return false;
            column=s.linear.Apply(unit);
            return column.Finite();
        };
        linear={};
        if (!unbind(linear.x) || !unbind(linear.y) || !unbind(linear.z)) return false;
        translation=s.translation-linear.Apply(b.translation);
        return translation.Finite();
    }
    bool Contains(const Affine& child,const Pose& local) const {
        Vector delta{};
        if (!linear.ToLocal(child.translation-translation,delta) || ik::Length(delta-local.local)>5.e-4f) return false;
        const auto test=[&](Vector v,Vector axis) {
            Vector column{};
            return linear.ToLocal(v,column) && ik::Length(column-local.rotation.Rotate(axis))<=3.e-4f;
        };
        return test(child.linear.x,{local.scale.x,0,0}) && test(child.linear.y,{0,local.scale.y,0}) &&
               test(child.linear.z,{0,0,local.scale.z});
    }
};

inline bool Palette(const SkinEvent& k,const ArmPose& p) {
    if (k.packedBytes && k.identical!=15) return false;
    if (!Connected(p) || k.caller!=0xc8e453 || k.map!=2 || k.mask!=15 || k.packMask!=15 ||
        !k.destinations || k.began<=0 || k.began>k.stamp.tick || k.stamp.tick>k.packed || k.packed>k.returned)
        return false;
    Affine parent{};
    for (size_t i=0;i<4;++i) {
        Affine joint{};
        if (k.slots[i]<0 || !joint.Unbind(k.values[i],k.bind[i]) || (i && !parent.Contains(joint,p[i]))) return false;
        parent=joint;
    }
    return true;
}

struct Frame {
    int32_t number=-1;
    uint32_t gen=0,revision=0;
    uint64_t run=0;
    int64_t biped=0,dispatch=0,exit=0,latest=0,applyStart=0,applyEnd=0,undoStart=0,undoEnd=0;
    int64_t bulk=0,fix=0,stream=0,evaluate=0;
    unsigned fixed=0,seen=0,applied=0,restored=0,needed=0,streamCount=0;
    unsigned solver=0,limb=0,cameras=0,started=0;
    bool publish=false,pipe=false,mapped=false,finished=false;
    const char* failure=nullptr;
    ArmPose original{},expected{};
    Basis body{};
    bool calibrated=false;
    void Fail(const char* why) { if (!failure) failure=why; }
    bool Is(const Stamp& s) const { return s.generation==gen && s.frame==number; }
    void Reset(int32_t frame,uint32_t generation) {
        *this={}; number=frame; gen=generation;
    }
    void Observe(const StoreEvent& w,DWORD gameThread) {
        if (!Is(w.stamp)) { Fail("late-store"); return; }
        const bool rotation=w.caller==0xdaa4e && w.channels==2 && !w.world && w.stamp.tid==gameThread;
        if (!biped || w.returned<biped) {
            if (rotation && (w.mask==2 || w.mask==4 || w.mask==8)) {
                if (fixed&w.mask) Fail("duplicate-fix");
                fixed|=w.mask;
                fix=(std::max)(fix,w.returned);
            } else if (w.caller==0x3f09a4 && w.mask==15 && w.channels==7 && !bulk) bulk=w.returned;
            else Fail("early-store");
            return;
        }
        if (!rotation || !(w.mask==2 || w.mask==4) || w.changed!=1 || !(needed&w.mask)) {
            Fail("external-store"); return;
        }
        const bool undo=undoStart && w.stamp.tick>=undoStart && w.returned<=undoEnd;
        const bool apply=applyStart && w.stamp.tick>=applyStart && w.returned<=applyEnd;
        const size_t i=w.mask==2 ? 1 : 2;
        auto& mask=undo ? restored : applied;
        if (undo==apply || mask&w.mask || !ik::SameRotation(w.input,(undo ? original : expected)[i].rotation))
            Fail("unexpected-store");
        else mask|=w.mask;
    }
    void Observe(const Event& e) {
        if (e.kind==Event::Kind::Fence) return; // Previous publication can return in this frame.
        if (e.kind==Event::Kind::Write) { Fail("morph-writer"); return; }
        const auto& n=e.native;
        if (!Is(n.stamp) || !n.name) { Fail("late-event"); return; }
        if (!std::strcmp(n.name,"Animator.MorphStream")) {
            if (stream || !n.consumer.key.Valid() || n.consumer.mapped || n.consumer.selected ||
                n.consumer.duplicates) Fail("stream");
            streamCount=n.consumer.key.count;
            stream=e.returned;
        } else if (!std::strcmp(n.name,"Animator.Evaluate")) {
            if (evaluate) Fail("duplicate-animator");
            evaluate=e.returned;
        } else if (std::strcmp(n.name,"Animator.Stage")) Fail("unknown-animator");
    }
    void Observe(const SkinEvent& k,const TraceTarget& t) {
        if (!Is(k.stamp) || !dispatch || k.began<=dispatch || !Palette(k,expected)) {
            Fail("palette"); return;
        }
        unsigned bit=0;
        for (size_t i=0;i<t.meshCount;++i)
            if (k.renderer==t.meshes[i].instance && k.slots==t.meshes[i].slots) bit|=1u<<i;
        if (!bit || (bit&(bit-1)) || (bit&seen)) { Fail("mesh"); return; }
        seen|=bit;
        latest=(std::max)(latest,k.returned);
    }
    static bool SolverOK(const SolverState& s) {
        return s.mask==14 && s.initiated==1 && s.position==0.f && s.rotation==0.f;
    }
    void Baseline(const ArmPose& p,int64_t tick) {
        if (biped || !Connected(p)) Fail("biped");
        biped=tick;
        original=expected=p;
    }
    bool Ready(const ArmPose& p,const TraceTarget& t,uint32_t rev,int64_t tick) {
        if (dispatch || !mapped || !publish || !pipe || !run || t.stamp.run!=run ||
            t.stamp.generation!=gen || t.stamp.frame!=number || rev!=revision || !t.binding ||
            !t.buffer || t.slots!=emptyArmSlots || !t.meshCount) Fail("target");
        if (!biped || !fix || fixed!=14 || !(fix<stream && stream<=bulk && bulk<=evaluate &&
            evaluate<biped && biped<tick) || solver!=1 || limb!=1) Fail("animation");
        if (!SamePose(original,p)) Fail("dispatch-pose");
        dispatch=tick;
        return !failure;
    }
    bool Complete(const ArmPose& p,int64_t tick) {
        if (finished || !dispatch || !seen || !latest || !(latest<exit && exit<tick) ||
            !started || cameras!=started) Fail("render-order");
        if (applied!=needed || !SamePose(expected,p)) Fail("render-pose");
        finished=true;
        return !failure;
    }
};

inline float Distance(Rotation a,Rotation b) {
    const float sign=a.Dot(b)<0 ? -1.f : 1.f;
    const Rotation d{a.x-sign*b.x,a.y-sign*b.y,a.z-sign*b.z,a.w-sign*b.w};
    return std::sqrt(d.Dot(d));
}

// A short clip can ask a straight arm to pull inward. Interpolating both
// rotations by the same fraction then sends the hand sideways. Determine
// the reachable radius first, then aim at the corresponding wrist point.
inline bool ClipReach(const ArmPose& p,ik::Segment fk,float weight,ik::Result& result) {
    const auto& basis=p[1].parentBasis;
    Vector end{};
    if (!basis.ToLocal(result.reachable,end)) return false;
    const auto delta=end-fk.hand,forearm=fk.hand-fk.elbow;
    const auto cross=fk.elbow.Cross(forearm);
    const auto sine=ik::Length(cross);
    const auto axis=ik::Unit(cross,ik::Perpendicular(ik::Unit(fk.hand)));
    const double dot=fk.elbow.Dot(forearm);
    const double radius=std::hypot(dot,double(sine));
    if (radius<1.e-7 || !delta.Finite()) return false;
    const double original=std::atan2(double(sine),dot);
    const double tangent=fk.hand.Dot(delta),quadratic=.5*delta.Dot(delta);
    // At full extension the natural bend normal reverses. Taper the
    // allowed elbow change before reaching it, independently of aiming.
    const double limit=std::clamp(.45*original,.008,.104)*weight;
    const double span=ik::Length(fk.hand)*ik::Length(delta);
    auto solve=[&](double t) {
        const auto change=t*(tangent+t*quadratic);
        const auto cosine=(dot+change)/radius;
        if (cosine<-1.000001 || cosine>1.000001) return false;
        const auto request=std::acos(std::clamp(cosine,-1.,1.))-original;
        const auto radial=std::abs(tangent+t*quadratic)/(std::max)(span,1.e-12);
        // A submillimetre radial change at a straight elbow can switch
        // flexion to extension in one frame while the wrist moves smoothly.
        const auto nearStraight=1.-ik::Smooth(float(original/.26));
        const auto tangentOnly=1.-ik::Smooth(float(radial/.14));
        const auto bend=std::clamp(request,-limit,limit)*(1.-nearStraight*tangentOnly);
        double aimWeight=t;
        if (request!=bend && std::abs(change)>1.e-14 && span>1.e-12) {
            const auto achieved=dot*(std::cos(bend)-1.)-sine*std::sin(bend);
            const auto ratio=std::clamp(achieved/change,0.,1.);
            // For motion along the reach sphere, keep the tangential
            // component even when the arm cannot fully straighten.
            const auto scarce=ik::Smooth(float((1.-ratio)/.70));
            aimWeight*=1.-(1.-ratio)*scarce*ik::Smooth(float((radial-.05)/.20));
        }
        const auto v=axis*float(std::sin(.5*bend));
        const Rotation adjust{v.x,v.y,v.z,float(std::cos(.5*bend))};
        const auto aim=ik::Align(fk.elbow+adjust.Rotate(forearm),fk.hand+delta*float(aimWeight));
        if (Distance(aim,{})>.052f*weight) return false;
        const auto& base=result.baseline;
        result.overlay={ik::Unit(aim*base.upper),
                        ik::Unit(base.upper.Inverse()*adjust*base.upper*base.lower)};
        return true;
    };
    if (solve(weight)) return true;
    double low=0,high=weight;
    for (int i=0;i<17;++i) {
        const auto mid=(low+high)*.5;
        if (solve(mid)) low=mid;
        else high=mid;
    }
    return low>0;
}

// The first pulse and the later blend have distinct ceilings. Limit the
// local angles even for near-extended arms, where a small reach can bend
// the elbow sharply. Never accumulate the result on top of the last frame.
inline bool Reach(const ArmPose& p,uint64_t gen,float weight,bool pulse,ik::Bend& history,ik::Result& result,
                  Vector steering={},bool clip=false) {
    if (!Connected(p) || !(weight>0 && weight<=1)) return false;
    const auto base=ik::Original(p);
    const auto fk=ik::Forward(p,base);
    const auto hand=p[1].parentBasis.Apply(fk.hand);
    if (ik::Length(hand-(p[3].world-p[1].world))>6.e-4f) return false;
    const auto forearm=fk.hand-fk.elbow;
    const float l=ik::Length(fk.elbow),r=ik::Length(forearm);
    if (l<.01f || r<.01f || ik::Length(hand)<.03f) return false;
    // Move tangent to the current reach sphere. Shorten the radius by
    // a small *angle*, not a fixed distance that can buckle a straight arm.
    const auto axis=ik::Unit(hand);
    const auto tangent=ik::Unit(ik::Project({.25f,1,.35f},axis),ik::Perpendicular(axis));
    const float bend=pulse ? .006f : .04f;
    const float dot=fk.elbow.Dot(forearm)*std::cos(bend)-ik::Length(fk.elbow.Cross(forearm))*std::sin(bend);
    const float radius=std::sqrt((std::max)(0.f,l*l+r*r+2.f*dot));
    Vector local{};
    if (!p[1].parentBasis.ToLocal(hand+tangent*(pulse ? .004f : .026f),local)) return false;
    if (!steering.Finite() || ik::Length(steering)>(clip ? .0301f : .0141f) || (clip && pulse)) return false;
    auto offset=clip ? steering : p[1].parentBasis.Apply(ik::Unit(local)*radius)-hand+steering;
    if (ik::Length(offset)>.033f) offset=ik::Unit(offset)*.033f;
    const auto goal=hand+offset;
    if (!ik::Solve(p,gen,{goal,{},1},history,result)) return false;
    const float turn=(std::max)(Distance(base.upper,result.overlay.upper),Distance(base.lower,result.overlay.lower));
    if (!(turn>1.e-5f)) return false;
    const auto blend=weight*(std::min)(1.f,(pulse ? .009f : .052f)/turn);
    if (clip && !pulse) {
        if (!ClipReach(p,fk,weight,result)) return false;
    } else {
        result.overlay.upper=ik::Slerp(base.upper,result.overlay.upper,blend);
        result.overlay.lower=ik::Slerp(base.lower,result.overlay.lower,blend);
    }
    const auto relative=ik::Forward(p,result.overlay);
    result.predicted={p[1].parentBasis.Apply(relative.elbow),p[1].parentBasis.Apply(relative.hand)};
    const auto movement=ik::Length(result.predicted.hand-hand);
    return std::isfinite(movement) && movement<=(pulse ? .006f : .036f) &&
           (!pulse || (movement>.0005f && turn*blend>.001f));
}
} // namespace skeleton::trial

