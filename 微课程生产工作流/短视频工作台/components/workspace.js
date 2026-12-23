import {icon,mountIcons} from './icons.js';
import {refresh} from '../vendor/taste/motion/motion.js';
import {mountAll,unmountAll} from '../vendor/taste/moments/moments.js';

const byId=id=>document.getElementById(id);

export function setupNavigation(){
  mountIcons();
  const shell=byId('shell'), panel=byId('sidebar'), toggle=byId('toggle-nav');
  const shade=byId('nav-shade'), close=byId('close-nav');
  const compact=matchMedia('(max-width: 900px)');
  let drawer=false, collapsed=false;
  function sync(){
    const mobile=compact.matches;
    const open=mobile?drawer:!collapsed;
    shell.classList.toggle('nav-collapsed',!mobile&&collapsed);
    shell.classList.toggle('drawer-open',mobile&&drawer);
    panel.inert=!open;
    shade.hidden=!mobile||!drawer;
    for(const section of shell.querySelectorAll(':scope > header, :scope > main, #review-dock')){
      section.inert=mobile&&drawer;
    }
    toggle.setAttribute('aria-expanded',String(open));
    toggle.title=open?'收起项目导航':'展开项目导航';
    toggle.setAttribute('aria-label',toggle.title);
    toggle.replaceChildren(icon(mobile?'menu':'panel-left'));
  }
  function dismiss(){
    if(!drawer)return;
    drawer=false;
    sync();
    toggle.focus({preventScroll:true});
  }
  toggle.onclick=()=>{
    if(compact.matches)drawer=true;
    else collapsed=!collapsed;
    sync();
    if(drawer)close.focus();
  };
  shade.onclick=close.onclick=dismiss;
  panel.addEventListener('click',event=>{
    if(event.target.closest('.sidebar-shortcuts > *, #new-chat, .conversation-link, .deleted-link, .folder-heading:not([aria-current])'))dismiss();
  });
  document.addEventListener('keydown',event=>{
    if(drawer&&event.key==='Escape'&&!document.querySelector('dialog[open]')&&
      !event.target.closest('.conversation-name-edit'))dismiss();
  });
  compact.addEventListener('change',()=>{drawer=false;sync();});
  sync();
}

// The greeting and shortcuts surround the same live composer used in a thread.
export function welcomeLayout(active,replace=false){
  const main=byId('main'), actions=byId('start-actions');
  const pane=byId('workspace-pane');
  if(!replace&&main.classList.contains('start-screen')===active)return;
  main.scrollTop=0;
  main.classList.toggle('start-screen',active);
  pane.classList.toggle('hero',active);
  pane.toggleAttribute('data-enter',active);
  unmountAll(main);
  actions.replaceChildren();
  actions.hidden=true;
}
export function showGreeting(welcome){
  const actions=byId('start-actions'), choices=welcome.querySelector('.welcome-actions');
  if(choices)actions.replaceChildren(choices);
  actions.hidden=!choices;
  byId('conversation-latest').hidden=true;
  document.documentElement.classList.add('m-enter');
  setTimeout(()=>document.documentElement.classList.add('m-enter-done'),700);
  // This SPA inserts its greeting after the document-wide initial scan.
  mountAll(welcome).then(()=>{
    if(welcome.isConnected)refresh();
    else unmountAll(welcome);
  });
}

export function templateSwitcher(root,selected,onSelect){
  const bar=document.createElement('div');
  bar.className='library-switch';
  bar.setAttribute('role','group');
  bar.setAttribute('aria-label','切换模板来源');
  const entries=[['built-in-templates','内置视频模板','layers-3'],['project-templates','自制模板','folder'],['default-layouts','内置版式','layout-template']];
  function activate(key){
    for(const [name] of entries){
      const panel=root.querySelector('.'+name);
      panel.hidden=name!==key;
      if(panel.hidden)panel.querySelectorAll('video').forEach(video=>video.pause());
      bar.querySelector('[aria-controls="'+name+'"]').setAttribute('aria-pressed',String(!panel.hidden));
    }
    onSelect(key);
  }
  for(const [name,label,glyph] of entries){
    root.querySelector('.'+name).id=name;
    const button=document.createElement('button');
    button.type='button';
    button.append(icon(glyph),label);
    button.setAttribute('aria-controls',name);
    button.onclick=()=>activate(name);
    bar.append(button);
  }
  root.prepend(bar);
  activate(selected||entries[0][0]);
}
