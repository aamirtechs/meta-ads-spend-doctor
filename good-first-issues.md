# Good first issues

Seeded issues for new contributors. File each one on GitHub with
the `good first issue` and `help wanted` labels.

## 1. Size the zero-result waste list

Title: Add a --top flag to size the zero-result waste list

Description: The text and JSON reports always list the
top ten zero-result rows by wasted spend, which is the
right default for a client summary but too short for a
large account cleanup and too long for a one-line CI
log. Add a `--top N` flag that sets how many ranked
zero-result rows the report lists, so `--top 25` shows
the full fixing queue in the report and `--top 0` hides
the list while keeping the zero-result spend total and
row count. The `--waste-out` CSV already writes every
row and does not change.

Difficulty: Easy

Acceptance criteria: `--top 3` on the sample lists
exactly 3 rows in the text report and 3 entries in the
JSON `top_wasted_rows`, with running totals unchanged;
`--top 0` lists none but still reports zero-result
spend 2825.00 across 5 rows; running without `--top`
on the three bundled examples is byte-identical to
today; a negative value is treated as 0, like
`--max-examples`; tests cover the 3, 0, negative and
default cases.

## 2. Flag near-duplicate object names

Title: Warn on campaign, ad set and ad names that differ only by punctuation

Description: Duplicate name variants are caught when
two spellings match after case and whitespace are
folded, so `Shoes Sale` and `shoes  sale` collide. Two
campaigns named `Shoes Sale` and `Shoes-Sale` do not,
even though anyone reading Ads Manager, a spreadsheet
lookup that strips punctuation, or a client report will
treat them as the same campaign. Add a
`near_duplicate_name` warning for names that become
identical once every character that is not a letter or
digit is dropped, while leaving case and spacing
variants as the existing `duplicate_name_variant`
warning and not double reporting a pair under both
codes.

Difficulty: Easy

Acceptance criteria: a fixture holding `Shoes Sale`
and `Shoes-Sale` campaigns reports one
`near_duplicate_name` warning naming both spellings; a
case variant pair still reports only
`duplicate_name_variant`; the three bundled examples
report exactly as before; tests cover the punctuation
pair, the case pair, and a pair that differs by a real
word.

## 3. Read re-saved exports in other encodings

Title: Add an --encoding flag for latin-1 and windows-1252 exports

Description: The export is opened as UTF-8 only, so an
Ads Manager file re-saved by a spreadsheet in latin-1
or windows-1252, which is how accented campaign names
often arrive from a European Excel, fails with a decode
error and cannot be audited at all. Add an
`--encoding NAME` flag that opens the CSV with the
named encoding instead, so those exports audit with the
names intact. UTF-8 with an optional byte order mark
stays the default.

Difficulty: Easy

Acceptance criteria: a latin-1 fixture with an
accented campaign name audits cleanly with
`--encoding latin-1` and the name prints intact; the
same fixture without the flag exits 2 with a clean
decode error instead of a traceback; an unknown
encoding name is a usage error with exit 2; running
without the flag on the three bundled examples is
byte-identical to today; tests cover the latin-1,
default and unknown cases.

## 4. Add a second-file diff mode

Title: Add a diff mode comparing two Ads Manager exports

Description: Add a `--diff OLD.csv` flag that compares
two exports by campaign, ad set, ad, day and breakdown
values and reports slices added, slices removed, and
slices whose spend, results or cost per result changed
since the old export. A weekly account check then
answers "what did pausing the waste actually save, and
what is new" without a spreadsheet VLOOKUP session.
The normal audit of the new file still runs, and the
diff reports the change in zero-result spend between
the two files as its headline number.

Difficulty: Medium

Acceptance criteria: diffing the sample against the
clean file lists the added and removed slices; a
changed spend on a shared slice is reported with old
and new values; JSON gains a `diff` block including
the zero-result spend change; running without
`--diff` is byte-identical to today; tests cover
added, removed, changed and unchanged slices.
