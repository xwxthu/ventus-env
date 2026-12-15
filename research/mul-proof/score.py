"""Offline handshake, metadata and arithmetic checks on the full raw wave samples."""
from pathlib import Path
from collections import Counter
import argparse
import gzip
import hashlib
import json
from build import FIELDS
from stimuli import MASK, MODES, OPS, PHASES, expected, raw_product, schedule, stimulus, stimulus_line


def metadata(item):
    value = (item.tag&7)
    for x,width in ((3,8),(0x5a,8),(item.tag<<2,32),(item.inst,32),(0,1)):
        value = (value<<width)+x
    return value


def assess(out, phase):
    path = out/"validation"
    items = stimulus(phase)
    frames = list(schedule(phase,items))
    data = gzip.decompress((path/(phase+".in.gz")).read_bytes())
    assert data == "".join(stimulus_line(f) for f in frames).encode()
    raw = gzip.decompress((path/(phase+".out.gz")).read_bytes()).decode()
    samples = [dict(zip(FIELDS,[int(v,16) for v in line.split()[1:]],strict=True))
               for line in raw.splitlines() if line.startswith("ROW ")]
    tally = Counter()
    breakdown = {m+"."+op:Counter() for m in MODES for op in OPS}
    ticks = {item.tag:{} for item in items}
    mismatch = []
    held = {}
    current_stall = max_stall = contiguous = best = 0

    for t,(f,r) in enumerate(zip(frames,samples,strict=True)):
        if f.reset:
            assert t == 0
            continue
        q0,q1= f.q0,f.q1
        assert r["ready"] == f.ready and r["ena"] == f.enabled,(phase,t,r)
        assert r["v0"] == bool(q0) and r["v1"] == bool(q1),(phase,t,r)
        assert r["x_valid"] == bool(f.qx) and r["v_valid"] == bool(f.qv),(phase,t,r)
        if r["x_valid"] and r["v_valid"] and f.rx and f.rv:
            tally["both_retire"] += 1
        for fields, before in held.items():
            assert [r[z] for z in fields] == before,(phase,t,fields,"changed during stall")
        held = {}
        if f.offer and not f.ready:
            current_stall += 1
            tally["blocked_input_cycles"] += 1
            max_stall=max(max_stall,current_stall)
        else:
            current_stall=0
        if f.enabled:
            job=f.offer
            assert (r["fn"],r["reverse"],r["mul"],r["wxd"],r["wvd"]) == (
                OPS.index(job.op)+20,int(job.mode!="x"),1,int(job.mode=="x"),int(job.mode!="x"))
            a,b,_ = raw_product(job)
            assert r["a_ext"] == a%(1<<33) and r["b_ext"] == b%(1<<33),(phase,t,job.tag,"extension")
            ticks[job.tag].update(accept=t,fn=r["fn"],rev=r["reverse"],ea=r["a_ext"],eb=r["b_ext"])
            if job.tag>1 and ticks[job.tag-1]["accept"]==t-1 and job.op!=items[job.tag-2].op:
                tally["consecutive_op_changes"]+=1
            tally["accepted"]+=1
            contiguous+=1
            best=max(best,contiguous)
        else:
            contiguous=0
        if q0:
            assert (r["id0"],r["op0"]) == (q0.tag,OPS.index(q0.op)+20)
            assert r["product"] == raw_product(q0)[2],(phase,t,q0.tag,r["product"],"66-bit product")
            ticks[q0.tag].setdefault("product_cycle",t)
            ticks[q0.tag].update(product=r["product"])
            if not f.advancing:
                keys=("v0","id0","op0","product")
                held[keys]=[r[z] for z in keys]
        if q1:
            assert r["id1"]==q1.tag and r["r1"]==f.advancing
            ticks[q1.tag].setdefault("selected_cycle",t)
            ticks[q1.tag].update(selected=r["result"])
            if not f.advancing:
                keys=("v1","id1","result")
                held[keys]=[r[z] for z in keys]
                tally["array_stall_cycles"]+=1
        for port,job,accept in (("x",f.qx,f.rx),("v",f.qv,f.rv)):
            if job is None:
                continue
            assert r[port+"_id"]==job.tag and r[port+"_meta"]==metadata(job),(phase,t,job.tag,"metadata")
            mask=job.mask
            if port=="v":
                assert r["v_mask"]==mask
            result=r[port+"_result"]
            assert (result&MASK)==ticks[job.tag]["selected"]
            if not accept:
                keys=tuple(port+"_"+name for name in ("valid","id","meta","result"))
                held[keys]=[r[z] for z in keys]
                tally[port+"_queue_stall_cycles"]+=1
                continue
            rec=ticks[job.tag]
            assert "write" not in rec
            rec.update(write=t,written=result&MASK)
            stat = breakdown[job.mode+"."+job.op]
            errors=0
            for lane in range(32):
                if not (mask>>lane)&1:
                    continue
                value=(result>>(lane*32))&MASK
                target=expected(job,lane)
                stat["elements"]+=1
                if value!=target:
                    errors+=1
                    if value==(raw_product(job,lane)[2]&MASK):
                        stat["wrong_matches_low"]+=1
                    if len(mismatch)<12:
                        mismatch.append(dict(tag=job.tag,cycle=t,op=job.op,mode=job.mode,lane=lane,
                                             x=hex(job.x[lane]),y=hex(job.y[lane]),
                                             actual=hex(value),expected=hex(target)))
            stat["transactions"]+=1
            stat["wrong_elements"]+=errors
            stat["wrong_transactions"]+=int(bool(errors))
            tally["written"]+=1
    assert not held and tally["written"]==tally["accepted"]==len(items)
    for job in items:
        tick=ticks[job.tag]
        assert tick["product_cycle"]==tick["accept"]+1
        assert tick["product_cycle"]<tick["selected_cycle"]<tick["write"]
    tally.update(max_input_stall=max_stall,max_accept_streak=best,recorded_cycles=len(frames))
    for stat in breakdown.values():
        for field in ("elements","wrong_transactions","wrong_elements","wrong_matches_low"):
            tally[field]+=stat[field]
    return dict(counts=tally, groups=breakdown, examples=mismatch,
                input_sha256=hashlib.sha256(data).hexdigest()),ticks


def report(folder):
    phases={}
    details=["tag\tmode\top\tlhs\trhs\taccept\tfn\treverse\ta_ext\tb_ext\tproduct_cycle\tproduct"
             "\tselect_cycle\tselected\twrite_cycle\twritten\toracle"]
    for phase in PHASES:
        result,ticks=assess(folder,phase)
        phases[phase]=result
        if phase=="directed":
            for j in stimulus(phase):
                r=ticks[j.tag]
                details.append(f"{j.tag}\t{j.mode}\t{j.op}\t{j.x[0]:08x}\t{j.y[0]:08x}\t{r['accept']}"
                               f"\t{r['fn']:02x}\t{r['rev']}\t{r['ea']:09x}\t{r['eb']:09x}"
                               f"\t{r['product_cycle']}\t{r['product']:017x}\t{r['selected_cycle']}"
                               f"\t{r['selected']:08x}\t{r['write']}\t{r['written']:08x}\t{expected(j,0):08x}")
    total=Counter()
    groups={key:Counter() for key in phases["edge"]["groups"]}
    for phase in PHASES[1:]:
        counts=phases[phase]["counts"]
        for field,value in counts.items():
            if field.startswith("max_"):
                total[field]=max(total[field],value)
            else:
                total[field]+=value
        for key,stat in phases[phase]["groups"].items():
            groups[key].update(stat)
    return dict(aggregate_without_directed=total, groups_without_directed=groups, phases=phases),"\n".join(details)+"\n"


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    parser.add_argument("dest",type=Path)
    arg=parser.parse_args()
    result,table=report(arg.folder)
    arg.dest.mkdir(parents=True,exist_ok=True)
    (arg.dest/"directed.tsv").write_text(table)
    (arg.dest/"summary.json").write_text(json.dumps(result,indent=2)+"\n")
    print(result["aggregate_without_directed"])
    print(table)
