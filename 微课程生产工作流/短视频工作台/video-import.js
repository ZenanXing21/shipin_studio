import {studioApi,studioPath} from './web-paths.js';

export function videoEditorURL(id, mode, copilot = false) {
  const params = new URLSearchParams({project:id});
  if(mode)params.set('imported',mode);
  if(copilot)params.set('copilot','1');
  return studioPath('/editor?' + params);
}

export async function recreateVideo(asset, folder, subtitle) {
  const data = await studioApi('video-recreate',{asset,folder,subtitle});
  return videoEditorURL(data.id,data.mode);
}
