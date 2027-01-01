// Isolated GTK test peer: JSON lines in/out; no application or desktop access.
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { isAbsolute } from 'node:path';
import { fileURLToPath } from 'node:url';
import { diagnosticVrm0 } from './data/diagnostic-vrm0.mjs';

const require = createRequire(import.meta.url);
const maxLine = 4096;
const maxReply = 272 * 1024;
const requestTimeout = 3000;

function pageMarkup() {
  const root = fileURLToPath(new URL('.', import.meta.url));
  const bundle = execFileSync('./node_modules/@esbuild/linux-x64/bin/esbuild', [
    'visual/diagnostic-frame.js', '--bundle', '--format=iife', '--minify', '--legal-comments=inline',
  ], { cwd: root, encoding: 'utf8', timeout: 5000, killSignal: 'SIGKILL', maxBuffer: 8 * 1024 * 1024 });
  const license = readFileSync(new URL('./LICENSE-Uvi.txt', import.meta.url), 'utf8');
  const js = `/*\n${license}*/\n${bundle}`.replace(/<\/script/gi, '<\\/script');
  const hash = createHash('sha256').update(js).digest('base64');
  return `<!doctype html><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'sha256-${hash}'; base-uri 'none'; form-action 'none'">
<script>${js}</script>`;
}

async function within(promise, ms, label) {
  let timer;
  try {
    return await Promise.race([promise, new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error(`${label} timed out`)), ms);
    })]);
  } finally {
    clearTimeout(timer);
  }
}

async function* requestLines(input) {
  let pending = Buffer.alloc(0);
  for await (const chunk of input) {
    let start = 0;
    while (start < chunk.length) {
      const newline = chunk.indexOf(10, start);
      const end = newline === -1 ? chunk.length : newline;
      if (pending.length + end - start > maxLine) throw new Error('Oversized request line');
      const line = Buffer.concat([pending, chunk.subarray(start, end)]);
      if (newline === -1) {
        pending = line;
        break;
      }
      pending = Buffer.alloc(0);
      yield line.toString('utf8');
      start = end + 1;
    }
  }
  if (pending.length) yield pending.toString('utf8');
}

function readRequest(line) {
  let request;
  try {
    request = JSON.parse(line);
  } catch {
    throw new Error('Invalid request JSON');
  }
  const { op, ledge } = request ?? {};
  if (op === 'reset' && ledge === null) return { op, ledge };
  if (op === 'turn' || op === 'look' || op === 'recline') {
    const { yaw, pitch, t } = ledge ?? {};
    if (!Number.isFinite(t) || t < 0 || t > 1) throw new Error('Invalid pose progress');
    if (op !== 'look' && Object.keys(ledge).length === 1) return { op, ledge: { t } };
    if (op !== 'look' || Object.keys(ledge).length !== 3 || ![yaw, pitch].every(Number.isFinite)
        || Math.abs(yaw) > 60 || Math.abs(pitch) > 30) throw new Error('Invalid attention command');
    return { op, ledge: { t, yaw, pitch } };
  }
  if (op === 'walk' || op === 'stretch' || op === 'leave') {
    const { id, step } = ledge ?? {};
    if (!Number.isSafeInteger(id) || id < 1) throw new Error('Invalid visit id');
    if (op !== 'leave' && (!Number.isInteger(step) || step < 0 || step > 48)) throw new Error('Invalid step');
    return { op, ledge: { id, step } };
  }
  if (!['sit', 'follow', 'release'].includes(op)) throw new Error('Unknown operation');
  if (ledge === null) return { op, ledge };
  if (op === 'release' || !ledge || typeof ledge !== 'object' || Array.isArray(ledge)) {
    throw new Error('Expected a ledge object or null (release requires null)');
  }
  const { id, x, y, z, width } = ledge;
  return { op, ledge: { id: typeof id === 'string' || Number.isFinite(id) ? id : undefined, x, y, z, width } };
}

async function openPage(browser, markup) {
  const context = await browser.newContext({ offline: true, serviceWorkers: 'block', acceptDownloads: false });
  await context.route('**/*', route => route.abort());
  const page = await context.newPage();
  await page.setContent(markup, { timeout: 5000 });
  await page.evaluate(bytes => globalThis.initDiagnosticFrame(bytes), [...diagnosticVrm0()]);
  return page;
}

async function serve() {
  const executablePath = process.env.SARAH_CHROMIUM;
  if (!executablePath || !isAbsolute(executablePath)) throw new Error('Set SARAH_CHROMIUM to an absolute Chromium executable path');
  const { chromium } = require('playwright-core');
  const markup = pageMarkup();
  const browser = await chromium.launch({
    executablePath, headless: true, timeout: 8000,
    handleSIGINT: false, handleSIGTERM: false, handleSIGHUP: false,
    args: ['--enable-unsafe-swiftshader', '--use-gl=angle', '--use-angle=swiftshader'],
  });
  try {
    if (stopping) return;
    browser.once('disconnected', () => process.stdin.destroy());
    const page = await within(openPage(browser, markup), 5000, 'Diagnostic page startup');
    for await (const line of requestLines(process.stdin)) {
      if (stopping) break;
      const request = readRequest(line);
      await within((async () => {
        const result = await page.evaluate(value => globalThis.diagnosticFrameRequest(value), request);
        if (stopping) return;
        const reply = JSON.stringify(result) + '\n';
        if (Buffer.byteLength(reply) > maxReply) throw new Error('Oversized diagnostic receipt');
        await new Promise((resolve, reject) => process.stdout.write(reply, err => err ? reject(err) : resolve()));
      })(), requestTimeout, 'Diagnostic request');
    }
    if (!stopping && !browser.isConnected()) throw new Error('Diagnostic Chromium disconnected');
  } finally {
    // Playwright's process-exit hook force-kills Chromium if graceful close stalls.
    try {
      await within(browser.close(), 2500, 'Diagnostic Chromium shutdown');
    } catch {
      process.stderr.write('frame-body: could not close Chromium gracefully\n');
      process.exit(1);
    }
  }
}

let stopping = false;
for (const [signal, code] of [['SIGINT', 130], ['SIGTERM', 143], ['SIGHUP', 129]]) {
  process.once(signal, () => {
    stopping = true;
    process.exitCode = code;
    process.stdin.destroy();
  });
}
process.stdout.on('error', () => {}); // The write callback handles a closed pipe.
try {
  await serve();
} catch (error) {
  if (!stopping) {
    process.stderr.write(`frame-body: ${error.message}\n`);
    process.exitCode = 1;
  }
  process.stdout.destroy();
}
