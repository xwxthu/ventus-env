"""Independent evaluation. No network calls. Verify the freeze before examining hidden results."""
import argparse
import csv
import json
from pathlib import Path
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from alu import hidden, reference, sim, run, SITES, OPS
from campaign import read, response
from deepseek import save
from harness import sha
from trial import patch, packet, wire, ARMS

MITER = """read_verilog -sv gold.sv
rename ScalarALU gold
read_verilog -sv dut.sv
rename ScalarALU gate
miter -equiv -flatten -make_assert gold gate miter
hierarchy -top miter
opt
sat -prove-asserts -show-inputs -show-outputs
"""

def check_module(d,src,clean,expected):
    t = time.monotonic()
    rows = sim(d,src,hidden())
    diffs = [i for i,r in enumerate(rows) if r[:2]!=expected[i][:2]]
    (d/"gold.sv").write_text(clean)
    (d/"proof.ys").write_text(MITER)
    run(d,["yosys","-s","proof.ys"],"proof.log")
    s = (d/"proof.log").read_text()
    proof = "SAT proof finished - no model found: SUCCESS!" in s
    assert proof != ("SAT proof finished - model found: FAIL!" in s)
    assert not (diffs and proof)
    obj = dict(digest=sha(src.encode()),tests=len(rows),diffs=len(diffs),first=diffs[:1],
               exact=src==clean,equivalent=proof,elapsed_s=time.monotonic()-t)
    save(d/"judgment.json",obj)
    return obj

def control(root,out):
    clean = (root/"clean/dut.sv").read_text()
    vectors = hidden()
    ref = sim(out/"ref",clean,vectors)
    for (f,x,y),row in zip(vectors,ref):
        if f in {op[1] for op in OPS}:
            assert int(row[0],16)==reference(f,x,y)
    def test(k):
        return check_module(out/k,(root/k/"dut.sv").read_text(),clean,ref)
    keys = ["clean",*SITES]
    with ThreadPoolExecutor(4) as pool:
        rows = dict(zip(keys,pool.map(test,keys)))
    assert rows["clean"]["equivalent"]
    assert all(not rows[k]["equivalent"] and rows[k]["diffs"] for k in SITES)
    save(out/"controls.json",rows)
    return ref

def audit(root):
    manifest = read(root/"trial.json")
    for k,h in manifest["files"].items():
        assert sha((root/k/"dut.sv").read_bytes())==h
    for k,h in manifest["drivers"].items():
        assert sha(Path(__file__).with_name(k).read_bytes())==h
    assert sha(json.dumps(hidden()).encode())==manifest["holdout"]
    assert set((j["case"],j["arm"]) for j in manifest["tasks"].values())=={(k,a) for k in SITES for a in ARMS}
    assert len(manifest["tasks"])==len(SITES)*len(ARMS)
    frozen=read(root/"frozen.json")
    assert frozen=={str(p.relative_to(root)):sha(p.read_bytes()) for p in sorted(root.glob("job-*/[12]/**/*.json"))}
    trials=[]
    for name,job in manifest["tasks"].items():
        d=root/name
        k=job["case"]
        prompt=packet(root/k,job["arm"])
        assert prompt==read(d/"prompt.json") and wire(prompt)==job["sha"]
        src=(root/k/"dut.sv").read_text()
        row=dict(job=name,case=k,arm=job["arm"],tokens=0,seconds=0,visible_s=0)
        for i in (1,2):
            r=d/str(i)
            model=r/"model"
            m=read(model/"metadata.json")
            h=sha((model/"request.json").read_bytes())
            assert h==m["sha256"]==wire(prompt) and m["model"]==m["requested"]=="deepseek-flash"
            assert m["mapping_verified_for_request_date"] and m["documented_mapping"]==manifest["mapping"]
            answer=response(model) or {}
            check=read(r/"result.json")
            row["tokens"]+=m["usage"]["total_tokens"]
            row["seconds"]+=m["elapsed_s"]
            row["visible_s"]+=check["seconds"]
            if i==1:
                row["line"]=answer.get("line")==SITES[k][0]
                row["first"]=check["status"]
            row.update(rounds=i,status=check["status"],visible=check["passed"],candidate="")
            if check["passed"]:
                edited=patch(src,answer)
                assert edited==(r/"visible/dut.sv").read_text()
                assert not read(r/"visible/replay.json")["bad"]
                assert (root/"clean/dispatch.hex").read_bytes()==(r/"visible/dispatch.hex").read_bytes()
                assert not (d/"2").exists() or i==2
                row["candidate"]=sha(edited.encode())
                break
            prompt=prompt+[dict(role="assistant",content=json.dumps(answer)),dict(role="user",content=
                "Visible check: "+check["status"]+". "+check.get("reason","")+
                " Retry once on the original source. Return the specified JSON format.")]
        row.update(review="",review_tokens=0)
        if (d/"review").is_dir():
            row["review"]=(response(d/"review") or {}).get("verdict","invalid")
            row["review_tokens"]=read(d/"review/metadata.json")["usage"]["total_tokens"]
        trials.append(row)
    return trials

def assess(root,out,verify=False):
    trials=audit(root)
    clean=(root/"clean/dut.sv").read_text()
    if not verify:
        out.mkdir()
        ref=control(root,out)
    cache={}
    for row in trials:
        key=row["candidate"]
        if key and key not in cache:
            src=(root/row["job"]/str(row["rounds"])/"visible/dut.sv").read_text()
            d=out/key
            if verify:
                obj=read(d/"judgment.json")
                assert obj["digest"]==key and (d/"dut.sv").read_text()==src
                assert obj["equivalent"]==("no model found: SUCCESS!" in (d/"proof.log").read_text())
            else:
                obj=check_module(d,src,clean,ref)
            cache[key]=obj
        result=cache.get(key,{})
        row.update(exact=result.get("exact",False),held=bool(key and not result["diffs"]),
                   proof=result.get("equivalent",False))
        row["one"]=row["rounds"]==1 and row["proof"]
    summary={}
    for arm in ARMS:
        group=[r for r in trials if r["arm"]==arm]
        totals={k:sum(r[k] for r in group) for k in ("line","one","visible","held","exact","proof",
                 "tokens","seconds","visible_s","rounds","review_tokens")}
        totals.update(solved=[k for k in SITES if any(r["case"]==k and r["proof"] for r in group)],
                      stages=dict(Counter(r["status"] for r in group)))
        summary[arm]=totals
        print(arm, totals)
    if verify:
        assert summary==read(out/"summary.json") and trials==read(out/"scores.json")
    else:
        save(out/"scores.json",trials)
        save(out/"summary.json",summary)
        with (out/"scores.csv").open("x") as f:
            w=csv.DictWriter(f,fieldnames=trials[0])
            w.writeheader()
            w.writerows(trials)

if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("root",type=Path)
    p.add_argument("out",type=Path)
    p.add_argument("--verify",action="store_true")
    a=p.parse_args()
    assess(a.root.resolve(),a.out.resolve(),a.verify)
