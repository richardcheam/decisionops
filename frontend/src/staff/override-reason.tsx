export type OverrideCode = "" | "wrong_evidence" | "policy_too_strict" | "policy_too_lenient" |
  "customer_context" | "other";

export function OverrideReason({value, onChange}: {value: OverrideCode; onChange: (value: OverrideCode) => void}) {
  return <label>Reason for overriding
    <select required value={value} onChange={event => onChange(event.target.value as OverrideCode)}>
      <option value="">Choose a reason</option>
      <option value="wrong_evidence">Evidence was read incorrectly</option>
      <option value="policy_too_strict">Policy is too strict</option>
      <option value="policy_too_lenient">Policy is too lenient</option>
      <option value="customer_context">Customer context</option>
      <option value="other">Other</option>
    </select>
  </label>;
}
