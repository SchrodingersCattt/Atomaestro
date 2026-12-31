#!/usr/bin/env python3
"""Extract one explicit published two-phase powder X-ray fit and matching phase structures."""
from pathlib import Path
import argparse,json,hashlib,math
import numpy as np,pandas as pd,gemmi
def vals(b,tag):return np.asarray([gemmi.cif.as_number(v) for v in b.find_values(tag)],float)
def main():
 p=argparse.ArgumentParser();p.add_argument("cif",type=Path);p.add_argument("--block",required=True);p.add_argument("--source-url",required=True);p.add_argument("--out",type=Path,required=True);a=p.parse_args()
 d=gemmi.cif.read_file(str(a.cif));b=d.find_block(a.block);assert b is not None and b.find_value("_diffrn_radiation_probe")=="x-ray"
 x=vals(b,"_pd_meas_2theta_scan");obs=vals(b,"_pd_meas_intensity_total");calc=vals(b,"_pd_calc_intensity_total");w=vals(b,"_pd_proc_ls_weight")
 assert len(x)==len(obs)==len(calc)==len(w)>0 and np.isfinite(np.c_[x,obs,calc,w]).all() and (np.diff(x)>0).all()
 wave=gemmi.cif.as_number(b.find_value("_diffrn_radiation_wavelength"));temp=gemmi.cif.as_number(b.find_value("_diffrn_ambient_temperature"));rwp=100*gemmi.cif.as_number(b.find_value("_pd_proc_ls_prof_wR_factor"));rerwp=100*math.sqrt(np.sum(w*(obs-calc)**2)/np.sum(w*obs**2))
 phase_ids=list(b.find_values("_pd_phase_id"));blocks=list(b.find_values("_pd_phase_block_id"));mass=list(b.find_values("_pd_phase_mass_%"));assert len(phase_ids)==len(blocks)==len(mass)==2
 a.out.mkdir(parents=True,exist_ok=False);phases=[]
 for i,ref in enumerate(blocks):
  p=d.find_block(ref);assert p is not None and p.find_value("_pd_block_diffractogram_id")==a.block
  name=p.find_value("_pd_phase_name");stem=f"phase-{i+1}"
  doc=gemmi.cif.Document();doc.add_copied_block(p);doc.write_file(str(a.out/(stem+".cif")))
  phases.append({"phase_id":phase_ids[i],"block":ref,"name":name,"stem":stem,"mass_percent":mass[i],"formula":p.find_value("_chemical_formula_sum")})
 refln=np.array(list(b.find_values("_pd_refln_phase_id")),str);spacing=vals(b,"_refln_d_spacing");hkl=[list(b.find_values(t)) for t in ("_refln_index_h","_refln_index_k","_refln_index_l")]
 assert len(spacing)==len(refln)==len(hkl[0])
 sinarg=wave/(2*spacing);inside=(sinarg>0)&(sinarg<=1);ang=np.full(len(spacing),np.nan);ang[inside]=np.degrees(2*np.arcsin(sinarg[inside]));selected=inside&(ang>=x.min())&(ang<=x.max())
 pd.DataFrame({"cif_row":np.arange(1,len(x)+1),"two_theta_deg":x,"observed":obs,"calculated":calc,"difference":obs-calc,"weight":w}).to_csv(a.out/"profile.csv",index=False)
 pd.DataFrame({"reflection_row":np.arange(1,len(spacing)+1),"phase_id":refln,"h":hkl[0],"k":hkl[1],"l":hkl[2],"d_A":spacing,"two_theta_deg":ang,"displayed":selected}).to_csv(a.out/"reflections.csv",index=False)
 meta={"source":a.source_url,"source_sha256":hashlib.sha256(a.cif.read_bytes()).hexdigest(),"block":a.block,"temperature_K":temp,"wavelength_A":wave,"Rwp_percent":rwp,"recomputed_Rwp_percent":rerwp,"phases":phases,"points":len(x),"displayed_reflections":int(selected.sum())}
 (a.out/"manifest.json").write_text(json.dumps(meta,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8");print(json.dumps(meta,ensure_ascii=False))
if __name__=="__main__":main()
