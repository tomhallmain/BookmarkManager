import pytest

from bookmarks_manager.models.bookmark import Bookmark
from bookmarks_manager.utils.utils import (address_key, are_urls_similar, normalize_url,
                                           url_similarity)


def bm(url: str) -> Bookmark:
    return Bookmark(title=url, url=url)


@pytest.mark.parametrize("a, b", [
    ("https://www.example.com/", "http://example.com"),
    ("https://example.com/path/", "https://EXAMPLE.com/path"),
    ("https://example.com/path?q=1#top", "https://example.com/path"),
])
def test_normalize_url_ignores_scheme_www_case_query_and_trailing_slash(a, b):
    assert normalize_url(a) == normalize_url(b)


def test_normalize_url_keeps_path_differences():
    assert normalize_url("https://example.com/a") != normalize_url("https://example.com/b")


def test_similarity_exact_match_after_normalization():
    assert url_similarity(bm("https://www.example.com/"), bm("http://example.com")) == 1.0


def test_similarity_prefix_match():
    assert url_similarity(bm("https://example.com"), bm("https://example.com/page")) == 0.9


def test_similarity_unrelated_urls_stay_below_substring_tier():
    score = url_similarity(bm("https://example.com"), bm("https://python.org/docs"))
    assert 0.0 <= score <= 0.7


def test_are_urls_similar_uses_threshold():
    a, b = bm("https://example.com"), bm("https://example.com/page")
    assert are_urls_similar(a, b, threshold=0.9)
    assert not are_urls_similar(a, b, threshold=0.95)


def test_similarity_normalizes_plain_string_arguments():
    assert url_similarity("https://www.example.com/", "http://example.com") == 1.0


def test_similarity_is_the_same_for_strings_and_bookmarks():
    a, b = "https://www.example.com/docs/", "http://example.com/docs/intro"

    assert url_similarity(a, b) == url_similarity(bm(a), bm(b)) == url_similarity(a, bm(b))


def test_normalize_url_is_idempotent():
    once = normalize_url("https://www.Example.com/Path/?q=1")

    assert normalize_url(once) == once


@pytest.mark.parametrize("a, b, same", [
    ("https://www.example.com/", "http://EXAMPLE.com", True),
    ("https://example.com/a/", "https://example.com/a", True),
    ("https://example.com/watch?v=1", "https://example.com/watch?v=2", False),
    ("https://example.com/#a", "https://example.com/#b", False),
    ("https://example.com/Ab", "https://example.com/aB", False),
])
def test_address_key_tells_pages_apart(a, b, same):
    assert (address_key(a) == address_key(b)) is same


def test_address_key_accepts_an_invalid_address():
    assert address_key("http://[broken") == "http://[broken"
