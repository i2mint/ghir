# ghir.threads

Issues, pull requests and discussions of the cached repos, as a second corpus.

[`refresh_threads()`](#ghir.threads.refresh_threads) fetches the threads of the repositories already in the repo
cache and merges them into a thread cache; [`search_threads()`](#ghir.threads.search_threads) ranks that cache
offline. The seams are those of the repo corpus: `graphql=` (transport),
`extract=` (what text a thread contributes), `store=` (the cache) and `rank=`.

A refresh is incremental per repository and kind: it asks for threads newest first
and stops at the newest one already cached. The first fetch of a repository takes at
most `limit` threads of each kind; later ones take everything that changed.

```pycon
>>> thread_key("acme/cards#12")
'acme/cards/12'
```

### Module Attributes

| [`CONNECTIONS`](#ghir.threads.CONNECTIONS)       | kind -> the `Repository` connection that lists it.                    |
|--------------------------------------------------------------------|-----------------------------------------------------------------------|
| [`DFLT_THREAD_LIMIT`](#ghir.threads.DFLT_THREAD_LIMIT) | Threads of one kind taken from a repository that has none cached yet. |
| [`DFLT_BODY_CHARS`](#ghir.threads.DFLT_BODY_CHARS)   | Characters of a thread's body kept in its record.                     |
| [`THREAD_KEYS`](#ghir.threads.THREAD_KEYS)       | Record fields an ir result can filter on or show.                     |

### Functions

| [`fetch_threads`](#ghir.threads.fetch_threads)(repo, kind, \*[, since, limit, ...])   | Yield the threads of one `kind` of `repo`, most recently updated first.   |
|-------------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------|
| [`records`](#ghir.threads.records)()                                            | Zero-argument fetcher for ir's registry (`ghir.threads:records`).         |
| [`refresh_threads`](#ghir.threads.refresh_threads)([repos, store, repo_cache, ...])     | Merge the new and changed threads of `repos` into the thread cache.       |
| [`register_thread_corpus`](#ghir.threads.register_thread_corpus)([name])                       | Register the thread cache as an ir corpus beside the repo one.            |
| [`search_threads`](#ghir.threads.search_threads)(query, \*[, k, rank, store, ...])     | The cached threads that best match `query`, each with its `score`.        |
| [`thread_key`](#ghir.threads.thread_key)(thread_id)                                | The cache key of a thread id: `owner/name#7` -> `owner/name/7`.           |
| [`thread_records`](#ghir.threads.thread_records)([store, extract, state, kinds])       | Cached threads as ir records, excluded repositories left out.             |
| [`thread_store`](#ghir.threads.thread_store)([threads_dir])                          | The default thread cache: JSON files, in the `threads_dir` setting.       |
| [`title_and_body`](#ghir.threads.title_and_body)(rec)                                  | Title, labels and the start of the body (the default thread extractor).   |

### ghir.threads.CONNECTIONS *= {'discussion': 'discussions', 'issue': 'issues', 'pr': 'pullRequests'}*

kind -> the `Repository` connection that lists it.

### ghir.threads.DFLT_BODY_CHARS *= 4000*

Characters of a thread’s body kept in its record.

### ghir.threads.DFLT_THREAD_LIMIT *= 200*

Threads of one kind taken from a repository that has none cached yet.

### ghir.threads.THREAD_KEYS *= ('owner', 'repo', 'kind', 'state', 'url', 'description', 'updated_at')*

Record fields an ir result can filter on or show.

### ghir.threads.fetch_threads(repo, kind, \*, since='', limit=200, graphql=<function gh_graphql>, page_size=25, body_chars=4000)

Yield the threads of one `kind` of `repo`, most recently updated first.

With `since` (an `updated_at` value) it stops at older threads and ignores
`limit`, so that nothing between `since` and now is skipped.

* **Return type:**
  [`Iterator`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Iterator)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### ghir.threads.records()

Zero-argument fetcher for ir’s registry (`ghir.threads:records`).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### ghir.threads.refresh_threads(repos=None, \*, store=None, repo_cache=None, kinds=('issue', 'pr', 'discussion'), exclude=None, fetch=<function fetch_threads>, on_error=None, \*\*fetch_kwargs)

Merge the new and changed threads of `repos` into the thread cache.

`repos` defaults to every repository in the repo cache; `exclude`, when
given, replaces the configured list. Returns `{"repos", "fetched", "purged",
"failed", "stopped"}`. A repository that fails is listed in `failed` and keeps
what it had, unless GitHub no longer knows it, in which case its threads are
purged. A rate limit stops the run and is reported in `stopped`. A single
deleted or transferred thread stays cached until its repository is purged.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### ghir.threads.register_thread_corpus(name='gh_threads')

Register the thread cache as an ir corpus beside the repo one.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### ghir.threads.search_threads(query, \*, k=20, rank='ir', store=None, extract=<function title_and_body>, state=None, kinds=None, \*\*rank_kw)

The cached threads that best match `query`, each with its `score`. Offline.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### ghir.threads.thread_key(thread_id)

The cache key of a thread id: `owner/name#7` -> `owner/name/7`.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### ghir.threads.thread_records(store=None, \*, extract=<function title_and_body>, state=None, kinds=None)

Cached threads as ir records, excluded repositories left out.

`state` is `"open"`, `"closed"` or `"merged"`; `kinds` narrows to some
of `"issue"`, `"pr"`, `"discussion"`.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### ghir.threads.thread_store(threads_dir=None)

The default thread cache: JSON files, in the `threads_dir` setting.

* **Return type:**
  [`MutableMapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.MutableMapping)

### ghir.threads.title_and_body(rec)

Title, labels and the start of the body (the default thread extractor).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
