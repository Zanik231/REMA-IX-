import io
import json
from decimal import Decimal
from pathlib import Path
import sys
import time
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'Parser/.avito-runtime'))
sys.path.insert(0,str(ROOT/'Parser'))
from selenium import webdriver
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service
from PIL import Image
from rema_parser import avito,media
from rema_parser.records import price_terms
from scripts.refresh_avito_media import jobs

class Page:
    def __init__(self,driver): self.driver=driver
    @property
    def url(self): return self.driver.current_url
    def content(self): return self.driver.page_source
    def evaluate(self,script,arg=None): return self.driver.execute_script('return ('+script+')(arguments[0]);',arg)
    def screenshot(self,path,clip=None,**kwargs):
        data=self.driver.get_full_page_screenshot_as_png()
        with Image.open(io.BytesIO(data)) as image:
            if clip:
                width=self.driver.execute_script('return Math.max(document.documentElement.scrollWidth,document.documentElement.clientWidth)')
                scale=image.width/width
                image=image.crop(tuple(round(v*scale) for v in (clip['x'],clip['y'],clip['x']+clip['width'],clip['y']+clip['height'])))
            image.save(path,format='PNG')

options=Options()
options.binary_location=r'C:\Program Files\Mozilla Firefox\firefox.exe'
options.page_load_strategy='eager'
options.add_argument('-no-remote')
options.add_argument('-new-instance')
options.add_argument('-profile')
options.add_argument(str(ROOT/'Parser/config/avito-firefox-desktop-profile'))
report={'saved':0,'expired':0,'waitingForCheck':False,'items':[],'databaseWrites':False}
report_path=ROOT/'outputs/avito-firefox-collection.json'
def save(): report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
report['status']='starting'
save()
driver=webdriver.Firefox(options=options,service=Service(log_output=str(ROOT/'outputs/avito-firefox-collection-driver.log')))
try:
    driver.set_window_size(1365,1000)
    driver.maximize_window()
    driver.set_page_load_timeout(45)
    page=Page(driver)
    selected=jobs()
    report['total']=len(selected)
    for index,job in enumerate(selected):
        if index==0:
            report['items'].append({'id':job['external_obj_id'],'result':'expired_confirmed_by_user'})
            report['expired']+=1
            continue
        entry={'id':job['external_obj_id']}
        try:
            driver.get(job['link_url'])
            while True:
                if (ROOT/'outputs/avito-firefox-stop').exists():
                    raise RuntimeError('Сбор остановлен оператором')
                text=driver.execute_script('return document.body?.innerText || ""')
                if 'Объявление истекло' in text or 'Объявление не посмотреть' in text:
                    entry['result']='expired'; report['expired']+=1
                    break
                if driver.find_elements('css selector',avito.DETAIL_TITLE):
                    report['waitingForCheck']=False
                    report['status']='collecting'
                    break
                if 'проблем' in driver.title.casefold() or 'Пройти проверку' in text:
                    report['waitingForCheck']=True
                    report['status']='waiting_for_manual_check'
                    report['currentUrl']=job['link_url']
                    save()
                time.sleep(2)
            if entry.get('result')=='expired':
                report['items'].append(entry);save();time.sleep(3);continue
            kind='land' if job['object_view']=='Земля' else 'commercial'
            record=avito._detail(page.content(),job['operation_kind'],page.url,kind=kind)
            assert record['external_id']==job['external_obj_id'],'Different listing loaded'
            terms=price_terms(record)
            same=(terms is not None and job['price_amount'] is not None and Decimal(str(terms[0]))==job['price_amount']
                  and terms[1]==job['price_basis'] and terms[2]==job['rent_period'])
            version=(job['date_recording'],job['id_history']) if same else None
            media.capture_browser_media(page,ROOT/'Parser/media','avito',record,version)
            entry.update(result='saved',photos=len(record['avito_photo_urls']))
            report['saved']+=1
        except Exception as error:
            entry.update(result='error',error=str(error).splitlines()[0][:400])
            if report['waitingForCheck']:
                report['items'].append(entry);save();break
        report['items'].append(entry);save()
        print(json.dumps(entry,ensure_ascii=False),flush=True)
        time.sleep(4)
finally:
    driver.quit()
    save()
