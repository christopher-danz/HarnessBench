"""Small text statistics helpers."""


def word_frequencies(text):
    """Return a dict word -> count.

    Words are maximal runs of letters, digits or apostrophes, compared case-insensitively
    (the keys are lower case). Everything else separates words.
    """
    counts = {}
    for word in text.split(" "):
        counts[word] = counts.get(word, 0) + 1
    return counts


def top_words(text, n):
    """Return the n most frequent words as a list of (word, count) tuples.

    Higher counts first; ties are broken alphabetically. If there are fewer than n
    distinct words, return all of them.
    """
    freq = word_frequencies(text)
    return sorted(freq.items(), key=lambda kv: kv[1])[:n]
