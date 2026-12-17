# Alloy4Fun Semantic Grouping

This tool groups [Alloy4Fun](https://alloy4fun.inesctec.pt/) submissions by
semantic equivalence for each exercise predicate, then checks each group
against that exercise's oracle. It also computes groups under assumptions
drawn from oracle-correct predicates in preceding exercises. In Alloy4Fun, a
challenge is a model that may contain several exercises; each exercise has its
own command and predicate.

Equivalence is bounded by the chosen Alloy scopes; it is not a proof of
equivalence at all scopes. Runs can take hours at larger scopes.

## Data and results

This GitHub repository contains the grouping scripts and their documentation;
it does not contain Alloy4Fun exports, requirements datasets, or computed
grouping results. Obtain the source submissions from the
[Alloy4Fun Dataset for 2025/26 on Zenodo](https://doi.org/10.5281/zenodo.25297510)
and build the requirements dataset separately for your own Alloy4Fun models.

## Setup

Requirements:

- Python 3.12 or later and a JDK 17 or later available to JPype.
- An [AlloyTools](https://alloytools.org/) 6.3.0 JAR, available from its [download page](https://alloytools.org/download.html) or [source repository](https://github.com/AlloyTools/org.alloytools.alloy).
- An [Alloy4Fun Dataset](https://doi.org/10.5281/zenodo.25297510); consult its record for dataset files.
- A requirements dataset, obtained separately.

Install dependencies and compile the Java expression-key classes:

```sh
python -m pip install -r requirements.txt
mkdir -p build/java
javac -cp alloytools.jar -d build/java java/*.java
```

Replace `alloytools.jar` with the path to your JAR. Recompile after changing
the Java sources or JAR.

The MIT license in this repository applies to its original source only; separately
obtained software and input datasets remain subject to their own terms.

## Inputs

The model export is gzip-compressed JSON Lines, with one object per line. Each
model needs `_id`, `original` and `code`; runnable submissions also need `sat`
and `cmd_n`. Entries without an execution or with `sat = -1` are not grouped.

The requirements dataset is a JSON array of models with `id` and `requirements`
fields. Each requirement has a `pred` field naming an exercise predicate.
Requirements are processed in the order given; predicates from earlier
exercises that pass their oracles provide assumptions for later ones.

## Group submissions

```sh
python semantic_grouping.py --scope 2 --bitwidth 4 --maxseq 2 --max-steps 10 \
  --output results --dataset dataset.json alloytools.jar models.json.gz \
  MODEL_ID [MODEL_ID ...]
```

Options must precede the JAR, database and model IDs. The default output
directory is `results`, and the default dataset is `dataset.json`.

The default overall scope, integer bitwidth, maximum sequence length and
maximum temporal trace length are 3, 4, 3 and 10 respectively (the default
values used by the Alloy Analyzer). The settings apply to equivalence and
oracle checks; temporal bounds apply only to temporal commands.

One JSON file is written per exercise and scope:
`{original}_{cmd}_{scope}.json`. Files record the bounds, grouped and skipped
entry counts, and the equivalence groups. `semantic_groups` contains groups
formed without assumptions from previous exercises; each group's `elems`
contains its syntactic variants. `assumption_groups` contains groups formed
with those assumptions. Both group types have a `correct` flag recording the
oracle-check result.
The script also writes a timestamped statistics file.

Completed files with matching bounds are skipped on restart. Earlier results
for the same model and scope must be present to recover assumptions; missing
or incompatible prerequisites stop the run. Result files are written atomically, so an interrupted exercise is
recomputed on restart.

### Skipped submissions

Each newly processed exercise also writes a rejection report to
`rejections/{original}_{cmd}_{scope}.json` within the output directory. Reports
contain entry IDs, reasons and details for submissions skipped during grouping:
submitted-model parse errors, calls to local helpers, standalone parse errors
in the original model, and missing exercise predicates.

To generate reports without grouping or solver checks, add `--dry-run` to the
grouping command and use the same inputs and bounds. Dry runs recheck every
exercise, even when group results exist, and replace matching rejection
reports. Normal runs that skip existing group results do not generate missing
reports.

### Assumption limitation

The grouping assumptions are selected from oracle-correct groups of earlier
exercises. An exercise's oracle may use additional constraints not present in
these assumptions, so multiple assumption-based groups can pass the oracle
without being equivalent under the grouping assumptions. The script uses the
first correct group as the assumption for later exercises and warns if there
are multiple choices. Later results can depend on that choice when the
exercise commands do not carry the same constraints forward.

For instance, consider the following exercise that happens to ignore existence of `C` atoms:
```alloy
sig A {}
sig B, C {} in univ {}
pred oracle1 { B in A }
pred submission1 {  }
check { no C implies (oracle1 iff submission1)}
```
Under `no C`, both , both `B in A`and `B = A`will be considered correct submissions; the script will arbitrarily select one of them as assumption for the succeeding exercises. If the succeeding exercises are not incremental, and drop the `no C` constraint, the selection of the assumption will affect results (since in the presence of `C`atoms, `B in A`and `B = A`are no longer equivalent)
## Merge results

Run the merger after grouping:

```sh
python merge_reqs_groups.py results requirements.json \
  --output merged_dataset.json --scope 2 --threshold 2
```

The merger reads the result JSON files from `results` and the requirements
dataset from `requirements.json`, then writes the updated dataset to
`merged_dataset.json`. For each requirement with a matching result at the
selected scope, it uses `semantic_groups` by default or `assumption_groups`
when `--assumptions` is specified.

If at least one group passes the oracle check, the first such group's
representative predicate is added to the requirement as `oracle`. Incorrect
groups are added to `erroneous` only when their entry count meets
`--threshold` (default: 2); the threshold does not filter correct groups.
Requirements without a matching result are removed, as are models left with
no requirements. If a matching result has no oracle-correct group, that
requirement is left unchanged.

Use `--forcestatic --jar alloytools.jar` to exclude temporal groups; this
option requires the Alloy Analyzer JAR path. `--scope` selects which scope's
results are used for the merge (default: 3); it does not run grouping at that
scope. The merger writes `merging_stats.txt` in the current directory.
