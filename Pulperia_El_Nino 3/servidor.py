#!/usr/bin/env python3
"""Pulpería El Niño: servidor local, Python 3.9+, sin dependencias externas."""
import unicodedata
import argparse, csv, hashlib, hmac, io, ipaddress, json, os, re, secrets, sqlite3, sys, threading, time, traceback, zipfile
from contextlib import contextmanager
from datetime import datetime, timedelta, date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

ROOT=Path(__file__).resolve().parent
DATA=Path(os.environ.get('PULPERIA_DATA',str(ROOT/'datos'))).resolve()
DB=DATA/'inventario.sqlite3'
BACK=DATA/'respaldos'
VERSION='2.3.1'
HOST='127.0.0.1'; PORT=8765; TLS=False
DEFAULTS=['Abarrotes','Bebidas','Limpieza','Cocina','Cuidado personal','Lácteos','Snacks','Hogar','Otros']
CONFIG={'nombre':'Pulpería El Niño','direccion':'','telefono':'','ruc':'','mensaje':'¡Gracias por su compra!','papel':'80','tema':'claro','acento':'#007AFF','logo':'','dias_vencimiento':15,'tamano_botones':'compacto'}
class Error(Exception):
    def __init__(self,msg,status=400): super().__init__(msg); self.status=status

def now(): return datetime.now().isoformat(timespec='seconds')
def today(): return date.today().isoformat()
def rounded(v): return int(Decimal(v).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
def num(v,field='cantidad',scale=1,lo=0,hi=10**12):
    try:
        raw=str(v).strip()
        if not re.fullmatch(r'[+-]?(?:[0-9]+(?:[.,][0-9]+)?|[.,][0-9]+)',raw) or len(raw)>32: raise ValueError()
        x=Decimal(raw.replace(',','.'))*scale
        if not x.is_finite() or x!=x.to_integral_value() or not lo<=x<=hi: raise ValueError()
        return int(x)
    except (ValueError,InvalidOperation,TypeError,OverflowError): raise Error('Revisa '+field+' (valor o decimales inválidos).')
def txt(v,field='texto',required=False,maxlen=200):
    if not isinstance(v,str): raise Error('Revisa '+field)
    v=unicodedata.normalize('NFC',v.strip())
    if len(v)>maxlen or (required and not v): raise Error(f'{field}: campo obligatorio o máximo de {maxlen} caracteres.')
    if any(unicodedata.category(ch).startswith('C') and ch not in '\n\r\t' for ch in v): raise Error(f'{field}: contiene caracteres de control inválidos.')
    if not v: return v
    if field=='usuario' and not re.fullmatch(r'[A-Za-z0-9_.-]{1,60}',v): raise Error('Usuario: usa letras sin acentos, números, punto, guion o guion bajo.')
    if field=='código de barras' and not re.fullmatch(r'[0-9]{1,80}',v): raise Error('Código de barras: solo dígitos (conserva los ceros iniciales).')
    if field=='código' and not re.fullmatch(r'[A-Za-z0-9._/-]{1,80}',v): raise Error('Código interno: usa letras sin acentos, números, punto, guion, barra o guion bajo.')
    if field in ('teléfono','telefono') and (not re.fullmatch(r'[0-9+() .-]+',v) or not any(ch.isdigit() for ch in v)): raise Error('Teléfono: usa números y signos de formato (+, -, paréntesis).')
    if field in ('nombre','categoría','presentación','unidad','marca'):
        if not any(ch.isalpha() for ch in v) or any(not (ch.isalnum() or unicodedata.category(ch).startswith('M') or ch in " .,'’&()/%+-_:#º°×®™") for ch in v): raise Error(f'{field}: incluye al menos una letra y utiliza caracteres de texto válidos.')
    if field=='nombre de persona':
        if not any(ch.isalpha() for ch in v) or any(not (ch.isalpha() or unicodedata.category(ch).startswith('M') or ch in " .-'’") for ch in v): raise Error('Nombre de persona: usa letras, espacios, puntos, guiones o apóstrofes.')
    return v

def day(v):
    try:
        if not isinstance(v,str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}',v): raise ValueError()
        return date.fromisoformat(v).isoformat()
    except (ValueError,TypeError): raise Error('Fecha inválida. Selecciona una fecha real.')
def price(c,m): return rounded(Decimal(c)*(10000+m)/10000)
def value(c,q): return rounded(Decimal(c)*q/1000)
def conn():
    c=sqlite3.connect(DB,timeout=20); c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON'); c.execute('PRAGMA busy_timeout=20000'); return c
@contextmanager
def db(write=False):
    c=conn()
    try:
        if write: c.execute('BEGIN IMMEDIATE')
        yield c
        if write: c.commit()
    except: c.rollback(); raise
    finally: c.close()
def rows(c,sql,args=()): return [dict(r) for r in c.execute(sql,args)]
def one(c,sql,args=(),required=False):
    r=c.execute(sql,args).fetchone()
    if r is None and required: raise Error('Registro no encontrado',404)
    return dict(r) if r is not None else None
def scalar(c,sql,args=()): return c.execute(sql,args).fetchone()[0]
def exists(c,t,i): return one(c,'SELECT * FROM '+t+' WHERE id=?',(num(i,'identificador',lo=1),),True)
def settings(c): return {**CONFIG,**{r['k']:json.loads(r['v']) for r in c.execute('SELECT * FROM settings')}}
def audit(c,u,action,detail=''): c.execute('INSERT INTO audit(ts,user_id,action,detail) VALUES(?,?,?,?)',(now(),u,action,str(detail)[:2000]))
def movement(c,u,p,q,kind,reason,ref=''): c.execute('INSERT INTO movements(ts,user_id,product_id,qty,kind,reason,ref) VALUES(?,?,?,?,?,?,?)',(now(),u,p,q,kind,reason,str(ref)))
def backup(tag='manual'):
    BACK.mkdir(parents=True,exist_ok=True)
    name=f'{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(3)}-{tag}.sqlite3'; target=BACK/name
    with db() as src:
        dest=sqlite3.connect(target)
        try: src.backup(dest)
        finally: dest.close()
    return target
SCHEMA='''
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY,v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE COLLATE NOCASE NOT NULL, name TEXT NOT NULL, passhash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','seller')), active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id), expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS categories(id INTEGER PRIMARY KEY,name TEXT UNIQUE COLLATE NOCASE NOT NULL);
CREATE TABLE IF NOT EXISTS suppliers(id INTEGER PRIMARY KEY,name TEXT NOT NULL,phone TEXT NOT NULL DEFAULT '',notes TEXT NOT NULL DEFAULT '',active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS customers(id INTEGER PRIMARY KEY,name TEXT NOT NULL,phone TEXT NOT NULL DEFAULT '',notes TEXT NOT NULL DEFAULT '',active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY,name TEXT NOT NULL,code TEXT UNIQUE COLLATE NOCASE,barcode TEXT UNIQUE,category_id INTEGER NOT NULL REFERENCES categories(id),cost INTEGER NOT NULL CHECK(cost>=0),margin INTEGER NOT NULL CHECK(margin>=0),stock INTEGER NOT NULL DEFAULT 0 CHECK(stock>=0),minimum INTEGER NOT NULL DEFAULT 0,unit TEXT NOT NULL DEFAULT 'unidad',brand TEXT NOT NULL DEFAULT '',notes TEXT NOT NULL DEFAULT '',active INTEGER NOT NULL DEFAULT 1,created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS packs(id INTEGER PRIMARY KEY,product_id INTEGER NOT NULL REFERENCES products(id),name TEXT NOT NULL,factor INTEGER NOT NULL CHECK(factor>0),barcode TEXT UNIQUE,active INTEGER NOT NULL DEFAULT 1,UNIQUE(product_id,name));
CREATE TABLE IF NOT EXISTS lots(id INTEGER PRIMARY KEY,product_id INTEGER NOT NULL REFERENCES products(id),label TEXT NOT NULL DEFAULT '',expiry TEXT,qty INTEGER NOT NULL CHECK(qty>=0),created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS shifts(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id),opened TEXT NOT NULL,initial INTEGER NOT NULL,closed TEXT,expected INTEGER,counted INTEGER,notes TEXT NOT NULL DEFAULT '');
CREATE UNIQUE INDEX IF NOT EXISTS one_shift ON shifts(user_id) WHERE closed IS NULL;
CREATE TABLE IF NOT EXISTS sales(id INTEGER PRIMARY KEY AUTOINCREMENT,ts TEXT NOT NULL,user_id INTEGER NOT NULL REFERENCES users(id),shift_id INTEGER REFERENCES shifts(id),customer_id INTEGER REFERENCES customers(id),method TEXT NOT NULL,total INTEGER NOT NULL,received INTEGER NOT NULL,status TEXT NOT NULL DEFAULT 'active',request_id TEXT UNIQUE,business TEXT NOT NULL,customer_name TEXT NOT NULL,seller_name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sale_lines(id INTEGER PRIMARY KEY,sale_id INTEGER NOT NULL REFERENCES sales(id),product_id INTEGER NOT NULL REFERENCES products(id),name TEXT NOT NULL,code TEXT NOT NULL,qty INTEGER NOT NULL,display_qty INTEGER NOT NULL,presentation TEXT NOT NULL,unit_price INTEGER NOT NULL,amount INTEGER NOT NULL,cost_amount INTEGER NOT NULL,returned INTEGER NOT NULL DEFAULT 0,returned_amount INTEGER NOT NULL DEFAULT 0,returned_cost INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS allocations(id INTEGER PRIMARY KEY,line_id INTEGER NOT NULL REFERENCES sale_lines(id),lot_id INTEGER NOT NULL REFERENCES lots(id),qty INTEGER NOT NULL,returned INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS returns(id INTEGER PRIMARY KEY,sale_id INTEGER NOT NULL REFERENCES sales(id),line_id INTEGER NOT NULL REFERENCES sale_lines(id),user_id INTEGER NOT NULL REFERENCES users(id),ts TEXT NOT NULL,qty INTEGER NOT NULL,amount INTEGER NOT NULL,cost_amount INTEGER NOT NULL,restock INTEGER NOT NULL,reason TEXT NOT NULL,shift_id INTEGER REFERENCES shifts(id),credit_reduction INTEGER NOT NULL DEFAULT 0,cash_refund INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS purchases(id INTEGER PRIMARY KEY,supplier_id INTEGER NOT NULL REFERENCES suppliers(id),ts TEXT NOT NULL,user_id INTEGER NOT NULL REFERENCES users(id),reference TEXT NOT NULL,total INTEGER NOT NULL,paid INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS purchase_lines(id INTEGER PRIMARY KEY,purchase_id INTEGER NOT NULL REFERENCES purchases(id),product_id INTEGER NOT NULL REFERENCES products(id),qty INTEGER NOT NULL,amount INTEGER NOT NULL,lot_id INTEGER NOT NULL REFERENCES lots(id));
CREATE TABLE IF NOT EXISTS supplier_payments(id INTEGER PRIMARY KEY,purchase_id INTEGER NOT NULL REFERENCES purchases(id),ts TEXT NOT NULL,user_id INTEGER NOT NULL REFERENCES users(id),amount INTEGER NOT NULL,notes TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS payments(id INTEGER PRIMARY KEY,sale_id INTEGER NOT NULL REFERENCES sales(id),ts TEXT NOT NULL,user_id INTEGER NOT NULL REFERENCES users(id),shift_id INTEGER REFERENCES shifts(id),amount INTEGER NOT NULL,method TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS expenses(id INTEGER PRIMARY KEY,ts TEXT NOT NULL,user_id INTEGER NOT NULL REFERENCES users(id),category TEXT NOT NULL,description TEXT NOT NULL,amount INTEGER NOT NULL,method TEXT NOT NULL,shift_id INTEGER REFERENCES shifts(id));
CREATE TABLE IF NOT EXISTS promos(id INTEGER PRIMARY KEY,product_id INTEGER NOT NULL REFERENCES products(id),name TEXT NOT NULL,discount INTEGER NOT NULL CHECK(discount BETWEEN 1 AND 10000),min_qty INTEGER NOT NULL DEFAULT 1000,start TEXT NOT NULL,end TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS movements(id INTEGER PRIMARY KEY,ts TEXT NOT NULL,user_id INTEGER REFERENCES users(id),product_id INTEGER NOT NULL REFERENCES products(id),qty INTEGER NOT NULL,kind TEXT NOT NULL,reason TEXT NOT NULL,ref TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,ts TEXT NOT NULL,user_id INTEGER REFERENCES users(id),action TEXT NOT NULL,detail TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS return_corrections(id INTEGER PRIMARY KEY,return_id INTEGER NOT NULL REFERENCES returns(id),user_id INTEGER NOT NULL REFERENCES users(id),ts TEXT NOT NULL,old_restock INTEGER NOT NULL,new_restock INTEGER NOT NULL,reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cash_adjustments(id INTEGER PRIMARY KEY,shift_id INTEGER NOT NULL REFERENCES shifts(id),user_id INTEGER NOT NULL REFERENCES users(id),ts TEXT NOT NULL,amount INTEGER NOT NULL CHECK(amount<>0),reason TEXT NOT NULL,expected_before INTEGER NOT NULL,expected_after INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS operation_requests(request_id TEXT PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id),operation TEXT NOT NULL,payload_hash TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS sales_date ON sales(ts); CREATE INDEX IF NOT EXISTS lines_product ON sale_lines(product_id); CREATE INDEX IF NOT EXISTS lots_product ON lots(product_id);
'''
def init():
    DATA.mkdir(parents=True,exist_ok=True); BACK.mkdir(exist_ok=True)
    with db() as c:
        old=bool(scalar(c,"SELECT count(*) FROM sqlite_master WHERE type='table' AND name='productos'"))
        new=bool(scalar(c,"SELECT count(*) FROM sqlite_master WHERE type='table' AND name='products'"))
        c.execute('PRAGMA journal_mode=WAL')
    if old and not new: backup('antes-migracion-v1')
    with db() as c: c.executescript(SCHEMA)
    with db(True) as c:
        if old and not scalar(c,"SELECT count(*) FROM settings WHERE k='legacy_imported'"):
            for cat in rows(c,'SELECT * FROM categorias'): c.execute('INSERT OR IGNORE INTO categories(id,name) VALUES(?,?)',(cat['id'],cat['nombre']))
            for p in rows(c,'SELECT * FROM productos'):
                code=p['codigo'] or f"P-{p['id']:06}"
                c.execute('INSERT INTO products(id,name,code,category_id,cost,margin,stock,minimum,notes,created) VALUES(?,?,?,?,?,?,?,?,?,?)',(p['id'],p['nombre'],code,p['categoria'],p['costo'],p['margen'],p['stock']*1000,p['minimo']*1000,p['notas'],p['creado']))
                if p['stock']: c.execute('INSERT INTO lots(product_id,qty,label,created) VALUES(?,?,?,?)',(p['id'],p['stock']*1000,'Migración v1',now()))
            c.execute("INSERT INTO settings VALUES('legacy_imported','true')")
        for cat in DEFAULTS: c.execute('INSERT OR IGNORE INTO categories(name) VALUES(?)',(cat,))
        for k,v in CONFIG.items(): c.execute('INSERT OR IGNORE INTO settings VALUES(?,?)',(k,json.dumps(v,ensure_ascii=False)))
        c.execute('DELETE FROM sessions WHERE expires<?',(int(time.time()),))

def passhash(pw):
    if not isinstance(pw,str) or not 8<=len(pw)<=128: raise Error('Contraseña: entre 8 y 128 caracteres')
    s=secrets.token_hex(16); return s+':'+hashlib.pbkdf2_hmac('sha256',pw.encode(),bytes.fromhex(s),600000).hex()
def verify(pw,stored):
    if not isinstance(pw,str) or len(pw)>128: return False
    s,h=stored.split(':'); return hmac.compare_digest(hashlib.pbkdf2_hmac('sha256',pw.encode(),bytes.fromhex(s),600000).hex(),h)
def create_session(c,uid):
    token=secrets.token_urlsafe(32); c.execute('INSERT INTO sessions VALUES(?,?,?)',(hashlib.sha256(token.encode()).hexdigest(),uid,int(time.time())+8*3600)); return token

def product_list(c,admin):
    result=rows(c,'''SELECT p.*,c.name category,COALESCE((SELECT sum(qty) FROM lots l WHERE l.product_id=p.id AND (l.expiry IS NULL OR l.expiry>=?)),0) sellable FROM products p JOIN categories c ON c.id=p.category_id ORDER BY p.name COLLATE NOCASE''',(today(),))
    for p in result:
        p['price']=price(p['cost'],p['margin'])
        if not admin:
            for k in ('cost','margin','notes'): p.pop(k,None)
    return result if admin else [p for p in result if p['active']]
def open_shift(c,uid,required=True):
    sh=one(c,'SELECT * FROM shifts WHERE user_id=? AND closed IS NULL',(uid,))
    if required and not sh: raise Error('Abre tu caja antes de registrar esta operación')
    return sh
def debt(c,sid):
    s=exists(c,'sales',sid)
    return max(0,s['total']-scalar(c,'SELECT COALESCE(sum(credit_reduction),0) FROM returns WHERE sale_id=?',(sid,))-scalar(c,'SELECT COALESCE(sum(amount),0) FROM payments WHERE sale_id=?',(sid,))) if s['method']=='credito' else 0
def change_lot(c,p,q,label='',expiry=None):
    if q<=0: raise Error('Cantidad debe ser mayor a cero')
    l=c.execute('INSERT INTO lots(product_id,label,expiry,qty,created) VALUES(?,?,?,?,?)',(p,label,expiry,q,now())).lastrowid
    c.execute('UPDATE products SET stock=stock+? WHERE id=?',(q,p)); return l
def take_lots(c,p,q,sale=False):
    args=(p,today()) if sale else (p,)
    ls=rows(c,'SELECT * FROM lots WHERE product_id=? AND qty>0 '+('AND (expiry IS NULL OR expiry>=?) ' if sale else '')+'ORDER BY expiry IS NULL,expiry,id',args)
    if sum(l['qty'] for l in ls)<q: raise Error('Existencias disponibles insuficientes (revisa vencimientos)')
    left=q; out=[]
    for l in ls:
        n=min(left,l['qty']); c.execute('UPDATE lots SET qty=qty-? WHERE id=?',(n,l['id'])); out.append((l['id'],n)); left-=n
        if not left: break
    c.execute('UPDATE products SET stock=stock-? WHERE id=?',(q,p)); return out

def quote(c,lines):
    if not isinstance(lines,list) or not 1<=len(lines)<=200: raise Error('Agrega productos al carrito')
    out=[]; totals={}
    for x in lines:
        p=exists(c,'products',x.get('product_id')); 
        if not p['active']: raise Error('Producto inactivo: '+p['name'])
        dqty=num(x.get('qty'),'cantidad',1000,1,10**9); factor=1000; label=p['unit']
        if x.get('pack_id'):
            pack=exists(c,'packs',x['pack_id'])
            if pack['product_id']!=p['id'] or not pack['active']: raise Error('Presentación no válida')
            factor=pack['factor']; label=pack['name']
        if dqty*factor%1000: raise Error('Cantidad con demasiados decimales')
        q=dqty*factor//1000
        if p['unit'] not in ('lb','kg','g','litro','metro') and q%1000: raise Error('Este producto se vende en unidades completas')
        totals[p['id']]=totals.get(p['id'],0)+q
        available=scalar(c,'SELECT COALESCE(sum(qty),0) FROM lots WHERE product_id=? AND (expiry IS NULL OR expiry>=?)',(p['id'],today()))
        if totals[p['id']]>available: raise Error('Stock disponible insuficiente: '+p['name'])
        base=price(p['cost'],p['margin']); promo=one(c,'SELECT * FROM promos WHERE product_id=? AND active=1 AND start<=? AND end>=? AND min_qty<=? ORDER BY discount DESC,id LIMIT 1',(p['id'],today(),today(),q))
        if promo: base=rounded(Decimal(base)*(10000-promo['discount'])/10000)
        up=value(base,factor)
        out.append(dict(product_id=p['id'],name=p['name'],code=p['code'] or '',qty=q,display_qty=dqty,presentation=label,unit_price=up,amount=value(up,dqty),cost_amount=value(p['cost'],q),promo=promo['name'] if promo else ''))
    return out

def sale_detail(c,sid,u):
    s=exists(c,'sales',sid)
    if u['role']!='admin' and s['user_id']!=u['id']: raise Error('No tienes permiso',403)
    s['business']=json.loads(s['business']); s['lines']=rows(c,'SELECT * FROM sale_lines WHERE sale_id=? ORDER BY id',(sid,)); s['returns']=rows(c,'SELECT * FROM returns WHERE sale_id=?',(sid,)); s['debt']=debt(c,sid)
    if u['role']!='admin':
        for x in s['lines']: x.pop('cost_amount',None); x.pop('returned_cost',None)
        for x in s['returns']: x.pop('cost_amount',None)
    return s

def shift_calc(c,s):
    sid=s['id']; sales=scalar(c,"SELECT COALESCE(sum(total),0) FROM sales WHERE shift_id=? AND method='efectivo'",(sid,)); pay=scalar(c,"SELECT COALESCE(sum(amount),0) FROM payments WHERE shift_id=? AND method='efectivo'",(sid,)); exp=scalar(c,"SELECT COALESCE(sum(amount),0) FROM expenses WHERE shift_id=? AND method='efectivo'",(sid,)); refunds=scalar(c,'SELECT COALESCE(sum(cash_refund),0) FROM returns WHERE shift_id=?',(sid,)); adjustments=scalar(c,'SELECT COALESCE(sum(amount),0) FROM cash_adjustments WHERE shift_id=?',(sid,)); return s['initial']+sales+pay-exp-refunds+adjustments

def stats(c,start,end,by_sale=False):
    a,b=day(start),day(end)
    if a>b: raise Error('Intervalo inválido')
    args=(a,b); where='substr(ts,1,10) BETWEEN ? AND ?'
    # For Inicio use the original sale date, only counting refunds recorded by the end of the period.
    # Reports and cash retain the actual transaction date.
    refund_source=("(SELECT r.*,s.ts sale_ts FROM returns r JOIN sales s ON s.id=r.sale_id WHERE substr(r.ts,1,10)<=?)" if by_sale else "returns")
    refund_args=(b,a,b) if by_sale else args
    refund_date='sale_ts' if by_sale else 'ts'
    rw=f'substr({refund_date},1,10) BETWEEN ? AND ?'
    rev=scalar(c,'SELECT COALESCE(sum(total),0) FROM sales WHERE '+where,args)
    refund=scalar(c,f'SELECT COALESCE(sum(amount),0) FROM {refund_source} WHERE '+rw,refund_args)
    period_refunds=scalar(c,'SELECT COALESCE(sum(amount),0) FROM returns WHERE '+where,args)
    old_refunds=scalar(c,'SELECT COALESCE(sum(r.amount),0) FROM returns r JOIN sales s ON s.id=r.sale_id WHERE substr(r.ts,1,10) BETWEEN ? AND ? AND substr(s.ts,1,10)<?',(a,b,a))
    cost=scalar(c,'SELECT COALESCE(sum(l.cost_amount),0) FROM sale_lines l JOIN sales s ON s.id=l.sale_id WHERE substr(s.ts,1,10) BETWEEN ? AND ?',args)
    rc=scalar(c,f'SELECT COALESCE(sum(CASE WHEN restock=1 THEN cost_amount ELSE 0 END),0) FROM {refund_source} WHERE '+rw,refund_args)
    exp=scalar(c,'SELECT COALESCE(sum(amount),0) FROM expenses WHERE '+where,args)
    rank=rows(c,f'''SELECT p.id,p.name,p.unit,COALESCE(v.q,0)-COALESCE(r.q,0) qty,COALESCE(v.a,0)-COALESCE(r.a,0) revenue FROM products p LEFT JOIN (SELECT l.product_id,sum(l.qty) q,sum(l.amount) a FROM sale_lines l JOIN sales s ON s.id=l.sale_id WHERE substr(s.ts,1,10) BETWEEN ? AND ? GROUP BY l.product_id) v ON v.product_id=p.id LEFT JOIN (SELECT l.product_id,sum(r.qty) q,sum(r.amount) a FROM {refund_source} r JOIN sale_lines l ON l.id=r.line_id WHERE substr(r.{refund_date},1,10) BETWEEN ? AND ? GROUP BY l.product_id) r ON r.product_id=p.id WHERE p.active=1 ORDER BY qty DESC,p.name''',args+refund_args)
    trend=rows(c,f'''SELECT d,sum(a) amount FROM (SELECT substr(ts,1,10) d,total a FROM sales WHERE substr(ts,1,10) BETWEEN ? AND ? UNION ALL SELECT substr({refund_date},1,10),-amount FROM {refund_source} WHERE {rw}) GROUP BY d ORDER BY d''',args+refund_args)
    group=rows(c,f'''SELECT k,sum(a) amount FROM (SELECT c.name k,l.amount a FROM sale_lines l JOIN sales s ON s.id=l.sale_id JOIN products p ON p.id=l.product_id JOIN categories c ON c.id=p.category_id WHERE substr(s.ts,1,10) BETWEEN ? AND ? UNION ALL SELECT c.name,-r.amount FROM {refund_source} r JOIN sale_lines l ON l.id=r.line_id JOIN products p ON p.id=l.product_id JOIN categories c ON c.id=p.category_id WHERE substr(r.{refund_date},1,10) BETWEEN ? AND ?) GROUP BY k ORDER BY amount DESC''',args+refund_args)
    sellers=rows(c,f'''SELECT k,sum(a) amount FROM (SELECT seller_name k,total a FROM sales WHERE substr(ts,1,10) BETWEEN ? AND ? UNION ALL SELECT s.seller_name,-r.amount FROM {refund_source} r JOIN sales s ON s.id=r.sale_id WHERE substr(r.{refund_date},1,10) BETWEEN ? AND ?) GROUP BY k ORDER BY amount DESC''',args+refund_args)
    hours=rows(c,f'''SELECT substr(ts,12,2) hour,sum(total) amount,count(*) n FROM sales WHERE substr(ts,1,10) BETWEEN ? AND ? GROUP BY hour ORDER BY hour''',args)
    return dict(sales_gross=rev,refunds=refund,period_refunds=period_refunds,old_refunds=old_refunds,revenue=rev-refund,cost=cost-rc,gross=rev-refund-cost+rc,expenses=exp,net=rev-refund-cost+rc-exp,invoices=scalar(c,'SELECT count(*) FROM sales WHERE '+where,args),rank=rank,trend=trend,categories=group,sellers=sellers,hours=hours)

def state(c,u):
    admin=u['role']=='admin'; uid=u['id']; cfg=settings(c); cfg.pop('legacy_imported',None)
    out=dict(user={k:u[k] for k in ('id','username','name','role')},settings=cfg,version=VERSION,today=today(),products=product_list(c,admin),categories=rows(c,'SELECT * FROM categories ORDER BY name'),packs=rows(c,'SELECT * FROM packs WHERE active=1'),customers=rows(c,'SELECT id,name,phone,active FROM customers WHERE active=1 ORDER BY name'),shift=open_shift(c,uid,False))
    if out['shift']: out['shift']['expected']=shift_calc(c,out['shift'])
    out['sales']=rows(c,"SELECT id,ts,seller_name,customer_name,method,total,status FROM sales "+('' if admin else 'WHERE user_id=? ')+"ORDER BY id DESC LIMIT 1000",() if admin else (uid,))
    out['credits']=rows(c,"SELECT id,ts,customer_id,customer_name,total,status FROM sales WHERE method='credito' ORDER BY id DESC")
    for x in out['credits']: x['balance']=debt(c,x['id'])
    out['shifts']=rows(c,'SELECT s.*,u.name seller FROM shifts s JOIN users u ON u.id=s.user_id '+('' if admin else 'WHERE s.user_id=? ')+'ORDER BY s.id DESC LIMIT 500',() if admin else (uid,))
    for sh in out['shifts']:
        if sh['closed'] is None: sh['expected']=shift_calc(c,sh)
    if admin:
        out['return_records']=rows(c,'''SELECT r.*,l.name product,u.name seller FROM returns r JOIN sale_lines l ON l.id=r.line_id JOIN users u ON u.id=r.user_id ORDER BY r.id DESC''')
        out['return_corrections']=rows(c,'''SELECT a.*,u.name seller FROM return_corrections a JOIN users u ON u.id=a.user_id ORDER BY a.id DESC''')
        out['cash_adjustments']=rows(c,'''SELECT a.*,u.name admin_name,v.name seller FROM cash_adjustments a JOIN users u ON u.id=a.user_id JOIN shifts s ON s.id=a.shift_id JOIN users v ON v.id=s.user_id ORDER BY a.id DESC''')
        for k,sql in {'suppliers':'SELECT * FROM suppliers ORDER BY name','purchases':'SELECT p.*,s.name supplier FROM purchases p JOIN suppliers s ON s.id=p.supplier_id ORDER BY p.id DESC','lots':'SELECT l.*,p.name product FROM lots l JOIN products p ON p.id=l.product_id WHERE l.qty>0 ORDER BY l.expiry IS NULL,l.expiry','expenses':'SELECT e.*,u.name seller FROM expenses e JOIN users u ON u.id=e.user_id ORDER BY e.id DESC','promos':'SELECT a.*,p.name product FROM promos a JOIN products p ON p.id=a.product_id ORDER BY a.id DESC','users':'SELECT id,username,name,role,active FROM users ORDER BY id','movements':'SELECT m.*,p.name product,COALESCE(u.name,\'Migración\') seller FROM movements m JOIN products p ON p.id=m.product_id LEFT JOIN users u ON u.id=m.user_id ORDER BY m.id DESC LIMIT 1000','audit':'SELECT a.*,COALESCE(u.name,\'Sistema\') seller FROM audit a LEFT JOIN users u ON u.id=a.user_id ORDER BY a.id DESC LIMIT 1000'}.items(): out[k]=rows(c,sql)
        out['customers']=rows(c,'SELECT * FROM customers ORDER BY name'); out['packs']=rows(c,'SELECT * FROM packs ORDER BY id'); out['stats']=stats(c,(date.today()-timedelta(days=6)).isoformat(),today(),by_sale=True); out['month']=stats(c,date.today().replace(day=1).isoformat(),today(),by_sale=True); out['backups']=[{'name':p.name,'size':p.stat().st_size} for p in sorted(BACK.glob('*.sqlite3'),reverse=True)[:100]]
    else: out['promos']=rows(c,'SELECT id,product_id,name,discount,min_qty,start,end,active FROM promos WHERE active=1')
    return out

def save_record(c,table,p,fields):
    i=p.get('id'); keys=list(fields); vals=list(fields.values())
    if i: exists(c,table,i); c.execute('UPDATE '+table+' SET '+','.join(k+'=?' for k in keys)+' WHERE id=?',vals+[int(i)]); return int(i)
    return c.execute('INSERT INTO '+table+'('+','.join(keys)+') VALUES('+','.join('?' for _ in keys)+')',vals).lastrowid

def duplicate_operation(c,uid,path,p):
    req=txt(p.get('request_id',''),'identificador de operación',True,100)
    digest=hashlib.sha256(json.dumps(p,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    old=one(c,'SELECT * FROM operation_requests WHERE request_id=?',(req,))
    if old:
        if old['user_id']!=uid or old['operation']!=path or old['payload_hash']!=digest: raise Error('Identificador reutilizado con otros datos. Abre el formulario de nuevo.',409)
        return True
    c.execute('INSERT INTO operation_requests VALUES(?,?,?,?)',(req,uid,path,digest))
    return False

def return_lots(c,r,l):
    # Returns consume the original allocations in ID order, including discarded goods.
    # Locate the exact slice consumed by this return, even for historical partial returns.
    previous=scalar(c,'SELECT COALESCE(sum(qty),0) FROM returns WHERE line_id=? AND id<?',(l['id'],r['id']))
    total=scalar(c,'SELECT COALESCE(sum(qty),0) FROM returns WHERE line_id=?',(l['id'],))
    allocs=rows(c,'SELECT a.*,t.product_id,t.qty lot_qty FROM allocations a JOIN lots t ON t.id=a.lot_id WHERE a.line_id=? ORDER BY a.id',(l['id'],))
    if total!=l['returned'] or sum(a['qty'] for a in allocs)!=l['qty'] or sum(a['returned'] for a in allocs)!=total: raise Error('Historial de lotes inconsistente; requiere revisión técnica.',409)
    start=previous; end=start+r['qty']; offset=0; result=[]
    for a in allocs:
        if a['product_id']!=l['product_id'] or a['returned']!=max(0,min(a['qty'],total-offset)): raise Error('Asignación de lotes inconsistente.',409)
        n=max(0,min(end,offset+a['qty'])-max(start,offset))
        if n: result.append((a['lot_id'],n,a['lot_qty']))
        offset+=a['qty']
    if sum(q for _,q,_ in result)!=r['qty']: raise Error('No se pudo reconstruir el lote original.',409)
    return result

def action(c,u,path,p):
    uid=u['id']; admin=u['role']=='admin'; allowed={'quote','sale','shift_open','shift_close','credit_payment','password'}
    if not admin and path not in allowed: raise Error('Acceso exclusivo del administrador',403)
    if path=='quote':
        ls=quote(c,p.get('lines')); 
        for l in ls: l.pop('cost_amount',None)
        return {'lines':ls,'total':sum(l['amount'] for l in ls)}
    if path=='sale':
        req=txt(p.get('request_id',''),'identificador',True,100); previous=one(c,'SELECT id,user_id FROM sales WHERE request_id=?',(req,))
        if previous:
            if previous['user_id']!=uid: raise Error('Identificador de venta en uso',409)
            return {'id':previous['id'],'duplicate':True}
        sh=open_shift(c,uid); ls=quote(c,p.get('lines')); total=sum(l['amount'] for l in ls); method=p.get('method')
        if method not in ('efectivo','tarjeta','transferencia','credito'): raise Error('Método de pago inválido')
        if p.get('expected_total') is not None and num(p['expected_total'],'total')!=total: raise Error('El precio cambió. Actualiza el carrito antes de cobrar.',409)
        customer=exists(c,'customers',p['customer_id']) if p.get('customer_id') else None
        if customer and not customer['active']: raise Error('Cliente inactivo')
        if method=='credito':
            if not admin: raise Error('Solo el administrador puede registrar fiados',403)
            if not customer: raise Error('Selecciona un cliente para el fiado')
        received=num(p.get('received',0),'efectivo',100) if method=='efectivo' else (0 if method=='credito' else total)
        if method=='efectivo' and received<total: raise Error('Efectivo insuficiente')
        cfg=settings(c); business={k:cfg[k] for k in ('nombre','direccion','telefono','ruc','mensaje','papel')}
        sid=c.execute('INSERT INTO sales(ts,user_id,shift_id,customer_id,method,total,received,request_id,business,customer_name,seller_name) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(now(),uid,sh['id'],customer['id'] if customer else None,method,total,received,req,json.dumps(business,ensure_ascii=False),customer['name'] if customer else 'Consumidor final',u['name'])).lastrowid
        for l in ls:
            lid=c.execute('INSERT INTO sale_lines(sale_id,product_id,name,code,qty,display_qty,presentation,unit_price,amount,cost_amount) VALUES(?,?,?,?,?,?,?,?,?,?)',(sid,*[l[k] for k in ('product_id','name','code','qty','display_qty','presentation','unit_price','amount','cost_amount')])).lastrowid
            for lot,q in take_lots(c,l['product_id'],l['qty'],True): c.execute('INSERT INTO allocations(line_id,lot_id,qty) VALUES(?,?,?)',(lid,lot,q))
            movement(c,uid,l['product_id'],-l['qty'],'Venta','Factura',sid)
        audit(c,uid,'Venta',sid); return {'id':sid}
    if path=='shift_open':
        if open_shift(c,uid,False): raise Error('Ya tienes una caja abierta')
        i=c.execute('INSERT INTO shifts(user_id,opened,initial) VALUES(?,?,?)',(uid,now(),num(p.get('initial',0),'efectivo inicial',100))).lastrowid; audit(c,uid,'Apertura de caja',i); return {'id':i}
    if path=='shift_close':
        sh=open_shift(c,uid); expected=shift_calc(c,sh); counted=num(p.get('counted'),'efectivo contado',100); c.execute('UPDATE shifts SET closed=?,expected=?,counted=?,notes=? WHERE id=?',(now(),expected,counted,txt(p.get('notes',''),'notas',False,1000),sh['id'])); audit(c,uid,'Cierre de caja',sh['id']); return {'expected':expected,'counted':counted}
    if path=='password':
        if not verify(p.get('old'),u['passhash']): raise Error('Contraseña actual incorrecta',403)
        c.execute('UPDATE users SET passhash=? WHERE id=?',(passhash(p.get('password')),uid)); c.execute('DELETE FROM sessions WHERE user_id=?',(uid,)); audit(c,uid,'Cambio de contraseña'); return {'logout':True}
    if path=='category':
        i=save_record(c,'categories',p,{'name':txt(p.get('name'),'nombre',True,80)}); audit(c,uid,'Categoría guardada',i); return {'id':i}
    if path=='category_delete':
        i=exists(c,'categories',p.get('id'))['id'];
        if scalar(c,'SELECT count(*) FROM products WHERE category_id=?',(i,)): raise Error('Mueve los productos a otra categoría antes de eliminarla')
        c.execute('DELETE FROM categories WHERE id=?',(i,)); audit(c,uid,'Categoría eliminada',i); return {}
    if path=='product':
        cat=exists(c,'categories',p.get('category_id')); code=txt(p.get('code',''),'código',False,80) or None; bar=txt(p.get('barcode',''),'código de barras',False,80) or None
        fields=dict(name=txt(p.get('name'),'nombre',True,150),code=code,barcode=bar,category_id=cat['id'],cost=num(p.get('cost'),'costo',100),margin=num(p.get('margin'),'ganancia',100,0,1000000),minimum=num(p.get('minimum',0),'mínimo',1000),unit=txt(p.get('unit','unidad'),'unidad',True,30),brand=txt(p.get('brand',''),'marca',False,100),notes=txt(p.get('notes',''),'notas',False,2000),active=int(bool(p.get('active',True))))
        if not p.get('id'): fields['created']=now()
        if p.get('id'):
            existing=exists(c,'products',p['id'])
            if existing['unit']!=fields['unit'] and (existing['stock'] or scalar(c,'SELECT count(*) FROM sale_lines WHERE product_id=?',(existing['id'],))): raise Error('No puedes cambiar la unidad base de un producto con existencias o ventas')
        for v in (code,bar):
            if v and (one(c,'SELECT id FROM products WHERE (code=? COLLATE NOCASE OR barcode=? COLLATE NOCASE) AND id!=?',(v,v,p.get('id') or 0)) or one(c,'SELECT id FROM packs WHERE barcode=? COLLATE NOCASE',(v,))): raise Error('Código ya utilizado')
        i=save_record(c,'products',p,fields)
        if not code:
            code=f'P-{i:06}'
            if one(c,'SELECT id FROM products WHERE id!=? AND (code=? COLLATE NOCASE OR barcode=? COLLATE NOCASE)',(i,code,code)) or one(c,'SELECT id FROM packs WHERE barcode=? COLLATE NOCASE',(code,)): code='P-'+secrets.token_hex(6).upper()
            c.execute('UPDATE products SET code=? WHERE id=?',(code,i))
        if not p.get('id'):
            q=num(p.get('stock',0),'stock inicial',1000)
            if q:
                expiry=day(p['expiry']) if p.get('expiry') else None; change_lot(c,i,q,txt(p.get('lot',''),'lote',False,100) or 'Inicial',expiry); movement(c,uid,i,q,'Entrada','Stock inicial')
        audit(c,uid,'Producto guardado',i); return {'id':i}
    if path=='stock':
        pr=exists(c,'products',p.get('product_id')); q=num(p.get('qty'),'cantidad',1000,-10**9,10**9); reason=txt(p.get('reason'),'motivo',True,300)
        if not q: raise Error('Cantidad distinta de cero')
        if q>0: change_lot(c,pr['id'],q,txt(p.get('lot',''),'lote',False,100),day(p['expiry']) if p.get('expiry') else None)
        elif p.get('lot_id'):
            l=exists(c,'lots',p['lot_id']);
            if l['product_id']!=pr['id'] or l['qty']<abs(q): raise Error('Lote insuficiente')
            c.execute('UPDATE lots SET qty=qty+? WHERE id=?',(q,l['id'])); c.execute('UPDATE products SET stock=stock+? WHERE id=?',(q,pr['id']))
        else: take_lots(c,pr['id'],-q)
        movement(c,uid,pr['id'],q,'Ajuste',reason); audit(c,uid,'Ajuste de stock',f"{pr['id']}: {q/1000} {reason}"); return {}
    if path=='pack':
        pr=exists(c,'products',p.get('product_id')); bar=txt(p.get('barcode',''),'código de barras',False,80) or None
        if bar and (one(c,'SELECT id FROM products WHERE code=? COLLATE NOCASE OR barcode=? COLLATE NOCASE',(bar,bar)) or one(c,'SELECT id FROM packs WHERE barcode=? COLLATE NOCASE AND id!=?',(bar,p.get('id') or 0))): raise Error('Código ya utilizado')
        i=save_record(c,'packs',p,dict(product_id=pr['id'],name=txt(p.get('name'),'presentación',True,80),factor=num(p.get('factor'),'equivalencia',1000,1,10**9),barcode=bar,active=int(bool(p.get('active',True))))); audit(c,uid,'Presentación guardada',i); return {'id':i}
    if path in ('supplier','customer'):
        table={'supplier':'suppliers','customer':'customers'}[path]; i=save_record(c,table,p,dict(name=txt(p.get('name'),'nombre',True,150),phone=txt(p.get('phone',''),'teléfono',False,80),notes=txt(p.get('notes',''),'notas',False,1000),active=int(bool(p.get('active',True))))); audit(c,uid,path,i); return {'id':i}
    if path=='purchase':
        sup=exists(c,'suppliers',p.get('supplier_id')); ls=p.get('lines');
        if not sup['active'] or not isinstance(ls,list) or not 1<=len(ls)<=200: raise Error('Selecciona proveedor y mercancía')
        items=[]
        for x in ls:
            pr=exists(c,'products',x.get('product_id')); q=num(x.get('qty'),'cantidad en unidades base',1000,1,10**9); amt=num(x.get('amount'),'costo total de la línea',100); expiry=day(x['expiry']) if x.get('expiry') else None; items.append((pr['id'],q,amt,expiry,txt(x.get('lot',''),'lote',False,100)))
        total=sum(x[2] for x in items); paid=num(p.get('paid',0),'pagado',100,0,total); i=c.execute('INSERT INTO purchases(supplier_id,ts,user_id,reference,total,paid) VALUES(?,?,?,?,?,?)',(sup['id'],now(),uid,txt(p.get('reference',''),'referencia',False,100),total,paid)).lastrowid
        for pid,q,amt,expiry,label in items:
            pr=exists(c,'products',pid); old=pr['stock']; newcost=rounded((Decimal(pr['cost'])*old+Decimal(amt)*1000)/(old+q)); lot=change_lot(c,pid,q,label,expiry); c.execute('UPDATE products SET cost=? WHERE id=?',(newcost,pid)); c.execute('INSERT INTO purchase_lines(purchase_id,product_id,qty,amount,lot_id) VALUES(?,?,?,?,?)',(i,pid,q,amt,lot)); movement(c,uid,pid,q,'Compra','Entrada de mercancía',i)
        audit(c,uid,'Compra',i); return {'id':i}
    if path=='supplier_payment':
        pu=exists(c,'purchases',p.get('purchase_id')); amt=num(p.get('amount'),'abono',100,1,pu['total']-pu['paid']); c.execute('UPDATE purchases SET paid=paid+? WHERE id=?',(amt,pu['id'])); c.execute('INSERT INTO supplier_payments(purchase_id,ts,user_id,amount,notes) VALUES(?,?,?,?,?)',(pu['id'],now(),uid,amt,txt(p.get('notes',''),'notas',False,300))); audit(c,uid,'Abono proveedor',pu['id']); return {}
    if path=='credit_payment':
        s=exists(c,'sales',p.get('sale_id')); amt=num(p.get('amount'),'abono',100,1,debt(c,s['id'])); method=p.get('method');
        if method not in ('efectivo','tarjeta','transferencia'): raise Error('Método inválido')
        sh=open_shift(c,uid); c.execute('INSERT INTO payments(sale_id,ts,user_id,shift_id,amount,method) VALUES(?,?,?,?,?,?)',(s['id'],now(),uid,sh['id'],amt,method)); audit(c,uid,'Abono cliente',s['id']); return {}
    if path=='expense':
        method=p.get('method','efectivo');
        if method not in ('efectivo','tarjeta','transferencia'): raise Error('Método inválido')
        sh=open_shift(c,uid,False) if p.get('cashbox') and method=='efectivo' else None
        if p.get('cashbox') and not sh: raise Error('Abre caja para registrar salida de efectivo')
        i=c.execute('INSERT INTO expenses(ts,user_id,category,description,amount,method,shift_id) VALUES(?,?,?,?,?,?,?)',(now(),uid,txt(p.get('category'),'categoría',True,100),txt(p.get('description'),'descripción',True,300),num(p.get('amount'),'importe',100,1),method,sh['id'] if sh else None)).lastrowid; audit(c,uid,'Gasto',i); return {'id':i}
    if path=='promo':
        pr=exists(c,'products',p.get('product_id')); start,end=day(p.get('start')),day(p.get('end'))
        if start>end: raise Error('Intervalo inválido')
        i=save_record(c,'promos',p,dict(product_id=pr['id'],name=txt(p.get('name'),'nombre',True,100),discount=num(p.get('discount'),'descuento',100,1,10000),min_qty=num(p.get('min_qty',1),'cantidad mínima',1000,1),start=start,end=end,active=int(bool(p.get('active',True))))); audit(c,uid,'Promoción',i); return {'id':i}
    if path=='return_correct':
        if duplicate_operation(c,uid,path,p): return {'duplicate':True}
        r=exists(c,'returns',p.get('return_id')); l=exists(c,'sale_lines',r['line_id']); reason=txt(p.get('reason'),'motivo',True,300)
        if type(p.get('restock')) is not bool or type(p.get('expected_restock')) is not bool or p['expected_restock']!=bool(r['restock']): raise Error('La devolución cambió. Recarga y revisa el estado.',409)
        new=int(p['restock']); old=r['restock']
        if new==old: raise Error('El estado de mercancía no cambió.')
        if p.get('confirmed') is not True: raise Error('Confirma que verificaste las existencias físicas.')
        if l['sale_id']!=r['sale_id']: raise Error('Factura inconsistente.',409)
        pr=exists(c,'products',l['product_id']); lots=return_lots(c,r,l); delta=r['qty'] if new else -r['qty']
        if pr['stock']!=scalar(c,'SELECT COALESCE(sum(qty),0) FROM lots WHERE product_id=?',(pr['id'],)): raise Error('Existencias y lotes no coinciden. Requiere revisión técnica.',409)
        if not new and (pr['stock']<r['qty'] or any(stock<q for _,q,stock in lots)): raise Error('No hay suficientes unidades en los lotes originales. No se aplicó ningún cambio.',409)
        for lot,q,_ in lots: c.execute('UPDATE lots SET qty=qty+? WHERE id=?',(q if new else -q,lot))
        c.execute('UPDATE products SET stock=stock+? WHERE id=?',(delta,pr['id']))
        c.execute('UPDATE returns SET restock=? WHERE id=?',(new,r['id']))
        c.execute('INSERT INTO return_corrections(return_id,user_id,ts,old_restock,new_restock,reason) VALUES(?,?,?,?,?,?)',(r['id'],uid,now(),old,new,reason))
        movement(c,uid,pr['id'],delta,'Corrección devolución',reason,r['id'])
        audit(c,uid,'Corrección devolución',f"Devolución {r['id']}; factura {r['sale_id']}; restitución {old} → {new}; stock {pr['stock']/1000} → {(pr['stock']+delta)/1000}; {reason}. Sin cambio de efectivo ni reembolso.")
        return {'id':r['id']}
    if path=='cash_adjust':
        if duplicate_operation(c,uid,path,p): return {'duplicate':True}
        sh=exists(c,'shifts',p.get('shift_id')); reason=txt(p.get('reason'),'motivo',True,300)
        if sh['closed'] is not None: raise Error('La caja ya está cerrada. Se conserva su arqueo histórico.',409)
        kind=p.get('kind'); amount=num(p.get('amount'),'importe',100,1)
        if kind not in ('entrada','salida','faltante','sobrante'): raise Error('Tipo de ajuste inválido.')
        before=shift_calc(c,sh); expected=num(p.get('expected'),'saldo esperado',1,-10**15,10**15)
        if before!=expected: raise Error('El saldo de caja cambió. Abre el formulario nuevamente.',409)
        delta=amount if kind in ('entrada','sobrante') else -amount
        if before+delta<0: raise Error('El ajuste dejaría el efectivo esperado en negativo.')
        reason=kind.capitalize()+': '+reason
        i=c.execute('INSERT INTO cash_adjustments(shift_id,user_id,ts,amount,reason,expected_before,expected_after) VALUES(?,?,?,?,?,?,?)',(sh['id'],uid,now(),delta,reason,before,before+delta)).lastrowid
        audit(c,uid,'Ajuste de caja',f"Ajuste {i}; caja {sh['id']}; saldo {before/100:.2f} → {(before+delta)/100:.2f}; {reason}. No modifica ventas, ganancias ni reembolsos.")
        return {'id':i}
    if path=='return':
        if duplicate_operation(c,uid,path,p): return {'duplicate':True}
        if type(p.get('restock')) is not bool: raise Error('Selecciona explícitamente el estado de la mercancía.')
        s=exists(c,'sales',p.get('sale_id'))
        if num(p.get('expected_returned'),'devoluciones previas')!=scalar(c,'SELECT COALESCE(sum(returned),0) FROM sale_lines WHERE sale_id=?',(s['id'],)): raise Error('La factura cambió. Vuelve a abrirla antes de devolver.',409)
        reason=txt(p.get('reason'),'motivo',True,300); restock=p['restock']; ls=rows(c,'SELECT * FROM sale_lines WHERE sale_id=?',(s['id'],)); target=p.get('line_id'); selected=[l for l in ls if l['id']==int(target)] if target else ls
        if not selected: raise Error('Línea no encontrada')
        count=0
        for l in selected:
            remaining=l['qty']-l['returned']; q=num(p.get('qty'),'cantidad base',1000,1,remaining) if target else remaining
            if not q: continue
            amt=rounded(Decimal(l['amount'])*(l['returned']+q)/l['qty'])-l['returned_amount']; cost=rounded(Decimal(l['cost_amount'])*(l['returned']+q)/l['qty'])-l['returned_cost']; cr=min(debt(c,s['id']),amt) if s['method']=='credito' else 0; refund=amt-cr; cash_refund=refund if s['method']=='efectivo' or (s['method']=='credito' and p.get('refund_cash')) else 0
            sh=open_shift(c,uid) if cash_refund else None
            left=q
            for a in rows(c,'SELECT * FROM allocations WHERE line_id=? ORDER BY id',(l['id'],)):
                n=min(left,a['qty']-a['returned']);
                if n:
                    c.execute('UPDATE allocations SET returned=returned+? WHERE id=?',(n,a['id']));
                    if restock: c.execute('UPDATE lots SET qty=qty+? WHERE id=?',(n,a['lot_id']))
                    left-=n
                if not left: break
            if left: raise Error('Asignación de lote inconsistente')
            if restock: c.execute('UPDATE products SET stock=stock+? WHERE id=?',(q,l['product_id'])); movement(c,uid,l['product_id'],q,'Devolución',reason,s['id'])
            c.execute('UPDATE sale_lines SET returned=returned+?,returned_amount=returned_amount+?,returned_cost=returned_cost+? WHERE id=?',(q,amt,cost,l['id'])); c.execute('INSERT INTO returns(sale_id,line_id,user_id,ts,qty,amount,cost_amount,restock,reason,shift_id,credit_reduction,cash_refund) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(s['id'],l['id'],uid,now(),q,amt,cost,int(restock),reason,sh['id'] if sh else None,cr,cash_refund)); count+=1
        if not count: raise Error('La factura ya está devuelta')
        complete=scalar(c,'SELECT count(*) FROM sale_lines WHERE sale_id=? AND returned<qty',(s['id'],))==0; c.execute('UPDATE sales SET status=? WHERE id=?',('anulada' if complete else 'parcial',s['id'])); audit(c,uid,'Devolución',s['id']); return {}
    if path=='user':
        role=p.get('role'); active=int(bool(p.get('active',True))); i=p.get('id');
        if role not in ('admin','seller'): raise Error('Rol inválido')
        if i and int(i)==uid and (role!='admin' or not active): raise Error('No puedes desactivar ni quitar tu propio permiso')
        fields=dict(username=txt(p.get('username'),'usuario',True,60),name=txt(p.get('name'),'nombre de persona',True,100),role=role,active=active)
        if p.get('password') or not i: fields['passhash']=passhash(p.get('password'))
        i=save_record(c,'users',p,fields); c.execute('DELETE FROM sessions WHERE user_id=?',(i,)); audit(c,uid,'Usuario guardado',i); return {'id':i}
    if path=='settings':
        for k in CONFIG:
            if k not in p: continue
            v=p[k]
            if k=='acento' and not re.fullmatch(r'#[0-9a-fA-F]{6}',str(v)): raise Error('Color inválido')
            if k=='tema' and v not in ('claro','oscuro'): raise Error('Tema inválido')
            if k=='tamano_botones' and v not in ('compacto','normal','grande'): raise Error('Tamaño de botones inválido')
            if k=='papel' and v not in ('58','80','A4'): raise Error('Formato inválido')
            if k=='dias_vencimiento': v=num(v,'días',1,1,365)
            elif k=='logo':
                if v and (not isinstance(v,str) or not re.fullmatch(r'data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+',v) or len(v)>500000): raise Error('Logotipo inválido o demasiado grande')
            else: v=txt(v,k,k=='nombre',300)
            c.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(k,json.dumps(v,ensure_ascii=False)))
        audit(c,uid,'Configuración guardada'); return {}
    raise Error('Ruta no encontrada',404)

ATTEMPTS={}; LOCK=threading.Lock()
class Handler(BaseHTTPRequestHandler):
    def valid_host(self):
        h=self.headers.get('Host',''); name=h.rsplit(':',1)[0] if ':' in h else h
        if h not in (name,f'{name}:{PORT}'): return False
        if name in ('localhost','127.0.0.1'): return True
        try: ip=ipaddress.ip_address(name); return HOST!='127.0.0.1' and ip.version==4 and ip.is_private
        except ValueError: return False
    def send_bytes(self,data,kind,status=200,extra=None):
        self.send_response(status); self.send_header('Content-Type',kind); self.send_header('Content-Length',str(len(data))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('X-Frame-Options','DENY'); self.send_header('Referrer-Policy','no-referrer'); self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        for k,v in (extra or {}).items(): self.send_header(k,v)
        self.end_headers(); self.wfile.write(data)
    def js(self,v,status=200,extra=None): self.send_bytes(json.dumps(v,ensure_ascii=False).encode(),'application/json; charset=utf-8',status,extra)
    def token(self):
        from http.cookies import SimpleCookie
        try: return SimpleCookie(self.headers.get('Cookie',''))['pulperia'].value
        except (KeyError,ValueError): return ''
    def user(self,c):
        u=one(c,'SELECT u.* FROM users u JOIN sessions s ON s.user_id=u.id WHERE s.token=? AND s.expires>? AND u.active=1',(hashlib.sha256(self.token().encode()).hexdigest(),int(time.time())))
        if not u: raise Error('Inicia sesión',401)
        return u
    def cookie(self,token=''):
        return {'Set-Cookie':f'pulperia={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={28800 if token else 0}'+('; Secure' if TLS else '')}
    def handle_error(self,e):
        if isinstance(e,Error): self.js({'error':str(e)},e.status)
        elif isinstance(e,sqlite3.IntegrityError): self.js({'error':'El registro está duplicado, en uso o contiene datos inválidos.'},409)
        elif isinstance(e,(ValueError,TypeError,KeyError,AttributeError)): self.js({'error':'Datos inválidos. Revisa el formulario.'},400)
        else: traceback.print_exc(); self.js({'error':'Error interno. Revisa la terminal del servidor.'},500)
    def do_GET(self):
        try:
            if not self.valid_host(): raise Error('Dirección de servidor no autorizada',403)
            path=urlsplit(self.path).path; qs=parse_qs(urlsplit(self.path).query)
            static={'/':(ROOT/'interfaz/index.html','text/html'),'/app.js':(ROOT/'interfaz/app.js','text/javascript'),'/estilos.css':(ROOT/'interfaz/estilos.css','text/css'),'/personal.css':(ROOT/'personalizacion/personal.css','text/css'),'/formularios.js':(ROOT/'interfaz/formularios.js','text/javascript')}
            if path in static:
                f,m=static[path]; return self.send_bytes(f.read_bytes() if f.exists() else b'',m+'; charset=utf-8')
            with db() as c:
                if path=='/api/status': return self.js({'setup':not scalar(c,'SELECT count(*) FROM users'),'local':self.client_address[0]=='127.0.0.1','name':settings(c)['nombre'],'version':VERSION})
                u=self.user(c); admin=u['role']=='admin'
                if path=='/api/state': return self.js(state(c,u))
                if path.startswith('/api/invoice/'): return self.js(sale_detail(c,num(path.split('/')[-1],'factura',lo=1),u))
                if not admin: raise Error('Acceso exclusivo del administrador',403)
                if path=='/api/stats': return self.js(stats(c,qs.get('start',[today()])[0],qs.get('end',[today()])[0]))
                if path=='/api/export':
                    out=io.StringIO(); w=csv.writer(out,delimiter=';'); w.writerow(['Código','Barras','Nombre','Categoría','Costo','Ganancia %','Precio','Stock','Unidad']); safe=lambda x: "'"+str(x) if str(x).lstrip().startswith(('=','+','-','@')) else str(x or '')
                    for p in product_list(c,True): w.writerow([safe(p[k]) for k in ('code','barcode','name','category')]+[p['cost']/100,p['margin']/100,p['price']/100,p['stock']/1000,safe(p['unit'])]);
                    return self.send_bytes(out.getvalue().encode('utf-8-sig'),'text/csv; charset=utf-8',extra={'Content-Disposition':'attachment; filename="inventario.csv"'})
                if path=='/api/report':
                    a=qs.get('start',[today()])[0]; b=qs.get('end',[today()])[0]; s=stats(c,a,b); out=io.StringIO(); w=csv.writer(out,delimiter=';'); w.writerow(['Desde',a,'Hasta',b]); w.writerow(['Ventas','Costo','Ganancia bruta','Gastos','Resultado']); w.writerow([s[k]/100 for k in ('revenue','cost','gross','expenses','net')]); w.writerow(['Producto','Cantidad neta','Ingresos']);
                    for r in s['rank']: w.writerow(["'"+r['name'] if r['name'].lstrip().startswith(('=','+','-','@')) else r['name'],r['qty']/1000,r['revenue']/100]);
                    return self.send_bytes(out.getvalue().encode('utf-8-sig'),'text/csv; charset=utf-8',extra={'Content-Disposition':'attachment; filename="reporte.csv"'})
                if path=='/api/backup':
                    name=qs.get('name',[''])[0]
                    if not re.fullmatch(r'[\w-]+\.sqlite3',name) or not (BACK/name).is_file(): raise Error('Respaldo no encontrado',404)
                    return self.send_bytes((BACK/name).read_bytes(),'application/octet-stream',extra={'Content-Disposition':f'attachment; filename="{name}"'})
                if path=='/api/purchase_detail':
                    i=num(qs.get('id',[0])[0],'compra',lo=1); return self.js({'lines':rows(c,'SELECT l.*,p.name FROM purchase_lines l JOIN products p ON p.id=l.product_id WHERE purchase_id=?',(i,)),'payments':rows(c,'SELECT * FROM supplier_payments WHERE purchase_id=?',(i,))})
                raise Error('Ruta no encontrada',404)
        except Exception as e: self.handle_error(e)
    def do_POST(self):
        try:
            if not self.valid_host(): raise Error('Acceso no autorizado',403)
            origin=self.headers.get('Origin'); expected=('https' if TLS else 'http')+'://'+self.headers['Host']
            if origin!=expected: raise Error('Origen de solicitud no autorizado',403)
            if self.headers.get('Content-Type','').split(';')[0]!='application/json': raise Error('Formato inválido',415)
            n=int(self.headers.get('Content-Length','0')); 
            if not 0<n<=700000: raise Error('Solicitud demasiado grande',413)
            p=json.loads(self.rfile.read(n));
            if not isinstance(p,dict): raise Error('Solicitud inválida')
            path=urlsplit(self.path).path.removeprefix('/api/')
            with db(True) as c:
                if path=='setup':
                    if self.client_address[0]!='127.0.0.1' or scalar(c,'SELECT count(*) FROM users'): raise Error('La configuración inicial solo está disponible en el servidor',403)
                    i=c.execute('INSERT INTO users(username,name,passhash,role) VALUES(?,?,?,\'admin\')',(txt(p.get('username'),'usuario',True,60),txt(p.get('name'),'nombre de persona',True,100),passhash(p.get('password')))).lastrowid; token=create_session(c,i); audit(c,i,'Configuración inicial'); result={}; extra=self.cookie(token)
                elif path=='login':
                    key=self.client_address[0]; t=time.time()
                    with LOCK:
                        a=[x for x in ATTEMPTS.get(key,[]) if t-x<300]
                        if len(a)>=10: raise Error('Demasiados intentos. Espera cinco minutos.',429)
                        ATTEMPTS[key]=a+[t]
                    u=one(c,'SELECT * FROM users WHERE username=? AND active=1',(str(p.get('username',''))[:60],))
                    if not u or not verify(p.get('password'),u['passhash']): raise Error('Usuario o contraseña incorrectos',401)
                    with LOCK: ATTEMPTS.pop(key,None)
                    token=create_session(c,u['id']); audit(c,u['id'],'Inicio de sesión'); result={}; extra=self.cookie(token)
                else:
                    u=self.user(c); extra=None
                    if path=='logout': c.execute('DELETE FROM sessions WHERE token=?',(hashlib.sha256(self.token().encode()).hexdigest(),)); result={}; extra=self.cookie()
                    elif path=='backup_create':
                        if u['role']!='admin': raise Error('Acceso exclusivo del administrador',403)
                        audit(c,u['id'],'Respaldo solicitado'); result={'backup':True}
                    else: result=action(c,u,path,p)
            if result.get('backup'): result={'name':backup().name}
            return self.js(result,extra=extra)
        except Exception as e: self.handle_error(e)
    def log_message(self,fmt,*args): print(f'[{now()}] {self.client_address[0]} {fmt % args}',flush=True)

def auto_backup():
    while True:
        try:
            files=sorted(BACK.glob('*-auto.sqlite3'))
            if not any(p.name.startswith(datetime.now().strftime('%Y%m%d')) for p in files): backup('auto')
            for p in files[:-14]: p.unlink()
        except Exception: traceback.print_exc()
        time.sleep(1800)
def main():
    global HOST,PORT,TLS
    ap=argparse.ArgumentParser(description='Servidor Pulpería El Niño')
    ap.add_argument('--lan',action='store_true',help='Red privada con HTTPS automático')
    ap.add_argument('--ip',help='IP privada adicional para el certificado (si la detección falla)')
    ap.add_argument('--port',type=int,default=8765)
    ap.add_argument('--cert'); ap.add_argument('--key'); ap.add_argument('--no-browser',action='store_true')
    a=ap.parse_args(); PORT=a.port; HOST='0.0.0.0' if a.lan else '127.0.0.1'
    if bool(a.cert)!=bool(a.key): ap.error('Se requieren --cert y --key')
    if a.ip and not a.lan: ap.error('--ip requiere --lan')
    from herramientas.https_local import detect_ips,private_ip,prepare
    ips=detect_ips() if a.lan else []
    if a.ip:
        if not private_ip(a.ip): ap.error('--ip debe ser una IPv4 privada (192.168.x.x, 10.x.x.x o 172.16-31.x.x)')
        if a.ip not in ips: ips.insert(0,a.ip)
    if a.lan and not ips: ap.error('No se encontró IP privada. Conecta al Wi-Fi o indica --ip con la dirección real de esta computadora.')
    init(); public=None
    try:
        if a.lan and not a.cert:
            a.cert,a.key,public,fp=prepare(DATA,ips)
        if a.cert:
            import ssl
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version=ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(a.cert,a.key); TLS=True
        server=ThreadingHTTPServer((HOST,PORT),Handler); server.daemon_threads=True
        if TLS: server.socket=ctx.wrap_socket(server.socket,server_side=True)
    except (OSError,RuntimeError) as e: raise SystemExit('No se pudo iniciar el servidor: '+str(e))
    threading.Thread(target=auto_backup,daemon=True).start()
    scheme='https' if TLS else 'http'; url=f'{scheme}://127.0.0.1:{PORT}'
    print(f'Pulpería El Niño {VERSION}\nEn esta computadora: {url}\nDatos: {DB}\nCtrl+C para detener.',flush=True)
    if a.lan:
        print('Direcciones para otros dispositivos de la misma red:',flush=True)
        for ip in ips: print(f'  https://{ip}:{PORT}',flush=True)
        if public:
            print(f'Perfil público para iPhone: {public / "Pulperia_El_Nino.mobileconfig"}\nHuella SHA256 de la CA: {fp}\nInstala el perfil y habilita confianza SSL solo si reconoces esta CA. No compartas seguridad_https ni sus claves. Consulta LEEME.txt.',flush=True)
    if not a.no_browser:
        import webbrowser
        threading.Timer(.5,lambda:webbrowser.open(url)).start()
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()
if __name__=='__main__': main()
