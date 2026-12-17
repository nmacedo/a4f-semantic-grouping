import argparse
import datetime
import gzip
import json
import logging
import os
import pathlib
import re
import time

import jpype
import jpype.imports  # Registers the import hook used for Alloy's Java packages.
from jpype import JException
from tqdm import tqdm

logger = logging.getLogger("semantic_grouping")

def parseArgs():
    """Parse command-line arguments."""
    def alloy_bound(value):
        bound = int(value)
        if bound < 0:
            raise argparse.ArgumentTypeError("must be a non-negative integer")
        return bound

    parser = argparse.ArgumentParser(description="Script for grouping semantically and syntactically equivalent Alloy predicates")
    parser.add_argument("jar", help="AlloyTools jar path")
    parser.add_argument("entries", help="JSON entry database path")
    parser.add_argument("originals", nargs=argparse.REMAINDER, help="Ids for the models to process")

    parser.add_argument("-o", "--output", help="Output folder path (default=results)", default="results")
    parser.add_argument("-s", "--scope", help="Scope for equivalence tests (default=3)", default=3, type=alloy_bound)
    parser.add_argument("--bitwidth", help="Integer bitwidth (default=4)", default=4, type=alloy_bound)
    parser.add_argument("--maxseq", help="Maximum seq length (default=3)", default=3, type=alloy_bound)
    parser.add_argument("--max-steps", help="Maximum temporal trace length (default=10)", default=10, type=alloy_bound)
    parser.add_argument("--dataset", help="Requirements dataset defining challenge order (default=dataset.json)", default="dataset.json")
    parser.add_argument("--dry-run", action="store_true", help="Record skipped submissions without grouping or solver checks")

    return parser.parse_args()

def getEntries(original, db):
    """Load submissions and executable challenge entries for one original model."""
    models = {}
    models_challenge = {}
    pattern = re.compile(f'"original":\\s*"{re.escape(original)}"')
    with gzip.open(db, "rt", encoding="utf-8") as file:

        data = map(json.loads, filter(pattern.search, file))

        for entry in data:
            models[entry["_id"]] = entry
            # group entries by cmd
            if "sat" in entry: # execution
                if entry["sat"] != -1: # no error while executing
                    models_challenge.setdefault(entry["cmd_n"],[]).append(entry["_id"])

    if original not in models:
        raise ValueError(f"Model {original!r} has no entry with that _id in {db}")

    return models, models_challenge


def parse_alloy(code):
    """Parse Alloy source from memory.

    CompUtil.parseEverything_fromString writes a temp file per call and only deletes it (and
    frees its registry entry) at JVM exit, which exhausts disk and memory in long runs.
    """
    from edu.mit.csail.sdg.parser import CompUtil

    name = "/in-memory/model.als"
    sources = jpype.JClass("java.util.HashMap")()
    sources.put(name, code)
    return CompUtil.parseEverything_fromFile(None, sources, name)


def processOriginal(models, original):
    """Return the original model's commands and a map from command label to its empty challenge predicate."""
    funcs_challenge = {}
    original_world = parse_alloy(models[original]["code"])
    original_commands = list(original_world.getAllCommands())
    # identify all commands that call an empty predicate
    for cmd in original_commands:
        for call in cmd.formula.findAllFunctions():
            if is_empty_predicate(call):
                funcs_challenge[cmd.label] = call

    return original_commands, funcs_challenge


def is_empty_predicate(func):
    """Return whether a function declaration is an empty predicate."""
    from edu.mit.csail.sdg.ast import ExprConstant
    return bool(func.isPred and func.getBody().isSame(ExprConstant.TRUE))


def assumptions_from_previous_results(model_id, previous_requirements, output, scope, bitwidth, maxseq, max_steps):
    """Load prior oracle-correct predicates from per-challenge result files."""
    assumptions = []
    for requirement in previous_requirements:
        pred = requirement["pred"]
        command = pred.rsplit("/", 1)[-1]
        result_path = os.path.join(output, f"{model_id}_{command}_{scope}.json")
        if not os.path.exists(result_path):
            raise FileNotFoundError(
                f"Missing prerequisite result for {model_id} - {pred} at scope {scope}: {result_path}"
            )

        with open(result_path, "r", encoding="utf-8") as file:
            result = json.load(file)
        expected = {
            "original": model_id,
            "pred": pred,
            "scope": scope,
            "bitwidth": bitwidth,
            "maxseq": maxseq,
            "max_steps": max_steps,
        }
        if any(result.get(key) != value for key, value in expected.items()):
            raise ValueError(f"Result metadata does not match prerequisite {model_id} - {pred} at scope {scope}")

        correct_groups = [group for group in result["assumption_groups"] if group["correct"]]
        if not correct_groups:
            raise ValueError(f"No oracle-correct assumption group in prerequisite result {result_path}")

        if len(correct_groups) > 1:
            ignored = ", ".join(group["id"] for group in correct_groups[1:])
            logger.warning(
                f"{model_id} - {pred} has {len(correct_groups)} oracle-correct assumption groups at scope {scope}; "
                f"using {correct_groups[0]['id']} as assumption (ignoring {ignored}). "
                "Later grouping under assumptions depends on this choice."
            )

        bare_groups = {group["id"]: group for group in result["semantic_groups"]}
        group_id = correct_groups[0]["groups"][0]
        assumptions.append(bare_groups[group_id]["elems"][0]["code"])

    return "\n\n".join(assumptions)


def main():
    """Group submissions and write one result file per challenge and scope."""
    args = parseArgs()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if not os.path.exists(args.output):
        os.makedirs(args.output)

    if not args.dry_run:
        with open(stats_file(args.output), "w") as fp:
            fp.write("model\tcmd\tentries\tskipped\tsyntactic\tsemantic\tassumes\tscope\tbitwidth\tmaxseq\tmax_steps\tduration\n")

    with open(args.dataset, "r", encoding="utf-8") as file:
        dataset = json.load(file)
    dataset_models = {model["id"]: model for model in dataset}

    jpype.startJVM(classpath=[args.jar, str(pathlib.Path(__file__).resolve().parent / "build" / "java")])
    for original_id in args.originals:
        if original_id not in dataset_models:
            raise ValueError(f"Model {original_id!r} was not found in {args.dataset}")
        original_models, models_challenges = getEntries(original_id, args.entries)
        original_commands, funcs_challenge = processOriginal(original_models, original_id)
        commands_by_pred = {
            str(funcs_challenge[str(command.label)].label): command
            for command in original_commands
            if str(command.label) in funcs_challenge
        }
        requirements = dataset_models[original_id]["requirements"]
        for requirement_index, requirement in enumerate(requirements):
            pred_label = requirement["pred"]
            if pred_label not in commands_by_pred:
                raise ValueError(f"Predicate {pred_label!r} from {args.dataset} was not found in model {original_id}")
            challenge_cmd = commands_by_pred[pred_label]
            challenge_label = str(challenge_cmd.label)
            challenge_models = models_challenges.get(challenge_label, [])
            challenge_obj = Challenge(
                challenge_cmd,
                pred_label,
                challenge_models,
                original_models[original_id],
                args.scope,
                args.bitwidth,
                args.maxseq,
                args.max_steps,
            )

            start = time.time()

            if args.dry_run:
                logger.info(f"Checking skipped submissions for {original_id} - {challenge_label} with {len(challenge_models)} entries")
                for entry in tqdm(challenge_models, desc=f"{original_id} - {challenge_label}", unit="entries"):
                    challenge_obj.validate_entry(original_models[entry])
                challenge_obj.dump_rejections(args.output)
                continue

            if os.path.exists(challenge_obj.output_file(args.output)):
                with open(challenge_obj.output_file(args.output), "r", encoding="utf-8") as file:
                    result = json.load(file)
                expected_settings = {
                    "scope": args.scope,
                    "bitwidth": args.bitwidth,
                    "maxseq": args.maxseq,
                    "max_steps": args.max_steps,
                }
                if all(result.get(key) == value for key, value in expected_settings.items()):
                    logger.info(f"{original_id} - {challenge_label} already processed with matching solver settings, skipping")
                    continue
                logger.info(f"{original_id} - {challenge_label} has stale or legacy solver settings, recomputing")

            assumptions = assumptions_from_previous_results(
                original_id,
                requirements[:requirement_index],
                args.output,
                args.scope,
                args.bitwidth,
                args.maxseq,
                args.max_steps,
            )
            logger.info(f"Checking submission equivalence for {original_id} - {challenge_label} with {len(challenge_models)} entries")
            for entry in tqdm(challenge_models, desc=f"{original_id} - {challenge_label}", unit="entries"):
                challenge_obj.group(original_models[entry])

            logger.info(f"Checking submission equivalence with assumptions for {original_id} - {challenge_label} with {len(challenge_models)} entries")
            for group in tqdm(challenge_obj.groups_bare.values(), desc=f"{original_id} - {challenge_label}", unit="groups"):
                challenge_obj.pres(group, assumptions)

            logger.info(f"Checking equivalence groups against oracle for {original_id} - {challenge_label} with {len(challenge_obj.groups_bare)} semantic groups and {len(challenge_obj.groups_pres)} pre-groups")
            for group in tqdm(challenge_obj.groups_bare.values(), desc=f"{original_id} - {challenge_label}", unit="groups"):
                challenge_obj.oracle(group)

            logger.info(f"Checking equivalence groups with assumptions against oracle for {original_id} - {challenge_label} with {len(challenge_obj.groups_bare)} semantic groups and {len(challenge_obj.groups_pres)} pre-groups")
            for group in tqdm(challenge_obj.groups_pres.values(), desc=f"{original_id} - {challenge_label}", unit="groups"):
                challenge_obj.oracle(group)

            # Not necessarily an error: the oracle premises are stronger than the assumptions.
            for pre_group in challenge_obj.groups_pres.values():
                verdicts = {challenge_obj.groups_bare[g].valid for g in pre_group.groups}
                if len(verdicts) > 1:
                    logger.warning(
                        f"{original_id} - {challenge_label} pre-group {pre_group.id} merges bare groups with different oracle verdicts "
                        f"at scope {args.scope}; the oracle premises are stronger than the assumptions."
                    )

            if challenge_obj.errors != []:
                logger.error(
                    f"{original_id} - {challenge_label}: Java failed to parse {len(challenge_obj.errors)} entries "
                    f"(skipped; this shouldn't happen, the DB has been filtered for successful executions): {challenge_obj.errors}"
                )
            if challenge_obj.standalone_errors != []:
                logger.error(
                    f"{original_id} - {challenge_label}: {len(challenge_obj.standalone_errors)} entries skipped because "
                    f"their predicates could not be parsed in the original model: {challenge_obj.standalone_errors}"
                )
            if challenge_obj.warns != []:
                logger.warning(
                    f"{original_id} - {challenge_label}: {len(challenge_obj.warns)} entries skipped because they did not have "
                    f"standalone predicates (used helper predicates/functions): {challenge_obj.warns}"
                )

            duration = round(time.time() - start)
            challenge_obj.dump_rejections(args.output)
            challenge_obj.dumpJSON(duration, args.output)

    jpype.shutdownJVM()

class SemanticEntry():
    """One submission: raw predicate text, syntactic key and temporal flag."""

    def __init__(self, entry_id, raw_func, syntactic_key, temporal):
        self.entry_id = entry_id
        self.raw_func = raw_func
        self.syntactic_key = syntactic_key
        self.temporal = temporal

class SemanticGroup():
    """Submissions equivalent without assumptions (`sN`); `valid` is the oracle verdict."""

    def __init__(self, id):
        self.id = "s" + str(id)
        self.valid = None
        self.entries = []
        self.temporal = True

    def add(self, entry):
        self.entries.append(entry)
        if not entry.temporal:
            self.temporal = False

    def count(self):
        return len(self.entries)

class PreGroup():
    """Semantic groups equivalent under the assumptions (`pN`); `valid` is the oracle verdict."""

    def __init__(self, id):
        self.id = "p"+str(id)
        self.valid = None
        self.groups = []

    def count(self):
        return len(self.groups)

date = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
def stats_file(output):
    """Path of the run summary file; the timestamp is fixed per process."""
    return f'{output}/grouping_stats_{date}.txt'


def configured_command(command, scope, bitwidth, maxseq, max_steps):
    """Apply the script's solver bounds to an Alloy command."""
    from edu.mit.csail.sdg.ast import Command

    return Command(
        command.check,
        int(scope),
        int(bitwidth),
        int(maxseq),
        1 if max_steps > 0 else -1,
        int(max_steps),
        command.commandKeyword,
        command.formula,
    )


def solver_finds_instance(code, scope, bitwidth, maxseq, max_steps, command_label=None):
    """Run a configured command of `code` and return whether an instance was found.

    Uses the last command of the model, or the command with `command_label`.
    """
    from edu.mit.csail.sdg.parser import CompUtil
    from edu.mit.csail.sdg.translator import A4Options, TranslateAlloyToKodkod

    world = parse_alloy(code)
    if command_label is None:
        cmds = world.getAllCommands()
        if cmds.size() == 0:
            raise ValueError("No Alloy command found in generated model")
        command = cmds.get(cmds.size() - 1)
    else:
        command = next((candidate for candidate in world.getAllCommands() if candidate.label == command_label), None)
        if command is None:
            raise ValueError(f"Command {command_label!r} not found in model")

    command = configured_command(
        command,
        scope,
        bitwidth,
        maxseq,
        max_steps if CompUtil.isTemporalModel(world.getAllReachableSigs(), command) else -1
    )
    return TranslateAlloyToKodkod.execute_command(None, world.getAllReachableSigs(), command, A4Options()).satisfiable()


def predicate_body_span(code, func, include_braces):
    """Character offsets of a predicate body in `code`, with or without its braces.

    Alloy positions are 1-based and the body position spans the braces.
    """
    ps = func.getBody().pos()
    lines = code.splitlines(keepends=True)

    def to_index(line, col):
        return sum(len(l) for l in lines[:line]) + col

    shift = 1 if include_braces else 0
    return to_index(ps.y - 1, ps.x - shift), to_index(ps.y2 - 1, ps.x2 - 1 + shift)


class Challenge():
    """All submissions for one challenge predicate of one model, at one scope."""

    def __init__(self, cmd, pred, models_challenge, original_entry, scope, bitwidth, maxseq, max_steps):
        self.cmd_label = str(cmd.label)
        self.pred = pred
        self.models = models_challenge
        self.original_entry = original_entry
        self.scope = scope
        self.bitwidth = bitwidth
        self.maxseq = maxseq
        self.max_steps = max_steps
        self.groups_bare = {}
        self.groups_pres = {}
        self.warns = []
        self.errors = []
        self.standalone_errors = []
        self.rejections = []

    def output_file(self, output):
        return f'{output}/{self.original_entry["_id"]}_{self.cmd_label}_{self.scope}.json'

    def validate_entry(self, entry):
        """Return the predicate and its body, or record why the submission was skipped."""
        entry_code = entry["code"]
        try:
            entry_world = parse_alloy(entry_code)
        except JException as error:
            self.errors.append(entry["_id"])
            self.rejections.append({"id": entry["_id"], "reason": "parse_error", "detail": str(error)})
            return None

        for entry_func in entry_world.getAllFunc():
            if entry_func.label == self.pred:
                # if it calls any other local predicate ignore (but it may call util modules)
                for x in list(entry_func.getBody().findAllFunctions()):
                    if x.label.split("/")[0] == "this":
                        self.warns.append(entry["_id"])
                        self.rejections.append({"id": entry["_id"], "reason": "local_helper", "detail": str(x.label)})
                        return None
                start, end = predicate_body_span(entry_code, entry_func, include_braces=True)
                entry_raw_func = entry_code[start:end]
                test_standalone = f"check {{ {entry_raw_func} }} for {self.scope} but {self.bitwidth} int, {self.maxseq} seq, {f'1..{self.max_steps} steps' if self.max_steps > 0 else ''}"
                new_code_standalone = self.original_entry["code"] + "\n" + test_standalone
                try:
                    parse_alloy(new_code_standalone)
                except JException as error:
                    self.standalone_errors.append(entry["_id"])
                    self.rejections.append({"id": entry["_id"], "reason": "standalone_parse_error", "detail": str(error)})
                    return None
                return entry_func, entry_raw_func

        self.rejections.append({"id": entry["_id"], "reason": "missing_predicate", "detail": self.pred})
        return None

    def group(self, entry):
        """Group an eligible entry by equivalence without assumptions."""
        validated = self.validate_entry(entry)
        if validated is None:
            return
        entry_func, entry_raw_func = validated
        entry_syntactic_key = str(jpype.JClass("ExprKey").key(entry_func.getBody()))
        group_keys = sorted(self.groups_bare, key=lambda x: -self.groups_bare[x].count())
        found = False

        for groupk in group_keys:
            group = self.groups_bare[groupk]
            test = f"check {{ ({entry_raw_func}) iff ({group.entries[0].raw_func}) }} for {self.scope} but {self.bitwidth} int, {self.maxseq} seq, {f'1..{self.max_steps} steps' if self.max_steps > 0 else ''}"
            new_code = self.original_entry["code"] + "\n" + test

            if not solver_finds_instance(
                new_code,
                self.scope,
                self.bitwidth,
                self.maxseq,
                self.max_steps,
            ):
                found = True
                group.add(SemanticEntry(entry["_id"], entry_raw_func, entry_syntactic_key, entry_func.getBody().hasTemporal()))
                break

        if not found:
            grp = SemanticGroup(len(self.groups_bare))
            self.groups_bare[grp.id] = grp
            self.groups_bare[grp.id].add(SemanticEntry(entry["_id"], entry_raw_func, entry_syntactic_key, entry_func.getBody().hasTemporal()))

    def dump_rejections(self, output):
        """Atomically write skipped submissions and their reasons."""
        result = {
            "original": self.original_entry["_id"],
            "cmd": self.cmd_label,
            "pred": self.pred,
            "scope": self.scope,
            "bitwidth": self.bitwidth,
            "maxseq": self.maxseq,
            "max_steps": self.max_steps,
            "entry_count": len(self.models),
            "rejected": self.rejections,
        }
        rejection_dir = pathlib.Path(output) / "rejections"
        rejection_dir.mkdir(parents=True, exist_ok=True)
        final_path = rejection_dir / pathlib.Path(self.output_file(output)).name
        tmp_path = str(final_path) + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as file:
            json.dump(result, file, indent=4)
        os.replace(tmp_path, final_path)

    def pres(self, group, assumptions):
        """
        Group semantic groups given the pre assumptions.
        """

        found = False
        for pre_group in self.groups_pres.values():
            cand = self.groups_bare[pre_group.groups[0]].entries[0]
            test = f"check {{ ({group.entries[0].raw_func}) iff ({cand.raw_func}) }} for {self.scope} but {self.bitwidth} int, {self.maxseq} seq, {f'1..{self.max_steps} steps' if self.max_steps > 0 else ''}"
            fact = f"fact {{ {assumptions} }}"
            new_code = self.original_entry["code"] + "\n" + fact + "\n" + test

            if not solver_finds_instance(
                new_code,
                self.scope,
                self.bitwidth,
                self.maxseq,
                self.max_steps,
            ):
                found = True
                pre_group.groups.append(group.id)
                break

        if not found:
            grp = PreGroup(len(self.groups_pres))
            self.groups_pres[grp.id] = grp
            self.groups_pres[grp.id].groups.append(group.id)
        
    def oracle(self, group):
        """
        Mark the group as valid or invalid by running the original command.
        """
        original_code = self.original_entry["code"]
        original_world = parse_alloy(original_code)
        original_funcs = original_world.getAllFunc()
        func = next((candidate for candidate in original_funcs if candidate.label == self.pred), None)
        if func is None:
            raise ValueError(
                f"Challenge predicate {self.pred!r} not found in model {self.original_entry['_id']}"
            )
        start, end = predicate_body_span(original_code, func, include_braces=False)

        if type(group) == PreGroup:
            cand = self.groups_bare[group.groups[0]].entries[0]
        else:
            cand = group.entries[0]
        aux = original_code[:start] + cand.raw_func + original_code[end:]
        group.valid = not solver_finds_instance(
            aux,
            self.scope,
            self.bitwidth,
            self.maxseq,
            self.max_steps,
            command_label=self.cmd_label,
        )


    def dumpJSON(self, duration, output):
        """Append a stats line and atomically write the result JSON."""
        json_dict = {}
        json_dict["original"] = self.original_entry["_id"]
        json_dict["cmd"] = self.cmd_label
        json_dict["pred"] = self.pred
        grouped = sum(len(group.entries) for group in self.groups_bare.values())
        json_dict["entry_count"] = grouped
        # parse errors, predicates using helper predicates/functions, or missing predicate
        json_dict["skipped_count"] = len(self.models) - grouped
        json_dict["syntactic_count"] = sum(len({x.syntactic_key for x in group.entries}) for group in self.groups_bare.values())
        json_dict["semantic_count"] = len(self.groups_bare)
        json_dict["assumes_count"] = len(self.groups_pres)
        json_dict["scope"] = self.scope
        json_dict["bitwidth"] = self.bitwidth
        json_dict["maxseq"] = self.maxseq
        json_dict["max_steps"] = self.max_steps
        grps = json_dict.setdefault("semantic_groups",[])
        pres = json_dict.setdefault("assumption_groups",[])
        
        for group in sorted(self.groups_bare.values(), key=lambda x: -len(x.entries)):
            syntactic_variants = []
            uniques = {x.syntactic_key for x in group.entries}
            for norm in uniques:
                ids = [x for x in group.entries if x.syntactic_key == norm]
                ids.sort(key=lambda x:x.temporal)
                syntactic_variants.append((norm, {"entry_count":len(ids),"code":ids[0].raw_func,"temporal":ids[0].temporal}))
            syntactic_variants.sort(key=lambda item: (-item[1]["entry_count"], item[0]))
            syntactic = [item for _, item in syntactic_variants]

            if group.temporal:
                logger.warning(f"Fully temporal predicate group found in {self.original_entry['_id']} - {self.cmd_label} - {group.id}")
            grps.append({"id":group.id,"correct":group.valid,"entry_count":len(group.entries),"syntactic_count":len(syntactic),"temporal":group.temporal,"elems":syntactic})

        for group in self.groups_pres.values():
            pres.append({"id":group.id,"correct":group.valid,"group_count":len(group.groups),"groups":group.groups})
            
        with open(stats_file(output), 'a') as fp:
            fp.write(
                f'{json_dict["original"]}\t{json_dict["cmd"]}\t{json_dict["entry_count"]}\t'
                f'{json_dict["skipped_count"]}\t{json_dict["syntactic_count"]}\t{json_dict["semantic_count"]}\t'
                f'{json_dict["assumes_count"]}\t{json_dict["scope"]}\t{json_dict["bitwidth"]}\t'
                f'{json_dict["maxseq"]}\t{json_dict["max_steps"]}\t{duration}\n'
            )

        # write then rename, so an interrupted run never leaves a truncated result that resume would skip
        final_path = self.output_file(output)
        tmp_path = final_path + ".tmp"
        with open(tmp_path, 'w') as fp:
            json.dump(json_dict, fp, indent=4)
        os.replace(tmp_path, final_path)


if __name__ == "__main__":
    main()