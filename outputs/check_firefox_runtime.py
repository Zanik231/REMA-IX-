import importlib.util
import json
import os
from pathlib import Path
report={'selenium':importlib.util.find_spec('selenium') is not None,
        'firefox':Path(r'C:\Program Files\Mozilla Firefox\firefox.exe').is_file(),
        'drivers':[str(x) for base in (Path.home()/'.cache/selenium',Path(r'C:\SharedFiles'))
                   if base.is_dir() for x in base.glob('**/geckodriver.exe')]}
Path(__file__).with_name('firefox-runtime.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
