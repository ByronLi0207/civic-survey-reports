"""Validate a survey codebook before decoding responses."""


def parse_codes(values, field: str) -> tuple[str, ...]:
    if not isinstance(values, list) or not values:
        raise ValueError(f"{field}: list one or more answer codes")
    if any(not isinstance(value, str) or not value.strip() for value in values):
        raise ValueError(f"{field}: enter nonempty text")
    codes = tuple(value.strip().casefold() for value in values)
    if len(set(codes)) != len(codes):
        raise ValueError(f"{field}: list each answer code once")
    return codes


def parse_answer_codes(value, field: str) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be a JSON object")
    if missing := {"yes", "no"} - value.keys():
        raise ValueError(f"{field}: add {', '.join(sorted(missing))}")
    if unknown := value.keys() - {"yes", "no", "exclude"}:
        raise ValueError(f"{field}: remove unsupported settings {', '.join(sorted(unknown))}")
    codes = {}
    for group, result in (("yes", "1"), ("no", "0"), ("exclude", "")):
        values = value.get(group, [])
        if group == "exclude" and values == []:
            continue
        normalized = parse_codes(values, f"{field}.{group}")
        if codes.keys() & set(normalized):
            raise ValueError(f"{field}.{group}: put each answer in only one of yes, no and exclude")
        codes.update(dict.fromkeys(normalized, result))
    return codes
