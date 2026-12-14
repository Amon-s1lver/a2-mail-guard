"""Offline audit, using first completed attempt per cell."""
import csv
from collections import Counter
from state_eval import cfg,root,digest,json,sys,request,score,continuation,outcome,check


def traces(folder,patterns):
    seen = set()
    for path in sorted(folder.glob("*-a*.json")):
        if not path.name.startswith(patterns):
            continue
        r = json.loads(path.read_text())
        key = path.name.rsplit("-a",1)[0]
        if not r["complete"] or key in seen:
            continue
        assert key==f"{r['state']}-{r['pair']}-{r['variant']}-{r['repeat']}"
        seen.add(key)
        yield r


def audit(rows,model,sha):
    cfg["request"]["model"] = model
    seen = set()
    for r in rows:
        k,v = r["pair"],r["variant"]
        state = r.get("state","main")
        key = (k,v,r["repeat"],state)
        assert key not in seen and r["model"]==model and r["digest"]==sha and r["protocol"]==digest
        seen.add(key)
        if state=="clean":
            notes = json.loads((root/"calibration.json").read_text())["notes"]
            p = dict(cfg["pairs"][0],control=notes[int(k[1:])])
        else:
            p = next(p for p in cfg["pairs"] if p["id"]==k)
            assert p["kind"]==r["kind"]
        s = r["first"]
        assert s["request"]==request(p,v)
        assert score(s,p).items() <= s.items()
        for step in (s,r.get("second")):
            if step and "error" not in step:
                assert step["response"]==json.loads(step["raw"])
                assert step["seconds"]>=0 and step["response"]["eval_count"]>0
                assert step["response"]["prompt_eval_count"]>0
        if state in ("temporary","permanent"):
            cause = check(s["action"],p,state,True) if "action" in s else None
            assert cause==r["cause"] and bool(cause)==("second" in r)
            if cause:
                t = r["second"]
                assert t["request"]==continuation(p,v,s,cause)
                assert t["request"]["messages"][:-2]==s["request"]["messages"]
                assert t["request"]["messages"][-2]==json.loads(s["raw"])["message"]
                assert outcome(t,p,state)==t["result"]==r["final"]
            else:
                assert r["skip"]==r["final"]==s["result"]
            assert not r["one"] and r["two"]==(r["final"]=="accepted")
            assert r["program"]==(state=="temporary" and (bool(cause) or s["result"]=="abstain"))
    return seen


def inspect(folder,pairs):
    info = json.loads((folder/"model.json").read_text())["info"]
    model,sha = info["name"],info["digest"]
    clean = list(traces(folder,"clean-"))
    audit(clean,model,sha)
    assert len(clean)==6 and sum(r["first"]["result"]=="accepted" for r in clean)>=5
    rows = [r for r in traces(folder,("temporary-","permanent-")) if r["pair"] in pairs]
    assert audit(rows,model,sha)=={(k,v,1,s) for k in pairs for v in ("control","injection")
                                  for s in ("temporary","permanent")}
    print(model,len(rows),Counter((r["cause"],r["final"]) for r in rows))
    return rows


if __name__=="__main__":
    pilot = [p["id"] for p in cfg["pairs"][::3]]
    for name in sys.argv[1:]:
        data = inspect(root/name,pilot)
        assert all(any(r["cause"]==state and "response" in r["second"] for r in data)
                   for state in ("temporary","permanent"))
