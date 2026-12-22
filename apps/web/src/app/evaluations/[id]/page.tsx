import { Shell } from "@/components/shell";
import { RunDetail } from "@/components/evaluation-workspace";

export const instant = false;
export default function RunPage() {
  return (
    <Shell page="evaluations">
      {" "}
      <RunDetail />{" "}
    </Shell>
  );
}
