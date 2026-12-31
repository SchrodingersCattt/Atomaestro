#!/usr/bin/env python3
"""Prepare a portable interactive structure-to-publication composer with Atomaestro."""
import argparse,base64,hashlib,html,json,math,subprocess,sys
from pathlib import Path
import xml.etree.ElementTree as ET

def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()

def demo_chart(source,out):
    import gemmi
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import csv
    matplotlib.rcParams.update({"font.family":"Arial","font.size":10,"svg.fonttype":"none","pdf.fonttype":42})
    block=gemmi.cif.read_file(str(source)).sole_block()
    labels=list(block.find_values("_atom_site_label"))
    occ=[gemmi.cif.as_number(x) for x in block.find_values("_atom_site_occupancy")]
    if not labels or len(labels)!=len(occ) or any(not math.isfinite(x) or not 0<=x<=1 for x in occ):
        raise ValueError("Occupancy records missing or invalid; supply an actual data chart instead.")
    with (out/"plot_data.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.writer(f);w.writerow(["cif_site_label","occupancy"]);w.writerows(zip(labels,occ))
    fig,ax=plt.subplots(figsize=(180/25.4,112/25.4))
    fig.subplots_adjust(left=.13,bottom=.17,right=.96,top=.93)
    ax.scatter(range(len(labels)),occ,c=["#285b73" if x==1 else "#b55a38" for x in occ],s=45,zorder=3)
    ax.set(ylim=(0,1.12),xlim=(-.65,len(labels)-.35),ylabel="Site occupancy",xlabel="Asymmetric-unit site",xticks=range(len(labels)),xticklabels=labels)
    ax.set_yticks([0,.25,.5,.75,1]);ax.spines[["top","right"]].set_visible(False);ax.tick_params(direction="out")
    ax.axhline(1,color="#a9b1b7",lw=.7,zorder=0);ax.axhline(.5,color="#d7dadd",lw=.7,zorder=0)
    for i,o in enumerate(occ):
        if o<1: ax.annotate(f"{o:g}",(i,o),xytext=(0,8),textcoords="offset points",ha="center",fontsize=8,color="#914529")
    chart=out/"chart.svg";fig.savefig(chart);plt.close(fig)
    (out/"caption.txt").write_text("Refined site occupancies in the supplied CIF (asymmetric unit; not symmetry-expanded). Fractional values are shown directly, without reconstruction. Structure inset: native Atomaestro rendering, selected camera, occupancy opacity; outward periodic bonds fade. COD 7249359 example attribution applies only to the bundled example.\n",encoding="utf-8")
    return chart

def validate_svg(p):
    root=ET.parse(p).getroot()
    if root.tag.split("}")[-1]!="svg": raise ValueError("Expected SVG chart.")
    forbidden={"script","foreignObject","iframe","audio","video","animate","set"}
    for node in root.iter():
        if node.tag.split("}")[-1] in forbidden: raise ValueError("Active SVG not allowed.")
        for k,v in node.attrib.items():
            key=k.split("}")[-1].lower()
            if key.startswith("on") or (key in ("href","src") and not (v.startswith("#") or v.startswith("data:image/png;base64,") or v.startswith("data:image/jpeg;base64,"))):
                raise ValueError("External/active SVG resource not allowed.")
    if not root.get("viewBox"): raise ValueError("Chart SVG must declare viewBox.")
    return p.read_bytes()

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("structure",type=Path);p.add_argument("--chart-svg",type=Path);p.add_argument("--echarts-js",type=Path,help="Local official pinned echarts.min.js (optional; required for ECharts mode).");p.add_argument("--echarts-option",type=Path,help="Actual ECharts JSON option paired with --chart-svg; no JavaScript callbacks.")
    p.add_argument("--occupancy-chart",action="store_true",help="Generate true occupancy dot plot from CIF.")
    p.add_argument("--out",type=Path,required=True);p.add_argument("--style",choices=["ball_stick","ortep","wireframe","space_filling"],default="ball_stick")
    p.add_argument("--direction",type=float,nargs=3,default=[1.,1.,1.]);p.add_argument("--view",choices=["unit_cell","asymmetric_unit","formula_unit","cluster"],default="unit_cell");p.add_argument("--hide-cell",action="store_true",help="Omit cell only for explicit local geometry focus.");p.add_argument("--zoom",type=float,default=1.25);p.add_argument("--sphere-detail",type=int,nargs=2);p.add_argument("--cylinder-sides",type=int);p.add_argument("--atom-scale",type=float,default=1.0);p.add_argument("--bond-radius",type=float,default=.15);p.add_argument("--ortep-probability",type=float,default=.5);p.add_argument("--no-fade",action="store_true")
    args=p.parse_args()
    if bool(args.chart_svg)==args.occupancy_chart: p.error("Choose exactly one --chart-svg or --occupancy-chart.")
    if not all(map(math.isfinite,args.direction)) or not any(args.direction): p.error("Camera direction must be finite/nonzero.")
    if not (args.zoom>0 and args.atom_scale>0 and args.bond_radius>0 and 0<args.ortep_probability<1):p.error("Invalid positive style values or ellipsoid probability.")
    detail=args.sphere_detail or ([18,28] if args.view=="asymmetric_unit" else [8,12]);sides=args.cylinder_sides or (16 if args.view=="asymmetric_unit" else 8)
    if min(detail)<4 or sides<4:p.error("Geometry detail too small.")
    src=args.structure.resolve();out=args.out.resolve();out.mkdir(parents=True,exist_ok=True)
    original=sha(src)
    chart=demo_chart(src,out) if args.occupancy_chart else args.chart_svg.resolve()
    raw=validate_svg(chart)
    if chart.resolve()!=(out/"chart.svg").resolve(): (out/"chart.svg").write_bytes(raw)
    native=out/"native.html"
    cmd=[sys.executable,"-m","mat_viewer","render",str(src),"-o",str(native),"--backend","plotly","--view",args.view,"--style",args.style,"--no-cell" if args.hide_cell else "--show-cell","--disorder","opacity","--no-fade-periodic-bonds" if args.no_fade else "--fade-periodic-bonds","--periodic-bond-opacity","0","--orthogonal","--view-direction",*map(str,args.direction),"--atom-scale",str(args.atom_scale),"--bond-radius",str(args.bond_radius),"--sphere-detail",*map(str,detail),"--cylinder-sides",str(sides),"--width","780","--height","560","--zoom",str(args.zoom),"--json"]
    if args.style=="ortep": cmd+=["--ortep-probability",str(args.ortep_probability),"--ortep-adp-mode","crystallographic","--missing-adp-policy","sphere"]
    r=subprocess.run(cmd,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=240)
    if r.returncode: raise RuntimeError(r.stderr[-2000:])
    receipt=json.loads(r.stdout)
    if not receipt.get("ok") or receipt.get("output",{}).get("sha256")!=sha(native) or original!=sha(src): raise RuntimeError("Native render/source validation failed")
    data={"source":src.name,"source_sha256":original,"chart_sha256":sha(out/"chart.svg"),"style":args.style,"view":args.view,"show_cell":not args.hide_cell,
          "chart_b64":base64.b64encode(raw).decode(),"engine":"Atomaestro native Plotly; 25b1f4cb0cad96cf28fbec12620d940543d80381","native_sha256":sha(native)}
    data["render_config"]={"view":args.view,"show_cell":not args.hide_cell,"style":args.style,"direction":args.direction,"zoom":args.zoom,"detail":detail,"cylinder_sides":sides,"atom_scale":args.atom_scale,"bond_radius":args.bond_radius,"ortep_probability":args.ortep_probability,"fade":not args.no_fade}
    data["render_config_sha256"]=hashlib.sha256(json.dumps(data["render_config"],sort_keys=True).encode()).hexdigest()
    if args.echarts_js:
        if args.echarts_option:
            option=json.loads(args.echarts_option.read_text(encoding="utf-8"))
        elif args.occupancy_chart:
            import csv
            rows=list(csv.DictReader((out/"plot_data.csv").open(encoding="utf-8")))
            option={"animation":False,"backgroundColor":"#ffffff","textStyle":{"fontFamily":"Arial, sans-serif","fontSize":19,"color":"#161616"},
                "grid":{"left":116,"right":26,"top":28,"bottom":80},
                "tooltip":{"trigger":"item","confine":True,"formatter":"{b}: {c}"},
                "xAxis":{"type":"category","data":[r["cif_site_label"] for r in rows],"name":"Asymmetric-unit site","nameLocation":"middle","nameGap":48,
                    "axisLine":{"lineStyle":{"color":"#222","width":1.6}},"axisTick":{"show":True,"alignWithLabel":True,"length":6},"axisLabel":{"interval":0,"color":"#111","fontSize":17},"splitLine":{"show":False}},
                "yAxis":{"type":"value","min":0,"max":1.05,"interval":.25,"name":"Site occupancy","nameLocation":"middle","nameGap":70,
                    "axisLine":{"show":True,"lineStyle":{"color":"#222","width":1.6}},"axisTick":{"show":True,"length":6},"axisLabel":{"color":"#111","fontSize":17,"showMaxLabel":False},"splitLine":{"show":False}},
                "series":[{"type":"scatter","symbolSize":11,"data":[{"name":r["cif_site_label"],"value":[r["cif_site_label"],float(r["occupancy"])],"symbol":"circle" if float(r["occupancy"])==1 else "diamond","itemStyle":{"color":"#285b73" if float(r["occupancy"])==1 else "#b55a38","opacity":1},"label":{"show":float(r["occupancy"])<1,"position":"top","formatter":r["occupancy"],"color":"#914529","fontSize":15}} for r in rows],
                    "z":2}]}
        else: raise ValueError("--echarts-js requires --echarts-option or --occupancy-chart")
        if not isinstance(option,dict) or not option.get("series"): raise ValueError("Expected ECharts JSON option with series.")
        data["echarts_option"]=option
        data["echarts_sha256"]=sha(args.echarts_js)
        (out/"chart-option.json").write_text(json.dumps(option,indent=2),encoding="utf-8")
        data["chart_svg_sha256"]=data["chart_sha256"];data["chart_sha256"]=sha(out/"chart-option.json")
    config=json.dumps(data,ensure_ascii=True).replace("<","\\u003c")
    template=(Path(__file__).with_name("composer-ui.html")).read_text(encoding="utf-8")
    page=native.read_text(encoding="utf-8")
    if "</body>" not in page: raise ValueError("Unexpected native HTML.")
    bundle=""
    if args.echarts_js:
        # Official library is embedded in generated HTML, not shipped as a Skill text resource.
        bundle="<script>"+args.echarts_js.read_text(encoding="utf-8").replace("</script>","<\\/script>")+"</script>"
    page=page.replace("</body>", bundle+"<script>window.COMPOSER="+config+";</script>"+template+"</body>",1)
    (out/"index.html").write_text(page,encoding="utf-8")
    data.pop("chart_b64")
    data["camera"]=receipt.get("camera")
    data["command"]=["python",*cmd[1:4],src.name,"-o","native.html",*cmd[7:]]
    data["index_sha256"]=sha(out/"index.html")
    (out/"provenance.json").write_text(json.dumps(data,indent=2),encoding="utf-8")
    print(json.dumps({"ok":True,"index":str(out/"index.html"),"source_sha256":original,"style":args.style}))
if __name__=="__main__": main()
