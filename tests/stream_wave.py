"""Exercise the Pose Landmarker callback and compare it to the numeric reference.

The default test is entirely offline. --live requires an already verified
full-weight shoulder take and opens one bounded local session. No camera.
"""
import argparse
from bisect import bisect_right
import math
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from make_wave import landmarks
from ArmSession import exclusive, foreground
from ArmStream import ArmTest, PACKET, Publisher, clock_ms, encode


def run(live=False,mirrored=False):
    samples=list(landmarks(mirrored))
    times=[t for t,_ in samples]
    raw=(Path(__file__).resolve().parents[1]/"actions"/"landmark-wave.amr").read_bytes()
    packets=list(PACKET.iter_unpack(raw))
    assert len(packets)==len(samples)==49 and times[-1]==1200
    for (stamp,result),packet in zip(samples,packets):
        decoded=PACKET.unpack(encode(result,71,packet[2],stamp,mirrored=mirrored))
        assert decoded[:4]==packet[:4] and math.dist(decoded[4:],packet[4:])<1.e-6
    print("Matched 49 synthetic landmark samples to the AMR1 recording. Mirrored:",mirrored)
    if not live: return

    import PoseClip
    with exclusive():
        foreground(ArmTest.activation()[1],20)
        base=ArmTest.session()
        PoseClip.convert(raw,base,shoulder=True)
        ArmTest.require(ArmTest.session().digest==base.digest,"capture changed before publisher")
        sent={}
        with Publisher(shoulder=True) as sender:
            start=time.monotonic()
            while not sender.finished():
                elapsed=time.monotonic()-start
                if elapsed>10: raise TimeoutError("no completed trial within ten seconds")
                i=bisect_right(times,int(elapsed*1000)%(times[-1]+1))-1
                stamp=clock_ms()
                sender.send(samples[i][1],stamp,mirrored=mirrored)
                sent[sender.sequence]=(stamp,packets[i][4:])
                time.sleep(1/40)
        c=ArmTest.session()
        ArmTest.require(int(c.cid)==sender.capture,"capture sequence changed")
        proof=ArmTest.inspect(c)
        assert proof.get("stream")=="AMR2" and proof["applied"]==72 and not proof["withdrawn"]
        errors=[]
        for row in c.rows["pose-input"]:
            if not int(row[5]): continue
            stamp,values=sent[int(row[5])]
            assert stamp==int(row[6])
            measured=(*ArmTest.tr.floats(row[8],3),*ArmTest.tr.floats(row[9],3),float(row[7]))
            errors.append(math.dist((*values[:6],values[8]),measured))
        assert len(errors)>=72 and max(errors)<1.e-6
        print(c.path.name,"sent",len(sent),"matched",len(errors),"max input error",max(errors))
        print({k:proof[k] for k in ("applied","fresh_sequences","max_age_ms","mesh_peak","undo_error")})


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true")
    parser.add_argument("--mirrored",action="store_true")
    options=parser.parse_args()
    run(options.live,options.mirrored)
