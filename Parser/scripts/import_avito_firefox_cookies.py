"""Экспорт только cookies Авито из Firefox в защищённый Playwright storage state."""
import argparse
import configparser
import csv
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]


def convert(row,now):
    host,name,value,path,expiry,secure,http_only,same_site,attributes=row
    if not (host=='avito.ru' or host.endswith('.avito.ru')) or attributes:
        return None
    if expiry>0 and expiry<=now: return None
    # Firefox can retain effectively unlimited expirations; Chromium rejects
    # timestamps outside its range. Never extend the original lifetime.
    expires=min(expiry,int(now)+400*86400) if expiry>0 else -1
    cookie=dict(name=name,value=value,domain=host,path=path or '/',secure=bool(secure),httpOnly=bool(http_only),expires=expires)
    if same_site in (1,2): cookie['sameSite']={1:'Lax',2:'Strict'}[same_site]
    elif secure: cookie['sameSite']='None'
    return cookie


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile',type=Path)
    args=parser.parse_args()
    profiles=[]
    if args.profile: profiles=[args.profile]
    else:
        base=Path(os.environ['APPDATA'])/'Mozilla/Firefox'
        config=configparser.ConfigParser()
        config.read(base/'profiles.ini',encoding='utf-8-sig')
        for section in config.sections():
            if not section.startswith('Profile'): continue
            data=config[section]
            path=Path(data['Path'])
            profiles.append(base/path if data.get('IsRelative','1')=='1' else path)
    candidates=[]
    for profile in profiles:
        db=profile/'cookies.sqlite'
        if not db.is_file(): continue
        with sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True,timeout=10) as conn:
            rows=conn.execute('''SELECT host,name,value,path,expiry,isSecure,isHttpOnly,sameSite,originAttributes
                FROM moz_cookies WHERE host='avito.ru' OR host LIKE '%.avito.ru' ''').fetchall()
            access=conn.execute("SELECT max(lastAccessed) FROM moz_cookies WHERE host='avito.ru' OR host LIKE '%.avito.ru'").fetchone()[0]
        if rows: candidates.append((access or 0,profile,rows))
    if not candidates: raise RuntimeError('В обычных профилях Firefox нет cookies Авито')
    _,profile,rows=max(candidates,key=lambda x:x[0])
    cookies=[cookie for row in rows if (cookie:=convert(row,time.time()))]
    if not cookies: raise RuntimeError('Нет подходящих действующих cookies Авито')
    target=ROOT/'config/avito-firefox-cookies.json'
    descriptor,temporary=tempfile.mkstemp(prefix='.avito-session-',suffix='.json',dir=target.parent)
    try:
        if os.name=='nt':
            identity=subprocess.check_output(['whoami','/user','/fo','csv','/nh'],encoding='utf-8',errors='replace')
            sid=next(csv.reader(io.StringIO(identity)))[1]
            subprocess.run(['icacls',temporary,'/inheritance:r','/grant:r',f'*{sid}:(F)','*S-1-5-18:(F)'],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        else: os.chmod(temporary,0o600)
        with os.fdopen(descriptor,'w',encoding='utf-8') as stream:
            descriptor=None
            json.dump({'cookies':cookies,'origins':[]},stream,ensure_ascii=False)
        Path(temporary).replace(target)
    finally:
        if descriptor is not None: os.close(descriptor)
        Path(temporary).unlink(missing_ok=True)
    print(json.dumps({'cookies':len(cookies),'skipped':len(rows)-len(cookies),'profile':str(profile),
                      'storageState':str(target),'valuesLogged':False},ensure_ascii=False))


if __name__=='__main__': main()
