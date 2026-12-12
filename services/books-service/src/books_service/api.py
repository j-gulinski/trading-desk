import uuid

import bottle
from bottle import request

from books_service import repository
from desk_domain.instruments import INSTRUMENT_TYPES
from desk_runtime.http import json_error, json_response

app = bottle.Bottle()

NAME_MAX_LENGTH = 60
DESCRIPTION_MAX_LENGTH = 200


def _book_id(value):
    try:
        return str(uuid.UUID(value))
    except (AttributeError, TypeError, ValueError):
        return None


def _text(body, field, max_length=None):
    if field not in body:
        raise ValueError(f"{field} is required")
    value = body[field]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    value = value.strip()
    if max_length is not None and len(value) > max_length:
        raise ValueError(f"{field} must be at most {max_length} characters")
    return value


def _book_fields(*, creating):
    body = request.json
    if body is None:
        body = {}
    if not isinstance(body, dict):
        raise ValueError("request body must be an object")
    fields = {}
    if creating or "name" in body:
        fields["name"] = _text(body, "name", NAME_MAX_LENGTH)
    if creating or "expected_asset_class" in body:
        asset_class = _text(body, "expected_asset_class").upper()
        if asset_class not in INSTRUMENT_TYPES:
            raise ValueError(
                f"expected_asset_class must be one of {', '.join(sorted(INSTRUMENT_TYPES))}"
            )
        fields["expected_asset_class"] = asset_class
    if body.get("description") not in (None, ""):
        fields["description"] = _text(body, "description", DESCRIPTION_MAX_LENGTH)
    elif "description" in body:
        fields["description"] = None
    return fields


def _not_found(book_id):
    return json_error("book not found", 404, book_id=book_id)


def _conflict(conflict):
    return json_error(str(conflict), 409, **conflict.fields)


@app.route("/books", method="GET")
def list_books():
    return json_response(repository.list_books())


@app.route("/books/<book_id>", method="GET")
def get_book(book_id):
    normalized = _book_id(book_id)
    book = repository.get_book(normalized) if normalized else None
    if book is None:
        return _not_found(book_id)
    return json_response(book)


@app.route("/books", method="POST")
def create_book():
    try:
        fields = _book_fields(creating=True)
    except ValueError as error:
        return json_error(str(error), 400)
    try:
        return json_response(repository.create_book(fields), 201)
    except repository.BookConflict as conflict:
        return _conflict(conflict)


@app.route("/books/<book_id>", method="PUT")
def update_book(book_id):
    normalized = _book_id(book_id)
    if normalized is None:
        return _not_found(book_id)
    try:
        fields = _book_fields(creating=False)
    except ValueError as error:
        return json_error(str(error), 400)
    try:
        updated = repository.update_book(normalized, fields)
    except repository.BookConflict as conflict:
        return _conflict(conflict)
    if updated is None:
        return _not_found(book_id)
    return json_response(updated)


@app.route("/books/<book_id>", method="DELETE")
def delete_book(book_id):
    normalized = _book_id(book_id)
    try:
        deactivated = repository.deactivate_book(normalized) if normalized else None
    except repository.BookConflict as conflict:
        return _conflict(conflict)
    if deactivated is None:
        return _not_found(book_id)
    return json_response(deactivated)
