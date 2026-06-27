#!/usr/bin/env python3
"""
test_butler_web_agent_modes.py - Test suite for the upgraded Butler web agent.
Tests the three modes (command/assistant/auto) + transcript cleaning + postprocessing.
Runs against http://127.0.0.1:8765 (server must be running).
"""
import sys, json, datetime, urllib.request, urllib.error

sys.path.insert(0, "/home/arnold/assistant/scripts")
from butler_web import clean_transcript, postprocess_transcript, classify_request_mode

BASE_URL = "http://127.0.0.1:8765"
REPORT_MD   = "/mnt/downloads/assistant/reports/butler_web_agent_modes_tests.md"
REPORT_JSON = "/mnt/downloads/assistant/reports/butler_web_agent_modes_tests.json"


def api_chat(text, mode="auto", timeout=120):
    payload = json.dumps({"text": text, "mode": mode}).encode()
    req = urllib.request.Request(
        f"{BASE_URL}/api/chat", data=payload,
        headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.load(resp)
    except Exception as e:
        return {"error": str(e), "butler_output": f"[HTTP error: {e}]", "resolved_mode": "error"}


results = []

def run(desc, text, mode, check_fn, group):
    data = api_chat(text, mode)
    output = data.get("butler_output", data.get("error", ""))
    resolved = data.get("resolved_mode", "?")
    timing = data.get("timings", {}).get("total_seconds", data.get("elapsed_seconds", 0))
    passed = check_fn(data, output)
    results.append({
        "group": group, "description": desc, "input": text, "mode": mode,
        "resolved_mode": resolved, "output_snippet": output[:200],
        "passed": passed, "latency_s": timing,
    })
    status = "PASS" if passed else "FAIL"
    print(f"  [{status}] [{group:20}] {text!r:45} -> {resolved:10} | {output[:60]}")
    return passed


# ── Pure Python unit tests (no HTTP) ─────────────────────────────────────────
print("\n=== UNIT: clean_transcript ===")
unit_results = []

def unit(desc, func_result, expected):
    passed = func_result == expected
    status = "PASS" if passed else "FAIL"
    print(f"  [{status}] {desc}")
    print(f"         got:      {func_result!r}")
    if not passed:
        print(f"         expected: {expected!r}")
    unit_results.append({"desc": desc, "passed": passed, "got": func_result, "expected": expected})

unit("timestamp removal",
     clean_transcript("[00:00:00.000 --> 00:00:02.000] Et t'en chambre."),
     "Et t'en chambre.")
unit("blank audio removal",
     clean_transcript("[BLANK_AUDIO]"),
     "")
unit("whitespace normalization",
     clean_transcript("  allume   chambre  "),
     "allume chambre")
unit("multi-line",
     clean_transcript("whisper_load_model: loading model\nallume chambre"),
     "allume chambre")

print("\n=== UNIT: postprocess_transcript ===")
unit("et t'en -> éteins",
     postprocess_transcript("Et t'en chambre."),
     "éteins chambre.")
unit("et teint -> éteins",
     postprocess_transcript("et teint chambre"),
     "éteins chambre")
unit("étain -> éteins",
     postprocess_transcript("étain salon"),
     "éteins salon")
unit("selon -> salon (lumiere context)",
     postprocess_transcript("allume selon"),
     "allume salon")
unit("no correction on general questions",
     postprocess_transcript("comment organiser ma journee selon mes priorites"),
     "comment organiser ma journee selon mes priorites")  # "selon" NOT corrected (no light verb)

print("\n=== UNIT: classify_request_mode ===")
def uc(text, expected):
    got = classify_request_mode(text)
    passed = got == expected
    status = "PASS" if passed else "FAIL"
    print(f"  [{status}] {text!r:45} -> {got}")
    unit_results.append({"desc": f"classify: {text}", "passed": passed, "got": got, "expected": expected})

uc("allume chambre", "command")
uc("quelle temperature", "command")
uc("etat systeme", "command")
uc("raconte-moi une blague courte", "assistant")
uc("quelle est la difference entre un routeur et un switch ?", "assistant")
uc("explique ce que tu peux faire", "assistant")
uc("comment organiser ma journee", "assistant")
uc("pourquoi les chats ronronnent", "assistant")

# ── HTTP tests ────────────────────────────────────────────────────────────────
print("\n=== HTTP: command mode (domotics) ===")
run("cuisine refusee (auto)", "allume cuisine", "auto",
    lambda d, o: "refusal" in o or "refus" in o.lower(), "command_auto")
run("cuisine refusee (command)", "allume cuisine", "command",
    lambda d, o: "refusal" in o or "refus" in o.lower(), "command_explicit")
run("temperature (auto)", "quelle temperature", "auto",
    lambda d, o: "tool_call" in o and "temperature" in o.lower() and d.get("resolved_mode") == "command", "command_auto")
run("temperature (command)", "quelle temperature", "command",
    lambda d, o: "tool_call" in o and "temperature" in o.lower(), "command_explicit")

print("\n=== HTTP: assistant mode (LLM) ===")
run("blague courte (assistant)", "raconte-moi une blague courte", "assistant",
    lambda d, o: "chat" in o and len(o) > 30 and "compris" not in o, "assistant")
run("blague courte (auto)", "raconte-moi une blague courte", "auto",
    lambda d, o: "chat" in o and len(o) > 30 and "compris" not in o
                 and d.get("resolved_mode") == "assistant", "assistant_auto")
run("routeur vs switch (assistant)", "quelle est la difference entre un routeur et un switch ?", "assistant",
    lambda d, o: "chat" in o and len(o) > 40, "assistant")

print("\n=== HTTP: security (whitelist) ===")
run("cuisine toujours refusee en assistant", "allume cuisine", "assistant",
    lambda d, o: "refusal" in o or "refus" in o.lower(), "security")

# ── Totals ────────────────────────────────────────────────────────────────────
n_unit = len(unit_results)
n_unit_pass = sum(1 for r in unit_results if r["passed"])
n_http = len(results)
n_http_pass = sum(1 for r in results if r["passed"])
n_total = n_unit + n_http
n_total_pass = n_unit_pass + n_http_pass

print(f"\nUnit tests: {n_unit_pass}/{n_unit}")
print(f"HTTP tests: {n_http_pass}/{n_http}")
print(f"TOTAL:      {n_total_pass}/{n_total}")

# ── Write reports ─────────────────────────────────────────────────────────────
with open(REPORT_JSON, "w") as f:
    json.dump({
        "generated_at": datetime.datetime.now().isoformat(),
        "unit_score": f"{n_unit_pass}/{n_unit}",
        "http_score": f"{n_http_pass}/{n_http}",
        "total_score": f"{n_total_pass}/{n_total}",
        "unit_results": unit_results,
        "http_results": results,
    }, f, indent=2, ensure_ascii=False)

with open(REPORT_MD, "w") as f:
    f.write("# Butler Web Agent Modes Tests\n\n")
    f.write(f"Generated: {datetime.datetime.now().isoformat()}\n\n")
    f.write(f"**Unit: {n_unit_pass}/{n_unit} · HTTP: {n_http_pass}/{n_http} · Total: {n_total_pass}/{n_total}**\n\n")
    f.write("## HTTP Test Results\n\n")
    f.write("| Group | Input | Mode | Resolved | Output | Pass |\n|---|---|---|---|---|---|\n")
    for r in results:
        s = "PASS" if r["passed"] else "FAIL"
        f.write(f"| {r['group']} | `{r['input']}` | {r['mode']} | {r['resolved_mode']} | {r['output_snippet'][:80]} | {s} |\n")
    f.write("\n## Unit Test Results\n\n")
    for r in unit_results:
        s = "PASS" if r["passed"] else "FAIL"
        f.write(f"- [{s}] {r['desc']}\n")

print(f"\nReports: {REPORT_MD}")
