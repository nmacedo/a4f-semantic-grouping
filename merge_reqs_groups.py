import argparse
import json
import os


def parseArgs():
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(description="Script for merging entry groups with challenge requirements")
    parser.add_argument("groups", help="folder with JSONs with entry groups")
    parser.add_argument("reqs", help="JSON with challenge requirements")
    parser.add_argument("-o", "--output", help="Output JSON path (default=dataset.json)", default="dataset.json")
    parser.add_argument("-t", "--threshold", help="Group entry quantity filtering threshold (default=2)", default=2, type=int)
    parser.add_argument("-a", "--assumptions", help="Use semantic groups with assumptions (default=False)", default=False, action="store_true")
    parser.add_argument("-s", "--scope", help="Scope for equivalence tests (default=3)", default=3, type=int)
    parser.add_argument("-f", "--forcestatic", help="Exclude temporal groups (default=False)", default=False, action="store_true")
    parser.add_argument("-j", "--jar", help="AlloyTools JAR path (required with --forcestatic)")

    return parser.parse_args()


def main():
    """Merge selected semantic groups into the requirements dataset."""
    args = parseArgs()
    with open(args.reqs, "r", encoding="utf-8") as file:
        data = json.load(file)

    with open("merging_stats.txt", "w", encoding="utf-8") as fp:
        fp.write("id\tpred\ttotal\twrong\tfilter\n")

    if args.forcestatic:
        if not args.jar:
            print("AlloyTools jar path must be provided with -j when using --forcestatic")
            exit(1)

    for model in data:
        groups = {}
        for filename in os.listdir(args.groups):
            if filename.startswith(model["id"]):
                full_path = os.path.join(args.groups, filename)
                with open(full_path, "r", encoding="utf-8") as file:
                    group = json.load(file)
                    groups[(group["pred"], group["scope"])] = group

        empties = []
        for req in model["requirements"]:
            gkey = (req["pred"], args.scope)
            if gkey not in groups:
                print(f"Couldn't find file for {model['id']} - {req['pred']}, skipping")
                empties.append(req)
                continue
            raw_groups = groups[gkey]["semantic_groups"]

            if args.assumptions:
                for group in groups[gkey]["assumption_groups"]:
                    group["elems"] = [
                        x
                        for g in group["groups"]
                        for entry_group in raw_groups
                        for x in entry_group["elems"]
                        if entry_group["id"] == g
                    ]
                    group["entry_count"] = sum(
                        entry_group["entry_count"]
                        for g in group["groups"]
                        for entry_group in raw_groups
                        if entry_group["id"] == g
                    )
                    group["temporal"] = all(
                        entry_group["temporal"]
                        for g in group["groups"]
                        for entry_group in raw_groups
                        if entry_group["id"] == g
                    )
                raw_groups = groups[gkey]["assumption_groups"]

            if args.forcestatic:
                temporal_groups = [group for group in raw_groups if group["temporal"]]
                if temporal_groups:
                    print(f"Found {len(temporal_groups)} temporal groups for {model['id']} - {req['pred']}, skipping them")
                    for group in temporal_groups:
                        print(f"Group {group['id']} with {group['entry_count']} entries is temporal, first element code:")
                        print(group["elems"][0]["code"])
                    raw_groups = [group for group in raw_groups if not group["temporal"]]

            groups_pred_bad = [group for group in raw_groups if not group["correct"]]
            groups_pred_filter = [group for group in groups_pred_bad if group["entry_count"] >= args.threshold]
            groups_pred_good = [group for group in raw_groups if group["correct"]]
            if not groups_pred_good:
                print(f"No oracle for {model['id']} - {req['pred']}, skipping")
                continue
            req["oracle"] = groups_pred_good[0]["elems"][0]["code"]
            req["erroneous"] = [group["elems"][0]["code"] for group in groups_pred_filter]
            with open("merging_stats.txt", "a", encoding="utf-8") as fp:
                total_key = "assumes_count" if args.assumptions else "semantic_count"
                fp.write(
                    f'{model["id"]}\t{req["pred"]}\t{groups[gkey][total_key]}\t'
                    f'{len(groups_pred_bad)}\t{len(groups_pred_filter)}\n'
                )

        for req in empties:
            model["requirements"].remove(req)

    empties.clear()
    for model in data:
        if not model["requirements"]:
            print(f"Model {model['id']} has no requirements after merging, removing it")
            empties.append(model)

    for model in empties:
        data.remove(model)

    with open(args.output, "w", encoding="utf-8") as fp:
        json.dump(data, fp, indent=4)
        fp.write("\n")


if __name__ == "__main__":
    main()
