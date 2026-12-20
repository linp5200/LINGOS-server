#!/usr/bin/env node
// Review-gated plugin install. Without a container, force-install is quarantine-only:
// the package is never added to the DSH profile and never executed.
import fs from 'node:fs'; import path from 'node:path'; import crypto from 'node:crypto';
import { execFileSync } from 'node:child_process';
const argv=process.argv.slice(2); const val=(n,d='')=>{const i=argv.indexOf('--'+n);return i>=0?(argv[i+1]??''):d}; const has=(n)=>argv.includes('--'+n);
const root=val('root','/LINGOS'), source=val('source'), high=has('high-risk'), force=has('force');
if(!source){console.error('usage: dsh_plugin_install.mjs --source <github/pnpm> [--root DIR] [--force] [--high-risk]');process.exit(2)}
const tmp=fs.mkdtempSync(path.join('/tmp','lingos-plugin-'));
let meta; try{meta=JSON.parse(execFileSync(process.execPath,[path.join(path.dirname(new URL(import.meta.url).pathname),'dsh_plugin_resolve.mjs'),'--source',source,'--download','--out',tmp,'--json'],{encoding:'utf8',timeout:120000}));}catch(e){console.error(JSON.stringify({error:'resolve/download failed: '+(e.message||'')}));process.exit(2)}
const plugin=meta.name||meta.repo||'unknown', version=meta.version||meta.ref||'', hash=meta.sha256;
let review=null; try{const rows=JSON.parse(fs.readFileSync(path.join(root,'state/plugin_reviews.json'),'utf8')); const m=rows.filter(r=>r.plugin===plugin&&r.version===version&&r.hash===hash); const hm=m.some(r=>r.verdict==='approved'&&['human','market'].includes(r.method)); const ai=m.some(r=>r.verdict==='approved'&&r.method==='ai-ci'); review=hm?{approved:true,method:'human/market'}:ai&&!high?{approved:true,method:'ai-ci'}:ai&&high?{approved:false,reason:'high-risk requires human or market'}:{approved:false,reason:'no matching review'};}catch{review={approved:false,reason:'no review registry'}}
const result={plugin,version,source,sha256:hash,review,action:''};
if(review.approved){
 if(has('apply')){
  let exe=path.join(root,'state/dsh/bin/dsh'); try{const e=fs.readFileSync(path.join(root,'etc/lingos.env'),'utf8'); const m=e.match(/^LINGOS_DSH_BIN=(.+)$/m); if(m) exe=m[1].trim();}catch{}
  const spec=meta.spec||(meta.kind==='github'?`github:${meta.owner}/${meta.repo}${meta.ref?'#'+meta.ref:''}`:(meta.name||source));
  try{const out=execFileSync(exe,['plugin','--profile','sdk-minimal','add',spec],{encoding:'utf8',timeout:180000}); result.action='installed'; result.install_output=String(out).slice(-2000);}catch(e){result.action='install_failed'; result.install_error=String(e.message||e).slice(-2000); process.exit(4);}
 } else {result.action='eligible_for_dsh_install'; result.note='use --apply to install a reviewed plugin';}
}
else if(force){const dir=path.join(root,'state/plugin_quarantine',hash); fs.mkdirSync(dir,{recursive:true}); fs.copyFileSync(path.join(tmp,'package.tgz'),path.join(dir,'package.tgz')); fs.writeFileSync(path.join(dir,'metadata.json'),JSON.stringify({plugin,version,source,sha256:hash,reason:review.reason,quarantined_at:new Date().toISOString()},null,2)+'\n'); result.action='quarantined'; result.quarantine_path=dir; result.note='no container available: force-installed plugin is quarantined, not loaded/executed';}
else {console.log(JSON.stringify(result,null,2)); process.exit(3)}
console.log(JSON.stringify(result,null,2)); fs.rmSync(tmp,{recursive:true,force:true});
