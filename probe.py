import hashlib, random, string, urllib.request, urllib.parse, gzip, json, re, sys
PREFS='devdump/shared_prefs/share_showstarts_fans.xml'
s=open(PREFS,encoding='utf-8',errors='ignore').read()
imei=re.search(r'name="imei"[^>]*>(.*?)</string>', s, re.S).group(1)
UID='559449'
COOKIE='JSESSID=88db765bc1a9148a95988ba2cab77f6147c6eef683'
BASE='https://api1.starfans.com'

def rnd(n):
    return ''.join(random.choice(string.ascii_lowercase+string.digits) for _ in range(n))

def signed(params):
    p=dict(params)
    p.setdefault('_authOnce', rnd(40))
    ss='&'.join(f'{k}={p[k]}' for k in sorted(p)) + '#xusong#'
    p['_authKey']=hashlib.md5(ss.encode()).hexdigest()
    return p

def base_params():
    return dict(sys_v='35', app_v='2.6.8', terminal='android', self_userid=UID, uvkey=imei, app_o='0', sysModel='23013RK75C')

def post(path, **extra):
    p=base_params(); p.update(extra)
    p=signed(p)
    data=urllib.parse.urlencode(p).encode()
    req=urllib.request.Request(BASE+path, data=data, headers={'Cookie':COOKIE,'User-Agent':'okhttp/3.12.0'})
    r=urllib.request.urlopen(req, timeout=30)
    b=r.read()
    if b[:2]==b'\x1f\x8b': b=gzip.decompress(b)
    return json.loads(b.decode('utf-8'))

if __name__=='__main__':
    path=sys.argv[1]
    extra={}
    for a in sys.argv[2:]:
        k,v=a.split('=',1); extra[k]=v
    print(json.dumps(post(path, **extra), ensure_ascii=False)[:5000])
