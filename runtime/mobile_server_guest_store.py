"""Small receipt journal in the already authenticated Android workspace DB."""
from contextlib import contextmanager

from mobile_server_guest_content import check


_TABLES = (
    """CREATE TABLE IF NOT EXISTS mobile_server_guest_registration (
        scope_key TEXT PRIMARY KEY, actor_id TEXT NOT NULL, display_name TEXT NOT NULL,
        enabled INTEGER NOT NULL, watermark INTEGER NOT NULL, ack_pending INTEGER
    )""",
    """CREATE TABLE IF NOT EXISTS mobile_server_guest_turns (
        scope_key TEXT NOT NULL, seq INTEGER NOT NULL, message_id TEXT NOT NULL, thread_id TEXT NOT NULL,
        fingerprint TEXT NOT NULL, grant TEXT NOT NULL, event_json TEXT, run_id TEXT UNIQUE,
        state TEXT NOT NULL, response_id TEXT, publication_id TEXT, content_sha256 TEXT,
        remote_message_id TEXT, PRIMARY KEY(scope_key, seq), UNIQUE(scope_key, message_id)
    )""",
    "CREATE INDEX IF NOT EXISTS mobile_server_guest_turns_state ON mobile_server_guest_turns(scope_key,state,seq)",
    """CREATE TABLE IF NOT EXISTS mobile_server_guest_publication_segments (
        scope_key TEXT NOT NULL, seq INTEGER NOT NULL, ordinal INTEGER NOT NULL,
        publication_id TEXT NOT NULL, content_sha256 TEXT NOT NULL,
        state TEXT NOT NULL, remote_message_id TEXT,
        PRIMARY KEY(scope_key,seq,ordinal), UNIQUE(scope_key,publication_id),
        UNIQUE(scope_key,seq,remote_message_id)
    )""",
)
_ACTIVE_LIMIT = 32
_RECEIPTS_TO_KEEP = 160


class GuestStore:
    def __init__(self, host):
        self.host = host
        self.initialized = False

    @contextmanager
    def access(self, *, write=False):
        with self.host.identity.authenticated_operation():
            self.host.identity.authorize(self.host.scope, action="mobile.runtime.boundary")
            if not self.initialized:
                with self.host.database.transaction() as db:
                    for schema in _TABLES:
                        db.execute(schema)
                self.initialized = True
            with self.host.database.transaction(write=write) as db:
                yield db

    def registration(self, scope):
        with self.access() as db:
            return db.execute("SELECT * FROM mobile_server_guest_registration WHERE scope_key=?", (scope,)).fetchone()

    def register(self, authority, actor, name, enabled, watermark):
        with self.access(write=True) as db:
            previous = db.execute("SELECT actor_id,watermark FROM mobile_server_guest_registration WHERE scope_key=?",
                                  (authority.key,)).fetchone()
            check(previous is None or (previous["actor_id"] == actor and previous["watermark"] <= watermark))
            db.execute("""INSERT INTO mobile_server_guest_registration VALUES(?,?,?,?,?,NULL)
                ON CONFLICT(scope_key) DO UPDATE SET display_name=excluded.display_name,enabled=excluded.enabled,
                watermark=excluded.watermark,ack_pending=NULL""", (authority.key, actor, name, int(enabled), watermark))
            if enabled:
                # OFF -> ON may advance the server cursor past retired inbox
                # entries. An unproved old delivery never becomes work.
                db.execute("""UPDATE mobile_server_guest_turns SET event_json=NULL,state='retired'
                    WHERE scope_key=? AND seq<=? AND grant<>? AND state='received'""",
                    (authority.key, watermark, authority.grant))
            else:
                db.execute("""UPDATE mobile_server_guest_turns SET event_json=NULL,state='retired'
                    WHERE scope_key=? AND seq>? AND state='received'""", (authority.key, watermark))
            self._prune(db, authority.key, watermark)

    def stop_receiving(self, authority):
        with self.access(write=True) as db:
            db.execute("UPDATE mobile_server_guest_registration SET enabled=0 WHERE scope_key=?", (authority.key,))

    def retire_old_execution(self, authority, *, renewing_from=None, continuing_run_ids=(), continuing_responses=None):
        continued = set()
        with self.access(write=True) as db:
            if renewing_from is not None:
                check(renewing_from.key == authority.key and renewing_from.grant != authority.grant)
                # Keep never-started, journaled ACK candidates across a proved routine renewal.
                # ready() still gates admission on the actual server watermark.
                db.execute("""UPDATE mobile_server_guest_turns SET grant=?
                    WHERE scope_key=? AND grant=? AND state='received' AND run_id IS NULL AND event_json IS NOT NULL
                      AND seq<=(SELECT MAX(watermark,COALESCE(ack_pending,watermark))
                          FROM mobile_server_guest_registration WHERE scope_key=?)""",
                    (authority.grant, authority.key, renewing_from.grant, authority.key))
                for run_id in continuing_run_ids:
                    # Keep the same confirmed ACK and original live Run.
                    updated = db.execute("""UPDATE mobile_server_guest_turns SET grant=?
                        WHERE scope_key=? AND grant=? AND state='running' AND run_id=?
                          AND response_id IS NULL AND publication_id IS NULL AND content_sha256 IS NULL
                          AND seq<=(SELECT watermark FROM mobile_server_guest_registration WHERE scope_key=?)""",
                        (authority.grant, authority.key, renewing_from.grant, run_id, authority.key)).rowcount
                    response_id = (continuing_responses or {}).get(run_id)
                    if not updated and response_id is not None:
                        # The caller verified the original same-process outbox lease.
                        # Changing the grant never changes unknown or sent segment states.
                        updated = db.execute("""UPDATE mobile_server_guest_turns SET grant=?
                            WHERE scope_key=? AND grant=? AND run_id=? AND response_id=?
                              AND state IN ('publication_ready','publication_unknown','publication_batch')
                              AND publication_id IS NOT NULL AND content_sha256 IS NOT NULL
                              AND seq<=(SELECT watermark FROM mobile_server_guest_registration WHERE scope_key=?)""",
                            (authority.grant, authority.key, renewing_from.grant, run_id, response_id, authority.key)).rowcount
                    if updated == 1:
                        continued.add(run_id)
            db.execute("""UPDATE mobile_server_guest_turns SET event_json=NULL,state='retired'
                WHERE scope_key=? AND grant<>? AND state IN ('received','running')""", (authority.key, authority.grant))
        return continued

    def watermark(self, authority, watermark):
        with self.access(write=True) as db:
            updated = db.execute("""UPDATE mobile_server_guest_registration SET watermark=?,
                ack_pending=CASE WHEN ack_pending<=? THEN NULL ELSE ack_pending END
                WHERE scope_key=? AND watermark<=?""", (watermark, watermark, authority.key, watermark)).rowcount
            check(updated == 1)
            self._prune(db, authority.key, watermark)

    @staticmethod
    def _prune(db, scope, watermark):
        for table in ("mobile_server_guest_publication_segments", "mobile_server_guest_turns"):
            db.execute(f"""DELETE FROM {table} WHERE scope_key=? AND seq IN (
                SELECT seq FROM mobile_server_guest_turns WHERE scope_key=? AND seq<=?
                    AND state IN ('silent','sent','retired','failed','publication_partial')
                    ORDER BY seq DESC LIMIT -1 OFFSET ?)""", (scope, scope, watermark, _RECEIPTS_TO_KEEP))

    def ack_intent(self, authority, seq):
        with self.access(write=True) as db:
            updated = db.execute("""UPDATE mobile_server_guest_registration SET ack_pending=?
                WHERE scope_key=? AND enabled=1 AND watermark<? AND ack_pending IS NULL""",
                (seq, authority.key, seq)).rowcount
            check(updated == 1, "ack_unknown")

    def clear_no_effect_ack(self, authority, seq):
        with self.access(write=True) as db:
            db.execute("UPDATE mobile_server_guest_registration SET ack_pending=NULL WHERE scope_key=? AND ack_pending=?",
                       (authority.key, seq))

    def receipt(self, authority, message, fingerprint, event):
        seq, msg = message["workspace_event_sequence"], message["message_id"]
        with self.access(write=True) as db:
            previous = db.execute("SELECT * FROM mobile_server_guest_turns WHERE scope_key=? AND (seq=? OR message_id=?)",
                                  (authority.key, seq, msg)).fetchall()
            if previous:
                [original] = previous
                check((original["seq"], original["message_id"], original["thread_id"], original["fingerprint"])
                    == (seq, msg, message["thread_id"], fingerprint))
                if original["state"] in ("received", "retired") and event is not None:
                    if original["state"] == "retired":
                        self._check_capacity(db, authority)
                    db.execute("""UPDATE mobile_server_guest_turns SET grant=?,event_json=?,state='received'
                        WHERE scope_key=? AND seq=?""", (authority.grant, event.model_dump_json(), authority.key, seq))
                return
            if event is not None:
                self._check_capacity(db, authority)
            db.execute("""INSERT INTO mobile_server_guest_turns
                (scope_key,seq,message_id,thread_id,fingerprint,grant,event_json,state) VALUES(?,?,?,?,?,?,?,?)""",
                (authority.key, seq, msg, message["thread_id"], fingerprint, authority.grant,
                event.model_dump_json() if event is not None else None, "received" if event is not None else "silent"))

    @staticmethod
    def _check_capacity(db, authority):
        active = db.execute("""SELECT COUNT(*) FROM mobile_server_guest_turns WHERE scope_key=?
            AND state IN ('received','running','publication_ready','publication_unknown','publication_batch')""",
            (authority.key,)).fetchone()[0]
        check(active < _ACTIVE_LIMIT, "backpressure")

    def inbound_media_receipt(self, scope_key, thread_id, message_id):
        with self.access() as db:
            return db.execute("""SELECT state,grant,run_id FROM mobile_server_guest_turns
                WHERE scope_key=? AND thread_id=? AND message_id=?""",
                (scope_key, thread_id, message_id)).fetchone()

    def ready(self, authority, watermark):
        with self.access() as db:
            return db.execute("""SELECT * FROM mobile_server_guest_turns WHERE scope_key=? AND seq<=? AND grant=?
                AND state='received' ORDER BY seq LIMIT 4""", (authority.key, watermark, authority.grant)).fetchall()

    def pending(self, authority, *, limit=4):
        with self.access() as db:
            return db.execute("""SELECT * FROM mobile_server_guest_turns WHERE scope_key=? AND
                ((state='running' AND grant=?) OR state IN ('publication_ready','publication_unknown','publication_batch'))
                ORDER BY seq LIMIT ?""",
                (authority.key, authority.grant, limit)).fetchall()

    def pending_count(self, authority):
        with self.access() as db:
            return db.execute("""SELECT COUNT(*) FROM mobile_server_guest_turns WHERE scope_key=? AND
                (state IN ('publication_ready','publication_unknown','publication_batch') OR (grant=? AND (state='running' OR (state='received' AND seq<=
                    (SELECT watermark FROM mobile_server_guest_registration WHERE scope_key=?)))))""",
                (authority.key, authority.grant, authority.key)).fetchone()[0]

    def bind_run(self, authority, seq, run_id):
        with self.access(write=True) as db:
            check(db.execute("""UPDATE mobile_server_guest_turns SET run_id=?,event_json=NULL,state='running'
                WHERE scope_key=? AND seq=? AND grant=? AND state='received'""",
                (run_id, authority.key, seq, authority.grant)).rowcount == 1)

    def publication(self, authority, seq, response, publication, fingerprint):
        with self.access(write=True) as db:
            check(db.execute("""UPDATE mobile_server_guest_turns SET response_id=?,publication_id=?,content_sha256=?,
                state='publication_unknown' WHERE scope_key=? AND seq=? AND grant=? AND state='running'""",
                (response, publication, fingerprint, authority.key, seq, authority.grant)).rowcount == 1)

    def single_publication_ready(self, authority, seq, response_id, segment, *, ready):
        before, after = ("publication_unknown", "publication_ready") if ready else ("publication_ready", "publication_unknown")
        with self.access(write=True) as db:
            check(db.execute("""UPDATE mobile_server_guest_turns SET state=?
                WHERE scope_key=? AND seq=? AND grant=? AND response_id=?
                  AND publication_id=? AND content_sha256=? AND state=?""",
                (after, authority.key, seq, authority.grant, response_id, segment.publication_id,
                    segment.fingerprint, before)).rowcount == 1)

    def plan_batch(self, authority, seq, response, publication, fingerprint, entries):
        with self.access(write=True) as db:
            check(db.execute("""UPDATE mobile_server_guest_turns SET response_id=?,publication_id=?,content_sha256=?,
                state='publication_batch' WHERE scope_key=? AND seq=? AND grant=? AND state='running'""",
                (response, publication, fingerprint, authority.key, seq, authority.grant)).rowcount == 1)
            db.executemany("""INSERT INTO mobile_server_guest_publication_segments
                (scope_key,seq,ordinal,publication_id,content_sha256,state) VALUES(?,?,?,?,?,'ready')""",
                [(authority.key, seq, i, pub, sha) for i, (pub, sha) in enumerate(entries)])

    def batch_segments(self, authority, seq):
        with self.access() as db:
            return db.execute("""SELECT * FROM mobile_server_guest_publication_segments
                WHERE scope_key=? AND seq=? ORDER BY ordinal""", (authority.key, seq)).fetchall()

    def start_segment(self, authority, seq, ordinal, segment):
        with self.access(write=True) as db:
            check(db.execute("""UPDATE mobile_server_guest_publication_segments SET state='unknown'
                WHERE scope_key=? AND seq=? AND ordinal=? AND publication_id=? AND content_sha256=? AND state='ready'
                AND EXISTS (SELECT 1 FROM mobile_server_guest_turns WHERE scope_key=? AND seq=? AND grant=?
                    AND state='publication_batch')
                AND NOT EXISTS (SELECT 1 FROM mobile_server_guest_publication_segments WHERE scope_key=? AND seq=?
                    AND ordinal<? AND state<>'sent')""",
                (authority.key, seq, ordinal, segment.publication_id, segment.fingerprint, authority.key, seq,
                    authority.grant, authority.key, seq, ordinal)).rowcount == 1)

    def segment_ready_after_renewal(self, authority, seq, ordinal, segment):
        with self.access(write=True) as db:
            check(db.execute("""UPDATE mobile_server_guest_publication_segments SET state='ready'
                WHERE scope_key=? AND seq=? AND ordinal=? AND publication_id=? AND content_sha256=? AND state='unknown'
                AND EXISTS (SELECT 1 FROM mobile_server_guest_turns WHERE scope_key=? AND seq=? AND grant=?
                    AND state='publication_batch')""",
                (authority.key, seq, ordinal, segment.publication_id, segment.fingerprint, authority.key, seq,
                    authority.grant)).rowcount == 1)

    def receive_segment(self, authority, seq, ordinal, segment, message_id, total):
        with self.access(write=True) as db:
            check(db.execute("""UPDATE mobile_server_guest_publication_segments SET state='sent',remote_message_id=?
                WHERE scope_key=? AND seq=? AND ordinal=? AND publication_id=? AND content_sha256=? AND state='unknown'
                AND EXISTS (SELECT 1 FROM mobile_server_guest_turns WHERE scope_key=? AND seq=? AND state='publication_batch')""",
                (message_id, authority.key, seq, ordinal, segment.publication_id, segment.fingerprint,
                    authority.key, seq)).rowcount == 1)
            if ordinal + 1 != total:
                return False
            sent = db.execute("""SELECT COUNT(*) FROM mobile_server_guest_publication_segments
                WHERE scope_key=? AND seq=? AND state='sent'""", (authority.key, seq)).fetchone()[0]
            check(sent == total and db.execute("""UPDATE mobile_server_guest_turns
                SET state='sent',remote_message_id=? WHERE scope_key=? AND seq=? AND state='publication_batch'""",
                (message_id, authority.key, seq)).rowcount == 1)
            return True

    def abandon_batch(self, authority, seq, ordinal, *, proved_no_effect):
        with self.access(write=True) as db:
            first = db.execute("""SELECT state FROM mobile_server_guest_publication_segments
                WHERE scope_key=? AND seq=? AND ordinal=?""", (authority.key, seq, ordinal)).fetchone()
            check(first is not None and first["state"] == ("unknown" if proved_no_effect else "ready"))
            state = "publication_partial" if ordinal else "failed"
            check(db.execute("""UPDATE mobile_server_guest_turns SET state=?
                WHERE scope_key=? AND seq=? AND state='publication_batch'""",
                (state, authority.key, seq)).rowcount == 1)
            db.execute("""UPDATE mobile_server_guest_publication_segments SET state='not_sent'
                WHERE scope_key=? AND seq=? AND ordinal>=? AND state IN ('unknown','ready')""",
                (authority.key, seq, ordinal))
            return state

    def finish(self, authority, seq, state, message_id=None):
        check(state in {"sent", "retired", "failed", "silent"})
        with self.access(write=True) as db:
            if state == "sent":
                check(message_id is not None and db.execute("""UPDATE mobile_server_guest_turns
                    SET state='sent',remote_message_id=?,event_json=NULL
                    WHERE scope_key=? AND seq=? AND state='publication_unknown'""",
                    (message_id, authority.key, seq)).rowcount == 1)
            elif state == "silent":
                check(db.execute("""UPDATE mobile_server_guest_turns SET state='silent',event_json=NULL
                    WHERE scope_key=? AND seq=? AND grant=? AND state='running'""",
                    (authority.key, seq, authority.grant)).rowcount == 1)
            else:
                db.execute("""UPDATE mobile_server_guest_turns SET state=?,event_json=NULL
                    WHERE scope_key=? AND seq=? AND state IN ('running','publication_ready','publication_unknown','received')""",
                    (state, authority.key, seq))
