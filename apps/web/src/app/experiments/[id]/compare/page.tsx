import { Shell } from "@/components/shell";
import { ExperimentComparison } from "@/components/prompts-experiments";
export const instant = false;
export default function ExperimentComparePage() {
  return (
    <Shell page="experiments">
      <ExperimentComparison />
    </Shell>
  );
}
