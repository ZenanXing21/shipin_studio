import {duration, makeStage, paint, shotStart} from './scene.js';
import {recreateVideo,videoEditorURL} from './video-import.js';
import {chatScopeKey,newId,setStudioAccount,signOutStudio,studioApi as api,studioPath} from './web-paths.js';
import {mountTemplateBuilder,templateLibraryChanged,templateThumbnail,useTemplateAssets,watchTemplateLibrary} from './template-builder.js';
import {motionPlayer,showMotionTemplate} from './motion-template-ui.js';
import {assetLibrary,invitations,shareAsset,shareProject,showVideoHistory,switchSpace,teamMembers} from './collaboration-ui.js';
import {assetFolders,assetKinds,assetUploadSizeError,assetUploadZone,chooseAssetDirectory,droppedAssets,relativeAssetPath,
  formatUploadSize,uploadAsset,uploadAssetDirectories,uploadedAssets} from './asset-library.js';
import {ApprovalCard,SelectionCard,DynamicForm,AudioPlayer,VideoPreview,ProgressBar as paintProgress,element as el} from './components/generative-ui.js';
import {createDictation} from './components/dictation.js';
import {attachVoiceInput} from './components/voice-input.js';

import {icon} from './components/icons.js';
import {setupNavigation,welcomeLayout,showGreeting,templateSwitcher} from './components/workspace.js';

const $ = id => document.getElementById(id);
const editorSession = window.parent !== window && new URLSearchParams(location.search).get('embed') === 'editor';
const chatChannel = editorSession ? 'editor' : 'main';
document.body.classList.toggle('editor-session', editorSession);
document.documentElement.classList.toggle('editor-theme', editorSession);
if(!editorSession)setupNavigation();
const intake = ['materials','brief','template'];
const steps = ['materials','brief','script','audio','timing','template','storyboard','roles','edit'];
const labels = ['材料用途','课程需求','口播稿','配音试听','字幕校时','模板风格','文字分镜','素材','视频预览'];
const artifactSteps={script:'script',speech:'audio','voice-choice':'audio',captions:'timing',storyboard:'storyboard',
  'scene-asset':'roles',video:'edit'};
const manualEdits = {'save-script':'保存口播稿修改','save-captions':'保存字幕修改'};
const clarificationKinds = new Set(['input-choice','visual-targets','voice-choice','storyboard-template','ppt-source','material-image-targets']);
let folders=[], folder='taoke', video='', project=null, state=null, assets=[], templates=[], providers={};
let voiceOptions=[], assetDirectories=[], directoryLabels=new Map();
let view='chat', busy=false, uploadTo=null, toastTimeout, pollTimeout, jobStatus, dockOpen=false, previewTime=0;
const Speech=window.SpeechRecognition||window.webkitSpeechRecognition;
const dictation=createDictation(Speech,report,{
  enabled:()=>providers.asr,canCorrect:()=>providers.dictation_correction
});
window.addEventListener('pagehide',dictation.cancel);
let creatingChat=false, chatProgress='', stopChatWatch, navRevision=0;
const chatDrafts=new Map(), outgoing=new Map(), videoJobs=new Map();
const stepTasks=new Map(), stepNotices=new Map();
const composerUploadViews=new WeakMap();
const episodeDrafts=new Map();
const libraryFilters=new Map();
let videoLibrary;
let uploadLimit, videoRecreationLimit, courseSectionLimit;
let space={id:'',can_edit:true}, teams=[], editor=null, lastChange=null;
let voiceSample, voiceSampleRequest=0;
let foldedFolder='', decisionAudio;
const soundedChoices=new Set();

function primeDecisionAudio(){
  const AudioEngine=window.AudioContext||window.webkitAudioContext;
  if(!AudioEngine)return;
  try{
    decisionAudio??=new AudioEngine();
    if(decisionAudio.state!=='running')decisionAudio.resume().catch(()=>{});
  }catch{}
}
document.addEventListener('pointerdown',primeDecisionAudio,{capture:true,once:true});
document.addEventListener('keydown',primeDecisionAudio,{capture:true,once:true});

function announceChoice(){
  const host=$('clarification-host');
  const key=host.dataset.notice;
  if(host.hidden||!key||soundedChoices.has(key)||decisionAudio?.state!=='running'||document.hidden)return;
  soundedChoices.add(key);
  if(soundedChoices.size>128)soundedChoices.delete(soundedChoices.values().next().value);
  const start=decisionAudio.currentTime;
  for(const [pitch,delay] of [[587.3,0],[783.99,.076]]){
    const tone=decisionAudio.createOscillator(), volume=decisionAudio.createGain();
    const at=start+delay;
    tone.frequency.value=pitch;
    volume.gain.setValueAtTime(.0001,at);
    volume.gain.exponentialRampToValueAtTime(.038,at+.018);
    volume.gain.exponentialRampToValueAtTime(.0001,at+.17);
    tone.connect(volume).connect(decisionAudio.destination);
    tone.start(at);tone.stop(at+.18);
  }
}

function report(message){
  $('alert').textContent=message;$('alert').hidden=false;
  clearTimeout(toastTimeout);toastTimeout=setTimeout(()=>$('alert').hidden=true,6400);
}
function btn(text, run, cls=''){
  const button=el('button',text,cls);button.type='button';
  button.onclick=()=>Promise.resolve().then(run).catch(error=>report(error.message));
  return button;
}
function primary(text,run){return btn(text,run,'primary');}
function group(...children){const box=el('div',undefined,'actions');box.append(...children.filter(Boolean));return box;}
function link(text,href,cls=''){const a=el('a',text,cls);a.href=studioPath(href);return a;}
function field(title,input){const label=el('label');label.append(el('span',title),input);return label;}
function input(value='',type='text'){const item=el('input');item.type=type;item.value=value;return item;}
function textarea(value='',rows=4){const item=el('textarea');item.rows=rows;item.value=value;return item;}
function sendOnEnter(input,send){
  let composing=false;
  input.setAttribute('enterkeyhint','send');
  send.setAttribute('aria-keyshortcuts','Enter');
  input.addEventListener('compositionstart',()=>{composing=true;});
  input.addEventListener('compositionend',()=>{composing=false;});
  input.addEventListener('keydown',event=>{
    if(event.defaultPrevented||event.key!=='Enter'||event.shiftKey||event.altKey||event.ctrlKey||event.metaKey||
      composing||event.isComposing||event.keyCode===229)return;
    event.preventDefault();
    if(!event.repeat&&!send.disabled)send.click();
  });
}
function select(items,value=''){
  const item=el('select');
  for(const [key,label] of items)item.append(new Option(label,key));
  item.value=value&&items.some(([key])=>key===value)?value:items[0]?.[0]||'';
  return item;
}
function block(title,...children){
  return ApprovalCard({title,content:children});
}
function audio(item){
  return AudioPlayer({src:studioPath(item.url)});
}
function captionFields(cue,label='字幕'){
  const row=el('div',undefined,'cue');
  const start=input(cue.start,'number'),end=input(cue.end,'number'),text=input(cue.text);
  start.step=end.step='.001';
  start.min=end.min='0';
  text.maxLength=500;
  row.append(field('入点',start),field('出点',end),field(label,text));
  return {row,start,end,text,read:()=>({start:start.valueAsNumber,end:end.valueAsNumber,text:text.value})};
}
function buttonDialog(title, fields, {description='',confirm='确定',destructive=false}={}){
  return new Promise(resolve=>{
    const dialog=$('dialog');$('dialog-title').textContent=title;
    const submit=dialog.querySelector('button[value=ok]');
    submit.textContent=confirm;submit.className=destructive?'danger':'primary';
    $('dialog-fields').replaceChildren(...(description?[el('p',description)]:[]),
      ...fields.map(([name,item])=>field(name,item)));
    dialog.returnValue='';
    dialog.addEventListener('close',()=>resolve(dialog.returnValue==='ok'?fields.map(([,item])=>item.value):null),{once:true});
    dialog.showModal();
    if(destructive)dialog.querySelector('button[value=cancel]').focus();
  });
}
async function bootstrap(){
  const data=await api('workspace');folders=data.folders;providers=data.providers;
  voiceOptions=data.voices||[];
  uploadLimit=data.upload_limit;videoRecreationLimit=data.video_recreation_limit;
  courseSectionLimit=data.course_section_limit;
  space=data.space||{id:'',can_edit:true};
  setStudioAccount(data.account);
  drawAccount(data.account);
  if(data.account&&!editorSession){
    const details=await api('teams');teams=details.teams;drawWorkspaces(details.invitations.length);
  }else if(!editorSession){
    const workspace=$('workspace-controls');
    workspace.hidden=!data.team_login;
    if(data.team_login){
      const login=link('使用培训宝登录',data.team_login,'workspace-login');
      login.target='_blank';login.rel='noopener noreferrer';
      workspace.replaceChildren(el('strong','本机工作区'),login);
    }
  }
  $('new-folder').hidden=!space.can_edit;
  document.body.classList.toggle('team-read-only',!space.can_edit);
}
function drawWorkspaces(pending){
  const root=$('workspace-controls');root.hidden=false;
  const picker=select([['','我的工作区'],...teams.map(team=>[team.id,team.name])],space.id);
  picker.setAttribute('aria-label','切换工作区');picker.onchange=()=>switchSpace(picker.value);
  const management=el('details',undefined,'team-management');
  const summary=el('summary','团队管理'+(pending?' · '+pending+' 条邀请':''));
  summary.append(icon('chevron-down'));
  management.append(summary,group(btn('新建团队',async()=>{
    const values=await buttonDialog('新建团队',[['团队名称',input()]],{confirm:'创建团队'});
    if(values)switchSpace((await api('team-new',{name:values[0]})).id);
  })),group(btn('团队邀请'+(pending?' · '+pending:''),()=>invitations(api,report)),
    space.id?btn('成员',()=>teamMembers(api,space,buttonDialog)):null),
    btn(space.id?'团队共享素材':'分享项目素材',openSpaceAssets));
  root.replaceChildren(picker,management);
}
function openSpaceAssets(){
  const target=folder;
  return assetLibrary(api,space,teams,buttonDialog,
    space.id?null:feedback=>importAssetDirectory(target,feedback),
    space.can_edit&&!space.id?(selection,feedback)=>importLibraryFiles(selection,target,feedback):null,uploadLimit,
    currentFolder(),async id=>{
      await api('import',{folder:target,kind:'team-asset',id});
      if(folder===target&&await getLibrary())draw();
    });
}
function drawAccount(account){
  const panel = $('studio-account');
  panel.hidden = !account || editorSession;
  if (panel.hidden) return;
  const name = el('strong', account.name);
  const signout = btn('退出 Studio', signOutStudio);
  const members = account.role === 'admin' ? btn('企业成员', showMembers) : null;
  const avatar=el('span',Array.from(account.name||'我')[0],'account-avatar');
  avatar.setAttribute('aria-hidden','true');
  const identity=el('div',undefined,'account-identity');
  identity.append(name);
  if(account.tenant)identity.append(el('small',account.tenant));
  signout.replaceChildren(icon('log-out'));
  signout.title='退出 Studio';signout.setAttribute('aria-label',signout.title);
  panel.replaceChildren(avatar,identity,group(members,signout));
}
async function showMembers(){
  const {members} = await api('auth/members');
  const labels = {admin:'管理员', manager:'分级管理员', student:'学员'};
  $('studio-member-list').replaceChildren(...members.map(member => {
    const status = member.active ? labels[member.role] : '已停用';
    return el('li', member.name + ' · ' + status);
  }));
  $('studio-members').showModal();
}
function videoUploadHint(){
  return uploadLimit&&videoRecreationLimit
    ? `单文件上限 ${formatUploadSize(uploadLimit)} · MP4 / WebM 普通视频复刻最多 ${videoRecreationLimit / 60} 分钟`
    : '支持 MP4 / WebM 视频';
}
let libraryRequest=0;
function switchProject(id){
  if(id===folder)return;
  folder=id;
  libraryRequest++;
  assets=[];templates=[];assetDirectories=[];directoryLabels.clear();
  foldedFolder='';
}
async function getLibrary(){
  const current=folder, request=++libraryRequest;
  let data;
  try{data=await api('folder?id='+encodeURIComponent(current));}
  catch(error){
    if(request!==libraryRequest)return false;
    throw error;
  }
  if(request!==libraryRequest||current!==folder)return false;
  if(data.folder?.id!==current)throw Error('项目已切换，请重新加载当前项目');
  assets=data.assets;templates=data.templates;assetDirectories=data.folder.asset_folders||[];
  directoryLabels=new Map(Object.entries(data.folder.directory_labels||{}));
  return true;
}
const displayDirectory=path=>(path||'').split('/').map(part=>directoryLabels.get(part)||part).join('/');
function currentFolder(){return folders.find(item=>item.id===folder);}
function labelFor(stage){return labels[steps.indexOf(stage)]||'视频';}
function media(kind){return assets.filter(item=>!item.library_hidden&&item.kind===kind);}
function getAsset(id){return assets.find(item=>item.id===id);}
function editorURL(t){return studioPath('/editor?'+new URLSearchParams({project:video,...(t!=null?{t}: {})}));}
function chatQuery(id){return new URLSearchParams({id,chat_channel:chatChannel});}
function readProduction(id){return api('production?'+chatQuery(id));}
function composerDraft(){
  const key=video||'new:'+folder;
  if(!chatDrafts.has(key))chatDrafts.set(key,{text:'',refs:[],ratio:'16:9'});
  return chatDrafts.get(key);
}
function appliedTemplate(){
  if(state?.stage==='template'&&state.guided_course?.template_confirmed===false)return null;
  if(video&&state?.ppt_binding)return {...state.ppt_binding,presentation:true};
  const id=video?state?.template:composerDraft().template;
  return templates.find(item=>item.id===id);
}
function chatBusy(){
  return video ? outgoing.has(video)||chatProgress===video||stepTasks.has(video) : creatingChat;
}
const thread=$('conversation-scroll'), latestButton=$('conversation-latest');
let threadEnd=0;
const nearThreadEnd=()=>thread.scrollHeight-thread.clientHeight-thread.scrollTop<48;
function updateLatestButton(){
  threadEnd=thread.scrollHeight-thread.clientHeight;
  latestButton.hidden=view!=='chat'||nearThreadEnd();
}
function scrollThread(){
  thread.scrollTop=thread.scrollHeight;
  updateLatestButton();
}
function drawChatReply(notify=false){
  const top=thread.scrollTop;
  const following=nearThreadEnd();
  draw();
  if(notify)announceChoice();
  if(following)scrollThread();
  else{thread.scrollTop=top;updateLatestButton();}
}
thread.addEventListener('scroll',updateLatestButton,{passive:true});
latestButton.onclick=scrollThread;
const threadResize=new ResizeObserver(()=>{
  // Compare with the previous end so late media and composer sizing keep a reader at the bottom.
  if(view==='chat'&&threadEnd-thread.scrollTop<48)scrollThread();
  else updateLatestButton();
});
for(const node of [thread,$('content'),$('production-progress')])threadResize.observe(node);
function setLocation(){
  stopVoiceSample();
  const url=new URL(location.href);
  const template=!video&&view==='chat'?composerDraft().template:null;
  if(video)url.searchParams.set('video',video);
  else url.searchParams.delete('video');
  if(!video&&(template||folder!=='taoke'))url.searchParams.set('folder',folder);
  else url.searchParams.delete('folder');
  if(template)url.searchParams.set('template',template);
  else url.searchParams.delete('template');
  if(['videos','deleted','templates','media'].includes(view))url.searchParams.set('view',view);
  else url.searchParams.delete('view');
  history.replaceState(null,'',url);
}
function updateVideoList(){
  const current=currentFolder();
  if(!current||!video||!project)return;
  const values={id:video,name:project.name,stage:state?.stage||'edit',change:lastChange};
  const existing=current.videos.find(item=>item.id===video);
  if(existing)Object.assign(existing,values);else current.videos.unshift(values);
}
function updateCurrentProject(snapshot){
  if(snapshot.change?.number<lastChange?.number){
    project={...snapshot.project,name:project.name};
    return;
  }
  project=snapshot.project;
  lastChange=snapshot.change||lastChange;
}
function showProductionProgress(progress,error=''){
  const following=view==='chat'&&nearThreadEnd();
  const card=$('production-progress');
  if(!progress&&!error){
    card.hidden=true;card.replaceChildren();
    delete card.dataset.signature;delete card.dataset.status;
    if(following)scrollThread();
    return;
  }
  const status=error?'failed':progress.status||'running';
  const done=status==='done', step=progress?.step||0;
  paintProgress(card,{
    label:error?'处理失败':progress.detail||progress.title,
    status,value:done?1:step,total:done?1:(step?progress.total:0),error,
  });
  if(following)scrollThread();
}
function finishChatProgress(reply){
  if(!reply||reply.artifact?.job){showProductionProgress(null);return;}
  if(space.can_edit&&clarificationKinds.has(reply.artifact?.kind)){showProductionProgress(null);return;}
  if(reply.error){showProductionProgress({status:'failed',detail:'处理失败'});return;}
  const waiting=reply.pending||clarificationKinds.has(reply.artifact?.kind);
  showProductionProgress(waiting?{status:'waiting',detail:'等待你的回复'}:{status:'done',detail:'处理完成'});
}
function paintStepTask(){
  const task=view==='chat'&&stepTasks.get(video);
  $('content').setAttribute('aria-busy',String(!!task));
  if(!task)return;
  for(const control of $('main').querySelectorAll('button,input,select,textarea')){
    if(control!==latestButton&&!control.matches('#composer-entry textarea'))control.disabled=true;
  }
  showProductionProgress(task.progress);
}
function watchProduction(id,onIdle){
  let cancelled=false,timer;
  const poll=async()=>{
    if(cancelled||video!==id)return;
    try{
      const {progress}=await api('production-progress?'+chatQuery(id));
      if(cancelled||video!==id)return;
      if(progress)showProductionProgress(progress);
      else if(onIdle&&await onIdle())return;
    }catch{
      // Keep the last observed phase while the workbench connection reconnects.
    }
    if(!cancelled)timer=setTimeout(poll,550);
  };
  poll();
  return ()=>{cancelled=true;clearTimeout(timer);};
}
function stopObservingChat(){
  stopChatWatch?.();
  stopChatWatch=undefined;
  chatProgress='';
}
function observeChat(progress){
  stopObservingChat();
  const target=video;
  if(!target||view!=='chat')return;
  chatProgress=target;
  const requestId=progress.request_id||outgoing.get(target)?.id||state?.messages?.findLast(line=>line.role==='user'&&!line.note)?.id;
  showProductionProgress(progress);
  stopChatWatch=watchProduction(target,async()=>{
    if(outgoing.has(target))return false;
    const fresh=await readProduction(target);
    if(video!==target||view!=='chat')return true;
    if(fresh.progress){showProductionProgress(fresh.progress);return false;}
    chatProgress='';
    state=fresh.state;updateCurrentProject(fresh);
    updateVideoList();
    finishChatProgress(state.messages?.findLast(line=>line.role==='assistant'&&line.reply_to===requestId));
    drawChatReply(true);
    if(state.preview)trackJob(state.preview);
    return true;
  });
}

function navigation(){
  const library=$('video-library-link');
  const editorLink=document.querySelector('.sidebar-shortcuts .editor-link');
  editorLink.href=studioPath('/editor?'+new URLSearchParams({folder}));
  library.href=studioPath('/?'+new URLSearchParams({view:'videos',folder}));
  if(view==='videos')library.setAttribute('aria-current','page');
  else library.removeAttribute('aria-current');
  $('new-chat').hidden=!space.can_edit;
  for(const tab of ['templates','media']){
    const nav=$(tab+'-link');
    nav.title=tab==='templates'?'工作区模板库':(currentFolder()?.name||'当前项目')+' · 资产库';
    if(view===tab)nav.setAttribute('aria-current','page');
    else nav.removeAttribute('aria-current');
  }
  const root=$('tree');
  const nameEdits=new Map([...root.querySelectorAll('.conversation-name-edit')]
    .map(form=>[form.parentElement.dataset.conversationId,form]));
  const focused=document.activeElement?.closest('.conversation-name-edit')?document.activeElement:null;
  root.replaceChildren();
  for(const item of folders){
    const section=el('section',undefined,'folder'), active=item.id===folder;
    const expanded=active&&foldedFolder!==folder;
    const title=btn(item.name,()=>{
      if(!active){
        foldedFolder='';
        if(view==='templates'||view==='media')return openFolder(item.id,view);
        return item.videos.length?openVideo(item.videos[0].id):openFolder(item.id);
      }
      foldedFolder=expanded?folder:'';
      navigation();
      root.querySelector(`[data-folder-id="${CSS.escape(item.id)}"]`)?.focus({preventScroll:true});
    },'folder-heading');
    title.dataset.folderId=item.id;
    title.replaceChildren(icon(expanded?'folder-open':'folder'),el('span',item.name),icon(expanded?'chevron-down':'chevron-right'));
    title.title=item.name;
    if(active)title.setAttribute('aria-current','true');
    title.setAttribute('aria-expanded',String(expanded));section.append(title);
    if(expanded){
      if(item.deleted?.length||view==='deleted'){
        const deleted=btn('最近删除',()=>openFolder(item.id,'deleted'),'child deleted-link'+(view==='deleted'?' active':''));
        deleted.prepend(icon('trash-2'));
        section.append(deleted);
      }
      for(const itemVideo of item.videos){
        const row=el('div',undefined,'child conversation-row');
        row.dataset.conversationId=itemVideo.id;
        if(space.can_edit&&nameEdits.has(itemVideo.id)){
          row.append(nameEdits.get(itemVideo.id));section.append(row);continue;
        }
        const current=view==='chat'&&video===itemVideo.id;
        const open=btn(itemVideo.name,()=>openVideo(itemVideo.id),'conversation-link'+(current?' active':''));
        open.prepend(icon('message-square-text'));
        open.title=itemVideo.name;
        const notice=stepNotices.get(itemVideo.id);
        if(stepTasks.has(itemVideo.id)||outgoing.has(itemVideo.id)||notice){
          row.dataset.task=notice?(notice.error?'failed':'done'):'running';
          open.title+=' · '+(notice?(notice.error?'处理失败':'处理完成'):'处理中');
        }
        if(current)open.setAttribute('aria-current','page');
        const rename=btn('✎',()=>editConversationName(row,itemVideo,item.id),'conversation-rename');
        rename.replaceChildren(icon('pen-line'));
        rename.title='重命名对话';
        rename.setAttribute('aria-label','重命名对话 '+itemVideo.name);
        const remove=btn('删除',()=>deleteConversation(itemVideo),'conversation-delete');
        remove.replaceChildren(icon('trash-2'));remove.title='删除对话';
        remove.disabled=stepTasks.has(itemVideo.id)||outgoing.has(itemVideo.id);
        remove.setAttribute('aria-label','删除对话 '+itemVideo.name);
        if(itemVideo.change?.actor)open.title+=' · 最后修改 '+itemVideo.change.actor;
        row.append(open);if(space.can_edit)row.append(rename,remove);section.append(row);
      }
    }
    root.append(section);
  }
  if(focused?.isConnected)focused.focus({preventScroll:true});
}
function openNewChat(refs=[],template=null){
  if(busy)return;
  dictation.cancel();
  if(editorSession){
    const params=new URLSearchParams({folder});
    if(template)params.set('template',template.id);
    window.parent.location.assign(studioPath('/?'+params));
    return;
  }
  navRevision++;
  clearTimeout(pollTimeout);stopObservingChat();
  video='';state=project=null;jobStatus=null;view='chat';dockOpen=false;
  const draft=composerDraft();
  if(refs.length)attachItems(draft,refs.map(id=>({id})));
  if(template){draft.template=template.id;draft.ratio=template.ratio||draft.ratio;}
  showProductionProgress(null);setLocation();draw();
  if(template)$('composer-host').querySelector('textarea')?.focus({preventScroll:true});
}
async function openFolder(id,destination='chat'){
  if(busy)return;
  dictation.cancel();
  const ticket=++navRevision;
  stopObservingChat();
  showProductionProgress(null);
  switchProject(id);video='';state=project=null;view=destination;jobStatus=null;dockOpen=false;
  setLocation();clearTimeout(pollTimeout);
  navigation();
  controls({templates:'模板库',media:'资产库',deleted:'最近删除'}[destination]||'新建对话');
  drawWorkflowProgress(false);
  welcomeLayout(false);
  const status=el('div','正在加载项目…','library-status');
  status.setAttribute('role','status');
  $('content').replaceChildren(status);$('composer-host').hidden=true;
  $('composer-entry').replaceChildren();drawDock();
  try{await getLibrary();}
  catch(error){
    if(ticket===navRevision)status.replaceChildren(el('span',error.message),btn('重新加载',()=>openFolder(id,destination)));
    return;
  }
  if(ticket===navRevision)draw();
}
function editConversationName(row,item,listing){
  const form=el('form',undefined,'conversation-name-edit');
  const nameInput=input(item.name);
  nameInput.setAttribute('aria-label','对话名称');
  nameInput.maxLength=100;
  nameInput.required=true;
  const finish=()=>{
    const restoreFocus=form.isConnected&&(form.contains(document.activeElement)||document.activeElement===document.body);
    form.remove();navigation();
    if(restoreFocus)$('tree').querySelector(`[data-conversation-id="${CSS.escape(item.id)}"] .conversation-rename`)
      ?.focus({preventScroll:true});
  };
  const cancel=btn('×',finish,'conversation-rename');
  cancel.setAttribute('aria-label','取消重命名');
  const save=el('button','✓','conversation-rename');
  save.type='submit';save.setAttribute('aria-label','保存名称');save.title='保存名称（Enter）';
  nameInput.addEventListener('input',()=>nameInput.setCustomValidity(''));
  form.addEventListener('keydown',event=>{
    if(event.key==='Escape'&&!nameInput.disabled&&!event.isComposing){
      event.preventDefault();
      finish();
    }
  });
  form.addEventListener('submit',async event=>{
    event.preventDefault();
    const name=nameInput.value.trim();
    if(!name){
      nameInput.setCustomValidity('请输入对话名称');
      nameInput.reportValidity();
      return;
    }
    if(name===item.name){finish();return;}
    nameInput.disabled=save.disabled=cancel.disabled=true;
    try{
      await renameConversation(item,listing,name);
      finish();
    }catch(error){
      report(error.message);
      nameInput.disabled=save.disabled=cancel.disabled=false;
      nameInput.focus({preventScroll:true});
    }
  });
  form.append(nameInput,save,cancel);
  row.replaceChildren(form);
  nameInput.focus({preventScroll:true});
  nameInput.select();
}
async function renameConversation(item,listing,name){
  const updated=await api('conversation-rename',{folder:listing,id:item.id,name});
  const row=folders.find(group=>group.id===listing)?.videos.find(row=>row.id===item.id);
  if(row&&!(row.change?.number>updated.change?.number))Object.assign(row,updated);
  if(video===item.id&&folder===listing&&!(lastChange?.number>updated.change?.number)){
    project={...project,name:updated.name};
    lastChange=updated.change;
    controls(updated.name);
  }
  if(view==='videos')await openVideoLibrary();
}
async function deleteConversation(item){
  if(busy)return;
  if(!await buttonDialog('删除对话「'+item.name+'」？',[],{description:'可以在「最近删除」恢复对话和时间线。',
    confirm:'删除对话',destructive:true}))return;
  await moveConversation(item,true);
}
async function moveConversation(item,deleting){
  if(busy)return;
  const listing=currentFolder();
  busy=true;
  try{
    await api(deleting?'conversation-delete':'conversation-restore',{folder:listing.id,id:item.id});
    const from=deleting?'videos':'deleted', to=deleting?'deleted':'videos';
    listing[from]=(listing[from]||[]).filter(row=>row.id!==item.id);
    listing[to]=[item,...(listing[to]||[]).filter(row=>row.id!==item.id)];
    if(deleting)chatDrafts.delete(item.id);
  }finally{busy=false;}
  if(deleting&&video===item.id)openNewChat();
  else if(view==='videos')await openVideoLibrary();
  else draw();
  report(deleting?'对话已移到最近删除':'对话已恢复');
}
function receiveSelection(id){
  if(!editorSession)return false;
  const handoff=sessionStorage.getItem(chatScopeKey(id));
  if(!handoff)return false;
  sessionStorage.removeItem(chatScopeKey(id));
  try {
    const {scope,prompt}=JSON.parse(handoff);
    const draft=composerDraft();
    if(scope)draft.scope=scope;else delete draft.scope;
    if(prompt)draft.text=prompt;
    return true;
  }catch{report('没有读取到时间线选区，请重新选择');return false;}
}
function editorMessage(type, details={}){
  if(editorSession)window.parent.postMessage({type,video,...details},location.origin);
}
function saveEditor(crop){
  if(!editorSession)return Promise.resolve();
  return new Promise((resolve,reject)=>{
    const channel=new MessageChannel();
    const timeout=setTimeout(()=>{channel.port1.close();reject(Error('编辑器未返回保存状态'));},10000);
    channel.port1.onmessage=({data})=>{
      clearTimeout(timeout);channel.port1.close();
      if(data.ok)resolve(data);else reject(Error(data.error||'编辑器保存失败'));
    };
    window.parent.postMessage({type:'studio-chat-save',video,crop},location.origin,[channel.port2]);
  });
}
window.addEventListener('message',event=>{
  if(!editorSession||event.origin!==location.origin||event.source!==window.parent||
      event.data?.type!=='studio-chat-scope'||event.data.video!==video)return;
  if(receiveSelection(video)){draw();scrollThread();}
});
async function openVideo(id){
  if(busy)return;
  dictation.cancel();
  const ticket=++navRevision;
  stopObservingChat();
  clearTimeout(pollTimeout);
  const data=await readProduction(id);
  if(ticket!==navRevision)return;
  switchProject(data.folder);video=id;state=data.state;project=data.project;view='chat';
  editor=data.editor;lastChange=data.change;
  dockOpen=false;previewTime=0;jobStatus=null;
  setLocation();navigation();
  welcomeLayout(false);
  $('content').replaceChildren();$('composer-host').hidden=true;
  $('composer-entry').replaceChildren();drawDock();
  await getLibrary();
  if(ticket!==navRevision)return;
  const handoff=receiveSelection(id);
  showProductionProgress(null);
  if(data.progress?.channel==='chat'||outgoing.has(id))observeChat(data.progress||initialChatProgress());
  draw();scrollThread();loadOlderVideos();
  if(handoff)$('composer-host').querySelector('textarea')?.focus({preventScroll:true});
  editorMessage('studio-chat-ready');
  if(stepTasks.has(id))paintStepTask();
  else if(data.progress&&data.progress.channel!=='chat')runProduction(null,null,data.progress);
  else if(stepNotices.has(id)){
    const notice=stepNotices.get(id);stepNotices.delete(id);navigation();
    showProductionProgress({status:'done',detail:'处理完成'},notice.error);
    if(state?.preview)trackJob(state.preview);
  }
  else if(state?.preview)trackJob(state.preview);
}
function controls(heading){
  const root=$('header-actions');root.replaceChildren();
  const crumb=$('crumb');
  crumb.replaceChildren(el('span',currentFolder()?.name||'项目'),icon('chevron-right'),el('strong',heading));
  crumb.title=crumb.innerText;
  if(editorSession){
    $('crumb').textContent='剪辑对话';
    if(video&&state?.messages)root.append(btn('记忆',showMemory,'chip'),btn('历史版本',()=>openHistory(),'chip'));
    return;
  }
  if(video&&state?.messages&&view==='chat')root.append(btn('记忆',showMemory,'chip'));
  if(video&&view==='chat'){
    if(lastChange?.actor)root.append(el('small','最后修改 '+lastChange.actor+' · '+formatDate(lastChange.saved),'workspace-author'));
    if(space.id&&editor?.name)root.append(el('small',editor.name+' 正在编辑','workspace-author'));
    root.append(btn('历史版本',()=>openHistory(),'chip'));
    if(!space.id&&teams.some(team=>team.role!=='reviewer')&&(!state||state.stage==='edit')){
      root.append(btn('复制到团队项目',()=>shareProject(api,buttonDialog,video,teams),'chip'));
    }
  }else if(currentFolder()?.videos.length){
    root.append(btn('历史版本',openFolderHistory,'chip'));
  }
  const hasTimelineContent=project?.audio?.length||project?.captions?.length||
    project?.scenes?.some(shot=>shot.asset||shot.layers?.length);
  if(video&&(!state||state.stage==='edit'||hasTimelineContent)){
    if(jobStatus?.status==='done')root.append(btn('AI 修改',()=>{dockOpen=!dockOpen;drawDock();}));
    root.append(link('打开时间线',editorURL(previewTime)));
  }
  const glyphs={'历史版本':'history','记忆':'book-open','AI 修改':'sparkles','打开时间线':'clapperboard'};
  for(const button of root.querySelectorAll('button,a')){
    const glyph=glyphs[button.textContent];
    if(glyph)button.prepend(icon(glyph));
  }
}
function formatDate(value){return value?new Date(value).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'}):'';}
async function openFolderHistory(){
  const videos=currentFolder().videos;
  if(videos.length===1)return openHistory({},'',videos[0].id);
  const selected=await buttonDialog('查看哪个视频的历史版本？',[
    ['视频或对话',select(videos.map(item=>[item.id,item.name]))]
  ],{confirm:'查看历史版本'});
  if(selected)return openHistory({},'',selected[0]);
}
function openHistory(line={},query='',source=video){
  const inherited=!!line.history_video&&line.history_video!==source;
  return showVideoHistory(api,{id:line.history_video||source,before:line.before_version,after:line.after_version,
    message:line.id,inherited,query,chatChannel,canEdit:space.can_edit,confirm:buttonDialog,onOpen:async id=>{
      if(editorSession&&id!==video){window.parent.location.assign(studioPath('/editor?project='+id));return;}
      await bootstrap();await openVideo(id);editorMessage('studio-chat-applied',{time:previewTime});
    }});
}
async function addTeamNote(value,scope){
  const text=value.trim(), target=video;
  if(!target||!text)throw Error('请填写要留给团队的意见');
  dictation.cancel();
  const draft=composerDraft();
  await api('chat-note',{id:target,chat_channel:chatChannel,request_id:newId(),text,at:previewTime,
    ...(scope?{start:scope.start,end:scope.end}:{})});
  if(video!==target)return;
  draft.text='';
  const current=await readProduction(target);
  if(video===target){state=current.state;project=current.project;lastChange=current.change;draw();scrollThread();}
}
async function liveTeamConversation(){
  if(!space.id||!video||view!=='chat'||busy||chatBusy()||document.hidden)return;
  if(document.activeElement?.closest('#composer-host, dialog, .course-review, .inline-artifact-editor'))return;
  const target=video, current=await readProduction(target).catch(()=>null);
  if(!current||target!==video||view!=='chat'||busy||chatBusy())return;
  if(current.state?.messages?.length!==state?.messages?.length||current.change?.number!==lastChange?.number){
    state=current.state;project=current.project;lastChange=current.change;editor=current.editor;updateVideoList();drawChatReply();
  }
}

async function openVideoLibrary(){
  if(busy)return;
  const ticket=++navRevision;
  stopObservingChat();clearTimeout(pollTimeout);
  video='';state=project=null;jobStatus=null;dockOpen=false;view='videos';
  videoLibrary=null;showProductionProgress(null);setLocation();draw();
  try{
    const data=await api('video-library');
    if(ticket===navRevision)videoLibrary=data;
  }catch(error){
    if(ticket===navRevision)videoLibrary={error:error.message};
  }
  if(ticket===navRevision)draw();
}

function videoLength(seconds){
  const whole=Math.round(seconds);
  return Math.floor(whole/60)+':'+String(whole%60).padStart(2,'0');
}

function drawVideoLibrary(root){
  root.append(el('h1','视频库','video-library-title'));
  if(!videoLibrary){root.append(block('正在读取视频'));return;}
  if(videoLibrary.error){root.append(block('读取视频失败',el('p',videoLibrary.error),btn('重试',openVideoLibrary)));return;}
  const destination=folder;
  if(!episodeDrafts.has(destination))episodeDrafts.set(destination,{name:'',sections:[],saving:false,uploading:false,error:''});
  const draft=episodeDrafts.get(destination), {videos,max_sections:limit}=videoLibrary;
  const name=input(draft.name), search=input('','search'), selected=el('ol',undefined,'episode-sections');
  const status=select([['all','全部视频'],['draft','未渲染'],['done','已渲染']]);
  const list=el('div',undefined,'episode-library-list');
  name.maxLength=100;name.placeholder='例如 管理六字真经 · 整集';
  search.placeholder='搜索视频或项目';search.setAttribute('aria-label','搜索视频或项目');
  status.setAttribute('aria-label','渲染状态');
  const sources=block('工作台视频',group(search,status),list);
  const count=el('small',undefined,'episode-count'), notice=el('p',undefined,'episode-notice');
  notice.setAttribute('role','status');
  const uploadInput=el('input');uploadInput.type='file';uploadInput.accept='.mp4,.webm';uploadInput.multiple=true;uploadInput.hidden=true;
  const upload=btn('导入视频文件',()=>uploadInput.click());
  const drop=el('div',undefined,'episode-drop');drop.append(upload,el('small','可拖入工作台视频、MP4 或 WebM'));
  const save=btn('保存整集草稿',()=>createEpisode(false));
  const render=primary('拼接并渲染',()=>createEpisode(true));
  const form=block('拼接整集',field('整集名称',name),count,selected,drop,notice,group(save,render),uploadInput);
  const board=el('div',undefined,'episode-board');board.append(sources,form);root.append(board);
  const dragVideo='application/x-studio-video';

  function add(section){
    if(draft.saving||draft.sections.length>=limit||draft.sections.some(row=>row.id===section.id))return;
    draft.sections.push(section);draft.error='';
    if(form.isConnected)refresh();
  }
  function addProject(item){if(!draft.uploading)add({kind:'project',id:item.id,name:item.name,seconds:item.seconds});}
  function showSources(){
    const query=search.value.trim().toLowerCase(), chosen=new Set(draft.sections.map(row=>row.id));
    const labels={draft:'未渲染',done:'已渲染',failed:'渲染失败',queued:'等待渲染',running:'渲染中'};
    const matches=videos.filter(item=>(item.name+' '+item.folder_name).toLowerCase().includes(query)&&
      (status.value==='all'||item.status===status.value||status.value==='draft'&&item.status==='failed'));
    list.replaceChildren(...matches.map(item=>{
      const row=el('article',undefined,'episode-source');
      const text=el('div',undefined,'episode-source-info');
      const details=[item.folder_name,videoLength(item.seconds),item.ratio,item.kind==='episode'?'整集':'',labels[item.status]];
      text.append(el('strong',item.name),el('small',details.filter(Boolean).join(' · ')));
      if(item.cover){
        const img=el('img');img.src=studioPath(item.cover);img.alt='';img.loading='lazy';row.append(img);
      }
      const already=chosen.has(item.id);
      const use=btn(already?'已添加':'添加为小节',()=>addProject(item));
      use.disabled=already||draft.saving||draft.uploading||draft.sections.length>=limit;
      row.draggable=!use.disabled;
      row.ondragstart=event=>{
        event.dataTransfer.effectAllowed='copy';event.dataTransfer.setData(dragVideo,item.id);
      };
      row.append(text,group(link('编辑时间线','/editor?'+new URLSearchParams({project:item.id})),use));
      return row;
    }));
    if(!matches.length)list.append(el('p',query||status.value!=='all'?'暂无匹配视频':'生成时间线后，视频会自动出现在这里。','muted'));
  }
  function updateActions(){
    const enabled=draft.sections.length>=2&&draft.sections.every(row=>row.name.trim())&&draft.name.trim()&&
      !draft.saving&&!draft.uploading;
    save.disabled=render.disabled=!enabled;
    name.disabled=draft.saving;upload.disabled=draft.saving||draft.uploading||draft.sections.length>=limit;
    notice.hidden=!draft.saving&&!draft.uploading&&!draft.error;
    notice.textContent=draft.saving?'正在拼接整集…':draft.uploading?'正在导入视频…':draft.error;
  }
  function refresh(){
    count.textContent=draft.sections.length?`已选 ${draft.sections.length} 个小节 · ${videoLength(draft.sections.reduce((sum,row)=>sum+row.seconds,0))}`:
      `添加 2–${limit} 个小节，按列表顺序拼接。`;
    selected.replaceChildren(...draft.sections.map((section,i)=>{
      const row=el('li'), label=input(section.name), number=el('span',String(i+1),'episode-position');
      label.maxLength=100;label.disabled=draft.saving;label.setAttribute('aria-label',`第 ${i+1} 小节名称`);
      label.oninput=()=>{section.name=label.value;updateActions();};
      const move=step=>{
        const other=i+step;
        [draft.sections[i],draft.sections[other]]=[draft.sections[other],draft.sections[i]];refresh();
      };
      const up=btn('上移',()=>move(-1)), down=btn('下移',()=>move(1));
      const remove=btn('移除',()=>{draft.sections.splice(i,1);refresh();});
      up.disabled=i===0||draft.saving;down.disabled=i===draft.sections.length-1||draft.saving;remove.disabled=draft.saving;
      row.append(number,label,group(up,down,remove));
      return row;
    }));
    updateActions();showSources();
  }
  async function importFiles(files){
    if(draft.uploading||draft.saving)return;
    const clips=[...files].filter(file=>/\.(mp4|webm)$/i.test(file.name));
    if(!clips.length){draft.error='请选择 MP4 或 WebM 视频。';updateActions();return;}
    if(clips.length>limit-draft.sections.length){draft.error=`整集最多可选 ${limit} 个小节。`;updateActions();return;}
    draft.uploading=true;draft.error='';refresh();
    try{
      const {items,errors}=await uploadFiles(clips,destination);
      if(errors.length)report(errors.join(' · '));
      for(const item of items) add({kind:'file',id:item.id,name:item.title.replace(/\.[^.]+$/,''),seconds:item.seconds});
    }catch(error){draft.error=error.message;}
    finally{
      draft.uploading=false;
      if(form.isConnected)refresh();
      else if(view==='videos'&&folder===destination)draw();
    }
  }
  async function createEpisode(shouldRender){
    if(draft.saving||draft.uploading)return;
    const title=draft.name.trim();
    draft.saving=true;draft.error='';refresh();
    try{
      const result=await api('episode',{folder:destination,name:title,sections:draft.sections});
      const target=folders.find(item=>item.id===destination);
      if(target)target.videos.unshift({id:result.id,name:title,stage:'edit'});
      draft.name='';draft.sections=[];
      let renderError='';
      if(shouldRender){
        try{await api('production-render',{id:result.id,folder:destination});}
        catch(error){renderError=error.message;}
      }
      if(view==='videos'&&folder===destination)await openVideo(result.id);
      else navigation();
      if(renderError)report('整集草稿已保存。'+renderError);
    }catch(error){draft.error=error.message;}
    finally{draft.saving=false;if(form.isConnected)refresh();}
  }
  name.oninput=()=>{draft.name=name.value;updateActions();};
  search.oninput=showSources;status.onchange=showSources;
  uploadInput.onchange=()=>{const files=[...uploadInput.files];uploadInput.value='';if(files.length)importFiles(files);};
  drop.ondragover=event=>{
    if(!event.dataTransfer.types.some(type=>type==='Files'||type===dragVideo))return;
    event.preventDefault();drop.classList.toggle('active',!upload.disabled);
    event.dataTransfer.dropEffect=upload.disabled?'none':'copy';
  };
  drop.ondragleave=event=>{if(!drop.contains(event.relatedTarget))drop.classList.remove('active');};
  drop.ondrop=event=>{
    event.preventDefault();drop.classList.remove('active');
    if(upload.disabled)return;
    const item=videos.find(row=>row.id===event.dataTransfer.getData(dragVideo));
    if(item)addProject(item);
    else if(event.dataTransfer.files.length)importFiles(event.dataTransfer.files);
  };
  refresh();
}

async function showMemory(){
  const target=video, current=await readProduction(target);
  if(target!==video||view!=='chat')return;
  const remembered=current.state?.memory_view||{session:[],project:[],team:[],compacted:0,summary:[]};
  const dialog=el('dialog',undefined,'memory-dialog');
  const title=el('h2',editorSession?'剪辑记忆':'对话记忆');title.id='memory-heading';
  dialog.setAttribute('aria-labelledby',title.id);
  dialog.append(title);
  if(remembered.compacted){
    const summary=el('details');
    summary.append(el('summary',`已压缩 ${remembered.compacted} 条早期消息`),
      ...remembered.summary.map(text=>el('p',text)));
    dialog.append(summary);
  }
  if(remembered.design_markdown){
    const design=el('details',undefined,'project-design-memory');
    design.append(el('summary','已确认的制作方案 · MEMORY.md'),el('pre',remembered.design_markdown,'library-markdown'));
    dialog.append(design);
  }
  const levels=[['session','本对话长期记忆'],['project',editorSession?'本项目剪辑记忆':'本项目制作记忆']];
  if(space.id)levels.push(['team','团队记忆']);
  const forget={session:'忘掉记忆：',project:'忘掉本项目记忆：',team:'忘掉团队记忆：'};
  const remember={session:'记住：',project:'记住本项目：',team:'记住团队：'};
  for(const [key,label] of levels){
    const list=el('section',undefined,'memory-list');
    list.append(el('strong',label));
    if(!remembered[key].length)list.append(el('small','暂无已保存偏好'));
    for(const item of remembered[key]){
      const row=el('div',undefined,'between');
      const note=el('div');
      note.append(el('p',item.text));
      if(key==='team'&&item.author)note.append(el('small',item.author));
      row.append(note);
      if(space.can_edit)row.append(btn('忘掉',()=>{
        dialog.close();return sendChat(forget[key]+item.id);
      },'chip'));
      list.append(row);
    }
    dialog.append(list);
  }
  const close=btn('关闭',()=>dialog.close());
  if(space.can_edit){
    const note=textarea('',2), scope=select(levels);
    note.maxLength=600;
    const save=btn('记住',()=>{
      const text=note.value.trim();
      if(!text){note.focus();return;}
      dialog.close();return sendChat(remember[scope.value]+text);
    });
    dialog.append(field('新记忆',note),field('使用范围',scope),group(save,close));
  }else dialog.append(group(close));
  document.body.append(dialog);
  dialog.addEventListener('close',()=>dialog.remove(),{once:true});
  dialog.showModal();
}
function chatWelcome(){
  const welcome=el('section',undefined,'chat-welcome');
  welcome.dataset.navigation=String(navRevision);
  const intro=el('div',undefined,'welcome-intro');
  if(editorSession){
    welcome.classList.add('copilot-welcome');
    const mark=el('span','✦','copilot-mark');
    mark.setAttribute('aria-hidden','true');
    const copy=el('div');
    copy.append(el('h1','剪辑副驾驶'));
    if(space.can_edit)copy.append(el('p','点选图层、字幕或框选画面，再告诉我怎么改。也可以说「把当前镜头的标题改成……」。'));
    intro.append(mark,copy);welcome.append(intro);
    return welcome;
  }
  intro.dataset.moment='letters-assemble';
  intro.dataset.momentOpts=JSON.stringify({heading:'.agent-name',spread:0.4,to:0.76});
  const title=el('h1','你好，我是','welcome-title');
  title.append(el('span','淘课 Agent','agent-name'));
  const guide=el(space.can_edit?'label':'p',space.can_edit?
    '输入一个主题，或上传课件，开始制作你的微课。':'从项目中选择一段对话，查看微课和团队留言。','welcome-guide');
  if(space.can_edit)guide.htmlFor='chat-input';
  intro.append($('welcome-art').content.cloneNode(true),title,guide);
  welcome.append(intro);
  if(space.can_edit){
    const startMessage=prefix=>()=>{
      const field=$('composer-entry').querySelector('textarea');
      if(!field)return;
      if(!field.value.trim()){
        field.value=prefix;
        field.dispatchEvent(new Event('input'));
      }
      field.focus({preventScroll:true});
      field.setSelectionRange(field.value.length,field.value.length);
    };
    const actions=el('div',undefined,'welcome-actions');
    for(const [title,detail,glyph,run] of [
      ['从主题做视频','描述主题和受众','clapperboard',startMessage('我想做一条视频，主题是')],
      ['上传课件或素材',uploadLimit?'单文件上限 '+formatUploadSize(uploadLimit):'导入 PPT、文档等','presentation',chooseComposerFiles],
      ['先写口播稿','起草或润色讲稿','file-pen-line',startMessage('请帮我写一份口播稿，主题是')],
      ['从模板开始','预览并套用风格','layers-3',()=>openFolder(folder,'templates')],
    ]){
      const action=btn(undefined,run,'welcome-action');
      const art=el('span',undefined,'welcome-glyph');art.append(icon(glyph));
      const arrow=icon('arrow-up-right');arrow.classList.add('welcome-arrow');
      action.append(art,el('strong',title),el('small',detail),arrow);
      actions.append(action);
    }
    welcome.append(actions);
  }
  return welcome;
}

function latestClarification(){
  const last=state?.messages?.findLast(line=>!line.note);
  if(last?.error&&last.reply_to){
    const action=state.messages.find(line=>line.id===last.reply_to);
    const card=state.messages.find(line=>line.id===action?.source&&clarificationKinds.has(line.artifact?.kind));
    if(card&&!cardDecision(card,clarificationActions(card.artifact)))return card;
  }
  return last?.role==='assistant'&&clarificationKinds.has(last.artifact?.kind)?last:null;
}

function drawClarification(line,stage){
  const host=$('clarification-host');
  const entry=$('composer-entry');
  const dock=$('composer-host');
  if(!line&&!stage){
    if(voiceSample)stopVoiceSample();
    if(entry.parentElement!==dock)dock.append(entry);
    entry.hidden=false;
    host.hidden=true;
    host.replaceChildren();
    delete host.dataset.card;
    delete host.dataset.notice;
    delete host.dataset.voiceChoice;
    return null;
  }
  const key=[navRevision,line?.id||stage,state.version,
    stage==='template'?templates.map(item=>item.id+item.revision).join(','):''].join(':');
  if(host.dataset.card!==key){
    if(entry.parentElement!==dock)dock.append(entry);
    if(voiceSample)stopVoiceSample();
    const card=line?clarificationCard(line):
      {template:courseTemplateCard,materials:courseMaterialsCard,audio:courseVoiceCard}[stage](true);
    host.replaceChildren();
    if(card)host.append(card);
    host.querySelector('.clarification-composer')?.append(entry);
    host.dataset.card=key;
  }
  host.hidden=!host.firstElementChild;
  host.dataset.notice=[video,line?.id||stage+':'+state.version].join(':');
  const voiceChoice=stage==='audio'||line?.artifact?.kind==='voice-choice'
    ? [navRevision,video,line?.id||stage].join(':') : '';
  if(host.dataset.voiceChoice!==voiceChoice){
    host.dataset.voiceChoice=voiceChoice;
    if(voiceChoice&&!host.hidden)requestAnimationFrame(()=>{
      if(!host.hidden&&host.dataset.voiceChoice===voiceChoice)scrollThread();
    });
  }
  entry.hidden=!host.hidden&&entry.parentElement===dock;
  host.inert=busy||chatBusy();
  host.setAttribute('aria-busy',String(host.inert));
  return host.hidden?null:line;
}

function productionChoices(){
  const byMessage=new Map();
  const messages=new Set(state?.messages?.map(line=>line.id));
  for(const event of state?.events||[]){
    if(!event.selections?.length)continue;
    const anchor=messages.has(event.after_message)?event.after_message:'';
    const cards=byMessage.get(anchor)||[];
    cards.push(...event.selections.map(selection=>{
      const card=selectionHistory(selection);
      card.dataset.workflowStep=event.stage;
      return card;
    }));
    byMessage.set(anchor,cards);
  }
  return byMessage;
}

function draw(){
  navigation();
  $('content').removeAttribute('aria-busy');
  const root=$('content'), entry=$('composer-entry'), inChat=view==='chat';
  if(!inChat)latestButton.hidden=true;
  const pending=outgoing.get(video);
  const welcome=inChat&&(!video||state?.messages?.length===0&&!pending&&
    (editorSession||!state.guided_course&&state.stage!=='edit'&&!Object.keys(state.drafts||{}).length));
  const newGreeting=welcome&&root.firstElementChild?.dataset.navigation!==String(navRevision);
  if(!editorSession)welcomeLayout(Boolean(welcome),newGreeting);
  root.classList.toggle('chat-empty',welcome);
  root.classList.toggle('library-page',['media','templates','videos','deleted'].includes(view));
  root.classList.toggle('templates-page',view==='templates');
  if(!welcome)root.replaceChildren();
  if(!inChat||welcome)drawWorkflowProgress(false);
  $('composer-host').hidden=!inChat;
  const prompt=inChat&&space.can_edit&&!pending&&!state?.visual_review?latestClarification():null;
  let dockedStage;
  if(inChat&&space.can_edit&&!pending&&!prompt&&state&&!state.visual_review){
    if(intake.includes(state.stage)&&state.stage!=='brief')dockedStage=state.stage;
    if(state.stage==='audio'&&hasCourseVoices()&&courseVoiceDraft().open)dockedStage='audio';
  }
  const clarification=drawClarification(prompt,dockedStage);
  if(!inChat||entry.hidden||!space.can_edit)dictation.cancel();
  if(!inChat)entry.replaceChildren();
  if(view==='videos'){
    controls('视频库');drawVideoLibrary(root);drawDock();return;
  }
  if(view==='templates'){
    controls('模板库');drawStyleGallery(root);
    const projectTemplates=el('section',undefined,'project-templates');
    drawLibrary(projectTemplates,true);root.append(projectTemplates);
    const defaults=el('section',undefined,'default-layouts');
    drawLibrary(defaults,true,true);root.append(defaults);
    templateSwitcher(root,libraryFilters.get('template-tab'),key=>libraryFilters.set('template-tab',key));
    drawDock();return;
  }
  if(view==='deleted'){
    controls('最近删除');
    const rows=currentFolder()?.deleted||[];
    root.append(block('最近删除',...(rows.length?rows.map(item=>{
      const restore=btn('恢复',()=>moveConversation(item,false));
      restore.setAttribute('aria-label','恢复对话 '+item.name);
      const row=el('div',undefined,'between deleted-conversation');
      row.append(el('span',item.name),restore);return row;
    }):[el('p','暂无已删除的对话')])));
    drawDock();return;
  }
  if(view==='media'){
    controls('资产库');drawLibrary(root);drawDock();return;
  }
  controls(project?.name||'新建对话');
  entry.replaceChildren(compose());
  if(welcome){
    if(newGreeting){
      const greeting=chatWelcome();
      root.replaceChildren(greeting);
      if(!editorSession)showGreeting(greeting);
    }
  }else if(state?.messages){
    const selections=productionChoices();
    for(const line of state.messages){
      if(line.id!==clarification?.id)root.append(chatMessage(line));
      root.append(...(selections.get(line.id)||[]));
    }
    root.append(...(selections.get('')||[]));
    if(pending&&!state.messages.some(line=>line.id===pending.id))root.append(chatMessage(pending));
    const last=state.messages.at(-1);
    if(last?.role==='user'&&!last.note&&!chatBusy()&&space.can_edit)root.append(group(btn('继续处理这条消息',()=>sendChat(last.text,last))));
    if(!editorSession&&state.stage==='edit'&&!state.messages.some(line=>line.artifact?.kind==='video')){
      const preview=previewCard();preview.dataset.workflowStep='edit';root.append(preview);
    }
    if(!editorSession)appendWorkflowHistory(root);
    if(state.guided_course)root.append(courseReview(dockedStage));
    else if(state.stage!=='edit'&&Object.keys(state.drafts).length)root.append(workflowTools());
  }else if(!state){
    root.append(block(project.name,el('p','可编辑视频项目'),link('打开时间线',editorURL())));
  }else{
    if(state.brief)root.append(el('p',state.brief,'bubble'));
    root.append(...(productionChoices().get('')||[]));
    appendWorkflowHistory(root);
    if(state.stage==='edit'||!dockedStage||dockedStage==='audio'){
      const card=state.stage==='edit'?previewCard():stageCard();
      card.dataset.workflowStep=state.stage;root.append(card);
    }
  }
  if(inChat&&state?.visual_review)root.append(visualReviewCard(state.visual_review));
  if(inChat&&!welcome)drawWorkflowProgress(true);
  drawDock();
  paintStepTask();
  updateLatestButton();
}
function visualReviewCard(item){
  const act=(label,action,strong=false)=>btn(label,()=>sendChat(label,{action,source:item.id}),strong?'primary':'');
  const card=block(item.type==='direction'?'核对画面要求':'选择角色形象');
  card.classList.add('visual-review');
  card.setAttribute('aria-live','polite');
  card.append(el('p',item.detail));
  if(item.type==='portrait'){
    const options=el('div',undefined,'portrait-options');
    for(const [key,label,action] of [['old','保留原形象','portrait-keep'],['new','使用新形象','portrait-use']]){
      if(!item[key])continue;
      const image=el('img'), option=el('figure');
      image.src=studioPath('/media/'+encodeURIComponent(item[key]));
      image.alt=item.name+' · '+(key==='old'?'原形象':'复检通过的新形象');
      option.append(image,act(label,action,key==='new'));
      options.append(option);
    }
    card.append(options,group(item.old?act('再生成一版','portrait-again'):act('返回当前步骤','visual-cancel')));
    if(item.old)card.append(el('small','可在对话中补充发型、服饰或配色。未选定前保留原形象。'));
  }else if(item.type==='pick'){
    card.append(group(...item.names.map(name=>act(name,'portrait-pick')),act('取消','visual-cancel')));
  }else{
    const list=el('ul');
    for(const row of item.affected)list.append(el('li','第 '+row.shot+' 镜 · '+row.label));
    if(list.childElementCount)card.append(list);
    if(item.blocked)card.append(el('small','可直接在对话中补充要求，处理完成后再继续。'));
    if(state.stage==='edit')card.append(el('small','应用将重排所列镜头的画面，请先核对镜号。'));
    card.append(group(act(item.blocked?'重新检查':'应用画面要求','visual-apply',true),
      act(item.active?'撤回指定画面要求':'取消本次修改','visual-cancel')));
  }
  for(const button of card.querySelectorAll('button'))button.disabled=!space.can_edit||chatBusy()||busy;
  return card;
}
function stageCard(){
  return {template:courseTemplateCard,materials:courseMaterialsCard,brief:courseBriefCard,
    script:scriptCard,audio:audioCard,timing:timingCard,storyboard:storyCard,roles:roleCard}[state.stage]();
}
function courseReview(docked=false){
  const review=el('article',undefined,'chat-message assistant course-review');
  if(state.stage!=='edit'&&(!docked||docked==='audio'))review.dataset.workflowStep=state.stage;
  review.setAttribute('aria-label','本节微课制作');
  review.append(el('small','Studio · 微课制作','chat-attrib'));
  const guide=state.guided_course;
  const adopted=Object.entries({script:'口播稿',audio:'配音',timing:'字幕'}).
    filter(([stage])=>state.approvals?.[stage]?.source==='provided').map(([,label])=>label);
  const timing=state.drafts?.timing;
  const details=adopted.includes('字幕')&&timing?.cues?.length?
    '（'+videoLength(timing.duration)+' · '+timing.cues.length+' 条）':'';
  const inputs=[guide.template_confirmed&&guide.template_title,adopted.length?'已沿用'+adopted.join('、')+details:''].filter(Boolean);
  if(inputs.length)review.append(el('p',inputs.join(' · '),'course-inputs'));
  for(const issue of guide.issues||[])review.append(el('p',issue,'caption-note'));
  if(state.stage!=='edit'&&(!docked||docked==='audio'))review.append(stageCard());
  if(!space.can_edit){
    for(const input of review.querySelectorAll('input,textarea'))input.readOnly=true;
    for(const button of review.querySelectorAll('button,select')){
      if(!button.matches('.caption-audition,.story-shot-toggle'))button.disabled=true;
    }
  }
  return review;
}
function workflowTools(){
  const tools=el('details',undefined,'workflow-tools');
  tools.dataset.workflowStep=state.stage;
  tools.append(el('summary','制作详情'),stageCard());
  return tools;
}
function returnToWorkflowStep(step){
  const name=labelFor(step);
  return btn('返回此步骤编辑',async()=>{
    const values=await buttonDialog('返回'+name,[['后续审核将重新确认，原批准记录保留',input(name)]]);
    if(values)await advance('return',{step});
  },'chip');
}
function appendWorkflowHistory(root){
  const at=steps.indexOf(state.stage);
  if(at<1)return;
  for(const step of steps.slice(0,at)){
    const existing=[...root.querySelectorAll(`[data-workflow-step="${step}"]`)].at(-1);
    if(existing){
      if(space.can_edit)existing.append(returnToWorkflowStep(step));
      continue;
    }
    const draft=state.drafts?.[step]??state.approvals?.[step]?.value;
    const guide=state.guided_course;
    let result;
    if(step==='template'&&guide?.template_confirmed)result=el('p',guide.template_title||'不套用模板');
    if(step==='brief'&&state.brief&&state.events?.some(event=>event.stage===step))result=el('p',state.brief);
    if(step==='script'&&draft?.text)result=el('p',draft.text,'narration-text');
    if(step==='audio'&&draft?.asset)result=narrationReview(getAsset(draft.asset),draft.script_text);
    if(step==='timing'&&draft?.cues)result=captionReview(state.drafts.audio?.asset,draft.cues);
    if(step==='storyboard'&&draft?.shots)result=storyboardResult(draft.shots);
    if(step==='roles'&&draft){
      result=el('div');showPlannedAssets(result,draft.media,true);
      if(!result.childElementCount)result.append(el('p','素材已确认'));
    }
    if(!result)continue;
    for(const player of result.querySelectorAll('audio'))player.preload='none';
    const card=el('details',undefined,'workflow-record');
    card.dataset.workflowStep=step;
    card.append(el('summary',labelFor(step)),result);
    if(space.can_edit)card.append(returnToWorkflowStep(step));
    root.append(card);
  }
}
function workflowTarget(step){
  const host=$('clarification-host');
  if(step===state.stage&&!host.hidden&&
    (intake.includes(step)||step==='audio'&&host.dataset.voiceChoice))return host;
  return [...$('content').querySelectorAll(`[data-workflow-step="${step}"]`)].at(-1);
}
function goToWorkflowStep(step){
  const target=workflowTarget(step);
  if(!target)return;
  if(target.id==='clarification-host'){scrollThread();return;}
  if(target.matches('details'))target.open=true;
  const top=target.getBoundingClientRect().top-thread.getBoundingClientRect().top;
  thread.scrollTop+=top-12;
  updateLatestButton();
}
function drawWorkflowProgress(visible){
  const bar=$('workflow-progress'), at=steps.indexOf(state?.stage);
  const course=state?.guided_course;
  bar.hidden=!visible||editorSession||at<0||!(course||state.approvals?.roles||
    (state.stage!=='edit'&&(!state.messages||Object.keys(state.drafts||{}).length)));
  if(bar.hidden){bar.replaceChildren();delete bar.dataset.current;return;}
  const available=new Set(steps.filter(step=>workflowTarget(step)));
  const key=[video,state.version,state.stage,...available].join(':');
  if(bar.dataset.current===key)return;
  const track=el('ol',undefined,'workflow-steps');
  labels.forEach((name,i)=>{
    const step=steps[i];
    if(intake.includes(step)&&course?.template_confirmed===undefined)return;
    if(step==='materials'&&step!==state.stage&&!Object.keys(course?.material_options||{}).length)return;
    if(step==='brief'&&step!==state.stage&&!state.events?.some(event=>event.stage==='brief'))return;
    const done=step==='template'?course?.template_confirmed:i<at;
    const item=el('li',undefined,done?'passed':i===at?'current':'');
    const label=i<=at&&available.has(step)?btn(name,()=>goToWorkflowStep(step)):el('span',name);
    if(i===at)item.setAttribute('aria-current','step');
    item.append(label);track.append(item);
  });
  bar.replaceChildren(track);
  bar.dataset.current=key;
  const current=track.querySelector('[aria-current]');
  if(current&&track.scrollWidth>track.clientWidth)track.scrollLeft=current.offsetLeft-(track.clientWidth-current.offsetWidth)/2;
}

function isVideoTemplate(item){return !!(item.style_pack||item.video_template);}
function isCustomTemplate(item){return !item.builtin&&!item.motion&&!isVideoTemplate(item);}
function templateCategory(item){
  if(item.presentation)return item.mode==='pages'?'PPT 逐页讲解':'PPT 原稿版式';
  return isVideoTemplate(item)?'视频模板':item.builtin?'内置版式':'自制模板';
}

function visualStyleOptions(presentations=[]){
  return [
    ...presentations.filter(id=>getAsset(id)).map(id=>({value:'ppt:'+id,label:getAsset(id).title,
      category:'PPT 原稿',detail:'保留已完成的讲稿和配音，按原稿版式编排分镜'})),
    ...templates.filter(item=>!item.motion).map(item=>({value:item.id,label:item.title,
      keywords:[item.description,...(item.aliases||[])].join(' '),
      category:templateCategory(item),detail:item.category||(item.style_pack?'MG 风格':item.ratio),
      preview:styleThumbnail(item)})),
    {value:'',label:'不套用模板',detail:'逐镜按内容关系从动效库选用'},
  ];
}

function templateSelectionCard(draft,config,presentations){
  const options=visualStyleOptions(presentations);
  const categories=['视频模板','自制模板','内置版式'].filter(name=>options.some(o=>o.category===name));
  if(options.some(o=>o.category==='PPT 原稿'))categories.unshift('PPT 原稿');
  return SelectionCard({...config,options,selected:draft.selected,style:'swatches',
    filterLabel:'搜索模板或用途',
    categories,categoryLabel:'模板类型',category:draft.category,
    onSelect:value=>{draft.selected=value;},onCategoryChange:value=>{draft.category=value;},
    onError:error=>report(error.message),disabled:!space.can_edit});
}

function pptReference(deck,shot){
  const source={...deck,scenes:[{...shot,start:0}],audio:[],captions:[]};
  const frame=makeStage(source);
  frame.dataset.ratio=deck.ratio;
  const box=el('div',undefined,'motion-preview');
  box.append(el('small',shot.name+' · 解析原稿'),frame);
  requestAnimationFrame(()=>{if(frame.isConnected)paint(frame,source,shot.duration-.001,id=>studioPath('/media/'+id));});
  return box;
}

function pptStylePanel(deck,draft,confirm,extra=[],checks=[]){
  const host=el('div',undefined,'ppt-style');
  const roles={cover:'封面',chapter:'章节',list:'要点',process:'流程',diagram:'关系图',table:'表格',content:'正文',ending:'结束页'};
  const pages=deck.scenes.filter(s=>s.ppt_page);
  const body=pages.filter(s=>!['cover','ending'].includes(s.ppt_page.role));
  const byPage=n=>pages.find(s=>s.ppt_page.number===n);
  const opts=draft.options??={...deck.ppt_style};
  draft.phase??=opts.opening?'opening':'body';
  const choices=[['source','保留 PPT 原风格'],['brand','保留品牌风格，优化布局'],['content','仅用内容，重新设计']];
  const mode=select(choices,opts.mode);
  const tabs=el('div',undefined,'ppt-tabs');
  const phases=[['opening','片头'],['body','片中'],['closing','片尾']];
  for(const [key,name] of phases){
    const tab=btn(name,()=>{draft.phase=key;refresh();});
    tab.dataset.phase=key;tabs.append(tab);
  }
  const page=el('select');
  page.setAttribute('aria-label','参考页');
  const nav=el('div',undefined,'ppt-nav');
  nav.append(tabs,page);
  const note=el('div',undefined,'ppt-note'), stage=el('div',undefined,'ppt-stage');
  const preview=el('div',undefined,'ppt-current');
  const name=el('span'),previous=btn('上一页',()=>move(-1)),next=btn('下一页',()=>move(1));
  const compare=btn('对照原稿',()=>{draft.compare=!draft.compare;refresh();});
  preview.append(previous,name,next,compare);
  const controls=group(...extra,confirm&&primary('用于本次视频',()=>confirm({...opts})));
  const heading=el('div',undefined,'ppt-heading');
  heading.append(el('strong',deck.name),field('画面风格',mode));
  host.append(heading,nav,note);
  if(checks.length){
    const review=el('details',undefined,'ppt-review'),inspect=el('div',undefined,'ppt-inspect');
    review.append(el('summary','原稿核对 · '+checks.length+' 条提示'));
    for(const text of checks){
      const n=Number(/^第 (\d+) 页/.exec(text)?.[1]);
      const line=el('div');
      line.append(el('span',text));
      if(byPage(n))line.append(btn('查看第 '+n+' 页',()=>{
        // Only inspect the original. Keep the approved page selections intact.
        inspect.replaceChildren(pptReference(deck,byPage(n)),btn('关闭核对',()=>inspect.remove()));
        review.append(inspect);
      }));
      review.append(line);
    }
    host.append(review);
  }
  host.append(stage,preview,controls);
  let player,request=0;
  const bodyPages=body.length?body:pages;
  function move(offset){
    draft.cursor=((draft.cursor||0)+offset+bodyPages.length)%bodyPages.length;
    refresh();
  }
  async function refresh(){
    const ticket=++request,phase=draft.phase;
    const auto=phase==='body'&&!opts.body;
    const derived=phase==='closing'&&opts.closing===-1;
    for(const tab of tabs.children)tab.setAttribute('aria-pressed',String(tab.dataset.phase===phase));
    const defaults={opening:'直接进入正文',body:'按分镜内容自动匹配',closing:'保留最后一镜正文'};
    page.replaceChildren(new Option(defaults[phase],0));
    if(phase==='closing')page.add(new Option('沿用片头风格收束',-1));
    for(const s of pages)page.add(new Option(s.name+' · '+roles[s.ppt_page.role],s.ppt_page.number));
    page.value=opts[phase];
    const original=derived?(byPage(opts.opening)||pages[0]):byPage(opts[phase]);
    const shot=original||(phase==='closing'?bodyPages.at(-1):bodyPages[auto?draft.cursor||0:0]);
    previous.hidden=next.hidden=!auto||bodyPages.length<2;
    name.textContent=shot.name+' · '+roles[shot.ppt_page.role]+(shot.ppt_page.effects?' · '+shot.ppt_page.effects+' 个原稿入场动效':'');
    note.textContent=derived?'用片头版式预览收束效果，成片使用最后一镜的内容。':
      opts.mode==='content'?'仅取页面内容，按分镜关系重新编排图形与动效。':
      opts.mode==='brand'?'保留标志、配色和标题样式，按讲解重点重排内容。':
      auto?'可逐页查看原稿。合成时按旁白和内容关系选页，换稿后替换正文。':
      original?'以所选页为参考，复用到其他讲稿时会替换原文。':'预览对应的正文示例，不额外插入镜头。';
    compare.textContent=draft.compare?'收起对照':'对照原稿';
    compare.setAttribute('aria-pressed',String(!!draft.compare));
    player?.pause();
    let scene=shot;
    if(derived||opts.mode!=='source'){
      stage.setAttribute('aria-busy','true');
      try{
        const response=await api('template-markdown',{folder,ppt_preview:shot,phase,ppt_options:{...opts},ratio:deck.ratio});
        if(ticket!==request)return;
        scene=response.scene;
      }catch(error){
        if(ticket===request)stage.replaceChildren(el('p',error.message),btn('重试预览',refresh));
        return;
      }finally{if(ticket===request)stage.removeAttribute('aria-busy');}
    }
    stage.removeAttribute('aria-busy');
    player=motionPlayer({...deck,scenes:[{...scene,start:0}],audio:[],captions:[]});
    stage.classList.toggle('comparing',!!draft.compare);
    if(draft.compare){
      player.element.prepend(el('small','动效预览'));
      stage.replaceChildren(pptReference(deck,shot),player.element);
      stage.append(el('small','原稿按 PPTX 图层还原，缺失字体会使用内置字体。'));
    }else stage.replaceChildren(player.element);
  }
  page.onchange=()=>{opts[draft.phase]=Number(page.value);refresh();};
  mode.onchange=()=>{opts.mode=mode.value;refresh();};
  refresh();
  return host;
}

function draftBoardIfReady(updated){
  if(updated.stage==='storyboard'&&!updated.drafts.storyboard?.shots?.length)return {action:'draft'};
}
function courseTemplateCard(docked=false){
  const choose=values=>advance('choose-template',values,draftBoardIfReady);
  const draft=cardDraft({id:'course-template:'+(state.template||'')},{selected:state.template,custom:{}});
  const referenceOptions=(state.refs||[]).map(getAsset).filter(asset=>asset?.kind==='图片')
    .map(asset=>({value:asset.id,label:asset.title}));
  const fields=[{name:'style_brief',label:'风格描述',type:'textarea',rows:2,required:true,
    maxLength:1200,placeholder:'例如，米白纸感、深蓝标题，重点用暖橙色'}];
  if(referenceOptions.length)fields.push({name:'style_reference',label:'参考图片',type:'select',
    options:[{value:'',label:'不使用参考图'},...referenceOptions]});
  const custom=el('details',undefined,'workflow-record');
  custom.append(el('summary','按描述设计风格'),DynamicForm({title:'画面风格要求',fields,values:draft.custom,
    onSubmit:choose,disabled:!space.can_edit,
    submitLabel:'生成并采用此风格',onError:error=>report(error.message)}));
  const note=el('div',undefined,'ppt-choices');
  for(const id of state.refs||[]){
    const file=getAsset(id);
    if(!file||!(/\.pptx$/i.test(file.suffix||file.title)))continue;
    const saved=cardDraft({id:'ppt-'+id},{});
    const details=el('details',undefined,'workflow-record');
    const holder=el('div');
    details.append(el('summary','使用 PPT 原风格 · '+file.title),holder);
    const load=async()=>{
      if(!details.open||holder.querySelector('.ppt-style'))return;
      holder.replaceChildren(el('p','正在读取原稿版式…'));
      try{
        const result=await (saved.loading??=api('template-markdown',{folder,presentation:id}));
        holder.replaceChildren(pptStylePanel(result.project,saved,
          opts=>choose({presentation:id,ppt_options:opts}),[],result.notes.filter(n=>n.startsWith('第 '))),
          el('small',result.notes.filter(n=>!n.startsWith('第 ')).join(' ')));
      }catch(error){delete saved.loading;holder.replaceChildren(el('p',error.message),btn('重试',load));}
    };
    details.ontoggle=load;
    note.append(details);
  }
  note.append(custom);
  return templateSelectionCard(draft,{title:'选择制作模板',note,docked,composer:docked,
    onConfirm:option=>choose({template:option.value})});
}


function courseMaterialsCard(docked=false){
  const course=state.guided_course;
  const names={script:'口播稿',audio:'配音',captions:'字幕'};
  const fields=Object.entries(course.material_options).map(([name,refs])=>({
    name,label:names[name],type:'select',initial:course.sources[name],
    options:[{value:'',label:'只作参考'},...refs.map(id=>({value:id,label:getAsset(id)?.title||id}))],
  }));
  return DynamicForm({title:'哪些材料直接用于成片？',fields,values:cardDraft({id:'course-materials'},{}),
    onSubmit:sources=>advance('choose-materials',{sources}),disabled:!space.can_edit,
    submitLabel:docked?'下一步':'确认材料用途',onError:error=>report(error.message),docked});
}

function courseBriefCard(){
  const fields=[
    {name:'topic',label:'课程主题',required:true,type:'textarea',maxLength:4000,placeholder:'例如，给新同事讲清楚 Python 变量怎么用'},
    {name:'audience',label:'受众（选填）',maxLength:200},
    {name:'preferences',label:'时长或补充要求（选填）',maxLength:1200},
  ];
  return DynamicForm({title:'这节微课想讲什么？',fields,values:cardDraft({id:'course-brief'},{}),
    onSubmit:values=>advance('collect-brief',values),disabled:!space.can_edit,
    submitLabel:'确认课程需求',onError:error=>report(error.message)});
}
function mentionOption(item,select){
  const option=btn(undefined,select,'mention-option');
  const label=el('span',undefined,'mention-label');
  const path=displayDirectory(item.placements?.[0]?.directory??item.directories?.[0]);
  const isDocument=item.kind==='文档'||item.kind==='字幕';
  const format=isDocument?item.suffix?.slice(1).toUpperCase():'';
  const detail=[item.kind,format,item.role_name,path].filter(Boolean).join(' · ');
  label.append(el('strong',item.title),el('small',detail));
  option.title=item.title+' · '+detail;
  option.append(label);
  if(isDocument)return option;
  const thumb=el('span',undefined,'mention-thumb');
  thumb.setAttribute('aria-hidden','true');
  const fallback=()=>thumb.replaceChildren((item.suffix?.slice(1)||item.kind).toUpperCase());
  if(item.kind==='模板'){
    thumb.append(styleThumbnail(item));
  }else if(item.kind==='图片'||item.cover){
    const image=el('img');
    image.loading='lazy';image.alt='';image.onerror=fallback;
    image.src=studioPath('/media/'+encodeURIComponent(item.cover||item.id)+'?thumbnail=1');
    thumb.append(image);
  }else if(item.kind==='视频'&&item.url){
    const video=el('video');
    video.muted=true;video.playsInline=true;video.preload='metadata';video.onerror=fallback;
    video.src=studioPath(item.url)+'#t=0.1';thumb.append(video);
  }else fallback();
  option.prepend(thumb);
  return option;
}
function compose(){
  const draft=composerDraft();
  if(!space.can_edit){
    const review=el('section',undefined,'composer');
    if(!video){review.append(el('p','打开一份团队视频即可查看和留言。'));return review;}
    const brief=textarea(draft.text,2);brief.placeholder='给团队留言';brief.setAttribute('aria-label','审阅意见');
    brief.oninput=()=>{draft.text=brief.value;};
    const send=primary('留言',()=>addTeamNote(brief.value,draft.scope));sendOnEnter(brief,send);
    review.append(brief,group(send));return review;
  }
  const template=appliedTemplate();
  const combined=!!$('composer-entry').closest('.clarification-composer');
  const box=el('div',undefined,'composer'), brief=textarea(draft.text,combined?1:2);
  brief.placeholder=combined?'其他补充…':draft.action==='edit-captions'?'例如，把第 4 条和第 5 条字幕合并':
    editorSession?'选中画面或粘贴截图，例如「把这里改成绿色」':
    '说说你的想法，或输入 @ 引用素材';
  brief.id='chat-input';
  brief.setAttribute('aria-label','消息');
  const mentions=el('div',undefined,'mention-menu'), picked=el('div',undefined,'chips');
  const uploads=el('div',undefined,'composer-uploads');
  const uploadCards=new Map();
  mentions.id='composer-mentions';
  mentions.setAttribute('role','listbox');mentions.setAttribute('aria-label','可引用的素材');
  brief.setAttribute('aria-controls',mentions.id);
  mentions.hidden=true;
  let matches=[],active=-1,token,composing=false;
  function title(id){return draft.mentionNames?.get(id)||getAsset(id)?.title||templates.find(t=>t.id===id)?.title||id;}
  function pills(){
    const selection=draft.scope;
    const scope=selection?btn(toTime(selection.start)+' – '+toTime(selection.end)+' · '+
      (selection.canvas&&selection.names?.length>1?'框选 '+selection.names.length+' 个图层':
        (selection.clip||selection.canvas)&&selection.names?.[0]?selection.names[0]:selection.names?.length?selection.names.length+' 个轨道':'时间选区')+' ×',()=>{
      delete draft.scope;editorMessage('studio-chat-clear-selection');pills();
    },'chip'):null;
    if(scope&&selection.names?.length)scope.title=selection.names.join('、');
    const source=draft.source?btn(draft.sourceLabel+' ×',()=>{
      delete draft.source;delete draft.sourceLabel;delete draft.action;pills();
    },'chip'):null;
    const uploaded=new Set((draft.uploads||[]).map(item=>item.asset?.id).filter(Boolean));
    picked.replaceChildren(...[scope,source,...draft.refs.filter(id=>!uploaded.has(id)).map(id=>{
      const asset=getAsset(id), kind=asset?.kind||'模板';
      const pill=el('span',undefined,'attachment-pill');
      const remove=btn(kind+' · '+title(id)+' ×',()=>{
        draft.mentionNames?.delete(id);
        draft.refs=draft.refs.filter(key=>key!==id);pills();
      },'chip');
      remove.title='移除引用';
      if(kind==='图片')pill.append(attachmentImage(asset));
      pill.append(remove);
      if(kind==='视频')pill.append(btn('复刻编辑',()=>openAttachedVideo(id,draft.refs,pill),'chip'));
      return pill;
    })].filter(Boolean));
    updateSend();
  }
  const limits=el('small',videoUploadHint(),'video-limits');
  function refreshUploads(refsChanged=false){
    if(refsChanged)pills();
    const incoming=draft.uploads||[];
    limits.hidden=!incoming.some(item=>item.video)&&!draft.refs.some(id=>getAsset(id)?.kind==='视频');
    for(const [item,card] of uploadCards){
      if(!incoming.includes(item)){card.row.remove();uploadCards.delete(item);}
    }
    for(const item of incoming){
      if(!uploadCards.has(item)){
        const row=el('div',undefined,'composer-upload');
        const meter=el('span',undefined,'upload-meter');
        const name=el('strong',item.name);name.title=item.name;
        const detail=el('small',undefined,'upload-detail');detail.setAttribute('role','status');
        const percent=el('small',undefined,'upload-percent');percent.setAttribute('aria-hidden','true');
        const copy=el('div',undefined,'upload-description');copy.append(name,detail);
        const edit=btn('复刻编辑',()=>openAttachedVideo(item.asset.id,draft.refs,row),'chip');
        const attach=btn('引用到对话',()=>{attachItems(draft,item.imported);refreshUploads(true);},'chip');
        const retry=btn('重试',()=>{
          item.phase='queued';item.error='';item.percent=null;
          refreshUploads();pumpComposerUploads(draft);
        },'chip');
        const remove=btn('移除',()=>{
          draft.uploads=draft.uploads.filter(record=>record!==item);
          if(item.asset)draft.refs=draft.refs.filter(id=>id!==item.asset.id);
          refreshUploads(true);
        },'chip');
        const actions=group(percent,edit,attach,retry,remove);actions.classList.add('upload-actions');
        row.append(meter,copy,actions);uploads.append(row);
        uploadCards.set(item,{row,meter,detail,percent,edit,attach,retry,remove});
      }
      const card=uploadCards.get(item);
      card.row.dataset.phase=item.phase;
      const done=item.phase==='done', imported=item.phase==='imported', failed=item.phase==='failed', active=isUploading(item);
      const attached=done&&draft.refs.includes(item.asset.id);
      const statuses={queued:'等待上传',uploading:item.retryHint||'正在上传',processing:item.archive?'正在解压 ZIP':item.video?'正在读取视频':'正在添加附件',
        done:attached?'已上传':'已上传到资产库',imported:item.summary,failed:item.error};
      if(card.detail.textContent!==statuses[item.phase])card.detail.textContent=statuses[item.phase];
      card.meter.textContent=done||imported?'✓':failed?'!':'';
      if(active){
        card.meter.setAttribute('role','progressbar');
        card.meter.setAttribute('aria-label',item.name+'上传进度');
        if(item.percent!=null)card.meter.setAttribute('aria-valuenow',item.percent);
        else card.meter.removeAttribute('aria-valuenow');
      }else{
        card.meter.removeAttribute('role');card.meter.removeAttribute('aria-label');card.meter.removeAttribute('aria-valuenow');
      }
      card.percent.hidden=item.phase!=='uploading'||item.percent==null;
      card.percent.textContent=item.percent==null?'':`${item.percent}%`;
      card.edit.hidden=!done;card.attach.hidden=!imported||!item.imported.length;
      card.retry.hidden=!failed||item.tooLarge;card.remove.hidden=active;
    }
    uploads.hidden=!uploadCards.size;
    updateSend();
  }
  function closeMentions(){
    mentions.hidden=true;active=-1;brief.removeAttribute('aria-activedescendant');
  }
  function selectMention(i){
    active=i;
    if(i>=mentions.children.length)appendMatches(i+1);
    for(const [j,option] of [...mentions.children].entries())option.setAttribute('aria-selected',String(i===j));
    const option=mentions.children[i];
    if(option){
      brief.setAttribute('aria-activedescendant',option.id);
      option.scrollIntoView({block:'nearest'});
    }
  }
  function useMention(i){
    const item=matches[i];
    if(!item||!token)return;
    dictation.cancel();
    (draft.mentionNames??=new Map()).set(item.id,item.title);
    draft.refs=[...new Set([...draft.refs,item.id])];
    brief.setRangeText('',token.start,token.end,'end');
    draft.text=brief.value;resizeInput();pills();closeMentions();brief.focus();
  }
  function appendMatches(end){
    for(let i=mentions.children.length;i<Math.min(matches.length,end);i++){
      const option=mentionOption(matches[i],()=>useMention(i));
      option.id='composer-mention-'+i;option.setAttribute('role','option');option.tabIndex=-1;
      option.onpointerdown=event=>event.preventDefault();
      mentions.append(option);
    }
  }
  mentions.onscroll=()=>{
    if(mentions.scrollHeight-mentions.scrollTop-mentions.clientHeight<90)appendMatches(mentions.children.length+12);
  };
  function find(){
    const head=brief.value.slice(0,brief.selectionStart);
    const match=head.match(/[@＠]([^\s@＠，。；：、!?！？]{0,45})$/u);
    if(composing||!match||brief.selectionStart!==brief.selectionEnd){closeMentions();return;}
    token={start:match.index,end:head.length};
    const query=match[1].toLocaleLowerCase();
    const entries=[...assets.filter(item=>!item.library_hidden),...templates.filter(item=>!item.motion).map(t=>({...t,kind:'模板'}))];
    const hit=value=>typeof value==='string'&&value.toLocaleLowerCase().includes(query);
    matches=entries.flatMap(item=>{
      const place=item.placements?.find(p=>hit(p.display_name||p.name)||hit(displayDirectory(p.directory)));
      if(place)return [{...item,title:place.display_name||place.name,placements:[place]}];
      if(!query||[item.title,item.role_name,item.kind,...(item.tags||[]),
        ...(item.directories||[]).map(displayDirectory)].some(hit))return [item];
      return [];
    });
    if(!matches.length){closeMentions();return;}
    mentions.replaceChildren();appendMatches(12);mentions.scrollTop=0;
    mentions.hidden=false;selectMention(0);
  }
  function updateSend(){
    send.disabled=toolbar.hidden||busy||chatBusy()||!!draft.uploads?.some(isUploading)||combined&&!brief.value.trim()&&!draft.refs.length;
  }
  function resizeInput(){
    brief.style.height='auto';brief.style.height=Math.max(combined?38:54,Math.min(combined?74:160,brief.scrollHeight))+'px';
    updateSend();
  }
  brief.oninput=()=>{
    draft.text=brief.value;resizeInput();find();
  };
  brief.addEventListener('paste',event=>{
    const formats={'image/png':'png','image/jpeg':'jpg','image/webp':'webp'};
    const images=[...(event.clipboardData?.files||[])].filter(file=>formats[file.type]);
    if(!images.length)return;
    event.preventDefault();
    const stamp=Date.now();
    const files=images.map((file,i)=>new File([file],`截图-${stamp}-${i+1}.${formats[file.type]}`,{type:file.type}));
    attachComposerFiles(draft,files,folder);
  });
  brief.addEventListener('click',find);
  brief.addEventListener('compositionstart',()=>{composing=true;closeMentions();});
  brief.addEventListener('compositionend',()=>{composing=false;find();});
  brief.addEventListener('keydown',event=>{
    if(mentions.hidden||composing||event.isComposing||event.keyCode===229||
      event.ctrlKey||event.altKey||event.shiftKey||event.metaKey)return;
    if(event.key==='ArrowDown'||event.key==='ArrowUp'){
      event.preventDefault();selectMention((active+(event.key==='ArrowDown'?1:matches.length-1))%matches.length);
    }else if(event.key==='Enter'&&active>=0){
      event.preventDefault();useMention(active);
    }else if(event.key==='Escape'){
      event.preventDefault();closeMentions();
    }
  });
  brief.addEventListener('keyup',event=>{
    if(['ArrowLeft','ArrowRight','Home','End'].includes(event.key))find();
  });
  const add=btn('添加文件',chooseComposerFiles,'composer-add');
  add.prepend(icon('paperclip'));
  add.title=videoUploadHint();
  const send=primary('发送',()=>sendChat(brief.value,{refs:draft.refs,scope:draft.scope,
    action:draft.action,source:draft.source,fromComposer:true}));
  send.classList.add('composer-send');
  send.append(icon('arrow-up'));
  const comment=space.id&&video?btn('给团队留言',()=>addTeamNote(brief.value,draft.scope)):null;
  const proposal=space.id&&video&&state?.stage==='edit'?btn('先看修改',()=>sendChat(brief.value,{
    refs:draft.refs,scope:draft.scope,action:'team-preview',fromComposer:true})):null;
  sendOnEnter(brief,send);
  const ratio=select([['16:9','16:9'],['9:16','9:16']],draft.ratio);
  ratio.style.width='fit-content';
  ratio.setAttribute('aria-label','画面比例');
  ratio.id='frame-ratio';
  const ratioField=el('label','画幅','ratio-field');
  ratioField.htmlFor=ratio.id;ratioField.append(ratio);
  ratio.onchange=()=>{draft.ratio=ratio.value;};
  const transfer=el('small','松开即可添加到对话 · '+videoUploadHint(),'drop-message drag-hint');
  transfer.hidden=true;
  if(template){
    const badge=el('div',undefined,'template-chip');
    badge.append(el('span',templateCategory(template)+' · '+template.title),
      el('small',template.category||(template.style_pack?'MG 动画':template.ratio)));
    if(!video)badge.append(btn('移除',()=>{
      delete draft.template;
      setLocation();draw();
      $('composer-host').querySelector('textarea')?.focus({preventScroll:true});
    },'chip'));
    box.append(badge);
  }
  const toolbar=group(add,!video&&(!template||template.style_pack)?ratioField:null,
    el('small','Enter 发送 · Shift+Enter 换行','composer-shortcuts'),comment,proposal,send);
  box.append(brief,transfer,uploads,picked,limits,mentions,toolbar);
  if(Speech||providers.asr)attachVoiceInput({
    dictation,toolbar,send,input:brief,draft,resize:resizeInput,audioContext:()=>decisionAudio,
    onToggle:()=>{closeMentions();updateSend();}
  });
  pills();
  refreshUploads();
  composerUploadViews.set(draft,refsChanged=>{if(box.isConnected)refreshUploads(refsChanged);});
  requestAnimationFrame(()=>{if(brief.isConnected)resizeInput();});
  return box;
}
const initialChatProgress=()=>({title:'Studio 正在处理',step:0,total:3,detail:'正在判断这条消息的用途'});
async function sendChat(text,{refs=[],action,source,approval,voice,scope,requirements,cue_edits,template_choice,ppt_options,
  clarification_reply,id,fromComposer=false,onSaved}={}){
  if(busy||chatBusy()||fromComposer&&composerDraft().uploads?.some(isUploading))return;
  const clean=text.trim();
  if(!clean&&!refs.length)throw Error('请输入消息或添加资料');
  if(fromComposer)dictation.cancel();
  if(!action&&fromComposer&&!refs.length){
    const last=latestClarification();
    const choice=last?.artifact?.kind==='input-choice'&&last.artifact.options.find(option=>option.label===clean.replace(/[。！!]+$/,''));
    if(choice){action=choice.action;source=last.id;}
    const selected=last?.artifact?.kind==='voice-choice'&&last.artifact.options.find(option=>
      [option.id,option.label].includes(clean.replace(/^(?:我想用|我选|选|用|换成)\s*/,'').replace(/[。！!]+$/,'')));
    if(selected){action='voice-pick';source=last.id;voice=selected.id;}
  }
  if(fromComposer&&!action)clarification_reply=latestClarification()?.id||clarification_reply;
  const fromClarification=!!clarification_reply||source&&source===latestClarification()?.id;
  stopVoiceSample();
  let frame;
  if(editorSession){
    const crop=fromComposer&&!action&&refs.length===1&&/(?:色|#[\da-f]{6})/i.test(clean)
      ?editorImages.get(getAsset(refs[0])):undefined;
    const current=await saveEditor(crop);
    frame=current.frame;
    if(fromComposer&&!action){
      scope=current.scope;
      // A newly pasted screenshot can point to a different element than the last click.
      // Keep explicit timeline and rectangle constraints, and preserve picked replacement targets.
      if(!frame.matched_crop&&(scope?.canvas==='layer'||scope?.canvas==='group')&&refs.some(id=>getAsset(id)?.kind==='图片')&&
        !/(?:换成|替换成|替换为|改用)(?:这张|刚才的|附件|上传的)/.test(clean)){
        scope=undefined;
        frame={time:frame.time};
      }
    }
    if(busy||chatBusy())return;
  }
  const draft=composerDraft(), threadFolder=folder, ticket=navRevision;
  let target=video, version=state?.version||0;
  if(!target){
    creatingChat=true;draw();
    try{
      const name=clean.split(/[。\n]/)[0].slice(0,28)||getAsset(refs[0])?.title||'新对话';
      const created=await api('production-new',{folder:threadFolder,name,ratio:draft.ratio,template:draft.template,conversation:true});
      target=created.state.id;version=created.state.version;
      const listing=folders.find(item=>item.id===threadFolder);
      listing?.videos.unshift({id:target,name:created.project.name,stage:'script'});
      if(ticket===navRevision&&view==='chat'){
        if(!fromComposer){
          chatDrafts.set(target,draft);
          chatDrafts.delete('new:'+threadFolder);
        }
        video=target;state=created.state;project=created.project;lastChange=null;
        setLocation();
      }
    }finally{creatingChat=false;draw();}
  }
  const requestId=id||newId();
  const message={id:requestId,role:'user',text:clean,refs,action};
  if(scope)message.scope=scope;
  const sourceLabel=draft.sourceLabel;
  const here=()=>video===target&&view==='chat';
  outgoing.set(target,message);
  if(fromComposer){
    draft.text='';draft.refs=[];
    if(!editorSession&&chatDrafts.get('new:'+threadFolder)===draft)delete draft.template;
    if(draft.uploads)draft.uploads=draft.uploads.filter(item=>item.phase==='failed');
    if(!editorSession)delete draft.scope;
    delete draft.source;delete draft.sourceLabel;delete draft.action;
  }
  if(here()){
    observeChat(initialChatProgress());draw();scrollThread();
  }
  let follow, opened, failure='';
  try{
    const updated=await api(action==='team-preview'?'team-preview':'chat',{
      folder:threadFolder,id:target,chat_channel:chatChannel,version,request_id:requestId,text:clean,refs,action,source,
      approval,voice,scope,frame,requirements,cue_edits,clarification_reply,template_choice,ppt_options});
    if(here()){
      state=updated.state;updateCurrentProject(updated);
      if(!state.preview){jobStatus=null;dockOpen=false;}
      if(updated.assets.length){
        const map=new Map([...assets,...updated.assets].map(item=>[item.id,item]));
        assets=[...map.values()];
        for(const asset of updated.assets)if(asset.kind==='动效')editorMessage('studio-chat-motion',{asset});
      }
      if(state.messages.at(-1)?.artifact?.kind==='template-saved'){
        templateLibraryChanged(threadFolder);
        await getLibrary();
        if(!here())return;
      }
      const latest=state.messages.at(-1);
      const applied=latest?.artifact;
      if(applied?.kind==='applied-edit')editorMessage('studio-chat-applied',{time:applied.visual?.at,selection:applied.selection});
      if(applied?.kind==='editable-video'&&latest.reply_to===requestId)opened=applied;
      updateVideoList();
    }
  }catch(error){
    if(here()){
      const latest=await readProduction(target).catch(()=>null);
      if(!here())return;
      if(latest?.state?.messages?.some(line=>line.id===requestId)){
        state=latest.state;updateCurrentProject(latest);follow=latest.progress;
      }else{
        if(latest){state=latest.state;updateCurrentProject(latest);}
        if(fromComposer&&!composerDraft().text)Object.assign(composerDraft(),{text:clean,refs,scope,action,source,sourceLabel});
        failure=error.message;
      }
    }
  }finally{
    outgoing.delete(target);
    if(!here())navigation();
    if(here()){
      stopObservingChat();
      const reply=state?.messages?.findLast(line=>line.reply_to===requestId);
      if(reply&&!reply.error)onSaved?.();
      if(follow)observeChat(follow);
      else if(failure)showProductionProgress(null,failure);
      else finishChatProgress(reply);
      drawChatReply(true);loadOlderVideos();
      if(state?.preview&&jobStatus?.id!==state.preview)trackJob(state.preview);
      if((fromComposer||fromClarification)&&!chatBusy()&&!document.activeElement?.closest('.conversation-name-edit'))
        $('composer-entry').querySelector('textarea')?.focus({preventScroll:true});
    }
  }
  if(opened&&here())navigateToChatVideo(opened);
}

function navigateToChatVideo(item){
  if(editorSession&&item.project===video)return;
  (editorSession?window.parent:window).location.assign(videoEditorURL(item.project,item.mode,item.copilot));
}
function attachmentImage(asset){
  const image=el('img',undefined,'attachment-image');
  image.loading='lazy';image.alt=asset.title;image.src=studioPath('/media/'+encodeURIComponent(asset.id));
  return image;
}
function adoptedStoryboard(line,session){
  const course=session?.guided_course,draft=session?.drafts?.storyboard;
  if(line.artifact?.kind!=='storyboard'||!course||!draft?.shots?.length)return false;
  if(!['storyboard','roles','edit'].includes(session.stage))return false;
  if(course.provided_board_id)return course.provided_board_id===line.id;
  // Older saved projects did not store the message id.
  return Boolean(course.provided_board&&JSON.stringify(course.provided_board)===JSON.stringify(line.artifact.shots));
}
function chatMessage(line){
  const bubble=el('article',undefined,'chat-message '+line.role);
  if(line.note)bubble.classList.add('team-note');
  const adopted=adoptedStoryboard(line,state)&&!editorSession;
  if(!adopted&&artifactSteps[line.artifact?.kind])bubble.dataset.workflowStep=artifactSteps[line.artifact.kind];
  if(line.role==='user'){
    if(line.author)bubble.append(el('small',line.author+' · '+formatDate(line.sent_at)+(line.note?' · 留言':''),'workspace-author'));
    if(line.text)bubble.append(el('p',line.requirements?'确认制作需求':manualEdits[line.action]||line.text,'bubble'));
    if(line.note&&(line.scope||line.frame?.time!=null))bubble.append(btn(
      line.scope?toTime(line.scope.start)+' – '+toTime(line.scope.end):toTime(line.frame.time),
      ()=>{previewTime=line.scope?.start??line.frame.time;editorMessage('studio-chat-applied',{time:previewTime});
        if(!editorSession)location.assign(editorURL(previewTime));},'chip'));
    if(line.refs?.length){
      const attached=el('div',undefined,'chat-attachments');
      for(const id of line.refs){
        const asset=getAsset(id);
        if(asset?.kind==='图片'){
          const attachment=link('',`/media/${encodeURIComponent(id)}`,'image-attachment');
          attachment.target='_blank';attachment.rel='noopener';attachment.append(attachmentImage(asset));attached.append(attachment);
        }else if(asset?.kind==='视频'){
          const item=el('div',undefined,'attachment-pill');
          item.append(el('span',asset.title),btn('复刻编辑',()=>openAttachedVideo(id,line.refs,item),'chip'));
          attached.append(item);
        }else attached.append(el('span',asset?.title||templates.find(item=>item.id===id)?.title||id));
      }
      bubble.append(attached);
    }
    if(line.after_version)bubble.append(btn('看看当时的样子',()=>openHistory(line),'chip'));
    return bubble;
  }
  bubble.append(el('small',line.author_id?'Studio · '+line.author+' 发起':'Studio','chat-attrib'));
  if(line.artifact?.question!==line.text||clarificationKinds.has(line.artifact?.kind)){
    bubble.append(el('p',line.text,'chat-reply'+(line.error?' error':'')));
  }
  if(adopted){
    const same=state.drafts.storyboard.provider==='provided';
    bubble.append(btn(same?'已沿用这份分镜 · 查看方案':'查看当前分镜方案',()=>goToWorkflowStep('storyboard'),'chip'));
    if(!same){
      const history=el('details',undefined,'workflow-record');
      history.append(el('summary','查看原分镜'),storyboardResult(line.artifact.shots));
      bubble.append(history);
    }
  }else if(line.artifact){
    const result=chatArtifact(line);
    if(result)bubble.append(result);
  }
  if(line.after_version)bubble.append(btn('看看当时的样子',()=>openHistory(line),'chip'));
  return bubble;
}
function downloadAsset(title,id,name){
  const item=link(title,'/media/'+encodeURIComponent(id));
  item.download=name;
  return item;
}
function sceneAssetCard(request){
  const index=state.stage==='edit' ? project.scenes.findIndex(shot=>shot.layers.some(layer=>layer.scene_request===request.id)) : -1;
  if(state.stage==='edit'&&index<0)return el('small','对应的镜头或场景图层已移除。');
  const number=index>=0?index+1:request.shot;
  const title='第 '+number+' 镜 · '+request.shot_title;
  const preview=(asset,label)=>{
    const container=el('figure',undefined,'scene-asset-image'), image=el('img');
    image.src=studioPath('/media/'+encodeURIComponent(asset));image.alt=label;image.loading='lazy';
    container.append(image,el('figcaption',label));
    return container;
  };
  const choose=(label,action)=>btn(label,()=>sendChat(label,{action,approval:request.id}));
  if(request.status==='skipped')return block(title,el('p','已选择沿用现有人物素材。'));
  const reference=preview(request.reference,request.reference_title);
  if(request.status==='ready'){
    const adopted=index>=0?project.scenes[index].layers.some(layer=>layer.scene_request===request.id&&layer.asset===request.candidate):
      state.drafts.roles.media.placements[request.shot-1]?.asset===request.candidate;
    const images=el('div',undefined,'scene-asset-images');
    images.append(reference,preview(request.candidate,request.name));
    const regenerate=space.can_edit&&state.stage==='roles'?choose('重新生成场景','regenerate-scene'):null;
    if(regenerate)regenerate.disabled=!providers.image;
    return block(title,images,group(adopted?el('small','已采用场景图'):choose('采用此图','adopt-scene'),
      regenerate,space.can_edit?collectButton(request.candidate):null));
  }
  const details=el('details');
  details.append(el('summary','查看生图描述'),el('p',request.prompt));
  return block(title,el('p',request.reason),reference,details,group(
    choose('同意生成','approve-scene'),choose('沿用现有素材','skip-scene')));
}
function motionPreview(preview){
  return motionPlayer(preview).element;
}
async function insertMotion(source,action){
  const scope=editorSession?composerDraft().scope:null;
  const label=action==='apply-motion'?'应用这组动效':'预览插入这组动效';
  if(scope)return sendChat(label,{action,source,scope});
  let shot=0;
  if(project.scenes.length>1){
    const options=project.scenes.map((scene,i)=>[String(i),`第 ${i+1} 镜 · ${scene.name}`]);
    const choice=await buttonDialog('选择插入位置',[['镜头',select(options)]]);
    if(!choice)return;
    shot=Number(choice[0]);
  }
  return sendChat(`${label} · 第 ${shot+1} 镜`,{action,source});
}
function stopVoiceSample(){
  voiceSampleRequest++;
  if(!voiceSample)return;
  voiceSample.pause();
  URL.revokeObjectURL(voiceSample.src);
  voiceSample=null;
}
window.addEventListener('pagehide',stopVoiceSample);

function cardDecision(line,actions){
  return state.messages.find(row=>(row.clarification_reply===line.id||row.source===line.id&&
    (row.action==='cancel-choice'||row.action==='choose-automatically'||actions.includes(row.action)))&&
    state.messages.some(reply=>reply.reply_to===row.id&&!reply.error));
}

function cardDraft(line,defaults){
  const draft=composerDraft();
  draft.cards??=new Map();
  if(!draft.cards.has(line.id))draft.cards.set(line.id,defaults);
  return draft.cards.get(line.id);
}

function decideChatChoice(line){
  return sendChat('让 AI 决定',{action:'choose-automatically',source:line.id});
}

function confirmChoices(line,title,options,submit,{composer=false,note,selected}={}){
  const draft=cardDraft(line,{selected:selected??(options.length===1?options[0].value:undefined)});
  const cancel=btn('取消',()=>sendChat('取消',{action:'cancel-choice',source:line.id}),'question-secondary');
  cancel.disabled=!space.can_edit;
  return SelectionCard({title,options,selected:draft.selected,onSelect:value=>{draft.selected=value;},
    onConfirm:submit,onDecide:()=>decideChatChoice(line),onError:error=>report(error.message),
    commands:[cancel],disabled:!space.can_edit,composer,note});
}

function requirementsCard(line,item){
  const decision=cardDecision(line,['confirm-requirements']);
  if(decision?.action==='cancel-choice')return el('small','已取消','input-choice-selected');
  if(decision?.requirements){
    const values=decision.requirements;
    const task=item.options.find(option=>option.value===values.task)?.label;
    const summary=el('dl',undefined,'requirements-summary');
    for(const [label,value] of [['本次任务',task],['主题或内容提纲',values.topic],
      ['受众',values.audience],['补充要求',values.preferences]]){
      if(value)summary.append(el('dt',label),el('dd',value));
    }
    const card=block('已确认制作需求',summary);
    card.classList.add('choice-panel');
    return card;
  }
  return el('p',item.task?'想讲什么内容？直接回我一句主题，或发来已有材料。':
    '直接告诉我你想做什么。可以先说一句主题，也可以发来手头的材料。','chat-reply');
}

const voiceOption=option=>({value:option.id,label:option.label,
  detail:[option.detail,option.recommended?'推荐':''].filter(Boolean).join(' · ')});

function voicePicker(options,draft,{onConfirm,onDecide,cancel}){
  const status=el('p',undefined,'voice-sample-status');status.setAttribute('role','status');
  const choices=options.map(option=>{
    const preview=btn('▷',async()=>{
      if(voiceSample?.dataset.voice===option.id&&!voiceSample.paused){
        stopVoiceSample();status.textContent='';return;
      }
      stopVoiceSample();
      const request=voiceSampleRequest;
      status.textContent='正在准备 '+option.label+' 的试听';
      try{
        const {audio:encoded}=await api('voice-preview',{voice:option.id});
        if(request!==voiceSampleRequest||!status.isConnected)return;
        const bytes=Uint8Array.from(atob(encoded),character=>character.charCodeAt(0));
        const source=URL.createObjectURL(new Blob([bytes],{type:'audio/mpeg'}));
        const player=new Audio(source);player.dataset.voice=option.id;voiceSample=player;
        player.addEventListener('ended',()=>{
          if(voiceSample===player){stopVoiceSample();status.textContent='';}
        },{once:true});
        await player.play();
        if(voiceSample===player)status.textContent='正在试听 '+option.label;
      }catch(error){
        if(request!==voiceSampleRequest)return;
        stopVoiceSample();status.textContent='试听失败';report(error.message);
      }
    },'voice-audition');
    preview.setAttribute('aria-label','试听 '+option.label);
    preview.disabled=!space.can_edit;
    return {...voiceOption(option),trailing:preview};
  });
  return SelectionCard({title:'选择口播声音',options:choices,selected:draft.selected,
    onSelect:value=>{draft.selected=value;},onConfirm,onDecide,onError:error=>report(error.message),
    note:status,commands:[cancel],disabled:!space.can_edit,style:'voices'});
}

function voiceChoiceCard(line,item){
  const cancel=btn('取消',()=>sendChat('取消',{action:'cancel-choice',source:line.id}),'question-secondary');
  cancel.disabled=!space.can_edit;
  return voicePicker(item.options,cardDraft(line,{}),{cancel,
    onConfirm:option=>sendChat(option.label,{action:'voice-pick',source:line.id,voice:option.value}),
    onDecide:()=>decideChatChoice(line)});
}

function clarificationChoices(item){
  if(item.kind==='voice-choice')return {title:'选择口播声音',options:item.options.map(voiceOption)};
  if(item.kind==='storyboard-template')return {title:'选择分镜模板',options:visualStyleOptions(item.presentations)};
  if(item.kind==='ppt-source')return {title:'选择要使用的 PPT 原稿',options:item.options};
  if(item.kind==='material-image-targets')return {
    title:item.action==='omit-material-image'?'选择要停用的图片':'选择要重新生成的图片',options:item.options};
  if(item.kind==='input-choice')return {title:item.question||'请选择',
    options:item.options.map(option=>({...option,value:option.action,
      detail:[option.action===item.recommended?'推荐':'',option.detail].filter(Boolean).join(' · ')}))};
  return {title:'确认编辑对象',
    options:item.choices.map((choice,index)=>({...choice,value:String(index),detail:choice.text}))};
}

function clarificationActions(item){
  if(item.kind==='input-choice')return item.options.map(option=>option.action);
  if(item.kind==='storyboard-template')return ['storyboard-template-pick'];
  if(item.kind==='ppt-source')return ['ppt-source-pick'];
  if(item.kind==='material-image-targets')return [item.action];
  return [item.kind==='voice-choice'?'voice-pick':'visual-edit'];
}

function clarificationCard(line){
  const item=line.artifact;
  if(item.kind==='voice-choice')return voiceChoiceCard(line,item);
  if(item.kind==='storyboard-template'){
    const draft=cardDraft(line,{selected:item.template});
    return templateSelectionCard(draft,{title:'选择分镜模板',composer:true,
      onConfirm:option=>sendChat(option.label,{action:'storyboard-template-pick',source:line.id,template_choice:option.value})},
      item.presentations);
  }
  const {title,options}=clarificationChoices(item);
  if(item.kind==='ppt-source'){
    const draft=cardDraft(line,{});
    return SelectionCard({title,options,composer:true,selected:draft.selected,disabled:!space.can_edit,
      onSelect:value=>{draft.selected=value;},onError:error=>report(error.message),
      commands:[btn('取消',()=>sendChat('取消',{action:'cancel-choice',source:line.id}))],
      onConfirm:option=>sendChat(option.label,{action:'ppt-source-pick',source:line.id,template_choice:option.value})});
  }
  if(item.kind==='input-choice'){
    const note=item.material_intake?el('div',undefined,'material-intent'):null;
    if(note){
      if(item.summary)note.append(el('p',item.summary,'material-intent-summary'));
      else note.append(el('p','已收到附件，还需要你确认怎么使用。','material-intent-summary'));
      if(item.materials?.length){
        const materials=el('ul');
        for(const material of item.materials)materials.append(el('li',material.name+' · '+material.use));
        note.append(materials);
      }
    }
    return confirmChoices(line,title,options,option=>
      sendChat(option.label,{action:option.action,source:line.id}),{composer:true,note,selected:item.recommended||undefined});
  }
  const original=state.messages.find(row=>row.id===line.reply_to);
  if(!original)return null;
  if(item.kind==='material-image-targets')return confirmChoices(line,title,options,option=>sendChat(original.text,{
    refs:original.refs,action:item.action,approval:option.value,source:line.id,
  }),{composer:true});
  return confirmChoices(line,title,options,choice=>sendChat(original.text,{
    refs:original.refs,scope:choice.scope,action:'visual-edit',source:line.id,
  }));
}

function selectionHistory({title,options,selected,auto}){
  return SelectionCard({title,options,selected,completed:true,
    note:auto?el('small','由 AI 选择','input-choice-selected'):null});
}

function clarificationResult(line){
  const item=line.artifact;
  const decision=cardDecision(line,clarificationActions(item));
  if(!decision)return null;
  if(decision.action==='cancel-choice')return el('small','已取消','input-choice-selected');
  if(decision.clarification_reply&&!decision.resolved_choice)return el('small','已补充说明','input-choice-selected');
  const auto=decision.action==='choose-automatically';
  const choice=decision.resolved_choice||decision;
  const {title,options}=clarificationChoices(item);
  const scopeKey=scope=>JSON.stringify([scope?.start,scope?.end,scope?.tracks||[]]);
  const selected=['storyboard-template','ppt-source'].includes(item.kind)?choice.template_choice:
    item.kind==='material-image-targets'?choice.approval:
    item.kind==='voice-choice'?choice.voice:item.kind==='input-choice'?choice.action:
    options.find(option=>scopeKey(option.scope)===scopeKey(choice.scope))?.value;
  if(auto&&selected===undefined)return el('small','已交给 AI 决定','input-choice-selected');
  if(item.kind==='storyboard-template'){
    const option=options.find(option=>option.value===selected)||{value:selected,label:decision.text};
    return selectionHistory({title:'已确认分镜模板',options:[option],selected,auto});
  }
  return selectionHistory({title,options,selected,auto});
}

function inlineArtifactEdit(line,label,build){
  const panel=el('div',undefined,'inline-artifact-editor');
  const draft=cardDraft(line,{});
  const edit=btn(label,()=>{
    draft.open=true;mount();
    panel.querySelector('textarea,input')?.focus({preventScroll:true});
  });
  function close(){
    draft.open=false;
    delete draft.text;delete draft.edits;
  }
  function mount(){
    panel.replaceChildren();
    edit.hidden=!!draft.open;
    if(draft.open)panel.append(build(draft,btn('取消',()=>{
      close();mount();edit.focus({preventScroll:true});
    }),close));
  }
  mount();
  return {edit,panel};
}

function editInComposer(action,source,sourceLabel){
  const draft=composerDraft();
  delete draft.scope;
  Object.assign(draft,{action,source,sourceLabel});
  draw();$('composer-host').querySelector('textarea')?.focus();
}

function captionReview(voice,cues){
  const details=el('details',undefined,'chat-result'), list=el('ol',undefined,'cues caption-follow-list');
  const sound=voice?audio({url:'/media/'+encodeURIComponent(voice)}):null;
  const preview=sound?el('p',undefined,'playing-caption'):null;
  const entries=[];
  list.setAttribute('aria-label','字幕列表');
  details.open=!!sound;
  details.append(el('summary','查看 '+cues.length+' 条字幕'));
  for(const cue of cues){
    const row=el('li',undefined,'caption-follow-row');
    const line=sound?btn(undefined,()=>playCaption(cue.start),'caption-follow-line'):el('div',undefined,'caption-follow-line');
    line.append(el('small','第 '+(entries.length+1)+' 条 · '+toTime(cue.start)+' – '+toTime(cue.end)),el('span',cue.text));
    row.append(line);list.append(row);entries.push({row,read:()=>cue});
  }
  details.append(list);
  const playCaption=followCaptions(sound,list,preview,entries);
  const review=el('div',undefined,'caption-review');
  review.append(...[sound,preview,details].filter(Boolean));
  if(space.can_edit)review.append(el('small','在对话框里输入条号或原文即可修改，例如「合并第 2 条和第 3 条字幕」。'));
  return review;
}
function storyboardResult(shots){
  const list=el('ol',undefined,'chat-result');
  for(const shot of shots){
    const row=el('li');
    row.append(el('strong',shot.title||'镜头'),typeof shot.start==='number'?el('span',toTime(shot.start)+' – '+toTime(shot.end)):el('span','画面预案'),
      storyboardCopy(shot),el('span',shot.visual));
    if(shot.narrative)row.append(narrativeReview(shot));
    if(shot.relations?.length){
      const details=el('details');
      details.append(el('summary','句间关系与动效'));
      for(const relation of shot.relations)details.append(el('p',relation.from+' → '+relation.to+' · '+relation.effect));
      row.append(details);
    }
    list.append(row);
  }
  return list;
}
function chatArtifact(line){
  const item=line.artifact;
  if(item.kind==='caption-choices'){
    const list=el('div',undefined,'cues');
    item.options.forEach((option,i)=>{
      const label='第 '+(i+1)+' 处';
      const choice=btn(label+' · '+toTime(option.start)+' · '+option.label,
        ()=>sendChat(label,{action:'caption-pick',source:line.id}));
      choice.disabled=!space.can_edit||state.version!==item.version;
      list.append(choice);
    });
    return block('选择修改位置',list);
  }
  const next=(label,action)=>btn(label,()=>sendChat(label,{action,source:line.id}));
  const revise=(label,sourceLabel,action)=>btn(label,()=>editInComposer(action,line.id,sourceLabel));
  const text=()=>el('div',item.script_text,'narration-text');
  if(item.kind==='open-history')return group(btn('打开历史版本',()=>openHistory({},item.query)));
  if(item.kind==='share-team-asset')return group(btn('选择素材与团队',async()=>{
    const selected=item.material_refs?.map(getAsset).find(Boolean);
    if(!selected)return openSpaceAssets();
    const original=state?.messages?.find(row=>row.id===line.reply_to)?.text||'';
    const team=teams.find(row=>original.includes(row.name));
    if(await shareAsset(api,buttonDialog,selected,teams,false,team?.id,folder))report('已提交团队审核');
  }));
  if(clarificationKinds.has(item.kind))return clarificationResult(line);
  if(item.kind==='video-template-source'&&item.choices.length){
    const choices=item.choices.map(({id,name})=>btn(name,()=>sendChat(item.request||'提取视频动效模板',{
      refs:[id],action:'draft-video-template',source:line.id
    })));
    return block('选择参考视频',group(...choices));
  }
  if(item.kind==='requirements')return requirementsCard(line,item);
  if(item.kind==='image-draft'){
    const character=item.category==='image-character';
    const decision=state.messages.findLast(row=>row.artifact?.kind==='image-decision'&&row.artifact.source===line.id)?.artifact;
    const stored=decision?.stored||getAsset(item.asset)?.reusable===true;
    const path='/media/'+encodeURIComponent(item.asset);
    const preview=link('',path,'image-draft-preview');
    preview.target='_blank';preview.rel='noopener';
    preview.setAttribute('aria-label','查看原图 · '+item.title);
    const image=el('img');image.src=studioPath(path);image.alt=item.title;image.loading='lazy';
    preview.append(image);
    const details=el('div',undefined,'image-draft-details');
    details.append(el('strong',item.title),el('small',stored?'已加入资产库':decision?'仅留在对话':'待确认入库','status'));
    const reference=item.reference_title?el('small','人物参考 · '+item.reference_title):null;
    return block(character?'人物候选':'场景候选',preview,details,reference,group(
      stored?null:primary('加入资产库',()=>sendChat('加入资产库',{action:'save-image',source:line.id})),
      stored||decision?null:next('仅留在对话','keep-image'),
      character?revise('用它做场景',item.title,'image-scene'):null));
  }
  if(item.kind==='image-decision')return null;
  if(item.kind==='editable-video')return group(btn('打开可编辑时间线',async()=>{
    if(editorSession)await saveEditor();
    navigateToChatVideo(item);
  }));
  if(item.kind==='motion-draft'){
    const saved=item.asset||state.messages.find(row=>row.artifact?.kind==='motion-saved'&&row.artifact.source===line.id)?.artifact.asset;
    const groups=new Set(item.project.scenes[0].groups.map(group=>group.id));
    for(const {artifact} of state.messages)if(artifact?.motion_source===line.id)groups.add(artifact.motion_group);
    const inVideo=project.scenes.some(scene=>scene.layers.some(layer=>groups.has(layer.group)));
    const canInsert=state.stage==='edit'&&!inVideo;
    const use=inVideo?el('small','已用于本片'):canInsert?btn('应用到视频',()=>insertMotion(line.id,'apply-motion')):
      el('small','视频生成后可应用');
    const preview=canInsert?btn('预览插入',()=>insertMotion(line.id,'insert-motion')):null;
    return block(item.project.name,motionPreview(item.project),group(use,preview,saved?el('small','已在资产库'):null));
  }
  if(item.kind==='motion-saved')return block(item.title,el('small','已存入资产库'));
  if(item.kind==='scene-asset'){
    const newest=state.messages.findLast(row=>row.artifact?.kind==='scene-asset'&&row.artifact.request===item.request);
    if(newest?.id!==line.id)return null;
    const request=state.drafts.roles?.media?.scene_requests?.find(row=>row.id===item.request);
    return request?sceneAssetCard(request):el('small','这份场景申请已随分镜更新。');
  }
  if(item.kind==='video-edit'){
    const stage=makeStage(item.project), scrub=input('','range');
    stage.classList.add('proposal-stage');
    let shown=item.project;
    scrub.min=0;scrub.max=Math.max(duration(item.project),duration(project));scrub.step=.01;
    scrub.value=Math.min(scrub.max,(item.start+item.end)/2);
    scrub.setAttribute('aria-label','预览时间');
    const drawVersion=version=>{
      shown=version;
      stage.style.aspectRatio=shown.ratio.replace(':','/');
      paint(stage,shown,Math.min(Number(scrub.value),Math.max(0,duration(shown)-.001)),id=>studioPath('/media/'+id));
    };
    let mainPreview=false;
    const previewEditor=()=>editorMessage('studio-chat-preview',{project:shown===item.project?shown:null,time:Number(scrub.value)});
    scrub.oninput=()=>{drawVersion(shown);if(mainPreview)previewEditor();};
    drawVersion(item.project);
    const summary=el('ul',undefined,'chat-result');
    for(const change of item.summary)summary.append(el('li',change));
    return block('视频修改提案',el('small',toTime(item.start)+' – '+toTime(item.end)),stage,scrub,summary,group(
      btn('当前工程',()=>{drawVersion(project);mainPreview=false;previewEditor();}),
      btn(editorSession?'在主画面预览':'提案预览',()=>{drawVersion(item.project);mainPreview=editorSession;previewEditor();}),
      revise('继续修改提案','这份修改提案','edit-video'),
      next('应用这项修改','apply-edit')));
  }
  if(item.kind==='applied-edit'){
    const latest=state.messages.findLast(row=>row.artifact?.kind==='applied-edit')?.id===line.id;
    const direction=latest&&state.last_edit?.direction;
    const frame=latest&&item.visual?makeStage(project):null;
    if(frame){
      frame.classList.add('proposal-stage','visual-edit-preview');
      frame.setAttribute('aria-label',item.visual.label+' · 修改结果');
      paint(frame,project,Math.max(0,Math.min(item.visual.at,duration(project)-.001)),id=>studioPath('/media/'+id));
    }
    const immediate=editorSession&&item.visual;
    return block(immediate?'已应用到画面':'时间线已更新',frame,group(direction?next(direction==='undo-edit'?'撤销上次修改':'重做上次修改',direction):null,
      immediate?null:next('渲染新版预览','render-video'),link('打开时间线',editorURL())));
  }
  if(item.kind==='template-draft'){
    if(item.project.ppt_style){
      const lastUse=state.messages?.findLast(m=>m.source===line.id&&m.ppt_options);
      const draft=cardDraft(line,{options:{...(lastUse?.ppt_options||item.project.ppt_style)}});
      const apply=state.stage==='edit'?null:opts=>sendChat('采用这套 PPT 版式',{action:'select-template',source:line.id,ppt_options:opts});
      const save=btn('存入模板库',()=>sendChat('存入模板库',{action:'save-template',source:line.id,ppt_options:{...draft.options}}));
      return block('PPT 动效模板预览',pptStylePanel(item.project,draft,apply,[revise('调整模板','这份模板','edit-template'),save],item.ppt_checks));
    }
    const actions=group(revise('调整模板','这份模板','edit-template'),next('存入模板库','save-template'));
    if(item.animated){
      const plan=item.motion_plan?.length?el('details',undefined,'chat-result'):null;
      if(plan){
        const list=el('ol');
        for(const shot of item.motion_plan)list.append(el('li',[...new Set([shot.title,shot.relation,shot.component].filter(Boolean))].join(' · ')));
        plan.append(el('summary','查看每镜关系与动效'),list);
      }
      return block('动效模板预览',motionPlayer(item.project).element,plan,actions);
    }
    const stage=makeStage(item.project);
    stage.dataset.templatePreview='true';
    stage.classList.add('proposal-stage');
    const first=item.project.scenes[0];
    paint(stage,item.project,shotStart(item.project,first)+first.duration/2,id=>studioPath('/media/'+id));
    return block('模板预览',stage,actions);
  }
  if(item.kind==='template-saved')return block('已存入模板库',el('p',item.title),btn('套用模板',()=>applyLibraryTemplate(item)));
  if(item.kind==='source-material'&&(item.reference_text||item.material_refs?.some(id=>getAsset(id)?.kind==='文档'))){
    const actions=group(next('根据资料写口播稿','script'),next('根据资料写分镜','storyboard'),next('用这些资料制作视频','video'));
    if(!item.reference_text)return actions;
    const material=el('details',undefined,'chat-result');
    material.append(el('summary','查看参考资料'),el('div',item.reference_text,'narration-text'));
    return block('参考资料',material,actions);
  }
  if(item.kind==='script'){
    const editor=space.can_edit?inlineArtifactEdit(line,'修改稿件',(draft,cancel,done)=>{
      const form=el('div',undefined,'inline-edit-fields');
      const value=textarea(draft.text??item.script_text,7);value.maxLength=7000;
      const save=primary('保存稿件',()=>sendChat(value.value,{action:'save-script',source:line.id,onSaved:done}));
      function update(){
        draft.text=value.value;
        save.disabled=!value.value.trim()||value.value.trim()===item.script_text;
      }
      value.oninput=update;update();
      form.append(field('编辑口播正文',value),group(cancel,save));
      return form;
    }):null;
    return block('口播稿',text(),editor?.panel,group(editor?.edit,next('用这份稿配音','speech'),
      next('配音并生成字幕','speech-captions'),revise('用对话改稿','这份口播稿','script'),
      next('用这份稿写分镜','storyboard'),next('用这份稿制作视频','video')));
  }
  if(item.kind==='speech'){
    const voice={url:'/media/'+encodeURIComponent(item.asset)};
    return block('配音稿与试听',narrationReview(voice,item.script_text||''),
      group(downloadAsset('下载配音',item.asset,'配音.mp3'),revise('调整语速','这条配音','voice-speed'),
        next('给这段配音生成字幕','captions'),state.stage==='edit'?next('用这条配音替换当前旁白','edit-video'):
          next('用这段配音制作视频','video')));
  }
  if(item.kind==='captions'){
    const editor=space.can_edit&&item.voice?inlineArtifactEdit(line,'修改字幕',(draft,cancel,done)=>{
      const form=el('div',undefined,'inline-edit-fields'), list=el('div',undefined,'cues');
      list.setAttribute('aria-label','编辑字幕列表');
      draft.edits??=new Map();
      const save=primary('保存字幕',()=>sendChat(manualEdits['save-captions'],{
        action:'save-captions',source:line.id,cue_edits:[...draft.edits.values()],onSaved:done}));
      save.disabled=!draft.edits.size;
      item.timing.cues.forEach((original,index)=>{
        const {row,read}=captionFields(draft.edits.get(index)||original,'第 '+(index+1)+' 句字幕');
        function update(){
          const edit={index,...read()};
          if(edit.start===original.start&&edit.end===original.end&&edit.text===original.text)draft.edits.delete(index);
          else draft.edits.set(index,edit);
          save.disabled=!draft.edits.size;
        }
        row.addEventListener('input',update);
        list.append(row);
      });
      form.append(list,group(cancel,save));
      return form;
    }):null;
    return block('字幕',captionReview(item.voice,item.timing.cues),editor?.panel,group(downloadAsset('下载 SRT',item.asset,'字幕.srt'),
      revise('用对话改字幕','这份字幕','edit-captions'),editor?.edit,
      next('按讲解逻辑生成分镜','storyboard')));
  }
  if(item.kind==='storyboard'){
    return block('分镜',storyboardResult(item.shots),group(revise('修改分镜','这份分镜','storyboard'),next('用这份分镜制作视频','video')));
  }
  if(item.kind==='video'){
    const slot=el('div',undefined,'chat-video');slot.dataset.job=item.job||'';
    if(item.job)slot.append(item.job===state.preview?previewCard():olderPreview(item));
    else slot.append(block('视频工程',group(link('打开时间线',editorURL()),next('重新渲染视频','render-video'))));
    return slot;
  }
  return el('div');
}
function olderPreview(item){
  const status=videoJobs.get(item.job);
  const timeline=link('打开时间线','/editor?project='+encodeURIComponent(item.project));
  if(status&&['queued','running'].includes(status.status))return renderProgressCard(status,timeline);
  if(!status||status.status!=='done')return block('视频预览',
    el('p',status?.error||'正在检查视频'),timeline);
  const player=VideoPreview({src:studioPath('/preview/'+item.job+'.mp4'),poster:studioPath('/preview/'+item.job+'.jpg'),
    preload:'none'});
  return block('视频预览',player,group(link('下载 MP4',status.video),timeline));
}
async function loadOlderVideos(){
  const target=video;
  const items=(state?.messages||[]).flatMap(line=>line.artifact?.kind==='video'?[line.artifact]:[]);
  for(const item of items.filter(row=>row.job&&row.job!==state.preview&&!videoJobs.has(row.job))){
    const status=await api('export/'+item.job).catch(error=>({status:'failed',error:error.message}));
    videoJobs.set(item.job,status);
    if(target===video&&view==='chat')for(const slot of document.querySelectorAll('.chat-video')){
      if(slot.dataset.job===item.job)slot.replaceChildren(olderPreview(item));
    }
  }
}
function scriptCard(){
  const draft=state.drafts.script;
  if(!draft)return block('口播稿',el('p','在下方发消息或上传文稿。'));
  const text=textarea(draft.text,Math.min(15,Math.max(5,draft.text.split('\n').length+2)));
  text.maxLength=7000;
  if(state.guided_course){
    const original=draft.text;
    const edit=cardDraft({id:'course-script'},{original,text:original});
    if(edit.original!==original)Object.assign(edit,{original,text:original});
    text.value=edit.text;
    const save=btn('保存草稿',()=>advance('save',{text:text.value}));
    const approve=primary('确认口播稿',()=>advance('approve',{text:text.value}));
    function update(){
      edit.text=text.value;
      save.disabled=!text.value.trim()||text.value.trim()===original;
      approve.disabled=!text.value.trim();
    }
    text.addEventListener('input',update);update();
    return block('口播稿',draft.source?el('small','引用依据 '+draft.source):null,
      draft.ppt_sections?el('p','逐页讲解 · 共 '+draft.ppt_sections.length+' 个可见页。每段对应一页，编辑时请用空行分隔。','caption-note'):null,
      draft.provider==='local'?el('p','已按现有资料整理，请检查正文。','caption-note'):null,
      field('朗读正文',text),group(save,approve));
  }
  const approve=primary('确认口播并配音',()=>advance('approve',{text:text.value},
    ()=>providers.tts&&{action:'synthesize',reuse:true}));
  return block('口播稿',el('div','待确认 · '+(draft.provider==='local'?'本地资料整理':draft.provider),'status'),
    draft.source?el('small','引用依据 '+draft.source):null,field('朗读正文',text),
    group(btn('在对话中改稿',()=>$('composer-host').querySelector('textarea')?.focus()),approve));
}
function narrationPlayback(voice,hint='可上传已有配音。'){
  const player=voice?audio(voice):null;
  const preview=el('p',undefined,'playing-caption');preview.hidden=true;
  const pane=el('section',undefined,'narration-pane');
  pane.append(el('h3','试听配音'),player||el('p',hint),preview);
  return {pane,player,preview};
}
function narrationReview(voice,exact,hint){
  const {pane}=narrationPlayback(voice,hint);
  const text=exact??(state.drafts.audio?.script_text||state.approvals?.script?.value?.text||state.drafts.script?.text);
  const script=el('div',text||'口播稿待确认','narration-text');
  script.setAttribute('role','region');script.setAttribute('aria-label','配音稿正文');script.tabIndex=0;
  const reading=el('section',undefined,'narration-pane');
  reading.append(el('h3','配音稿'),script);
  const review=el('div',undefined,'narration-review');review.append(pane,reading);
  return review;
}

function hasCourseVoices(){
  return state.guided_course&&providers.tts&&voiceOptions.length>0;
}

function courseVoiceDraft(){
  const draft=cardDraft({id:'course-audio'},{});
  if(draft.version!==state.version)Object.assign(draft,{version:state.version,
    selected:state.drafts.audio?.voice_id,open:!state.drafts.audio?.asset});
  return draft;
}

function courseVoiceCard(){
  const draft=courseVoiceDraft();
  const cancel=btn('取消',()=>{draft.open=false;draw();},'question-secondary');
  const synthesize=data=>{stopVoiceSample();return advance('synthesize',{...data,reuse:true});};
  return voicePicker(voiceOptions,draft,{cancel,
    onConfirm:option=>synthesize({voice:option.value}),onDecide:()=>synthesize({auto:true})});
}

function audioCard(){
  const candidate=getAsset(state.drafts.audio?.asset);
  const options=media('音频');
  const guide=state.guided_course;
  const planned=guide?.template_confirmed!==undefined;
  const reference=planned?guide.sources.audio:guide&&state.refs.find(id=>getAsset(id)?.kind==='音频');
  const existing=select([['','选择已有音频'],...options.map(item=>[item.id,item.title])],candidate?.id||reference);
  const approve=primary('确认配音并生成字幕',async()=>{
    const subtitle=!planned&&guide&&state.refs.find(id=>getAsset(id)?.kind==='字幕');
    const timing=subtitle?{asset:subtitle}:planned&&guide.sources.captions?{mode:'script'}:{};
    return advance('approve',{},updated=>(providers.asr||updated.drafts.audio?.script_text||subtitle)&&{action:'draft',...timing});
  });approve.disabled=!candidate;
  const voiceDraft=hasCourseVoices()?courseVoiceDraft():null;
  const synth=voiceDraft?(voiceDraft.open?null:btn(candidate?'更换音色':'选择音色',()=>{
    voiceDraft.open=true;draw();
    $('clarification-host').querySelector('.input-choice-button')?.focus({preventScroll:true});
  })):providers.tts?btn(candidate?'重新配音':'生成配音',()=>advance('synthesize')):null;
  const hint=voiceDraft?.open?'选择音色后点「下一步」。':providers.tts?'可以生成配音或上传已有音频。':undefined;
  const choose=btn('试听所选',()=>advance('attach',{asset:existing.value}));
  choose.disabled=!existing.value;
  existing.onchange=()=>{choose.disabled=!existing.value;};
  return block('配音稿与试听',narrationReview(candidate,undefined,hint),
    group(synth,btn('上传配音',()=>chooseUpload(items=>{
      const item=items.find(file=>file.kind==='音频');if(item)return advance('attach',{asset:item.id});
    }))),
    field('本项目音频',existing),group(choose,approve));
}
function toTime(value){const ms=Math.round(value*1000);return new Date(ms).toISOString().slice(ms>=3600000?11:14,23);}

function followCaptions(player,list,preview,entries){
  if(!player)return ()=>{};
  let active, audition, animation, followed;
  preview.hidden=false;
  list.tabIndex=0;
  const columns=list.querySelector('.timing-cue-columns');
  function contains(entry,time){
    if(!entry)return false;
    const cue=entry.read();
    return cue.start<=time&&time<cue.end;
  }
  function reveal(row){
    if(!list.clientHeight)return false;
    const focus=document.activeElement;
    if(list.contains(focus)&&focus.matches('input,textarea'))return false;
    const box=list.getBoundingClientRect(), bounds=row.getBoundingClientRect();
    const top=bounds.top-box.top-(columns?.offsetHeight||0);
    const bottom=bounds.bottom-box.top-list.clientHeight;
    if(top<0)list.scrollTop+=top;
    else if(bottom>0)list.scrollTop+=bottom;
    return true;
  }
  function update(){
    const time=player.currentTime;
    if(audition&&time>=audition.end){
      audition=undefined;
      player.pause();
    }
    const current=contains(active,time)?active:entries.find(entry=>contains(entry,time));
    if(current!==active){
      active?.row.classList.remove('current-cue');
      active?.row.removeAttribute('aria-current');
      if(current){
        current.row.classList.add('current-cue');
        current.row.setAttribute('aria-current','true');
      }
      active=current;
    }
    const playing=!player.paused&&!player.ended&&!player.seeking&&player.readyState>=HTMLMediaElement.HAVE_FUTURE_DATA;
    if(!playing)followed=undefined;
    else if(current&&current!==followed&&reveal(current.row))followed=current;
    const text=current?.read().text||'';
    if(preview.textContent!==text)preview.textContent=text;
  }
  function clock(){
    if(!player.isConnected)return;
    update();
    if(!player.paused&&!player.ended)animation=requestAnimationFrame(clock);
  }
  player.addEventListener('play',()=>{
    cancelAnimationFrame(animation);
    animation=requestAnimationFrame(clock);
  });
  player.addEventListener('seeking',()=>{
    if(audition&&(player.currentTime<audition.start||player.currentTime>=audition.end))audition=undefined;
    update();
  });
  for(const name of ['timeupdate','seeked','loadedmetadata','ended'])player.addEventListener(name,update);
  player.addEventListener('pause',()=>{cancelAnimationFrame(animation);update();});
  list.addEventListener('input',update);
  list.closest('details')?.addEventListener('toggle',()=>{followed=undefined;update();});
  return async (start,end)=>{
    audition=end===undefined?undefined:{start,end};
    player.currentTime=start;
    update();
    await player.play();
  };
}

function shotSettings(){
  return state.ppt_binding?.mode==='pages'?{}:{shot_granularity:'logic'};
}

function timingCard(){
  const draft=state.drafts.timing, voice=getAsset(state.drafts.audio?.asset);
  const {pane,player,preview}=narrationPlayback(voice);
  if(voice?.seconds>courseSectionLimit){
    pane.append(el('p',`配音时长 ${videoLength(voice.seconds)}，将按镜头自动分节，保留完整配音和字幕时间。`,'caption-note'));
  }
  const subs=select([['','选择已校准字幕'],...media('字幕').map(item=>[item.id,item.title])]);
  const useSrt=btn('使用所选 SRT',()=>advance('draft',{asset:subs.value}));
  useSrt.disabled=!subs.value;
  subs.onchange=()=>{useSrt.disabled=!subs.value;};
  const actions=group(btn('导入 SRT',()=>chooseUpload(items=>{
    const item=items.find(file=>file.kind==='字幕');if(item)return advance('draft',{asset:item.id});
  })),useSrt);
  if(providers.asr)actions.append(btn('按配音稿生成',()=>advance('draft',{mode:'script'})));
  const sources=el('details',undefined,'caption-sources');
  sources.append(el('summary','其他字幕来源'),field('已校准字幕',subs),actions);
  const usableTranscript=!!(state.drafts.audio?.script_text||state.drafts.script?.text);
  const needsText=!!(state.guided_course&&!providers.asr&&!usableTranscript);
  const generate=needsText?null:draft?btn('重新生成字幕',()=>advance('draft')):primary('生成字幕',()=>advance('draft'));
  const support=needsText&&!draft?DynamicForm({title:'补充配音稿',
    fields:[{name:'script_text',label:'这段配音的口播正文',type:'textarea',required:true,maxLength:7000}],
    values:cardDraft({id:'course-transcript'},{}),onSubmit:values=>advance('draft',values),
    onError:error=>report(error.message),disabled:!space.can_edit,submitLabel:'按这份稿生成字幕'}):null;
  if(generate)pane.append(group(generate));
  pane.append(sources);
  const review=el('div',undefined,draft?'timing-review':'');
  review.append(pane);
  const pages=state.ppt_binding?.mode==='pages';
  const card=block(pages?'字幕校时与翻页':'字幕校时',review,support);card.classList.add('timing-card');
  if(!draft)return card;
  if(draft.source==='script')pane.append(el('p','已按音频停顿初步对齐，可逐句试听。','caption-note'));
  const list=el('div',undefined,'cues'), fields=[];
  const original=state.guided_course?JSON.stringify([draft.cues,draft.cuts]):null;
  const edit=original?cardDraft({id:'course-timing'},{original,values:new Map(),cuts:draft.cuts.join('，')}):null;
  if(edit&&edit.original!==original)Object.assign(edit,{original,values:new Map(),cuts:draft.cuts.join('，')});
  list.setAttribute('aria-label','字幕校时列表');
  const columns=el('div',undefined,'timing-cue-columns');
  columns.setAttribute('aria-hidden','true');
  for(const label of ['入点','出点','字幕'])columns.append(el('span',label));
  list.append(columns);
  draft.cues.forEach((cue,index)=>{
    const {row,start,end,text,read}=captionFields(edit?.values.get(index)||cue);
    if(edit)row.addEventListener('input',()=>edit.values.set(index,{start:start.value,end:end.value,text:text.value}));
    fields.push({row,read});
    const audition=btn('▷',async()=>{
      if(!player)return;
      const {start,end}=read();
      if(!(start>=0&&end>start&&end<=draft.duration+.05))throw Error('请填写有效的字幕入点和出点');
      await playCaption(start,end);
    },'caption-audition');
    audition.setAttribute('aria-label','试听本句');
    audition.title='试听本句';audition.disabled=!player;
    row.append(audition);
    list.append(row);
  });
  const playCaption=followCaptions(player,list,preview,fields);
  const cuts=input(edit?.cuts??draft.cuts.join('，'));
  if(edit)cuts.oninput=()=>{edit.cuts=cuts.value;};
  if(draft.warnings?.length){
    const issues=el('details',undefined,'caption-sources');issues.append(el('summary','核对字幕差异'));
    for(const row of draft.warnings)issues.append(el('p','定稿「'+row.expected+'」 · 字幕「'+row.caption+'」'));
    pane.append(issues);
  }
  const cuePane=el('section',undefined,'narration-pane timing-cues-pane');
  cuePane.append(el('h3','逐行字幕'),list);review.append(cuePane);
  const values=()=>({cues:fields.map(({read})=>read()),...shotSettings(),
    ...(pages?{cuts:cuts.value.split(/[,，\s]+/).filter(Boolean).map(Number)}:{})});
  const save=state.guided_course?btn('保存字幕草稿',()=>advance('save',values())):null;
  card.append(pages?field('翻页时间（秒，每页之间保留一个切点）',cuts):
    el('p','分镜按讲解内容划分，字幕时间用于同步画面和配音。','caption-note'),
    group(space.can_edit?btn('用对话改字幕',()=>editInComposer('edit-captions')):null,save,
    primary(pages?'确认字幕和翻页时间':'确认字幕时间',()=>advance('approve',values(),draftBoardIfReady))));
  return card;
}
const storyRelationTypes=[['sequence','先后'],['cause','因果'],['condition','条件分支'],['prerequisite','必要条件'],
  ['containment','包含'],['input','输入产出'],['contrast','对比'],['parallel','并列'],['example','举例']];
const screenTypes={illustration:'插画',diagram:'图解',screenshot:'真实界面截图',character:'角色动画',data:'数据图表',text:'文字'};

function canMarkScreenshot(item){
  return item.kind==='图片'&&/\.(png|jpe?g|webp)$/i.test(item.suffix||item.title)&&
    item.visual_kind!=='illustration'&&!['AI 生图','对话生图','百炼万相'].includes(item.source);
}
function isScreenshot(item){
  return canMarkScreenshot(item)&&
    ([item.type,item.visual_kind,item.usage].includes('screenshot')||
      [item.title,...(item.tags||[]),...(item.placements||[]).map(place=>place.name)]
        .some(name=>/截图|截屏|屏幕快照|screen[ _-]?(shot|capture)/i.test(name)));
}
function isSoftwareShot(shot){
  return shot.layout==='software'||(shot.kind??shot.shot_spec?.kind)==='software';
}

function storyboardCopy(shot){
  const panel=el('div',undefined,'story-shot-copy');
  if(shot.continuity){
    const {first,last,reason}=shot.continuity;
    panel.append(el('small',`第 ${first}–${last} 镜 · ${reason}`,'caption-note'));
  }
  if(shot.ppt_source_page)panel.append(el('small','原稿第 '+shot.ppt_source_page+' 页','caption-note'));
  if(isSoftwareShot(shot)){
    const id=shot.screenshot_ref||shot.screenshot_asset;
    const name=getAsset(id)?.title;
    panel.append(el('small',id?'真实界面截图'+(name?' · '+name:''):'软件操作演示','caption-note'));
  }else if(shot.directed){
    const label={columns:'柱状图',bars:'条形图',interaction:'人物互动',none:'不出人物'}[shot.directed.kind];
    if(label)panel.append(el('small','按你的要求 · '+label,'caption-note'));
  }else if(Object.hasOwn(screenTypes,shot.screen_type)){
    panel.append(el('small',screenTypes[shot.screen_type],'caption-note'));
  }
  const copy=shot.points?.filter(Boolean).join(' · ')||shot.screen||shot.title;
  panel.append(el('span',copy&&!/^要点\s+\d+$/.test(copy)?copy:shot.keywords?.join(' · ')||'请补充主题词',
    'story-shot-summary'));
  const tags=(shot.keywords||[]).filter(term=>!copy?.includes(term));
  for(const relation of shot.relations||[])if(relation.label&&!tags.includes(relation.label))tags.push(relation.label);
  if(tags.length){
    const keywords=el('div',undefined,'story-keywords');
    keywords.append(...tags.map(word=>el('span',word)));
    panel.append(keywords);
  }
  if(shot.review_note){
    const status=el('small',shot.review_note.includes('本地提取')?'本地提取 · 待核对':'待核对','caption-note');
    status.title=shot.review_note;
    panel.append(status);
  }
  return panel;
}

function storyRelationEditor(shot,saved,onChange){
  let links=(saved||shot.relations||[]).map(link=>({...link}));
  const section=el('details',undefined,'story-relations');
  section.append(el('summary','句间关系与动效'));
  const fields=el('div',undefined,'story-relation-list');
  const add=btn('添加句间关系',()=>{
    links.push({kind:'sequence',from_shot:shot.number,point:1,from:'',to:'',trigger:'',condition:''});
    render();onChange(links);
    fields.lastElementChild?.querySelector('textarea')?.focus();
  });
  function render(){
    fields.replaceChildren();
    for(const link of links){
      const entry=el('div',undefined,'story-relation');
      const remove=btn('移除',()=>{links=links.filter(item=>item!==link);render();onChange(links);},'chip');
      const removeLabel='移除第 '+(links.indexOf(link)+1)+' 条句间关系';
      remove.setAttribute('aria-label',removeLabel);
      const choice=select(storyRelationTypes,link.kind);
      const origin=input(link.from_shot,'number');
      origin.min=1;origin.max=shot.number;
      const points=Array.from({length:6},(_,i)=>[String(i+1),'要点 '+(i+1)]);
      const point=select(points,String(link.point));
      const fromPoint=select([['0','前镜或独立节点'],...points],String(link.from_point||0));
      const controls=[['kind','句间关系',choice],['from_shot','前句所在镜头',origin],
        ['from','前句原文',textarea(link.from,2)],['to','后句原文',textarea(link.to,2)],
        ['source_label','来源节点短词',input(link.source_label||'')],['from_point','来源要点',fromPoint],
        ['point','强调哪项画面要点',point],['trigger','旁白中的触发词',input(link.trigger)],
        ['condition','条件标签',input(link.condition||'')]];
      const condition=field(controls.at(-1)[1],controls.at(-1)[2]);
      const note=el('p',link.effect?'动效 · '+link.effect+
        (link.at==null?' · 待校时':' · '+toTime(link.at)+(link.basis==='estimated'?'（估算）':'')):'','caption-note');
      note.hidden=!note.textContent;
      function showCondition(){condition.hidden=choice.value!=='condition';}
      for(const [key,label,control] of controls){
        control.disabled=!space.can_edit;
        const update=()=>{
          const value=['point','from_shot','from_point'].includes(key)?Number(control.value):control.value;
          link[key]=value;
          if(key==='from_shot'&&value!==shot.number){link.from_point=0;fromPoint.value='0';}
          delete link.at;delete link.effect;delete link.label;
          note.textContent='确认后重新定位触发时间';note.hidden=false;
          showCondition();onChange(links);
        };
        control.addEventListener('input',update);
        entry.append(key==='condition'?condition:field(label,control));
      }
      showCondition();
      entry.append(note);
      if(space.can_edit)entry.append(remove);
      fields.append(entry);
    }
    add.hidden=!space.can_edit||links.length>=8;
  }
  section.append(fields,add);
  render();
  return {section,read:()=>links.map(link=>({...link}))};
}

function narrativeReview(shot,open=false){
  const beats=shot.narrative.actions, cast=shot.narrative_cast||[];
  const details=el('details',undefined,'story-performance');
  details.open=open;
  const roles=new Set(beats.flatMap(beat=>[beat.actor,beat.target]).filter(Boolean));
  details.append(el('summary',[shot.narrative.location,`${beats.length} 个叙事动作`,`${roles.size} 个角色`].filter(Boolean).join(' · ')));
  const actions=el('ol',undefined,'story-action-list');
  const labels={approach:'走近',observe:'观察',point:'指向',nod:'点头',offer:'递交',receive:'接取',greet:'招呼',react:'回应',
    think:'思考',write:'书写',type:'输入',choose:'选择',reject:'摇头',
    inspect:'查看',present:'展示',curious:'好奇',focused:'专注',smile:'微笑',affirm:'确认',surprised:'惊讶',neutral:'平静',
    highlight:'聚焦',spark:'星光',trace:'描边',pulse:'波纹',check:'确认标记',calm:'舒缓',snappy:'利落'};
  for(const [i,beat] of beats.entries()){
    const item=el('li');
    const action=el('details',undefined,'story-action');
    action.append(el('summary',beat.event),el('small',[beat.actor,beat.target?`给 ${beat.target}`:null,
      `「${beat.quote}」`].filter(Boolean).join(' · ')));
    if(beat.staging)action.append(el('p',beat.staging));
    if(beat.focus||beat.feedback)action.append(el('small',[beat.focus?`看 ${beat.focus}`:'',beat.feedback].filter(Boolean).join(' → ')));
    for(const actor of cast){
      const performance=actor.performance?.beats.find(move=>move.event===i+1);
      if(!performance)continue;
      const behavior=[labels[performance.action],labels[performance.face],labels[performance.effect]].filter(Boolean).join(' · ');
      action.append(el('small',[actor.role===actor.name?actor.name:`${actor.role}（${actor.name}）`,behavior].filter(Boolean).join(' · ')));
    }
    item.append(action);
    actions.append(item);
  }
  if(cast.length){
    const names=el('div',undefined,'story-cast-profiles');
    for(const actor of cast)names.append(el('small',[actor.name,actor.personality,labels[actor.performance?.tempo]].filter(Boolean).join(' · ')));
    details.append(names);
  }
  details.append(actions);
  return details;
}

function storyShotFields(shot,saved,onInput){
  const panel=el('div',undefined,'story-shot-editor');
  const deck=state.guided_course?.template_project;
  const page=shot.ppt_source_page&&deck?.scenes.find(s=>s.ppt_page?.number===shot.ppt_source_page);
  if(page){
    if(state.ppt_binding?.mode==='pages'){
      panel.append(pptReference(deck,page),el('small','保留这一页的图文和版式，进入时间线后可逐层编辑。'));
      if(shot.spoken)panel.append(el('p',shot.spoken,'story-shot-narration'));
      addShotAudio(panel,shot);
      return panel;
    }
    const view=el('details',undefined,'ppt-review');
    view.append(el('summary','对照 PPT 原稿第 '+shot.ppt_source_page+' 页'));
    view.ontoggle=()=>{
      if(view.open&&!view.querySelector('.motion-preview')){
        const inspect=el('div',undefined,'ppt-inspect');
        inspect.append(pptReference(deck,page));
        view.append(inspect);
      }
    };
    panel.append(view);
  }
  const layout=select([['focus','要点'],['flow','流程'],['cause','因果'],['cycle','循环'],['timeline','时间里程碑'],
    ['compare','对比'],['hierarchy','层级'],['containment','包含层级'],['transfer','输入产出'],['parallel','并列维度'],
    ['relations','逻辑关系'],['list','列表'],['software','软件操作']],shot.layout);
  const kind=select([['','按内容识别'],['concept','概念讲解'],['data','数据对比'],['process','流程'],
    ['software','软件操作'],['character','角色场景']],shot.shot_spec?.kind);
  const boxes=shot.highlight_box;
  const screenshot=select([['','自动匹配项目截图'],...media('图片').filter(isScreenshot).map(item=>[item.id,item.title])],
    shot.screenshot_ref);
  const coords=input(boxes?['x','y','w','h'].map(key=>boxes[key]).join(', '):'');
  coords.placeholder='例如 0.12, 0.34, 0.28, 0.16';
  const phrase=input(boxes?.trigger);
  phrase.placeholder='输入旁白里的原词';
  const screenshotFields=[
    ['screenshot_ref','界面截图',screenshot],['screenshotCoords','高亮框（左、上、宽、高，0–1）',coords],
    ['screenshotPhrase','高亮触发词',phrase],
  ];
  const basic=[
    ['title','主题',input(shot.title)],['screen','画面文案',textarea(shot.screen,2)],
    ['visual','画面动作',textarea(shot.visual,2)],
    ['keywords','必留关键词（每行一项）',textarea((shot.keywords||[]).join('\n'),2)],
  ];
  const advanced=[
    ['kind','镜头类型',kind],['role','人物角色',input(shot.role)],['trigger','触发词',input(shot.trigger)],['layout','主体版式',layout],
    ['root','层级图的上位概念',input(shot.root)],['points','图解要点（每行一项，最多六项）',textarea((shot.points||[]).join('\n'),3)],
    ['point_triggers','要点的旁白触发词（每行一项）',textarea((shot.point_triggers||[]).join('\n'),3)],
  ];
  const details=el('details'), extra=el('div',undefined,'story-shot-advanced');
  details.append(el('summary','版式、素材与触发词'),extra);
  if(shot.narrative)panel.append(narrativeReview(shot,true));
  else if(shot.role||shot.interaction||shot.performance){
    const names={enter:'进店',order:'点单',receive:'递杯',approach:'走近',observe:'观察',point:'指向',nod:'点头',offer:'递交',
      think:'思考',write:'书写',type:'输入',choose:'选择',reject:'摇头',
      greet:'招呼',react:'回应',inspect:'查看',present:'展示',highlight:'柔光聚焦',spark:'星光反馈',trace:'描边提示',
      calm:'舒缓',neutral:'自然',snappy:'利落'};
    const performance=shot.performance||{};
    const planned=el('section',undefined,'story-performance');
    planned.append(el('strong',[shot.role,names[performance.tempo]].filter(Boolean).join(' · ')||'角色动作'));
    const beats=shot.interaction?.actions||[];
    for(const beat of beats)planned.append(el('small',`${names[beat.action]||beat.action} · 「${beat.quote}」`));
    for(const beat of performance.beats||[]){
      const behavior=[beats.length?null:names[beat.action],names[beat.effect]].filter(Boolean).join(' · ');
      if(behavior)planned.append(el('small',`${behavior} · 「${beat.quote}」`));
    }
    panel.append(planned);
  }
  const screenshotControls=[];
  for(const [container,fields] of [[panel,basic],[extra,[...advanced,...screenshotFields]]]){
    for(const [key,label,control] of fields){
      if(saved&&saved[key]!==undefined)control.value=saved[key];
      if(!space.can_edit){
        if(control.tagName==='SELECT')control.disabled=true;
        else control.readOnly=true;
      }
      const setting=field(label,control);
      if(screenshotFields.some(([name])=>name===key))screenshotControls.push(setting);
      container.append(setting);
    }
  }
  if(shot.spoken)panel.append(el('p',shot.spoken,'story-shot-narration'));
  if(shot.review_note)panel.append(el('p',shot.review_note,'caption-note'));
  const relations=storyRelationEditor(shot,saved?.relations,()=>update());
  if(relations.read().length)relations.section.open=true;
  panel.append(relations.section);
  addShotAudio(panel,shot);
  panel.append(details);
  function showScreenshotFields(){
    const enabled=layout.value==='software'||kind.value==='software';
    for(const control of screenshotControls)control.hidden=!enabled;
  }
  showScreenshotFields();
  function update(){
    showScreenshotFields();
    onInput({...Object.fromEntries([...basic,...advanced,...screenshotFields].map(([key,,control])=>[key,control.value])),
      relations:relations.read()});
  }
  panel.oninput=update;
  return panel;
}
function addShotAudio(panel,shot){
  const voice=getAsset(state.drafts.audio?.asset);
  if(voice){
    const player=audio(voice);
    player.controls=false;player.hidden=true;
    player.addEventListener('timeupdate',()=>{
      if(!player.isConnected||player.currentTime>=shot.end)player.pause();
    });
    panel.append(group(btn('试听本镜旁白',()=>{
      player.currentTime=shot.start;
      return player.play();
    })),player);
  }
}
function storyCard(){
  const draft=state.drafts.storyboard;
  if(!draft)return block('文字分镜',
    primary('生成文字分镜',()=>advance('draft',shotSettings())));
  const original=JSON.stringify(draft.shots);
  const edit=cardDraft({id:'course-storyboard'},{original,values:new Map(),open:null});
  if(edit.original!==original){
    const previous=JSON.parse(edit.original);
    const unchanged=index=>JSON.stringify(previous[index])===JSON.stringify(draft.shots[index]);
    edit.values=new Map([...edit.values].filter(([index])=>unchanged(index)));
    if(edit.open!=null&&!unchanged(edit.open))edit.open=null;
    edit.original=original;
  }

  const heading=el('div',undefined,'between');
  const duration=draft.shots.at(-1)?.end||0;
  heading.append(el('h2','确认分镜方案'),el('small','共 '+draft.shots.length+' 镜 · 约 '+Math.round(duration)+' 秒'));
  const reviewCount=draft.shots.filter(shot=>shot.review_note).length;
  const viewport=el('div',undefined,'storyboard-scroll');viewport.tabIndex=0;
  const table=el('table');table.setAttribute('aria-label','分镜方案');
  const headers=table.createTHead().insertRow();
  for(const label of ['镜头','时间','画面文案','旁白']){
    const header=el('th',label);header.scope='col';headers.append(header);
  }
  const body=table.createTBody(),expanded=el('tr',undefined,'story-shot-detail');
  const cell=expanded.insertCell();cell.colSpan=4;cell.id='story-shot-'+newId();
  let active;
  for(const [i,shot] of draft.shots.entries()){
    const row=body.insertRow();
    const toggle=btn('第 '+(i+1)+' 镜',()=>{
      cell.querySelector('audio')?.pause();
      expanded.remove();
      active?.setAttribute('aria-expanded','false');
      active?.removeAttribute('aria-controls');
      if(active===toggle){
        active=null;edit.open=null;
      }else showEditor();
    },'story-shot-toggle');
    toggle.setAttribute('aria-expanded','false');
    row.insertCell().append(toggle);
    const time=row.insertCell();time.className='story-shot-time';
    time.append(el('span',toTime(shot.start)),el('span','– '+toTime(shot.end)));
    const screen=row.insertCell();
    function showCopy(){
      const values=edit.values.get(i);
      screen.replaceChildren(storyboardCopy(values?{
        ...shot,...values,keywords:values.keywords.split('\n').filter(Boolean),
      }:shot));
    }
    showCopy();
    row.insertCell().append(el('span',shot.spoken||'—','story-shot-summary'));
    function showEditor(){
      active=toggle;edit.open=i;
      toggle.setAttribute('aria-expanded','true');
      toggle.setAttribute('aria-controls',cell.id);
      cell.replaceChildren(...(shot.review_note?[el('p',shot.review_note,'story-review-note')]:[]),
        storyShotFields({...shot,number:i+1},edit.values.get(i),values=>{
        edit.values.set(i,values);showCopy();
      }));
      row.after(expanded);
      if(viewport.isConnected){
        const offset=cell.getBoundingClientRect().top-viewport.getBoundingClientRect().top;
        if(viewport.clientHeight-offset<Math.min(120,cell.offsetHeight)){
          viewport.scrollTop+=Math.max(0,offset-headers.offsetHeight-row.offsetHeight);
        }
      }
    }
    if(edit.open===i)showEditor();
  }
  viewport.append(table);
  const regenerate=btn('重新生成',async()=>{
    const previous={values:edit.values,open:edit.open};
    Object.assign(edit,{values:new Map(),open:null});
    if(!await advance('draft',shotSettings()))Object.assign(edit,previous);
  });
  const approve=primary('确认分镜并准备素材',()=>advance('approve',{shots:draft.shots.map((shot,index)=>{
    const values=edit.values.get(index);
    if(!values)return shot;
    const {kind,keywords,screenshotCoords,screenshotPhrase,...fields}=values;
    const points=values.points.split('\n').map(text=>text.trim()).filter(Boolean);
    const point_triggers=values.point_triggers.trimEnd().split('\n').map(text=>text.trim());
    const sameContent=values.points===(shot.points||[]).join('\n')&&values.point_triggers===(shot.point_triggers||[]).join('\n');
    const shot_spec=sameContent&&kind===shot.shot_spec?.kind?shot.shot_spec:{kind};
    let highlight_box=null;
    if((fields.layout==='software'||kind==='software')&&screenshotCoords.trim()){
      const coordinates=screenshotCoords.trim().split(/[\s,，、]+/).map(Number);
      const [x,y,w,h]=coordinates;
      highlight_box=coordinates.length===4&&coordinates.every(Number.isFinite)?
        {x,y,w,h,trigger:screenshotPhrase.trim()}:screenshotCoords;
    }
    return {...shot,...fields,points,point_triggers,shot_spec,highlight_box,
      keywords:keywords.split('\n').map(word=>word.trim()).filter(Boolean)};
  })}));
  const repair=reviewCount?btn('补齐待核对',()=>{
    const keep=[...edit.values.keys()];
    if(!draft.shots.some((shot,index)=>shot.review_note&&!edit.values.has(index))) {
      report('待核对镜头已有手动修改，可以继续确认。');
      return;
    }
    return advance('draft',{retry_review:true,keep});
  }):null;
  const card=el('section',undefined,'card storyboard-review');
  card.append(heading);
  if(reviewCount)card.append(el('p',reviewCount+' 镜需要补齐画面内容或核对句间关系。','story-review-note'));
  card.append(viewport,group(repair,regenerate,approve));
  return card;
}
function collectButton(asset){
  const item=getAsset(asset);
  if(item&&!item.library_hidden)return el('small','已收录');
  const target={id:video,folder,asset};
  const collect=btn('加入资产库',async()=>{
    collect.disabled=true;
    try{
      const saved=await api('asset-collect',target);
      if(folder===target.folder)assets=[...assets.filter(item=>item.id!==saved.id),saved];
      collect.replaceWith(el('small','已收录'));
      report('已加入项目资产库');
    }finally{
      collect.disabled=false;
    }
  });
  return collect;
}
function showPlannedAssets(card,plan,readOnly=false){
  if(plan?.ppt_pages){
    card.append(el('p','沿用 PPT 各页的文字、插图和版式，按已确认的时间翻页。'));
    return;
  }
  if(!plan){
    card.append(btn('自动匹配与补图',()=>advance('prepare')));
    return;
  }
  const operationShots=(plan.routes||[]).flatMap((route,index)=>route.source==='operation'?[index+1]:[]);
  const used=new Map();
  const labels={reuse:'复用项目素材',stored:'新生成 · 已入库',video:'新生成 · 本片专用',adopted:'已采用 · 本片场景图'};
  for(const [i,item] of plan.placements.entries()){
    if(!item)continue;
    const key=item.kind==='illustration'?item.row_id:item.asset;
    if(!used.has(key))used.set(key,{...item,shots:[]});
    used.get(key).shots.push(i+1);
  }
  if(used.size){
    const grid=el('div',undefined,'library-grid');
    for(const item of used.values()){
      const tile=el('div',undefined,'shot-card library-item'), image=el('img');
      image.src=studioPath('/media/'+encodeURIComponent(item.asset));image.alt=item.name;image.loading='lazy';
      tile.append(image,el('strong',item.name),el('small',labels[item.status]),
        el('small','镜头 '+item.shots.join('、')));
      if(!readOnly&&space.can_edit&&['video','adopted','stored'].includes(item.status)){
        const illustrate=item.kind==='illustration';
        const command=illustrate?'重新生成第 '+item.shots[0]+' 镜的插画':'重新生成「'+item.name+'」';
        const regenerate=btn('重新生成',()=>sendChat(command,{action:'regenerate-material-image',approval:item.asset}));
        regenerate.disabled=illustrate?!providers.wan_image:!providers.image;
        tile.append(group(regenerate,collectButton(item.asset)));
      }
      grid.append(tile);
    }
    card.append(grid);
  }else if(!operationShots.length&&!plan.failures.length&&!state.generation?.scene_routing){
    card.append(el('p','本片的分镜使用 MG 图解。'));
  }
  if(operationShots.length)card.append(el('p',`第 ${operationShots.join('、')} 镜使用软件操作演示。`,'caption-note'));
  const artIssues=readOnly?[]:Object.entries(state.drafts.roles?.art_failures||{}).map(([name,item])=>name+' · '+item.detail);
  const issues=[plan.planning_error,...plan.failures.map(item=>item.name+' · '+item.detail),...artIssues].filter(Boolean);
  if(issues.length){
    const status=el('div',undefined,'shot-card');status.setAttribute('role','status');
    status.append(...issues.map(message=>el('p',message)));
    if(!readOnly)status.append(group(btn('重新匹配缺少的素材',()=>advance('prepare'))));
    card.append(status);
  }
}
function roleCard(){
  const shots=state.drafts.storyboard.shots;
  const actors=shots.filter(shot=>!isSoftwareShot(shot)&&(!state.generation?.scene_routing||
    shot.screen_type==='character'&&shot.narrative?.actions?.length));
  const castPlans=new Map(actors.flatMap(shot=>(shot.narrative_cast||[]).map(actor=>[actor.role,actor])));
  const wanted=[...new Set([...castPlans.keys(),...actors.filter(shot=>!shot.narrative_cast?.length).map(shot=>shot.role)].filter(Boolean))];
  const plan=state.drafts.roles?.media;
  const fixedTemplate=state.guided_course?.template_confirmed;
  const card=block(fixedTemplate?'确认素材':'素材与模板');
  showPlannedAssets(card,plan);
  for(const request of plan?.scene_requests||[]){
    if(!state.messages?.some(line=>line.artifact?.request===request.id))card.append(sceneAssetCard(request));
  }
  const cast=Object.create(null), roles=el('details');
  const direction=state.drafts.roles?.direction||{}, useLibrary=state.drafts.roles?.use_library!==false;
  roles.open=Object.values(direction).some(d=>d.ask);
  roles.append(el('summary',roles.open?'有多个匹配形象，请选择角色':'人物角色与动作'));
  for(const name of wanted){
    const decision=direction[name], ids=decision?.candidates||[];
    const approved=useLibrary?media('图片').filter(item=>ids.includes(item.id)||item.role_id||item.source==='正式资产库')
      .sort((a,b)=>Number(ids.includes(b.id))-Number(ids.includes(a.id))):[];
    const placement=plan?.placements[shots.findIndex(shot=>shot.role===name&&actors.includes(shot))];
    const match=placement?.reference ? {...placement,asset:placement.reference,name:getAsset(placement.reference)?.title||name} : placement;
    const prior=state.drafts.roles?.cast?.[name];
    const character=castPlans.get(name);
    const options=[['',decision?.ask?'请选择形象':character?'按分镜自动选角':'交给 Studio 自动选择'],
      ...(decision?[['__new__','生成本片专用的分层角色']]:[]),...approved.map(item=>[item.id,item.role_name||item.title])];
    for(const key of ids){
      const rig=getAsset(key);
      if(rig?.kind==='动效')options.push([key,'分层角色 · '+rig.title]);
    }
    if(match&&!approved.some(item=>item.id===match.asset))options.push([match.asset,match.name]);
    const reuse=select(options,prior||(decision?(decision.ask?'':decision.selected||'__new__'):match?.asset));
    const reference=select([['','可选人物参考'],...media('图片').map(item=>[item.id,item.title])]);
    const slot=el('div',undefined,'shot-card');
    const preview=el('div');
    cast[name]=reuse;
    function showAsset(){
      const item=getAsset(reuse.value)||(match&&reuse.value===match.asset?
        {title:match.name,url:'/media/'+encodeURIComponent(match.asset)}:null);
      preview.replaceChildren();
      if(item?.kind==='动效'){preview.append(el('p','复用已保存的角色造型，按本镜旁白编排新动作。'));return;}
      if(item){
        const image=el('img',undefined,'candidate');image.src=studioPath(item.url);image.alt=item.title;
        preview.append(image,el('p',(item.tags||[]).join(' · ')));
      }else if(reuse.value==='__new__'){
        const role=state.drafts.roles?.rigs?.[name];
        if(['cutout','sprite'].includes(role?.look?.form)&&role.preview){
          const image=el('img',undefined,'candidate');image.src=studioPath('/media/'+encodeURIComponent(role.preview));
          image.alt=name;preview.append(image);
          if(role.checks?.trial){
            const count=role.checks.readings+(role.checks.previous_issues?.length||0);
            preview.append(el('small',count>1?'已自动校正并通过骨骼与试动作检查':'骨骼与试动作检查通过'));
          }
          preview.append(btn('重新生成角色',()=>sendChat('重新生成'+name+'的形象',{action:'portrait-generate'})));
        }
      }
    }
    reuse.onchange=showAsset;showAsset();
    const approveCandidate=async(item)=>{
      const image=el('img',undefined,'candidate');image.src=studioPath(item.url);image.alt='待审候选';
      preview.replaceChildren(image,el('p','待审核 · '+item.title));
      const tags=input(name+'，微课人物');
      preview.append(field('角色标签',tags),primary('确认图片与标签并入库',async()=>{
        await api('role-approve',{folder,asset:item.id,name,reference:reference.value,
          tags:tags.value.split(/[,，、]+/).map(value=>value.trim()).filter(Boolean)});
        await getLibrary();
        if(!Array.from(reuse.options).some(option=>option.value===item.id))reuse.add(new Option(name,item.id));
        reuse.value=item.id;showAsset();report('人物已入项目资产库');
      }));
    };
    slot.append(el('h3',name),reuse);
    if(decision)slot.append(el('small',decision.ask?'有多个匹配形象，可选一个或生成新角色。':decision.personality));
    if(!useLibrary){slot.append(preview);roles.append(slot);continue;}
    const extra=el('details'), prompt=textarea(name+'，清晰主体，简洁背景。',3);
    extra.append(el('summary','自定义参考形象'),prompt);
    const generate=btn('生成候选',async()=>{
      if(!prompt.value.trim())return;
      const image=await api('role-candidate',{folder,prompt:prompt.value,reference:reference.value});
      await getLibrary();await approveCandidate(image);
    });
    generate.disabled=!providers.image;
    extra.append(reference,group(generate,btn('上传候选',()=>chooseUpload(items=>{
      const item=items.find(file=>file.kind==='图片');if(item)return approveCandidate(item);
    }))));slot.append(preview,extra);roles.append(slot);
  }
  if(wanted.length)card.append(roles);
  const template=select([['','通用 MG 版式'],...templates.filter(item=>!item.motion&&(item.style_pack||item.ratio===project.ratio))
    .map(item=>[item.id,item.title])],
    state.template||state.drafts.roles?.template);
  if(!fixedTemplate)card.append(field('本片模板',template));
  card.append(primary(state.guided_course?'确认素材并生成视频':'生成 MG 并预览',async()=>{
    for(const [name,item] of Object.entries(cast)){
      if(direction[name]?.ask&&!item.value){roles.open=true;item.focus();report('请选择'+name+'的形象');return;}
    }
    await advance('approve',{cast:Object.fromEntries(Object.entries(cast).map(([name,item])=>[name,item.value])),
      ...(fixedTemplate?{}:{template:template.value})},()=>({action:'render'}));
  }));
  return card;
}
function advance(action,data={},next=null){
  if(busy||chatBusy()||!space.can_edit)return false;
  if(state?.visual_review){
    document.querySelector('.visual-review')?.scrollIntoView({block:'center'});
    report('请先处理对话中的画面要求。');
    return false;
  }
  return runProduction({action,...data},next);
}

const stepDelay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const transientFailure=error=>error.retryable||error instanceof TypeError;

async function requestStep(task,step){
  const {id,folder,version}=task;
  const request=step?newId():task.progress.step_request;
  let submissionError;
  if(step){
    try{
      const result=await api('production-step',{...step,id,folder,version,background:true,request_id:request});
      if(result.state)return result; // Compatible with a synchronous server.
      if(result.accepted!==request)throw Error('未能确认制作任务，请刷新对话核对。');
    }catch(error){
      if(!transientFailure(error))throw error;
      // A lost acknowledgement is not permission to submit another generation.
      submissionError=error;
    }
  }
  const query=new URLSearchParams({id});
  if(request)query.set('step_request',request);
  let failures=0, missed=0;
  for(;;){
    try{
      const {progress,step_error}=await api('production-progress?'+query);
      if(step_error)throw Error(step_error);
      if(progress&&(!request||progress.step_request===request)){
        task.progress=progress;
        if(task.here())showProductionProgress(progress);
      }else{
        const current=await readProduction(id);
        const completed=request ? current.state?.events?.some(event=>event.step_request===request)
          : current.state?.version>version;
        if(completed)return current;
        if(!current.progress||current.progress.step_request!==request){
          if(!submissionError||++missed>=3){
            if(submissionError&&!(submissionError instanceof TypeError))throw Error(submissionError.message);
            throw Error('暂未找到这次制作结果，请重新打开对话核对进度。');
          }
        }
      }
      failures=0;
    }catch(error){
      if(!transientFailure(error))throw error;
      if(++failures>5)throw Error('暂时无法连接工作台，任务可能仍在处理。请稍后重新打开这条对话。');
      if(task.here())showProductionProgress({...task.progress,detail:'连接中断，正在恢复任务进度…'});
    }
    await stepDelay(failures?Math.min(5000,500*2**failures):task.here()?600:1800);
  }
}

async function runProduction(step,next,progress={title:'正在提交',detail:'提交当前制作步骤',step:0,total:1}){
  const id=video;
  if(!id||stepTasks.has(id))return false;
  const task={id,folder,version:state.version,progress,here:()=>video===id&&view==='chat'};
  stepNotices.delete(id);stepTasks.set(id,task);
  navigation();paintStepTask();
  let updated, error='', job;
  try{
    updated=await requestStep(task,step);
    const follow=updated.state.visual_review?null:next?.(updated.state);
    if(follow){
      task.version=updated.state.version;
      if(follow.action==='render'){
        job=await api('production-render',{id,folder:task.folder});
        updated=await readProduction(id);
      }else{
        updated=await requestStep(task,follow);
      }
    }
    if(task.here()&&(updated.state.drafts?.roles?.media||updated.state.drafts?.audio?.asset&&!getAsset(updated.state.drafts.audio.asset))){
      await getLibrary().catch(()=>report('任务已保存，重新打开对话可刷新素材。'));
    }
  }catch(problem){
    error=problem.message;
  }finally{
    stepTasks.delete(id);
    if(task.here()){
      if(updated&&state.version<=updated.state.version){
        state=updated.state;updateCurrentProject(updated);updateVideoList();
        if(!state.preview){clearTimeout(pollTimeout);jobStatus=null;dockOpen=false;}
      }
      if(job){jobStatus=job;videoJobs.set(job.id,job);}
      showProductionProgress({status:'done',detail:'处理完成'},error);
      drawChatReply(true);
      if(state.preview)trackJob(state.preview);
    }else{
      stepNotices.set(id,{error});
      navigation();
    }
  }
  return !error;
}
async function renderProduction(){
  const target=video;
  const job=await api('production-render',{id:target,folder});
  if(video!==target||view!=='chat')return;
  const current=await readProduction(target);
  if(video!==target||view!=='chat')return;
  state=current.state;updateCurrentProject(current);
  jobStatus=job;videoJobs.set(job.id,job);
  drawChatReply();
  if(job.status==='done'&&job.video){
    clearTimeout(pollTimeout);
  }else{
    loadOlderVideos();trackJob(job.id);
  }
}
function drawCurrentPreview(id){
  const slots=[...document.querySelectorAll('.chat-video')].filter(slot=>slot.dataset.job===id);
  if(!slots.length){drawChatReply();return;}
  const following=nearThreadEnd();
  for(const slot of slots){
    const progress=slot.querySelector('.render-task-progress');
    if(progress&&['queued','running'].includes(jobStatus.status))updateRenderProgress(progress,jobStatus);
    else slot.replaceChildren(previewCard());
  }
  if(following)scrollThread();
  if(jobStatus.status==='done')controls(project?.name);
  if(dockOpen&&jobStatus.status!=='running')drawDock();
}
function trackJob(id){
  clearTimeout(pollTimeout);
  const original=video;
  jobStatus={status:'checking',...videoJobs.get(id),id};drawCurrentPreview(id);
  const poll=async()=>{
    try{
      const status=await api('export/'+id);
      if(original!==video||state?.preview!==id||view!=='chat')return;
      jobStatus={id,...status};videoJobs.set(id,jobStatus);drawCurrentPreview(id);
      if(['queued','running'].includes(status.status)){
        pollTimeout=setTimeout(poll,900);
      }
    }catch(error){
      if(original!==video||state?.preview!==id||view!=='chat')return;
      jobStatus={id,status:'failed',error:error.message};drawCurrentPreview(id);
    }
  };
  poll();
}
function updateRenderProgress(panel,job){
  const total=job.total||0, value=job.frames||0;
  const label=job.status==='queued'?'正在等待渲染':!total?'正在准备素材':value>=total?'正在封装视频':'正在渲染视频';
  paintProgress(panel,{label,total,value,badge:total?`${Math.min(100,Math.floor(value*100/total))}%`:''});
}
function renderProgressCard(job,timeline){
  const panel=el('div',undefined,'render-task-progress');
  updateRenderProgress(panel,job);
  return block('视频渲染',panel,timeline);
}
function previewCard(){
  if(!jobStatus||jobStatus.id!==state.preview||jobStatus.status==='checking')return block('视频预览',state.preview?el('p','正在检查视频') :
    primary('渲染当前工程',renderProduction),link('打开时间线',editorURL()));
  if(['queued','running'].includes(jobStatus.status))return renderProgressCard(jobStatus,link('打开时间线',editorURL()));
  if(jobStatus.status==='failed')return block('渲染失败',el('p',jobStatus.error),
    group(jobStatus.log?link('查看日志',jobStatus.log):null,primary('重试',renderProduction)));
  const player=VideoPreview({src:studioPath('/preview/'+state.preview+'.mp4'),
    poster:studioPath('/preview/'+state.preview+'.jpg'),ratio:project.ratio});
  player.addEventListener('loadedmetadata',()=>{player.currentTime=previewTime;});
  player.ontimeupdate=()=>{previewTime=player.currentTime;};
  player.id='movie';
  const card=block('视频预览',player,group(link('下载 MP4',jobStatus.video),jobStatus.captions?link('下载 SRT',jobStatus.captions):null,
    link('打开时间线',editorURL(previewTime)),btn('重新渲染当前工程',renderProduction)));
  card.querySelectorAll('a').forEach(a=>{if(a.textContent==='打开时间线')a.onclick=()=>{a.href=editorURL(previewTime);};});
  return card;
}
function drawDock(){
  const dock=$('review-dock');
  const open=dockOpen&&view==='chat'&&jobStatus?.status==='done';
  $('shell').classList.toggle('dock-open',open);dock.hidden=!open;dock.replaceChildren();
  if(!open)return;
  const head=el('div',undefined,'between');head.append(el('h2','AI 修改'),btn('收起',()=>{dockOpen=false;drawDock();}));
  const total=duration(project), start=Math.min(previewTime,Math.max(0,total-.033));
  const from=input(start.toFixed(3),'number'), end=input(Math.min(total,start+3).toFixed(3),'number');
  from.step=end.step='.001';
  const prompt=textarea('',5);prompt.placeholder='例如：新增文本框「先定验收标准」';
  const scope=el('div',undefined,'pair');
  scope.append(field('入点（秒）',from),field('出点（秒）',end));
  const preview=primary('发送到对话',async()=>{
    const start=from.valueAsNumber, stop=end.valueAsNumber;
    if(!(start>=0&&stop>start&&stop<=total+.001))throw Error('请填写有效的时间区间');
    if(!prompt.value.trim())throw Error('请填写修改意见');
    dockOpen=false;
    await sendChat(prompt.value,{action:'edit-video',scope:{start,end:stop}});
  });
  sendOnEnter(prompt,preview);
  const timeline=link('在时间线按轨选择',editorURL(previewTime));
  timeline.onclick=()=>{timeline.href=editorURL(previewTime);};
  const form=el('div');
  form.append(head,scope,prompt,preview,timeline);
  dock.append(form);
}
function chooseUpload(handler,filesOnly=false){uploadTo={handler,filesOnly};$('uploads').click();}
function chooseComposerFiles(){
  const draft=composerDraft(), uploadFolder=folder;
  chooseUpload(files=>attachComposerFiles(draft,files,uploadFolder),true);
}
function attachItems(draft,items){
  const merged=[...new Set([...draft.refs,...items.map(item=>item.id)])];
  draft.refs=merged.slice(0,12);
  if(merged.length>12)report('一条消息最多引用 12 项。其他文件已存入项目资产库。');
}
function isUploading(item){return ['queued','uploading','processing'].includes(item.phase);}
function uploadWithProgress(item,changed){
  item.retryHint='';
  return uploadAsset(item.file,item.folder,uploadLimit,{
    onRetry(attempt,total){item.retryHint='连接不稳定，正在重试 '+attempt+'/'+total;changed();},
    onProgress(percent){
      if(item.percent!==percent||item.retryHint){item.retryHint='';item.percent=percent;changed();}
    },
    onProcessing(){item.phase='processing';item.percent=100;changed();}
  });
}
const editorImages=new WeakMap();
function pumpComposerUploads(draft){
  const records=draft.uploads||[];
  const active=records.filter(item=>item.phase==='uploading'||item.phase==='processing').length;
  const ready=records.filter(item=>item.phase==='queued').slice(0,Math.max(0,3-active));
  const changed=(refsChanged=false)=>composerUploadViews.get(draft)?.(refsChanged);
  for(const item of ready){
    item.phase='uploading';changed();
    uploadWithProgress(item,changed).then(result=>{
      const imported=uploadedAssets(result);
      if(editorSession&&imported.length===1&&imported[0].kind==='图片'&&item.file?.type.startsWith('image/'))
        editorImages.set(imported[0],item.file);
      const ids=new Set(imported.map(asset=>asset.id));
      if(folder===item.folder)assets=[...imported,...assets.filter(candidate=>!ids.has(candidate.id))];
      if(item.archive){
        item.phase='imported';item.imported=imported;delete item.file;
        const directories=result.directories||[];
        if(folder===item.folder)assetDirectories=[...new Set([...assetDirectories,...directories])];
        item.summary=`已导入 ${result.files} 个文件`+(directories.length?`、${assetFolders([],directories).length} 个文件夹`:'')+
          (result.skipped?` · 跳过 ${result.skipped} 项`:'');
        changed();return;
      }
      const videos=imported.filter(asset=>asset.kind==='视频'&&!draft.uploads.some(record=>record.asset?.id===asset.id));
      draft.uploads=draft.uploads.flatMap(record=>record===item
        ? videos.map(asset=>({name:asset.title,video:true,phase:'done',asset})) : [record]);
      attachItems(draft,imported);changed(true);
    },error=>{
      item.phase='failed';item.error=error.message;changed();
    }).finally(()=>pumpComposerUploads(draft));
  }
}
function attachComposerFiles(draft,files,uploadFolder){
  if(!files.length)return;
  const queued=files.map(file=>{
    const video=/\.(mp4|webm)$/i.test(file.name);
    const error=assetUploadSizeError(file,uploadLimit);
    if(error)return {name:file.name,video,phase:'failed',tooLarge:true,error};
    return {file,name:file.name,folder:uploadFolder,phase:'queued',percent:null,video,archive:/\.zip$/i.test(file.name)};
  });
  draft.uploads=[...(draft.uploads||[]),...queued];
  composerUploadViews.get(draft)?.(false);
  pumpComposerUploads(draft);
}
async function uploadFiles(files,uploadFolder){
  const items=[],directories=[],errors=[];
  let imported=0;
  for(let i=0;i<files.length;i+=3){
    const batch=files.slice(i,i+3);
    const results=await Promise.allSettled(batch.map(file=>uploadAsset(file,uploadFolder,uploadLimit)));
    results.forEach((item,j)=>{
      if(item.status==='rejected')errors.push(batch[j].name+'：'+item.reason.message);
      else{
        const assets=uploadedAssets(item.value);
        items.push(...assets);
        imported+=item.value.files??assets.length;
        directories.push(...(item.value.directories||[]));
        if(item.value.skipped)errors.push(batch[j].name+`：跳过 ${item.value.skipped} 个文件`);
      }
    });
  }
  if(folder===uploadFolder&&(imported||directories.length))await getLibrary();
  return {items,imported,directories,errors};
}
async function importAssetDirectory(target,feedback=report){
  const selection=await chooseAssetDirectory();
  if(!selection)return false;
  feedback(`正在导入 ${selection.files.length} 个素材…`);
  return importLibraryFiles(selection,target,feedback);
}
async function importLibraryFiles({files,directories=[],skipped=0},target,feedback=report){
  if(directories.length)await uploadAssetDirectories(target,directories);
  const result=await uploadFiles(files,target);
  if(folder===target&&directories.length&&!result.imported&&!result.directories.length)await getLibrary();
  if(folder===target&&view==='media')draw();
  const folderCount=assetFolders([], [...directories,...result.directories]).length;
  const saved=[result.imported?`${result.imported} 项素材`:'',folderCount?`${folderCount} 个文件夹`:''].filter(Boolean).join('、');
  feedback([saved?'已导入 '+saved:'',skipped?`跳过 ${skipped} 个不支持的文件`:'',...result.errors].filter(Boolean).join(' · '));
  return Boolean(saved);
}
$('uploads').onchange=async event=>{
  const files=[...event.target.files];event.target.value='';
  const uploadFolder=folder, receive=uploadTo;
  uploadTo=null;
  if(!files.length)return;
  try{
    if(receive?.filesOnly){receive.handler(files);return;}
    const {items,errors}=await uploadFiles(files,uploadFolder);
    if(errors.length)report(errors.join(' · '));
    if(receive&&items.length)await receive.handler(items);else draw();
  }catch(error){report(error.message);}
};
function dropData(event){
  return [...(event.dataTransfer?.types||[])].some(type=>type==='Files'||type==='text/plain');
}
let dropTimer;
function highlightDrop(active){
  clearTimeout(dropTimer);
  const box=$('composer-host').querySelector('.composer');
  const hint=box?.querySelector('.drag-hint');
  if(!hint)return;
  box.classList.toggle('drop-active',active);
  hint.hidden=!active;
  // External file drags can end outside the tab, without a dragleave.
  if(active)dropTimer=setTimeout(()=>highlightDrop(false),850);
}
for(const name of ['blur','dragend','drop'])window.addEventListener(name,()=>highlightDrop(false));
document.addEventListener('visibilitychange',()=>{if(document.hidden)highlightDrop(false);});
$('main').addEventListener('dragover',event=>{
  if(view!=='chat'||!space.can_edit||!dropData(event))return;
  event.preventDefault();event.dataTransfer.dropEffect='copy';highlightDrop(true);
});
$('main').addEventListener('dragleave',event=>{
  if(!$('main').contains(event.relatedTarget))highlightDrop(false);
});
$('main').addEventListener('drop',async event=>{
  highlightDrop(false);
  if(view!=='chat'||!space.can_edit||!dropData(event))return;
  event.preventDefault();
  const draft=composerDraft(), target=folder;
  if(![...event.dataTransfer.types].includes('Files')){
    const value=event.dataTransfer.getData('text/plain').trim();
    if(value){draft.text=[draft.text,value].filter(Boolean).join('\n\n');draw();$('composer-host').querySelector('textarea')?.focus();}
    return;
  }
  try{
    const selection=await droppedAssets(event.dataTransfer);
    if(!selection.files.length&&!selection.directories.length){report('未读到拖入的文件，请从本地文件夹拖放。');return;}
    if(!selection.directories.length){attachComposerFiles(draft,selection.files,target);return;}
    attachComposerFiles(draft,selection.files.filter(file=>!relativeAssetPath(file)),target);
    await importLibraryFiles({...selection,files:selection.files.filter(relativeAssetPath)},target);
  }catch(error){report(error.message||'无法读取拖入的文件夹');}
});
async function openAttachedVideo(asset,refs,area){
  if(busy||chatBusy())return;
  const subtitles=refs.filter(id=>getAsset(id)?.kind==='字幕');
  const controls=[...area.querySelectorAll('button:enabled')];
  for(const control of controls)control.disabled=true;
  const status=el('div',undefined,'attachment-status attachment-processing');
  const spinner=el('span',undefined,'upload-meter spinning');spinner.setAttribute('aria-hidden','true');
  status.append(spinner,el('span','正在复刻镜头、原声和字幕…'));status.setAttribute('role','status');area.append(status);
  const sourceFolder=folder, ticket=navRevision;
  try{
    if(editorSession)await saveEditor();
    const result=await recreateVideo(asset,sourceFolder,subtitles.length===1?subtitles[0]:undefined);
    if(ticket===navRevision)(editorSession?window.parent:window).location.assign(result);
    else {await bootstrap();navigation();report('视频已复刻，可从对应项目打开。');}
  }
  finally{status.remove();for(const control of controls)control.disabled=false;}
}
async function importLibrary(){
  const target=folder;
  const available=folders.filter(item=>item.id!==folder);
  if(!available.length)throw Error('先创建另一个项目才能导入');
  const origin=await buttonDialog('从其他项目导入',[['来源项目',select(available.map(item=>[item.id,item.name]))]]);
  if(!origin)return;
  const inventory=await api('folder?id='+encodeURIComponent(origin[0]));
  if(folder!==target)return;
  const items=inventory.assets.filter(item=>!item.library_hidden);
  if(!items.length)throw Error('源项目没有对应内容');
  const choice=await buttonDialog('选择要导入的内容',[['素材',select(items.map(item=>[item.id,item.title]))]]);
  if(choice){
    await api('import',{folder:target,source:origin[0],id:choice[0],kind:'asset'});
    if(folder===target&&await getLibrary())draw();
  }
}
function styleThumbnail(item){
  if(!item.style_pack)return templateThumbnail(item,folder,api);
  const frame=el('div',undefined,'template-thumb');
  const poster=el('img');poster.src=studioPath(item.poster_url);poster.alt=item.title+'样片封面';
  poster.loading='lazy';frame.append(poster);
  return frame;
}
function drawStyleGallery(root){
  const styles=templates.filter(isVideoTemplate);
  const section=el('section',undefined,'built-in-templates');
  section.append(el('h2','内置视频模板'));
  root.append(section);
  if(!styles.length){
    const status=el('p','内置模板暂未加载，请重新加载。若仍为空，请确认工作台已更新。','muted');
    status.setAttribute('role','status');
    section.append(status,btn('重新加载模板',async()=>{
      await getLibrary();if(view==='templates')draw();
    }));
    return;
  }
  const grid=el('div',undefined,'style-gallery');
  const filter=input('','search'), result=el('small',undefined,'muted');
  filter.placeholder='按画风或用途搜索，如水墨、粒子、等距';
  filter.setAttribute('aria-label','搜索视频模板');
  result.setAttribute('role','status');
  section.append(filter,result);
  const videos=[];
  for(const style of styles){
    const card=el('article',undefined,'style-gallery-card');
    const frame=el('studio-template-thumb',undefined,'style-gallery-preview');
    if(style.video_template){
      frame.append(templateThumbnail(style,folder,api));
      const details=el('div',undefined,'style-gallery-details');
      details.append(el('h3',style.title),el('p',style.description));
      if(space.can_edit)details.append(group(primary('套用模板',()=>applyLibraryTemplate(style)),
        btn('编辑样片',()=>openAnimatedSample(style))));
      card.append(frame,details);grid.append(card);
      continue;
    }
    const video=el('video');video.playsInline=true;video.preload='none';
    frame.loadPreview=()=>{video.poster=studioPath(style.poster_url);};
    video.src=studioPath(style.preview_url);
    video.setAttribute('aria-label',style.title+'样片');
    video.onplay=()=>videos.forEach(other=>{if(other!==video)other.pause();});
    videos.push(video);
    const play=btn('',async()=>{
      try{await video.play();}
      catch{throw Error('样片暂时无法播放，请稍后重试');}
      video.controls=true;play.hidden=true;video.focus();
    },'style-gallery-play');
    play.setAttribute('aria-label','播放'+style.title+'样片');
    frame.append(video,play);
    const details=el('div',undefined,'style-gallery-details');
    details.append(el('h3',style.title),el('p',style.description));
    if(space.can_edit){
      const edit=btn('编辑样片',async()=>{
        edit.disabled=true;
        try{
          const {id}=await api('new',{folder,template:style.id});
          location.assign(studioPath('/editor?'+new URLSearchParams({project:id})));
        }finally{edit.disabled=false;}
      });
      details.append(group(primary('套用模板',()=>applyLibraryTemplate(style)),edit));
    }
    card.append(frame,details);grid.append(card);
  }
  section.append(grid);
  filter.oninput=()=>{
    const query=filter.value.trim().toLowerCase();
    let count=0;
    styles.forEach((style,i)=>{
      const card=grid.children[i];
      card.hidden=![style.title,style.description,...(style.aliases||[])].join(' ').toLowerCase().includes(query);
      if(card.hidden)card.querySelector('video')?.pause();
      else count++;
    });
    result.textContent=count?'共 '+count+' 个视频模板':'未找到匹配的模板，请换一个关键词';
  };
  filter.oninput();
}
function drawRoleSkills(target){
  const details=el('details',undefined,'library-role-skills');
  const body=el('div',undefined,'library-role-skills-body');
  details.append(el('summary','人物索引 · SKILL.md'),body);
  details.addEventListener('toggle',async()=>{
    if(!details.open||body.dataset.loaded)return;
    body.dataset.loaded='loading';
    body.textContent='正在读取项目人物设定';
    try{
      const data=await api('role-skills?'+new URLSearchParams({folder:target}));
      const profiles=el('ul',undefined,'library-role-list');
      for(const profile of data.profiles){
        const row=el('li');
        row.append(el('strong',profile.name));
        if(profile.description)row.append(el('small',profile.description));
        if(profile.documents?.length)row.append(el('small',profile.documents.join(' · ')));
        profiles.append(row);
      }
      const markdown=el('details');
      markdown.append(el('summary','查看 SKILL.md'),el('pre',data.markdown,'library-markdown'));
      body.replaceChildren(profiles,markdown,el('small','把 SKILL.md 或 SOUL.md 和角色参考图放在同一文件夹，Studio 会在分镜时读取设定。'));
      body.dataset.loaded='true';
    }catch(error){
      delete body.dataset.loaded;
      body.textContent=error.message;
    }
  });
  return details;
}
function drawLibrary(root,isTemplate=false,builtin=false){
  const list=isTemplate?templates.filter(builtin?item=>item.builtin&&!item.motion&&!isVideoTemplate(item):isCustomTemplate):
    assets.filter(item=>!item.library_hidden);
  const target=folder;
  const filterKey=isTemplate?(builtin?'defaults':'templates'):folder+'/media', saved=libraryFilters.get(filterKey)||{};
  const grid=el('div',undefined,'library-grid');
  const title=el('div',undefined,'between');
  title.append(el('h2',builtin?'内置版式':isTemplate?'自制模板':'资产库'));
  if(space.can_edit&&!builtin)title.append(group(
    isTemplate?btn('新建模板',newTemplate):null,
    !isTemplate&&space.id?btn('从团队共享素材加入',openSpaceAssets):null,
    isTemplate?null:btn('导入文件夹',()=>importAssetDirectory(target)),
    isTemplate?null:btn('从其他项目导入',importLibrary)));
  const search=input(saved.query,'search');search.placeholder=isTemplate?'搜索模板名称或用途':'搜索本项目';
  search.setAttribute('aria-label',isTemplate?'搜索模板':'搜索素材');
  const kind=select([['','全部类型'],...assetKinds.map(label=>[label,label])],saved.kind);
  kind.setAttribute('aria-label','素材类型');
  const directories=assetFolders(list,assetDirectories);
  const trail=el('nav',undefined,'asset-library-path');trail.setAttribute('aria-label','文件夹位置');
  let directory=directories.includes(saved.directory)?saved.directory:'';
  function enter(path){directory=path;show();}
  function removeButton(name,path,asset,storedName=name){
    const isFolder=!asset;
    const label=isFolder?'删除文件夹':'移除文件';
    const description=isFolder?'此文件夹里的文件和子文件夹也会从当前项目资产库移除。':'';
    const remove=btn('×',async()=>{
      if(!await buttonDialog(`${label}「${name}」？`,[],{description,destructive:isFolder,confirm:isFolder?'删除文件夹':'移除'}))return;
      if(isFolder)await api('asset-folder-remove',{folder:target,directory:path});
      else await api('asset-remove',{folder:target,asset,directory:path,name:storedName});
      if(folder===target&&view==='media'){
        await getLibrary();draw();report(isFolder?'已删除文件夹':'已从项目资产库移除');
      }
    },'library-remove');
    remove.setAttribute('aria-label',label+' '+name);
    remove.title=label;
    return remove;
  }
  function show(){
    const query=search.value.trim().toLowerCase();
    libraryFilters.set(filterKey,{query:search.value,kind:kind.value,directory});
    const levels=directory?directory.split('/'):[];
    const crumbs=[btn('资产库',()=>enter('')),...levels.map((name,i)=>{
      const path=levels.slice(0,i+1).join('/');return btn(displayDirectory(name),()=>enter(path));
    })];
    crumbs.at(-1).setAttribute('aria-current','page');trail.replaceChildren(...crumbs);
    const children=isTemplate?[]:directories.filter(path=>path.split('/').slice(0,-1).join('/')===directory);
    const folderCards=children.filter(path=>!kind.value&&(!query||displayDirectory(path).toLowerCase().includes(query))).map(path=>{
      const name=displayDirectory(path.split('/').at(-1)), card=el('article',undefined,'library-folder-card');
      const open=btn('',()=>enter(path),'library-folder');
      const icon=el('span',undefined,'library-folder-icon');icon.setAttribute('aria-hidden','true');
      open.append(icon,el('strong',name));open.setAttribute('aria-label','打开文件夹 '+name);
      card.append(open);
      if(space.can_edit)card.append(removeButton(name,path));
      return card;
    });
    const locations=list.flatMap(item=>{
      if(isTemplate)return [{item,name:item.title,path:''}];
      const placements=item.placements||[];
      const occupied=new Set(placements.map(placement=>placement.directory));
      const legacy=(item.directories?.length?item.directories:[null]).filter(path=>!occupied.has(path))
        .filter(path=>path!==null||!placements.length).map(path=>({directory:path,name:item.title}));
      return [...placements,...legacy].map(placement=>({item,name:placement.display_name||placement.name,
        storedName:placement.name,path:placement.directory||''}));
    });
    const matches=locations.filter(({item,name,path})=>{
      const inDirectory=path===directory||query&&(!directory||path.startsWith(directory+'/'));
      return (isTemplate||((!kind.value||item.kind===kind.value)&&inDirectory))&&
        [name,item.category,...(item.tags||[]),displayDirectory(path)].join(' ').toLowerCase().includes(query);
    });
    const cards=matches.map(({item,name,storedName,path})=>{
      const card=el('article',undefined,'library-item');
      if(isTemplate)card.append(templateThumbnail(item,folder,api));
      else if(item.kind==='图片'||item.cover){
        const img=el('img');
        img.src=studioPath(item.cover?'/media/'+encodeURIComponent(item.cover):item.url);
        img.alt=name;img.loading='lazy';card.append(img);
      }
      const summary=item.animated?`${item.category} · ${item.seconds} 秒`:
        (item.role_name||item.ratio||item.kind)+' · '+((item.tags||[]).join(' / ')||item.source||'版式');
      card.append(el('strong',name),el('small',summary));
      if(isTemplate&&space.can_edit){
        card.append(group(btn('套用模板',()=>applyLibraryTemplate(item)),
          item.animated?btn('编辑样片',()=>openAnimatedSample(item)):null));
        if(!item.immutable)card.append(group(btn('编辑',()=>editLibraryTemplate(item)),
          btn('删除',()=>deleteLibraryTemplate(item),'template-delete')));
      }else if(!isTemplate){
        card.classList.add('library-file-card');
        if(space.can_edit)card.append(removeButton(name,path,item.id,storedName));
        if(isScreenshot(item))card.append(el('small','界面截图'));
        else if(space.can_edit&&canMarkScreenshot(item)){
          const mark=btn('设为界面截图',async()=>{
            mark.disabled=true;
            try{
              const updated=await api('asset-screenshot',{folder:target,asset:item.id});
              if(folder===target){
                assets=assets.map(asset=>asset.id===updated.id?updated:asset);
                Object.assign(item,updated);
                if(view==='media')show();
                report('已设为界面截图');
              }
            }finally{mark.disabled=false;}
          });
          card.append(mark);
        }
        if(query&&path&&path!==directory)card.append(el('small',displayDirectory(path),'asset-directory'));
        card.append(btn('引用到新对话',()=>openNewChat([item.id])));
      }
      if(item.kind==='动效'){
        const preview=btn('预览动效',async()=>{
          const scene=await api('motion-asset',{folder,asset:item.id});
          card.append(motionPreview(scene));preview.remove();
        });
        card.append(preview);
      }
      return card;
    });
    if(isTemplate)grid.replaceChildren(...cards);
    else{
      grid.replaceChildren(...folderCards);
      for(const previews of [false,true]){
        const items=cards.filter(card=>Boolean(card.querySelector('img'))===previews);
        if(!items.length)continue;
        const section=el('div',undefined,'library-grid file-group'+(previews?'':' compact-files'));
        section.append(...items);grid.append(section);
      }
    }
    if(!grid.childElementCount){
      const empty=el('div',undefined,'library-empty');
      const filtered=query||kind.value;
      empty.append(icon(filtered?'search':isTemplate?'layout-template':'folder-open'),
        el('strong',filtered?'没有匹配的内容':isTemplate?'暂无自制模板':'此处暂无文件'));
      if(filtered)empty.append(btn('清除筛选',()=>{search.value='';kind.value='';show();search.focus();}));
      else if(space.can_edit&&!builtin)empty.append(el('small',isTemplate?'新建后可在此工作区的所有项目中套用。':'拖入素材，或从其他项目导入。'));
      grid.append(empty);
    }
  }
  search.oninput=kind.onchange=show;
  show();
  const filters=group(search,isTemplate?null:kind);
  filters.classList.add('library-filters');
  root.append(title);
  if(isTemplate&&!builtin)root.append(el('small','同一工作区的项目共用这些模板。套用时仅带入所需素材。','muted'));
  if(!isTemplate&&space.can_edit){
    root.append(assetUploadZone(selection=>importLibraryFiles(selection,target),report,uploadLimit));
  }
  if(!isTemplate)root.append(drawRoleSkills(target));
  root.append(filters);
  if(!isTemplate)root.append(trail);
  root.append(grid);
}
const openTemplateBuilder=mountTemplateBuilder({api,
  async upload(file,toFolder){
    const {items:[item],errors}=await uploadFiles([file],toFolder);
    if(errors.length)report(errors.join(' · '));
    if(!item)throw Error('无法上传模板参考文件');
    return item;
  },
  async onSaved(_item,sourceFolder,edited){
    if(sourceFolder===folder&&await getLibrary()){
      libraryFilters.set('template-tab','project-templates');libraryFilters.delete('templates');draw();
    }
    report(edited?'模板已更新':'已存入模板库');
  }
});
function newTemplate(){openTemplateBuilder({folder,ratio:project?.ratio,assets});}
async function applyLibraryTemplate(item){
  const source=folder,ticket=navRevision;
  const selected=templates.find(t=>t.id===item.id)||item;
  const attached=await useTemplateAssets(api,source,selected);
  if(source!==folder||ticket!==navRevision)return;
  const existing=new Map(assets.map(asset=>[asset.id,asset]));
  for(const asset of attached)existing.set(asset.id,asset);
  assets=[...existing.values()];
  openNewChat([],selected);
}

async function openAnimatedSample(item){
  const sourceFolder=folder;
  const template=await api('template',{folder:sourceFolder,id:item.id,detail:true});
  if(sourceFolder!==folder)return;
  showMotionTemplate({template,onApply:async draft=>{
    const {id}=await api('new',{folder:sourceFolder,template:item.id,draft});
    (editorSession?window.parent:window).location.assign(studioPath('/editor?'+new URLSearchParams({project:id})));
  }});
}
async function editLibraryTemplate(item){
  const sourceFolder=folder;
  const template=await api('template',{folder:sourceFolder,id:item.id,detail:true});
  if(sourceFolder===folder&&view==='templates')openTemplateBuilder({folder,assets,template,ratio:template.ratio});
}
async function deleteLibraryTemplate(item){
  const sourceFolder=folder;
  if(!await buttonDialog('从模板库删除「'+item.title+'」？',[],{destructive:true,confirm:'删除模板',
    description:item.builtin?'此项目将不再展示该版式。':'本工作区所有项目将无法再选用此模板，已生成的视频保留。'}))return;
  await api('template-delete',{folder:sourceFolder,id:item.id,revision:item.revision});
  templateLibraryChanged(sourceFolder);
  if(folder===sourceFolder){await getLibrary();draw();}
  report('模板已删除');
}
watchTemplateLibrary(async ()=>{
  try{if(await getLibrary()&&view==='templates')draw();}
  catch(error){report(error.message);}
});
$('new-chat').onclick=()=>{
  if(!video&&view==='chat'){
    $('composer-entry').querySelector('textarea')?.focus();
    return;
  }
  openNewChat();
};
for(const tab of ['templates','media']){
  $(tab+'-link').onclick=()=>openFolder(folder,tab).catch(error=>report(error.message));
}
$('video-library-link').onclick=event=>{
  if(event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
  event.preventDefault();openVideoLibrary().catch(error=>report(error.message));
};
$('new-folder').onclick=async()=>{
  if(busy)return;
  try{const values=await buttonDialog('新建项目',[['项目名称',input('')]]);
    if(!values)return;
    const destination=['templates','media'].includes(view)?view:'chat';
    const row=await api('folder-new',{name:values[0]});
    folders.push({...row,videos:[]});await openFolder(row.id,destination);
  }catch(error){report(error.message);}
};
bootstrap().then(async()=>{
  if(space.id)setInterval(liveTeamConversation,5000);
  if(navRevision){navigation();return;}
  const params=new URLSearchParams(location.search);
  const target=params.get('video'), template=params.get('template'), sourceFolder=params.get('folder');
  if(target){
    const deletedFrom=folders.find(item=>item.deleted?.some(row=>row.id===target));
    if(deletedFrom&&!editorSession){
      await openFolder(deletedFrom.id,'deleted');
      report('这条对话已删除，可在这里恢复');return;
    }
    await openVideo(target);
    return;
  }
  const requestedView=params.get('view')==='inspiration'?'templates':params.get('view');
  await openFolder(folders.some(item=>item.id===sourceFolder)?sourceFolder:'taoke',
    ['deleted','templates','media'].includes(requestedView)?requestedView:'chat');
  if(params.get('view')==='videos'){
    await openVideoLibrary();
    return;
  }
  if(template){
    const selected=templates.find(item=>item.id===template);
    if(selected)openNewChat([],selected);
    else report('所选模板不在当前工作区的模板库');
  }
}).catch(error=>report(error.message));
