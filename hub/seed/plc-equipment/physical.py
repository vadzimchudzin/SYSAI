"""Typed project constraints and independently reviewed physical facts."""
from collections import defaultdict

from contract import REQUIREMENTS, check


def unique(items, field):
    mapping = {row[field]: row for row in items}
    if len(mapping) != len(items):
        raise ValueError(f"Duplicate {field}")
    return mapping


def io_completeness(configuration, inventory):
    """Reconcile actual points and group requirements against an independent spec inventory."""
    requirements = configuration.get("requirements")
    points = configuration.get("io_points")
    if inventory is None or points is None or requirements is None:
        return "unknown", "unknown", "independent_inventory_or_actual_mapping_missing"

    def reject(reason):
        return "unknown", "incompatible", reason

    def by_point(rows):
        return {row["point_id"].strip().lower(): row for row in rows}

    actual = by_point(points)
    expected = by_point(inventory["points"])
    if len(actual) != len(points) or len(expected) != len(inventory["points"]):
        return reject("duplicate_point_id")
    if actual != expected or any(row["state"] != "active" for row in points):
        return reject("actual_points_do_not_match_reviewed_active_inventory")

    placements = requirements["placements"]
    instance_ids = {item["instance_id"] for item in [configuration["controller"], *configuration["modules"]]}
    if len(placements) != len(instance_ids) or {row["instance_id"] for row in placements} != instance_ids:
        return reject("placement_coverage")
    groups = {}
    for placement in placements:
        instance = placement["instance_id"]
        for group in placement["groups"]:
            identity = (instance, group["group_id"])
            if identity in groups:
                return reject("duplicate_requirement_group")
            groups[identity] = group
    reviewed_reserves = {(row["instance_id"], row["group_id"]): row["reserve"]
                         for row in inventory["reserves"]}
    if len(reviewed_reserves) != len(inventory["reserves"]) or reviewed_reserves != {
            identity: group["reserve"] for identity, group in groups.items()}:
        return reject("group_reserves_do_not_match_reviewed_inventory")

    by_group = defaultdict(list)
    occupied = set()
    fields = ("signal", "output_type", "polarity", "voltage_mv", "connector")
    for row in points:
        identity = (row["instance_id"], row["group_id"])
        terminal_id = (row["instance_id"], row["connector"], row["terminal"])
        group = groups.get(identity)
        if group is None or any(group[k] != row[k] for k in fields):
            return reject("point_group_or_electrical_requirements_mismatch")
        if terminal_id in occupied:
            return reject("point_terminal_reused")
        occupied.add(terminal_id)
        by_group[identity].append(row["terminal"])
    for identity, group in groups.items():
        used = by_group[identity]
        if not (len(used) == group["active"] == len(group["terminals"])
                and set(used) == set(group["terminals"])):
            return reject("group_active_count_or_terminal_map_mismatch")
    return ("verified_nonempty" if points else "verified_empty"), "pass", "reviewed_inventory_matches_actual_points"


def evaluate(configuration, facts):
    requirements = configuration.get("requirements")
    if requirements is None:
        return [("physical_requirements", "unknown")]
    check(requirements, REQUIREMENTS)
    try:
        placements = unique(requirements["placements"], "instance_id")
        rails = unique(requirements["rails"], "rail")
        segments = unique(requirements["segments"], "segment")
    except ValueError:
        return [("unique_physical_requirements", "incompatible")]
    modules = configuration["modules"]
    cpu = configuration["controller"]["instance_id"]
    checks = []

    def emit(name, actual):
        checks.append((name, "unknown" if actual is None else "pass" if actual else "incompatible"))

    ids = {row["instance_id"] for row in [configuration["controller"], *modules]}
    emit("placement_coverage", set(placements) == ids and bool(rails) and bool(segments))
    for instance, requirement in placements.items():
        fact = facts.get(instance)
        if not fact:
            emit(f"{instance}.physical_facts", None)
            continue
        need_segment = segments.get(requirement["segment"])
        emit(f"{instance}.bus_interface", bool(need_segment and need_segment["interface"] in fact["bus_interfaces"]))
        try:
            groups = unique(fact["groups"], "group_id")
            group_needs = unique(requirement["groups"], "group_id")
        except ValueError:
            emit(f"{instance}.unique_groups", False)
            continue
        terminal_pool = set()
        for name, need in group_needs.items():
            got = groups.get(name)
            if not got:
                emit(f"{instance}.{name}.group", None)
                continue
            emit(f"{instance}.{name}.capacity", got["capacity"] >= need["active"] + need["reserve"])
            for k in ("signal", "output_type", "polarity", "voltage_mv", "connector"):
                emit(f"{instance}.{name}.{k}", need[k] == got[k])
            available = got["terminals"]
            emit(f"{instance}.{name}.physical_terminals", len(set(available)) == len(available)
                 and len(available) == got["capacity"])
            resources = {(got["connector"], terminal) for terminal in available}
            emit(f"{instance}.{name}.independent_terminal_pool", not terminal_pool.intersection(resources))
            terminal_pool.update(resources)
            terminals = need["terminals"]
            emit(f"{instance}.{name}.terminal_map", len(terminals) == need["active"]
                 and len(set(terminals)) == len(terminals) and set(terminals) <= set(got["terminals"]))
        emit(f"{instance}.safety_class", requirement.get("safety_class") == fact["safety_class"])
    limits = unique(facts[cpu]["segments"], "segment") if cpu in facts else {}
    for segment, need in segments.items():
        actual = limits.get(segment)
        count = sum(placements.get(m["instance_id"], {}).get("segment") == segment for m in modules)
        emit(f"{segment}.segment_capacity", None if not actual else actual["interface"] == need["interface"]
             and count <= min(actual["max_modules"], need["max_modules"]))
    draws = [unique(facts[i]["draw"], "rail") for i in ids if i in facts]
    for rail, need in rails.items():
        emit(f"{rail}.rail_budget", None if len(draws) != len(ids) or any(rail not in d for d in draws)
             else sum(d[rail]["ma"] for d in draws) <= need["ma"])
    emit("draw_rail_coverage", None if len(draws) != len(ids) else all(set(d) <= set(rails) for d in draws))
    return checks
