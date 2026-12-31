#!/usr/bin/env python3
"""Compose checked quantitative figure folders into a publication panel SVG and PNG."""
from pathlib import Path
from xml.etree import ElementTree as ET
import argparse, json, math, re, shutil, sys
from PIL import Image, ImageDraw, ImageFont
from matplotlib import font_manager
from plot_audit import verify,sha
NS="http://www.w3.org/2000/svg";ET.register_namespace("",NS);ET.register_namespace("xlink","http://www.w3.org/1999/xlink")
def pt(mm):return float(mm)*72/25.4
def px(mm,dpi):return round(float(mm)*dpi/25.4)
def write(p,x):p.write_text(json.dumps(x,indent=2,ensure_ascii=False,allow_nan=False),encoding="utf-8")
def rewrite_ids(node,prefix):
    ids={a.get("id"):prefix+a.get("id") for a in node.iter() if a.get("id")}
    for a in node.iter():
        for key,val in list(a.attrib.items()):
            if key=="id":a.set(key,ids[val]);continue
            if val.startswith("#") and val[1:] in ids:val="#"+ids[val[1:]]
            val=re.sub(r"url\(#([^)]*)\)",lambda m:"url(#"+ids.get(m.group(1),m.group(1))+")",val)
            a.set(key,val)
def compose(plan_file,out):
    plan=json.loads(plan_file.read_text(encoding="utf-8"));panels=plan["panels"]
    if not 2<=len(panels)<=6:raise ValueError("Choose 2–6 verified figure folders.")
    cols=int(plan.get("columns",2));dpi=int(plan.get("dpi",300));gap=float(plan.get("gap_mm",3));band=float(plan.get("label_band_mm",5))
    if not 1<=cols<=len(panels) or dpi<300 or gap<0 or band<4:raise ValueError("Invalid composition geometry.")
    labels=[str(x.get("label",chr(97+i))) for i,x in enumerate(panels)]
    if len(set(labels))!=len(labels) or any(not re.fullmatch(r"[A-Za-z]",x) for x in labels):raise ValueError("Unique single-letter panel labels required.")
    sources=[];sizes=[]
    for item in panels:
        folder=(plan_file.parent/item["directory"]).resolve();receipt=verify(folder)
        a=json.loads((folder/"audit.json").read_text(encoding="utf-8"));p=a["plan"];w=float(p.get("width_mm",100));h=float(p.get("height_mm",75));sd=int(p.get("dpi",300))
        if sd<dpi:raise ValueError("Do not upsample a lower resolution source; re-export source at requested dpi.")
        sizes.append((w,h));sources.append((folder,receipt))
    if len(set(sizes))!=1:raise ValueError("Select identical physical panel widths/heights in each source plan.")
    w,h=sizes[0];rows=math.ceil(len(panels)/cols);tw=cols*w+(cols-1)*gap;th=rows*(h+band)+(rows-1)*gap
    if plan.get("width_mm") is not None and abs(float(plan["width_mm"])-tw)>.02:raise ValueError("Requested width mismatches source sizes plus gaps; choose source panel widths accordingly.")
    if out.exists() and any(out.iterdir()):raise ValueError("Choose a fresh panel output folder.")
    out.mkdir(parents=True,exist_ok=True)
    svg=ET.Element("{"+NS+"}svg",{"width":f"{pt(tw):.8f}pt","height":f"{pt(th):.8f}pt","viewBox":f"0 0 {pt(tw):.8f} {pt(th):.8f}"})
    ET.SubElement(svg,"{"+NS+"}rect",{"width":"100%","height":"100%","fill":"white"})
    canvas=Image.new("RGB",(px(tw,dpi),px(th,dpi)),"white");draw=ImageDraw.Draw(canvas)
    font=ImageFont.truetype(font_manager.findfont(font_manager.FontProperties(family=["DejaVu Sans"],weight="bold")),round(10*dpi/72))
    entries=[]
    for i,((folder,receipt),label) in enumerate(zip(sources,labels)):
        x=(i%cols)*(w+gap);y=(i//cols)*(h+band+gap);node=ET.parse(folder/"figure.svg").getroot();rewrite_ids(node,f"p{i}_")
        node.set("x",str(pt(x)));node.set("y",str(pt(y+band)));node.set("width",str(pt(w)));node.set("height",str(pt(h)));svg.append(node)
        text=ET.SubElement(svg,"{"+NS+"}text",{"x":str(pt(x+1)),"y":str(pt(y+3.6)),"font-size":"10","font-family":"DejaVu Sans","font-weight":"bold","fill":"black"});text.text=label
        with Image.open(folder/"figure.png") as im:
            img=im.convert("RGB")
            target=(min(img.width,px(w,dpi)),min(img.height,px(h,dpi)))
            if img.size!=target:img=img.resize(target,Image.Resampling.LANCZOS)
        canvas.paste(img,(px(x,dpi),px(y+band,dpi)));draw.text((px(x+1,dpi),px(y+.1,dpi)),label,font=font,fill="black")
        entries.append({"label":label,"directory":panels[i]["directory"],"source_audit_sha256":sha(folder/"audit.json"),"source_png_sha256":sha(folder/"figure.png"),"source_svg_sha256":sha(folder/"figure.svg"),"caption":(folder/"caption.txt").read_text(encoding="utf-8").strip(),"x_mm":x,"y_mm":y+band})
    ET.ElementTree(svg).write(out/"figure.svg",encoding="utf-8",xml_declaration=True);canvas.save(out/"figure.png",dpi=(dpi,dpi))
    (out/"caption.txt").write_text(" ".join(f"({x['label']}) "+x["caption"] for x in entries)+"\n",encoding="utf-8")
    for f in [Path(__file__),Path(__file__).with_name("plot_audit.py")]:shutil.copyfile(f,out/f.name)
    write(out/"panel-plan.json",plan);receipt={"status":"complete","width_mm":tw,"height_mm":th,"png_pixels":canvas.size,"dpi":dpi,"panels":entries,"artifacts":{"figure.svg":sha(out/"figure.svg"),"figure.png":sha(out/"figure.png"),"caption.txt":sha(out/"caption.txt")},"limitations":"No composite PDF claimed; individual vector PDFs remain available. Inspect panel order, labels, scales and readability."}
    write(out/"panel-recipe.json",receipt);return receipt
def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("plan",type=Path);parser.add_argument("--out",type=Path,required=True);n=parser.parse_args()
    try:print(json.dumps(compose(n.plan,n.out),ensure_ascii=False,allow_nan=False));return 0
    except Exception as e:print(json.dumps({"status":"failed","error":str(e)}),file=sys.stderr);return 1
if __name__=="__main__":sys.exit(main())
