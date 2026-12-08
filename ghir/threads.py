"""Issues, pull requests and discussions of the cached repos, as a second corpus.

:func:`refresh_threads` fetches the threads of the repositories already in the repo
cache and merges them into a thread cache; :func:`search_threads` ranks that cache
offline. The seams are those of the repo corpus: ``graphql=`` (transport),
``extract=`` (what text a thread contributes), ``store=`` (the cache) and ``rank=``.

A refresh is incremental per repository and kind: it asks for threads newest first
and stops at the newest one already cached. The first fetch of a repository takes at
most ``limit`` threads of each kind; later ones take everything that changed.

>>> thread_key("acme/cards#12")
'acme/cards/12'
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, MutableMapping
from pathlib import Path
from typing import Any

from .cache import excluded_ids, repo_store
from .config import settings as _settings
from .owners import (
    DFLT_PAGE_SIZE,
    GraphQL,
    _query_page,
    gh_graphql,
    is_excluded,
)

#: kind -> the ``Repository`` connection that lists it.
CONNECTIONS = {
    "issue": "issues",
    "pr": "pullRequests",
    "discussion": "discussions",
}
#: Threads of one kind taken from a repository that has none cached yet.
DFLT_THREAD_LIMIT = 200
#: Characters of a thread's body kept in its record.
DFLT_BODY_CHARS = 4000
DFLT_THREAD_CORPUS = "gh_threads"
#: Record fields an ir result can filter on or show.
THREAD_KEYS = ("owner", "repo", "kind", "state", "url", "description", "updated_at")

_FIELDS = (
    "number title url body createdAt updatedAt labels(first: 20) { nodes { name } }"
)
_STATE_FIELDS = {"issue": "state", "pr": "state", "discussion": "closed"}
STATES = ("open", "closed", "merged")
#: In an error message: the whole run should stop, or the repository is gone.
_RATE_LIMIT = ("rate limit", "RATE_LIMITED", "abuse detection")
_NOT_FOUND = "Could not resolve to a Repository"

Extractor = Callable[[Mapping[str, Any]], str]


def _query(kind: str) -> str:
    return f"""
query($owner: String!, $name: String!, $after: String, $n: Int!) {{
  repository(owner: $owner, name: $name) {{
    nameWithOwner
    {CONNECTIONS[kind]}(first: $n, after: $after,
        orderBy: {{field: UPDATED_AT, direction: DESC}}) {{
      pageInfo {{ hasNextPage endCursor }}
      nodes {{ {_FIELDS} {_STATE_FIELDS[kind]} }}
    }}
  }}
}}
"""


def _record(node: Mapping, *, repo: str, kind: str, body_chars: int) -> dict:
    if kind == "discussion":
        state = "closed" if node.get("closed") else "open"
    else:
        state = (node.get("state") or "").lower()
    return {
        "id": f"{repo}#{node['number']}",
        "repo": repo,
        "owner": repo.partition("/")[0],
        "number": node["number"],
        "kind": kind,
        "state": state,
        "title": node.get("title") or "",
        "labels": [x["name"] for x in (node.get("labels") or {}).get("nodes", [])],
        "body": (node.get("body") or "")[:body_chars],
        "url": node.get("url") or "",
        "created_at": node.get("createdAt") or "",
        "updated_at": node.get("updatedAt") or "",
    }


def fetch_threads(
    repo: str,
    kind: str,
    *,
    since: str = "",
    limit: int | None = DFLT_THREAD_LIMIT,
    graphql: GraphQL = gh_graphql,
    page_size: int = DFLT_PAGE_SIZE,
    body_chars: int = DFLT_BODY_CHARS,
) -> Iterator[dict]:
    """Yield the threads of one ``kind`` of ``repo``, most recently updated first.

    With ``since`` (an ``updated_at`` value) it stops at older threads and ignores
    ``limit``, so that nothing between ``since`` and now is skipped.
    """
    owner, _, name = repo.partition("/")
    query = _query(kind)
    variables = {"owner": owner, "name": name, "n": page_size}
    after, taken = None, 0
    while True:
        data = _query_page(query, {**variables, "after": after}, graphql)
        found = (data or {}).get("repository") or {}
        page = found.get(CONNECTIONS[kind])
        if not page:
            return
        # GitHub's spelling, which follows renames and transfers
        canonical = found.get("nameWithOwner") or repo
        for node in filter(None, page["nodes"]):
            if since and (node.get("updatedAt") or "") < since:
                return
            if not since and limit is not None and taken >= limit:
                return
            taken += 1
            yield _record(node, repo=canonical, kind=kind, body_chars=body_chars)
        if not page["pageInfo"]["hasNextPage"]:
            return
        after = page["pageInfo"]["endCursor"]


def thread_key(thread_id: str) -> str:
    """The cache key of a thread id: ``owner/name#7`` -> ``owner/name/7``."""
    return thread_id.replace("#", "/")


def _repo_of(key: str) -> str:
    return key.rpartition("/")[0]


def thread_store(threads_dir: str | Path | None = None) -> MutableMapping:
    """The default thread cache: JSON files, in the ``threads_dir`` setting."""
    return repo_store(threads_dir or _settings()["threads_dir"])


def _readable(store: MutableMapping, *, drop: bool = False) -> Iterator[tuple]:
    """``(key, record)`` pairs, skipping (or dropping) files cut off mid-write."""
    for key in list(store):
        try:
            yield key, store[key]
        except ValueError:
            if drop:
                del store[key]


def _drop_repo(store: MutableMapping, repo: str) -> int:
    keys = [k for k in list(store) if _repo_of(k).lower() == repo.lower()]
    for key in keys:
        del store[key]
    return len(keys)


def _checked(kinds: Iterable[str] | None, state: str | None = None) -> tuple:
    """``kinds`` as a tuple (default all), refusing unknown kinds and states."""
    if isinstance(kinds, str):
        kinds = [kinds]
    kinds = tuple(CONNECTIONS if kinds is None else kinds)
    unknown = [k for k in kinds if k not in CONNECTIONS]
    if unknown or not kinds:
        raise ValueError(f"kinds must be some of {tuple(CONNECTIONS)}, not {kinds}")
    if state is not None and state not in STATES:
        raise ValueError(f"state must be one of {STATES}, not {state!r}")
    return kinds


def _excluded(s: Mapping) -> list[str]:
    return [*s["exclude"], *excluded_ids(s)]


def refresh_threads(
    repos: Iterable[str] | None = None,
    *,
    store: MutableMapping | None = None,
    repo_cache: Mapping | None = None,
    kinds: Iterable[str] = tuple(CONNECTIONS),
    exclude: Iterable[str] | None = None,
    fetch=fetch_threads,
    on_error: Callable[[str, Exception], None] | None = None,
    **fetch_kwargs,
) -> dict:
    """Merge the new and changed threads of ``repos`` into the thread cache.

    ``repos`` defaults to every repository in the repo cache; ``exclude``, when
    given, replaces the configured list. Returns ``{"repos", "fetched", "purged",
    "failed", "stopped"}``. A repository that fails is listed in ``failed`` and keeps
    what it had, unless GitHub no longer knows it, in which case its threads are
    purged. A rate limit stops the run and is reported in ``stopped``. A single
    deleted or transferred thread stays cached until its repository is purged.
    """
    s = _settings(exclude=exclude)
    kinds = _checked(kinds)
    store = thread_store() if store is None else store
    if repos is None:
        repos = list(repo_store(s["cache_dir"]) if repo_cache is None else repo_cache)
    excluded = _excluded(s)
    purged = [k for k in list(store) if is_excluded(_repo_of(k), excluded)]
    for key in purged:
        del store[key]

    newest: dict[tuple[str, str], str] = {}
    for _, rec in _readable(store, drop=True):
        mark = (rec["repo"].lower(), rec["kind"])
        newest[mark] = max(newest.get(mark, ""), rec["updated_at"])

    done, fetched, failed, stopped = 0, 0, {}, ""
    gone = len(purged)
    for repo in repos:
        if stopped:
            break
        if is_excluded(repo, excluded):
            continue
        done += 1
        for kind in kinds:
            try:
                since = newest.get((repo.lower(), kind), "")
                new = list(fetch(repo, kind, since=since, **fetch_kwargs))
            except RuntimeError as e:
                if on_error is not None:
                    on_error(repo, e)
                failed[repo] = str(e)
                if any(mark in str(e) for mark in _RATE_LIMIT):
                    stopped = str(e)
                elif _NOT_FOUND in str(e):
                    gone += _drop_repo(store, repo)
                else:
                    continue
                break
            if new and new[0]["repo"] != repo:  # renamed, transferred or re-cased
                gone += _drop_repo(store, repo)
                if is_excluded(new[0]["repo"], excluded):
                    break
            # Oldest first: an interrupted write leaves no gap behind the newest one.
            for rec in sorted(new, key=lambda r: r["updated_at"]):
                store[thread_key(rec["id"])] = rec
            fetched += len(new)
    return {
        "repos": done,
        "fetched": fetched,
        "purged": gone,
        "failed": failed,
        "stopped": stopped,
    }


def title_and_body(rec: Mapping[str, Any]) -> str:
    """Title, labels and the start of the body (the default thread extractor)."""
    labels = " ".join(rec.get("labels") or ())
    parts = [rec.get("title"), f"labels: {labels}" if labels else "", rec.get("body")]
    return "\n".join(p for p in parts if p)


def thread_records(
    store: Mapping[str, Mapping] | None = None,
    *,
    extract: Extractor = title_and_body,
    state: str | None = None,
    kinds: Iterable[str] | None = None,
) -> list[dict]:
    """Cached threads as ir records, excluded repositories left out.

    ``state`` is ``"open"``, ``"closed"`` or ``"merged"``; ``kinds`` narrows to some
    of ``"issue"``, ``"pr"``, ``"discussion"``.
    """
    s = _settings()
    kinds = _checked(kinds, state)
    store = thread_store() if store is None else store
    excluded = _excluded(s)
    return [
        {
            "id": rec["id"],
            "text": extract(rec),
            **{k: rec.get(k) for k in THREAD_KEYS},
            "description": rec.get("title") or "",
        }
        for _, rec in _readable(store)
        if rec["kind"] in kinds
        and (state is None or rec["state"] == state)
        and not is_excluded(rec["repo"], excluded)
    ]


def search_threads(
    query: str,
    *,
    k: int = 20,
    rank: str | Callable = "ir",
    store: Mapping | None = None,
    extract: Extractor = title_and_body,
    state: str | None = None,
    kinds: Iterable[str] | None = None,
    **rank_kw,
) -> list[dict]:
    """The cached threads that best match ``query``, each with its ``score``. Offline."""
    from .search import ir_rank, rankers

    wanted = _checked(kinds, state)
    store = thread_store() if store is None else store
    if not len(store):
        raise LookupError(
            "The thread cache is empty; fill it with `ghir refresh-threads`."
        )
    docs = {r["id"]: r for r in thread_records(store, extract=extract)}

    def keep(doc: Mapping) -> bool:
        return doc["kind"] in wanted and (state is None or doc["state"] == state)

    ranker = rankers[rank] if isinstance(rank, str) else rank
    if ranker is ir_rank:
        # One index of every thread, filtered at query time: a per-filter index
        # would keep the text of repositories excluded later.
        name = DFLT_THREAD_CORPUS
        if extract is not title_and_body:
            name = f"{name}__{getattr(extract, '__name__', 'fn')}"
        rank_kw.setdefault("corpus_name", name)
        rank_kw.setdefault("metadata_keys", THREAD_KEYS)
        narrowed = {"kind": {"$in": list(wanted)}} if kinds is not None else {}
        if state is not None:
            narrowed["state"] = state
        if narrowed:
            rank_kw.setdefault("filter", narrowed)
        candidates = docs
    else:
        candidates = {i: d for i, d in docs.items() if keep(d)}
    return [
        {**docs[i], "score": score}
        for i, score in ranker(query, candidates, k=k, **rank_kw)
        if i in docs and keep(docs[i])
    ]


def records() -> list[dict]:
    """Zero-argument fetcher for ir's registry (``ghir.threads:records``)."""
    return thread_records()


def register_thread_corpus(name: str = DFLT_THREAD_CORPUS) -> dict:
    """Register the thread cache as an ir corpus beside the repo one."""
    import ir

    return ir.register(
        name,
        "records",
        fetcher="ghir.threads:records",
        metadata_keys=list(THREAD_KEYS),
    )
