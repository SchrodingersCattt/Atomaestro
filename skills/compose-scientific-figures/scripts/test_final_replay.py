"""Generic independent synthetic fixture; no official case or reference answers."""
import json,tempfile
from pathlib import Path
import numpy as np,pandas as pd
from analyze_table import analyze,verify
from plot_audit import load_source,render,sha
from studio import run

def save(p,v):
    p.write_text(json.dumps(v),encoding="utf-8")
def expect_failure(fn,phrase):
    try:fn()
    except Exception as exc:assert phrase.lower() in str(exc).lower(),str(exc)
    else:raise AssertionError("Expected failure: "+phrase)

def main():
    with tempfile.TemporaryDirectory() as t:
        d=Path(t);src=d/"observations.csv"
        src.write_text("sample,cohort,response,__other__,__second__\n001,Control,2,1,4\n002,Control,6,2,3\n003,Treatment,5,3,2\n004,Treatment,9,4,1\n005,Treatment,,5,0\n",encoding="utf-8")
        plan={"source":str(src),"operations":[{"id":"means","op":"describe","columns":["response"],"group":["cohort"]},{"id":"bad","op":"ols","x":["missing_column"],"y":"response"},{"id":"assoc","op":"correlation","columns":["__other__","__second__"],"method":"pearson"},{"id":"cleaned","op":"frequency","columns":["cohort"]},{"id":"counts","op":"frequency","columns":["cohort"]}]}
        pf=d/"plan.json";save(pf,plan);out=d/"analysis";r=analyze(pf,out)
        assert r["status"]=="partial" and r["operations"]["bad"]["status"]=="failed" and r["operations"]["counts"]["status"]=="complete" and r["operations"]["cleaned"]["status"]=="failed"
        m=pd.read_csv(out/"means.csv");assert m["mean"].tolist()==[4,7] and m["n"].tolist()==[2,2]
        c=pd.read_csv(out/"assoc.csv");assert np.isclose(c.loc[(c.x=="__other__")&(c.y=="__second__"),"r"].iloc[0],-1)
        assert pd.read_csv(out/"cleaned.csv",dtype={"sample":str})["sample"].tolist()==["001","002","003","004","005"]
        assert verify(out)["status"]=="verified_replay"
        # Real corruption with recomputed checksum must fail source-based replay.
        f=out/"means.csv";s=f.read_text(encoding="utf-8");f.write_text(s.replace("4.0","400.0",1),encoding="utf-8")
        mf=out/"manifest.json";manifest=json.loads(mf.read_text());manifest[f.name]=sha(f);save(mf,manifest)
        expect_failure(lambda:verify(out),"Recomputed scientific artifact differs")
        duplicate=d/"dup.csv";duplicate.write_text("id,id\n1,2\n",encoding="utf-8")
        expect_failure(lambda:load_source(duplicate,{}),"duplicate CSV")
        chart={"id":"group_data","source":"@cleaned","chart":"bar","x":"cohort","y":"response","aggregation":"mean","error":"sem","x_label":"Cohort","y_label":"Response (V)","width_mm":100,"height_mm":75,"font_size_pt":10,"dpi":300}
        sp=d/"studio.json";save(sp,{"analysis":plan,"figures":[chart]});sr=run(sp,d/"studio")
        assert sr["status"]=="partial" and sr["analysis"]["replay"]["status"]=="verified_replay" and sr["figures"]["group_data"]["status"]=="verified"
        svg=(d/"studio"/"figures"/"group_data"/"figure.svg").read_text();assert "10px" in svg
        dense=d/"dense.csv";dense.write_text("category,value\n"+"".join(f"Very long category identifier {i:02d},{i+1}\n" for i in range(12)),encoding="utf-8")
        dp=d/"dense-plan.json";save(dp,{**chart,"source":str(dense),"x":"category","y":"value","width_mm":45,"height_mm":35})
        expect_failure(lambda:render(dp,d/"dense"),"labels overlap")
        print("PASS: partial analysis preserves valid operations, reserved names, exact source replay rejects changed value with valid hash, duplicate headers, reserved-like correlation columns, runtime plot from retained rows, physical 10 pt and overlap rejection.")
if __name__=="__main__":main()
