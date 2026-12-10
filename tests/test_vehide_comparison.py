import unittest
from evaluation.vehide.compare import fresh_names


class FreshHoldoutTests(unittest.TestCase):
    def test_excludes_prior_and_train_duplicates_and_repeated_candidates(self):
        keys = {"old": (1, 9), "copy_old": (1, 9), "train_copy": (2, 9),
                "new": (3, 9), "new_copy": (3, 9), "other": (4, 9)}
        selected = fresh_names(keys, {"old"}, {(2, 9)}, 2)
        self.assertEqual({keys[n] for n in selected}, {(3, 9), (4, 9)})
        self.assertEqual(selected, fresh_names(dict(reversed(list(keys.items()))), {"old"}, {(2, 9)}, 2))
        with self.assertRaises(ValueError):
            fresh_names(keys, {"old"}, {(2, 9)}, 3)
