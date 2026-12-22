import { Shell } from "@/components/shell";
import { NewRun } from "@/components/evaluation-workspace";

export const instant = false;
export default function NewRunPage() {
  return (
    <Shell page="evaluations">
      {" "}
      <NewRun />{" "}
    </Shell>
  );
}
