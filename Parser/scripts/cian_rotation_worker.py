"""Локальное определение поворота. Никаких сетевых вызовов и загрузок моделей."""
import argparse
import json
import math
from pathlib import Path


def circular_difference(a, b):
    return (a - b + 180) % 360 - 180


def decode(probabilities):
    values = [float(value) for value in probabilities]
    if len(values) != 360 or any(not math.isfinite(value) or value < 0 for value in values):
        raise ValueError("Модель вернула некорректное распределение углов.")
    if not 0.98 <= sum(values) <= 1.02:
        raise ValueError("Выход модели не является распределением вероятностей.")
    peak = max(range(360), key=values.__getitem__)
    confidence = sum(values[(peak + offset) % 360] for offset in range(-10, 11))
    offset = sum(offset * values[(peak + offset) % 360] for offset in range(-10, 11)) / max(confidence, 1e-12)
    return (peak + offset) % 360, min(confidence, 1.0)


def combine(predictions, threshold=0.738, tolerance=8):
    corrected = [(angle + turn) % 360 for angle, confidence, turn in predictions]
    x = sum(math.cos(math.radians(angle)) for angle in corrected)
    y = sum(math.sin(math.radians(angle)) for angle in corrected)
    angle = math.degrees(math.atan2(y, x)) % 360
    confidence = min(prediction[1] for prediction in predictions)
    error = max(abs(circular_difference(candidate, angle)) for candidate in corrected)
    abstain = confidence < threshold or error > tolerance
    return {"angle_cw": round(angle, 3), "correction_cw": round((-angle) % 360, 3),
            "confidence": round(confidence, 5), "equivariance_error": round(error, 3),
            "abstain": abstain,
            "reason": "низкая уверенность" if confidence < threshold else "несогласованные повороты" if error > tolerance else None}


def predict(image_path, model_dir):
    import hashlib
    import numpy as np
    import onnxruntime as ort
    from PIL import Image, ImageOps

    model = Path(model_dir) / "fast-s224-int8.onnx"
    expected = "5f07e08676068e798efc9206f4ca4130dfc6073ad57289cf6b4c9f8805a5069f"
    if hashlib.sha256(model.read_bytes()).hexdigest() != expected:
        raise ValueError("Контрольная сумма локальной модели не совпадает.")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(model), sess_options=options, providers=["CPUExecutionProvider"])
    mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
    std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
    predictions = []
    with Image.open(image_path) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
        for turn in (0, 90, 180, 270):
            rotated = image.rotate(turn, expand=True)
            scale = 224 / max(rotated.size)
            rotated = rotated.resize((max(1, round(rotated.width * scale)), max(1, round(rotated.height * scale))),
                                     Image.Resampling.BICUBIC)
            canvas = Image.new("RGB", (224, 224), (124, 116, 104))
            canvas.paste(rotated, ((224 - rotated.width) // 2, (224 - rotated.height) // 2))
            tensor = ((np.asarray(canvas, dtype=np.float32) / 255 - mean) / std).transpose(2, 0, 1)[None]
            output = session.run(["prob"], {"image": tensor})[0][0]
            angle, confidence = decode(output)
            predictions.append((angle, confidence, turn))
    return combine(predictions)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", required=True)
    parser.add_argument("--model-dir", required=True)
    args = parser.parse_args()
    try:
        result = predict(args.image, args.model_dir)
    except Exception as error:
        print(json.dumps({"error": type(error).__name__, "message": str(error)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
