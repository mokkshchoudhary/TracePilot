import { Shell } from "@/components/shell";
import { NewExperiment } from "@/components/prompts-experiments";
export const instant = false;
export default function NewExperimentPage() {
  return (
    <Shell page="experiments">
      <NewExperiment />
    </Shell>
  );
}
