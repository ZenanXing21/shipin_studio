const textFile = /\.(md|markdown|txt|json)$/i;
const officeFile = /\.(docx|pptx|pdf)$/i;
const imageFile = /\.(png|jpe?g|webp)$/i;
const designName = /规范|标准|设计|母版|模板|style|design|template/i;
const referenceName = /参考|背景|底图|样图|封面|reference|sample|preview|cover|background/i;
const excluded = /(?:^|\/)(?:\.[^/]+|node_modules|__pycache__|dist)(?:\/|$)/i;

export const templateTextLimit = 12000;
export const templateFileAccept = '.pptx,.docx,.md,.markdown,.txt,.png,.jpg,.jpeg,.webp';

export async function readDesignFile(file, limit = templateTextLimit) {
  if (!file) return '';
  const blob = file.slice(0, limit * 4);
  const bytes = new Uint8Array(await blob.arrayBuffer());
  const utf16 = bytes[0] === 255 && bytes[1] === 254 ? 'utf-16le' :
    bytes[0] === 254 && bytes[1] === 255 ? 'utf-16be' : '';
  let text;
  try {
    text = new TextDecoder(utf16 || 'utf-8', {fatal:true}).decode(bytes, {stream:blob.size < file.size});
  } catch {
    text = new TextDecoder('gb18030').decode(bytes);
  }
  return text.replace(/\r\n?/g, '\n').trim().slice(0, limit);
}

export async function readTemplateFile(file) {
  if (!file.size) throw new Error('这个文件是空的，请重新选择');
  const source = {sources:[file], text:''};
  if (/\.pptx$/i.test(file.name)) return {...source, presentation:file};
  if (/\.docx$/i.test(file.name)) return {...source, documents:[file]};
  if (imageFile.test(file.name)) return {...source, reference:file};
  if (/\.(md|markdown|txt)$/i.test(file.name)) {
    const text = await readDesignFile(file);
    if (!text) throw new Error('没有读到文字，请检查文件内容');
    return {...source, text};
  }
  if (/\.ppt$/i.test(file.name)) throw new Error('请先将旧版 PowerPoint 文件另存为 .pptx，再上传');
  if (/\.doc$/i.test(file.name)) throw new Error('请先将旧版 Word 文件另存为 .docx，再上传');
  throw new Error('请选择 PPTX、DOCX、Markdown、TXT、PNG、JPG 或 WebP 文件');
}

function pathOf(file) {
  return file.webkitRelativePath || file.name;
}

function prioritize(files, preferred, extensions) {
  return files.filter(file => extensions.test(file.name) && file.size > 0).sort((a, b) =>
    Number(preferred.test(b.name)) - Number(preferred.test(a.name)) ||
    pathOf(a).split('/').length - pathOf(b).split('/').length ||
    pathOf(a).localeCompare(pathOf(b), 'zh-CN'));
}

export async function recognizeTemplateFolder(files) {
  const usable = [...files].filter(file => !excluded.test(pathOf(file)));
  const byPath = new Map(usable.map(file => [pathOf(file).toLowerCase(), file]));
  const masters = [];
  for (const file of usable) {
    if (file.name.toLowerCase() !== 'reference-content.json') continue;
    const dir = pathOf(file).slice(0, -file.name.length);
    const find = name => byPath.get((dir + name).toLowerCase());
    const theme = find('theme.css');
    if (!theme) continue;
    const label = dir.replace(/\/$/, '').split('/').slice(-2).join(' / ');
    const logo = ['assets/logo.png', 'assets/logo.webp', 'assets/logo.jpg'].map(find).find(Boolean);
    masters.push({label, content:file, theme, body:find('demo-body.html'), logo});
  }
  if (masters.length) {
    return {masters:masters.sort((a,b) => a.label.localeCompare(b.label,'zh-CN')), text:'', documents:[]};
  }

  const texts = [];
  let remaining = templateTextLimit;
  for (const file of prioritize(usable,designName,textFile).slice(0,6)) {
    const heading = '# ' + file.name + '\n';
    if (remaining <= heading.length + 1) break;
    const content = await readDesignFile(file,Math.min(4000,remaining - heading.length - 2));
    if (!content) continue;
    const segment = heading + content;
    texts.push({file,segment});
    remaining -= segment.length + 2;
  }
  const documents = texts.length ? [] : prioritize(usable,designName,officeFile)
    .filter(file => file.size <= 20 * 1024 * 1024).slice(0,3);
  const reference = prioritize(usable,referenceName,imageFile).find(file => file.size <= 8 * 1024 * 1024);
  if (!texts.length && !documents.length && !reference) {
    throw new Error('文件夹里没有可用的设计稿、系列母版或 8 MB 内的参考图');
  }
  return {masters,documents,reference,text:texts.map(item=>item.segment).join('\n\n'),
    sources:[...texts.map(item=>item.file),...documents,...(reference ? [reference] : [])]};
}
