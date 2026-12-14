from textstats import top_words, word_frequencies


def test_basic_counts():
    assert word_frequencies("a b a") == {"a": 2, "b": 1}


def test_case_and_punctuation():
    assert word_frequencies("Hello, hello! HELLO? world.") == {"hello": 3, "world": 1}


def test_apostrophes_and_digits():
    assert word_frequencies("don't stop 2 don't") == {"don't": 2, "stop": 1, "2": 1}


def test_whitespace_variants():
    assert word_frequencies("a\tb\n a  b") == {"a": 2, "b": 2}


def test_top_words_order_and_ties():
    assert top_words("b a c b a d", 3) == [("a", 2), ("b", 2), ("c", 1)]


def test_top_words_fewer_than_n():
    assert top_words("x y", 5) == [("x", 1), ("y", 1)]


def test_empty():
    assert top_words("", 3) == []
