"""TLS para red local. La CA se genera en cada instalación, nunca se distribuye su clave."""
import ipaddress, os, plistlib, re, secrets, shutil, socket, ssl, subprocess, sys, tempfile, uuid
from pathlib import Path

NETWORKS=tuple(ipaddress.ip_network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16'))
def private_ip(value):
    try:
        addr=ipaddress.IPv4Address(value)
        return any(addr in n for n in NETWORKS)
    except ValueError: return False

def detect_ips():
    found=[]
    def add(v):
        if private_ip(v) and v not in found: found.append(v)
    # UDP connect chooses an interface without sending a packet.
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
            s.connect(('192.0.2.1',9)); add(s.getsockname()[0])
    except OSError: pass
    if sys.platform=='darwin':
        try:
            out=subprocess.check_output(['/sbin/ifconfig'],text=True)
            for v in re.findall(r'\binet\s+(\d+\.\d+\.\d+\.\d+)',out): add(v)
        except (OSError,subprocess.SubprocessError): pass
    else:
        try:
            for v in socket.gethostbyname_ex(socket.gethostname())[2]: add(v)
        except OSError: pass
    return found

def prepare(data, ips):
    exe=shutil.which('openssl')
    if not exe or os.name=='nt':
        try:
            import cryptography
        except ImportError:
            if not exe: raise RuntimeError('Para HTTPS instala cryptography: py -3 -m pip install -r requirements-https.txt (Windows) o python3 -m pip install -r requirements-https.txt (Mac/Linux).')
        else: return prepare_crypto(data,ips)
    tls=data/'seguridad_https'; tls.mkdir(mode=0o700,parents=True,exist_ok=True)
    if os.name!='nt': tls.chmod(0o700)
    ca=tls/'ca.pem'; cak=tls/'ca.key'; leaf=tls/'servidor.pem'; key=tls/'servidor.key'; meta=tls/'direcciones.txt'
    def run(*args):
        result=subprocess.run([exe,*map(str,args)],capture_output=True,text=True)
        if result.returncode: raise RuntimeError('OpenSSL: '+result.stderr.strip())
        return result.stdout
    def valid(p, seconds):
        return p.is_file() and subprocess.run([exe,'x509','-in',str(p),'-checkend',str(seconds),'-noout'],capture_output=True).returncode==0
    # Do not silently replace an existing trust root if its key is missing or expired.
    if ca.exists()!=cak.exists(): raise RuntimeError('CA incompleta. Recupera ambos archivos de seguridad_https de tu respaldo.')
    if ca.exists() and not valid(ca,100*86400): raise RuntimeError('La CA local caducó o caducará pronto. Se requiere renovar la CA y la confianza de los dispositivos.')
    with tempfile.TemporaryDirectory(dir=tls) as tmp:
        tmp=Path(tmp)
        if not ca.exists():
            cfg=tmp/'ca.cnf'; cfg.write_text('[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=ca\n[dn]\nCN=Pulperia El Nino CA '+secrets.token_hex(3)+'\n[ca]\nbasicConstraints=critical,CA:TRUE,pathlen:0\nkeyUsage=critical,keyCertSign,cRLSign\nsubjectKeyIdentifier=hash\n')
            run('req','-new','-x509','-newkey','rsa:3072','-nodes','-sha256','-days','1825','-config',cfg,'-keyout',tmp/'ca.key','-out',tmp/'ca.pem')
            (tmp/'ca.key').chmod(0o600); os.replace(tmp/'ca.key',cak); os.replace(tmp/'ca.pem',ca)
        addresses=','.join(['DNS:localhost','IP:127.0.0.1']+['IP:'+v for v in sorted(set(ips))])
        if not (key.exists() and valid(leaf,7*86400) and meta.exists() and meta.read_text()==addresses):
            ext=tmp/'ext.cnf'; ext.write_text('[server]\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\nsubjectAltName='+addresses+'\n')
            run('req','-new','-newkey','rsa:2048','-nodes','-sha256','-subj','/CN=Pulperia El Nino','-keyout',tmp/'key','-out',tmp/'csr')
            run('x509','-req','-in',tmp/'csr','-CA',ca,'-CAkey',cak,'-set_serial','0x'+secrets.token_hex(16),'-days','90','-sha256','-extfile',ext,'-extensions','server','-out',tmp/'leaf')
            run('verify','-CAfile',ca,tmp/'leaf')
            (tmp/'key').chmod(0o600); os.replace(tmp/'key',key); os.replace(tmp/'leaf',leaf); meta.write_text(addresses)
    if os.name!='nt': cak.chmod(0o600); key.chmod(0o600)
    return export_public(data,ca,leaf,key)

def export_public(data,ca,leaf,key):
    # Only public certificate is exported. Stable profile UUID for same CA.
    cert=ssl.PEM_cert_to_DER_cert(ca.read_text()); import hashlib
    fp=hashlib.sha256(cert).hexdigest(); identifier='local.pulperia.'+fp[:24]
    profile={'PayloadType':'Configuration','PayloadVersion':1,'PayloadIdentifier':identifier,'PayloadUUID':str(uuid.uuid5(uuid.NAMESPACE_DNS,identifier)).upper(),'PayloadDisplayName':'Pulperia El Nino - HTTPS local','PayloadDescription':'Confianza para la CA privada de este servidor. Instalar solo si reconoces su origen.','PayloadOrganization':'Pulperia El Nino','PayloadRemovalDisallowed':False,'PayloadContent':[{'PayloadType':'com.apple.security.root','PayloadVersion':1,'PayloadIdentifier':identifier+'.ca','PayloadUUID':str(uuid.uuid5(uuid.NAMESPACE_DNS,identifier+'.ca')).upper(),'PayloadDisplayName':'Pulperia El Nino CA local','PayloadCertificateFileName':'Pulperia_El_Nino_CA.cer','PayloadContent':cert}]}
    public=data/'certificado_publico'; public.mkdir(exist_ok=True)
    (public/'Pulperia_El_Nino_CA.cer').write_bytes(cert)
    with (public/'Pulperia_El_Nino.mobileconfig').open('wb') as f: plistlib.dump(profile,f)
    return leaf,key,public,fp


def prepare_crypto(data,ips):
    """Portable TLS generation, without requiring the OpenSSL command on Windows."""
    from datetime import datetime, timedelta, timezone
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
    tls=data/'seguridad_https'; tls.mkdir(mode=0o700,parents=True,exist_ok=True)
    ca=tls/'ca.pem'; cak=tls/'ca.key'; leaf=tls/'servidor.pem'; key=tls/'servidor.key'; meta=tls/'direcciones.txt'
    now=datetime.now(timezone.utc)
    def readcert(path): return x509.load_pem_x509_certificate(path.read_bytes())
    def private(path): return serialization.load_pem_private_key(path.read_bytes(),password=None)
    def keybytes(k): return k.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())
    def write(path,content,secret=False):
        with tempfile.NamedTemporaryFile(dir=tls,delete=False) as f:
            tmp=Path(f.name); f.write(content)
        try:
            if secret and os.name!='nt': tmp.chmod(0o600)
            os.replace(tmp,path)
        finally: tmp.unlink(missing_ok=True)
    def valid(path,days):
        try: return readcert(path).not_valid_after_utc > now+timedelta(days=days)
        except (OSError,ValueError): return False
    def name(cn): return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,cn)])
    def builder(subject,issuer,pub,days):
        return x509.CertificateBuilder().subject_name(subject).issuer_name(issuer).public_key(pub).serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=5)).not_valid_after(now+timedelta(days=days))
    if ca.exists()!=cak.exists(): raise RuntimeError('CA incompleta. Recupera ambos archivos de seguridad_https del respaldo.')
    if ca.exists() and not valid(ca,100): raise RuntimeError('La CA local caducó o caducará pronto. Es necesario renovarla y configurar la confianza.')
    if not ca.exists():
        k=rsa.generate_private_key(public_exponent=65537,key_size=3072); n=name('Pulperia El Nino CA '+secrets.token_hex(3))
        cert=builder(n,n,k.public_key(),1825).add_extension(x509.BasicConstraints(ca=True,path_length=0),critical=True).add_extension(x509.KeyUsage(False,False,False,False,False,True,True,False,False),critical=True).add_extension(x509.SubjectKeyIdentifier.from_public_key(k.public_key()),critical=False).sign(k,hashes.SHA256())
        write(cak,keybytes(k),True); write(ca,cert.public_bytes(serialization.Encoding.PEM))
    issuer=readcert(ca); signer=private(cak)
    if signer.public_key().public_numbers()!=issuer.public_key().public_numbers(): raise RuntimeError('La clave y certificado de la CA no coinciden.')
    addresses=','.join(['DNS:localhost','IP:127.0.0.1']+['IP:'+v for v in sorted(set(ips))])
    if not (key.exists() and valid(leaf,7) and meta.exists() and meta.read_text()==addresses):
        k=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        san=x509.SubjectAlternativeName([x509.DNSName('localhost'),x509.IPAddress(ipaddress.IPv4Address('127.0.0.1'))]+[x509.IPAddress(ipaddress.IPv4Address(v)) for v in sorted(set(ips))])
        cert=builder(name('Pulperia El Nino'),issuer.subject,k.public_key(),90).add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True).add_extension(x509.KeyUsage(True,False,True,False,False,False,False,False,False),critical=True).add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),critical=False).add_extension(san,critical=False).add_extension(x509.SubjectKeyIdentifier.from_public_key(k.public_key()),critical=False).add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(signer.public_key()),critical=False).sign(signer,hashes.SHA256())
        write(key,keybytes(k),True); write(leaf,cert.public_bytes(serialization.Encoding.PEM)); meta.write_text(addresses)
    return export_public(data,ca,leaf,key)
