import {studioFetch,studioPath} from './web-paths.js';

export const assetKinds = ['图片','视频','音频','字幕','文档','动效'];
const materialFile=/\.(png|jpe?g|webp|mp4|webm|mp3|wav|m4a|aac|ogg|txt|md|markdown|json|docx|pptx|pdf|srt|zip)$/i;
const droppedPaths=new WeakMap();
const filesOnly=files=>({files,directories:[],skipped:0});
const megabyte=1024**2;
const directUploadLimit=4*megabyte;
const smallestPart=256*1024;
const sizeFormat=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2});

export function formatUploadSize(bytes){
  if(bytes<1024)return `${sizeFormat.format(bytes)} 字节`;
  if(bytes<megabyte)return `${sizeFormat.format(bytes/1024)} KB`;
  return `${sizeFormat.format(bytes/megabyte)} MB`;
}

export function assetUploadSizeError(file,limit){
  if(!(limit>0&&file.size>limit))return '';
  const max=formatUploadSize(limit), size=formatUploadSize(file.size);
  const actual=size===max?`${sizeFormat.format(file.size)} 字节`:size;
  return `文件大小 ${actual}，超过单文件上限 ${max}，请缩小后重新上传`;
}

export async function droppedAssets(transfer){
  // Capture the browser's file entries while the drop event still has access to them.
  const roots=Array.from(transfer.items||[]).filter(item=>item.kind==='file').map(item=>{
    const getEntry=item.getAsEntry||item.webkitGetAsEntry;
    return getEntry?.call(item)||item.getAsFile?.();
  }).filter(Boolean);
  if(!roots.length)return filesOnly(Array.from(transfer.files||[]));
  const result=filesOnly([]);
  async function walk(entry,parent=''){
    const path=parent?parent+'/'+entry.name:entry.name;
    if(entry.isDirectory){
      if(entry.name==='__MACOSX'||entry.name.startsWith('.'))return;
      result.directories.push(path);
      const reader=entry.createReader();
      while(true){
        const children=await new Promise((resolve,reject)=>reader.readEntries(resolve,reject));
        if(!children.length)break;
        for(const child of children)await walk(child,path);
      }
    }else if(parent&&(!materialFile.test(entry.name)||entry.name.startsWith('.'))){
      result.skipped++;
    }else{
      const file=entry.isFile?await new Promise((resolve,reject)=>entry.file(resolve,reject)):entry;
      if(parent)droppedPaths.set(file,path);
      result.files.push(file);
    }
  }
  for(const root of roots)await walk(root);
  return result;
}

export const relativeAssetPath=file=>droppedPaths.get(file)||file.webkitRelativePath||'';

export function chooseAssetDirectory(){
  const input=document.createElement('input');
  if(!('webkitdirectory' in input))throw Error('此浏览器暂不支持选择文件夹，可使用上传素材。');
  input.type='file';
  input.multiple=true;
  input.webkitdirectory=true;
  input.hidden=true;
  document.body.append(input);
  return new Promise((resolve,reject)=>{
    input.addEventListener('cancel',()=>{input.remove();resolve(null);},{once:true});
    input.addEventListener('change',()=>{
      const selected=[...input.files];
      input.remove();
      const files=selected.filter(file=>materialFile.test(file.name));
      if(!files.length){reject(Error('文件夹里没有支持的素材文件。'));return;}
      resolve({files,skipped:selected.length-files.length});
    },{once:true});
    input.click();
  });
}

export function uploadError(status,payload,{file,limit}={}){
  const messages={401:'登录已过期，请重新登录后上传',403:'当前登录无法上传到这个项目',
    408:'服务器接收文件超时，请重试',413:'服务器限制了本次上传的文件大小',
    502:'上传服务暂时不可用',503:'上传服务暂时不可用',504:'上传服务响应超时'};
  const detail=typeof payload?.error==='string'?payload.error:'';
  if(status===413&&file){
    const max=limit?`，Studio 单文件上限 ${formatUploadSize(limit)}`:'';
    return `${detail||'上传入口拒收本次请求'}（HTTP 413，文件大小 ${formatUploadSize(file.size)}${max}）`;
  }
  if(detail)return detail;
  return (messages[status]||'服务器未返回有效的上传结果')+`（HTTP ${status}）`;
}

async function uploadReply(response,upload){
  const result=await response.json().catch(()=>null);
  if(!response.ok||!result||typeof result!=='object')throw Error(uploadError(response.status,result,upload));
  return result;
}

export async function finishAssetUpload(result,status){
  if(result?.id||Array.isArray(result?.assets))return result;
  if(!/^[a-f0-9]{16}$/.test(result?.job||''))throw Error(uploadError(status,result));
  const url=studioPath('/api/asset-import/'+result.job);
  let retries=3;
  while(true){
    await new Promise(resolve=>setTimeout(resolve,800));
    const response=await studioFetch(url);
    if([502,503,504].includes(response.status)&&retries>0){
      retries--;
      await new Promise(resolve=>setTimeout(resolve,2000));
      continue;
    }
    const progress=await uploadReply(response);
    retries=3;
    if(progress.status==='done'&&Array.isArray(progress.result?.assets))return progress.result;
    if(!['queued','running'].includes(progress.status))throw Error(uploadError(response.status,progress));
  }
}

export async function uploadAssetDirectories(folder,directories){
  for(let offset=0;offset<directories.length;offset+=200){
    await uploadReply(await studioFetch(studioPath('/api/asset-folders'),{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({folder,directories:directories.slice(offset,offset+200)})
    }));
  }
}

// A disk-backed File can be readable in the page but inaccessible to the
// network process (notably synced folders). Snapshot only the pending block.
async function readUploadBlock(file,start,end){
  try{
    const bytes=await file.slice(start,end).arrayBuffer();
    if(bytes.byteLength!==end-start)throw Error();
    return new Blob([bytes],{type:'application/octet-stream'});
  }catch{
    throw Error('无法读取本地文件，请确认已下载到本机，关闭占用文件的程序后重新添加');
  }
}

async function postUpload(query,body,onRetry){
  const url=studioPath('/api/upload?'+query);
  // Replay the same upload and offset only. A direct import is not replayable.
  const retries=['start','part','finish'].includes(query.get('phase'))?2:0;
  for(let attempt=0;;attempt++){
    const controller=new AbortController();
    const timer=setTimeout(()=>controller.abort(),300000);
    try{
      const response=await studioFetch(url,{method:'POST',body,signal:controller.signal});
      if(attempt>=retries||![408,502,503,504].includes(response.status))return response;
      await response.body?.cancel();
    }catch(error){
      if(attempt>=retries){
        throw Error(controller.signal.aborted?'上传超时，请重试':'上传连接中断，请检查网络后重试',{cause:error});
      }
    }finally{clearTimeout(timer);}
    onRetry?.(attempt+1,retries);
    await new Promise(resolve=>setTimeout(resolve,350*2**attempt));
  }
}

async function uploadInParts(query,file,limit,onProgress,onRetry){
  const init=new URLSearchParams(query);
  init.set('phase','start');init.set('size',file.size);
  const start=await uploadReply(await postUpload(init,undefined,onRetry),{file,limit});
  const {upload}=start;
  if(!/^[a-f0-9]{16}$/.test(upload||'')||!Number.isInteger(start.part_size)||start.part_size<1){
    throw Error('服务器未能开始分段上传，请重试');
  }
  let offset=0,partSize=Math.min(start.part_size,directUploadLimit);
  try{
    while(offset<file.size){
      const end=Math.min(file.size,offset+partSize);
      const params=new URLSearchParams({phase:'part',upload,offset});
      const data=await readUploadBlock(file,offset,end);
      const response=await postUpload(params,data,onRetry);
      if(response.status===413&&data.size>smallestPart){
        partSize=Math.max(smallestPart,Math.floor(data.size/2));
        continue;
      }
      const part=await uploadReply(response,{file,limit});
      if(!Number.isInteger(part.received)||part.received<end||part.received>file.size){
        throw Error('服务器返回的上传进度无效，请重试');
      }
      offset=part.received;
      onProgress?.(Math.floor(offset*100/file.size));
    }
    const response=await postUpload(new URLSearchParams({phase:'finish',upload}),undefined,onRetry);
    return {result:await uploadReply(response,{file,limit}),status:response.status};
  }catch(error){
    postUpload(new URLSearchParams({phase:'cancel',upload})).catch(()=>{});
    throw error;
  }
}

export async function uploadAsset(file,folder,limit,{onProgress,onProcessing,onRetry}={}){
  const error=assetUploadSizeError(file,limit);
  if(error)throw Error(error);
  const query=new URLSearchParams({folder,name:file.name});
  const path=relativeAssetPath(file);
  if(path)query.set('relative_path',path);
  if(/\.zip$/i.test(file.name))query.set('background','1');
  // Keep small batch imports fast. Chat attachments and archives always
  // have an upload id, even if the whole file fits into a single part.
  const direct=!onProgress&&!query.has('background')&&file.size<=directUploadLimit
    ? await postUpload(query,await readUploadBlock(file,0,file.size)) : null;
  const {result,status}=!direct||direct.status===413&&file.size>smallestPart
    ? await uploadInParts(query,file,limit,onProgress,onRetry)
    : {result:await uploadReply(direct,{file,limit}),status:direct.status};
  onProcessing?.();
  return finishAssetUpload(result,status);
}

export const uploadedAssets=result=>Array.isArray(result.assets)?result.assets:[result];

export function assetUploadZone(onSelection,onError,limit){
  const input=document.createElement('input');
  input.type='file';input.multiple=true;input.hidden=true;
  input.accept='.zip,.png,.jpg,.jpeg,.webp,.pdf,.pptx,.docx,.md,.markdown,.txt,.json,.mp3,.wav,.m4a,.aac,.ogg,.srt,.mp4,.webm';
  const zone=document.createElement('button');
  zone.type='button';zone.className='asset-upload-zone';
  const plus=document.createElement('span');plus.className='asset-upload-plus';plus.textContent='＋';
  plus.setAttribute('aria-hidden','true');
  const label='拖放文件或文件夹，也可点击上传';
  const title=document.createElement('strong');title.textContent=label;
  const hint=document.createElement('small');hint.textContent='ZIP、图片、PDF、课件及其他项目素材';
  if(limit)hint.textContent+=` · 单文件上限 ${formatUploadSize(limit)}`;
  zone.append(plus,title,hint);
  async function receive(read){
    if(zone.disabled)return;
    zone.disabled=true;
    title.textContent='正在导入素材…';
    try{
      const selection=await read();
      if(selection.files.length||selection.directories.length)await onSelection(selection);
    }catch(error){onError(error.message||'无法读取拖入的素材');}
    finally{zone.disabled=false;title.textContent=label;}
  }
  zone.onclick=()=>input.click();
  input.onchange=()=>{const files=[...input.files];input.value='';receive(()=>filesOnly(files));};
  let dragTimer;
  zone.ondragover=event=>{
    if(![...event.dataTransfer.types].includes('Files'))return;
    event.preventDefault();event.dataTransfer.dropEffect=zone.disabled?'none':'copy';
    zone.classList.toggle('drop-active',!zone.disabled);
    clearTimeout(dragTimer);
    dragTimer=setTimeout(()=>zone.classList.remove('drop-active'),850);
  };
  zone.ondragleave=event=>{if(!zone.contains(event.relatedTarget))zone.classList.remove('drop-active');};
  zone.ondrop=event=>{
    event.preventDefault();zone.classList.remove('drop-active');
    receive(async()=>{
      const selection=await droppedAssets(event.dataTransfer);
      if(!selection.files.length&&!selection.directories.length)throw Error('未读到拖入的文件，请从本地文件夹拖放。');
      return selection;
    });
  };
  const wrapper=document.createElement('div');wrapper.append(input,zone);return wrapper;
}

export function assetFolders(assets,declared=[]){
  const paths=new Set();
  for(const path of [...declared,...assets.flatMap(asset=>asset.directories||[])]){
    const parts=path.split('/');
    for(let depth=1;depth<=parts.length;depth++)paths.add(parts.slice(0,depth).join('/'));
  }
  return [...paths].sort((a,b)=>a.localeCompare(b,'zh-CN'));
}

export function assetInFolder(item,folder){
  return !folder||(item.directories||[]).some(path=>path===folder||path.startsWith(folder+'/'));
}
