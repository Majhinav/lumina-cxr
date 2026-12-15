from __future__ import annotations

import argparse
import hashlib
import json
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import tensorflow as tf
from PIL import Image, UnidentifiedImageError


ROOT = Path(__file__).resolve().parent
DEFAULT_DATASET_DIR = ROOT / "data" / "training" / "lung-disease"
LEGACY_MODEL_PATH = ROOT / "lumina_cxr_precision.h5"
DEFAULT_OUTPUT_PATH = ROOT / "lumina_cxr_multiclass.keras"
DATASET_URL = "https://www.kaggle.com/datasets/fatemehmehrparvar/lung-disease"
DATASET_LICENSE = "CC BY 4.0"
CLASS_DIRECTORIES = {
    "Lung_Opacity": "Lung Opacity",
    "Normal": "Normal",
    "Viral Pneumonia": "Viral Pneumonia",
}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}
IMAGE_SIZE = (224, 224)
AUTOTUNE = tf.data.AUTOTUNE


def collect_dataset(dataset_dir: Path) -> tuple[dict[str, list[Path]], int]:
    if not dataset_dir.is_dir():
        raise FileNotFoundError(f"Dataset directory does not exist: {dataset_dir}")

    actual_directories = {
        path.name for path in dataset_dir.iterdir() if path.is_dir()
    }
    expected_directories = set(CLASS_DIRECTORIES)
    if actual_directories != expected_directories:
        missing = sorted(expected_directories - actual_directories)
        unexpected = sorted(actual_directories - expected_directories)
        raise ValueError(
            "Dataset class folders do not match the supported Kaggle labels. "
            f"Missing: {missing or 'none'}; unexpected: {unexpected or 'none'}."
        )

    by_hash: dict[str, list[tuple[str, Path]]] = defaultdict(list)
    for folder_name, label in CLASS_DIRECTORIES.items():
        files = sorted(
            path
            for path in (dataset_dir / folder_name).iterdir()
            if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
        )
        if not files:
            raise ValueError(f"No supported images found in {folder_name!r}.")

        for path in files:
            try:
                with Image.open(path) as image:
                    image.verify()
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
            except (OSError, UnidentifiedImageError, ValueError) as exc:
                raise ValueError(f"Could not read dataset image {path}.") from exc
            by_hash[digest].append((label, path))

    records: dict[str, list[Path]] = {
        label: [] for label in CLASS_DIRECTORIES.values()
    }
    duplicates_removed = 0
    for copies in by_hash.values():
        labels = {label for label, _ in copies}
        if len(labels) != 1:
            filenames = [str(path.relative_to(dataset_dir)) for _, path in copies]
            raise ValueError(
                "Identical image content has conflicting class labels; "
                f"resolve these duplicates before training: {filenames}"
            )
        label = copies[0][0]
        records[label].append(copies[0][1])
        duplicates_removed += len(copies) - 1

    for paths in records.values():
        paths.sort()
    return records, duplicates_removed


def split_dataset(
    records: dict[str, list[Path]], seed: int
) -> tuple[dict[str, list[tuple[Path, int]]], list[str]]:
    class_names = sorted(records)
    splits: dict[str, list[tuple[Path, int]]] = {
        "train": [],
        "validation": [],
        "test": [],
    }

    for class_index, class_name in enumerate(class_names):
        paths = list(records[class_name])
        random.Random(f"{seed}:{class_name}").shuffle(paths)
        test_count = max(1, round(len(paths) * 0.15))
        validation_count = max(1, round(len(paths) * 0.15))
        train_count = len(paths) - test_count - validation_count
        if train_count < 1:
            raise ValueError(f"Not enough images for class {class_name!r}.")

        splits["train"].extend(
            (path, class_index) for path in paths[:train_count]
        )
        splits["validation"].extend(
            (path, class_index)
            for path in paths[train_count : train_count + validation_count]
        )
        splits["test"].extend((path, class_index) for path in paths[-test_count:])

    for split in splits.values():
        random.Random(seed).shuffle(split)
    return splits, class_names


def make_dataset(
    records: list[tuple[Path, int]], batch_size: int
) -> tf.data.Dataset:
    paths = [str(path) for path, _ in records]
    labels = [label for _, label in records]
    dataset = tf.data.Dataset.from_tensor_slices((paths, labels))

    def load_image(path: tf.Tensor, label: tf.Tensor) -> tuple[tf.Tensor, tf.Tensor]:
        contents = tf.io.read_file(path)
        image = tf.io.decode_image(contents, channels=3, expand_animations=False)
        image.set_shape((None, None, 3))
        image = tf.image.resize(image, IMAGE_SIZE, antialias=True)
        image = tf.cast(image, tf.float32) / 255.0
        return image, label

    return (
        dataset.map(load_image, num_parallel_calls=AUTOTUNE)
        .batch(batch_size)
        .prefetch(AUTOTUNE)
    )


def extract_features(
    extractor: tf.keras.Model,
    records: list[tuple[Path, int]],
    batch_size: int,
) -> tuple[np.ndarray, np.ndarray]:
    images = make_dataset(records, batch_size).map(
        lambda image, _: image, num_parallel_calls=AUTOTUNE
    )
    features = extractor.predict(images, verbose=0)
    labels = np.asarray([label for _, label in records], dtype=np.int64)
    return features, labels


def classification_metrics(
    labels: np.ndarray, predictions: np.ndarray, class_names: list[str]
) -> dict[str, Any]:
    matrix = np.zeros((len(class_names), len(class_names)), dtype=np.int64)
    for actual, predicted in zip(labels, predictions, strict=True):
        matrix[int(actual), int(predicted)] += 1

    per_class: dict[str, dict[str, float | int]] = {}
    f1_values: list[float] = []
    for index, name in enumerate(class_names):
        true_positive = int(matrix[index, index])
        precision_denominator = int(matrix[:, index].sum())
        recall_denominator = int(matrix[index, :].sum())
        precision = (
            true_positive / precision_denominator if precision_denominator else 0.0
        )
        recall = true_positive / recall_denominator if recall_denominator else 0.0
        f1 = (
            2 * precision * recall / (precision + recall)
            if precision + recall
            else 0.0
        )
        f1_values.append(f1)
        per_class[name] = {
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "support": recall_denominator,
        }

    return {
        "accuracy": float(np.trace(matrix) / matrix.sum()),
        "macro_f1": float(np.mean(f1_values)),
        "confusion_matrix": matrix.tolist(),
        "per_class": per_class,
    }


def train(
    dataset_dir: Path,
    output_path: Path,
    epochs: int,
    batch_size: int,
    seed: int,
    overwrite: bool,
) -> dict[str, Any]:
    output_path = output_path.resolve()
    manifest_path = output_path.with_suffix(".json")
    if not overwrite and (output_path.exists() or manifest_path.exists()):
        raise FileExistsError(
            f"Model output already exists: {output_path}. Use --overwrite to replace it."
        )
    if not LEGACY_MODEL_PATH.is_file():
        raise FileNotFoundError(f"Starting model was not found: {LEGACY_MODEL_PATH}")

    random.seed(seed)
    np.random.seed(seed)
    tf.keras.utils.set_random_seed(seed)

    records_by_class, duplicates_removed = collect_dataset(dataset_dir)
    splits, class_names = split_dataset(records_by_class, seed)
    print(
        "Image-level split counts:",
        json.dumps(
            {
                split: {
                    class_name: sum(index == class_names.index(class_name) for _, index in items)
                    for class_name in class_names
                }
                for split, items in splits.items()
            },
            sort_keys=True,
        ),
    )
    print(f"Removed {duplicates_removed} exact duplicate image copies.")

    legacy_model = tf.keras.models.load_model(LEGACY_MODEL_PATH, compile=False)
    if legacy_model.output_shape[-1] != 2:
        raise ValueError("The starting model must be the existing two-class model.")
    model_input = tf.keras.Input(shape=(*IMAGE_SIZE, 3), name="xray_image")
    backbone = legacy_model.layers[0]
    backbone.trainable = False
    pooled_features = legacy_model.layers[1](backbone(model_input, training=False))
    feature_extractor = tf.keras.Model(
        inputs=model_input,
        outputs=pooled_features,
        name="frozen_xray_features",
    )
    features = {
        split_name: extract_features(feature_extractor, records, batch_size)
        for split_name, records in splits.items()
    }

    head_input = tf.keras.Input(shape=(1280,), name="features")
    hidden = tf.keras.layers.Dense(64, activation="relu", name="multiclass_hidden")
    hidden_features = hidden(head_input)
    dropout = tf.keras.layers.Dropout(0.3, name="multiclass_dropout")
    logits = tf.keras.layers.Dense(
        len(class_names), activation="softmax", name="class_scores"
    )(dropout(hidden_features))
    head = tf.keras.Model(head_input, logits, name="multiclass_head")
    hidden.set_weights(legacy_model.get_layer("dense").get_weights())
    head.compile(
        optimizer=tf.keras.optimizers.Adam(learning_rate=1e-3),
        loss="sparse_categorical_crossentropy",
        metrics=["accuracy"],
    )
    history = head.fit(
        features["train"][0],
        features["train"][1],
        validation_data=features["validation"],
        epochs=epochs,
        batch_size=batch_size,
        shuffle=True,
        callbacks=[
            tf.keras.callbacks.EarlyStopping(
                monitor="val_loss", patience=4, restore_best_weights=True
            )
        ],
        verbose=2,
    )

    test_probabilities = head.predict(features["test"][0], verbose=0)
    test_metrics = classification_metrics(
        features["test"][1],
        np.argmax(test_probabilities, axis=1),
        class_names,
    )
    final_model = tf.keras.Model(
        model_input,
        head(pooled_features),
        name="lumina_cxr_multiclass",
    )
    temporary_model_path = output_path.with_name(
        f"{output_path.stem}.tmp{output_path.suffix}"
    )
    temporary_manifest_path = manifest_path.with_name(
        f"{manifest_path.stem}.tmp{manifest_path.suffix}"
    )
    try:
        final_model.save(temporary_model_path)
        temporary_model_path.replace(output_path)
        manifest: dict[str, Any] = {
            "model_type": "experimental_multiclass",
            "classes": class_names,
            "input_size": list(IMAGE_SIZE),
            "dataset_url": DATASET_URL,
            "dataset_license": DATASET_LICENSE,
            "random_seed": seed,
            "exact_duplicate_copies_removed": duplicates_removed,
            "split_counts": {
                split_name: len(items) for split_name, items in splits.items()
            },
            "split_method": (
                "stratified image-level split; source dataset has no patient IDs, "
                "so patient-level separation cannot be verified"
            ),
            "validation": {
                "purpose": "internal dataset holdout only; not clinical validation",
                **test_metrics,
            },
            "best_validation_loss": float(min(history.history["val_loss"])),
            "epochs_run": len(history.history["loss"]),
            "model_sha256": hashlib.sha256(output_path.read_bytes()).hexdigest(),
        }
        temporary_manifest_path.write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )
        temporary_manifest_path.replace(manifest_path)
        metrics_path = dataset_dir / "training_metrics.json"
        metrics_path.write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )
    finally:
        temporary_model_path.unlink(missing_ok=True)
        temporary_manifest_path.unlink(missing_ok=True)

    print(json.dumps(manifest, indent=2))
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Train an experimental three-class model from the supplied "
            "Kaggle chest X-ray folders."
        )
    )
    parser.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET_DIR)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument("--epochs", type=int, default=25)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    if args.epochs < 1 or args.batch_size < 1:
        parser.error("--epochs and --batch-size must be positive integers.")
    train(
        args.dataset_dir,
        args.output,
        args.epochs,
        args.batch_size,
        args.seed,
        args.overwrite,
    )


if __name__ == "__main__":
    main()
