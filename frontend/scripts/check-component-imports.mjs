// 检查单文件组件里的 PascalCase 标签是否有对应导入：模板里用了 <ChatTurn> 却漏 import 时，
// vue-tsc 与 vite build 都不会报错，页面只会在运行时打一条 Vue warn、然后什么也不渲染。
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = fileURLToPath(new URL('../src/', import.meta.url))
const SKIP = /\.(test|spec)\./
// Vue 内置组件与路由插件全局注册的组件不需要导入。
const BUILTIN = new Set(['RouterView', 'RouterLink', 'Transition', 'TransitionGroup', 'KeepAlive', 'Teleport', 'Suspense', 'Component', 'Slot'])

function files(dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return files(path)
    return name.endsWith('.vue') ? [path] : []
  })
}

function usedComponents(source) {
  const template = source.slice(source.indexOf('<template>'))
  return new Set([...template.matchAll(/<([A-Z][A-Za-z0-9]*)[\s>/]/g)].map((m) => m[1]))
}

const problems = []
for (const file of files(ROOT).filter((f) => !SKIP.test(f))) {
  const source = readFileSync(file, 'utf8')
  for (const name of usedComponents(source)) {
    if (BUILTIN.has(name)) continue
    const imported = new RegExp(`import\\s+${name}\\b|import\\s*\\{[^}]*\\b${name}\\b[^}]*\\}`).test(source)
    const declared = new RegExp(`(?:const|let|function)\\s+${name}\\b`).test(source)
    if (!imported && !declared) problems.push(`${relative(process.cwd(), file)}: <${name}> 没有导入`)
  }
}

if (problems.length) {
  console.error('未导入的组件：\n' + problems.join('\n'))
  process.exit(1)
}
console.log('组件导入检查通过。')
