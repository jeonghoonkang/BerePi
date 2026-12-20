"""Portable, path-free photo-size statistics and a live managed-space estimate."""
from bisect import bisect_right
from pathlib import Path
import shutil

from library import IMAGE_EXTENSIONS, atomic_json, now, read_json

MIB = 1024 ** 2
LIMITS = (1, 2, 5, 10, 20, 50)
BOUNDS = tuple(n * MIB for n in LIMITS)
FORMAT = 'photo-browser-size-v1'


class PhotoSizes:
    def __init__(self):
        self.counts = [0] * (len(BOUNDS) + 1)
        self.total = self.maximum = 0

    def add(self, path, size):
        if size and size > 0 and path.suffix.lower() in IMAGE_EXTENSIONS and not path.name.startswith('._'):
            self.counts[bisect_right(BOUNDS, size)] += 1
            self.total += size
            self.maximum = max(size, self.maximum)

    def profile(self, basis):
        if not self.total:
            return None
        return normalize(dict(format=FORMAT, basis=basis, measured_at=now(), total_bytes=self.total,
                              max_bytes=self.maximum, counts=self.counts))


def normalize(value):
    """Validate imports and derive every displayed statistic from aggregate values."""
    if not isinstance(value, dict) or value.get('format') != FORMAT:
        raise ValueError('사진 크기 통계 파일 형식이 올바르지 않습니다.')
    counts, total, maximum = (value.get(k) for k in ('counts', 'total_bytes', 'max_bytes'))
    if (not isinstance(counts, list) or len(counts) != len(BOUNDS) + 1 or
            any(type(n) is not int or n < 0 or n > 10**15 for n in counts) or
            not sum(counts) or type(total) is not int or type(maximum) is not int or
            not 0 < maximum <= total <= min(maximum * sum(counts), 10**24) or
            value.get('basis') not in ('managed', 'sources')):
        raise ValueError('잘못된 사진 크기 통계입니다.')
    from datetime import datetime
    stamp = datetime.fromisoformat(str(value.get('measured_at'))).isoformat()
    n = sum(counts)
    low = (1, *BOUNDS)
    upper = (*[v - 1 for v in BOUNDS], maximum)
    last = bisect_right(BOUNDS, maximum)
    if (not counts[last] or any(counts[last+1:]) or
            sum(a*b for a,b in zip(counts, low)) + maximum - low[last] > total or
            total > sum(a * min(b, maximum) for a,b in zip(counts, upper))):
        raise ValueError('사진 크기 분포와 합계가 일치하지 않습니다.')
    return dict(format=FORMAT, basis=value['basis'], measured_at=stamp, count=n, counts=counts,
                total_bytes=total, max_bytes=maximum, average_bytes=round(total / n, 2),
                distribution=[dict(min_mib=start, below_mib=end, count=count, percent=round(count * 100 / n, 2))
                              for start, end, count in zip((0, *LIMITS), (*LIMITS, None), counts)])


def profile_path(db):
    return db / 'storage-usage' / 'photo-profile.json'


def load_profile(db):
    try:
        return normalize(read_json(profile_path(db)))
    except (OSError, ValueError):
        return None


def save_profile(db, profile):
    if not profile:
        return
    previous = load_profile(db)
    if previous and (previous['basis'] == 'managed' and profile['basis'] == 'sources' or
                     all(previous[k] == profile[k] for k in ('basis', 'counts', 'total_bytes', 'max_bytes'))):
        return
    atomic_json(profile_path(db), profile)


def estimate(db, boundary, profile=None):
    config = read_json(db / 'config.json', {})
    root = Path(config.get('managed_root', db.parent / 'library')).expanduser().resolve()
    if not root.is_relative_to(boundary):
        raise ValueError('관리 폴더가 허용 루트 밖에 있습니다.')
    existing = root
    while not existing.exists() and existing != existing.parent:
        existing = existing.parent
    free = shutil.disk_usage(existing).free
    reserve = config.get('scan_min_free_mb', 512) * MIB
    usable = max(0, free - reserve)
    profile = profile or load_profile(db)
    # Use the exact rational mean, rather than the rounded value for display.
    expected = usable * profile['count'] // profile['total_bytes'] if profile else usable // (5 * MIB)
    return dict(profile=profile, free_bytes=free, reserve_bytes=reserve, usable_bytes=usable,
                estimated_count=expected, max_size_count=usable // profile['max_bytes'] if profile else None,
                assumed_bytes=None if profile else 5 * MIB, managed_root=str(root))


def capacity_line(data):
    profile = data['profile']
    if not profile:
        return f"사진 추가 예상 {data['estimated_count']:,}장 · 통계 없음, 장당 5 MiB 가정"
    return (f"사진 {profile['count']:,}장 기준 · 평균 {profile['average_bytes']/MIB:.2f} MiB · "
            f"최대 {profile['max_bytes']/MIB:.2f} MiB · 추가 예상 {data['estimated_count']:,}장 · "
            f"최대 크기 기준 {data['max_size_count']:,}장")
