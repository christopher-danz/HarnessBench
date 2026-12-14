"""Small text statistics helpers."""
import re

_WORD = re.compile(r"[A-Za-z0-9']+")


def word_frequencies(text):
    """Return a dict word -> count.

    Words are maximal runs of letters, digits or apostrophes, compared case-insensitively
    (the keys are lower case). Everything else separates words.
    """
    counts = {}
    for word in _WORD.findall(text):
        w = word.lower()
        counts[w] = counts.get(w, 0) + 1
    return counts


def top_words(text, n):
    """Return the n most frequent words as a list of (word, count) tuples.

    Higher counts first; ties are broken alphabetically. If there are fewer than n
    distinct words, return all of them.
    """
    freq = word_frequencies(text)
    return sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))[:n]
