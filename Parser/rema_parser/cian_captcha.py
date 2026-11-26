"""Локальная модель поворота и одна попытка прохождения видимого ползунка.

Никаких сервисов распознавания, токенов сторонних провайдеров или перебора.
Незнакомая CAPTCHA и неуверенные прогнозы остаются для ручного прохождения.
"""
import json
import math
import os
import subprocess
import tempfile
from pathlib import Path

from .records import SourceError
from .settings import PROJECT_ROOT

IMAGE = '.captcha-root .captcha-img img'
HANDLE = '.captcha-root .captcha-control-button'
TRACK = '.captcha-root .captcha-control'


def predict_image(image_path):
    runtime = Path(os.getenv("REMA_CIAN_CAPTCHA_PYTHON") or PROJECT_ROOT / ".captcha-python/python.exe")
    model_dir = PROJECT_ROOT / "models/cian-rotation"
    if not runtime.is_file() or not (model_dir / "fast-s224-int8.onnx").is_file():
        raise SourceError("Локальное распознавание не установлено: python scripts/install_cian_rotation.py")
    try:
        result = subprocess.run(
            [str(runtime), str(PROJECT_ROOT / "scripts/cian_rotation_worker.py"),
             "--image", str(image_path), "--model-dir", str(model_dir)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env={**os.environ, "PYTHONUTF8": "1"}, check=False)
        prediction = json.loads(result.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as error:
        raise SourceError("Локальная модель поворота не смогла обработать картинку.") from error
    if result.returncode or prediction.get("error"):
        raise SourceError("Ошибка локального движка поворота: " + str(prediction.get("error") or result.returncode))
    for key in ("correction_cw", "confidence", "equivariance_error"):
        value = prediction.get(key)
        if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
            raise SourceError("Локальная модель вернула некорректный прогноз.")
    if not 0 <= prediction["correction_cw"] < 360 or not 0 <= prediction["confidence"] <= 1:
        raise SourceError("Угол или уверенность вне допустимого диапазона.")
    if not isinstance(prediction.get("abstain"), bool):
        raise SourceError("Модель не сообщила результат проверки уверенности.")
    return prediction


def slider_distance(correction_cw, degrees_per_pixel, travel):
    if not all(math.isfinite(value) for value in (correction_cw, degrees_per_pixel, travel)):
        raise SourceError("Некорректная геометрия ползунка.")
    if abs(degrees_per_pixel) < 0.1 or travel <= 0:
        raise SourceError("Не удалось определить направление вращения ползунка.")
    angle = correction_cw % 360 if degrees_per_pixel > 0 else -((-correction_cw) % 360)
    distance = angle / degrees_per_pixel
    if distance < 0 or distance > travel + 1:
        raise SourceError("Требуемый угол выходит за пределы ползунка.")
    return min(distance, travel)


def _visual_rotation(image):
    # Только чтение отображаемого CSS; скрытые ответы и серверные токены не читаются.
    return image.evaluate("""image => {
        let angle = 0;
        for (let node = image, depth = 0; node && depth < 3; node = node.parentElement, depth++) {
            const transform = getComputedStyle(node).transform;
            if (transform && transform !== 'none') {
                const m = new DOMMatrixReadOnly(transform);
                angle += Math.atan2(m.b, m.a) * 180 / Math.PI;
            }
        }
        return angle;
    }""")


def try_solve(page, ready_selector):
    """Возвращает успех только после появления содержимого запрошенной страницы."""
    from playwright.sync_api import Error, TimeoutError

    frame = next((frame for frame in page.frames if frame.locator(IMAGE).count() == 1 and
                  frame.locator(HANDLE).count() == 1 and frame.locator(TRACK).count() == 1), None)
    if frame is None:
        print("[cian/captcha] Этот тип CAPTCHA локальный алгоритм не поддерживает.", flush=True)
        return False
    image = frame.locator(IMAGE)
    try:
        with tempfile.TemporaryDirectory(prefix="rema-cian-rotation-") as directory:
            path = Path(directory) / "image.png"
            image.screenshot(path=str(path), timeout=10000)
            prediction = predict_image(path)
        print(f"[cian/captcha] Локальная модель: уверенность {prediction['confidence']:.3f}; "
              f"расхождение {prediction['equivariance_error']:.1f}°.", flush=True)
        if prediction["abstain"]:
            print("[cian/captcha] Модель сомневается; ползунок не трогаем.", flush=True)
            return False
        handle = frame.locator(HANDLE).bounding_box()
        track = frame.locator(TRACK).bounding_box()
        if not handle or not track or abs(handle["x"] - track["x"]) > 4:
            print("[cian/captcha] Ползунок уже перемещён или его геометрия неизвестна.", flush=True)
            return False
        travel = track["width"] - handle["width"]
        if travel < 100 or travel > 1000:
            return False
        x, y = handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2
        initial_rotation = _visual_rotation(image)
        page.mouse.move(x, y)
        page.mouse.down()
        try:
            # Измеряем реальное вращение в пределах одного удержания ползунка.
            step = min(20, travel / 10)
            page.mouse.move(x + step, y, steps=5)
            page.wait_for_timeout(120)
            delta = (_visual_rotation(image) - initial_rotation + 180) % 360 - 180
            distance = slider_distance(prediction["correction_cw"], delta / step, travel)
            page.mouse.move(x + distance, y, steps=25)
            page.wait_for_timeout(120)
            achieved = (_visual_rotation(image) - initial_rotation) % 360
            error = abs((achieved - prediction["correction_cw"] + 180) % 360 - 180)
            if error > 3:
                raise SourceError("Отображаемый поворот не совпал с рассчитанным.")
        except (Error, SourceError):
            page.mouse.move(x, y, steps=5)
            raise
        finally:
            page.mouse.up()
        try:
            page.locator(ready_selector).first.wait_for(timeout=15000)
        except TimeoutError:
            print("[cian/captcha] Сайт не подтвердил прохождение. Автоповтора не будет.", flush=True)
            return False
        print("[cian/captcha] Страница загружена после локального решения.", flush=True)
        return True
    except (Error, SourceError) as error:
        print(f"[cian/captcha] {error}", flush=True)
        return False
