#!/usr/bin/env python3
"""Copia automática de datos oficiales del INE para Nhood Site Intelligence.

Descarga, para cada provincia, exactamente las consultas que la herramienta
necesita para calcular población, hogares y renta por sección censal dentro de
las isócronas, más el padrón municipal completo y el seccionado censal.
Guarda cada respuesta original (sin modificar) comprimida en gzip, con un
índice de trazabilidad (URL, fecha de consulta, bytes y SHA-256).
Fuente: Instituto Nacional de Estadística (INE). Reutilización con cita de la fuente.
"""
import gzip, hashlib, json, os, re, sys, time, urllib.request, urllib.error
from datetime import datetime, timezone

TEMPUS = 'https://servicios.ine.es/wstempus/js/ES/'
GEOS = 'https://www.ine.es/geoserver/ogc/features/v1/collections'
OUT = os.path.join('data', 'ine')
UA = {'User-Agent': 'Nhood-Site-Intelligence-mirror/1.0 (+https://github.com/andresgarciaterriza/nhoo-site-intelligence)'}
PT = json.load(open(os.path.join(os.path.dirname(__file__), 'pt.json')))
ONLY = [p for p in os.environ.get('PROVINCIAS', '').split(',') if p]

# Consultas provinciales que usa socio() (mismos parámetros y mismo orden)
AD = [17338, 274520, 366830, 366831, 366832, 366833, 391401]          # ADRH demografía (tv=260)
RT = [284048, 284052]                                                 # ADRH renta (tv=482)
AGES = [(360, 15654), (360, 15655), (360, 15656), (360, 15070), (357, 15071), (360, 15665), (360, 15661)]

def write_gz(path, raw):
    # gzip determinista (sin fecha ni nombre): un dato que no cambia no crea un archivo nuevo en el historial
    with open(path, 'wb') as f:
        with gzip.GzipFile(filename='', mode='wb', fileobj=f, compresslevel=9, mtime=0) as g:
            g.write(raw)

def key(path):
    return re.sub(r'[^A-Za-z0-9_\-]', '_', path.replace('?', '__').replace('&', '__').replace(':', '-').replace('=', '_').replace('/', '_'))

def fetch(url, tries=5, timeout=600):
    last = None
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            last = 'HTTP %s' % e.code
            if e.code in (400, 404):
                break
        except Exception as e:  # noqa
            last = repr(e)
        time.sleep(3 * (k + 1))
    raise RuntimeError(last)

INDEX = {'generado_utc': None, 'fuente': 'Instituto Nacional de Estadística (INE)', 'licencia': 'Reutilización de datos del INE con cita de la fuente',
         'tempus': {}, 'secciones': {}, 'provincias': {}, 'errores': []}

def save_tempus(path):
    url = TEMPUS + path
    t = datetime.now(timezone.utc).isoformat()
    try:
        st, raw = fetch(url)
    except Exception as e:
        INDEX['errores'].append({'url': url, 'error': str(e), 'consultado_utc': t})
        print('ERROR', url, e, flush=True)
        return None
    k = key(path)
    os.makedirs(os.path.join(OUT, 'tempus'), exist_ok=True)
    write_gz(os.path.join(OUT, 'tempus', k + '.json.gz'), raw)
    INDEX['tempus'][k] = {'url': url, 'http': st, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest(), 'consultado_utc': t}
    time.sleep(0.4)
    try:
        return json.loads(raw.decode('utf-8'))
    except Exception:
        return None

def provincia(p, T):
    info = {}
    for tid in (T[0], T[4], T[6]):
        g = save_tempus('GRUPOS_TABLA/%s' % tid)
        if not isinstance(g, list) or not g:
            continue
        gr = next((x for x in g if re.search(r'territor|provincia|municip|secci', str(x.get('Nombre', '')), re.I)), g[0])
        save_tempus('VALORES_GRUPOSTABLA/%s/%s' % (tid, gr['Id']))
    for c in AD:
        save_tempus('DATOS_TABLA/%s?tv=260:%s&nult=1' % (T[4], c))
    for c in RT:
        save_tempus('DATOS_TABLA/%s?tv=482:%s&nult=1' % (T[1], c))
    for i, tid in enumerate((T[6], T[8], T[9])):
        j = save_tempus('DATOS_TABLA/%s?tv=18:451&nult=1' % tid)
        if i == 0 and isinstance(j, list):
            ys = [d.get('Anyo') for s in j for d in (s.get('Data') or []) if d.get('Valor') is not None]
            if ys:
                info['censo_anio'] = max(ys)
    for v, c in AGES:
        save_tempus('DATOS_TABLA/%s?tv=18:451&tv=%s:%s&nult=1' % (T[5], v, c))
    save_tempus('DATOS_TABLA/%s?tip=AM' % T[0])   # padrón municipal completo (todas las series y años)
    INDEX['provincias'][p] = info

def secciones():
    t = datetime.now(timezone.utc).isoformat()
    try:
        st, raw = fetch(GEOS + '?f=json')
        cols = json.loads(raw)
    except Exception as e:
        INDEX['errores'].append({'url': GEOS, 'error': str(e)})
        return
    os.makedirs(os.path.join(OUT, 'secciones'), exist_ok=True)
    write_gz(os.path.join(OUT, 'secciones', 'collections.json.gz'), raw)
    ids = [c['id'] for c in cols.get('collections', [])]
    yrs = sorted({int(m.group(1)) for i in ids for m in [re.search(r'Secciones_(\d{4})$', i)] if m}, reverse=True)
    layers = [i for i in ids if i.endswith('SU.VectorStatisticalUnit')] + [i for i in ids for y in yrs[:2] if i.endswith('Secciones_%d' % y)]
    tiles = []
    for zona in ([-9.5, 35.0, 4.5, 44.0], [-18.3, 27.5, -13.3, 29.5]):   # península, Baleares, Ceuta y Melilla; Canarias
        x = zona[0]
        while x < zona[2]:
            y = zona[1]
            while y < zona[3]:
                tiles.append([x, y, min(x + 1, zona[2]), min(y + 1, zona[3])])
                y += 1
            x += 1
    for lay in layers:
        seen, feats, fallos = set(), [], 0
        for tb in tiles:
            si, lim = 0, 2000
            while True:
                url = '%s/%s/items?f=json&limit=%d&startIndex=%d&bbox=%s' % (GEOS, lay, lim, si, ','.join('%g' % v for v in tb))
                try:
                    st, raw = fetch(url)
                    j = json.loads(raw)
                except Exception as e:
                    INDEX['errores'].append({'url': url, 'error': str(e)})
                    fallos += 1
                    break
                fs = j.get('features') or []
                for f in fs:
                    pr = f.get('properties') or {}
                    cid = pr.get('CUSEC') or f.get('id')
                    if cid in seen:
                        continue
                    seen.add(cid)
                    feats.append(f)
                si += len(fs)
                if not fs or (j.get('numberMatched') is not None and si >= j['numberMatched']):
                    break
                time.sleep(0.3)
            time.sleep(0.3)
        print(lay, len(feats), 'secciones;', fallos, 'cuadrículas con fallo', flush=True)
        if fallos:
            INDEX['errores'].append({'capa': lay, 'aviso': '%d cuadrículas no se descargaron: la capa queda incompleta y no se publica' % fallos})
            continue
        if not feats:
            continue
        name = lay.split(':')[-1]
        by, bb = {}, {}
        for f in feats:
            pr = f.get('properties') or {}
            p = str(pr.get('CPRO') or str(pr.get('CUMUN') or pr.get('CUSEC') or '')[:2]).zfill(2)
            by.setdefault(p, []).append(f)
        d = os.path.join(OUT, 'secciones', name)
        os.makedirs(d, exist_ok=True)
        for p, fs in by.items():
            xs, ys = [], []
            def walk(c):
                if isinstance(c[0], (int, float)):
                    xs.append(c[0]); ys.append(c[1])
                else:
                    for cc in c:
                        walk(cc)
            for f in fs:
                walk(f['geometry']['coordinates'])
            bb[p] = [min(xs), min(ys), max(xs), max(ys)]
            raw = json.dumps({'type': 'FeatureCollection', 'features': fs}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            write_gz(os.path.join(d, p + '.geojson.gz'), raw)
        INDEX['secciones'][name] = {'capa': lay, 'url': '%s/%s/items' % (GEOS, lay), 'consultado_utc': t, 'secciones': len(feats), 'bbox_provincias': bb}

def main():
    INDEX['generado_utc'] = datetime.now(timezone.utc).isoformat()
    secciones()
    for p, T in sorted(PT.items()):
        if ONLY and p not in ONLY:
            continue
        print('Provincia', p, flush=True)
        provincia(p, T)
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, 'index.json'), 'w', encoding='utf-8') as f:
        json.dump(INDEX, f, ensure_ascii=False, indent=1)
    print('Hecho:', len(INDEX['tempus']), 'consultas,', len(INDEX['errores']), 'errores')

if __name__ == '__main__':
    main()
