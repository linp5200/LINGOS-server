#!/usr/bin/env node
/**
 * LING OS shared UI review preflight.
 *
 * This is deliberately a Node script because the review agents and the main
 * agent share the same machine but may resolve different Python environments.
 * If Playwright cannot start with screenshots, the process exits non-zero so
 * a review cannot silently award a score without rendered evidence.
 *
 * Usage:
 *   node scripts/review_ui_preflight.mjs --input /abs/path/page.html --out /abs/out
 *   node scripts/review_ui_preflight.mjs --input http://127.0.0.1:18085/preview
 */
import { mkdir, writeFile, readFile, rename } from 'node:fs/promises'
import { createHash } from 'node:crypto'
import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import path from 'node:path'
import process from 'node:process'
import { createRequire } from 'node:module'

const require = createRequire(import.meta.url)
const CANDIDATES = [
  process.env.PLAYWRIGHT_MODULE,
  '/root/.npm/_npx/f0a362733743bae2/node_modules/playwright',
  path.resolve(process.cwd(), 'node_modules/playwright'),
].filter(Boolean)

function loadPlaywright() {
  for (const candidate of CANDIDATES) {
    try {
      if (candidate.endsWith('.js') || candidate.endsWith('.cjs')) return require(candidate)
      const pkg = path.join(candidate, 'package.json')
      if (existsSync(pkg)) return require(candidate)
    } catch {
      // try the next candidate
    }
  }
  throw new Error('Playwright not found. Set PLAYWRIGHT_MODULE to the Playwright package directory.')
}

function arg(name, fallback = '') {
  const index = process.argv.indexOf(`--${name}`)
  if (index < 0) return fallback
  const value = process.argv[index + 1]
  return value && !value.startsWith('--') ? value : fallback
}

async function atomicJson(file, value) {
  const temp = `${file}.tmp-${process.pid}`
  await writeFile(temp, JSON.stringify(value, null, 2))
  await rename(temp, file)
}

const input = arg('input')
const out = path.resolve(arg('out', path.join(process.cwd(), 'docs/review-artifacts/ui-preflight')))
if (!input) {
  console.error('missing --input')
  process.exit(2)
}

const viewports = [
  { name: '390x844', width: 390, height: 844 },
  { name: '320x568', width: 320, height: 568 },
  { name: '1440x900', width: 1440, height: 900 },
]
const themes = ['light', 'dark']

function urlOf(value) {
  if (/^https?:\/\//.test(value)) return value
  return `file://${path.resolve(value)}`
}

const { chromium, firefox } = loadPlaywright()
const errors = []
let browser = null
let browserMode = ''

async function launch() {
  const args = ['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu', '--use-gl=swiftshader']
  try {
    browser = await chromium.launch({ headless: true, args })
    browserMode = 'chromium'
    return
  } catch (error) {
    errors.push(`chromium launch: ${String(error?.message || error)}`)
  }
  try {
    browser = await firefox.launch({ headless: true })
    browserMode = 'firefox'
    return
  } catch (error) {
    errors.push(`firefox launch: ${String(error?.message || error)}`)
  }
  throw new Error('no browser could start')
}

async function measure(page) {
  return page.evaluate(() => {
    const rect = (selector) => {
      const el = document.querySelector(selector)
      if (!el) return null
      const r = el.getBoundingClientRect()
      return { x: r.x, y: r.y, w: r.width, h: r.height, bottom: r.bottom, right: r.right }
    }
    return {
      title: document.title,
      viewport: { w: innerWidth, h: innerHeight },
      document: {
        scrollWidth: document.documentElement.scrollWidth,
        clientWidth: document.documentElement.clientWidth,
        scrollHeight: document.documentElement.scrollHeight,
      },
      overflowX: document.documentElement.scrollWidth > document.documentElement.clientWidth,
      tiles: document.querySelectorAll('.tile').length,
      rooms: document.querySelectorAll('[data-room]').length,
      previewNote: document.querySelector('.preview-note')?.textContent?.trim() || '',
      boxes: {
        topbar: rect('.topbar'),
        content: rect('#content'),
        tabs: rect('#tabs'),
        composer: rect('.composer'),
        firstTile: rect('.tile'),
      },
      bodyText: document.body.innerText.slice(0, 300),
    }
  })
}

await mkdir(out, { recursive: true })
try {
  await launch()
  const results = []
  const pageErrors = []
  for (const theme of themes) {
    for (const viewport of viewports) {
      const context = await browser.newContext({
        viewport: { width: viewport.width, height: viewport.height },
        colorScheme: theme,
        reducedMotion: 'no-preference',
      })
      const page = await context.newPage()
      page.on('pageerror', (error) => pageErrors.push(`${theme}/${viewport.name}: ${String(error?.message || error)}`))
      page.on('console', (message) => {
        if (message.type() === 'error') pageErrors.push(`${theme}/${viewport.name} console: ${message.text()}`)
      })
      await page.goto(urlOf(input), { waitUntil: 'load', timeout: 30000 })
      await page.waitForSelector('#content, .page, main', { timeout: 10000 }).catch((error) => { errors.push(`readiness ${theme}/${viewport.name}: ${String(error?.message || error)}`) })
      await page.waitForFunction(() => document.body.innerText.trim().length > 20, { timeout: 10000 }).catch((error) => { errors.push(`content ${theme}/${viewport.name}: ${String(error?.message || error)}`) })
      await page.evaluate((nextTheme) => {
        document.documentElement.dataset.theme = nextTheme
        try { localStorage.setItem('lo-dsh-theme', nextTheme) } catch {}
      }, theme)
      await page.waitForTimeout(900)
      const metrics = await measure(page)
      const fileBase = `${theme}-${viewport.name}`
      await page.screenshot({ path: path.join(out, `${fileBase}.png`), fullPage: true })
      results.push({ theme, viewport, ...metrics })
      await context.close()
    }
  }
  let inputHash = ''
  try {
    if (!/^https?:\/\//.test(input)) inputHash = createHash('sha256').update(await readFile(path.resolve(input))).digest('hex')
  } catch {}
  let gitRev = ''
  try { gitRev = execFileSync('git', ['rev-parse', '--short', 'HEAD'], { cwd: process.cwd(), encoding: 'utf8' }).trim() } catch {}
  const report = {
    ok: pageErrors.length === 0 && errors.length === 0,
    inputHash,
    gitRev,
    browser: browserMode,
    input: urlOf(input),
    testedAt: new Date().toISOString(),
    pageErrors,
    errors,
    results,
  }
  await atomicJson(path.join(out, 'metrics.json'), report)
  if (pageErrors.length) {
    console.error(`page errors: ${pageErrors.length}`)
    process.exitCode = 1
  } else {
    if (errors.length) console.error(`browser fallback/errors: ${errors.join(' | ')}`)
    console.log(`preflight ok: ${browserMode}, ${results.length} renders -> ${out}`)
  }
} catch (error) {
  errors.push(String(error?.stack || error))
  await atomicJson(path.join(out, 'metrics.json'), { ok: false, browser: browserMode, input: urlOf(input), errors, pageErrors: errors })
  console.error(`preflight failed: ${String(error?.message || error)}`)
  process.exitCode = 1
} finally {
  if (browser) await browser.close()
}
