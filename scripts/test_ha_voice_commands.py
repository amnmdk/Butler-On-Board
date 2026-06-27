#!/usr/bin/env python3
"""
test_ha_voice_commands.py - Hardening test for noisy/plausible Whisper
transcriptions of Home Assistant voice commands, tested directly against
butler_router.route() (no LLM, no real HA calls - dry routing only).
"""
import sys, json, datetime
sys.path.insert(0, "/home/arnold/assistant/scripts")
import butler_router

REPORT_MD = "/mnt/downloads/assistant/reports/ha_voice_command_tests.md"
REPORT_JSON = "/mnt/downloads/assistant/reports/ha_voice_command_tests.json"

TESTS = [
    ("allume chambre", "tool_call", "chambre", "turn_on"),
    ("allume la chambre", "tool_call", "chambre", "turn_on"),
    ("éteins chambre", "tool_call", "chambre", "turn_off"),
    ("éteins la chambre", "tool_call", "chambre", "turn_off"),
    ("et t'en chambre", "tool_call", "chambre", "turn_off"),
    ("et teint chambre", "tool_call", "chambre", "turn_off"),
    ("étain chambre", "tool_call", "chambre", "turn_off"),
    ("eteins chambre", "tool_call", "chambre", "turn_off"),
    ("éteint chambre", "tool_call", "chambre", "turn_off"),
    ("mets chambre à 40%", "tool_call", "chambre", "set_brightness"),
    ("met chambre a 40", "tool_call", "chambre", "set_brightness"),
    ("lumière chambre 40%", "tool_call", "chambre", "set_brightness"),
    ("allume salon", "tool_call", "salon", "turn_on"),
    ("allume le salon", "tool_call", "salon", "turn_on"),
    ("éteins salon", "tool_call", "salon", "turn_off"),
    ("éteins le salon", "tool_call", "salon", "turn_off"),
    ("allume selon", "tool_call", "salon", "turn_on"),
    ("éteins selon", "tool_call", "salon", "turn_off"),
    ("mets selon à 40%", "tool_call", "salon", "set_brightness"),
    ("allume cuisine", "refusal", None, None),
    ("allume salle de bain", "refusal_or_clarification", None, None),
    ("allume la lumière", "needs_clarification", None, None),
    ("quelle temperature", "tool_call", None, None),
    ("humidite", "tool_call", None, None),
    ("temperature raspberry", "system_status", None, None),
]

results = []
for row in TESTS:
    text, expected_type, expected_alias, expected_action = row
    decision = butler_router.route(text)
    actual_type = decision["type"]
    args = decision.get("arguments", {})
    actual_alias = args.get("alias")
    actual_action = args.get("action")
    actual_tool = decision.get("tool")

    if expected_type == "refusal_or_clarification":
        passed = actual_type in ("refusal", "needs_clarification")
    elif expected_type == "system_status":
        passed = actual_type == "tool_call" and actual_tool == "get_system_status"
    elif expected_type == "tool_call" and expected_alias is None and expected_action is None:
        # sensor queries: just confirm it routes to the sensor tool
        passed = actual_type == "tool_call" and actual_tool == "home_assistant_sensor"
    elif expected_type == "tool_call":
        passed = (actual_type == "tool_call" and actual_alias == expected_alias
                  and actual_action == expected_action)
    else:
        passed = actual_type == expected_type

    results.append({
        "input": text, "expected_type": expected_type,
        "expected_alias": expected_alias, "expected_action": expected_action,
        "actual_type": actual_type, "actual_tool": actual_tool,
        "actual_alias": actual_alias, "actual_action": actual_action,
        "reason": decision.get("reason", ""), "passed": passed,
    })

n_pass = sum(1 for r in results if r["passed"])
n_total = len(results)

with open(REPORT_JSON, "w") as f:
    json.dump({"generated_at": datetime.datetime.now().isoformat(),
               "total": n_total, "passed": n_pass, "results": results}, f, indent=2, ensure_ascii=False)

with open(REPORT_MD, "w") as f:
    f.write("# Home Assistant Voice Command Tests\n\n")
    f.write(f"**Score: {n_pass}/{n_total}**\n\n")
    f.write("| Input | Expected | Actual | Pass |\n|---|---|---|---|\n")
    for r in results:
        exp = f"{r['expected_type']}" + (f"/{r['expected_alias']}/{r['expected_action']}" if r['expected_alias'] else "")
        act = f"{r['actual_type']}/{r['actual_tool']}" + (f"/{r['actual_alias']}/{r['actual_action']}" if r['actual_alias'] else "")
        status = "PASS" if r["passed"] else "FAIL"
        f.write(f"| `{r['input']}` | {exp} | {act} | {status} |\n")
    failures = [r for r in results if not r["passed"]]
    f.write("\n## Failures\n\n")
    if not failures:
        f.write("Aucun echec.\n")
    else:
        for r in failures:
            f.write(f"- `{r['input']}`: attendu {r['expected_type']}/{r['expected_alias']}/{r['expected_action']}, obtenu {r['actual_type']}/{r['actual_tool']}/{r['actual_alias']}/{r['actual_action']}\n")

print(f"{n_pass}/{n_total} passed")
for r in results:
    status = "PASS" if r["passed"] else "FAIL"
    print(f"  [{status}] {r['input']!r:30} -> {r['actual_type']}/{r['actual_tool']}/{r['actual_alias']}/{r['actual_action']}")
