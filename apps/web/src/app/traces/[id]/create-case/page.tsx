import { Shell } from "@/components/shell";
import { CaseFromTrace } from "@/components/evaluation-workspace";

export const instant = false;
export default function TraceCasePage() {
  return (
    <Shell page="datasets">
      {" "}
      <CaseFromTrace />{" "}
    </Shell>
  );
}
