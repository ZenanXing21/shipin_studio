import assert from 'node:assert/strict';
import test from 'node:test';
import {animated, captionAt, exportFrameCount, pictureFrame, position, shotAt} from './scene.js';

test('millisecond rounding never adds a blank tail or drops a real partial frame',()=>{
  assert.equal(exportFrameCount(94.867,30),2846);
  assert.equal(exportFrameCount(94.868,30),2847);
  for(let frames=1; frames<300; frames++){
    assert.equal(exportFrameCount(Math.round(1000*frames/30)/1000,30),frames);
  }
});

const project = {
  generation:{shot_granularity:'paragraph'},
  scenes:[{id:'intro',start:.4,duration:6.7},{id:'main',start:9.3,duration:2.9},{id:'recap',start:14.2,duration:1.6}],
  captions:[{start:.4,end:1.6},{start:4.2,end:7.1},{start:9.3,end:12.2}],
  canvas_duration:15.8
};

test('paragraph preview holds motion between cues and resumes on the real cue',()=>{
  assert.ok(Math.abs(pictureFrame(project,2).local-1.2)<.00001);
  assert.equal(pictureFrame(project,2).local,pictureFrame(project,4).local);
  assert.equal(captionAt(project,2),undefined);
  assert.equal(pictureFrame(project,4.2).local,4.2-.4);
  assert.equal(captionAt(project,4.2),project.captions[1]);
});

test('absolute shot and recap times stay intact across leading, inner and trailing gaps',()=>{
  const leading=pictureFrame(project,.1);
  assert.equal(leading.hold,true);
  assert.equal(leading.local,0);
  assert.equal(pictureFrame(project,8).shot.id,'intro');
  assert.equal(pictureFrame(project,8).local,pictureFrame(project,9).local);
  assert.equal(pictureFrame(project,9.3).shot.id,'main');
  assert.equal(pictureFrame(project,9.3).local,0);
  assert.equal(pictureFrame(project,13).shot.id,'main');
  assert.equal(pictureFrame(project,14.6).shot.id,'recap');
  assert.ok(pictureFrame(project,14.6).local>.39);
});

test('ordinary projects retain the original seek and gap behavior',()=>{
  const legacy={...project,generation:{shot_granularity:'sentence'}};
  for(const time of [.1,2,4.2,8,9.3,13,14.6]){
    assert.deepEqual(pictureFrame(legacy,time),shotAt(legacy,time));
  }
});

test('a carried screenshot focus can be sought backwards without losing its previous box',()=>{
  const before={x:10,y:20,w:40,h:60}, after={x:50,y:60,w:80,h:100};
  const layer={...after,keys:[{t:0,...before},{t:1,...before},{t:1.25,...after,easing:'smooth'}]};
  const box=time=>{
    const {x,y}=position(layer,time);
    return {x,y,w:animated(layer,'w',time),h:animated(layer,'h',time)};
  };
  assert.deepEqual(box(2),after);
  assert.deepEqual(box(1.125),{x:30,y:40,w:60,h:80});
  assert.deepEqual(box(.75),before);
  assert.deepEqual(box(0),before);
  assert.deepEqual(box(1.25),after);
});
