"""Freeze, infer, review and validate isolated ScalarALU repair tasks."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import random
import re
import subprocess
import time

from alu import SITES, OPS, X, Y, hidden, replay, run, sim, program
from campaign import read, response
from deepseek import complete, payload, save, MAPPING
from harness import GUIDE, sha

ARMS = ("final","trace","gvm","guide","harness","no_wave","no_slice","no_guide")
SYSTEM = """Repair one incorrect token in a generated SystemVerilog module for a Ventus SIMT core.
Only data follows. Infer the causal defect and preserve all other functions, including comparisons.
Use one identifier, integer, hexadecimal literal or binary operator substitution on lines 96-200.
Reply in JSON only {"line":123,"old":"token","occurrence":1,"new":"token","diagnosis":"brief explanation"}.
Occurrence is one-based among exact tokens on that line, counted left to right. Brackets are separate
tokens. 5'hA is one literal, while x[4] has a decimal token 4. No spaces in either token.
If unsure you may instead return {"abstain":true,"diagnosis":"brief explanation"}."""
LIMIT = 768
TOK = re.compile(r"\d+'h[\da-fA-F]+|\d+|[a-zA-Z_$][\w$]*|>>>|==|!=|>=|<=|\S")
OPS_ALLOWED = {"+","-","&","|","^","==","!=",">","<",">=","<="}

def wire(m):
    return sha(payload(m,LIMIT))

def patch(src,proposal):
    """Only produce a member of the local token-substitution grammar."""
    if proposal.get("abstain") is True:
        return None
    lines = src.splitlines()
    n,idx = proposal.get("line"),proposal.get("occurrence",1)
    old,new = proposal.get("old"),proposal.get("new")
    if type(n)!=int or not 96<=n<=200 or type(idx)!=int or not 1<=idx<=16:
        raise ValueError("Invalid location")
    if type(old)!=str or type(new)!=str or old==new:
        raise ValueError("Missing or unchanged token")
    line = lines[n-1]
    matches = [m for m in TOK.finditer(line) if m[0]==old]
    if idx>len(matches):
        raise ValueError("No matching token at this occurrence")
    identifiers = {s for s in TOK.findall(src) if s.startswith(("io_in","io_func","_","shin","slt","in2_inv"))}
    groups = (OPS_ALLOWED, identifiers, {str(i) for i in range(33)})
    if not any(old in g and new in g for g in groups):
        h = re.fullmatch(r"(\d+)'h[0-9a-fA-F]+",old)
        if not h or not re.fullmatch(h[1]+r"'h[0-9a-fA-F]{1,8}",new):
            raise ValueError("Outside the allowed substitution grammar")
    match = matches[idx-1]
    if match.start() < line.find("=") and line.lstrip().startswith(("wire ","assign ")):
        raise ValueError("Cannot rename a signal declaration")
    lines[n-1] = line[:match.start()]+new+line[match.end():]
    return "\n".join(lines)+"\n"

def packet(d,arm):
    lines = (d/"dut.sv").read_text().splitlines()
    r = read(d/"replay.json")
    evidence = dict(program="Scripted setup x5=%08x and x6=%08x, then each operation reads x5,x6, overwrites x7. PC starts 80000010, step 4. All values hex."%(X,Y),
                    sequence=[(op,f"func={f:02x}") for op,f,_,_ in OPS],
                    final_x7=dict(observed=r["values"][-1][0],expected="%08x"%program()[-1][1]))
    if arm=="trace":
        evidence["offline_writes_x7"]=[row[0] for row in r["values"]]
    if arm in ("gvm","guide","no_slice"):
        evidence["log"]=[s for s in (d/"gvm.log").read_text().splitlines() if s.startswith("GVM ")]
    if arm in ("guide","harness","no_wave","no_slice"):
        evidence["procedure"]=GUIDE
    if arm in ("harness","no_wave","no_guide"):
        evidence["slice"]=r["first"]
    if arm in ("harness","no_slice","no_guide"):
        j = r["bad"][0]-4
        evidence["samples"] = {"columns":"op, io_out, io_cmp_out, in2_inv, _adder_out_T_5, shin, _shout_r_T_7[31:0], _GEN_0, slt",
                               "rows":[[OPS[i][0],*r["values"][i]] for i in range(max(0,j-1),min(len(OPS),j+2))]}
    source = "\n".join(f"{i}: {s}" for i,s in enumerate(lines,1) if s)
    return [{"role":"system","content":SYSTEM},{"role":"user","content":json.dumps(
        dict(evidence=evidence,source=source),separators=(",",":"))}]

def freeze(root):
    calibration = {k:sha((root/k/"dut.sv").read_bytes()) for k in ["clean",*SITES]}
    jobs = [(k,a) for k in SITES for a in ARMS]
    random.Random(10086).shuffle(jobs)
    tasks = {}
    for i,(k,a) in enumerate(jobs):
        d = root/f"job-{i:03}"
        d.mkdir()
        m = packet(root/k,a)
        save(d/"prompt.json",m)
        tasks[d.name]=dict(case=k,arm=a,sha=wire(m))
    save(root/"trial.json",dict(date=datetime.now(timezone.utc).isoformat(),mapping=MAPPING,
         files=calibration,tasks=tasks,limit=LIMIT,rounds=2,holdout=sha(json.dumps(hidden()).encode()),
         drivers={p:sha(Path(__file__).with_name(p).read_bytes()) for p in
                  ["trial.py","alu.py","deepseek.py","harness.py","campaign.py"]}))

def call(d,m):
    if not d.exists():
        if datetime.now(timezone.utc).date().isoformat()!=MAPPING["checked_utc"]:
            raise ValueError("Recheck model version first")
        try:
            complete(d,m,LIMIT)
        except ValueError:
            if not (d/"response.json").exists():
                raise
    if sha((d/"request.json").read_bytes())!=wire(m):
        raise ValueError("Inconsistent request")
    obj = response(d)
    return obj or {}

def attempt(root,d,src,answer):
    t0 = time.monotonic()
    result = dict(status="invalid",passed=False)
    try:
        edited = patch(src,answer)
        if edited is None:
            result.update(status="abstain")
        else:
            r = replay(root,d/"visible",edited)
            result.update(status="failed" if r["bad"] else "passed",passed=not r["bad"])
    except ValueError as exc:
        result.update(reason=str(exc))
    except subprocess.CalledProcessError as exc:
        if exc.cmd[0]!="iverilog":
            raise
        result.update(status="compile_error")
    result["seconds"]=time.monotonic()-t0
    save(d/"result.json",result)
    return result

def infer(root):
    manifest = read(root/"trial.json")
    for name,job in manifest["tasks"].items():
        d = root/name
        m = read(d/"prompt.json")
        src = (root/job["case"]/"dut.sv").read_text()
        assert wire(m)==job["sha"] and sha(src.encode())==manifest["files"][job["case"]]
        for step in (1,2):
            r = d/str(step)
            r.mkdir(exist_ok=True)
            answer = call(r/"model",m)
            check = read(r/"result.json") if (r/"result.json").exists() else attempt(root,r,src,answer)
            print(name,step,check["status"],flush=True)
            if check["passed"]:
                break
            m = m+[dict(role="assistant",content=json.dumps(answer)),dict(role="user",content=
                "Visible check: "+check["status"]+". "+check.get("reason","")+
                " Retry once on the original source. Return the specified JSON format.")]
    if not (root/"frozen.json").exists():
        save(root/"frozen.json",{str(p.relative_to(root)):sha(p.read_bytes()) for p in sorted(root.glob("job-*/[12]/**/*.json")) if p.is_file()})

def review(root):
    assert (root/"frozen.json").is_file()
    for name,job in read(root/"trial.json")["tasks"].items():
        if job["arm"]!="harness":
            continue
        d=root/name
        r=d/("2" if (d/"2").exists() else "1")
        proposal = response(r/"model")
        if not proposal or proposal.get("abstain"):
            continue
        m = [dict(role="system",content='Review a proposed SystemVerilog edit in a fresh context. Consider all operations and both outputs. Output JSON {"verdict":"accept or reject or unsure","reason":"brief"}.'),
             dict(role="user",content=read(d/"prompt.json")[1]["content"]+"\nEdit: "+json.dumps(proposal))]
        print(name,call(d/"review",m).get("verdict"),flush=True)

if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=["freeze","infer","review"])
    p.add_argument("out",type=Path)
    args=p.parse_args()
    globals()[args.action](args.out.resolve())
