#!/usr/bin/env python3
"""Run task-selected analysis and multiple publication figures with one explicit plan."""
import argparse,json,sys
from pathlib import Path
from analyze_table import analyze, verify as verify_analysis
from plot_audit import render,verify,sha

def write(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")

def safe_name(x):
    if not isinstance(x,str) or not x or len(x)>70 or not all(c.isascii() and (c.isalnum() or c in "_-") for c in x):
        raise ValueError("Use a nonempty ASCII letters/numbers/_/- identifier.")
    return x

def inspect_figure(directory,receipt=None):
    receipt=verify(directory) if receipt is None else receipt
    appearance=receipt["appearance"]
    return {**receipt,"nonblank_png":True,"svg_text_count":appearance["svg_text_count"],
            "svg_labels_to_inspect":appearance["math_labels_to_review"],"pdf_header":True,
            "manual_review":"Open actual figure: check readability, overlap, units, contrast and scientific interpretation. Inspect every required font when a journal has stricter requirements."}

def run(plan_path,output,resume=False):
    plan=json.loads(plan_path.read_text(encoding="utf-8"))
    if "analysis" not in plan and not plan.get("figures"):raise ValueError("No task-selected analysis or figures.")
    prior=None
    if output.exists() and any(output.iterdir()):
        if not resume:raise ValueError("Choose a new studio directory or explicitly use --resume.")
        prior=json.loads((output/"studio-report.json").read_text(encoding="utf-8"))
    elif resume:raise ValueError("No previous studio output to resume.")
    output.mkdir(parents=True,exist_ok=True)
    impl=output/"plans";impl.mkdir(exist_ok=True)
    report={"status":"partial","analysis":None,"figures":{},"issues":[]}
    def absolute_source(section):
        item=dict(section)
        item["source"]=str((plan_path.parent/Path(item["source"])).resolve())
        return item
    def previous_analysis_ok(ap):
        if not prior or not prior.get("analysis") or prior["analysis"].get("status") not in ("complete","partial"):return False
        old=json.loads((impl/"analysis.json").read_text(encoding="utf-8"))
        if ap!=old:raise ValueError("Analysis plan changed; use a new output directory.")
        if sha(Path(ap["source"]))!=prior["analysis"]["source_sha256"]:raise ValueError("Analysis source changed; use a new output directory.")
        m=json.loads((output/"analysis"/"manifest.json").read_text(encoding="utf-8"))
        for name,expected in m.items():
            q=output/"analysis"/name
            if not q.resolve().is_relative_to((output/"analysis").resolve()) or sha(q)!=expected:raise ValueError("Saved analysis evidence changed.")
        verify_analysis(output/"analysis")
        return True
    cleaned=None
    if prior and ("analysis" in plan)!=(prior.get("analysis") is not None):
        raise ValueError("Do not change analysis scope during resume.")
    if "analysis" in plan:
        ap=absolute_source(plan["analysis"])
        af=impl/"analysis.json"
        if prior:
            if not previous_analysis_ok(ap):raise ValueError("Previous analysis failed; choose a new directory.")
            cleaned=output/"analysis"/"cleaned.csv"
            report["analysis"]={**prior["analysis"],"reused":True}
            if report["analysis"]["status"]=="partial":report["issues"].append({"analysis":"Prior analysis contains failed operations; see analysis.json."})
        else:
            write(af,ap)
            try:
                a=analyze(af,output/"analysis")
                cleaned=output/"analysis"/"cleaned.csv"
                report["analysis"]={"status":a["status"],"replay":verify_analysis(output/"analysis"),"path":"analysis/analysis.json","data_path":"analysis/cleaned.csv","rows_input":a["rows_input"],"rows_retained":a["rows_retained"],"operations":list(a["operations"]),"source_sha256":a["source_sha256"],"reused":False}
                if a["issues"]:report["issues"].append({"analysis":a["issues"]})
            except Exception as exc:report["issues"].append({"analysis":str(exc)})
    if prior and not set(prior["figures"])<=set(x["id"] for x in plan.get("figures",[])):
        raise ValueError("Resume plan must retain previously attempted figure IDs.")
    write(output/"studio-report.json",report)
    for raw in plan.get("figures",[]):
        name=safe_name(raw["id"])
        if name in report["figures"]:raise ValueError("Duplicate figure ID: "+name)
        p={k:v for k,v in raw.items() if k!="id"}
        try:
            if p.get("source")=="@cleaned":
                if cleaned is None:raise ValueError("No successful analysis for @cleaned")
                p["source"]=str(cleaned.resolve());p["preserve_source_rows"]=True
            else:p=absolute_source(p)
            old=prior["figures"].get(name) if prior else None
            if old and old.get("status")=="verified":
                previous=(output/old["png"]).parent
                if not previous.resolve().is_relative_to(output.resolve()):raise ValueError("Saved figure path escapes output.")
                old_plan=json.loads((previous/"plan.json").read_text(encoding="utf-8"))
                if old_plan==p and sha(Path(p["source"]))==json.loads((previous/"audit.json").read_text(encoding="utf-8"))["source_sha256"]:
                    quality=inspect_figure(previous)
                    report["figures"][name]={**old,"quality":quality,"reused":True}
                    write(output/"studio-report.json",report);continue
            suffix=name;attempt=1
            while (output/"figures"/suffix).exists():
                attempt+=1;suffix=name+"-retry"+str(attempt)
            fp=impl/(suffix+".json");write(fp,p)
            dest=output/"figures"/suffix
            receipt=render(fp,dest)
            quality=inspect_figure(dest,receipt)
            rel=f"figures/{suffix}/"
            report["figures"][name]={"status":"verified","png":rel+"figure.png","svg":rel+"figure.svg","pdf":rel+"figure.pdf","script":rel+"plot.py","caption":rel+"caption.txt","data_path":rel+"plot_data.csv","mapping_path":rel+"mapping.csv","audit_path":rel+"audit.json","quality":quality,"reused":False}
            if (dest/"echarts-option.json").is_file():report["figures"][name]["echarts_option"]=rel+"echarts-option.json"
        except Exception as exc:
            report["figures"][name]={"status":"failed","reason":str(exc)}
            report["issues"].append({"figure":name,"reason":str(exc)})
        write(output/"studio-report.json",report)
    report["status"]="complete" if not report["issues"] else "partial"
    report["artifacts"]={f.relative_to(output).as_posix():sha(f) for f in sorted(output.rglob("*")) if f.is_file() and f.name!="studio-report.json"}
    write(output/"studio-report.json",report)
    return report

def main():
    a=argparse.ArgumentParser(description=__doc__);a.add_argument("plan",type=Path);a.add_argument("--out",required=True,type=Path);a.add_argument("--resume",action="store_true");n=a.parse_args()
    try:
        r=run(n.plan,n.out,n.resume)
        print(json.dumps({"status":r["status"],"report":str(n.out/"studio-report.json"),"analysis":r["analysis"],"figures":r["figures"],"issues":r["issues"]},ensure_ascii=False,allow_nan=False))
        return 0 if r["status"]=="complete" else 1
    except Exception as e:
        print(json.dumps({"status":"failed","reason":str(e)},ensure_ascii=False),file=sys.stderr);return 1
if __name__=="__main__":sys.exit(main())