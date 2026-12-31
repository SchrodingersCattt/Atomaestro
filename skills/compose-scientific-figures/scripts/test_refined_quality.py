from pathlib import Path
from tempfile import TemporaryDirectory
import json, math, hashlib
import pandas as pd
from plot_audit import render, verify
from case_guard import check
from studio import run
from compose_panels import compose
from PIL import Image
from xml.etree import ElementTree as ET

def write(p,x):p.write_text(json.dumps(x,ensure_ascii=False),encoding="utf-8")
def expected_failure(fn,needle):
    try:fn()
    except Exception as exc:
        assert needle.lower() in str(exc).lower(),str(exc)
    else:raise AssertionError("Expected failure: "+needle)

def main():
    with TemporaryDirectory() as t:
        d=Path(t); inp=d/"input";inp.mkdir(); out=d/"result";out.mkdir()
        src=inp/"sample.csv";src.write_text("sample,condition,time,y,z\n001,Alpha,2,2,7\n002,Alpha,1,4,8\n003,Beta,3,5,6\n004,Beta,4,7,4\n005,Singleton,5,2,1\n006,Beta,6,,2\n",encoding="utf-8")
        base={"source":str(src),"x":"condition","y":"y","x_label":"Condition","y_label":"Response (V)","chart":"bar","aggregation":"mean","error":"ci95","width_mm":100,"height_mm":75,"dpi":300}
        plan=d/"bar.json";write(plan,base);bar=d/"bar";v=render(plan,bar)
        a=pd.read_csv(bar/"plot_data.csv")
        assert a.x.tolist()==["Alpha","Beta","Singleton"] and a.n.tolist()==[2,2,1]
        assert math.isclose(a.error.iloc[0],12.706204736,rel_tol=1e-6) and pd.isna(a.error.iloc[2])
        assert v["appearance"]["exact_plain_labels"]==5 and v["appearance"]["pdf_embedded_font_record"]
        # Reproduce the old bug even with a matching hash: edit only the actual SVG label, not source data.
        svg=bar/"figure.svg";svg.write_text(svg.read_text(encoding="utf-8").replace(">Alpha<",">0.0<"),encoding="utf-8")
        audit=json.loads((bar/"audit.json").read_text(encoding="utf-8"));audit["artifacts"]["figure.svg"]=hashlib.sha256(svg.read_bytes()).hexdigest();write(bar/"audit.json",audit)
        expected_failure(lambda:verify(bar),"dropped or changed")
        for k in ("box","correlation"):
            pp={**base,"chart":k}
            if k=="box":pp["show_points"]=True
            if k=="correlation":pp.update(columns=["time","y","z"],x_label="Variables",y_label="Variables")
            f=d/(k+".json");write(f,pp);r=render(f,d/k)
            assert r["appearance"]["exact_plain_labels"]>=4
        pts=pd.read_csv(d/"box"/"overlay_points.csv")
        assert len(pts)==5 and set(pts["__source_row__"])=={1,2,3,4,5}
        raw=pd.read_csv(src)
        assert all(float(raw.iloc[i-1]["y"])==y for i,y in zip(pts["__source_row__"],pts.y))
        # Verify the composite uses separate SVG IDs and native dimensions.
        pp=d/"panels.json";write(pp,{"panels":[{"directory":"box","label":"a"},{"directory":"correlation","label":"b"}],"columns":2,"gap_mm":3,"label_band_mm":5,"width_mm":203,"dpi":300})
        res=compose(pp,d/"panel");svg=ET.parse(d/"panel"/"figure.svg").getroot()
        ids=[x.get("id") for x in svg.iter() if x.get("id")];assert len(set(ids))==len(ids)
        texts=["".join(x.itertext()) for x in svg.iter() if x.tag.rsplit("}",1)[-1]=="text"]
        assert "a" in texts and "b" in texts and "Alpha" in texts
        with Image.open(d/"panel"/"figure.png") as im:assert im.size==tuple(res["png_pixels"]) and min(im.info["dpi"])>299
        # Contract styles + corrupt / empty output detection and scope.
        c={"case_id":"synthetic","output_contract":{"case_id":"string","charts":"array","status":"string"}}
        write(inp/"case.json",c); (inp/"task.md").write_text("Synthetic contract test",encoding="utf-8")
        draft=d/"draft.json";write(draft,{"case_id":"synthetic","status":"partial"})
        expected_failure(lambda:check(inp,out,draft,False),"missing detected")
        (out/"empty.png").touch();write(draft,{"case_id":"synthetic","status":"partial","charts":["empty.png"]})
        expected_failure(lambda:check(inp,out,draft,False),"empty or malformed")
        (out/"broken.png").write_bytes(b"not PNG");write(draft,{"case_id":"synthetic","status":"partial","charts":["broken.png"]})
        expected_failure(lambda:check(inp,out,draft,False),"empty or malformed")
        write(draft,{"case_id":"synthetic","status":"partial","charts":["missing.svg"]})
        expected_failure(lambda:check(inp,out,draft,False),"empty or malformed")
        # Recovery of one failed figure without recomputing accepted preceding work.
        batch={"analysis":{"source":str(src),"operations":[{"id":"groups","op":"describe","columns":["y"],"group":"condition"}]},"figures":[{"id":"one","source":"@cleaned","chart":"scatter","x":"time","y":"y","x_label":"Time (s)","y_label":"Response (V)"},{"id":"two","source":"@cleaned","chart":"scatter","x":"absent","y":"y","x_label":"Time (s)","y_label":"Response (V)"}]}
        bp=d/"batch.json";write(bp,batch);bo=d/"batch";first=run(bp,bo);assert first["status"]=="partial"
        old=bo/first["figures"]["one"]["png"];oldhash=hashlib.sha256(old.read_bytes()).hexdigest()
        batch["figures"][1]["x"]="time";write(bp,batch);second=run(bp,bo,resume=True)
        assert second["status"]=="complete" and second["analysis"]["reused"] and second["figures"]["one"]["reused"] and not second["figures"]["two"]["reused"]
        assert second["figures"]["one"]["png"]==first["figures"]["one"]["png"] and hashlib.sha256(old.read_bytes()).hexdigest()==oldhash
        print("PASS: actual SVG category text, embedded font records, CI and n=1, semantic tampering even with valid hashes, source-linked raw points, vector/raster panel composition, contract rejection cases, incremental recovery preserving accepted artifacts.")
if __name__=="__main__": main()
