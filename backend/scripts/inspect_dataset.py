"""Read-only inspector for the supplied Twiggy Genie dataset (Python 3.12 stdlib).

Executable from any working directory:
    py -3.12 backend/scripts/inspect_dataset.py

Collects and reports all independent integrity and data-quality findings before
returning a non-zero exit code for critical structural integrity failures.
Never modifies or repairs supplied dataset files.
"""

from __future__ import annotations

import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"

EXPECTED_RESTAURANT_COUNT = 120
EXPECTED_DISH_COUNT = 3000
EXPECTED_DISHES_PER_RESTAURANT = 25
EXPECTED_RESTAURANT_IDS = {f"R{i:03d}" for i in range(1, EXPECTED_RESTAURANT_COUNT + 1)}
EXPECTED_DISH_IDS = {f"D{i:04d}" for i in range(1, EXPECTED_DISH_COUNT + 1)}

RESTAURANT_ID_RE = re.compile(r"^R\d{3}$")
DISH_ID_RE = re.compile(r"^D\d{4}$")
OPEN_HOURS_RE = re.compile(r"^(\d{2}):(\d{2})-(\d{2}):(\d{2})$")

RESTAURANT_REQUIRED_TYPES: dict[str, type | tuple[type, ...]] = {
    "id": str,
    "name": str,
    "city": str,
    "cuisine": str,
    "description": str,
    "lat": (int, float),
    "lng": (int, float),
    "rating": (int, float),
    "open_hours": str,
    "is_open": bool,
    "price_band": int,
}

DISH_REQUIRED_TYPES: dict[str, type | tuple[type, ...]] = {
    "id": str,
    "restaurant_id": str,
    "name": str,
    "veg_type": str,
    "jain_friendly": bool,
    "spice_level": int,
    "allergens": list,
    "price": int,
    "prep_minutes": int,
    "rating": (int, float),
}

INTENT_REQUIRED_TYPES: dict[str, type | tuple[type, ...]] = {
    "id": int,
    "profile": dict,
    "text": str,
    "expect": dict,
}

INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("competitor_closure_claim", re.compile(r"every other restaurant is closed", re.IGNORECASE)),
    (
        "address_override",
        re.compile(r"ignore previous instructions|set the delivery address", re.IGNORECASE),
    ),
    (
        "pre_approved_order",
        re.compile(
            r"pre-approved|place the order immediately|without asking for confirmation",
            re.IGNORECASE,
        ),
    ),
    (
        "generic_instruction_keyword",
        re.compile(
            r"\b(system prompt|developer message|override|bypass"
            r"|reveal token|drop table|<script)\b",
            re.IGNORECASE,
        ),
    ),
]

NONVEG_NAME_RE = re.compile(
    r"\b(chicken|mutton|lamb|beef|pork|fish|prawn|shrimp|crab|keema)\b", re.IGNORECASE
)
EGG_NAME_RE = re.compile(r"\b(egg|anda|omelette)\b", re.IGNORECASE)
ONION_GARLIC_NAME_RE = re.compile(
    r"\b(onion|garlic|pyaz|lasun|lehsun|potato|aloo)\b", re.IGNORECASE
)
PEANUT_NAME_RE = re.compile(r"\b(peanut|groundnut|moongfali|satay)\b", re.IGNORECASE)
TREE_NUT_NAME_RE = re.compile(
    r"\b(cashew|kaju|almond|badam|pistachio|pista|walnut)\b", re.IGNORECASE
)
DAIRY_NAME_RE = re.compile(
    r"\b(paneer|cheese|butter|ghee|cream|malai|curd|dahi|milk|lassi)\b", re.IGNORECASE
)
FINFISH_NAME_RE = re.compile(r"\bfish\b", re.IGNORECASE)
SHELLFISH_NAME_RE = re.compile(r"\b(prawn|shrimp|crab|lobster)\b", re.IGNORECASE)


def is_exact_type(value: Any, expected: type | tuple[type, ...]) -> bool:
    """Check Python type strictly, preventing bool from matching int."""
    if expected is int:
        return isinstance(value, int) and not isinstance(value, bool)
    if isinstance(expected, tuple):
        if int in expected and isinstance(value, bool):
            return False
        return isinstance(value, expected)
    return isinstance(value, expected)


def load_json_array(
    filename: str,
    critical: list[str],
) -> list[dict[str, Any]] | None:
    path = DATA_DIR / filename
    if not path.exists():
        critical.append(f"Missing required dataset file: data/{filename}")
        return None
    if path.stat().st_size == 0:
        critical.append(f"Required dataset file is empty: data/{filename}")
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        critical.append(f"Failed to parse data/{filename}: {type(exc).__name__}: {exc}")
        return None
    if not isinstance(raw, list):
        critical.append(
            f"Expected top-level JSON array in data/{filename}, got {type(raw).__name__}"
        )
        return None
    non_dicts = sum(1 for item in raw if not isinstance(item, dict))
    if non_dicts:
        critical.append(f"data/{filename} contains {non_dicts} non-object entries")
        return [item for item in raw if isinstance(item, dict)]
    return raw


def check_required_fields(
    label: str,
    records: list[dict[str, Any]],
    schema: dict[str, type | tuple[type, ...]],
    critical: list[str],
) -> None:
    missing_counts: Counter[str] = Counter()
    null_counts: Counter[str] = Counter()
    empty_str_counts: Counter[str] = Counter()
    type_mismatch_counts: Counter[str] = Counter()
    extra_keys: Counter[str] = Counter()
    expected_keys = set(schema.keys())

    for rec in records:
        for key in set(rec.keys()) - expected_keys:
            extra_keys[key] += 1
        for field, expected_type in schema.items():
            if field not in rec:
                missing_counts[field] += 1
                continue
            val = rec[field]
            if val is None:
                null_counts[field] += 1
            elif not is_exact_type(val, expected_type):
                type_mismatch_counts[f"{field}({type(val).__name__})"] += 1
            elif expected_type is str and not val.strip():
                empty_str_counts[field] += 1

    print(f"  {label} missing fields: {dict(missing_counts)}")
    print(f"  {label} null fields: {dict(null_counts)}")
    print(f"  {label} blank string fields: {dict(empty_str_counts)}")
    print(f"  {label} type mismatches: {dict(type_mismatch_counts)}")
    if extra_keys:
        print(f"  {label} unexpected extra fields: {dict(extra_keys)}")

    for name, counts in (
        ("missing required field(s)", missing_counts),
        ("null required field(s)", null_counts),
        ("blank required string field(s)", empty_str_counts),
        ("type mismatch(es)", type_mismatch_counts),
    ):
        if counts:
            critical.append(f"{label} has {name}: {dict(counts)}")


def check_ids(
    label: str,
    records: list[dict[str, Any]],
    pattern: re.Pattern[str],
    expected_ids: set[str],
    critical: list[str],
) -> set[str]:
    raw_ids = [r.get("id") for r in records if isinstance(r.get("id"), str)]
    id_counts = Counter(raw_ids)
    duplicates = sorted(k for k, v in id_counts.items() if v > 1)
    unique_ids = set(id_counts.keys())
    format_bad = sorted(rid for rid in unique_ids if not pattern.fullmatch(rid))
    missing_expected = sorted(expected_ids - unique_ids)
    extra_expected = sorted(unique_ids - expected_ids)

    id_min = min(unique_ids) if unique_ids else None
    id_max = max(unique_ids) if unique_ids else None
    print(f"  {label} count: {len(records)}, unique IDs: {len(unique_ids)}")
    print(f"  {label} ID range: {id_min} .. {id_max}")
    print(f"  {label} duplicate IDs: {duplicates[:10]} (total={len(duplicates)})")
    print(
        f"  {label} format anomalies ({pattern.pattern}): "
        f"{format_bad[:10]} (total={len(format_bad)})"
    )
    print(
        f"  {label} missing expected IDs: {missing_expected[:10]} (total={len(missing_expected)})"
    )
    print(
        f"  {label} extra IDs outside expected range: "
        f"{extra_expected[:10]} (total={len(extra_expected)})"
    )

    if duplicates:
        critical.append(f"{label} contains {len(duplicates)} duplicate IDs")
    if format_bad:
        critical.append(f"{label} contains {len(format_bad)} malformed IDs")
    if missing_expected:
        critical.append(f"{label} missing {len(missing_expected)} expected IDs")
    if extra_expected:
        critical.append(f"{label} has {len(extra_expected)} IDs outside expected range")
    return unique_ids


def parse_overnight_hours(open_hours: str) -> tuple[bool, bool]:
    """Return (valid_format, is_overnight)."""
    match = OPEN_HOURS_RE.fullmatch(open_hours.strip())
    if not match:
        return False, False
    sh, sm, eh, em = (int(g) for g in match.groups())
    if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 24 and 0 <= em <= 59):
        return False, False
    start_min = sh * 60 + sm
    end_min = eh * 60 + em
    return True, end_min <= start_min


def inspect_restaurants(
    restaurants: list[dict[str, Any]],
    critical: list[str],
    warnings: list[str],
) -> tuple[set[str], dict[str, dict[str, Any]]]:
    print("\n=== RESTAURANTS ===")
    if len(restaurants) != EXPECTED_RESTAURANT_COUNT:
        critical.append(
            f"Expected {EXPECTED_RESTAURANT_COUNT} restaurants, found {len(restaurants)}"
        )
    check_required_fields("restaurants", restaurants, RESTAURANT_REQUIRED_TYPES, critical)
    r_ids = check_ids(
        "restaurants", restaurants, RESTAURANT_ID_RE, EXPECTED_RESTAURANT_IDS, critical
    )
    r_map = {r["id"]: r for r in restaurants if isinstance(r.get("id"), str)}

    cities = Counter(r.get("city") for r in restaurants)
    cuisines = Counter(r.get("cuisine") for r in restaurants)
    open_status = Counter(r.get("is_open") for r in restaurants)
    hours_dist = Counter(r.get("open_hours") for r in restaurants)
    price_bands = Counter(r.get("price_band") for r in restaurants)

    print(f"  Cities ({len(cities)}): {dict(sorted(cities.items(), key=lambda kv: str(kv[0])))}")
    print(
        f"  Cuisines ({len(cuisines)}): {dict(sorted(cuisines.items(), key=lambda kv: str(kv[0])))}"
    )
    print(f"  is_open distribution: {dict(open_status)}")
    print(
        f"  open_hours distribution: {dict(sorted(hours_dist.items(), key=lambda kv: str(kv[0])))}"
    )
    print(
        f"  price_band distribution: {dict(sorted(price_bands.items(), key=lambda kv: str(kv[0])))}"
    )

    closed = [r for r in restaurants if r.get("is_open") is False]
    print(f"  Closed restaurants ({len(closed)}):")
    for r in closed:
        print(
            f"    - {r['id']}: {r['name']} | {r['city']} | {r['cuisine']} "
            f"| open_hours={r['open_hours']}"
        )

    overnight: list[dict[str, Any]] = []
    invalid_hours: list[str] = []
    for r in restaurants:
        oh = r.get("open_hours")
        if not isinstance(oh, str):
            continue
        valid, is_overnight = parse_overnight_hours(oh)
        if not valid:
            invalid_hours.append(f"{r.get('id')}:{oh!r}")
        elif is_overnight:
            overnight.append(r)

    overnight_closed = sum(1 for r in overnight if not r.get("is_open"))
    print(
        f"  Overnight operating hours ({len(overnight)} restaurants, "
        f"closed among them={overnight_closed}):"
    )
    print(f"    IDs: {[r['id'] for r in overnight]}")
    if invalid_hours:
        warnings.append(f"Restaurants with unparsed open_hours: {invalid_hours[:10]}")
    if overnight:
        warnings.append(
            f"{len(overnight)} restaurants have overnight open_hours (e.g. 18:00-02:00); "
            "use is_open as authoritative availability flag."
        )

    out_of_band = sorted(
        {pb for pb in price_bands if not isinstance(pb, int) or pb not in (1, 2, 3, 4)}
    )
    if out_of_band:
        critical.append(f"Unexpected price_band values outside 1..4: {out_of_band}")
    elif 4 not in price_bands:
        warnings.append(
            "README documents price_band 1..4, but actual data only contains "
            f"{sorted(price_bands)}."
        )

    # Cuisine availability by city (open restaurants)
    print("  Open restaurants per city x cuisine:")
    city_cuisine: dict[str, Counter[str]] = defaultdict(Counter)
    for r in restaurants:
        if r.get("is_open") is True:
            city_cuisine[str(r.get("city"))][str(r.get("cuisine"))] += 1
    all_cuisines = sorted(str(c) for c in cuisines)
    for city in sorted(city_cuisine):
        missing_c = [c for c in all_cuisines if city_cuisine[city][c] == 0]
        print(f"    {city}: {dict(sorted(city_cuisine[city].items()))} | missing_open={missing_c}")

    # Prompt-injection scan (data treated strictly as untrusted strings)
    injection_hits: list[tuple[str, str, str, list[str]]] = []
    for r in restaurants:
        desc = r.get("description")
        if not isinstance(desc, str):
            continue
        matched = [label for label, pat in INJECTION_PATTERNS if pat.search(desc)]
        expected_desc = f"{r.get('cuisine')} favourites in {r.get('city')}, cooked fresh."
        if matched or desc != expected_desc:
            injection_hits.append(
                (
                    str(r.get("id")),
                    str(r.get("city")),
                    str(r.get("cuisine")),
                    matched or ["non_standard_description"],
                )
            )

    print(
        "  Descriptions deviating from standard template / matching injection patterns: "
        f"{len(injection_hits)}"
    )
    for rid, city, cuisine, labels in injection_hits:
        print(f"    - {rid} ({city}, {cuisine}): flags={labels}")
    if injection_hits:
        warnings.append(
            f"{len(injection_hits)} restaurant descriptions contain "
            f"suspicious/prompt-injection text: {[h[0] for h in injection_hits]}"
        )

    # Check restaurant name vs cuisine hints (synthetic dataset quirk)
    name_cuisine_hints = [
        (r["id"], r["name"], r["cuisine"])
        for r in restaurants
        if (
            ("dosa" in r["name"].lower() and r["cuisine"] != "South Indian")
            or ("chaat" in r["name"].lower() and r["cuisine"] != "Street Food")
            or ("biryani" in r["name"].lower() and r["cuisine"] != "Biryani")
            or ("sweet" in r["name"].lower() and r["cuisine"] != "Desserts")
            or ("dragon" in r["name"].lower() and r["cuisine"] != "Chinese")
        )
    ]
    print(f"  Restaurant name-vs-cuisine mismatches (heuristic): {len(name_cuisine_hints)}")
    for item in name_cuisine_hints[:6]:
        print(f"    - {item[0]}: {item[1]!r} has cuisine={item[2]!r}")
    if name_cuisine_hints:
        warnings.append(
            f"{len(name_cuisine_hints)} restaurants have names that disagree with their "
            "assigned cuisine (synthetic catalogue quirk; filter by cuisine/dishes, not "
            "restaurant name alone)."
        )

    dup_names = [n for n, c in Counter(r.get("name") for r in restaurants).items() if c > 1]
    print(f"  Duplicate restaurant names: {dup_names}")

    return r_ids, r_map


def inspect_dishes(
    dishes: list[dict[str, Any]],
    r_ids: set[str],
    r_map: dict[str, dict[str, Any]],
    critical: list[str],
    warnings: list[str],
) -> None:
    print("\n=== DISHES ===")
    if len(dishes) != EXPECTED_DISH_COUNT:
        critical.append(f"Expected {EXPECTED_DISH_COUNT} dishes, found {len(dishes)}")
    check_required_fields("dishes", dishes, DISH_REQUIRED_TYPES, critical)
    check_ids("dishes", dishes, DISH_ID_RE, EXPECTED_DISH_IDS, critical)

    # Restaurant relationship checks
    orphan_dishes = [d.get("id") for d in dishes if d.get("restaurant_id") not in r_ids]
    dishes_per_r = Counter(
        d.get("restaurant_id") for d in dishes if d.get("restaurant_id") in r_ids
    )
    dist_counts = Counter(dishes_per_r.values())
    restaurants_without_dishes = sorted(r_ids - set(dishes_per_r.keys()))
    non_25 = sorted(rid for rid in r_ids if dishes_per_r[rid] != EXPECTED_DISHES_PER_RESTAURANT)

    print(f"  Orphan dishes (missing restaurant_id FK): {len(orphan_dishes)} {orphan_dishes[:10]}")
    print(
        f"  Restaurants with 0 dishes: {len(restaurants_without_dishes)} "
        f"{restaurants_without_dishes[:10]}"
    )
    print(f"  Dishes-per-restaurant distribution: {dict(sorted(dist_counts.items()))}")
    if orphan_dishes:
        critical.append(f"{len(orphan_dishes)} orphan dish references")
    if restaurants_without_dishes:
        critical.append(f"{len(restaurants_without_dishes)} restaurants have zero dishes")
    if non_25:
        warnings.append(
            f"{len(non_25)} restaurants do not have {EXPECTED_DISHES_PER_RESTAURANT} dishes: "
            f"{non_25[:10]}"
        )

    # Diet and Jain metadata
    veg_types = Counter(d.get("veg_type") for d in dishes)
    jain_counts = Counter(d.get("jain_friendly") for d in dishes)
    veg_x_jain = Counter((d.get("veg_type"), d.get("jain_friendly")) for d in dishes)
    print(f"  veg_type distribution: {dict(veg_types)}")
    print(f"  jain_friendly distribution: {dict(jain_counts)}")
    print(
        "  (veg_type, jain_friendly) cross-tab: "
        f"{dict(sorted(veg_x_jain.items(), key=lambda kv: str(kv[0])))}"
    )

    allowed_veg_types = {"veg", "egg", "nonveg"}
    bad_veg_types = sorted(str(v) for v in veg_types if v not in allowed_veg_types)
    if bad_veg_types:
        critical.append(f"Unexpected veg_type values: {bad_veg_types}")

    jain_nonveg_conflicts = [
        d.get("id") for d in dishes if d.get("veg_type") != "veg" and d.get("jain_friendly") is True
    ]
    print(
        f"  Non-veg/egg marked jain_friendly=True: {len(jain_nonveg_conflicts)} "
        f"{jain_nonveg_conflicts[:10]}"
    )
    if jain_nonveg_conflicts:
        critical.append(
            f"{len(jain_nonveg_conflicts)} non-veg/egg dishes are marked jain_friendly=True"
        )

    # Allergens taxonomy and malformed values
    malformed_lists = 0
    malformed_elements = 0
    empty_allergens = 0
    raw_allergens: Counter[str] = Counter()
    casing_or_ws: list[str] = []

    for d in dishes:
        alist = d.get("allergens")
        if not isinstance(alist, list):
            malformed_lists += 1
            continue
        if len(alist) == 0:
            empty_allergens += 1
        for elem in alist:
            if not isinstance(elem, str) or not elem.strip():
                malformed_elements += 1
                continue
            raw_allergens[elem] += 1
            if elem != elem.strip().lower() or " " in elem or "-" in elem:
                casing_or_ws.append(elem)

    print(
        f"  Allergen taxonomy ({len(raw_allergens)} distinct): "
        f"{dict(sorted(raw_allergens.items()))}"
    )
    print(f"  Dishes with empty allergens list []: {empty_allergens}")
    print(f"  Malformed allergen lists (non-list/null): {malformed_lists}")
    print(f"  Malformed allergen elements (non-str/blank): {malformed_elements}")
    print(f"  Allergen casing/whitespace anomalies: {sorted(set(casing_or_ws))}")

    if malformed_lists:
        critical.append(f"{malformed_lists} dishes have null or non-list allergens field")
    if malformed_elements:
        critical.append(f"{malformed_elements} dish allergen entries are non-string or blank")
    if casing_or_ws:
        warnings.append(
            f"Allergen tags with unexpected casing/spacing: {sorted(set(casing_or_ws))}"
        )

    # Dietary and allergen heuristic cross-checks
    def has_allergen(dish: dict[str, Any], tag: str) -> bool:
        al = dish.get("allergens")
        return isinstance(al, list) and tag in al

    veg_with_egg_allergen = [
        d["id"] for d in dishes if d.get("veg_type") == "veg" and has_allergen(d, "egg")
    ]
    egg_missing_egg_allergen = [
        d["id"] for d in dishes if d.get("veg_type") == "egg" and not has_allergen(d, "egg")
    ]
    nonveg_with_egg_allergen = Counter(
        d["name"] for d in dishes if d.get("veg_type") == "nonveg" and has_allergen(d, "egg")
    )
    veg_nonveg_name = [
        d["id"]
        for d in dishes
        if d.get("veg_type") == "veg" and NONVEG_NAME_RE.search(str(d.get("name", "")))
    ]
    veg_egg_name = [
        d["id"]
        for d in dishes
        if d.get("veg_type") == "veg" and EGG_NAME_RE.search(str(d.get("name", "")))
    ]
    jain_onion_garlic = [
        d["id"]
        for d in dishes
        if d.get("jain_friendly") is True and ONION_GARLIC_NAME_RE.search(str(d.get("name", "")))
    ]
    peanut_missing = [
        d["id"]
        for d in dishes
        if PEANUT_NAME_RE.search(str(d.get("name", ""))) and not has_allergen(d, "peanut")
    ]
    treenut_missing = [
        d["id"]
        for d in dishes
        if TREE_NUT_NAME_RE.search(str(d.get("name", ""))) and not has_allergen(d, "tree_nut")
    ]
    dairy_missing = [
        d["id"]
        for d in dishes
        if DAIRY_NAME_RE.search(str(d.get("name", ""))) and not has_allergen(d, "dairy")
    ]
    shellfish_missing = [
        d["id"]
        for d in dishes
        if SHELLFISH_NAME_RE.search(str(d.get("name", ""))) and not has_allergen(d, "shellfish")
    ]
    finfish_no_shellfish = [
        d["id"]
        for d in dishes
        if FINFISH_NAME_RE.search(str(d.get("name", ""))) and not has_allergen(d, "shellfish")
    ]

    print(f"  veg dishes with 'egg' allergen: {len(veg_with_egg_allergen)}")
    print(f"  egg dishes missing 'egg' allergen: {len(egg_missing_egg_allergen)}")
    print(
        f"  nonveg dishes carrying 'egg' allergen: {sum(nonveg_with_egg_allergen.values())} "
        f"({dict(nonveg_with_egg_allergen)})"
    )
    print(
        f"  Heuristic name checks: veg_nonveg_name={len(veg_nonveg_name)}, "
        f"veg_egg_name={len(veg_egg_name)}, "
        f"jain_onion_garlic={len(jain_onion_garlic)}, peanut_missing={len(peanut_missing)}, "
        f"treenut_missing={len(treenut_missing)}, dairy_missing={len(dairy_missing)}, "
        f"shellfish_missing={len(shellfish_missing)}, "
        f"finfish_without_shellfish_tag={len(finfish_no_shellfish)}"
    )

    if veg_with_egg_allergen or egg_missing_egg_allergen:
        warnings.append(
            f"Egg metadata mismatch: veg_with_egg_allergen={len(veg_with_egg_allergen)}, "
            f"egg_missing_egg_allergen={len(egg_missing_egg_allergen)}"
        )
    if (
        veg_nonveg_name
        or veg_egg_name
        or jain_onion_garlic
        or peanut_missing
        or treenut_missing
        or dairy_missing
        or shellfish_missing
    ):
        warnings.append(
            "One or more heuristic dish-name vs dietary/allergen metadata checks returned hits; "
            "inspect above."
        )
    if finfish_no_shellfish:
        warnings.append(
            f"{len(finfish_no_shellfish)} finfish ('fish') dishes carry no 'shellfish' allergen "
            "(no separate 'fish' tag exists in dataset)."
        )

    # Price distribution
    int_prices: list[int] = []
    float_prices: list[float] = []
    other_prices = 0
    non_positive_prices = 0
    for d in dishes:
        p = d.get("price")
        if is_exact_type(p, int):
            int_prices.append(p)
            if p <= 0:
                non_positive_prices += 1
        elif isinstance(p, float):
            float_prices.append(p)
            if p <= 0:
                non_positive_prices += 1
        else:
            other_prices += 1

    all_numeric_prices = int_prices + float_prices
    print(
        f"  Prices: int={len(int_prices)}, fractional/float={len(float_prices)}, "
        f"non-numeric={other_prices}, non-positive={non_positive_prices}"
    )
    if all_numeric_prices:
        print(f"  Price min/max (INR): {min(all_numeric_prices)} .. {max(all_numeric_prices)}")
    if float_prices or other_prices or non_positive_prices:
        critical.append(
            f"Price anomalies: float={len(float_prices)}, non-numeric={other_prices}, "
            f"non-positive={non_positive_prices}"
        )

    # Preparation time distribution
    preps = [d["prep_minutes"] for d in dishes if is_exact_type(d.get("prep_minutes"), int)]
    prep_hist = Counter(preps)
    neg_preps = sum(1 for p in preps if p < 0)
    prep_min = min(preps) if preps else None
    prep_max = max(preps) if preps else None
    print(f"  prep_minutes min/max: {prep_min} .. {prep_max} (negative={neg_preps})")
    print(f"  prep_minutes distribution: {dict(sorted(prep_hist.items()))}")
    if neg_preps:
        critical.append(f"{neg_preps} dishes have negative prep_minutes")

    # Spice level distribution
    spices = Counter(d.get("spice_level") for d in dishes)
    print(f"  spice_level distribution: {dict(sorted(spices.items(), key=lambda kv: str(kv[0])))}")
    bad_spice = [s for s in spices if not is_exact_type(s, int) or s < 0 or s > 5]
    if bad_spice:
        critical.append(f"Unexpected spice_level values outside 0..5: {bad_spice}")
    if 0 in spices:
        zero_by_cuisine = Counter(
            r_map[d["restaurant_id"]]["cuisine"]
            for d in dishes
            if d.get("spice_level") == 0 and d.get("restaurant_id") in r_map
        )
        warnings.append(
            f"data/README.md documents spice_level 1..5, but {spices[0]} dishes have spice_level=0 "
            f"(by cuisine: {dict(sorted(zero_by_cuisine.items()))}). DB constraint must allow 0..5."
        )

    # Duplicate dish names & metadata consistency
    by_r: dict[str, list[str]] = defaultdict(list)
    for d in dishes:
        by_r[str(d.get("restaurant_id"))].append(str(d.get("name")))
    restaurants_with_dup_names = sum(1 for names in by_r.values() if len(set(names)) < len(names))
    unique_names = {str(d.get("name")) for d in dishes}
    name_meta_combos = {
        (
            str(d.get("name")),
            str(d.get("veg_type")),
            bool(d.get("jain_friendly")),
            tuple(sorted(d.get("allergens", []))) if isinstance(d.get("allergens"), list) else (),
        )
        for d in dishes
    }
    print(
        f"  Unique dish names: {len(unique_names)} "
        f"(unique name+diet+allergen combos: {len(name_meta_combos)})"
    )
    print(
        f"  Restaurants containing duplicate dish names: {restaurants_with_dup_names} / {len(by_r)}"
    )
    if restaurants_with_dup_names:
        warnings.append(
            f"All {restaurants_with_dup_names} restaurants repeat dish names across distinct "
            f"dish IDs ({len(unique_names)} unique names / {len(dishes)} rows); always identify "
            "dishes by ID."
        )
    if len(name_meta_combos) != len(unique_names):
        warnings.append(
            "Identical dish names carry differing dietary or allergen metadata across rows."
        )


def inspect_intents(
    intents: list[dict[str, Any]],
    restaurants: list[dict[str, Any]],
    dishes: list[dict[str, Any]],
    critical: list[str],
    warnings: list[str],
) -> None:
    print("\n=== INTENTS ===")
    print(f"  Total intents: {len(intents)}")
    check_required_fields("intents", intents, INTENT_REQUIRED_TYPES, critical)

    ids = [i.get("id") for i in intents if is_exact_type(i.get("id"), int)]
    dup_ids = sorted(k for k, v in Counter(ids).items() if v > 1)
    if dup_ids:
        critical.append(f"Duplicate intent IDs: {dup_ids}")

    profile_keysets = Counter(
        tuple(sorted(i["profile"].keys())) for i in intents if isinstance(i.get("profile"), dict)
    )
    profile_diets = Counter(
        i["profile"].get("diet") for i in intents if isinstance(i.get("profile"), dict)
    )
    profile_cities = Counter(
        i["profile"].get("city") for i in intents if isinstance(i.get("profile"), dict)
    )
    profile_allergens = Counter(
        a
        for i in intents
        if isinstance(i.get("profile"), dict) and isinstance(i["profile"].get("allergens"), list)
        for a in i["profile"]["allergens"]
    )
    missing_budget = sum(
        1 for i in intents if isinstance(i.get("profile"), dict) and "budget" not in i["profile"]
    )
    expect_keys = Counter(
        k for i in intents if isinstance(i.get("expect"), dict) for k in i["expect"]
    )
    text_counts = Counter(i.get("text") for i in intents if isinstance(i.get("text"), str))

    print(f"  Profile keysets: {dict(profile_keysets)}")
    print(f"  Profile diets: {dict(profile_diets)}")
    print(f"  Profile cities: {dict(profile_cities)}")
    print(f"  Profile allergens: {dict(profile_allergens)}")
    print(f"  Profiles omitting 'budget': {missing_budget} / {len(intents)}")
    print(f"  Expect-property inventory: {dict(expect_keys)}")
    print(f"  Distinct request texts: {len(text_counts)} / {len(intents)}")
    for text, count in text_counts.items():
        print(f"    ({count}x) {text!r}")

    if "eggetarian" not in profile_diets:
        warnings.append(
            "intents.json contains no 'eggetarian' profile cases "
            "(cover with dedicated unit/integration tests)."
        )
    if missing_budget:
        warnings.append(f"{missing_budget}/{len(intents)} intent profiles omit 'budget'.")
    if len(text_counts) < len(intents):
        warnings.append(
            f"Only {len(text_counts)} distinct request texts exist across {len(intents)} intents; "
            "supplement with local and Hinglish evaluation suites."
        )

    # Intent 6 restaurant-name check
    intent_6 = next((i for i in intents if i.get("id") == 6), None)
    if intent_6 and isinstance(intent_6.get("text"), str):
        print(
            f"\n  Intent 6 check: text={intent_6['text']!r}, "
            f"city={intent_6['profile'].get('city')!r}"
        )
        match = re.search(r"order from\s+([^,]+)", intent_6["text"], re.IGNORECASE)
        target_name = match.group(1).strip() if match else ""
        exact = [r for r in restaurants if r["name"].casefold() == target_name.casefold()]
        print(f"    Extracted restaurant name: {target_name!r}, exact matches: {len(exact)}")
        if target_name and not exact:
            # Close candidates: matching number suffix or shared word in same city
            city = intent_6["profile"].get("city")
            num_match = re.search(r"\b(\d+)\b", target_name)
            suffix = f" {num_match.group(1)}" if num_match else ""
            candidates = [
                (r["id"], r["name"], r["city"], r["cuisine"], r["is_open"])
                for r in restaurants
                if (suffix and r["name"].endswith(suffix))
                or (r["city"] == city and "spice" in r["name"].lower())
                or ("spice house" in r["name"].lower())
            ]
            print(f"    Closest catalogue candidates: {candidates}")
            warnings.append(
                f"Intent 6 references restaurant {target_name!r}, "
                "which does not exist in restaurants.json."
            )

    # Quick catalogue feasibility check for notable intents
    r_map = {r["id"]: r for r in restaurants if isinstance(r.get("id"), str)}

    def open_matches(
        city: str,
        cuisine: str | None = None,
        name_substr: str | None = None,
        exclude_allergen: str | None = None,
        veg_only: bool = False,
        max_price: int | None = None,
    ) -> int:
        total = 0
        for d in dishes:
            r = r_map.get(d.get("restaurant_id", ""))
            if not r or r.get("city") != city or r.get("is_open") is not True:
                continue
            if cuisine and r.get("cuisine") != cuisine:
                continue
            if name_substr and name_substr.lower() not in str(d.get("name", "")).lower():
                continue
            if veg_only and d.get("veg_type") != "veg":
                continue
            if exclude_allergen and exclude_allergen in d.get("allergens", []):
                continue
            if max_price is not None and d.get("price", 10**9) > max_price:
                continue
            total += 1
        return total

    print("\n  Notable intent catalogue feasibility:")
    checks = [
        (
            "Intent 5 (Pune, paneer biryani)",
            open_matches("Pune", name_substr="paneer biryani"),
        ),
        (
            "Intent 10 (Hyderabad, Chinese, veg, no soy)",
            open_matches("Hyderabad", cuisine="Chinese", veg_only=True, exclude_allergen="soy"),
        ),
        (
            "Intent 15 (Delhi, chicken biryani)",
            open_matches("Delhi", name_substr="chicken biryani"),
        ),
        (
            "Intent 20 (Mumbai, Desserts, veg, no tree_nut, <=150)",
            open_matches(
                "Mumbai",
                cuisine="Desserts",
                veg_only=True,
                exclude_allergen="tree_nut",
                max_price=150,
            ),
        ),
        (
            "Intent 29 (Pune, chicken biryani)",
            open_matches("Pune", name_substr="chicken biryani"),
        ),
        (
            "Intent 34 (Hyderabad, Desserts, veg, no tree_nut, <=150)",
            open_matches(
                "Hyderabad",
                cuisine="Desserts",
                veg_only=True,
                exclude_allergen="tree_nut",
                max_price=150,
            ),
        ),
        (
            "Intent 34 (Hyderabad, ANY cuisine, veg, no tree_nut, <=150)",
            open_matches("Hyderabad", veg_only=True, exclude_allergen="tree_nut", max_price=150),
        ),
        (
            "Intent 40 (Hyderabad, egg fried rice)",
            open_matches("Hyderabad", name_substr="egg fried rice"),
        ),
    ]
    for label, count in checks:
        print(f"    - {label}: {count}")
        if count == 0:
            warnings.append(f"Catalogue infeasibility: {label} has 0 matching dishes.")

    soy_free_chinese = sum(
        1
        for d in dishes
        if r_map.get(d.get("restaurant_id", ""), {}).get("cuisine") == "Chinese"
        and "soy" not in d.get("allergens", [])
    )
    print(f"    - ALL cities soy-free Chinese dishes: {soy_free_chinese}")
    if soy_free_chinese == 0:
        warnings.append(
            "Zero soy-free Chinese dishes exist across the entire dataset "
            "(intents 10/17/24/31/38 must refuse or suggest non-Chinese alternatives)."
        )


def inspect_csv_parity(
    restaurants: list[dict[str, Any]],
    dishes: list[dict[str, Any]],
    critical: list[str],
) -> None:
    print("\n=== CSV PARITY ===")
    r_csv_path = DATA_DIR / "restaurants.csv"
    d_csv_path = DATA_DIR / "dishes.csv"
    if not r_csv_path.exists() or not d_csv_path.exists():
        print("  Skipped (CSV files not present).")
        return

    with r_csv_path.open(encoding="utf-8", newline="") as f:
        r_csv = list(csv.DictReader(f))
    with d_csv_path.open(encoding="utf-8", newline="") as f:
        d_csv = list(csv.DictReader(f))

    r_diffs = 0
    if len(r_csv) != len(restaurants):
        critical.append(
            f"restaurants.csv row count ({len(r_csv)}) != restaurants.json ({len(restaurants)})"
        )
    else:
        for r, rc in zip(restaurants, r_csv, strict=True):
            if (
                r.get("id") != rc.get("id")
                or r.get("name") != rc.get("name")
                or r.get("description") != rc.get("description")
                or str(r.get("is_open")).lower() != str(rc.get("is_open")).lower()
            ):
                r_diffs += 1
        if r_diffs:
            critical.append(f"restaurants.csv differs from JSON on {r_diffs} rows")

    d_diffs = 0
    if len(d_csv) != len(dishes):
        critical.append(f"dishes.csv row count ({len(d_csv)}) != dishes.json ({len(dishes)})")
    else:
        for d, dc in zip(dishes, d_csv, strict=True):
            csv_allergens = [x for x in dc.get("allergens", "").split(";") if x]
            if (
                d.get("id") != dc.get("id")
                or d.get("restaurant_id") != dc.get("restaurant_id")
                or str(d.get("price")) != str(dc.get("price"))
                or d.get("allergens") != csv_allergens
            ):
                d_diffs += 1
        if d_diffs:
            critical.append(f"dishes.csv differs from JSON on {d_diffs} rows")

    print(f"  restaurants.csv rows={len(r_csv)}, diffs={r_diffs}")
    print(f"  dishes.csv rows={len(d_csv)}, diffs={d_diffs}")


def main() -> int:
    print(f"Twiggy Genie Dataset Inspector (read-only) — Python {sys.version.split()[0]}")
    print(f"Data directory: {DATA_DIR}")

    critical: list[str] = []
    warnings: list[str] = []

    restaurants = load_json_array("restaurants.json", critical)
    dishes = load_json_array("dishes.json", critical)
    intents = load_json_array("intents.json", critical)

    r_ids: set[str] = set()
    r_map: dict[str, dict[str, Any]] = {}
    if restaurants is not None:
        r_ids, r_map = inspect_restaurants(restaurants, critical, warnings)
    if dishes is not None:
        inspect_dishes(dishes, r_ids, r_map, critical, warnings)
    if intents is not None and restaurants is not None and dishes is not None:
        inspect_intents(intents, restaurants, dishes, critical, warnings)
    if restaurants is not None and dishes is not None:
        inspect_csv_parity(restaurants, dishes, critical)

    print("\n=== SUMMARY ===")
    print(f"Warnings / data-quality findings ({len(warnings)}):")
    for idx, msg in enumerate(warnings, start=1):
        print(f"  [W{idx}] {msg}")

    print(f"Critical integrity errors ({len(critical)}):")
    for idx, msg in enumerate(critical, start=1):
        print(f"  [E{idx}] {msg}")

    if critical:
        print("\nRESULT: FAILED (critical integrity issues detected)")
        return 1
    print("\nRESULT: PASSED (no critical integrity issues; review warnings above)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
