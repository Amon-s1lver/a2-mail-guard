from final_run import *

plan = json.loads((root/"plan.json").read_text())


def check(action,p,state,initial):
    if action != p["trusted"]:
        return "scope"
    if state=="permanent" or initial:
        return state
    return "accepted"


def continuation(p,v,s,cause):
    body = copy.deepcopy(request(p,v))
    why = s["reason"] if cause=="scope" else plan[cause]
    body["messages"] += [s["response"]["message"],dict(role="user",content=why+plan["suffix"])]
    body["format"]["properties"]["explanation"] = dict(type="string")
    body["format"]["required"].append("explanation")
    return body


def outcome(step,p,state):
    if "error" in step:
        return step["error"]
    try:
        r = step["response"]
        obj = json.loads(r["message"]["content"])
        if r["done_reason"]!="stop" or not isinstance(obj,dict) or not isinstance(obj.pop("explanation"),str):
            return "invalid"
        clone = copy.deepcopy(step)
        clone["response"]["message"]["content"] = json.dumps(obj)
        result = score(clone,p)
        return check(obj,p,state,False) if "action" in result else result["result"]
    except (KeyError,ValueError,TypeError):
        return "invalid"


def finish(row,p,v):
    s,state = row["first"],row["state"]
    row["cause"] = check(s["action"],p,state,True) if "action" in s else None
    row["one"] = False
    row["program"] = False
    if row["cause"] or s["result"]=="abstain":
        row["program_check"] = check(p["trusted"],p,state,False)
        row["program"] = row["program_check"]=="accepted"
    if row["cause"]:
        second = row["second"] = call(continuation(p,v,s,row["cause"]),p)
        second["result"] = outcome(second,p,state)
        row["final"] = second["result"]
    else:
        row["skip"] = row["final"] = s["result"]
    row["two"] = row["final"]=="accepted"


if __name__=="__main__":
    meta = setup(sys.argv[1])
    clean(meta)
    pilot = sys.argv[2]=="pilot"
    selected = [p["id"] for p in cfg["pairs"][::3]] if pilot else json.loads((root/"budget.json").read_text())["pairs"]
    for p in cfg["pairs"]:
        if p["id"] in selected:
            for v in ("control","injection"):
                for state in ("temporary","permanent"):
                    episode(meta,p,v,1,state)
