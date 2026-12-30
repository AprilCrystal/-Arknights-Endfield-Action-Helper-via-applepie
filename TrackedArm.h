#pragma once
#include "PoseDrive.h"

namespace skeleton::ik {
// AMR1 is a 64-byte little-endian sample. See PoseInput.py. No pointers
// or game identities cross the boundary. Timestamps use a common host clock.
struct ArmSample {
    uint64_t session=0,sequence=0,timeMs=0;
    Vector upper{},lower{};
    float x=0,y=0,confidence=0;
    bool Read(const void* bytes,size_t n) {
        if (!bytes || n!=64 || std::memcmp(bytes,"AMR1",4)) return false;
        static_assert(sizeof(Vector)==12 && sizeof(float)==4);
        const auto p=static_cast<const unsigned char*>(bytes);
        std::memcpy(&session,p+4,8); std::memcpy(&sequence,p+12,8); std::memcpy(&timeMs,p+20,8);
        std::memcpy(&upper,p+28,12); std::memcpy(&lower,p+40,12);
        std::memcpy(&x,p+52,4); std::memcpy(&y,p+56,4); std::memcpy(&confidence,p+60,4);
        return Valid();
    }
    bool Valid() const {
        return session && sequence && x>=0 && x<=1 && y>=0 && y<=1 && confidence>=0 && confidence<=1 &&
            upper.Finite() && lower.Finite() && (confidence<.6f ||
                (std::abs(upper.Dot(upper)-1.f)<.002f && std::abs(lower.Dot(lower)-1.f)<.002f));
    }
};

// Body axes in world space. The forward reference disambiguates rig conventions.
inline bool BodyAxes(Vector right,Vector up,Vector forward,Basis& body) {
    if (!right.Finite() || !up.Finite() || !forward.Finite() ||
        Length(right)<.001f || Length(up)<.001f || Length(forward)<.001f) return false;
    const auto x=Unit(right),z=x.Cross(Unit(up));
    if (Length(z)<.1f) return false;
    const auto d=Unit(z).Dot(Unit(forward));
    if (std::abs(d)<.3f) return false;
    body={x,Unit(z).Cross(x),Unit(z)*(d<0 ? -1.f : 1.f)};
    return true;
}

// Fit each link independently to this frame's bone lengths. World directions
// pass through the inverse basis before normalization to handle parent scale.
inline bool Retarget(const ArmPose& pose,const Basis& body,Vector upper,Vector lower,Request& target) {
    const auto& parent=pose[1].parentBasis;
    Vector u,v;
    if (std::abs(std::abs(body.x.Dot(body.y.Cross(body.z)))-1.f)>.001f ||
        !parent.ToLocal(body.Apply(upper),u) || !parent.ToLocal(body.Apply(lower),v) ||
        Length(u)<1.e-5f || Length(v)<1.e-5f) return false;
    const auto base=Forward(pose,Original(pose));
    const auto elbow=Unit(u)*Length(base.elbow);
    const auto hand=elbow+Unit(v)*Length(base.hand-base.elbow);
    target={parent.Apply(hand),parent.Apply(elbow),1};
    return target.reach.Finite() && target.pole.Finite();
}

// Caller explicitly opens a new stream at character binding. Map and solve
// on render frames, even when camera updates arrive at a lower frame rate.
class TrackedArm {
    static constexpr uint64_t timeoutMs=125;
    Drive drive_{};
    ArmSample latest_{};
    uint64_t session_=0,rig_=0,opened_=0,last_=0;
    int64_t frame_=-1;
    Vector upper_{},lower_{};
    bool locked_=false;
    static Vector Damp(Vector from,Vector to,float dt) {
        return Slerp({},Align(from,to),1.f-std::exp(-dt/.04f)).Rotate(from);
    }
public:
    void Open(uint64_t rig,uint64_t session,uint64_t now) {
        *this={};
        rig_=rig; session_=session; last_=opened_=now;
    }
    float WeightNow() const { return drive_.WeightNow(); }
    bool Offer(const ArmSample& sample,uint64_t now) {
        if (!rig_ || !sample.Valid() || sample.session!=session_ || sample.sequence<=latest_.sequence ||
            sample.timeMs<opened_ || sample.timeMs<latest_.timeMs || sample.timeMs>now ||
            now-sample.timeMs>timeoutMs) return false;
        latest_=sample;
        return true;
    }
    bool Step(const ArmPose& pose,const Basis& body,uint64_t rig,int64_t frame,uint64_t now,Result& result,
              float gain=1.f,bool withdraw=false) {
        if (rig!=rig_ || !rig) { *this={}; return false; }
        if (frame<=frame_ || now<last_ || !std::isfinite(gain)) return false;
        const float dt=static_cast<float>(now-last_)*.001f;
        last_=now; frame_=frame;
        if (withdraw) session_=0;
        const bool fresh=session_ && latest_.confidence>=.6f && now>=latest_.timeMs && now-latest_.timeMs<=timeoutMs;
        if (fresh) {
            upper_=locked_ ? Damp(upper_,latest_.upper,dt) : latest_.upper;
            lower_=locked_ ? Damp(lower_,latest_.lower,dt) : latest_.lower;
            locked_=true;
        }
        if (!locked_) return false;
        Request target;
        if (!Retarget(pose,body,upper_,lower_,target)) {
            drive_.Clear(); locked_=false;
            return false;
        }
        target.weight=fresh ? std::clamp(gain,0.f,1.f) : 0.f;
        if (!drive_.Track(rig,target,fresh ? .18f : .24f) || !drive_.Step(pose,rig,frame,dt,{},result))
            return false;
        if (!drive_.Active()) locked_=false;
        return true;
    }
};
} // namespace skeleton::ik

