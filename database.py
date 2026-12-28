"""Accès SQLite (aiosqlite) : migrations, transactions et requêtes du bot.

Toutes les dates sont stockées en secondes Unix (UTC). L'affichage se fait
dans le fuseau du serveur (Europe/Brussels par défaut).
"""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Iterable, Sequence

import aiosqlite

from config import DEFAULT_CURRENCY, DEFAULT_TIMEZONE

ACTIVE_STATUSES = ("registration", "running")
REWARD_STATUSES = ("pending", "paid", "cancelled")

MIGRATIONS: list[str] = [
    # v1 — schéma initial
    """
    CREATE TABLE guild_config (
        guild_id          INTEGER PRIMARY KEY,
        channel_id        INTEGER,
        organizer_role_id INTEGER,
        timezone          TEXT NOT NULL DEFAULT 'Europe/Brussels',
        currency          TEXT NOT NULL DEFAULT 'crédits RP'
    );

    CREATE TABLE players (
        guild_id     INTEGER NOT NULL,
        user_id      INTEGER NOT NULL,
        xp           INTEGER NOT NULL DEFAULT 0,
        wins         INTEGER NOT NULL DEFAULT 0,
        games_played INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id)
    );

    CREATE TABLE xp_log (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id   INTEGER NOT NULL,
        user_id    INTEGER NOT NULL,
        event_id   INTEGER,
        amount     INTEGER NOT NULL,
        reason     TEXT NOT NULL,
        created_at REAL NOT NULL
    );
    CREATE INDEX idx_xp_log_guild_time ON xp_log (guild_id, created_at);

    CREATE TABLE events (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id        INTEGER NOT NULL,
        channel_id      INTEGER NOT NULL,
        message_id      INTEGER,
        game_type       TEXT NOT NULL,
        status          TEXT NOT NULL
                        CHECK (status IN ('draft', 'registration', 'running', 'finished', 'cancelled')),
        created_by      INTEGER NOT NULL,
        max_players     INTEGER NOT NULL DEFAULT 0,
        reward_amount   INTEGER NOT NULL DEFAULT 0,
        reward_currency TEXT NOT NULL,
        created_at      REAL NOT NULL,
        starts_at       REAL,
        ends_at         REAL,
        next_deadline   REAL,
        config_json     TEXT NOT NULL DEFAULT '{}',
        state_json      TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX idx_events_due ON events (status, next_deadline);
    CREATE INDEX idx_events_guild ON events (guild_id, status);

    CREATE TABLE participants (
        event_id  INTEGER NOT NULL REFERENCES events (id) ON DELETE CASCADE,
        user_id   INTEGER NOT NULL,
        status    TEXT NOT NULL DEFAULT 'joined'
                  CHECK (status IN ('joined', 'eliminated', 'winner')),
        score     REAL NOT NULL DEFAULT 0,
        joined_at REAL NOT NULL,
        PRIMARY KEY (event_id, user_id)
    );

    CREATE TABLE submissions (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id     INTEGER NOT NULL REFERENCES events (id) ON DELETE CASCADE,
        user_id      INTEGER NOT NULL,
        round        INTEGER NOT NULL DEFAULT 0,
        answer       TEXT NOT NULL,
        submitted_at REAL NOT NULL,
        status       TEXT NOT NULL DEFAULT 'accepted'
                     CHECK (status IN ('accepted', 'pending', 'validated', 'refused')),
        UNIQUE (event_id, user_id, round)
    );

    CREATE TABLE missions (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id    INTEGER NOT NULL REFERENCES events (id) ON DELETE CASCADE,
        user_id     INTEGER NOT NULL,
        target_id   INTEGER,
        description TEXT NOT NULL,
        status      TEXT NOT NULL DEFAULT 'active',
        created_at  REAL NOT NULL
    );

    CREATE TABLE rewards (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id   INTEGER NOT NULL,
        event_id   INTEGER NOT NULL REFERENCES events (id),
        user_id    INTEGER NOT NULL,
        amount     INTEGER NOT NULL,
        currency   TEXT NOT NULL,
        status     TEXT NOT NULL DEFAULT 'pending'
                   CHECK (status IN ('pending', 'paid', 'cancelled')),
        created_at REAL NOT NULL,
        paid_by    INTEGER,
        paid_at    REAL,
        UNIQUE (event_id, user_id)
    );
    CREATE INDEX idx_rewards_guild ON rewards (guild_id, status);

    CREATE TABLE audit_log (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id  INTEGER NOT NULL,
        actor_id  INTEGER,
        action    TEXT NOT NULL,
        details   TEXT,
        timestamp REAL NOT NULL
    );
    """,
    # v2 — invitations automatiques à jouer
    """
    ALTER TABLE guild_config ADD COLUMN last_invite_at REAL;
    ALTER TABLE guild_config ADD COLUMN last_invite_message_id INTEGER;
    """,
    # v3 — historique des contenus déjà proposés (pour éviter les répétitions)
    """
    CREATE TABLE content_history (
        guild_id   INTEGER NOT NULL,
        game_type  TEXT NOT NULL,
        content_id TEXT NOT NULL,
        last_used  REAL NOT NULL,
        PRIMARY KEY (guild_id, game_type, content_id)
    );
    """,
    # v4 — Petit bac : décisions des organisateurs retenues pour les parties suivantes
    """
    CREATE TABLE bac_words (
        guild_id   INTEGER NOT NULL,
        category   TEXT NOT NULL,
        word_key   TEXT NOT NULL,
        text       TEXT NOT NULL,
        accepted   INTEGER NOT NULL,
        decided_by INTEGER,
        decided_at REAL NOT NULL,
        PRIMARY KEY (guild_id, category, word_key)
    );
    """,
]

Params = Sequence[Any]


@dataclass(frozen=True)
class ExecResult:
    rowcount: int
    lastrowid: int | None


class Tx:
    """Accès à la connexion pendant une transaction (verrou déjà détenu)."""

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn

    async def execute(self, sql: str, params: Params = ()) -> ExecResult:
        async with self._conn.execute(sql, params) as cur:
            return ExecResult(cur.rowcount, cur.lastrowid)

    async def fetchone(self, sql: str, params: Params = ()) -> dict | None:
        async with self._conn.execute(sql, params) as cur:
            row = await cur.fetchone()
        return dict(row) if row is not None else None

    async def fetchall(self, sql: str, params: Params = ()) -> list[dict]:
        async with self._conn.execute(sql, params) as cur:
            rows = await cur.fetchall()
        return [dict(r) for r in rows]


def _decode_event(row: dict | None) -> dict | None:
    if row is None:
        return None
    row["config"] = json.loads(row.pop("config_json") or "{}")
    row["state"] = json.loads(row.pop("state_json") or "{}")
    return row


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self._conn: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ socle
    async def connect(self) -> None:
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path, isolation_level=None)
        self._conn.row_factory = aiosqlite.Row
        tx = Tx(self._conn)
        await tx.execute("PRAGMA foreign_keys = ON")
        await tx.execute("PRAGMA busy_timeout = 5000")
        if self.path != ":memory:":
            await tx.fetchone("PRAGMA journal_mode = WAL")
        await self._migrate()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def _migrate(self) -> None:
        assert self._conn is not None
        row = await Tx(self._conn).fetchone("PRAGMA user_version")
        version = int(next(iter(row.values()))) if row else 0
        for number, sql in enumerate(MIGRATIONS[version:], start=version + 1):
            try:
                await self._conn.executescript(
                    f"BEGIN;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;"
                )
            except Exception:
                if self._conn.in_transaction:
                    await self._conn.execute("ROLLBACK")
                raise

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[Tx]:
        """Transaction atomique et sérialisée (BEGIN IMMEDIATE)."""
        assert self._conn is not None, "Base non connectée"
        async with self._lock:
            await self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield Tx(self._conn)
            except BaseException:
                await self._conn.execute("ROLLBACK")
                raise
            else:
                await self._conn.execute("COMMIT")

    async def fetchone(self, sql: str, params: Params = ()) -> dict | None:
        assert self._conn is not None
        async with self._lock:
            return await Tx(self._conn).fetchone(sql, params)

    async def fetchall(self, sql: str, params: Params = ()) -> list[dict]:
        assert self._conn is not None
        async with self._lock:
            return await Tx(self._conn).fetchall(sql, params)

    async def execute(self, sql: str, params: Params = ()) -> ExecResult:
        async with self.transaction() as tx:
            return await tx.execute(sql, params)

    async def backup(self, destination: Path) -> None:
        assert self._conn is not None
        destination.parent.mkdir(parents=True, exist_ok=True)
        async with self._lock:
            async with aiosqlite.connect(str(destination)) as target:
                await self._conn.backup(target)

    # ---------------------------------------------------------- configuration
    async def get_config(self, guild_id: int) -> dict:
        row = await self.fetchone("SELECT * FROM guild_config WHERE guild_id = ?", (guild_id,))
        return row or {
            "guild_id": guild_id,
            "channel_id": None,
            "organizer_role_id": None,
            "timezone": DEFAULT_TIMEZONE,
            "currency": DEFAULT_CURRENCY,
            "last_invite_at": None,
            "last_invite_message_id": None,
        }

    async def configured_guilds(self) -> list[dict]:
        """Serveurs dont le salon des animations est configuré."""
        return await self.fetchall("SELECT * FROM guild_config WHERE channel_id IS NOT NULL")

    async def update_config(self, guild_id: int, **fields: Any) -> None:
        allowed = {"channel_id", "organizer_role_id", "timezone", "currency",
                   "last_invite_at", "last_invite_message_id"}
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"Champs inconnus : {unknown}")
        async with self.transaction() as tx:
            await tx.execute(
                "INSERT INTO guild_config (guild_id) VALUES (?) ON CONFLICT (guild_id) DO NOTHING",
                (guild_id,),
            )
            for column, value in fields.items():  # noms issus de la liste blanche ci-dessus
                await tx.execute(
                    f"UPDATE guild_config SET {column} = ? WHERE guild_id = ?", (value, guild_id)
                )

    # ------------------------------------------------------------- événements
    async def create_event(
        self,
        *,
        guild_id: int,
        channel_id: int,
        game_type: str,
        created_by: int,
        max_players: int,
        reward_amount: int,
        reward_currency: str,
        registration_deadline: float | None,
        config: dict,
        now: float,
    ) -> int:
        result = await self.execute(
            """
            INSERT INTO events (guild_id, channel_id, game_type, status, created_by, max_players,
                                reward_amount, reward_currency, created_at, next_deadline, config_json)
            VALUES (?, ?, ?, 'registration', ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                guild_id, channel_id, game_type, created_by, max_players, reward_amount,
                reward_currency, now, registration_deadline, json.dumps(config),
            ),
        )
        assert result.lastrowid is not None
        return result.lastrowid

    async def get_event(self, event_id: int) -> dict | None:
        return _decode_event(await self.fetchone("SELECT * FROM events WHERE id = ?", (event_id,)))

    async def list_events(self, guild_id: int, statuses: Iterable[str]) -> list[dict]:
        statuses = tuple(statuses)
        marks = ",".join("?" * len(statuses))
        rows = await self.fetchall(
            f"SELECT * FROM events WHERE guild_id = ? AND status IN ({marks}) ORDER BY id DESC LIMIT 50",
            (guild_id, *statuses),
        )
        return [_decode_event(r) for r in rows]  # type: ignore[misc]

    async def set_event_message(self, event_id: int, message_id: int) -> None:
        await self.execute("UPDATE events SET message_id = ? WHERE id = ?", (message_id, event_id))

    async def due_event_ids(self, now: float) -> list[int]:
        rows = await self.fetchall(
            """
            SELECT id FROM events
            WHERE status IN ('registration', 'running')
              AND next_deadline IS NOT NULL AND next_deadline <= ?
            ORDER BY next_deadline
            """,
            (now,),
        )
        return [r["id"] for r in rows]

    async def set_registration_deadline(self, event_id: int, deadline: float) -> bool:
        result = await self.execute(
            "UPDATE events SET next_deadline = ? WHERE id = ? AND status = 'registration'",
            (deadline, event_id),
        )
        return result.rowcount == 1

    async def mark_running(self, event_id: int, now: float) -> bool:
        result = await self.execute(
            """
            UPDATE events SET status = 'running', starts_at = ?, next_deadline = NULL
            WHERE id = ? AND status = 'registration'
            """,
            (now, event_id),
        )
        return result.rowcount == 1

    async def save_state(self, event_id: int, state: dict, next_deadline: float | None) -> None:
        await self.execute(
            "UPDATE events SET state_json = ?, next_deadline = ? WHERE id = ? AND status = 'running'",
            (json.dumps(state), next_deadline, event_id),
        )

    async def cancel_event(self, event_id: int, now: float) -> bool:
        result = await self.execute(
            """
            UPDATE events SET status = 'cancelled', ends_at = ?, next_deadline = NULL
            WHERE id = ? AND status IN ('registration', 'running')
            """,
            (now, event_id),
        )
        return result.rowcount == 1

    async def finish_event(
        self,
        event_id: int,
        *,
        scores: dict[int, float],
        winners: Iterable[int],
        state: dict,
        now: float,
        xp_participation: int,
        xp_win: int,
        xp_eligible: Iterable[int] | None = None,
        gives_xp: bool = True,
    ) -> list[int] | None:
        """Clôture une partie une seule fois : scores, XP et récompenses en attente.

        Retourne la liste des gagnants, ou None si la partie n'était plus en cours
        (déjà terminée ou annulée) — aucun gain n'est alors créé.
        """
        async with self.transaction() as tx:
            event = await tx.fetchone(
                "SELECT guild_id, status, reward_amount, reward_currency FROM events WHERE id = ?",
                (event_id,),
            )
            if event is None or event["status"] != "running":
                return None
            guild_id = event["guild_id"]
            await tx.execute(
                """
                UPDATE events SET status = 'finished', ends_at = ?, next_deadline = NULL, state_json = ?
                WHERE id = ?
                """,
                (now, json.dumps(state), event_id),
            )
            participants = [
                r["user_id"]
                for r in await tx.fetchall(
                    "SELECT user_id FROM participants WHERE event_id = ? ORDER BY joined_at", (event_id,)
                )
            ]
            winner_ids = [uid for uid in dict.fromkeys(winners) if uid in set(participants)]
            eligible = set(participants) if xp_eligible is None else set(xp_eligible) | set(winner_ids)
            for uid in participants:
                is_winner = uid in winner_ids
                await tx.execute(
                    "UPDATE participants SET score = ?, status = ? WHERE event_id = ? AND user_id = ?",
                    (float(scores.get(uid, 0)), "winner" if is_winner else "joined", event_id, uid),
                )
                if not gives_xp or uid not in eligible:
                    continue  # jeu sans XP, ou inscrit qui n'a rien joué : ni XP ni partie comptée
                xp = xp_participation + (xp_win if is_winner else 0)
                await tx.execute(
                    """
                    INSERT INTO players (guild_id, user_id, xp, wins, games_played) VALUES (?, ?, ?, ?, 1)
                    ON CONFLICT (guild_id, user_id) DO UPDATE SET
                        xp = xp + excluded.xp,
                        wins = wins + excluded.wins,
                        games_played = games_played + 1
                    """,
                    (guild_id, uid, xp, 1 if is_winner else 0),
                )
                await tx.execute(
                    "INSERT INTO xp_log (guild_id, user_id, event_id, amount, reason, created_at) "
                    "VALUES (?, ?, ?, ?, 'participation', ?)",
                    (guild_id, uid, event_id, xp_participation, now),
                )
                if is_winner:
                    await tx.execute(
                        "INSERT INTO xp_log (guild_id, user_id, event_id, amount, reason, created_at) "
                        "VALUES (?, ?, ?, ?, 'win', ?)",
                        (guild_id, uid, event_id, xp_win, now),
                    )
                    if event["reward_amount"] > 0:
                        await tx.execute(
                            """
                            INSERT OR IGNORE INTO rewards (guild_id, event_id, user_id, amount, currency, created_at)
                            VALUES (?, ?, ?, ?, ?, ?)
                            """,
                            (guild_id, event_id, uid, event["reward_amount"], event["reward_currency"], now),
                        )
            return winner_ids

    # ----------------------------------------------------------- participants
    async def join_event(self, event_id: int, user_id: int, now: float) -> str:
        """Retourne 'joined', 'already', 'full', 'closed' ou 'not_found'."""
        async with self.transaction() as tx:
            event = await tx.fetchone("SELECT status, max_players FROM events WHERE id = ?", (event_id,))
            if event is None:
                return "not_found"
            if event["status"] != "registration":
                return "closed"
            if await tx.fetchone(
                "SELECT 1 FROM participants WHERE event_id = ? AND user_id = ?", (event_id, user_id)
            ):
                return "already"
            if event["max_players"] > 0:
                row = await tx.fetchone(
                    "SELECT COUNT(*) AS n FROM participants WHERE event_id = ?", (event_id,)
                )
                if row and row["n"] >= event["max_players"]:
                    return "full"
            await tx.execute(
                "INSERT INTO participants (event_id, user_id, joined_at) VALUES (?, ?, ?)",
                (event_id, user_id, now),
            )
            return "joined"

    async def leave_event(self, event_id: int, user_id: int) -> str:
        """Retourne 'left', 'not_registered', 'closed' ou 'not_found'."""
        async with self.transaction() as tx:
            event = await tx.fetchone("SELECT status FROM events WHERE id = ?", (event_id,))
            if event is None:
                return "not_found"
            if event["status"] != "registration":
                return "closed"
            result = await tx.execute(
                "DELETE FROM participants WHERE event_id = ? AND user_id = ?", (event_id, user_id)
            )
            return "left" if result.rowcount else "not_registered"

    async def is_participant(self, event_id: int, user_id: int) -> bool:
        row = await self.fetchone(
            "SELECT 1 FROM participants WHERE event_id = ? AND user_id = ?", (event_id, user_id)
        )
        return row is not None

    # ------------------------------------------------- historique des contenus
    async def content_last_used(self, guild_id: int, game_type: str) -> dict[str, float]:
        rows = await self.fetchall(
            "SELECT content_id, last_used FROM content_history WHERE guild_id = ? AND game_type = ?",
            (guild_id, game_type),
        )
        return {r["content_id"]: r["last_used"] for r in rows}

    async def mark_content_used(self, guild_id: int, game_type: str, content_ids: Sequence[str], now: float) -> None:
        async with self.transaction() as tx:
            for content_id in content_ids:
                await tx.execute(
                    "INSERT INTO content_history (guild_id, game_type, content_id, last_used) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT (guild_id, game_type, content_id) DO UPDATE SET last_used = excluded.last_used",
                    (guild_id, game_type, content_id, now),
                )

    # ------------------------------------------------------ mots du petit bac
    async def bac_memory(self, guild_id: int) -> dict[tuple[str, str], bool]:
        """(catégorie, mot normalisé) → accepté ou refusé par un organisateur."""
        rows = await self.fetchall(
            "SELECT category, word_key, accepted FROM bac_words WHERE guild_id = ?", (guild_id,))
        return {(r["category"], r["word_key"]): bool(r["accepted"]) for r in rows}

    async def remember_bac_word(self, guild_id: int, category: str, key: str, text: str, accepted: bool,
                                user_id: int | None, now: float) -> None:
        await self.execute(
            "INSERT INTO bac_words (guild_id, category, word_key, text, accepted, decided_by, decided_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (guild_id, category, word_key) DO UPDATE SET "
            "text = excluded.text, accepted = excluded.accepted, decided_by = excluded.decided_by, "
            "decided_at = excluded.decided_at",
            (guild_id, category, key, text, int(accepted), user_id, now))

    async def forget_bac_word(self, guild_id: int, category: str, key: str) -> bool:
        result = await self.execute(
            "DELETE FROM bac_words WHERE guild_id = ? AND category = ? AND word_key = ?", (guild_id, category, key))
        return result.rowcount > 0

    async def bac_words(self, guild_id: int, category: str | None = None) -> list[dict]:
        sql = "SELECT category, word_key, text, accepted FROM bac_words WHERE guild_id = ?"
        params: list[Any] = [guild_id]
        if category:
            sql += " AND category = ?"
            params.append(category)
        return await self.fetchall(sql + " ORDER BY category, word_key", params)

    async def count_participants(self, event_id: int) -> int:
        row = await self.fetchone("SELECT COUNT(*) AS n FROM participants WHERE event_id = ?", (event_id,))
        return int(row["n"]) if row else 0

    async def participant_ids(self, event_id: int) -> list[int]:
        rows = await self.fetchall(
            "SELECT user_id FROM participants WHERE event_id = ? ORDER BY joined_at", (event_id,)
        )
        return [r["user_id"] for r in rows]

    # ------------------------------------------------------------ soumissions
    async def add_submission(
        self, event_id: int, user_id: int, round_: int, answer: str, now: float
    ) -> bool:
        """Enregistre une réponse. False si le joueur a déjà répondu à cette manche."""
        result = await self.execute(
            """
            INSERT OR IGNORE INTO submissions (event_id, user_id, round, answer, submitted_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (event_id, user_id, round_, answer, now),
        )
        return result.rowcount == 1

    async def replace_submission(self, event_id: int, user_id: int, round_: int, answer: str, now: float) -> None:
        """Enregistre une réponse à la place de la précédente."""
        async with self.transaction() as tx:
            await tx.execute("DELETE FROM submissions WHERE event_id = ? AND user_id = ? AND round = ?",
                             (event_id, user_id, round_))
            await tx.execute(
                "INSERT INTO submissions (event_id, user_id, round, answer, submitted_at) VALUES (?, ?, ?, ?, ?)",
                (event_id, user_id, round_, answer, now))

    async def delete_submission(self, event_id: int, user_id: int, round_: int) -> None:
        await self.execute("DELETE FROM submissions WHERE event_id = ? AND user_id = ? AND round = ?",
                           (event_id, user_id, round_))

    async def get_submission(self, event_id: int, user_id: int, round_: int) -> dict | None:
        return await self.fetchone(
            "SELECT * FROM submissions WHERE event_id = ? AND user_id = ? AND round = ?",
            (event_id, user_id, round_),
        )

    async def submissions(self, event_id: int, round_: int | None = None) -> list[dict]:
        if round_ is None:
            return await self.fetchall(
                "SELECT * FROM submissions WHERE event_id = ? ORDER BY submitted_at, id", (event_id,)
            )
        return await self.fetchall(
            "SELECT * FROM submissions WHERE event_id = ? AND round = ? ORDER BY submitted_at, id",
            (event_id, round_),
        )

    # ----------------------------------------------------- joueurs/classement
    async def get_player(self, guild_id: int, user_id: int) -> dict:
        row = await self.fetchone(
            "SELECT * FROM players WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        )
        return row or {"guild_id": guild_id, "user_id": user_id, "xp": 0, "wins": 0, "games_played": 0}

    async def xp_since(self, guild_id: int, user_id: int, since: float) -> int:
        row = await self.fetchone(
            "SELECT COALESCE(SUM(amount), 0) AS xp FROM xp_log WHERE guild_id = ? AND user_id = ? AND created_at >= ?",
            (guild_id, user_id, since),
        )
        return int(row["xp"]) if row else 0

    async def leaderboard_global(self, guild_id: int, limit: int = 10) -> list[dict]:
        return await self.fetchall(
            """
            SELECT user_id, xp, wins FROM players WHERE guild_id = ?
            ORDER BY xp DESC, wins DESC, user_id LIMIT ?
            """,
            (guild_id, limit),
        )

    async def leaderboard_since(self, guild_id: int, since: float, limit: int = 10) -> list[dict]:
        return await self.fetchall(
            """
            SELECT user_id,
                   SUM(amount) AS xp,
                   SUM(CASE WHEN reason = 'win' THEN 1 ELSE 0 END) AS wins
            FROM xp_log WHERE guild_id = ? AND created_at >= ?
            GROUP BY user_id
            ORDER BY xp DESC, wins DESC, user_id LIMIT ?
            """,
            (guild_id, since, limit),
        )

    # ------------------------------------------------------------ récompenses
    async def rewards_for_user(self, guild_id: int, user_id: int, limit: int = 15) -> list[dict]:
        return await self.fetchall(
            "SELECT * FROM rewards WHERE guild_id = ? AND user_id = ? ORDER BY id DESC LIMIT ?",
            (guild_id, user_id, limit),
        )

    async def rewards_by_status(self, guild_id: int, status: str, limit: int = 25) -> list[dict]:
        return await self.fetchall(
            "SELECT * FROM rewards WHERE guild_id = ? AND status = ? ORDER BY id LIMIT ?",
            (guild_id, status, limit),
        )

    async def reward_totals(self, guild_id: int, user_id: int) -> list[dict]:
        return await self.fetchall(
            """
            SELECT status, currency, COUNT(*) AS n, SUM(amount) AS total
            FROM rewards WHERE guild_id = ? AND user_id = ?
            GROUP BY status, currency
            """,
            (guild_id, user_id),
        )

    async def get_reward(self, guild_id: int, reward_id: int) -> dict | None:
        return await self.fetchone(
            "SELECT * FROM rewards WHERE id = ? AND guild_id = ?", (reward_id, guild_id)
        )

    async def set_reward_status(
        self, guild_id: int, reward_id: int, new_status: str, actor_id: int, now: float
    ) -> str:
        """Passe un gain 'pending' en 'paid' ou 'cancelled'.

        Retourne 'ok', 'not_found' ou le statut actuel si le gain n'est plus en attente.
        """
        if new_status not in ("paid", "cancelled"):
            raise ValueError(new_status)
        async with self.transaction() as tx:
            result = await tx.execute(
                """
                UPDATE rewards SET status = ?, paid_by = ?, paid_at = ?
                WHERE id = ? AND guild_id = ? AND status = 'pending'
                """,
                (new_status, actor_id, now, reward_id, guild_id),
            )
            if result.rowcount == 1:
                return "ok"
            row = await tx.fetchone(
                "SELECT status FROM rewards WHERE id = ? AND guild_id = ?", (reward_id, guild_id)
            )
            return row["status"] if row else "not_found"

    # ------------------------------------------------------------------ audit
    async def audit(self, guild_id: int, actor_id: int | None, action: str, details: str | None, now: float) -> None:
        await self.execute(
            "INSERT INTO audit_log (guild_id, actor_id, action, details, timestamp) VALUES (?, ?, ?, ?, ?)",
            (guild_id, actor_id, action, details, now),
        )
