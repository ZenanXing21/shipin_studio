const base = new URL('.', import.meta.url).pathname.replace(/\/ui\/[a-f0-9]{16}\/$/, '/');
export const studioSpace = new URLSearchParams(globalThis.location?.search || '').get('space') || '';
const cookieCsrf = () => globalThis.document?.cookie.match(/(?:^|;\s*)__Host-studio-csrf=([A-Za-z0-9_-]{43})(?:;|$)/)?.[1];
const pageCsrf = cookieCsrf();
const authEvents = globalThis.window && window === window.top && typeof BroadcastChannel === 'function'
  ? new BroadcastChannel('taoke-studio:auth') : null;
const loginPage = (next = '') => studioPath('/login?' + new URLSearchParams({manual:'1', ...(next && {next})}));
authEvents?.addEventListener('message',event=>{
  if(event.data==='signed-out'&&!cookieCsrf())location.replace(loginPage());
});
globalThis.window?.addEventListener('pageshow', event => {
  if (event.persisted && pageCsrf !== cookieCsrf()) location.reload();
});
let accountId = '';

export function setStudioAccount(account) {
  accountId = account?.id ? account.id + (studioSpace ? ':' + studioSpace : '') : '';
}
export const studioAccount = () => accountId;
export const chatScopeKey = id => 'taoke-studio:editor-chat-scope:' + (accountId ? accountId + ':' : '') + id;

export function checkStudioSession(status) {
  if (status !== 401) return;
  const next = '/' + location.pathname.slice(base.length) + location.search;
  window.top.location.assign(loginPage(next));
}

export function studioCsrf() {
  return pageCsrf;
}

export async function studioFetch(url, options) {
  const headers = new Headers(options?.headers);
  if (pageCsrf) headers.set('X-Studio-CSRF', pageCsrf);
  const response = await fetch(url, {...options, headers});
  checkStudioSession(response.status);
  return response;
}

export async function studioApi(path, body) {
  const response = await studioFetch(studioPath('/api/' + path), body === undefined ? undefined : {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)
  });
  const {status} = response;
  let data;
  try {
    data = await response.json();
  } catch {
    // A proxy timeout, a login page or a truncated body is not an API result.
  }
  if (response.ok && data !== undefined) return data;
  const message = status === 401 || response.redirected && /\/login(\?|$)/.test(response.url)
    ? '登录已失效，请重新登录后继续。'
    : status === 413 ? '提交内容超过服务器限制，请缩小后重试。'
    : [408,504,524].includes(status) ? '服务器响应超时，请返回对话查看任务进度。'
    : status >= 500 ? '服务器暂时不可用，请稍后返回对话查看结果。'
    : '服务器没有返回有效的处理结果，请检查连接或登录状态。';
  const error = Error(typeof data?.error === 'string' ? data.error : message + '（HTTP ' + status + '）');
  error.status = status;
  error.retryable = status >= 500 || status === 408 || status === 429 || response.ok && !response.redirected;
  throw error;
}

export async function signOutStudio() {
  const token = cookieCsrf();
  const headers = {'Content-Type':'application/json'};
  if (token) headers['X-Studio-CSRF'] = token;
  const response = await fetch(studioPath('/api/auth/logout'), {method:'POST', headers, body:'{}'});
  if (!response.ok) throw Error((await response.json().catch(()=>null))?.error || '退出 Studio 失败');
  authEvents?.postMessage('signed-out');
  window.top.location.replace(loginPage());
}

export function newId() {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
  return [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-');
}

export function studioPath(path) {
  if (!path?.startsWith('/') || path.startsWith('//')) return path;
  const resolved=path.startsWith(base)?path:base+path.slice(1);
  if(!studioSpace)return resolved;
  const url=new URL(resolved,location.origin);
  const route='/' + url.pathname.slice(base.length);
  if(route==='/'||route==='/editor'||route.startsWith('/api/')||route.startsWith('/media/')||
      route.startsWith('/preview/')||route.startsWith('/export/')||route.startsWith('/review-asset/')){
    if(!url.searchParams.has('space'))url.searchParams.set('space',studioSpace);
  }
  return url.pathname+url.search+url.hash;
}
