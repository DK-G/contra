"""Read field ledgers. Only --write updates the local survey directory."""
import argparse
import datetime
from pathlib import Path
import re
from collections import Counter

TOOLS = ('byserendipity', 'bybridge', 'byrepo')
LABELS = ('効いた', '効かなかった')


def summarize(folder):
    counts = {}
    outcomes = {}
    for name in ('exshogi', 'metagmo', 'haibit', 'youtube', 'seihai', 'llm-evolve'):
        # Three historical EX-shogi results were adjudicated in quality_eval §6.
        cases = {'D-012': 0, 'Q-019': 1, 'D-014': 1} if name == 'exshogi' else {}
        rows = 0
        for line in (folder / (name + '.md')).read_text(encoding='utf-8-sig').splitlines():
            if not re.match(r'^\|\s*20\d\d-', line):
                continue
            rows += 1
            if not line.rstrip().endswith('|'):
                raise ValueError(f'{name}: missing final delimiter {line[:50]}')
            cells = [x.strip() for x in line.rstrip().split('|')]
            status = cells[-2].strip('*')
            result = next((i for i, label in enumerate(LABELS) if status.startswith(label)), None)
            if name == 'llm-evolve':
                if len(cells) != 10:
                    raise ValueError(f'check columns: {line[:50]}')
                match = re.search(r'H-\d+', cells[-3])
                if not match or not cells[-3].startswith(('渡した', '渡った', 'はい')):
                    if result is not None:
                        raise ValueError(f'missing hypothesis: {status}')
                    continue
                key = match.group()
                tools = [t for t in TOOLS if t in cells[2]]
                if len(tools) != 1:
                    raise ValueError(f'check tool: {cells[2]}')
                tool = tools[0]
                old, hit = outcomes.get(key, (tool, False))
                if old != tool:
                    raise ValueError(f'check attribution: {key}')
                outcomes[key] = tool, hit or cells[5].startswith('当たり')
            elif result is not None:
                match = re.search(r'\b[DQ]-\d+', cells[-3] + ' ' + status)
                key = match.group() if match else line
            if result is not None:
                if key in cases and cases[key] != result:
                    raise ValueError(f'conflicting result: {key}')
                cases[key] = result
        if not rows:
            raise ValueError(f'empty ledger: {name}')
        counts[name] = Counter(cases.values())
    return counts, outcomes, cases


def render(folder):
    counts, outcomes, cases = summarize(folder)
    lines = [f'# Contra 実地集計 {datetime.date.today()}', '',
             '判定済みだけを分母にする。未判定・判別不能・見送りは除外。EX将棋の旧判定3件は quality_eval §6 から引き継ぐ。',
             '', '|テーマ|効いた|効かなかった|成功率|', '|---|---:|---:|---:|']
    for name, c in counts.items():
        rate = f'{c[0]/sum(c.values()):.1%}' if c else '—'
        lines.append(f'|{name}|{c[0]}|{c[1]}|{rate}|')
    lines += ['', '## llm-evolve', '', '渡した仮説を H 番号でまとめ、いずれかの行に「当たり」があれば1件。read_works は補助。',
              '', '|道具|渡した|当たり|効いた|効かなかった|未判定|', '|---|---:|---:|---:|---:|---:|']
    for tool in TOOLS:
        ids = [k for k, v in outcomes.items() if v[0] == tool]
        hits = sum(outcomes[k][1] for k in ids)
        c = Counter(cases.get(k) for k in ids)
        lines.append(f'|{tool}|{len(ids)}|{hits}|{c[0]}|{c[1]}|{c[None]}|')
    lines += ['', '未判定の仮説 ' + (', '.join(sorted(set(outcomes)-set(cases))) or 'なし')]
    return '\n'.join(lines) + '\n'


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    root = Path('D:/dev/agents/reports/contra-survey')
    report = render(root)
    if args.write:
        target = root / 'weekly-results.md'
        temp = target.with_suffix('.md.tmp')
        temp.write_text(report, encoding='utf-8')
        temp.replace(target)
    print(report)
