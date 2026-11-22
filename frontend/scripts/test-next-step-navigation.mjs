import assert from "node:assert/strict"
import { getNextStepDestination, nextStepDestinationLabel } from "../src/lib/nextStepNavigation.js"

const cases = [
  ["python scripts/novel_index.py --slice", "project"],
  ["python scripts/ledger.py preflight", "project"],
  ["python scripts/drama.py check", "episode"],
  ["python scripts/build_h3.py", "segment"],
  ["python scripts/drama.py render", "final"],
  ["python scripts/export_jianying.py", "final"],
  ["an unfamiliar pipeline action", "console"],
]

for (const [command, expected] of cases) {
  assert.equal(getNextStepDestination(command), expected, command)
}
assert.equal(nextStepDestinationLabel("segment"), "分镜段")

process.stdout.write("PASS next-step routing labels and destinations\n")
