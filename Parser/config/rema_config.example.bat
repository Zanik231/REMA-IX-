@echo off
rem Local PostgreSQL connection. Do not commit passwords.
set "DB_NAME=land_plots_db"
set "DB_USER=postgres"
set "DB_HOST=localhost"
set "DB_PORT=5432"
rem Empty password falls back to REMA_DB_PASSWORD or PGPASSWORD.
set "DB_PASSWORD="
set "PAGES=20"
rem Empty PY uses .venv\Scripts\python.exe when available, otherwise python.
set "PY="

rem Avito: set the search URL OR the directory with saved HTML per operation.
rem Double literal percent signs in a URL when writing it in a BAT file.
rem set "REMA_AVITO_SALE_URL="
rem set "REMA_AVITO_RENT_URL="
rem set "REMA_AVITO_SALE_HTML_DIR="
rem set "REMA_AVITO_RENT_HTML_DIR="
rem Cian defaults: config/cian-sale.json, config/cian-rent.json, config/cian-cookie.txt.

rem Ollama defaults. Override in rema_config.bat if needed.
rem set "REMA_OLLAMA_URL=http://192.168.0.10:11434"
rem set "REMA_OLLAMA_MODEL=qwen3:4b"
rem set "REMA_OLLAMA_TIMEOUT=120"
