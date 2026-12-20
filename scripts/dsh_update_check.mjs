#!/usr/bin/env node
import fs from 'node:fs';
import path from 'node:path';
import { execFileSync } from 'node:child_process';

function arg(name, def='') { const i = process.argv.indexOf('--'+name); return i >= 0 ? (process.argv[i+1] ?? '') : def; }
function flag(name) { return process.argv.includes('--'+name); }
const root = arg('root', '/LINGOS');
const target = arg('target-version');
const manifest = arg('manifest', path.join(root, 'lingos-release.json'));
function currentVersion() {
  let exe = path.join(root, 'state/dsh/bin/dsh');
  try { const envText = fs.readFileSync(path.join(root, 'etc/lingos.env'), 'utf8'); const m = envText.match(/^LINGOS_DSH_BIN=(.+)$/m); if (m) exe = m[1].trim(); } catch {}
  if (!fs.existsSync(exe)) return 'unknown';
  try { return execFileSync(exe, ['--version'], {encoding:'utf8', timeout:10000}).trim().split(/\s+/).pop(); } catch { return 'unknown'; }
}
function sessionFormats() {
  const base = path.join(root, 'state/dsh/home/sessions');
  const out = new Set();
  const walk = (d) => { if (!fs.existsSync(d)) return; for (const e of fs.readdirSync(d,{withFileTypes:true})) { const p=path.join(d,e.name); if (e.isDirectory()) walk(p); else { const m=e.name.match(/^session\.(v\d+)\.jsonl$/); if (m) out.add(m[1]); } } };
  walk(base); return [...out].sort();
}
if (!target) { console.error('usage: dsh_update_check.mjs --target-version X [--root DIR] [--manifest FILE] [--backup] [--json]'); process.exit(2); }
let dsh = {};
try { dsh = JSON.parse(fs.readFileSync(manifest,'utf8')).dsh || {}; } catch {}
const supported = dsh.session_formats?.[target] || [];
const formats = sessionFormats();
const incompatible = formats.filter(v => !supported.includes(v));
const current_node = process.versions.node; const target_node = dsh.node?.[target] || '';
let target_node_bin = '';
if (target_node) { try { const base = path.join(root, 'state/toolchain'); for (const d of fs.readdirSync(base)) { const bin = path.join(base,d,'bin/node'); if (d.startsWith('node-v'+target_node) && fs.existsSync(bin)) { target_node_bin = bin; break; } } } catch {} }
function nodeOk(a,b){ if(!b) return false; const x=a.split('.').map(Number), y=b.split('.').map(Number); for(let i=0;i<3;i++){if((x[i]||0)>(y[i]||0))return true;if((x[i]||0)<(y[i]||0))return false;} return true; }
let result = { current_version: currentVersion(), target_version: target, current_node, target_node, node_ok: nodeOk(current_node,target_node) || !!target_node_bin, target_node_bin, target_npm: dsh.npm?.[target] || '', target_sdk: dsh.sdk?.[target] || '', current_session_formats: formats, target_session_formats: supported, compatible: supported.length > 0 && incompatible.length === 0, reason: '' };
result.ready = result.compatible && result.node_ok;
if (!result.node_ok) result.reason = 'target Node version not available';
if (!supported.length) result.reason = 'target session formats unknown';
else if (incompatible.length) result.reason = 'unsupported session format: ' + incompatible.join(',');
else if (!formats.length) { result.compatible = true; result.reason = 'no existing sessions'; }
else if (result.node_ok) result.reason = 'ok';
if (flag('restore')) {
  const { spawnSync } = await import('node:child_process');
  const archive = arg('restore');
  const allowed = path.resolve(root, 'state/backups/dsh');
  const abs = path.resolve(archive);
  if (!archive || !abs.startsWith(allowed + path.sep) || !fs.existsSync(abs)) { console.error('restore archive must be under state/backups/dsh'); process.exit(2); }
  if (spawnSync('tar', ['-xzf', abs, '-C', root], {stdio:'inherit'}).status !== 0) process.exit(1);
  console.log('restored ' + abs); process.exit(0);
}
if (flag('backup') && result.compatible) {
  const dest = path.join(root, 'state/backups/dsh'); fs.mkdirSync(dest,{recursive:true});
  const out = path.join(dest, `dsh-${result.current_version}-to-${target}-${new Date().toISOString().replace(/[-:]/g,'').slice(0,15)}.tar.gz`);
  const { spawnSync } = await import('node:child_process');
  const args = ['-czf', out, '-C', root];
  for (const rel of ['state/dsh/home/sessions','state/dsh/home/profiles','plugins']) if (fs.existsSync(path.join(root,rel))) args.push(rel);
  if (fs.existsSync(manifest)) args.push(path.relative(root, manifest));
  spawnSync('tar', args, {stdio:'ignore'}); fs.chmodSync(out, 0o600); result.backup = out;
}
console.log(flag('json') ? JSON.stringify(result,null,2) : result.reason);
process.exit(result.ready ? 0 : 2);
