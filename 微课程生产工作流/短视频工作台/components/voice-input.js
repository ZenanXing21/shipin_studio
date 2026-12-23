import {element as el} from './generative-ui.js';

function iconButton(label,path,classes){
  const button=el('button',undefined,'voice-button '+classes);
  button.type='button';
  button.title=label;
  button.setAttribute('aria-label',label);
  const icon=document.createElementNS('http://www.w3.org/2000/svg','svg');
  const stroke=document.createElementNS(icon.namespaceURI,'path');
  icon.setAttribute('viewBox','0 0 24 24');
  icon.setAttribute('aria-hidden','true');
  stroke.setAttribute('d',path);
  icon.append(stroke);
  button.append(icon);
  return button;
}

// Meter the existing Studio recorder stream only. Browser dictation exposes
// words, not audio samples, and must not request a second microphone stream.
function levelMeter(canvas,stream,context){
  if(!stream||context?.state!=='running'||matchMedia('(prefers-reduced-motion: reduce)').matches)return;
  let source,frame;
  const dispose=()=>{
    cancelAnimationFrame(frame);
    source?.disconnect();
    canvas.hidden=true;
  };
  try{
    const analyser=context.createAnalyser();
    analyser.fftSize=1024;
    source=context.createMediaStreamSource(stream);
    source.connect(analyser);
    const samples=new Uint8Array(analyser.fftSize), levels=new Float32Array(190);
    const pen=canvas.getContext('2d');
    let previous=0;
    canvas.hidden=false;
    function draw(now){
      if(!canvas.isConnected)return dispose();
      frame=requestAnimationFrame(draw);
      if(now-previous<45)return;
      previous=now;
      analyser.getByteTimeDomainData(samples);
      let peak=0;
      for(const value of samples)peak=Math.max(peak,Math.abs(value-128));
      levels.copyWithin(0,1);
      levels[levels.length-1]=Math.min(1,peak/65);
      const width=canvas.clientWidth;
      if(canvas.width!==width*2)canvas.width=width*2;
      pen.clearRect(0,0,canvas.width,canvas.height);
      pen.fillStyle=getComputedStyle(canvas).color;
      for(let x=width-2,i=levels.length-1;x>=0&&i>=0;x-=5,i--){
        const height=2+Math.round(23*levels[i]);
        pen.fillRect(x*2,canvas.height/2-height,5,height*2);
      }
    }
    frame=requestAnimationFrame(draw);
    return dispose;
  }catch{
    dispose();
  }
}

export function attachVoiceInput({dictation,toolbar,send,input,draft,resize,onToggle,audioContext}){
  const placeholder=input.placeholder;
  const mic=iconButton('语音输入','M9 5a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0z M5 10v1a7 7 0 0 0 14 0v-1 M12 18v4','voice-input');
  const cancel=iconButton('取消本次听写','M6 6l12 12M18 6 6 18','voice-cancel');
  const confirm=iconButton('确认并填入文字','M5 12.5 10 17 19 7','voice-confirm primary');
  const bar=el('div',undefined,'voice-bar'), clock=el('span',undefined,'voice-time');
  const label=el('span',undefined,'voice-label'), wave=el('canvas',undefined,'voice-levels');
  bar.tabIndex=-1;
  bar.setAttribute('role','group');
  bar.setAttribute('aria-label','语音输入');
  label.setAttribute('role','status');
  clock.setAttribute('aria-hidden','true');
  wave.setAttribute('aria-hidden','true');
  wave.height=56;
  wave.hidden=true;
  cancel.setAttribute('aria-keyshortcuts','Escape');
  cancel.onclick=()=>{
    dictation.cancel();
    input.focus({preventScroll:true});
  };
  confirm.onclick=dictation.confirm;
  bar.append(cancel,clock,label,wave,confirm);
  bar.hidden=true;
  const shortcuts=toolbar.querySelector('.composer-shortcuts');
  const note=el('span',undefined,'voice-correction');
  const message=el('span'), original=el('button');
  message.setAttribute('role','status');
  original.type='button';
  original.onclick=dictation.restore;
  note.hidden=true;
  note.append(message,original);
  shortcuts.before(note);
  send.before(mic);
  toolbar.after(bar);
  toolbar.parentElement.addEventListener('keydown',event=>{
    if(!bar.hidden&&event.key==='Escape'&&!event.isComposing){
      event.preventDefault();
      event.stopPropagation();
      cancel.click();
    }
  });

  let timer,dispose;
  dictation.bind(mic,input,draft,resize,state=>{
    const toggle=toolbar.hidden!==!!state;
    toolbar.hidden=!!state;
    bar.hidden=!state;
    if(toggle){
      input.placeholder=state?'点 ✓ 填入文字，点 × 取消听写':placeholder;
      onToggle();
    }
    if(state?.phase!=='listening'){
      clearInterval(timer);
      timer=undefined;
      dispose?.();
      dispose=undefined;
    }
    if(!state){
      label.textContent='';
      return;
    }
    const {phase,words,startedAt,endedAt,stream,switched}=state;
    bar.dataset.phase=phase;
    confirm.disabled=phase!=='listening'&&phase!=='ready';
    const showTime=()=>{
      const seconds=Math.floor(((endedAt||Date.now())-startedAt)/1000);
      clock.textContent=String(Math.floor(seconds/60)).padStart(2,'0')+':'+String(seconds%60).padStart(2,'0');
    };
    clock.hidden=!startedAt;
    if(startedAt)showTime();
    if(phase==='listening'&&!timer){
      timer=setInterval(showTime,250);
      dispose=levelMeter(wave,stream,audioContext());
    }
    const prompt={
      opening:'正在打开麦克风…',
      listening:stream?(switched?'已切换到录音，请重新说':'正在录音'):'正在听写',
      stopping:'正在结束收音…',
      ready:'录音已结束，点 ✓ 转成文字',
      transcribing:'正在转成文字…'
    };
    label.textContent=words&&phase==='ready'?'待确认 · '+words:words||prompt[phase];
    label.classList.toggle('voice-preview',!!words);
    if(words)label.scrollTop=label.scrollHeight;
    if(toggle&&bar.isConnected)bar.focus({preventScroll:true});
  },status=>{
    shortcuts.hidden=!!status;
    note.hidden=!status;
    note.dataset.status=status||'';
    message.textContent={
      pending:'AI 校对中…',corrected:'AI 已校对',unchanged:'AI 已校对',fallback:'校对未完成，已保留原文'
    }[status]||'';
    original.hidden=status!=='pending'&&status!=='corrected';
    original.textContent=status==='pending'?'保留原文':'恢复原文';
  });
}
