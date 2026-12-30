#pragma once
#include "TrackedArm.h"
#include <windows.h>
#include <cwchar>

namespace skeleton {
// Named page shared by this opt-in capture and its local pose publisher.
// The game only reads the most recent sample, never waits or retries.
struct PoseChannel {
    const unsigned char* slot=nullptr;
    bool Open(uint32_t pid,uint64_t serial) {
        Close();
        if (!pid || !serial) return false;
        wchar_t name[96]{};
        std::swprintf(name,96,L"Local\\ActionModArm-%u-%llu",pid,serial);
        const auto file=OpenFileMappingW(FILE_MAP_READ,FALSE,name);
        if (!file) return false;
        slot=static_cast<const unsigned char*>(MapViewOfFile(file,FILE_MAP_READ,0,0,72));
        CloseHandle(file);
        return slot!=nullptr;
    }
    void Close() {
        if (slot) UnmapViewOfFile(slot);
        slot=nullptr;
    }
    bool Read(ik::ArmSample& sample) const {
        if (!slot) return false;
        const auto tag=reinterpret_cast<const volatile uint64_t*>(slot);
        const uint64_t before=*tag;
        if (!before || (before&1)) return false;
        unsigned char data[64];
        MemoryBarrier();
        std::memcpy(data,slot+8,sizeof(data));
        MemoryBarrier();
        return *tag==before && sample.Read(data,sizeof(data)) && sample.sequence==(before>>1);
    }
};
} // namespace skeleton
