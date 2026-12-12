# Usage

## Configuration

`virtuous-cycles.toml` (or `-c PATH`) holds a list of `[[metric]]` tables.
Relative paths, in the table and in adapter options, are relative to the
config file's directory; commands run there.

| field       | default        | meaning                                                  |
|-------------|----------------|----------------------------------------------------------|
| `adapter`   | required       | registered adapter name                                  |
| `budget`    | required       | committed budget file for this metric                    |
| `name`      | the adapter    | label in output and for `-m/--metric`; unique            |
| `direction` | `lower`        | `lower` or `higher` is better                            |
| `select`    | `["*"]`        | `fnmatch` globs (case-sensitive); a key is kept if any matches |
| `options`   | `{}`           | passed to the adapter                                    |
| `limits`    | `{}`           | `fnmatch` glob to a hard limit (below)                   |
| `tolerance` | `{}`           | `fnmatch` glob to a relative fraction `>= 0` (below)     |
| `accepted`  | none           | file of reviewed budget loosenings for `check --against` (below) |

A key is held to the strictest limit whose glob matches it (the smallest for
`lower`, the largest for `higher`), whatever its budget: `check` fails with
`<metric>: <key>: <value> over limit <limit>`, `report` shows `over`, and
`tighten` ignores limits. Degrees are integers, so `limits = {"*:degree:n" = 1}`
fails at degree 2.

`tolerance` lets `check` accept a value slightly worse than its budget. A key
fails only if its value is worse than `budget * (1 + tolerance)` for `lower`, or
`budget * (1 - tolerance)` for `higher`; a value exactly at that bound passes.
When several globs match, the smallest tolerance applies; a key matching none
has tolerance 0, the exact comparison. `tighten` ignores tolerance: it writes a
value only if strictly better than the budget and never raises a budget, so
tolerated rises do not compound.

```toml
[metric.tolerance]
"*:size" = 0.05
"*:locals" = 0.05
```

## Commands

Global flags: `-c/--config PATH`, `-m/--metric NAME` (repeatable), `-q/--quiet`
(no progress bars on stderr).

- `check`: exit 1 if a value is worse than its budget or a selected key has no
  budget. Keys in the budget that are no longer measured are not failures.
- `check --against REF`: also exit 1 if any key's budget in the working tree is
  looser than in the same budget file at git `REF` (read with `git show`), or
  the file's direction changed. Keys added or removed since `REF` are allowed:
  a removed key that still exists fails the plain check as unbudgeted.
  A loosening listed in the metric's `accepted` file is printed and passes
  (see [Accepted loosenings](#accepted-loosenings)).
- `tighten`: for each measured key, set the budget to the current value where
  that is stricter, add keys with no budget at their current value, and drop
  budget keys no longer measured. It never loosens an existing budget.
- `report [--json]`: one row per key with value, budget and status (`ok`,
  `better`, `worse`, `new`, `gone`).

Exit status 2 is a configuration, adapter or git error.

## Budget files

```json
{
 "direction": "lower",
 "budgets": {
  "dsp::product": 2.0,
  "unknown": Infinity
 }
}
```

One key per line, sorted, so diffs and merges stay small. `Infinity` (Python's
JSON extension) records an unbounded value; any finite value later tightens it.

## Merging

`merge-driver %O %A %B [%P]` merges budget files three ways. A key present on
both sides takes the stricter value; a key on one side only is kept if that side
added it and dropped if the other side removed it. Mismatched directions are a
conflict (exit 1).

```sh
git config merge.virtuous-cycles.driver 'virtuous-cycles merge-driver %O %A %B %P'
git config merge.virtuous-cycles.name 'keep the stricter budget per key'
```

`.gitattributes`:

```
budgets/*.json merge=virtuous-cycles
```

## Accepted loosenings

A budget sometimes has to get looser on purpose. The metric's `accepted` file
records each such loosening for review, in the PR that makes it:

```toml
[[metric]]
name = "readability"
adapter = "json"
budget = "budgets/readability.json"
accepted = "budgets/readability.accepted.json"
```

```json
{"parse:cognitive-complexity": {"from": 27, "to": 31, "reason": "inlined the tokenizer"}}
```

With `check --against REF`, a loosening of a key from `was` (at `REF`) to `now`
passes only if the file lists that key with `from` equal to `was` and `to` equal
to `now`; it prints `<metric>: <key>: budget loosened <was> -> <now>, accepted:
<reason>`. Any other loosening fails as before. An entry whose key is not
loosened against `REF`, or whose `from` is not `REF`'s budget (including when
`REF` has no budget file), is stale and fails, so once the loosening reaches
the base branch the entry must be removed (leaving `{}`). A missing file
accepts nothing. The path is relative to the config file, like `budget`; plain
`check` ignores it.

## CI

On pull requests, check values and that no budget was loosened relative to the base:

```sh
virtuous-cycles check --against origin/${GITHUB_BASE_REF}
```

Developers run `virtuous-cycles tighten` after an improvement and commit the
budget change.
