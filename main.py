import os, uuid, json, asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from dotenv import load_dotenv
from twilio_handler.webhook import router as twilio_router
from loguru import logger
load_dotenv()
from agent.pipeline import VoiceAgentSession

active_sessions: dict[str, VoiceAgentSession] = {}

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(f"🏠  {os.getenv('AGENCY_NAME','Sunrise Properties')} Voice Agent — http://localhost:8000/talk")
    yield

app = FastAPI(title="Real Estate Voice Agent", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(twilio_router)
@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    session_id = str(uuid.uuid4())[:8]
    session = VoiceAgentSession(session_id, websocket)
    active_sessions[session_id] = session
    logger.info(f"[WS] Session: {session_id}")
    try:
        await session.start_deepgram()
        await session.send_greeting()
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break
            if "bytes" in message:
                await session.send_audio_to_deepgram(message["bytes"])
            elif "text" in message:
                data = json.loads(message["text"])
                if data.get("type") == "stop":
                    break
                elif data.get("type") == "text_input":
                    import asyncio
                    asyncio.create_task(session.handle_user_message(data["text"]))
    except WebSocketDisconnect:
        logger.info(f"[WS] {session_id} disconnected")
    except Exception as e:
        logger.error(f"[WS] {session_id} error: {e}")
    finally:
        await session.close()
        active_sessions.pop(session_id, None)

@app.get("/talk", response_class=HTMLResponse)
async def talk_ui():
    agency = os.getenv("AGENCY_NAME", "Sunrise Properties")
    agent  = os.getenv("AGENT_NAME", "Priya")
    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>"""+agency+"""</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:'Segoe UI',sans-serif;background:#0f172a;color:#e2e8f0;min-height:100vh;display:flex;align-items:center;justify-content:center}
.card{background:#1e293b;border-radius:24px;padding:36px;width:480px;max-width:97vw;box-shadow:0 25px 60px rgba(0,0,0,.6)}
h1{font-size:1.5rem;color:#f1f5f9;margin-bottom:4px}
.sub{font-size:.82rem;color:#64748b;margin-bottom:24px}

/* Big mic button */
.mic-wrap{display:flex;flex-direction:column;align-items:center;margin-bottom:28px}
.mic-btn{width:100px;height:100px;border-radius:50%;border:none;cursor:pointer;font-size:2.4rem;display:flex;align-items:center;justify-content:center;transition:all .3s;box-shadow:0 8px 24px rgba(0,0,0,.4)}
.mic-btn.idle    {background:#1B4F72}
.mic-btn.listening{background:#059669;animation:micpulse 1.5s infinite}
.mic-btn.thinking {background:#2563eb}
.mic-btn.speaking {background:#7c3aed;animation:micpulse 1s infinite}
@keyframes micpulse{0%,100%{box-shadow:0 0 0 0 rgba(255,255,255,.3)}50%{box-shadow:0 0 0 18px rgba(255,255,255,0)}}
.mic-label{margin-top:14px;font-size:.9rem;font-weight:600;color:#94a3b8}

/* Vol bars */
.vbars{display:flex;gap:4px;align-items:flex-end;height:28px;margin-top:10px}
.vbar{width:5px;background:#334155;border-radius:3px;transition:height .08s,background .08s}

/* Chat */
.chat{max-height:300px;overflow-y:auto;display:flex;flex-direction:column;gap:10px;margin-bottom:16px}
.msg{padding:10px 15px;border-radius:14px;font-size:.88rem;line-height:1.6;max-width:85%}
.msg.user{background:#1e40af;align-self:flex-end}
.msg.assistant{background:#1e293b;border:1px solid #334155;align-self:flex-start}
.msg.interim{background:transparent;border:1px dashed #334155;align-self:flex-end;color:#64748b;font-style:italic;font-size:.82rem}

/* Log */
.log{background:#0f172a;border-radius:8px;padding:8px 10px;font-family:monospace;font-size:.7rem;max-height:80px;overflow-y:auto;color:#334155}
.log .ok{color:#059669}.log .info{color:#1d4ed8}.log .warn{color:#d97706}.log .err{color:#dc2626}
</style>
</head>
<body>
<div class="card">
  <h1>🏠 """+agency+"""</h1>
  <div class="sub">AI Real Estate Advisor — """+agent+"""</div>

  <div class="mic-wrap">
    <button class="mic-btn idle" id="micBtn" onclick="toggle()">🎙️</button>
    <div class="mic-label" id="micLabel">Tap to start</div>
    <div class="vbars">
      <div class="vbar" id="v1"></div><div class="vbar" id="v2"></div>
      <div class="vbar" id="v3"></div><div class="vbar" id="v4"></div>
      <div class="vbar" id="v5"></div>
    </div>
  </div>

  <div class="chat" id="chat"></div>
  <div class="log" id="log"></div>
</div>

<script>
let ws,audioCtx,analyser,isConn=false,isConnecting=false,mp3Buf=new Uint8Array(0),interim=null,volTmr=null;
let agentSpeaking=false; // true while TTS audio is queued/playing — mutes SR results to stop echo feedback
const micBtn=document.getElementById('micBtn'),micLabel=document.getElementById('micLabel'),chat=document.getElementById('chat'),logEl=document.getElementById('log');

const STATES={
  idle:    {emoji:'🎙️', label:'Tap to start',    cls:'idle'},
  listening:{emoji:'🎙️', label:'Listening...',    cls:'listening'},
  thinking: {emoji:'🧠', label:'Thinking...',     cls:'thinking'},
  speaking: {emoji:'🔊', label:'Agent speaking',  cls:'speaking'},
  error:    {emoji:'❌', label:'Error — tap retry',cls:'idle'},
};

function setState(s){
  const st=STATES[s]||STATES.idle;
  micBtn.textContent=st.emoji;
  micBtn.className='mic-btn '+st.cls;
  micLabel.textContent=st.label;
}

function lg(msg,t='info'){
  const d=document.createElement('span');
  d.className=t+' ';d.textContent=msg+' | ';
  logEl.appendChild(d);logEl.scrollTop=logEl.scrollHeight;
}

async function toggle(){if(!isConn&&!isConnecting)await startCall();else if(isConn)stopCall();}

async function startCall(){
  isConnecting=true;
  setState('thinking');lg('Connecting...','info');
  const proto=location.protocol==='https:'?'wss':'ws';
  ws=new WebSocket(proto+'://'+location.host+'/ws');
  ws.binaryType='arraybuffer';

  ws.onopen=async()=>{
    isConn=true;isConnecting=false;setState('listening');lg('Connected','ok');
    await startMic();
    // Speech recognition runs server-side through Deepgram.
  };

  ws.onmessage=async(e)=>{
    const m=JSON.parse(e.data);
    if(m.type==='transcript'){
      if(interim){interim.remove();interim=null;}
      addMsg(m.role,m.text);
      setState(m.role==='user'?'thinking':'speaking');
      if(m.role==='assistant'){agentSpeaking=true;muteSR();}
    } else if(m.type==='interim'){
      if(!interim){interim=document.createElement('div');interim.className='msg interim';chat.appendChild(interim);}
      interim.textContent='👤 '+m.text+'...';chat.scrollTop=chat.scrollHeight;
    } else if(m.type==='audio'){
      const b=Uint8Array.from(atob(m.data),c=>c.charCodeAt(0));
      const mg=new Uint8Array(mp3Buf.length+b.length);mg.set(mp3Buf);mg.set(b,mp3Buf.length);mp3Buf=mg;
    } else if(m.type==='audio_end'){
      if(mp3Buf.length>0){await playAudio(mp3Buf.buffer.slice(0));mp3Buf=new Uint8Array(0);}
      else{agentSpeaking=false;unmuteSR();setState('listening');}
    } else if(m.type==='stt_status'){
      lg(m.text,m.ok?'ok':'warn');
      if(m.ok)setState('listening');
    }
  };

  ws.onclose=()=>{isConn=false;isConnecting=false;setState('idle');stopVol();lg('Disconnected','warn');stopBrowserSR();};
  ws.onerror=()=>{isConnecting=false;setState('error');lg('Connection error','err');};
}

async function startMic(){
  try{
    const stream=await navigator.mediaDevices.getUserMedia({audio:{sampleRate:16000,channelCount:1,echoCancellation:true,noiseSuppression:true}});
    audioCtx=new AudioContext({sampleRate:16000});
    const src=audioCtx.createMediaStreamSource(stream),proc=audioCtx.createScriptProcessor(4096,1,1);
    analyser=audioCtx.createAnalyser();analyser.fftSize=256;src.connect(analyser);startVol();
    proc.onaudioprocess=(e)=>{
      if(!isConn||!ws||ws.readyState!==1)return;
      const inp=e.inputBuffer.getChannelData(0),pcm=new Int16Array(inp.length);
      for(let i=0;i<inp.length;i++)pcm[i]=Math.max(-32768,Math.min(32767,inp[i]*32768));
      ws.send(pcm.buffer);
    };
    src.connect(proc);proc.connect(audioCtx.destination);
    lg('Mic ready','ok');
  }catch(err){lg('Mic error: '+err.message,'err');}
}

// Browser Web Speech — ONE recognizer only. Chrome hands the mic to a single
// SpeechRecognition instance at a time, so running several in parallel starves
// them all. Default language below; Web Speech will still transcribe mixed
// Hinglish reasonably well even if the caller drifts into English mid-sentence.
let SR_LANG='hi-IN'; // change to 'en-IN' or 'mr-IN' if your demo is in that language
let srInstance=null,srMuted=false;

function muteSR(){
  // Actually STOP the recognizer — filtering results isn't enough, because
  // recognition has latency and a "final" result for audio captured *during*
  // TTS playback can arrive slightly *after* playback ends, sneaking past a
  // simple flag check. Stopping the engine means it never transcribes that
  // audio in the first place.
  srMuted=true;
  if(srInstance){try{srInstance.stop();}catch(x){}}
}
function unmuteSR(){
  // Small settle delay so speaker decay / room echo tail doesn't get captured
  // the instant we resume listening.
  setTimeout(()=>{
    srMuted=false;
    if(isConn&&srInstance){try{srInstance.start();}catch(x){}}
  },400);
}

function startBrowserSR(){
  if(!('webkitSpeechRecognition' in window)&&!('SpeechRecognition' in window)){
    lg('No browser SR — voice via server STT only','warn');return;
  }
  const SR=window.SpeechRecognition||window.webkitSpeechRecognition;
  let lock=false,last='';
  const r=new SR();
  r.continuous=true;r.interimResults=true;r.lang=SR_LANG;
  r.onstart=()=>lg('SR listening ('+SR_LANG+')','ok');
  r.onaudiostart=()=>lg('SR got mic audio','ok');
  r.onresult=(e)=>{
    if(srMuted||agentSpeaking)return; // belt-and-suspenders — should already be stopped, but skip if a stray event slips through
    for(let i=e.resultIndex;i<e.results.length;i++){
      const t=e.results[i][0].transcript.trim();if(!t)continue;
      if(e.results[i].isFinal){
        if(lock||t===last)return;
        lock=true;last=t;setTimeout(()=>{lock=false;},1500);
        lg('Heard: '+t,'ok');
        if(ws&&ws.readyState===1)ws.send(JSON.stringify({type:'text_input',text:t}));
        setState('thinking');if(interim){interim.remove();interim=null;}
      } else {
        if(!interim){interim=document.createElement('div');interim.className='msg interim';chat.appendChild(interim);}
        interim.textContent='👤 '+t+'...';chat.scrollTop=chat.scrollHeight;
      }
    }
  };
  r.onerror=(e)=>{
    if(e.error==='not-allowed'||e.error==='service-not-allowed'){
      lg('Mic permission blocked for speech recognition — check the address bar','err');
    } else if(e.error!=='no-speech'&&e.error!=='aborted'){
      lg('SR error: '+e.error,'warn');
    }
  };
  r.onend=()=>{
    // Don't auto-restart while intentionally muted — unmuteSR() will restart it.
    if(isConn&&!srMuted){
      setTimeout(()=>{if(isConn&&!srMuted){try{r.start();}catch(x){}}},250);
    }
  };
  try{r.start();}catch(x){lg('SR start fail: '+x.message,'err');}
  srInstance=r;
  window._sr=[r];
}
function stopBrowserSR(){srMuted=true;if(window._sr)window._sr.forEach(r=>{try{r.stop();}catch(e){}});srInstance=null;}

function startVol(){
  const ids=['v1','v2','v3','v4','v5'],data=new Uint8Array(analyser.frequencyBinCount);
  volTmr=setInterval(()=>{
    analyser.getByteFrequencyData(data);
    const avg=data.slice(0,30).reduce((a,b)=>a+b,0)/30;
    ids.forEach((id,i)=>{
      const b=document.getElementById(id),h=Math.min(28,Math.max(3,(avg/255)*28*(0.4+i*.15)));
      b.style.height=h+'px';b.style.background=avg>20?'#34d399':'#334155';
    });
  },80);
}
function stopVol(){if(volTmr){clearInterval(volTmr);volTmr=null;}}

async function playAudio(buf){
  try{
    if(!audioCtx||audioCtx.state==='closed')audioCtx=new AudioContext();
    if(audioCtx.state==='suspended')await audioCtx.resume();
    const dec=await audioCtx.decodeAudioData(buf),src=audioCtx.createBufferSource();
    src.buffer=dec;src.connect(audioCtx.destination);src.start(0);
    src.onended=()=>{agentSpeaking=false;unmuteSR();setState('listening');};
  }catch(e){lg('Audio err: '+e.message,'err');}
}
function stopCall(){
  if(ws){ws.send(JSON.stringify({type:'stop'}));ws.close();}
  if(audioCtx)audioCtx.close();
  stopVol();stopBrowserSR();isConn=false;isConnecting=false;mp3Buf=new Uint8Array(0);agentSpeaking=false;srMuted=false;setState('idle');
}

function addMsg(role,text){
  const d=document.createElement('div');d.className='msg '+role;
  d.textContent=(role==='assistant'?'🏠 ':'👤 ')+text;
  chat.appendChild(d);chat.scrollTop=chat.scrollHeight;
}
</script>
</body>
</html>"""

@app.get("/")
async def root():
    return {"status":"running","ui":"/talk","leads":"/leads"}

@app.get("/leads")
async def get_leads():
    from pathlib import Path
    f=Path("leads.json")
    if not f.exists():return{"leads":[],"count":0}
    leads=json.loads(f.read_text(encoding="utf-8"))
    return{"leads":leads,"count":len(leads)}
