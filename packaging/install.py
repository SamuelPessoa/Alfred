#!/usr/bin/env python3
"""User-level installer; never requires sudo or overwrites user data."""
import argparse
from datetime import datetime
import os
from pathlib import Path
import shutil
import subprocess
import sys


def install():
    parser=argparse.ArgumentParser(description='Instalar Atlas Desktop para Linux x86_64')
    parser.add_argument('--prefix',type=Path,default=Path(os.environ.get('XDG_DATA_HOME',str(Path.home()/'.local/share')))/'atlas-desktop')
    parser.add_argument('--reuse-python',type=Path,help='Reutilizar um Python já equipado com as dependências do Atlas')
    parser.add_argument('--full',action='store_true',help='Instalar também voz, embeddings e controle de tela')
    parser.add_argument('--no-menu',action='store_true',help='Não criar entrada no menu de aplicativos')
    args=parser.parse_args()
    destination=args.prefix.expanduser().resolve()
    if destination==Path('/') or destination==Path.home(): raise SystemExit('Escolha uma subpasta exclusiva para o aplicativo.')
    source=Path(__file__).resolve().parent/'payload'
    destination.parent.mkdir(parents=True,exist_ok=True)
    temporary=destination.with_name(destination.name+'.installing')
    if temporary.exists(): raise SystemExit(f'Existe uma instalação pendente em {temporary}. Verifique antes de continuar.')
    shutil.copytree(source,temporary,symlinks=True)
    python=args.reuse_python.expanduser().resolve() if args.reuse_python else None
    # Preserve the venv interpreter symlink path, which determines site-packages.
    if args.reuse_python: python=args.reuse_python.expanduser().absolute()
    try:
        if python:
            subprocess.run([str(python),'-c','import openai,fastapi,uvicorn,sqlalchemy,pgvector,yaml,multipart'],check=True)
        else:
            subprocess.run([sys.executable,'-m','venv',str(temporary/'.venv')],check=True)
            python=temporary/'.venv/bin/python'
            subprocess.run([str(python),'-m','pip','install','-r',str(temporary/'requirements-desktop.txt')],check=True)
            if args.full:
                subprocess.run([str(python),'-m','pip','install','-r',str(temporary/'requirements-desktop-extras.txt')],check=True)
        if destination.exists():
            backup=destination.with_name(destination.name+'.backup-'+datetime.now().strftime('%Y%m%d-%H%M%S'))
            destination.rename(backup)
            print(f'Versão anterior preservada: {backup}')
        temporary.rename(destination)
        if not args.reuse_python:
            for script in (destination/'.venv/bin').iterdir():
                if script.is_symlink() or not script.is_file(): continue
                try: text=script.read_text()
                except UnicodeError: continue
                if str(temporary) in text: script.write_text(text.replace(str(temporary),str(destination)))
        import shlex
        interpreter=str(python) if args.reuse_python else str(destination/'.venv/bin/python')
        launcher=destination/'atlas-desktop'
        launcher.write_text('#!/bin/sh\nexport ATLAS_PYTHON='+shlex.quote(interpreter)+'\nexec '+shlex.quote(str(destination/'runtime/electron'))+' '+shlex.quote(str(destination/'desktop'))+' "$@"\n')
        launcher.chmod(0o755)
        (destination/'runtime/electron').chmod(0o755)
        if not args.no_menu:
            applications=Path(os.environ.get('XDG_DATA_HOME',str(Path.home()/'.local/share')))/'applications'
            applications.mkdir(parents=True,exist_ok=True)
            executable=str(launcher).replace('\\','\\\\').replace('"','\\"').replace('`','\\`').replace('$','\\$')
            (applications/'atlas-desktop.desktop').write_text('[Desktop Entry]\nType=Application\nName=Atlas\nComment=Agente local com memória e permissões\nExec="'+executable+'"\nIcon='+str(destination/'desktop/icon.svg')+'\nTerminal=false\nCategories=Development;Utility;\n')
        print(f'Atlas instalado. Para abrir: {launcher}')
        print('O modelo Ollama é separado. Conversas e documentos ficam no diretório de dados do Atlas, fora da instalação.')
        print('Voz e embeddings semânticos: use --full ou instale requirements-desktop-extras.txt no ambiente do app.')
    except Exception:
        print(f'Instalação incompleta em {temporary}; os dados e a versão anterior foram preservados.',file=sys.stderr)
        raise

if __name__=='__main__': install()
