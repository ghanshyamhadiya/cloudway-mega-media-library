"""The Excel library export: tree order, totals, and a workbook that opens safely."""

import uuid
from datetime import UTC, datetime
from pathlib import Path

from openpyxl import load_workbook

from app.models.cloud_account import CloudAccount
from app.models.file_index import File, Folder
from app.models.user import User
from app.services.library_export import (
    AccountRecord,
    FileRecord,
    FolderRecord,
    build_hierarchy,
    export_library,
    write_workbook,
)
from tests.conftest import SessionFactory

MIB = 1024 * 1024
WHEN = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)


def account(alias: str, email: str) -> AccountRecord:
    return AccountRecord(uuid.uuid4(), alias, email, "connected")


def folder(owner: AccountRecord, name: str, path: str, parent: uuid.UUID | None) -> FolderRecord:
    return FolderRecord(uuid.uuid4(), owner.id, parent, name, path, WHEN)


def file(
    owner: AccountRecord, name: str, path: str, parent: uuid.UUID | None, size: int
) -> FileRecord:
    return FileRecord(uuid.uuid4(), owner.id, parent, name, path, size, "video", "mp4", WHEN)


def shape(rows: list) -> list[tuple[int, str, str]]:
    return [(row.level, row.kind, row.name) for row in rows]


def test_the_tree_nests_folders_before_files_and_totals_each_branch() -> None:
    owner = account("MEGA Main", "main@example.test")
    media = folder(owner, "Media", "/Media", None)
    shows = folder(owner, "Shows", "/Media/Shows", media.id)
    rows = build_hierarchy(
        [owner],
        [shows, media],
        [
            file(owner, "b.mp4", "/Media/b.mp4", media.id, 2 * MIB),
            file(owner, "a.mp4", "/Media/Shows/a.mp4", shows.id, 3 * MIB),
            file(owner, "root.mp4", "/root.mp4", None, 1 * MIB),
        ],
    )

    assert shape(rows) == [
        (0, "Account", "MEGA Main"),
        (1, "Folder", "Media"),
        (2, "Folder", "Shows"),
        (3, "File", "a.mp4"),
        (2, "File", "b.mp4"),
        (1, "File", "root.mp4"),
    ]
    totals = {row.name: (row.size, row.file_count) for row in rows if row.kind != "File"}
    assert totals == {
        "MEGA Main": (6 * MIB, 3),
        "Media": (5 * MIB, 2),
        "Shows": (3 * MIB, 1),
    }


def test_accounts_sort_as_a_person_would_read_them() -> None:
    names = ["MEGA Main (10)", "MEGA Main (2)", "MEGA Main"]
    rows = build_hierarchy(
        [account(name, f"{i}@example.test") for i, name in enumerate(names)], [], []
    )
    assert [row.name for row in rows] == ["MEGA Main", "MEGA Main (2)", "MEGA Main (10)"]


def test_items_whose_parent_is_missing_are_kept_at_the_account_top() -> None:
    owner = account("MEGA Main", "main@example.test")
    gone = uuid.uuid4()  # a parent folder that is no longer in the index
    rows = build_hierarchy(
        [owner],
        [folder(owner, "Orphan folder", "/Gone/Orphan folder", gone)],
        [file(owner, "orphan.mp4", "/Gone/orphan.mp4", gone, MIB)],
    )
    assert shape(rows) == [
        (0, "Account", "MEGA Main"),
        (1, "Folder", "Orphan folder"),
        (1, "File", "orphan.mp4"),
    ]


def test_a_parent_loop_neither_hangs_nor_loses_its_contents() -> None:
    owner = account("MEGA Main", "main@example.test")
    first_id, second_id = uuid.uuid4(), uuid.uuid4()
    first = FolderRecord(first_id, owner.id, second_id, "First", "/First", None)
    second = FolderRecord(second_id, owner.id, first_id, "Second", "/Second", None)
    rows = build_hierarchy(
        [owner], [first, second], [file(owner, "x.mp4", "/First/x.mp4", first_id, MIB)]
    )

    names = [row.name for row in rows]
    assert names.count("First") == 1 and names.count("Second") == 1
    assert "x.mp4" in names
    assert rows[0].file_count == 1


def test_each_account_keeps_only_its_own_content() -> None:
    first = account("MEGA Main", "first@example.test")
    second = account("MEGA Main (2)", "second@example.test")
    rows = build_hierarchy(
        [first, second],
        [],
        [
            file(first, "mine.mp4", "/mine.mp4", None, MIB),
            file(second, "theirs.mp4", "/theirs.mp4", None, MIB),
        ],
    )
    owners = {row.name: row.account.email for row in rows if row.kind == "File"}
    assert owners == {"mine.mp4": "first@example.test", "theirs.mp4": "second@example.test"}


def test_the_workbook_has_summary_hierarchy_and_file_sheets(tmp_path: Path) -> None:
    owner = account("MEGA Main", "main@example.test")
    media = folder(owner, "Media", "/Media", None)
    rows = build_hierarchy(
        [owner], [media], [file(owner, "clip.mp4", "/Media/clip.mp4", media.id, 5 * MIB)]
    )
    output = tmp_path / "library.xlsx"

    write_workbook(output, [owner], rows, datetime(2026, 9, 29, 10, 0))

    workbook = load_workbook(output)
    assert workbook.sheetnames == ["Summary", "Hierarchy", "Files"]
    summary = workbook["Summary"]
    assert [cell.value for cell in summary[5]][:5] == [
        "MEGA Main",
        "main@example.test",
        "connected",
        1,
        1,
    ]
    assert summary["A6"].value == "Total"

    hierarchy = workbook["Hierarchy"]
    assert [cell.value for cell in hierarchy[1]][:3] == ["Name", "Type", "Account email"]
    assert [
        (row[0].value, row[1].value, row[2].value) for row in hierarchy.iter_rows(min_row=2)
    ] == [
        ("MEGA Main", "Account", "main@example.test"),
        ("Media", "Folder", "main@example.test"),
        ("clip.mp4", "File", "main@example.test"),
    ]
    # Collapsible: the folder and file rows are grouped under their parents.
    assert [hierarchy.row_dimensions[index].outlineLevel for index in (2, 3, 4)] == [0, 1, 2]
    assert hierarchy.sheet_properties.outlinePr.summaryBelow is False
    assert hierarchy["F4"].value == 5.0  # size in MB

    files = workbook["Files"]
    assert "Files" in files.tables
    assert files["D2"].value == "clip.mp4" and files["A2"].value == "main@example.test"


def test_names_from_the_cloud_can_never_run_as_formulas(tmp_path: Path) -> None:
    # A file name is attacker-controllable text. Written naively, this one
    # would become a live formula the moment the workbook is opened.
    owner = account("MEGA Main", "main@example.test")
    hostile = '=HYPERLINK("http://example.test/steal","open me")'
    rows = build_hierarchy([owner], [], [file(owner, hostile, "/x", None, MIB)])
    output = tmp_path / "library.xlsx"

    write_workbook(output, [owner], rows, datetime(2026, 9, 29, 10, 0))

    cell = load_workbook(output)["Hierarchy"]["A3"]
    assert cell.value == hostile
    assert cell.data_type == "s"


def test_control_characters_and_time_zones_do_not_break_the_workbook(tmp_path: Path) -> None:
    owner = account("MEGA Main", "main@example.test")
    rows = build_hierarchy(
        [owner], [], [file(owner, "bad\x07name.mp4", "/bad\x07name.mp4", None, MIB)]
    )
    output = tmp_path / "library.xlsx"

    write_workbook(output, [owner], rows, datetime(2026, 9, 29, 10, 0))

    sheet = load_workbook(output)["Hierarchy"]
    assert sheet["A3"].value == "badname.mp4"
    modified = sheet["I3"].value
    assert isinstance(modified, datetime) and modified.tzinfo is None


async def test_export_reads_every_account_and_skips_deleted_items(tmp_path: Path) -> None:
    async with SessionFactory() as db:
        user = User(
            email="owner@example.test",
            password_hash="synthetic-hash",  # noqa: S106 - synthetic fixture, never a real hash
            display_name="Owner",
        )
        db.add(user)
        await db.flush()
        mega = CloudAccount(
            user_id=user.id,
            provider="mega",
            display_name="MEGA Main",
            provider_account_id="main@example.test",
        )
        other = CloudAccount(
            user_id=user.id,
            provider="mega",
            display_name="MEGA Main (2)",
            provider_account_id="second@example.test",
        )
        db.add_all([mega, other])
        await db.flush()
        media = Folder(
            account_id=mega.id,
            provider_folder_id="f1",
            name="Media",
            path_display="/Media",
            last_seen_at=WHEN,
        )
        db.add(media)
        await db.flush()
        db.add_all(
            [
                File(
                    account_id=mega.id,
                    provider_file_id="a",
                    parent_folder_id=media.id,
                    name="kept.mp4",
                    path_display="/Media/kept.mp4",
                    size_bytes=MIB,
                    media_type="video",
                    last_seen_at=WHEN,
                ),
                File(
                    account_id=mega.id,
                    provider_file_id="b",
                    parent_folder_id=media.id,
                    name="deleted.mp4",
                    path_display="/Media/deleted.mp4",
                    size_bytes=MIB,
                    last_seen_at=WHEN,
                    deleted_at=WHEN,
                ),
                File(
                    account_id=other.id,
                    provider_file_id="c",
                    name="other.mp3",
                    path_display="/other.mp3",
                    size_bytes=MIB,
                    media_type="audio",
                    last_seen_at=WHEN,
                ),
            ]
        )
        await db.commit()

        stats = await export_library(db, tmp_path / "library.xlsx", datetime(2026, 9, 29, 10, 0))

    assert (stats.accounts, stats.folders, stats.files) == (2, 1, 2)
    names = [
        row[0].value
        for row in load_workbook(tmp_path / "library.xlsx")["Hierarchy"].iter_rows(min_row=2)
    ]
    assert names == ["MEGA Main", "Media", "kept.mp4", "MEGA Main (2)", "other.mp3"]
