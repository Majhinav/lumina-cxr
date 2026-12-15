from __future__ import annotations

import hashlib
import json
import os
import warnings
from datetime import datetime, timezone
from pathlib import Path
from typing import TypedDict

import cv2
import numpy as np
import tensorflow as tf
from PIL import Image, ImageOps, UnidentifiedImageError


ROOT = Path(__file__).resolve().parent
LEGACY_CLASSES = ["Normal", "Pneumonia"]
MULTICLASS_CLASSES = ["Lung Opacity", "Normal", "Viral Pneumonia"]
LEGACY_MODEL_PATH = ROOT / "lumina_cxr_precision.h5"
MULTICLASS_MODEL_PATH = ROOT / "lumina_cxr_multiclass.keras"
if configured_model_path := os.getenv("LUMINA_MODEL_PATH"):
    MODEL_PATH = Path(configured_model_path)
    if not MODEL_PATH.is_absolute():
        MODEL_PATH = ROOT / MODEL_PATH
elif (
    MULTICLASS_MODEL_PATH.is_file()
    and MULTICLASS_MODEL_PATH.with_suffix(".json").is_file()
):
    MODEL_PATH = MULTICLASS_MODEL_PATH
else:
    MODEL_PATH = LEGACY_MODEL_PATH
MODEL_MANIFEST_PATH = MODEL_PATH.with_suffix(".json")
MAX_ASPECT_RATIO = 3.0
MIN_ASPECT_RATIO = 1 / MAX_ASPECT_RATIO
CLINICAL_WARNING = (
    "AI-assisted model score only, not a diagnosis. Have the result reviewed "
    "by a qualified clinician."
)


class PredictionResult(TypedDict):
    label: str
    scores_per_class: dict[str, float]
    model_version: str
    timestamp: str
    warnings: list[str]


class UploadValidationError(ValueError):
    """Raised when an uploaded file is not an acceptable image."""


def _configured_upload_limit() -> int:
    raw_limit = os.getenv("MAX_UPLOAD_BYTES", str(10 * 1024 * 1024))
    try:
        upload_limit = int(raw_limit)
    except ValueError as exc:
        raise RuntimeError("MAX_UPLOAD_BYTES must be a positive integer.") from exc
    if upload_limit <= 0:
        raise RuntimeError("MAX_UPLOAD_BYTES must be a positive integer.")
    return upload_limit


MAX_UPLOAD_BYTES = _configured_upload_limit()
if not MODEL_PATH.is_file():
    raise FileNotFoundError(f"Model file was not found: {MODEL_PATH}")

model = tf.keras.models.load_model(MODEL_PATH, compile=False)
if MODEL_MANIFEST_PATH.is_file():
    with MODEL_MANIFEST_PATH.open(encoding="utf-8") as manifest_file:
        MODEL_MANIFEST = json.load(manifest_file)
    manifest_classes = MODEL_MANIFEST.get("classes")
    if not isinstance(manifest_classes, list) or not all(
        isinstance(class_name, str) for class_name in manifest_classes
    ):
        raise RuntimeError("The model manifest must contain a list of class names.")
    if frozenset(manifest_classes) != frozenset(MULTICLASS_CLASSES):
        raise RuntimeError("The model manifest contains unsupported class names.")
    CLASSES = manifest_classes
else:
    MODEL_MANIFEST = {}
    CLASSES = LEGACY_CLASSES

if model.output_shape[-1] != len(CLASSES):
    raise RuntimeError(
        f"Model returns {model.output_shape[-1]} scores, but {len(CLASSES)} "
        "class labels are configured."
    )


def _model_version(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as model_file:
        for chunk in iter(lambda: model_file.read(1024 * 1024), b""):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


MODEL_VERSION = _model_version(MODEL_PATH)


def pneumonia_routing_score(scores: dict[str, float]) -> float:
    abnormal_scores = [
        scores[label]
        for label in ("Viral Pneumonia", "Lung Opacity", "Pneumonia")
        if label in scores
    ]
    if abnormal_scores:
        return max(abnormal_scores)
    raise RuntimeError("The selected model does not have a pneumonia class.")


def preprocess_xray(pil_image: Image.Image) -> np.ndarray:
    img_array = np.array(pil_image)

    if len(img_array.shape) == 2:
        img_array = cv2.cvtColor(img_array, cv2.COLOR_GRAY2RGB)
    elif len(img_array.shape) == 3 and img_array.shape[2] == 4:
        img_array = cv2.cvtColor(img_array, cv2.COLOR_RGBA2RGB)

    resized_img = cv2.resize(img_array, (224, 224))
    normalized_img = resized_img.astype("float32") / 255.0
    return np.expand_dims(normalized_img, axis=0)


def validate_image_upload(file_path: str | os.PathLike[str] | None) -> tuple[
    Image.Image, list[str]
]:
    if not file_path:
        raise UploadValidationError("Please upload a PNG or JPEG image.")

    path = Path(file_path)
    suffix = path.suffix.lower()
    expected_format = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG"}.get(suffix)
    if expected_format is None:
        raise UploadValidationError("Only PNG and JPEG images are supported.")

    try:
        file_size = path.stat().st_size
    except OSError as exc:
        raise UploadValidationError("The uploaded file could not be accessed.") from exc
    if file_size > MAX_UPLOAD_BYTES:
        limit_mib = MAX_UPLOAD_BYTES / (1024 * 1024)
        raise UploadValidationError(
            f"File is too large. The upload limit is {limit_mib:g} MiB."
        )

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path) as probe:
                image_format = probe.format
                source_mode = probe.mode
                probe.verify()

            with Image.open(path) as source:
                source = ImageOps.exif_transpose(source)
                source.load()
                width, height = source.size
                rgb_image = source.convert("RGB")
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        UnidentifiedImageError,
        OSError,
        ValueError,
    ) as exc:
        raise UploadValidationError(
            "The file is corrupt or cannot be decoded as a PNG or JPEG image."
        ) from exc

    if image_format != expected_format:
        raise UploadValidationError(
            "The file extension does not match its PNG or JPEG image format."
        )

    result_warnings = [
        CLINICAL_WARNING,
        "Model scores are not verified as calibrated probabilities.",
    ]
    if MODEL_MANIFEST.get("model_type") == "experimental_multiclass":
        result_warnings.append(
            "Experimental three-class model trained on a public dataset. "
            "Its image-level holdout is not patient-independent clinical "
            "validation; a lower score does not rule out disease."
        )

    if source_mode not in {"1", "L", "RGB", "RGBA"}:
        result_warnings.append(
            f"Image mode {source_mode!r} is outside the expected grayscale/RGB "
            "modes; it was converted to RGB. Review the image."
        )

    aspect_ratio = width / height
    if aspect_ratio > MAX_ASPECT_RATIO or aspect_ratio < MIN_ASPECT_RATIO:
        result_warnings.append(
            "The image has an extreme aspect ratio and may be outside the "
            "expected image profile. This heuristic cannot determine whether "
            "the image is a chest X-ray."
        )

    return rgb_image, result_warnings


def predict_uploaded_file(
    file_path: str | os.PathLike[str] | None,
) -> PredictionResult:
    image, result_warnings = validate_image_upload(file_path)
    predictions = model.predict(preprocess_xray(image), verbose=0)[0]

    if predictions.shape != (len(CLASSES),) or not np.isfinite(predictions).all():
        raise RuntimeError("The model returned invalid scores.")

    scores_per_class = {
        class_name: float(predictions[index])
        for index, class_name in enumerate(CLASSES)
    }
    return {
        "label": CLASSES[int(np.argmax(predictions))],
        "scores_per_class": scores_per_class,
        "model_version": MODEL_VERSION,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "warnings": result_warnings,
    }
