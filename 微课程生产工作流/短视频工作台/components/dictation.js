import {studioFetch,studioPath} from '../web-paths.js';

const micErrors={
  'not-allowed':'请在浏览器地址栏的网站设置中允许使用麦克风，并检查系统麦克风权限',
  'audio-capture':'无法使用麦克风，请检查输入设备是否已连接或被其他应用占用',
  'no-speech':'没有听到声音，请再试一次',
  'network':'浏览器语音服务连接失败',
  'service-not-allowed':'浏览器语音服务被禁用',
  'language-not-supported':'浏览器语音服务不支持中文',
  NotFoundError:'未找到麦克风，请连接或选择输入设备后重试',
  NotReadableError:'无法读取麦克风，请关闭占用麦克风的应用后重试',
  NotSupportedError:'浏览器不支持当前录音格式，请更换浏览器后重试'
};

function microphoneError(name){
  if(name==='NotAllowedError'||name==='SecurityError')return micErrors['not-allowed'];
  return micErrors[name]||'麦克风启动失败，请检查设备和权限后重试';
}

async function transcribeRecording(blob,signal){
  let response;
  try{
    response=await studioFetch(studioPath('/api/dictation'),{method:'POST',body:blob,signal});
  }catch{
    throw Error('录音提交失败，请检查与 Studio 的网络连接');
  }
  const data=await response.json().catch(()=>null);
  if(!response.ok||!data?.text){
    const hint=response.status===413?'录音超过上传限制，请分段输入':
      response.status===401?'登录已失效，请重新登录':'语音转写失败，请稍后重试';
    throw Error(data?.error||hint+'（HTTP '+response.status+'）');
  }
  return data.text;
}

async function correctTranscript(text,inline,signal){
  const response=await studioFetch(studioPath('/api/dictation-correct'),{
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text,inline}),signal
  });
  return response.ok?response.json():null;
}

function release(stream){
  stream?.getTracks().forEach(track=>track.stop());
}

function normalizeWords(text){
  return text.replace(/(\p{Script=Han})[ \t]+(?=\p{Script=Han})/gu,'$1');
}

// One session per page. The composer can be rebuilt while it is listening.
export function createDictation(Recognition,report,{
  enabled=()=>false,platform=globalThis,transcribe=transcribeRecording,
  canCorrect=()=>false,correct=correctTranscript
}={}){
  let active=null, preferStudio=false, correction=null;
  const canRecord=()=>enabled()&&platform.MediaRecorder&&platform.navigator?.mediaDevices?.getUserMedia;

  function clearCorrection(){
    if(!correction)return;
    const task=correction;
    correction=null;
    clearTimeout(task.timer);
    task.request.abort();
    task.view.onCorrection(null);
  }

  // Only the latest dictated span can be replaced. Keep the user's cursor
  // and selection even if they clicked elsewhere during the model request.
  function replaceSpan(task,text){
    const {input,draft,resize}=task.view;
    if(input.isConnected===false||input.value!==task.value||draft.text!==task.value)return false;
    const {from,to,value}=task;
    const move=pos=>pos<=from?pos:pos>=to?pos+text.length-(to-from):Math.min(pos,from+text.length);
    const start=move(input.selectionStart), end=move(input.selectionEnd);
    input.value=draft.text=task.value=value.slice(0,from)+text+value.slice(to);
    task.to=from+text.length;
    input.setSelectionRange(start,end);
    resize();
    return true;
  }

  function restore(){
    if(!correction)return;
    const task=correction;
    if(task.status==='corrected')replaceSpan(task,task.raw);
    clearCorrection();
    task.view.input.focus?.({preventScroll:true});
  }

  async function proofread(view,raw,from,inline){
    const task=correction={view,raw,from,to:from+raw.length,value:view.input.value,
      status:'pending',request:new AbortController()};
    view.onCorrection(task.status);
    task.timer=setTimeout(()=>{
      if(correction!==task)return;
      task.request.abort();
      task.status='fallback';
      task.view.onCorrection(task.status);
    },6500);
    let result;
    try{
      result=await correct(raw,inline,task.request.signal);
    }catch{
      // The raw transcript is already editable, including when the model is offline.
    }finally{
      clearTimeout(task.timer);
    }
    if(correction!==task||task.request.signal.aborted)return;
    task.status='fallback';
    if(result?.status==='corrected'&&typeof result.text==='string'&&result.text.trim()){
      if(!replaceSpan(task,result.text))return clearCorrection();
      task.status='corrected';
    }else if(result?.status==='unchanged')task.status='unchanged';
    task.view.onCorrection(task.status);
  }

  function paint({button,render}){
    button.setAttribute('aria-pressed',String(!!active));
    button.disabled=!!active;
    render(active&&{
      phase:active.phase,words:active.words,stream:active.stream,switched:active.switched,
      startedAt:active.startedAt,endedAt:active.endedAt
    });
  }

  function finish(session,error){
    if(active!==session)return;
    active=null;
    clearTimeout(session.timer);
    release(session.stream);
    paint(session.view);
    if(error)report(error);
  }

  function cancel(){
    clearCorrection();
    if(!active)return;
    const session=active;
    finish(session);
    session.upload?.abort();
    // A stopped microphone must never block sending or navigating away.
    try{session.recognition?.abort();}catch{/* Already detached. */}
  }

  // Interim results belong to the recording bar. Only an explicit confirmation
  // may replace the original selection in the draft.
  function commit(session,words){
    if(active!==session||!session.confirmed)return;
    const {input,draft,resize}=session.view;
    const {original,from,to}=session;
    if(input.isConnected===false||input.value!==original||draft.text!==original)return cancel();
    if(!words.trim())return finish(session,micErrors['no-speech']);
    draft.text=input.value=original.slice(0,from)+words+original.slice(to);
    finish(session);
    input.focus?.({preventScroll:true});
    input.setSelectionRange(from+words.length,from+words.length);
    resize();
    if(canCorrect()){
      const inline=!!original.slice(to).trim()||/[^。！？!?；;：:\s]\s*$/.test(original.slice(0,from));
      void proofread(session.view,words,from,inline);
    }
  }

  async function apply(session){
    if(!session.blob)return commit(session,session.words);
    session.phase='transcribing';
    paint(session.view);
    session.upload=new AbortController();
    session.timer=setTimeout(()=>{
      session.upload.abort();
      finish(session,'语音转写超时，请检查网络后重试');
    },90000);
    try{
      const text=await transcribe(session.blob,session.upload.signal);
      commit(session,normalizeWords(text));
    }catch(error){
      finish(session,error.message);
    }
  }

  function captured(session){
    if(active!==session)return;
    clearTimeout(session.timer);
    release(session.stream);
    session.stream=null;
    session.recognition=null;
    session.recorder=null;
    session.endedAt??=Date.now();
    if(!session.blob?.size&&!session.words.trim()){
      return finish(session,session.confirmed||session.blob?micErrors['no-speech']:'');
    }
    if(session.confirmed)return apply(session);
    // Silence or the recording limit may stop the mic before the user decides.
    session.phase='ready';
    paint(session.view);
  }

  function stop(session){
    if(active!==session||session.phase!=='listening')return;
    session.phase='stopping';
    session.endedAt=Date.now();
    clearTimeout(session.timer);
    paint(session.view);
    try{
      (session.recorder||session.recognition).stop();
    }catch{
      cancel();
      report('收音已中断，请重新点击语音输入');
    }
  }

  function confirm(){
    if(!active||active.confirmed||!['listening','ready'].includes(active.phase))return;
    active.confirmed=true;
    if(active.phase==='ready')return apply(active);
    stop(active);
  }

  function listening(session){
    if(active!==session||session.phase!=='opening')return;
    session.phase='listening';
    session.startedAt=Date.now();
    session.timer=setTimeout(()=>stop(session),60000);
    paint(session.view);
  }

  async function record(session,switched=false){
    const {navigator,MediaRecorder}=platform;
    clearTimeout(session.timer);
    session.phase='opening';
    session.startedAt=null;
    session.switched=switched;
    paint(session.view);
    try{
      const stream=await navigator.mediaDevices.getUserMedia({audio:true});
      if(active!==session)return release(stream);
      session.stream=stream;
      const mimeType=['audio/webm;codecs=opus','audio/ogg;codecs=opus','audio/mp4']
        .find(type=>MediaRecorder.isTypeSupported?.(type));
      const recorder=session.recorder=new MediaRecorder(stream,{audioBitsPerSecond:32000,...(mimeType&&{mimeType})});
      const chunks=[];
      recorder.ondataavailable=event=>{if(active===session&&event.data.size)chunks.push(event.data);};
      recorder.onerror=event=>finish(session,microphoneError(event.error?.name));
      recorder.onstop=()=>{
        if(active!==session||session.recorder!==recorder)return;
        session.blob=new Blob(chunks,{type:recorder.mimeType||chunks[0]?.type});
        captured(session);
      };
      recorder.start();
      listening(session);
    }catch(error){
      finish(session,microphoneError(error.name));
    }
  }

  function speechFailure(session,code){
    session.recognition=null;
    if(code==='aborted')return finish(session);
    if(['not-allowed','NotAllowedError','SecurityError','no-speech'].includes(code)){
      if(code==='no-speech'&&session.words)return captured(session);
      return finish(session,microphoneError(code));
    }
    const reason=micErrors[code]||'浏览器语音识别启动失败';
    preferStudio=!!canRecord();
    if(session.words){
      report(reason+'，可以确认已识别的部分');
      return captured(session);
    }
    if(preferStudio){
      if(session.phase!=='stopping'&&!platform.document?.hidden)return record(session,true);
      return finish(session,reason+'，再次点击语音输入可使用 Studio 录音');
    }
    if(code==='audio-capture')return finish(session,reason);
    finish(session,reason+(enabled()?'，请用支持录音的浏览器打开 HTTPS 站点':'，请联系管理员配置 Studio 语音识别'));
  }

  function start(view){
    if(active)return;
    clearCorrection();
    if(platform.isSecureContext===false)return report('请通过 HTTPS 或本机 localhost 打开 Studio 后使用麦克风');
    const {value:original,selectionStart:from,selectionEnd:to}=view.input;
    const session=active={view,original,from,to,words:'',phase:'opening'};
    if((preferStudio||!Recognition)&&canRecord())return record(session);
    if(!Recognition)return finish(session,'当前浏览器不支持录音，请换用支持录音的浏览器');
    paint(view);
    try{
      const recognition=session.recognition=new Recognition();
      recognition.lang='zh-CN';
      recognition.interimResults=true;
      recognition.continuous=true;
      const current=()=>active===session&&session.recognition===recognition;
      recognition.onstart=()=>{if(current())listening(session);};
      recognition.onresult=({results})=>{
        if(!current())return;
        // Each event replaces the previous snapshot, including withdrawn words.
        session.words=normalizeWords(Array.from(results,row=>row[0]?.transcript||'').join(''));
        paint(session.view);
      };
      recognition.onend=()=>{if(current())captured(session);};
      recognition.onerror=({error})=>{if(current())speechFailure(session,error);};
      recognition.start();
    }catch(error){
      if(active===session)speechFailure(session,error.name);
    }
  }

  function bind(button,input,draft,resize,render,onCorrection=()=>{}){
    const view={button,input,draft,resize,render,onCorrection};
    if(correction&&(correction.view.draft!==draft||correction.value!==input.value))clearCorrection();
    if(correction){
      correction.view=view;
      onCorrection(correction.status);
    }
    if(active&&(active.view.draft!==draft||active.original!==input.value))cancel();
    if(active){
      active.view.render(null);
      active.view=view;
    }
    paint(view);
    const edited=()=>{if(active?.view===view||correction?.view===view)cancel();};
    input.addEventListener('input',edited);
    input.addEventListener('compositionstart',edited);
    button.type='button';
    button.onclick=()=>start(view);
  }
  return {bind,cancel,confirm,restore};
}
