// Built-in, time-addressable drawings. No eval, remote media, timer, or frame history.
// Every composition fits a 720 x 480 stage, centered at the origin.
const {PI, sin, cos, sqrt, abs, pow, floor, min, max, exp, hypot} = Math;
const tau = 2 * PI;
const sat = x => max(0,min(1,x));
const smooth = x => (x=sat(x), x*x*(3-2*x));
const frac = x => x-floor(x);
const rand = i => frac(sin(132.37*i+3.45)*43758.54);
const range = (n, f) => Array.from({length:n},(_,i)=>f(i,n<2?0:i/(n-1)));
const polar = (a,r) => [r*cos(a),r*sin(a)];
const formats = new Map();
const define = (id, draw) => formats.set(id,draw);

function tools(c) {
  function paint(color, width, alpha) {
    c.globalAlpha=sat(alpha);
    if(width){c.strokeStyle=color;c.lineWidth=width;c.stroke();}
    else{c.fillStyle=color;c.fill();}
    c.globalAlpha=1;
  }
  function box(x,y,w,h,color,r=0,alpha=1) {
    c.beginPath(); c.roundRect(x,y,w,h,r);paint(color,0,alpha);
  }
  function dot(x,y,r,color,alpha=1,ry=r) {
    c.beginPath(); c.ellipse(x,y,max(0,r),max(0,ry),0,0,tau);paint(color,0,alpha);
  }
  function arc(x,y,r,a,b,color,width=3,alpha=1) {
    c.beginPath(); c.arc(x,y,r,a,b);paint(color,width,alpha);
  }
  function path(points,color,width=0,alpha=1) {
    if(points.length<2)return;
    c.beginPath(); c.moveTo(...points[0]);
    for(let i=1;i<points.length;i++)c.lineTo(...points[i]);
    if(!width)c.closePath();
    paint(color,width,alpha);
  }
  function transform(x,y,angle,scale,draw) {
    c.save();c.translate(x,y);c.rotate(angle);c.scale(scale,scale);draw();c.restore();
  }
  function text(value,x,y,size,color,alpha=1,font='StudioNoto, sans-serif') {
    c.font='900 '+size+'px '+font;c.textAlign='center';c.textBaseline='middle';
    c.fillStyle=color;c.globalAlpha=alpha;c.fillText(value,x,y);c.globalAlpha=1;
  }
  function gradient(coords,...colors) {
    const g = coords.length===4?c.createLinearGradient(...coords):c.createRadialGradient(...coords);
    colors.forEach((color,i)=>g.addColorStop(i/(colors.length-1),color));
    return g;
  }
  function grid(x,y,dx,dy,color,alpha=.13) {
    for(let i=-x;i<=x;i+=dx)path([[i,-y],[i,y]],color,1.5,alpha);
    for(let i=-y;i<=y;i+=dy)path([[-x,i],[x,i]],color,1.5,alpha);
  }
  return {c,box,arc,dot,path,transform,text,gradient,grid};
}

// Natural time drives continuous movement. The entry and reveal always complete
// in the available clip, even after the editor trims it to less than a second.
export function paintArt(el, layer, ratio, local, word) {
  const draw = formats.get(layer.code_art);
  if(!draw)return;
  let canvas=el.firstElementChild;
  if(canvas?.tagName!=='CANVAS'){
    canvas=document.createElement('canvas');
    canvas.style.cssText='width:100%;height:100%;display:block;pointer-events:none';
    canvas.setAttribute('aria-hidden','true');
    el.replaceChildren(canvas);
  }
  el.style.background='transparent';el.style.clipPath='';el.style.borderRadius='';
  const landscape=ratio!=='9:16', w=layer.w*(landscape?1:9/16), h=layer.h*(landscape?1:16/9);
  const zoom=min(1.5,1440/w,960/h), width=max(1,Math.round(zoom*w)), height=max(1,Math.round(zoom*h));
  if(canvas.width!==width || canvas.height!==height){canvas.width=width;canvas.height=height;}
  const c=canvas.getContext('2d');
  c.clearRect(0,0,width,height);
  const unit=min(width/720,height/480);
  c.save();c.translate(width/2,height/2);c.scale(unit,unit);
  c.lineJoin='round';c.lineCap='round';
  const t=max(0,local-layer.start)*(layer.art_speed??1);
  const duration=max(.001,(layer.end-layer.start)*(layer.art_speed??1));
  const u=sat(t/min(2.4,.76*duration)), p=smooth(u);
  // render.html also detects unchanged frames by comparing the DOM.
  canvas.dataset.frame=local.toFixed(5);
  draw({...tools(c),a:layer.color,b:layer.art_detail,k:layer.art_ink,bg:layer.art_paper,
        t,p,u,word:Array.from(layer.type==='text'?word:word.replace(/[\s，。！？：、]/gu,'')),compact:layer.art_compact});
  c.restore();
}

define('curve',({grid,path,dot,a,b,k,p,t})=>{
  grid(315,196,45,49,k);
  path([[-312,103],[312,103]],k,3,.52);path([[-238,191],[-238,-189]],k,3,.52);
  const xy=x=>[x,-.000011*x*x*x+.40*x];
  const q=-281+562*(p*.80+.08*sin(t*2)*p);
  path(range(151,(_,f)=>xy(-281+562*f*p)),a,8);
  const [x,y]=xy(q), slope=-.000033*x*x+.40;
  path([[x-83,y-83*slope],[x+83,y+83*slope]],b,5,p);
  dot(x,y,23,b,.18);dot(x,y,10,b);
});

define('assembly',({box,dot,path,transform,a,b,k,bg,u,t})=>{
  for(let i=0;i<4;i++){
    const s=smooth((u-i*.17)*2.8),x=i%2?1:-1,y=i<2?-1:1;
    transform(x*(97+(1-s)*129),y*(97+(1-s)*60),x*(1-s)*.9,.6+s*.4,()=>{
      box(-90,-90,180,180,[a,k,b,a][i],i===0||i===3?84:29);
      if(i===0)dot(0,0,47,bg);
      if(i===1)path([[-36,0],[-8,28],[38,-24]],bg,19);
      if(i===2) for(let j=-1;j<2;j++)box(-44,29*j-6,88,12,bg,5);
      if(i===3)transform(0,0,t*.38,1,()=>{box(-45,-9,90,18,bg,7);box(-9,-45,18,90,bg,7);});
    });
  }
});

define('editor',({box,dot,a,b,k,bg,u,t})=>{
  box(-310,-193,620,386,k,27,.12);box(-302,-185,604,370,bg,20);
  for(let i=0;i<3;i++)dot(-267+28*i,-147,8,[b,a,k][i]);
  box(-285,-119,570,2,k,0,.2);
  const rows=[[89,154,120],[52,137,66],[110,95,73],[68,135],[74,202,60],[45]];
  rows.forEach((widths,i)=>{
    const y=-91+43*i;let x=-222+([0,1,2,2,1,0][i]*39);
    box(-270,y,17,15,k,4,.26);
    widths.forEach((w,j)=>{
      const clip=sat(u*7-i-j*.28);
      if(clip>0)box(x,y,w*clip,16,[a,k,b][(j+i)%3],5,.93);
      x+=w*clip+13;
    });
    if(i===min(floor(u*7),5))box(x,y-6,6,28,a,1,.72+.24*cos(t*7));
  });
});

define('type',({word,transform,text,box,a,b,bg,u,t})=>{
  const letters=word.length && word.length<=10 ? word : ['A','a'];
  const cols=letters.length<=5 ? letters.length : Math.ceil(letters.length/2);
  const size=min(230,578/cols);
  letters.forEach((letter,i)=>{
    const z=max(0,u*1.6-.82*i/letters.length), bounce=exp(-5*z)*cos(12*z);
    const y=56*bounce+9*sin(i*1.5+t*2)+(letters.length>5?(i>=cols?96:-93):0);
    transform(((i%cols)-(cols-1)/2)*size,y,.09*sin(i*3+t)+bounce*.25,1-.42*bounce,()=>{
      const h=min(size,letters.length>5?106:200);
      box(-size*.49,-h*.73,size*.98,h*1.46,i%2?a:b,16);
      text(letter,0,0,h*.85,bg);
    });
  });
  box(-291,201,582*smooth(u),11,a,5);
});

define('cut',({c,box,path,dot,a,b,k,bg,t,p})=>{
  c.rotate(-.115); c.beginPath();c.rect(-312,-169,624,338);c.clip();
  const shift=frac(t*.36)*234;
  for(let i=0;i<4;i++){
    const x=-312+i*234-shift;
    box(x,-150,220,300,[b,a,k,a][i],14);
    dot(x+110,-54,49,bg,.82);
    path([[x,134],[x+87,20],[x+131,57],[x+173,-10],[x+220,45],[x+220,135]],bg);
  }
  const x=-301+602*p;
  box(x-6,-167,12,334,k,5);path([[x-14,-163],[x+14,-163],[x,-134]],k);
});

define('sketch',({path,arc,dot,box,transform,a,b,k,bg,u})=>{
  const points=[[-46,84],[-52,46],...range(100,(_,f)=>polar(2.08+5.26*f,110)).map(([x,y])=>[x,y-48]),
    [50,39],[46,84],[-46,84],[-46,119],[46,119],[37,146],[-37,146],[-30,162],[30,162]];
  const n=max(2,floor(sat(u*1.55)*points.length));
  for(let j=0;j<2;j++)path(points.slice(0,n).map(([x,y],i)=>[x+j*rand(i)*5,y+j*rand(9+i)*6]),k,j?3:6);
  path([[-19,77],[-43,-29],[-6,0],[27,-35],[11,77]],a,8,smooth((u-.42)*5));
  for(let i=0;i<9;i++){
    const theta=3.05+i*.41;
    path([154,196].map(r=>[r*cos(theta),r*sin(theta)-35]),b,9,smooth((u-.64)*5));
  }
  const [x,y]=points[n-1];
  transform(x+90*smooth((u-.68)*4),y,-.72,1,()=>{
    path([[0,0],[36,-14],[36,14]],k);box(32,-15,139,30,b,4);box(148,-15,11,30,k);
  });
});

define('rosette',({path,a,b,u,t})=>{
  for(let i=0;i<26;i++){
    const theta=i*PI/26+t*.12;
    path(range(100,(_,f)=>{
      const x=f*tau*sat(u*1.8-i*.022);
      return polar(theta+x,205*(.6+.4*cos(3*x+.45*sin(t))));
    }),i%3? a:b,3.1,.85);
  }
});

define('aurora',({path,gradient,t,p,a,b,k})=>{
  const ink=gradient([-340,0,340,0],a,b,k,a);
  for(let i=0;i<55;i++){
    const g=i/54;
    path(range(121,(_,f)=>{
      const x=670*f-335;
      const y=sin(f*6+t+g*2.5)*(.6+.4*sin(f*PI))*143+62*cos(f*9-t*1.25-g*1.7);
      return [x,y];
    }),ink,2+5*g,(.16+.38*abs(2*g-1))*(.38+.62*p));
  }
});

define('vj',({path,a,b,t,p})=>{
  for(let i=0;i<17;i++){
    const f=frac((i+t*3.4)/17),r=211*f*f+5;
    const theta=t*.32+f*1.6;
    path(range(7,j=>polar(j*PI/3+theta,r)),i%2?a:b,1+7*f*f,.25+.75*f);
  }
});

define('audio',({box,dot,a,b,k,t,p})=>{
  for(let i=-21;i<=21;i++){
    const x=i*15;
    const h=(24+119*pow(cos(i*.18-t*2),2)+49*sin(i*5+t*4))*(1-.57*abs(i/21));
    const r=9+abs(h)*(.3+.7*p);
    box(x-5,-r,10,r*2,i%6?a:b,5);
    dot(x,-r-12,3,k,.77);
  }
});

define('mesh',({path,t,a,b})=>{
  function project(x,y){
    const r=138+54*cos(y),h=r*cos(x),v=r*sin(x),z=54*sin(y),a=t*.52;
    const X=h*cos(a)-z*sin(a),Z=h*sin(a)+z*cos(a),scale=740/(830+Z);
    return [(X*.91-v*.415)*scale,(v*.91+X*.415)*scale];
  }
  for(let i=0;i<40;i++)path(range(49,(_,f)=>project(i*tau/40,tau*f)),a,2.6,.78);
  for(let i=0;i<15;i++)path(range(81,(_,f)=>project(tau*f,i*tau/15)),b,1.9,.65);
});

define('comic',({path,dot,text,transform,t,u,k,a,b,bg})=>{
  for(let i=0;i<260;i++){
    const x=rand(i)*600-300,y=rand(i+789)*384-192;
    if(hypot(x*.75,y)<223)dot(x,y,2+rand(i)*4,k,.4);
  }
  transform(0,0,-.16+.04*sin(t*3),.4+.6*smooth(u*3),()=>{
    const outline=range(26,(i)=>polar(i*tau/26,(i%2?130:197)+rand(i)*28));
    path(outline.map(([x,y])=>[x*1.24+11,y+11]),k);
    path(outline.map(([x,y])=>[x*1.24,y]),a);
    text('!',4,-5,238,k);text('!',-9,-12,238,bg);
  });
});

define('particle',({dot,path,a,b,k,t,p})=>{
  for(let i=0;i<234;i++){
    const spin=t*(i%2?.57:-.33),f=i*2.39996+spin;
    const r=(1-p)*280*sqrt(rand(i)) + p*(53+133*pow(i/234,.8)+15*sin(f*3+t));
    const x=r*cos(f)*1.17,y=r*sin(f)*.81+31*cos(f*2)*p;
    dot(x,y,1.9+5*rand(i+2),i%9?i%3?a:b:k,.39+.61*rand(i+8));
  }
});

define('glitch',({c,text,word,t,a,b,k})=>{
  const value=word.length && word.length<=10?word.join(''):'FX';
  const size=min(229,548/Array.from(value).length);
  for(let i=0;i<18;i++){
    const q=rand(i+floor(t*7)*20), x=q>.79?(q-.89)*520:0;
    c.save();c.beginPath();c.rect(-350,-162+i*18,700,18.5);c.clip();
    text(value,x-10,1,size,a);text(value,x+10,1,size,b);text(value,x,1,size,k);c.restore();
  }
});

define('pixel',({box,t,a,b,k,bg,u})=>{
  for(let i=0;i<3;i++){
    const y=131-65*i,x=i*216-310;
    box(x,y,188,69,a);box(x,y+22,188,47,b);
    for(let j=0;j<4;j++)box(x+j*46,y+37,23,18,bg,0,.55);
  }
  const s=min(u*2.3,2), j=floor(s), f=frac(s);
  const x=-216+s*216,y=73-s*65-117*4*f*(1-f);
  const icon=['00011000','00111100','01100110','11000011','01100110','00111100','00011000'];
  icon.forEach((line,i)=>[...line].forEach((v,l)=>{if(v==='1')box(x+(l-4)*14,y+(i-4)*14,14,14,k);}));
  for(let i=j+1;i<3;i++)box(-232+i*216,-65*i+9*sin(t*4),31,38,b);
});

define('ascii',({text,a,b,k,t})=>{
  const chars='.:*-+/%#@';
  for(let y=-10;y<=10;y++)for(let x=-19;x<=19;x++){
    const r=hypot(.68*x,y),q=sin(r*1.23-t*3)+cos(x*.27+t)+cos(y*.38-t);
    if(r<10.5)text(chars[floor((q+3)*1.3)],x*16,y*20,20,x===floor(t*10)%32-16?b:a,.62+.38*cos(r*.29+t),'monospace');
  }
});

define('data',({path,dot,box,grid,gradient,p,t,a,b,k})=>{
  grid(300,168,75,56,k);
  // Abstract, axis-free demonstration curve. Actual metrics use the native data layout.
  const pts=range(87,(_,f)=>[-298+596*f*p,116-234*f*p+43*sin(14*f*p)+17*cos(23*f*p)]);
  path([[-298,169],...pts,[pts.at(-1)[0],169]],gradient([0,-160,0,169],a+'99',a+'05'));
  path(pts,a,9);
  for(let i=0;i<8&&i/8<p;i++)dot(...pts[min(86,floor(i*86/8/max(p,.01)))],8,a);
  dot(...pts.at(-1),23+4*cos(t*4),b,.21);dot(...pts.at(-1),12,b);
});

define('ink',({path,dot,t,p,a,b,bg})=>{
  dot(139,-110,67,b,.9);
  for(let i=0;i<5;i++){
    const ridge=range(151,(j,f)=>{
      const x=f*660-330, y=-116+i*58+55*sin(x*.015+i+sin(x*.031))+11*rand(j+i*21)+11*sin(t*.4+i);
      return [x,y];
    });
    const pts=[[-330,199],...ridge,[330,199]];
    path(pts,bg);path(pts,a,.0,(i+1)*.17);
    for(let j=0;j<7;j++)path(ridge.map(([x,y],q)=>[x,y+j*2+rand(q+j)*7]),a,3,.06);
  }
  for(let j=0;j<3;j++){
    const x=-203+73*p+32*j,y=-144+22*sin(t+j);
    path([[x-14,y-6],[x,y],[x+12,y-8]],a,3);
  }
});

define('brush',({word,text,box,c,arc,k,a,b,t,u})=>{
  box(-166,-166,332,332,b,2,.09);
  for(let i=0;i<2;i++){
    c.save();c.rotate(i*PI/2);box(-182,-183,364,2,b,0,.45);
    box(-182,181,364,2,b,0,.45);box(-180,-1,360,2,b,0,.30);c.restore();
  }
  const value=word.find(ch=>/[\u3400-\u9fff]/u.test(ch)&&!'看如何由让用把从'.includes(ch))||word[0]||'字';
  c.save();c.rotate(-.1);
  c.beginPath();c.rect(-183,-183,366,370*smooth(u*1.48));c.clip();
  text(value,0,-6,292,a,1,'SimSun, StudioNoto, serif');c.restore();
  box(130,110,84,84,b,9,smooth((u-.66)*5));
  box(141,121,62,62,'#FFFBDB',5,smooth((u-.72)*5));
  box(148,128,48,48,b,3,smooth((u-.72)*5));
});

define('scope',({grid,path,dot,a,b,k,t,u})=>{
  grid(310,200,31,40,k,.18);
  const points=range(260,(i,f)=>[277*sin(3*tau*f+.8*t),163*sin(2*tau*f+.3*t)]);
  for(let i=0;i<3;i++)path(points,a,[32,13,3.5][i],[.05,.14,1][i]);
  dot(...points[floor(frac(t*.41)*260)],11,b);
});

define('plot',({path,t,u,a,b})=>{
  for(let i=0;i<36;i++){
    const z=i/36;
    const points=range(149,(_,f)=>{
      const angle=tau*f*sat(u*1.7-z*.7), r=32+185*z+25*sin(3*angle+z*2+t*.6)+7*cos(7*angle-2*z);
      return [1.22*r*cos(angle)+35*cos(4*z),.77*r*sin(angle)];
    });
    path(points,i%8===0?b:a,i%8===0?3:1.7);
  }
});

define('dither',({dot,a,t,p})=>{
  for(let i=-26;i<=26;i++)for(let j=-26;j<=26;j++){
    const x=i/26,y=j/26,z=1-x*x-y*y;
    if(z<0)continue;
    const l=x*.77*sin(t*1.16)-y*.4+sqrt(z)*.48;
    dot(8*i,8*j,5.8*sat(.74-l*.73)*(.48+.52*p),a);
  }
});

define('riso',({box,dot,c,transform,a,b,k,t,p})=>{
  c.globalCompositeOperation='multiply';
  transform(-108-56*(1-p),-33,-.23+.08*sin(t),1,()=>{
    box(-125,-133,255,293,b,6,.9);
    for(let i=0;i<85;i++)dot(rand(i)*236-112,rand(i+99)*271-126,2,k,.22);
  });
  dot(85+45*(1-p),39,158,a,.87);
  for(let i=-14;i<=14;i++)for(let j=-14;j<=14;j++)if(i*i+j*j<196)dot(10*i+154,10*j-74,3.8,b);
});

define('grow',({path,transform,dot,u,t,a,b,k})=>{
  function branch(x,y,d,angle,len){
    const f=smooth(u*7.8-d*.99);
    if(!f)return;
    const dx=len*f*sin(angle),dy=-len*f*cos(angle);
    path([[x,y],[x+dx,y+dy]],d<2?k:a,14*pow(.71,d),.97);
    if(d===5){
      transform(x+dx,y+dy,angle,f,()=>dot(0,-5,8,x>110?b:a,.87,19));
      return;
    }
    for(const sign of [-1,1])
      branch(x+dx,y+dy,d+1,angle*.79+sign*(.39+.06*d)+.048*sin(t*2+d+x*.01),len*.79);
  }
  path([[-139,197],[139,197]],k,4,.47);branch(0,195,0,.02,129);
});

define('tiles',({arc,box,c,transform,a,b,k,t,u})=>{
  for(let y=-2;y<=2;y++)for(let x=-3;x<=3;x++){
    const i=x+3+7*(y+2),q=smooth((u*40-i)/5);
    if(!q)continue;
    transform(83*x,83*y,(rand(i)<.5?0:PI/2)+(1-q)*PI,q,()=>{
      box(-40,-40,80,80,k,5,.08);
      arc(-41,-41,41,0,PI/2,a,13);arc(41,41,41,PI,1.5*PI,b,13);
    });
  }
});

define('fractal',({path,u,a,b,t})=>{
  function triangle(x,y,s,d) {
    const r=s*smooth(u*5.7-d);
    if(!r)return;
    const pts=[[x-r,y+r*.76],[x,y-r*.97],[x+r,y+r*.76]];
    if(d===4)path(pts,cos(x*.033+t+y*.012)>0?a:b,0,.95);
    else{
      path(pts,a,2,.16);
      for(const [X,Y] of pts)triangle((x+X)/2,(y+Y)/2,r*.49,d+1);
    }
  }
  triangle(0,24,250,0);
});

define('voxel',({path,a,k,b,bg,u,t})=>{
  const cube=(x,y,s,color)=>{
    const r=s*.52;
    path([[x-s,y],[x,y+r],[x,y+3*r],[x-s,y+2*r]],color);
    path([[x+s,y],[x,y+r],[x,y+3*r],[x+s,y+2*r]],k);
    path([[x-s,y],[x,y-r],[x+s,y],[x,y+r]],color);
    path([[x-s,y],[x,y-r],[x+s,y],[x,y+r]],bg,0,.39);
  };
  let i=0;
  for(let z=0;z<3;z++)for(let x=0;x<3-z;x++)for(let y=0;y<3-z;y++){
    const s=smooth(u*16-i++);
    if(s)cube(77*(x-y),39*(x+y-2)+11-z*79-160*(1-s),73*s,z===2?b:a);
  }
});

define('hud',({grid,arc,dot,path,a,b,k,u,t})=>{
  grid(300,200,40,40,a,.1);
  for(let r=50;r<=200;r+=50)arc(0,0,r,0,tau,a,2,.45);
  for(let i=0;i<60;i++)path([polar(i*PI/30,i%5?208:196),polar(i*PI/30,215)],a,3,.7);
  const theta=t*1.93-PI;
  for(let i=0;i<36;i++)path([[0,0],polar(theta-i*.021,196)],a,5,(36-i)*.012);
  [[104,-65],[-47,38],[-89,-95],[70,148]].forEach(([x,y],i)=>{
    dot(x,y,7,i? a:b);
    if(i===0)arc(x,y,24+120*(1-smooth(u)),0,tau,b,4);
  });
});

define('map',({c,box,path,dot,a,b,k,bg,p,t})=>{
  box(-310,-188,620,376,a,27,.12);
  c.save();c.beginPath();c.roundRect(-310,-188,620,376,27);c.clip();
  c.rotate(-.28);
  for(let i=-5;i<6;i++)path([[i*91,-360],[i*91,360]],bg,14);
  for(let i=-3;i<4;i++)path([[-420,i*79],[420,i*79]],bg,14);
  path([[-156,-294],[40,-98],[40,57],[219,237]],a,31,.22);c.restore();
  const route=[[-240,111],[-159,22],[-68,22],[-8,-47],[87,31],[217,-93]];
  path(route,a,9,.32);
  const pos=p*5,i=min(4,floor(pos)),[x,y]=route[i].map((v,n)=>v+(route[i+1][n]-v)*(pos-i));
  path([...route.slice(0,i+1),[x,y]],a,10);
  for(const [x,y] of [route[0],route[5]]){
    path([[x,y],[x-25,y-37],[x+25,y-37]],b);dot(x,y-43,28,b);dot(x,y-43,11,bg);
  }
  dot(x,y,24,b,.27);dot(x,y,12,b);
});

define('demo',({c,path,box,dot,gradient,t,a,b,bg})=>{
  dot(0,-75,139,gradient([0,-210,0,47],b,a));
  for(let i=0;i<11;i++)box(-153,-68+i*13,306,2+i*.8,bg);
  box(-336,33,672,198,bg);
  for(let j=-7;j<=7;j++)path([[j*13,34],[j*46,212]],a,2,.70);
  for(let i=0;i<12;i++){
    const y=34+179*pow(frac((i+t*2.5)/12),2.5);
    path([[-322,y],[322,y]],a,2.3,.64);
  }
  path([[-325,33],[325,33]],b,4);
});

define('sand',({path,dot,box,p,t,k,a,b})=>{
  for(const d of [-1,1]){
    box(-163,d*191-9,326,18,k,9);
    path([[-143,d*177],[-129,d*117],[0,0],[129,d*117],[143,d*177]],b,6);
  }
  const r=111*sqrt(1-p);
  if(r>0)path([[-r,-12-r],[r,-12-r],[0,0]],a);
  path([[-125,171],[0,171-121*p],[125,171]],a);
  if(p<1)for(let i=0;i<26;i++)dot((rand(i)-.5)*11,(168-109*p)*frac(rand(i+100)+t*2),3.4,a);
});

define('wind',({path,dot,arc,a,b,t,k})=>{
  for(let i=-14;i<=14;i++){
    if(!i)continue;
    const y=i*14;
    const pts=range(119,(_,f)=>{
      const x=-340+680*f;
      return [x,y+Math.sign(y)*87*exp(-abs(y)/123-x*x/15625)+8*sin(t*3+f*12+i*.18)];
    });
    path(pts,a,2,.27);
    const n=floor(104*frac(t*.52+rand(i)));
    path(pts.slice(n,n+15),a,4);
  }
  dot(0,0,66,b);arc(0,0,76,0,tau,b,2,.5);
});

define('vhs',({box,arc,dot,path,transform,a,b,bg,k,t})=>{
  box(-288,-163,576,326,k,26,.83);
  box(-263,-137,526,210,bg,21);
  box(-115,-90,230,118,b,11,.58);
  for(const d of [-1,1]){
    dot(161*d,-33,76,k,.98);
    dot(161*d,-33,58,bg);
    transform(161*d,-33,2*t,1,()=>{
      for(let i=0;i<6;i++)dot(...polar(i*PI/3,39),10,k);
    });
  }
  path([[-190,163],[-161,100],[161,100],[190,163]],bg);
  for(let i=0;i<50;i++)box(-303,frac(t*.33+i/50)*358-179,606,2,bg,0,.21);
  box(-303,frac(t*.28)*349-178,606,7,a,0,.48);
});

define('fold',({path,transform,dot,t,p,a,b,k,bg})=>{
  path(range(47,(_,f)=>[-318+408*f*p,144-37*sin(6*f)-72*f]),b,5,.63);
  transform(-110+183*p,30-71*p+10*sin(t*2),.26-.42*p,1,()=>{
    path([[-261,-61],[221,-107],[-99,23]],a);
    path([[-99,23],[221,-107],[-87,123]],k);
    path([[-87,123],[221,-107],[15,53]],b);
    path([[-53,37],[221,-107],[16,172*p+28]],a);
    path([[-53,37],[221,-107],[16,172*p+28]],bg,0,.24);
  });
});

define('poly',({path,t,u,a,b,k,bg})=>{
  const nodes=range(9,i=>[247*cos(i*tau/9),202*sin(i*tau/9)]), mid=[66*sin(t),31*cos(t)];
  for(let i=0;i<9;i++){
    const left=nodes[i],right=nodes[(i+1)%9],q=smooth(u*2-i*.11);
    const pts=[left,right,mid].map(([x,y])=>[x+(1-q)*left[0],y+(1-q)*left[1]]);
    path(pts,i%3?a:b,0,q);path(pts,k,0,(.25+.22*cos(i*2+t))*q);
    path([...pts,pts[0]],bg,4);
  }
});

define('light',({dot,arc,gradient,k,bg,a,b,t})=>{
  const x=78*sin(t*1.38);
  dot(-x*.86,167,227,'#000000',.28,31);
  dot(0,0,171,gradient([x,-90,4,0,0,173],k,a,bg,'#03070F',b));
  dot(x,-90,39,gradient([x,-90,0,x,-90,39],'#FFFFFF','#FFFFFF00'),.90);
  arc(0,0,170,.38,2.28,b,3,.7);
});

define('space',({dot,path,gradient,t,a,b,k})=>{
  for(let i=0;i<106;i++)dot(670*rand(i)-335,420*rand(i+37)-210,1.1+rand(i+17)*2.3,k,.51+.42*sin(t+i));
  const planets=[];
  for(let i=1;i<=3;i++){
    const xy=v=>[cos(v)*101*i,sin(v)*60*i-20*i*cos(v)];
    path(range(109,(_,f)=>xy(tau*f)),a,2,.47);
    planets.push(xy(t*2.3/pow(i,1.5)+i*4));
  }
  dot(0,0,90,gradient([0,0,4,0,0,90],b,b+'00'));
  dot(0,0,42,gradient([-12,-19,2,0,0,42],k,b));
  planets.forEach(([x,y],i)=>dot(x,y,14+i*6,gradient([x-7,y-7,2,x,y,25],k,a,'#251855')));
});

define('glass',({dot,arc,c,gradient,t,a,b,k})=>{
  const x=114*sin(t*1.25);
  const draw=s=>{
    for(let i=-6;i<=6;i++)dot(i*44*s,94*sin(i*.7+t),27*s,i%3?a:b,.86,89);
  };
  draw(1);
  c.save();c.beginPath();c.arc(x,0,165,0,tau);c.clip();
  dot(x,0,165,'#FFFFFF',.82);
  c.translate(-.35*x,0);draw(1.35);c.restore();
  dot(x,0,165,gradient([x,-164,x,166],'#FFFFFFCC','#FFFFFF16',a+'53'));
  arc(x,0,163,0,tau,'#FFFFFF',7,.9);arc(x,0,147,3.39,4.81,'#FFFFFF',7,.83);
});
