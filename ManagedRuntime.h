#pragma once

#include <windows.h>
#include <cstdint>
#include <cstring>
#include <cwchar>

namespace endfield {
// A managed call can return null normally. Keep that distinct from an exception.
struct Result {
    void* value = nullptr;
    bool ok = false;
};

class ManagedRuntime {
protected:
    void* (*domainGet_)() = nullptr;
    const void** (*assemblies_)(const void*, size_t*) = nullptr;
    const void* (*image_)(const void*) = nullptr;
    const char* (*imageName_)(const void*) = nullptr;
    void* (*classFromName_)(const void*, const char*, const char*) = nullptr;
    void* (*objectClass_)(void*) = nullptr;
    const void* (*methods_)(void*, void**) = nullptr;
    uint32_t (*methodToken_)(const void*) = nullptr;
    void* (*fieldFromName_)(void*, const char*) = nullptr;
    uint32_t (*fieldFlags_)(void*) = nullptr;
    void* (*fieldValue_)(void*, void*) = nullptr;
    void* (*invoke_)(const void*, void*, void**, void**) = nullptr;
    void* (*unbox_)(void*) = nullptr;
    void* (*newString_)(const char*) = nullptr;
    void* (*currentThread_)() = nullptr;
    int32_t (*stringLength_)(void*) = nullptr;
    const wchar_t* (*stringChars_)(void*) = nullptr;

    struct MethodEntry { void* klass; uint32_t token; const void* method; };
    mutable MethodEntry methodCache_[64]{};
    mutable size_t methodCount_ = 0;

    const void* Method(void* klass, uint32_t token) const {
        if (!klass) return nullptr;
        for (size_t i = 0; i < methodCount_; ++i) {
            const auto& entry = methodCache_[i];
            if (entry.klass == klass && entry.token == token) return entry.method;
        }
        void* iterator = nullptr;
        while (const void* method = methods_(klass, &iterator)) {
            if (methodToken_(method) != token) continue;
            if (methodCount_ < sizeof(methodCache_) / sizeof(*methodCache_)) {
                methodCache_[methodCount_++] = {klass, token, method};
            }
            return method;
        }
        return nullptr;
    }

    Result Call(void* klass, uint32_t token, void* object, void** arguments = nullptr) const {
        const auto method = Method(klass, token);
        if (!method) return {};
        void* exception = nullptr;
        auto value = invoke_(method, object, arguments, &exception);
        return exception ? Result{} : Result{value, true};
    }

    template<class Scalar> bool Read(Result result, Scalar& value) const {
        if (!result.ok || !result.value) return false;
        const auto data = unbox_(result.value);
        if (!data) return false;
        std::memcpy(&value, data, sizeof(value));
        return true;
    }

    void* Field(void* klass, void* object, const char* name) const {
        if (!klass) return nullptr;
        const auto field = fieldFromName_(klass, name);
        if (!field) return nullptr;
        const bool isStatic = (fieldFlags_(field) & 0x10) != 0;
        if (!isStatic && !object) return nullptr;
        return fieldValue_(field, isStatic ? nullptr : object);
    }

    template<size_t N> bool Equals(void* managedString, const wchar_t (&expected)[N]) const {
        if (!managedString || stringLength_(managedString) != N - 1) return false;
        const auto value = stringChars_(managedString);
        return value && std::wmemcmp(value, expected, N - 1) == 0;
    }

    void* FindClass(const char* assembly, const char* nameSpace, const char* name) const {
        if (!currentThread_ || !currentThread_()) return nullptr;
        const auto domain = domainGet_();
        size_t count = 0;
        const auto assemblies = domain ? assemblies_(domain, &count) : nullptr;
        if (!assemblies || count > 1024) return nullptr;
        for (size_t i = 0; i < count; ++i) {
            const auto image = image_(assemblies[i]);
            const auto imageName = image ? imageName_(image) : nullptr;
            if (imageName && std::strcmp(imageName, assembly) == 0)
                return classFromName_(image, nameSpace, name);
        }
        return nullptr;
    }

public:
    bool Bind(HMODULE assembly) {
#define ACTIONMOD_BIND(member, name) member = reinterpret_cast<decltype(member)>(GetProcAddress(assembly, name)); if (!member) return false
        ACTIONMOD_BIND(domainGet_, "il2cpp_domain_get");
        ACTIONMOD_BIND(assemblies_, "il2cpp_domain_get_assemblies");
        ACTIONMOD_BIND(image_, "il2cpp_assembly_get_image");
        ACTIONMOD_BIND(imageName_, "il2cpp_image_get_name");
        ACTIONMOD_BIND(classFromName_, "il2cpp_class_from_name");
        ACTIONMOD_BIND(objectClass_, "il2cpp_object_get_class");
        ACTIONMOD_BIND(methods_, "il2cpp_class_get_methods");
        ACTIONMOD_BIND(methodToken_, "il2cpp_method_get_token");
        ACTIONMOD_BIND(fieldFromName_, "il2cpp_class_get_field_from_name");
        ACTIONMOD_BIND(fieldFlags_, "il2cpp_field_get_flags");
        ACTIONMOD_BIND(fieldValue_, "il2cpp_field_get_value_object");
        ACTIONMOD_BIND(invoke_, "il2cpp_runtime_invoke");
        ACTIONMOD_BIND(unbox_, "il2cpp_object_unbox");
        ACTIONMOD_BIND(newString_, "il2cpp_string_new");
        ACTIONMOD_BIND(currentThread_, "il2cpp_thread_current");
        ACTIONMOD_BIND(stringLength_, "il2cpp_string_length");
        ACTIONMOD_BIND(stringChars_, "il2cpp_string_chars");
#undef ACTIONMOD_BIND
        return true;
    }

};
} // namespace endfield
