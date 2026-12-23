// Run with node --test test_dictation.mjs. No microphone or external speech service needed.
import assert from 'node:assert/strict';
import test from 'node:test';
import {createDictation} from './components/dictation.js';

function fixture(text='',options){
  const engines=[], errors=[];
  class Speech {
    start(){engines.push(this);this.onstart?.();}
    stop(){this.stopped=true;}
    abort(){this.aborted=true;}
    emit(parts,index=0,finals=0){
      const results=parts.map((transcript,i)=>Object.assign([{transcript}],{isFinal:i<finals}));
      this.onresult?.({results,resultIndex:index});
    }
  }
  const controller=createDictation(Speech,message=>errors.push(message),options);
  const draft={text};
  function mount(current=draft){
    const input=Object.assign(new EventTarget(),{
      value:current.text,selectionStart:current.text.length,selectionEnd:current.text.length,
      setSelectionRange(start,end){this.selectionStart=start;this.selectionEnd=end;}
    });
    const button={setAttribute(name,value){this[name]=value;}};
    let status,correction;
    controller.bind(button,input,current,()=>{},value=>{status=value;},value=>{correction=value;});
    return {input,button,preview:()=>status,correction:()=>correction};
  }
  const first=mount();
  first.button.onclick();
  return {...first,mount,draft,engines,errors,controller,voice:engines[0]};
}

test('successive hypotheses and duplicate finals update only the preview until confirmed',()=>{
  const {input,voice,draft,preview,controller}=fixture('要求：');
  for(const text of ['以','以绿','以绿白','以绿白为基','以绿白为基础陪','以绿白为基础配色']){
    voice.emit([text]);
    assert.equal(preview().words,text);
    assert.equal(input.value,'要求：');
    assert.equal(draft.text,'要求：');
  }
  voice.emit(['以绿白为基础配色'],0,1);
  voice.emit(['以绿白为基础配色'],0,1);
  voice.onend();
  assert.equal(preview().phase,'ready');
  assert.equal(draft.text,'要求：');
  controller.confirm();
  controller.confirm();
  assert.equal(draft.text,'要求：以绿白为基础配色');
});

test('updated or withdrawn interim segments preserve confirmed words and intentional repeats',()=>{
  const {voice,draft,preview,controller}=fixture();
  voice.emit(['看一看','看一看','错误尾句'],0,2);
  voice.emit(['看一看','看一看'],2,2);
  assert.equal(preview().words,'看一看看一看');
  voice.emit(['看一看','看一看','，用 AI Studio'],2,3);
  controller.confirm();
  voice.onend();
  assert.equal(draft.text,'看一看看一看，用 AI Studio');
});

test('stop waits for the last result, repeated clicks never start parallel sessions',()=>{
  const {input,button,draft,engines,voice,controller}=fixture('标题：旧色。');
  voice.onend();
  input.setSelectionRange(3,5);
  button.onclick();
  const next=engines[1];
  next.emit(['浅']);
  button.onclick();
  assert.equal(next.stopped,undefined);
  controller.confirm();
  controller.confirm();
  assert.equal(next.stopped,true);
  assert.equal(engines.length,2);
  next.emit(['浅绿色'],0,1);
  assert.equal(input.value,'标题：旧色。');
  next.onend();
  assert.equal(input.value,'标题：浅绿色。');
  assert.equal(input.selectionStart,6);
  button.onclick();
  next.emit(['旧识别']);
  engines[2].emit(['再试一次'],0,1);
  controller.confirm();
  engines[2].onend();
  assert.equal(draft.text,'标题：浅绿色再试一次。');
});

test('redraw keeps the live text, typing or changing conversations invalidates pending results',()=>{
  const {draft,voice,mount,engines,errors}=fixture();
  voice.emit(['以绿']);
  const {input,button,preview}=mount();
  voice.emit(['以 绿 白 为 基 础 配 色']);
  assert.equal(preview().words,'以绿白为基础配色');
  assert.equal(input.value,'');
  input.value=draft.text='手动修改';
  input.dispatchEvent(new Event('input'));
  assert.equal(voice.aborted,true);
  voice.emit(['迟到的结果']);
  assert.equal(draft.text,'手动修改');
  button.onclick();
  const other=mount({text:'第二个对话'});
  assert.equal(engines[1].aborted,true);
  engines[1].emit(['不要回填']);
  engines[1].onerror({error:'network'});
  assert.equal(other.input.value,'第二个对话');
  assert.equal(draft.text,'手动修改');
  assert.deepEqual(errors,[]);
});

test('a withdrawn recognition restores the selection, and a failed request can be retried',()=>{
  const {input,button,engines,voice,errors,controller}=fixture('请用蓝色。');
  voice.onend();
  input.setSelectionRange(2,4);
  button.onclick();
  engines[1].emit(['青']);
  engines[1].emit([]);
  assert.equal(input.value,'请用蓝色。');
  assert.deepEqual([input.selectionStart,input.selectionEnd],[2,4]);
  engines[1].onerror({error:'not-allowed'});
  assert.equal(button['aria-pressed'],'false');
  assert.equal(errors.length,1);
  button.onclick();
  engines[1].onend();
  engines[2].emit(['绿色'],0,1);
  engines[2].onend();
  controller.confirm();
  assert.equal(input.value,'请用绿色。');
});

test('starting Chinese keyboard composition or sending the message rejects late results',()=>{
  const {input,draft,voice,button,controller,engines}=fixture('保留原文');
  input.dispatchEvent(new Event('compositionstart'));
  voice.emit(['旧内容']);
  assert.equal(input.value,'保留原文');
  button.onclick();
  engines[1].emit(['新内容']);
  controller.cancel();
  input.value=draft.text='';
  engines[1].emit(['已发送'],0,1);
  assert.equal(draft.text,'');
  assert.equal(engines[1].aborted,true);
});

function microphone(transcribe=async ()=>'绿 白 配 色',extra={}){
  const tracks=[], recorders=[];
  const mediaDevices={
    async getUserMedia(){
      const track={stop(){this.ended=true;}};
      tracks.push(track);
      return {getTracks:()=>[track]};
    }
  };
  class MediaRecorder{
    start(){recorders.push(this);}
    stop(){
      this.ondataavailable({data:new Blob(['voice'],{type:'audio/webm'})});
      this.onstop();
    }
  }
  const options={enabled:()=>true,platform:{navigator:{mediaDevices},MediaRecorder},transcribe,...extra};
  return {...fixture('要求：',options),tracks,recorders,mediaDevices};
}

test('browser service outage switches to one Studio recording and ignores old browser callbacks',async t=>{
  const {voice,engines,button,draft,errors,tracks,controller,preview}=microphone();
  t.after(controller.cancel);
  voice.onerror({error:'network'});
  voice.onend();
  await Promise.resolve();
  voice.emit(['过期文字']);
  assert.equal(draft.text,'要求：');
  assert.equal(preview().phase,'listening');
  controller.confirm();
  assert.equal(tracks[0].ended,true);
  assert.equal(button.disabled,true);
  await Promise.resolve();
  assert.equal(draft.text,'要求：绿白配色');
  assert.deepEqual(errors,[]);
  await button.onclick();
  assert.equal(engines.length,1);
  assert.equal(tracks.length,2);
  controller.cancel();
  assert.equal(tracks[1].ended,true);
});

test('switching conversations aborts a pending upload and ignores a delayed transcript',async t=>{
  const pending=Promise.withResolvers();
  let sent;
  const {voice,button,draft,mount,controller}=microphone((blob,signal)=>{
    sent={blob,signal};
    return pending.promise;
  });
  t.after(controller.cancel);
  voice.onerror({error:'service-not-allowed'});
  await Promise.resolve();
  controller.confirm();
  assert.equal(sent.blob.type,'audio/webm');
  const other=mount({text:'新对话'});
  assert.equal(sent.signal.aborted,true);
  pending.resolve('迟到的录音');
  await Promise.resolve();
  assert.equal(draft.text,'要求：');
  assert.equal(other.input.value,'新对话');
});

test('late microphone permission cannot start recording after cancellation',async t=>{
  const {voice,tracks,controller,recorders}=microphone();
  t.after(controller.cancel);
  voice.onerror({error:'network'});
  controller.cancel();
  await Promise.resolve();
  assert.equal(tracks[0].ended,true);
  assert.deepEqual(recorders,[]);
});

test('permission, silence, partial text and explicit stop do not reopen the microphone',async t=>{
  for(const [error,action] of [['not-allowed'],['no-speech'],['network','partial'],['network','stop']]){
    const {voice,button,errors,tracks,draft,controller}=microphone();
    t.after(controller.cancel);
    if(action==='partial')voice.emit(['已听到']);
    if(action==='stop')controller.confirm();
    voice.onerror({error});
    await Promise.resolve();
    if(action==='partial')controller.cancel();
    assert.equal(button.disabled,false);
    assert.deepEqual(tracks,[]);
    assert.equal(errors.length,1);
    assert.equal(draft.text,'要求：');
  }
});

test('unavailable devices and missing Studio service are actionable and retryable',async t=>{
  const {voice,button,mediaDevices,controller,errors}=microphone();
  t.after(controller.cancel);
  mediaDevices.getUserMedia=async ()=>{throw new DOMException('device','NotFoundError');};
  voice.onerror({error:'audio-capture'});
  await Promise.resolve();
  assert.match(errors[0],/未找到麦克风/);
  assert.equal(button.disabled,false);
  const local=fixture();
  local.voice.onerror({error:'network'});
  assert.match(local.errors[0],/浏览器语音服务连接失败.*配置 Studio/);
});

test('a failed server request releases the microphone and leaves existing text intact',async t=>{
  const {voice,draft,tracks,errors,button,controller}=microphone(async ()=>{throw Error('语音服务连接失败');});
  t.after(controller.cancel);
  voice.onerror({error:'network'});
  await Promise.resolve();
  controller.confirm();
  await Promise.resolve();
  assert.equal(tracks[0].ended,true);
  assert.equal(draft.text,'要求：');
  assert.deepEqual(errors,['语音服务连接失败']);
  assert.equal(button.disabled,false);
});

test('cancel never replaces the selected text, even after natural end or while stopping',()=>{
  for(const step of ['listening','ready','stopping']){
    const {voice,button,input,draft,engines,controller,preview}=fixture('请用绿色。');
    voice.onend();
    input.setSelectionRange(2,4);
    button.onclick();
    const current=engines[1];
    current.emit(['蓝色'],0,1);
    if(step==='ready')current.onend();
    if(step==='stopping')controller.confirm();
    assert.equal(preview().phase,step);
    controller.cancel();
    current.emit(['迟到的识别结果']);
    current.onend();
    assert.equal(input.value,'请用绿色。');
    assert.equal(draft.text,'请用绿色。');
    assert.deepEqual([input.selectionStart,input.selectionEnd],[2,4]);
    assert.equal(button.disabled,false);
  }
});

test('automatic recording end releases the mic but does not upload without confirmation',async t=>{
  let uploads=0;
  const {voice,button,recorders,controller,tracks,preview,draft}=microphone(async ()=>{
    uploads++;
    return '第一句话';
  });
  t.after(controller.cancel);
  voice.onerror({error:'network'});
  await Promise.resolve();
  recorders[0].stop();
  assert.equal(tracks[0].ended,true);
  assert.equal(preview().phase,'ready');
  assert.equal(uploads,0);
  controller.cancel();
  assert.equal(uploads,0);
  await button.onclick();
  recorders[1].stop();
  controller.confirm();
  controller.confirm();
  await Promise.resolve();
  assert.equal(uploads,1);
  assert.equal(draft.text,'要求：第一句话');
});

function pendingCorrection(){
  const pending=Promise.withResolvers(),calls=[];
  const options={canCorrect:()=>true,correct:(text,inline,signal)=>{
    calls.push({text,inline,signal});
    return pending.promise;
  }};
  return {options,calls,reply:async text=>{
    pending.resolve({text,status:'corrected'});
    await Promise.resolve();
  }};
}

test('correct only the confirmed selection, preserve surrounding text, allow one-click undo',async t=>{
  const {options,calls,reply}=pendingCorrection();
  const {controller,voice,button,engines,input,draft,correction}=fixture('请把原词放在开头。',options);
  t.after(controller.cancel);
  voice.onend();
  input.setSelectionRange(2,4);
  button.onclick();
  engines[1].emit(['语音专写'],0,1);
  engines[1].onend();
  assert.equal(calls.length,0);
  controller.confirm();
  assert.equal(input.value,'请把语音专写放在开头。');
  assert.equal(correction(),'pending');
  assert.equal(calls.length,1);
  assert.equal(calls[0].text,'语音专写');
  assert.equal(calls[0].inline,true);
  await reply('语音转写');
  assert.equal(correction(),'corrected');
  assert.equal(draft.text,'请把语音转写放在开头。');
  controller.restore();
  assert.equal(input.value,'请把语音专写放在开头。');
  assert.equal(draft.text,input.value);
  assert.equal(correction(),null);
});

test('Studio transcription uses the same correction path once and survives a redraw',async t=>{
  const {options,calls,reply}=pendingCorrection();
  const {voice,controller,draft,mount}=microphone(async ()=>'打开ppt',options);
  t.after(controller.cancel);
  voice.onerror({error:'network'});
  await Promise.resolve();
  controller.confirm();
  await Promise.resolve();
  const {input,correction}=mount();
  assert.equal(correction(),'pending');
  assert.equal(draft.text,'要求：打开ppt');
  assert.equal(calls.length,1);
  assert.equal(calls[0].text,'打开ppt');
  input.setSelectionRange(0,1);
  await reply('打开 PPT。');
  assert.equal(input.value,'要求：打开 PPT。');
  assert.equal(input.selectionEnd,1);
  controller.restore();
  assert.equal(input.value,'要求：打开ppt');
});

test('cancelled or interim speech is never sent for correction',()=>{
  const {options,calls}=pendingCorrection();
  const {voice,controller}=fixture('',options);
  voice.emit(['临时文字']);
  voice.emit(['尚未确认'],0,1);
  controller.cancel();
  voice.onend();
  assert.equal(calls.length,0);
});

test('a late edit never overrides typing, new dictation, send, switching chat or keeping the original',async t=>{
  for(const action of ['edit','new','send','switch','keep']){
    const {options,calls,reply}=pendingCorrection();
    const {voice,input,controller,draft,mount,button}=fixture('',options);
    t.after(controller.cancel);
    voice.emit(['第一句'],0,1);
    controller.confirm();
    voice.onend();
    if(action==='edit'){
      input.value=draft.text='我改过了';
      input.dispatchEvent(new Event('input'));
    }else if(action==='new')button.onclick();
    else if(action==='send'){
      controller.cancel();
      input.value=draft.text='';
    }else if(action==='switch')mount({text:'另一个对话'});
    else controller.restore();
    assert.equal(calls[0].signal.aborted,true);
    const expected=draft.text;
    await reply('第一句。');
    assert.equal(draft.text,expected);
    assert.equal(input.value,expected);
  }
});

test('correction failures and malformed replies preserve the raw transcript',async t=>{
  for(const correct of [async()=>{throw Error('offline');},async()=>({status:'corrected',text:''}),async()=>({status:'fallback'})]){
    const {voice,input,controller,correction}=fixture('',{canCorrect:()=>true,correct});
    t.after(controller.cancel);
    voice.emit(['原始文字']);
    voice.onend();
    controller.confirm();
    await Promise.resolve();
    assert.equal(input.value,'原始文字');
    assert.equal(correction(),'fallback');
  }
});

test('a slow correction times out without locking the draft or applying late text',async t=>{
  const {options,calls,reply}=pendingCorrection();
  const {controller,voice,input,draft,correction}=fixture('',options);
  t.after(controller.cancel);
  voice.emit(['语音专写'],0,1);
  voice.onend();
  let expire;
  const timer=t.mock.method(globalThis,'setTimeout',fn=>{expire=fn;});
  controller.confirm();
  timer.mock.restore();
  assert.equal(correction(),'pending');
  expire();
  assert.equal(calls[0].signal.aborted,true);
  await reply('语音转写');
  assert.equal(correction(),'fallback');
  assert.equal(input.value,'语音专写');
  assert.equal(draft.text,input.value);
});
