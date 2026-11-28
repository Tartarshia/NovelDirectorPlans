"""Maintain the source-free Wenjian plan and its local reading checkpoint."""
import argparse
import datetime as dt
import json
import re
import subprocess
import zipfile
from pathlib import Path

from index_wenjian import BOOK_ID, SOURCE_SHA, digest, hash_file, index_epub, read_json, write_json

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'books' / BOOK_ID
KINDS = {'narration', 'spoken', 'inner', 'telepathy', 'written', 'author_note'}


def require(ok, problem):
    if not ok:
        raise ValueError(problem)


def validate_chapter(chapter, plan, receipt, original=None):
    cid = chapter['id']
    count = chapter['paragraph_count']
    require(plan['chapter_id'] == receipt['chapter_id'] == cid, cid + ': mismatched IDs')
    require(receipt['source_sha256'] == SOURCE_SHA and
            receipt['chapter_sha256'] == chapter['text_sha256'] and
            receipt['paragraph_count'] == count, cid + ': incorrect receipt fingerprint')
    elapsed = (dt.datetime.fromisoformat(receipt['finished_at_utc']) -
               dt.datetime.fromisoformat(receipt['started_at_utc'])).total_seconds()
    require(elapsed > 0 and round(elapsed, 3) == receipt['elapsed_seconds'],
            cid + ': invalid reading time')
    next_paragraph = 1
    for scene in plan['scenes']:
        require(next_paragraph == scene['paragraph_start'] <= scene['paragraph_end'] <= count,
                cid + ': scene range has a gap, overlap or invalid end')
        require(all(scene[k].strip() for k in ('viewpoint', 'intent', 'turn', 'pacing', 'reveal')),
                cid + ': incomplete scene')
        next_paragraph = scene['paragraph_end'] + 1
    require(next_paragraph == count + 1, cid + ': scene coverage incomplete')
    require(plan['characters'] and all(all(row[k].strip() for k in
            ('name', 'presence', 'knowledge', 'change')) for row in plan['characters']),
            cid + ': missing character state')
    require(plan['evidence'], cid + ': missing evidence')
    for ev in plan['evidence']:
        match = re.fullmatch(cid + r':p(\d{4})', ev['reference'])
        require(match and 1 <= int(match[1]) <= count, cid + ': invalid reference')
        require(ev['kind'] in KINDS and ev['status'] in {'confirmed', 'pending'}
                and all(ev[k].strip() for k in ('attribution', 'reading', 'note')),
                cid + ': incomplete attribution')
        require(re.fullmatch(r'[a-f0-9]{64}', ev['paragraph_sha256']),
                cid + ': missing local evidence fingerprint')
        if original:
            paragraph = original[int(match[1]) - 1]
            require(ev['paragraph_sha256'] == digest(paragraph.encode()), ev['reference'])
            if 'locator' in ev:
                require(ev['locator'] in paragraph, ev['reference'] + ': missing locator')


def get_chapter(local, entry):
    original = read_json(local / 'source-chapters' / (entry['id'] + '.json'))['paragraphs']
    serialized = json.dumps(original, ensure_ascii=False, separators=(',', ':')).encode()
    require(len(original) == entry['paragraph_count'] and digest(serialized) == entry['text_sha256'],
            entry['id'] + ': original paragraphs changed')
    return original


def check_references(data, entries, through):
    available = {e['id']: e['paragraph_count'] for e in entries[:through]}
    for path in data.rglob('*'):
        if path.is_file() and path.suffix in {'.md', '.json'}:
            for cid, p in re.findall(r'\b([cx]\d{3,4}):p(\d{4})\b', path.read_text(encoding='utf-8')):
                require(1 <= int(p) <= available.get(cid, 0), f'{path.name}: {cid}:p{p}')


def committed_prefix(entries, landed, data):
    tracked = subprocess.check_output(['git', '-C', str(ROOT), 'ls-tree', '-r',
                                       '--name-only', 'HEAD', '--', data.relative_to(ROOT).as_posix()],
                                      text=True).splitlines()
    present = set(tracked)
    prefix = data.relative_to(ROOT).as_posix()
    done = []
    for entry in entries[:landed]:
        cid = entry['id']
        if not all(f'{prefix}/{folder}/{cid}.json' in present
                   for folder in ('chapter_direction', 'reading_receipts')):
            break
        done.append(cid)
    return done


def checkpoint(local, catalog, landed, data):
    entries = catalog['chapters']
    committed = committed_prefix(entries, landed, data)
    state = {
        'source_sha256': SOURCE_SHA,
        'landed_count': landed,
        'last_landed': entries[landed - 1]['id'] if landed else None,
        'committed_count': len(committed),
        'last_committed': committed[-1] if committed else None,
        'next_unread': entries[landed]['id'] if landed < len(entries) else None,
    }
    write_json(local / 'progress.json', state)
    return state


def settle(local, cid):
    catalog = read_json(local / 'catalog.json')
    require(catalog['source_sha256'] == SOURCE_SHA, 'Incorrect local catalog edition')
    previous = read_json(local / 'progress.json') if (local / 'progress.json').exists() else None
    if previous:
        require(previous['source_sha256'] == SOURCE_SHA, 'Incorrect checkpoint edition')
    landed = previous['landed_count'] if previous else 0
    entry = catalog['chapters'][landed]
    require(entry['id'] == cid, f'Expected next chapter {entry["id"]}, received {cid}')
    plan_path = DATA / 'chapter_direction' / (cid + '.json')
    plan = read_json(plan_path)
    original = get_chapter(local, entry)
    for ev in plan['evidence']:
        n = int(ev['reference'].split(':p')[1])
        require(1 <= n <= len(original), ev['reference'])
        ev['paragraph_sha256'] = digest(original[n - 1].encode())
    start, end = [(local / 'read-timing' / f'{cid}.{suffix}').read_text(encoding='utf-8').strip()
                  for suffix in ('start', 'end')]
    receipt = {'chapter_id': cid, 'source_sha256': SOURCE_SHA, 'chapter_sha256': entry['text_sha256'],
               'paragraph_count': len(original), 'started_at_utc': start, 'finished_at_utc': end,
               'elapsed_seconds': round((dt.datetime.fromisoformat(end) -
                                         dt.datetime.fromisoformat(start)).total_seconds(), 3),
               'method': 'numbered_full_text_close_read'}
    receipt_path = DATA / 'reading_receipts' / (cid + '.json')
    write_json(plan_path, plan)
    write_json(receipt_path, receipt)
    validate_chapter(entry, read_json(plan_path), read_json(receipt_path), original)
    return checkpoint(local, catalog, landed + 1, DATA)


def recover(local):
    catalog = read_json(local / 'catalog.json')
    landed = 0
    for entry in catalog['chapters']:
        cid = entry['id']
        plan = DATA / 'chapter_direction' / (cid + '.json')
        receipt = DATA / 'reading_receipts' / (cid + '.json')
        if not (plan.exists() and receipt.exists()):
            break
        validate_chapter(entry, read_json(plan), read_json(receipt), get_chapter(local, entry))
        landed += 1
    return checkpoint(local, catalog, landed, DATA)


def package_files(data):
    allowed = {'README.md', 'WORKFLOW.md', 'wiki.md', 'evidence-index.json', 'progress.json',
               'full-book-director-guide.md', 'source-issues.md'}
    allowed_folders = {'chapter_direction', 'reading_receipts', 'characters', 'volumes', 'reviews', 'batches'}
    files = sorted(path for path in data.rglob('*') if path.is_file() and path.name != 'manifest.json')
    for path in files:
        rel = path.relative_to(data)
        require(rel.as_posix() in allowed or (len(rel.parts) == 2 and
                rel.parts[0] in allowed_folders and path.suffix in {'.json', '.md'}),
                f'Unexpected package file: {rel}')
        require(not re.search(r'(?i)([a-z]:[\\/]|/Users/|/home/|gh[pousr]_[A-Za-z0-9]{20,}|'
                              r'sk-[A-Za-z0-9_-]{20,}|BEGIN .*PRIVATE KEY)',
                              path.read_text(encoding='utf-8')), f'Local path or secret in {rel}')
    return {p.relative_to(data).as_posix(): hash_file(p) for p in files}


def validate(data=DATA, local=None, verify_manifest=True):
    catalog = read_json(data / 'evidence-index.json')
    progress = read_json(data / 'progress.json')
    entries = catalog['chapters']
    landed = progress['landed_count']
    ids = [e['id'] for e in entries]
    require(catalog['book_id'] == BOOK_ID and catalog['source_sha256'] == SOURCE_SHA, 'Wrong book')
    if local:
        require(catalog == read_json(local / 'catalog.json'), 'Published catalog differs from local edition')
    require(ids == [f'c{n:04}' for n in range(1, 762)] + ['x001', 'x002', 'x003'],
            'Unexpected index sequence')
    require(0 <= landed <= len(ids) and progress['last_landed'] == (ids[landed - 1] if landed else None)
            and progress['next_unread'] == (ids[landed] if landed < len(ids) else None),
            'Inconsistent progress')
    for folder in ('chapter_direction', 'reading_receipts'):
        require({p.stem for p in (data / folder).glob('*.json')} == set(ids[:landed]),
                f'{folder}: chapter coverage mismatch')
    for entry in entries[:landed]:
        file = entry['id'] + '.json'
        validate_chapter(entry, read_json(data / 'chapter_direction' / file),
                         read_json(data / 'reading_receipts' / file),
                         get_chapter(local, entry) if local else None)
    check_references(data, entries, landed)
    files = package_files(data)
    if verify_manifest:
        manifest = read_json(data / 'manifest.json')
        require(manifest['book_id'] == BOOK_ID and manifest['source_sha256'] == SOURCE_SHA
                and manifest['files'] == files and manifest['source_included'] is False,
                'Wenjian manifest mismatch')
    return {'book_id': BOOK_ID, 'chapter_count': len(entries), 'landed': landed,
            'next_unread': progress['next_unread'], 'evidence_checked_against_local_text': bool(local),
            'files': len(files)}


def export(local, data=DATA):
    state = read_json(local / 'progress.json')
    catalog = read_json(local / 'catalog.json')
    write_json(data / 'evidence-index.json', catalog)
    write_json(data / 'progress.json', {k: state[k] for k in ('source_sha256', 'landed_count',
                                                             'last_landed', 'next_unread')})
    validate(data, local, verify_manifest=False)
    files = package_files(data)
    package_text = '\n'.join((data / name).read_text(encoding='utf-8') for name in files)
    for entry in catalog['chapters'][:state['landed_count']]:
        for p in get_chapter(local, entry):
            require(len(p) < 100 or p not in package_text, 'Long verbatim paragraph in package')
    write_json(data / 'manifest.json', {'schema_version': 1, 'book_id': BOOK_ID, 'source_sha256': SOURCE_SHA,
                                        'source_included': False, 'files': files})
    return validate(data, local)


def archive():
    result = validate()
    manifest = read_json(DATA / 'manifest.json')
    target = ROOT / 'dist' / f'{BOOK_ID}-{result["landed"]:04}.zip'
    target.parent.mkdir(exist_ok=True)
    members = dict(manifest['files'])
    members['manifest.json'] = hash_file(DATA / 'manifest.json')
    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as out:
        for name in sorted(members):
            out.write(DATA / name, name)
    with zipfile.ZipFile(target) as book:
        require(set(book.namelist()) == set(members) and book.testzip() is None, 'Archive membership')
        for name, sha in members.items():
            require(digest(book.read(name)) == sha, f'Archive hash mismatch: {name}')
    return {'archive': target.name, 'sha256': hash_file(target), 'files': len(members)}


def audit_source(local, epub):
    catalog, originals = index_epub(epub)
    require(catalog == read_json(local / 'catalog.json'), 'Rebuilt EPUB catalog differs from local index')
    indexed = {path.stem for path in (local / 'source-chapters').glob('*.json')}
    require(indexed == {entry['id'] for entry in catalog['chapters']}, 'Local source inventory mismatch')
    for entry, chapter in zip(catalog['chapters'], originals, strict=True):
        require(get_chapter(local, entry) == chapter['paragraphs'], entry['id'] + ': EPUB text mismatch')
    status = validate(local=local)
    return {**status, 'spine_entries': catalog['spine_count'],
            'indexed_paragraphs': sum(entry['paragraph_count'] for entry in catalog['chapters']),
            'landed_paragraphs': sum(entry['paragraph_count']
                                     for entry in catalog['chapters'][:status['landed']])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['settle', 'recover', 'audit'])
    parser.add_argument('local', type=Path)
    parser.add_argument('--chapter')
    parser.add_argument('--epub', type=Path)
    args = parser.parse_args()
    local = args.local.resolve()
    if local.is_relative_to(ROOT):
        parser.error('The local reading checkpoint must stay outside this repository')
    if args.command == 'settle' and not args.chapter:
        parser.error('settle requires --chapter')
    if args.command == 'audit' and not args.epub:
        parser.error('audit requires --epub')
    if args.command == 'settle':
        result = settle(local, args.chapter)
    elif args.command == 'recover':
        result = recover(local)
    else:
        result = audit_source(local, args.epub)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
