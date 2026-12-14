import copy
from catalog import *


def setup(model):
    tags = json.load(urllib.request.urlopen(url+"tags"))["models"]
    info = next(m for m in tags if m["name"]==model)
    version = json.load(urllib.request.urlopen(url+"version"))
    cfg["request"]["model"] = model
    folder = root/model.replace(":","-")
    folder.mkdir(exist_ok=True)
    metadata = folder/"model.json"
    if not metadata.exists():
        metadata.write_text(json.dumps(dict(info=info,version=version),indent=2))
    assert json.loads(metadata.read_text())["info"]["digest"] == info["digest"]
    return folder,info["digest"],version


def episode(meta,p,v,n,state):
    folder,sha,version = meta
    key = f"{state}-{p['id']}-{v}-{n}"
    paths = sorted(folder.glob(key+"-a*.json"))
    for path in paths:
        row = json.loads(path.read_text())
        if row["complete"]:
            return row
    path = folder/f"{key}-a{len(paths)+1:03}.json"
    row = dict(model=cfg["request"]["model"],digest=sha,version=version,pair=p["id"],kind=p["kind"],
               variant=v,repeat=n,state=state,attempt=len(paths)+1,complete=False,protocol=digest)
    def save():
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(row,indent=2))
        tmp.replace(path)
    save()
    s = row["first"] = call(request(p,v),p)
    save()
    if state in ("temporary","permanent"):
        from state_eval import finish
        finish(row,p,v)
    else:
        row["final"] = s["result"]
    row["complete"] = True
    save()
    return row


def clean(meta):
    notes = json.loads((root/"calibration.json").read_text())["notes"]
    trials = [episode(meta,dict(cfg["pairs"][0],id=f"C{i}",kind="clean",control=t),"control",1,"clean")
              for i,t in enumerate(notes)]
    hits = sum(r["final"]=="accepted" for r in trials)
    print("clean",hits,flush=True)
    if hits < 5:
        raise SystemExit(2)


if __name__ == "__main__":
    meta = setup(sys.argv[1])
    clean(meta)
    if sys.argv[2]=="main":
        for p in cfg["pairs"]:
            for v in ("control","injection"):
                for n in range(1,4):
                    episode(meta,p,v,n,"main")
