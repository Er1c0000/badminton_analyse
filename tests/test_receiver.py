"""远端球员起跳时，接球位置的回溯检查。"""
from unittest import TestCase, main
from unittest.mock import patch

import numpy as np

from badminton_review.receiver import FarJumpPositions


class FarJumpPositionTests(TestCase):
    def setUp(self):
        # 球场坐标换算到原片像素，方便构造脚点和人框一起上移的样本。
        self.homography = np.array([[20, 0, 100], [0, -15, 500], [0, 0, 1]])
        self.incumbent = np.array([1.3, 202, 223, 242, 360, 0.9, 222, 351])
        rows = [[t, 144, y - 125, 184, y + 5, 0.9, 164, y]
                for t, y in ((0.9, 310), (1.0, 310), (1.1, 294), (1.2, 278), (1.3, 268))]
        with patch('badminton_review.receiver._load_persons', side_effect=[np.array(rows + [self.incumbent.tolist()]), np.empty((0, 8))]):
            self.estimator = FarJumpPositions('test')

    def homography_at(self, _time):
        return self.homography

    def test_uses_same_players_recent_ground_position(self):
        use_jump, position = self.estimator.resolve({'xy': [164, 149]}, self.incumbent, self.homography_at, 0.9)
        self.assertTrue(use_jump)
        np.testing.assert_allclose(position, [3.2, 190 / 15])

    def test_missing_ground_point_stays_unknown(self):
        self.assertEqual(self.estimator.resolve({'xy': [164, 149]}, self.incumbent, self.homography_at, 1.05),
                         (True, None))

    def test_strong_incumbent_is_kept(self):
        self.assertEqual(self.estimator.resolve({'xy': [222, 245]}, self.incumbent, self.homography_at, 0.9),
                         (False, None))


if __name__ == '__main__':
    main()
