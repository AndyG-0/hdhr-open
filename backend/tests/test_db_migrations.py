from __future__ import annotations

import sqlite3

from app.storage import db


def test_fresh_install_ends_with_zero_users_and_zero_admins(tmp_db):
    assert db.list_users() == []


def test_fresh_install_users_table_has_a_role_column(tmp_db):
    db.create_user("alice", "Alice", None, None, None, None, "2026-01-01T00:00:00Z")

    assert db.get_user("alice")["role"] == "member"


def test_fresh_install_sets_user_version_to_latest(tmp_db):
    with sqlite3.connect(tmp_db) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    assert version == len(db._MIGRATIONS)


def test_init_db_is_idempotent(tmp_db):
    db.create_user("alice", "Alice", None, None, None, None, "2026-01-01T00:00:00Z")

    db.init_db()

    assert db.get_user("alice") is not None


def test_migration_1_allows_multi_provider_coexistence(tmp_path, monkeypatch):
    test_db = tmp_path / "migration_test.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)

    # Setup database with old schema (user_version = 0 and UNIQUE (channel_id, start_ts))
    with sqlite3.connect(test_db) as conn:
        conn.executescript("""
            CREATE TABLE users (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                avatar TEXT,
                pin_hash TEXT,
                pin_salt TEXT,
                pin_iterations INTEGER,
                created_at TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'member'
            );
            CREATE TABLE guide_programs (
                id TEXT PRIMARY KEY,
                channel_id TEXT NOT NULL,
                source_provider TEXT NOT NULL,
                external_program_id TEXT,
                title TEXT NOT NULL,
                episode_title TEXT,
                season_number INTEGER,
                episode_number INTEGER,
                synopsis TEXT,
                start_ts REAL NOT NULL,
                end_ts REAL NOT NULL,
                original_air_date TEXT,
                image_url TEXT,
                is_new INTEGER NOT NULL DEFAULT 0,
                category TEXT,
                UNIQUE (channel_id, start_ts)
            );
            INSERT INTO guide_programs (id, channel_id, source_provider, title, start_ts, end_ts)
            VALUES ('p1', 'c1', 'hdhomerun_cloud', 'Old Show', 1000.0, 2000.0);
            CREATE TABLE recording_rules (
                id TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                type TEXT NOT NULL,
                title TEXT NOT NULL,
                series_match_key TEXT,
                channel_id TEXT,
                start_padding_seconds INTEGER NOT NULL DEFAULT 0,
                end_padding_seconds INTEGER NOT NULL DEFAULT 0,
                new_only INTEGER NOT NULL DEFAULT 1,
                priority INTEGER NOT NULL DEFAULT 0,
                max_episodes_to_keep INTEGER,
                created_at TEXT NOT NULL
            );
            CREATE TABLE recordings (
                id TEXT PRIMARY KEY,
                scheduled_recording_id TEXT,
                title TEXT NOT NULL,
                episode_title TEXT,
                season_number INTEGER,
                episode_number INTEGER,
                channel_id TEXT NOT NULL,
                channel_name_snapshot TEXT NOT NULL,
                start_ts REAL NOT NULL,
                end_ts REAL,
                file_path TEXT NOT NULL,
                file_size_bytes INTEGER,
                duration_seconds REAL,
                status TEXT NOT NULL DEFAULT 'recording',
                image_url TEXT,
                has_captions INTEGER NOT NULL DEFAULT 0
            );
            PRAGMA user_version = 0;
        """)

    # Run migrations
    with sqlite3.connect(test_db) as conn:
        db._apply_migrations(conn)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        assert version == len(db._MIGRATIONS)

    # Verify both providers can now exist for same channel and start_ts
    db.upsert_guide_programs(
        [
            {
                "id": "p2",
                "channel_id": "c1",
                "source_provider": "xmltv",
                "title": "XMLTV Show",
                "start_ts": 1000.0,
                "end_ts": 2000.0,
            }
        ]
    )

    programs = db.list_guide_programs(["c1"], 0, 5000)
    assert len(programs) == 2
    providers = {p["source_provider"] for p in programs}
    assert providers == {"hdhomerun_cloud", "xmltv"}


def test_migration_3_adds_metadata_columns(tmp_path, monkeypatch):
    test_db = tmp_path / "migration3_test.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)

    with sqlite3.connect(test_db) as conn:
        conn.executescript("""
            CREATE TABLE recording_rules (
                id TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                type TEXT NOT NULL,
                title TEXT NOT NULL,
                series_match_key TEXT,
                channel_id TEXT,
                start_padding_seconds INTEGER NOT NULL DEFAULT 0,
                end_padding_seconds INTEGER NOT NULL DEFAULT 0,
                new_only INTEGER NOT NULL DEFAULT 1,
                priority INTEGER NOT NULL DEFAULT 0,
                max_episodes_to_keep INTEGER,
                created_at TEXT NOT NULL
            );
            CREATE TABLE scheduled_recordings (
                id TEXT PRIMARY KEY,
                rule_id TEXT,
                channel_id TEXT NOT NULL,
                guide_program_id TEXT,
                title TEXT NOT NULL,
                episode_title TEXT,
                start_ts REAL NOT NULL,
                end_ts REAL NOT NULL,
                status TEXT NOT NULL DEFAULT 'scheduled',
                recording_id TEXT
            );
            CREATE TABLE recordings (
                id TEXT PRIMARY KEY,
                scheduled_recording_id TEXT,
                title TEXT NOT NULL,
                episode_title TEXT,
                season_number INTEGER,
                episode_number INTEGER,
                channel_id TEXT NOT NULL,
                channel_name_snapshot TEXT NOT NULL,
                start_ts REAL NOT NULL,
                end_ts REAL,
                file_path TEXT NOT NULL,
                file_size_bytes INTEGER,
                duration_seconds REAL,
                status TEXT NOT NULL DEFAULT 'recording',
                image_url TEXT,
                has_captions INTEGER NOT NULL DEFAULT 0,
                is_temporary INTEGER NOT NULL DEFAULT 0,
                last_heartbeat_at REAL
            );
            PRAGMA user_version = 2;
        """)

    with sqlite3.connect(test_db) as conn:
        db._apply_migrations(conn)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        assert version == len(db._MIGRATIONS)

        rec_cols = {row[1] for row in conn.execute("PRAGMA table_info(recordings)").fetchall()}
        assert "synopsis" in rec_cols
        assert "video_codec" in rec_cols
        assert "video_width" in rec_cols
        assert "video_height" in rec_cols
        assert "audio_codec" in rec_cols
        assert "audio_channels" in rec_cols
        assert "media_info" in rec_cols
        assert "original_air_date" in rec_cols
        assert "category" in rec_cols

        sched_cols = {row[1] for row in conn.execute("PRAGMA table_info(scheduled_recordings)").fetchall()}
        assert "synopsis" in sched_cols
        assert "image_url" in sched_cols
        assert "season_number" in sched_cols
        assert "episode_number" in sched_cols
        assert "original_air_date" in sched_cols
        assert "category" in sched_cols


def test_migration_4_adds_status_title_index(tmp_path, monkeypatch):
    test_db = tmp_path / "migration4_test.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)

    with sqlite3.connect(test_db) as conn:
        conn.executescript("""
            CREATE TABLE recording_rules (
                id TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                type TEXT NOT NULL,
                title TEXT NOT NULL,
                series_match_key TEXT,
                channel_id TEXT,
                start_padding_seconds INTEGER NOT NULL DEFAULT 0,
                end_padding_seconds INTEGER NOT NULL DEFAULT 0,
                new_only INTEGER NOT NULL DEFAULT 1,
                priority INTEGER NOT NULL DEFAULT 0,
                max_episodes_to_keep INTEGER,
                created_at TEXT NOT NULL
            );
            CREATE TABLE recordings (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                channel_id TEXT NOT NULL,
                channel_name_snapshot TEXT NOT NULL,
                start_ts REAL NOT NULL,
                end_ts REAL,
                file_path TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'recording'
            );
            CREATE INDEX idx_recordings_status ON recordings (status);
            PRAGMA user_version = 3;
        """)

    with sqlite3.connect(test_db) as conn:
        db._apply_migrations(conn)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        assert version == len(db._MIGRATIONS)

        index_names = {row[1] for row in conn.execute("PRAGMA index_list(recordings)").fetchall()}
        assert "idx_recordings_status_title" in index_names


def test_migration_7_drops_devices_and_device_id_columns(tmp_path, monkeypatch):
    test_db = tmp_path / "migration7_test.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)

    with sqlite3.connect(test_db) as conn:
        conn.executescript("""
            CREATE TABLE devices (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL
            );
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                device_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );
            CREATE INDEX idx_sessions_device_id ON sessions (device_id);
            CREATE TABLE auth_tokens (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                device_id TEXT NOT NULL,
                token_hash TEXT NOT NULL,
                name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                last_used_at TEXT,
                revoked_at TEXT
            );
            INSERT INTO devices (id, name, created_at, last_seen_at)
            VALUES ('dev1', 'Kitchen Tablet', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            PRAGMA user_version = 6;
        """)

    with sqlite3.connect(test_db) as conn:
        db._apply_migrations(conn)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        assert version == len(db._MIGRATIONS)

        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "devices" not in tables

        session_cols = {row[1] for row in conn.execute("PRAGMA table_info(sessions)").fetchall()}
        assert "device_id" not in session_cols

        token_cols = {row[1] for row in conn.execute("PRAGMA table_info(auth_tokens)").fetchall()}
        assert "device_id" not in token_cols


def test_migration_14_adds_channels_affiliate_column(tmp_path, monkeypatch):
    test_db = tmp_path / "migration14_test.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)

    with sqlite3.connect(test_db) as conn:
        conn.executescript("""
            CREATE TABLE channels (
                id TEXT PRIMARY KEY,
                channel_number TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                is_hd INTEGER NOT NULL DEFAULT 0,
                is_favorite INTEGER NOT NULL DEFAULT 0,
                hidden INTEGER NOT NULL DEFAULT 0,
                sort_order INTEGER NOT NULL DEFAULT 0,
                guide_provider TEXT
            );
            INSERT INTO channels (id, channel_number, name) VALUES ('ch1', '4.1', 'WNBC');
            PRAGMA user_version = 13;
        """)

    with sqlite3.connect(test_db) as conn:
        db._apply_migrations(conn)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        assert version == len(db._MIGRATIONS)

        channel_cols = {row[1] for row in conn.execute("PRAGMA table_info(channels)").fetchall()}
        assert "affiliate" in channel_cols

        row = conn.execute("SELECT affiliate FROM channels WHERE id = 'ch1'").fetchone()
        assert row[0] is None


def test_migration_18_adds_recordings_pid_column(tmp_path, monkeypatch):
    test_db = tmp_path / "migration18_test.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)

    with sqlite3.connect(test_db) as conn:
        conn.executescript("""
            CREATE TABLE recordings (
                id TEXT PRIMARY KEY,
                scheduled_recording_id TEXT,
                title TEXT NOT NULL,
                channel_id TEXT NOT NULL,
                channel_name_snapshot TEXT NOT NULL,
                start_ts REAL NOT NULL,
                end_ts REAL,
                file_path TEXT NOT NULL,
                file_size_bytes INTEGER,
                status TEXT NOT NULL DEFAULT 'recording'
            );
            INSERT INTO recordings (id, title, channel_id, channel_name_snapshot, start_ts, file_path)
            VALUES ('rec1', 'Late Night', '4.1', 'WNBC', 1000.0, '/recordings/rec1.ts');
            PRAGMA user_version = 17;
        """)

    with sqlite3.connect(test_db) as conn:
        db._apply_migrations(conn)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        assert version == len(db._MIGRATIONS)

        recording_cols = {row[1] for row in conn.execute("PRAGMA table_info(recordings)").fetchall()}
        assert "pid" in recording_cols

        row = conn.execute("SELECT pid FROM recordings WHERE id = 'rec1'").fetchone()
        assert row[0] is None

    # Re-running migrations against an already-migrated DB must not error
    # (guarded by the PRAGMA table_info check before ALTER TABLE).
    with sqlite3.connect(test_db) as conn:
        db._apply_migrations(conn)


def test_migration_19_backfills_the_unpadded_start_from_the_id(tmp_path, monkeypatch):
    test_db = tmp_path / "migration19_test.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)

    with sqlite3.connect(test_db) as conn:
        conn.executescript("""
            CREATE TABLE scheduled_recordings (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, start_ts REAL NOT NULL, end_ts REAL NOT NULL
            );
            INSERT INTO scheduled_recordings VALUES ('sched_rule_1_ch1_5000', 'Padded', 4400.0, 6000.0);
            INSERT INTO scheduled_recordings VALUES ('manual', 'Other', 4400.0, 6000.0);
            PRAGMA user_version = 18;
        """)

    with sqlite3.connect(test_db) as conn:
        db._apply_migrations(conn)
        rows = dict(conn.execute("SELECT id, program_start_ts FROM scheduled_recordings").fetchall())

    assert rows == {"sched_rule_1_ch1_5000": 5000.0, "manual": None}


def test_migration_21_hashes_session_ids_without_signing_anyone_out(tmp_path, monkeypatch):
    test_db = tmp_path / "migration21_test.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()
    with sqlite3.connect(test_db) as conn:
        conn.executescript("""
            INSERT INTO sessions VALUES ('raw-cookie', 'alice', '2026-01-01', '2099-01-01');
            PRAGMA user_version = 20;
        """)

    db.init_db()

    session = db.get_session("raw-cookie")
    assert session is not None
    assert session["user_id"] == "alice"
    with sqlite3.connect(test_db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM sessions WHERE id = 'raw-cookie'").fetchone()[0] == 0

    db.init_db()
    assert db.get_session("raw-cookie") is not None


def test_migration_22_leaves_existing_recordings_unprotected(tmp_path, monkeypatch):
    test_db = tmp_path / "migration22_test.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()
    with sqlite3.connect(test_db) as conn:
        conn.executescript("ALTER TABLE recordings DROP COLUMN protected; PRAGMA user_version = 21;")
        conn.execute(
            "INSERT INTO recordings (id, title, channel_id, channel_name_snapshot, start_ts, file_path, status) "
            "VALUES ('r1', 'News', '4.1', 'WNBC', 1.0, '/r1.ts', 'completed')"
        )

    db.init_db()

    row = db.get_recording("r1")
    assert row is not None
    assert row["protected"] == 0


def test_migration_24_forgets_stand_ins_for_sports_artwork(tmp_path, monkeypatch):
    test_db = tmp_path / "migration24_test.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()
    images = "https://r2.thesportsdb.com/images/media"
    cached = [
        ("sports:badge", "sports", f"{images}/league/badge/nfl.png", "2026-10-20T00:00:00+00:00"),
        ("sports:miss", "sports", None, "2026-10-20T00:00:00+00:00"),
        ("sports:tmdb", "sports", "https://image.tmdb.org/t/p/w500/a.jpg", "2026-10-20T00:00:00+00:00"),
        ("sports:team", "sports", f"{images}/team/fanart/a.jpg", "2026-10-20T00:00:00+00:00"),
        ("sports:before", "sports", f"{images}/league/badge/nfl.png", "2026-08-13T23:00:00+00:00"),
        ("shows:miss", "shows", None, "2026-10-20T00:00:00+00:00"),
    ]
    recordings = {
        "badge": f"{images}/league/badge/nfl.png",
        "team": f"{images}/team/fanart/a.jpg",
        "guide": "https://img.example.com/titles/a.jpg",
    }
    with sqlite3.connect(test_db) as conn:
        conn.executemany("INSERT INTO poster_url_cache VALUES (?, ?, ?, ?)", cached)
        conn.executemany(
            "INSERT INTO recordings (id, title, channel_id, channel_name_snapshot, start_ts, file_path, status, "
            "image_url) VALUES (?, 'NFL Football', '4.1', 'WNBC', 1.0, '/r.ts', 'completed', ?)",
            recordings.items(),
        )
        conn.execute("PRAGMA user_version = 23")

    db.init_db()

    with sqlite3.connect(test_db) as conn:
        left = {row[0] for row in conn.execute("SELECT cache_key FROM poster_url_cache")}
        images_left = dict(conn.execute("SELECT id, image_url FROM recordings").fetchall())
    assert left == {"sports:team", "shows:miss"}
    assert images_left == {**recordings, "badge": None}


def test_migration_25_forgets_badges_that_no_longer_exist(tmp_path, monkeypatch):
    test_db = tmp_path / "migration25_test.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()
    images = "https://r2.thesportsdb.com/images/media"
    urls = {
        "badge": f"{images}/league/badge/nfl.png",
        "team": f"{images}/team/badge/a.png",
        "guide": "https://img.example.com/titles/a.jpg",
        "none": None,
    }
    with sqlite3.connect(test_db) as conn:
        conn.executemany(
            "INSERT INTO poster_url_cache VALUES (?, 'sports', ?, '2026-10-20T00:00:00+00:00')", urls.items()
        )
        conn.executemany(
            "INSERT INTO recordings (id, title, channel_id, channel_name_snapshot, start_ts, file_path, status, "
            "image_url) VALUES (?, 'NFL Football', '4.1', 'WNBC', 1.0, '/r.ts', 'completed', ?)",
            urls.items(),
        )
        conn.execute("INSERT INTO channels (id, channel_number, name) VALUES ('c', '4.1', 'WNBC')")
        conn.executemany(
            "INSERT INTO guide_programs (title, image_url, channel_id, source_provider, start_ts, end_ts) "
            "VALUES (?, ?, 'c', 'xmltv', ?, 9)",
            [(name, url, at) for at, (name, url) in enumerate(urls.items())],
        )
        conn.execute("PRAGMA user_version = 24")

    db.init_db()

    with sqlite3.connect(test_db) as conn:
        cached = dict(conn.execute("SELECT cache_key, poster_url FROM poster_url_cache"))
        recordings = dict(conn.execute("SELECT id, image_url FROM recordings"))
        guide = dict(conn.execute("SELECT title, image_url FROM guide_programs"))
    assert cached == {name: url for name, url in urls.items() if name != "badge"}
    assert recordings == guide == {**urls, "badge": None}


def test_migration_26_adds_guide_state(tmp_path, monkeypatch):
    test_db = tmp_path / "migration26_test.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()
    with sqlite3.connect(test_db) as conn:
        conn.executescript("ALTER TABLE sports_tracked_events DROP COLUMN guide_state; PRAGMA user_version = 25;")

    db.init_db()

    with sqlite3.connect(test_db) as conn:
        assert "guide_state" in {row[1] for row in conn.execute("PRAGMA table_info(sports_tracked_events)")}


def test_migration_27_records_which_rule_made_each_recording(tmp_path, monkeypatch):
    test_db = tmp_path / "migration27_test.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()
    with sqlite3.connect(test_db) as conn:
        conn.executescript(
            "ALTER TABLE recordings DROP COLUMN rule_id; ALTER TABLE recordings DROP COLUMN rule_title; "
            "ALTER TABLE recordings DROP COLUMN rule_source; PRAGMA user_version = 26;"
        )
    db.create_recording_rule({"id": "rule_series", "provider": "builtin", "type": "series", "title": "Jeopardy!"})
    db.create_recording_rule({"id": "rule_game", "provider": "builtin", "type": "single", "title": "NFL Football"})
    db.create_sports_favorite({"id": "fav_1", "league": "nfl", "team_display_name": "Arizona Cardinals"})
    db.upsert_tracked_event(
        {
            "espn_event_id": "e1",
            "favorite_id": "fav_1",
            "recording_rule_id": "rule_game",
            "league": "nfl",
            "start_ts": 1,
        }
    )
    with sqlite3.connect(test_db) as conn:
        for sched_id, rule_id in (("s1", "rule_series"), ("s2", "rule_game"), ("s3", "rule_gone")):
            conn.execute(
                "INSERT INTO scheduled_recordings (id, rule_id, channel_id, title, start_ts, end_ts, status) "
                "VALUES (?, ?, '4.1', 'x', 0, 1, 'completed')",
                (sched_id, rule_id),
            )
            conn.execute(
                "INSERT INTO recordings (id, scheduled_recording_id, title, channel_id, channel_name_snapshot, "
                "start_ts, end_ts, file_path, status) VALUES (?, ?, 'x', '4.1', 'K', 0, 1, '/x', 'completed')",
                (f"rec_{sched_id}", sched_id),
            )

    db.init_db()

    with sqlite3.connect(test_db) as conn:
        rows = {r[0]: r[1:] for r in conn.execute("SELECT id, rule_id, rule_title, rule_source FROM recordings")}
    assert rows["rec_s1"] == ("rule_series", "Jeopardy!", "series")
    assert rows["rec_s2"] == ("rule_game", "Arizona Cardinals", "sports_team")
    assert rows["rec_s3"] == (None, None, None)


def test_migration_28_adds_the_movie_release_cache(tmp_path, monkeypatch):
    test_db = tmp_path / "migration28_test.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()
    with sqlite3.connect(test_db) as conn:
        conn.executescript("DROP TABLE movie_release_cache; PRAGMA user_version = 27;")

    db.init_db()

    with sqlite3.connect(test_db) as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(movie_release_cache)")}
    assert cols == {"cache_key", "release_date", "looked_up_at"}
