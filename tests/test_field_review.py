import sqlite3
import pytest
from scripts.metagmo_eval import measure, verdict
from scripts.field_results import summarize


def test_votes():
    db = sqlite3.connect(':memory:')
    db.executescript("""
    CREATE TABLE page_views(day,visitor,entity_id);
    CREATE TABLE votes(tag_id,created_at,is_bot,import_id);
    CREATE TABLE tags(id,entity_id);
    INSERT INTO tags VALUES(1,'a'),(2,'b');
    INSERT INTO page_views VALUES('2026-12-15','x','a'),('2026-12-15','x','b');
    INSERT INTO votes VALUES(1,'2026-12-14T15:00:00Z',0,NULL),
    (1,'2026-12-15',1,NULL),(1,'2026-12-15',0,7),(2,'2026-12-15',0,NULL);
    """)
    rows = measure(db, '2026-12-15', ['a'])
    assert rows[14] == (0,'2026-12-15',1,1,100.0)
    assert verdict(rows) == '判別不能'
    rows = [(i,'',100,int(i >= 3),int(i >= 3)) for i in range(-14,14)]
    assert verdict(rows) == '改善候補'
    rows[17] = (3,'',100,0,0)
    assert verdict(rows) == '判別不能'


def test_ledger(tmp_path):
    for name in ('exshogi','metagmo','haibit','youtube','seihai'):
        (tmp_path / (name+'.md')).write_text('| 2026-12-15 | 試した | |',encoding='utf8')
    p = tmp_path / 'llm-evolve.md'
    line = '| 2026-12-15 | byrepo | x | x | 当たり | x | 渡した（H-041） | 効いた |\n'
    p.write_text(line*2,encoding='utf8')
    counts, outcomes, cases = summarize(tmp_path)
    assert cases == {'H-041':0} and outcomes['H-041'] == ('byrepo', True)
    p.write_text(line+line.replace('効いた','効かなかった'),encoding='utf8')
    with pytest.raises(ValueError, match='conflicting'):
        summarize(tmp_path)
