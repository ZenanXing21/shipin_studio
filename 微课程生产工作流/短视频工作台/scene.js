import {paintArt} from './code-art.js';
export const clamp = (n, min, max) => Math.max(min, Math.min(max, n));

// A native character is one actor even when the user clicks just its eye.
// Groups are stored in parent-first order by the project validator.
export function mirrorTarget(shot, layer, selection) {
  const groups = shot.groups || [];
  const isActor = group => ['character-code','logo-character'].includes(group.motion_component);
  let group = groups.includes(selection) ? selection : null;
  if (layer) {
    let parent = groups.find(item=>item.id===layer.group);
    while (parent) {
      if (isActor(parent)) {group=parent;break;}
      parent=groups.find(item=>item.id===parent.parent);
    }
  }
  const members = new Set(group ? [group.id] : []);
  for (const item of groups) if (members.has(item.parent)) members.add(item.id);
  const parts = shot.layers.filter(item=>item.type!=='text' && (group ? members.has(item.group) : item===layer));
  return {group, parts, actor: Boolean(group && isActor(group))};
}

export function mirrorHorizontally(parts, rig) {
  if (!parts.length) return false;
  // Reflect the whole path about the rest pose. Reflecting each limb about
  // its own centre would leave the shoulder and hand on opposite sides.
  const axis = Math.min(...parts.map(item=>item.x)) + Math.max(...parts.map(item=>item.x+item.w));
  const updates = [];
  for (const layer of parts) {
    const frames = [layer, ...(layer.keys||[]), ...(layer.changes||[]).map(change=>change.fields)];
    for (const frame of frames) {
      const patch = {};
      if (frame.x!=null) {
        patch.x=+(axis-frame.x-(frame.w??layer.w)).toFixed(8);
        if (patch.x < -1920 || patch.x > 3840) return false;
      }
      if (frame.dx!=null) patch.dx=-frame.dx;
      if (frame.rotation!=null) patch.rotation=-frame.rotation;
      updates.push([frame,patch]);
    }
  }
  for (const [frame,patch] of updates) Object.assign(frame,patch);
  if(rig?.type==='rigged-character'){
    rig.bounds[0]=axis-rig.bounds[0]-rig.bounds[2];
    rig.facing=-rig.facing;
    rig.shoulder[0]=axis-rig.shoulder[0];
    for(const point of rig.contacts)point[1]=axis-point[1];
  }
  for (const layer of parts) {
    if (layer.flip_x) delete layer.flip_x;
    else layer.flip_x=true;
  }
  return true;
}
const ms = time => +time.toFixed(3);

export function* shotWindows(project) {
  let cursor = 0;
  for (const shot of project.scenes) {
    const start = shot.start ?? cursor;
    const end = ms(start + shot.duration);
    yield {shot,start,end};
    cursor = Math.max(cursor,end);
  }
}

export function duration(project) {
  let total = project.canvas_duration ?? 0;
  for (const {end} of shotWindows(project)) total = Math.max(total,end);
  return total;
}

export function exportFrameCount(seconds, fps) {
  // Times in the project are rounded to milliseconds. A rounded-up frame
  // boundary must not create one blank frame after all layers have ended.
  return Math.max(1, Math.ceil((seconds - .0005) * fps));
}

export function shotStart(project,shot) {
  for (const window of shotWindows(project)) if (window.shot === shot) return window.start;
}

const fittedText = new WeakMap();
const svgNS = 'http://www.w3.org/2000/svg';
export const pathShapes = new Set(['line','ring','arc','check','route','gauge','outline-rect']);
const shapeClips = {
  triangle:'polygon(50% 0,100% 100%,0 100%)',
  diamond:'polygon(50% 0,100% 50%,50% 100%,0 50%)',
  hexagon:'polygon(22% 0,78% 0,100% 50%,78% 100%,22% 100%,0 50%)',
  spark:'polygon(50% 0,63% 36%,100% 50%,63% 64%,50% 100%,37% 64%,0 50%,37% 36%)',
  pointer:'polygon(4% 0,92% 64%,58% 66%,74% 94%,56% 100%,40% 72%,13% 96%)',
};
const arrowClip = {
  right:'polygon(0 42%,70% 42%,70% 7%,100% 50%,70% 93%,70% 58%,0 58%)',
  left:'polygon(100% 42%,30% 42%,30% 7%,0 50%,30% 93%,30% 58%,100% 58%)',
  down:'polygon(42% 0,42% 70%,7% 70%,50% 100%,93% 70%,58% 70%,58% 0)',
  up:'polygon(42% 100%,42% 30%,7% 30%,50% 0,93% 30%,58% 30%,58% 100%)',
};

const linePaths = {right:'M 6 50 H 94',left:'M 94 50 H 6',down:'M 50 6 V 94',up:'M 50 94 V 6'};
const pointOnArc = (radius,angle) => [50+radius*Math.cos(angle),50+radius*Math.sin(angle)];

function linePath(direction, tilt) {
  if(!tilt||direction==='up'||direction==='down')return linePaths[direction];
  const left='6 '+(50+.44*tilt),right='94 '+(50-.44*tilt);
  return direction==='left'?'M '+right+' L '+left:'M '+left+' L '+right;
}

function arcPath(radius,start,sweep) {
  const first=pointOnArc(radius,start), last=pointOnArc(radius,start+sweep);
  return 'M '+first.join(' ')+' A '+radius+' '+radius+' 0 '+(sweep>Math.PI?1:0)+' 1 '+last.join(' ');
}

function ringPath(radius,start) {
  const first=pointOnArc(radius,start).join(' '), opposite=pointOnArc(radius,start+Math.PI).join(' ');
  const half=' A '+radius+' '+radius+' 0 0 1 ';
  return 'M '+first+half+opposite+half+first;
}

function routePath(direction,tilt) {
  const offset=.44*(tilt||0), from=50+offset, to=50-offset;
  const orient=({left:([x,y])=>[100-x,y],up:([x,y])=>[y,100-x],down:([x,y])=>[y,x]})[direction]||((point)=>point);
  const [start,a,b,end]=[[3,from],[51,from],[49,to],[97,to]].map(point=>orient(point).join(' '));
  return `M ${start} C ${a} ${b} ${end}`;
}

export function paintShape(element, shape, color, progress=1, radius='0px') {
  const kind=shape.shape || 'rect', direction=shape.motion_direction || 'right';
  const outlined=pathShapes.has(kind)||!!shape.ppt_path;
  element.style.border=shape.ppt_border?'max(.45px,'+(shape.ppt_width/19.2)+'cqw) solid '+shape.ppt_border:'';
  element.style.backgroundImage=shape.ppt_process&&shape.ppt_border?
    'linear-gradient(to right,transparent 12%, '+shape.ppt_border+' 12% 13%,transparent 13% 87%,'+shape.ppt_border+' 87% 88%,transparent 88%)':'';
  if(shape.ppt_alpha!=null)color='color-mix(in srgb,'+color+' '+(shape.ppt_alpha*100)+'%,transparent)';
  element.style.backgroundColor=outlined?'transparent':color;
  element.style.borderRadius=kind==='ellipse'?'50%':kind==='pill'?'2000px':radius;
  element.style.clipPath=kind==='arrow'?arrowClip[direction]:shapeClips[kind]||'';
  if(!outlined){
    element.firstElementChild?.remove();
    return;
  }
  let graphic=element.firstElementChild;
  if(!graphic){
    graphic=document.createElementNS(svgNS,'svg');
    graphic.setAttribute('viewBox','0 0 100 100');
    graphic.setAttribute('preserveAspectRatio','none');
    graphic.setAttribute('aria-hidden','true');
    const stroke=document.createElementNS(svgNS,'path'), head=document.createElementNS(svgNS,'path');
    stroke.setAttribute('pathLength','1');
    stroke.setAttribute('fill','none');
    stroke.setAttribute('stroke-linecap','round');
    stroke.setAttribute('stroke-linejoin','round');
    graphic.append(stroke,head);element.append(graphic);
  }
  const [stroke,head]=graphic.children;
  graphic.style.overflow=kind==='outline-rect'?'visible':'';
  if(shape.ppt_path){
    stroke.setAttribute('d',shape.ppt_path);
    stroke.setAttribute('fill',shape.ppt_line?'none':color);
    stroke.setAttribute('stroke',shape.ppt_line?color:'none');
    stroke.setAttribute('vector-effect','non-scaling-stroke');
    stroke.style.strokeWidth=(shape.ppt_line/19.2)+'cqw';
    stroke.style.strokeDasharray=progress<1?'1 1':'none';
    stroke.style.strokeDashoffset=1-progress;
    graphic.style.visibility=progress>0?'visible':'hidden';
    head.removeAttribute('d');
    return;
  }
  stroke.setAttribute('fill','none');
  const width=shape.stroke_width??7;
  const size=kind==='arc'?Math.max(18,50-width*1.65):50-width*.65;
  const start=(shape.arc_start??-90)*Math.PI/180;
  const sweep=(shape.arc_sweep??245)*Math.PI/180;
  const circular=kind==='arc'||kind==='gauge';
  const path=kind==='ring'||circular&&sweep>=Math.PI*2?ringPath(size,start)
    :circular?arcPath(size,start,sweep):kind==='check'?'M 13 54 L 39 79 L 87 22'
    :kind==='outline-rect'?'M 0 0 H 100 V 100 H 0 Z'
    :kind==='route'?routePath(direction,shape.line_tilt):linePath(direction,shape.line_tilt);
  if(stroke.getAttribute('d')!==path)stroke.setAttribute('d',path);
  stroke.setAttribute('stroke',color);
  stroke.setAttribute('stroke-width',width);
  stroke.setAttribute('vector-effect',kind==='route'||kind==='outline-rect'?'non-scaling-stroke':'none');
  stroke.style.strokeWidth=kind==='outline-rect'?(width/19.2)+'cqw':kind==='route'?(width*.036)+'cqw':'';
  stroke.style.strokeDasharray=progress<1?'1 1':'none';
  stroke.style.strokeDashoffset=1-progress;
  graphic.style.visibility=progress>0&&(!circular||sweep>0)?'visible':'hidden';
  head.removeAttribute('stroke');
  if(kind==='arc'){
    const angle=start+sweep*progress;
    const [x,y]=pointOnArc(size,angle);
    const dx=-Math.sin(angle),dy=Math.cos(angle);
    const tip=Math.max(3,width*1.42), flank=Math.max(2.2,width*.78);
    head.setAttribute('d','M '+[x+dx*tip,y+dy*tip].join(' ')+' L '+
      [x-dx*tip+dy*flank,y-dy*tip-dx*flank].join(' ')+' L '+
      [x-dx*tip-dy*flank,y-dy*tip+dx*flank].join(' ')+' Z');
    head.setAttribute('fill',color);
  }else if(kind==='route'&&progress>0&&progress<1){
    const point=stroke.getPointAtLength(stroke.getTotalLength()*progress);
    head.setAttribute('d',`M ${point.x} ${point.y} h .01`);
    head.setAttribute('fill','none');
    head.setAttribute('stroke',color);
    head.setAttribute('stroke-linecap','round');
    head.setAttribute('vector-effect','non-scaling-stroke');
    head.style.strokeWidth=(width*.077)+'cqw';
  }else if(head.hasAttribute('d'))head.removeAttribute('d');
}

function countedText(text,progress) {
  if(progress===1)return text;
  const value=/^(-?\d+)(?:\.(\d+))?((?:\s*[^\d\n]+)?)$/.exec(text);
  if(!value)return text;
  return (Number(value[1]+(value[2]?'.'+value[2]:''))*progress).toFixed(value[2]?.length??0)+value[3];
}

export function shotAt(project, time) {
  let earliest, previous, active, lastEnding;
  for (const window of shotWindows(project)) {
    if (!earliest || window.start < earliest.start) earliest = window;
    if (!lastEnding || window.end > lastEnding.end || window.end === lastEnding.end && window.start >= lastEnding.start) lastEnding = window;
    if (time < window.start) continue;
    if (!previous || window.start >= previous.start) previous = window;
    if (time < window.end && (!active || window.start >= active.start)) active = window;
  }
  if (!active && time === lastEnding.end && time >= (project.canvas_duration ?? 0)) active = lastEnding;
  const {shot,start} = active || previous || earliest;
  return {shot,offset:start,local:clamp(time-start,0,shot.duration-.000001),gap:!active};
}

export function pictureFrame(project, time) {
  const frame = shotAt(project, time);
  if (!['paragraph','logic'].includes(project.generation?.shot_granularity)) return frame;
  if (frame.gap) return {...frame, hold:true};
  const cues = project.captions;
  let left = 0, right = cues.length;
  while (left < right) {
    const middle = (left + right) >>> 1;
    if (cues[middle].start <= time) left = middle + 1;
    else right = middle;
  }
  const previous = cues[left-1];
  if (previous && previous.end <= time && previous.end > frame.offset) {
    return {...frame, local:Math.min(frame.local, Math.max(0, previous.end - frame.offset - .000001))};
  }
  return frame;
}

function frameMix(time, before, after) {
  const p = (time - before.t) / (after.t - before.t);
  if (after.easing === 'smooth') return p*p*(3-2*p);
  if (after.easing === 'in') return p*p*p;
  if (after.easing === 'out') return 1-(1-p)**3;
  return p;
}

export function position(layer, time) {
  const keys = layer.keys;
  if (!keys.length) return {x: layer.x, y: layer.y};
  const before = keys.findLast(key => key.t <= time);
  const after = keys.find(key => key.t > time);
  if (!before || !after) return before || after;
  const mix = frameMix(time, before, after);
  return {x: before.x + (after.x - before.x) * mix, y: before.y + (after.y - before.y) * mix};
}

function changeApplies(change, time) {
  return time + .00049 >= change.start && time + .00049 < change.end;
}

export function overrideAt(item, time, field) {
  return item.changes?.findLast(change => changeApplies(change,time) && Object.hasOwn(change.fields,field))?.fields;
}

export function layerText(layer, shot, override, time=0) {
  if(override!=null)return override;
  if(layer.text_source==='shot_title')return shot.name;
  if(layer.text_source==='title_initial'){
    const title=shot.layers.find(item=>item.template_field==='title');
    const value=title ? (atTime(title,time).text ?? title.text) : shot.name;
    return /^\s*([^\s·：:])\s*[·：:]/u.exec(value)?.[1] || layer.text;
  }
  return layer.text;
}

function atTime(item, time) {
  const fields = {};
  for (const patch of item.changes || []) {
    if (changeApplies(patch,time)) Object.assign(fields, patch.fields);
  }
  return fields;
}

export function animated(layer, name, time, fallback) {
  const keys = layer.keys.filter(key => key[name] != null);
  if (!keys.length) return layer[name] ?? fallback;
  const first = keys.findLast(key => key.t <= time);
  const next = keys.find(key => key.t > time);
  if (!first || !next) return (first || next)[name];
  return first[name] + (next[name] - first[name]) * frameMix(time, first, next);
}

function positionMedia(media, frame) {
  media.style.left = frame ? (frame.x/19.2)+'%' : '';
  media.style.top = frame ? (frame.y/10.8)+'%' : '';
  media.style.width = frame ? (frame.w/19.2)+'%' : '';
  media.style.height = frame ? (frame.h/10.8)+'%' : '';
}

function backgroundVideo(stage, shot, local, assetUrl) {
  let video = stage.querySelector('.shot-video');
  if (!shot.asset) {video?.remove();return;}
  if (!video) {
    video = document.createElement('video');
    video.className = 'shot-video';
    video.muted = true;
    video.playsInline = true;
    video.preload = 'auto';
    const backdrop = stage.querySelector('.shot-backdrop');
    if (backdrop) backdrop.after(video);
    else stage.prepend(video);
  }
  const url = assetUrl(shot.asset);
  video.style.objectFit = shot.fit || 'contain';
  positionMedia(video, shot.media_frame);
  const target = (shot.offset || 0) + local;
  const sync = () => {
    const wanted = Math.min(target, Math.max(0, video.duration - .012));
    if (Number.isFinite(wanted) && Math.abs(video.currentTime - wanted) > .009) video.currentTime = wanted;
  };
  if (video.getAttribute('src') !== url) video.src = url;
  if (video.readyState >= 1) sync();
  video.onloadedmetadata = sync;
}

function backgroundImage(stage, background, assetUrl, frame) {
  let image = stage.querySelector('.shot-backdrop');
  if (!background?.asset) {image?.remove();return;}
  if (!image) {
    image = document.createElement('img');
    image.className = 'shot-backdrop';
    image.alt = '';image.draggable = false;
    stage.prepend(image);
  }
  const url = assetUrl(background.asset);
  if (image.getAttribute('src') !== url) image.src = url;
  image.style.objectFit = background.fit || 'cover';
  positionMedia(image, frame);
}

function fitText(el, layer, viewport) {
  const signature = JSON.stringify([layer.text, layer.size, layer.weight, layer.font, layer.w, layer.h, viewport]);
  if (fittedText.get(el) === signature) return;
  el.style.fontSize = (layer.size / 19.2) + 'cqw';
  const {clientWidth, clientHeight} = el;
  if (!clientWidth || !clientHeight) return;
  const fits = () => el.scrollHeight <= clientHeight && el.scrollWidth <= clientWidth;
  if (!fits()) {
    let low = 0, high = layer.size;
    while (high - low > .5) {
      const size = (low + high) / 2;
      el.style.fontSize = (size / 19.2) + 'cqw';
      if (fits()) low = size;
      else high = size;
    }
    el.style.fontSize = (low / 19.2) + 'cqw';
  }
  fittedText.set(el, signature);
  if (document.fonts.status === 'loading') {
    document.fonts.ready.then(() => {
      if (!el.isConnected || el.hidden || fittedText.get(el) !== signature) return;
      fittedText.delete(el);
      fitText(el, layer, viewport);
    });
  }
}

function visibleAt(layer, patch, time) {
  return !(patch.hidden ?? layer.hidden) && time >= layer.start - .00049 && time + .00049 < layer.end;
}

function boundsAt(layer, patch, time) {
  const xy=position(layer,time), scale=patch.scale ?? animated(layer,'scale',time,1);
  const w=patch.w ?? layer.w, h=patch.h ?? layer.h;
  return [(patch.x ?? xy.x)+(patch.dx||0)+(w-w*scale)/2,
    (patch.y ?? xy.y)+(patch.dy||0)+(h-h*scale)/2,w*scale,h*scale];
}

function coveredWatermark(shot, watermark, patch, time) {
  if(shot.asset)return true;
  const [x,y,w,h]=boundsAt(watermark,patch,time);
  let area=0;
  for(const layer of shot.layers){
    if(layer.watermark||layer.preview_only||layer.chapter||['header','footer'].includes(layer.template_field))continue;
    const change=atTime(layer,time);
    if(!visibleAt(layer,change,time) || (change.opacity ?? animated(layer,'opacity',time,1))<.03)continue;
    if(layer.type==='text'&&!layerText(layer,shot,change.text,time).trim())continue;
    const [a,b,width,height]=boundsAt(layer,change,time);
    area+=Math.max(0,Math.min(x+w,a+width)-Math.max(x,a))*Math.max(0,Math.min(y+h,b+height)-Math.max(y,b));
    if(area/(w*h)>watermark.hide_overlap)return true;
  }
  return false;
}

function chapterAt(shot, time=0) {
  const entries=shot.layers.filter(item=>item.chapter?.part==='label');
  if(!entries.length)return null;
  const glyph=shot.layers.find(item=>item.template_field==='watermark');
  const text=glyph ? layerText(glyph,shot,atTime(glyph,time).text,time) : '';
  return entries.find(item=>item.chapter.key===text)?.chapter ?? entries[0].chapter;
}

function observedChapter(timing, time) {
  if (!timing?.length) return null;
  const index = timing.findIndex(row => row.t > time);
  if (index < 0) return timing.at(-1);
  if (index === 0) return timing[0];
  const earlier = timing[index - 1], later = timing[index];
  if (earlier.active !== later.active) return earlier;
  const mix = (time - earlier.t) / (later.t - earlier.t);
  return {active: earlier.active, fills: earlier.fills.map((fill, i) => fill + (later.fills[i] - fill) * mix)};
}

function chapterProgress(project, shot, local, active, preview) {
  if(preview)return .3;
  const current=project.scenes.indexOf(shot);
  const sameChapter=scene=>!scene.chapter_timing?.length && chapterAt(scene)?.key===active.key;
  let before=0, total=shot.duration;
  for(let i=current-1;i>=0 && sameChapter(project.scenes[i]);i--)before+=project.scenes[i].duration;
  for(let i=current+1;i<project.scenes.length && sameChapter(project.scenes[i]);i++)total+=project.scenes[i].duration;
  return clamp((before+local)/(before+total),0,1);
}

function paintEpisodeProgress(stage, project, shot, time) {
  let footer=stage.querySelector('.episode-progress');
  if (!project.episode) {footer?.remove();return;}
  const timeline=new Map(project.episode.chapters.map(({id,name})=>[id,{name,total:0,played:0}]));
  let active;
  for (const {shot:scene,start,end} of shotWindows(project)) {
    const section=timeline.get(scene.episode_chapter) || timeline.values().next().value;
    section.total+=scene.duration;
    section.played+=clamp(time-start,0,end-start);
    if (scene===shot) active=section;
  }
  const sections=[...timeline.values()].filter(item=>item.total>0);
  const names=JSON.stringify(sections.map(section=>section.name));
  if (!footer) {
    footer=document.createElement('div');
    footer.className='episode-progress';
    stage.append(footer);
  }
  if (footer.dataset.names!==names) {
    footer.dataset.names=names;
    footer.replaceChildren(...sections.map(({name})=>{
      const item=document.createElement('div'), label=document.createElement('span'), rail=document.createElement('div');
      label.textContent=name;label.title=name;
      rail.append(document.createElement('i'));
      item.append(label,rail);
      return item;
    }));
  }
  footer.style.setProperty('--chapter-fill',project.progress_bar?.color || '#2FA37E');
  sections.forEach((section,i)=>{
    const item=footer.children[i];
    item.classList.toggle('current',section===active);
    item.classList.toggle('complete',section!==active&&section.played>=section.total);
    item.lastElementChild.firstElementChild.style.transform=`scaleX(${clamp(section.played/section.total,0,1).toFixed(3)})`;
  });
}

function layerColor(layer, time, patch, preview) {
  if (preview && preview.target === (overrideAt(layer,time,'color') || layer)) return preview.value;
  return patch.color ?? layer.color;
}

function beatFocus(shot, time, colorPreview) {
  const labels = new Map(), accents = new Map(), focus = new Map();
  for (const layer of shot.layers) {
    if (!layer.group || !['label','accent'].includes(layer.beat?.part)) continue;
    const patch = atTime(layer, time);
    if (layer.beat.part === 'accent' && !(patch.hidden ?? layer.hidden)) {
      accents.set(layer.beat.id, layerColor(layer,time,patch,colorPreview));
    }
    if (layer.beat.part === 'label' && visibleAt(layer, patch, time)) {
      const list = labels.get(layer.group) || [];
      list.push(layer);
      labels.set(layer.group, list);
    }
  }
  for (const [group, list] of labels) {
    list.sort((a,b)=>b.start-a.start);
    const [current, previous] = list;
    const mix = clamp((time-current.start)/.15,0,1);
    focus.set(group, {current:current.beat.id, previous:previous?.beat.id, mix});
  }
  return {focus, accents};
}

const blankCanvas = {bg:'#101b17',layers:[]};

export function shotBackground(project, shot, local) {
  const change = shot.changes?.findLast(item => changeApplies(item,local) &&
    (Object.hasOwn(item.fields,'bg') || Object.hasOwn(item.fields,'background')))?.fields;
  if (change?.bg) return {target:change, key:'bg'};
  const image = change?.background || project.background || shot.background;
  return {image, target:image || shot, key:image ? 'color' : 'bg'};
}

export function captionAt(project, time) {
  return project.captions.find(cue => time >= cue.start && time < cue.end);
}

// The monitor and the MP4 renderer use the same centre anchor. CSS clamps
// the actual text box after wrapping, including when another cue uses this position.
export function placeCaption(subtitle, position) {
  subtitle.classList.toggle('placed-caption', Boolean(position));
  subtitle.style.setProperty('--caption-x', position ? position.x / 19.2 + 'cqw' : '');
  subtitle.style.setProperty('--caption-y', position ? position.y / 10.8 + 'cqh' : '');
}

let tintSequence = 0;
// Keep the original alpha and luminance detail. Each stage (including comparison previews)
// owns its filter definitions, so removing a preview never invalidates another scene.
function tintFilter(stage, color) {
  const key = color.slice(1).toLowerCase();
  let filter = stage.querySelector('filter[data-tint="'+key+'"]');
  if (!filter) {
    let defs = stage.querySelector('.tint-definitions');
    if (!defs) {
      defs = document.createElementNS(svgNS,'svg');
      defs.setAttribute('class','tint-definitions');
      defs.style.cssText='position:absolute;width:0;height:0;pointer-events:none';
      stage.append(defs);
    }
    filter = document.createElementNS(svgNS,'filter');
    filter.id='studio-tint-'+(++tintSequence);
    filter.dataset.tint=key;
    filter.setAttribute('color-interpolation-filters','sRGB');
    const matrix=document.createElementNS(svgNS,'feColorMatrix');
    matrix.setAttribute('type','matrix');
    const rows=key.match(/../g).map(hex=>'.085 .286 .029 0 '+(parseInt(hex,16)/255-.2));
    matrix.setAttribute('values',[...rows,'0 0 0 1 0'].join(' '));
    filter.append(matrix);
    defs.append(filter);
  }
  return 'url(#'+filter.id+')';
}

function paintRegions(stage, shot, local) {
  const boxes = new Map();
  for (const change of shot.changes||[]) {
    const box=change.fields.region_tint;
    if (box && changeApplies(change,local)) {
      const key=[box.x,box.y,box.w,box.h].join(',');
      boxes.delete(key);
      boxes.set(key,box);
    }
  }
  const previous=[...stage.querySelectorAll('.region-tint')];
  let index=0;
  for (const box of boxes.values()) {
    const panel=previous[index++] || document.createElement('div');
    panel.className='region-tint';
    Object.assign(panel.style,{left:box.x/19.2+'%',top:box.y/10.8+'%',width:box.w/19.2+'%',height:box.h/10.8+'%',
      backdropFilter:tintFilter(stage,box.color)});
    if (!panel.parentNode) stage.append(panel);
  }
  for (const panel of previous.slice(index)) panel.remove();
}

function fadeThroughBackground(stage, project, frame, time, assetUrl, old) {
  const length = frame.shot.transition_in;
  if (!length || frame.gap || time <= 0 || frame.local >= length || frame.shot.asset) return;
  const previousTime = frame.offset - .001;
  if (previousTime < 0) return;
  const previous = pictureFrame(project, previousTime);
  if ((previous.gap && !previous.hold) || previous.shot.asset || previous.shot.id === frame.shot.id) return;
  const cover = old || document.createElement('div');
  cover.className = 'cut-dissolve';
  cover.setAttribute('aria-hidden', 'true');
  const progress = clamp(frame.local / length, 0, 1);
  const half = progress < .5 ? progress * 2 : progress * 2 - 1;
  const remaining = 1 - half * half * (3 - 2 * half);
  cover.style.background = stage.style.background;
  cover.style.opacity = progress < .5 ? 1 : remaining;
  stage.append(cover);
  if (progress < .5) {
    const layer = cover.firstElementChild || makeStage(project);
    if (!layer.parentNode) cover.append(layer);
    layer.style.opacity = remaining;
    paint(layer, project, previousTime, assetUrl, '', null, true);
  } else {
    cover.firstElementChild?.remove();
  }
}

function textureTriangle(ctx, texture, p, q, r) {
  const [su,sv,x0,y0] = p;
  const [du,dv] = [q[0]-su,q[1]-sv];
  const [eu,ev] = [r[0]-su,r[1]-sv];
  const determinant = du*ev-dv*eu;
  if (!determinant) return;
  const [dx,dy,ex,ey] = [q[2]-x0,q[3]-y0,r[2]-x0,r[3]-y0];
  const a = (dx*ev-ex*dv)/determinant, b = (dy*ev-ey*dv)/determinant;
  const c = (ex*du-dx*eu)/determinant, d = (ey*du-dy*eu)/determinant;
  const cx = (x0+q[2]+r[2])/3, cy = (y0+q[3]+r[3])/3;
  ctx.save();
  ctx.beginPath();
  for (const [i,point] of [p,q,r].entries()) {
    const x = point[2]-cx, y = point[3]-cy;
    const extra = .63/Math.max(1,Math.hypot(x,y));
    ctx[i ? 'lineTo' : 'moveTo'](cx+x*(1+extra),cy+y*(1+extra));
  }
  ctx.closePath();
  ctx.clip();
  ctx.setTransform(a,b,c,d,x0-a*su-c*sv,y0-b*su-d*sv);
  const left = Math.max(0,Math.floor(Math.min(p[0],q[0],r[0])-2));
  const top = Math.max(0,Math.floor(Math.min(p[1],q[1],r[1])-2));
  const width = Math.min(texture.naturalWidth,Math.ceil(Math.max(p[0],q[0],r[0])+2))-left;
  const height = Math.min(texture.naturalHeight,Math.ceil(Math.max(p[1],q[1],r[1])+2))-top;
  if(width>0 && height>0)ctx.drawImage(texture,left,top,width,height,left,top,width,height);
  ctx.restore();
}

function paintCharacterSkin(canvas, stage, layer, textureUrl, skin, controls, local, order, patch) {
  canvas.className = 'element rig-skin';
  Object.assign(canvas.style,{inset:'0',width:'100%',height:'100%',zIndex:order+1,pointerEvents:'none',
    opacity:patch.opacity ?? animated(layer,'opacity',local,1)});
  if (canvas.textureUrl !== textureUrl) {
    const texture = new Image();
    texture.src = textureUrl;
    canvas.textureUrl = textureUrl;
    canvas.texture = texture;
    canvas.textureReady = texture.decode();
    canvas.textureReady.catch(()=>{});
  }
  const token = {};
  canvas.skinToken = token;
  const texture = canvas.texture;
  const draw = () => {
    if(canvas.skinToken!==token || canvas.hidden) return;
    const width = Math.max(1,stage.clientWidth),height = Math.max(1,stage.clientHeight);
    if(canvas.width!==width)canvas.width=width;
    if(canvas.height!==height)canvas.height=height;
    const ctx = canvas.getContext('2d');
    ctx.clearRect(0,0,width,height);
    const transforms = skin.bones.map(name => {
      const bone = controls.get(name);
      if(!bone)return null;
      const fields = atTime(bone,local), pos = position(bone,local);
      const turn = (fields.rotation ?? animated(bone,'rotation',local,0))*Math.PI/180;
      const size = fields.scale ?? animated(bone,'scale',local,1);
      const a = size*Math.cos(turn), b = size*Math.sin(turn);
      const sx = bone.x+bone.w/2, sy = bone.y+bone.h/2;
      const x = (fields.x ?? pos.x)+(fields.dx||0)+(fields.w ?? bone.w)/2;
      const y = (fields.y ?? pos.y)+(fields.dy||0)+(fields.h ?? bone.h)/2;
      return [a,b,x-a*sx+b*sy,y-b*sx-a*sy];
    });
    if(transforms.every(pose => !pose || (Math.abs(pose[0]-1)<1e-6 && pose.slice(1).every(value=>Math.abs(value)<1e-6)))){
      // Preserve the original raster exactly while the rig holds its pose.
      const sx = width/1920, sy = height/1080;
      ctx.save();
      ctx.translate((layer.x+(layer.flip_x?layer.w:0))*sx,layer.y*sy);
      if(layer.flip_x)ctx.scale(-1,1);
      ctx.drawImage(texture,0,0,layer.w*sx,layer.h*sy);
      ctx.restore();
      return;
    }
    const points = skin.vertices.map(([u,v,weights]) => {
      const x = layer.x+(layer.flip_x?1-u:u)*layer.w, y = layer.y+v*layer.h;
      let xx=0, yy=0;
      for(const [id,weight] of weights){
        const pose = transforms[id];
        xx += (pose ? pose[0]*x-pose[1]*y+pose[2] : x)*weight;
        yy += (pose ? pose[1]*x+pose[0]*y+pose[3] : y)*weight;
      }
      return [u*texture.naturalWidth,v*texture.naturalHeight,xx*width/1920,yy*height/1080];
    });
    for(const [a,b,c] of skin.triangles)textureTriangle(ctx,texture,points[a],points[b],points[c]);
  };
  if(texture.complete && texture.naturalWidth){
    draw();
    canvas.skinReady = Promise.resolve();
  }else{
    canvas.skinReady = canvas.textureReady.then(draw);
    canvas.skinReady.catch(()=>{});
  }
}

export function paint(stage, project, time, assetUrl, selected = '', colorPreview = null, pictureOnly = false) {
  const old = stage.querySelector(':scope > .cut-dissolve');
  old?.remove();
  const frame = pictureFrame(project,time);
  const {local} = frame;
  const shot = frame.gap && !frame.hold ? blankCanvas : frame.shot;
  const viewport = stage.clientWidth + 'x' + stage.clientHeight;
  const {image,target,key} = shotBackground(project,shot,local);
  const baseColor = colorPreview?.target === target ? colorPreview.value : target[key] || shot.bg;
  const mediaTint=overrideAt(shot,local,'media_tint')?.media_tint;
  stage.style.background = mediaTint || baseColor;
  backgroundImage(stage, image, assetUrl, shot.media_frame);
  backgroundVideo(stage, shot, local, assetUrl);
  for(const media of stage.querySelectorAll('.shot-video,.shot-backdrop')){
    media.style.filter = mediaTint ? tintFilter(stage,mediaTint) : '';
  }
  const preview=stage.dataset.templatePreview==='true';
  const observed=project.episode ? null : observedChapter(shot.chapter_timing,local);
  const chapter=project.episode || observed ? null : chapterAt(shot,local);
  const progress=chapter ? chapterProgress(project,shot,local,chapter,preview) : 0;
  const {focus, accents} = beatFocus(shot, local, colorPreview);
  for (const previous of [...stage.children]) {
    if (previous.dataset.id && !shot.layers.some(layer => layer.id === previous.dataset.id)) previous.remove();
  }
  const rigs = new Map();
  for(const group of shot.groups || []){
    const skin = group.rig?.look?.mesh;
    if(!skin || !shot.layers.some(layer=>layer.group===group.id && layer.rig_skin))continue;
    const bones = new Set(skin.bones);
    rigs.set(group.id,{skin,controls:new Map(shot.layers.filter(layer=>layer.group===group.id &&
      layer.type==='image' && bones.has(layer.name)).map(layer=>[layer.name,layer]))});
  }
  shot.layers.forEach((layer, order) => {
    const patch = atTime(layer, local);
    const visibleLayer = {...layer, ...patch, color:layerColor(layer,local,patch,colorPreview)};
    const rig = rigs.get(layer.group), skinLayer = Boolean(rig && layer.rig_skin);
    const control = rig?.controls.get(layer.name) === layer;
    const tag = skinLayer ? 'canvas' : layer.type === 'image' && !control ? 'img' : 'div';
    let el = [...stage.children].find(child => child.dataset.id === layer.id);
    if(el && el.localName!==tag){el.remove();el=null;}
    if (!el) {
      el = document.createElement(tag);
      el.dataset.id = layer.id;
      if (tag === 'img') {
        el.alt = '';
        el.draggable = false;
      }
      stage.append(el);
    }
    if (skinLayer) {
      el.hidden = !visibleAt(layer,patch,local);
      if(!el.hidden)paintCharacterSkin(el,stage,layer,assetUrl(visibleLayer.asset),rig.skin,rig.controls,local,order,patch);
      return;
    }
    if (tag === 'img') {
      const source=assetUrl(visibleLayer.asset);
      if (el.getAttribute('src') !== source) el.src = source;
      el.style.objectFit = visibleLayer.fit || 'contain';
      el.style.objectPosition = '50% ' + (visibleLayer.focus_y ?? 50) + '%';
      el.style.filter = patch.color ? tintFilter(stage,visibleLayer.color) : '';
    }
    let visible = visibleAt(layer,patch,local) && (!layer.preview_only||preview) && !(project.episode&&layer.chapter);
    if(layer.hide_overlap && layer.id!==selected && visible && coveredWatermark(shot,layer,patch,local))visible=false;
    if(layer.chapter && (chapter || observed)){
      const current=observed ? layer.chapter.order===observed.active : layer.chapter.key===chapter.key;
      const completed=observed ? (observed.fills[layer.chapter.order] ?? 0)>=1 && !current : layer.chapter.order<chapter.order;
      if(layer.chapter.part==='highlight')visible=visible&&current;
      if(layer.chapter.part==='fill'){
        const fill=observed ? observed.fills[layer.chapter.order] ?? 0 : completed ? 1 : current ? progress : 0;
        visibleLayer.w*=fill;
        visible=visible&&fill>0;
      }
      if(layer.chapter.part==='label' && !patch.color){
        visibleLayer.color=current ? '#ffffff' : completed ? '#bfbfbf' : visibleLayer.color;
        if(current)visibleLayer.weight=600;
      }
    }
    const active = visible && layer.id === selected;
    el.hidden = !visible;
    const p = clamp((local - layer.start) / (layer.motion_duration ?? .42), 0, 1);
    const ease = layer.motion_ease === 'smooth' ? p*p*(3-2*p) : 1 - (1 - p) ** 3;
    const distance = active ? 0 : (1 - ease) * (layer.motion_distance ?? 2);
    const direction = layer.motion_direction || 'right';
    const dx = layer.motion === 'slide' ? (layer.flip_x?-1:1)*({right:-distance,left:distance}[direction] ?? 0) : 0;
    const dy = layer.motion === 'rise' ? distance : layer.motion === 'slide'
      ? ({up:distance,down:-distance}[direction] ?? 0) : 0;
    const tracing = layer.motion === 'trace' && layer.type === 'shape' && (pathShapes.has(visibleLayer.shape)||layer.ppt_line);
    const reveal = (layer.motion === 'reveal' || layer.motion === 'trace' && !tracing) && !active && p < 1;
    const iris=layer.motion==='iris'&&!active&&p<1;
    const diagonal=layer.motion==='diagonal-wipe'&&!active&&p<1;
    const centered=layer.motion==='center-wipe'&&!active&&p<1;
    const edge = ease * 100 + '%';
    const inset = (1-ease)*50;
    const maskDirection = ({up:'top',down:'bottom'}[direction] || direction);
    const beat = layer.beat, playingBeat = focus.get(layer.group);
    const emphasis = !beat?.part || !playingBeat ? 0 : beat.id === playingBeat.current ? playingBeat.mix
      : beat.id === playingBeat.previous ? 1-playingBeat.mix : 0;
    const panelFocus = beat?.part === 'panel' && emphasis > 0 && !layer.continuity_key?.startsWith('node-');
    const tint = panelFocus && (accents.get(beat.id) || '#8a9a91');
    const accentPart = beat?.part === 'accent' || beat?.part === 'connector';
    const emphasisOpacity = accentPart && playingBeat ? .59 + .41*emphasis : 1;
    const settle=1+2.4*(p-1)**3+1.4*(p-1)**2;
    const stamp=layer.motion==='stamp'&&!active&&p<1;
    const entryScale=active ? 1 : stamp ? 1+.30*(1-p)**2*Math.cos(6.2*p)
      : layer.motion==='zoom' ? .8+.2*ease : layer.motion==='pop' ? .74+.26*settle : 1;
    const turn=stamp ? 'rotate('+(-9*(1-ease))+'deg) '
      : layer.motion==='flip' && !active && p<1 ? 'perspective(65cqw) rotateX('+(-37*(1-ease))+'deg) ' : '';
    const xy = position(layer, local);
    if(layer.shape==='outline-rect' && layer.keys.some(key=>key.w!=null)){
      visibleLayer.w=patch.w ?? animated(layer,'w',local,layer.w);
      visibleLayer.h=patch.h ?? animated(layer,'h',local,layer.h);
    }
    const rotation = animated(layer, 'rotation', local, 0);
    Object.assign(el.style, {
      zIndex: order + 1,
      left: (((patch.x ?? xy.x) + (patch.dx || 0)) / 19.2) + '%',
      top: (((patch.y ?? xy.y) + (patch.dy || 0)) / 10.8) + '%',
      width: (visibleLayer.w / 19.2) + '%', height: (visibleLayer.h / 10.8) + '%',
      color: visibleLayer.color,
      boxShadow: panelFocus ? 'inset 0 0 0 .19cqw color-mix(in srgb,' + tint + ' ' + (80*emphasis) + '%,transparent)'
        : layer.shadow ? '0 .42cqw 1.1cqw rgb(16 39 27 / 15%)' : '',
      maskImage: reveal || diagonal ? 'linear-gradient(' + (diagonal ? '130deg' : 'to '+maskDirection) + ',#000 ' + edge + ',transparent ' + edge + ')'
        : iris ? `radial-gradient(circle farthest-corner,#000 ${edge},transparent ${edge})`
        : centered ? `linear-gradient(${direction==='up'||direction==='down'?'to bottom':'to right'},transparent ${inset}%,#000 ${inset}%,#000 ${100-inset}%,transparent ${100-inset}%)` : '',
      opacity: (active || ['none','reveal','trace','iris','count','center-wipe','diagonal-wipe'].includes(layer.motion) ? 1 : ease) *
        (active ? 1 : emphasisOpacity) *
        (patch.opacity ?? (preview && layer.watermark ? layer.opacity : animated(layer, 'opacity', local, 1))),
      transform: turn + 'translate(' + dx + 'cqw,' + dy + 'cqw) ' + (rotation ? `rotate(${rotation}deg) ` : '') +
        'scale(' + entryScale * (patch.scale ?? animated(layer, 'scale', local, 1)) + ')' + (layer.flip_x?' scaleX(-1)':''),
      outline: active ? '1.5px solid #eaff7b' : '',
      fontWeight: visibleLayer.weight, textAlign: visibleLayer.align
    });
    el.className = 'element ' + layer.type + (layer.watermark ? ' watermark' : '') +
      (layer.template_field === 'title' ? ' template-title' : '') + (visibleLayer.font==='serif' ? ' serif' : '') +
      (layer.chapter?.part === 'label' ? ' chapter-label' : '');
    const radius=(visibleLayer.radius / 19.2) + 'cqw';
    if(layer.type==='shape'){
      const background=panelFocus?'color-mix(in srgb,'+tint+' '+(12*emphasis)+'%,'+visibleLayer.color+')':visibleLayer.color;
      if (layer.code_art) {
        if(visible) {
          const title = shot.layers.find(l=>l.group===layer.group && l.type==='text' && !l.hidden
            && local>=l.start && local<l.end);
          const word = title && layerText(title,shot,atTime(title,local).text,local);
          paintArt(el,visibleLayer,project.ratio,local,word || '');
        }
      } else {
        if(el.firstElementChild?.tagName==='CANVAS')el.firstElementChild.remove();
        paintShape(el,visibleLayer,background,tracing&&!active?ease:1,radius);
      }
    }else el.style.borderRadius=radius;
    if (layer.type === 'text') {
      visibleLayer.text = layerText(layer, shot, patch.text, local);
      el.style.fontFamily=layer.ppt_font ? '"'+layer.ppt_font+'",StudioNoto,sans-serif' : '';
      el.style.alignContent=layer.ppt_valign||'';
      el.style.textWrap=(layer.ppt_part==='body'||layer.ppt_cell)&&layer.align==='center'?'balance':'';
      el.style.backgroundColor=visibleLayer.ppt_fill||'';
      el.style.border=layer.ppt_fill?'max(.4px,.05cqw) solid #78958a66':'';
      el.style.padding=layer.ppt_fill?'.12cqw .24cqw':'';
      if(layer.code_art && visibleLayer.text.length>0 && Array.from(visibleLayer.text).length<=10){
        if(visible)paintArt(el,visibleLayer,project.ratio,local,visibleLayer.text);
        return;
      }
      if (el.textContent !== visibleLayer.text) el.textContent = visibleLayer.text;
      if (visible) fitText(el, visibleLayer, viewport);
      if(visible&&layer.motion==='count'&&!active&&p<1)el.textContent=countedText(visibleLayer.text,ease);
    }
  });
  paintRegions(stage,shot,local);
  if (pictureOnly) return;
  const caption = captionAt(project, time);
  let subtitle = stage.querySelector('.subtitle');
  if (caption && !shot.recreation_pending) {
    if (!subtitle) {
      subtitle = document.createElement('div');
      subtitle.className = 'subtitle';
      stage.append(subtitle);
    }
    const aboveFooter=Boolean(project.episode)||shot.layers.some(layer=>
      layer.template_field==='footer' && layer.y>=930 && layer.text && !layer.hidden && local>=layer.start && local<layer.end);
    subtitle.classList.toggle('above-footer',aboveFooter);
    const rgb=parseInt(baseColor.slice(1),16);
    const brightness=(rgb>>16)*.213+((rgb>>8)&255)*.715+(rgb&255)*.072;
    subtitle.classList.toggle('light-caption',aboveFooter && !shot.asset &&
      !image?.asset && brightness>=165);
    const style={...shot.caption_style};
    for(const patch of shot.changes||[]){
      if(patch.fields.caption_style&&changeApplies(patch,local))Object.assign(style,patch.fields.caption_style);
    }
    if(project.episode&&style.top>=930)delete style.top;
    subtitle.classList.toggle('fixed-caption',style.top!=null);
    subtitle.style.setProperty('--caption-top',style.top!=null ? (style.top/10.8)+'%' : '');
    placeCaption(subtitle,project.caption_position ?? caption.position);
    subtitle.style.color=style.color || '';
    subtitle.style.fontSize=style.size!=null ? (style.size/19.2)+'cqw' : '';
    subtitle.style.fontWeight=style.weight || '';
    if (subtitle.textContent !== caption.text) subtitle.textContent = caption.text;
  } else subtitle?.remove();
  if (!selected && !colorPreview) fadeThroughBackground(stage, project, frame, time, assetUrl, old);
  let bar = stage.querySelector('.video-progress');
  paintEpisodeProgress(stage, project, shot, time);
  if (!project.progress_bar || project.episode || preview) {
    bar?.remove();
  } else {
    if (!bar) {
      bar = document.createElement('div');
      bar.className = 'video-progress';
      bar.setAttribute('aria-hidden','true');
      bar.append(document.createElement('div'));
      stage.append(bar);
    }
    bar.firstElementChild.style.width = (100 * clamp(time / duration(project), 0, 1)).toFixed(3) + '%';
    bar.firstElementChild.style.backgroundColor = project.progress_bar.color;
  }
}

export function makeStage(project) {
  const stage = document.createElement('div');
  stage.className = 'stage';
  stage.style.aspectRatio = project.ratio === '9:16' ? '9 / 16' : '16 / 9';
  return stage;
}
