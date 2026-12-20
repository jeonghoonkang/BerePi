"""Load explicit directory aliases before accepting requests."""
import json
import logging
from pathlib import Path

DEFAULT = Path(__file__).with_name('symlinks.json')
EXAMPLE = Path(__file__).with_name('symlinks.example.json')


def load_links(root, config=None):
    file = config if config is not None else (DEFAULT if DEFAULT.exists() else EXAMPLE)
    try:
        data = json.loads(file.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise ValueError(f'{file} 설정을 읽을 수 없습니다. {error}') from error
    if not isinstance(data, dict) or not isinstance(data.get('symlinks'), list):
        raise ValueError(f'{file}에 symlinks 배열이 필요합니다.')

    links = {}
    seen = set()
    for index, entry in enumerate(data['symlinks'], 1):
        if not isinstance(entry, dict) or not all(
                isinstance(entry.get(key), str) and Path(entry[key]).is_absolute()
                and '..' not in Path(entry[key]).parts and '\0' not in entry[key]
                for key in ('link', 'target')):
            raise ValueError(f'{file} 항목 {index}의 link와 target은 절대 경로여야 합니다.')
        link, target = Path(entry['link']), Path(entry['target'])
        if link in seen:
            raise ValueError(f'{file}에 중복된 링크가 있습니다. {link}')
        seen.add(link)
        if not link.is_relative_to(root) or link == root:
            continue
        if root.is_relative_to(target):
            raise ValueError(f'{file}에서 시작 폴더나 그 상위 폴더를 대상으로 지정할 수 없습니다. {target}')
        try:
            if (link.parent.resolve(strict=True) == link.parent and link.is_symlink()
                    and link.resolve(strict=True) == target and target.is_dir()):
                links[link] = target
                continue
        except (OSError, RuntimeError):
            pass
        if file != EXAMPLE:
            logging.warning('사용할 수 없거나 대상이 다른 링크를 제외했습니다. %s → %s', link, target)
    return links
