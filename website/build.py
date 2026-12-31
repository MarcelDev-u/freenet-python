"""Generate the website from the SDK documentation and PyPI release."""
import argparse
import html
import re
import tomllib
from html.parser import HTMLParser
from pathlib import Path

from markdown_it import MarkdownIt

ROOT = Path(__file__).resolve().parent
REPO = 'https://github.com/MarcelDev-u/freenet-python'
GROUPS = {
    'Client': 'start guides subscriptions streaming node browser json bincode',
    'Contracts': 'wasm single-file static embedded pocketpy imports related '
                 'contract-host models components typed',
    'Delegates': 'delegates delegate-host manifest',
    'Rust and native': 'compatibility hybrid native-hooks native '
                       'native-requests native-responses errors',
    'Testing': 'network memory',
    'Releases': 'upgrade',
}
NODE = '''## Start a node

Install [Freenet Core](https://github.com/freenet/freenet-core).
Run `freenet network` to join the network, or `freenet local` for a
private test node. Keep it running in a separate terminal.
`Client()` connects to port 7509 on your computer.

'''


def arrange(docs):
    """Put the first steps first and move reference text to other pages."""
    intro, *parts = re.split(r'^(?=## )', docs['start'], flags=re.M)
    parts = {part.partition('\n')[0][3:]: part for part in parts}
    guide = parts.pop('Guides in the source distribution')
    table, marker, key = guide.partition('If you have the code hash')
    if not marker:
        raise ValueError('Cannot find the contract key text in start.md')
    upgrades = [parts.pop(name) for name in list(parts)
                if name.startswith('Upgrade ')]
    steps = [
        intro.replace('# Freenet Python SDK', '# Getting started', 1),
        parts.pop('Install'),
        NODE,
        parts.pop('Read a contract'),
        parts.pop('Wait for an update'),
        parts.pop('Publish and update'),
        '## Use a complete key\n\n' + marker + key,
    ]
    docs['start'] = ''.join(steps + list(parts.values()))
    docs['guides'] = '# Find a guide by task\n' + table.partition('\n')[2]
    docs['upgrade'] = '# Upgrade notes\n\n' + ''.join(upgrades)


def render(md, name, docs, version):
    """Render one guide with site links and a section list."""
    sections = []

    def link(match):
        href = html.unescape(match[1])
        path, _, part = href.partition('#')
        guide = path.removeprefix('docs/').removesuffix('.md')
        if path.startswith('../tests/'):
            href = f'{REPO}/blob/v{version}/' + href.removeprefix('../')
        elif not path or guide in docs:
            guide = guide or name
            href = f'#{guide}-{part}' if part else f'#doc-{guide}'
        target = ''
        if href.startswith(('https://', 'http://')):
            target = 'target="_blank" rel="noopener noreferrer" '
        return f'{target}href="{html.escape(href)}"'

    def heading(match):
        level, content = match.groups()
        text = html.unescape(re.sub('<[^>]*>', '', content))
        slug = re.sub(r'[^\w -]', '', text).lower().replace(' ', '-')
        if level == '2':
            sections.append(
                f'<a href="#{name}-{slug}">{html.escape(text)}</a>')
        return f'<h{level} id="{name}-{slug}">{content}</h{level}>'

    doc = re.sub(r'`docs/([\w-]+)\.md`', r'[\1](docs/\1.md)', docs[name])
    body = re.sub(r'href="([^"]*)"', link, md.render(doc))
    body = re.sub(r'<h([1-6])>(.*?)</h\1>', heading, body)
    if len(sections) > 3:
        menu = ('<details class="sections"><summary>On this page</summary>'
                + ''.join(sections) + '</details>')
        body = body.replace('</h1>', '</h1>' + menu, 1)
    return f'<article hidden id="doc-{name}">{body}</article>'


def guides(source, version):
    md = MarkdownIt('commonmark', {'html': False}).enable('table')
    md.disable('image')
    docs = {p.stem: p.read_text(encoding='utf-8')
            for p in (source / 'docs').glob('*.md')}
    docs['start'] = (source / 'README.md').read_text(encoding='utf-8')
    arrange(docs)
    groups = GROUPS.copy()
    extra = sorted(set(docs) - set(' '.join(groups.values()).split()))
    if extra:
        groups['More guides'] = ' '.join(extra)
    names = ' '.join(groups.values()).split()
    if sorted(names) != sorted(docs):
        raise ValueError(f'Check GROUPS: {sorted(set(names) ^ set(docs))}')
    nav = []
    for group, members in groups.items():
        nav.append(f'<section><h2>{group}</h2>')
        for name in members.split():
            title = html.escape(docs[name].splitlines()[0].lstrip('# '))
            nav.append(f'<a href="#doc-{name}">{title}</a>')
        nav.append('</section>')
    articles = [render(md, name, docs, version) for name in names]
    return ''.join(nav), ''.join(articles)


class Links(HTMLParser):
    """Collect the IDs and links in a page."""

    def __init__(self):
        super().__init__()
        self.ids = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key == 'id':
                self.ids.append(value)
            elif key in ('href', 'src'):
                self.links.append(value or '')


def check(page, files):
    """Reject duplicate IDs and links that have no target in the site."""
    found = Links()
    found.feed(page)
    found.close()
    ids = set(found.ids)
    errors = {f'duplicate ID {i}' for i in ids if found.ids.count(i) > 1}
    for link in found.links:
        if link.startswith(('https://', 'http://')):
            continue
        if link.startswith('#'):
            valid = link[1:] in ids
        else:
            valid = link in files
        if not valid:
            errors.add(f'broken link {link!r}')
    if errors:
        raise ValueError('Check the page:\n' + '\n'.join(sorted(errors)))


def build(source, tag=None):
    """Use only the release data and local templates."""
    project = tomllib.loads((source / 'pyproject.toml').read_text())['project']
    version = project['version']
    if project['name'] != 'freenet' or not re.fullmatch(
            r'[0-9][.a-z0-9]*', version):
        raise ValueError('Check the package name and version')
    if tag is not None and tag != 'v' + version:
        raise ValueError('The tag does not match the SDK version')
    nav, articles = guides(source, version)
    files = {name: (source / name).read_bytes() for name in (
        'LICENSE', 'THIRD_PARTY_NOTICES.md', 'CONTRIBUTING.md', 'SECURITY.md')}
    for name in ('app.js', 'style.css'):
        files[name] = (ROOT / name).read_bytes()
    page = (ROOT / 'index.html').read_text(encoding='utf-8')
    values = dict(VERSION=version, NAV=nav, ARTICLES=articles,
                  PYTHON=html.escape(project['requires-python']))
    page = re.sub(r'@@([A-Z]+)@@', lambda m: values[m[1]], page)
    check(page, files)
    files['index.html'] = page.encode()
    return files


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, default=ROOT.parent)
    parser.add_argument('--tag')
    args = parser.parse_args()
    output = ROOT.parent / 'build' / 'pages'
    files = build(args.source, args.tag)
    output.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (output / name).write_bytes(data)
    print(f'Built {len(files)} files in {output}')
