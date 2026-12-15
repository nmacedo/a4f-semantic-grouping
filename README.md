# Alloy4Fun Semantic Grouping

This tool groups Alloy4Fun submissions by semantic equivalence for each
challenge predicate, then checks each group against the challenge oracle. It
also computes groups under assumptions drawn from oracle-correct preceding
challenge predicates.

Equivalence is bounded by the chosen Alloy scopes; it is not a proof of
equivalence at all scopes. Runs can take hours at larger scopes.

## Setup

Requirements:

- Python 3.12 or later and a JDK 17 or later available to JPype.
- An AlloyTools 6.3.0 JAR, obtained separately.
- An Alloy4Fun model export and a requirements dataset, obtained separately.

Install dependencies and compile the Java expression-key classes:

```sh
python -m pip install -r requirements.txt
mkdir -p build/java
javac -cp alloytools.jar -d build/java java/*.java
```

Replace `alloytools.jar` with the path to your JAR. Recompile after changing
the Java sources or JAR. The JAR, input data and generated results are not
included in this repository.

The MIT license in this repository applies to its original source and
documentation only; separately obtained AlloyTools software and input datasets
remain subject to their own terms.

## Inputs

The model export is gzip-compressed JSON Lines, with one object per line. Each
model needs `_id`, `original` and `code`; runnable submissions also need `sat`
and `cmd_n`. Entries without an execution or with `sat = -1` are not grouped.

The requirements dataset is a JSON array of models with `id` and `requirements`
fields. Each requirement has a `pred` field naming a challenge predicate.
Requirements are processed in the order given; earlier correct predicates
provide assumptions for later ones.

## Group submissions

```sh
python semantic_grouping.py --scope 2 --bitwidth 4 --maxseq 2 --max-steps 10 \
  --output results --dataset dataset.json alloytools.jar models.json.gz \
  MODEL_ID [MODEL_ID ...]
```

Options must precede the JAR, database and model IDs. The default output
directory is `results`, and the default dataset is `dataset.json`.

The default overall scope, integer bitwidth, maximum sequence length and
maximum temporal trace length are 3, 3, 3 and 10 respectively. The settings
apply to equivalence and oracle checks; temporal bounds apply only to temporal
commands. The oracle command's formula is retained, but its original scopes
and `expect` annotation are replaced or removed.

One JSON file is written per challenge and scope:
`{original}_{cmd}_{scope}.json`. Files record the bounds, grouped and skipped
entry counts, bare semantic groups (`groups_bare`) and groups formed under
assumptions (`groups_pres`). Their `correct` flags record oracle-check results.
The script also writes a timestamped statistics file.

Completed files with matching bounds are skipped on restart. Earlier results
for the same model and scope must be present to recover assumptions; missing
or incompatible prerequisites stop the run. Use separate output directories
for different bound configurations, as filenames only encode the overall
scope. Result files are written atomically, so an interrupted challenge is
recomputed on restart.

### Skipped submissions

Each newly processed challenge also writes a rejection report to
`rejections/{original}_{cmd}_{scope}.json` within the output directory. Reports
contain entry IDs, reasons and details for submissions skipped during grouping:
submitted-model parse errors, calls to local helpers, standalone parse errors
in the original model, and missing challenge predicates. These are not oracle
verdicts.

To generate reports without grouping or solver checks, add `--dry-run` to the
grouping command and use the same inputs and bounds. Dry runs recheck every
challenge, even when group results exist, and replace matching rejection
reports. Normal runs that skip existing group results do not generate missing
reports.

### Assumption limitation

The grouping assumptions are selected from oracle-correct groups of earlier
challenges. An oracle may use additional constraints not present in these
assumptions, so multiple assumption-based groups can pass the oracle without
being equivalent under the grouping assumptions. The script uses the first
correct group as the assumption for later challenges and warns if there are
multiple choices. Later results can depend on that choice.

## Merge results

```sh
python merge_reqs_groups.py results requirements.json \
  --output merged_dataset.json --scope 2 --threshold 2
```

The merger adds an `oracle` expression and an `erroneous` expression list to
matched requirements. By default, incorrect groups with at least two entries
are included. Requirements without matching results and models without
remaining requirements are removed. Use `--assumptions` for assumption-based
groups, or `--forcestatic --jar alloytools.jar` to exclude temporal groups.
The merger writes `merging_stats.txt` in the current directory.
