"""The fused ranking on hand-built rankings. Every order is worked out by hand."""

from datapipeline.search.ranking import fuse


def test_an_entry_in_both_rankings_beats_one_at_the_top_of_one():
    # 7 gets 1/61 + 1/62. 5 gets 1/61 and 9 gets 1/62.
    assert fuse([[5, 7], [7, 9]]) == [7, 5, 9]


def test_equal_points_go_to_the_lower_number():
    assert fuse([[8, 3], [3, 8]]) == [3, 8]
    assert fuse([[8], [3]]) == [3, 8]


def test_k_decides_how_much_the_top_counts():
    # With k at 0 entry 1 gets 1 and entry 2 gets 1/3 + 1/3. With k at 60 entry 2 wins.
    first, second = [1, 5, 2], [6, 7, 2]
    assert fuse([first, second], k=0)[:2] == [1, 6]
    assert fuse([first, second], k=60)[0] == 2


def test_only_the_first_entries_of_a_ranking_count():
    assert fuse([[1, 2, 3], [3]], depth=2) == [1, 3, 2]


def test_one_empty_ranking_leaves_the_other_as_it_is():
    assert fuse([[4, 2, 9], []]) == [4, 2, 9]
    assert fuse([[], []]) == []
