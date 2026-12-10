import logging
import asyncio
from db_store import save_inspection, load_recent
import os, secrets, time, threading, json, base64
from pathlib import Path
from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field
from typing import Literal

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
security = HTTPBasic()
lock = threading.Lock()
config_file = Path(os.environ["MONITOR_SETTINGS_PATH"])
settings = {'expected': 1, 'mode': 'adaptive', 'paused': False}
if config_file.exists():
    settings.update(json.loads(config_file.read_text()))
state = {'frame': b'', 'inspected': b'', 'result': {}, 'history': [], 'last_seen': 0, 'camera_age_s': None}

class Settings(BaseModel):
    expected: int = Field(ge=1, le=100)
    mode: Literal['edge','cloud','adaptive']
    paused: bool = False

def user(creds: HTTPBasicCredentials = Depends(security)):
    name = creds.username
    if name in ('operator', 'viewer'):
        if secrets.compare_digest(creds.password.encode(), os.environ[name.upper()+'_PASSWORD'].encode()):
            return name
    raise HTTPException(401, 'Invalid credentials', headers={'WWW-Authenticate':'Basic realm="Industrial Monitor"'})

def device(request: Request):
    supplied = request.headers.get('authorization', '')
    if not secrets.compare_digest(supplied.encode(), ('Bearer '+os.environ['DEVICE_TOKEN']).encode()):
        raise HTTPException(401, 'Invalid device token')

def jpg(value):
    if not value: return b''
    if not isinstance(value, str) or len(value)>700000: raise HTTPException(400,'Invalid image size')
    try: data=base64.b64decode(value, validate=True)
    except Exception: raise HTTPException(400,'Invalid image data')
    if not data.startswith(b'\xff\xd8'): raise HTTPException(400,'Not a JPEG')
    return data


db_logger = logging.getLogger("uvicorn.error")
last_saved_batch = None

@app.on_event("startup")
def restore_history():
    try:
        history = load_recent()
        with lock:
            state["history"] = history
        db_logger.info(
            "Database history restored: %d records",
            len(history)
        )
    except Exception as exc:
        db_logger.warning(
            "Database restore failed: %s",
            type(exc).__name__
        )

@app.post('/monitor/device/update', dependencies=[Depends(device)])
async def update(request: Request):
    raw=await request.body()
    if len(raw)>1600000: raise HTTPException(413,'Payload too large')
    data=json.loads(raw)
    frame=jpg(data.get('frame')); inspected=jpg(data.get('inspected'))
    result=data.get('result')
    global last_saved_batch

    if isinstance(result, dict) and result.get('batch_id'):
        batch_id = result['batch_id']

        if batch_id != last_saved_batch:
            try:
                await asyncio.to_thread(save_inspection, result)
                last_saved_batch = batch_id

            except Exception as exc:
                db_logger.warning(
                    "Database insert failed: %s",
                    type(exc).__name__
                )

    with lock:
        if frame: state['frame']=frame
        state['camera_age_s']=data.get('camera_age_s')
        if isinstance(result,dict) and result.get('batch_id') and result.get('batch_id') != state['result'].get('batch_id'):
            state['result']=result
            if inspected: state['inspected']=inspected
            state['history']=( [result]+state['history'])[:100]
        state['last_seen']=time.time()
        return dict(settings)

@app.get('/monitor/state')
def get_state(role=Depends(user)):
    with lock:
        age=time.time()-state['last_seen'] if state['last_seen'] else None
        return {'settings':dict(settings),'role':role,'online':age is not None and age<5,'age_s':age,'camera_age_s':state['camera_age_s'],'result':state['result'],'history':state['history']}

@app.post('/monitor/settings')
def set_settings(value:Settings, role=Depends(user)):
    if role!='operator': raise HTTPException(403,'Viewer is read-only')
    with lock:
        settings.update(value.model_dump())
        temp=config_file.with_suffix('.tmp'); temp.write_text(json.dumps(settings)); temp.replace(config_file)
        return dict(settings)

@app.get('/monitor/{kind}.jpg')
def frame(kind:str, role=Depends(user)):
    if kind not in ('frame','inspected'): raise HTTPException(404)
    with lock: data=state[kind]
    if not data: raise HTTPException(404,'No frame yet')
    return Response(data, media_type='image/jpeg', headers={'Cache-Control':'no-store'})

@app.get('/monitor', response_class=HTMLResponse)
@app.get('/monitor/', response_class=HTMLResponse)
def index(role=Depends(user)):
    return HTMLResponse(HTML,headers={'Cache-Control':'no-store','X-Frame-Options':'DENY','X-Content-Type-Options':'nosniff'})

HTML=r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Industrial Batch Verification</title>
<style>
:root{--ink:#19231e;--muted:#626e66;--line:#dce5dd;--green:#286246;--sage:#dcebe1;--blue:#426a91;--purple:#95734d;--paper:#fff;--soft:#f5f8f5}
*{box-sizing:border-box}body{margin:0;background:#f8faf8;color:var(--ink);font:14px/1.45 Arial,sans-serif}main{width:min(1250px,calc(100% - 36px));margin:0 auto;padding:16px 0 30px}header{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:0 0 14px;border-bottom:1px solid var(--line);margin-bottom:16px}h1{font-size:19px;margin:0;letter-spacing:-.025em}h2{font-size:15px;margin:0 0 12px}h3{font-size:14px;margin:0 0 10px}small,.muted{color:var(--muted);font-size:12px}.status{font-size:12px;font-weight:bold}.live{color:var(--green)}.bad{color:#a42c3a}.warn{color:#8a5c1f}.grid{display:grid;gap:14px;margin-bottom:14px}.camera-grid{grid-template-columns:1fr 1fr}.three{grid-template-columns:repeat(3,minmax(0,1fr))}.two{grid-template-columns:repeat(2,minmax(0,1fr))}.panel{background:white;border:1px solid var(--line);padding:15px;border-radius:7px;min-width:0}.panel img{display:block;width:100%;aspect-ratio:16/10;object-fit:contain;background:#edf2ed;border-radius:4px;margin-bottom:8px}.section-title{display:flex;justify-content:space-between;align-items:baseline;gap:12px;margin:23px 0 10px}.section-title h2{font-size:20px;margin:0}.panel label{display:block;font-size:13px;font-weight:bold;margin:0 0 10px}input,select,button{font:inherit}input[type=number],select{display:block;width:100%;margin-top:5px;padding:9px;border:1px solid #b6c2b9;background:white;border-radius:4px;color:var(--ink)}input[type=checkbox]{accent-color:var(--green)}button{background:#151a17;color:white;border:0;border-radius:4px;padding:10px 16px;font-weight:bold;cursor:pointer}button:disabled,input:disabled,select:disabled{opacity:.55;cursor:not-allowed}button:focus-visible,input:focus-visible,select:focus-visible{outline:3px solid #87ae94;outline-offset:2px}#decision{font-size:30px;display:block;line-height:1.2;overflow-wrap:anywhere}#counts{font-weight:bold}#details p,#metrics p{border-bottom:1px solid #edf0ed;padding:4px 0;overflow-wrap:anywhere}#message{font-size:12px;min-height:16px}#active{display:block;padding:8px;background:var(--soft)}.kpis{grid-template-columns:repeat(4,minmax(0,1fr))}.kpi{padding:14px;background:white;border:1px solid var(--line);border-radius:7px}.kpi strong{display:block;font-size:25px;line-height:1.25;margin-top:5px;font-variant-numeric:tabular-nums}.bars{min-height:120px}.bar-row{display:grid;grid-template-columns:minmax(82px,1fr) 2fr 35px;gap:9px;align-items:center;margin:12px 0;font-size:12px}.track{height:13px;background:#eef2ee;border-radius:3px;overflow:hidden}.fill{height:100%;border-radius:3px;transition:width .2s}.num{text-align:right;font-weight:bold;font-variant-numeric:tabular-nums}.legend{display:flex;gap:15px;flex-wrap:wrap;margin:4px 0 12px;color:var(--muted);font-size:12px}.dot{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px}.plot{width:100%;height:auto;display:block}.plot text{font:11px Arial,sans-serif;fill:var(--muted)}.scroll{overflow:auto}table{width:100%;border-collapse:collapse;min-width:650px;font-size:12px}th,td{text-align:left;padding:9px;border-bottom:1px solid var(--line)}th{background:var(--soft)}footer{color:var(--muted);font-size:12px;padding-top:12px;border-top:1px solid var(--line)}@media(max-width:850px){.three{grid-template-columns:1fr 1fr}.kpis{grid-template-columns:1fr 1fr}}@media(max-width:600px){main{width:calc(100% - 24px)}.camera-grid,.three,.two{grid-template-columns:1fr}h1{font-size:16px}.section-title{display:block}.kpi strong{font-size:21px}}
</style></head><body><main>
<header><h1>Industrial Batch Verification</h1><div><small>Station 01 &nbsp;|&nbsp; </small><b id="online" class="status">Connecting...</b></div></header>
<div class="grid camera-grid"><section class="panel"><h2>Live camera</h2><img id="camera" alt="Waiting for camera"><small id="fresh"></small></section><section class="panel"><h2>Last inspected frame</h2><img id="inspected" alt="Waiting for inspection"><small id="timestamp"></small></section></div>
<div class="grid three"><section class="panel"><h2>Inspection controls</h2><form id="controls"><label>Expected product count<input id="expected" type="number" min="1" max="100" required value="1"></label><label>Processing mode<select id="mode"><option value="adaptive">Adaptive</option><option value="edge">Edge only</option><option value="cloud">Cloud only</option></select></label><label><input id="paused" type="checkbox"> Pause inspections</label><button id="apply" type="submit">Apply settings</button></form><p id="message" role="status"></p><small id="active"></small></section><section class="panel"><h2>Last verification</h2><strong id="decision">--</strong><p id="counts"></p><div id="details"></div></section><section class="panel"><h2>Edge resources &amp; performance</h2><div id="metrics"></div><small>Resources sampled before inference.</small></section></div>
<div class="section-title"><h2>Live analytics</h2><small id="scope">Waiting for inspection history...</small></div>
<div class="grid kpis"><div class="kpi"><small>Recorded inspections</small><strong id="k-total">0</strong></div><div class="kpi"><small>Mean end-to-end latency</small><strong id="k-latency">--</strong></div><div class="kpi"><small>Processing budget met</small><strong id="k-budget">--</strong></div><div class="kpi"><small>Cloud attempted</small><strong id="k-cloud">--</strong></div></div>
<div class="grid two"><section class="panel"><h3>Processing distribution</h3><div id="routes" class="bars"></div><small>Successful inference locations; fallback counts as edge if only edge completed.</small></section><section class="panel"><h3>Cloud backend selection</h3><div id="servers" class="bars"></div><small>Completed cloud responses only; not a measure of CPU load.</small></section></div>
<div class="grid two"><section class="panel"><h3>Latency over inspections (ms)</h3><div class="legend"><span><i class="dot" style="background:#286246"></i>End-to-end</span><span><i class="dot" style="background:#426a91"></i>Processing</span><span><i class="dot" style="background:#95734d"></i>7,000 ms processing target</span></div><div id="latency-plot"></div><small>Oldest to newest; includes all selected processing modes.</small></section><section class="panel"><h3>Edge resource utilization (%)</h3><div class="legend"><span><i class="dot" style="background:#286246"></i>CPU</span><span><i class="dot" style="background:#426a91"></i>RAM</span></div><div id="resource-plot"></div><small>Before inference, not peak utilization.</small></section></div>
<div class="grid two"><section class="panel"><h3>Inspection decisions</h3><div id="decisions" class="bars"></div><small>PASS/FAIL reflect batch decisions, not measured model accuracy.</small></section><section class="panel"><h3>Processing deadline</h3><div id="deadlines" class="bars"></div><small>Target: 7,000 ms processing time, excluding image capture.</small></section></div>
<div class="section-title"><h2>Recent inspections</h2><small>Latest 20 received results</small></div><section class="panel scroll"><table><thead><tr><th>Time (UTC)</th><th>Expected</th><th>Detected</th><th>Decision</th><th>Route</th><th>ms</th></tr></thead><tbody id="history"></tbody></table></section><footer>Industrial Batch Verification &nbsp;|&nbsp; Raspberry Pi &bull; Microsoft Azure &bull; Secure HTTPS</footer>
</main>
<script>
const C={edge:'#286246',cloud:'#426a91',both:'#95734d',other:'#929c96',fail:'#a42c3a'};
const finite=v=>typeof v==='number'&&Number.isFinite(v);
function barChart(id,rows){
 const root=$(id), total=rows.reduce((a,r)=>a+r[1],0);root.replaceChildren();
 for(const [label,n,color] of rows){const row=document.createElement('div');row.className='bar-row';const name=document.createElement('span');name.textContent=label;const track=document.createElement('div');track.className='track';const fill=document.createElement('div');fill.className='fill';fill.style.width=(total?100*n/total:0)+'%';fill.style.background=color;track.append(fill);const number=document.createElement('span');number.className='num';number.textContent=n;row.append(name,track,number);root.append(row);}
}
function lineChart(id,rows,series,fixedMax,target){
 const root=$(id);root.replaceChildren();const W=510,H=205,L=48,R=13,T=12,B=29, pw=W-L-R,ph=H-T-B;
 const ns='http://www.w3.org/2000/svg';const el=(name,attrs={},txt)=>{const e=document.createElementNS(ns,name);for(const [k,v] of Object.entries(attrs))e.setAttribute(k,String(v));if(txt!==undefined)e.textContent=txt;return e};
 const svg=el('svg',{viewBox:`0 0 ${W} ${H}`,class:'plot',role:'img','aria-label':id==='latency-plot'?'Inspection latency history':'Edge CPU and RAM history'});root.append(svg);
 if(!rows.length){svg.append(el('text',{x:W/2,y:H/2,'text-anchor':'middle'},'Waiting for inspection results'));return;}
 const data=series.flatMap(s=>rows.map(r=>r[s.key]).filter(finite));const max=fixedMax||Math.max(1000,Math.ceil(Math.max(target||0,...data,0)/1000)*1000);const y=v=>T+ph*(1-v/max);const x=i=>L+(rows.length===1?pw/2:pw*i/(rows.length-1));
 for(let j=0;j<=4;j++){const v=max*j/4, yy=y(v);svg.append(el('line',{x1:L,y1:yy,x2:W-R,y2:yy,stroke:'#e0e7e0'}),el('text',{x:L-6,y:yy+4,'text-anchor':'end'},Math.round(v)));}
 if(target!=null)svg.append(el('line',{x1:L,x2:W-R,y1:y(target),y2:y(target),stroke:C.both,'stroke-width':1.4,'stroke-dasharray':'5 4'}));
 for(const s of series){let segment=[];function flush(){if(segment.length>1)svg.append(el('polyline',{points:segment.map(p=>p.join(',')).join(' '),fill:'none',stroke:s.color,'stroke-width':2,'stroke-linejoin':'round'}));for(const p of segment){if(rows.length<=30||segment.length===1)svg.append(el('circle',{cx:p[0],cy:p[1],r:2.4,fill:s.color}));}segment=[];}
 rows.forEach((r,i)=>{const v=r[s.key];if(finite(v)&&v>=0)segment.push([x(i),y(v)]);else flush();});flush();}
 const labels=rows.length===1?[0]:[0,Math.floor((rows.length-1)/2),rows.length-1];for(const i of new Set(labels))svg.append(el('text',{x:x(i),y:H-8,'text-anchor':i===0&&rows.length>1?'start':i===rows.length-1&&rows.length>1?'end':'middle'},'#'+(i+1)));
}
function drawAnalytics(history){
 const rows=Array.isArray(history)?history.slice(0,100).reverse():[], n=rows.length;
 $('scope').textContent='Latest '+n+' received inspections (up to 100; current service session)';$('k-total').textContent=n;
 const lat=rows.map(r=>r.end_to_end_ms).filter(finite);$('k-latency').textContent=lat.length?(lat.reduce((a,b)=>a+b,0)/lat.length).toFixed(0)+' ms':'--';
 const met=rows.filter(r=>r.budget_met===true).length, missed=rows.filter(r=>r.budget_met===false).length; $('k-budget').textContent=met+missed?Math.round(100*met/(met+missed))+'%':'--';
 const attempts=rows.filter(r=>r.cloud_attempted===true).length, known=rows.filter(r=>typeof r.cloud_attempted==='boolean').length;$('k-cloud').textContent=known?attempts+' / '+known:'--';
 let edge=0,cloud=0,both=0,other=0,v1=0,v2=0,unknown=0;
 for(const r of rows){const e=finite(r.edge_count),c=finite(r.cloud_count);if(e&&c)both++;else if(e)edge++;else if(c)cloud++;else other++;if(c){if(r.server_id==='vm1')v1++;else if(r.server_id==='vm2')v2++;else unknown++;}}
 barChart('routes',[['Edge only',edge,C.edge],['Cloud only',cloud,C.cloud],['Edge + Cloud',both,C.both],['No result',other,C.other]]);
 barChart('servers',[['VM1',v1,C.edge],['VM2',v2,C.cloud],['Other / unknown',unknown,C.other]]);
 barChart('decisions',[['PASS',rows.filter(r=>r.decision==='PASS').length,C.edge],['FAIL',rows.filter(r=>r.decision==='FAIL').length,C.fail],['REVIEW',rows.filter(r=>r.decision==='REVIEW').length,C.both],['ERROR / other',rows.filter(r=>!['PASS','FAIL','REVIEW'].includes(r.decision)).length,C.other]]);
 barChart('deadlines',[['Within target',met,C.edge],['Over target',missed,C.fail],['Unknown',n-met-missed,C.other]]);
 lineChart('latency-plot',rows,[{key:'end_to_end_ms',color:C.edge},{key:'total_ms',color:C.cloud}],null,7000);
 lineChart('resource-plot',rows,[{key:'cpu_percent',color:C.edge},{key:'ram_percent',color:C.cloud}],100,null);
}

const $=id=>document.getElementById(id); let initialized=false; let lastBatch=null; let lastImage=0;
function value(v,s=''){return v==null?'--':String(v)+s}function lines(id,items){$(id).replaceChildren(...items.map(([k,v])=>{const p=document.createElement('p');p.style.margin='7px 0';p.textContent=k+': '+v;return p}))}
async function refresh(){try{const response=await fetch('/monitor/state',{cache:'no-store'});if(!response.ok)throw Error('HTTP '+response.status);const s=await response.json(), r=s.result, cfg=s.settings;drawAnalytics(s.history); $('online').textContent=s.online?'STATION ONLINE':'STATION OFFLINE';$('online').className=s.online?'live':'bad';$('fresh').textContent=s.online&&s.camera_age_s!=null?'Camera frame age at upload: '+Number(s.camera_age_s).toFixed(2)+' s':'Preview may be stale';if(s.online&&s.camera_age_s!=null&&s.camera_age_s<3&&Date.now()-lastImage>800){$('camera').src='/monitor/frame.jpg?t='+Date.now();lastImage=Date.now()} if(r.batch_id&&r.batch_id!==lastBatch){$('inspected').src='/monitor/inspected.jpg?t='+Date.now();lastBatch=r.batch_id}if(!initialized){$('expected').value=cfg.expected;$('mode').value=cfg.mode;$('paused').checked=cfg.paused;initialized=true}if(s.role==='viewer'){for(const el of $('controls').elements)el.disabled=true;$('message').textContent='Read-only access'}$('active').textContent='Active: '+cfg.expected+' | '+cfg.mode+(cfg.paused?' | PAUSED':'');$('decision').textContent=(r.decision||'--')+(!s.online&&r.decision?' (last result)':'');$('decision').className=r.decision==='PASS'?'live':r.decision==='FAIL'?'bad':'warn';$('counts').textContent='Expected: '+value(r.expected_count)+' | Detected: '+value(r.detected_count);$('timestamp').textContent=r.timestamp||'';lines('details',[['Route',value(r.route)],['Model',value(r.model)],['Backend',value(r.server_id|| (r.route==='EDGE_ONLY'?'Local':null))],['Confidence',r.mean_confidence==null?'--':(r.mean_confidence*100).toFixed(2)+'%'],['Reason',value(r.reason)]]);lines('metrics',[['CPU',value(r.cpu_percent,'%')],['RAM',value(r.ram_percent,'%')],['Temperature',value(r.temperature_c,' C')],['Processing',value(r.total_ms,' ms')],['End-to-end',value(r.end_to_end_ms,' ms')],['Cloud roundtrip',value(r.cloud_roundtrip_ms,' ms')],['Budget met',value(r.budget_met)]]);$('history').replaceChildren(...s.history.slice(0,20).map(x=>{const tr=document.createElement('tr');for(const v of [x.timestamp,x.expected_count,x.detected_count,x.decision,x.route,x.total_ms]){const td=document.createElement('td');td.textContent=value(v);tr.append(td)}return tr}))}catch(e){$('online').textContent='DASHBOARD CONNECTION LOST';$('online').className='bad'}setTimeout(refresh,1000)}
$('controls').addEventListener('submit',async e=>{e.preventDefault();try{let r=await fetch('/monitor/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({expected:Number($('expected').value),mode:$('mode').value,paused:$('paused').checked})});if(!r.ok)throw Error('HTTP '+r.status);$('message').textContent='Saved. Applied on next station cycle.'}catch(e){$('message').textContent='Settings not saved: '+e.message}});refresh();</script></body></html>'''
