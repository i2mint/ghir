"""The thread corpus, against a fake GraphQL transport."""

import pytest

from ghir.threads import fetch_threads, refresh_threads, search_threads, thread_records


def _node(number, updated, **extra):
    return {
        "number": number,
        "title": f"thread {number}",
        "body": "uploads fail" if number == 1 else "something else",
        "updatedAt": updated,
        "url": f"https://github.com/acme/cards/issues/{number}",
        "state": "OPEN",
        **extra,
    }


class FakeGitHub:
    """``(query, variables) -> data``, two nodes a page, newest first."""

    def __init__(self, **connections):
        self.connections = connections
        self.calls = 0

    def __call__(self, query, variables):
        self.calls += 1
        name = next(
            c for c in ("issues", "pullRequests", "discussions") if f"{c}(first" in query
        )
        nodes = sorted(
            self.connections.get(name, []), key=lambda n: n["updatedAt"], reverse=True
        )
        start = int(variables.get("after") or 0)
        page = nodes[start : start + 2]
        info = {"hasNextPage": start + 2 < len(nodes), "endCursor": str(start + 2)}
        return {"repository": {name: {"pageInfo": info, "nodes": page}}}


@pytest.fixture(autouse=True)
def _isolated_settings(tmp_path, monkeypatch):
    config = tmp_path / "ghir.json"
    config.write_text('{"exclude": ["secret/*"], "local_exclude": []}')
    monkeypatch.setenv("GHIR_CONFIG", str(config))


def _refresh(store, gh, **kwargs):
    return refresh_threads(["acme/cards"], store=store, graphql=gh, **kwargs)


def test_first_fetch_is_limited_and_later_ones_take_all_that_changed():
    nodes = [_node(i, f"2026-01-0{i}T00:00:00Z") for i in range(1, 6)]
    gh, store = FakeGitHub(issues=nodes), {}
    assert _refresh(store, gh, limit=3)["fetched"] == 3
    assert sorted(store) == ["acme/cards/3", "acme/cards/4", "acme/cards/5"]

    nodes += [_node(i, f"2026-02-0{i}T00:00:00Z") for i in range(6, 10)]
    gh.calls = 0
    _refresh(store, gh, limit=1, kinds=["issue"])
    assert {f"acme/cards/{i}" for i in range(3, 10)} == set(store)
    assert gh.calls == 3  # stopped at the cached watermark


def test_a_failing_repo_keeps_what_it_had_and_is_reported():
    store = {}
    _refresh(store, FakeGitHub(issues=[_node(1, "2026-01-01T00:00:00Z")]))

    def broken(query, variables):
        raise RuntimeError("gh api graphql failed: rate limit")

    counts = _refresh(store, broken)
    assert list(store) == ["acme/cards/1"] and "rate limit" in counts["failed"]["acme/cards"]


def test_excluded_repos_are_not_fetched_and_are_purged():
    gh = FakeGitHub(issues=[_node(1, "2026-01-01T00:00:00Z")])
    store = {}
    refresh_threads(["secret/plans"], store=store, graphql=gh)
    assert not store and gh.calls == 0
    _refresh(store, gh)
    assert refresh_threads([], store=store, exclude=["acme/*"])["purged"] == 1
    assert not store


def test_kinds_states_and_search():
    gh = FakeGitHub(
        issues=[_node(1, "2026-01-01T00:00:00Z")],
        pullRequests=[_node(2, "2026-01-02T00:00:00Z", state="MERGED")],
        discussions=[_node(3, "2026-01-03T00:00:00Z", closed=True)],
    )
    store = {}
    _refresh(store, gh)
    states = {r["id"]: (r["kind"], r["state"]) for r in thread_records(store)}
    assert states == {
        "acme/cards#1": ("issue", "open"),
        "acme/cards#2": ("pr", "merged"),
        "acme/cards#3": ("discussion", "closed"),
    }
    [hit] = search_threads("uploads fail", store=store, rank="grep", state="open")
    assert hit["id"] == "acme/cards#1" and hit["description"] == "thread 1"


def test_a_repo_with_discussions_off_yields_nothing():
    assert list(fetch_threads("acme/cards", "discussion", graphql=FakeGitHub())) == []
