import json
import os
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'Parser/.avito-runtime'))
sys.path.insert(0,str(ROOT/'Parser'))
from selenium import webdriver
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from rema_parser import avito
sample=json.loads((ROOT/'outputs/avito-before.json').read_text(encoding='utf-8'))['listings'][0]
options=Options()
options.binary_location=r'C:\Program Files\Mozilla Firefox\firefox.exe'
options.page_load_strategy='eager'
options.add_argument('-no-remote')
options.add_argument('-new-instance')
profile=ROOT/'Parser/config'/os.getenv('REMA_AVITO_FIREFOX_PROFILE','avito-firefox-profile')
profile.mkdir(exist_ok=True)
options.add_argument('-profile')
options.add_argument(str(profile))
report={'url':sample['link_url'],'browser':'installed Firefox','databaseWrites':False}
driver=None
try:
    driver=webdriver.Firefox(options=options,service=Service(log_output=str(ROOT/'outputs/avito-geckodriver.log')))
    driver.set_window_size(1365,1000)
    driver.set_page_load_timeout(45)
    driver.get(sample['link_url'])
    report['title']=driver.title
    report['urlLoaded']=driver.current_url
    WebDriverWait(driver,20).until(lambda d: bool(d.find_elements(By.CSS_SELECTOR,avito.DETAIL_TITLE)) or
                                  'доступ ограничен' in d.title.casefold())
    report['title']=driver.title
    record=avito._detail(driver.page_source,sample['operation_kind'],driver.current_url)
    report.update(ready=True,listingId=record['external_id'],photos=len(record['avito_photo_urls']),sourceDate=record.get('source_date'))
except Exception as error:
    report.update(ready=False,error=str(error).splitlines()[0][:400])
finally:
    if driver is not None:
        try:
            driver.save_screenshot(str(ROOT/'outputs/avito-firefox-probe.png'))
        except Exception as error: report['screenshotError']=str(error).splitlines()[0][:200]
        try: driver.quit()
        except Exception: pass
    (ROOT/'outputs/avito-firefox-probe.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False),flush=True)
