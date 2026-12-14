from hypothesis import given
from hypothesis import strategies as st

from app.modules.audit.domain.audit import SECRET_MASK, diff

values = st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=8))
snapshots = st.dictionaries(st.sampled_from(["name", "email", "role", "is_active", "password"]), values)


@given(snapshots)
def test_identical_snapshots_have_no_changes(snapshot: dict[str, object]) -> None:
    assert diff(snapshot, dict(snapshot)) == {}


@given(snapshots, snapshots)
def test_only_the_fields_whose_value_changed_are_reported_with_both_values(
    before: dict[str, object], after: dict[str, object]
) -> None:
    changes = diff(before, after)

    for field in before.keys() | after.keys():
        old, new = before.get(field), after.get(field)
        if type(old) is type(new) and old == new:
            assert field not in changes
        else:
            assert changes[field] == {"before": old, "after": new}
    assert changes.keys() <= before.keys() | after.keys()


@given(snapshots, snapshots)
def test_a_secret_field_is_masked_and_only_listed_when_it_changed(
    before: dict[str, object], after: dict[str, object]
) -> None:
    plain = diff(before, after)
    masked = diff(before, after, secret_fields={"password"})

    assert masked.keys() == plain.keys()
    if "password" in plain:
        assert masked["password"] == {"before": SECRET_MASK, "after": SECRET_MASK}
    assert {field: change for field, change in masked.items() if field != "password"} == {
        field: change for field, change in plain.items() if field != "password"
    }


def test_a_value_that_changes_type_counts_as_a_change() -> None:
    assert diff({"flag": 1}, {"flag": True}) == {"flag": {"before": 1, "after": True}}


def test_a_field_missing_on_one_side_is_reported_against_none() -> None:
    assert diff({}, {"name": "Staff 1"}) == {"name": {"before": None, "after": "Staff 1"}}
    assert diff({"name": "Staff 1"}, {}) == {"name": {"before": "Staff 1", "after": None}}
