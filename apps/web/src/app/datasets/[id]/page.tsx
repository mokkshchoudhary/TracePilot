import { Shell } from "@/components/shell";
import { DatasetDetail } from "@/components/evaluation-workspace";

export const instant = false;
export default function DatasetPage() {
  return (
    <Shell page="datasets">
      {" "}
      <DatasetDetail />{" "}
    </Shell>
  );
}
