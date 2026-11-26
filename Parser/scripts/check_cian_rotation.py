"""Проверка локального распознавания и ползунка на своём HTML, без запросов к Циану."""
import argparse
import base64
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from playwright.sync_api import sync_playwright
from rema_parser.cian_captcha import try_solve


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("image", type=Path)
    args = parser.parse_args()
    data = base64.b64encode(args.image.read_bytes()).decode("ascii")
    template = """<!doctype html><style>
      .captcha-root{padding:30px}.captcha-img img{width:152px;height:152px}
      .captcha-control{position:relative;width:275px;height:20px;background:#ddd;margin-top:60px}
      .captcha-control-button{position:absolute;left:0;top:-15px;width:50px;height:50px;background:cyan;border-radius:50%}
      #ready{display:none}
      </style><div class=captcha-root><div class=captcha-img><img src="data:image/png;base64,IMAGE"></div>
      <div class=captcha-control><div class=captcha-control-button></div></div></div><h1 id=ready>Ready</h1>
      <script>
      const handle=document.querySelector('.captcha-control-button'), image=document.querySelector('img');
      let start=null, angle=0;
      handle.addEventListener('mousedown',event=>{start=event.clientX;event.preventDefault()});
      document.addEventListener('mousemove',event=>{
        if(start===null)return;const dx=Math.max(0,Math.min(225,event.clientX-start));
        handle.style.left=dx+'px';angle=SIGN*360*dx/225;image.style.transform='rotate('+angle+'deg)';
      });
      document.addEventListener('mouseup',()=>{
        if(start===null)return;start=null;
        const error=Math.abs(((angle-150)%360+540)%360-180);
        if(error<5)document.querySelector('#ready').style.display='block';
      });
      </script>"""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            for sign in (1, -1):
                page = browser.new_page()
                page.set_content(template.replace("IMAGE", data).replace("SIGN", str(sign)))
                if not try_solve(page, '#ready'):
                    raise SystemExit(f"Локальная проверка ползунка не прошла: направление {sign}")
                print(f"Локальная проверка пройдена: направление {sign}")
                page.close()
        finally:
            browser.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
