import { Shell } from "@/components/shell";
import { ExperimentList } from "@/components/prompts-experiments";
export const instant = false;
export default function ExperimentsPage() {
  return (
    <Shell page="experiments">
      <ExperimentList />
    </Shell>
  );
}
