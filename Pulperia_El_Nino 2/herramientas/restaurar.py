"""Restaurar una copia SQLite con el servidor detenido."""
import argparse, sqlite3, shutil
from pathlib import Path
from datetime import datetime
p=argparse.ArgumentParser(); p.add_argument('respaldo',type=Path); a=p.parse_args(); root=Path(__file__).resolve().parent.parent; db=root/'datos/inventario.sqlite3'; source=a.respaldo.resolve()
if not source.is_file() or source==db.resolve(): raise SystemExit('Selecciona un respaldo distinto de la base actual.')
with sqlite3.connect(source) as c:
    if c.execute('PRAGMA integrity_check').fetchone()[0]!='ok' or not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='products'").fetchone(): raise SystemExit('Respaldo inválido.')
if input('Servidor detenido, ¿restaurar respaldo? [s/N]: ').strip().lower()!='s': raise SystemExit()
db.parent.mkdir(exist_ok=True); back=db.parent/'respaldos'; back.mkdir(exist_ok=True)
if db.exists():
    with sqlite3.connect(db) as c,sqlite3.connect(back/('antes-restauracion-'+datetime.now().strftime('%Y%m%d-%H%M%S')+'.sqlite3')) as d:c.backup(d)
with sqlite3.connect(source) as c,sqlite3.connect(db) as d:c.backup(d)
print('Restauración completada. Inicia el servidor.')
