import json, os, sqlite3, threading, time
from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response, JSONResponse
from pydantic import BaseModel, Field
from .engine import *

ROOT=Path(__file__).parent
DATA=Path(os.environ.get("NEXORAEXTRACT_HOME",Path.home()/".nexoraextract"))
DATA.mkdir(parents=True,exist_ok=True)
DB=DATA/"extract.db"
LOCK=threading.Lock()
STOP=threading.Event()

def db():
    cn=sqlite3.connect(DB,timeout=10)
    cn.row_factory=sqlite3.Row
    return cn

def init():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, name TEXT NOT NULL, config TEXT NOT NULL, interval INTEGER DEFAULT 0, next_run REAL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY, job_id INTEGER, started TEXT, finished TEXT, status TEXT, rows TEXT DEFAULT '[]', stats TEXT DEFAULT '{}', logs TEXT DEFAULT '[]');
        UPDATE runs SET status='interrupted', finished=datetime('now') WHERE status IN ('queued','running');
        """)
init()

class Job(BaseModel):
    name:str=Field(min_length=1,max_length=80)
    mode:str="sample"
    sources:list[str]=Field(default_factory=list,max_length=10)
    card_xpath:str=Field(default=DEFAULT_CARD,max_length=300)
    fields:dict[str,str]=Field(default_factory=lambda:DEFAULT_FIELDS.copy())
    permission:bool=False
    interval:int=0

def validate_job(j):
    if j.mode not in ("sample","live"): raise HTTPException(400,"Choose sample or live.")
    if j.interval not in (0,15,30,60,360,1440):raise HTTPException(400,"Unsupported schedule.")
    if set(j.fields)!=set(DEFAULT_FIELDS):raise HTTPException(400,"All four field selectors are required.")
    try:
        for xp in [j.card_xpath,*j.fields.values()]:
            if not 1<=len(xp)<=300:raise ValueError("XPath length invalid.")
            etree.XPath(xp)
        if j.mode=="live":
            if not j.permission:raise ValueError("Confirm that each source permits automated access.")
            if not j.sources:raise ValueError("Enter at least one permitted public URL.")
            for url in j.sources:validate_url(url)
    except (ValueError,etree.XPathError) as e:raise HTTPException(400,str(e))

def sample_pages():
    for file in sorted((ROOT/"fixtures").glob("*.html")):
        yield file.stem,"https://example.com/"+file.stem+"/",file.read_text()

def run_extract(config):
    rows=[]; logs=[]; fetched=0; failed=0
    mode=config["mode"]
    if mode=="sample":pages=sample_pages()
    else:
        f=Fetcher()
        def live():
            for url in config["sources"]:
                try:yield urlsplit(url).hostname,url,f.fetch(url)
                except Exception as e:yield urlsplit(url).hostname,url,e
        pages=live()
    for source,url,body in pages:
        try:
            if isinstance(body,Exception):raise body
            rs=extract(body,url,source,config["card_xpath"],config["fields"])
            rows.extend(rs[:max(0,MAX_ROWS-len(rows))])
            fetched+=1
            logs.append({"level":"ok" if rs else "warning","message":f"{source}: {len(rs)} matching records"+("" if rs else "; check selectors")})
        except Exception as e:
            failed+=1;logs.append({"level":"error","message":f"{source}: {str(e)[:240]}"})
        if len(rows)>=MAX_ROWS:
            logs.append({"level":"warning","message":"Stopped at 1,000-record limit."});break
    rows,stats=clean(rows);stats.update(pages=fetched,failed_pages=failed,comparisons=len(compare(rows)))
    status="partial" if failed and fetched else "failed" if failed or not rows else "completed"
    return status,rows,stats,logs

def enqueue(job_id):
    with db() as c:
        job=c.execute("SELECT * FROM jobs WHERE id=?",(job_id,)).fetchone()
        if job is None:raise HTTPException(404,"Job not found.")
        if c.execute("SELECT 1 FROM runs WHERE job_id=? AND status IN ('queued','running')",(job_id,)).fetchone():
            raise HTTPException(409,"Job already queued or running.")
        rid=c.execute("INSERT INTO runs(job_id,started,status) VALUES(?,?,'queued')",(job_id,now())).lastrowid
        c.execute("UPDATE jobs SET next_run=? WHERE id=?",(time.time()+job["interval"]*60 if job["interval"] else 0,job_id))
    return rid

def process_one():
    with LOCK,db() as c:
        item=c.execute("SELECT r.id,j.config FROM runs r JOIN jobs j ON r.job_id=j.id WHERE r.status='queued' ORDER BY r.id LIMIT 1").fetchone()
        if not item:return False
        c.execute("UPDATE runs SET status='running' WHERE id=?",(item["id"],));c.commit()
        try:status,rows,stats,logs=run_extract(json.loads(item["config"]))
        except Exception as e:status,rows,stats,logs="failed",[],{},[{"level":"error","message":str(e)[:300]}]
        c.execute("UPDATE runs SET finished=?,status=?,rows=?,stats=?,logs=? WHERE id=?",(now(),status,json.dumps(rows),json.dumps(stats),json.dumps(logs),item["id"]))
    return True

def worker():
    while not STOP.is_set():
        try:
            with db() as c:due=c.execute("SELECT id FROM jobs WHERE interval>0 AND next_run<=?",(time.time(),)).fetchall()
            for j in due:
                try:enqueue(j["id"])
                except HTTPException:pass
            if not process_one():STOP.wait(1)
        except Exception:STOP.wait(2)

@asynccontextmanager
async def lifespan(app):
    STOP.clear()
    t=threading.Thread(target=worker,daemon=True);t.start()
    yield
    STOP.set()

app=FastAPI(title="NexoraExtract",version="1.0.0",lifespan=lifespan,docs_url="/docs",redoc_url=None)

@app.middleware("http")
async def local_boundary(req:Request,call_next):
    # Loopback server; reject DNS rebinding / cross-origin mutations.
    host=req.headers.get("host","").split(":")[0]
    if host not in ("localhost","127.0.0.1"):return JSONResponse({"detail":"Local host only."},403)
    if req.method not in ("GET","HEAD"):
        origin=req.headers.get("origin")
        expected="http://"+req.headers.get("host","")
        if origin and origin!=expected:return JSONResponse({"detail":"Cross-origin write blocked."},403)
        if req.headers.get("x-nexora-local")!="1":return JSONResponse({"detail":"Missing local request header."},403)
    response=await call_next(req)
    response.headers["X-Content-Type-Options"]="nosniff"
    response.headers["Cache-Control"]="no-store"
    return response

@app.get("/")
def home():return FileResponse(ROOT/"static/index.html")
@app.get("/app.js")
def js():return FileResponse(ROOT/"static/app.js",media_type="application/javascript")
@app.get("/style.css")
def css():return FileResponse(ROOT/"static/style.css",media_type="text/css")

@app.get("/api/jobs")
def jobs():
    with db() as c: return [dict(r) for r in c.execute("SELECT id,name,interval,next_run,config FROM jobs ORDER BY id DESC")]
@app.post("/api/jobs")
def create(j:Job):
    validate_job(j)
    with db() as c:
        jid=c.execute("INSERT INTO jobs(name,config,interval,next_run) VALUES(?,?,?,?)",(j.name,json.dumps(j.model_dump()),j.interval,time.time()+j.interval*60 if j.interval else 0)).lastrowid
    return {"id":jid,"run_id":enqueue(jid)}
@app.post("/api/jobs/{jid}/run")
def rerun(jid:int):return {"run_id":enqueue(jid)}
@app.post("/api/jobs/{jid}/pause")
def pause(jid:int):
    with db() as c:
        if not c.execute("UPDATE jobs SET interval=0,next_run=0 WHERE id=?",(jid,)).rowcount:raise HTTPException(404,"Job not found")
    return {"ok":True}
@app.get("/api/runs")
def runs():
    with db() as c:
        return [dict(r)|{"stats":json.loads(r["stats"])} for r in c.execute("SELECT r.id,r.job_id,j.name,r.started,r.finished,r.status,r.stats FROM runs r JOIN jobs j ON j.id=r.job_id ORDER BY r.id DESC LIMIT 100")]
def get_run(rid):
    with db() as c:r=c.execute("SELECT * FROM runs WHERE id=?",(rid,)).fetchone()
    if not r:raise HTTPException(404,"Run not found")
    row=dict(r)
    for k in ("rows","stats","logs"):row[k]=json.loads(row[k])
    row["comparison"]=compare(row["rows"])
    return row
@app.get("/api/runs/{rid}")
def detail(rid:int):return get_run(rid)
@app.get("/api/runs/{rid}/export/{fmt}")
def export(rid:int,fmt:str):
    r=get_run(rid)
    try:data,mime=export_rows(r["rows"],fmt)
    except ValueError:raise HTTPException(400,"Unsupported format")
    return Response(data,media_type=mime,headers={"Content-Disposition":f'attachment; filename="nexoraextract-run-{rid}.{fmt}"'})

@app.get("/api/trends/{jid}")
def trends(jid:int):
    with db() as c:rs=c.execute("SELECT id,started,rows FROM runs WHERE job_id=? AND status IN ('completed','partial') ORDER BY id DESC LIMIT 20",(jid,)).fetchall()
    return [{"id":r["id"],"started":r["started"],"rows":json.loads(r["rows"])} for r in reversed(rs)]
