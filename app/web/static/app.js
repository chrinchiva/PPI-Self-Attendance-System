/* PPI UI helpers: theme, toasts, live refresh, count-up, busy buttons, copy, confirm, tabs */
(function(){
const H=document.documentElement, LS=localStorage;
const get=(k,d)=>{try{return LS.getItem(k)||d}catch(e){return d}}, set=(k,v)=>{try{LS.setItem(k,v)}catch(e){}};
function apply(){
  let th=get('ppi.theme','light'); if(th==='auto')th=matchMedia('(prefers-color-scheme:dark)').matches?'dark':'light';
  H.dataset.theme=th; H.dataset.density=get('ppi.density','comfortable'); H.dataset.motion=get('ppi.motion','on');
  H.style.setProperty('--accent',get('ppi.accent','#2563eb')); H.style.setProperty('--side',get('ppi.side',th==='dark'?'#080d18':'#0f172a'));
  H.style.setProperty('--fs',get('ppi.fs','14')+'px');
}
apply();
window.PPI={apply,set,get,
  setPref(k,v){set('ppi.'+k,v);apply();document.querySelectorAll('[data-pref]').forEach(markPref)}};
function markPref(el){const [k,v]=el.dataset.pref.split('=');el.classList.toggle('on',get('ppi.'+k,'')==v)}
document.addEventListener('DOMContentLoaded',()=>{
  document.querySelectorAll('[data-pref]').forEach(el=>{markPref(el);el.addEventListener('click',()=>{const [k,v]=el.dataset.pref.split('=');PPI.setPref(k,v)})});
  const ac=document.getElementById('accentPick'); if(ac){ac.value=get('ppi.accent','#2563eb');ac.addEventListener('input',e=>PPI.setPref('accent',e.target.value))}
  const sd=document.getElementById('sidePick'); if(sd){sd.addEventListener('input',e=>PPI.setPref('side',e.target.value))}
  // toasts
  const wrap=document.querySelector('.toast-wrap');
  if(wrap) wrap.querySelectorAll('.toast').forEach((t,i)=>setTimeout(()=>{t.classList.add('out');setTimeout(()=>t.remove(),400)},5500+i*600));
  // count up
  document.querySelectorAll('[data-count]').forEach(el=>countUp(el));
  // busy buttons + top progress bar
  const bar=document.getElementById('topbar');
  document.querySelectorAll('form').forEach(f=>f.addEventListener('submit',e=>{
    if(f.dataset.confirm&&!confirm(f.dataset.confirm)){e.preventDefault();return}
    const b=f.querySelector('button:not([type=button])'); if(b){b.classList.add('busy');setTimeout(()=>b.disabled=true,0)}
    if(bar){bar.style.width='70%'}
  }));
  window.addEventListener('beforeunload',()=>{if(bar)bar.style.width='90%'});
  document.addEventListener('click',e=>{const c=e.target.closest('[data-copy]'); if(!c)return;
    navigator.clipboard.writeText(c.dataset.copy).then(()=>{const o=c.textContent;c.textContent='✔ Copied';setTimeout(()=>c.textContent=o,1500)})});
  document.querySelectorAll('.tabs a[data-tab]').forEach(a=>a.addEventListener('click',()=>showTab(a.dataset.tab)));
  if(document.querySelector('.tabs')) showTab((location.hash||'').slice(1)||document.querySelector('.tabs a[data-tab]')?.dataset.tab);
  // clock
  const ck=document.getElementById('clock'); if(ck){const t=()=>ck.textContent=new Date().toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false});t();setInterval(t,1000)}
  // click-to-sort on <table class="sortable">
  document.querySelectorAll('table.sortable').forEach(t=>{t.querySelectorAll('thead th').forEach((th,i)=>{th.style.cursor='pointer';th.title='Click to sort';
    th.addEventListener('click',()=>{const dir=th.dataset.dir==='asc'?'desc':'asc';t.querySelectorAll('thead th').forEach(x=>delete x.dataset.dir);th.dataset.dir=dir;
      const rows=[...t.tBodies[0].rows].filter(r=>!r.classList.contains('total'));const tot=[...t.tBodies[0].rows].filter(r=>r.classList.contains('total'));
      const val=r=>{const c=r.cells[i].dataset.v??r.cells[i].textContent.trim();const n=parseFloat(c.replace(/[:%]/g,''));return isNaN(n)||/[a-zA-Z\u1780-\u17ff]/.test(c)?c.toLowerCase():n};
      rows.sort((a,b)=>{const x=val(a),y=val(b);return (x>y?1:x<y?-1:0)*(dir==='asc'?1:-1)});rows.forEach(r=>t.tBodies[0].appendChild(r));tot.forEach(r=>t.tBodies[0].appendChild(r))})})});
  // live table search: <input data-search="tableId">
  document.querySelectorAll('[data-search]').forEach(inp=>{
    const tbl=document.getElementById(inp.dataset.search); if(!tbl)return;
    const cnt=document.querySelector('[data-found="'+inp.dataset.search+'"]');
    const run=()=>{const q=inp.value.trim().toLowerCase();let n=0;
      tbl.querySelectorAll('tbody tr').forEach(tr=>{if(tr.querySelector('td.empty')||tr.classList.contains('total')){return}const ok=!q||tr.textContent.toLowerCase().includes(q);tr.style.display=ok?'':'none';if(ok)n++});
      if(cnt)cnt.textContent=n+' shown'};
    inp.addEventListener('input',run);run()});
  // bot status chip on every page
  const bc=document.getElementById('botChip');
  if(bc){const upd=async()=>{try{const r=await fetch('/api/status',{credentials:'same-origin'});if(r.redirected||r.status===401){location.href='/login';return}
      const j=await r.json(),b=j.bot;bc.className='chip '+(b.online?'ok':'bad');
      bc.innerHTML=b.online?'<span class="dot"></span> Bot online'+(b.username?' @'+b.username:''):'<span class="dot off"></span> Bot OFFLINE';
      bc.title=b.online?'Heartbeat '+b.age+'s ago':(b.age===null?'The bot has never reported. Run start.bat':'No heartbeat for '+b.age+'s. Is the Bot window closed?');
      const uc=document.getElementById('updChip');if(uc){if(j.update&&j.update.newer){uc.style.display='';uc.innerHTML='⬆ Update '+j.update.latest}else uc.style.display='none'}
    }catch(e){bc.className='chip bad';bc.innerHTML='<span class="dot off"></span> Server unreachable'}};
    upd();setInterval(upd,10000)}
  // live refresh
  const live=document.querySelector('[data-live]'); if(live) startLive(live);
});
function showTab(id){document.querySelectorAll('.tabs a[data-tab]').forEach(a=>a.classList.toggle('on',a.dataset.tab===id));
  document.querySelectorAll('.pane').forEach(p=>p.classList.toggle('on',p.id===id)); if(id)history.replaceState(null,'','#'+id);
  setTimeout(()=>window.dispatchEvent(new Event('resize')),50)}
function countUp(el){const to=+el.dataset.count,from=+(el.dataset.from||0);if(H.dataset.motion==='off'||to===from){el.textContent=to;return}
  const t0=performance.now();(function f(t){const p=Math.min((t-t0)/600,1);el.textContent=Math.round(from+(to-from)*p);if(p<1)requestAnimationFrame(f);else el.dataset.from=to})(t0)}
function startLive(box){
  const url=box.dataset.live, every=(+box.dataset.every||20)*1000, chip=document.getElementById('liveChip'), when=document.getElementById('liveWhen');
  let fails=0;
  async function tick(){
    try{const r=await fetch(url,{headers:{'X-Partial':'1'},credentials:'same-origin'});
      if(r.status===401||r.redirected){location.href='/login';return}
      if(!r.ok)throw 0; const html=await r.text(); const prev={};
      box.querySelectorAll('[data-count]').forEach(e=>prev[e.dataset.key||e.id]=e.dataset.count);
      box.innerHTML=html;
      box.querySelectorAll('[data-count]').forEach(e=>{e.dataset.from=prev[e.dataset.key||e.id]||0;countUp(e)});
      fails=0; if(chip){chip.innerHTML='<span class="dot"></span> LIVE'} if(when)when.textContent=new Date().toLocaleTimeString([], {hour12:false});
    }catch(e){fails++; if(chip&&fails>=2){chip.innerHTML='<span class="dot off"></span> OFFLINE - retrying'}}
  }
  setInterval(tick,every); document.addEventListener('visibilitychange',()=>{if(!document.hidden)tick()});
}
})();
