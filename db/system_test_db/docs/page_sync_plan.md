# How /testcase, /testcase-auto-rate, /query and /resource stay in sync

## The rule
One module decides what a case, a family and a done test are: `case_catalog.py`.
Input is `/testcase/data.json` (the spec). Nothing else counts cases.

- case = a spec row with at least one block that is not `invalid`
- family = the id prefix
- done block = a block with `life == online`; its `ready_test` is the test name that proves it
- the summary line every page prints:
  `Cases N | Families N | Done Windows N | Done macOS N | Done families N`

## What happens when something new arrives

| New thing | What happens | What a person does |
|---|---|---|
| A new case in the spec (`testcase_api.py add`) | `data.json` changes, all four pages show the new count at the next page build. | Nothing. |
| A case goes `online` with a `ready_test` | The name is added to the done list on `/query` and `/resource` ("no result yet" until a result arrives). | Put the real test function name in `ready_test`, not a file name. |
| A new test result for a listed name | Ingest stores a Windows `test_x` as `test_x_win` (`ingest.stored_test_name`); the lists look a name up through the same canonical name. | Nothing. |
| A result whose name no spec row maps to | It shows in the collapsed "Other names" group, so nothing is hidden. | Fix the spec `ready_test` or the test name. |
| A mac or Windows name with a wrong suffix, a shared name, a file name | `case_catalog.odd_ready_tests` lists it. | Fix the spec row through `testcase_api.py set`. |

## The guard
`report_servers_status.py` runs `sync_check.py` after every deploy. It prints `SYNC: OK`, or one line per problem and
`STATUS: PROBLEM`. It checks that:
1. `data.json` carries a summary equal to the one recomputed from its own cases;
2. `/query` and `/resource` print the same summary line;
3. the done names listed on `/query` and `/resource` equal `done_tests(payload)`;
4. `/testcase` and `/testcase-auto-rate` have the element that draws the line from `data.json`.

## Rules for code changes
- A page never counts cases itself. It calls `case_catalog`.
- A new page that lists cases or tests must be added to `sync_check.py` in the same change.
- Names are matched through `testname.canonical_name`, never by string equality with the DB column.
- The embedded `cases.json` in `testcase/index.html` is only a fallback; the live fetch overrides it.
