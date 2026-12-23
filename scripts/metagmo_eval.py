"""Compare two complete 14-day windows on a pre-registered page cohort."""
import datetime
import sqlite3
from pathlib import Path


def measure(connection, start, pages):
    datetime.date.fromisoformat(start)
    pages = sorted(set(pages))
    if not pages or any(not p for p in pages):
        raise ValueError('Specify the pre-registered page IDs')
    sql = Path(__file__).with_name('metagmo_votes.sql').read_text(encoding='utf-8-sig')
    sql = sql.replace('WITH RECURSIVE days', 'WITH RECURSIVE cohort(entity_id) AS (VALUES '
                      + ','.join(f'(:p{i})' for i in range(len(pages))) + '), days')
    params = {f'p{i}': p for i, p in enumerate(pages)}
    return connection.execute(sql, dict(params, start=start)).fetchall()


def verdict(rows):
    if [r[0] for r in rows] != list(range(-14, 14)):
        raise ValueError('Expected 28 ordered days')
    pairs = [(a[4], b[4]) for a, b in zip(rows[:14], rows[14:])]
    if any(x is None or y is None for x, y in pairs):
        return '判別不能'
    def rate(window):
        return sum(r[3] for r in window) / sum(r[2] for r in window)
    wins = sum(y > x for x, y in pairs)
    losses = sum(y < x for x, y in pairs)
    if wins >= 11 and rate(rows[14:]) > rate(rows[:14]):
        return '改善候補'
    if losses >= 11 and rate(rows[14:]) < rate(rows[:14]):
        return '悪化候補'
    return '判別不能'


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('database', type=Path)
    parser.add_argument('start')
    parser.add_argument('pages', nargs='+')
    args = parser.parse_args()
    db = sqlite3.connect(args.database.resolve().as_uri() + '?mode=ro', uri=True)
    data = measure(db, args.start, args.pages)
    for row in data:
        print(*row)
    print(verdict(data))
