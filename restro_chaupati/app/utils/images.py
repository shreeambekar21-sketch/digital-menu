"""Safe image upload, validation, and Pillow optimization."""

from __future__ import annotations

import uuid
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.datastructures import FileStorage


class ImageUploadError(ValueError):
    """Raised when an uploaded image fails validation."""


def save_optimized_menu_image(
    file_storage: FileStorage | None,
    upload_folder: str,
    allowed_extensions: set[str] | None = None,
) -> str | None:
    """Validate and save an uploaded food image as an optimized JPEG under upload_folder.

    Returns the public URL path (e.g., '/uploads/menu_xxx.jpg') or None if no file provided.
    """
    if file_storage is None or not file_storage.filename:
        return None

    allowed = allowed_extensions or {"png", "jpg", "jpeg", "webp"}
    ext = Path(file_storage.filename).suffix.lower().lstrip(".")
    if ext not in allowed:
        raise ImageUploadError("Unsupported image format. Please upload PNG, JPG, or WebP.")

    try:
        file_storage.stream.seek(0)
        img = Image.open(file_storage.stream)
        img.verify()
        file_storage.stream.seek(0)
        img = Image.open(file_storage.stream)
        img = ImageOps.exif_transpose(img).convert("RGB")
    except (UnidentifiedImageError, OSError) as exc:
        raise ImageUploadError("Uploaded file is not a valid image.") from exc

    # Resize cleanly to fit within 800x600 without upscaling
    img.thumbnail((800, 600), Image.Resampling.LANCZOS)

    out_dir = Path(upload_folder)
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_name = f"menu_{uuid.uuid4().hex[:16]}.jpg"
    out_path = out_dir / safe_name
    img.save(out_path, format="JPEG", quality=84, optimize=True, progressive=True)

    return f"/uploads/{safe_name}"
