import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image

import inference


def original_preprocess(image: Image.Image) -> np.ndarray:
    """Snapshot of the original app preprocessing for the parity test."""
    img_array = np.array(image)
    if len(img_array.shape) == 2:
        img_array = cv2.cvtColor(img_array, cv2.COLOR_GRAY2RGB)
    elif len(img_array.shape) == 4:
        img_array = cv2.cvtColor(img_array, cv2.COLOR_RGBA2RGB)
    resized_img = cv2.resize(img_array, (224, 224))
    normalized_img = resized_img.astype("float32") / 255.0
    return np.expand_dims(normalized_img, axis=0)


class InferenceTests(unittest.TestCase):
    def test_pneumonia_routing_uses_active_model_label(self) -> None:
        self.assertEqual(
            inference.pneumonia_routing_score({"Pneumonia": 0.6}), 0.6
        )
        self.assertEqual(
            inference.pneumonia_routing_score({"Viral Pneumonia": 0.7}), 0.7
        )
        self.assertEqual(
            inference.pneumonia_routing_score({"Lung Opacity": 0.9}), 0.9
        )
        self.assertEqual(
            inference.pneumonia_routing_score(
                {"Viral Pneumonia": 0.55, "Lung Opacity": 0.6}
            ),
            0.6,
        )
        with self.assertRaisesRegex(RuntimeError, "does not have a pneumonia class"):
            inference.pneumonia_routing_score({"Normal": 1.0})

    def test_rejects_non_image_and_corrupt_uploads(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "not-an-image.png"
            path.write_bytes(b"not an image")
            with self.assertRaisesRegex(
                inference.UploadValidationError, "corrupt or cannot be decoded"
            ):
                inference.validate_image_upload(path)

            dicom_path = Path(temp_dir) / "scan.dcm"
            dicom_path.write_bytes(b"not decoded as DICOM")
            with self.assertRaisesRegex(
                inference.UploadValidationError, "Only PNG and JPEG"
            ):
                inference.validate_image_upload(dicom_path)

    def test_rejects_uploads_over_configured_limit(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "small.png"
            Image.new("RGB", (4, 4)).save(path)
            with patch.object(inference, "MAX_UPLOAD_BYTES", 1):
                with self.assertRaisesRegex(
                    inference.UploadValidationError, "upload limit"
                ):
                    inference.validate_image_upload(path)

    def test_rejects_mismatched_extension_and_image_format(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "image.jpg"
            Image.new("RGB", (4, 4)).save(path, format="PNG")
            with self.assertRaisesRegex(
                inference.UploadValidationError, "extension does not match"
            ):
                inference.validate_image_upload(path)

    def test_warns_about_extreme_aspect_ratio(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "wide.png"
            Image.new("L", (1000, 100)).save(path)
            _, result_warnings = inference.validate_image_upload(path)

        self.assertTrue(any("extreme aspect ratio" in item for item in result_warnings))

    def test_service_scores_match_original_pipeline_on_synthetic_fixture(self) -> None:
        # This generated image checks implementation parity only; it is not an X-ray.
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "synthetic.png"
            Image.new("RGBA", (256, 256), (96, 96, 96, 255)).save(path)
            actual = inference.predict_uploaded_file(path)

            with Image.open(path) as opened:
                original_input = opened.convert("RGB")
            original_scores = inference.model.predict(
                original_preprocess(original_input), verbose=0
            )[0]

        self.assertEqual(
            actual["label"], inference.CLASSES[int(np.argmax(original_scores))]
        )
        np.testing.assert_allclose(
            list(actual["scores_per_class"].values()), original_scores
        )
        self.assertEqual(
            set(actual),
            {"label", "scores_per_class", "model_version", "timestamp", "warnings"},
        )
        self.assertTrue(actual["warnings"])


if __name__ == "__main__":
    unittest.main()
