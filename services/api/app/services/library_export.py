"""Excel export of every connected account's indexed library.

Reads the same PostgreSQL index the app browses, so the workbook matches what
Cloudway shows after the last sync. Run from ``services/api``::

    .venv\\Scripts\\python.exe -m app.services.library_export [--output PATH]

or ``npm run library:export`` from the repository root. The workbook holds
account emails and file names, so it is written to the git-ignored ``exports``
folder by default.

Sheets:

* **Summary** - one row per account with its email, status and totals.
* **Hierarchy** - every account, then its folders and files as a tree. Rows are
  grouped with Excel's outline so each account or folder can be collapsed.
* **Files** - a flat, filterable table of every file.
"""

import argparse
import asyncio
import re
import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import REPOSITORY_ROOT
from app.models.cloud_account import CloudAccount
from app.models.file_index import File, Folder

MIB = 1024 * 1024
GIB = 1024 * MIB
# Excel supports at most seven levels of row grouping; deeper rows share level 7.
MAX_OUTLINE_LEVEL = 7
# A cell whose text starts with one of these can be read as a formula. Names
# come from cloud storage, so they are always written as plain text.
FORMULA_PREFIXES = ("=", "+", "-", "@")

HEADER_FONT = Font(bold=True, color="FFFFFF")
HEADER_FILL = PatternFill("solid", fgColor="1F2937")
ACCOUNT_FONT = Font(bold=True, color="1E3A8A")
ACCOUNT_FILL = PatternFill("solid", fgColor="DBEAFE")
FOLDER_FONT = Font(bold=True)
FOLDER_FILL = PatternFill("solid", fgColor="F3F4F6")
SIZE_FORMAT = "#,##0.0"
DATE_FORMAT = "yyyy-mm-dd hh:mm"


@dataclass(frozen=True)
class AccountRecord:
    id: uuid.UUID
    alias: str
    email: str
    status: str


@dataclass(frozen=True)
class FolderRecord:
    id: uuid.UUID
    account_id: uuid.UUID
    parent_id: uuid.UUID | None
    name: str
    path: str
    modified: datetime | None


@dataclass(frozen=True)
class FileRecord:
    id: uuid.UUID
    account_id: uuid.UUID
    folder_id: uuid.UUID | None
    name: str
    path: str
    size: int
    media_type: str | None
    extension: str | None
    modified: datetime | None


@dataclass
class HierarchyRow:
    level: int
    kind: str
    name: str
    account: AccountRecord
    path: str
    size: int = 0
    file_count: int = 0
    media_type: str | None = None
    extension: str | None = None
    modified: datetime | None = None


@dataclass
class ExportStats:
    accounts: int
    folders: int
    files: int
    rows: list[HierarchyRow] = field(default_factory=list)


def natural_key(text: str) -> list[int | str]:
    """Sorts ``MEGA Main (2)`` before ``MEGA Main (10)``, as a person would."""
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", text)]


@dataclass
class _AccountTree:
    """One account's index, arranged by parent for a depth-first walk."""

    account: AccountRecord
    folders: dict[uuid.UUID | None, list[FolderRecord]]
    files: dict[uuid.UUID | None, list[FileRecord]]
    rows: list[HierarchyRow]
    visited: set[uuid.UUID] = field(default_factory=set)

    def render(
        self, folders: Sequence[FolderRecord], files: Sequence[FileRecord], level: int
    ) -> tuple[int, int]:
        """Appends rows for these items and returns their total size and file count."""
        size = count = 0
        for folder in sorted(folders, key=lambda item: (natural_key(item.name), item.path)):
            if folder.id in self.visited:
                continue
            self.visited.add(folder.id)
            row = HierarchyRow(
                level, "Folder", folder.name, self.account, folder.path, modified=folder.modified
            )
            self.rows.append(row)
            row.size, row.file_count = self.render(
                self.folders[folder.id], self.files[folder.id], level + 1
            )
            size += row.size
            count += row.file_count
        for file in sorted(files, key=lambda item: (natural_key(item.name), item.path)):
            self.rows.append(
                HierarchyRow(
                    level,
                    "File",
                    file.name,
                    self.account,
                    file.path,
                    size=file.size,
                    file_count=1,
                    media_type=file.media_type,
                    extension=file.extension,
                    modified=file.modified,
                )
            )
            size += file.size
            count += 1
        return size, count


def build_hierarchy(
    accounts: Iterable[AccountRecord],
    folders: Iterable[FolderRecord],
    files: Iterable[FileRecord],
) -> list[HierarchyRow]:
    """Flattens each account's tree into rows in display order.

    Within a folder, subfolders come before files and both sort naturally. A
    folder or account row carries the total size and file count beneath it.
    Nothing is dropped: an item whose parent is missing from the index, such as
    a file left under a folder that was later removed, is shown at the top of
    its account instead.
    """
    folders_by_account: dict[uuid.UUID, list[FolderRecord]] = defaultdict(list)
    for folder in folders:
        folders_by_account[folder.account_id].append(folder)
    files_by_account: dict[uuid.UUID, list[FileRecord]] = defaultdict(list)
    for file in files:
        files_by_account[file.account_id].append(file)

    rows: list[HierarchyRow] = []
    for account in sorted(accounts, key=lambda item: (natural_key(item.alias), item.email)):
        account_folders = folders_by_account[account.id]
        known = {folder.id for folder in account_folders}
        child_folders: dict[uuid.UUID | None, list[FolderRecord]] = defaultdict(list)
        for folder in account_folders:
            parent = folder.parent_id if folder.parent_id in known else None
            child_folders[None if parent == folder.id else parent].append(folder)
        child_files: dict[uuid.UUID | None, list[FileRecord]] = defaultdict(list)
        for file in files_by_account[account.id]:
            child_files[file.folder_id if file.folder_id in known else None].append(file)

        tree = _AccountTree(account, child_folders, child_files, rows)
        account_row = HierarchyRow(0, "Account", account.alias, account, "/")
        rows.append(account_row)
        size, count = tree.render(child_folders[None], child_files[None], 1)
        # Only reachable if parent links form a loop that never reaches the
        # root; render those folders at the top so none of them go missing.
        stranded = [folder for folder in account_folders if folder.id not in tree.visited]
        extra_size, extra_count = tree.render(stranded, [], 1)
        account_row.size, account_row.file_count = size + extra_size, count + extra_count
    return rows


def excel_text(value: str | None) -> str:
    """Removes the control characters that make a workbook unreadable."""
    return str(ILLEGAL_CHARACTERS_RE.sub("", value or ""))


def excel_time(value: datetime | None) -> datetime | None:
    # Excel has no time zones; show the provider's time in local time.
    if value is None:
        return None
    return value.astimezone().replace(tzinfo=None) if value.tzinfo else value


def put(cell: Any, value: object) -> None:
    if isinstance(value, str):
        text = excel_text(value)
        cell.value = text
        if text.startswith(FORMULA_PREFIXES):
            cell.data_type = "s"
    else:
        cell.value = value


def write_header(sheet: Any, row: int, titles: Sequence[str]) -> None:
    for column, title in enumerate(titles, start=1):
        cell = sheet.cell(row=row, column=column)
        cell.value = title
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(vertical="center")


def fit_columns(sheet: Any, widths: dict[int, int], minimum: int = 8, maximum: int = 70) -> None:
    for column, width in widths.items():
        sheet.column_dimensions[get_column_letter(column)].width = max(
            minimum, min(maximum, width + 2)
        )


def measure(widths: dict[int, int], column: int, value: object, extra: int = 0) -> None:
    text = value.strftime("%Y-%m-%d %H:%M") if isinstance(value, datetime) else str(value or "")
    widths[column] = max(widths.get(column, 0), len(text) + extra)


def write_summary(
    sheet: Any,
    accounts: Sequence[AccountRecord],
    rows: Sequence[HierarchyRow],
    generated: datetime,
) -> None:
    per_account: dict[uuid.UUID, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for row in rows:
        stats = per_account[row.account.id]
        if row.kind == "Folder":
            stats["folders"] += 1
        elif row.kind == "File":
            stats["files"] += 1
            stats["size"] += row.size
            stats[row.media_type if row.media_type in {"video", "audio"} else "other"] += 1

    sheet["A1"] = "Cloudway library"
    sheet["A1"].font = Font(bold=True, size=14)
    total_folders = sum(stats["folders"] for stats in per_account.values())
    total_files = sum(stats["files"] for stats in per_account.values())
    sheet["A2"] = (
        f"Generated {generated:%Y-%m-%d %H:%M} · {len(accounts)} accounts · "
        f"{total_folders} folders · {total_files} files · from the index as of the last sync"
    )
    titles = [
        "Account",
        "Email",
        "Status",
        "Folders",
        "Files",
        "Videos",
        "Audio",
        "Other",
        "Size (GB)",
    ]
    write_header(sheet, 4, titles)
    widths: dict[int, int] = {index: len(title) for index, title in enumerate(titles, start=1)}
    ordered = sorted(accounts, key=lambda item: (natural_key(item.alias), item.email))
    totals: dict[str, int] = defaultdict(int)
    for offset, account in enumerate(ordered, start=5):
        stats = per_account[account.id]
        values: list[object] = [
            account.alias,
            account.email,
            account.status,
            stats["folders"],
            stats["files"],
            stats["video"],
            stats["audio"],
            stats["other"],
            round(stats["size"] / GIB, 2),
        ]
        for column, value in enumerate(values, start=1):
            put(sheet.cell(row=offset, column=column), value)
            measure(widths, column, value)
        for key in ("folders", "files", "video", "audio", "other", "size"):
            totals[key] += stats[key]
    total_row = 5 + len(ordered)
    total_values: list[object] = [
        "Total",
        None,
        None,
        totals["folders"],
        totals["files"],
        totals["video"],
        totals["audio"],
        totals["other"],
        round(totals["size"] / GIB, 2),
    ]
    for column, value in enumerate(total_values, start=1):
        cell = sheet.cell(row=total_row, column=column)
        put(cell, value)
        cell.font = Font(bold=True)
    for line in range(5, total_row + 1):
        sheet.cell(row=line, column=9).number_format = "#,##0.00"
    sheet.freeze_panes = "A5"
    if ordered:
        sheet.auto_filter.ref = f"A4:I{total_row - 1}"
    fit_columns(sheet, widths)


def write_hierarchy(sheet: Any, rows: Sequence[HierarchyRow]) -> None:
    titles = [
        "Name",
        "Type",
        "Account email",
        "Account",
        "Files inside",
        "Size (MB)",
        "Media",
        "Extension",
        "Modified",
        "Path",
        "Level",
    ]
    write_header(sheet, 1, titles)
    widths: dict[int, int] = {index: len(title) for index, title in enumerate(titles, start=1)}
    for index, row in enumerate(rows, start=2):
        values: list[object] = [
            row.name,
            row.kind,
            row.account.email,
            row.account.alias,
            row.file_count if row.kind != "File" else None,
            round(row.size / MIB, 1),
            row.media_type,
            row.extension,
            excel_time(row.modified),
            row.path,
            row.level,
        ]
        for column, value in enumerate(values, start=1):
            put(sheet.cell(row=index, column=column), value)
            measure(widths, column, value, extra=2 * row.level if column == 1 else 0)
        # The indent draws the tree; the outline lets each branch collapse.
        sheet.cell(row=index, column=1).alignment = Alignment(indent=min(2 * row.level, 250))
        sheet.cell(row=index, column=6).number_format = SIZE_FORMAT
        sheet.cell(row=index, column=9).number_format = DATE_FORMAT
        if row.level:
            sheet.row_dimensions[index].outlineLevel = min(row.level, MAX_OUTLINE_LEVEL)
        if row.kind != "File":
            font, fill = (
                (ACCOUNT_FONT, ACCOUNT_FILL)
                if row.kind == "Account"
                else (FOLDER_FONT, FOLDER_FILL)
            )
            for column in range(1, len(titles) + 1):
                cell = sheet.cell(row=index, column=column)
                cell.font = font
                cell.fill = fill
    # Collapse buttons sit on the account or folder row above its contents.
    sheet.sheet_properties.outlinePr.summaryBelow = False
    sheet.freeze_panes = "B2"
    if rows:
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(titles))}{len(rows) + 1}"
    fit_columns(sheet, widths)


def write_files(sheet: Any, rows: Sequence[HierarchyRow]) -> None:
    titles = [
        "Account email",
        "Account",
        "Folder",
        "File name",
        "Extension",
        "Media",
        "Size (MB)",
        "Modified",
        "Path",
    ]
    write_header(sheet, 1, titles)
    widths: dict[int, int] = {index: len(title) for index, title in enumerate(titles, start=1)}
    files = [row for row in rows if row.kind == "File"]
    for index, row in enumerate(files, start=2):
        folder = row.path.rsplit("/", 1)[0] or "/"
        values: list[object] = [
            row.account.email,
            row.account.alias,
            folder,
            row.name,
            row.extension,
            row.media_type,
            round(row.size / MIB, 1),
            excel_time(row.modified),
            row.path,
        ]
        for column, value in enumerate(values, start=1):
            put(sheet.cell(row=index, column=column), value)
            measure(widths, column, value)
        sheet.cell(row=index, column=7).number_format = SIZE_FORMAT
        sheet.cell(row=index, column=8).number_format = DATE_FORMAT
    sheet.freeze_panes = "A2"
    # An Excel table needs at least one data row to be valid.
    if files:
        table = Table(
            displayName="Files", ref=f"A1:{get_column_letter(len(titles))}{len(files) + 1}"
        )
        table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
        sheet.add_table(table)
    fit_columns(sheet, widths)


def write_workbook(
    output: Path,
    accounts: Sequence[AccountRecord],
    rows: Sequence[HierarchyRow],
    generated: datetime,
) -> None:
    workbook = Workbook()
    summary = workbook.active
    summary.title = "Summary"
    write_summary(summary, accounts, rows, generated)
    write_hierarchy(workbook.create_sheet("Hierarchy"), rows)
    write_files(workbook.create_sheet("Files"), rows)
    output.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output)


async def load_index(
    db: AsyncSession,
) -> tuple[list[AccountRecord], list[FolderRecord], list[FileRecord]]:
    """Every linked account with its live, non-deleted folders and files."""
    accounts = [
        AccountRecord(account.id, account.display_name, account.provider_account_id, account.status)
        for account in (await db.execute(select(CloudAccount))).scalars()
    ]
    folders = [
        FolderRecord(
            folder.id,
            folder.account_id,
            folder.parent_id,
            folder.name,
            folder.path_display,
            folder.provider_modified_at,
        )
        for folder in (
            await db.execute(select(Folder).where(Folder.deleted_at.is_(None)))
        ).scalars()
    ]
    files = [
        FileRecord(
            file.id,
            file.account_id,
            file.parent_folder_id,
            file.name,
            file.path_display,
            file.size_bytes,
            file.media_type,
            file.extension,
            file.provider_modified_at,
        )
        for file in (await db.execute(select(File).where(File.deleted_at.is_(None)))).scalars()
    ]
    return accounts, folders, files


async def export_library(db: AsyncSession, output: Path, generated: datetime) -> ExportStats:
    accounts, folders, files = await load_index(db)
    rows = build_hierarchy(accounts, folders, files)
    write_workbook(output, accounts, rows, generated)
    return ExportStats(len(accounts), len(folders), len(files), rows)


def default_output(generated: datetime) -> Path:
    return REPOSITORY_ROOT / "exports" / f"cloudway-library-{generated:%Y-%m-%d-%H%M%S}.xlsx"


async def main() -> None:
    parser = argparse.ArgumentParser(description="Export every account's library to Excel.")
    parser.add_argument("--output", type=Path, help="Where to write the .xlsx file")
    arguments = parser.parse_args()
    from app.db.session import AsyncSessionFactory, engine

    generated = datetime.now()
    output = arguments.output or default_output(generated)
    try:
        async with AsyncSessionFactory() as db:
            stats = await export_library(db, output, generated)
    finally:
        await engine.dispose()
    # Plain ASCII: the Windows console's code page mangles characters like "·".
    print(
        f"Wrote {output}\n{stats.accounts} accounts, {stats.folders} folders, {stats.files} files"
    )


if __name__ == "__main__":
    asyncio.run(main())
