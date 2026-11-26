"""Установка локального CPU-распознавания в папку проекта; изображения не отправляются."""
import hashlib
from io import BytesIO
from pathlib import Path
import subprocess
import sys
import zipfile

import requests

ROOT = Path(__file__).resolve().parents[1]
MODEL_NAME = "fast-s224-int8.onnx"
MODEL_SHA256 = "5f07e08676068e798efc9206f4ca4130dfc6073ad57289cf6b4c9f8805a5069f"
MODEL_SOURCE = "https://huggingface.co/ortusai/rightwayup/resolve/main/"


def download(url):
    response = requests.get(url, timeout=120)
    response.raise_for_status()
    return response.content


def main():
    if sys.platform != "win32":
        raise SystemExit("Этот установщик предназначен для Windows.")
    runtime = ROOT / ".captcha-python"
    runtime.mkdir(exist_ok=True)
    python = runtime / "python.exe"
    if not python.exists():
        print("Скачивание официального переносимого Python 3.13.17…", flush=True)
        data = download("https://www.python.org/ftp/python/3.13.17/python-3.13.17-embed-amd64.zip")
        with zipfile.ZipFile(BytesIO(data)) as archive:
            for name in archive.namelist():
                if not (runtime / name).resolve().is_relative_to(runtime.resolve()):
                    raise ValueError("Небезопасный путь в архиве Python.")
            archive.extractall(runtime)
        (runtime / "python313._pth").write_text("python313.zip\n.\nLib/site-packages\nimport site\n", encoding="utf-8")
    probe = subprocess.run([str(python), "-m", "pip", "--version"], capture_output=True)
    if probe.returncode:
        bootstrap = runtime / "get-pip.py"
        bootstrap.write_bytes(download("https://bootstrap.pypa.io/get-pip.py"))
        subprocess.run([str(python), str(bootstrap), "--no-warn-script-location"], check=True)
    subprocess.run([str(python), "-m", "pip", "install", "--only-binary=:all:",
                    "numpy>=2,<3", "onnxruntime>=1.20,<2", "Pillow>=11,<14", "--no-warn-script-location"], check=True)
    models = ROOT / "models/cian-rotation"
    models.mkdir(parents=True, exist_ok=True)
    model = models / MODEL_NAME
    if not model.exists() or hashlib.sha256(model.read_bytes()).hexdigest() != MODEL_SHA256:
        print("Скачивание открытой модели RightWayUp (~24 МБ)…", flush=True)
        data = download(MODEL_SOURCE + MODEL_NAME)
        if hashlib.sha256(data).hexdigest() != MODEL_SHA256:
            raise ValueError("Контрольная сумма модели изменилась. Установка остановлена.")
        temporary = models / (MODEL_NAME + ".part")
        temporary.write_bytes(data)
        temporary.replace(model)
    for name in ("README.md", "tiers.json"):
        if not (models / name).exists():
            (models / name).write_bytes(download(MODEL_SOURCE + name))
    print("Готово. Распознавание работает локально на CPU; аккаунт и API-ключ не нужны.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
