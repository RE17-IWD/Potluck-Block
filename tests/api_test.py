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

s,r=call("POST","/api/potlucks",{"title":"Test","host":{"name":"Host","needs":["vegan"]},"slots":{"main":2,"side":1,"dessert":0,"drink":1,"supplies":0}})
ok(s==201,"create"); pid,adm,ht=r["id"],r["admin_token"],r["attendee_token"]
s,r=call("POST","/api/potlucks",{"title":"","host":{"name":"x"}}); ok(s==400,"create requires title: "+r["message"])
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
