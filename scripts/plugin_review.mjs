#!/usr/bin/env node
import fs from 'node:fs'; import path from 'node:path';
function arg(n,d=''){const i=process.argv.indexOf('--'+n);return i>=0?(process.argv[i+1]??''):d;}
const root=arg('root','/LINGOS'); const file=path.join(root,'state/plugin_reviews.json');
const load=()=>{try{const d=JSON.parse(fs.readFileSync(file,'utf8'));return Array.isArray(d)?d:[]}catch{return[]}};
const save=(r)=>{fs.mkdirSync(path.dirname(file),{recursive:true});fs.writeFileSync(file,JSON.stringify(r,null,2)+'\n');try{fs.chmodSync(file,0o600)}catch{}};
const cmd=process.argv.slice(2).find(x=>['record','list','check'].includes(x))||'';
if(cmd==='record'){
 const r={plugin:arg('plugin'),version:arg('version'),hash:arg('hash'),method:arg('method'),verdict:arg('verdict'),findings:arg('findings'),reviewer:arg('reviewer'),timestamp:new Date().toISOString()};
 if(!['human','market','ai-ci'].includes(r.method)){console.error('invalid method');process.exit(2)}
 if(!['approved','rejected','pending'].includes(r.verdict)){console.error('invalid verdict');process.exit(2)}
 const rows=load();rows.push(r);save(rows);console.log('recorded');
}else if(cmd==='list'){console.log(JSON.stringify(load(),null,2))}
else if(cmd==='check'){
 const p=arg('plugin'),v=arg('version'),h=arg('hash'),high=process.argv.includes('--high-risk');
 const m=load().filter(x=>x.plugin===p&&x.version===v&&x.hash===h);
 const humanMarket=m.some(x=>x.verdict==='approved'&&['human','market'].includes(x.method));
 const ai=m.some(x=>x.verdict==='approved'&&x.method==='ai-ci');
 let out;
 if(humanMarket)out={reviewed:true,can_release_sandbox:true,mode:'reviewed',reason:'human/market approved'};
 else if(ai&&!high)out={reviewed:true,can_release_sandbox:true,mode:'reviewed',reason:'ai-ci approved'};
 else if(ai&&high)out={reviewed:false,can_release_sandbox:false,mode:'sandbox-only',reason:'high-risk requires human or market review'};
 else if(m.some(x=>x.verdict==='rejected'))out={reviewed:false,can_release_sandbox:false,mode:'sandbox-only',reason:'review rejected'};
 else out={reviewed:false,can_release_sandbox:false,mode:'sandbox-only',reason:'no matching review; force install must stay in sandbox'};
 console.log(JSON.stringify(out,null,2));
}else{console.error('usage: plugin_review.mjs record|list|check ...');process.exit(2)}
