/* API-клиент. Все запросы — относительными путями (/api/...).
   Режим выбирается параметром адреса:
     ?mock=1  — только мок (логика flights.js), сервер не нужен;
     без параметра — «авто»: пробуем сервер, при недоступности откатываемся на мок
     (так сайт работает и на GitHub Pages, где бэкенда нет).
   Внутренний формат маршрута для интерфейса прежний: {order:[названия], legs:[...], price, mins}. */
(function(){
  const params = new URLSearchParams(location.search);
  const FORCE_MOCK = params.get('mock') === '1' || location.protocol === 'file:';
  const API_TIMEOUT_MS = 20000;
  const MODE_LABEL = { plane:'Самолёт', train:'Поезд', bus:'Автобус' };

  const mockOptimal = window.optimal;        // старый расчёт из flights.js
  const mockLegDates = window.legDates;
  const cache = { key:null, data:null, error:null };
  const status = { mode: FORCE_MOCK ? 'mock' : 'pending', message: FORCE_MOCK ? 'демо-режим: аккаунт и данные хранятся в браузере' : '' };

  const norm = s => String(s||'').toLowerCase().replace(/ё/g,'е').trim();
  const toISO = d => `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;

  /* ---- сессия (JWT) ----
     Токены лежат в localStorage: так сессия переживает перезагрузку. Минус — их может прочитать
     любой XSS на странице, поэтому весь пользовательский текст в разметке экранируется (esc()),
     а access-токен короткоживущий (15 мин); refresh отзывается выходом и сменой пароля. */
  const AUTH_KEY = 'aviaroute.auth.v1', USER_KEY = 'aviaroute.user.v1';
  const PUBLIC_AUTH = ['/api/auth/login/', '/api/auth/register/', '/api/auth/refresh/'];
  const readJSON = k => { try{ return JSON.parse(localStorage.getItem(k)); }catch(e){ return null; } };
  const writeJSON = (k, v) => { try{ v == null ? localStorage.removeItem(k) : localStorage.setItem(k, JSON.stringify(v)); }catch(e){} };
  const session = { tokens: readJSON(AUTH_KEY), user: readJSON(USER_KEY) };
  const listeners = [];
  const emitAuth = () => listeners.forEach(f => { try{ f(); }catch(e){ console.error(e); } });

  function setTokens(data){
    session.tokens = { access: data.access, refresh: data.refresh };
    writeJSON(AUTH_KEY, session.tokens);
  }
  function setUser(user){
    session.user = user;
    const { avatar, ...light } = user || {};     /* фото в кэш для шапки не кладём: большое */
    writeJSON(USER_KEY, user ? light : null);
  }
  function clearSession(){
    session.tokens = null; session.user = null;
    writeJSON(AUTH_KEY, null); writeJSON(USER_KEY, null);
    emitAuth();
  }
  function jwtExp(token){
    try{ return JSON.parse(atob(token.split('.')[1].replace(/-/g,'+').replace(/_/g,'/'))).exp; }catch(e){ return 0; }
  }

  class ApiError extends Error {
    constructor(message, status, fields, network){
      super(message); this.status = status; this.fields = fields || {};
      this.network = !!network; this.business = status === 400;
    }
  }

  async function send(path, { method = 'GET', json, token } = {}){
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), API_TIMEOUT_MS);
    const headers = {};
    if(json !== undefined) headers['Content-Type'] = 'application/json';
    if(token) headers['Authorization'] = 'Bearer ' + token;
    let resp;
    try{
      resp = await fetch(path, { method, headers, signal: ctrl.signal, body: json === undefined ? undefined : JSON.stringify(json) });
    }catch(e){
      throw new ApiError('Сервер недоступен. Проверьте, что бэкенд запущен.', 0, null, true);
    }finally{ clearTimeout(timer); }
    let body = null;
    if(resp.status !== 204){ try{ body = await resp.json(); }catch(e){} }
    if(!resp.ok) throw new ApiError((body && body.error) || ('Ошибка сервера ' + resp.status), resp.status, body && body.fields);
    return body;
  }

  let refreshing = null;
  function refreshTokens(){
    if(!session.tokens) return Promise.reject(new ApiError('Нужен вход', 401));
    if(!refreshing){
      refreshing = send('/api/auth/refresh/', { method: 'POST', json: { refresh: session.tokens.refresh } })
        .then(d => { setTokens(d); })
        .catch(e => { if(e.status === 401 || e.status === 400) clearSession(); throw e; })   /* сеть упала — сессию не трогаем */
        .finally(() => { refreshing = null; });
    }
    return refreshing;
  }

  /* Запрос с токеном: заранее обновляет истекающий access, а на 401 пробует один раз обновить и повторить. */
  async function request(path, options = {}){
    const useAuth = options.auth !== false && !PUBLIC_AUTH.includes(path.split('?')[0]);
    if(useAuth && session.tokens && jwtExp(session.tokens.access) - Date.now() / 1000 < 30){
      try{ await refreshTokens(); }catch(e){ /* продолжим без токена или с тем, что есть */ }
    }
    const token = () => (useAuth && session.tokens) ? session.tokens.access : null;
    try{
      return await send(path, { ...options, token: token() });
    }catch(e){
      if(e.status === 401 && useAuth && session.tokens){
        await refreshTokens();                      /* бросит, если сессия мертва */
        return send(path, { ...options, token: token() });
      }
      throw e;
    }
  }

  const Auth = {
    isIn: () => !!session.tokens,
    get user(){ return session.user; },
    onChange: f => listeners.push(f),
    async register(body){ return this._enter(await request('/api/auth/register/', { method: 'POST', json: body })); },
    async login(body){ return this._enter(await request('/api/auth/login/', { method: 'POST', json: body })); },
    _enter(data){
      setTokens(data); setUser(data.user);
      cache.key = cache.data = null;   /* расчёт, сделанный анонимно, перечитаем с токеном — тогда он попадёт в историю */
      emitAuth(); return data.user;
    },
    async logout(){
      try{ if(session.tokens) await request('/api/auth/logout/', { method: 'POST' }); }catch(e){}
      clearSession();
    },
    async refreshUser(){ const u = await request('/api/profile/'); setUser(u); emitAuth(); return u; },
    async updateProfile(patch){ const u = await request('/api/profile/', { method: 'PATCH', json: patch }); setUser(u); emitAuth(); return u; },
    async changePassword(body){ setTokens(await request('/api/profile/password/', { method: 'POST', json: body })); },
    async listSaved(){ return (await request('/api/saved-routes/')).results; },
    async save(item){ return request('/api/saved-routes/', { method: 'POST', json: item }); },
    async unsave(id){ return request('/api/saved-routes/' + id + '/', { method: 'DELETE' }); },
    async listHistory(){ return (await request('/api/history/')).results; },
    async removeHistory(id){ return request('/api/history/' + id + '/', { method: 'DELETE' }); },
    async clearHistory(){ return request('/api/history/', { method: 'DELETE' }); }
  };


  /* ---- демо-режим без сервера (GitHub Pages) ----
     Если /api/health/ недоступен (или ?mock=1), аккаунт, сохранённые маршруты и история живут в localStorage
     браузера: формы работают так же, но данные не покидают устройство. Только для демонстрации —
     хэш пароля в браузере не заменяет серверную защиту. */
  let serverProbe = null;
  const serverUp = () => serverProbe || (serverProbe = FORCE_MOCK ? Promise.resolve(false) : (async () => {
    try{
      const ctrl = new AbortController(), t = setTimeout(() => ctrl.abort(), 4000);
      const r = await fetch('/api/health/', { signal: ctrl.signal }); clearTimeout(t);
      return r.ok && (await r.json()).status === 'ok';
    }catch(e){ return false; }
  })());
  const isLocal = async () => !(await serverUp());

  const DB_KEY = 'aviaroute.localdb.v1';
  const db = () => readJSON(DB_KEY) || { users: {}, saved: {}, history: {}, next: 1 };
  const commit = d => {
    try{ localStorage.setItem(DB_KEY, JSON.stringify(d)); }
    catch(e){ throw new ApiError('Не хватает места в браузере — удалите фото или историю.', 400); }
  };
  async function sha(text){
    if(window.crypto && crypto.subtle){
      const buf = await crypto.subtle.digest('SHA-256', new TextEncoder().encode('aviaroutes:' + text));
      return [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2, '0')).join('');
    }
    return 'p:' + btoa(unescape(encodeURIComponent(text)));
  }
  const fail = (msg, field, status = 400) => new ApiError(msg, status, field ? { [field]: [msg] } : {});
  function passwordProblem(pw){
    if(pw.length < 8) return 'Введённый пароль слишком короткий. Он должен содержать как минимум 8 символов.';
    if(/^\d+$/.test(pw)) return 'Введённый пароль состоит только из цифр.';
    if(['password', 'qwerty123', '12345678'].includes(pw.toLowerCase())) return 'Введённый пароль слишком широко распространён.';
  }
  const me = d => {
    const email = session.tokens && session.tokens.email, u = email && d.users[email];
    if(!u) throw fail('Нужен вход', null, 401);
    return u;
  };
  const publicUser = (d, u) => ({ id: u.id, email: u.email, first_name: u.first_name, last_name: u.last_name, phone: u.phone,
    home_city: u.home_city, avatar: u.avatar, date_joined: u.date_joined,
    saved_count: (d.saved[u.email] || []).length, history_count: (d.history[u.email] || []).length });
  const sortNew = list => [...list].sort((a, b) => b.id - a.id);

  const Local = {
    _enter(u, d){
      session.tokens = { access: 'local', refresh: 'local', email: u.email };
      writeJSON(AUTH_KEY, session.tokens);
      const pu = publicUser(d, u); setUser(pu);
      cache.key = cache.data = null; emitAuth(); return pu;
    },
    async register({ email, password, first_name }){
      const d = db(); email = String(email || '').trim().toLowerCase();
      if(!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) throw fail('Введите правильный адрес электронной почты.', 'email');
      if(d.users[email]) throw fail('Пользователь с таким email уже зарегистрирован.', 'email');
      const problem = passwordProblem(password || ''); if(problem) throw fail(problem, 'password');
      const u = { id: d.next++, email, pw: await sha(password), first_name: first_name || '', last_name: '', phone: '',
        home_city: '', avatar: '', date_joined: new Date().toISOString() };
      d.users[email] = u; commit(d); return this._enter(u, d);
    },
    async login({ email, password }){
      const d = db(), u = d.users[String(email || '').trim().toLowerCase()];
      if(!u || u.pw !== await sha(password || '')) throw fail('Неверный email или пароль.', null, 401);
      return this._enter(u, d);
    },
    async logout(){ clearSession(); },
    async refreshUser(){ const d = db(), u = me(d), pu = publicUser(d, u); setUser(pu); emitAuth(); return pu; },
    async updateProfile(patch){
      const d = db(), u = me(d);
      if('phone' in patch && !/^[0-9+()\-\s]*$/.test(patch.phone)) throw fail('Телефон: цифры, пробелы, + - ( ).', 'phone');
      if(patch.avatar && !/^data:image\/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+$/.test(patch.avatar)) throw fail('Фото должно быть изображением JPEG, PNG или WebP.', 'avatar');
      ['first_name', 'last_name', 'phone', 'home_city', 'avatar'].forEach(k => { if(k in patch) u[k] = patch[k]; });
      commit(d); const pu = publicUser(d, u); setUser(pu); emitAuth(); return pu;
    },
    async changePassword({ old_password, new_password }){
      const d = db(), u = me(d);
      if(u.pw !== await sha(old_password || '')) throw fail('Текущий пароль указан неверно.', 'old_password');
      const problem = passwordProblem(new_password || ''); if(problem) throw fail(problem, 'new_password');
      u.pw = await sha(new_password); commit(d);
    },
    async listSaved(){ const d = db(); return sortNew(d.saved[me(d).email] || []); },
    async save(item){
      const d = db(), u = me(d), list = d.saved[u.email] = d.saved[u.email] || [];
      const existing = list.find(x => x.key === item.key); if(existing) return existing;
      const row = { id: d.next++, key: item.key, title: item.title || '', state: item.state, summary: item.summary || {}, created_at: new Date().toISOString() };
      list.push(row); commit(d); return row;
    },
    async unsave(id){ const d = db(), u = me(d); d.saved[u.email] = (d.saved[u.email] || []).filter(x => x.id !== id); commit(d); },
    async listHistory(){ const d = db(); return sortNew(d.history[me(d).email] || []); },
    async removeHistory(id){ const d = db(), u = me(d); d.history[u.email] = (d.history[u.email] || []).filter(x => x.id !== id); commit(d); },
    async clearHistory(){ const d = db(), u = me(d); d.history[u.email] = []; commit(d); },
    /* расчёт в демо-режиме идёт в браузере; залогиненному пишем его в историю (как делает сервер) */
    record(S){
      const d = db(), email = session.tokens && session.tokens.email; if(!email || !d.users[email]) return;
      const { yours, opt } = mockOptimal(S), stops = S.stops.filter(x => x.city);
      const state = { from: S.from, finish: S.finish, stops: stops.map(x => ({ city: x.city, days: x.days })),
        d1: S.d1, d2: S.d2, transport_modes: S.transport_modes, direct_only: S.direct_only };
      const summary = { your_price: yours.price, opt_price: opt.price, saving: yours.price - opt.price,
        same_order: yours.order.join() === opt.order.join(), optimal_order: opt.order };
      const list = d.history[email] = d.history[email] || [], last = list[list.length - 1];
      if(last && JSON.stringify(last.state) === JSON.stringify(state)) last.summary = summary;
      else{
        list.push({ id: d.next++, title: `${S.from} → ${S.finish}` + (stops.length ? `, ${stops.length} гор.` : ''), state, summary, created_at: new Date().toISOString() });
        if(list.length > 50) list.splice(0, list.length - 50);
      }
      commit(d);
    }
  };

  /* Единый Auth: сервер, если он есть, иначе локальный демо-режим */
  const Remote = {};
  ['register', 'login', 'logout', 'refreshUser', 'updateProfile', 'changePassword', 'listSaved', 'save', 'unsave',
   'listHistory', 'removeHistory', 'clearHistory'].forEach(m => {
    Remote[m] = Auth[m];
    Auth[m] = async function(...args){ return (await isLocal()) ? Local[m](...args) : Remote[m].apply(Auth, args); };
  });
  Auth.isLocal = isLocal;

  /* ---- расчёт ---- */
  function hourCost(S){
    const first = (S.prio || [])[0];
    return first === 'Время в перелётах' ? 500 : 150;
  }
  function stateKey(S){
    return JSON.stringify([S.from, S.finish, S.d1, S.d2, hourCost(S), S.transport_modes, S.direct_only,
      S.stops.filter(s=>s.city).map(s=>[s.city, s.days])]);
  }
  function adaptRoute(r){
    return {
      order: r.order.map(c => c.name),
      legs: r.legs.map(l => ({
        from:l.from_name, to:l.to_name, km:l.km, date:l.date,
        price:l.price || 0, mins:l.minutes || 0,
        mode:l.mode, approx:l.approx, missing:!l.mode, priceUnknown:!!l.mode && l.price === null,
        air: l.mode ? MODE_LABEL[l.mode] : 'Нет данных', no:'',
        flight:l.flight, schedule:l.schedule,
        dep:(l.flight||l.schedule)?.departure_at?.slice(11,16)||'',
        arr:(l.flight||l.schedule)?.arrival_at?.slice(11,16)||'',
        plusDay:false, night:false, deeplink:l.deeplink, alternatives:l.alternatives
      })),
      price: r.total_price, mins: r.total_minutes, complete: r.complete,
      scheduleStatus:r.schedule_status
    };
  }
  function dateError(S){
    const start = parseD(S.d1), end = parseD(S.d2);
    if(!start || !end) return 'Укажите даты старта и финиша в формате ДД.ММ.ГГГГ.';
    return end < start ? 'Дата финиша должна быть не раньше даты старта.' : null;
  }
  const routeError = S => dateError(S) || (cache.key === stateKey(S) ? cache.error : null);
  const scheduleSuggestions = S => cache.key === stateKey(S) ? cache.data?.meta.schedule_suggestions || [] : [];
  async function calculate(S){
    const stops = S.stops.filter(s=>s.city);
    const names = [S.from, S.finish, ...stops.map(s=>s.city)];
    const codes = names.map(name=>{
      const city=window.findCity(name);
      if(!city) throw Object.assign(new Error(`Город «${name}» не найден в справочнике`), {business:true});
      return city.iata;
    });
    const body = {
      origin:codes[0], destination:codes[1], start_date:toISO(parseD(S.d1)), end_date:toISO(parseD(S.d2)),
      hour_cost:hourCost(S),
      transport_modes:S.transport_modes, direct_only:S.direct_only,
      stops: stops.map((s,i)=>({city:codes[i+2], days:Math.max(1, s.days|0)}))
    };
    const data = await request('/api/calculate-route/', { method:'POST', json:body });
    const yours = adaptRoute(data.your);
    const opt = data.optimal ? adaptRoute(data.optimal) : yours;
    const alternatives = (data.alternatives || []).map(({kind,route})=>({kind,route:adaptRoute(route)}));
    return { yours, opt, alternatives, overallKind:data.meta.overall_kind, meta:data.meta };
  }

  /* Вызывается перед показом экранов, которым нужен расчёт. Никогда не бросает исключение. */
  async function ensure(S){
    if(dateError(S)) return;
    if(await isLocal()){
      status.mode = 'mock'; status.message = 'демо-режим: аккаунт и данные хранятся в браузере';
      try{ Local.record(S); }catch(e){ console.warn(e); }
      renderBadge(); return;
    }
    const key = stateKey(S);
    if(cache.key === key && (cache.data || cache.error)) return;
    try{
      cache.data = await calculate(S);
      cache.key = key;
      cache.error = null;
      const sources = cache.data.meta.sources;
      status.mode = 'server';
      const plane = {mock:'имитация цен перелётов',travelpayouts:'цены Travelpayouts'}[sources.plane];
      const ground = {mock:'имитация цен поездов и автобусов',yandex:'Яндекс Расписания'}[sources.ground];
      status.message = ['сервер',plane,ground].filter(Boolean).join(' · ');
    }catch(err){
      cache.key = key;
      cache.data = null;
      cache.error = err.business ? err.message : null;
      if(err.business){ status.mode = 'error'; status.message = err.message; }
      else { status.mode = 'mock'; status.message = 'демо-режим (сервер недоступен)'; }
      console.warn('Расчёт на сервере не удался:', err);
    }
    renderBadge();
  }

  /* Синхронная подмена optimal(): кэш сервера, а при его отсутствии — мок. */
  window.optimal = function(S){
    if(cache.data && cache.key === stateKey(S)){
      const {yours,opt,alternatives,overallKind}=cache.data;
      return {yours,opt,alternatives,overallKind};
    }
    return mockOptimal(S);
  };
  window.legDates = function(r, S){
    if(r.legs.length && r.legs[0].date){
      return r.legs.map(l => { const [y,m,d] = l.date.split('-').map(Number); return new Date(y, m-1, d); });
    }
    return mockLegDates(r, S);
  };

  /* ---- мелкие помощники для разметки ---- */
  window.legTime = l => {
    if(!l.arr) return l.dep||'';
    const arrivalDay=(l.flight||l.schedule)?.arrival_at?.slice(0,10);
    const nextDay=arrivalDay&&arrivalDay!==l.date?` · ${arrivalDay.split('-').reverse().join('.')}`:(l.plusDay?' +1':'');
    return `${l.dep} → ${l.arr}${nextDay}`;
  };
  window.legHint = l => l.mode === 'plane' && l.approx ? ' · цена на соседнюю дату'
    : l.mode && l.mode !== 'plane' && !l.schedule ? ' · ориентировочно' : '';
  window.buyLink = (l, kind, i) => l.deeplink
    ? `<a class="buylink" href="${esc(l.deeplink)}" target="_blank" rel="noopener">${l.mode==='plane'?'Купить на Aviasales':'Смотреть на Яндекс.Расписаниях'}</a>`
    : `<a class="buylink" href="Оплата.html?r=${kind}&leg=${i}">Купить билет</a>`;

  /* ---- индикатор источника данных ---- */
  function renderBadge(){
    let el = document.getElementById('srcBadge');
    if(!el){
      el = document.createElement('div'); el.id = 'srcBadge';
      document.body.appendChild(el);
    }
    const bad = status.mode === 'error', demo = status.mode === 'mock';
    el.style.background = bad ? '#f4e7df' : demo ? '#efeeea' : '#e7efe6';
    el.style.color = bad ? '#8a4a2c' : demo ? '#4a4844' : '#3d6b49';
    el.textContent = bad ? 'Расчёт не выполнен: ' + status.message : 'Источник: ' + status.message;
    el.style.display = status.message ? 'block' : 'none';
  }

  serverUp().then(up => { if(!up){ status.mode = 'mock'; status.message = 'демо-режим: аккаунт и данные хранятся в браузере'; renderBadge(); } });
  window.Auth = Auth;
  window.API = { ensure, routeError, scheduleSuggestions, status, renderBadge, request,
    needsCalc: route => ['home','results','payment','mobile'].includes(route) };
})();
