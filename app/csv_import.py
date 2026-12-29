import csv
import io
import json
import sqlite3
from dataclasses import dataclass, field

from fastapi import HTTPException

from app import repository
from app.util import is_valid_slug

MAX_CSV_BYTES = 2 * 1024 * 1024
MAX_CSV_ROWS = 5_000

CSV_COLUMNS = (
    "slug",
    "destination",
    "fallback_url",
    "title",
    "page",
    "campaign",
    "notes",
    "active",
    "valid_from",
    "valid_until",
    "scan_cap",
    "one_time",
)

VALID_DUPLICATE_MODES = ("error", "skip", "update")

_TRUE_VALUES = {"1", "true", "yes", "y", "on"}
_FALSE_VALUES = {"0", "false", "no", "n", "off"}


@dataclass
class ImportResult:
    dry_run: bool
    on_duplicate: str
    created: int = 0
    updated: int = 0
    skipped: int = 0
    slugs: list[str] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "dry_run": self.dry_run,
            "on_duplicate": self.on_duplicate,
            "created": self.created,
            "updated": self.updated,
            "skipped": self.skipped,
            "slugs": self.slugs,
            "errors": self.errors,
        }


def sample_csv() -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(CSV_COLUMNS)
    writer.writerow(
        [
            "ch1-quiz",
            "https://example.com/ch1/quiz",
            "https://example.com/expired",
            "Chapter 1 – Quiz",
            "p. 12",
            "edition-1",
            "Printed at bottom of page 12",
            "true",
            "",
            "",
            "",
            "false",
        ]
    )
    return buf.getvalue()


def _parse_bool(raw: str | None, *, default: int, field_name: str) -> int:
    val = (raw or "").strip().lower()
    if not val:
        return default
    if val in _TRUE_VALUES:
        return 1
    if val in _FALSE_VALUES:
        return 0
    raise ValueError(f"{field_name} must be true/false or 1/0")


def _opt_str(raw: str | None) -> str | None:
    val = (raw or "").strip()
    return val or None


def import_codes_csv(
    conn: sqlite3.Connection,
    raw_bytes: bytes,
    *,
    admin_user: str,
    on_duplicate: str = "error",
    dry_run: bool = False,
) -> ImportResult:
    from app import admin

    if on_duplicate not in VALID_DUPLICATE_MODES:
        raise HTTPException(
            status_code=422,
            detail=f"on_duplicate must be one of: {', '.join(VALID_DUPLICATE_MODES)}",
        )

    if len(raw_bytes) > MAX_CSV_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"CSV payload exceeds {MAX_CSV_BYTES} byte limit",
        )

    result = ImportResult(dry_run=dry_run, on_duplicate=on_duplicate)

    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        result.errors.append({"row": 1, "field": "file", "message": "file must be UTF-8 encoded"})
        return result

    if not text.strip():
        result.errors.append({"row": 1, "field": "file", "message": "CSV file is empty"})
        return result

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        result.errors.append({"row": 1, "field": "header", "message": "CSV header row is missing"})
        return result

    raw_headers = reader.fieldnames
    normalized_headers = [(h or "").strip().lower() for h in raw_headers]
    if any(not h for h in normalized_headers):
        result.errors.append({"row": 1, "field": "header", "message": "empty column name in header"})
        return result
    if len(set(normalized_headers)) != len(normalized_headers):
        result.errors.append({"row": 1, "field": "header", "message": "duplicate columns in header"})
        return result

    unknown_headers = [h for h in normalized_headers if h not in CSV_COLUMNS]
    if unknown_headers:
        result.errors.append(
            {
                "row": 1,
                "field": "header",
                "message": f"unknown columns: {', '.join(unknown_headers)}",
            }
        )
        return result

    if "destination" not in normalized_headers:
        result.errors.append(
            {"row": 1, "field": "destination", "message": "missing required 'destination' column"}
        )
        return result

    reader.fieldnames = normalized_headers
    parsed_rows: list[tuple[int, str | None, dict]] = []
    seen_slugs: dict[str, int] = {}

    row_num = 1
    try:
        for row_num, raw_row in enumerate(reader, start=2):
            # Extra trailing columns beyond header count
            if None in raw_row:
                result.errors.append(
                    {"row": row_num, "field": "row", "message": "too many columns in row"}
                )
                continue

            # Ignore completely blank lines
            if all(not (v or "").strip() for v in raw_row.values()):
                continue

            if len(parsed_rows) >= MAX_CSV_ROWS:
                result.errors.append(
                    {
                        "row": row_num,
                        "field": "file",
                        "message": f"CSV exceeds maximum of {MAX_CSV_ROWS} rows",
                    }
                )
                return result

            row_errors_before = len(result.errors)

            destination = _opt_str(raw_row.get("destination"))
            if not destination:
                result.errors.append(
                    {"row": row_num, "field": "destination", "message": "destination is required"}
                )
            else:
                try:
                    admin.validate_url(destination, "destination")
                except HTTPException as exc:
                    result.errors.append(
                        {"row": row_num, "field": "destination", "message": str(exc.detail)}
                    )

            fallback_url = _opt_str(raw_row.get("fallback_url"))
            if fallback_url is not None:
                try:
                    admin.validate_url(fallback_url, "fallback_url")
                except HTTPException as exc:
                    result.errors.append(
                        {"row": row_num, "field": "fallback_url", "message": str(exc.detail)}
                    )

            slug = _opt_str(raw_row.get("slug"))
            if slug is not None:
                if not is_valid_slug(slug):
                    result.errors.append(
                        {
                            "row": row_num,
                            "field": "slug",
                            "message": "slug must be 3-64 lowercase alphanumeric characters or hyphens",
                        }
                    )
                elif slug in seen_slugs:
                    result.errors.append(
                        {
                            "row": row_num,
                            "field": "slug",
                            "message": f"duplicate slug '{slug}' (first seen on row {seen_slugs[slug]})",
                        }
                    )
                else:
                    seen_slugs[slug] = row_num

            valid_from = _opt_str(raw_row.get("valid_from"))
            valid_until = _opt_str(raw_row.get("valid_until"))
            try:
                admin.validate_time_window(valid_from, valid_until)
            except HTTPException as exc:
                result.errors.append(
                    {"row": row_num, "field": "valid_from", "message": str(exc.detail)}
                )

            scan_cap_raw = _opt_str(raw_row.get("scan_cap"))
            scan_cap: int | None = None
            if scan_cap_raw is not None:
                try:
                    scan_cap = int(scan_cap_raw)
                    if scan_cap < 1:
                        raise ValueError
                except ValueError:
                    result.errors.append(
                        {
                            "row": row_num,
                            "field": "scan_cap",
                            "message": "scan_cap must be integer >= 1",
                        }
                    )

            try:
                active = _parse_bool(raw_row.get("active"), default=1, field_name="active")
            except ValueError as exc:
                result.errors.append({"row": row_num, "field": "active", "message": str(exc)})
                active = 1

            try:
                one_time = _parse_bool(raw_row.get("one_time"), default=0, field_name="one_time")
            except ValueError as exc:
                result.errors.append({"row": row_num, "field": "one_time", "message": str(exc)})
                one_time = 0

            meta_fields = {
                "title": _opt_str(raw_row.get("title")),
                "page": _opt_str(raw_row.get("page")),
                "campaign": _opt_str(raw_row.get("campaign")),
                "notes": _opt_str(raw_row.get("notes")),
            }
            for col_name, col_limit in (
                ("title", admin.MAX_SHORT_TEXT),
                ("page", admin.MAX_SHORT_TEXT),
                ("campaign", admin.MAX_SHORT_TEXT),
                ("notes", admin.MAX_NOTES_TEXT),
            ):
                val = meta_fields[col_name]
                if val is not None and len(val) > col_limit:
                    result.errors.append(
                        {
                            "row": row_num,
                            "field": col_name,
                            "message": f"{col_name} exceeds {col_limit} character limit",
                        }
                    )

            if len(result.errors) == row_errors_before:
                fields: dict = {"destination": destination}
                # Preserve explicit columns present in the CSV so "update" only overwrites provided fields
                present = set(normalized_headers)
                optional_map = {
                    "fallback_url": fallback_url,
                    **meta_fields,
                    "valid_from": valid_from,
                    "valid_until": valid_until,
                    "scan_cap": scan_cap,
                    "active": active,
                    "one_time": one_time,
                }
                for col, val in optional_map.items():
                    if col in present:
                        fields[col] = val
                parsed_rows.append((row_num, slug, fields))
    except csv.Error as exc:
        result.errors.append({"row": row_num, "field": "file", "message": f"malformed CSV: {exc}"})
        return result

    if not parsed_rows and not result.errors:
        result.errors.append({"row": 1, "field": "file", "message": "CSV contains no data rows"})
        return result

    # Check existing slugs in DB before mutating
    existing_slugs: set[str] = set()
    explicit_slugs = [slug for _, slug, _ in parsed_rows if slug is not None]
    for slug in explicit_slugs:
        if repository.get_code_by_slug(conn, slug) is not None:
            existing_slugs.add(slug)

    if on_duplicate == "error":
        for row_num, slug, _ in parsed_rows:
            if slug is not None and slug in existing_slugs:
                result.errors.append(
                    {
                        "row": row_num,
                        "field": "slug",
                        "message": f"slug '{slug}' already exists",
                    }
                )

    if result.errors:
        return result

    if dry_run:
        for _, slug, _ in parsed_rows:
            if slug is not None and slug in existing_slugs:
                if on_duplicate == "skip":
                    result.skipped += 1
                elif on_duplicate == "update":
                    result.updated += 1
                    result.slugs.append(slug)
            else:
                result.created += 1
                if slug is not None:
                    result.slugs.append(slug)
        return result

    # Apply all rows atomically inside a single transaction
    conn.execute("BEGIN IMMEDIATE")
    try:
        for _, slug, fields in parsed_rows:
            if slug is not None and repository.get_code_by_slug(conn, slug) is not None:
                if on_duplicate == "skip":
                    result.skipped += 1
                    continue
                if on_duplicate == "update":
                    repository.update_code(conn, slug, commit=False, **fields)
                    result.updated += 1
                    result.slugs.append(slug)
                    continue
                # Race condition in error mode
                raise sqlite3.IntegrityError(f"slug '{slug}' already exists")

            if slug is not None:
                new_slug = repository.create_code(conn, commit=False, slug=slug, **fields)
            else:
                new_slug = None
                for _ in range(5):
                    try:
                        new_slug = repository.create_code(conn, commit=False, **fields)
                        break
                    except sqlite3.IntegrityError:
                        continue
                if new_slug is None:
                    raise sqlite3.IntegrityError("failed to allocate unique slug")
            result.created += 1
            result.slugs.append(new_slug)

        audit_detail: dict = {
            "created": result.created,
            "updated": result.updated,
            "skipped": result.skipped,
            "on_duplicate": on_duplicate,
            "slugs": result.slugs[:100],
        }
        if len(result.slugs) > 100:
            audit_detail["slugs_truncated"] = True

        repository.log_audit(
            conn,
            admin_user,
            "bulk_import",
            None,
            json.dumps(audit_detail),
            commit=False,
        )
        conn.commit()
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise

    return result
