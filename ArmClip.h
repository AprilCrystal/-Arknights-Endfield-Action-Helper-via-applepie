#pragma once
#include "PoseDrive.h"
#include <charconv>
#include <string_view>

namespace skeleton::trial {
inline bool ShoulderTarget(Vector v) {
    const auto d=ik::Length(v);
    return v.Finite() && d>=.37999f && d<=.95501f &&
           v.x>=.21999f && v.x<=.92001f && v.y>=-.55001f && v.y<=.75001f &&
           v.z>=.09999f && v.z<=.75001f &&
           ik::Length(ik::Project({.9f,-.58f,.08f},ik::Unit(v)))>=.1f;
}

// AMK1 offsets move with the wrist. AMK2 specifies an anatomical target
// from the shoulder in units of current arm length. Both fade for 72 frames.
struct Clip {
    struct Key { int frame=0; Vector offset{}; float gain=0; };
    std::array<Key,12> keys{};
    unsigned count=0;
    bool body=false,large=false;

    Key At(int frame) const {
        if (count<2 || count>keys.size()) return {};
        for (size_t i=1;i<count;++i) {
            const auto& a=keys[i-1];
            const auto& b=keys[i];
            if (frame>b.frame) continue;
            const auto w=ik::Smooth(float(frame-a.frame)/float(b.frame-a.frame));
            return {frame,a.offset+(b.offset-a.offset)*w,a.gain+(b.gain-a.gain)*w};
        }
        return keys[count-1];
    }
    bool Valid() const {
        if (count<2 || count>keys.size() || keys[0].frame!=0 || keys[count-1].frame!=71) return false;
        for (size_t i=0;i<count;++i) {
            const auto& k=keys[i];
            if (k.frame<0 || k.frame>71 || (i && k.frame<=keys[i-1].frame) ||
                !k.offset.Finite() || !(k.gain>=.2f && k.gain<=1.f)) return false;
        }
        if (large && !body) return false;
        auto last=keys[0];
        for (int i=0;i<72;++i) {
            const auto k=At(i);
            const float d=ik::Length(k.offset);
            if (std::abs(k.gain-last.gain)>.1001f) return false;
            const auto step=ik::Length(k.offset-last.offset);
            if (large) {
                if (!ShoulderTarget(k.offset) || step>.05501f) return false;
            } else if (!(d>=.00299f && d<=.03001f) || step>.00601f) return false;
            last=k;
        }
        return true;
    }
};

// AMK1 keys use game units. AMK2 keys use a fraction of total arm length.
// Both use offsets in millionths and gain in thousandths.
struct Fields {
    std::string_view text;
    std::string_view Next() {
        const auto first=text.find_first_not_of(" \r\n\t");
        if (first==text.npos) { text={}; return {}; }
        text.remove_prefix(first);
        const auto token=text.substr(0,text.find_first_of(" \r\n\t"));
        text.remove_prefix(token.size());
        return token;
    }
    template<class I> bool Number(I& value) {
        const auto token=Next();
        if (token.empty()) return false;
        const auto end=token.data()+token.size();
        const auto r=std::from_chars(token.data(),end,value);
        return r.ec==std::errc{} && r.ptr==end;
    }
    bool ReadClip(Clip& out) {
        unsigned space;
        if (!Number(space) || space>1 || !Number(out.count) || out.count<2 || out.count>out.keys.size()) return false;
        out.body=space!=0;
        for (unsigned i=0;i<out.count;++i) {
            auto& k=out.keys[i];
            int x,y,z,g;
            if (!Number(k.frame) || !Number(x) || !Number(y) || !Number(z) || !Number(g)) return false;
            k.offset={float(x)*.000001f,float(y)*.000001f,float(z)*.000001f};
            k.gain=float(g)/1000.f;
        }
        return Next().empty() && out.Valid();
    }
};
} // namespace skeleton::trial

