import test from 'node:test';
import assert from 'node:assert/strict';
import {uploadAsset} from './asset-library.js';

const limit=60*1024**2;
const upload='0123456789abcdef';
const json=(data,status=200)=>Response.json(data,{status});
const file=new File(['abcdef'],'课件.pptx');

function endpoint(t,handler){
  const calls=[];
  t.mock.method(globalThis,'fetch',async(url,{body})=>{
    const params=new URL(url,'http://localhost').searchParams;
    const phase=params.get('phase');
    if(phase&&phase!=='start')assert.equal(params.get('upload'),upload);
    calls.push(phase);
    if(phase==='start')return json({upload,part_size:4});
    if(phase==='cancel')return json({ok:true});
    return handler(phase,body,Number(params.get('offset')),params);
  });
  return calls;
}

test('chat snapshots disk files, replays a lost part and finish without starting a new import',async t=>{
  const progress=[],retried=[],blocks=[];
  let finished=false;
  const calls=endpoint(t,async(phase,body,offset)=>{
    if(phase==='finish'){
      if(!finished){finished=true;throw new TypeError('connection reset');}
      return json({id:'asset'});
    }
    blocks.push([offset,await body.text()]);
    if(blocks.length===1)throw new TypeError('connection reset');
    return json({received:offset+body.size});
  });
  const result=await uploadAsset(file,'folder',limit,{
    onProgress:value=>progress.push(value),onRetry:attempt=>retried.push(attempt)
  });
  assert.equal(result.id,'asset');
  assert.deepEqual(calls,['start','part','part','part','finish','finish']);
  assert.deepEqual(blocks,[[0,'abcd'],[0,'abcd'],[4,'ef']]);
  assert.deepEqual(progress,[66,100]);
  assert.deepEqual(retried,[1,1]);
});

test('small library files keep their names but never send the disk handle',async t=>{
  let sent;
  endpoint(t,async(phase,body,offset,params)=>{
    sent=[phase,params.get('name'),body instanceof File,await body.text()];
    return json({id:'asset'});
  });
  await uploadAsset(file,'folder',limit);
  assert.deepEqual(sent,[null,'课件.pptx',false,'abcdef']);
});

test('size and permission errors are not retried and unfinished sessions are cleaned up',async t=>{
  const calls=endpoint(t,()=>json({},403));
  await assert.rejects(uploadAsset(file,'folder',5),/超过单文件上限/);
  assert.deepEqual(calls,[]);
  await assert.rejects(uploadAsset(file,'folder',limit,{onProgress(){}}),/403/);
  assert.deepEqual(calls,['start','part','cancel']);
});

test('unreadable files give a local remedy without issuing a part request',async t=>{
  const calls=endpoint(t,()=>assert.fail());
  const unreadable={name:file.name,size:6,slice(){throw Error('cannot read');}};
  await assert.rejects(uploadAsset(unreadable,'folder',limit,{onProgress(){}}),/下载到本机/);
  assert.deepEqual(calls,['start','cancel']);
});

test('a proxy size limit reduces part size without repeating accepted offsets',async t=>{
  const size=512*1024, offsets=[];
  t.mock.method(globalThis,'fetch',async(url,{body})=>{
    const params=new URL(url,'http://localhost').searchParams;
    if(params.get('phase')==='start')return json({upload,part_size:size});
    if(params.get('phase')==='finish')return json({id:'asset'});
    const offset=Number(params.get('offset'));
    offsets.push([offset,body.size]);
    return body.size>size/2?json({},413):json({received:offset+body.size});
  });
  await uploadAsset(new File([new Uint8Array(size)],'文件.zip'),'folder',limit);
  assert.deepEqual(offsets,[[0,size],[0,size/2],[size/2,size/2]]);
});
