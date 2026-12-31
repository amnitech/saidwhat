"use strict";
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const audio = $("audio"), reader = $("#reader"), content = $("#content"), seek = $("#seek"), stage = $("#stage");
const dialog = $("dialog"), details = $("#details"), root = document.documentElement;

// --- Language: French is the key, en.js holds the translation -----------------
const store = {
  get(k){ try { return localStorage.getItem("saidwhat."+k) } catch { return null } },
  set(k,v){ try { localStorage.setItem("saidwhat."+k,v) } catch {} },
};
let lang = store.get("lang") || (navigator.language.toLowerCase().startsWith("fr") ? "fr" : "en");
function t(text, vars={}) {
  let found = text;
  if(lang==="en"){
    const start = text in EN ? null : Object.keys(EN_START).find(k=>text.startsWith(k));
    found = EN[text] ?? (start ? EN_START[start]+text.slice(start.length) : text);
  }
  return found.replace(/\{(\w+)\}/g,(_,k)=>vars[k] ?? "");
}
const locale = () => lang==="en" ? "en-GB" : "fr-FR";
function count(n, one, many){ return t(n===1 ? one : many, {n}) }

const paths = {
  lines:"M3 5h18M3 12h18M3 19h12",
  file:"M5 2.5h9l5 5v14H5z M14 3v5h5M9 12h6M9 16h6",
  book:"M12 6C8 3 5 4 2 4v15q5-1 10 1 5-2 10-1V4q-5-1-10 2v14",
  down:"M6 9l6 6 6-6",up:"M6 15l6-6 6 6",arrow:"M4 12h16m-6-6 6 6-6 6",
  keyboard:"M3 5h18q1 0 1 1v12q0 1-1 1H3q-1 0-1-1V6q0-1 1-1M6 9h.1M10 9h.1M14 9h.1M18 9h.1M6 12h.1M10 12h.1M14 12h.1M18 12h.1M8 15h8",
  moon:"M20.9 14A9 9 0 0 1 10 3.1 9 9 0 1 0 20.9 14z",
  sun:"M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0M12 1v2m0 18v2M1 12h2m18 0h2M4.2 4.2 5.7 5.7m12.6 12.6 1.5 1.5M4.2 19.8l1.5-1.5M18.3 5.7l1.5-1.5",
  calendar:"M4 5h16v16H4z M8 3v4m8-4v4M4 10h16",
  clock:"M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0M12 6.5V12l4 2.5",
  voices:"M12.5 8a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0M2 20q0-6 7-6t7 6M16 5q5 3 0 6M18 14q4 1 4 6",
  pencil:"M3 21l1.5-5.5L17 3q1-1 2 0l2 2q1 1 0 2L8.5 19.5zM14.5 5.5l4 4",
  undo:"M9 5l-6 6 6 6M4 11h11q6 0 6 6v2",
  redo:"M15 5l6 6-6 6M20 11H9q-6 0-6 6v2",
  play:"M6.5 4Q6.5 2 8.5 3.2L21 11Q22.5 12 21 13L8.5 20.8Q6.5 22 6.5 20Z",
  pause:"M6 4h4v16H6zM14 4h4v16h-4z",
  listen:"M3 10v4m4-8v12m5-15v18m5-14v10m4-7v4",
  volume:"M3 9h4l5-5v16l-5-5H3z M16 8q4 4 0 8m3-11q6 7 0 14",
  muted:"M3 9h4l5-5v16l-5-5H3z M16 9l6 6m0-6-6 6",
  check:"M4 12l5 5L20 6",x:"M5 5l14 14M19 5 5 19",
  back:"M12 1 8 4l4 3M9 4a9 9 0 1 1-5.4 5",
  forward:"M12 1l4 3-4 3m3-3a9 9 0 1 0 5.4 5",
  upload:"M12 16V2m-6 6 6-6 6 6M3 15v6h18v-6",
  mic:"M12 2.5a3 3 0 0 1 3 3v6a3 3 0 0 1-6 0v-6a3 3 0 0 1 3-3M5 11q0 7 7 7t7-7M12 18v4",
};
function el(tag, cls, value) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (value != null) node.textContent = value;
  return node;
}
function svg(tag, attrs) {
  const node = document.createElementNS("http://www.w3.org/2000/svg",tag);
  for(const [key,value] of Object.entries(attrs)) node.setAttribute(key,value);
  return node;
}
function line(d, weight=1.6){
  return svg("path",{d,fill:"none",stroke:"currentColor","stroke-linecap":"round","stroke-linejoin":"round","stroke-width":weight});
}
function icon(name){
  const i = el("i"), s=svg("svg",{viewBox:"0 0 24 24","aria-hidden":true}), path = line(paths[name],1.75);
  if(["play","pause"].includes(name)){
    path.setAttribute("fill","currentColor"); path.setAttribute("stroke","none");
  }
  s.append(path);
  if(name==="back"||name==="forward"){
    const label=svg("text",{x:12,y:17,"text-anchor":"middle",fill:"currentColor","font-size":11,"font-weight":600});
    label.textContent="5"; s.append(label);
  }
  i.append(s);
  return i;
}
function button(label, cls, action, glyph){
  const node = el("button",cls,label);
  node.type="button";
  if(glyph) node.prepend(icon(glyph));
  node.onclick = action;
  return node;
}
function field(label, control){
  const node=el("label","field",label);
  node.append(control);
  return node;
}
function select(options, value, change){
  const node=el("select");
  for(const [key,label] of options){ const o=el("option","",label); o.value=key; node.append(o) }
  node.value=value;
  if(change) node.onchange=()=>change(node.value);
  return node;
}
const fmt = secs => {
  secs=Math.max(0,secs);
  const h=Math.floor(secs/3600), parts=[Math.floor(secs/60)%60,Math.floor(secs%60)];
  return (h?[h,...parts]:parts).map(n=>String(n).padStart(2,"0")).join(":");
};
const clamp = (x,min,max)=>Math.max(min,Math.min(x,max));
const mobile = matchMedia("(max-width: 800px)");
const dark = matchMedia("(prefers-color-scheme: dark)");
const day = iso => new Date(iso).toLocaleDateString(locale(),{day:"numeric",month:"long",year:"numeric"});
const long = s => s<60 ? t("{s} s",{s:Math.round(s)}) : s<3600 ? t("{m} min",{m:Math.round(s/60)}) : t("{h} h {m}",{h:Math.floor(s/3600),m:String(Math.round(s/60)%60).padStart(2,"0")});

$$("[data-icon]").forEach(node=>node.append(icon(node.dataset.icon).firstChild));
if(store.get("theme")) root.dataset.theme=store.get("theme");
$("#theme").onclick=()=>{
  root.dataset.theme=(root.dataset.theme || (dark.matches?"dark":"light"))==="dark"?"light":"dark";
  store.set("theme",root.dataset.theme);
};
function translatePage(){
  root.lang=lang;
  $$("[data-t]").forEach(n=>n.textContent=t(n.dataset.t));
  $$("[data-tip]").forEach(n=>{n.title=t(n.dataset.tip);n.setAttribute("aria-label",n.title)});
  $("#home").removeAttribute("aria-label");
  seek.setAttribute("aria-label",t("Le fil de la conversation"));
  $("#lang").textContent=lang==="fr"?"EN":"FR";
}
$("#lang").onclick=()=>{
  if(window.recorderBusy?.()) return;
  lang=lang==="fr"?"en":"fr"; store.set("lang",lang);
  translatePage();
  doc ? (heading(),render()) : route();
};

// --- Server ------------------------------------------------------------------
class ServerError extends Error { constructor(message,status){ super(message); this.status=status } }
async function api(path, options={}){
  if(options.json!==undefined) options={...options,method:options.method||"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(options.json)};
  let res;
  try { res=await fetch("/api"+path,options) }
  catch { throw new ServerError(t("Le serveur ne répond pas."),0) }
  const body=await res.json().catch(()=>null);
  if(!res.ok) throw new ServerError(typeof body?.detail==="string" ? t(body.detail) : t("Erreur {n}",{n:res.status}),res.status);
  return body;
}

// --- State -------------------------------------------------------------------
let doc=null;                   // the open recording
let drawn=new Map();            // its paragraphs on screen
let words=[], groups=[], edits={}, voiceEdits={}, wordNodes=[], starts=[], labels=[];
let view="text", active=null, editing=false, busy=false;
let visit=0;                    // changes when the screen moves on: late answers are dropped
let stopAt=null, queue=[], playingButton=null, frame, lastWord, messageTimer, duration=1, hasSound=false;
const pending = ()=>doc?.doubts || [];
const same = d=>pending().filter(x=>x.suggest===d.suggest && x.heard.toLowerCase()===d.heard.toLowerCase());

function flash(message,undo=false){
  clearTimeout(messageTimer);
  const bar=$("#feedback");
  bar.hidden=false; bar.textContent=message;
  if(undo) bar.append(button(t("Annuler"),"link",()=>historyStep(false)));
  messageTimer=setTimeout(()=>bar.hidden=true,undo?5000:4200);
}
const failed = e => { console.error(e); flash(e.message) };
function openDialog(title,small=false){
  $("#feedback").hidden=true;
  $("#dialogTitle").textContent=title;
  dialog.classList.toggle("small",small);
  details.replaceChildren();
  if(!dialog.open) dialog.showModal();
}
$("#close").onclick=()=>dialog.close();
dialog.onclick=e=>{if(e.target===dialog){
  const r=dialog.getBoundingClientRect();
  if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom) dialog.close();
}};
dialog.onclose=()=>{if(playingButton && details.contains(playingButton)) audio.pause()};
function option(label,action,selected=false){
  const node=button(label,"option",action);
  if(selected) node.append(icon("check"));
  details.append(node);
  return node;
}

// --- Navigation: the address says what is open, so a reload comes back to it ---
window.addEventListener("hashchange",()=>route());
$("#home").onclick=()=>{ if(location.hash) location.hash=""; else route() };
function show(what){
  const work=what==="work";
  $("#views").hidden=$("#workspace").hidden=!work;
  $("footer").hidden=!work||!hasSound;
  stage.hidden=work;
  if(!work) stage.replaceChildren();
}
async function route(){
  if(window.recorderBusy?.()) return;
  const id=location.hash.slice(1), mine=++visit;
  audio.pause(); $("#feedback").hidden=true;
  if(dialog.open) dialog.close();
  doc=null;
  if(id==="vocabulary"){ show("stage"); return vocabularyStage() }
  if(!id) return home();
  try {
    const job=await api("/jobs/"+id);
    if(mine!==visit) return;
    if(["transcribed","analyzing","done"].includes(job.status)) await openRecording(id,mine);
    else progress(job,mine);
  } catch(e) {
    if(mine!==visit) return;
    show("stage");
    stage.append(el("p","error",e.message),button(t("Retour aux enregistrements"),"secondary",()=>location.hash=""));
  }
}
async function openRecording(id,mine,where="text"){
  const next=await api("/jobs/"+id+"/review");
  if(mine!==visit) return;
  doc=next; view=where; editing=false; hasSound=true; samples=[]; drawn=new Map(); wordNodes=[]; content.replaceChildren();
  words=[]; starts=[];
  doc.segments.forEach((s,n)=>{ s.first=words.length; for(const [w,start,end] of s.words) words.push({w,start,end,i:words.length,seg:n}); s.last=words.length-1; });
  starts=words.map(w=>w.start);
  duration=Math.max(doc.duration,words.at(-1)?.end||0,.1);
  derive(); active=pending()[0]||null;
  audio.src="/api/jobs/"+id+"/audio";
  heading(); show("work"); render();
  seekTime(active?Math.max(0,active.start-1.5):0);
  if(active) reveal(active.start,true); else reader.scrollTop=0;
  try {
    const sound=await api("/jobs/"+id+"/sound");
    if(mine!==visit) return;
    duration=sound.duration; seek.max=duration;
    $("#total").textContent=fmt(duration);
    doc.peaks=sound.peaks; sampleSound(); draw(); sync();
  } catch(e) {
    if(mine!==visit) return;
    hasSound=false; doc.warnings=[...doc.warnings,e.message];
    show("work"); render();
  }
  if(doc.report_job?.running) watchReport(mine);
}
function heading(){
  $("#title").textContent=doc.title;
  document.title=doc.title+" · saidwhat";
  $("#date").textContent=day(doc.date);
  $("#duration").textContent=long(doc.duration);
  const n=voiceLabels().length;
  $("#voices").hidden=!n;
  $("#voiceCount").textContent=count(n,"{n} voix","{n} voix ");
  $("#total").textContent=fmt(duration);
  seek.max=duration;
}
function derive(){
  edits={}; voiceEdits={}; const seen=new Set();
  for(const entry of doc.entries){ Object.assign(edits,entry.changes); Object.assign(voiceEdits,entry.voices) }
  groups=[];
  doc.segments.forEach((s,n)=>{
    if(!s.words.length) return;
    const speaker=voiceEdits[n]??s.speaker, last=groups.at(-1);
    if(speaker) seen.add(speaker);
    // One paragraph per turn, cut after a minute so that a monologue stays readable.
    if(!last || last.speaker!==speaker || s.end-last.start>60) groups.push({id:"g"+n,speaker,start:s.start,segs:[],words:[]});
    const g=groups.at(-1);
    g.segs.push(n); g.end=s.end; g.words.push(...words.slice(s.first,s.last+1));
  });
  labels=[...seen].sort();
  if(active && !pending().some(d=>d.id===active.id)) active=pending()[0]||null;
}
const voiceLabels=()=>labels;
function voiceName(label){
  if(!label) return "";
  if(doc.speakers[label]) return doc.speakers[label];
  if(label==="Moi") return t("Moi");
  if(label==="Autres") return t("Les autres");
  const auto=Object.keys(doc.speakers).filter(k=>k.startsWith("SPEAKER_"));
  return auto.includes(label) ? t("Voix {n}",{n:auto.indexOf(label)+1}) : label;
}
const side = label => { const i=voiceLabels().indexOf(label); return label==="Moi" ? -1 : i<0 ? 0 : i%2 ? 1 : -1 };

function setView(next){
  $("#feedback").hidden=true;
  view=next; editing=false; render();
  if(view==="text") reveal(audio.currentTime,true); else reader.scrollTop=0;
}
$$("[data-view]").forEach(b=>b.onclick=()=>setView(b.dataset.view));
function render(){
  if(!doc) return;
  lastWord=null;
  if(view!=="text") content.replaceChildren();
  $$("[data-view]").forEach(b=>b.setAttribute("aria-pressed",b.dataset.view===view));
  $("#review").hidden=view!=="text";
  $("#undo").disabled=!doc.entries.length; $("#redo").disabled=!doc.redo;
  $("#edit").setAttribute("aria-pressed",editing);
  content.classList.toggle("editing",editing);
  const left=pending().length, p=$("#pending");
  // "Nothing found" is not "checked": say which one it is.
  p.textContent=left?t("{n} à vérifier",{n:left}):doc.entries.length?t("Doutes traités"):t("Rien de proche du vocabulaire");
  p.disabled=!left; p.classList.toggle("done",!left);
  if(!left && doc.entries.length) p.prepend(icon("check"));
  $("#prev").disabled=$("#next").disabled=!left;
  const notice=$("#notice"); notice.replaceChildren();
  if(editing) notice.append(t("Choisissez le mot à modifier."),button(t("Terminer"),"link",toggleEdit));
  else if(view==="brief" && doc.report?.outdated) notice.append(t("Ce compte rendu est antérieur à vos corrections."),button(t("Refaire"),"link",()=>orderReport()));
  else {
    if(doc.warnings.length) notice.append(el("span","",doc.warnings.map(w=>t(w)).join(" ")));
    const n=doc.strangers.length;
    if(view==="text" && words.length && n) notice.append(el("span","",count(n,"{n} nom ou mot inconnu à confirmer.","{n} noms ou mots inconnus à confirmer.")),button(t("Les revoir"),"link",()=>{ drafts.clear(); showStrangers() }));
    else if(view==="text" && words.length && !left && !doc.entries.length) notice.append(el("span","",t(doc.strangers_sought?"Aucun mot proche de votre vocabulaire, aucun mot inconnu. Le reste n'a pas été vérifié.":"Aucun mot proche de votre vocabulaire. Le reste n'a pas été vérifié.")));
  }
  notice.hidden=!notice.childNodes.length;
  if(view==="text") transcript();
  if(view==="brief") report();
  if(view==="lexicon") lexicon();
  sync(); draw();
}
function toggleEdit(){
  audio.pause();
  const top=reader.getBoundingClientRect().top;
  const anchor=$$(".speech").find(p=>p.getBoundingClientRect().bottom>=top+15)?.parentElement;
  const y=anchor?.getBoundingClientRect().top;
  editing=!editing; render();
  if(anchor) reader.scrollTop+=$("#"+anchor.id).getBoundingClientRect().top-y;
}
$("#edit").onclick=toggleEdit;
function speakerMark(label){
  const s=svg("svg",{viewBox:"0 0 32 22","aria-hidden":true});
  const glyph=line("M0 12H4Q6 12 7 8Q9 0 11 8Q13 15 15 7Q17 -4 19 6Q21 15 23 10Q25 5 27 10Q28 12 30 12H32",1.65);
  if(side(label)>0) glyph.setAttribute("transform","translate(0 22) scale(1 -1)");
  s.append(glyph); return s;
}
const asked = d => t("{n} ?",{n:d.suggest});
const why = d => (d.common ? t("Mot courant : écoutez avant d'accepter")
  : d.why==="known" ? t("Déjà connu dans ce vocabulaire")
  : d.why==="spelling" ? t("L'écriture du vocabulaire") : t("Sonorité proche d'un nom du vocabulaire"));

// --- Text --------------------------------------------------------------------
function transcript(){
  if(!words.length){ content.replaceChildren(el("p","sub",t("Aucune parole détectée."))); return }
  const checks=new Map(pending().map(d=>[d.first,d])), kept=drawn, wanted=[];
  drawn=new Map();
  for(const group of groups){
    if(group.words.every(w=>edits[w.i]==="")) continue;
    // A three-hour call has 25,000 words: only the paragraphs that changed are drawn again.
    const key=JSON.stringify([lang,group.speaker,voiceName(group.speaker),side(group.speaker),group.words.length,hasSound,
      group.words.map(w=>edits[w.i]??"\0").join("|"),
      group.words.filter(w=>checks.has(w.i)).map(w=>{ const d=checks.get(w.i); return [d.id,d.why,d.id===active?.id && same(d).length] })]);
    const before=kept.get(group.id);
    const row=before?.key===key ? before.row : paragraph(group,checks);
    drawn.set(group.id,{key,row}); wanted.push(row);
  }
  const shown=content.children;
  if(shown.length===wanted.length && wanted.every((row,i)=>shown[i].id===row.id)) wanted.forEach((row,i)=>{ if(shown[i]!==row) shown[i].replaceWith(row) });
  else content.replaceChildren(...wanted);
  alignMargin();
}
function paragraph(group,checks){
    const row=el("article","turn"); row.id=group.id;
    const time=button(fmt(group.start),"stamp",()=>playFrom(group.start));
    time.title=t("Écouter à partir de {t}",{t:fmt(group.start)});
    let speaker=el("div","speaker");
    if(group.speaker){
      speaker=button("","speaker",()=>voiceDialog(group));
      speaker.title=t("Nommer cette voix");
      speaker.append(speakerMark(group.speaker),el("span","",voiceName(group.speaker)));
    }
    const speech=el("p","speech"), margin=el("aside","margin"), mine=[];
    let mark=null, anchor=null;
    for(const w of group.words){
      if(edits[w.i]==="") { if(anchor) wordNodes[w.i]=anchor; continue }
      if(mark) mark.append(" "); else if(speech.childNodes.length) speech.append(" ");
      const d=checks.get(w.i);
      if(d){
        mine.push(d);
        mark=el("span","mark"+(active?.id===d.id?" active":""));
        mark.title=why(d); mark.dataset.end=d.last; speech.append(mark);
      }
      const node=el("span","word",edits[w.i]??w.w);
      if(edits[w.i]!=null){ node.classList.add("changed"); node.title=t("Entendu : {w}",{w:heardAt(w.i)}) }
      node.dataset.index=w.i;
      node.tabIndex=w===group.words[0]?0:-1;
      node.setAttribute("role","button");
      wordNodes[w.i]=anchor=node;
      (mark||speech).append(node);
      if(mark && w.i>=Number(mark.dataset.end)) mark=null;
    }
    const selected=mine.find(d=>d.id===active?.id);
    if(selected) suggestion(margin,selected);
    else for(const d of mine){
      const b=button(asked(d),"compact",()=>selectDoubt(d));
      b.title=why(d); margin.append(b);
    }
    row.append(time,speaker,speech,margin);
    return row;
}
function heardAt(i){
  const out=[words[i].w];
  while(edits[++i]==="") out.push(words[i].w);
  return out.join(" ");
}
function alignMargin(){
  const mark=$(".mark.active");
  if(!mark) return;
  const margin=mark.closest(".turn").querySelector(".margin");
  const offset=mark.getBoundingClientRect().top-mark.closest(".speech").getBoundingClientRect().top;
  margin.style.marginTop=mobile.matches?"":Math.max(0,offset-4)+"px";
}
function suggestion(margin,d){
  const lead=svg("svg",{class:"lead",viewBox:"0 0 60 24","aria-hidden":true});
  lead.append(line("M1 17C17 8 32 7 56 12M48 4L57 12 46 17",1.8));
  margin.append(lead,el("h2","",asked(d)),el("p","source",why(d)));
  const actions=el("div","actions");
  const listen=button(t("Écouter"),"listen",()=>excerpt(d,listen),"listen");
  const yes=button(t("Oui"),"primary",()=>resolve([d],true),"check");
  const no=button(t("Non"),"secondary",()=>resolve([d],false),"x");
  yes.title=t("Accepter (O)"); no.title=t("Refuser (X)");
  if(hasSound) actions.append(listen);
  actions.append(yes,no); margin.append(actions);
  const all=same(d);
  if(all.length>1){
    const more=button(t("Voir les {n} occurrences",{n:all.length}),"link",()=>showBatch(all));
    more.append(icon("arrow")); margin.append(more);
  }
}
function groupAt(time){ return groups.find(g=>g.end>=time) || groups.at(-1) }
function reveal(time,context=false){
  if(view!=="text" || !groups.length) return;
  const g=groupAt(time), row=$("#"+g.id);
  if(!row) return;
  const height=reader.clientHeight, i=groups.indexOf(g);
  const y=row.getBoundingClientRect().top-reader.getBoundingClientRect().top+reader.scrollTop;
  let target=y-height*.31;
  const prior=context && i>0 && $("#"+groups[i-1].id);
  if(prior){
    const offset=y-(prior.getBoundingClientRect().top-reader.getBoundingClientRect().top+reader.scrollTop);
    target=offset<height-row.offsetHeight-60 ? y-offset-30 : y-24;
  }
  reader.scrollTop=Math.max(0,target);
}
function selectDoubt(d,listen=false){
  if(!d) return;
  $("#feedback").hidden=true; audio.pause();
  active=d; view="text"; editing=false;
  seekTime(Math.max(0,d.start-1.5)); render(); reveal(d.start,true);
  if(listen) excerpt(d);
}
function nextDoubt(dir=1){
  const list=pending();
  if(!list.length) return;
  const i=list.findIndex(d=>d.id===active?.id);
  selectDoubt(list[i<0?0:(i+dir+list.length)%list.length]);
}
$("#next").onclick=()=>nextDoubt();
$("#prev").onclick=()=>nextDoubt(-1);
function showDoubts(list,listen=false){
  openDialog(t("À vérifier"));
  for(const d of list){
    const row=button("","option doubtOption",()=>{dialog.close();selectDoubt(d,listen)});
    row.append(el("time","",fmt(d.start)),el("span","",d.heard),icon("arrow"),el("strong","accent",asked(d)));
    details.append(row);
  }
}
$("#pending").onclick=()=>showDoubts(pending());
// Names and unknown words, one question each for the whole recording.
const drafts=new Map();  // corrections being typed, kept while another one is saved
let settling=false;
function showStrangers(){
  openDialog(t("Noms et mots inconnus"));
  if(!doc.strangers.length){
    details.append(el("p","sub",t("Tout est confirmé. Un mot faux mais courant, lui, n'est pas repéré.")));
    return;
  }
  details.append(el("p","sub",t("Écoutez, puis confirmez ou corrigez : votre réponse vaut pour tout l'enregistrement.")));
  for(const s of doc.strangers) details.append(strangerRow(s));
  if(doc.strangers.length>1){
    // A word somebody has started to correct is not right.
    details.append(button(t("Tout le reste est juste"),"secondary full",()=>{
      const rest=doc.strangers.filter(s=>!drafts.has(s.text));
      if(rest.length) settleStrangers(rest,t("Mots confirmés"));
    }));
  }
}
function strangerRow(s){
  const row=el("div","stranger"), first=s.places[0], seg=doc.segments[words[first.first].seg];
  row.dataset.word=s.text;
  let turn=0;
  const hear=button("","evidence",()=>{ excerpt(s.places[turn%s.places.length],hear); turn++ }), text=el("span");
  const from=Math.max(seg.first,first.first-6), to=Math.min(seg.last,first.last+6);
  if(from>seg.first) text.append("… ");
  for(let i=from;i<=to;i++) if(edits[i]!=="") text.append(i>=first.first&&i<=first.last?el("strong","accent",words[i].w):edits[i]??words[i].w," ");
  if(to<seg.last) text.append("…");
  hear.append(hasSound?playLabel(first.start):el("time","",fmt(first.start)),text); hear.disabled=!hasSound;
  const head=el("h3","",s.text), actions=el("div","actions");
  if(s.places.length>1) head.append(el("span","sub",t("{n} fois",{n:s.places.length})));
  actions.append(
    button(t("Juste"),"secondary",()=>settleStrangers([s],t(s.name?"Confirmé et retenu":"Mot confirmé"),s.name),"check"),
    button(t("Corriger"),"secondary",()=>fixStranger(s,actions),"pencil"));
  row.append(head,hear,actions);
  if(drafts.has(s.text)) fixStranger(s,actions,false);
  return row;
}
function fixStranger(s,actions,focus=true){
  const form=el("form","fix"), input=el("input"), keep=el("label","keep"), box=el("input");
  input.value=drafts.get(s.text)??s.text; input.maxLength=80; input.setAttribute("aria-label",t("Nouvelle écriture"));
  box.type="checkbox"; box.checked=true; keep.append(box,t("Retenir pour la prochaine fois"));
  const ok=button(s.places.length>1?t("Corriger les {n} passages",{n:s.places.length}):t("Corriger"),"primary"); ok.type="submit"; ok.onclick=null;
  form.append(input);
  for(const other of s.like) form.append(button(other,"link",()=>{ input.value=other; input.oninput(); input.focus() }));
  form.append(keep,ok);
  input.oninput=()=>{
    ok.disabled=!input.value.trim() || input.value.trim()===s.text;
    ok.disabled ? drafts.delete(s.text) : drafts.set(s.text,input.value);
  };
  form.onsubmit=e=>{ e.preventDefault(); if(!ok.disabled) settleStrangers([s],t("{n} corrections appliquées",{n:s.places.length}),box.checked,input.value.trim()) };
  input.oninput(); actions.replaceWith(form);
  if(focus){ input.focus(); input.select() }
}
async function settleStrangers(list,message,learn=false,value=null){
  if(busy || settling) return;
  settling=true;
  try { await settleNow(list,message,learn,value) } finally { settling=false }
}
async function settleNow(list,message,learn,value){
  const mine=visit, vocabulary=doc.vocabulary, places=list.flatMap(s=>s.places), changes={}, at=details.scrollTop;
  if(value!=null) for(const p of places){
    // « D'Angello » is asked about as Angello: the whole name may be typed back.
    const flat=x=>x.toLowerCase().replace(/’/g,"'");
    changes[p.first]=(flat(value).startsWith(flat(p.before))?"":p.before)+value+p.after;
    for(let i=p.first+1;i<=p.last;i++) changes[i]="";
  }
  const done=await commit({ids:places.map(p=>p.first+"-"+p.last+"-ok"),changes,index:places[0].first},message);
  if(mine!==visit) return;  // another recording is open: its dialog is not ours
  if(!done){ dialog.close(); return }
  for(const s of list) drafts.delete(s.text);
  if(learn) try {
    await api("/vocabularies/"+vocabulary+"/terms",{json:{op:"learn",term:value??list[0].text,heard:value!=null?list[0].text:null}});
    await refresh();
  } catch(e){ if(mine===visit) failed(e) }
  if(mine!==visit || !dialog.open) return;
  showStrangers(); details.scrollTop=at;
  details.querySelector("button")?.focus({preventScroll:true});
}
function showBatch(all){
  openDialog(t("Les {n} occurrences",{n:all.length}));
  details.append(el("p","sub",t("Remplacer « {a} » par « {b} » ?",{a:all[0].heard,b:all[0].suggest})));
  const chosen=new Set(all);
  const ok=button("","primary full",()=>{dialog.close();resolve(all.filter(d=>chosen.has(d)),true)},"check");
  const label=el("span"); ok.append(label);
  const update=()=>{ label.textContent=t("Accepter ({n})",{n:chosen.size}); ok.disabled=!chosen.size };
  for(const d of all){
    const row=el("div","row"), box=el("input"); box.type="checkbox"; box.checked=true;
    box.setAttribute("aria-label",fmt(d.start));
    box.onchange=()=>{ box.checked?chosen.add(d):chosen.delete(d); update() };
    const b=button("","evidence",()=>excerpt(d,b)), text=el("span"), seg=doc.segments[words[d.first].seg];
    const from=Math.max(seg.first,d.first-9), to=Math.min(seg.last,d.last+9);
    if(from>seg.first) text.append("… ");
    for(let i=from;i<=to;i++) if(edits[i]!=="") text.append(i>=d.first&&i<=d.last?el("strong","accent",words[i].w):edits[i]??words[i].w," ");
    if(to<seg.last) text.append("…");
    b.append(playLabel(d.start),text); row.append(b,box); details.append(row);
  }
  update(); details.append(ok);
}
function resolve(list,accept){
  const changes={};
  if(accept) for(const d of list){
    changes[d.first]=d.text;
    for(let i=d.first+1;i<=d.last;i++) changes[i]="";
  }
  return commit({ids:list.map(d=>d.id),changes,refused:accept?[]:list.map(d=>[d.heard,d.suggest]),index:list[0].first},
    accept?(list.length>1?t("{n} corrections appliquées",{n:list.length}):t("Correction acceptée")):t("Proposition refusée"));
}
async function change(call,message,undo=false){
  if(busy) return false;
  busy=true; audio.pause();
  const mine=visit;
  try {
    const next=await call();
    if(mine!==visit) return false;
    Object.assign(doc,next); derive(); heading();
    if(message) flash(message,undo);
    return true;
  } catch(e) {
    if(mine!==visit) return false;
    if(e.status===409 && e.message===t("Le texte a changé dans une autre fenêtre")){
      const at=reader.scrollTop;
      await openRecording(doc.id,mine,view); reader.scrollTop=at;
      flash(t("Le texte a changé dans une autre fenêtre. Il est à jour, refaites votre geste."));
    } else failed(e);
    return false;
  } finally { busy=false }
}
async function commit(entry,message){
  const at=reader.scrollTop, was=active;
  if(!await change(()=>api("/jobs/"+doc.id+"/review",{json:{rev:doc.rev,op:"commit",entry}}),message,true)) return false;
  const left=pending();
  active=left.find(d=>d.id===was?.id) || left.find(d=>d.first>entry.index) || left[0] || null;
  editing=false; render(); reader.scrollTop=at;
  if(active && active.id!==was?.id && entry.ids?.length){ seekTime(Math.max(0,active.start-1.5)); reveal(active.start,true) }
  return true;
}
async function historyStep(forward){
  if(!doc || (forward?!doc.redo:!doc.entries.length)) return;
  const before=doc.entries.at(-1);
  if(!await change(()=>api("/jobs/"+doc.id+"/review",{json:{rev:doc.rev,op:forward?"redo":"undo"}}),t(forward?"Modification rétablie":"Modification annulée"))) return;
  const entry=forward?doc.entries.at(-1):before, index=entry?.index||0;
  active=pending().find(d=>entry.ids.includes(d.id)) || pending()[0] || null;
  editing=false; view="text"; render();
  const at=words[index]?.start||0; seekTime(at); reveal(at,true);
}
$("#undo").onclick=()=>historyStep(false);
$("#redo").onclick=()=>historyStep(true);

const bare = s=>s.replace(/^[\s«"“(]+|[\s.,!?…;:»"”)]+$/g,"");
function editWord(from,to=from){
  audio.pause();
  while(edits[to+1]==="" && words[to+1]?.seg===words[from].seg) to++;
  const current=[]; for(let i=from;i<=to;i++) if(edits[i]!=="") current.push(edits[i]??words[i].w);
  const before=current.join(" ");
  openDialog(t(from===to?"Modifier le mot":"Modifier ces mots"),true);
  const input=el("input"); input.value=before; input.maxLength=400; input.setAttribute("aria-label",t("Nouvelle écriture"));
  const extend=el("div","extend"), seg=doc.segments[words[from].seg];
  let left=from-1; while(left>=seg.first && edits[left]==="") left--;
  if(left>=seg.first) extend.append(button("+ "+(edits[left]??words[left].w),"link",()=>editWord(left,to)));
  else extend.append(el("span"));
  if(to<seg.last) extend.append(button((edits[to+1]??words[to+1].w)+" +","link",()=>editWord(from,to+1)));
  const settle=async(value,learn)=>{
    dialog.close();
    const changes={[from]:value}; for(let i=from+1;i<=to;i++) changes[i]="";
    const ids=pending().filter(d=>d.first<=to && d.last>=from).map(d=>d.id);
    if(await commit({ids,changes,index:from},t(value?"Correction enregistrée":"Mot supprimé")) && learn) askRemember(bare(before),bare(value));
  };
  const submit=button(t("Enregistrer"),"primary full",()=>{
    const value=input.value.trim();
    if(!value) return;
    value===before ? dialog.close() : settle(value,true);
  });
  input.oninput=()=>submit.disabled=!input.value.trim();
  input.onkeydown=e=>{ if(e.key==="Enter"&&!e.isComposing){e.preventDefault();submit.click()} };
  details.append(input,extend,submit,button(t("Supprimer du texte"),"link",()=>settle("",false)));
  input.focus(); input.select();
}
function askRemember(from,to){
  if(!from || !to || from===to || to.split(" ").length>5) return;
  openDialog(t("Retenir pour ce sujet ?"),true);
  details.append(el("p","sub",t("La prochaine fois que l'on entend « {a} », « {b} » vous sera proposé.",{a:from,b:to})));
  const row=el("div","actions");
  row.append(button(t("Oui, retenir"),"primary",async()=>{
    dialog.close();
    try {
      await api("/vocabularies/"+doc.vocabulary+"/terms",{json:{op:"learn",term:to,heard:from}});
      const found=await refresh();
      flash(found?t("Retenu. {n} autres passages à vérifier.",{n:found}):t("Ajouté au vocabulaire"));
    } catch(e){ failed(e) }
  }),button(t("Non"),"secondary",()=>dialog.close()));
  details.append(row);
}
// The vocabulary changed: what is there to check now? Returns how many more.
async function refresh(){
  const mine=visit, before=pending().length, next=await api("/jobs/"+doc.id+"/review");
  if(mine!==visit) return 0;
  const {segments,warnings,...light}=next;
  Object.assign(doc,light); derive();
  active=pending().find(d=>d.id===active?.id)||pending()[0]||null;
  const at=reader.scrollTop; render(); reader.scrollTop=at;
  return Math.max(0,pending().length-before);
}
function voiceDialog(group){
  const label=group.speaker;
  openDialog(t("Qui parle ?"),true);
  const input=el("input"); input.value=doc.speakers[label]||""; input.maxLength=60; input.placeholder=voiceName(label);
  input.setAttribute("aria-label",t("Nom de cette voix"));
  const ok=button(t("Enregistrer"),"primary full",async()=>{
    const name=input.value.trim(); dialog.close();
    commit({names:{[label]:name},index:group.words[0].i},t("Voix nommée partout"));
  });
  input.onkeydown=e=>{ if(e.key==="Enter"&&!e.isComposing){e.preventDefault();ok.click()} };
  const samples=groups.filter(g=>g.speaker===label).sort((a,b)=>(b.end-b.start)-(a.end-a.start)).slice(0,3).sort((a,b)=>a.start-b.start);
  if(hasSound) for(const g of samples){
    const b=button("","evidence",()=>playFrom(g.start,Math.min(g.end,g.start+7),b));
    b.append(playLabel(g.start),el("span","",g.words.slice(0,12).map(w=>edits[w.i]??w.w).filter(Boolean).join(" ")+"…"));
    details.append(b);
  }
  details.append(input,ok);
  const others=Object.keys(doc.speakers).filter(k=>k!==label);
  if(others.length){
    details.append(el("h3","",t("Ce passage est d'une autre voix")));
    for(const other of others) option(voiceName(other),()=>{
      dialog.close();
      commit({voices:Object.fromEntries(group.segs.map(n=>[n,other])),index:group.words[0].i},t("Passage attribué à {n}",{n:voiceName(other)}));
    });
  }
  input.focus();
}
let hold,suppress=false;
content.addEventListener("pointerdown",e=>{
  if(!e.target.matches(".word")) return;
  suppress=false;
  if(e.pointerType!=="mouse") hold=setTimeout(()=>{suppress=true;editWord(+e.target.dataset.index)},550);
});
for(const event of ["pointerup","pointercancel","pointermove"]) content.addEventListener(event,()=>clearTimeout(hold));
content.addEventListener("click",e=>{
  if(!e.target.matches(".word")||suppress) return;
  const i=+e.target.dataset.index;
  if(editing||e.detail===2) return editWord(i);
  const d=pending().find(d=>i>=d.first&&i<=d.last);
  if(d && active?.id!==d.id) return selectDoubt(d,true);
  if(hasSound) playFrom(words[i].start);
});
content.addEventListener("keydown",e=>{
  if(!e.target.matches(".word")) return;
  const i=+e.target.dataset.index;
  if(e.key==="Enter"){e.preventDefault();e.target.click()}
  if(e.key==="F2") editWord(i);
  if(["ArrowLeft","ArrowRight"].includes(e.key)){
    e.preventDefault(); e.stopPropagation();
    const step=e.key==="ArrowLeft"?-1:1; let j=i+step;
    while(wordNodes[j]===e.target) j+=step;
    wordNodes[j]?.focus();
  }
});
$("#rename").onclick=()=>{
  openDialog(t("Titre"),true);
  const input=el("input"); input.value=doc.title; input.maxLength=120; input.setAttribute("aria-label",t("Titre"));
  const ok=button(t("Enregistrer"),"primary full",()=>{
    dialog.close();
    change(()=>api("/jobs/"+doc.id+"/title",{method:"PATCH",json:{title:input.value}}));
  });
  input.onkeydown=e=>{ if(e.key==="Enter"&&!e.isComposing){e.preventDefault();ok.click()} };
  if(doc.title_by!=="person") details.append(el("p","sub",t("Proposé d'après la conversation. Changez-le si besoin.")));
  details.append(input,ok); input.select();
};
$("#export").onclick=()=>{
  openDialog(t("Exporter"),true);
  const name=(doc.title.replace(/[\\/:*?"<>|]+/g," ").trim()||"saidwhat").slice(0,80);
  const grab=(label,url,ext)=>option(label,()=>{
    const a=el("a"); a.href=url; a.download=name+"."+ext; document.body.append(a); a.click(); a.remove(); dialog.close();
  }).dataset.export=ext;
  const base="/api/jobs/"+doc.id;
  grab(t("Texte et compte rendu (Markdown)"),base+"/markdown?lang="+lang,"md");
  grab(t("Texte seul (TXT)"),base+"/download/txt","txt");
  grab(t("Sous-titres (SRT)"),base+"/download/srt","srt");
  grab(t("Données brutes (JSON)"),base+"/download/json","json");
  if(hasSound) grab(t("Son (MP3)"),base+"/audio","mp3");
  option(t("Copier le texte"),async()=>{
    try {
      await navigator.clipboard.writeText(groups.map(g=>(g.speaker?voiceName(g.speaker)+" : ":"")+g.words.map(w=>edits[w.i]??w.w).filter(Boolean).join(" ")).join("\n\n"));
      dialog.close(); flash(t("Texte copié"));
    } catch { flash(t("Copie refusée par le navigateur.")) }
  });
};
function eraseDialog(id,title){
  openDialog(t("Supprimer cet enregistrement ?"),true);
  details.append(el("p","sub",t("« {n} » : le son, le texte, les corrections et le compte rendu seront effacés de cette machine. Les termes appris restent dans le vocabulaire.",{n:title})));
  const row=el("div","actions");
  row.append(button(t("Supprimer"),"primary",async()=>{
    dialog.close();
    try {
      const done=await api("/jobs/"+id+"?delete_files=true&delete_audio=true",{method:"DELETE"});
      if(location.hash==="#"+id) location.hash=""; else route();
      if(done.failed.length) flash(t("Ces fichiers sont encore sur le disque : {f}",{f:done.failed.join(", ")}));
      else if(done.kept.length) flash(t("Votre fichier d'origine a été laissé en place : {f}",{f:done.kept.join(", ")}));
    } catch(e){ failed(e) }
  }),button(t("Garder"),"secondary",()=>dialog.close()));
  details.append(row);
}
$("#erase").onclick=()=>eraseDialog(doc.id,doc.title);

// --- Playback ------------------------------------------------------------------
function seekTime(time){
  stopAt=null; queue=[]; clearPlaying();
  audio.currentTime=clamp(time,0,duration); sync();
}
function clearPlaying(){
  if(!playingButton) return;
  playingButton.classList.remove("playing");
  playingButton.querySelector(".sounding")?.classList.remove("sounding");
  playingButton.querySelector("i")?.replaceWith(icon(playingButton.classList.contains("listen")?"listen":"play"));
  playingButton=null;
}
function playFrom(time,end=null,control=null,next=[]){
  if(!hasSound) return;
  if(control && playingButton===control && !audio.paused){ audio.pause(); return }
  $("#feedback").hidden=true;
  seekTime(time); stopAt=end; queue=next; playingButton=control;
  if(control){ control.classList.add("playing"); control.querySelector("i")?.replaceWith(icon("pause")) }
  playAudio();
}
function playAudio(){ audio.play().catch(e=>{ if(e.name!=="AbortError") flash(t("Lecture impossible. Réessayez.")) }) }
function excerpt(d,control){
  const seg=doc.segments[words[d.first].seg];
  playFrom(Math.max(seg.start,d.start-1.6),Math.min(seg.end+.2,d.end+1.6),control);
}
function togglePlay(){
  if(!hasSound) return;
  if(audio.paused){ if(audio.currentTime>=duration-.05) seekTime(0); lastWord=null; playAudio() }
  else audio.pause();
}
function wordAt(time){
  let lo=0, hi=starts.length-1, best=-1;
  while(lo<=hi){ const mid=lo+hi>>1; if(starts[mid]<=time+.001){best=mid;lo=mid+1} else hi=mid-1 }
  // Two voices may overlap: words are not strictly in order, look a little back.
  for(let i=best;i>=Math.max(0,best-25);i--) if(words[i].start<=time+.001 && words[i].end>time+.001) return words[i];
}
function sync(){
  if(!doc) return;
  const time=audio.currentTime;
  if(stopAt!=null && time>=stopAt && !audio.paused){
    if(queue.length){ const [from,to]=queue.shift(); stopAt=to; audio.currentTime=from }
    else { stopAt=null; audio.pause() }
  }
  $("#elapsed").textContent=fmt(time);
  seek.value=time; seek.setAttribute("aria-valuetext",t("{a} sur {b}",{a:fmt(time),b:fmt(duration)}));
  $("#cursor").style.left=100*clamp(time/duration,0,1)+"%";
  const w=wordAt(time);
  if(view==="brief" && playingButton?.querySelector(".quote")){
    let i=w?.i; while(i!=null && edits[i]==="") i--;
    const node=i!=null && playingButton.querySelector('[data-spoken="'+i+'"]');
    if(node!==lastWord){ lastWord?.classList?.remove("sounding"); node?.classList?.add("sounding"); lastWord=node }
    return;
  }
  if(view!=="text") return;
  const node=w&&wordNodes[w.i], g=groups.find(g=>g.end>time), row=g&&$("#"+g.id);
  if(!row?.classList.contains("here")){ $(".here")?.classList.remove("here"); row?.classList.add("here") }
  if(node===lastWord && (node || !$(".sounding"))) return;
  $(".sounding")?.classList.remove("sounding");
  lastWord=node;
  if(!node || audio.paused) return;
  node.classList.add("sounding");
  const pos=node.getBoundingClientRect(), box=reader.getBoundingClientRect();
  if(!dialog.open && (pos.bottom>box.bottom-36||pos.top<box.top+12)) reader.scrollTop+=pos.top-box.top-box.height*.3;
}
function tick(){ sync(); if(!audio.paused) frame=requestAnimationFrame(tick) }
audio.onplay=audio.onpause=()=>{
  cancelAnimationFrame(frame);
  const label=t(audio.paused?"Lire (Espace)":"Pause (Espace)");
  $("#play").replaceChildren(icon(audio.paused?"play":"pause"));
  $("#play").title=label; $("#play").setAttribute("aria-label",label);
  if(audio.paused) clearPlaying();
  lastWord=null; tick();
};
audio.ontimeupdate=sync;
$("#play").onclick=togglePlay;
function jump(time){ seekTime(time); if(view==="text") reveal(time) }
$("#back").onclick=()=>jump(audio.currentTime-5);
$("#forward").onclick=()=>jump(audio.currentTime+5);
$("#volume").onclick=()=>{
  audio.muted=!audio.muted;
  const label=t(audio.muted?"Réactiver le son":"Couper le son");
  $("#volume").replaceChildren(icon(audio.muted?"muted":"volume"));
  $("#volume").title=label; $("#volume").setAttribute("aria-label",label);
};
$("#speed").onclick=()=>{
  openDialog(t("Vitesse de lecture"),true);
  for(const rate of [.75,1,1.25,1.5,2]){
    const label=rate.toLocaleString(locale())+"×";
    option(label,()=>{audio.playbackRate=audio.defaultPlaybackRate=rate;$("#speed").textContent=label;dialog.close()},audio.playbackRate===rate);
  }
};

// --- The thread: one continuous line, a side per voice -----------------------------
let samples=[], clusters=[], dragging=null;
function sampleSound(){
  let k=0;
  samples=(doc.peaks||[]).map((peak,i)=>{
    const at=i/doc.peaks.length*duration;
    while(k<doc.segments.length-1 && doc.segments[k].end<at) k++;
    const s=doc.segments[k], on=s && at>=s.start-.1 && at<=s.end+.1;
    return {peak:peak<.025?0:peak,t:at,side:on?side(voiceEdits[k]??s.speaker):0};
  });
}
function wave(canvas,start,end,detail=false){
  const width=canvas.clientWidth,h=canvas.clientHeight,mid=h/2;
  canvas.setAttribute("viewBox","0 0 "+width+" "+h);
  const points=samples.filter(p=>p.t>=start && p.t<=end), step=Math.max(1,Math.round(points.length/(width*.95)));
  let path="M0 "+mid, prevX=0, prevY=mid;
  for(let i=0;i<points.length;i+=step){
    const p=points.slice(i,i+step).reduce((a,b)=>a.peak>b.peak?a:b);
    const y=mid+(p.side||(i/step%2?1:-1)*.65)*p.peak*mid*.94, px=(p.t-start)/(end-start)*width, half=(px+prevX)/2;
    path+="C"+half+" "+prevY+" "+half+" "+y+" "+px+" "+y; prevX=px; prevY=y;
  }
  canvas.replaceChildren(line(path+"L"+width+" "+mid,detail?1.2:1.55));
  if(detail) return;
  const every=[2,10,30,60,300,600].find(s=>duration/s<120)||1200; let ticks="";
  for(let i=0,n=0;i<=duration;i+=every,n++) ticks+="M"+i/duration*width+" "+h+"v-"+(n%5===0?6:2);
  const ruler=line(ticks,1); ruler.setAttribute("opacity",".34"); canvas.append(ruler);
}
function draw(){
  if(!doc||!samples.length||!seek.clientWidth) return;
  wave($("#sound"),0,duration);
  const width=seek.clientWidth; clusters=[];
  for(const d of pending()){  // points closer than a fingertip become one, with a number
    const x=d.start/duration*width, last=clusters.at(-1);
    if(last && x-last.x<30){ last.list.push(d); last.x=last.list.reduce((s,d)=>s+d.start,0)/last.list.length/duration*width }
    else clusters.push({x,list:[d]});
  }
  $("#dots").replaceChildren(...clusters.map(({x,list})=>{
    const many=list.length>1, dot=el("span","dot"+(many?" cluster":"")+(list.some(d=>d.id===active?.id)?" selected":""),many?list.length:null);
    dot.style.left=x+"px"; return dot;
  }));
}
function pointerInfo(e){
  const r=seek.getBoundingClientRect(), x=clamp(e.clientX-r.left,0,r.width);
  const near=clusters.filter(c=>Math.abs(x-c.x)<18&&Math.abs(e.clientY-r.top-r.height/2)<22);
  return {x,t:x/r.width*duration,cluster:near.sort((a,b)=>Math.abs(a.x-x)-Math.abs(b.x-x))[0]};
}
seek.onpointerdown=e=>{
  if(e.button!==0) return;
  e.preventDefault(); seek.focus({preventScroll:true}); seek.setPointerCapture(e.pointerId);
  $("#hoverTime").hidden=true; dragging={...pointerInfo(e),moved:false};
};
seek.onpointermove=e=>{
  const {x,t:time,cluster}=pointerInfo(e);
  if(!dragging){
    if(e.pointerType==="touch") return;
    const tip=$("#hoverTime"); tip.hidden=false; tip.style.left=x+"px"; seek.style.cursor=cluster?"pointer":"crosshair";
    tip.textContent=cluster?(cluster.list.length===1?asked(cluster.list[0]):t("{n} à vérifier",{n:cluster.list.length})):fmt(time);
    return;
  }
  if(!dragging.moved && Math.abs(x-dragging.x)<4) return;
  dragging.moved=true; jump(time);
  const loupe=$("#loupe"), canvas=$("#loupe svg"), span=Math.min(60,duration), start=clamp(time-span/2,0,duration-span);
  loupe.hidden=false;
  loupe.style.left=clamp(x,loupe.clientWidth/2,seek.clientWidth-loupe.clientWidth/2)+"px";
  wave(canvas,start,start+span,true);
  canvas.append(line("M"+((time-start)/span*canvas.clientWidth)+" 0v50",1));
  $("#loupe time").textContent=fmt(time);
};
seek.onpointerleave=()=>$("#hoverTime").hidden=true;
seek.onpointercancel=()=>{dragging=null;$("#loupe").hidden=true};
seek.onpointerup=e=>{
  if(!dragging) return;
  e.preventDefault();
  const {cluster,moved}=dragging; dragging=null; $("#loupe").hidden=true;
  if(!moved && cluster) cluster.list.length>1?showDoubts(cluster.list,true):selectDoubt(cluster.list[0],true);
  else jump(pointerInfo(e).t);
};
seek.oninput=()=>{ if(!dragging) jump(Number(seek.value)) };
seek.onkeydown=e=>{
  const now=audio.currentTime, times={ArrowLeft:now-1,ArrowRight:now+1,ArrowUp:now+1,ArrowDown:now-1,PageUp:now+10,PageDown:now-10,Home:0,End:duration};
  if(Object.hasOwn(times,e.key)){ e.preventDefault(); jump(times[e.key]) }
};
new ResizeObserver(draw).observe($("#thread"));
function playLabel(time){ const label=el("time","",fmt(time)); label.prepend(icon("play")); return label }

// --- Report ----------------------------------------------------------------------
function proof(item){
  // Neighbouring sentences are one passage, distant ones are played in turn.
  const ranges=[];
  for(const n of item.evidence){
    const s=doc.segments[n-1]; if(!s) continue;
    const last=ranges.at(-1);
    if(last && last.n===n-1){ last.n=n; last.to=Math.max(last.to,s.end) } else ranges.push({n,from:s.start,to:s.end});
  }
  return ranges.map(r=>[r.from,r.to]);
}
function evidence(item){
  const ranges=proof(item);
  const b=button("","evidence",()=>{
    if(!hasSound){ b.classList.toggle("playing"); return }
    playFrom(ranges[0][0],ranges[0][1],b,ranges.slice(1));
    const box=reader.getBoundingClientRect(), pos=b.getBoundingClientRect();
    if(pos.bottom>box.bottom-24||pos.top<box.top+12) reader.scrollTop+=pos.top-box.top-30;
  });
  const text=el("span","",item.text);
  if(item.who||item.when) text.append(el("strong","detail",[item.who,item.when].filter(Boolean).join(" · ")));
  if(item.why) text.append(el("span","detail",item.why));
  const quote=el("span","quote");
  let touched=false;
  for(const n of item.evidence){
    const s=doc.segments[n-1]; if(!s) continue;
    const phrase=el("span","phrase"), label=voiceEdits[n-1]??s.speaker;
    if(label) phrase.append(el("strong","",voiceName(label)+"  "));
    for(let i=s.first;i<=s.last;i++){
      if(edits[i]!=null) touched=true;
      if(edits[i]==="") continue;
      const spoken=el("span","spoken",edits[i]??words[i].w); spoken.dataset.spoken=i; phrase.append(spoken," ");
    }
    quote.append(phrase);
  }
  if(touched) text.append(el("span","detail",t("Passage corrigé")));
  text.append(quote); b.append(playLabel(ranges[0]?.[0]??0),text);
  return b;
}
function section(title,cls=""){
  const box=el("section","report"), list=el("div");
  box.append(el("h2",cls,title),list); content.append(box);
  return list;
}
function report(){
  const r=doc.report, job=doc.report_job||{};
  if(job.running==="report"){
    const list=section(t("Compte rendu"));
    list.append(el("p","busy",t("Écriture en cours")),el("p","sub",t("Avec {m}. Vous pouvez quitter cette page et revenir.",{m:job.model})));
    return;
  }
  if(job.error) content.append(el("p","error",t(job.error)));
  if(!r){
    const list=section(t("Compte rendu"));
    list.append(el("p","",t("Résumé, décisions, actions et questions ouvertes. Chaque ligne fait entendre la phrase d'où elle vient.")),
      el("p","sub",pending().length?t("Il reste {n} doutes dans le texte. Le compte rendu sera plus juste après relecture.",{n:pending().length}):t("Il s'appuie sur le texte corrigé.")),
      button(t("Écrire le compte rendu"),"primary",()=>orderReport(),"file"));
  } else {
    if(!r.verified) content.append(el("p","sub",t("La seconde vérification n'a pas abouti : ces lignes n'ont pas été recoupées.")));
    for(const [title,key] of [["Résumé","summary"],["Décisions","decisions"],["Actions","actions"],["Questions ouvertes","questions"],["À vérifier","unsure"]]){
      const items=r[key]||[];
      if(!items.length && key==="unsure") continue;
      const list=section(t(title),key==="unsure"?"flag":"");
      if(!items.length) list.append(el("p","sub",t("Aucune")));
      for(const item of items) list.append(evidence(item));
    }
  }
  questions();
  if(doc.older?.length){
    const list=section(t("Analyses précédentes"));
    for(const a of doc.older) list.append(button(a.pattern.replaceAll("_"," "),"option",async()=>{
      const mine=visit;
      try { const got=await api("/jobs/"+doc.id+"/analyses/"+encodeURIComponent(a.id)); if(mine!==visit) return; openDialog(a.pattern.replaceAll("_"," ")); details.append(el("pre","",got.content)) } catch(e){ failed(e) }
    }));
  }
  if(r){
    const made=el("div","made");
    made.append(el("span","",r.provider==="demo"?t("Compte rendu d'exemple, écrit à la main."):t("Écrit par {m}, {w}, le {d}.",{m:r.model,w:r.provider==="openrouter"?t("en ligne, par OpenRouter"):r.local===false?t("par Ollama, sur une autre machine"):t("sur votre machine"),d:day(r.at)})),
      button(t("Refaire"),"link",()=>orderReport()));
    content.append(made);
  }
}
function questions(){
  const list=section(t("Une question ?")), job=doc.report_job||{};
  const form=el("form","ask"), input=el("input"), go=el("button","primary",t("Chercher"));
  input.placeholder=t("Qu'a-t-on dit du prix ?"); input.maxLength=500; input.setAttribute("aria-label",t("Une question ?"));
  go.disabled=!!job.running;
  form.append(input,go); list.append(form);
  form.onsubmit=e=>{ e.preventDefault(); if(input.value.trim()) orderReport(input.value.trim()) };
  if(job.running==="question") list.append(el("p","busy",t("Recherche dans la conversation")));
  for(const q of doc.questions){
    list.append(el("h3","",q.question));
    if(!q.found) list.append(el("p","sub",t("Ce n'est pas dans la conversation.")));
    for(const a of q.answers) list.append(evidence(a));
  }
}
// Where the text goes is chosen here, every time, before anything leaves.
async function orderReport(question=""){
  const mine=visit, target=doc; let s;
  try { s=await api("/settings") } catch(e){ return failed(e) }
  if(mine!==visit) return;
  openDialog(t("Qui lit le texte ?"));
  if(question) details.append(el("p","sub",t("« {h} »",{h:question})));
  let choice=s[s.provider].ok?s.provider:s.ollama.ok?"ollama":s.openrouter.ok?"openrouter":"";
  const go=button(t(question?"Chercher la réponse":"Écrire le compte rendu"),"primary full",async()=>{
    dialog.close();
    try {
      await api("/settings",{method:"PUT",json:{provider:choice,ollama_model:model.value||"",openrouter_model:online.value.trim()||s.openrouter_model,online_titles:titles.checked}});
      if(mine!==visit) return;  // the agreement was for this recording only
      target.report_job=await api("/jobs/"+target.id+"/report",{json:{provider:choice,question}});
      if(mine!==visit) return;
      render(); watchReport(mine);
    } catch(e){ failed(e) }
  });
  const pick=(key,title,sub,ok)=>{
    const node=el("label","check"), radio=el("input"), text=el("span"); radio.type="radio"; radio.name="provider"; radio.value=key;
    radio.checked=choice===key; radio.disabled=!ok; radio.onchange=()=>{ choice=key; go.disabled=false };
    text.append(el("strong","",title),el("span","sub",sub)); node.append(radio,text); details.append(node);
  };
  const models=s.ollama.models||[], model=select(models.map(m=>[m,m]),s.ollama_model);
  const online=el("input"); online.value=s.openrouter_model;
  const here=s.ollama.local;
  pick("ollama",t(here?"Sur votre machine, avec Ollama":"Avec Ollama, sur une autre machine"),!s.ollama.ok?t("Ollama ne répond pas à {u}.",{u:s.ollama.url}):models.length?(here?t("Rien ne sort d'ici."):t("Le texte de la conversation est envoyé à {u}.",{u:s.ollama.url})):t("Aucun modèle installé. Lancez : ollama pull magistral"),s.ollama.ok&&models.length>0);
  if(models.length) details.append(field(t("Modèle local"),model));
  pick("openrouter",t("En ligne, par OpenRouter"),s.openrouter.ok?t("Le texte de la conversation est envoyé à openrouter.ai et au fournisseur du modèle. Le son reste ici."):t("Aucune clé : ajoutez OPENROUTER_API_KEY dans le fichier .env."),s.openrouter.ok);
  const titles=el("input"); titles.type="checkbox"; titles.checked=s.online_titles;
  if(s.openrouter.ok) details.append(field(t("Modèle en ligne"),online));
  if(s.openrouter.ok||!here){
    const node=el("label","check"), text=el("span","",t("Proposer aussi les titres en ligne")); text.append(el("span","sub",t("Sans Ollama sur cette machine, le début de chaque nouvelle conversation sera envoyé pour lui trouver un titre.")));
    node.append(titles,text); details.append(node);
  }
  go.disabled=!choice||!s[choice].ok||(choice==="ollama"&&!models.length);
  details.append(go);
}
async function watchReport(mine){
  while(mine===visit){
    await new Promise(ok=>setTimeout(ok,1500));
    if(mine!==visit) return;
    let next; try { next=await api("/jobs/"+doc.id+"/review") } catch { continue }
    if(mine!==visit) return;
    if(next.report_job?.running) continue;
    const {segments,warnings,rev,entries,redo,doubts,...rest}=next;
    if(rev!==doc.rev && !busy) Object.assign(doc,{rev,entries,redo,doubts}),derive();
    Object.assign(doc,rest); heading();
    if(view==="brief"){ const at=reader.scrollTop; render(); reader.scrollTop=at }
    else flash(next.report_job?.error?t(next.report_job.error):t("Le compte rendu est prêt."));
    return;
  }
}

// --- Vocabulary --------------------------------------------------------------------
async function vocabularyPanel(host,id,onSwitch,onChange){
  const mine=visit;
  let list, v;
  try { [list,v]=await Promise.all([api("/vocabularies"),api("/vocabularies/"+id)]) }
  catch(e){ if(mine===visit) host.append(el("p","error",e.message)); return }
  if(mine!==visit || !host.isConnected) return;
  const act=async(json,message)=>{
    try { await api("/vocabularies/"+id+"/terms",{json}); if(mine!==visit) return; await onChange(); if(message) flash(message) } catch(e){ failed(e) }
  };
  const bar=el("div","toolbar");
  bar.append(field(t("Sujet"),select(list.map(x=>[x.id,t(x.name)+" ("+x.terms+")"]),id,onSwitch)),
    button(t("Nouveau sujet"),"link",()=>{
      openDialog(t("Nouveau sujet"),true);
      const input=el("input"); input.maxLength=60; input.placeholder=t("Boulangerie, projet Atlas…"); input.setAttribute("aria-label",t("Nom du sujet"));
      const ok=button(t("Créer"),"primary full",async()=>{ try { const made=await api("/vocabularies",{json:{name:input.value}}); if(mine!==visit) return; dialog.close(); onSwitch(made.id) } catch(e){ failed(e) } });
      input.onkeydown=e=>{ if(e.key==="Enter"){e.preventDefault();ok.click()} };
      details.append(input,ok); input.focus();
    }),
    button(t("Importer un glossaire"),"link",()=>importDialog(id,onChange)));
  if(id!=="general") bar.append(button(t("Supprimer ce sujet"),"link",()=>{
    openDialog(t("Supprimer ce sujet ?"),true);
    details.append(el("p","sub",t("Les {n} termes de « {v} » seront oubliés. Les textes déjà corrigés ne changent pas.",{n:v.terms.length,v:v.name})));
    details.append(button(t("Supprimer"),"primary full",async()=>{ dialog.close(); try { await api("/vocabularies/"+id,{method:"DELETE"}); if(mine===visit) onSwitch("general") } catch(e){ failed(e) } }));
  }));
  host.append(bar);
  const form=el("form","adder"), term=el("input"), heard=el("input"), add=el("button","primary",t("Ajouter"));
  term.required=true; term.maxLength=heard.maxLength=80;
  form.append(field(t("La bonne écriture"),term),field(t("Souvent entendu (facultatif)"),heard),add);
  form.onsubmit=e=>{ e.preventDefault(); act({op:"learn",term:term.value,heard:heard.value||null},t("Ajouté au vocabulaire")) };
  host.append(form);
  if(!v.terms.length) host.append(el("p","sub",t("Aucun terme pour l'instant. Ajoutez les noms de personnes, d'entreprises et de produits de vos conversations, ou corrigez un mot dans un texte : il vous sera proposé de le retenir.")));
  for(const item of [...v.terms].sort((a,b)=>a.term.localeCompare(b.term))){
    const row=el("div","row"), text=el("span","term"), sounds=el("span","heard");
    text.append(el("strong","",item.term));
    for(const h of item.heard){
      const one=el("span","",t("« {h} »",{h})+" "), b=button("×","link",()=>act({op:"forget",term:item.term,heard:h}));
      b.style.cssText="min-width:24px;min-height:24px"; b.setAttribute("aria-label",t("Oublier « {h} »",{h})); one.append(b); sounds.append(one);
    }
    for(const [h,places] of Object.entries(item.refused)) if(places.length>1){
      const one=el("span","",t("« {h} » n'est plus proposé ",{h}));
      one.append(button(t("Rétablir"),"link",()=>act({op:"unmute",term:item.term,heard:h}))); sounds.append(one);
    }
    text.append(sounds);
    row.append(text,button(t("Oublier"),"link",()=>act({op:"forget",term:item.term},t("Terme oublié. Le texte reste inchangé."))));
    host.append(row);
  }
}
function importDialog(id,onChange){
  const mine=visit;
  openDialog(t("Importer un glossaire"));
  const area=el("textarea"), preview=el("div","preview"); area.placeholder=t("entendu | signifie")+"\nconto | Qonto\ncloud -> Claude\nMaëlle Quéré";
  area.setAttribute("aria-label",t("Glossaire à coller"));
  details.append(el("p","sub",t("Collez un tableau « entendu | signifie », un CSV, ou un nom par ligne.")),area,preview);
  const ok=button(t("Importer"),"primary full",async()=>{
    try { const done=await api("/vocabularies/"+id+"/terms",{json:{op:"import",text:area.value}}); if(mine!==visit) return; dialog.close(); await onChange(); flash(t("{n} termes ajoutés",{n:done.added})) } catch(e){ failed(e) }
  });
  ok.disabled=true; details.append(ok);
  let timer;
  area.oninput=()=>{ clearTimeout(timer); timer=setTimeout(async()=>{
    try {
      const {entries}=await api("/vocabularies/"+id+"/terms",{json:{op:"preview",text:area.value}});
      ok.disabled=!entries.length;
      preview.replaceChildren(...entries.map(e=>el("div","",(e.heard.length?e.heard.join(", ")+" → ":"")+e.term)));
    } catch(e){ failed(e) }
  },250) };
  area.focus();
}
function lexicon(){
  const list=section(t("Vocabulaire"));
  list.append(el("p","sub",t("Les noms propres et les mots du métier de ce sujet. Ils servent à repérer les doutes, jamais à changer le texte sans vous.")));
  const again=async()=>{ await refresh() };
  vocabularyPanel(list,doc.vocabulary,async id=>{
    if(await change(()=>api("/jobs/"+doc.id+"/vocabulary",{method:"PATCH",json:{vocabulary:id}}))) render();
  },again);
}
function vocabularyStage(id=store.get("vocabulary")||"general"){
  stage.replaceChildren();
  const box=el("div","library"); box.append(el("h1","",t("Vocabulaires")),el("p","sub",t("Un par sujet : une entreprise, un projet, un client.")));
  stage.append(button(t("Retour aux enregistrements"),"link",()=>location.hash=""),box);
  vocabularyPanel(box,id,next=>{store.set("vocabulary",next);vocabularyStage(next)},async()=>vocabularyStage(id));
}

// --- Home ----------------------------------------------------------------------------
const settings = { language:store.get("language")||"fr", diarize:store.get("diarize")!=="no", speakers:"", names:"" };
const chosenVocabulary = ()=>store.get("vocabulary")||"general";
function wolf(){ const s=$(".brand svg").cloneNode(true); s.setAttribute("class","sketch"); s.setAttribute("stroke-width","5"); return s }
async function home(){
  const mine=visit;
  document.title="saidwhat";
  let list, vocabularies;
  try { [list,vocabularies]=await Promise.all([api("/library"),api("/vocabularies")]) }
  catch(e){ if(mine!==visit) return; show("stage"); stage.append(el("p","error",e.message),button(t("Réessayer"),"secondary",route)); return }
  if(mine!==visit) return;
  show("stage");
  if(!vocabularies.some(v=>v.id===chosenVocabulary())) store.set("vocabulary","general");
  await window.leftover?.(stage);
  if(mine!==visit) return;
  const box=el("div","drop"+(list.length?" small":""));
  if(!list.length) box.append(wolf());
  box.append(el("h1","",t("Quelle conversation ?")),el("p","sub",t("Enregistrez un appel d'ici, ou déposez un fichier audio ou vidéo. Le son reste sur votre machine.")));
  const choices=el("div","choices");
  const call=button(t("Enregistrer un appel"),"primary",()=>startRecording(true),"listen"); call.id="recCall";
  const mic=button(t("Micro seul"),"secondary",()=>startRecording(false),"mic"); mic.id="recMic";
  choices.append(call,mic,button(t("Choisir un fichier"),"secondary",()=>$("#files").click(),"upload"));
  box.append(choices);
  const opts=el("div","settings");
  opts.append(
    field(t("Sujet"),select(vocabularies.map(v=>[v.id,t(v.name)]),chosenVocabulary(),v=>store.set("vocabulary",v))),
    field(t("Langue"),select([["fr",t("Français")],["en",t("Anglais")],["auto",t("À détecter")]],settings.language,v=>{settings.language=v;store.set("language",v)})),
    field(t("Voix"),select([["auto",t("À détecter")],...[2,3,4,5,6,7,8].map(n=>[String(n),String(n)]),["no",t("Ne pas séparer")]],settings.diarize?settings.speakers||"auto":"no",v=>{
      settings.diarize=v!=="no"; settings.speakers=/^\d+$/.test(v)?v:""; store.set("diarize",v==="no"?"no":"yes") })));
  const names=el("input","names"); names.value=settings.names; names.maxLength=1000; names.placeholder=t("Qonto, Maëlle Quéré…"); names.oninput=()=>settings.names=names.value;
  opts.append(field(t("Noms propres attendus (facultatif)"),names));
  box.append(opts); stage.append(box);
  const links=el("div","choices");
  links.append(button(t("Ouvrir l'exemple fictif"),"link",async()=>{ try { location.hash=(await api("/demo",{method:"POST"})).id } catch(e){ failed(e) } },"play"),
    button(t("Vocabulaires"),"link",()=>location.hash="vocabulary","book"));
  stage.append(links);
  if(list.length) libraryList(list,mine);
}
function stateOf(item){
  const s=item.status;
  if(s==="error") return [t("En échec"),"error-state"];
  if(!["transcribed","analyzing","done"].includes(s)) return [stepName(s),"busy"];
  if(item.to_check) return [t("{n} à vérifier",{n:item.to_check}),"flag"];
  return [item.decisions?t("Doutes traités"):t("Prêt"),"sub"];
}
const stepName = s => t({queued:"En attente",uploading:"Reçu",transcribing:"Écriture du texte",aligning:"Calage sur le son",diarizing:"Séparation des voix"}[s]||s);
function libraryList(list,mine){
  const box=el("div","library"), rows=el("div"), search=el("input","search");
  box.append(el("h2","",t("Enregistrements")));
  search.type="search"; search.placeholder=t("Chercher un titre"); search.setAttribute("aria-label",search.placeholder);
  if(list.length>6) box.append(search);
  const fill=()=>{
    const wanted=search.value.trim().toLowerCase();
    rows.replaceChildren(...list.filter(i=>i.title.toLowerCase().includes(wanted)).map(item=>{
      const row=button("","item",()=>location.hash=item.id), text=el("span"), [label,cls]=stateOf(item);
      row.dataset.id=item.id;
      text.append(el("strong","",item.title),el("span","sub",[day(item.date),item.duration?long(item.duration):"",item.voices>1?t("{n} voix ",{n:item.voices}).trim():""].filter(Boolean).join(" · ")));
      row.append(text,el("span","state "+cls,label)); return row;
    }));
  };
  search.oninput=fill; fill(); box.append(rows); stage.append(box);
  const poll=async()=>{
    if(mine!==visit || !box.isConnected) return;
    if(list.some(i=>!["transcribed","analyzing","done","error"].includes(i.status))){
      try { list=await api("/library") } catch {}
      if(mine!==visit || !box.isConnected) return;
      fill();
    }
    setTimeout(poll,2000);
  };
  setTimeout(poll,2000);
}

// --- Import and progress ---------------------------------------------------------------
async function send(file,mic=null){
  const q=new URLSearchParams({language:settings.language,diarize:settings.diarize,vocabulary:chosenVocabulary()});
  let n=+settings.speakers;
  if(n && mic) n=Math.max(1,n-1);  // you are on your own track
  if(n){ q.set("min_speakers",n); q.set("max_speakers",n) }
  const body=new FormData(); body.append("names",settings.names); body.append("file",file); if(mic) body.append("mic",mic);
  const done=await api("/upload?"+q,{method:"POST",body});
  settings.names="";
  return done.job_id;
}
async function takeFiles(files){
  files=[...files];
  if(!files.length || window.recorderBusy?.()) return;
  const mine=++visit; doc=null; location.hash && history.replaceState(null,"",location.pathname);
  show("stage");
  const box=el("div","drop"); box.append(el("h1","",t("Envoi vers saidwhat")),el("p","sub busy",files.map(f=>f.name).join(", "))); stage.append(box);
  const problems=[]; let last=null;
  for(const f of files) try { last=await send(f) } catch(e){ problems.push(f.name+" : "+e.message) }
  if(mine!==visit) { if(problems.length) flash(problems.join(" ")); return }
  if(last && files.length===1) location.hash=last;
  else { await route(); if(problems.length) stage.prepend(el("p","error",problems.join(" "))) }
}
$("#files").onchange=e=>{ takeFiles(e.target.files); e.target.value="" };
document.ondragover=e=>{ e.preventDefault(); $("#stage").classList.add("over") };
document.ondragleave=()=>$("#stage").classList.remove("over");
document.ondrop=e=>{ e.preventDefault(); $("#stage").classList.remove("over"); takeFiles(e.dataTransfer.files) };
function progress(job,mine){
  show("stage");
  const box=el("div","drop"); stage.append(box,button(t("Retour aux enregistrements"),"link",()=>location.hash=""));
  const name=job.filename.replace(/\.[^.]+$/,"");
  document.title=name+" · saidwhat";
  const fill=job=>{
    if(job.status==="error"){
      box.replaceChildren(el("p","sub",name),el("h1","",t("Le texte n'a pas pu être écrit")),el("p","error",t(job.error||"")));
      const row=el("div","choices");
      row.append(button(t("Réessayer"),"primary",async()=>{ try { await api("/jobs/"+job.id+"/retry",{method:"POST"}); route() } catch(e){ failed(e) } }),
        button(t("Supprimer"),"secondary",()=>eraseDialog(job.id,name)));
      box.append(el("p","sub",t("L'enregistrement est conservé.")),row);
      return;
    }
    const order=["uploading","transcribing","aligning","diarizing"].filter(s=>s!=="diarizing"||job.diarization_enabled);
    const at=job.status==="queued"?0:order.indexOf(job.status), steps=el("div","steps");
    order.forEach((s,i)=>{
      const label=i===0?t("Enregistrement reçu"):stepName(s), step=el("div",i===at&&i?"now":"",label);
      step.prepend(i<at||i===0?icon("check"):i===at?icon("listen"):el("span","","·")); steps.append(step);
    });
    box.replaceChildren(el("p","sub",name),el("h1","",t(job.status==="queued"?"En attente de son tour":"Écriture du texte en cours")),steps,
      el("p","sub",t("Vous pouvez quitter cette page et revenir. La toute première fois, les modèles se téléchargent : comptez plusieurs minutes.")),
      button(t("Annuler et supprimer"),"link",()=>eraseDialog(job.id,name)));
  };
  let shown="";
  const poll=async job=>{
    if(mine!==visit) return;
    if(["transcribed","analyzing","done"].includes(job.status)) return openRecording(job.id,mine).catch(failed);
    if(shown!==job.status){ shown=job.status; fill(job) }
    if(job.status==="error") return;
    await new Promise(ok=>setTimeout(ok,1000));
    let next=job; try { next=await api("/jobs/"+job.id) } catch(e){ if(e.status===404 && mine===visit) return location.hash="" }
    poll(next);
  };
  poll(job);
}

// --- Keyboard ------------------------------------------------------------------------------
$("#keys").onclick=()=>{
  openDialog(t("Raccourcis clavier"));
  for(const [key,label] of [["Espace","Lire ou mettre en pause"],["N","Doute suivant"],["O / Y","Accepter la proposition"],["X","Refuser la proposition"],["Ctrl + Z","Annuler"],["Ctrl + Maj + Z","Rétablir"],["← →","Parcourir les mots ou le fil"],["F2","Modifier le mot sélectionné"]]){
    const row=el("div","row",t(label)); row.append(el("kbd","",t(key))); details.append(row);
  }
  details.append(el("p","sub",t("Un clic sur un mot le fait entendre. Un double-clic ou un appui long permet de le modifier. Un clic sur une voix permet de la nommer.")));
};
document.addEventListener("keydown",e=>{
  if(!doc || dialog.open || $("#workspace").hidden || e.target.matches('input:not([type="range"]),textarea,select')) return;
  const key=e.key.toLowerCase();
  if(e.ctrlKey||e.metaKey){ if(key==="z"){e.preventDefault();historyStep(e.shiftKey)} return }
  if(e.altKey||e.repeat) return;
  if(key===" " && !e.target.matches("button")){ e.preventDefault(); togglePlay() }
  if(key==="n") nextDoubt();
  if(key==="escape" && editing) toggleEdit();
  if(view==="text" && active && !editing && ["o","y","x"].includes(key)) resolve([active],key!=="x");
});
let resizeFrame;
window.addEventListener("resize",()=>{ cancelAnimationFrame(resizeFrame); resizeFrame=requestAnimationFrame(()=>{ if(doc && view==="text") alignMargin() }) });
document.addEventListener("DOMContentLoaded",()=>{ translatePage(); route() });
