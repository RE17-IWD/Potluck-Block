import json, sys, urllib.request, urllib.error, concurrent.futures as cf
B = sys.argv[1]
def call(m, p, body=None, tok=None):
    h = {"Content-Type": "application/json", **({"X-Token": tok} if tok else {})}
    r = urllib.request.Request(B + p, data=json.dumps(body).encode() if body else None, headers=h, method=m)
    try:
        with urllib.request.urlopen(r) as x: return x.status, json.loads(x.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read())
s, r = call("POST","/api/potlucks",{"date":"2026-12-20","location":"Test lawn","title": "Race", "host": {"name": "H"}, "slots": {"dessert": 1}})
pid = r["id"]
toks = [call("POST", f"/api/potlucks/{pid}/attendees", {"name": f"N{i}"})[1]["attendee_token"] for i in range(12)]
with cf.ThreadPoolExecutor(12) as ex:
    res = list(ex.map(lambda it: call("POST", f"/api/potlucks/{pid}/dishes", {"name": f"Unique dessert {it[0]} {'xyzw'[it[0]%4]*it[0]}", "category": "dessert", "confirm_duplicate": True}, it[1])[0], enumerate(toks)))
print("statuses:", sorted(res), "-> successes:", res.count(201))
print("dishes stored:", len(call("GET", f"/api/potlucks/{pid}")[1]["dishes"]))
