import unittest

from doctor_guidance import (
    PNEUMONIA_ROUTING_THRESHOLD,
    generate_pneumonia_guidance,
)


class DoctorGuidanceTests(unittest.TestCase):
    def test_score_below_threshold_does_not_show_directory_entries(self) -> None:
        guidance = generate_pneumonia_guidance(
            "Viral Pneumonia",
            {"Normal": 0.26, "Lung Opacity": 0.25, "Viral Pneumonia": 0.49},
        )

        self.assertFalse(guidance["alert"])
        self.assertFalse(guidance["urgent"])
        self.assertEqual(guidance["doctors"], [])
        self.assertIn("uncalibrated", guidance["message"])
        self.assertIn("Viral Pneumonia model class (49.0%", guidance["message"])
        self.assertIn("does not rule out disease", guidance["message"])

    def test_threshold_is_inclusive_and_directory_is_disclaimed(self) -> None:
        guidance = generate_pneumonia_guidance(
            "Viral Pneumonia",
            {
                "Normal": 1 - PNEUMONIA_ROUTING_THRESHOLD,
                "Viral Pneumonia": PNEUMONIA_ROUTING_THRESHOLD,
            },
        )

        self.assertTrue(guidance["alert"])
        self.assertFalse(guidance["urgent"])
        self.assertEqual(guidance["score_tier"], "Moderate")
        self.assertEqual(guidance["doctors"], [])
        self.assertIn("Viral Pneumonia screening indicator (50.0%", guidance["message"])
        self.assertIn("Clinical Verification Packet", guidance["message"])

    def test_high_lung_opacity_routes_and_uses_exact_class_and_score(self) -> None:
        guidance = generate_pneumonia_guidance(
            "Lung Opacity",
            {"Normal": 0.1, "Lung Opacity": 0.8, "Viral Pneumonia": 0.1},
        )

        self.assertTrue(guidance["alert"])
        self.assertTrue(guidance["urgent"])
        self.assertEqual(guidance["model_class"], "Lung Opacity")
        self.assertEqual(guidance["score_tier"], "High")
        self.assertEqual(len(guidance["doctors"]), 3)
        self.assertIn("Lung Opacity screening indicator (80.0%", guidance["message"])
        self.assertIn("within 24–48 hours", guidance["message"])
        self.assertIn("have not been independently verified", guidance["message"])
        self.assertIn("not a provider-specific booking link", guidance["message"])

    def test_high_viral_pneumonia_also_shows_specialist_directory(self) -> None:
        guidance = generate_pneumonia_guidance(
            "Viral Pneumonia",
            {"Normal": 0.1, "Lung Opacity": 0.1, "Viral Pneumonia": 0.8},
        )

        self.assertTrue(guidance["urgent"])
        self.assertEqual(guidance["model_class"], "Viral Pneumonia")
        self.assertEqual(len(guidance["doctors"]), 3)

    def test_routes_when_either_abnormal_class_meets_threshold(self) -> None:
        guidance = generate_pneumonia_guidance(
            "Lung Opacity",
            {"Normal": 0.2, "Lung Opacity": 0.51, "Viral Pneumonia": 0.55},
        )

        self.assertTrue(guidance["alert"])
        self.assertEqual(guidance["model_class"], "Viral Pneumonia")
        self.assertIn("Viral Pneumonia screening indicator (55.0%", guidance["message"])

    def test_normal_top_class_does_not_show_urgent_specialist_alert(self) -> None:
        guidance = generate_pneumonia_guidance(
            "Normal",
            {"Normal": 0.8, "Viral Pneumonia": 0.1, "Lung Opacity": 0.1},
        )

        self.assertFalse(guidance["alert"])
        self.assertFalse(guidance["urgent"])
        self.assertEqual(guidance["model_class"], "Normal")
        self.assertEqual(guidance["score_tier"], "High")
        self.assertIn("Normal model class (80.0%", guidance["message"])

    def test_unmatched_city_uses_a_city_search_not_fake_provider_data(self) -> None:
        guidance = generate_pneumonia_guidance(
            "Viral Pneumonia",
            {"Normal": 0.1, "Viral Pneumonia": 0.8, "Lung Opacity": 0.1},
            user_city="Example City",
        )

        self.assertTrue(guidance["alert"])
        self.assertEqual(guidance["doctors"], [])
        self.assertIn(
            "https://www.practo.com/example-city/pulmonologist",
            guidance["message"],
        )

    def test_city_is_escaped_in_guidance_markdown(self) -> None:
        guidance = generate_pneumonia_guidance(
            "Viral Pneumonia",
            {"Normal": 0.1, "Viral Pneumonia": 0.8, "Lung Opacity": 0.1},
            user_city="[bad](https://example.test)",
        )

        self.assertNotIn("[bad](https://example.test)", guidance["message"])

    def test_rejects_out_of_range_model_scores(self) -> None:
        with self.assertRaisesRegex(ValueError, "between 0 and 1"):
            generate_pneumonia_guidance(
                "Viral Pneumonia",
                {"Normal": 0, "Viral Pneumonia": 1.1},
            )


if __name__ == "__main__":
    unittest.main()
