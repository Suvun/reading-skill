"""Inspect a local reading shelf. Only move one explicitly chosen item at a time."""
import argparse
import hashlib
import json
import os
import re
from pathlib import Path
import sys
import unicodedata

STATES = ('01-正在阅读', '02-待读', '03-已读', '04-暂缓', '05-按需查阅')
BOOKS = {'.epub', '.pdf', '.azw3', '.mobi', '.txt', '.djvu', '.azw', '.kfx'}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def key(s):
    return unicodedata.normalize('NFC', s).casefold()


def name(s):
    require(s.strip() == s and s not in ('', '.', '..') and
            not any(c in '/\\:' or ord(c) < 32 for c in s) and
            not s.startswith('.'), '请提供单个书名或文件名')
    return s


def digest(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.digest()


def books(d):
    return sorted(f for f in d.iterdir() if not f.is_symlink() and f.is_file()
                  and f.suffix.lower() in BOOKS and not f.name.startswith('.'))


def scan(root):
    require(not root.is_symlink() and (root / '00-阅读书单.md').is_file(),
            '未找到有效书单，请核对书架或入口链接')
    shelf = []
    for state in STATES:
        folder = root / state
        require(not folder.is_symlink() and folder.is_dir(), '状态目录异常 ' + state)
        for d in sorted(folder.iterdir()):
            if d.name.startswith('.'):
                continue
            require(not d.is_symlink() and d.is_dir(), '状态目录下只能存放实体书夹 ' + d.name)
            shelf.append(d)
    return shelf


def transfer(src, dst, apply):
    require(not os.path.lexists(dst), '目标已存在，未覆盖')
    if not apply:
        return {'preview': [str(src), str(dst)]}
    require(src.stat().st_dev == dst.parent.stat().st_dev, '跨卷移动需另行复制核验')
    before = src.stat()
    src.rename(dst)
    require(os.path.samestat(before, dst.stat()) and
            not os.path.lexists(src), '移动后检查失败，请核对两端')
    return {'moved': str(dst)}


def run(a):
    root = a.root.expanduser().absolute()
    dirs = scan(root)
    if a.action == 'list':
        return [{'state': d.parent.name, 'title': d.name,
                 'files': [p.name for p in books(d)],
                 'note': (d / '阅读笔记.md').is_file()}
                for d in dirs if not a.title or key(a.title) in key(d.name)]
    title = name(a.title)
    matches = [d for d in dirs if key(d.name) == key(title)]
    require(len(matches) <= 1, '存在多个同名书夹，先核对作者和版本')
    target = root / a.state / title
    if a.action == 'move':
        require(matches, '未找到同名书夹')
        src = matches[0]
        if src.parent.name == a.state:
            return {'unchanged': str(src)}
        if a.state == STATES[0]:
            require(not any(d.parent.name == a.state for d in dirs), '已有在读书，请先确认切换安排')
            require(books(src) or (src / '阅读笔记.md').is_file(), '空目录不能作为在读书')
        return transfer(src, target, a.apply)

    # Only a named file directly in Downloads. No scans of unrelated documents.
    downloads = a.downloads.expanduser().absolute()
    src = downloads / name(a.filename)
    require(not downloads.is_symlink() and not src.is_symlink() and src.is_file()
            and src.suffix.lower() in BOOKS and src.stat().st_size, '请核对下载目录中的电子书原件')
    stem = key(src.stem)
    preview = (re.search(r'试读|試讀|样章|樣章|节选|節選', stem) or
               re.search(r'(?:^|[ _.(\[–—-])(?:sample|excerpt|preview)(?:[)\]]?$|[._–—-]| chapter\b)', stem))
    require(not preview,
            '试读或节选请放在 06-试读与获取入口')
    if matches:
        require(matches[0].parent.name == a.state, '已有同书书夹，请沿用当前状态')
        target = matches[0]
    else:
        require(a.state in STATES[1:], '请先归档，再正式开读')
        require(not os.path.lexists(target), '目标书夹冲突')
    for d in dirs:
        for f in books(d):
            if f.stat().st_size == src.stat().st_size and digest(f) == digest(src):
                return {'duplicate': str(f), 'source_kept': True}
    dst = target / src.name
    if a.apply and not matches:
        require(src.stat().st_dev == target.parent.stat().st_dev, '跨卷移动需另行复制核验')
        target.mkdir(mode=0o700)
    return transfer(src, dst, a.apply)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, default=Path.home() / 'Documents' / '阅读')
    p.add_argument('--downloads', type=Path, default=Path.home() / 'Downloads')
    sub = p.add_subparsers(dest='action', required=True)
    sub.add_parser('list').add_argument('title', nargs='?')
    for action in ('move', 'import'):
        cmd = sub.add_parser(action)
        cmd.add_argument('title')
        cmd.add_argument('state', choices=STATES)
        if action == 'import':
            cmd.add_argument('filename')
        cmd.add_argument('--apply', action='store_true')
    try:
        print(json.dumps(run(p.parse_args()), ensure_ascii=False))
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))


if __name__ == '__main__':
    main()

