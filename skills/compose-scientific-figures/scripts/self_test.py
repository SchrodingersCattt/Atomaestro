import csv, json, sqlite3, subprocess, sys, tempfile
from pathlib import Path
import pandas as pd
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SCRIPT=ROOT/"scripts"/"plot_audit.py"
PY=sys.executable
def call(*args, ok=True):
    p=subprocess.run([PY,str(SCRIPT),*map(str,args)],capture_output=True,text=True)
    if (p.returncode==0)!=ok: raise AssertionError(p.stdout+p.stderr)
    return json.loads(p.stdout if ok else p.stderr)
def run(p, directory, expect=True):
    path=directory.parent/(directory.name+".json")
    path.write_text(json.dumps(p),encoding="utf8")
    return call("render",path,"--out",directory,ok=expect)
def main():
    with tempfile.TemporaryDirectory() as tmp:
        d=Path(tmp); raw=d/"source.csv"
        raw.write_text("id,group,time,response,other,date\na,A,0,1,2,2026-04-01\nb,A,1,3,4,2026-04-02\nc,B,0,5,6,2026-04-01\nd,B,1,7,8,2026-04-02\ne,B,2,,10,2026-04-03\nf,C,2,bad,12,2026-04-03\n",encoding="utf8")
        db=d/"source.sqlite"
        with sqlite3.connect(db) as c:
            c.execute("CREATE TABLE measurements (id TEXT, cohort TEXT, t REAL, response REAL)")
            c.executemany("INSERT INTO measurements VALUES (?, ?, ?, ?)",[("a","A",0,1),("b","A",1,3),("c","B",0,5),("d","B",1,7)])
        i=call("inspect",raw); assert i["rows"]==6
        i=call("inspect",db); assert i["tables"]["measurements"]["rows"]==4
        c.close()
        base={"source":str(raw),"x_label":"Time (s)","y_label":"Response (V)","dpi":300,"width_mm":100,"height_mm":75}
        cases={
          "scatter":dict(chart="scatter",x="time",y="response",group="group"),
          "line":dict(chart="line",x="time",y="response",group="group"),
          "datetime":dict(chart="line",x="date",x_kind="datetime",y="response",group="group"),
          "bar":dict(chart="bar",x="group",y="response",aggregation="mean",error="sem",x_label="Group"),
          "count":dict(chart="bar",x="group",aggregation="count",x_label="Group",y_label="Count"),
          "box":dict(chart="box",x="group",y="response",x_label="Group"),
          "hist":dict(chart="hist",x="response",bins=[0,4,8],group="group",x_label="Response (V)",y_label="Count"),
          "correlation":dict(chart="correlation",columns=["time","response","other"],x_label="Variables",y_label="Variables"),
          "sqlite_query":dict(source=str(db),query="SELECT id, cohort, t, response FROM measurements ORDER BY id",chart="scatter",x="t",y="response",group="cohort"),
        }
        for name,plan in cases.items():
            result=run({**base,**plan},d/name); assert result["status"]=="verified"; print(name,result)
        bar=pd.read_csv(d/"bar"/"plot_data.csv")
        assert list(bar["y"])==[2,6] and list(bar["n"])==[2,2] and np.allclose(bar["error"],1)
        scatter=pd.read_csv(d/"scatter"/"plot_data.csv"); assert list(scatter.y)==[1,3,5,7]
        assert pd.read_csv(d/"hist"/"plot_data.csv").n.sum()==4
        corr=pd.read_csv(d/"correlation"/"plot_data.csv")
        assert corr[(corr.x=="response")&(corr.y=="other")].n.iloc[0]==4
        x=run({**base,"chart":"scatter","x":"missing","y":"response"},d/"invalid",False); assert x["status"]=="failed"
        x=run({**base,"chart":"scatter","x":"time","y":"response","xscale":"log"},d/"invalid_log",False); assert x["status"]=="failed"
        x=run({**base,"source":str(db),"query":"DELETE FROM measurements","chart":"scatter","x":"t","y":"response"},d/"invalid_sql",False); assert x["status"]=="failed"
        assert call("inspect",db)["tables"]["measurements"]["rows"]==4
        (d/"scatter"/"figure.svg").write_text("bad",encoding="utf8"); assert call("verify",d/"scatter",ok=False)["status"]=="failed"
        lead=d/"leading.csv"; lead.write_text("code,val\n001,2\n002,4\n",encoding="utf8")
        run({**base,"source":str(lead),"chart":"bar","x":"code","y":"val","aggregation":"sum"},d/"leading")
        assert pd.read_csv(d/"leading"/"plot_data.csv",dtype=str).x.tolist()==["001","002"]
        assert call("render",d/"leading"/"plan.json","--snapshot",d/"leading"/"raw_snapshot.csv","--out",d/"replay")["status"]=="verified"
        assert pd.read_csv(d/"replay"/"plot_data.csv",dtype=str).x.tolist()==["001","002"]
        print("PASS: 10 positive charts, snapshot replay, 4 failure checks, 2 inspections, independent numeric checks")
if __name__=="__main__":main()

