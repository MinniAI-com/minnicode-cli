"""The default compact point is 600,000 tokens of one request, lowered to fit the model's
window as before."""

from minni_code.core.config import Config
from minni_code.llm import limits


def test_the_default_compact_point_is_600k(tmp_path):
    assert Config(provider="nvidia", model=None, root=str(tmp_path)).compact_at_tokens == 600_000


def test_a_smaller_window_still_lowers_it():
    # A 256k window: 75% of it less the reply's room, never the full 600k.
    point = limits.compact_point(600_000, 256_000, 16_384)
    assert point == int(256_000 * limits.WINDOW_SHARE) - 16_384
