#!/usr/bin/env python3
"""Generate lingos-release.json from built release assets + DSH compat matrix."""
import hashlib, json, os, sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
version = sys.argv[2]
base = sys.argv[3].rstrip('/')
compat = json.loads((Path(__file__).resolve().parent.parent / 'deploy' / 'dsh' / 'compat.json').read_text())
assets = {}
for f in root.glob('*.tar.gz'):
    name = f.name
    arch = ''
    kind = ''
    if name.startswith('lingos-server-') and name.endswith('.tar.gz'):
        parts = name[:-7].split('-')
        if len(parts) >= 5 and parts[-2] in ('x86_64', 'aarch64'):
            arch = parts[-2]; kind = parts[-1]
    else:
        if '_aarch64_' in name:
            arch = 'aarch64'
        elif '_x86_64_' in name:
            arch = 'x86_64'
        if arch:
            kind = name.split('_')[-1].replace('.tar.gz', '')
    if not arch or not kind:
        continue
    assets.setdefault(arch, {})[kind] = {
        'name': name, 'url': f'{base}/{name}',
        'sha256': hashlib.sha256(f.read_bytes()).hexdigest(),
        'size': f.stat().st_size,
    }
rust_tui = {}
for f in root.glob('lingos-tui-*'):
    name = f.name
    arch = 'x86_64' if name.endswith('x86_64') else ('aarch64' if name.endswith('aarch64') else '')
    if arch:
        rust_tui[arch] = {
            'name': name, 'url': f'{base}/{name}',
            'sha256': hashlib.sha256(f.read_bytes()).hexdigest(),
            'size': f.stat().st_size,
        }
manifest = {
    'version': version,
    'assets': assets,
    'rust_tui': rust_tui,
    'dsh': {
        'default': compat.get('default'),
        'experimental': compat.get('experimental', []),
        'node': compat.get('node', {}),
        'sdk': compat.get('sdk', {}),
        'npm': compat.get('npm', {}),
        'source': compat.get('source', {}),
        'runtime': compat.get('runtime', {}),
        'session_formats': compat.get('session_formats', {}),
        'channels': compat.get('channels', {}),
    },
}
out = root / 'lingos-release.json'
out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
print(out)
