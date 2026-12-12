import uuid

from sqlalchemy.exc import IntegrityError

from desk_runtime.db import session_scope
from desk_domain.models import Book, Trade
from desk_runtime.functions import utcnow
from desk_domain.audit import write_audit
from desk_domain.instruments import type_view_for
from desk_runtime.event_log import append_event
from desk_runtime.logging_config import get_logger
from books_service.config import settings

log = get_logger(settings.runtime.service_name)


class BookConflict(Exception):
    def __init__(self, message, **fields):
        super().__init__(message)
        self.fields = fields


def book_to_dict(book) -> dict:
    return {
        "book_id": book.book_id,
        "name": book.name,
        "description": book.description,
        "expected_asset_class": book.expected_asset_class,
        **type_view_for(book.expected_asset_class),
        "is_active": book.is_active,
        "created_at": book.created_at,
        "updated_at": book.updated_at,
    }


def _audit(session, event_type, book, message):
    write_audit(settings.runtime.service_name, event_type, message,
                entity_type="BOOK", entity_id=book.book_id, session=session)


def _name_taken(fields):
    return BookConflict("a book with this name already exists", name=fields.get("name"))


def _locked_book(session, book_id):
    return (
        session.query(Book).filter(Book.book_id == uuid.UUID(book_id))
        .with_for_update().one_or_none()
    )


def _require_no_open_trades(session, book):
    open_trades = (
        session.query(Trade)
        .filter(Trade.book_id == book.book_id, Trade.status == "ACTIVE")
        .count()
    )
    if open_trades:
        raise BookConflict("book has open trades", book_id=str(book.book_id),
                           active_trades=open_trades)


def list_books():
    with session_scope() as session:
        return [book_to_dict(b) for b in session.query(Book).order_by(Book.created_at).all()]


def get_book(book_id):
    with session_scope() as session:
        book = session.get(Book, uuid.UUID(book_id))
        return book_to_dict(book) if book else None


def create_book(fields):
    now = utcnow()
    try:
        with session_scope() as session:
            book = Book(book_id=uuid.uuid4(), is_active=True, created_at=now, updated_at=now,
                        **fields)
            session.add(book)
            _audit(session, "BOOK_CREATED", book, f"Book {book.name} created")
            created = book_to_dict(book)
    except IntegrityError as exc:
        raise _name_taken(fields) from exc
    log.info("book_created", book_id=str(created["book_id"]), name=created["name"],
             asset_class=created["expected_asset_class"])
    return created


def update_book(book_id, fields):
    try:
        with session_scope() as session:
            book = _locked_book(session, book_id)
            if book is None:
                return None
            changes_class = fields.get("expected_asset_class", book.expected_asset_class) \
                != book.expected_asset_class
            if changes_class:
                _require_no_open_trades(session, book)
            renamed = fields.get("name", book.name) != book.name
            for field, value in fields.items():
                setattr(book, field, value)
            book.updated_at = utcnow()
            _audit(session, "BOOK_UPDATED", book, f"Book {book.name} updated")
            updated = book_to_dict(book)
            if renamed:
                # Trade records and valuations carry the book name, so a rename is a trade event.
                append_event(session, "book_updated", {"book_id": book_id, "name": book.name})
    except IntegrityError as exc:
        raise _name_taken(fields) from exc
    log.info("book_updated", book_id=book_id, name=updated["name"])
    return updated


def deactivate_book(book_id):
    with session_scope() as session:
        book = _locked_book(session, book_id)
        if book is None:
            return None
        _require_no_open_trades(session, book)
        book.is_active = False
        book.updated_at = utcnow()
        _audit(session, "BOOK_DELETED", book, f"Book {book.name} deactivated")
        deactivated = book_to_dict(book)
    log.info("book_deactivated", book_id=book_id, name=deactivated["name"])
    return deactivated
