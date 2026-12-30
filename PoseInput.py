"""MediaPipe Pose Landmarker result -> one shoulder-relative right arm sample.

The caller supplies the capture timestamp in monotonic milliseconds. No camera,
network or game access. See TrackedArm.h for the receiving side.
"""
from numbers import Real
import struct
import numpy as np

PACKET = struct.Struct("<4sQQQ9f")
INDICES = (11,12,14,16,23,24)  # left/right shoulder, right elbow/wrist, left/right hip


def unit(v):
    n = np.linalg.norm(v)
    if not np.isfinite(n) or n < .025:
        raise ValueError("degenerate link")
    return v/n


def directions(world, mirrored=False):
    """Return two unit directions in anatomical right, up, forward axes."""
    points = np.array(world, dtype=float, copy=True)
    if points.shape != (6,3) or not np.isfinite(points).all():
        raise ValueError("invalid 3D landmarks")
    if mirrored:
        points[:,0] *= -1
    left,shoulder,elbow,wrist,hip_l,hip_r = points
    right = unit(shoulder-left)
    spine = unit((shoulder+left-hip_r-hip_l)*.5)
    up = unit(spine-right*spine.dot(right))
    forward = np.cross(up,right)
    torso = np.stack((right,up,forward))
    return torso @ unit(elbow-shoulder), torso @ unit(wrist-elbow)


def _number(value):
    if not isinstance(value,Real) or isinstance(value,bool):
        raise TypeError("invalid landmark number")
    return float(value)


def encode(result, session, seq, captured_ms, *, mirrored=False):
    """Accept one tracked person. A lost or ambiguous frame explicitly fades out."""
    if min(session,seq) < 1 or captured_ms < 0:
        raise ValueError("invalid sample identity")
    def pack(*values):
        return PACKET.pack(b"AMR1",session,seq,captured_ms,*values)
    lost = pack(*([0.]*9))
    if result is None: return lost
    try:
        world, = result.pose_world_landmarks
        image, = result.pose_landmarks
        if len(world)!=33 or len(image)!=33:
            return lost
        score = 1.
        points = []
        for i in INDICES:
            joint = world[i]
            for p in (image[i],joint):
                for v in (_number(p.visibility),_number(p.presence)):
                    if not 0<=v<=1:
                        return lost
                    score = min(score,v)
            points.append((_number(joint.x),_number(joint.y),_number(joint.z)))
        x,y = _number(image[16].x),_number(image[16].y)
        if score<.6 or not (0<=x<=1 and 0<=y<=1):
            return lost
        a,b = directions(points,mirrored)
    except (AttributeError,LookupError,TypeError,ValueError,ArithmeticError):
        # Only malformed landmark data maps to tracking loss. Invalid
        # session, sequence or clock metadata remains a caller error.
        return lost
    return pack(*a,*b,1-x if mirrored else x,y,score)

