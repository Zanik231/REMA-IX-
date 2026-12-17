"""Вернуть цвет миниатюрам старых снимков из фотографий того же объявления."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageChops, ImageOps, ImageStat


def photo_boxes(gray):
    # В старой галерее RU09 вокруг миниатюр рамка #999 и отступ 5px.
    pixels = gray.tobytes()
    for width, height in ((160, 120), (120, 90)):
        border = b"\x99" * (width + 12)
        offset = 0
        while (start := pixels.find(border, offset)) >= 0:
            offset = start + len(border)
            y, x = divmod(start, gray.width)
            visible = min(height, gray.height - y - 6)
            if visible < 30 or x + len(border) > gray.width:
                continue
            if any(gray.getpixel((x, row)) != 153 or
                   gray.getpixel((x + len(border) - 1, row)) != 153
                   for row in (y + 1, y + 6, y + visible)):
                continue
            yield x + 6, y + 6, width, height, visible


def restore(path):
    with Image.open(path) as gray:
        if gray.mode != "L":
            return 0
        boxes = list(photo_boxes(gray))
        photos = []
        if boxes:
            for file in sorted(path.parent.glob("photo-*.webp")):
                with Image.open(file) as photo:
                    photos.append(photo.convert("RGB"))
        result = None
        count = 0
        for x, y, w, h, visible in boxes:
            target = gray.crop((x, y, x + w, y + visible))
            if ImageStat.Stat(target).stddev[0] < 15:
                continue
            candidates = []
            for photo in photos:
                tile = ImageOps.fit(photo, (w, h)).crop((0, 0, w, visible))
                error = ImageStat.Stat(ImageChops.difference(target, tile.convert("L"))).rms[0]
                if error <= 10:
                    candidates.append(tile)
            if len(candidates) != 1:
                continue
            _, cb, cr = candidates[0].convert("YCbCr").split()
            if all(125 <= low and high <= 131 for low, high in (cb.getextrema(), cr.getextrema())):
                continue
            if result is None:
                result = gray.convert("RGB")
            result.paste(Image.merge("YCbCr", (target, cb, cr)).convert("RGB"), (x, y))
            count += 1
        if result is not None:
            history = path.parent / 'history'
            history.mkdir(exist_ok=True)
            with TemporaryDirectory(dir=history) as temp:
                output = Path(temp) / "screenshot-gallery-color.png"
                result.save(output)
                output.replace(history / output.name)
        return count


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1] / "media" / "ru09"
    with ThreadPoolExecutor(max_workers=6) as pool:
        counts = list(pool.map(restore, root.glob("*/*/screenshot.png")))
    print(f"Обновлено копий: {sum(n > 0 for n in counts)}, миниатюр: {sum(counts)}")
