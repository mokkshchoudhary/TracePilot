import { Shell } from "@/components/shell";
import { HumanReview } from "@/components/evaluation-workspace";

export const instant = false;
export default function ReviewPage() {
  return (
    <Shell page="evaluations">
      {" "}
      <HumanReview />{" "}
    </Shell>
  );
}
