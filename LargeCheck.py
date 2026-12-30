"""Independent double-precision AMK2 reconstruction from each original pose."""
import math

import numpy as np
from numpy.linalg import norm
import TraceReport as tr


def require(ok,why):
    if not ok: raise ValueError(why)


def unit(v):
    n=norm(v)
    require(n>1.e-9 and np.isfinite(n),"degenerate direction")
    return v/n


def turn(a,b):
    distance=norm(a-b)/math.sqrt(8.)
    require(np.isfinite(distance),"nonfinite joint")
    return math.degrees(2*math.asin(min(1.,distance)))


def swing(source,target,weight):
    """Use axis-angle and Rodrigues, independent of the C++ quaternion products."""
    a,b=unit(source),unit(target)
    cross=np.cross(a,b)
    sine=norm(cross)
    theta=math.atan2(sine,a@b)
    require(math.degrees(theta)<=170.001,"full joint exceeds 170 degrees")
    if sine<1.e-6: return np.eye(3),np.eye(3)
    x,y,z=cross/sine
    k=np.array([[0,-z,y],[z,0,-x],[-y,x,0]])
    def rotation(t):
        return np.eye(3)+math.sin(t)*k+(1-math.cos(t))*(k@k)
    t=weight*theta
    # The runtime normalizes a linear quaternion mix close to identity.
    half=theta/2
    if math.cos(half)>=.9995:
        t=2*math.atan2(weight*math.sin(half),1-weight+weight*math.cos(half))
    return rotation(theta),rotation(t)


def parts(p):
    upper,lower,hand=(p.pose[k] for k in tr.ARM[1:])
    parent=np.array(p.parent_basis,dtype=float).reshape(3,3,order="F")
    scale=np.array(upper[3],dtype=float)
    require(abs(np.linalg.det(parent))>=1.e-9 and scale[0]>0 and
            max(abs(scale-scale[0]))<=scale[0]*1.e-4,"invalid arm scale or parent basis")
    rotations=tr.rotmatrix(upper[1]),tr.rotmatrix(lower[1])
    first=scale*lower[0]
    second=np.multiply(lower[3],hand[0])
    def links(u,l):
        return u@first,u@(scale*(l@second))
    return parent,rotations,links,second


def solve(base,goal,body,weight):
    """Solve intersecting spheres in the upper-arm parent space, then blend locally."""
    parent,(u,l),links,second=parts(base)
    elbow,forearm=links(u,l)
    a,b=norm(elbow),norm(forearm)
    length=norm(parent@elbow)+norm(parent@forearm)
    initial=parent@(elbow+forearm)
    require(norm(initial-np.subtract(base.pose[tr.ARM[3]][2],base.pose[tr.ARM[1]][2]))<=.0006,
            "baseline world wrist")
    require(.001<min(a,b) and max(a,b)<10 and length>.02 and
            .3799*length<=norm(goal)<=.9551*length,"arm length or target radius")
    require(abs(abs(np.linalg.det(body))-1)<.001,"invalid body basis")
    pole=body@np.array([.9,-.58,.08])
    require(norm(np.cross(pole,unit(goal)))>=.1,"singular elbow plane")
    target=np.linalg.solve(parent,goal)
    pole=np.linalg.solve(parent,pole)
    d=norm(target)
    require(abs(a-b)<d<a+b,"clamped two-bone target")
    axis=unit(target)
    bend=unit(pole-axis*(pole@axis))
    along=(a*a-b*b+d*d)/(2*d)
    height=math.sqrt((a+b+d)*(a+b-d)*(a+d-b)*(b+d-a))/(2*d)
    joint=axis*along+bend*height
    upper,upper_mix=swing(elbow,joint,weight)
    # The lower joint is solved in the *fully* aimed upper-arm frame.
    lower,lower_mix=swing(l@second,(upper@u).T@(target-joint),weight)
    full_e,full_l=links(upper@u,lower@l)
    require(-.766046<=unit(full_e)@unit(full_l)<=.939694,"full elbow flexion")
    residual=norm(parent@(full_e+full_l)-goal)
    require(residual<=tr.LOCAL_EPS and norm(parent@(full_e-joint))<=tr.LOCAL_EPS,
            "full geometric target mismatch")
    rotations=(upper_mix@u,lower_mix@l)
    e,v=links(*rotations)
    return initial,length,rotations,parent@e,parent@(e+v),float(residual)


def verify(c,ops,commands,axes):
    frames={row["frame"] for row in ops}
    require(frames and len(frames)==len(ops) and frames==set(c.ik_apply)==set(commands)
            and frames<=set(axes),"AMK2 frame coverage")
    cosines,elbows,wrists,angles,motions,full,at_goal,world=[],[],[],[],[],[],[],[]
    for row in ops:
        f=row["frame"]
        base=tr.only(c.frames[f],tr.B)
        applied=tr.only(c.frames[f],"IK.Applied")
        log=c.ik_apply[f]
        goal,weight=commands[f]
        goal=np.asarray(goal,dtype=float)
        require(base and applied and base.valid and applied.valid and base.gen==applied.gen==log[0]
                and base.gen>0 and len(base.parent_basis)==len(applied.parent_basis)==9,f"AMK2 observations {f}")
        require(0<weight<=1 and abs(log[6]-weight)<2.e-6 and abs(row["ik_weight"]-weight)<2.e-6,
                f"AMK2 envelope {f}")
        try:
            start,length,expected,e,h,err=solve(base,goal,np.asarray(axes[f],dtype=float),weight)
            parent,actual,links,_=parts(applied)
        except ValueError as exc:
            raise ValueError(f"AMK2 frame {f} {exc}") from exc
        full.append(err)
        for i,(want,got) in enumerate(zip(expected,actual)):
            original=tr.rotmatrix(base.pose[tr.ARM[i+1]][1])
            require(turn(original,got)<=170*weight+.001,f"AMK2 weighted joint limit {f}")
            error=max(turn(want,got),turn(want,tr.rotmatrix(log[7+i])))
            require(error<=.001,f"AMK2 local rotation {f}")
            angles.append(error)
        ae,al=links(*actual)
        elbow,hand=parent@ae,parent@(ae+al)
        elbows.append(float(norm(elbow-e)))
        wrists.append(float(np.maximum(norm(hand-h),norm(log[9]-h))))
        require(max(wrists[-1],elbows[-1])<=tr.LOCAL_EPS,f"AMK2 weighted FK {f}")
        # The engine also records rounded absolute coordinates. Use these
        # as a separate check, never to infer near-zero wrist motion.
        origin=np.asarray(applied.pose[tr.ARM[1]][2])
        for role,predicted in zip(tr.ARM[2:],(e,h)):
            world.append(float(norm(applied.pose[role][2]-origin-predicted)))
            require(world[-1]<=.0006,f"AMK2 applied world position {f}")
        wanted,observed=h-start,hand-start
        motions.append(float(norm(observed)))
        require(motions[-1]<=1.95*length and motions[-1]<1.2,f"AMK2 wrist amplitude {f}")
        if weight==1.:
            at_goal.append(float(norm(hand-goal)))
            require(at_goal[-1]<=tr.LOCAL_EPS,f"AMK2 full wrist {f}")
        # The hand follows two rotating links. Its partial-weight displacement
        # can point far away from the straight line to the unblended target.
        if norm(wanted)>.0005:
            cosine=float(np.clip(unit(wanted)@unit(observed),-1.,1.))
            require(cosine>.999,f"AMK2 wrist direction {f}")
            cosines.append(cosine)
    return dict(tracking_frames=len(cosines),min_cosine=min(cosines,default=None),
                max_weighted_error=max(wrists),max_elbow_error=max(elbows),
                max_joint_error_deg=max(angles),max_world_error=max(world),
                max_wrist_motion=max(motions),clamped_frames=0,
                full_weight_frames=len(at_goal),max_full_target_error=max(full),
                max_measured_target_error=max(at_goal,default=None))
