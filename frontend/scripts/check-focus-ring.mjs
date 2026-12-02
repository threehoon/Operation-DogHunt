// 键盘焦点检查：凡是把 input/textarea/select/button 的原生 outline 关掉的规则，
// 同一个文件里必须有对应的 :focus-visible / :focus / :focus-within，否则键盘用户看不到焦点在哪。
// 用法：node scripts/check-focus-ring.mjs
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'src');
const INTERACTIVE = /(^|[\s>+~,(])(input|textarea|select|button)\b/;
const RESET = /outline\s*:\s*(0|none)\b/;

function* files(dir) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) yield* files(full);
    else if (/\.(vue|css)$/.test(entry.name)) yield full;
  }
}

/** 取出文件里所有 CSS 规则（忽略 at-rule 的嵌套结构，够用来查这几类声明）。 */
function rules(text) {
  const out = [];
  for (const match of text.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const selector = match[1].replace(/\/\*[\s\S]*?\*\//g, '').replace(/\s+/g, ' ').trim();
    if (!selector || selector.startsWith('@') || selector.includes('{{')) continue;
    out.push({ selector, body: match[2] });
  }
  return out;
}

/** 选择器里的类名，用来判断外层是否提供了 :focus-within。 */
function classes(selector) {
  return [...selector.matchAll(/\.([A-Za-z][\w-]*)/g)].map((m) => m[1]);
}

/** 同一文件里有没有针对这个控件的焦点样式（自身 :focus 或外层 :focus-within）。 */
function covered(selectors, single) {
  const own = classes(single);
  const element = single.split(' ').pop().replace(/[^\w-]/g, '');
  const pattern = new RegExp(`(^|[\\s>+~,(])${element}\\b`);
  return selectors.some((selector) => classes(selector).some((name) => own.includes(name)) || pattern.test(selector));
}

const problems = [];
let scanned = 0;

for (const file of files(ROOT)) {
  const text = fs.readFileSync(file, 'utf8');
  const all = rules(text);
  const targets = all.filter((rule) => RESET.test(rule.body));
  scanned += all.length ? 1 : 0;
  const focusSelectors = all.filter((rule) => /:focus(-visible|-within)?\b/.test(rule.selector)).map((rule) => rule.selector);
  for (const rule of targets) {
    const singles = rule.selector
      .split(',')
      .map((s) => s.trim())
      .filter((s) => INTERACTIVE.test(s) && !/:focus/.test(s) && !covered(focusSelectors, s));
    for (const single of singles) {
      problems.push(`${path.relative(ROOT, file)}: 「${single}」关掉了 outline，但文件里没有对应的焦点样式`);
    }
  }
}

if (problems.length) {
  console.error(`焦点样式检查未通过（扫描 ${scanned} 个文件）：\n${problems.join('\n')}`);
  process.exit(1);
}
console.log(`焦点样式检查通过（扫描 ${scanned} 个文件）。`);
