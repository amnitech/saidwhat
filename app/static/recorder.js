"use strict";
// The recorder: the computer and the microphone, on two tracks. Every second is
// also written in the browser's own storage, so a closed tab loses nothing.
let recording = null;   // running
let stopping = false;   // stopped, files not ready yet
let unsent = null;      // {files, session}: kept until the server has them
const ours = new Set();  // sessions started by this page
window.recorderBusy = () => !!(recording || stopping || unsent);
addEventListener("beforeunload",e=>{ if(window.recorderBusy()) e.preventDefault() });

// --- Safety copy -----------------------------------------------------------------
const vault = {
  db:null,
  open(){
    return this.db ??= new Promise((ok,no)=>{
      const r=indexedDB.open("saidwhat",1);
      r.onupgradeneeded=()=>{ r.result.createObjectStore("sessions",{keyPath:"id"}); r.result.createObjectStore("parts",{keyPath:["session","track","n"]}) };
      r.onsuccess=()=>ok(r.result); r.onerror=()=>no(r.error);
    });
  },
  async run(name,mode,act){
    const db=await this.open();
    return new Promise((ok,no)=>{
      const tx=db.transaction(name,mode), r=act(tx.objectStore(name));
      tx.oncomplete=()=>ok(r?.result); tx.onerror=tx.onabort=()=>no(tx.error);
    });
  },
  range:id=>IDBKeyRange.bound([id],[id,[]]),
  begin(session){ return this.run("sessions","readwrite",s=>s.put(session)) },
  add(session,track,n,blob){ return this.run("parts","readwrite",s=>s.put({session,track,n,blob})) },
  async forget(id){
    await this.run("parts","readwrite",s=>s.delete(this.range(id)));
    await this.run("sessions","readwrite",s=>s.delete(id));
  },
  sessions(){ return this.run("sessions","readonly",s=>s.getAll()) },
  parts(id){ return this.run("parts","readonly",s=>s.getAll(this.range(id))) },
};
function files(session,tracks){
  const names=session.names.map(n=>n+"."+session.ext);
  return tracks.map((parts,i)=>new File(parts,names[i],{type:session.type}));
}

// Browsers only give the computer sound along with a picture. The picture is not recorded.
async function shareSound(){
  const screen=await navigator.mediaDevices.getDisplayMedia({video:{frameRate:1},systemAudio:"include",audio:{echoCancellation:false,noiseSuppression:false,autoGainControl:false}});
  if(screen.getAudioTracks().length) return screen;
  screen.getTracks().forEach(tr=>tr.stop());
  throw Object.assign(new Error(),{key:"Le son du PC n'a pas été partagé. Recommencez en activant le son dans la fenêtre de partage. Firefox et Safari ne le proposent pas : utilisez Chrome ou Edge."});
}

// --- Start -----------------------------------------------------------------------
async function startRecording(withCall){
  const media=navigator.mediaDevices, streams=[];
  if(!media || !window.MediaRecorder || (withCall && !media.getDisplayMedia)) return flash(t("Ce navigateur ne sait pas enregistrer ici. Utilisez Chrome ou Edge, à l'adresse http://localhost:8501"));
  if(window.recorderBusy()) return;
  const mine=visit; let ended=false;
  $("#recCall").disabled=$("#recMic").disabled=true;
  const watch=stream=>stream.getTracks().forEach(tr=>tr.addEventListener("ended",()=>{ended=true;stopRecording()}));
  try {
    const openMic=async()=>{
      // On a call the echo is removed afterwards, from the computer track: the browser
      // would do it live, and damage the voice when both people talk.
      const mic=await media.getUserMedia({audio:{echoCancellation:!withCall,noiseSuppression:true,autoGainControl:true}});
      streams.push(mic); watch(mic); return mic;
    };
    // Opening the microphone can move a headset to another output, and the capture
    // could stay on the old one: the microphone comes first, unless it must be asked for.
    let mic=null;
    if(!withCall || await navigator.permissions?.query({name:"microphone"}).then(p=>p.state==="granted",()=>false)) mic=await openMic();
    if(withCall){ const screen=await shareSound(); streams.unshift(screen); watch(screen) }
    mic ??= await openMic();
    const ctx=new AudioContext(); await ctx.resume();
    await ctx.audioWorklet.addModule("/static/level.js");
    // Sharing may have been stopped while the microphone was being allowed.
    if(ended || mine!==visit){ ctx.close(); throw Object.assign(new Error(),{name:"NotAllowedError"}) }
    const type=["audio/webm;codecs=opus","audio/mp4"].find(m=>MediaRecorder.isTypeSupported(m)), began=new Date();
    const two=n=>String(n).padStart(2,"0"), stamp=`${began.getFullYear()}-${two(began.getMonth()+1)}-${two(began.getDate())} ${two(began.getHours())}h${two(began.getMinutes())}`;
    const session={id:crypto.randomUUID(),began:began.getTime(),type,ext:type.startsWith("audio/mp4")?"mp4":"webm",
      names:withCall?[`Appel ${stamp}`,`Appel ${stamp} micro`]:[`Micro ${stamp}`]};
    let safe=true; const writes=[];
    try { await vault.begin(session) } catch(e){ console.warn(e); safe=false }
    // Held as long as this page lives: another tab knows this one is still recording.
    ours.add(session.id);
    navigator.locks?.request("saidwhat-"+session.id,()=>new Promise(()=>{}));
    const tracks=streams.map((stream,i)=>{
      // Both tracks go through the same audio clock: they stay aligned, and a
      // computer that plays nothing gives silence instead of a hole.
      const meter=new AudioWorkletNode(ctx,"level"), out=ctx.createMediaStreamDestination(), parts=[];
      meter.connect(out);  // it adds nothing, and has to be connected to run
      const plug=from=>{
        const node=ctx.createMediaStreamSource(new MediaStream(from.getAudioTracks()));
        node.connect(out); node.connect(meter); return node;
      };
      const rec=new MediaRecorder(out.stream,{mimeType:type,audioBitsPerSecond:64000});
      rec.ondataavailable=e=>{
        if(!e.data.size) return;
        parts.push(e.data);
        if(safe) writes.push(vault.add(session.id,i,parts.length,e.data).catch(err=>{ console.warn(err); safe=false }));
      };
      const pc=withCall && i===0;
      const tr={rec,parts,pc,plug,source:plug(stream),level:0,past:[],since:Date.now(),heard:0};
      meter.port.onmessage=e=>{ tr.level=e.data; if(e.data>.005) tr.heard=Date.now() };
      return tr;
    });
    recording={ctx,streams,tracks,watch,session,writes,isSafe:()=>safe};
    tracks.forEach(tr=>tr.rec.start(1000));
    // A recorder that stops by itself has lost the rest: say so, keep what exists.
    tracks.forEach(tr=>{ tr.rec.onerror=tr.rec.onstop=()=>stopRecording(true) });
    recordStage();
    recording.timer=setInterval(watchLevels,150);
  } catch(e) {
    streams.forEach(s=>s.getTracks().forEach(tr=>tr.stop()));
    recording=null;
    if(mine===visit){ $("#recCall").disabled=$("#recMic").disabled=false }
    flash(t(e.key || (e.name==="NotAllowedError" ? "Partage ou micro refusé. Rien n'est enregistré."
      : e.name==="NotFoundError" ? "Aucun micro trouvé." : e.message || e.name)));
  }
}
function recordStage(){
  show("stage");
  const box=el("div","drop"), live=el("div","live"), since=el("p","since","00:00"), note=el("p","sub"); note.id="recNote"; note.setAttribute("role","status"); since.id="recTime";
  for(const tr of [...recording.tracks].reverse()){
    const row=el("div"), name=el("strong","",t(tr.pc?"Les autres":"Vous")), canvas=svg("svg",{"aria-hidden":true});
    name.append(el("small","",t(tr.pc?"Son du PC":"Micro"))); tr.state=el("span","state"); row.append(name,canvas,tr.state); live.append(row); tr.canvas=canvas;
    row.id=tr.pc?"recPc":"recMicro";
  }
  const stop=button(t("Arrêter et écrire le texte"),"primary",()=>stopRecording()); stop.id="recStop";
  const warn=el("div","alarm"); warn.id="recAlarm"; warn.hidden=true; warn.setAttribute("role","alert");
  box.append(el("h1","",t("Enregistrement en cours")),since,live,warn,stop,note,
    el("p","sub",t(recording.tracks.length>1?"Prévenez les participants. Sans casque, le son des haut-parleurs est retiré de votre micro après l'appel.":"Prévenez les participants.")));
  stage.append(box,button(t("Abandonner"),"link",()=>{
    openDialog(t("Abandonner cet enregistrement ?"),true);
    const row=el("div","actions");
    row.append(button(t("Effacer"),"primary",()=>{dialog.close();abandon()}),button(t("Continuer"),"secondary",()=>dialog.close()));
    details.append(row);
  }));
}
// A track brings nothing: say it where it is seen, and offer a way out.
function showSilence(tr){
  const box=$("#recAlarm"), now=tr ? (tr.pc?"pc":"mic")+(tr.heard?" lost":" never") : "";
  if((box.dataset.now||"")===now) return;
  box.dataset.now=now; box.hidden=!tr; box.replaceChildren();
  if(!tr) return;
  if(!tr.pc) return box.append(el("strong","",t("Votre micro n'envoie aucun son")),el("p","",t("Vérifiez qu'il n'est pas coupé, et que le navigateur utilise le bon.")));
  const steps=el("ol"), tab=recording.streams[0].getVideoTracks()[0]?.getSettings().displaySurface==="browser";
  steps.append(...["Dans Windows, choisissez votre casque comme sortie par défaut (Paramètres, Son).","Repartagez l'écran entier, avec le son du système activé."].map(x=>el("li","",t(x))));
  if(tab) steps.replaceChildren(el("li","",t("Vous partagez un onglet : seul le son de cet onglet est enregistré.")),el("li","",t("Repartagez l'écran entier, avec le son du système activé.")));
  box.append(el("strong","",t(tr.heard?"Plus aucun son du PC depuis une minute":"Aucun son du PC n'est enregistré")),
    el("p","",t("Normal si personne ne parle et que rien ne joue. Sinon, la voix des autres manquera :")),
    steps,button(t("Repartager le son"),"secondary",shareAgain));
}
// Another capture, plugged into the same recording: nothing already said is lost.
async function shareAgain(){
  const r=recording, tr=r?.tracks.find(x=>x.pc);
  if(!tr) return;
  try {
    const screen=await shareSound();
    if(recording!==r) return screen.getTracks().forEach(x=>x.stop());
    const old=r.streams[0];
    r.streams[0]=screen; r.watch(screen);
    tr.source.disconnect(); tr.source=tr.plug(screen); tr.heard=0; tr.since=Date.now();
    old.getTracks().forEach(x=>x.stop());
  } catch(e){ flash(t(e.key || (e.name==="NotAllowedError" ? "Partage refusé. L'enregistrement continue comme avant." : e.message || e.name))) }
}
function watchLevels(){
  let silent=null;
  $("#recTime").textContent=fmt((Date.now()-recording.session.began)/1000);
  let note=recording.isSafe() ? "Une copie est gardée dans ce navigateur au fil de l'eau." : "Gardez cette page ouverte : l'enregistrement est envoyé à la fin.";
  for(const tr of recording.tracks){
    tr.past.push(Math.min(1,tr.level*1.6)); if(tr.past.length>70) tr.past.shift();
    // Listening for minutes without a word is normal: a microphone heard once is fine.
    const quiet=Date.now()-Math.max(tr.heard,tr.since);
    if(tr.heard ? tr.pc && quiet>60000 : quiet>(tr.pc?8000:20000)) silent ??= tr;
    tr.state.textContent=t(!tr.heard?"Rien reçu":quiet<2000?"Son reçu":"Silence");
    tr.state.classList.toggle("bad",!tr.heard);
    const w=tr.canvas.clientWidth||300; let path="M0 32";
    tr.canvas.setAttribute("viewBox","0 0 "+w+" 64");
    tr.past.forEach((p,i)=>{ path+="L"+(w-(tr.past.length-i)/70*w)+" "+(32+(i%2?1:-1)*p*28) });
    tr.canvas.replaceChildren(line(path+"L"+w+" 32",1.6));
  }
  $("#recNote").textContent=t(note);
  showSilence(silent);
}

// --- Stop, send, recover ------------------------------------------------------------
async function halt(){
  const r=recording; recording=null; stopping=true;
  clearInterval(r.timer);
  await Promise.all(r.tracks.map(tr=>new Promise(ok=>{
    tr.rec.onerror=null;
    if(tr.rec.state==="inactive") return ok();
    tr.rec.onstop=ok; tr.rec.stop();
  })));
  r.streams.forEach(s=>s.getTracks().forEach(tr=>tr.stop()));
  r.ctx.close();
  await Promise.all(r.writes);
  return r;
}
async function abandon(){
  if(!recording) return;
  const r=await halt(); stopping=false;
  await vault.forget(r.session.id).catch(console.warn);
  route();
}
async function stopRecording(cut=false){
  if(!recording) return;
  if(dialog.open) dialog.close();
  const r=await halt();
  unsent={files:files(r.session,r.tracks.map(tr=>tr.parts)),session:r.session,safe:r.isSafe()};
  stopping=false;
  await sendRecording(cut);
}
async function sendRecording(cut=false){
  show("stage");
  const box=el("div","drop"); box.append(el("h1","",t("Envoi vers saidwhat")),el("p","sub busy",unsent.files[0].name)); stage.append(box);
  try {
    const id=await send(...unsent.files), session=unsent.session;
    unsent=null;
    await vault.forget(session.id).catch(console.warn);
    location.hash=id;
    if(cut) flash(t("L'enregistrement s'est interrompu tout seul : la fin de l'appel manque."));
  } catch(e) {
    const row=el("div","choices"), retry=button(t("Renvoyer"),"primary",()=>sendRecording(cut)); retry.id="recRetry";
    row.append(retry);
    for(const f of unsent.files){
      const a=el("a","link",t("Garder {n}",{n:f.name})); a.href=URL.createObjectURL(f); a.download=f.name; a.className="link kept"; row.append(a);
    }
    if(unsent.safe) row.append(button(t("Revenir plus tard"),"link",()=>{ unsent=null; route() }));
    box.replaceChildren(el("h1","",t("L'envoi a échoué")),el("p","error",e.message),el("p","sub",t("L'enregistrement n'est pas perdu : renvoyez-le, ou gardez les fichiers.")),row);
  }
}
// Called by the home screen: a recording that never reached the server.
window.leftover = async host => {
  let sessions; try { sessions=await vault.sessions() } catch { return }
  const held=new Set((await navigator.locks?.query())?.held.map(l=>l.name));
  for(const s of sessions){
    // Another tab is still recording it. This page keeps its own lock, even once stopped.
    if(held.has("saidwhat-"+s.id) && !ours.has(s.id)) continue;
    const parts=await vault.parts(s.id);
    if(!parts.length){ await vault.forget(s.id); continue }
    const tracks=s.names.map((_,i)=>parts.filter(p=>p.track===i).sort((a,b)=>a.n-b.n).map(p=>p.blob)).filter(x=>x.length);
    const box=el("div","banner"), row=el("div","actions"), date=new Date(s.began);
    box.append(el("strong","",t("Un enregistrement n'a pas été envoyé")),el("p","sub",day(date)+", "+date.toLocaleTimeString(locale(),{hour:"2-digit",minute:"2-digit"})+" · "+long(parts.filter(p=>p.track===0).length)));
    const go=button(t("Envoyer"),"primary",()=>{ unsent={files:files(s,tracks),session:s,safe:true}; sendRecording() }); go.id="recRecover";
    row.append(go,button(t("Effacer"),"secondary",async()=>{ await vault.forget(s.id); box.remove() }));
    box.append(row); host.append(box);
  }
};
