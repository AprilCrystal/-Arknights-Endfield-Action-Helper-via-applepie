#pragma once
#include <windows.h>
#include <atomic>
#include <cstdio>
#include <new>
#include <string>

namespace skeleton {
inline int64_t Tick() {
    LARGE_INTEGER qpc{};
    QueryPerformanceCounter(&qpc);
    return qpc.QuadPart;
}

// No filesystem or debugger round trips between pose samples. A detached
// writer owns only copied text. Restore keeps the module alive until it exits.
class CaptureLog {
    struct Batch {
        std::string text;
        wchar_t name[120]{};
    };
    inline static std::atomic<unsigned> saving_{0};
    static constexpr size_t byteLimit = 12 * 1024 * 1024;
    Batch* batch_ = nullptr;
    uint32_t lost_ = 0;

    static DWORD WINAPI Save(void* arg) {
        auto* batch = static_cast<Batch*>(arg);
        std::wstring folder = ACTIONMOD_CAPTURE_DIR;
        CreateDirectoryW(folder.c_str(), nullptr);
        const auto path = folder + L"\\" + batch->name;
        const HANDLE file = CreateFileW(path.c_str(), GENERIC_WRITE, FILE_SHARE_READ, nullptr, CREATE_NEW,
                                        FILE_ATTRIBUTE_NORMAL, nullptr);
        DWORD written = 0;
        const bool ok = file != INVALID_HANDLE_VALUE &&
            WriteFile(file, batch->text.data(), static_cast<DWORD>(batch->text.size()), &written, nullptr) &&
            written == batch->text.size();
        if (file != INVALID_HANDLE_VALUE) CloseHandle(file);
        if (!ok) {
            OutputDebugStringA("[ActionMod Skeleton] file unavailable, replaying trace to debugger\n");
            for (size_t i = 0; i < batch->text.size();) {
                const auto j = batch->text.find('\n', i);
                if (j == std::string::npos) break;
                OutputDebugStringA(batch->text.substr(i, j - i + 1).c_str());
                i = j + 1;
            }
        } else {
            OutputDebugStringW((L"[ActionMod Skeleton] saved " + path + L"\n").c_str());
        }
        delete batch;
        --saving_;
        return 0;
    }

public:
    static bool Busy() { return saving_.load() != 0; }
    bool Lost() const { return lost_!=0; }

    void Start(uint64_t capture) {
        batch_ = new Batch;
        batch_->text.reserve(6 * 1024 * 1024);
        lost_ = 0;
        SYSTEMTIME time{};
        GetLocalTime(&time);
        swprintf_s(batch_->name, L"F8-%04u%02u%02u-%02u%02u%02u-%lu-%llu.log", time.wYear, time.wMonth,
                   time.wDay, time.wHour, time.wMinute, time.wSecond, GetCurrentProcessId(), capture);
    }

    template<class... T> void Log(const char* format, T... values) {
        char line[1024] = "[ActionMod Skeleton] ";
        constexpr size_t n = sizeof("[ActionMod Skeleton] ") - 1;
        const int len = std::snprintf(line + n, sizeof(line) - n, format, values...);
        if (!batch_) { OutputDebugStringA(line); return; }
        if (len <= 0 || static_cast<size_t>(len) >= sizeof(line) - n || batch_->text.size() >= byteLimit) {
            ++lost_;
            return;
        }
        batch_->text.append(line, n + static_cast<size_t>(len));
    }

    void Finish(uint64_t capture, int32_t frame, const char* reason) {
        if (!batch_) return;
        char tail[260];
        std::snprintf(tail, sizeof(tail),
                      "[ActionMod Skeleton] capture-status|%llu|%s|%u\n[ActionMod Skeleton] end|%llu|%d\n",
                      capture, reason, lost_, capture, frame);
        batch_->text.append(tail);
        OutputDebugStringA(tail);
        ++saving_;
        auto* batch = batch_;
        batch_ = nullptr;
        const HANDLE thread = CreateThread(nullptr, 0, Save, batch, 0, nullptr);
        if (thread) CloseHandle(thread);
        else {
            --saving_;
            delete batch;
            OutputDebugStringA("[ActionMod Skeleton] trace writer launch failed\n");
        }
    }
};
} // namespace skeleton
