"""Add media diagnostics, progress, subtitles, thumbnail variants, and unique aliases."""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20260818_0005"
down_revision: str | None = "20260818_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)


def _disambiguate_account_aliases() -> None:
    """Keep each oldest exact alias and suffix later duplicates without collisions."""
    op.execute(
        sa.text(
            """
            CREATE TEMPORARY TABLE cloudway_duplicate_account_aliases
            ON COMMIT DROP AS
            SELECT
                id,
                user_id,
                display_name,
                row_number() OVER (
                    PARTITION BY user_id, display_name
                    ORDER BY created_at, id
                ) AS duplicate_number
            FROM cloudway_cloud_accounts
            """
        )
    )
    op.execute(
        sa.text(
            """
            DO $$
            DECLARE
                duplicate RECORD;
                suffix_number BIGINT;
                suffix TEXT;
                candidate TEXT;
            BEGIN
                FOR duplicate IN
                    SELECT id, user_id, display_name, duplicate_number
                    FROM cloudway_duplicate_account_aliases
                    WHERE duplicate_number > 1
                    ORDER BY user_id, display_name, duplicate_number, id
                LOOP
                    suffix_number := duplicate.duplicate_number;
                    LOOP
                        suffix := ' (' || suffix_number::TEXT || ')';
                        candidate := LEFT(
                            duplicate.display_name,
                            GREATEST(120 - CHAR_LENGTH(suffix), 0)
                        ) || suffix;
                        EXIT WHEN NOT EXISTS (
                            SELECT 1
                            FROM cloudway_cloud_accounts
                            WHERE user_id = duplicate.user_id
                              AND display_name = candidate
                              AND id <> duplicate.id
                        );
                        suffix_number := suffix_number + 1;
                    END LOOP;

                    UPDATE cloudway_cloud_accounts
                    SET display_name = candidate
                    WHERE id = duplicate.id;
                END LOOP;
            END
            $$
            """
        )
    )


def upgrade() -> None:
    op.add_column(
        "cloudway_file_thumbnails",
        sa.Column("variant", sa.String(8), server_default="small", nullable=False),
    )
    op.drop_constraint(
        op.f("pk_cloudway_file_thumbnails"), "cloudway_file_thumbnails", type_="primary"
    )
    op.create_primary_key(
        op.f("pk_cloudway_file_thumbnails"),
        "cloudway_file_thumbnails",
        ["file_id", "variant"],
    )
    op.create_check_constraint(
        "ck_thumbnail_variant",
        "cloudway_file_thumbnails",
        "variant IN ('small', 'large')",
    )
    op.alter_column("cloudway_file_thumbnails", "variant", server_default=None)

    op.create_table(
        "cloudway_file_media_diagnostics",
        sa.Column("file_id", UUID, nullable=False),
        sa.Column("fingerprint", sa.String(512), nullable=False),
        sa.Column(
            "probed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("format_name", sa.String(128), nullable=True),
        sa.Column("duration_ms", sa.BigInteger(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("video_codec", sa.String(128), nullable=True),
        sa.Column("audio_codec", sa.String(128), nullable=True),
        sa.Column("bit_rate", sa.BigInteger(), nullable=True),
        sa.Column("frame_rate", sa.Float(), nullable=True),
        sa.Column("playback_mode", sa.String(32), nullable=False),
        sa.Column("seekable", sa.Boolean(), nullable=False),
        sa.Column("subtitle_tracks", sa.JSON(), nullable=False),
        sa.CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0", name="media_duration_nonnegative"
        ),
        sa.CheckConstraint("width IS NULL OR width > 0", name="media_width_positive"),
        sa.CheckConstraint("height IS NULL OR height > 0", name="media_height_positive"),
        sa.CheckConstraint("bit_rate IS NULL OR bit_rate >= 0", name="media_bit_rate_nonnegative"),
        sa.CheckConstraint(
            "frame_rate IS NULL OR frame_rate >= 0", name="media_frame_rate_nonnegative"
        ),
        sa.CheckConstraint("length(fingerprint) > 0", name="media_fingerprint_nonempty"),
        sa.CheckConstraint("length(playback_mode) > 0", name="media_playback_mode_nonempty"),
        sa.ForeignKeyConstraint(["file_id"], ["cloudway_files.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("file_id"),
    )

    op.create_table(
        "cloudway_playback_progress",
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("file_id", UUID, nullable=False),
        sa.Column("position_ms", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("duration_ms", sa.BigInteger(), nullable=False),
        sa.Column("completed", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("position_ms >= 0", name="playback_position_nonnegative"),
        sa.CheckConstraint("duration_ms >= 0", name="playback_duration_nonnegative"),
        sa.ForeignKeyConstraint(["user_id"], ["cloudway_users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["file_id"], ["cloudway_files.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "file_id"),
    )

    op.create_table(
        "cloudway_file_subtitle_cache",
        sa.Column("file_id", UUID, nullable=False),
        sa.Column("track_key", sa.String(255), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("language", sa.String(64), nullable=True),
        sa.Column("label", sa.String(255), nullable=True),
        sa.Column("vtt_data", sa.LargeBinary(), nullable=False),
        sa.Column(
            "fetched_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("source_fingerprint", sa.String(512), nullable=False),
        sa.CheckConstraint("length(track_key) > 0", name="subtitle_track_key_nonempty"),
        sa.CheckConstraint("length(source) > 0", name="subtitle_source_nonempty"),
        sa.CheckConstraint("length(vtt_data) > 0", name="subtitle_vtt_nonempty"),
        sa.CheckConstraint(
            "length(source_fingerprint) > 0", name="subtitle_source_fingerprint_nonempty"
        ),
        sa.ForeignKeyConstraint(["file_id"], ["cloudway_files.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("file_id", "track_key"),
    )

    _disambiguate_account_aliases()
    op.create_unique_constraint(
        "uq_cloud_account_user_display_name",
        "cloudway_cloud_accounts",
        ["user_id", "display_name"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_cloud_account_user_display_name", "cloudway_cloud_accounts", type_="unique"
    )
    op.drop_table("cloudway_file_subtitle_cache")
    op.drop_table("cloudway_playback_progress")
    op.drop_table("cloudway_file_media_diagnostics")

    op.execute(
        sa.text(
            """
            WITH ranked AS (
                SELECT
                    file_id,
                    variant,
                    row_number() OVER (
                        PARTITION BY file_id
                        ORDER BY CASE WHEN variant = 'small' THEN 0 ELSE 1 END, variant
                    ) AS keep_number
                FROM cloudway_file_thumbnails
            )
            DELETE FROM cloudway_file_thumbnails AS thumbnail
            USING ranked
            WHERE thumbnail.file_id = ranked.file_id
              AND thumbnail.variant = ranked.variant
              AND ranked.keep_number > 1
            """
        )
    )
    op.execute("UPDATE cloudway_file_thumbnails SET variant = 'small'")
    op.drop_constraint(
        op.f("pk_cloudway_file_thumbnails"), "cloudway_file_thumbnails", type_="primary"
    )
    op.create_primary_key(
        op.f("pk_cloudway_file_thumbnails"), "cloudway_file_thumbnails", ["file_id"]
    )
    op.drop_column("cloudway_file_thumbnails", "variant")
