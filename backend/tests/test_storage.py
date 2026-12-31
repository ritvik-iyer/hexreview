"""Tests for SQLite MatchStorage, persistence, multi-account filtering, updates, and deletion."""

from pathlib import Path

from catan_review.analyzer import analyze_match
from catan_review.schema import MatchTrace
from catan_review.storage import MatchStorage

FIXTURES_DIR = Path(__file__).resolve().parents[2] / "fixtures"


def test_sqlite_storage_multi_account_crud(tmp_path: Path):
    db_file = tmp_path / "test_review.db"
    store = MatchStorage(data_dir=str(db_file))
    assert store.db_path == db_file
    assert store.count_matches() == 0

    t1 = MatchTrace.model_validate_json((FIXTURES_DIR / "sample_4p_match.json").read_text())
    t2 = MatchTrace.model_validate_json((FIXTURES_DIR / "sample_4p_match_alt.json").read_text())
    r1 = analyze_match(t1)
    r2 = analyze_match(t2)

    store.save_match(t1, r1)
    store.save_match(t2, r2)
    assert store.count_matches() == 2

    # Reload a fresh MatchStorage instance to confirm true SQLite persistence
    reloaded = MatchStorage(data_dir=str(db_file))
    assert reloaded.count_matches() == 2

    all_matches = reloaded.list_matches()
    assert len(all_matches) == 2

    # Account filter (case-insensitive)
    alex_matches = reloaded.list_matches(account="alex")
    assert len(alex_matches) == 1
    assert alex_matches[0].match_id == "sample-4p-001"
    assert alex_matches[0].pov_won is False

    alt_matches = reloaded.list_matches(account="Alex_Alt")
    assert len(alt_matches) == 1
    assert alt_matches[0].match_id == "sample-4p-002"
    assert alt_matches[0].pov_won is True

    # Search filter
    port_matches = reloaded.list_matches(search="Port Comeback")
    assert [m.match_id for m in port_matches] == ["sample-4p-002"]

    # Account summaries
    accounts = reloaded.list_accounts()
    assert len(accounts) == 2
    by_name = {a.account: a for a in accounts}
    assert by_name["Alex"].win_rate == 0.0
    assert by_name["Alex_Alt"].win_rate == 1.0

    # Update account tag & title
    updated = reloaded.update_match_meta("sample-4p-002", pov_account="Alex", title="Merged Account Match")
    assert updated is not None
    assert updated.pov_account == "Alex"
    assert updated.title == "Merged Account Match"
    assert len(reloaded.list_accounts()) == 1
    assert reloaded.list_accounts()[0].match_count == 2
    assert reloaded.list_accounts()[0].wins == 1
    assert reloaded.list_accounts()[0].win_rate == 0.5

    # Verify report_json & trace_json stayed in sync
    rep2 = reloaded.load_report("sample-4p-002")
    assert rep2 is not None
    assert rep2.match_meta.pov_account == "Alex"
    assert rep2.match_meta.title == "Merged Account Match"

    # Delete match
    assert reloaded.delete_match("sample-4p-001") is True
    assert reloaded.delete_match("sample-4p-001") is False
    assert reloaded.count_matches() == 1
