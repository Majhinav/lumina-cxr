import tempfile
import unittest
from pathlib import Path

from PIL import Image

from train_multiclass import collect_dataset, split_dataset


CLASS_FOLDERS = ("Lung_Opacity", "Normal", "Viral Pneumonia")


class MulticlassTrainingTests(unittest.TestCase):
    def test_reads_space_in_class_folder_and_removes_exact_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            for index, folder in enumerate(CLASS_FOLDERS):
                class_dir = root / folder
                class_dir.mkdir()
                Image.new("RGB", (16, 16), (20 + index, 40, 60)).save(
                    class_dir / "first.png"
                )
            duplicate = root / "Viral Pneumonia" / "duplicate.png"
            (root / "Viral Pneumonia" / "first.png").replace(duplicate)
            Image.new("RGB", (16, 16), (22, 40, 60)).save(
                root / "Viral Pneumonia" / "first.png"
            )

            records, duplicates_removed = collect_dataset(root)

        self.assertEqual(
            list(records),
            ["Lung Opacity", "Normal", "Viral Pneumonia"],
        )
        self.assertEqual(duplicates_removed, 1)
        self.assertEqual(len(records["Viral Pneumonia"]), 1)

    def test_stratified_split_keeps_each_class_in_every_partition(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            records = {}
            for class_name in CLASS_FOLDERS:
                class_dir = Path(temp_dir) / class_name
                class_dir.mkdir()
                records[class_name.replace("_", " ")] = [
                    class_dir / f"{index}.jpg" for index in range(20)
                ]

            splits, class_names = split_dataset(records, seed=17)

        self.assertEqual(class_names, ["Lung Opacity", "Normal", "Viral Pneumonia"])
        self.assertEqual(
            {name: len(split) for name, split in splits.items()},
            {"train": 14 * 3, "validation": 3 * 3, "test": 3 * 3},
        )
        for split in splits.values():
            self.assertEqual(
                {class_index for _, class_index in split},
                set(range(len(class_names))),
            )


if __name__ == "__main__":
    unittest.main()
