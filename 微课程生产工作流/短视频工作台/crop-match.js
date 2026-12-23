// Locate an unscaled screenshot in the *current* monitor. No frame export, media upload
// or screen-recording permission is needed to compare the pixels. Other crops go to vision.
function pixels(width,height){
  const canvas=document.createElement('canvas');
  canvas.width=width;canvas.height=height;
  return canvas.getContext('2d',{willReadFrequently:true});
}

function monitorPixels(stage,bounds,scale){
  const width=Math.round(bounds.width*scale),height=Math.round(bounds.height*scale);
  const ctx=pixels(width,height);
  ctx.scale(scale,scale);
  ctx.fillStyle=getComputedStyle(stage).backgroundColor;
  ctx.fillRect(0,0,bounds.width,bounds.height);
  const items=[...stage.querySelectorAll('.shot-backdrop,.shot-video,.element:not([hidden]),.subtitle,.region-tint')];
  const z=item=>Number(getComputedStyle(item).zIndex)||0;
  items.sort((a,b)=>z(a)-z(b));
  for(const item of items){
    const rect=item.getBoundingClientRect(),style=getComputedStyle(item);
    const x=rect.left-bounds.left,y=rect.top-bounds.top,w=rect.width,h=rect.height;
    if(!w||!h||style.opacity==='0')continue;
    const media=item.matches('img,video,canvas')?item:item.querySelector('canvas');
    const matrix=new DOMMatrixReadOnly(style.transform==='none'?undefined:style.transform);
    if(style.filter!=='none'||style.maskImage!=='none'||style.clipPath!=='none'||matrix.b||matrix.c||matrix.a<0){
      ctx.clearRect(x,y,w,h);
      continue;
    }
    ctx.save();
    ctx.globalAlpha=Number(style.opacity);
    if(media){
      const mw=media.videoWidth||media.naturalWidth||media.width,mh=media.videoHeight||media.naturalHeight||media.height;
      const fit=style.objectFit;
      const zoom=fit==='contain'?Math.min(w/mw,h/mh):Math.max(w/mw,h/mh);
      const dw=fit==='fill'?w:mw*zoom,dh=fit==='fill'?h:mh*zoom;
      const [fx,fy]=style.objectPosition.split(' ').map(value=>parseFloat(value)/100);
      ctx.beginPath();ctx.rect(x,y,w,h);ctx.clip();
      ctx.drawImage(media,x+(w-dw)*fx,y+(h-dh)*fy,dw,dh);
    }else if(item.classList.contains('shape')&&!item.childElementCount){
      ctx.fillStyle=style.backgroundColor;
      ctx.fillRect(x,y,w,h);
    }else{
      // Fonts, arbitrary paths and complex effects require visual recognition.
      ctx.clearRect(x,y,w,h);
    }
    ctx.restore();
  }
  return ctx.getImageData(0,0,width,height);
}

function uniqueMatch(screen,crop){
  const {width:w,height:h,data:source}=crop,{width:cols,height:rows,data}=screen;
  const samples=[];
  for(let j=0;j<16;j++)for(let i=0;i<16;i++){
    const x=Math.floor((i+.5)*w/16),y=Math.floor((j+.5)*h/16),p=(y*w+x)*4;
    samples.push({offset:4*(y*cols+x),r:source[p],g:source[p+1],b:source[p+2]});
  }
  const a=samples[0];
  const contrast=s=>Math.abs(s.r-a.r)+Math.abs(s.g-a.g)+Math.abs(s.b-a.b);
  samples.sort((s,t)=>contrast(t)-contrast(s));
  if(contrast(samples[12])<55)return null;
  const close=(pos,s)=>{
    const p=pos+s.offset;
    return data[p+3]===255&&Math.abs(data[p]-s.r)+Math.abs(data[p+1]-s.g)+Math.abs(data[p+2]-s.b)<32;
  };
  let best,comparisons=0;
  for(let y=0;y<=rows-h;y++)for(let x=0;x<=cols-w;x++){
    const pos=(y*cols+x)*4;
    if(!close(pos,a)||!close(pos,samples[8]))continue;
    if(++comparisons>12000)return null;
    let misses=0;
    for(const sample of samples)if(!close(pos,sample)&&++misses>6)break;
    if(misses>6)continue;
    if(best&&(Math.abs(best.x-x)>3||Math.abs(best.y-y)>3))return null;
    if(!best||misses<best.misses)best={x,y,misses};
  }
  return best;
}

export async function locateCrop(stage,file){
  const b=stage.getBoundingClientRect(),scale=window.devicePixelRatio||1;
  const pixelsOnScreen=b.width*b.height*scale*scale;
  if(!pixelsOnScreen||pixelsOnScreen>5000000||file.size>8000000)return null;
  const image=await createImageBitmap(file);
  try{
    const {width:w,height:h}=image;
    if(w<16||h<16||w>b.width*scale||h>b.height*scale||w*h>pixelsOnScreen*.7)return null;
    const ctx=pixels(w,h);
    ctx.drawImage(image,0,0);
    const match=uniqueMatch(monitorPixels(stage,b,scale),ctx.getImageData(0,0,w,h));
    return match&&{x:match.x/scale,y:match.y/scale,w:w/scale,h:h/scale};
  }finally{image.close();}
}
