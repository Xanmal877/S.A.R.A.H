import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdir, readFile, writeFile } from 'node:fs/promises';

const bundle = execFileSync('./node_modules/@esbuild/linux-x64/bin/esbuild', [
  'visual/main.js', '--bundle', '--format=iife', '--minify', '--legal-comments=inline',
], { encoding: 'utf8', maxBuffer: 8 * 1024 * 1024, timeout: 30000 });
const license = await readFile('LICENSE-Uvi.txt', 'utf8');
const script = `/*\n${license}*/\n${bundle}`.replace(/<\/script/gi, '<\\/script');
const hash = createHash('sha256').update(script).digest('base64');
const template = await readFile('visual/index.html', 'utf8');
await mkdir('dist', { recursive: true });
await writeFile('dist/index.html', template.replace('@SCRIPT_HASH@', hash)
  .replace('<!-- BUNDLE -->', () => `<script>${script}</script>`));
console.log('Built dist/index.html (standalone, no server)');
