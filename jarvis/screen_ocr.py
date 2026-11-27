"""Read on-screen text positions with the Windows OCR engine."""

import asyncio


def read_positions(image) -> tuple[tuple[str, float, float], ...]:
    try:
        return asyncio.run(_read(image))
    except (ImportError, OSError, RuntimeError, TypeError):
        return ()


async def _read(image) -> tuple[tuple[str, float, float], ...]:
    from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter

    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        languages = OcrEngine.available_recognizer_languages
        if not languages:
            return ()
        engine = OcrEngine.try_create_from_language(languages[0])
        if engine is None:
            return ()
    writer = DataWriter()
    try:
        writer.write_bytes(image.convert("RGBA").tobytes("raw", "BGRA"))
        bitmap = SoftwareBitmap.create_copy_from_buffer(
            writer.detach_buffer(), BitmapPixelFormat.BGRA8, image.width, image.height, BitmapAlphaMode.IGNORE,
        )
    finally:
        writer.close()
    try:
        result = await engine.recognize_async(bitmap)
    finally:
        bitmap.close()
    positions = []
    for line in result.lines:
        rectangles = [word.bounding_rect for word in line.words]
        if line.text and rectangles:
            left = min(rect.x for rect in rectangles)
            right = max(rect.x + rect.width for rect in rectangles)
            top = min(rect.y for rect in rectangles)
            bottom = max(rect.y + rect.height for rect in rectangles)
            positions.append((line.text, (left + right) / 2, (top + bottom) / 2))
    return tuple(positions)
