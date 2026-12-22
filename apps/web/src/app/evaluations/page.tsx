import { Shell } from "@/components/shell";
import { EvaluationsList } from "@/components/evaluation-workspace";

export const instant = false;
export default function EvaluationsPage() {
  return (
    <Shell page="evaluations">
      {" "}
      <EvaluationsList />{" "}
    </Shell>
  );
}
