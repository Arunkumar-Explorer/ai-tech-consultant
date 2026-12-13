"""Optional text recognition on Windows. Raw screenshot text stays local."""

from winrt.windows.graphics.imaging import BitmapDecoder
from winrt.windows.media.ocr import OcrEngine
from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream


async def recognize(content: bytes) -> str:
    engine = OcrEngine.try_create_from_user_profile_languages()
    if not engine:
        raise RuntimeError("Install a Windows OCR language before enabling local OCR.")
    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(content)
    await writer.store_async()
    writer.detach_stream()
    stream.seek(0)
    decoder = await BitmapDecoder.create_async(stream)
    if max(decoder.pixel_width, decoder.pixel_height) > OcrEngine.max_image_dimension:
        return ""
    bitmap = await decoder.get_software_bitmap_async()
    result = await engine.recognize_async(bitmap)
    return " ".join(result.text.split())[:1800]
