// The words people read for the approval policy's modes. The code, the API and the audit log keep off / shadow / on.
// "Test run" is shadow mode (as in shadow testing). Python has the same words in decisionops/domain/policy_words.py.
export type Mode = "off" | "shadow" | "on";

export const MODE_NAMES: Record<Mode, string> = { off: "Manual", shadow: "Test run (no actions)", on: "Automatic" };
export const MODE_SHORT: Record<Mode, string> = { off: "Manual", shadow: "Test run", on: "Automatic" };
export const MODE_LINES: Record<Mode, string> = {
  off: "Staff decide every case.",
  shadow: "Checks real cases and records what it would approve. Staff still decide.",
  on: "Approves cases that meet your rules, within your daily limits. You can undo.",
};

export type Statistics = { reviewed: number; agreed: number; unsafe: number; minimum_reviewed?: number };

const cases = (count: number) => count === 1 ? `${count} case` : `${count} cases`;

export function agreementSentence(stats: Statistics) {
  if (!stats.reviewed) return "The test run has no reviewed cases to compare with yet.";
  return `In the test run, the policy agreed with your team on ${stats.agreed} of ${stats.reviewed} cases. It would have approved ${cases(stats.unsafe)} your team rejected.`;
}

export function activationProgress(stats: Statistics) {
  const minimum = stats.minimum_reviewed ?? 50;
  let line = `Reviewed ${stats.reviewed}/${minimum} · unsafe ${stats.unsafe}`;
  if (stats.reviewed && !stats.unsafe) {
    // The rule of three says little below ten cases (3/N is 100% or more for N < 3), so no bound is shown there.
    line += stats.reviewed >= 10 ? ` · with 0 unsafe in ${stats.reviewed} cases, the unsafe rate is below ~3/${stats.reviewed} (95%)` : " · too few cases to estimate yet";
  }
  return line;
}

// Switching to Automatic without a recorded reason needs enough reviewed test-run cases and no unsafe one.
export function needsOverride(stats: Statistics | undefined) {
  return !stats || stats.reviewed < (stats.minimum_reviewed ?? 50) || stats.unsafe > 0;
}
