"""이번 실행의 변동과 수집 이력 기반 최근·월별 요약을 계산한다.

이 모듈은 파일을 읽거나 쓰지 않는다. ``prices.json``·``history.csv``를 읽은
결과만 받아 변동 집합이나 렌더링용 사전(dict)을 돌려주므로, 페이지
생성(graph.py)과 분리해서 검증할 수 있다.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from typing import Any

from .compare import Change, ChangeSet, detect_changes
from .models import Item, PriceRow, item_from_row

Payload = dict[str, Any]
Key = tuple[str, str]
AliasMap = Mapping[Key, Key]

# 화면에서 보여 줄 변동 종류의 순서.
KIND_ORDER = {"decrease": 0, "increase": 1, "returned": 2, "new": 3, "removed": 4}

_PARENS_RE = re.compile(r"\([^()]*\)")


def snapshot_dates(rows: list[PriceRow]) -> list[str]:
    """이력에 등장한 수집일을 오름차순으로 돌려준다."""
    return sorted({row["date"] for row in rows})


def strip_balanced_parens(name: str) -> str:
    """괄호 (...) 안의 내용을 지우고 남은 공백을 정리한다.

    짝이 맞지 않는 괄호(예: ``남성)``)는 건드리지 않는다.
    """
    return " ".join(_PARENS_RE.sub(" ", name).split())


def resolve_key(key: Key, renames: Mapping[Key, Key]) -> Key:
    """이름 변경 사슬을 따라 최종 키를 돌려준다. 순환은 멈춘다."""
    seen: set[Key] = set()
    while key in renames and key not in seen:
        seen.add(key)
        key = renames[key]
    return key


def _seed_alias_prices(
    last_known: dict[Key, int], aliases: AliasMap | None
) -> dict[Key, int]:
    """별칭의 새 이름에도 이전 이름의 마지막 가격을 알려 준다."""
    if not aliases:
        return last_known
    seeded = dict(last_known)
    for old_key in aliases:
        if old_key in last_known:
            target = resolve_key(old_key, aliases)
            seeded.setdefault(target, last_known[old_key])
    return seeded


def _merge_rename(old: Change, added: Change) -> Change:
    return Change(
        kind="returned",
        category=added.category,
        name=added.name,
        old_price=old.old_price,
        new_price=added.new_price,
        from_category=old.category,
        from_name=old.name,
    )


def apply_renames(changes: ChangeSet, aliases: AliasMap | None = None) -> ChangeSet:
    """사라진 이름과 새 이름을 같은 상품의 이름 변경(재등장)으로 묶는다.

    명시 별칭을 먼저 적용하고, 남은 항목끼리 같은 카테고리·가격에서 괄호만
    추가·제거된 쌍을 자동으로 묶는다. 후보가 둘 이상이면 건너뛴다.
    """
    if not changes.removed or not (changes.new or changes.returned):
        return changes

    removed = list(changes.removed)
    added: list[tuple[str, Change]] = [
        ("new", change) for change in changes.new
    ] + [
        ("returned", change) for change in changes.returned
    ]
    used_removed: set[int] = set()
    used_added: set[int] = set()
    renamed: list[Change] = []

    if aliases:
        added_by_key = {change.key: i for i, (_, change) in enumerate(added)}
        for ri, old in enumerate(removed):
            target = resolve_key(old.key, aliases)
            ai = added_by_key.get(target)
            if ai is None or ai in used_added:
                continue
            used_removed.add(ri)
            used_added.add(ai)
            renamed.append(_merge_rename(old, added[ai][1]))

    candidates: list[tuple[int, int]] = []
    auto_removed = [i for i in range(len(removed)) if i not in used_removed]
    auto_added = [i for i in range(len(added)) if i not in used_added]
    for ri in auto_removed:
        old = removed[ri]
        old_name = old.name
        stripped_old = strip_balanced_parens(old_name)
        for ai in auto_added:
            new = added[ai][1]
            if new.category != old.category or new.new_price != old.old_price:
                continue
            if stripped_old == new.name or strip_balanced_parens(new.name) == old_name:
                candidates.append((ri, ai))

    removed_counts = Counter(ri for ri, _ in candidates)
    added_counts = Counter(ai for _, ai in candidates)
    for ri, ai in candidates:
        if removed_counts[ri] != 1 or added_counts[ai] != 1:
            continue
        used_removed.add(ri)
        used_added.add(ai)
        renamed.append(_merge_rename(removed[ri], added[ai][1]))

    if not renamed:
        return changes

    remaining_new = [
        change for i, (tag, change) in enumerate(added)
        if tag == "new" and i not in used_added
    ]
    remaining_returned = [
        change for i, (tag, change) in enumerate(added)
        if tag == "returned" and i not in used_added
    ]
    remaining_removed = [
        change for i, change in enumerate(removed) if i not in used_removed
    ]
    returned = sorted(
        remaining_returned + renamed, key=lambda change: (change.category, change.name)
    )
    return ChangeSet(
        decreases=list(changes.decreases),
        increases=list(changes.increases),
        new=remaining_new,
        removed=remaining_removed,
        returned=returned,
    )


def changes_for_run(
    items: list[Item],
    previous: dict[Key, Item] | None,
    history_rows: list[PriceRow],
    date: str,
    aliases: AliasMap | None = None,
) -> ChangeSet:
    """이번 실행에서 직전 스냅샷과 비교한 변동을 계산한다.

    같은 날 재실행이면 하루 안의 재수집이 '신규/종료'로 잘못 남지 않도록
    ``previous`` 대신 직전 수집일의 이력 스냅샷을 기준으로 삼는다.
    """
    last_known = {
        (row["category"], row["name"]): row["sale_price"]
        for row in history_rows if row["date"] < date
    }
    last_known = _seed_alias_prices(last_known, aliases)
    same_day = any(row["date"] == date for row in history_rows)
    if not same_day:
        changes = detect_changes(
            list(previous.values()) if previous else None, items, last_known,
        )
        return apply_renames(changes, aliases)

    prior_dates = [row["date"] for row in history_rows if row["date"] < date]
    if not prior_dates:
        return ChangeSet()
    prior_date = max(prior_dates)
    prior_items = [
        item_from_row(row)
        for row in history_rows if row["date"] == prior_date
    ]
    changes = detect_changes(prior_items, items, last_known)
    return apply_renames(changes, aliases)


def build_history_changes(
    rows: list[PriceRow],
    items: list[Payload],
    aliases: AliasMap | None = None,
) -> list[Payload]:
    """수집일 사이 변동을 계산한다. 수집하지 않은 날은 종료로 해석하지 않는다."""
    snapshots: dict[str, dict[Key, Item]] = defaultdict(dict)
    for row in rows:
        item = item_from_row(row)
        snapshots[row["date"]][item.key] = item
    index = {(entry["category"], entry["name"]): i for i, entry in enumerate(items)}
    previous: dict[Key, Item] | None = None
    last_known: dict[Key, int] = {}
    prev_date: str | None = None
    events: list[Payload] = []
    for date, snapshot in sorted(snapshots.items()):
        known = _seed_alias_prices(last_known, aliases)
        changes = detect_changes(
            previous.values() if previous is not None else None,
            snapshot.values(),
            known,
        )
        changes = apply_renames(changes, aliases)
        for change in changes.decreases + changes.increases + changes.returned + changes.new + changes.removed:
            event: Payload = {
                "index": index.get(change.key, -1),
                "date": date,
                "prev_date": prev_date,
                "category": change.category,
                "name": change.name,
                "kind": change.kind,
                "prev": change.old_price,
                "price": change.new_price,
                "delta": change.delta,
            }
            if change.renamed:
                event["renamed"] = True
                event["from_category"] = change.from_category
                event["from_name"] = change.from_name
            events.append(event)
        last_known.update({key: item.sale_price for key, item in snapshot.items()})
        previous = snapshot
        prev_date = date
    return events


def rename_map_from_events(events: list[Payload]) -> dict[Key, Key]:
    """이름 변경(재등장) 이벤트에서 이전 키 → 새 키 매핑을 모은다."""
    renames: dict[Key, Key] = {}
    for event in events:
        from_category = event.get("from_category")
        from_name = event.get("from_name")
        if event.get("renamed") and from_category and from_name:
            renames[(from_category, from_name)] = (event["category"], event["name"])
    return renames


def canonicalize_rows(rows: list[PriceRow], renames: Mapping[Key, Key]) -> list[PriceRow]:
    """이름이 바뀐 이전 이력 행을 새 이름으로 옮겨 차트 흐름을 잇는다."""
    if not renames:
        return rows
    canonical: list[PriceRow] = []
    for row in rows:
        key = resolve_key((row["category"], row["name"]), renames)
        if key == (row["category"], row["name"]):
            canonical.append(row)
        else:
            canonical.append({
                "date": row["date"],
                "category": key[0],
                "name": key[1],
                "sale_price": row["sale_price"],
            })
    return canonical


def change_counts(events: list[Payload]) -> dict[str, int]:
    counts = dict.fromkeys(KIND_ORDER, 0)
    for event in events:
        counts[event["kind"]] += 1
    return counts


def _abs_delta(event: Payload) -> int:
    delta = event["delta"]
    return abs(delta) if delta is not None else 0


def build_recent_changes(
    rows: list[PriceRow], events: list[Payload] | None = None,
) -> Payload:
    """최근 두 수집일의 변동. 재등장은 종료 전 마지막 가격과 비교한다."""
    dates = snapshot_dates(rows)
    if events is None:
        events = build_history_changes(rows, [])
    changes = [event for event in events if dates and event["date"] == dates[-1]]
    changes.sort(
        key=lambda change: (
            KIND_ORDER[change["kind"]],
            -_abs_delta(change),
            change["category"], change["name"],
        )
    )
    return {
        "baseline": len(dates) < 2,
        "date": dates[-1] if dates else None,
        "prev_date": dates[-2] if len(dates) > 1 else None,
        "counts": change_counts(changes),
        "total": len(changes),
        "items": changes,
    }


def _sort_monthly_events(events: list[Payload]) -> list[Payload]:
    """종류 → 최근 날짜 → 변동 폭 큰 순으로 정렬한다.

    날짜 내림차순은 문자열 키를 뒤집을 수 없어, 우선순위가 낮은 정렬부터
    안정 정렬(stable sort)로 차례로 적용한다.
    """
    ordered = sorted(events, key=_abs_delta, reverse=True)
    ordered.sort(key=lambda event: event["date"], reverse=True)
    ordered.sort(key=lambda event: KIND_ORDER[event["kind"]])
    return ordered


def build_monthly_summary(rows: list[PriceRow], events: list[Payload]) -> list[Payload]:
    """월별 변동 횟수와 시술별 가장 큰 단일 인하 상위 5개를 만든다."""
    dates = snapshot_dates(rows)
    months: dict[str, list[str]] = defaultdict(list)
    monthly_events: dict[str, list[Payload]] = defaultdict(list)
    for date in dates:
        months[date[:7]].append(date)
    for event in events:
        monthly_events[event["date"][:7]].append(event)
    summaries: list[Payload] = []
    for month, month_dates in sorted(months.items(), reverse=True):
        changes = monthly_events[month]
        biggest: dict[int, Payload] = {}
        for event in changes:
            if event["kind"] != "decrease":
                continue
            old = biggest.get(event["index"])
            if old is None or event["delta"] < old["delta"] or (
                event["delta"] == old["delta"] and event["date"] > old["date"]
            ):
                biggest[event["index"]] = event
        top = sorted(biggest.values(), key=lambda event: (event["delta"], event["category"], event["name"]))[:5]
        # 배지를 눌렀을 때 그 달의 해당 항목을 모두 보여줄 수 있도록 전체 변동을 담는다.
        summaries.append({
            "month": month,
            "first_date": month_dates[0],
            "last_date": month_dates[-1],
            "days": len(month_dates),
            "includes_baseline": month_dates[0] == dates[0],
            "counts": change_counts(changes),
            "total": len(changes),
            "top_decreases": top,
            "events": _sort_monthly_events(changes),
        })
    return summaries
