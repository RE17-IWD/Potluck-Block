import json, urllib.request, urllib.error
import os
B=os.environ.get("BASE", "http://localhost:8000")
def call(m, path, body=None, tok=None, adm=None):
    h={"Content-Type":"application/json"}
    if tok: h["X-Token"]=tok
    if adm: h["X-Admin-Token"]=adm
    r=urllib.request.Request(B+path, data=json.dumps(body).encode() if body is not None else None, headers=h, method=m)
    try:
        with urllib.request.urlopen(r) as resp: return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read())
ok=lambda c,msg: print(("PASS " if c else "FAIL ")+msg)

s,r=call("POST","/api/potlucks",{"date":"2026-12-20","location":"Test lawn","title":"Test","host":{"name":"Host","needs":["vegan"]},"slots":{"main":2,"side":1,"dessert":0,"drink":1,"supplies":0}})
ok(s==201,"create"); pid,adm,ht=r["id"],r["admin_token"],r["attendee_token"]
s,r=call("POST","/api/potlucks",{"date":"2026-12-20","location":"Test lawn","title":"","host":{"name":"x"}}); ok(s==400,"create requires title: "+r["message"])
s,r=call("GET",f"/api/potlucks/{pid}",tok=ht,adm=adm); ok(s==200 and r["is_admin"] and r["me"]["name"]=="Host","get as host")
ok("admin_token" not in json.dumps(r["potluck"]) ,"admin token not leaked")
ok(r["summary"]["coverage"][0]["status"]=="gap","vegan host shows gap")
ok(r["summary"]["suggestions"][0]["text"]=="A vegan main", "suggests vegan main: "+r["summary"]["suggestions"][0]["text"])
s,r=call("POST",f"/api/potlucks/{pid}/attendees",{"name":"Ann","party_size":3,"needs":["gluten-free","bogus"]}); ok(s==201,"join"); at=r["attendee_token"]
s,r=call("POST",f"/api/potlucks/{pid}/dishes",{"name":"Mac n cheese","category":"main"}); ok(s==403,"dish without token rejected")
s,r=call("POST",f"/api/potlucks/{pid}/dishes",{"name":"Mac n cheese","category":"main","diet":["vegetarian"],"serves":10},tok=at); ok(s==201,"add dish"); d1=r["id"]
s,r=call("GET",f"/api/potlucks/{pid}/similar?name=baked%20mac%20%26%20cheese"); ok(s==200 and r["matches"],"similar endpoint finds dup")
s,r=call("POST",f"/api/potlucks/{pid}/dishes",{"name":"Baked Mac & Cheese","category":"main"},tok=ht); ok(s==409 and r["error"]=="similar","duplicate flagged: "+r["message"])
s,r=call("POST",f"/api/potlucks/{pid}/dishes",{"name":"Tofu curry","category":"main","diet":["vegan","gluten-free"],"serves":8},tok=ht); ok(s==201,"second main")
s,r=call("POST",f"/api/potlucks/{pid}/dishes",{"name":"Pizza","category":"main"},tok=at); ok(s==409 and r["error"]=="full","full course blocked: "+r["message"])
s,r=call("POST",f"/api/potlucks/{pid}/dishes",{"name":"Cake","category":"dessert"},tok=at); ok(s==409 and r["error"]=="full","zero-slot course blocked")
s,r=call("GET",f"/api/potlucks/{pid}",tok=at); sm=r["summary"]
ok(sm["people"]==4 and sm["servings"]==18,f"people/servings {sm['people']}/{sm['servings']}")
cov={tuple(c["needs"]):c for c in sm["coverage"]}
ok(cov[("vegan",)]["mains"]==1 and cov[("gluten-free",)]["mains"]==1,"vegan dish satisfies vegan + GF")
ok(r["me"]["needs"]==["gluten-free"],"bogus diet stripped")
ok([d["mine"] for d in r["dishes"]]==[True,False],"mine flag")
s,r=call("DELETE",f"/api/potlucks/{pid}/dishes/{d1}",tok=ht); ok(s==403,"host attendee token can't delete others' dish w/o admin")
s,r=call("PATCH",f"/api/potlucks/{pid}",{"slots":{"main":5}},tok=at); ok(s==403,"non-host can't edit")
s,r=call("PATCH",f"/api/potlucks/{pid}",{"slots":{"main":3,"side":2,"dessert":2,"drink":1,"supplies":1}},adm=adm); ok(s==200 and r["potluck"]["slots"]["main"]==3,"host edits slots")
s,r=call("DELETE",f"/api/potlucks/{pid}/dishes/{d1}",adm=adm); ok(s==200,"host removes dish")
s,r=call("PATCH",f"/api/potlucks/{pid}/me",{"party_size":2},tok=at); ok(s==200,"edit me")
s,r=call("DELETE",f"/api/potlucks/{pid}/me",tok=at); ok(s==200,"leave")
s,r=call("GET",f"/api/potlucks/{pid}"); ok(len(r["attendees"])==1,"attendee gone")
s,r=call("GET","/api/potlucks/nope"); ok(s==404,"404 unknown potluck")
s,r=call("PUT",f"/api/potlucks/{pid}"); ok(s==405,"405 wrong method")
# XSS-ish input stored raw, returned raw (escaped client-side)
s,r=call("POST",f"/api/potlucks/{pid}/dishes",{"name":"<img src=x onerror=alert(1)>","category":"side"},tok=ht); ok(s==201,"html-ish name accepted (escaped in UI)")
for p in ["/","/p/"+pid,"/p/"+pid+"/flyer","/static/app.js","/static/../app.py","/favicon.ico"]:
    try: st=urllib.request.urlopen(B+p).status
    except urllib.error.HTTPError as e: st=e.code
    print("   ",st,p)

# ---- hardening checks (added after the security review) ----
s,r=call("POST","/api/potlucks",{"date":"2026-12-20","location":"Test lawn","title":"Caps","host":{"name":"Host"},"slots":{"main":10,"side":10}})
pid2,adm2,ht2=r["id"],r["admin_token"],r["attendee_token"]
ok(all(c in "abcdefghjkmnpqrstuvwxyz23456789" for c in pid2) and len(pid2)==10,"easy-to-type potluck id: "+pid2)
s,r=call("POST",f"/api/potlucks/{pid2}/attendees",{"name":"Ry​an‮","unit":"4A","party_size":3,"needs":["halal"]}); g=r["attendee_token"]; gid=r["attendee_id"]
s,r=call("GET",f"/api/potlucks/{pid2}",tok=g)
ok([a["name"] for a in r["attendees"]]==["Host","Ryan"],"invisible characters stripped from names")
ok(all("unit" not in a and "party_size" not in a for a in r["attendees"]),"neighbors can't see units/group sizes")
ok(all("households" not in c and "people" not in c for c in r["summary"]["coverage"]),"neighbors can't see need counts")
ok(r["me"]["unit"]=="4A" and r["me"]["party_size"]==3,"you can still see your own info")
s,r=call("GET",f"/api/potlucks/{pid2}",adm=adm2)
ok(any(a.get("unit")=="4A" for a in r["attendees"]) and r["summary"]["coverage"][0].get("households")==1,"host sees units and counts")
ok([a["is_host"] for a in r["attendees"]]==[True,False],"host is marked")
codes=[call("POST",f"/api/potlucks/{pid2}/dishes",{"name":f"Dish number {i} {'abcd'[i]*5}","category":"main","confirm_duplicate":True},tok=g)[0] for i in range(4)]
ok(codes==[201,201,201,409],f"max 3 dishes per person: {codes}")
s,r=call("DELETE",f"/api/potlucks/{pid2}/attendees/{gid}",tok=g); ok(s==403,"neighbor can't remove guests")
s,r=call("GET",f"/api/potlucks/{pid2}",adm=adm2); hid=[a["id"] for a in r["attendees"] if a["is_host"]][0]
s,r=call("DELETE",f"/api/potlucks/{pid2}/attendees/{hid}",adm=adm2); ok(s==404,"host entry can't be removed")
s,r=call("DELETE",f"/api/potlucks/{pid2}/attendees/{gid}",adm=adm2); ok(s==200,"host removes a guest")
s,r=call("GET",f"/api/potlucks/{pid2}",adm=adm2); ok(len(r["dishes"])==0 and len(r["attendees"])==1,"their dishes went with them")
s,r=call("POST",f"/api/potlucks/{pid2}/attendees",{"name":"Big","party_size":1e400}); ok(s==400,"huge number -> 400, not 500")
s,r=call("POST",f"/api/potlucks/{pid2}/attendees",{"name":"Bool","party_size":True}); ok(s==400,"boolean number -> 400")
s,r=call("GET",f"/api/potlucks/{pid2}",tok="x'; drop table potlucks;--"); ok(s==200 and r["me"] is None,"malformed token ignored")
req=urllib.request.Request(B+"/api/potlucks",data=b'{"title":"x","host":{"name":"y"}}',headers={"Content-Type":"text/plain"},method="POST")
try: st=urllib.request.urlopen(req).status
except urllib.error.HTTPError as e: st=e.code
ok(st==415,"non-JSON POST rejected (blocks cross-site form posts)")
req=urllib.request.Request(B+"/api/potlucks",data=b"["*20000,headers={"Content-Type":"application/json"},method="POST")
try: st=urllib.request.urlopen(req).status
except urllib.error.HTTPError as e: st=e.code
ok(st==400,"deeply nested JSON -> 400")


# ---- QA round 2 ----
def mk(**kw):
    body={"title":"QA2","date":"2026-12-20","location":"Lawn","host":{"name":"Host"},"slots":{"main":2,"side":2,"dessert":0,"supplies":2}}; body.update(kw)
    return call("POST","/api/potlucks",body)
s,r=mk(date="2026-02-31"); ok(s==400,"impossible date rejected: "+r.get("message",""))
s,r=mk(date="1999-01-01"); ok(s==400,"past date rejected")
s,r=mk(location=""); ok(s==400,"location required on create")
s,r=mk(tz="America/Los_Angeles"); p3,a3,h3=r["id"],r["admin_token"],r["attendee_token"]
s,r=call("GET",f"/api/potlucks/{p3}"); ok(r["potluck"]["tz"]=="America/Los_Angeles" and r["potluck"]["is_past"] is False,"time zone stored, not past")
s,r=call("PATCH",f"/api/potlucks/{p3}",{"location":""},adm=a3); ok(s==400,"location can't be blanked")
s,r=call("POST",f"/api/potlucks/{p3}/attendees",{"name":"Alice","party_size":20,"needs":["gluten-free","dairy-free"]}); al=r["attendee_token"]
s,r=call("POST",f"/api/potlucks/{p3}/attendees",{"name":"alice"}); ok(s==409 and r["error"]=="name_taken","duplicate name blocked: "+r.get("message",""))
s,r=call("POST",f"/api/potlucks/{p3}/attendees",{"name":"Bea","needs":["halal"],"needs_private":True}); bea=r["attendee_token"]
s,r=call("GET",f"/api/potlucks/{p3}",tok=al)
ok(r["me"]["party_size"]==12,"group size capped at 12")
needs=[tuple(c["needs"]) for c in r["summary"]["coverage"]]
ok(("dairy-free","gluten-free") not in needs and ("gluten-free",) in needs and ("dairy-free",) in needs,"neighbors see single diets, not combinations")
ok(("halal",) not in needs,"host-only needs hidden from neighbors")
s,r=call("GET",f"/api/potlucks/{p3}",adm=a3); hneeds=[tuple(c["needs"]) for c in r["summary"]["coverage"]]
ok(("dairy-free","gluten-free") in hneeds and ("halal",) in hneeds,"host sees combinations and host-only needs")
for name,diet,contains in [("Bacon dip",["vegetarian"],"bacon"),("Pork buns",["halal"],""),("Wine-braised beef",["halal"],""),("Chicken curry",["vegan"],""),("Walnut salad",["nut-free"],"")]:
    s,r=call("POST",f"/api/potlucks/{p3}/dishes",{"name":name,"category":"main","diet":diet,"contains":contains},tok=al); ok(s==400 and r["error"]=="conflict",f"conflict caught: {name} / {diet[0]}")
s,r=call("POST",f"/api/potlucks/{p3}/dishes",{"name":"Vegan cheese board","category":"side","diet":["vegan"]},tok=al); ok(s==201,"vegan cheese allowed")
s,r=call("POST",f"/api/potlucks/{p3}/dishes",{"name":"Cake","category":"dessert"},tok=al); ok(s==409 and "isn't collecting" in r["message"],"0-spot course wording: "+r["message"])
call("POST",f"/api/potlucks/{p3}/dishes",{"name":"Paper plates, cups & napkins","category":"supplies"},tok=bea)
s,r=call("POST",f"/api/potlucks/{p3}/dishes",{"name":"Napkins","category":"supplies"},tok=al); ok(s==409 and r["error"]=="similar","supplies overlap flagged")
call("POST",f"/api/potlucks/{p3}/dishes",{"name":"Tofu bowls","category":"side","diet":["vegan"]},tok=bea)
s,r=call("POST",f"/api/potlucks/{p3}/dishes",{"name":"Salad side","category":"side","confirm_duplicate":True},tok=al); ok(s==409 and r["error"]=="full","full course reported before duplicate prompt")
s,r=call("DELETE",f"/api/potlucks/{p3}",adm="x"*24); ok(s==403,"only host can delete")
s,r=call("DELETE",f"/api/potlucks/{p3}",adm=a3); ok(s==200,"host deletes potluck")
s,r=call("GET",f"/api/potlucks/{p3}"); ok(s==404,"deleted potluck is gone")
