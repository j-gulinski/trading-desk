"""Books over HTTP: the book a LIVE strategy trades in."""

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request

BOOKS_TIMEOUT_SECONDS = 5


class BooksUnavailable(Exception):
    pass


def fetch_book(base_url: str, book_id: str) -> dict | None:
    """The book, or None when Books does not know it."""
    url = f"{base_url}/books/{urllib.parse.quote(book_id, safe='')}"
    try:
        with urllib.request.urlopen(url, timeout=BOOKS_TIMEOUT_SECONDS) as response:
            book = json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise BooksUnavailable(f"Books returned HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError) as error:
        raise BooksUnavailable(f"Books unavailable: {error}") from None
    if not isinstance(book, dict) or not {"name", "is_active", "expected_asset_class"} <= book.keys():
        raise BooksUnavailable("unexpected book response")
    return book
