import {layerText,makeStage,paint,shotStart} from './scene.js';
import {readDesignFile,readTemplateFile,recognizeTemplateFolder,templateFileAccept} from './template-import.js';
import {studioAccount,studioPath} from './web-paths.js';

const form = `
  <form method="dialog">
    <div class="template-builder-row template-builder-heading">
      <h2 id="markdown-template-title">新建可编辑模板</h2><button type="button" id="close-template-builder">关闭</button>
    </div>
    <section id="template-source" aria-labelledby="template-source-title">
      <h3 id="template-source-title">解析文件</h3>
      <p id="template-input-formats">支持 PPTX、Word（DOCX）、Markdown、TXT 和图片（PNG、JPG、WebP）</p>
      <button type="button" id="template-file-drop" class="template-file-drop" aria-label="添加文件" aria-describedby="template-input-formats">
        <span aria-hidden="true">+</span>
      </button>
      <input id="template-source-file" type="file" accept="${templateFileAccept}" hidden>
      <div id="template-source-summary" class="template-builder-row" hidden>
        <p id="template-import-status" role="status"></p>
        <button type="button" id="clear-template-source">移除文件</button>
      </div>
    </section>
    <details id="template-generation">
    <summary>手动输入或引用设计资料</summary>
    <label id="template-master-field" class="template-field" hidden>
      <span>识别到的系列母版</span><select id="template-master"></select>
    </label>
    <label id="template-library-field" class="template-field">
      <span>引用项目资料</span><select id="template-library-reference"></select>
    </label>
    <label class="template-field"><span>设计说明</span>
      <textarea id="template-markdown" rows="6" maxlength="12000"
        placeholder="# 知识要点&#10;- 页眉：淘课微课&#10;- 标题：先确定任务，再选工具&#10;- 页脚：团队学习资料"></textarea>
    </label>
    <div class="template-builder-row">
      <button type="button" id="load-template-folder">导入本地文件夹</button>
      <input id="template-folder-file" type="file" webkitdirectory multiple hidden>
      <label for="template-ratio">画幅</label>
      <select id="template-ratio"><option value="16:9">16:9</option><option value="9:16">9:16</option></select>
      <label for="template-mode">生成方式</label>
      <select id="template-mode"><option value="native">可编辑版式</option><option value="artwork">生图底图</option></select>
      <button type="button" id="build-template" class="accent primary">生成模板草稿</button>
    </div>
    </details>
    <p id="template-build-status" role="status" hidden></p>
    <div id="template-build-result" hidden></div>
  </form>`;

export function editableTemplateLayers(project) {
  // PPT titles are page-specific. Edit them in the single-layer panel.
  if(project.ppt_style)return [];
  const fields=new Map();
  for(const shot of project.scenes){
    const counts=new Map();
    for(const layer of shot.layers){
      const field=layer.template_field;
      if(!field)continue;
      const position=(counts.get(field)||0)+1;
      counts.set(field,position);
      const key=field+':'+position;
      if(!fields.has(key))fields.set(key,[]);
      fields.get(key).push(layer);
    }
  }
  return [...fields.values()];
}

export function setTemplateText(layers, value) {
  layers.forEach(layer=>{
    layer.text=value;
    if(layer.template_field==='watermark')delete layer.text_source;
  });
}

export function templateFieldValue(project, layer) {
  return layerText(layer,project.scenes.find(shot=>shot.layers.includes(layer)));
}

const assetURL=key=>studioPath('/media/'+encodeURIComponent(key));
const templateChanges=typeof BroadcastChannel==='function' ? new BroadcastChannel('studio-templates:'+studioPath('/')) : null;

export function templateLibraryChanged(folder) {
  templateChanges?.postMessage({folder, account: studioAccount()});
}
export async function useTemplateAssets(api,folder,item){
  if(item.builtin)return [];
  const {assets}=await api('template-use',{folder,id:item.id,revision:item.revision});
  return assets;
}
export function watchTemplateLibrary(refresh) {
  templateChanges?.addEventListener('message', event => {
    if (event.data?.account === studioAccount()) refresh(event.data.folder);
  });
}

function representativeTime(shot, selected) {
  if(shot.ppt_page&&!selected)return Math.max(0,shot.duration-.001);
  const moment=layer=>Math.min(layer.end-.001, layer.start+Math.min((layer.motion_duration??.42)+.02,(layer.end-layer.start)*.75));
  if(selected)return moment(selected);
  const layers=shot.layers.filter(layer=>!layer.hidden);
  let best=Math.min(.5,shot.duration/2), score=-1;
  for(const time of [best,...layers.map(moment)]){
    const visible=layers.filter(layer=>layer.start<=time&&time<layer.end);
    const points=visible.reduce((sum,layer)=>sum+(layer.type==='text'?3:1),0);
    if(points>score){best=time;score=points;}
  }
  return best;
}

const thumbnailObserver=new IntersectionObserver(entries=>{
  for(const {target,isIntersecting} of entries){
    if(!isIntersecting)continue;
    thumbnailObserver.unobserve(target);target.loadPreview();
  }
});
customElements.define('studio-template-thumb',class extends HTMLElement{
  connectedCallback(){if(this.loadPreview)thumbnailObserver.observe(this);}
  disconnectedCallback(){thumbnailObserver.unobserve(this);}
});

export function templateThumbnail(item, folder, api){
  const frame=document.createElement('studio-template-thumb');
  frame.className='template-thumb';frame.textContent=item.ratio;
  frame.dataset.ratio=item.ratio;
  frame.style.setProperty('--template-preview-bg',item.bg);
  frame.setAttribute('role','img');frame.setAttribute('aria-label',item.title+'缩略图');
  frame.loadPreview=async()=>{
    try{
      const project=await api('template-cover?'+new URLSearchParams({folder,id:item.id,revision:item.revision||''}));
      if(!frame.isConnected)return;
      const stage=makeStage(project);stage.dataset.ratio=project.ratio;stage.dataset.templatePreview='true';
      frame.replaceChildren(stage);
      const shot=project.scenes[0];
      paint(stage,project,shotStart(project,shot)+representativeTime(shot),assetURL);
    }catch{
      frame.textContent='预览加载失败';
    }
  };
  return frame;
}

export function mountTemplateBuilder({api, upload, onSaved}) {
  const dialog=document.createElement('dialog');
  dialog.id='markdown-template-dialog';
  dialog.setAttribute('aria-labelledby','markdown-template-title');
  dialog.innerHTML=form;
  document.body.append(dialog);
  const $=id=>dialog.querySelector('#'+id);
  const markdown=$('template-markdown'), build=$('build-template'), ratio=$('template-ratio'), mode=$('template-mode');
  const localField=$('template-master-field'), libraryField=$('template-library-field');
  const masterPicker=$('template-master'), libraryPicker=$('template-library-reference');
  const importStatus=$('template-import-status'), status=$('template-build-status'), result=$('template-build-result');
  const close=$('close-template-builder'), filePicker=$('template-source-file');
  const folderPicker=$('template-folder-file'), drop=$('template-file-drop');
  const controls=[build,markdown,ratio,mode,masterPicker,libraryPicker,drop,
    $('load-template-folder'),$('clear-template-source')];
  let context, source, busy=false, saving=false;
  const active=details=>dialog.open&&context===details;
  dialog.querySelector('form').onsubmit=event=>event.preventDefault();
  close.onclick=()=>{if(!saving)dialog.close();};
  dialog.oncancel=event=>{if(saving)event.preventDefault();};
  dialog.onclose=()=>{
    if(dialog.open)return;
    context=undefined;
    resetDraft();
  };

  function setSource(value) {
    if(value?.text || (source?.text && source.text===markdown.value))markdown.value=value?.text||'';
    source=value;
    const masters=source?.masters || [];
    masterPicker.replaceChildren(...masters.map((item,i)=>new Option(item.label,i)));
    localField.hidden=!masters.length;
    libraryField.hidden=Boolean(source)||!context?.library.length;
    $('template-source-summary').hidden=!source;
    importStatus.textContent=masters.length?'已识别 '+masters.length+' 套系列母版':
      source?.sources.map(file=>file.name).join('、')||'';
    if(masters.length)ratio.value='16:9';
  }
  function updateModes(){
    ratio.disabled=mode.disabled=Boolean(source?.masters?.length||source?.presentation);
  }
  function setBusy(value){
    busy=value;
    controls.forEach(control=>{control.disabled=value;});
    if(!value)updateModes();
  }
  function resetDraft(){
    markdown.value='';
    mode.value='native';
    filePicker.value='';
    folderPicker.value='';
    libraryPicker.replaceChildren();
    setSource(undefined);
    delete drop.dataset.dragging;
    result.replaceChildren();
    result.hidden=true;
    status.textContent='';
    status.hidden=true;
    setBusy(false);
  }
  async function request(details, text, linked) {
    const {folder}=details;
    const body={folder,markdown:text,ratio:ratio.value,mode:mode.value,documents:[]};
    const uploadId=async file=>file?(await upload(file,folder)).id:undefined;
    const master=source?.masters?.[masterPicker.value];
    if(master){
      const [content,theme,bodyHtml,logo]=await Promise.all([
        readDesignFile(master.content),readDesignFile(master.theme,20000),readDesignFile(master.body),uploadId(master.logo)
      ]);
      body.master={label:master.label,content,theme,body:bodyHtml,logo};
    }else if(source?.presentation || (linked?.kind==='文档' && /\.pptx$/i.test(linked.title))){
      body.presentation=source?.presentation?await uploadId(source.presentation):linked.id;
    }else{
      const [reference,documents]=await Promise.all([
        uploadId(source?.reference),Promise.all((source?.documents || []).map(uploadId))
      ]);
      body.reference=reference || (linked?.kind==='图片' ? linked.id : undefined);
      body.documents=linked?.kind==='文档' ? [...new Set([linked.id,...documents])].slice(0,3) : documents;
    }
    if(active(details))return api('template-markdown',body);
  }
  function inputField(label,value,onChange,options={}){
    const box=document.createElement('label'), caption=document.createElement('span');
    const field=document.createElement(options.rows?'textarea':'input');
    box.className='template-field';caption.textContent=label;
    Object.assign(field,options);field.value=value;
    field.addEventListener('input',()=>{
      if(field.type==='number'){
        if(field.value!==''&&field.validity.valid)onChange(field.valueAsNumber);
      }else onChange(field.value);
    });
    box.append(caption,field);
    return box;
  }
  function selectField(label, choices, current, onChange){
    const box=document.createElement('label'), caption=document.createElement('span'), field=document.createElement('select');
    box.className='template-field';caption.textContent=label;
    field.setAttribute('aria-label',label);
    field.append(...choices.map(([key,text])=>new Option(text,key)));field.value=current;
    field.onchange=()=>onChange(field.value);
    box.append(caption,field);return box;
  }

  function drawDraft(project,notes,details) {
    const textGroups=editableTemplateLayers(project);
    let title=details.template?.title ?? project.name, shot=project.scenes[0], dragging;
    const initialLayer=()=>project.ppt_style||textGroups.length?undefined:shot.layers.find(layer=>layer.type==='text');
    let selected=initialLayer();
    const preview=makeStage(project), fields=document.createElement('div'), store=document.createElement('button');
    const layout=document.createElement('details'), summary=document.createElement('summary'), controls=document.createElement('div');
    preview.dataset.ratio=project.ratio;
    preview.dataset.templatePreview='true';
    preview.classList.add('template-edit-preview');
    fields.className='template-edit-fields';
    summary.textContent='镜头与图层';controls.className='template-edit-fields';layout.append(summary,controls);
    layout.open=!textGroups.length||project.scenes.length>1;
    store.type='button';store.className='accent primary';store.textContent=details.template?'保存模板':'存入模板库';
    const textInputs=[];
    const refresh=()=>{
      paint(preview,{...project,scenes:[{...shot,start:0}],episode:undefined},representativeTime(shot,selected),assetURL,selected?.id);
      for(const [layer,input] of textInputs){
        if(document.activeElement!==input)input.value=templateFieldValue(project,layer);
      }
    };

    function changePosition(layer, axis, next){
      const delta=next-layer[axis];layer[axis]=next;
      for(const key of layer.keys||[])key[axis]+=delta;
      for(const {fields} of layer.changes||[])if(axis in fields)fields[axis]+=delta;
    }
    function properties(){
      const number=(label,key,min,max,step=1)=>inputField(label,selected[key],value=>{
        if(key==='x'||key==='y')changePosition(selected,key,value);
        else selected[key]=value;
        refresh();
      },{type:'number',min,max,step});
      const all=[];
      const images=details.library.filter(item=>item.kind==='图片').map(item=>[item.id,item.title]);
      const imageChoices=current=>images.some(([key])=>key===current)||!current ? images : [[current,'当前图片'],...images];
      if(project.scenes.length>1)all.push(selectField('预览镜头',project.scenes.map(item=>[item.id,item.name]),shot.id,id=>{
        shot=project.scenes.find(item=>item.id===id);selected=initialLayer();properties();refresh();
      }));
      if(shot.layers.length)all.push(selectField('图层',[['','选择图层'],...shot.layers.map(item=>[item.id,item.name])],selected?.id||'',id=>{
        selected=shot.layers.find(item=>item.id===id);properties();refresh();
      }));
      if(selected?.type==='text'){
        const content=inputField('图层文字',templateFieldValue(project,selected),value=>{
          setTemplateText([selected],value);refresh();
        },{maxLength:1500,rows:3});
        content.classList.add('template-layer-text');all.push(content);
      }
      const background=project.background||shot.background||shot;
      const colorKey=background===shot?'bg':'color';
      all.push(inputField(project.background?'统一背景色':'镜头背景色',background[colorKey],value=>{
        background[colorKey]=value;refresh();
      },{type:'color'}));
      if(images.length || background!==shot && background.asset){
        const current=background===shot?'':background.asset||'';
        all.push(selectField(project.background?'统一背景图':'镜头背景图',[['','纯色背景'],...imageChoices(current)],current,asset=>{
          if(asset){
            const backdrop=background===shot ? (shot.background={color:shot.bg}) : background;
            backdrop.asset=asset;backdrop.fit=backdrop.fit||'cover';
          }else if(background!==shot)delete background.asset;
          properties();refresh();
        }));
      }
      if(selected){
        all.push(inputField('图层名称',selected.name,value=>{selected.name=value;},{maxLength:100}),
          number('横向位置', 'x',-1920,3840,'any'),number('纵向位置','y',-1080,2160,'any'),
          number('宽度','w',selected.type==='shape'?1:4,3840,'any'),
          number('高度','h',selected.type==='shape'?1:4,2160,'any'),number('透明度','opacity',0,1,'any'));
        if(selected.type==='text')all.push(number('字号','size',8,900,'any'));
        if(selected.type!=='image')all.push(inputField('图层颜色',selected.color,value=>{
          selected.color=value;refresh();
        },{type:'color'}));
        else if(images.length)all.push(selectField('替换图层图片',imageChoices(selected.asset),selected.asset,id=>{
          selected.asset=id;refresh();
        }));
      }
      controls.replaceChildren(...all);
    }
    preview.onpointerdown=event=>{
      if(event.button!==0)return;
      const element=event.target.closest('[data-id]');
      selected=shot.layers.find(item=>item.id===element?.dataset.id);
      if(selected){
        layout.open=true;
        if(event.isPrimary&&!selected.locked){
          const box=preview.getBoundingClientRect();
          dragging={id:event.pointerId,x:event.clientX,y:event.clientY,left:selected.x,top:selected.y,width:box.width,height:box.height};
          preview.setPointerCapture(event.pointerId);
        }
      }
      properties();refresh();
    };
    preview.onpointermove=event=>{
      if(dragging?.id!==event.pointerId)return;
      const touch=dragging;
      changePosition(selected,'x',Math.max(-1920,Math.min(3840,Math.round(touch.left+1920*(event.clientX-touch.x)/touch.width))));
      changePosition(selected,'y',Math.max(-1080,Math.min(2160,Math.round(touch.top+1080*(event.clientY-touch.y)/touch.height))));
      refresh();
    };
    preview.onlostpointercapture=()=>{dragging=undefined;properties();};
    fields.append(inputField('模板名称',title,value=>{title=value;},{maxLength:100}));
    if(project.ppt_style){
      const options=project.ppt_style;
      const pages=project.scenes.filter(s=>s.ppt_page).map(s=>[String(s.ppt_page.number),s.name]);
      fields.append(selectField('画面风格',[['source','保留 PPT 原风格'],['brand','保留品牌风格，优化布局'],
        ['content','仅用内容，重新设计']],options.mode,value=>options.mode=value));
      for(const [key,name,defaults] of [['opening','片头参考',[['0','直接进入正文']]],
        ['body','片中参考',[['0','按分镜内容自动匹配']]],
        ['closing','片尾参考',[['0','保留最后一镜正文'],['-1','沿用片头风格收束']]]]){
        fields.append(selectField(name,[...defaults,...pages],String(options[key]),value=>{
          options[key]=Number(value);
          shot=project.scenes.find(s=>s.ppt_page?.number===(value==='-1'?options.opening:Number(value)))||shot;
          selected=undefined;properties();refresh();
        }));
      }
    }
    for(const layers of textGroups){
      const [layer]=layers;
      const box=inputField(layer.name,templateFieldValue(project,layer),value=>{
        setTemplateText(layers,value);
        refresh();
      },{maxLength:1500});
      textInputs.push([layer,box.querySelector('input')]);
      fields.append(box);
    }
    store.onclick=async()=>{
      if(busy||!active(details))return;
      status.hidden=false;
      if(!title.trim()){status.textContent='请输入模板名称';return;}
      saving=true;
      setBusy(true);
      close.disabled=true;
      store.disabled=true;
      try{
        const name=title.trim();
        const item=await api('template-save',{folder:details.folder,name,project:{...project,name},
          id:details.template?.id,revision:details.template?.revision});
        dialog.close();
        templateLibraryChanged(details.folder);
        await onSaved(item,details.folder,Boolean(details.template));
      }catch(error){
        if(active(details)){status.textContent=error.message;store.disabled=false;}
      }finally{
        saving=false;
        close.disabled=false;
        if(active(details))setBusy(false);
      }
    };
    result.replaceChildren(preview,fields,layout,store);result.hidden=false;
    properties();refresh();
    status.hidden=false;
    status.textContent=notes?.length ? notes.join(' ') : '可在预览里拖动图层，也可以在下方修改文字。';
  }
  async function generate(read){
    if(busy||!dialog.open)return;
    const details=context;
    setBusy(true);
    const hadDraft=!result.hidden;
    result.hidden=true;
    status.hidden=false;status.textContent='正在解析资料并生成草稿…';
    try{
      if(read){
        const next=await read();
        if(!active(details))return;
        setSource(next);
      }
      const text=markdown.value.trim(), linked=!source&&details.library.find(item=>item.id===libraryPicker.value);
      if(!text&&!linked&&!source)throw Error('请上传文件、填写设计说明或引用项目资料');
      const draft=await request(details,text,linked);
      if(!active(details))return;
      const {project,notes}=draft;
      drawDraft(project,notes,details);
      if(read)result.querySelector('input')?.focus({preventScroll:true});
    }catch(error){
      if(active(details)){status.textContent=error.message;result.hidden=!hadDraft;}
    }finally{
      if(active(details))setBusy(false);
    }
  }
  build.onclick=()=>generate();
  drop.onclick=()=>filePicker.click();
  $('load-template-folder').onclick=()=>folderPicker.click();
  filePicker.onchange=()=>{
    const [file]=filePicker.files;filePicker.value='';
    if(file)generate(()=>readTemplateFile(file));
  };
  folderPicker.onchange=()=>{
    const files=[...folderPicker.files];folderPicker.value='';
    if(files.length)generate(()=>recognizeTemplateFolder(files));
  };
  drop.ondragover=event=>{
    if(!event.dataTransfer.types.includes('Files'))return;
    event.preventDefault();event.dataTransfer.dropEffect=busy?'none':'copy';
    if(!busy)drop.dataset.dragging='true';
  };
  drop.ondragleave=()=>{delete drop.dataset.dragging;};
  drop.ondrop=event=>{
    event.preventDefault();
    delete drop.dataset.dragging;
    if(busy||!event.dataTransfer.files.length)return;
    generate(()=>{
      if(event.dataTransfer.files.length!==1)throw Error('请一次上传一个模板文件');
      return readTemplateFile(event.dataTransfer.files[0]);
    });
  };
  $('clear-template-source').onclick=()=>{
    setSource(undefined);
    ratio.value=context.ratio;
    updateModes();
    status.hidden=result.hidden;
    if(!result.hidden)status.textContent='可以继续编辑并保存当前草稿。';
  };

  return ({folder,ratio:initialRatio='16:9',assets=[],template})=>{
    if(saving||dialog.open)return;
    context={folder,ratio:initialRatio,template,library:assets.filter(item=>!item.library_hidden&&['文档','图片'].includes(item.kind)&&item.reusable!==false)};
    resetDraft();
    libraryPicker.replaceChildren(new Option('无',''),...context.library.map(item=>new Option(item.title,item.id)));
    ratio.value=initialRatio;
    $('markdown-template-title').textContent=template?'编辑模板':'新建可编辑模板';
    $('template-source').hidden=Boolean(template);
    $('template-generation').hidden=Boolean(template);
    $('template-generation').open=false;
    dialog.showModal();
    dialog.scrollTop=0;
    if(template)drawDraft(structuredClone(template.project),[],context);
  };
}
