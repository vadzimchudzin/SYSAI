"""The public input contract and its dependency-free runtime validation."""


def obj(*, optional=(), **properties):
    return {"type": "object", "properties": properties, "required": [key for key in properties if key not in optional],
            "additionalProperties": False}


TEXT = {"type": "string", "minLength": 1, "maxLength": 128, "pattern": r"\S"}
LANGUAGE = {"type": "string", "enum": ["LD", "ST"]}
ENVIRONMENT = {"type": "string", "enum": ["Haiwell Happy", "Machine Expert"]}
CONTROLLER = obj(optional=("hardware_revision", "firmware"), instance_id=TEXT, model=TEXT, hardware_revision=TEXT, firmware=TEXT)
MODULE = obj(optional=("hardware_revision", "firmware"), instance_id=TEXT, model=TEXT, hardware_revision=TEXT, firmware=TEXT, slot={"type": "integer", "minimum": 1})
N = {"type": "integer", "minimum": 0}


def array(items):
    return {"type": "array", "items": items, "maxItems": 128}


GROUP = dict(group_id=TEXT, signal=TEXT, output_type=TEXT, polarity=TEXT, voltage_mv=N,
             connector=TEXT, terminals=array(TEXT))
IO_POINT = obj(optional=("channel", "direction"), channel=TEXT,
               direction={"type": "string", "enum": ["in", "out"]}, point_id=TEXT, instance_id=TEXT, group_id=TEXT, terminal=TEXT,
               state={"type": "string", "enum": ["active", "inactive"]},
               **{k: GROUP[k] for k in ("signal", "output_type", "polarity", "voltage_mv", "connector")})
IO_POINTS = array(IO_POINT)
IO_RESERVE = obj(instance_id=TEXT, group_id=TEXT, reserve=N)
IO_INVENTORY = obj(points=IO_POINTS, reserves=array(IO_RESERVE))
IO_SCOPE_FIELDS = ("unit_id", "line_id", "cabinet_id", "spec_revision")
IO_SCOPE = obj(**dict.fromkeys(IO_SCOPE_FIELDS, TEXT))
GROUP_NEED = obj(**GROUP, active=N, reserve=N)
GROUP_FACT = obj(**GROUP, capacity=N)
RAIL = obj(rail=TEXT, ma=N)
SEGMENT = obj(segment=TEXT, interface=TEXT, max_modules=N)
PLACEMENT = obj(instance_id=TEXT, segment=TEXT, groups=array(GROUP_NEED), safety_class=TEXT)
REQUIREMENTS = obj(placements=array(PLACEMENT), rails=array(RAIL), segments=array(SEGMENT))
COVERAGE = ("load_limits", "common_and_isolation", "timing", "environment", "functional_safety")
NOT_APPLICABLE = obj(decision={"type": "string", "enum": ["not_applicable"]}, rationale=TEXT)
FACTS = obj(groups=array(GROUP_FACT), draw=array(RAIL), bus_interfaces=array(TEXT),
            segments=array(SEGMENT), safety_class=TEXT)
QUOTE = obj(currency=TEXT, total_minor=N, timestamp=TEXT)


CONFIGURATION = obj(optional=("requirements", "unit_id", "spec_revision", "io_points"),
                    requirements=REQUIREMENTS, unit_id=TEXT, spec_revision=TEXT, io_points=IO_POINTS, line_id=TEXT, cabinet_id=TEXT, environment=ENVIRONMENT, language=LANGUAGE,
                    controller=CONTROLLER,
                    modules={"type": "array", "items": MODULE, "maxItems": 128})
INPUTS = {"plc_equipment_search": obj(query=TEXT), "plc_equipment_lookup": obj(model=TEXT),
          "plc_equipment_review_bom": obj(configuration=CONFIGURATION),
          "plc_equipment_compare_substitution": obj(optional=("candidate_hardware_revision", "candidate_firmware"),
                                                  configuration=CONFIGURATION, instance_id=TEXT, candidate_model=TEXT,
                                                  candidate_hardware_revision=TEXT, candidate_firmware=TEXT)}


def check(value, schema, path="arguments"):
    """Validate the deliberately small JSON Schema subset used by this server."""
    import re

    kind = schema["type"]
    expected = {"object": dict, "string": str, "integer": int, "array": list}[kind]
    if type(value) is not expected:
        raise ValueError(f"{path}: expected {kind}")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"{path}: expected one of {schema['enum']}")
    if kind == "object":
        properties = schema["properties"]
        missing, extra = sorted(set(schema["required"]) - set(value)), sorted(set(value) - set(properties))
        if missing or extra:    # Russian, as the other servers of the hub: the agent sees what to pass
            raise ValueError("; ".join(([f"{path}: нужны параметры: {', '.join(missing)}"] if missing else [])
                                       + ([f"{path}: лишние параметры: {', '.join(extra)}"] if extra else [])))
        for key, item in value.items():
            check(item, properties[key], f"{path}.{key}")
    elif kind == "array":
        if len(value) > schema["maxItems"]:
            raise ValueError(f"{path}: too many entries")
        for i, item in enumerate(value):
            check(item, schema["items"], f"{path}[{i}]")
    elif kind == "string" and "pattern" in schema:
        if not 1 <= len(value) <= schema["maxLength"] or not re.search(schema["pattern"], value):
            raise ValueError(f"{path}: expected nonblank text of at most {schema['maxLength']} characters")
    elif kind == "integer" and value < schema["minimum"]:
        raise ValueError(f"{path}: minimum is {schema['minimum']}")
