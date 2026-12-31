#!/usr/bin/env python3
"""Embed real ECharts series and two native Atomaestro HTML views in one offline report."""
from pathlib import Path
import argparse,base64,json,io,math
from PIL import Image
import numpy as np,pandas as pd
def crop(p):
 z=Image.open(p).convert("RGB");a=np.asarray(z);y,x=np.where(a.min(-1)<245)
 if not len(x):raise ValueError("Blank structure thumbnail.")
 b=z.crop((max(0,x.min()-10),max(0,y.min()-10),min(z.width,x.max()+11),min(z.height,y.max()+11)));f=io.BytesIO();b.save(f,format="PNG");return "data:image/png;base64,"+base64.b64encode(f.getvalue()).decode()
def main():
 p=argparse.ArgumentParser();p.add_argument("data_dir",type=Path);p.add_argument("--echarts-js",type=Path,required=True);p.add_argument("--out",type=Path,required=True);p.add_argument("--material",required=True,help="Human-reviewed material label; not inferred from composition.");a=p.parse_args()
 d=a.data_dir;m=json.loads((d/"manifest.json").read_text(encoding="utf-8"));df=pd.read_csv(d/"profile.csv");r=pd.read_csv(d/"reflections.csv",dtype={"phase_id":str})
 assert len(df)==m["points"] and np.allclose(df.observed-df.calculated,df.difference,rtol=0,atol=1e-10)
 phases=[];ticks=[]
 for i,h in enumerate(m["phases"]):
  stem=h["stem"];native=d/(stem+".html");assert native.is_file()
  phases.append({"name":h["name"],"percent":h["mass_percent"],"color":["#2F8290","#A86F38"][i],"thumbnail":crop(d/(stem+".png")),"native":base64.b64encode(native.read_bytes()).decode()})
  ticks.append([[float(x),1-i] for x in r[(r.phase_id==str(h["phase_id"]))&r.displayed].two_theta_deg])
 xmax=math.ceil(float(df.two_theta_deg.max())*100)/100
 ymin=float(df.two_theta_deg.min());span=xmax-ymin
 step=20 if span>=60 else 10 if span>=30 else 5
 rawstep=max(float(df.observed.max()),float(df.calculated.max()))/5
 power=10**math.floor(math.log10(max(rawstep,1e-9)));nice=next(k*power for k in (1,2,5,10) if k*power>=rawstep);ymax=nice*5
 dmax=max(10,math.ceil(float(df.difference.abs().max())/10)*10)
 model={"source":m["source"]+" | "+m["block"],"header":f"{a.material}   {m['temperature_K']:.0f} K   |   Rwp = {m['Rwp_percent']:.2f}%","xmin":ymin,"xmax":xmax,"xstep":step,"ymax":ymax,"dmax":dmax,"obs":df[["two_theta_deg","observed"]].values.tolist(),"calc":df[["two_theta_deg","calculated"]].values.tolist(),"delta":df[["two_theta_deg","difference"]].values.tolist(),"ticks":ticks,"phases":phases}
 t=Path(__file__).with_name("template.html").read_text(encoding="utf-8").replace("/*__ECHARTS__*/",a.echarts_js.read_text(encoding="utf-8")).replace("/*__MODEL__*/",json.dumps(model,separators=(',',':'),ensure_ascii=False).replace("</",r"<\/"))
 a.out.write_text(t,encoding="utf-8");print(a.out.stat().st_size)
if __name__=="__main__":main()
