@echo off
chcp 65001 >nul
setlocal
pushd "%~dp0"
if errorlevel 1 exit /b 1
call scripts\env.bat
if not defined REMA_OLLAMA_MODEL set "REMA_OLLAMA_MODEL=qwen3:4b"
rem RX 570 on this server was detected as Vulkan0 with 8 GiB VRAM.
set "OLLAMA_HOST=127.0.0.1:11434"
set "OLLAMA_VULKAN=1"
set "GGML_VK_VISIBLE_DEVICES=0"
set "OLLAMA_LLM_LIBRARY="
set "CUDA_VISIBLE_DEVICES=-1"
set "HIP_VISIBLE_DEVICES=-1"
set "ROCR_VISIBLE_DEVICES=-1"
set "OLLAMA_CONTEXT_LENGTH=4096"
set "OLLAMA_NUM_PARALLEL=1"
set "OLLAMA_MAX_LOADED_MODELS=1"
set "OLLAMA_GPU_OVERHEAD=536870912"
set "OLLAMA_KEEP_ALIVE=30m"
set "OLLAMA_LOAD_TIMEOUT=10m"
rem Conservative settings for Polaris: do not require flash attention.
set "OLLAMA_FLASH_ATTENTION=0"
set "OLLAMA_KV_CACHE_TYPE=f16"
set "OLLAMA_NO_CLOUD=1"
if not defined OLLAMA_MODELS if exist "C:\OllamaModels" set "OLLAMA_MODELS=C:\OllamaModels"
if /i "%~1"=="--check" goto check
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\start_qwen_rx570.ps1
set "QWEN_START_RC=%ERRORLEVEL%"
echo.
pause
popd & exit /b %QWEN_START_RC%

:check
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\start_qwen_rx570.ps1 -Check
set "QWEN_START_RC=%ERRORLEVEL%"
popd & exit /b %QWEN_START_RC%
