#!/usr/bin/env python3
"""Inspect the supplied case and validate actual result.json requirements; never invent an answer."""
import argparse,json,hashlib,sys,sqlite3,csv
from xml.etree import ElementTree as ET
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
    if isinstance(contract.get("schema"),dict):return keys(contract["schema"])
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
def check(root,out,draft,commit,manual_required=None):
    case=read(root/"case.json");r=read(draft)
    if not isinstance(r,dict):raise ValueError("Result must be a JSON object.")
    if case.get("case_id") is None:raise ValueError("Actual case.json has no case_id; inspect contract manually.")
    if r.get("case_id")!=case["case_id"]:raise ValueError("case_id mismatch.")
    c=case.get("output_contract");req,mode=keys(c)
    if mode in ("unrecognized","schema-no-explicit-required") and not manual_required:
        raise ValueError("Cannot infer mandatory fields safely; inspect the original task and pass --required-key for each confirmed mandatory field.")
    if manual_required:
        req=list(dict.fromkeys(["case_id",*manual_required] if mode in ("unrecognized","field-map-review","schema-no-explicit-required") else [*req,*manual_required]))
    missing=[k for k in req if k not in r]
    if missing:raise ValueError("Missing detected contract keys (inspect original if field-map-review): "+str(missing))
    schema=c.get("schema",c) if isinstance(c,dict) else c
    schema_validation="not_applicable"
    if isinstance(schema,dict) and ("properties" in schema or "$schema" in schema):
        try:
            from jsonschema import validate
            validate(r,schema);schema_validation="passed"
        except ImportError: schema_validation="jsonschema_unavailable_manual_review_required"
    # Validate explicit local output artifact references only; descriptions are not paths.
    issues=[];refs=[]
    exts={".csv",".tsv",".json",".jsonl",".png",".svg",".pdf",".py",".sql",".txt",".md",".html",".xlsx",".db",".sqlite",".npz"}
    def valid_file(path):
        if not path.is_file() or path.stat().st_size==0: return False
        ext=path.suffix.lower()
        try:
            if ext==".png":
                from PIL import Image
                with Image.open(path) as im: im.verify()
            elif ext==".svg":
                if ET.parse(path).getroot().tag.rsplit("}",1)[-1]!="svg":return False
            elif ext==".pdf":
                with path.open("rb") as f:
                    if f.read(5)!=b"%PDF-":return False
                    f.seek(max(0,path.stat().st_size-4096))
                    if b"%%EOF" not in f.read():return False
            elif ext==".json":read(path)
            elif ext in (".csv",".tsv"):
                with path.open(encoding="utf-8-sig",newline="") as f:
                    if not next(csv.reader(f,delimiter="\t" if ext==".tsv" else ","),[]):return False
        except Exception:return False
        return True
    def visit(v,k=""):
        if isinstance(v,dict):
            for kk,vv in v.items():visit(vv,str(kk))
        elif isinstance(v,list):
            for vv in v:visit(vv,k)
        elif isinstance(v,str) and "\n" not in v and len(v)<300 and Path(v).suffix.lower() in exts and not v.startswith(("https://","http://")):
            semantic=any(x in k.lower() for x in ("artifact","file","path","figure","script","plot","chart","image","table","output","code","source","mapping","caption")) or k.lower() in {"png","svg","pdf","data"}
            if not semantic and not v.startswith(("/input/","/app/output/")):return
            source=Path(v)
            if v.startswith("/input/"):
                candidates=[root/Path(v).relative_to("/input")]
            elif v.startswith("/app/output/"):
                candidates=[out/Path(v).relative_to("/app/output")]
            elif source.is_absolute():candidates=[source]
            else:candidates=[out/source,root/source]
            ok=any((q.resolve().is_relative_to(out.resolve()) or q.resolve().is_relative_to(root.resolve())) and valid_file(q) for q in candidates)
            refs.append(v)
            if not ok:issues.append(v)
    visit(r)
    if issues:raise ValueError("Referenced artifacts missing, empty or malformed in input/output: "+str(issues))
    if commit:write(out/"result.json",r)
    print(json.dumps({"status":"validated_structure_not_scientific_accuracy","contract_detection":mode,"required_keys_detected":req,"referenced_files":refs,"schema_validation":schema_validation,"missing_review_candidates":missing,"manual_contract_review":mode in ("unrecognized","field-map-review","schema-no-explicit-required")},ensure_ascii=False))
def main():
    p=argparse.ArgumentParser(description=__doc__);s=p.add_subparsers(dest="cmd",required=True)
    a=s.add_parser("prepare");a.add_argument("--input",type=Path,default=Path("/input"));a.add_argument("--work",type=Path,default=Path("/app/work"))
    a=s.add_parser("finalize");a.add_argument("draft",type=Path);a.add_argument("--input",type=Path,default=Path("/input"));a.add_argument("--out",type=Path,default=Path("/app/output"));a.add_argument("--check-only",action="store_true");a.add_argument("--required-key",action="append",help="Mandatory field confirmed through manual reading of ambiguous original contract; repeat.")
    n=p.parse_args()
    try:
        if n.cmd=="prepare":scan(n.input,n.work)
        else:check(n.input,n.out,n.draft,not n.check_only,n.required_key)
    except Exception as exc:print(json.dumps({"status":"failed","error":str(exc)},ensure_ascii=False),file=sys.stderr);raise SystemExit(1)
if __name__=="__main__":main()
