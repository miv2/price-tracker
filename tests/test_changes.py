"""이력 기반 변동 계산 테스트."""

from __future__ import annotations

from tracker.changes import (
    apply_renames,
    canonicalize_rows,
    changes_for_run,
    rename_map_from_events,
    resolve_key,
    strip_balanced_parens,
)
from tracker.compare import Change, ChangeSet
from tracker.models import Item, PriceRow


def item(name: str, sale: int) -> Item:
    return Item("이벤트", name, None, sale)


def row(date: str, name: str, sale: int) -> PriceRow:
    return {
        "date": date,
        "category": "이벤트",
        "name": name,
        "sale_price": sale,
    }


def test_changes_for_run_compares_previous_snapshot():
    previous = {("이벤트", "A"): item("A", 1_000)}
    changes = changes_for_run(
        [item("A", 900)],
        previous,
        [row("2026-11-13", "A", 1_000)],
        "2026-11-14",
    )

    assert [(change.old_price, change.new_price) for change in changes.decreases] == [
        (1_000, 900)
    ]


def test_changes_for_run_same_day_uses_prior_history_date():
    previous = {("이벤트", "A"): item("A", 900)}
    changes = changes_for_run(
        [item("A", 800)],
        previous,
        [row("2026-11-13", "A", 1_000), row("2026-11-14", "A", 900)],
        "2026-11-14",
    )

    # 같은 날 재실행은 prices.json(900)이 아니라 직전 수집일(1,000)과 비교한다.
    assert [(change.old_price, change.new_price) for change in changes.decreases] == [
        (1_000, 800)
    ]


def test_changes_for_run_same_day_without_prior_date_is_empty():
    changes = changes_for_run(
        [item("A", 800)],
        None,
        [row("2026-11-14", "A", 900)],
        "2026-11-14",
    )

    assert changes.is_empty


def test_strip_balanced_parens_keeps_unbalanced_parenthesis():
    assert strip_balanced_parens("남성) 젠틀맥스프로 얼굴 전체 (이마 제외) + 아래턱 5회") == (
        "남성) 젠틀맥스프로 얼굴 전체 + 아래턱 5회"
    )
    assert strip_balanced_parens("올타이트 600샷 (얼굴 + 목) 3회") == "올타이트 600샷 3회"
    assert strip_balanced_parens("남성) 젠틀맥스프로 얼굴 전체 + 아래턱 5회") == (
        "남성) 젠틀맥스프로 얼굴 전체 + 아래턱 5회"
    )


def test_changes_for_run_detects_parenthetical_rename_as_returned():
    previous = {("이벤트", "올타이트 400샷 (얼굴) 1회"): item("올타이트 400샷 (얼굴) 1회", 690_000)}
    current = [item("올타이트 400샷 1회", 690_000)]
    changes = changes_for_run(
        current,
        previous,
        [row("2026-12-27", "올타이트 400샷 (얼굴) 1회", 690_000)],
        "2026-12-28",
    )

    assert changes.new == [] and changes.removed == []
    assert len(changes.returned) == 1
    change = changes.returned[0]
    assert change.kind == "returned"
    assert (change.category, change.name) == ("이벤트", "올타이트 400샷 1회")
    assert (change.old_price, change.new_price) == (690_000, 690_000)
    assert change.renamed is True
    assert (change.from_category, change.from_name) == ("이벤트", "올타이트 400샷 (얼굴) 1회")


def test_apply_renames_skips_ambiguous_parenthetical_pairs():
    changes = ChangeSet(
        new=[
            Change("new", "이벤트", "A (얼굴)", None, 10_000),
            Change("new", "이벤트", "A (목)", None, 10_000),
        ],
        removed=[
            Change("removed", "이벤트", "A", 10_000, None),
        ],
    )
    result = apply_renames(changes)
    assert result.returned == []
    assert [change.name for change in result.new] == ["A (얼굴)", "A (목)"]
    assert [change.name for change in result.removed] == ["A"]

    reverse = ChangeSet(
        new=[Change("new", "이벤트", "A", None, 10_000)],
        removed=[
            Change("removed", "이벤트", "A (얼굴)", 10_000, None),
            Change("removed", "이벤트", "A (목)", 10_000, None),
        ],
    )
    assert apply_renames(reverse).returned == []


def test_apply_renames_requires_same_category_and_price_for_auto_rule():
    changes = ChangeSet(
        new=[
            Change("new", "다른 카테고리", "A (이마 제외)", None, 10_000),
            Change("new", "이벤트", "B (이마 제외)", None, 12_000),
            Change("new", "이벤트", "C (얼굴)", None, 10_000),
        ],
        removed=[
            Change("removed", "이벤트", "A", 10_000, None),
            Change("removed", "이벤트", "B", 10_000, None),
            Change("removed", "이벤트", "C (목)", 10_000, None),
        ],
    )
    result = apply_renames(changes)
    # 카테고리·가격이 다르거나 괄호 내용만 다른 쌍은 자동으로 묶지 않는다.
    assert result.returned == []
    assert len(result.new) == 3 and len(result.removed) == 3


def test_apply_renames_uses_explicit_alias_across_categories():
    changes = ChangeSet(
        new=[Change("new", "비타란", "비타란 1cc", None, 109_000)],
        removed=[Change("removed", "리제반", "리제반PN 1cc", 99_000, None)],
    )
    aliases = {("리제반", "리제반PN 1cc"): ("비타란", "비타란 1cc")}
    result = apply_renames(changes, aliases)

    assert result.new == [] and result.removed == []
    change = result.returned[0]
    assert change.kind == "returned"
    assert (change.category, change.name) == ("비타란", "비타란 1cc")
    assert (change.old_price, change.new_price, change.delta) == (99_000, 109_000, 10_000)
    assert (change.from_category, change.from_name) == ("리제반", "리제반PN 1cc")


def test_resolve_key_and_canonicalize_rows_merge_rename_history():
    renames = {
        ("A", "old"): ("B", "mid"),
        ("B", "mid"): ("C", "new"),
    }
    assert resolve_key(("A", "old"), renames) == ("C", "new")
    assert resolve_key(("C", "new"), renames) == ("C", "new")
    assert resolve_key(("X", "loop"), {("X", "loop"): ("Y", "y"), ("Y", "y"): ("X", "loop")}) in {
        ("X", "loop"), ("Y", "y")
    }

    rows = [
        row("2026-11-22", "old", 99_000),
        {**row("2026-11-23", "mid", 99_000), "category": "B"},
        {**row("2026-11-24", "new", 99_000), "category": "C"},
        row("2026-11-24", "other", 10_000),
    ]
    mapped = {("이벤트", "old"): ("B", "mid"), ("B", "mid"): ("C", "new")}
    canonical = canonicalize_rows(rows, mapped)
    assert [(r["date"], r["category"], r["name"]) for r in canonical] == [
        ("2026-11-22", "C", "new"),
        ("2026-11-23", "C", "new"),
        ("2026-11-24", "C", "new"),
        ("2026-11-24", "이벤트", "other"),
    ]
    assert canonicalize_rows(rows, {}) is rows


def test_rename_map_from_events_ignores_plain_returns():
    events = [
        {"kind": "returned", "category": "A", "name": "new", "from_category": "A", "from_name": "old", "renamed": True},
        {"kind": "returned", "category": "A", "name": "same"},
    ]
    assert rename_map_from_events(events) == {("A", "old"): ("A", "new")}
