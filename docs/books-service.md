# Books Service

A book groups trades of one asset class. Books owns the name, description, expected
asset class and active status. [Trade Action](trade-action-service.md) owns the trades.

## Creating a book

1. Choose a unique name and an asset class, for example `Equity USD` and `EQUITY`.
2. Books validates the fields and saves the active book and audit record together.
3. A ticket or `LIVE` strategy can select the book for a matching instrument.
   Trade Action checks eligibility again when it processes the order.

## What can change?

| Operation | Rule |
| --- | --- |
| Rename | Keep the book ID. Publish `book_updated` so Pricing can refresh names on live positions. |
| Edit description | Update the metadata without moving trades. |
| Change asset class | The book must have no active trades. |
| Deactivate | The book must have no active trades. Keep its history. |
| Move positions | Submit a reassignment to Trade Action with a compatible destination book. |

## Why the book row is locked

An order and a deactivation can arrive together. Both paths lock the book before
making their decision. If the trade opens first, deactivation sees the active trade.
If deactivation wins, the order finds an inactive book.

[Books API](api.md#books) · [Book totals](blotter-service.md#book-and-portfolio-totals)
