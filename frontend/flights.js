/* Общая логика: города, цены перелётов, оптимальный порядок, состояние поиска */
const AIRLINES = ["Аэрофлот","S7 Airlines","Уральские авиалинии","Победа","Россия","Red Wings","Азимут","Nordwind","Смартавиа","iFly"];
const TRANSPORT_LABELS = {plane:'Самолёты',train:'Поезда',bus:'Автобусы'};
const TRANSPORT_MODES = Object.keys(TRANSPORT_LABELS);

const hash = s => { let h=2166136261; for (const ch of String(s)) h=(h^ch.codePointAt(0))*16777619>>>0; return h>>>0; };
const coord = c => window.findCoord(c);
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
  return {from,to,km:Math.round(d),price,mins,air,night,mode:'plane',direct:true,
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
  const optimized=mid.length<2?yours:route(heldKarpOrder(S),S.night);
  const opt=optimized.price<yours.price?optimized:yours;
  if(!S.transport_modes.includes('plane')){
    const order=yours.order;
    const legs=order.slice(1).map((to,i)=>({from:order[i],to,km:dist(order[i],to),mode:null,air:'Нет данных',no:'',missing:true}));
    const unavailable={order,legs,price:0,mins:0,complete:false};
    return {yours:unavailable,opt:unavailable,alternatives:[{kind:'overall',route:opt}],overallKind:'overall'};
  }
  return {yours,opt,overallKind:opt===yours?'yours':'opt'};
}

const ROUTE_LABELS = {
  yours:{title:'Ваш порядок',subtitle:'Города в указанной последовательности'},
  opt:{title:'Оптимальный порядок',subtitle:'Баланс цены и времени в дороге'},
  overall:{title:'Оптимальный среди всех видов транспорта',subtitle:'Баланс цены и времени в дороге'},
  cheap:{title:'Самый дешёвый маршрут',subtitle:'Минимальная стоимость среди всех видов транспорта'},
  fast:{title:'Самый быстрый',subtitle:'Минимальное время в пути'},
  train:{title:'Вариант с поездом',subtitle:'По данным Яндекс Расписаний'},
  bus:{title:'Вариант с автобусом',subtitle:'По данным Яндекс Расписаний'},
  schedule:{title:'Маршрут по расписанию',subtitle:'Цены на часть билетов уточняются'},
  other:{title:'Другой вариант',subtitle:'Те же города, другая последовательность или транспорт'}
};

function routeSignature(r){
  return JSON.stringify(r.legs.map(l=>[l.from,l.to,l.mode,l.date,
    (l.flight||l.schedule)?.departure_at,(l.flight||l.schedule)?.arrival_at]));
}

function demoAlternative(S, yours, opt){
  const seen=new Set([routeSignature(yours),routeSignature(opt)]);
  let other=null;
  for(let i=1;i<opt.order.length-2;i++){
    const order=[...opt.order];
    [order[i],order[i+1]]=[order[i+1],order[i]];
    const candidate=route(order,S.night);
    if(!seen.has(routeSignature(candidate))&&(!other||candidate.price<other.price)) other=candidate;
  }
  return other?[{kind:'other',route:other}]:[];
}

function routeChoices(S){
  const {yours,opt,alternatives,overallKind}=window.optimal(S);
  const candidates=[{kind:'yours',route:yours},{kind:'opt',route:opt},...(alternatives??demoAlternative(S,yours,opt))];
  const unique=new Map();
  for(const {kind,route} of candidates){
    const key=routeSignature(route);
    const entry=unique.get(key);
    if(entry) entry.kinds.push(kind);
    else unique.set(key,{kind,route,kinds:[kind]});
  }
  const choices=[...unique.values()];
  const overall=choices.find(({kinds})=>kinds.includes(overallKind));
  if(overall&&!overall.kinds.includes('overall')) overall.kinds.push('overall');
  const minPrice=Math.min(...choices.filter(({route})=>route.complete!==false).map(({route})=>route.price));
  const cheapest=choices.find(({route})=>route.complete!==false&&route.price===minPrice);
  const limited=S.transport_modes.length<TRANSPORT_MODES.length;
  const transport=S.transport_modes.map(mode=>TRANSPORT_LABELS[mode].toLowerCase()).join(', ');
  const singleMode={plane:'на самолётах',train:'на поездах',bus:'на автобусах'}[S.transport_modes[0]];
  return choices.map(choice=>{
    const {kind,route}=choice;
    let {title,subtitle}=ROUTE_LABELS[kind];
    if(limited&&kind==='yours') subtitle+=` · ${transport}`;
    if(limited&&kind==='opt') title+=S.transport_modes.length===1?` ${singleMode}`:' с выбранным транспортом';
    if(limited&&choice===overall&&kind!=='overall') subtitle+=' · лучший среди всех видов транспорта';
    if(choice===cheapest){
      if(kind==='yours') title+=' · самый дешёвый';
      else if(route.order.length===yours.order.length&&route.order.every((city,i)=>city===yours.order[i])){
        title='Самый дешёвый в вашем порядке';
        if(kind==='overall') subtitle='Лучший баланс цены и времени среди всех видов транспорта';
      }else if(kind!=='cheap') subtitle+=' · минимальная цена';
    }
    return {...choice,title,subtitle,cheapest:choice===cheapest};
  });
}

/* форматирование */
const rub = n => Math.round(n).toLocaleString('ru-RU').replace(/\u00A0/g,' ')+' ₽';
const num = n => Math.round(n).toLocaleString('ru-RU').replace(/\u00A0/g,' ');
const dur = m => (m>=60? Math.floor(m/60)+' ч '+(m%60? (m%60)+' мин':'') : m+' мин').trim();
const plural = (n,a,b,c) => { const d=n%100,e=n%10; return n+' '+(d>10&&d<20?c:e===1?a:e>=2&&e<=4?b:c); };
const fmtD = d => String(d.getDate()).padStart(2,'0')+'.'+String(d.getMonth()+1).padStart(2,'0')+'.'+d.getFullYear();
const parseD = s => {
  const m=/^(\d{2})\.(\d{2})\.(\d{4})$/.exec(s||'');
  if(!m) return null;
  const date=new Date(+m[3],+m[2]-1,+m[1]);
  return fmtD(date)===s?date:null;
};
const addDays = (d,n) => { const x=new Date(d); x.setDate(x.getDate()+n); return x; };
const maskDate = v => v.replace(/\D/g,'').slice(0,8).replace(/^(\d{2})(\d)/,'$1.$2').replace(/^(\d{2}\.\d{2})(\d)/,'$1.$2');

/* состояние поиска */
const DEFAULT_STATE = {
  from:'Москва', finish:'Санкт-Петербург',
  stops:[{city:'Калининград',days:2},{city:'Сочи',days:4},{city:'Казань',days:2},{city:'Екатеринбург',days:3}],
  d1:fmtD(addDays(new Date(),14)), d2:fmtD(addDays(new Date(),30)), night:true, daysAuto:true,
  transport_modes:TRANSPORT_MODES, direct_only:false,
  prio:['Цена','Время в перелётах','Количество городов']
};
/* дни в городах поровну по датам поездки; остаток — первым городам */
function tripDays(S){
  const a=parseD(S.d1), b=parseD(S.d2);
  if(!a||!b||b<a) return null;
  return Math.round((b-a)/864e5);
}
function distributeDays(S){
  const duration=tripDays(S), stops=S.stops.filter(s=>s.city);
  if(duration===null||!stops.length) return S;
  const total=Math.max(duration,stops.length);
  if(total!==duration) S.d2=fmtD(addDays(parseD(S.d1),total));
  const base=Math.floor(total/stops.length), rest=total%stops.length;
  stops.forEach((stop,i)=>{ stop.days=base+(i<rest?1:0); });
  return S;
}
function totalStayDays(S){
  return S.stops.reduce((total,{city,days})=>city?total+days:total,0);
}
function syncStayDays(S){
  if(S.daysAuto!==false) return distributeDays(S);
  const start=parseD(S.d1), days=totalStayDays(S);
  if(start&&days&&!S.finishDateOverride) S.d2=fmtD(addDays(start,days));
  return S;
}
function setTripDate(S,key,value){
  S[key]=value;
  if(key==='d2'&&S.daysAuto===false) S.finishDateOverride=true;
  syncStayDays(S);
}
function changeStopDays(S,stop,delta){
  if(!stop.city) return;
  const previousDays=stop.days;
  stop.days=Math.max(1,stop.days+delta);
  if(stop.days===previousDays) return;
  S.daysAuto=false;
  S.finishDateOverride=false;
  syncStayDays(S);
}
const KEY='aviaroute.search.v1';
function loadState(){
  let S=null;
  try{ const raw=localStorage.getItem(KEY); if(raw) S=Object.assign({},DEFAULT_STATE,JSON.parse(raw)); }catch(e){}
  if(!S) S=JSON.parse(JSON.stringify(DEFAULT_STATE));
  if(S.from!=='') S.from=window.findCity(S.from)?.name||DEFAULT_STATE.from;
  if(S.finish!=='') S.finish=window.findCity(S.finish)?.name||DEFAULT_STATE.finish;
  S.stops=S.stops.map(s=>({...s,city:window.findCity(s.city)?.name||''}));
  const savedModes=Array.isArray(S.transport_modes)?S.transport_modes:TRANSPORT_MODES;
  S.transport_modes=TRANSPORT_MODES.filter(mode=>savedModes.includes(mode));
  if(!S.transport_modes.length) S.transport_modes=[...TRANSPORT_MODES];
  S.direct_only=S.direct_only===true;
  /* сохранённые даты в прошлом (сервер их не примет) сдвигаем вперёд, сохраняя длительность */
  const a=parseD(S.d1), b=parseD(S.d2), today=new Date(); today.setHours(0,0,0,0);
  if(a && a<today){
    const len=b&&b>a? Math.round((b-a)/864e5) : 16, start=addDays(today,14);
    S.d1=fmtD(start); S.d2=fmtD(addDays(start,len));
  }
  return syncStayDays(S);
}
function saveState(S){ try{ localStorage.setItem(KEY,JSON.stringify(S)); }catch(e){} }
function legDates(r,S){
  const start=parseD(S.d1)||new Date(), out=[]; let cur=new Date(start);
  const daysOf=c=>{const s=S.stops.find(x=>x.city===c);return s?s.days:0};
  r.legs.forEach((l,i)=>{ out.push(new Date(cur)); cur=addDays(cur,Math.max(1,daysOf(r.order[i+1]))); });
  return out;
}
