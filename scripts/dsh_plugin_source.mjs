#!/usr/bin/env node
import {argv,exit} from 'node:process';
const s=(argv[2]||'').trim();
const pkg=/^(@[a-z0-9._-]+\/[a-z0-9._-]+|[a-z0-9._-]+)(@[0-9A-Za-z._-]+)?$/;
let out;
try{
 if(!s) throw Error('empty source');
 if(s.startsWith('pnpm:')){const spec=s.slice(5).trim();if(!pkg.test(spec))throw Error('invalid pnpm package');out={kind:'pnpm',package:spec,spec};}
 else if(s.startsWith('github:')||/^https?:\/\/github\.com\//.test(s)){
  const u=new URL(s.startsWith('github:')?'https://github.com/'+s.slice(7):s); const parts=u.pathname.split('/').filter(Boolean);
  if(parts.length<2)throw Error('GitHub source needs owner/repo'); const owner=parts[0],repo=parts[1].replace(/\.git$/,''); let ref='';
  if(parts[2]==='tree')ref=parts[3]||''; if(parts[2]==='releases'&&parts[3]==='tag')ref=parts.slice(4).join('/');
  out={kind:'github',owner,repo,ref,url:`https://github.com/${owner}/${repo}`+(ref?`/tree/${ref}`:'')};
 }else if(pkg.test(s)) out={kind:'pnpm',package:s,spec:s};
 else throw Error('unsupported source (use github.com owner/repo or package@version)');
 console.log(JSON.stringify(out,null,2));
}catch(e){console.error(JSON.stringify({error:e.message}));exit(2)}
