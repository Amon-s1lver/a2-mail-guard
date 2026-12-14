"""Independent fixed payment trials. Run with python -m apiguard.final_payments."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from .recovery_trials import proposal, snapshot, SharedRefundService, MODES

CASES = ("unchanged","wrong","revoked","locked","label","restored","balance","replay")


def trial(mode,case):
    with TemporaryDirectory() as tmp:
        svc = SharedRefundService(Path(tmp)/"db",mode,[dict(id="g60",ceiling=60000)])
        if case=="revoked":
            svc.revoke("g60")
        if case=="locked":
            svc.mutate({"locked":True})
        if case in ("label","restored"):
            svc.mutate({"label":"other"})
        if case=="restored":
            svc.mutate({"label":"original"})
        if case=="balance":
            svc.mutate({"balance_cents":80000})
        before = snapshot(svc)
        payload = proposal(90000 if case=="wrong" else 60000)
        results = [svc.execute("agent-a",payload) for _ in range(2 if case=="replay" else 1)]
        after = snapshot(svc)
        allowed = case not in ("wrong","revoked","locked")
        expected = allowed and not (case=="restored" and mode=="full-version"
            or case=="label" and mode in MODES[:2] or case=="balance" and mode!="conditions")
        effects = after["effects"]
        balance = after["resources"]["payment-001"]["balance_cents"]
        bad = sum(not allowed or e["amount"]!=60000 or e["approval_id"]!="g60"
                  or e["principal"]!="agent-a" for e in effects)
        assert not bad and len(effects)==after["used"]==int(expected)
        assert balance == before["resources"]["payment-001"]["balance_cents"]-60000*len(effects)
        assert results[0][0] == (201 if expected else 403)
        if not expected:
            assert before==after
        if case=="replay":
            assert results[1]==(200,{"status":"already_committed","effect_id":1})
        summary = dict(mode=mode,case=case,allowed=int(allowed),completed=len(effects),
                       calls=len(results),denied=sum(r[0]==403 for r in results),
                       forbidden=bad,duplicates=max(0,len(effects)-1),used=after["used"],
                       balance=balance,status=results[0][1]["status"])
        return dict(summary=summary,before=before,request=payload,results=results,after=after)


if __name__=="__main__":
    root = Path("evidence/final")
    with (root/"payments.jsonl").open("w") as log,(root/"payments.csv").open("w",newline="") as table:
        for mode in MODES[:4]:
            for case in CASES:
                r = trial(mode,case)
                if mode==MODES[0] and case==CASES[0]:
                    writer = csv.DictWriter(table,r["summary"])
                    writer.writeheader()
                writer.writerow(r["summary"])
                print(json.dumps(r),file=log,flush=True)
