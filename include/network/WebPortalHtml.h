#pragma once
#include <Arduino.h>

// Сторінка самої лампи. Має працювати без інтернету, тому все в одному файлі й зі шрифтами телефону.
const char PORTAL_HTML[] PROGMEM = R"rawliteral(<!DOCTYPE html>
<html lang="uk">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="dark">
<title>Лампа</title>
<style>
:root{--room:#1b1613;--card:#26201c;--lift:#342c27;--ink:#faf4ea;--soft:#c3b6a7;--glow:#ffb37a;--on:#2a1708;--bad:#ff9a8c}
*{box-sizing:border-box;margin:0}
[hidden]{display:none!important}
body{background:radial-gradient(90% 420px at 50% -60px,#5a3a22,transparent) no-repeat,var(--room);color:var(--ink);font:16px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;padding:24px 16px calc(32px + env(safe-area-inset-bottom));min-height:100vh}
main{max-width:460px;margin:0 auto;display:flex;flex-direction:column;gap:14px}
h1{font-size:26px;line-height:1.2}
h2{font-size:18px;margin-bottom:12px}
p,.soft,summary small{color:var(--soft)}
.card{background:var(--card);border-radius:22px;padding:18px}
.stack{display:flex;flex-direction:column;gap:10px}
.row{display:flex;gap:8px;flex-wrap:wrap}
.row>*{flex:1 1 0;min-width:76px}
button,input{font:inherit;color:inherit;border:0;border-radius:14px;background:var(--lift);min-height:48px;padding:10px 14px;width:100%}
button{cursor:pointer;font-weight:600}
button.main{background:var(--glow);color:var(--on)}
button.bad{color:var(--bad)}
button[disabled]{opacity:.55}
input::placeholder{color:#a5988a}
:focus-visible{outline:3px solid var(--glow);outline-offset:2px}
label{display:block;color:var(--soft);font-size:14px;margin-bottom:6px}
input[type=range]{appearance:none;-webkit-appearance:none;padding:0;background:none;height:48px}
input[type=range]::-webkit-slider-runnable-track{height:10px;border-radius:9px;background:linear-gradient(90deg,var(--glow) var(--v,50%),var(--lift) var(--v,50%))}
input[type=range]::-moz-range-track{height:10px;border-radius:9px;background:var(--lift)}
input[type=range]::-moz-range-progress{height:10px;border-radius:9px;background:var(--glow)}
input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;width:28px;height:28px;margin-top:-9px;border-radius:50%;background:#fff}
input[type=range]::-moz-range-thumb{width:28px;height:28px;border:0;border-radius:50%;background:#fff}
#code{font-size:30px;font-weight:700;letter-spacing:.3em;text-align:center;padding-left:calc(14px + .3em)}
#modes{display:grid;grid-template-columns:repeat(auto-fill,minmax(128px,1fr));gap:8px}
#modes button{display:flex;align-items:center;gap:10px;text-align:left;font-weight:500;font-size:15px;line-height:1.2}
#modes i{flex:none;width:22px;height:22px;border-radius:50%;background:var(--c)}
#modes [aria-pressed=true]{box-shadow:inset 0 0 0 2px var(--glow);font-weight:700}
#nets{display:flex;flex-direction:column;gap:6px;max-height:264px;overflow:auto}
#nets button{display:flex;justify-content:space-between;gap:12px;text-align:left;font-weight:500}
#nets [aria-pressed=true]{box-shadow:inset 0 0 0 2px var(--glow)}
summary{cursor:pointer;font-weight:600;font-size:18px;min-height:32px}
details .stack{margin-top:16px}
.pass{display:flex;gap:8px}
.pass button{width:auto;flex:none;font-weight:500}
.err{color:var(--bad);font-weight:600;margin-bottom:12px}
.center{text-align:center;align-items:center;padding:36px 18px}
.spin{width:56px;height:56px;border-radius:50%;border:5px solid var(--lift);border-top-color:var(--glow);animation:s 1s linear infinite}
.spin.ok{border-color:#86c898;animation:none}
@keyframes s{to{transform:rotate(1turn)}}
hr{border:0;border-top:1px solid var(--lift);margin:8px 0}
progress{width:100%;height:10px;accent-color:var(--glow)}
#say{position:fixed;left:16px;right:16px;bottom:calc(16px + env(safe-area-inset-bottom));max-width:428px;margin:0 auto;background:var(--ink);color:#1b1613;border-radius:16px;padding:14px 16px;text-align:center;font-weight:500}
</style>
</head>
<body>
<main>
  <header><h1>Лампа</h1><p id="line">З'єднуюся…</p></header>

  <section class="card stack" id="lock" hidden>
    <h2>Потрібен код</h2>
    <p>Він з'явиться на екрані лампи. Цей браузер запам'ятається, і вдруге код не знадобиться.</p>
    <button class="main" id="askCode">Показати код на лампі</button>
    <form id="codeForm" class="stack" hidden>
      <label for="code">6 цифр з екрана</label>
      <input id="code" inputmode="numeric" autocomplete="one-time-code" maxlength="6" pattern="[0-9]{6}">
    </form>
  </section>

  <section class="card stack center" id="joining" hidden aria-live="polite">
    <div class="spin" id="spin"></div>
    <h2 id="joinTitle"></h2>
    <p id="joinText"></p>
  </section>

  <div id="app" class="stack" style="gap:14px" hidden>
    <section class="card" id="wifi">
      <h2>Обери свій Wi-Fi</h2>
      <p id="wifiErr" class="err" role="alert" hidden></p>
      <form id="wifiForm" class="stack">
        <div id="nets"></div>
        <div class="row"><button type="button" id="rescan">Оновити</button><button type="button" id="other">Інша мережа</button></div>
        <p class="soft" id="ghz" hidden>Лампа бачить лише мережі 2,4 ГГц. Якщо твоя прихована, впиши її назву.</p>
        <input name="ssid" id="ssid" placeholder="Назва мережі" aria-label="Назва мережі" autocomplete="off" autocapitalize="none" spellcheck="false" hidden>
        <div id="passBox" class="stack" hidden>
          <label for="pass" id="passFor">Пароль</label>
          <div class="pass"><input name="pass" id="pass" type="password" autocomplete="off" autocapitalize="none" spellcheck="false"><button type="button" id="eye">Показати</button></div>
        </div>
        <button class="main" id="join" hidden>Підключити</button>
      </form>
    </section>

    <section class="card" id="light">
      <h2>Світло</h2>
      <div id="modes"></div>
      <label for="brt" style="margin-top:16px">Яскравість, <span id="brtText"></span></label>
      <input type="range" id="brt" min="1" max="100">
      <label style="margin-top:8px">Вимкнути через</label>
      <div class="row" id="sleep"><button data-m="0">Ні</button><button data-m="15">15 хв</button><button data-m="30">30 хв</button><button data-m="60">1 год</button></div>
    </section>

    <section class="card" id="note">
      <h2>Написати на екран</h2>
      <form id="msgForm" class="stack"><input name="msg" placeholder="Напиши щось приємне" maxlength="180" required><button class="main">Показати</button></form>
    </section>

    <details class="card">
      <summary>Сервіс</summary>
      <div class="stack">
        <form id="cloudForm" class="stack">
          <label for="url">Адреса сервера</label>
          <input id="url" name="oracle_url" placeholder="https://…" inputmode="url" autocomplete="off">
          <label for="key">Ключ лампи</label>
          <input id="key" name="oracle_key" type="password" placeholder="Залиш порожнім, щоб не міняти" autocomplete="off">
          <button>Зберегти</button>
        </form>
        <hr>
        <form id="otaForm" class="stack">
          <label for="bin">Прошивка, firmware.bin</label>
          <input id="bin" type="file" accept=".bin" required>
          <progress id="otaBar" max="100" value="0" hidden></progress>
          <button>Оновити лампу</button>
        </form>
        <hr>
        <button id="rollback">Повернути попередню прошивку</button>
        <button id="reset" class="bad">Скинути всі налаштування</button>
      </div>
    </details>
  </div>
</main>
<div id="say" role="status" hidden></div>
<script>
const $=id=>document.getElementById(id);
const MODES=[["Теплий затишок","#ffb066"],["Жива свічка","#ff8a2b"],["Бурштинова свічка","#ff9a1f"],["Камін з іскрами","#ff4b12"],["Захід сонця","linear-gradient(#ffb300,#f0327a)"],["Сакура","linear-gradient(#e64cf0,#ff2f62)"],["Північне сяйво","linear-gradient(#22e36a,#0c8bd8)"],["Океанський бриз","linear-gradient(#17a4ff,#071a7a)"],["Кібер-комета","linear-gradient(90deg,#1a0f33,#9a2be0)"],["Веселка","conic-gradient(red,#ff0,#0f0,#0ff,#00f,#f0f,red)"],["Вимкнено","#16110e"],["Кольори музики","linear-gradient(#2f7de0,#c0472b)"],["Свій колір","#ff7f50"]];
let sayTimer,busy=0;
function say(t){$('say').textContent=t;$('say').hidden=false;clearTimeout(sayTimer);sayTimer=setTimeout(()=>$('say').hidden=true,3600)}
async function call(path,data){
  const opt=data?{method:'POST',body:new URLSearchParams(data)}:{};
  let r;try{r=await fetch(path,opt)}catch(e){throw Error('Лампа не відповідає')}
  const d=await r.json().catch(()=>({}));
  if(r.status===401){start();throw Error(d.err)}
  if(!r.ok)throw Object.assign(Error(d.err||'Не вийшло. Спробуй ще раз.'),d);
  return d;
}
const run=fn=>async e=>{e&&e.preventDefault&&e.preventDefault();try{await fn(e)}catch(x){say(x.message)}};

async function start(){
  let s;try{s=await(await fetch('/api/session')).json()}catch(e){$('line').textContent='Лампа не відповідає';setTimeout(start,3000);return}
  $('lock').hidden=s.ok;$('app').hidden=!s.ok;
  if(!s.ok){$('line').textContent='Ти в одній мережі з лампою';return}
  $('light').hidden=$('note').hidden=s.ap;
  if(!s.ap)$('app').insertBefore($('wifi'),document.querySelector('details'));
  $('line').textContent=s.ap?'Ще хвилина, і все запрацює':'Працює без інтернету';
  scan(false);if(!s.ap)poll();
}
$('askCode').onclick=run(async()=>{
  try{await call('/api/code',{})}catch(e){throw Error(e.wait?'Забагато спроб. Зачекай '+e.wait+' с.':e.message)}
  $('codeForm').hidden=false;$('askCode').textContent='Показати ще раз';$('code').value='';$('code').focus();
});
const login=run(async()=>{
  if(!/^\d{6}$/.test($('code').value))return;
  try{await call('/api/login',{code:$('code').value})}catch(e){$('code').value='';throw Error('Код не підійшов')}
  start();
});
$('code').oninput=login;$('codeForm').onsubmit=login;

MODES.forEach(([name,c],id)=>{
  const b=document.createElement('button'),dot=document.createElement('i');
  dot.style.setProperty('--c',c);b.append(dot,name);
  b.onclick=run(async()=>{await call('/api/cmd',{mode:id});mark(id)});
  $('modes').append(b);
});
const mark=id=>[...$('modes').children].forEach((b,i)=>b.setAttribute('aria-pressed',i===id));
const paintBrt=()=>{$('brt').style.setProperty('--v',$('brt').value+'%');$('brtText').textContent=$('brt').value+'%'};
$('brt').oninput=()=>{busy=Date.now();paintBrt()};
$('brt').onchange=run(()=>call('/api/cmd',{brt:$('brt').value}));
$('sleep').onclick=run(async e=>{const m=e.target.dataset.m;if(m===undefined)return;await call('/api/cmd',{sleep:m});say(m==='0'?'Не вимикатиметься':'Вимкнеться через '+m+' хв')});
$('msgForm').onsubmit=run(async e=>{await call('/api/msg',{msg:e.target.msg.value});e.target.reset();say('Уже на екрані')});
let polling;
async function poll(){
  clearTimeout(polling);
  if(!document.hidden)try{
    const d=await call('/api/status');mark(d.m);
    $('line').textContent=(d.oracle?'На зв\'язку з сервером':'Працює без сервера')+(d.t?', у кімнаті '+d.t.toFixed(1).replace('.',',')+'°':'');
    if(Date.now()-busy>3000){$('brt').value=d.b_pct;paintBrt()}
  }catch(e){}
  if(!$('app').hidden)polling=setTimeout(poll,3000);
}

// Прихований список не заважає: поле назви з'являється лише для мережі, якої немає в списку
function pick(ssid,enc,own){
  [...$('nets').children].forEach(x=>x.setAttribute('aria-pressed',!own&&x.dataset.ssid===ssid));
  $('ssid').hidden=$('ghz').hidden=!own;$('ssid').value=ssid;$('ssid').required=own;
  $('passBox').hidden=!enc;$('join').hidden=false;
  $('passFor').textContent=own?'Пароль':'Пароль до «'+ssid+'»';
  if(!enc)$('pass').value='';
  (own?$('ssid'):enc?$('pass'):$('join')).focus();
}
function showNets(list){
  const now=$('ssid').hidden&&$('ssid').value;
  $('nets').replaceChildren(...list.map(n=>{
    const b=document.createElement('button'),name=document.createElement('span'),s=document.createElement('span');
    b.type='button';b.dataset.ssid=n.ssid;name.textContent=n.ssid;s.className='soft';
    s.textContent=(n.enc?'':'без пароля, ')+(n.rssi>-60?'сильний':n.rssi>-75?'середній':'слабкий');
    b.append(name,s);b.setAttribute('aria-pressed',n.ssid===now);
    b.onclick=()=>{if($('ssid').value!==n.ssid)$('pass').value='';pick(n.ssid,n.enc,false)};
    return b;
  }));
}
$('other').onclick=()=>pick('',true,true);
$('eye').onclick=()=>{const show=$('pass').type==='password';$('pass').type=show?'text':'password';$('eye').textContent=show?'Сховати':'Показати'};
async function scan(again){
  try{const d=await call('/api/scan'+(again?'?refresh=1':''));$('rescan').disabled=!!d.scanning;$('rescan').textContent=d.scanning?'Шукаю…':'Оновити';if(d.scanning)setTimeout(()=>scan(false),700);else showNets(d.networks||[])}catch(e){}
}
$('rescan').onclick=()=>scan(true);
const WHY={password:['Пароль не підійшов.','Перевір великі літери та мову клавіатури.'],missing:['Не бачу цієї мережі.','Постав лампу ближче до роутера. Мережі 5 ГГц вона не бачить.'],silent:['Роутер не відповів.','Спробуй ще раз або постав лампу ближче.']};
function joinCard(title,text,ok){$('app').hidden=true;$('joining').hidden=false;$('joinTitle').textContent=title;$('joinText').textContent=text;$('spin').className=ok?'spin ok':'spin';$('line').textContent=ok?'':'Ще хвилина, і все запрацює'}
$('wifiForm').onsubmit=run(async e=>{
  const ssid=$('ssid').value.trim();
  if(!ssid)throw Error('Обери мережу зі списку');
  await call('/save',{ssid,pass:$('passBox').hidden?'':$('pass').value});
  $('wifiErr').hidden=true;clearTimeout(polling);
  joinCard('Підключаю до «'+ssid+'»','Це до 20 секунд. Не закривай сторінку.');
  const until=Date.now()+40000;
  // Поки лампа переходить на канал роутера, телефон може на мить утратити зв'язок: просто питаємо далі
  while(Date.now()<until){
    await new Promise(r=>setTimeout(r,1000));
    let d;try{d=await(await fetch('/api/join',{signal:AbortSignal.timeout?AbortSignal.timeout(4000):undefined})).json()}catch(x){continue}
    if(d.state==='ok'){joinCard('Готово!','Лампа в мережі «'+ssid+'». Поверни телефон у свій Wi-Fi і подивись на екран лампи: далі підкаже вона.',true);return}
    if(WHY[d.state]){
      $('joining').hidden=true;$('app').hidden=false;
      $('wifiErr').textContent=WHY[d.state].join(' ');$('wifiErr').hidden=false;
      $('wifiErr').scrollIntoView({block:'center'});
      if(d.state==='password')$('pass').select();
      return;
    }
  }
  joinCard('Подивись на екран лампи','Телефон утратив з\'єднання з лампою. Її екран покаже, чи вдалося підключитися.',true);
});
$('cloudForm').onsubmit=run(async e=>{await call('/api/cloud',Object.fromEntries(new FormData(e.target)));$('key').value='';say('Збережено')});
$('otaForm').onsubmit=e=>{
  e.preventDefault();
  const f=$('bin').files[0],x=new XMLHttpRequest(),d=new FormData();d.append('update',f);
  $('otaBar').hidden=false;
  x.upload.onprogress=p=>{$('otaBar').value=p.loaded/p.total*100};
  x.onload=()=>{$('otaBar').hidden=true;say(x.status===200?'Готово, лампа перезапускається':x.responseText||'Не вийшло')};
  x.onerror=()=>{$('otaBar').hidden=true;say('Зв\'язок обірвався')};
  x.open('POST','/update');x.send(d);
};
$('rollback').onclick=run(async()=>{if(confirm('Повернути попередню прошивку? Лампа перезапуститься.')){await call('/api/rollback',{});say('Лампа перезапускається')}});
$('reset').onclick=run(async()=>{if(confirm('Стерти Wi-Fi та всі налаштування лампи? Доведеться налаштувати її заново.')){await call('/api/factory-reset',{});say('Лампа перезапускається')}});
start();
</script>
</body>
</html>)rawliteral";
