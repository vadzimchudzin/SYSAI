"""Typed project constraints and independently reviewed physical facts."""
from contract import REQUIREMENTS, check


def unique(items, field):
    mapping = {row[field]: row for row in items}
    if len(mapping) != len(items):
        raise ValueError(f"Duplicate {field}")
    return mapping


def evaluate(configuration, facts):
    requirements = configuration.get("requirements")
    if requirements is None:
        return [("physical_requirements", "unknown")]
    check(requirements, REQUIREMENTS)
    placements = unique(requirements["placements"], "instance_id")
    rails = unique(requirements["rails"], "rail")
    segments = unique(requirements["segments"], "segment")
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
        groups = unique(fact["groups"], "group_id")
        group_needs = unique(requirement["groups"], "group_id")
        for name, need in group_needs.items():
            got = groups.get(name)
            if not got:
                emit(f"{instance}.{name}.group", None)
                continue
            emit(f"{instance}.{name}.capacity", got["capacity"] >= need["active"] + need["reserve"])
            for k in ("signal", "output_type", "polarity", "voltage_mv", "connector"):
                emit(f"{instance}.{name}.{k}", need[k] == got[k])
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
