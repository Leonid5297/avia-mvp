/* Общая логика: города, цены перелётов, оптимальный порядок, состояние поиска */
window.CITIES = {
  "Москва":[55.7558,37.6173],"Санкт-Петербург":[59.9311,30.3609],"Казань":[55.7963,49.1088],
  "Екатеринбург":[56.8389,60.6057],"Новосибирск":[55.0084,82.9357],"Сочи":[43.5855,39.7231],
  "Калининград":[54.7104,20.4522],"Красноярск":[56.0153,92.8932],"Иркутск":[52.2870,104.3050],
  "Владивосток":[43.1155,131.8855],"Мурманск":[68.9585,33.0827],"Уфа":[54.7388,55.9721],
  "Самара":[53.1959,50.1002],"Нижний Новгород":[56.3269,44.0075],"Пермь":[58.0105,56.2502],
  "Челябинск":[55.1644,61.4368],"Ростов-на-Дону":[47.2357,39.7015],"Краснодар":[45.0355,38.9753],
  "Тюмень":[57.1522,65.5272],"Омск":[54.9885,73.3242],"Архангельск":[64.5401,40.5433],
  "Якутск":[62.0355,129.6755],"Хабаровск":[48.4827,135.0838],"Улан-Удэ":[51.8335,107.5841],
  "Петропавловск-Камчатский":[53.0445,158.6475],"Махачкала":[42.9764,47.5024],"Волгоград":[48.7080,44.5133],
  "Воронеж":[51.6720,39.1843],"Саратов":[51.5336,46.0343],"Барнаул":[53.3547,83.7698],
  "Кемерово":[55.3547,86.0875],"Симферополь":[44.9521,34.1024],"Псков":[57.8194,28.3320],"Сыктывкар":[61.6688,50.8360]
};
const AIRLINES = ["Аэрофлот","S7 Airlines","Уральские авиалинии","Победа","Россия","Red Wings","Азимут","Nordwind","Смартавиа","iFly"];

const hash = s => { let h=2166136261; for (const ch of String(s)) h=(h^ch.codePointAt(0))*16777619>>>0; return h>>>0; };
const coord = c => window.CITIES[c] || window.CITIES[String(c||'').trim()] || (window.findCoord ? window.findCoord(c) : null);
function dist(a,b){
  const A=coord(a),B=coord(b); if(!A||!B) return 0;
  const R=6371,p=Math.PI/180, dl=(B[0]-A[0])*p, dg=(B[1]-A[1])*p;
  const x=Math.sin(dl/2)**2+Math.cos(A[0]*p)*Math.cos(B[0]*p)*Math.sin(dg/2)**2;
  return 2*R*Math.asin(Math.sqrt(x));
}
function leg(from,to,nightOk){
  const d=dist(from,to), h=hash(from+'→'+to);
  const air=AIRLINES[h%AIRLINES.length];
  const factor=0.82+((h>>>5)%36)/100;
  let price=Math.round((1450+d*3.05)*factor/50)*50;
  const mins=Math.round(d/760*60+45+((h>>>9)%25));
  let dep=(h>>>13)%24, depM=[0,10,20,25,35,40,50,55][(h>>>3)%8];
  let night = dep>=22||dep<=5;
  if(night && !nightOk){ dep=(dep+9)%12+7; night=false; price=Math.round(price*1.14/50)*50; }
  if(!night && nightOk && d>2500 && ((h>>>17)%3===0)){ dep=23; night=true; price=Math.round(price*.88/50)*50; }
  const arrM=(dep*60+depM+mins)%1440;
  return {from,to,km:Math.round(d),price,mins,air,night,
    dep:`${String(dep).padStart(2,'0')}:${String(depM).padStart(2,'0')}`,
    arr:`${String(Math.floor(arrM/60)).padStart(2,'0')}:${String(arrM%60).padStart(2,'0')}`,
    plusDay: dep*60+depM+mins>=1440,
    no:`${air.slice(0,2).toUpperCase()}${1000+(h%3800)}`};
}
function route(order,nightOk){
  const legs=[]; for(let i=0;i<order.length-1;i++) legs.push(leg(order[i],order[i+1],nightOk));
  return {order,legs,price:legs.reduce((a,l)=>a+l.price,0),mins:legs.reduce((a,l)=>a+l.mins,0)};
}
function orderOf(S){ return [S.from,...S.stops.map(s=>s.city),S.finish].filter(Boolean); }
function weights(S){
  const w={'Цена':[1,0],'Время в перелётах':[0,1],'Количество городов':[0,0]}, k=[1,.45,.15];
  let price=0,time=0;
  (S.prio||['Цена','Время в перелётах','Количество городов']).forEach((p,i)=>{
    if(w[p]){ price+=w[p][0]*k[i]; time+=w[p][1]*k[i]; }});
  return {price:price||1,time:time||.2};
}

/* ФИКС: раньше здесь был полный перебор перестановок с молчаливой обрезкой
   до 6 городов (mid.slice(0,6)) — при 7+ городах в маршруте лишние города
   просто выпадали из расчёта «оптимального» порядка, и он мог показывать
   меньше городов, чем «ваш» вариант. Заменено на точный алгоритм
   Хелда-Карпа (bitmask DP): те же гарантированно точные результаты для
   маленьких N, но БЕЗ обрезки — корректно работает вплоть до ~14 городов
   в маршруте (2^14×14² операций — доли секунды в браузере), что покрывает
   любой реалистичный сценарий использования.
   DP минимизирует суммарную ЦЕНУ маршрута напрямую — то есть «оптимальный»
   вариант гарантированно не дороже «вашего» при том же наборе городов. */
function heldKarpOrder(S){
  const mid = S.stops.filter(s=>s.city).map(s=>s.city);
  const n = mid.length;
  if(n===0) return [S.from,S.finish];
  const N = Math.min(n,14); // защитный предел на случай экстремально длинного списка
  const cities = mid.slice(0,N);
  const edgeCache = {};
  const cost = (a,b) => {
    const k=a+'→'+b;
    if(edgeCache[k]===undefined) edgeCache[k]=leg(a,b,S.night).price;
    return edgeCache[k];
  };
  const FULL = (1<<N)-1;
  const dp = Array.from({length:1<<N},()=>new Array(N).fill(Infinity));
  const par = Array.from({length:1<<N},()=>new Array(N).fill(-1));
  for(let j=0;j<N;j++) dp[1<<j][j] = cost(S.from,cities[j]);
  for(let mask=1;mask<=FULL;mask++){
    for(let j=0;j<N;j++){
      if(!(mask&(1<<j))) continue;
      const cur=dp[mask][j]; if(cur===Infinity) continue;
      for(let k=0;k<N;k++){
        if(mask&(1<<k)) continue;
        const nm=mask|(1<<k), cand=cur+cost(cities[j],cities[k]);
        if(cand<dp[nm][k]){ dp[nm][k]=cand; par[nm][k]=j; }
      }
    }
  }
  let best=Infinity,bestJ=-1;
  for(let j=0;j<N;j++){
    if(dp[FULL][j]===Infinity) continue;
    const total=dp[FULL][j]+cost(cities[j],S.finish);
    if(total<best){ best=total; bestJ=j; }
  }
  if(bestJ===-1) return [S.from,...cities,S.finish];
  const idxOrder=[]; let mask=FULL,j=bestJ;
  while(j!==-1){ idxOrder.push(j); const pj=par[mask][j]; mask^=(1<<j); j=pj; }
  idxOrder.reverse();
  const rest = mid.slice(N); // города за пределами защитного предела — дописываются в конец без переоптимизации
  return [S.from,...idxOrder.map(i=>cities[i]),...rest,S.finish];
}

function optimal(S){
  const yours=route(orderOf(S),S.night);
  const mid=S.stops.filter(s=>s.city);
  if(mid.length<2) return {yours,opt:yours};
  const order=heldKarpOrder(S);
  const r=route(order,S.night);
  const opt = r.price<yours.price ? r : yours;
  return {yours,opt};
}

/* форматирование */
const rub = n => Math.round(n).toLocaleString('ru-RU').replace(/\u00A0/g,' ')+' ₽';
const num = n => Math.round(n).toLocaleString('ru-RU').replace(/\u00A0/g,' ');
const dur = m => (m>=60? Math.floor(m/60)+' ч '+(m%60? (m%60)+' мин':'') : m+' мин').trim();
const plural = (n,a,b,c) => { const d=n%100,e=n%10; return n+' '+(d>10&&d<20?c:e===1?a:e>=2&&e<=4?b:c); };
const fmtD = d => String(d.getDate()).padStart(2,'0')+'.'+String(d.getMonth()+1).padStart(2,'0')+'.'+d.getFullYear();
const parseD = s => { const m=/^(\d{2})\.(\d{2})\.(\d{4})$/.exec(s||''); return m? new Date(+m[3],+m[2]-1,+m[1]) : null; };
const addDays = (d,n) => { const x=new Date(d); x.setDate(x.getDate()+n); return x; };
const maskDate = v => v.replace(/\D/g,'').slice(0,8).replace(/^(\d{2})(\d)/,'$1.$2').replace(/^(\d{2}\.\d{2})(\d)/,'$1.$2');

/* состояние поиска */
const DEFAULT_STATE = {
  from:'Москва', finish:'Санкт-Петербург',
  stops:[{city:'Калининград',days:2},{city:'Сочи',days:4},{city:'Казань',days:2},{city:'Екатеринбург',days:3}],
  d1:fmtD(addDays(new Date(),14)), d2:fmtD(addDays(new Date(),30)), budget:72000, night:true, daysAuto:true,
  prio:['Цена','Время в перелётах','Количество городов']
};
/* дни в городах поровну по датам поездки; остаток — первым городам */
function tripDays(S){
  const a=parseD(S.d1), b=parseD(S.d2);
  if(!a||!b) return null;
  return Math.max(1,Math.round((b-a)/864e5));
}
function distributeDays(S){
  const total=tripDays(S), n=S.stops.filter(s=>s.city).length;
  if(!total||!n) return S;
  const base=Math.max(1,Math.floor(total/n)), rest=Math.max(0,total-base*n);
  let k=0;
  S.stops.forEach(s=>{ if(!s.city) return; s.days=base+(k<rest?1:0); k++; });
  return S;
}
const KEY='aviaroute.search.v1';
function loadState(){
  let S=null;
  try{ const raw=localStorage.getItem(KEY); if(raw) S=Object.assign({},DEFAULT_STATE,JSON.parse(raw)); }catch(e){}
  if(!S) S=JSON.parse(JSON.stringify(DEFAULT_STATE));
  /* сохранённые даты в прошлом (сервер их не примет) сдвигаем вперёд, сохраняя длительность */
  const a=parseD(S.d1), b=parseD(S.d2), today=new Date(); today.setHours(0,0,0,0);
  if(a && a<today){
    const len=b&&b>a? Math.round((b-a)/864e5) : 16, start=addDays(today,14);
    S.d1=fmtD(start); S.d2=fmtD(addDays(start,len));
  }
  return S;
}
function saveState(S){ try{ localStorage.setItem(KEY,JSON.stringify(S)); }catch(e){} }
function legDates(r,S){
  const start=parseD(S.d1)||new Date(), out=[]; let cur=new Date(start);
  const daysOf=c=>{const s=S.stops.find(x=>x.city===c);return s?s.days:0};
  r.legs.forEach((l,i)=>{ out.push(new Date(cur)); cur=addDays(cur,Math.max(1,daysOf(r.order[i+1]))); });
  return out;
}
