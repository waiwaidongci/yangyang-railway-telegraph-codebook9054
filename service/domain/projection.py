"""Fold deliveries into versioned source indexes with per-entity revision fences."""
import json
import sqlite3

from ..errors import ServiceError
from . import intake, semantics


def setup(db):
    db.execute('''CREATE TABLE IF NOT EXISTS import_commit(
        generation INTEGER PRIMARY KEY, edition TEXT REFERENCES feed_delivery(edition),
        from_generation INTEGER REFERENCES import_commit(generation),
        restored_from INTEGER REFERENCES import_commit(generation), reason TEXT NOT NULL,
        applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(edition)
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS source_revision(
        entity TEXT NOT NULL, generation INTEGER NOT NULL REFERENCES import_commit(generation),
        revision INTEGER NOT NULL, evidence_revision INTEGER NOT NULL, scope TEXT, payload TEXT, edition TEXT REFERENCES feed_delivery(edition),
        fence_revision INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(entity,generation)
    ) WITHOUT ROWID''')
    # Databases created before fence_revision existed carry the high-water
    # mark in ``revision``; backfill the separate fence column.
    columns = {row[1] for row in db.execute('PRAGMA table_info(source_revision)')}
    if 'fence_revision' not in columns:
        db.execute('ALTER TABLE source_revision ADD COLUMN fence_revision INTEGER NOT NULL DEFAULT 0')
        db.execute('UPDATE source_revision SET fence_revision=revision WHERE fence_revision=0')
    db.execute('CREATE INDEX IF NOT EXISTS source_timeline ON source_revision(generation,entity)')
    db.execute('''CREATE TABLE IF NOT EXISTS import_omission(
        generation INTEGER NOT NULL REFERENCES import_commit(generation), entity TEXT NOT NULL,
        incoming INTEGER NOT NULL, current_revision INTEGER NOT NULL, reason TEXT NOT NULL,
        PRIMARY KEY(generation,entity)
    ) WITHOUT ROWID''')


def head(db):
    return db.execute('SELECT COALESCE(MAX(generation),0) FROM import_commit').fetchone()[0]


def generation(db, value=None):
    if value is None:
        return head(db)
    intake.integer(value, 'generation', 1)
    if not db.execute('SELECT 1 FROM import_commit WHERE generation=?', (value,)).fetchone():
        raise ServiceError(404, 'generation_missing', 'Published generation was not found')
    return value


def latest(db, number, include_tombstones=False):
    rows = db.execute('''SELECT r.* FROM source_revision r JOIN (
        SELECT entity,MAX(generation) AS generation FROM source_revision
        WHERE generation<=? GROUP BY entity
    ) AS picked USING(entity,generation) ORDER BY r.entity''', (number,)).fetchall()
    return {row['entity']: row for row in rows if include_tombstones or row['payload'] is not None}


def row_to_record(row):
    return dict(json.loads(row['payload']), id=row['entity'], source_revision=row['evidence_revision'], edition=row['edition'])


def flagged_keys(db):
    """Immutable ``(entity, batch edition, revision)`` originals found misprinted."""
    try:
        rows = db.execute('SELECT entity,edition,revision FROM misprint_original')
    except sqlite3.OperationalError:
        # The lottery tables are installed by workflow.configure; a projection-only
        # connection simply has no quarantined originals.
        return set()
    return {(row['entity'], row['edition'], row['revision']) for row in rows}


def view(db, number, scope=None, exclude_flagged=True):
    rows = latest(db, number)
    flagged = flagged_keys(db) if exclude_flagged else set()
    return [row_to_record(row) for row in rows.values()
            if (scope is None or row['scope'] == scope)
            and not (exclude_flagged and (row['entity'], row['edition'], row['revision']) in flagged)]


def ensure_head(db, data):
    expected = intake.integer(data.get('expected_generation'), 'expected_generation')
    if expected != head(db):
        raise ServiceError(409, 'head_moved', 'Reload the current publication generation')
    return expected


def append(db, edition, previous, restored, reason):
    number = previous + 1
    db.execute('INSERT INTO import_commit(generation,edition,from_generation,restored_from,reason) VALUES(?,?,?,?,?)',
               (number, edition, previous or None, restored, reason))
    return number


def write(db, number, entity, revision, payload, origin, evidence_revision=None, fence_revision=None):
    key = semantics.scope(json.loads(payload)) if payload is not None else None
    evidence = revision if evidence_revision is None else evidence_revision
    if fence_revision is None:
        fence_revision = max(revision, evidence)
    db.execute('''INSERT INTO source_revision
        (entity,generation,revision,evidence_revision,scope,payload,edition,fence_revision)
        VALUES(?,?,?,?,?,?,?,?)''',
               (entity, number, revision, evidence, key, payload, origin, fence_revision))


def project(db, data):
    previous = ensure_head(db, data)
    edition = intake.identifier(data.get('edition'), 'edition')
    item = intake.lookup(db, edition)
    if item['accepted'] == 0:
        raise ServiceError(409, 'no_usable_source', 'No usable entries in this edition')
    if db.execute('SELECT 1 FROM import_commit WHERE edition=?', (edition,)).fetchone():
        raise ServiceError(409, 'edition_already_projected', 'This edition already has a publication generation')
    number = append(db, edition, previous, None, 'source delivery')
    rows = latest(db, previous, include_tombstones=True)
    lines = db.execute('SELECT * FROM feed_line WHERE edition=? ORDER BY position', (edition,)).fetchall()
    changed = skipped = 0
    for row in lines:
        entity = row['entity']
        fallback = rows.get(entity)
        revision = fallback['revision'] if fallback is not None else 0
        fence = fallback['fence_revision'] if fallback is not None else revision
        if row['revision'] <= fence:
            why = 'duplicate_revision' if row['revision'] == fence and row['payload'] == fallback['payload'] else 'revision_fence'
            db.execute('INSERT INTO import_omission VALUES(?,?,?,?,?)', (number, entity, row['revision'], fence, why))
            skipped += 1
            continue
        write(db, number, entity, row['revision'], row['payload'], edition,
              fence_revision=max(fence, row['revision']))
        changed += 1
    if len(latest(db, number)) > 3200:
        raise ServiceError(422, 'source_scope_capacity', 'Partition the source catalog before publication')
    return {'generation': number, 'edition': edition, 'applied': changed, 'ignored': skipped}


def restore(db, data):
    previous = ensure_head(db, data)
    selected = generation(db, intake.integer(data.get('generation'), 'generation', 1))
    if selected >= previous:
        raise ServiceError(409, 'restore_target', 'Choose an earlier generation')
    reason = intake.text(data.get('reason'), 'reason')
    number = append(db, None, previous, selected, reason)
    before = latest(db, previous, include_tombstones=True)
    historical = latest(db, selected)
    count = 0
    for entity in sorted(before.keys() | historical.keys()):
        old = before.get(entity)
        target = historical.get(entity)
        body = target['payload'] if target is not None else None
        if target is not None:
            # Re-anchor the restored row to the batch and revision the entry had
            # in the selected version.  A verbatim reprint (same text, newer
            # batch/revision) must not leave the entity attributed to the
            # later batch once the old edition is restored.
            revision = target['revision']
            evidence_revision = target['evidence_revision']
            origin = target['edition']
            target_fence = target['fence_revision']
        else:
            # The selected snapshot has no active row (the entity was already
            # withdrawn there): carry the withdrawal/tombstone forward.
            revision = old['revision'] if old is not None else 0
            evidence_revision = old['evidence_revision'] if old is not None else None
            origin = old['edition'] if old is not None else None
            target_fence = old['fence_revision'] if old is not None else revision
        # The highest revision number ever observed stays the fence for late
        # old deliveries; attribution and the fence are deliberately separate.
        fence = max(
            old['fence_revision'] if old is not None else 0,
            target_fence or 0,
            revision or 0,
        )
        write(db, number, entity, revision, body, origin,
              evidence_revision=evidence_revision, fence_revision=fence)
        count += 1
    return {'generation': number, 'restored_from': selected, 'applied': count}


def omissions(db, data):
    selected = generation(db, data.get('generation'))
    rows = db.execute('SELECT entity,incoming,current_revision,reason FROM import_omission WHERE generation=? ORDER BY entity', (selected,)).fetchall()
    return {'generation': selected, 'omissions': [dict(row) for row in rows]}


def timeline(db, data):
    entity = intake.identifier(data.get('id'), 'id')
    after = intake.integer(data.get('after', 0), 'after')
    limit = intake.integer(data.get('limit', 20), 'limit', 1, 100)
    rows = db.execute('''SELECT * FROM source_revision WHERE entity=? AND generation>? ORDER BY generation LIMIT ?''',
                      (entity, after, limit + 1)).fetchall()
    events = [{'generation': item['generation'], 'edition': item['edition'], 'revision': item['revision'],
               'fence_revision': item['fence_revision'] if 'fence_revision' in item.keys() else item['revision'],
               'withdrawn': item['payload'] is None, 'scope': item['scope']} for item in rows[:limit]]
    return {'id': entity, 'events': events, 'next_after': events[-1]['generation'] if len(rows) > limit else None}


def coverage_by_edition(db, data):
    number = generation(db, data.get('generation'))
    scope = intake.identifier(data.get('scope'), 'scope')
    counts = {}
    current = view(db, number, scope)
    for row in current:
        key = row['edition']
        if key not in counts:
            counts[key] = {'edition': key, 'active_records': 0, 'source': intake.lookup(db, key)['source']}
        counts[key]['active_records'] += 1
    return {'scope': scope, 'generation': number, 'coverage': sorted(counts.values(), key=lambda row: row['edition'])}
