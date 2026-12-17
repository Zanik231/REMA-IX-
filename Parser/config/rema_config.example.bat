@echo off
rem Local PostgreSQL connection. Do not commit passwords.
set "DB_NAME=land_plots_db"
set "DB_USER=postgres"
set "DB_HOST=localhost"
set "DB_PORT=5432"
rem Empty password falls back to REMA_DB_PASSWORD or PGPASSWORD.
set "DB_PASSWORD="
rem Regular collection only. --full and --service read all pages unless --pages N is passed.
set "PAGES=20"
rem Pause after each completed cycle, in minutes. Restart the service after editing.
set "REMA_SERVICE_INTERVAL_MINUTES=120"
rem Empty PY uses .venv\Scripts\python.exe when available, otherwise python.
set "PY="

rem Geoapify Free plan: get your personal key at https://myprojects.geoapify.com/
rem With a key, --full and --service send up to 100 missing addresses to Geoapify per run.
rem Use --no-geocode to skip. Keep the key only in the ignored config/rema_config.bat.
rem set "REMA_GEOAPIFY_API_KEY="

rem Avito: --full requires all four search URLs and no HTML_DIR. Other modes also allow HTML.
rem Double literal percent signs in a URL when writing it in a BAT file.
rem set "REMA_AVITO_SALE_URL="
rem set "REMA_AVITO_RENT_URL="
rem set "REMA_AVITO_SALE_HTML_DIR="
rem set "REMA_AVITO_RENT_HTML_DIR="
rem set "REMA_AVITO_LAND_SALE_URL="
rem set "REMA_AVITO_LAND_RENT_URL="
rem set "REMA_AVITO_LAND_SALE_HTML_DIR="
rem set "REMA_AVITO_LAND_RENT_HTML_DIR="
rem Cian: public Chromium search in Tomsk. Local rotation CAPTCHA: --cian-local-captcha.
rem Install the offline CPU model: python scripts/install_cian_rotation.py
rem Optional override for the local inference Python (no API keys/accounts required).
rem set "REMA_CIAN_CAPTCHA_PYTHON="
rem Override the four public search URLs for another region/filter.
rem set "REMA_CIAN_SALE_URL=https://tomsk.cian.ru/cat.php?deal_type=sale&engine_version=2&offer_type=commercial&region=5016"
rem set "REMA_CIAN_RENT_URL=https://tomsk.cian.ru/cat.php?deal_type=rent&engine_version=2&offer_type=commercial&region=5016"
rem set "REMA_CIAN_LAND_SALE_URL=https://tomsk.cian.ru/cat.php?deal_type=sale&engine_version=2&offer_type=suburban&region=5016&object_type[0]=3"
rem set "REMA_CIAN_LAND_RENT_URL=https://tomsk.cian.ru/cat.php?deal_type=rent&engine_version=2&offer_type=suburban&region=5016&object_type[0]=3"
rem Optional --cian-agent-api: config/cian-sale.json, config/cian-rent.json, config/cian-cookie.txt.
rem Chromium cookies: auto-load config/cian-browser-cookies.json or .txt if present.
rem Accepts exported cookies JSON, Playwright storage_state or a one-line Cookie header.
rem set "REMA_CIAN_COOKIES_FILE=config/cian-browser-cookies.json"
rem Land queries: config/cian-land-sale.json, config/cian-land-rent.json.
rem set "REMA_CIAN_LAND_SALE_QUERY="
rem set "REMA_CIAN_LAND_RENT_QUERY="

rem Ollama defaults. Override in rema_config.bat if needed.
rem set "REMA_OLLAMA_URL=http://192.168.0.10:11434"
rem set "REMA_OLLAMA_MODEL=qwen3:4b"
rem set "REMA_OLLAMA_TIMEOUT=120"
rem start_qwen_rx570.bat uses the model above and enables Vulkan0.
rem Optional non-standard Ollama executable location:
rem set "REMA_OLLAMA_EXE=C:\Users\YOUR_USER\AppData\Local\Programs\Ollama\ollama.exe"
rem For slow GPU responses, set REMA_OLLAMA_TIMEOUT=600 in the local config.
