/* Аккаунт: вход, регистрация, профиль (данные, фото, сохранённые ♥ маршруты, история, пароль).
   Данные всех форм уходят на сервер через Auth из api.js. Весь пользовательский текст
   попадает в разметку только через esc(). */
(function(){
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g,
    c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  window.esc = esc;
  const $ = id => document.getElementById(id);

  /* ---------- стили ---------- */
  const css = document.createElement('style');
  css.textContent = `
  .tnav a.btn{color:#fff}
  .acc{display:inline-flex;align-items:center;gap:8px;font-weight:700;color:var(--ink)!important}
  .av{width:28px;height:28px;border-radius:50%;background:var(--btn);color:#fff;display:inline-grid;place-items:center;
      font:700 12px/1 Manrope,sans-serif;overflow:hidden;flex:none}
  .av img{width:100%;height:100%;object-fit:cover;display:block}
  .av.xl{width:96px;height:96px;font-size:34px}
  .auth-wrap{max-width:440px;margin:24px auto 0}
  .auth-wrap h2{margin-bottom:6px}
  .stack>*+*{margin-top:14px}
  .form-err{background:var(--warn-soft);color:var(--warn);border-radius:10px;padding:10px 12px;font-size:13.5px;font-weight:600}
  .form-ok{background:var(--green-soft);color:var(--green);border-radius:10px;padding:10px 12px;font-size:13.5px;font-weight:600}
  .fld-err{color:var(--warn);font-size:12.5px;margin-top:5px;font-weight:600}
  .field.bad{border-color:var(--warn)}
  .field input:disabled{color:var(--muted);cursor:not-allowed}
  .altlink{font-size:13.5px;color:var(--ink-2);text-align:center;margin-top:16px}
  .altlink a{font-weight:700;border-bottom:1px solid var(--line)}
  .prof{display:grid;grid-template-columns:300px minmax(0,1fr);gap:20px;align-items:start}
  .prof-side{text-align:center}
  .prof-side .av{margin:0 auto 12px}
  .prof-stats{display:flex;gap:8px;margin-top:16px}
  .prof-stats button{flex:1;background:var(--card-2);border-radius:12px;padding:10px 6px;font-size:12px;color:var(--muted)}
  .prof-stats button b{display:block;font-size:20px;color:var(--ink);font-family:"Cormorant Garamond",Georgia,serif}
  .prof .tabs{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:18px}
  .prof .tabs button{padding:9px 15px;border-radius:999px;font-weight:700;font-size:13.5px;color:var(--ink-2);background:var(--card-2)}
  .prof .tabs button[aria-selected=true]{background:var(--btn);color:#fff}
  .formgrid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}
  .formgrid .full{grid-column:1/-1}
  .item{display:flex;gap:14px;align-items:center;justify-content:space-between;padding:14px 0;border-top:1px solid var(--line-2)}
  .item:first-child{border-top:0}
  .it-main{min-width:0}
  .it-main b{display:block;font-weight:700}
  .it-route{font-size:13px;color:var(--ink-2);margin:2px 0 6px;overflow-wrap:anywhere}
  .it-act{display:flex;gap:8px;align-items:center;flex:none}
  .btn.sm{padding:8px 13px;font-size:13px}
  .iconbtn{width:34px;height:34px;border-radius:9px;border:1px solid var(--line);color:var(--muted)}
  .iconbtn:hover{background:var(--card-2);color:var(--ink)}
  .empty{text-align:center;color:var(--muted);padding:36px 12px}
  .empty b{display:block;color:var(--ink);font-family:"Cormorant Garamond",Georgia,serif;font-size:22px;margin-bottom:4px}
  .heart{width:34px;height:34px;border-radius:50%;border:1px solid var(--line);background:var(--card);font-size:18px;line-height:1;color:var(--muted);flex:none}
  .heart:hover{border-color:#c0392b;color:#c0392b}
  .heart[aria-pressed=true]{color:#c0392b;border-color:#c0392b;background:#fbeceb}
  .heart[disabled]{opacity:.5}
  .blk-act{display:flex;gap:8px;align-items:center;margin-left:auto}
  .toast{position:fixed;left:50%;bottom:28px;transform:translateX(-50%);background:var(--ink);color:#fff;padding:11px 18px;
         border-radius:10px;font-size:13.5px;font-weight:600;z-index:1000;max-width:90vw;box-shadow:0 8px 30px rgba(0,0,0,.2)}
  @media(max-width:820px){.prof{grid-template-columns:minmax(0,1fr)}.formgrid{grid-template-columns:minmax(0,1fr)}
    .item{flex-direction:column;align-items:stretch}.it-act{justify-content:flex-end}}
  `;
  document.head.appendChild(css);

  /* ---------- общее ---------- */
  let toastTimer = null;
  window.toast = function(msg){
    let el = $('toast');
    if(!el){ el = document.createElement('div'); el.id = 'toast'; el.className = 'toast'; el.setAttribute('role','status'); document.body.appendChild(el); }
    el.textContent = msg; el.style.display = 'block';
    clearTimeout(toastTimer); toastTimer = setTimeout(() => { el.style.display = 'none'; }, 3200);
  };
  const displayName = u => (u && (u.first_name || (u.email || '').split('@')[0])) || '';
  const initial = u => (displayName(u)[0] || '?').toUpperCase();
  const avatar = (u, cls) => `<span class="av ${cls || ''}">${u && u.avatar ? `<img src="${esc(u.avatar)}" alt="">` : esc(initial(u))}</span>`;
  const fmtDT = iso => new Date(iso).toLocaleString('ru-RU', { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' });
  const fmtDay = iso => new Date(iso).toLocaleDateString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric' });

  function renderAccount(){
    const box = $('acc'); if(!box) return;
    const u = Auth.user;
    box.innerHTML = Auth.isIn()
      ? `<a class="acc" href="#" data-route="profile">${avatar(u)}<span>${esc(displayName(u) || 'Профиль')}</span></a>`
      : `<a href="#" data-route="login">Войти</a>`;
    const cur = (location.hash || '').replace(/^#/, '').split('?')[0];
    box.querySelectorAll('a').forEach(a => a.dataset.route === cur && a.setAttribute('aria-current', 'page'));
    const mobile = $('mobile-account');
    if(mobile){
      const route = Auth.isIn() ? 'profile' : 'login';
      mobile.dataset.route = route;
      mobile.href = '#' + route;
      mobile.textContent = route === 'profile' ? 'Профиль' : 'Войти';
      if(cur === route) mobile.setAttribute('aria-current', 'page');
      else mobile.removeAttribute('aria-current');
    }
  }
  Auth.onChange(renderAccount);
  renderAccount();
  if(Auth.isIn()) Auth.refreshUser().catch(() => {});

  function showErrors(form, err){
    form.querySelectorAll('.fld-err').forEach(e => e.remove());
    form.querySelectorAll('.field.bad').forEach(e => e.classList.remove('bad'));
    const general = form.querySelector('.form-err'); if(general) general.remove();
    const fields = (err && err.fields) || {};
    let shown = 0;
    Object.keys(fields).forEach(name => {
      const input = form.querySelector(`[name="${name}"]`);
      if(!input) return;
      const wrap = input.closest('.field') || input;
      wrap.classList.add('bad');
      const msg = document.createElement('div'); msg.className = 'fld-err'; msg.textContent = fields[name][0];
      (wrap.closest('label') || wrap).appendChild(msg); shown++;
    });
    if(err && (!shown || err.network)){
      const box = document.createElement('div'); box.className = 'form-err'; box.setAttribute('role', 'alert');
      box.textContent = (err && err.message) || 'Что-то пошло не так';
      form.querySelector('[data-submit]').before(box);
    }
  }
  async function submit(form, work){
    const btn = form.querySelector('[data-submit]'), label = btn.textContent;
    btn.disabled = true; btn.textContent = 'Подождите…';
    showErrors(form, null);
    try{ await work(); }
    catch(err){ showErrors(form, err); }
    finally{ btn.disabled = false; btn.textContent = label; }
  }
  const input = (name, label, type, extra) => `<label style="display:block"><span class="lbl">${label}</span>
    <span class="field"><input name="${name}" type="${type || 'text'}" ${extra || ''}></span></label>`;

  /* ссылка между входом и регистрацией сохраняет next (куда вернуться после входа) */
  function linkKeepingNext(target, params){
    const a = document.querySelector('.altlink a'); if(!a) return;
    a.onclick = e => { e.preventDefault(); e.stopPropagation(); navigate(target, params.next ? { next: params.next } : {}); };
  }

  /* ---------- вход ---------- */
  window.initLogin = function(params){
    params = params || {};
    if(Auth.isIn()){ navigate(params.next && ROUTES[params.next] ? params.next : 'profile'); return; }
    $('app').innerHTML = `<div class="auth-wrap card pad">
      <p class="eyebrow">Вход</p><h2>С возвращением</h2>
      <p class="sm muted" style="margin:0 0 18px">${params.next === 'results' ? 'Войдите, чтобы сохранять маршруты ♥ и видеть историю запросов.' : 'Войдите, чтобы видеть сохранённые маршруты и историю запросов.'}</p>
      <form id="f" class="stack" novalidate>
        ${input('email', 'Email', 'email', 'autocomplete="username" placeholder="you@example.com" required')}
        ${input('password', 'Пароль', 'password', 'autocomplete="current-password" placeholder="Ваш пароль" required')}
        <button class="btn lg block" data-submit type="submit">Войти</button>
      </form>
      <p class="altlink">Нет аккаунта? <a href="#" data-route="register">Зарегистрироваться</a></p></div>`;
    linkKeepingNext('register', params);
    const f = $('f');
    f.onsubmit = e => { e.preventDefault(); submit(f, async () => {
      const email = f.email.value.trim(), password = f.password.value;
      if(!email || !password) throw Object.assign(new Error('Введите email и пароль'), { fields: {} });
      await Auth.login({ email, password });
      navigate(params.next && ROUTES[params.next] ? params.next : 'profile');
    }); };
    f.email.focus();
  };

  /* ---------- регистрация ---------- */
  window.initRegister = function(params){
    params = params || {};
    if(Auth.isIn()){ navigate('profile'); return; }
    $('app').innerHTML = `<div class="auth-wrap card pad">
      <p class="eyebrow">Регистрация</p><h2>Создайте аккаунт</h2>
      <p class="sm muted" style="margin:0 0 18px">Сохраняйте понравившиеся маршруты и возвращайтесь к прошлым поискам.</p>
      <form id="f" class="stack" novalidate>
        ${input('first_name', 'Имя', 'text', 'autocomplete="given-name" placeholder="Анна" maxlength="60"')}
        ${input('email', 'Email', 'email', 'autocomplete="username" placeholder="you@example.com" required')}
        ${input('password', 'Пароль', 'password', 'autocomplete="new-password" placeholder="Не короче 8 символов" required')}
        ${input('password2', 'Повторите пароль', 'password', 'autocomplete="new-password" required')}
        <button class="btn lg block" data-submit type="submit">Создать аккаунт</button>
      </form>
      <p class="altlink">Уже есть аккаунт? <a href="#" data-route="login">Войти</a></p></div>`;
    linkKeepingNext('login', params);
    const f = $('f');
    f.onsubmit = e => { e.preventDefault(); submit(f, async () => {
      const email = f.email.value.trim(), password = f.password.value;
      if(password !== f.password2.value)
        throw Object.assign(new Error('Пароли не совпадают'), { fields: { password2: ['Пароли не совпадают'] } });
      await Auth.register({ email, password, first_name: f.first_name.value.trim() });
      toast('Аккаунт создан — добро пожаловать!');
      navigate(params.next && ROUTES[params.next] ? params.next : 'profile');
    }); };
    f.first_name.focus();
  };

  /* ---------- профиль ---------- */
  function fileToAvatar(file){
    return new Promise((resolve, reject) => {
      if(!/^image\/(jpeg|png|webp)$/.test(file.type)) return reject(new Error('Выберите изображение JPEG, PNG или WebP.'));
      if(file.size > 15e6) return reject(new Error('Файл слишком большой (до 15 МБ).'));
      const url = URL.createObjectURL(file), img = new Image();
      img.onload = () => {
        const side = Math.min(img.width, img.height), c = document.createElement('canvas');
        c.width = c.height = 256;                                  /* квадрат по центру, 256×256 */
        c.getContext('2d').drawImage(img, (img.width - side) / 2, (img.height - side) / 2, side, side, 0, 0, 256, 256);
        URL.revokeObjectURL(url);
        resolve(c.toDataURL('image/jpeg', 0.85));
      };
      img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('Не удалось прочитать изображение.')); };
      img.src = url;
    });
  }
  const rubS = n => (n == null ? '—' : rub(n));
  const routeLine = st => [st.from, ...(st.stops || []).map(s => s.city), st.finish].map(esc).join(' → ');

  function openState(st,kind){
    const S = Object.assign(loadState(), {
      from: st.from, finish: st.finish, stops: st.stops.map(s => ({ city: s.city, days: s.days })),
      d1: st.d1, d2: st.d2, daysAuto: false, finishDateOverride: true,
      transport_modes: st.transport_modes ?? TRANSPORT_MODES, direct_only: st.direct_only ?? false });
    saveState(S);
    navigateWithLoader('results', kind ? {r:kind} : {});
  }

  window.initProfile = function(params){
    params = params || {};
    if(!Auth.isIn()){ navigate('login', { next: 'profile' }); return; }
    let tab = ['profile', 'saved', 'history', 'security'].includes(params.tab) ? params.tab : 'profile';
    const app = $('app');

    app.innerHTML = `<p class="eyebrow">Личный кабинет</p><h1>Профиль</h1>
      <div class="prof"><aside class="card pad prof-side" id="side"></aside>
      <section class="card pad"><div class="tabs" role="tablist" id="tabs"></div><div id="pane"></div></section></div>`;

    function side(){
      const u = Auth.user || {};
      $('side').innerHTML = `${avatar(u, 'xl')}
        <div class="serif" style="font-size:26px;line-height:1.1">${esc(((u.first_name || '') + ' ' + (u.last_name || '')).trim() || displayName(u))}</div>
        <div class="sm muted" style="overflow-wrap:anywhere">${esc(u.email)}</div>
        ${u.home_city ? `<div class="sm" style="margin-top:6px">${esc(u.home_city)}</div>` : ''}
        ${u.date_joined ? `<div class="xs muted" style="margin-top:6px">С нами с ${esc(fmtDay(u.date_joined))}</div>` : ''}
        <div class="prof-stats"><button data-go="saved"><b>${u.saved_count || 0}</b>сохранённых</button>
          <button data-go="history"><b>${u.history_count || 0}</b>запросов</button></div>
        <button class="btn ghost block" id="logout" style="margin-top:16px">Выйти</button>`;
      $('side').querySelectorAll('[data-go]').forEach(b => b.onclick = () => { tab = b.dataset.go; render(); });
      $('logout').onclick = async () => { await Auth.logout(); toast('Вы вышли из аккаунта'); navigate('main'); };
    }
    function tabs(){
      const T = [['profile', 'Данные'], ['saved', 'Сохранённые ♥'], ['history', 'История'], ['security', 'Пароль']];
      $('tabs').innerHTML = T.map(([k, l]) => `<button role="tab" data-t="${k}" aria-selected="${tab === k}">${l}</button>`).join('');
      $('tabs').querySelectorAll('button').forEach(b => b.onclick = () => { tab = b.dataset.t; render(); });
    }
    function render(){ side(); tabs(); ({ profile: paneProfile, saved: paneSaved, history: paneHistory, security: paneSecurity })[tab](); }

    function paneProfile(){
      const u = Auth.user || {};
      $('pane').innerHTML = `
        <div style="display:flex;gap:16px;align-items:center;flex-wrap:wrap;margin-bottom:20px">${avatar(u, 'xl')}
          <div><div class="lbl" style="margin-bottom:8px">Фото профиля</div>
            <input type="file" id="file" accept="image/jpeg,image/png,image/webp" hidden>
            <button class="btn ghost sm" id="pick">${u.avatar ? 'Заменить фото' : 'Загрузить фото'}</button>
            ${u.avatar ? '<button class="btn ghost sm" id="rmav" style="margin-left:8px">Удалить</button>' : ''}
            <div class="xs muted" style="margin-top:8px">JPEG, PNG или WebP — обрежем до квадрата 256×256.</div></div></div>
        <form id="f" class="formgrid" novalidate>
          ${input('first_name', 'Имя', 'text', `value="${esc(u.first_name)}" maxlength="60" autocomplete="given-name"`)}
          ${input('last_name', 'Фамилия', 'text', `value="${esc(u.last_name)}" maxlength="60" autocomplete="family-name"`)}
          <div class="full">${input('email', 'Email', 'email', `value="${esc(u.email)}" disabled`)}</div>
          ${input('phone', 'Телефон', 'tel', `value="${esc(u.phone)}" maxlength="32" placeholder="+7 900 000-00-00" autocomplete="tel"`)}
          ${input('home_city', 'Родной город', 'text', `value="${esc(u.home_city)}" maxlength="128" list="cities" placeholder="Откуда обычно летаете"`)}
          <div class="full"><button class="btn" data-submit type="submit">Сохранить</button></div>
        </form>`;
      const f = $('f');
      f.onsubmit = e => { e.preventDefault(); submit(f, async () => {
        await Auth.updateProfile({ first_name: f.first_name.value.trim(), last_name: f.last_name.value.trim(),
          phone: f.phone.value.trim(), home_city: f.home_city.value.trim() });
        toast('Профиль сохранён'); side();
      }); };
      const setAvatar = async value => {
        try{ await Auth.updateProfile({ avatar: value }); toast(value ? 'Фото обновлено' : 'Фото удалено'); render(); }
        catch(err){ toast(err.message); }
      };
      $('pick').onclick = () => $('file').click();
      $('file').onchange = async e => {
        const file = e.target.files[0]; if(!file) return;
        try{ await setAvatar(await fileToAvatar(file)); }catch(err){ toast(err.message); }
      };
      if($('rmav')) $('rmav').onclick = () => setAvatar('');
    }

    function listPane(title, loader, emptyText, itemHTML, bind, extraHead){
      $('pane').innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:6px">
        <div class="serif" style="font-size:24px">${title}</div><span id="head"></span></div><div id="list" class="muted sm">Загрузка…</div>`;
      loader().then(items => {
        if(!$('list')) return;
        if(!items.length){ $('list').className = 'empty'; $('list').innerHTML = emptyText; return; }
        $('list').className = '';
        $('list').innerHTML = items.map(itemHTML).join('');
        if(extraHead) extraHead(items);
        bind(items);
      }).catch(err => { if($('list')) $('list').innerHTML = `<div class="form-err">${esc(err.message)}</div>`; });
    }

    function paneSaved(){
      listPane('Сохранённые маршруты', () => Auth.listSaved(),
        '<b>Пока пусто</b>Нажмите ♥ на странице «Варианты и цены», чтобы сохранить маршрут.',
        it => { const st = it.state, sm = it.summary || {};
          return `<div class="item" data-id="${it.id}"><div class="it-main"><b>${esc(it.title || 'Маршрут')}</b>
            <div class="it-route">${routeLine(st)}</div>
            <div style="display:flex;gap:6px;flex-wrap:wrap"><span class="pill mono">${esc(st.d1)} — ${esc(st.d2)}</span>
              ${sm.variant ? `<span class="pill">${esc(sm.variant_title || ROUTE_LABELS[sm.variant]?.title || 'Маршрут')}</span>` : ''}
              ${sm.price != null ? `<span class="pill mono">${rubS(sm.price)}</span>` : ''}
              ${sm.saving > 0 ? `<span class="pill g mono">−${rubS(sm.saving)}</span>` : ''}</div>
            <div class="xs muted" style="margin-top:6px">Сохранено ${esc(fmtDT(it.created_at))}</div></div>
            <div class="it-act"><button class="btn sm" data-open>Открыть</button>
              <button class="iconbtn" data-del aria-label="Удалить из сохранённых" title="Удалить">✕</button></div></div>`; },
        items => bindItems(items, id => Auth.unsave(id), 'Удалено из сохранённых'));
    }
    function paneHistory(){
      listPane('История запросов', () => Auth.listHistory(),
        '<b>Запросов пока нет</b>Постройте маршрут — он появится здесь.',
        it => { const st = it.state, sm = it.summary || {};
          return `<div class="item" data-id="${it.id}"><div class="it-main"><b>${esc(it.title || 'Маршрут')}</b>
            <div class="it-route">${routeLine(st)}</div>
            <div style="display:flex;gap:6px;flex-wrap:wrap"><span class="pill mono">${esc(st.d1)} — ${esc(st.d2)}</span>
              ${sm.opt_price != null ? `<span class="pill mono">${rubS(sm.opt_price)}</span>` : ''}
              ${sm.saving > 0 ? `<span class="pill g mono">экономия ${rubS(sm.saving)}</span>` : (sm.same_order ? '<span class="pill">порядок уже оптимален</span>' : '')}</div>
            <div class="xs muted" style="margin-top:6px">${esc(fmtDT(it.created_at))}</div></div>
            <div class="it-act"><button class="btn sm" data-open>Повторить</button>
              <button class="iconbtn" data-del aria-label="Удалить запись" title="Удалить">✕</button></div></div>`; },
        items => bindItems(items, id => Auth.removeHistory(id), 'Запись удалена'),
        () => { $('head').innerHTML = '<button class="btn ghost sm" id="clear">Очистить</button>';
          $('clear').onclick = async () => {
            if(!confirm('Удалить всю историю запросов?')) return;
            try{ await Auth.clearHistory(); await Auth.refreshUser(); toast('История очищена'); render(); }catch(err){ toast(err.message); } }; });
    }
    function bindItems(items, remove, doneMsg){
      $('list').querySelectorAll('.item').forEach(row => {
        const it = items.find(x => String(x.id) === row.dataset.id);
        row.querySelector('[data-open]').onclick = () => openState(it.state,it.summary?.variant);
        row.querySelector('[data-del]').onclick = async () => {
          try{ await remove(it.id); await Auth.refreshUser(); toast(doneMsg); render(); }catch(err){ toast(err.message); }
        };
      });
    }

    function paneSecurity(){
      $('pane').innerHTML = `<div class="serif" style="font-size:24px;margin-bottom:6px">Смена пароля</div>
        <p class="sm muted" style="margin:0 0 16px">После смены пароля вы останетесь в аккаунте здесь, а на других устройствах потребуется войти заново.</p>
        <form id="f" class="stack" style="max-width:420px" novalidate>
          ${input('old_password', 'Текущий пароль', 'password', 'autocomplete="current-password"')}
          ${input('new_password', 'Новый пароль', 'password', 'autocomplete="new-password" placeholder="Не короче 8 символов"')}
          ${input('new_password2', 'Повторите новый пароль', 'password', 'autocomplete="new-password"')}
          <button class="btn" data-submit type="submit">Сменить пароль</button></form>`;
      const f = $('f');
      f.onsubmit = e => { e.preventDefault(); submit(f, async () => {
        if(f.new_password.value !== f.new_password2.value)
          throw Object.assign(new Error('Пароли не совпадают'), { fields: { new_password2: ['Пароли не совпадают'] } });
        await Auth.changePassword({ old_password: f.old_password.value, new_password: f.new_password.value });
        f.reset(); toast('Пароль изменён');
      }); };
    }

    render();
    Auth.refreshUser().then(render).catch(() => {});   /* актуальные данные и счётчики */
  };

  /* ---------- сердечко ♥ на странице результатов ---------- */
  function h64(str){                                    /* два FNV-1a с разными затравками → 16 hex-символов */
    let a = 0x811c9dc5, b = 0x9747b28c;
    for(const ch of str){ const c = ch.codePointAt(0); a = Math.imul(a ^ c, 16777619) >>> 0; b = Math.imul(b ^ c, 2246822519) >>> 0; }
    return a.toString(16).padStart(8, '0') + b.toString(16).padStart(8, '0');
  }
  function routeKey(S, kind){
    const key=[S.from, S.finish, S.d1, S.stops.filter(s => s.city).map(s => [s.city, s.days]), kind];
    if(S.direct_only || S.transport_modes.length!==TRANSPORT_MODES.length) key.push(S.transport_modes,S.direct_only);
    return h64(JSON.stringify(key));
  }

  window.heartBtn = kind => `<button class="heart" data-heart="${kind}" aria-pressed="false" aria-label="Сохранить маршрут" title="Сохранить маршрут">♡</button>`;

  window.bindHearts = function(S, choices){
    const buttons = [...document.querySelectorAll('[data-heart]')];
    const variants = new Map(choices.map(choice=>[choice.kind,choice]));
    const yours = choices[0].route;
    let saved = [];
    const paint = () => buttons.forEach(b => {
      const on = saved.some(x => x.key === routeKey(S, b.dataset.heart));
      b.setAttribute('aria-pressed', on); b.textContent = on ? '♥' : '♡';
      const label = on ? 'Убрать из сохранённых' : 'Сохранить маршрут';
      b.title = label; b.setAttribute('aria-label', label);
    });
    if(Auth.isIn()) Auth.listSaved().then(list => { saved = list; paint(); }).catch(() => {});
    buttons.forEach(btn => btn.onclick = async () => {
      if(!Auth.isIn()){ toast('Войдите, чтобы сохранять маршруты'); navigate('login', { next: 'results' }); return; }
      const kind = btn.dataset.heart, key = routeKey(S, kind), existing = saved.find(x => x.key === key);
      const {route:r,title} = variants.get(kind);
      const saving = yours.complete!==false && r.complete!==false ? Math.max(0,yours.price-r.price) : 0;
      btn.disabled = true;
      try{
        if(existing){ await Auth.unsave(existing.id); saved = saved.filter(x => x.id !== existing.id); toast('Убрано из сохранённых'); }
        else{
          const item = await Auth.save({
            key, title: `${S.from} → ${S.finish} · ${title.toLowerCase()}`,
            state: { from: S.from, finish: S.finish, stops: S.stops.filter(s => s.city).map(s => ({ city: s.city, days: s.days })),
              d1: S.d1, d2: S.d2, transport_modes: S.transport_modes, direct_only: S.direct_only },
            summary: { variant: kind, variant_title: title, price: r.price, mins: r.mins, order: r.order, saving } });
          saved.push(item); toast('Маршрут сохранён ♥');
        }
        paint(); Auth.refreshUser().catch(() => {});
      }catch(err){ toast(err.message); }
      finally{ btn.disabled = false; }
    });
  };
})();
