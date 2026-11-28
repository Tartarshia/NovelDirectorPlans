"""Index the local Wenjian EPUB, keeping the numbered text outside this repository."""
import argparse
import hashlib
import json
import posixpath
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

BOOK_ID = 'shixiong-wenjian'
SOURCE_SHA = 'e52e3be3ab25a586f4e2bd252b0fd1b8d476aa26f2dfcbf785aaf98a0540cf27'
NS = {
    'c': 'urn:oasis:names:tc:opendocument:xmlns:container',
    'opf': 'http://www.idpf.org/2007/opf',
    'ncx': 'http://www.daisy.org/z3986/2005/ncx/',
    'dc': 'http://purl.org/dc/elements/1.1/',
    'x': 'http://www.w3.org/1999/xhtml',
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def hash_file(path):
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_bytes((json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))
    tmp.replace(path)


def joined(base, href):
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), href))


def normalize(node):
    parts = [node.text or '']
    for child in node:
        parts.append('\n' if child.tag == '{' + NS['x'] + '}br' else normalize(child))
        parts.append(child.tail or '')
    return re.sub(r'[^\S\n]+', ' ', ''.join(parts))


def paragraph_rows(body, tags):
    return [
        text for element in body.iter()
        if element.tag.rsplit('}', 1)[-1] in tags
        if (text := '\n'.join(line.strip() for line in normalize(element).split('\n')).strip())
    ]


def index_epub(source):
    source_sha = hash_file(source)
    if source_sha != SOURCE_SHA:
        raise ValueError(f'Unexpected EPUB SHA-256: {source_sha}')
    with zipfile.ZipFile(source) as epub:
        if corrupt := epub.testzip():
            raise ValueError(f'EPUB CRC check failed: {corrupt}')
        container = ET.fromstring(epub.read('META-INF/container.xml'))
        opf = container.find('.//c:rootfile', NS).get('full-path')
        package = ET.fromstring(epub.read(opf))
        metadata = package.find('opf:metadata', NS)
        edition = {
            key: metadata.findtext('dc:' + key, namespaces=NS)
            for key in ('title', 'creator', 'publisher', 'language')
        }
        edition['identifiers'] = [e.text for e in metadata.findall('dc:identifier', NS)]
        edition['metadata_dates'] = [e.text for e in metadata.findall('dc:date', NS)]
        manifest = {e.get('id'): joined(opf, e.get('href'))
                    for e in package.findall('opf:manifest/opf:item', NS)}
        spine = package.find('opf:spine', NS)
        hrefs = [manifest[e.get('idref')] for e in spine]
        toc_path = manifest[spine.get('toc')]
        toc = ET.fromstring(epub.read(toc_path))
        toc_rows = [
            (joined(toc_path, node.find('ncx:content', NS).get('src')),
             node.findtext('ncx:navLabel/ncx:text', namespaces=NS))
            for node in toc.findall('ncx:navMap/ncx:navPoint', NS)
        ]
        if (len(hrefs) != 767 or hrefs[1:] != [href for href, _ in toc_rows]
                or any(len(node.findall('.//ncx:navPoint', NS)) for node in toc.findall('ncx:navMap/ncx:navPoint', NS))
                or set(hrefs) != {name for name in epub.namelist() if name.endswith('.xhtml')}):
            raise ValueError('Unexpected EPUB reading order or navigation structure')
        entries = []
        chapters = []
        front_matter = []
        titles = dict(toc_rows)
        for position, href in enumerate(hrefs, 1):
            body = ET.fromstring(epub.read(href)).find('x:body', NS)
            title = titles.get(href, '封面')
            if position <= 3:
                paragraphs = paragraph_rows(body, {'h2', 'h3', 'p'})
                front_matter.append({'id': f'f{position:02}', 'title': title, 'href': href,
                                     'paragraph_count': len(paragraphs)})
                continue
            section = 'main' if position <= 764 else 'extra'
            number = position - (3 if section == 'main' else 764)
            expected = f'Text/{"chapter" if section == "main" else "fanwai"}_{number}.xhtml'
            headings = paragraph_rows(body, {'h2'})
            if not href.endswith('/' + expected) or len(headings) != 1:
                raise ValueError(f'Unexpected chapter structure: {href}')
            heading = ' '.join(headings[0].split())
            if heading.split(' ', 1)[0] != title.split(' ', 1)[0]:
                raise ValueError(f'Navigation/heading number mismatch: {href}')
            cid = f'c{number:04}' if section == 'main' else f'x{number:03}'
            paragraphs = paragraph_rows(body, {'p'})
            if not paragraphs:
                raise ValueError(f'Empty chapter: {cid}')
            text_sha = digest(json.dumps(paragraphs, ensure_ascii=False, separators=(',', ':')).encode())
            entry = {'id': cid, 'title': title, 'kind': section, 'spine_position': position,
                     'href': href, 'text_sha256': text_sha, 'paragraph_count': len(paragraphs),
                     'character_count': sum(map(len, paragraphs))}
            if heading != title:
                entry['xhtml_heading'] = heading
            entries.append(entry)
            chapters.append({**entry, 'paragraphs': paragraphs})
    catalog = {'schema_version': 1, 'book_id': BOOK_ID, 'source_sha256': source_sha,
               'edition': edition, 'spine_count': len(hrefs), 'toc_count': len(toc_rows),
               'has_formal_volumes': False, 'front_matter': front_matter, 'chapters': entries}
    return catalog, chapters


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('epub', type=Path)
    parser.add_argument('local_output', type=Path)
    args = parser.parse_args()
    local = args.local_output.resolve()
    if local.is_relative_to(Path(__file__).resolve().parents[1]):
        parser.error('The numbered text belongs outside the publishing repository')
    catalog, chapters = index_epub(args.epub)
    write_json(local / 'catalog.json', catalog)
    for chapter in chapters:
        write_json(local / 'source-chapters' / (chapter['id'] + '.json'), chapter)
    print(json.dumps({'chapters': len(chapters), 'spine': catalog['spine_count'],
                      'source_sha256': catalog['source_sha256']}))


if __name__ == '__main__':
    main()
