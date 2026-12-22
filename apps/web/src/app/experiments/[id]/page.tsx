import { Shell } from "@/components/shell";
import { ExperimentDetail } from "@/components/prompts-experiments";
export const instant = false;
export default function ExperimentDetailPage() {
  return (
    <Shell page="experiments">
      <ExperimentDetail />
    </Shell>
  );
}
