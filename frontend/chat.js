function openChatRoute(params){
  const names = new Map(window.CITY_LIST.map(([name,code])=>[code,name]));
  const city = code=>names.get(code.toUpperCase());
  const from = city(params.origin), finish = city(params.destination);
  const stops = params.stops.map(stop=>({city:city(stop.city),days:stop.days}));
  if(!from||!finish||stops.some(stop=>!stop.city)) return;
  const date = iso=>iso.split('-').reverse().join('.');
  const trip = loadState();
  Object.assign(trip,{from,finish,stops,d1:date(params.start_date),d2:date(params.end_date),
    daysAuto:false,finishDateOverride:true,transport_modes:params.transport_modes,direct_only:params.direct_only});
  saveState(trip);
  navigateWithLoader('results',{r:'overall'});
}

window.initAIChat = function(){
  const app = document.getElementById('app');
  app.innerHTML = `
    <section class="ai-chat">
      <div class="ai-chat-head"><h1>Быстрый поиск с ИИ</h1>
        <a class="btn ghost" href="#main" data-route="main">К настройкам</a></div>
      <div class="card ai-chat-card">
        <div class="ai-chat-log" role="log" aria-label="Сообщения чата" aria-live="polite"></div>
        <form class="ai-chat-compose">
          <textarea aria-label="Сообщение ассистенту" placeholder="Например, Москва → Казань → Томск с 13 по 24 декабря" maxlength="2000" rows="2"></textarea>
          <button type="submit" class="btn" disabled>Отправить</button>
        </form>
        <p class="ai-chat-status" role="status">Подключаем чат…</p>
        <button type="button" class="btn ghost ai-chat-retry" hidden>Подключиться снова</button>
      </div>
    </section>`;
  const log = app.querySelector('.ai-chat-log');
  const form = app.querySelector('form');
  const input = form.querySelector('textarea');
  const send = form.querySelector('button');
  const status = app.querySelector('.ai-chat-status');
  const retry = app.querySelector('.ai-chat-retry');
  let socket, closed=false, active=null, latestMessage=0, draft=null;
  const messages = new Set();
  function setStatus(text){ status.textContent=text; }
  function syncSend(){ send.disabled=socket?.readyState!==WebSocket.OPEN||!input.value.trim(); }
  function scroll(){ log.scrollTop=log.scrollHeight; }
  function append(message){
    if(message.id&&messages.has(message.id)) return;
    if(message.id) messages.add(message.id);
    const bubble = document.createElement('div'), content = document.createElement('p');
    bubble.className='ai-chat-message'+(message.role==='user'?' ai-chat-user':'');
    content.textContent=message.text;
    bubble.append(content);
    if(message.route_params){
      const link=document.createElement('button');
      link.type='button';
      link.className='btn ghost';
      link.textContent='Открыть варианты маршрута';
      link.onclick=()=>openChatRoute(message.route_params);
      bubble.append(link);
    }
    log.append(bubble);
    scroll();
    return content;
  }
  function clearDraft(){ draft?.parentElement.remove(); draft=null; }
  function setTask(task){
    active=task?.id||null;
    const waiting=task?.status==='pending'||task?.status==='processing';
    setStatus(waiting?'Ассистент готовит ответ…':task?.error||'');
  }
  function onMessage(event){
    const data=JSON.parse(event.data);
    if(data.type==='snapshot'){
      active=null;draft=null;latestMessage=0;messages.clear();log.replaceChildren();
      if(!data.messages.length) append({role:'assistant',text:'Куда хотите поехать? Напишите города и даты поездки.'});
      for(const row of data.messages){
        append(row);
        latestMessage=Math.max(latestMessage,row.id);
      }
      setTask(data.task);
    }else if(data.type==='started'){
      if(data.message.id<latestMessage) return;
      latestMessage=data.message.id;clearDraft();append(data.message);setTask(data.task);
    }else if(data.type==='chunk'&&active===data.task_id){
      draft ||= append({role:'assistant',text:''});
      draft.textContent+=data.text;scroll();
    }else if(data.type==='reset'&&active===data.task_id){
      clearDraft();
    }else if(data.type==='result'&&active===data.task.id){
      clearDraft();
      if(data.message) append(data.message);
      setTask(data.task);
    }else if(data.type==='error'){
      setStatus(data.error);
    }
  }
  async function connect(){
    retry.hidden=true;
    setStatus('Подключаем чат…');
    try{
      const session=await API.request('/api/chat/session/');
      if(closed) return;
      if(!session.enabled){
        setStatus(session.message);
        retry.hidden=false;
        return;
      }
      socket=new WebSocket(`${location.protocol==='https:'?'wss:':'ws:'}//${location.host}/ws/chat/${session.session_id}/`);
      socket.onopen=syncSend;
      socket.onmessage=onMessage;
      socket.onclose=()=>{
        if(closed) return;
        setStatus('Связь с чатом прервалась.');
        syncSend();
        retry.hidden=false;
      };
    }catch(error){
      if(closed) return;
      setStatus('Не удалось подключиться к чату.');
      retry.hidden=false;
    }
  }
  input.oninput=syncSend;
  input.onkeydown=event=>{
    if(event.key==='Enter'&&!event.shiftKey&&!event.isComposing){
      event.preventDefault();
      form.requestSubmit();
    }
  };
  form.onsubmit=event=>{
    event.preventDefault();
    const text=input.value.trim();
    if(!text||socket?.readyState!==WebSocket.OPEN) return;
    socket.send(JSON.stringify({text,today:fmtD(new Date()).split('.').reverse().join('-')}));
    input.value='';syncSend();
    setStatus('Ассистент готовит ответ…');
  };
  retry.onclick=connect;
  if(new URLSearchParams(location.search).get('mock')==='1'){
    setStatus('Чат доступен при подключении к серверу.');
  }else connect();
  return ()=>{ closed=true; socket?.close(); };
};
