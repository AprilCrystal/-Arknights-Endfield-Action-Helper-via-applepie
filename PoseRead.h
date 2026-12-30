#pragma once

#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <vector>

namespace skeleton {
struct Vector {
    float x = 0, y = 0, z = 0;
    Vector operator+(Vector b) const { return {x + b.x, y + b.y, z + b.z}; }
    Vector operator-(Vector b) const { return {x - b.x, y - b.y, z - b.z}; }
    Vector operator*(float s) const { return {x * s, y * s, z * s}; }
    Vector Scale(Vector b) const { return {x * b.x, y * b.y, z * b.z}; }
    float Dot(Vector b) const { return x * b.x + y * b.y + z * b.z; }
    Vector Cross(Vector b) const { return {y * b.z - z * b.y, z * b.x - x * b.z, x * b.y - y * b.x}; }
    bool Finite() const { return std::isfinite(x) && std::isfinite(y) && std::isfinite(z); }
};

struct Rotation {
    float x = 0, y = 0, z = 0, w = 1;
    Vector Rotate(Vector v) const {
        const Vector axis{x, y, z};
        const auto twice = axis.Cross(v) * 2.f;
        return v + twice * w + axis.Cross(twice);
    }
    Rotation operator*(Rotation b) const {
        const Vector a{x, y, z}, c{b.x, b.y, b.z};
        const auto v = a * b.w + c * w + a.Cross(c);
        return {v.x, v.y, v.z, w * b.w - a.Dot(c)};
    }
    float Dot(Rotation b) const { return x*b.x + y*b.y + z*b.z + w*b.w; }
    bool Valid() const { return std::abs(Dot(*this) - 1.f) < 0.005f; }
    Rotation Inverse() const { return {-x,-y,-z,w}; }
};

struct Basis {
    Vector x{1,0,0}, y{0,1,0}, z{0,0,1};
    Vector Apply(Vector d) const { return x * d.x + y * d.y + z * d.z; }
    bool ToLocal(Vector d, Vector& result) const {
        const float determinant = x.Dot(y.Cross(z));
        if (std::abs(determinant) < 1.e-9f || !std::isfinite(determinant)) return false;
        result = Vector{d.Dot(y.Cross(z)), d.Dot(z.Cross(x)), d.Dot(x.Cross(y))} * (1.f/determinant);
        return result.Finite();
    }
    void Prepend(Rotation q, Vector scale) {
        x=q.Rotate(scale.Scale(x));
        y=q.Rotate(scale.Scale(y));
        z=q.Rotate(scale.Scale(z));
    }
};

struct Pose {
    Vector local, world;
    Rotation rotation, worldRotation, parentRotation;
    Vector scale{1,1,1};
    Basis parentBasis;
    int32_t index = -1, parent = -1;
};
using ArmPose = std::array<Pose, 4>;
using ArmSlots = std::array<int32_t, 4>;
inline constexpr ArmSlots emptyArmSlots{-1, -1, -1, -1};
using Matrix = std::array<float, 16>;

// The offsets below are specific to UnityPlayer 6AEC554E / 022BB000.
// Only call on the game thread, on live objects borrowed in THIS callback.
// The ordinary Transform getters can complete hierarchy work. Never call
// them, even to validate these samples. Compare against skin input instead.
namespace native {
template<class T> inline T Load(const void* data, size_t offset) {
    T value;
    std::memcpy(&value, static_cast<const unsigned char*>(data) + offset, sizeof(value));
    return value;
}

inline const void* Object(const void* managed, int32_t id) {
    if (!managed || !id) return nullptr;
    const auto ptr = Load<const void*>(managed, 0x10);
    return ptr && Load<int32_t>(ptr, 8) == id ? ptr : nullptr;
}

inline const void* Follow(const void* root, const std::vector<int32_t>& path, int32_t expected) {
    if (!root || !expected) return nullptr;
    for (int32_t i : path) {
        const auto children = Load<const void* const*>(root, 0x70);
        if (!children || i < 0 || i >= Load<int32_t>(root, 0x80)) return nullptr;
        root = children[i];
        if (!root) return nullptr;
    }
    return Load<int32_t>(root, 8) == expected ? root : nullptr;
}

struct alignas(16) LocalTRS {
    Vector position;
    float pad0;
    Rotation rotation;
    Vector scale;
    float pad1;
};
static_assert(sizeof(LocalTRS) == 48);

// A nonzero dependency blocks access regardless of SMC master state. A zero
// here is a property of THIS Transform hierarchy, not a JobHandle completion.
inline bool Clear(const void* hierarchy) {
    return hierarchy && *static_cast<const volatile uint64_t*>(hierarchy) == 0;
}

struct Hierarchy {
    const void* data = nullptr;
    const LocalTRS* locals = nullptr;
    const int32_t* parents = nullptr;
    int32_t capacity = 0;

    const char* Open(const void* root) {
        if (!root) return "root-id";
        data = Load<const void*>(root, 0x38);
        if (!data) return "no-hierarchy";
        if (!Clear(data)) return "hierarchy-busy";
        capacity = Load<int32_t>(data, 0x10);
        locals = Load<const LocalTRS*>(data, 0x18);
        parents = Load<const int32_t*>(data, 0x20);
        if (capacity <= 0 || capacity > 65536 || !locals || !parents) return "hierarchy-layout";
        return nullptr;
    }

    bool Same(const void* transform) const {
        return transform && Load<const void*>(transform, 0x38) == data && Clear(data) &&
               Load<const LocalTRS*>(data, 0x18) == locals && Load<const int32_t*>(data, 0x20) == parents &&
               Load<int32_t>(data, 0x10) == capacity;
    }

    const char* Read(const void* transform, Pose& out) const {
        if (!Same(transform)) return "hierarchy-changed";
        int32_t index = Load<int32_t>(transform, 0x40);
        if (index < 0 || index >= capacity) return "bone-index";
        const auto& local = locals[index];
        out.index = index;
        out.parent = parents[index];
        out.local = out.world = local.position;
        out.rotation = local.rotation;
        out.scale = local.scale;
        out.parentRotation = {};
        out.parentBasis = {};
        if (!local.rotation.Valid() || !local.scale.Finite()) return "invalid-local";
        for (int depth = 0; (index = parents[index]) != -1; ++depth) {
            if (index < 0 || index >= capacity || depth >= 96) return "bad-parent";
            const auto& p = locals[index];
            if (!p.rotation.Valid()) return "invalid-parent";
            out.world = p.position + p.rotation.Rotate(p.scale.Scale(out.world));
            out.parentRotation = p.rotation * out.parentRotation;
            out.parentBasis.Prepend(p.rotation, p.scale);
        }
        out.worldRotation = out.parentRotation * out.rotation;
        if (!out.world.Finite() || !out.worldRotation.Valid()) return "invalid-world";
        return Same(transform) ? nullptr : "hierarchy-changed";
    }
};
} // namespace native
} // namespace skeleton
