#!/usr/bin/env node
import {argv,exit} from 'node:process';
const get=(name,def='')=>{const i=argv.indexOf('--'+name);return i>=0?(argv[i+1]??''):def};
const source=get('source'); const wantJson=argv.includes('--json');
function parse(s){
 if(!s) throw Error('empty source');
 if(s.startsWith('pnpm:')){const spec=s.slice(5).trim();if(!/^(@[a-z0-9._-]+\/[a-z0-9._-]+|[a-z0-9._-]+)(@[0-9A-Za-z._-]+)?$/.test(spec))throw Error('invalid pnpm package');const at=spec.startsWith('@')?spec.indexOf('@',1):spec.indexOf('@');const name=at>0?spec.slice(0,at):spec;const ver=at>0?spec.slice(at+1):'latest';return {kind:'pnpm',name,version:ver,spec};}
 if(s.startsWith('github:')||/^https?:\/\/github\.com\//.test(s)){const u=new URL(s.startsWith('github:')?'https://github.com/'+s.slice(7):s);const p=u.pathname.split('/').filter(Boolean);if(p.length<2)throw Error('GitHub source needs owner/repo');const owner=p[0],repo=p[1].replace(/\.git$/,'');let ref='';if(p[2]==='tree')ref=p[3]||'';if(p[2]==='releases'&&p[3]==='tag')ref=p.slice(4).join('/');return {kind:'github',owner,repo,ref};}
 throw Error('unsupported source');
}
async function resolve(src){
 if(src.kind==='pnpm'){const n=src.name.startsWith('@')?src.name.replace('/','%2f'):src.name;const r=await fetch(`https://registry.npmjs.org/${n}/${encodeURIComponent(src.version)}`);if(!r.ok)throw Error(`npm metadata HTTP ${r.status}`);const d=await r.json();return {...src,name:d.name||src.name,version:d.version||src.version,integrity:d.dist?.integrity||null,tarball:d.dist?.tarball||null,source_url:`https://registry.npmjs.org/${n}/${encodeURIComponent(src.version)}`};}
 const base=`https://api.github.com/repos/${src.owner}/${src.repo}`;const ref=src.ref||'HEAD';const rel=src.ref?`${base}/releases/tags/${encodeURIComponent(src.ref)}`:`${base}/releases/latest`;let meta=null;try{const r=await fetch(rel,{headers:{'User-Agent':'lingos-dsh'}});if(r.ok)meta=await r.json();}catch{}return {...src,ref,release:meta?{tag:meta.tag_name,name:meta.name,html_url:meta.html_url,tarball:meta.tarball_url,zipball:meta.zipball_url}:null};
}
try{const out=await resolve(parse(source));console.log(wantJson?JSON.stringify(out,null,2):JSON.stringify(out));}
catch(e){console.error(JSON.stringify({error:e.message}));exit(2)}
