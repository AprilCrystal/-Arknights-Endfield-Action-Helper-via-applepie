#pragma once
#include "RenderProof.h"
#include "ArmClip.h"
#include "LargeReach.h"
#include "TrackedArm.h"

namespace skeleton::trial {
struct Identity {
    uint32_t uid=0,gen=0;
    int32_t animatorId=0,avatarId=0,rootId=0;
    uintptr_t animator=0,binding=0;
    Rig rig{};
    unsigned meshes=0,slots=0;
    std::array<int32_t,8> renderers{};
    bool operator==(const Identity& v) const {
        return uid==v.uid && gen==v.gen && animatorId==v.animatorId && avatarId==v.avatarId &&
               rootId==v.rootId && animator==v.animator && binding==v.binding && rig==v.rig &&
               meshes==v.meshes && slots==v.slots && renderers==v.renderers;
    }
    bool Valid() const {
        return uid && gen && animatorId && avatarId && rootId && animator && binding && meshes && slots &&
               rig.hierarchy && rig.indices[0]>=0 && rig.keys[0] && rig.keys[1] && rig.keys[2] && rig.keys[3];
    }
};

enum Mode : unsigned { Passive=0,Pulse=1,Blend=2,Steer=3 };
struct Request { unsigned mode=0; uint64_t receipt=0; Clip clip{}; bool stream=false,largeStream=false; };

inline Vector ClipTarget(const Clip& clip,const ArmPose& pose,const Basis& body,Vector offset) {
    if (!clip.body) return offset;
    if (!clip.large) return body.Apply(offset);
    const auto fk=ik::Forward(pose,ik::Original(pose));
    const auto& m=pose[1].parentBasis;
    return body.Apply(offset)*(ik::Length(m.Apply(fk.elbow))+ik::Length(m.Apply(fk.hand-fk.elbow)));
}

struct PoseStream {
    uint64_t session=0,now=0;
    ik::ArmSample latest{};
    Vector filtered{};
    bool large=false;
    bool Offer(const ik::ArmSample& s,uint64_t when) {
        if (!session || !s.Valid() || s.session!=session || s.sequence<=latest.sequence ||
            s.timeMs<latest.timeMs || s.timeMs>when || when-s.timeMs>125) return false;
        latest=s;
        return true;
    }
    bool Target(const Frame& frame,bool initial,float dt,Vector& output) {
        if (!latest.sequence || latest.confidence<.6f || latest.timeMs>now || now-latest.timeMs>125) return false;
        const auto& p=frame.original;
        const auto fk=ik::Forward(p,ik::Original(p));
        const auto a=ik::Length(p[1].parentBasis.Apply(fk.elbow));
        const auto b=ik::Length(p[1].parentBasis.Apply(fk.hand-fk.elbow));
        if (!(a>.01f && b>.01f)) return false;
        // AMR2 reuses the AMR1 sensor packet. Its target is measured from
        // the shoulder, in arm lengths. Keep all smoothing in body axes.
        const auto goal=(latest.upper*a+latest.lower*b)*((large ? 1.f : .018f)/(a+b));
        if (!goal.Finite() || (large ? !ShoulderTarget(goal) : ik::Length(goal)<.003f)) return false;
        auto next=goal;
        if (!initial) {
            const auto step=std::clamp(dt,0.f,.05f);
            const auto delta=(goal-filtered)*(1.f-std::exp(-step/.045f));
            const auto cap=large ? (std::min)(.045f,2.2f*step) : (std::min)(.002f,.09f*step);
            next=filtered+(ik::Length(delta)>cap ? ik::Unit(delta)*cap : delta);
        }
        if (large ? !ShoulderTarget(next) : ik::Length(next)<.0025f) return false;
        const auto world=frame.body.Apply(next)*(large ? a+b : 1.f);
        if (!world.Finite() || (!large && ik::Length(world)>.0181f)) return false;
        filtered=next;
        output=world;
        return true;
    }
};

// A small lateral reach with a continuous handoff to the numeric keypad.
// The offset is relative to THIS frame's wrist. Cancellation releases
// the weight and cannot restart the action on a held key.
struct Steering {
    Vector offset{};
    float gain=1;
    bool manual=false,cancelled=false;
    ik::Weight release{1,1,0,0};
    float Advance(ik::Control input,int t,float dt) {
        if (!input.axis.Finite() || !std::isfinite(dt) || !std::isfinite(input.gain)) return 0;
        dt=std::clamp(dt,0.f,.05f);
        if (input.withdraw && !cancelled) { release.Set(0,.18f); cancelled=true; }
        if (!cancelled) {
            if (ik::Length(input.axis)>0) manual=true;
            if (manual) {
                const auto dir=ik::Length(input.axis)>1 ? ik::Unit(input.axis) : input.axis;
                offset=offset+dir*(dt*.055f);
                if (ik::Length(offset)>.014f) offset=ik::Unit(offset)*.014f;
            } else {
                constexpr float keys[]{0,.010f,-.010f,.010f,0};
                const int i=std::clamp(t/18,0,3);
                offset.x=keys[i]+(keys[i+1]-keys[i])*ik::Smooth((t-i*18)/18.f);
            }
            gain=std::clamp(gain+input.gain*dt*1.25f,0.f,1.f);
        }
        return gain*release.Advance(dt);
    }
};

// A completed, successful capture issues one single-use receipt for the
// same live rig only. An F8 capture is always a new passive observation.
struct Sequence {
    Frame frame{};
    Identity previous{},current{};
    Request offer{};
    unsigned mode=0,consecutive=0,matched=0,written=0,restored=0,appliedFrames=0;
    bool covered=false,attempted=false,fullReach=false;
    int32_t first=-1,last=-1,start=-1;
    const char* stopped=nullptr;
    ik::Bend bend{};
    float weight=0;
    Steering steering{};
    Clip clip{};
    PoseStream stream{};
    Basis previousBody{};
    bool hasBody=false;
    ik::Control control{};
    float dt=0;
    int64_t lastTick=0;

    void Begin(int32_t f,Request requested,bool coverage) {
        const bool clipOK=!requested.clip.count || (mode==Steer && requested.mode==Steer && requested.clip.Valid());
        const bool streamOK=requested.stream ?
            (mode==Steer && requested.mode==Steer && !requested.clip.count &&
             ((clip.count && clip.body) || stream.session) &&
             (!requested.largeStream || (fullReach && !steering.cancelled))) : !requested.largeStream;
        const bool accepted=clipOK && streamOK && requested.mode && offer.receipt && offer.receipt==requested.receipt &&
                            offer.mode==requested.mode && previous.Valid();
        const auto identity=previous;
        *this={};
        start=f;
        covered=coverage;
        if (accepted) {
            mode=requested.mode; previous=identity; clip=requested.clip;
            if (requested.stream) {
                stream.session=requested.receipt;
                stream.large=requested.largeStream;
            }
        }
        if (requested.mode && !accepted) stopped="stale-receipt";
        if (!coverage) stopped="observer-coverage";
    }
    void Stop(const char* why) {
        if (!stopped) stopped=why;
        offer={};
    }
    void Next(int32_t f,uint32_t gen) {
        if (frame.number==f) return;
        if (frame.number>=0 && (!frame.finished || f!=frame.number+1)) {
            consecutive=0;
            if (attempted) Stop("interrupted");
        }
        frame.Reset(f,gen);
        weight=0;
    }
    bool AcceptBody() {
        if ((!clip.count || !clip.body) && !stream.session) return true;
        const auto& b=frame.body;
        if (!frame.calibrated || (hasBody && (b.x.Dot(previousBody.x)<.8f ||
            b.y.Dot(previousBody.y)<.8f || b.z.Dot(previousBody.z)<.8f))) {
            Stop("body-axes");
            return false;
        }
        previousBody=b; hasBody=true;
        return true;
    }
    float Desired(int32_t f) const {
        if (stopped || !mode || !covered || consecutive<12 || f-start<16 || f-start>=105) return 0;
        if (mode==Pulse) return attempted ? 0.f : 1.f;
        if ((mode!=Blend && mode!=Steer) || (first<0 && f-start>29)) return 0;
        const int t=first<0 ? 1 : f-first+1;
        return ik::Smooth(t/18.f)*ik::Smooth((73-t)/22.f);
    }
    bool Plan(const Identity& id,int32_t f,ik::Result& output) {
        if (!stopped && !frame.failure && frame.dispatch && !AcceptBody()) return false;
        weight=Desired(f);
        if (mode==Steer && weight>0) {
            const int t=first<0 ? 0 : f-first;
            if (clip.count || stream.session) {
                bool cancel=control.withdraw;
                if (stream.session && !steering.cancelled && !cancel &&
                    !stream.Target(frame,first<0,dt,steering.offset)) cancel=true;
                if (cancel && !steering.cancelled) {
                    if (first<0) { Stop("no-input"); return false; }
                    steering.cancelled=true;
                    steering.release.Set(0,.18f);
                }
                if (clip.count && !steering.cancelled) {
                    const auto key=clip.At(t);
                    steering.offset=ClipTarget(clip,frame.original,frame.body,key.offset);
                    steering.gain=key.gain;
                }
                if (stream.large && steering.cancelled) {
                    // Rebuild the final valid target on this frame's torso during fade-out.
                    const auto& p=frame.original;
                    const auto fk=ik::Forward(p,ik::Original(p));
                    const auto& m=p[1].parentBasis;
                    steering.offset=frame.body.Apply(stream.filtered)*
                        (ik::Length(m.Apply(fk.elbow))+ik::Length(m.Apply(fk.hand-fk.elbow)));
                }
                weight*=steering.gain*steering.release.Advance(std::clamp(dt,0.f,.05f));
            } else weight*=steering.Advance(control,t,dt);
            // With a variable dt the last tick of a release can produce
            // two indistinguishable rotations. Make it an explicit no-op.
            if (weight<=.0001f) {
                weight=0;
                if (steering.cancelled) steering.release.Set(0,0);
            }
        }
        if (!weight || frame.number!=f || frame.failure || !frame.dispatch) return false;
        if (!(previous==id && current==id)) { Stop("rig-changed"); return false; }
        if (!((clip.large || stream.large) ? LargeReach(frame.original,frame.gen,weight,steering.offset,frame.body,output) :
              Reach(frame.original,frame.gen,weight,mode==Pulse,bend,output,steering.offset,clip.count || stream.session))) {
            Stop("ik-limit"); return false;
        }
        if (first<0) first=f;
        last=f;
        attempted=true;
        return true;
    }
    void EndFrame(const Identity& id,bool clean) {
        if (!frame.finished || !id.Valid() || frame.failure || !clean || frame.applied!=frame.needed ||
            frame.restored!=frame.needed || (mode && !(previous==id))) {
            consecutive=0;
            if (attempted || (mode && id.Valid() && !(previous==id)))
                Stop(frame.failure ? frame.failure : "unverified-frame");
            return;
        }
        if (consecutive && !(current==id)) consecutive=0;
        current=id;
        ++consecutive; ++matched;
        if (frame.needed) {
            ++appliedFrames;
            if ((clip.large || stream.large) && weight==1.f) fullReach=true;
        }
    }
    void Close(bool complete,uint64_t serial) {
        offer={};
        if (stopped || !complete || !covered || !current.Valid() || !serial ||
            !frame.finished || frame.number!=start+119 || consecutive<12 || matched<96) return;
        if (mode && (written!=restored || !written || last<0 || frame.number-last<8 ||
            appliedFrames!=written || (mode!=Steer && appliedFrames!=(mode==Pulse ? 1u : 72u)))) return;
        previous=current;
        offer={mode==Passive ? Pulse : mode==Pulse ? Blend : Steer,serial};
    }
};

inline Request ParseRequest(std::string_view data) {
    Fields fields{data};
    Request r;
    if (!fields.Number(r.mode) || !fields.Number(r.receipt) || r.mode<Pulse || r.mode>Steer || !r.receipt) return {};
    const auto tag=fields.Next();
    if ((tag=="AMR1" || tag=="AMR2") && r.mode==Steer && fields.Next().empty()) {
        r.stream=true;
        r.largeStream=tag=="AMR2";
        return r;
    }
    r.clip.large=tag=="AMK2";
    if (!tag.empty() && (r.mode!=Steer || (!r.clip.large && tag!="AMK1") || !fields.ReadClip(r.clip))) return {};
    return r;
}
// Independent of F8.request. Stale requests cannot carry across launches.
inline Request ReadRequest(const wchar_t* filename) {
    const auto h=CreateFileW(filename,GENERIC_READ,FILE_SHARE_READ,nullptr,OPEN_EXISTING,
                             FILE_ATTRIBUTE_NORMAL|FILE_FLAG_OPEN_REPARSE_POINT,nullptr);
    if (h==INVALID_HANDLE_VALUE) return {};
    char buf[1024]{};
    DWORD size=0;
    const bool read=ReadFile(h,buf,sizeof(buf)-1,&size,nullptr)!=0;
    CloseHandle(h);
    if (!read || size>=sizeof(buf)-1 || !size || std::memchr(buf,0,size)) return {};
    return ParseRequest({buf,size});
}
} // namespace skeleton::trial

