#!/usr/bin/env python3
"""Produce a Linux self-extracting installer without credentials or user files."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import shutil
import tarfile
import tempfile
import yaml

ROOT=Path(__file__).resolve().parents[1]


def build(output):
    electron=ROOT/'desktop/node_modules/electron/dist'
    if not (electron/'electron').is_file(): raise SystemExit('Execute npm ci em desktop/ antes de empacotar.')
    output=output.resolve();output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='atlas-build-') as temporary:
        stage=Path(temporary);payload=stage/'payload';payload.mkdir()
        for name in ['atlas','desktop']:
            if name=='atlas': shutil.copytree(ROOT/name,payload/name,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
            else:
                (payload/name).mkdir()
                for file in ['main.cjs','preload.cjs','security.cjs','package.json','icon.svg']:
                    shutil.copy2(ROOT/name/file,payload/name/file)
        shutil.copytree(electron,payload/'runtime')
        rea=ROOT/'integrations/rea'
        if (rea/'node_modules/.bin/rea').is_file():
            shutil.copytree(rea,payload/'integrations/rea',symlinks=True,
                            ignore=shutil.ignore_patterns('.cache','*.log'))
        else:
            (payload/'integrations/rea').mkdir(parents=True)
            for name in ['package.json','package-lock.json']:
                shutil.copy2(rea/name,payload/'integrations/rea'/name)
        for name in ['requirements-desktop.txt','requirements-desktop-extras.txt','requirements.txt','main.py','README.md']:
            shutil.copy2(ROOT/name,payload/name)
        config=yaml.safe_load((ROOT/'config.yaml').read_text())
        config['model']['api_key']='not-needed-local'
        config['model']['api_base']='http://127.0.0.1:11434/v1'
        config['database']['url']='sqlite:///atlas.db'
        config['web']['token']='desktop-generates-a-random-session-token'
        config['web']['host']='127.0.0.1'
        config['rag']['backend']='lexical'
        config['rag']['allow_download']=False
        (payload/'config.yaml').write_text(yaml.safe_dump(config,allow_unicode=True,sort_keys=False))
        shutil.copy2(ROOT/'packaging/install.py',stage/'install.py')
        archive=stage/'payload.tar.gz'
        with tarfile.open(archive,'w:gz') as tar:
            tar.add(payload,arcname='payload')
            tar.add(stage/'install.py',arcname='install.py')
        header='''#!/bin/sh
set -eu
if [ "$(uname -s)" != "Linux" ] || [ "$(uname -m)" != "x86_64" ]; then
  echo "Este instalador é para Linux x86_64." >&2; exit 1
fi
command -v python3 >/dev/null || { echo "Instale Python 3.10 ou superior." >&2; exit 1; }
ATLAS_INSTALL_TMP=$(mktemp -d)
trap 'rm -rf "$ATLAS_INSTALL_TMP"' EXIT HUP INT TERM
tail -n +PAYLOAD_LINE "$0" | tar -xz -C "$ATLAS_INSTALL_TMP"
python3 "$ATLAS_INSTALL_TMP/install.py" "$@"
exit 0
'''
        header=header.replace('PAYLOAD_LINE',str(header.count('\n')+1))
        with output.open('wb') as out,archive.open('rb') as source:
            out.write(header.encode());shutil.copyfileobj(source,out)
        output.chmod(0o755)
        digest=hashlib.sha256(output.read_bytes()).hexdigest()
        output.with_suffix(output.suffix+'.sha256').write_text(digest+'  '+output.name+'\n')
        print(f'{output}\n{output.stat().st_size/1024/1024:.1f} MiB\nSHA256 {digest}')

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    build(parser.parse_args().output)
