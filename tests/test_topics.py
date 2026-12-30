"""General research examples independent of the source platform."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from evidence import topics


class Topics(unittest.TestCase):
    def test_correction(self):
        self.assertIn("出处与勘误", topics("更正一下，这篇论文的作者另有说明"))

    def test_lecture(self):
        self.assertIn("观点与解释", topics("这段是对概念的定义"))

    def test_benchmark(self):
        tags = topics("测试的参数和版本一致吗？")
        self.assertIn("步骤与条件", tags)
        self.assertIn("评测与对比", tags)
