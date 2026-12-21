#!/usr/bin/env python3
import hashlib
import json
import sys
import time
from pathlib import Path

from PIL import Image

# Base directory setup
SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_DIR = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from precompute_data import main as precompute_site_data  # noqa: E402

SRC_IMG_DIR = PROJECT_DIR / "_original_assets"
DEST_IMG_DIR = PROJECT_DIR / "assets" / "img" / "posts"
MANIFEST_FILE = DEST_IMG_DIR / ".build_manifest.json"

IMAGE_SPECS = [
    {"suffix": "_placehold", "width": 230},
    {"suffix": "_thumb", "width": 535},
    {"suffix": "_thumb@2x", "width": 1070},
    {"suffix": "_xs", "width": 575},
    {"suffix": "_sm", "width": 767},
    {"suffix": "_md", "width": 991},
    {"suffix": "_lg", "width": 1999},
    {"suffix": "", "width": 1920},
]


def get_file_hash(filepath: Path) -> str:
    """Returns SHA-256 hash of a file."""
    hasher = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def process_images() -> bool:
    """Resizes original images into required variants with caching. Returns True on success."""
    if not SRC_IMG_DIR.exists():
        print(f"Skipping image processing: {SRC_IMG_DIR} not found.")
        return True

    DEST_IMG_DIR.mkdir(parents=True, exist_ok=True)

    manifest = {}
    if MANIFEST_FILE.exists():
        try:
            with open(MANIFEST_FILE, "r", encoding="utf-8") as f:
                manifest = json.load(f)
        except Exception:
            manifest = {}

    new_manifest = {}
    extensions = ("*.jpg", "*.jpeg", "*.png", "*.JPG", "*.JPEG", "*.PNG")
    src_images = []
    for ext in extensions:
        src_images.extend(SRC_IMG_DIR.glob(ext))

    processed_count = 0
    skipped_count = 0
    error_count = 0
    start_time = time.time()

    for src_path in sorted(src_images):
        stem = src_path.stem
        file_hash = get_file_hash(src_path)
        cache_key = f"{src_path.name}:{file_hash}"

        all_outputs_exist = True
        expected_outputs = []
        for spec in IMAGE_SPECS:
            out_path = DEST_IMG_DIR / f"{stem}{spec['suffix']}.jpg"
            expected_outputs.append(out_path)
            if not out_path.exists():
                all_outputs_exist = False

        if all_outputs_exist and manifest.get(src_path.name) == cache_key:
            new_manifest[src_path.name] = cache_key
            skipped_count += 1
            continue

        try:
            with Image.open(src_path) as img:
                if img.mode in ("RGBA", "P", "LA"):
                    img = img.convert("RGB")
                orig_width, orig_height = img.size

                for spec, out_path in zip(IMAGE_SPECS, expected_outputs):
                    target_width = spec["width"]
                    target_height = int(round((target_width / float(orig_width)) * orig_height))
                    resized_img = img.resize((target_width, target_height), Image.Resampling.LANCZOS)
                    resized_img.save(
                        out_path,
                        "JPEG",
                        quality=70,
                        progressive=True,
                        optimize=True,
                    )

            new_manifest[src_path.name] = cache_key
            processed_count += 1
        except Exception as e:
            error_count += 1
            print(f"[IMG ERROR] Failed processing {src_path.name}: {e}", file=sys.stderr)

    with open(MANIFEST_FILE, "w", encoding="utf-8") as f:
        json.dump(new_manifest, f, indent=2)

    elapsed = time.time() - start_time
    print(f"[IMG] Resized {processed_count} image(s), skipped {skipped_count} up-to-date image(s) in {elapsed:.3f}s")
    return error_count == 0


def main() -> None:
    precompute_site_data([])
    if not process_images():
        sys.exit(1)


if __name__ == "__main__":
    main()
