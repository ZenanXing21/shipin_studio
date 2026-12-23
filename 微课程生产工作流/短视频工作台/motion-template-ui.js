import {duration,makeStage,paint} from './scene.js';
import {element as el} from './components/generative-ui.js';
import {studioPath} from './web-paths.js';

const assetURL=key=>studioPath('/media/'+encodeURIComponent(key));
const localImage='template-local-image';

export function motionPlayer(source, resolveAsset=assetURL){
  let project=source, end=duration(source), playing=false, request;
  const frame=makeStage(source);
  const player=el('div',undefined,'motion-preview'), controls=el('div',undefined,'motion-player-controls');
  const scrub=el('input'), toggle=el('button','播放动效');
  frame.classList.add('proposal-stage');
  frame.dataset.ratio=source.ratio;
  scrub.type='range';scrub.min=0;scrub.max=end;scrub.step=.001;scrub.value=end;
  scrub.setAttribute('aria-label','动效预览进度');
  toggle.type='button';
  function draw(time){
    scrub.value=time;
    paint(frame,project,Math.min(time,Math.max(0,end-.001)),resolveAsset);
  }
  function pause(){
    playing=false;cancelAnimationFrame(request);toggle.textContent='播放动效';
  }
  toggle.onclick=()=>{
    if(playing){pause();return;}
    const from=Number(scrub.value)>=end-.005?0:Number(scrub.value), start=performance.now();
    playing=true;toggle.textContent='暂停动效';
    function tick(now){
      if(!player.isConnected){pause();return;}
      const time=Math.min(end,from+(now-start)/1000);
      draw(time);
      if(time<end)request=requestAnimationFrame(tick);
      else pause();
    }
    tick(start);
  };
  scrub.oninput=()=>{pause();draw(Number(scrub.value));};
  controls.append(toggle,scrub);player.append(frame,controls);
  requestAnimationFrame(()=>{if(player.isConnected&&!playing)draw(Number(scrub.value));});
  return {element:player,pause,refresh(next){
    project=next;
    const newEnd=duration(next);
    if(newEnd!==end){pause();end=newEnd;scrub.max=end;draw(end);}
    else draw(Number(scrub.value));
  }};
}

function field(label,input){
  const result=el('label',undefined,'template-field');
  result.append(el('span',label),input);
  return result;
}

export function showMotionTemplate({template,assets=[],upload,onApply,insert=false}){
  if(document.querySelector('.motion-template-dialog[open]'))return;
  const dialog=el('dialog',undefined,'motion-template-dialog');
  const title=el('h2',template.title);
  title.id='motion-template-title';dialog.setAttribute('aria-labelledby',title.id);
  const form=el('form');
  const heading=el('div',undefined,'motion-template-heading');
  const info=el('div');info.append(title,el('small',`${template.category} · ${template.seconds} 秒 · ${template.ratio}`));
  const close=el('button','关闭');close.type='button';close.onclick=()=>dialog.close();
  heading.append(info,close);
  const slot=template.image_slot;
  const name=el('input');name.value=template.title;name.maxLength=100;
  const pickImage=el('select'), imageFile=el('input');
  const pickScene=template.text_slots&&template.project.scenes.length>1?el('select'):null;
  let imageURL='', uploading=false;
  const status=el('p',undefined,'motion-template-status');status.setAttribute('role','status');status.hidden=true;
  const currentFields=new Map();
  const textLayers=template.project.scenes.flatMap(shot=>shot.layers).filter(layer=>template.text_fields.includes(layer.id));
  const byId=new Map(textLayers.map(layer=>[layer.id,layer]));
  const names=new Map(),counts=new Map();
  for(const layer of textLayers)names.set(layer.name,(names.get(layer.name)||0)+1);
  const substitutions=template.text_slots?.map(({label,layers})=>({label,ids:layers}))||textLayers.map(layer=>{
    const count=(counts.get(layer.name)||0)+1;counts.set(layer.name,count);
    return {label:names.get(layer.name)>1?`${layer.name} ${count}`:layer.name,ids:[layer.id]};
  });
  const fields=el('div',undefined,'motion-template-fields');
  const extra=el('details');extra.append(el('summary','更多文字'));
  const controls=[], sampleFields=[];
  function clippedDraft(image=pickImage.value || (imageURL?localImage:'')){
    const project=structuredClone(template.project);
    project.name=name.value.trim()||template.title;
    if(pickScene?.value)project.scenes=project.scenes.filter(shot=>shot.id===pickScene.value);
    for(const shot of project.scenes){
      if(slot&&image)shot.layers=shot.layers.filter(layer=>!slot.omit.includes(layer.id));
      for(const layer of shot.layers){
        if(currentFields.has(layer.id))layer.text=currentFields.get(layer.id);
        if(slot&&image&&slot.layer===layer.id){
          Object.assign(layer,{id:layer.id+'-image',name:slot.label,type:'image',asset:image,fit:'contain'});
        }
      }
    }
    return project;
  }
  const player=motionPlayer(template.project,key=>key===localImage?imageURL:assetURL(key));
  const redraw=()=>player.refresh(clippedDraft());
  function updateImage(){
    const file=imageFile.files[0];
    if(imageURL)URL.revokeObjectURL(imageURL);
    imageURL=file?URL.createObjectURL(file):'';
    for(const control of sampleFields)control.hidden=Boolean(file||pickImage.value);
    redraw();
  }
  if(onApply){
    if(!insert)fields.append(field('作品名称',name));
    if(pickScene){
      pickScene.append(new Option('完整模板',''),...template.project.scenes.map(shot=>new Option(shot.name,shot.id)));
      fields.append(field('使用镜头',pickScene));
      pickScene.onchange=()=>{
        const scene=template.project.scenes.find(shot=>shot.id===pickScene.value);
        const visible=new Set(scene?.layers.map(layer=>layer.id));
        for(const {control,ids} of controls)control.hidden=Boolean(scene&&!ids.some(id=>visible.has(id)));
        extra.hidden=!controls.some(({control})=>control.parentElement===extra&&!control.hidden);
        redraw();
      };
    }
    for(const [position,{label,ids}] of substitutions.entries()){
      const layer=byId.get(ids[0]);
      if(!layer)continue;
      const text=el('textarea');text.value=layer.text;text.rows=layer.text.includes('\n')?2:1;
      text.maxLength=500;text.oninput=()=>{for(const id of ids)currentFields.set(id,text.value);redraw();};
      const control=field(label,text);
      controls.push({control,ids});
      if(slot?.omit.some(id=>ids.includes(id)))sampleFields.push(control);
      (position<5?fields:extra).append(control);
    }
    if(extra.childElementCount>1)fields.append(extra);
    if(slot){
      pickImage.append(new Option('保留模板示例',''),...assets.filter(item=>!item.library_hidden&&item.kind==='图片'&&item.reusable!==false)
        .map(item=>new Option(item.title,item.id)));
      imageFile.type='file';imageFile.accept='.png,.jpg,.jpeg,.webp';
      imageFile.onchange=()=>{if(imageFile.files.length)pickImage.value='';updateImage();};
      pickImage.onchange=()=>{imageFile.value='';updateImage();};
      fields.append(field(slot.label,pickImage),field('上传图片',imageFile));
    }
  }
  const body=el('div',undefined,'motion-template-body');
  body.append(player.element);
  if(onApply)body.append(fields);
  form.append(heading,body,status);
  if(onApply){
    const footer=el('div',undefined,'dialog-actions');
    const submit=el('button',insert?'插入镜头':'创建并编辑','accent primary');submit.type='submit';
    footer.append(submit);form.append(footer);
    form.onsubmit=async event=>{
      event.preventDefault();
      if(uploading)return;
      uploading=true;player.pause();close.disabled=submit.disabled=true;fields.inert=true;status.hidden=true;
      try{
        const file=imageFile.files?.[0];
        const image=file?(await upload(file)).id:pickImage.value;
        await onApply(clippedDraft(image));
        dialog.close();
      }catch(error){status.textContent=error.message;status.hidden=false;}
      finally{uploading=false;close.disabled=submit.disabled=false;fields.inert=false;}
    };
  }
  dialog.oncancel=event=>{if(uploading)event.preventDefault();};
  dialog.onclose=()=>{player.pause();if(imageURL)URL.revokeObjectURL(imageURL);dialog.remove();};
  dialog.append(form);document.body.append(dialog);dialog.showModal();
}
