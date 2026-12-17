import configparser
import json
import os
from pathlib import Path
import sqlite3

ROOT=Path(__file__).resolve().parents[1]
base=Path(os.environ['APPDATA'])/'Mozilla/Firefox'
paths=[]
config=configparser.ConfigParser()
config.read(base/'profiles.ini',encoding='utf-8-sig')
for section in config.sections():
    if not section.startswith('Profile'): continue
    entry=config[section]
    path=Path(entry.get('Path',''))
    if entry.get('IsRelative','1')=='1': path=base/path
    paths.append(path)
paths.extend([ROOT/'Parser/config/avito-firefox-profile',ROOT/'Parser/config/avito-firefox-desktop-profile'])
report=[]
for profile in dict.fromkeys(paths):
    db=profile/'cookies.sqlite'
    if not db.is_file(): continue
    item={'profile':str(profile)}
    try:
        with sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True,timeout=10) as conn:
            count,access=conn.execute("SELECT count(*),max(lastAccessed) FROM moz_cookies WHERE host='avito.ru' OR host LIKE '%.avito.ru'").fetchone()
        item.update(avitoCookies=count,lastAccessed=access)
    except Exception as error: item['error']=str(error)
    report.append(item)
(ROOT/'outputs/firefox-cookie-profiles.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False))
