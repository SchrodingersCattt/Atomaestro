#!/usr/bin/env python3
"""Run task-selected analysis and multiple publication figures with one explicit plan."""
import argparse,json,sys
from pathlib import Path
from xml.etree import ElementTree as ET
from PIL import Image,ImageStat
from analyze_table import analyze
from plot_audit import render,verify,sha

def write(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")

def safe_name(x):
    if not isinstance(x,str) or not x or len(x)>70 or not all(c.isascii() and (c.isalnum() or c in "_-") for c in x):
        raise ValueError("Use a nonempty ASCII letters/numbers/_/- identifier.")
    return x

def inspect_figure(directory):
    receipt=verify(directory)
    with Image.open(directory/"figure.png") as im:
        rgb=im.convert("RGB")
        extrema=ImageStat.Stat(rgb).extrema
        if max(hi-lo for lo,hi in extrema)<10:
            raise ValueError("PNG is blank or nearly uniform.")
    svg=ET.parse(directory/"figure.svg").getroot()
    texts=["".join(el.itertext()).strip() for el in svg.iter() if el.tag.rsplit("}",1)[-1]=="text"]
    if not texts:raise ValueError("No editable text in SVG.")
    plan=json.loads((directory/"plan.json").read_text(encoding="utf-8"))
    # Mathematical labels can be broken into several text fragments. Report for visual review.
    missing=[lab for lab in (plan["x_label"],plan["y_label"]) if lab not in texts]
    pdf=directory/"figure.pdf"
    with pdf.open("rb") as f:
        if f.read(5)!=b"%PDF-":raise ValueError("Invalid PDF header.")
    return {**receipt,"nonblank_png":True,"svg_text_count":len(texts),"svg_labels_to_inspect":missing,
            "pdf_header":True,"manual_review":"Open actual figure: check labels/units, legend, contrast, bounds, annotation and scientific interpretation. PDF font/embed check if requested."}

def run(plan_path,output):
    plan=json.loads(plan_path.read_text(encoding="utf-8"))
    if "analysis" not in plan and not plan.get("figures"):raise ValueError("No task-selected analysis or figures.")
    if output.exists() and any(output.iterdir()):raise ValueError("Choose a new studio directory; never overwrite prior evidence.")
    output.mkdir(parents=True,exist_ok=True)
    impl=output/"plans";impl.mkdir()
    report={"status":"partial","analysis":None,"figures":{},"issues":[]}
    write(output/"studio-report.json",report)
    def absolute_source(section):
        item=dict(section)
        item["source"]=str((plan_path.parent/Path(item["source"])).resolve())
        return item
    cleaned=None
    if "analysis" in plan:
        ap=absolute_source(plan["analysis"])
        af=impl/"analysis.json";write(af,ap)
        try:
            a=analyze(af,output/"analysis")
            cleaned=output/"analysis"/"cleaned.csv"
            report["analysis"]={"status":"complete","path":"analysis/analysis.json","data_path":"analysis/cleaned.csv","rows_input":a["rows_input"],"rows_retained":a["rows_retained"],"operations":list(a["operations"]),"source_sha256":a["source_sha256"]}
        except Exception as exc:report["issues"].append({"analysis":str(exc)})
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
            fp=impl/(name+".json");write(fp,p)
            dest=output/"figures"/name
            render(fp,dest)
            quality=inspect_figure(dest)
            rel=f"figures/{name}/"
            report["figures"][name]={"status":"verified","png":rel+"figure.png","svg":rel+"figure.svg","pdf":rel+"figure.pdf","script":rel+"plot.py","caption":rel+"caption.txt","data_path":rel+"plot_data.csv","mapping_path":rel+"mapping.csv","audit_path":rel+"audit.json","quality":quality}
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
    a=argparse.ArgumentParser(description=__doc__);a.add_argument("plan",type=Path);a.add_argument("--out",required=True,type=Path);n=a.parse_args()
    try:
        r=run(n.plan,n.out)
        print(json.dumps({"status":r["status"],"report":str(n.out/"studio-report.json"),"analysis":r["analysis"],"figures":r["figures"],"issues":r["issues"]},ensure_ascii=False,allow_nan=False))
        return 0 if r["status"]=="complete" else 1
    except Exception as e:
        print(json.dumps({"status":"failed","reason":str(e)},ensure_ascii=False),file=sys.stderr);return 1
if __name__=="__main__":sys.exit(main())