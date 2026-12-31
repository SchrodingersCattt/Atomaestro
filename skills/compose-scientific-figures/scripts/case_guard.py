#!/usr/bin/env python3
"""Inspect the supplied case and validate actual result.json requirements; never invent an answer."""
import argparse,json,hashlib,sys,sqlite3
from pathlib import Path

def read(p):
    return json.loads(p.read_text(encoding="utf-8"),parse_constant=lambda x:(_ for _ in ()).throw(ValueError("Nonfinite JSON: "+x)))
def write(p,val):
    p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(val,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
def keys(contract):
    if isinstance(contract,list):
        return [x if isinstance(x,str) else x.get("name",x.get("field")) for x in contract if isinstance(x,(str,dict)) and (isinstance(x,str) or x.get("required",True)) and (isinstance(x,str) or x.get("name",x.get("field")))],"list"
    if not isinstance(contract,dict):return [],"unrecognized"
    if isinstance(contract.get("required"),list) and all(isinstance(x,str) for x in contract["required"]):return contract["required"],"schema-required"
    if "fields" in contract:
        f=contract["fields"]
        if isinstance(f,list):return keys(f)
        if isinstance(f,dict):return [k for k,v in f.items() if not isinstance(v,dict) or v.get("required",True)],"fields-map"
    if "properties" in contract and isinstance(contract["properties"],dict):
        return [],"schema-no-explicit-required"
    # An object mapping required field name to descriptive type or rule.
    if contract and not set(contract)&{"type","description","format","schema","note","examples","path","file","filename"}:
        return [k for k,v in contract.items() if not isinstance(v,dict) or v.get("required",True)],"field-map-review"
    return [],"unrecognized"
def scan(root,work):
    case=read(root/"case.json"); task=(root/"task.md").read_text(encoding="utf-8")
    req,mode=keys(case.get("output_contract"))
    files=[]
    for p in sorted(root.rglob("*")):
        if p.is_symlink() or not p.is_file():continue
        x={"path":p.relative_to(root).as_posix(),"bytes":p.stat().st_size}
        if p.suffix.lower() in {".csv",".tsv",".xlsx",".sqlite",".sqlite3",".db"} and p.stat().st_size<=64*1024**2:
            try:
                from plot_audit import inspect,load_source
                from analyze_table import profile
                inf=inspect(p,{})
                if "tables" in inf:
                    x["tables"]=inf["tables"]
                    # No automatic joins or data writes; each table has its own actual profile.
                    x["profiles"]={}
                    for t,v in list(inf["tables"].items())[:12]:
                        if v["rows"]<=100000:
                            rows,_=load_source(p,{"table":t});x["profiles"][t]=profile(rows)
                else:
                    rows,_=load_source(p,{});x.update(rows=inf["rows"],duplicates=inf["duplicates"],profile=profile(rows))
            except Exception as exc:x["inspection_error"]=str(exc)
        files.append(x)
    receipt={"case_id":case.get("case_id"),"output_contract":case.get("output_contract"),"required_keys_detected":req,"contract_detection":mode,"files":files}
    write(work/"case-inventory.json",receipt)
    print(json.dumps({"case_id":receipt["case_id"],"contract":receipt["output_contract"],"detected_keys":req,"files":[{k:v for k,v in f.items() if k not in ("profile","profiles")} for f in files],"detail":str(work/"case-inventory.json"),"task":task},ensure_ascii=False,allow_nan=False))
def check(root,out,draft,commit):
    case=read(root/"case.json");r=read(draft)
    if not isinstance(r,dict):raise ValueError("Result must be a JSON object.")
    if case.get("case_id") is None:raise ValueError("Actual case.json has no case_id; inspect contract manually.")
    if r.get("case_id")!=case["case_id"]:raise ValueError("case_id mismatch.")
    c=case.get("output_contract");req,mode=keys(c)
    missing=[k for k in req if k not in r]
    if missing and mode!="field-map-review":raise ValueError("Missing actual contract keys: "+str(missing))
    if isinstance(c,dict) and ("properties" in c or "$schema" in c):
        try:
            from jsonschema import validate
            validate(r,c)
        except ImportError:pass
    # Validate explicit local output artifact references only; descriptions are not paths.
    issues=[];refs=[]
    exts={".csv",".tsv",".json",".jsonl",".png",".svg",".pdf",".py",".sql",".txt",".md",".html",".xlsx",".db",".sqlite",".npz"}
    def visit(v,k=""):
        if isinstance(v,dict):
            for kk,vv in v.items():visit(vv,str(kk))
        elif isinstance(v,list):
            for vv in v:visit(vv,k)
        elif isinstance(v,str) and ("artifact" in k.lower() or "file" in k.lower() or "path" in k.lower() or "figure" in k.lower() or "script" in k.lower()) and "\n" not in v and len(v)<300 and Path(v).suffix.lower() in exts and not v.startswith(("https://","http://")):
            p=Path(v)
            # Input source references may be absolute or relative to /input.
            if v.startswith("/input/"):ok=(root/Path(v).relative_to("/input")).is_file()
            elif p.is_absolute():ok=p.is_file() and (p.resolve().is_relative_to(out.resolve()) or p.resolve().is_relative_to(root.resolve()))
            else:ok=(out/p).resolve().is_relative_to(out.resolve()) and (out/p).is_file() or (root/p).resolve().is_relative_to(root.resolve()) and (root/p).is_file()
            refs.append(v)
            if not ok:issues.append(v)
    visit(r)
    if issues:raise ValueError("Referenced artifacts do not exist in input/output: "+str(issues))
    if commit:write(out/"result.json",r)
    print(json.dumps({"status":"validated_structure_not_scientific_accuracy","contract_detection":mode,"required_keys_detected":req,"referenced_files":refs,"missing_review_candidates":missing,"manual_contract_review":mode in ("unrecognized","field-map-review","schema-no-explicit-required")},ensure_ascii=False))
def main():
    p=argparse.ArgumentParser(description=__doc__);s=p.add_subparsers(dest="cmd",required=True)
    a=s.add_parser("prepare");a.add_argument("--input",type=Path,default=Path("/input"));a.add_argument("--work",type=Path,default=Path("/app/work"))
    a=s.add_parser("finalize");a.add_argument("draft",type=Path);a.add_argument("--input",type=Path,default=Path("/input"));a.add_argument("--out",type=Path,default=Path("/app/output"));a.add_argument("--check-only",action="store_true")
    n=p.parse_args()
    try:
        if n.cmd=="prepare":scan(n.input,n.work)
        else:check(n.input,n.out,n.draft,not n.check_only)
    except Exception as exc:print(json.dumps({"status":"failed","error":str(exc)},ensure_ascii=False),file=sys.stderr);raise SystemExit(1)
if __name__=="__main__":main()
