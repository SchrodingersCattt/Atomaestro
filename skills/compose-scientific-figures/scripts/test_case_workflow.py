import json,sys,subprocess,tempfile,sqlite3
from pathlib import Path
import numpy as np,pandas as pd
S=Path(__file__).resolve().parent
def call(script,*args,ok=True):
    p=subprocess.run([sys.executable,str(S/script),*map(str,args)],capture_output=True,text=True,encoding="utf-8")
    assert (p.returncode==0)==ok,p.stdout+p.stderr
    return json.loads(p.stdout if ok else p.stderr)
def main():
    with tempfile.TemporaryDirectory() as t:
        d=Path(t);i=d/"input";i.mkdir();out=d/"output";work=d/"work"
        src=i/"measurements.csv"
        src.write_text("sample,group,x,y,z\n001,A,1,3,5\n002,A,2,5,7\n003,B,3,7,9\n004,B,4,9,11\n005,B,5,bad,13\n006,B,,11,15\n",encoding="utf-8")
        case={"case_id":"synthetic-validation","output_contract":{"type":"object","required":["case_id","analysis","figure_path"],"properties":{"case_id":{"type":"string"},"analysis":{"type":"object"},"figure_path":{"type":"string"}}}}
        (i/"case.json").write_text(json.dumps(case),encoding="utf-8");(i/"task.md").write_text("Synthetic local fixture: summarize and plot actual measurements.",encoding="utf-8")
        inventory=call("case_guard.py","prepare","--input",i,"--work",work)
        assert inventory["case_id"]=="synthetic-validation" and set(inventory["detected_keys"])==set(case["output_contract"]["required"])
        profile=json.loads((work/"case-inventory.json").read_text());assert profile["files"]
        plan={"source":str(src),"cleaning":{"numeric_columns":["x","y","z"],"drop_missing":["x","y"]},"operations":[{"id":"group","op":"describe","columns":["x","y"],"group":["group"]},{"id":"freq","op":"frequency","columns":["group"]},{"id":"corr","op":"correlation","columns":["x","y","z"]},{"id":"ols","op":"ols","x":["x"],"y":"y"},{"id":"pca","op":"pca","columns":["x","z"],"scale":True,"components":2}]}
        pf=d/"analysis-plan.json";pf.write_text(json.dumps(plan),encoding="utf-8")
        r=call("analyze_table.py",pf,"--out",out/"analysis");assert r["rows"]==4
        a=json.loads((out/"analysis"/"analysis.json").read_text())
        assert a["excluded"]==2 and a["numeric_coercion_failures"]["y"]==1
        g=pd.read_csv(out/"analysis"/"group.csv")
        assert g[(g.group=="A")&(g.column=="y")].iloc[0]["mean"]==4
        assert g[(g.group=="B")&(g.column=="y")].iloc[0]["mean"]==8
        c=pd.read_csv(out/"analysis"/"corr.csv");assert np.allclose(c.r,1) and (c.n==4).all()
        o=pd.read_csv(out/"analysis"/"ols.csv");assert np.allclose(o.coefficient,[1,2])
        assert a["operations"]["ols"]["rules"]["rmse_in_sample"]<1e-12
        pc=pd.read_csv(out/"analysis"/"pca.csv");assert np.isclose(pc.explained_fraction.iloc[0],1)
        map_=pd.read_csv(out/"analysis"/"group-mapping.csv");assert len(map_)==8
        chart={"source":str(out/"analysis"/"cleaned.csv"),"chart":"scatter","x":"x","y":"y","group":"group","x_label":"Time (s)","y_label":"Response (V)","width_mm":100,"height_mm":75,"dpi":300}
        cleaned=pd.read_csv(out/"analysis"/"cleaned.csv",dtype={"sample":str})
        assert cleaned["sample"].tolist()==["001","002","003","004"]
        chart["preserve_source_rows"]=True;cp=d/"chart-plan.json";cp.write_text(json.dumps(chart),encoding="utf-8")
        v=call("plot_audit.py","render",cp,"--out",out/"plot");assert v["status"]=="verified"
        options=json.loads((out/"plot"/"echarts-option.json").read_text());pairs=[xy for s in options["series"] for xy in s["data"]];assert pairs==[[1,3],[2,5],[3,7],[4,9]]
        result={"case_id":case["case_id"],"analysis":{"retained":a["rows_retained"],"analysis_path":"analysis/analysis.json"},"figure_path":"plot/figure.svg"};draft=d/"draft.json";draft.write_text(json.dumps(result),encoding="utf-8")
        assert call("case_guard.py","finalize",draft,"--input",i,"--out",out)["status"]=="validated_structure_not_scientific_accuracy"
        assert (out/"result.json").is_file()
        result["figure_path"]="absent.png";draft.write_text(json.dumps(result),encoding="utf-8");assert call("case_guard.py","finalize",draft,"--input",i,"--out",out,ok=False)["status"]=="failed"
        del result["analysis"];draft.write_text(json.dumps(result),encoding="utf-8");assert call("case_guard.py","finalize",draft,"--input",i,"--out",out,ok=False)["status"]=="failed"
        print("PASS: exact contract, profiles, cleaning/IDs, derived groups/frequencies, correlation, OLS, PCA, canonical ECharts values, real artifacts, two rejection tests.")
if __name__=="__main__":main()
