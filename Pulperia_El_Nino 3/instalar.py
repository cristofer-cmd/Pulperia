#!/usr/bin/env python3
"""Instala o actualiza desde un paquete completo; ejecutar con servidor detenido."""
import argparse, os, shutil, sqlite3, subprocess, sys, tempfile, zipfile
from pathlib import Path
from datetime import datetime
SRC=Path(__file__).resolve().parent
VERSION='2.3.1'
FILES=['servidor.py','interfaz','herramientas','LEEME.txt','instalar.py','VERSION.txt','requirements-https.txt']
def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--destino',type=Path,default=Path.home()/'Pulperia_El_Nino'); ap.add_argument('--anterior',type=Path,help='Carpeta inventario_local anterior, opcional'); ap.add_argument('--sin-migrar',action='store_true',help='No buscar datos de inventario_local anterior'); a=ap.parse_args(); dest=a.destino.expanduser().resolve()
    if dest==SRC: raise SystemExit('Elige una carpeta de instalación distinta a la carpeta descargada.')
    if sys.version_info<(3,9): raise SystemExit('Se requiere Python 3.9 o posterior.')
    ver=dest/'VERSION.txt'
    if ver.exists() and tuple(map(int,ver.read_text().strip().split('.')))>tuple(map(int,VERSION.split('.'))): raise SystemExit('No se permite instalar una versión inferior.')
    print('Actualización' if (dest/'servidor.py').exists() else 'Instalación nueva',dest)
    if input('Confirma que DETUVISTE el servidor y cerraste todas las cajas [s/N]: ').strip().lower()!='s': return
    dest.mkdir(parents=True,exist_ok=True); data=dest/'datos'; data.mkdir(exist_ok=True); backupdir=data/'respaldos'; backupdir.mkdir(exist_ok=True); db=data/'inventario.sqlite3'
    if not db.exists() and not a.sin_migrar:
        candidates=[a.anterior] if a.anterior else [Path.home()/'Documents'/'inventario_local',Path.home()/'inventario_local',SRC.parent/'inventario_local']
        old=[p/'datos'/'inventario.sqlite3' for p in candidates if p and (p/'datos'/'inventario.sqlite3').is_file()]
        if old:
            print('Inventario anterior encontrado:',old[0]);
            if input('¿Migrar sus datos? [s/N]: ').lower().strip()=='s':
                with sqlite3.connect(old[0]) as c, sqlite3.connect(db) as d: c.backup(d)
    tag=datetime.now().strftime('%Y%m%d-%H%M%S-%f'); saved=backupdir/('antes-actualizacion-'+tag+'.zip'); dbcopy=None
    with zipfile.ZipFile(saved,'w',zipfile.ZIP_DEFLATED) as z:
        for name in FILES+['personalizacion']:
            p=dest/name
            if p.is_file(): z.write(p,name)
            elif p.is_dir():
                for f in p.rglob('*'):
                    if f.is_file() and not f.is_symlink(): z.write(f,f.relative_to(dest))
    if db.exists():
        dbcopy=backupdir/('antes-actualizacion-'+tag+'.sqlite3')
        with sqlite3.connect(db) as c, sqlite3.connect(dbcopy) as d: c.backup(d)
    try:
        for name in FILES:
            src=SRC/name; target=dest/name
            if src.is_dir():
                if target.exists(): shutil.rmtree(target)
                shutil.copytree(src,target)
            else: shutil.copy2(src,target)
        personal=dest/'personalizacion'; personal.mkdir(exist_ok=True)
        if not (personal/'personal.css').exists(): shutil.copy2(SRC/'personalizacion/personal.css',personal/'personal.css')
        subprocess.run([sys.executable,'-c','import servidor; servidor.init()'],cwd=dest,check=True,env={**os.environ,'PULPERIA_DATA':str(data)})
    except Exception:
        for name in FILES:
            p=dest/name
            if p.is_dir(): shutil.rmtree(p)
            elif p.exists(): p.unlink()
        with zipfile.ZipFile(saved) as z: z.extractall(dest)
        for ext in ('-wal','-shm'):
            p=Path(str(db)+ext)
            if p.exists(): p.unlink()
        if dbcopy: shutil.copy2(dbcopy,db)
        elif db.exists(): db.unlink()
        raise SystemExit('Falló la instalación. Se restauraron los archivos previos; revisa el respaldo.')
    print('Listo. Datos y personalización conservados. Para iniciar:')
    cmd='py -3' if os.name=='nt' else 'python3'
    print(f'cd "{dest}"\n{cmd} servidor.py')
    print(f'Para red local HTTPS: {cmd} servidor.py --lan')
if __name__=='__main__':main()
