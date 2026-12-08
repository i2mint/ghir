"""Hermetic tests: a fake GraphQL transport, a dict cache, the light embedder."""

import json

import pytest

from ghir.cache import refresh
from ghir.fetch import fetch_repos
from ghir.local import local_clones
from ghir.search import grep_rank, search


def _hermetic(tmp_path, monkeypatch):
    """Settings that read no machine config and scan no real directories."""
    cfg = tmp_path / "hermetic.json"
    cfg.write_text('{"local_exclude": [], "local_roots": []}')
    monkeypatch.setenv("GHIR_CONFIG", str(cfg))


def _node(owner, name, description="", readme=""):
    return {
        "nameWithOwner": f"{owner}/{name}",
        "name": name,
        "description": description,
        "readme0": {"text": readme} if readme else None,
    }


REPOS = {
    "acme": [
        _node("acme", "cards", "Flashcards with spaced repetition"),
        _node("acme", "beats", "Drum machine", readme="Make loops and beats."),
        _node("acme", "secret", "Do not fetch"),
    ],
    "other": [_node("other", "tutor", "Adaptive tutoring for kids")],
    "banned": [_node("banned", "x", "Must never be queried")],
}


def fake_graphql(pages=REPOS, page_size_seen=None):
    queried = []

    def graphql(query, variables):
        if "search(" in query:
            nodes = [n for ns in pages.values() for n in ns if "tutor" in n["name"]]
            return {"search": {"pageInfo": {"hasNextPage": False}, "nodes": nodes}}
        owner = variables["owner"]
        queried.append(owner)
        nodes = pages.get(owner)
        if nodes is None:
            return {"repositoryOwner": None}
        after = int(variables.get("after") or 0)
        n = variables["n"]
        chunk = nodes[after : after + n]
        more = after + n < len(nodes)
        return {
            "repositoryOwner": {
                "repositories": {
                    "pageInfo": {"hasNextPage": more, "endCursor": str(after + n)},
                    "nodes": chunk,
                }
            }
        }

    graphql.queried = queried
    return graphql


def test_fetch_paginates_expands_me_and_excludes():
    gq = fake_graphql()
    recs = list(
        fetch_repos(
            ["@me", "banned", "search:tutor"],
            exclude=["acme/secret", "banned/*"],
            graphql=gq,
            owners=lambda: ["acme", "other"],
        )
    )
    ids = [r["id"] for r in recs]
    assert ids == ["acme/cards", "acme/beats", "other/tutor", "other/tutor"]
    assert "banned" not in gq.queried  # an excluded owner is never queried
    assert recs[1]["readme"] == "Make loops and beats."


def test_fetch_halves_page_size_on_gateway_error():
    inner = fake_graphql()
    sizes = []

    def flaky(query, variables):
        sizes.append(variables["n"])
        if variables["n"] > 5:
            raise RuntimeError("gh api graphql failed: gh: HTTP 502")
        return inner(query, variables)

    recs = list(fetch_repos(["acme"], graphql=flaky, owners=list))
    assert len(recs) == 3 and sizes[:3] == [25, 12, 6]


def test_refresh_merges_and_keeps_unseen(tmp_path, monkeypatch):
    _hermetic(tmp_path, monkeypatch)
    store = {"gone/old": {"id": "gone/old", "description": "kept"}}
    counts = refresh(
        ["acme", "missing"], store=store, graphql=fake_graphql(), owners=list
    )
    assert counts == {
        "fetched": 3,
        "added": 3,
        "updated": 0,
        "kept": 1,
        "failed": {},
        "purged": 0,
    }
    assert "gone/old" in store and store["acme/cards"]["fetched_at"]


def test_refresh_records_failed_locations(tmp_path, monkeypatch):
    _hermetic(tmp_path, monkeypatch)

    def broken(query, variables):
        raise RuntimeError("gh api graphql failed: HTTP 401")

    counts = refresh(["acme"], store={}, graphql=broken, owners=list)
    assert counts["fetched"] == 0 and "HTTP 401" in counts["failed"]["acme"]


def test_local_clones(tmp_path):
    repo = tmp_path / "t" / "cards" / ".git"
    repo.mkdir(parents=True)
    (repo / "config").write_text(
        '[remote "origin"]\n\turl = git@github.com:Acme/cards.git\n'
    )
    assert local_clones([tmp_path]) == {"acme/cards": str(repo.parent)}


@pytest.fixture
def filled(tmp_path, monkeypatch):
    _hermetic(tmp_path, monkeypatch)
    store = {}
    refresh(["acme", "other"], store=store, graphql=fake_graphql(), owners=list)
    clone = tmp_path / "src" / "cards" / ".git"
    clone.mkdir(parents=True)
    (clone / "config").write_text("url = https://github.com/acme/cards\n")
    return store, tmp_path


def test_search_grep_marks_local(filled):
    store, root = filled
    hits = search(
        "spaced repetition", store=store, rank="grep", local_roots=[root / "src"]
    )
    assert [h.id for h in hits] == ["acme/cards"]
    assert hits[0].local_path == str(root / "src" / "cards")


def test_search_ir_light(filled):
    from ir.store import CorpusStore

    store, root = filled
    hits = search(
        "flashcards spaced repetition",
        k=2,
        store=store,
        local_roots=[root / "src"],
        embedder="light",
        ir_store=CorpusStore.memory(),
    )
    assert hits[0].id == "acme/cards" and hits[0].local_path


def test_grep_rank_empty_query():
    assert grep_rank("?", {"a/b": {"text": "x"}}) == []


def test_empty_cache_says_how_to_fill(tmp_path, monkeypatch):
    _hermetic(tmp_path, monkeypatch)
    with pytest.raises(LookupError, match="ghir refresh"):
        search("x", store={})


def test_local_exclude_skips_purges_and_hides(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg.json"
    clone = tmp_path / "src" / "q" / "cards" / ".git"
    clone.mkdir(parents=True)
    (clone / "config").write_text("url = git@github.com:acme/cards.git\n")
    # json.dumps, not %s: a Windows path's backslashes are invalid JSON escapes
    cfg.write_text(
        json.dumps({"local_exclude": ["q/*"], "local_roots": [str(tmp_path / "src")]})
    )
    monkeypatch.setenv("GHIR_CONFIG", str(cfg))
    store = {"acme/cards": {"id": "acme/cards", "description": "stale copy"}}
    counts = refresh(["acme"], store=store, graphql=fake_graphql(), owners=list)
    assert counts["purged"] == 1 and "acme/cards" not in store
    assert counts["fetched"] == 2  # beats, secret
    store["acme/cards"] = {"id": "acme/cards", "description": "cards"}
    assert search("cards", store=store, rank="grep") == []


def test_owners_module_is_light_and_fields_are_a_seam():
    import subprocess
    import sys

    code = (
        "import sys, ghir.owners as o;"
        "assert 'ir' not in sys.modules and 'dol' not in sys.modules;"
        "seen=[];"
        "g=lambda q,v: seen.append(q) or {'repositoryOwner':{'repositories':"
        "{'pageInfo':{'hasNextPage':False,'endCursor':None},"
        "'nodes':[{'nameWithOwner':'a/b','viewerPermission':'WRITE'}]}}};"
        "r=list(o.list_repos(['a'],graphql=g,fields='nameWithOwner viewerPermission',"
        "normalize=lambda n:n['viewerPermission']));"
        "assert r==['WRITE'] and 'viewerPermission' in seen[0], r"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_partial_owner_pattern_does_not_skip_the_owner():
    # "acme/?" and "acme/[!l]*" match only some acme repos: acme must still be
    # queried, and only the matching repos dropped
    from ghir.owners import list_repos

    def fake(query, variables):
        return {
            "repositoryOwner": {
                "repositories": {
                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                    "nodes": [
                        {"nameWithOwner": "acme/x"},
                        {"nameWithOwner": "acme/longname"},
                    ],
                }
            }
        }

    def names(exclude):
        return [
            r["nameWithOwner"]
            for r in list_repos(["acme"], graphql=fake, exclude=exclude)
        ]

    assert names(["acme/?"]) == ["acme/longname"]
    assert names(["acme/[!l]*"]) == ["acme/longname"]
    assert names(["acme/*"]) == []


def test_ir_records_carry_link_description_and_local_path(filled):
    """``ir find`` shows the link and joins a package with its repo on local_path."""
    from ghir.search import ir_records

    store, root = filled
    clones = local_clones([root / "src"])
    recs = {r["id"]: r for r in ir_records(store, clones=clones)}
    cards, tutor = recs["acme/cards"], recs["other/tutor"]
    assert cards["local_path"] == str(root / "src" / "cards")
    assert cards["url"] == "https://github.com/acme/cards"
    assert cards["description"] == "Flashcards with spaced repetition"
    assert tutor["local_path"] is None


def _clone(path, config):
    (path / ".git").mkdir(parents=True)
    (path / ".git" / "config").write_text(config)
    return path


def _worktree(path, main):
    """A linked worktree of ``main``, as ``git worktree add`` lays it out."""
    git_dir = main / ".git" / "worktrees" / path.name
    git_dir.mkdir(parents=True)
    (git_dir / "commondir").write_text("../..\n")
    path.mkdir(parents=True)
    (path / ".git").write_text(f"gitdir: {git_dir}\n")
    return path


def test_local_clones_reads_the_origin_remote_only(tmp_path):
    upstream = '[remote "upstream"]\n\turl = https://github.com/them/lib.git\n'
    mine = '[remote "origin"]\n\turl = https://github.com/me/lib.git\n'
    fork = _clone(tmp_path / "fork", upstream + mine)
    _clone(tmp_path / "elsewhere", upstream + '[remote "origin"]\n\turl = /srv/x\n')
    assert local_clones([tmp_path]) == {"me/lib": str(fork)}


def test_local_clones_sees_worktrees_but_prefers_the_main_clone(tmp_path):
    config = '[remote "origin"]\n\turl = git@github.com:acme/cards.git\n'
    main = _clone(tmp_path / "repos" / "cards", config)
    tree = _worktree(tmp_path / "a_trees" / "cards-fix", main)
    assert local_clones([tmp_path / "a_trees"]) == {"acme/cards": str(tree)}
    # found first by the walk, still not preferred
    assert local_clones([tmp_path / "a_trees", tmp_path / "repos"]) == {
        "acme/cards": str(main)
    }
